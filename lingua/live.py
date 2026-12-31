"""Words while they are being said. One speech model for every source, one stream of sound for each of them."""
import re
import threading
import unicodedata
from bisect import bisect_left
from collections import deque
from dataclasses import dataclass, field, replace

import numpy as np
import webrtcvad

from lingua import models
from lingua.translate import SAID, sentences
from voxgo.runtime.priority import when_free

RATE = 16000
BLOCK = RATE // 10
PAUSE = 7  # blocks without a voice that end a sentence
BEFORE = 10  # blocks from before the voice, or the first words get lost
KEPT = 4  # of the pause, for a next sentence that starts at once. More could hold the last word again.
FLUSH = np.zeros(RATE * 6 // 10, np.float32)  # one step of the model, so the last word comes out
SILENT = 1.5  # seconds without a word that end a sentence when music hides the pause
STALE = 20  # seconds without any word after which the model gets a fresh stream
TALKED = 8  # blocks with a voice in which a stream should have written something
INVENTED = 4  # letters. So few of them in a stream without words are mostly はい that nobody said
RENEW = 120  # seconds of speech without a pause after which the next stream begins, or each step would cost more
WARM, LATEST = 5, 30  # seconds the next stream listens along: it writes the first words worse, and must agree by then
SAME = 8  # characters both streams must have heard at the same moment before the next one takes over
APART = 0.15  # seconds by which both streams can differ about when the same piece was said
LAG = 0.2  # seconds from a word to the time the model gives it, and to Discord's event
AROUND = 1  # second of sound on both sides of a sentence, since a model guesses wrong at a hard cut
LONGEST = {"zh": 35, "ja": 40, "ko": 50}  # characters of a sentence that fill about two lines, others 90
WORD = re.compile(r"\w\w")  # after "J. K." the name can still come
COMMA = re.compile(r"[,;:，、；：](?!\d)")
JOINED = re.compile(r"[a-z0-9.]{2}|.[^\w\s]", re.I)
_LATIN, _HAN = r"A-Za-zªº\u00c0-\u024f\u0300-\u036f\u1e00-\u1eff\uff21-\uff5a", r"\u3005-\u3007\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003ffff"
# The model knows 40 languages and now and then writes a letter of another one, mostly Thai in Chinese.
SCRIPT = {language: re.compile(f"[{_LATIN}{more}]") for language, more in {
    "zh": _HAN, "ja": _HAN + r"\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f",
    "ko": _HAN + r"\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3", "ru": r"\u0400-\u052f"}.items()}
LATIN = re.compile(f"[{_LATIN}]")


class LiveSpeech:
    """One model for every source. Each step of it stays on the thread of its source: a second thread for the same step
    saves little time, but waits busily and takes that from a game. So the threads are for sources that talk at once."""
    again = False  # whether it can hear the whole sound once more, see TinySpeech.whole and finish
    quiet = 0.01  # the peak that quieter sound is lifted to

    def __init__(self, threads=2):
        self._threads, self._turn = threads, threading.BoundedSemaphore(threads)
        self._loading, self._model = threading.Lock(), None

    def use_threads(self, threads):
        """Applies to the next step. The model itself knows nothing of it and stays as it is."""
        self._threads, self._turn = threads, threading.BoundedSemaphore(threads)

    def late(self, language):
        """Seconds by which it gives the words of a language even later than LAG."""
        return 0

    def load(self, language=""):
        with self._loading:
            if self._model:
                return
            if not models.installed("live"):
                raise FileNotFoundError(f"{models.SPEECH['live'].title} is not downloaded yet.")
            import sherpa_onnx  # here, because it takes memory that Whisper does not need
            folder = models.folder("live")
            encoder, decoder, joiner, tokens = (str(folder / file.name) for file in models.SPEECH["live"].files)
            self._model = sherpa_onnx.OnlineRecognizer.from_transducer(
                tokens=tokens, encoder=encoder, decoder=decoder, joiner=joiner, num_threads=1,
                decoding_method="greedy_search")

    def stream(self, language):
        stream = self._model.create_stream()
        stream.set_option("language", language)
        return stream

    def hear(self, stream, sound):
        """[(piece of text, second in the stream)] of everything said in the stream, or None if nothing was calculated."""
        stream.accept_waveform(RATE, sound)
        news = False
        while self._model.is_ready(stream):
            with self._turn, when_free():
                self._model.decode_stream(stream)
            news = True
        if news:
            result = self._model.get_result_all(stream)
            return list(zip(result.tokens, result.timestamps))


@dataclass(frozen=True)
class Line:
    """A sentence so far. Times are time.monotonic()."""
    number: int
    text: str
    began: float
    ended: float
    final: bool
    sound: object = field(default=None, repr=False, compare=False)  # of a final sentence, with some from both sides
    before: str = ""  # the words around a final sentence that can also be in its sound
    after: str = ""
    tail: float = 0  # seconds of the sound that come after its last word
    said: str = ""  # the live words of a final sentence that got better ones


def own_script(text, language):
    """The text without letters that cannot belong to the language."""
    own = SCRIPT.get(language, LATIN)
    return "".join(char for char in text if unicodedata.category(char)[0] not in "LM" or own.match(char))


def whole_words(text, language):
    """The text without a last word that may still grow."""
    if language in ("zh", "ja"):
        return re.sub(r"[a-z0-9.,]+$", "", text, flags=re.I)
    return text[:text.rfind(" ") + 1]


def cut(text, language, times, over=False):
    """Where the first sentence of the text ends, 0 while it goes on. times: when each character was said."""
    whole = text if over else whole_words(text, language)
    first, *more = sentences(whole, language) or [""]
    if more and (over or WORD.search(whole, whole.index(first) + len(first))):
        return whole.index(first) + len(first)
    longest = LONGEST.get(language, 90)
    if len(whole.strip()) <= longest:
        return 0
    early = longest * 2 // 5
    commas = [match.end() for match in COMMA.finditer(whole, early) if whole[match.end():].strip()]
    if commas:
        return commas[-1]
    ends = [at for at in range(early, len(whole.rstrip())) if whole[at] == " "
            or language == "zh" and not JOINED.match(whole, at - 1)
            # Japanese words mostly end in hiragana, and the next one starts with something else.
            or language == "ja" and re.match(r"[\u3040-\u309f][^\u3040-\u309f\W]", whole[at - 1:at + 1])]
    # The longest breath is the best place left.
    return max(ends, key=lambda at: times[min(at + 1, len(times) - 1)] - times[at - 1], default=0)


def handover(text, language, times, middle):
    """Where the first word of the next person begins, 0 if that is the first one of the text. It is the word nearest to
    the middle of the change, and one after a breath rather than one without."""
    def apart(at):
        breath = times[at] - times[len(text[:at].rstrip()) - 1] if at else LAG  # a word about as near needs no new line
        return abs(times[at] - middle - LAG) - breath
    return min((at for at in range(len(text)) if not at or text[at - 1] == " " and text[:at].strip()
                or language in ("zh", "ja") and not JOINED.match(text, at - 1)), key=apart)


class Listener:
    """Finds the voice and the sentences in the sound of one source. say(Line) gets every change. keep() says whether
    a final Line needs its sound. turns(start, end) says when somebody took over, see Discord.turns."""

    def __init__(self, speech, language, numbers, say, keep=lambda: True, turns=lambda start, end: ()):
        self._speech, self._language, self._numbers, self._say, self._keep = speech, language, numbers, say, keep
        self._turns = turns
        self._voice = webrtcvad.Vad(2)
        # Words that begin before the first moment or from the second one on belong to another listener.
        self.owns = float("-inf"), float("inf")
        self.forget()

    def forget(self):
        """Drops everything heard so far."""
        self._rest = np.zeros(0, np.float32)
        self.recent = deque(maxlen=BEFORE)  # (sound, arrival)
        self._arrived, self._end = 0.0, float("inf")  # of the newest sound, and of the last one that was no silence of ours
        self._peak = 0.0  # how loud it was lately
        self._voices = deque([False] * PAUSE, maxlen=PAUSE)
        self._drop()

    def _drop(self):
        self._mine = True  # the word that is being written, see owns
        self._stream = self._next = self._line = None  # _line is the sentence going on, _next see _renew
        self._since = self._seen = 0  # the second at which the stream began, and how many of its pieces were taken
        self._text, self._times = "", []  # what is not in a finished sentence, and when each character was said
        self._last = deque(maxlen=SAME)  # (character, second) of the newest ones
        self._sound, self._before = deque(maxlen=300), ""  # the last half minute, and the end of the last sentences

    def hear(self, sound, arrived):
        """Any amount of new sound as float32 at 16 kHz, and the time.monotonic() at which its end arrived."""
        self._arrived = arrived
        self._rest = np.concatenate([self._rest, sound])
        while len(self._rest) >= BLOCK:
            block, self._rest = self._rest[:BLOCK], self._rest[BLOCK:]
            self._block(block, arrived - len(self._rest) / RATE)

    def skip(self):
        """Some sound is left out here, so the sentence ends with the words there are. The next stream starts right behind it,
        because a slow model has no time to hear anything twice. Returns when the words began that this one did not get."""
        since = self.recent[0][1] - 0.1 if self.recent else self._arrived
        self._rest = self._rest[:0]
        self.recent.clear()
        if self._stream:
            self._finish(flush=False)
            since = self._moment(self._heard) + APART
            self._open()
        return since

    def pause(self, sound=np.zeros(0, np.float32)):
        """No more sound comes for now, this was the last. The model only writes the last word once silence follows."""
        silence, self._end = np.zeros(BLOCK * (PAUSE + 1), np.float32), self._arrived
        self.hear(np.concatenate([sound, silence]), self._arrived + (len(sound) + len(silence)) / RATE)
        self._finish()
        self.forget()

    def _block(self, block, arrived):
        # An app turned down in the Windows mixer is too quiet for the voice detector. The model hears much quieter sound
        # and writes best what is left as it was, so it gets a lift only when it would hear nothing.
        self._peak = max(float(np.abs(block).max()), self._peak * 0.98, 1e-6)
        pcm = (np.clip(block * min(30, max(1, 0.3 / self._peak)), -1, 1) * 32767).astype("<i2").tobytes()
        block = block * min(30, max(1, self._speech.quiet / self._peak))
        self._voices.append(sum(self._voice.is_speech(pcm[at:at + 640], RATE) for at in range(0, len(pcm), 640)) >= 2)
        self.recent.append((block, arrived))
        if not self._stream:
            if sum(list(self._voices)[-3:]) >= 2:
                self._begin()
            return
        self._feed(block, arrived)
        self._talked += self._voices[-1]
        if not any(self._voices):
            self._finish()
            self.recent = deque(list(self.recent)[-KEPT:], maxlen=BEFORE)
        elif self._length - self._heard > (SILENT if self._heard else STALE):
            self._finish(flush=False)  # nothing was said in the second that the next stream hears again
            self._begin()

    def _open(self):
        self._stream = self._speech.stream(self._language)
        self._length = self._heard = 0.0  # seconds since the last pause, and of the last word
        self._talked = 0  # blocks with a voice
        self._clock = deque(maxlen=1200)  # (second, arrival) of the last two minutes

    def _begin(self):
        self._open()
        missing = BEFORE - len(self.recent)
        if missing:
            self._feed(np.zeros(BLOCK * missing, np.float32), self.recent[0][1] - 0.1)
        for block, arrived in list(self.recent):
            self._feed(block, arrived)

    def _feed(self, sound, arrived):
        self._length += len(sound) / RATE
        self._clock.append((self._length, arrived))
        if self._speech.again or self._keep():
            self._sound.append(sound)
        else:
            self._sound.clear()
        self._take(self._speech.hear(self._stream, sound))
        if self._length - self._since > RENEW:
            self._renew(sound)

    def _renew(self, sound):
        """A second stream hears the same sound, until its text holds the newest characters of the first one. What
        comes after them is new, so no word gets lost or comes twice. If they never agree, the time decides."""
        if not self._next:
            self._next = self._speech.stream(self._language), self._length - len(sound) / RATE
        stream, since = self._next
        heard = self._speech.hear(stream, sound)
        if not heard or self._length - since < WARM or len(self._last) < SAME:
            return
        last, second = "".join(char for char, _ in self._last), self._last[-1][1]
        text, known = "", None
        for number, (piece, at) in enumerate(heard, 1):
            text += piece
            if text.endswith(last) and abs(since + at - second) < 0.3:
                known = number
                break
        if known is None and self._length - since > LATEST:
            known = sum(since + at <= second + APART for _, at in heard)
        if known is not None:
            self._stream, self._since, self._seen, self._next = stream, since, known, None
            self._take(heard)

    def _finish(self, flush=True):
        if self._stream:
            if flush:
                self._take(self._speech.hear(self._stream, FLUSH))
                if self._speech.again and not self._seen and self._talked >= TALKED:
                    # Now and then a stream stays silent, mostly one that began in the middle of a sentence.
                    heard = self._speech.whole(np.concatenate(self._sound), self._language)
                    if sum(char.isalnum() for piece, _ in heard for char in piece) > INVENTED:
                        self._take(heard)
            self._cut(over=True)
            self._show(self._text, True)
            self._drop()

    def _take(self, heard):
        """heard: everything the stream has written, of which only the end is new."""
        new, self._seen = (heard or [])[self._seen:], len(heard or ()) or self._seen
        new = [(piece, self._since + second) for piece, second in new]
        self._last.extend((char, second) for piece, second in new for char in piece)
        new = [(char, second) for piece, second in new if self._own(piece, second)
               for char in piece if own_script(char, self._language)]
        if not new:
            return
        self._heard = new[-1][1]
        self._text += "".join(char for char, _ in new)
        self._times += [second for _, second in new]
        self._cut()
        # "Go. N" is not cut before the next word is whole, but that word never shows in this sentence.
        self._show((sentences(self._text, self._language) or [""])[0], False)

    def _own(self, piece, second):
        if piece[:1] == " " or self._language in ("zh", "ja"):  # a new word
            self._mine = self.owns[0] <= self._moment(second) < self.owns[1]
        return self._mine

    def _cut(self, over=False):
        while end := min(filter(None, (cut(self._text, self._language, self._times, over), self._taken_over())), default=0):
            self._show(self._text[:end], True)
            self._text, self._times = self._text[end:], self._times[end:]

    def _taken_over(self):
        """Where the first person who took over begins in the text, 0 if nobody did."""
        if not self._times:
            return 0
        first, last = self._times[0], self._times[-1]
        since = self._moment(last) - last
        for stopped, began in self._turns(since + first, since + last):
            middle = (stopped + began) / 2 - since + self._speech.late(self._language)
            if last >= middle + LAG and (end := handover(self._text, self._language, self._times, middle)):
                return end
        return 0

    def _show(self, text, final):
        said = text.strip()
        if not SAID.search(said):
            return
        start = text.index(said)
        line, first, last = self._line, self._times[start], self._times[start + len(said) - 1]
        if not line or said != line.text or final:
            around = ()
            if final:
                around = self._between(first, last), self._before, self._text[len(text):], min(
                    AROUND, self._length - last)
                self._before = (self._before + text)[-60:]
            new = Line(line.number if line else next(self._numbers), said,
                       line.began if line else self._moment(first - LAG / 2), self._moment(last), final, *around)
            self._line = None if final else new
            if final and self._speech.again and new.sound is not None:
                alone = not self._turns(new.began - AROUND, new.ended + AROUND)
                text = self._speech.finish(new, self._language, alone)
                new = replace(new, text=text, said=said, sound=new.sound if self._keep() else None)
            self._say(new)

    def _between(self, first, last):
        if not self._sound:
            return None
        sound = np.concatenate(self._sound)
        since = self._length - len(sound) / RATE
        if first >= since:  # or it took longer than half a minute, and its first words are not there any more
            return sound[max(0, round((first - AROUND - since) * RATE)):round((last + AROUND - since) * RATE)]

    def _moment(self, second):
        """When something in the stream was heard."""
        at = min(bisect_left(self._clock, (second,)), len(self._clock) - 1)
        length, arrived = self._clock[at]
        return min(self._end, arrived - max(0.0, length - second))
