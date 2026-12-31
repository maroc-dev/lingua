"""A second pair of ears: a bigger model hears a finished sentence again and writes it better.

The model works in a process of its own. A graphics driver that fails ends the whole process it runs in, and that must
never be Lingua. The sound goes there through a pipe, and nothing that was said is ever written to a file or a log.
"""
import ctypes
import multiprocessing
import os
import re
import signal
import sys
import threading
import time
from pathlib import Path

import numpy as np

from lingua import models

RATE = 16000
LOAD = 90  # seconds. The first start on a card also builds its programs, which some drivers do slowly.
LIMIT = 10  # seconds for one sentence. A process that takes longer is ended, also when the sentence was cancelled.
LATE = 3  # times in a row that this happens mean more than a game that needed everything for a moment
WORKSPACE = 350_000_000  # bytes on the card besides the model itself
# Share of changed letters from which on the live text stays. In 220 clips real corrections changed at most 0.41.
# Another sentence or an invented one changed at least 0.68.
DIFFERENT = 0.5
# With fewer letters than SHORT, new or missing ones need DOUBT more that are the same. "I know" is not "I don't know".
SHORT, DOUBT = 20, 2
TAIL = 0.2  # seconds after the last word in the second try, see hear_again
DIGIT = 8  # letters of a number word that one digit can stand for, as in "siebzehnhundertsiebenundsechzig"
# installer/fetch_whisper.py puts the files into build, the installer into the folder of the program
LIBRARY = Path(getattr(sys, "_MEIPASS", Path(__file__).parents[1] / "build")) / "whisper" / "whisper.dll"
NO_CARD = "Lingua found no graphics card it can use. Install the newest driver for your card, or use the processor."
NO_FILES = "The files for the graphics card are missing. Install Lingua again."
FULL = "The graphics card has too little free memory. Close a game, choose another card, or use the processor."
OFF = "The correction was turned off."
DAMAGED = "The downloaded model was damaged, so Lingua deleted it. Choose it again under Languages to download it."
STOPPED = {"processor": "The correction stopped working. Restart Lingua, or delete its model and download it again.",
           "graphics": "The graphics card stopped working for Lingua. Install its newest driver, or use the processor."}
SLOW = {"processor": "The processor is too slow or too busy for the correction. Use the graphics card, or turn it off.",
        "graphics": "The graphics card is too slow or too busy for the correction. Choose another, or turn it off."}


class Unavailable(RuntimeError):
    """Its text tells the user what is wrong and what to do."""


class _Late(Unavailable):
    pass


def cards():
    """The names of the graphics cards, first the preselected one."""
    helper = _Helper("graphics")
    try:
        return helper.ask(("cards", str(LIBRARY)), LIMIT, list)
    finally:
        helper.end(OFF)


class SecondEars:
    """After a crash it starts once more by itself. If that does not help, `problem` says why and hear() returns "" from
    then on. While it starts, and for a sentence that takes too long, hear() returns "" as well."""

    def __init__(self, kind, card="", threads=2):
        self.problem = ""
        self._kind, self._card, self._threads = kind, card, threads
        self._loading, self._failing = threading.Lock(), threading.Lock()
        self._helper, self._ready, self._again, self._closed, self._late = None, False, False, False, 0

    def load(self):
        with self._loading:
            if self._ready:
                return
            model = models.CHECK[self._kind]
            if not models.installed(self._kind):
                raise Unavailable(f"{model.title} is not downloaded yet.")
            if self._closed:
                raise Unavailable(OFF)
            helper = self._helper = _Helper(self._kind)
            if self._closed:  # while the process started, for which close() does not wait
                helper.end(OFF)
            files = [str(models.folder(self._kind) / file.name) for file in model.files]
            try:
                helper.ask((self._kind, files, self._threads, str(LIBRARY), self._card, model.size + WORKSPACE), LOAD, str)
            except Unavailable as problem:
                self._drop(helper)
                if str(problem) == STOPPED[self._kind] and models.damaged(self._kind):
                    models.remove(self._kind)  # or it would count as downloaded for ever
                    raise Unavailable(DAMAGED) from None
                raise
            self._ready = True

    def hear(self, sound, language, over=lambda: False):
        """over() says whether nobody wants this sentence any more. When it turns true, cancel() has to follow."""
        helper = self._helper
        # Nobody says anything in a tenth of a second, and the models fail when there is no sound at all.
        if (not self._ready or not helper or len(sound) < RATE // 10
                or language not in models.CHECK_LANGUAGES[self._kind]):
            return ""
        try:
            text = helper.ask(("hear", sound, language), LIMIT, str, over)
            self._late = 0 if text else self._late
            return text
        except Unavailable as problem:
            with self._failing:
                if self._drop(helper) and not self._closed:
                    late = isinstance(problem, _Late)
                    self._late = self._late + 1 if late else 0
                    if self._late >= LATE or not late and self._again:
                        self.problem = str(problem)
                    else:
                        self._again = self._again or not late
                        threading.Thread(target=self._restart, daemon=True).start()
            return ""

    def cancel(self):
        """Everything asked until now is over. Like close() it never waits for the other process."""
        helper = self._helper
        if self._ready and helper:
            helper.cancel()

    def close(self):
        self._closed, helper = True, self._helper
        if helper:
            self._drop(helper)

    def _restart(self):
        try:
            self.load()
        except Unavailable as problem:
            if not self._closed:
                self.problem = str(problem)

    def _drop(self, helper):
        helper.end(OFF)
        if self._helper is helper:
            self._helper, self._ready = None, False
            return True


class _Helper:
    """The other process, and the only thread that writes to it and reads from it, because both can block for ever. A
    cancel is a number in shared memory: it means every question up to that one and never a later one."""

    def __init__(self, kind):
        self._kind, self._state = kind, threading.Condition()
        self._last, self._questions, self._answers, self._ended = 0, {}, {}, None
        context = multiprocessing.get_context("spawn")
        self._line, theirs = context.Pipe()
        self._cancelled = context.RawValue(ctypes.c_uint64, 0)
        self._process = context.Process(target=_work, args=(theirs, self._cancelled, kind), daemon=True)
        try:
            self._process.start()
        except OSError as exc:
            raise Unavailable(STOPPED[kind]) from exc
        finally:
            theirs.close()  # or this side would never notice that the process ended
        threading.Thread(target=self._talk, name="second", daemon=True).start()

    def ask(self, question, seconds, wanted, over=lambda: False):
        with self._state:
            if over():  # its cancel came before the question had a number
                return ""
            self._last += 1
            number = self._last
            self._questions[number] = question, time.monotonic() + seconds
            self._state.notify_all()
            self._state.wait_for(lambda: self._ended or number in self._answers or self._cancelled.value >= number)
            answer = self._answers.pop(number, None)
            if self._cancelled.value >= number:
                return ""
        # New errors, because a kept one would also keep the sound: it knows every variable on its way up.
        if answer is None:
            raise self._ended[0](self._ended[1])
        if isinstance(answer, Unavailable):
            raise Unavailable(str(answer))
        if not isinstance(answer, wanted):
            raise Unavailable(STOPPED[self._kind])
        return answer

    def cancel(self):
        with self._state:
            self._cancelled.value = self._last
            self._questions.clear()
            self._state.notify_all()

    def end(self, problem, error=Unavailable):
        with self._state:
            self._ended = self._ended or (error, problem)
            self._questions.clear()
            self._state.notify_all()
        self._process.kill()

    def _talk(self):
        while True:
            with self._state:
                self._state.wait_for(lambda: self._ended or self._questions)
                if self._ended:
                    return
                number = min(self._questions)
                question, until = self._questions.pop(number)
            alarm = threading.Timer(until - time.monotonic(), self.end, (SLOW[self._kind], _Late))
            alarm.start()
            try:
                self._line.send((number, question))
                question = None  # the sound is gone before the answer comes
                answer = self._line.recv()
            except Exception:  # it ended, or what came is no answer at all
                self.end(STOPPED[self._kind])
                return
            finally:
                alarm.cancel()
            with self._state:
                if self._cancelled.value < number:
                    self._answers[number] = answer
                    self._state.notify_all()
            answer = None


def _changes(old, new):
    """How many letters differ between the old text and the first ones of the new text: none of them, one, two, ..."""
    row = list(range(len(new) + 1))
    for at, char in enumerate(old, 1):
        above, row = row, [at]
        for number, other in enumerate(new):
            row.append(min(above[number + 1] + 1, row[-1] + 1, above[number] + (char != other)))
    return row


def _letters(text):
    return "".join(char for char in text.lower() if char.isalnum())


def added(live, checked, language):
    """Whether the checked text begins or ends with a word that the live text has nothing for."""
    words = [_letters(word) for word in checked.split()]
    words = [word for word in words if word]
    old, new = _letters(live), "".join(words)
    if not new:
        return False
    first, last = (1, 1) if language in ("zh", "ja") else (len(words[0]), len(words[-1]))
    for size, row in ((last, _changes(old, new)), (first, _changes(old[::-1], new[::-1]))):
        if row[-1 - size] + size - row[-1] < size:  # less than half of its letters stand for letters of the live text
            return True
    return False


# What a number is called: the start of the word, or the whole one, and its value. Longer ones win.
_ONES = {
    "en": "zero 0 oh 0 one 1 first 1 two 2 second 2 three 3 third 3 four 4 five 5 fif 5 six 6 seven 7 eight 8 eigh 8 nine 9 "
          "nin 9 ten 10 eleven 11 twelve 12 twelf 12 thirteen 13 fourteen 14 fifteen 15 sixteen 16 seventeen 17 eighteen 18 "
          "nineteen 19 twent 20 thirt 30 forty 40 forti 40 fifty 50 fifti 50 sixty 60 sixti 60 seventy 70 seventi 70 "
          "eighty 80 eighti 80 ninet 90 hundred 100 thousand 1000 million 1000000 billion 1000000000",
    "de": "null 0 ein 1 erst 1 zwei 2 zwo 2 drei 3 dritt 3 vier 4 fünf 5 sechs 6 sieben 7 siebt 7 acht 8 neun 9 zehn 10 "
          "elf 11 zwölf 12 sechzehn 16 siebzehn 17 zwanzig 20 dreißig 30 dreissig 30 vierzig 40 fünfzig 50 sechzig 60 "
          "siebzig 70 achtzig 80 neunzig 90 hundert 100 tausend 1000 million 1000000 milliard 1000000000",
    "pt": "zero 0 um 1 uma 1 primeir 1 dois 2 duas 2 segund 2 três 3 tres 3 terceir 3 quatro 4 quart 4 cinco 5 quint 5 "
          "seis 6 sext 6 meia 6 sete 7 sétim 7 oito 8 oitav 8 nove 9 non 9 dez 10 décim 10 onze 11 doze 12 "
          "treze 13 quatorze 14 catorze 14 quinze 15 dezesseis 16 dezessete 17 dezoito 18 dezenove 19 vinte 20 trinta 30 quarenta 40 cinquenta 50 sessenta 60 setenta 70 "
          "oitenta 80 noventa 90 cem 100 cento 100 duzent 200 trezent 300 quatrocent 400 quinhent 500 seiscent 600 "
          "setecent 700 oitocent 800 novecent 900 mil 1000 milh 1000000 bilh 1000000000",
    "ru": "ноль 0 нул 0 один 1 одн 1 перв 1 два 2 две 2 дву 2 втор 2 три 3 тре 3 трё 3 четыр 4 четвер 4 четвёр 4 пят 5 шест 6 "
          "семь 7 семи 7 седьм 7 восем 8 восьм 8 девят 9 десят 10 одиннадцат 11 двенадцат 12 тринадцат 13 "
          "четырнадцат 14 пятнадцат 15 шестнадцат 16 семнадцат 17 восемнадцат 18 девятнадцат 19 двадцат 20 тридцат 30 "
          "сорок 40 сороков 40 пятьдесят 50 пятидесят 50 шестьдесят 60 шестидесят 60 семьдесят 70 семидесят 70 восемьдесят 80 "
          "восьмидесят 80 девяност 90 сто 100 ста 100 сот 100 двести 200 двухсот 200 триста 300 трёхсот 300 четыреста 400 "
          "пятьсот 500 шестьсот 600 семьсот 700 восемьсот 800 девятьсот 900 тысяч 1000 миллион 1000000 "
          "миллиард 1000000000",
    "zh": "零 0 〇 0 一 1 二 2 两 2 三 3 四 4 五 5 六 6 七 7 八 8 九 9 十 10 百 100 千 1000 万 10000 亿 100000000",
    "ja": "零 0 〇 0 ゼロ 0 一 1 二 2 三 3 四 4 五 5 六 6 七 7 八 8 九 9 十 10 百 100 千 1000 万 10000 億 100000000",
    "ko": "영 0 공 0 일 1 이 2 삼 3 사 4 오 5 육 6 륙 6 칠 7 팔 8 구 9 십 10 백 100 천 1000 만 10000 억 100000000 "
          "하나 1 한 1 첫 1 둘 2 두 2 셋 3 세 3 넷 4 네 4 다섯 5 여섯 6 일곱 7 여덟 8 아홉 9 열 10 스물 20 스무 20 서른 30 "
          "마흔 40 쉰 50 예순 60 일흔 70 여든 80 아흔 90"}
_ENDS = {"en": "(?:s|y|h|ths?|ies|(?<=ti)es|i?eths?)?", "de": "(?:e|s|en|em|er|es|s?te[nmrs]?|mal|fach)?",
         "pt": "(?:s|os?|as?|ão|ões)?", "ru": r"\w{0,3}"}
_AND = {"en": "and", "de": "und", "pt": "e"}
_NUMBER = re.compile(r"\d{1,3}(?:[.,]\d{3})+(?!\d)|\d+")


def _parts(text, language):
    """The values of the number words in the text, one after the other. "" is an "and", None is anything else."""
    names = _ONES[language].split()
    values = {name: int(value) for name, value in zip(names[::2], names[1::2])}
    name, joint = "|".join(sorted(values, key=len, reverse=True)), _AND.get(language)
    spaced = language in _ENDS
    whole = re.compile(f"(?:{name}{'|' + joint if joint else ''})+{_ENDS[language]}") if spaced else None
    for token in re.findall(rf"{_NUMBER.pattern}|[^\W\d]+|[^\w\s-]" if spaced else rf"{_NUMBER.pattern}|{name}|\S", text.lower()):
        if token[0].isdigit():
            yield re.sub(r"\D", "", token)
        elif token == joint:
            yield ""
        elif token in values or spaced and whole.fullmatch(token):
            yield from (values[part] for part in re.findall(name, token))
        else:
            yield None


def _numbers(text, language):
    """Every number the text can mean, in digits. "seventeen sixty seven" can be 17, 67 and 1767."""
    found, row, number, joined = set(), [], [], False  # row: numbers right after each other, number: the parts of one

    def close():
        if number:
            row.append(str(sum(number)))
            found.update("".join(row[at:]) for at in range(len(row)))
            number.clear()
    spaced = language in _ENDS
    for value in _parts(text, language):
        if not value and value != 0:
            joined = value == ""
            if not joined:
                close()
                row.clear()
            continue
        if isinstance(value, str):  # digits, of which 007 and 00 are not 7 and 0
            close()
            found.add(value)
            value = int(value)
        elif value in (100, 1000, 10**4, 10**6, 10**8, 10**9) or value == 10 and not spaced:
            if language == "de" and value == 100 and sum(part for part in number if part < 100) > 19:
                close()  # "sechsunddreißig hundertsechzehn" are 36 and 116, but "fünfzehnhundert" is 1500
            times = 0
            while number and number[-1] < value:
                times += number.pop()
            if times and value >= 1000:
                found.add(str(times))  # "5 million"
            value *= times or 1
        elif number and not (number[-1] and number[-1] % 10 ** len(str(value)) == 0 and (number[-1] > 10 or not spaced)
                             or language == "de" and number[-1] < 10 <= value and value % 10 == 0):
            close()
            if joined:
                row.clear()
        number.append(value)
        joined = False
    close()
    return found


def better(live, checked, language):
    """The text to show. The bigger model invents sentences for music and noise, repeats words, and sometimes answers in
    another language, so most letters must be the same as in the live text. When in doubt the live text stays."""
    if language == "zh":
        checked = _simplified(checked)
    old, new = _letters(live), _letters(checked)
    if re.fullmatch(r"(.+?)\1+", new) and not re.fullmatch(r"(.+?)\1+", old):
        return live  # everything twice
    for number in re.findall(r"\d+(?:[.,]\d{3})*", checked):
        number = re.sub(r"\D", "", number)
        if len(number.rstrip("0")) > 4 and number not in old:
            return live  # "eleven four and two six" as 11426. Real numbers this long are rare, except round ones
    changes = _changes(old, new)
    last = re.split(r"(?<=[.!?。！？])\s*(?=\w)", checked)[-1]
    ending = sum(char.isalnum() for char in last)
    if 0 < ending < len(new) and changes[-1 - ending] + ending == changes[-1]:
        # A last sentence of which the live text has nothing, like "Bye." for music or the start of the next sentence.
        checked, new, changes = checked.removesuffix(last).rstrip(), new[:-ending], changes[:-ending]
    if {re.sub(r"\D", "", number) for number in _NUMBER.findall(checked)} - _numbers(live, language):
        return live  # a number that nobody said
    # "seventy five" becomes "75": letters that turned into digits do not count at all.
    digits = max(0, sum(char.isdigit() for char in new) - sum(char.isdigit() for char in old))
    words = min(DIGIT * digits, max(digits, len(old) - len(new) + digits))
    changed, size = max(0, changes[-1] - words), max(len(old), len(new)) - words
    if not size:  # only a number, and a short word is none
        return checked if len(old) > DIGIT else live
    doubt = DOUBT if changed and size < SHORT and len(old) != len(new) else 0
    return checked if changed + doubt < DIFFERENT * size else live


def own_part(heard, before, line, after, language):
    """What the bigger model wrote for one sentence, when the sound also had some words from before and after it. The
    live text shows where that part is: each letter goes to the live letter it fits best."""
    new = [(char.lower(), at) for at, char in enumerate(heard) if char.isalnum()]
    first, own, last = ([char for char in text.lower() if char.isalnum()] for text in (before, line, after))
    old, start, end = first + own + last, len(first), len(first) + len(own)
    # Changes from the live text to the new one. Words around the sentence that are not in the sound cost nothing.
    table = [[max(0, at - start) for at in range(len(old) + 1)]]
    for char, _ in new:
        above, row = table[-1], [table[-1][0] + 1]
        for at, other in enumerate(old):
            row.append(min(above[at + 1] + 1, row[-1] + 1, above[at] + (char != other)))
        table.append(row)
    number, at = len(new), min(range(end, len(old) + 1), key=table[-1].__getitem__)
    low = high = 0
    while number:  # back along the cheapest way
        if at == end:
            high = max(high, number)
        if at == start and start:  # letters that only the new text has belong to the sentence before
            low = number
            break
        here = table[number][at]
        if at and here == table[number - 1][at - 1] + (new[number - 1][0] != old[at - 1]):
            number, at = number - 1, at - 1
        elif not at or here == table[number - 1][at] + 1:
            number -= 1
        else:
            at -= 1
    places = [new[number][1] if number < len(new) else len(heard) for number in (low, high)]
    if language in ("zh", "ja"):  # anywhere but in the middle of a number
        starts = [at for at in range(len(heard) + 1) if not re.fullmatch(r"\d\d", heard[max(0, at - 1):at + 1])]
    else:  # to the nearest start of a word
        starts = [0, *(match.end() for match in re.finditer(r"\s+", heard)), len(heard)]
    places = [min(starts, key=lambda start: abs(start - place)) for place in places]
    return heard[places[0]:places[1]].strip()


def hear_again(ears, line, language, alone=True, over=lambda: False):
    """The better text of a live.Line, its own one if the new one is not trusted, or "" if nothing was heard.
    alone: whether nobody else spoke right before or after it. over(): see SecondEars.hear."""
    sound = line.sound
    for _ in range(2):
        heard = ears.hear(sound, language, over)
        if not heard:
            return ""
        own = own_part(heard, line.before, line.text, line.after, language)
        text = better(line.text, own, language)
        if not alone and added(line.text, text, language):
            text = line.text  # the new word can be of somebody else
        if text != line.text or own == text or not line.after or line.tail <= TAIL:
            break
        # Now and then a model writes only the start of the next sentence and skips this one. So once more without it.
        sound = line.sound[:len(line.sound) - round((line.tail - TAIL) * RATE)]
    return text


def _simplified(text):
    """The model now and then writes traditional Chinese letters. Windows knows the simplified ones."""
    if sys.platform != "win32" or not text:
        return text
    changed = ctypes.create_unicode_buffer(len(text) * 2 + 1)
    simplify = ctypes.windll.kernel32.LCMapStringEx
    simplify.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_wchar_p,
                         ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t]
    done = simplify("zh-CN", 0x02000000, text, -1, changed, len(changed), None, None, 0)  # LCMAP_SIMPLIFIED_CHINESE
    return changed.value if done else text


# Everything below runs in the other process.

def _work(line, cancelled, kind):
    _step_back()
    threading.Thread(target=_end_with_lingua, daemon=True).start()
    hear = None

    def over():
        return cancelled.value >= number
    while True:
        try:
            number, (what, *rest) = line.recv()
        except (EOFError, OSError):
            return
        try:
            if what == "cards":
                answer = [name for name, *_ in _Whisper(*rest).cards]
            elif what == "hear":
                sound, language = rest
                answer = "" if over() else hear(np.ascontiguousarray(sound, np.float32), language, over)
            else:
                hear = _processor(*rest) if what == "processor" else _graphics(*rest)
                hear(np.zeros(RATE, np.float32), "en", over)  # builds the card's programs, or a sentence waits
                answer = ""
        except Unavailable as problem:
            answer = problem
        except Exception:
            answer = Unavailable(STOPPED[kind])
        line.send(answer)
        rest = sound = answer = None  # nothing that was said stays here


def _step_back():
    """A game comes first."""
    if sys.platform != "win32":
        os.nice(10)
        return
    # IDLE_PRIORITY_CLASS: only what a game leaves free. Without it a sentence just keeps its live words.
    ctypes.windll.kernel32.SetPriorityClass(ctypes.c_void_p(-1), 0x40)
    ctypes.windll.kernel32.SetErrorMode(0x8003)  # a crash shows no window and sends no report, which could hold sound
    try:
        ctypes.windll.gdi32.D3DKMTSetProcessSchedulingPriorityClass(ctypes.c_void_p(-1), 1)  # below normal on the card
    except AttributeError:
        pass


def _end_with_lingua():
    multiprocessing.parent_process().join()
    os.kill(os.getpid(), signal.SIGTERM)  # at once, even while the driver hangs


def _processor(files, threads, *_):
    import sherpa_onnx  # here, because the graphics card does not need it
    encoder, decoder, joiner, tokens = files
    model = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=encoder, decoder=decoder, joiner=joiner, tokens=tokens, num_threads=threads, model_type="nemo_transducer")

    def hear(sound, language, over):  # sherpa-onnx cannot stop halfway
        stream = model.create_stream()
        stream.accept_waveform(RATE, sound)
        model.decode_stream(stream)
        return stream.result.text.strip()
    return hear


def _graphics(files, _, library, card, needed):
    whisper = _Whisper(library)
    names = [name for name, *_ in whisper.cards]
    if card and card not in names:
        raise Unavailable(f"{card} is not in this PC any more. Choose another card.")
    _, number, device = whisper.cards[names.index(card) if card else 0]
    whisper.open(files[0], number, device, needed)
    return whisper.hear


_int, _float, _bool, _pointer, _size = ctypes.c_int, ctypes.c_float, ctypes.c_bool, ctypes.c_void_p, ctypes.c_size_t
LOG = ctypes.CFUNCTYPE(None, _int, ctypes.c_char_p, _pointer)
ABORT = ctypes.CFUNCTYPE(_bool, _pointer)


# These are in whisper.h and ggml-backend.h of whisper.cpp 1.9.6, field by field. The build pins that version.
class _Card(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("description", ctypes.c_char_p), ("memory_free", _size),
                ("memory_total", _size), ("type", _int), ("device_id", ctypes.c_char_p), ("caps", _bool * 5)]


class _Context(ctypes.Structure):
    _fields_ = [("use_gpu", _bool), ("flash_attn", _bool), ("gpu_device", _int), ("dtw_token_timestamps", _bool),
                ("dtw_aheads_preset", _int), ("dtw_n_top", _int), ("n_heads", _size), ("heads", _pointer),
                ("dtw_mem_size", _size)]


class _Vad(ctypes.Structure):
    _fields_ = [("threshold", _float), ("min_speech_duration_ms", _int), ("min_silence_duration_ms", _int),
                ("max_speech_duration_s", _float), ("speech_pad_ms", _int), ("samples_overlap", _float)]


class _Full(ctypes.Structure):
    _fields_ = [
        ("strategy", _int), ("n_threads", _int), ("n_max_text_ctx", _int), ("offset_ms", _int), ("duration_ms", _int),
        *((name, _bool) for name in ("translate", "no_context", "no_timestamps", "single_segment", "print_special",
                                     "print_progress", "print_realtime", "print_timestamps", "token_timestamps")),
        ("thold_pt", _float), ("thold_ptsum", _float), ("max_len", _int), ("split_on_word", _bool),
        ("max_tokens", _int), ("debug_mode", _bool), ("audio_ctx", _int), ("tdrz_enable", _bool),
        ("suppress_regex", ctypes.c_char_p), ("initial_prompt", ctypes.c_char_p), ("carry_initial_prompt", _bool),
        ("prompt_tokens", _pointer), ("prompt_n_tokens", _int), ("language", ctypes.c_char_p),
        ("detect_language", _bool), ("suppress_blank", _bool), ("suppress_nst", _bool),
        *((name, _float) for name in ("temperature", "max_initial_ts", "length_penalty", "temperature_inc",
                                      "entropy_thold", "logprob_thold", "no_speech_thold")),
        ("best_of", _int), ("beam_size", _int), ("patience", _float),
        ("new_segment_callback", _pointer), ("new_segment_data", _pointer), ("progress_callback", _pointer),
        ("progress_data", _pointer), ("encoder_begin_callback", _pointer), ("encoder_begin_data", _pointer),
        ("abort_callback", ABORT), ("abort_data", _pointer), ("logits_filter_callback", _pointer),
        ("logits_filter_data", _pointer), ("grammar_rules", _pointer), ("n_grammar_rules", _size),
        ("i_start_rule", _size), ("grammar_penalty", _float), ("vad", _bool), ("vad_model_path", ctypes.c_char_p),
        ("vad_params", _Vad)]


class _Whisper:
    """whisper.cpp with Vulkan. cards: (name, its number for whisper.cpp, device), dedicated cards first."""

    def __init__(self, library):
        library = Path(library)
        if not library.is_file():
            raise Unavailable(NO_FILES)
        windows = sys.platform == "win32"
        try:
            ctypes.CDLL("vulkan-1.dll" if windows else "libvulkan.so.1")
        except OSError as exc:
            raise Unavailable(NO_CARD) from exc
        if hasattr(sys, "_MEIPASS") and windows:
            self._folder = os.add_dll_directory(sys._MEIPASS)  # Microsoft's runtime is there
        try:
            self._lib = ctypes.CDLL(str(library))
            devices = ctypes.CDLL(str(library.with_name("ggml-whisper.dll"))) if windows else self._lib
            base = ctypes.CDLL(str(library.with_name("ggml-base-whisper.dll"))) if windows else self._lib
        except OSError as exc:
            raise Unavailable(NO_FILES) from exc
        self._declare(devices, base)
        self._quiet = LOG(lambda *_: None)
        self._base.ggml_log_set(self._quiet, None)
        self._lib.whisper_log_set(self._quiet, None)
        found = []
        for index in range(devices.ggml_backend_dev_count()):
            device = devices.ggml_backend_dev_get(index)
            card = self._look(device)
            if card.type in (1, 2):  # a dedicated card, or one built into the processor
                name = card.description.decode("utf-8", "replace")
                found.append((card.type, len(found), name, card.device_id, device))
        if not found:
            raise Unavailable(NO_CARD)
        names = [name for _, _, name, *_ in found]
        # Cards of the same name show their address on the board, so a saved name never means another card than before.
        # shortcut: a driver without addresses gets their numbers, until one with two such cards shows up
        self.cards = [(name if names.count(name) == 1 else f"{name} ({address.decode() if address else number + 1})",
                       number, device) for _, number, name, address, device in sorted(found)]

    def _declare(self, devices, base):
        lib, self._base = self._lib, base
        for owner, name, result, *arguments in (
                (base, "ggml_log_set", None, LOG, _pointer),
                (devices, "ggml_backend_dev_count", _size),
                (devices, "ggml_backend_dev_get", _pointer, _size),
                (base, "ggml_backend_dev_get_props", None, _pointer, ctypes.POINTER(_Card)),
                (base, "ggml_backend_dev_init", _pointer, _pointer, ctypes.c_char_p),
                (base, "ggml_backend_free", None, _pointer),
                (lib, "whisper_log_set", None, LOG, _pointer),
                (lib, "whisper_context_default_params", _Context),
                (lib, "whisper_full_default_params", _Full, _int),
                (lib, "whisper_init_from_file_with_params_no_state", _pointer, ctypes.c_char_p, _Context),
                (lib, "whisper_init_state", _pointer, _pointer),
                (lib, "whisper_free_state", None, _pointer),
                (lib, "whisper_full_with_state", _int, _pointer, _pointer, _Full, _pointer, _int),
                (lib, "whisper_full_n_segments_from_state", _int, _pointer),
                (lib, "whisper_full_get_segment_text_from_state", ctypes.c_char_p, _pointer, _int)):
            function = getattr(owner, name)
            function.restype, function.argtypes = result, arguments

    def _look(self, device):
        card = _Card()
        self._base.ggml_backend_dev_get_props(device, ctypes.byref(card))
        return card

    def open(self, model, number, device, needed):
        self._device = device
        self._check(needed)
        # Without this whisper.cpp would quietly go on without the card, many times slower.
        card = self._base.ggml_backend_dev_init(device, None)
        if not card:
            raise Unavailable(STOPPED["graphics"])
        self._base.ggml_backend_free(card)
        settings = self._lib.whisper_context_default_params()
        settings.use_gpu, settings.gpu_device = True, number
        self._model = self._lib.whisper_init_from_file_with_params_no_state(model.encode(), settings)
        if not self._model:
            self._check(needed)
            raise Unavailable(STOPPED["graphics"])

    def _check(self, needed):
        if self._look(self._device).memory_free < needed:
            raise Unavailable(FULL)

    def hear(self, sound, language, over):
        how = self._lib.whisper_full_default_params(0)
        how.language, how.n_threads, how.abort_callback = language.encode(), 2, ABORT(lambda _: over())
        how.print_progress = how.print_timestamps = False
        how.no_context = how.no_timestamps = how.single_segment = True
        how.temperature_inc = 0  # no new tries when it is unsure: they take twice as long, and better() decides
        # The state holds the sound and the text, also after the answer. So each sentence gets a new one, which costs
        # 0.15 seconds. While nobody talks its memory belongs to the game.
        state = self._lib.whisper_init_state(self._model)
        if not state:
            self._check(WORKSPACE)
            raise Unavailable(STOPPED["graphics"])
        try:
            failed = self._lib.whisper_full_with_state(self._model, state, how, sound.ctypes.data, len(sound))
            text = b"".join(self._lib.whisper_full_get_segment_text_from_state(state, at)
                            for at in range(self._lib.whisper_full_n_segments_from_state(state)))
        finally:
            self._lib.whisper_free_state(state)
        if over():
            return ""
        if failed:
            raise Unavailable(STOPPED["graphics"])
        return text.decode("utf-8", "ignore").strip()
