"""Official CTranslate2 with and without Intel's MKL, and Lingua's own build of it: the same texts, and how fast? Prints a
Markdown table.

python tools/measure_ctranslate2.py [folder with Lingua's own build, installed there with pip install --target]
Processor time counts for 0.15 s longer than the work, because threads that wait for more go on calculating nothing.
CTranslate2 alone uses MKL only on Intel processors.
"""
import json
import os
import platform
import statistics
import subprocess
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXTS = ("We need to leave before the storm gets here.", "Where did you put the keys to the car?",
         "I never thought it would end like this.", "Open the door and don't look back!")
MODELS = {"base": "", "small": "", "fugumt-en-ja": "ja", "opus-en-de": "de", "m2m100": "ja"}
SECONDS, ROUNDS = 3, 2  # for each model in each round
CASES = {"Official, MKL": {"CT2_USE_MKL": "1"}, "Official, no MKL": {"CT2_USE_MKL": "0"}}
OWN = {"Own": {}, "Own, threads wait actively": {"OMP_WAIT_POLICY": "active"}}


def child(threads):
    from loguru import logger
    logger.remove()
    from lingua import engine, models
    from voxgo.asr.whisper_engine import WhisperConfig
    with wave.open(str(ROOT / "tests" / "data" / "en.wav")) as file:
        rate, sound = file.getframerate(), file.readframes(-1)
    result = {}
    for key, target in MODELS.items():
        if target:
            translator = engine.Translator(threads)
            calls = [lambda text=text: translator.translate(text, "en", target, key) for text in TEXTS]
        else:
            speech = engine.SharedRecognizer(WhisperConfig(model_size=key, active_model_size=key, beam_size=1, language="en",
                                                           source_language="en", model_dir=str(models.models_dir()), cpu_threads=threads))
            speech.load()
            calls = [lambda: speech.transcribe_audio_bytes_with_language(sound, rate, language_override="en").text]
        said, times, end = [call() for call in calls], [], time.perf_counter() + SECONDS
        while time.perf_counter() < end or len(times) < len(calls):
            began, busy = time.perf_counter(), time.process_time()
            calls[len(times) % len(calls)]()
            took = time.perf_counter() - began
            time.sleep(0.15)
            times.append((took, time.process_time() - busy))
        result[key] = said, times
    print(json.dumps(result))


def processor():
    if sys.platform == "win32":
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            return winreg.QueryValueEx(key, "ProcessorNameString")[0]
    lines = Path("/proc/cpuinfo").read_text().split("\n") if sys.platform == "linux" else ()
    return next((line.split(": ")[1] for line in lines if line.startswith("model name")), platform.processor())


def main(own):
    from lingua import models
    for key in MODELS:
        models.download(key)
    cases = CASES | ({name: {**case, "PYTHONPATH": str(Path(own).resolve())} for name, case in OWN.items()} if own else {})
    print(f"{processor()}, {os.cpu_count()} threads. Milliseconds for one sentence, and of processor time.\n")
    print("| | Threads |", " | ".join(MODELS), "|\n|---|---|" + "---|" * len(MODELS))
    right = None
    for threads in (1, 2):
        found = {name: [] for name in cases}
        for _ in range(ROUNDS):  # in turns, so other work on the computer hits all of them
            for name, case in cases.items():
                path = os.pathsep.join(filter(None, (case.get("PYTHONPATH"), str(ROOT), os.environ.get("PYTHONPATH"))))
                output = subprocess.run([sys.executable, __file__, "--child", str(threads)], cwd=ROOT, check=True,
                                        stdout=subprocess.PIPE, env={**os.environ, **case, "PYTHONPATH": path}).stdout
                found[name].append(json.loads(output.decode().splitlines()[-1]))
        for name, rounds in found.items():
            cells = []
            for key in MODELS:
                times = [pair for part in rounds for pair in part[key][1]]
                cells.append(" / ".join(f"{statistics.median(kind) * 1000:.0f}" for kind in zip(*times)))
            print(f"| {name} | {threads} |", " | ".join(cells), "|", flush=True)
            said = {key: rounds[0][key][0] for key in MODELS}
            right = right or said
            for key in MODELS:
                for text, other in zip(right[key], said[key]):
                    if text != other:
                        print(f"{name} says in {key}: {other!r}, not {text!r}", file=sys.stderr, flush=True)
    print("\n" + "\n".join(f"{key}: {' | '.join(texts)}" for key, texts in right.items()))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    if sys.argv[1:2] == ["--child"]:
        child(int(sys.argv[2]))
    else:
        sys.path.insert(0, str(ROOT))
        main(sys.argv[1] if len(sys.argv) > 1 else "")
