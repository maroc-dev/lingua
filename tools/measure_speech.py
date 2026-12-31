"""How fast speech recognition keeps up with someone talking. Prints one line per case.

pip install sherpa-onnx==2.0.4, then: python tools/measure_speech.py [folder for the models]
Sound is fed in small pieces as if it were live. "Busy" is the share of real time spent calculating, so it must stay
well below 100%.
"""
import statistics
import sys
import tempfile
import time
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

RATE = 16000
LIVE = {"80 ms": "80ms-int8", "160 ms": "160ms-int8", "560 ms": "560ms-int8"}
FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")


def speech():
    """The test sentence five times with pauses."""
    with wave.open(str(Path(__file__).parents[1] / "tests" / "data" / "en.wav")) as file:
        said = np.frombuffer(file.readframes(-1), "<i2").astype(np.float32) / 32768
    return np.concatenate([part for _ in range(5) for part in (said, np.zeros(RATE * 7 // 10, np.float32))])


def whisper(folder):
    from faster_whisper import WhisperModel, download_model
    path = download_model("base", output_dir=str(folder / "base"))
    sound = speech()[:RATE * 5]
    for threads in (2, 4):
        model = WhisperModel(path, device="cpu", compute_type="int8", cpu_threads=threads)
        encode = model.encode
        for seconds in (30, 15, 10):
            model.encode = lambda features, frames=seconds * 100: encode(features[..., :frames])
            took = []
            for _ in range(5):
                started = time.perf_counter()
                text = "".join(part.text for part in model.transcribe(sound, language="en", beam_size=1)[0])
                took.append(time.perf_counter() - started)
            print(f"Whisper Base, {threads} threads, {seconds} s window: {statistics.median(took) * 1000:.0f} ms for 5 s of speech."
                  f"{text}", flush=True)


def live(folder):
    import psutil
    import sherpa_onnx
    sound = speech()
    for name, kind in LIVE.items():
        path = folder / kind
        for threads in (1, 2, 4):
            recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
                tokens=str(path / FILES[3]), encoder=str(path / FILES[0]), decoder=str(path / FILES[1]),
                joiner=str(path / FILES[2]), num_threads=threads, decoding_method="greedy_search")
            stream, steps, shown, last = recognizer.create_stream(), [], [], ""
            stream.set_option("language", "en")
            for start in range(0, len(sound), RATE // 10):
                stream.accept_waveform(RATE, sound[start:start + RATE // 10])
                while recognizer.is_ready(stream):
                    began = time.perf_counter()
                    recognizer.decode_stream(stream)
                    steps.append(time.perf_counter() - began)
                if (text := recognizer.get_result(stream)) != last:
                    shown.append(f"{(start + RATE // 10) / RATE:.1f}:{text[len(last):]}")
                    last = text
            print(f"Live {name}, {threads} threads: busy {sum(steps) / (len(sound) / RATE) * 100:.0f}%, one step "
                  f"{statistics.median(steps) * 1000:.0f} ms, slowest {max(steps) * 1000:.0f} ms, "
                  f"{psutil.Process().memory_info().rss / 1e6:.0f} MB. {' |'.join(shown[:12])}", flush=True)
            del stream, recognizer


def fetch(job):
    folder, kind, name = job
    target = folder / kind / name
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        urllib.request.urlretrieve("https://huggingface.co/csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-"
                                   f"{kind}-2026-06-11/resolve/main/{name}", target)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    models = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp())
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch, [(models, kind, name) for kind in LIVE.values() for name in FILES]))
    whisper(models)
    live(models)
