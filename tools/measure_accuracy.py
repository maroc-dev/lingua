"""How many words speech recognition gets wrong in one language. Uses 20 clips of the FLEURS test recordings (CC BY 4.0).

pip install sherpa-onnx==2.0.4 faster-whisper==1.2.1 soundfile, then: python tools/measure_accuracy.py ja
Prints the error rate and the share of real time spent calculating. Chinese, Japanese and Korean count characters.

With requirements.txt installed and the models downloaded in Lingua, python tools/measure_accuracy.py ja graphics (or
processor) runs the clips through Lingua itself, one by one and joined without a pause, and hears each sentence again.
A last word tiny does it with TinyASR instead of Nemotron Live.
"""
import csv
import io
import re
import statistics
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

import numpy as np

FLEURS = "https://huggingface.co/datasets/google/fleurs/resolve/main/data"
CLIPS = {"en": "en_us", "zh": "cmn_hans_cn", "ja": "ja_jp", "ko": "ko_kr", "ru": "ru_ru", "pt": "pt_br", "de": "de_de"}
FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")
RATE = 16000


def clips(language, count=20):
    import soundfile
    base = f"{FLEURS}/{CLIPS[language]}"
    with urllib.request.urlopen(f"{base}/dev.tsv") as page:
        rows = csv.reader(io.StringIO(page.read().decode()), delimiter="\t", quoting=csv.QUOTE_NONE)
        texts = {row[1]: row[2] for row in rows}
    found = []
    with urllib.request.urlopen(f"{base}/audio/dev.tar.gz") as page, tarfile.open(fileobj=page, mode="r|gz") as archive:
        for member in archive:
            name = member.name.rsplit("/", 1)[-1]
            if member.isfile() and name in texts:
                sound, rate = soundfile.read(io.BytesIO(archive.extractfile(member).read()), dtype="float32")
                assert rate == RATE
                found.append((texts[name], sound))
                if len(found) == count:
                    return found
    return found


def words(text, language):
    text = re.sub(r"[^\w\s]", "", re.sub(r"<[\w-]+>", "", text).lower().replace("-", " ").replace("ё", "е"))
    return list(text.replace(" ", "")) if language in ("zh", "ja", "ko") else text.split()


def wrong(expected, heard):
    row = list(range(len(heard) + 1))
    for i, one in enumerate(expected, 1):
        new = [i]
        for j, other in enumerate(heard, 1):
            new.append(min(row[j] + 1, new[-1] + 1, row[j - 1] + (one != other)))
        row = new
    return row[-1]


def report(name, language, found, listen):
    errors = total = 0
    busy, seconds, shown = 0, 0, ""
    for text, sound in found:
        began = time.perf_counter()
        heard = listen(sound)
        busy += time.perf_counter() - began
        seconds += len(sound) / RATE
        expected = words(text, language)
        errors += wrong(expected, words(heard, language))
        total += len(expected)
        shown = shown or heard
    print(f"RESULT {language} {name}: {errors / total * 100:.1f}% wrong, busy {busy / seconds * 100:.0f}% | {shown}", flush=True)


def trimmed(sound):
    """Without the silence at both ends, so joined clips leave no pause."""
    loud = np.sqrt(np.square(sound[:len(sound) // 320 * 320].reshape(-1, 320)).mean(axis=1))
    said = np.flatnonzero(loud > loud.max() * 0.03) * 320
    return sound[max(0, said[0] - 800):said[-1] + 1120]


def again(language, kind, model="live"):
    sys.path.insert(0, str(Path(__file__).parents[1]))
    from itertools import count
    from lingua import live, second, tiny
    speech, ears = (tiny.TinySpeech if model == "tiny" else live.LiveSpeech)(), second.SecondEars(kind)
    pack = speech.load(language)  # noqa: F841, TinyASR keeps it only as long as somebody has it
    ears.load()
    found, took = clips(language), []

    def listen(sound):
        lines = []
        listener = live.Listener(speech, language, count(1), lambda line: lines.append(line) if line.final else None)
        for at in range(0, len(sound), RATE // 10):
            listener.hear(sound[at:at + RATE // 10], at / RATE)
        listener.pause()
        checked = []
        for line in lines:
            began = time.perf_counter()
            checked.append(line.sound is not None and second.hear_again(ears, line, language) or line.text)
            took.append(time.perf_counter() - began)
        return [" ".join(line.text for line in lines), " ".join(checked)]
    joined = [(" ".join(text for text, _ in found), np.concatenate([trimmed(sound) for _, sound in found]))]
    for name, part in (("one by one", found), ("joined", joined)):
        pairs = [(words(text, language), listen(sound)) for text, sound in part]
        total = sum(len(expected) for expected, _ in pairs)
        live_wrong, new_wrong = (sum(wrong(expected, words(texts[number], language)) for expected, texts in pairs)
                                 for number in (0, 1))
        print(f"RESULT {language} {kind} {name}: live {live_wrong / total * 100:.1f}% wrong, after the second hearing "
              f"{new_wrong / total * 100:.1f}%", flush=True)
    print(f"RESULT {language} {kind}: {statistics.median(took):.1f} s for a sentence, slowest {max(took):.1f} s {ears.problem}")
    ears.close()


def main(language):
    import sherpa_onnx
    from faster_whisper import WhisperModel
    found = clips(language)
    print(f"{len(found)} clips, {statistics.mean(len(sound) for _, sound in found) / RATE:.1f} s each")
    for size in ("base", "small"):
        model = WhisperModel(size, device="cpu", compute_type="int8", cpu_threads=4)
        encode = model.encode

        def listen(sound, piece, window):
            model.encode = lambda features: encode(features[..., :window * 100])
            heard, step = [], int(piece * RATE)
            for start in range(0, len(sound), step):
                if len(sound) - start < RATE // 2 and start:
                    break
                parts = model.transcribe(sound[start:start + step], language=language, beam_size=1, temperature=0.0,
                                         condition_on_previous_text=False)[0]
                heard.append(" ".join(part.text.strip() for part in parts))
            return " ".join(heard)
        for piece, window in ((2.5, 30), (2.5, 15), (6, 30), (6, 15), (6, 10)):
            if size == "base" or piece == 6:
                report(f"Whisper {size}, {piece} s pieces, {window} s window", language, found,
                       lambda sound: listen(sound, piece, window))
    for kind in ("80ms-int8", "160ms-int8", "560ms-int8"):
        path = Path("models") / kind
        path.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            if not (path / name).exists():
                urllib.request.urlretrieve("https://huggingface.co/csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-"
                                           f"{kind}-2026-06-11/resolve/main/{name}", path / name)
        recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(path / FILES[3]), encoder=str(path / FILES[0]), decoder=str(path / FILES[1]),
            joiner=str(path / FILES[2]), num_threads=4, decoding_method="greedy_search")

        def live(sound):
            stream = recognizer.create_stream()
            stream.set_option("language", language)
            sound = np.concatenate([sound, np.zeros(RATE * 6 // 5, np.float32)])
            for start in range(0, len(sound), RATE // 10):
                stream.accept_waveform(RATE, sound[start:start + RATE // 10])
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)
            return recognizer.get_result(stream)
        report(f"Live {kind}", language, found, live)


if __name__ == "__main__":
    again(*sys.argv[1:]) if len(sys.argv) > 2 else main(sys.argv[1])
