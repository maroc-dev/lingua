"""How many frames a game loses while Lingua listens, shows words and translates. Prints a Markdown table.

python tools/measure_game.py [folder that keeps the downloaded models] [--speech 1] [--translation 1]
The game is a process of its own that draws nothing: every frame is the same work on several threads, as fast as they go.
Lingua is the real app with the real models. Only the recording is replaced, by joined clips of the FLEURS test recordings
(CC BY 4.0). While the game plays alone, Lingua is stopped in its tracks, so both are measured in turns within seconds.
"""
import argparse
import ctypes
import faulthandler
import hashlib
import itertools
import os
import platform
import random
import statistics
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np
import psutil

ROOT = Path(__file__).resolve().parent.parent
FLEURS = "https://huggingface.co/datasets/google/fleurs/resolve/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us/audio/dev.tar.gz"
MODELS = "live", "fugumt-en-ja", "dictionary-en", "dictionary-ja"
SECONDS = 6  # of each turn. Windows lifts a thread that waited 4 s for a processor above the game, and that must be in it
START, STOP = 2, 0.6  # seconds that do not count, while Lingua begins and ends
TURNS, LATEST = 4, 120  # of the game alone at least, and seconds after which it is over even when the numbers still jump
BUDGET = 3, 5  # percent of the average frames and of the slowest one percent


def play(threads):
    """The game. Prints when each frame was finished, until its input closes."""
    table = np.arange(2 << 20, dtype=np.float32)  # bigger than the cache of one core, like the world of a game
    places = np.random.default_rng(1).integers(0, len(table), 30000)

    def piece(out=np.empty(len(places), np.float32)):  # both parts let the other threads run
        hashlib.pbkdf2_hmac("sha256", b"game", b"frame", 1500)
        table.take(places, out=out, mode="clip")
    took = []
    for _ in range(300):
        began = time.perf_counter()
        piece()
        took.append(time.perf_counter() - began)
    each = statistics.median(took)
    alone, together = max(1, round(0.001 / each)), max(threads, round(0.009 * threads / each))
    begin, done, todo = threading.Semaphore(0), threading.Semaphore(0), iter(())

    def work(out):
        while next(todo, together) < together:
            piece(out)

    def helper():
        out = np.empty(len(places), np.float32)
        while True:
            begin.acquire()
            work(out)
            done.release()
    for _ in range(threads - 1):
        threading.Thread(target=helper, daemon=True).start()
    over, own = threading.Event(), np.empty(len(places), np.float32)
    threading.Thread(target=lambda: (sys.stdin.read(), over.set()), daemon=True).start()
    print("ready", flush=True)
    while not over.is_set():
        for _ in range(alone):  # what a game does on one thread only
            piece(own)
        todo = itertools.count()
        begin.release(threads - 1)
        work(own)
        for _ in range(threads - 1):
            done.acquire()
        print(time.perf_counter(), flush=True)


def listen(speech, translation):
    """Lingua. Each line it reads says how many sources to start and whether they talk."""
    faulthandler.enable()
    if sys.platform == "win32":  # Qt brings these from 2020, and the speech engine crashes on them. The installer does the same.
        for name in ("msvcp140.dll", "msvcp140_1.dll"):
            ctypes.WinDLL(str(Path(os.environ["SystemRoot"]) / "System32" / name))
    import soxr
    from loguru import logger
    from PyQt5.QtCore import QObject, Qt, pyqtSignal
    from PyQt5.QtWidgets import QApplication

    from lingua import app, engine, settings
    from lingua.paths import data_dir
    from voxgo.audio.capture import SystemAudioCapture

    logger.remove()
    logger.add(sys.stderr, level="WARNING")
    said = soxr.resample(np.load(data_dir() / "measure-speech.npy"), engine.RATE, 44100)
    said = (np.clip(said, -1, 1) * 32767).astype("<i2")
    quiet = np.zeros(4410, "<i2").tobytes()

    class Clip(SystemAudioCapture):
        talks, begins = False, itertools.count(0, 7)  # each source starts at another second of the clip

        def start(self):
            self._running = True
            threading.Thread(target=self._play, args=(next(self.begins) * 44100,), daemon=True).start()

        def _play(self, at):
            due = time.monotonic()
            while self._running:
                due = max(due + 0.1, time.monotonic() - 0.5)  # what would have come while Lingua stood still is gone
                time.sleep(max(0, due - time.monotonic()))
                at = at % (len(said) - 4410)
                self._enqueue_audio_block(said[at:at + 4410].tobytes() if self.talks else quiet)
                at += 4410

        def health_error(self):
            return None
    engine.ProcessAudioCapture = Clip
    sources = [settings.Source(f"App {n}", f"C:/measure/{n}.exe", place=settings.Place(y=0.8 - 0.2 * n)) for n in range(4)]
    chosen = settings.Settings(ready=True, sources=sources, **{
        name: value for name, value in (("speech_threads", speech), ("translation_threads", translation)) if value})
    settings.load, settings.save = lambda: chosen, lambda _: None  # never the real ones
    qt = QApplication(["measure"])
    qt.setQuitOnLastWindowClosed(False)
    app.apply_game_friendly_process_priority()
    if sys.platform != "win32":
        os.nice(10)  # stands in for the lower priority that Lingua only gets on Windows
    lingua, shown = app.App(qt), {}

    def heard(subtitle):
        before = shown.get(subtitle.line, ("", ""))
        shown[subtitle.line] = subtitle.original, subtitle.translated
        if before != shown[subtitle.line]:
            kind = "words" if subtitle.original != before[0] else "translation"
            print("shown", kind, time.perf_counter(), subtitle.delay, flush=True)
    lingua.engine.subtitle.connect(heard)
    lingua.engine.status.connect(lambda _, state, message: state == engine.FAILED and print("failed", message, flush=True))

    def change(line):
        count, Clip.talks = int(line.split()[0]), line.split()[1] == "talk"
        for source in sources:
            lingua.engine.stop(source.id)
        for source in sources[:count]:
            lingua.start_source(source)

    class Orders(QObject):
        came = pyqtSignal(str)
    orders = Orders()
    orders.came.connect(change, Qt.QueuedConnection)
    lingua.engine.recognizer.load()
    lingua.engine.translator.translate("Hello.", "en", "ja")
    threading.Thread(target=lambda: ([orders.came.emit(line) for line in sys.stdin], os._exit(0)), daemon=True).start()
    print("ready", flush=True)
    qt.exec_()


def prepare(folder):
    from lingua import models
    for key in MODELS:
        models.download(key)
    if (folder / "measure-speech.npy").exists():
        return
    clips = []
    with urllib.request.urlopen(FLEURS) as page, tarfile.open(fileobj=page, mode="r|gz") as archive:
        for member in archive:
            if member.isfile():
                file = archive.extractfile(member).read()
                assert file[20:22] == b"\x03\x00" and file[24:28] == (16000).to_bytes(4, "little"), "not float at 16 kHz"
                start = file.index(b"data") + 8
                clip = np.frombuffer(file[start:start + (len(file) - start) // 4 * 4], "<f4")
                loud = np.nonzero(np.abs(clip) > np.abs(clip).max() * 0.1)[0]
                clips.append(clip[loud[0]:loud[-1] + 800])  # without the silence around it, so nobody ever pauses
                if len(clips) == 12:
                    break
    np.save(folder / "measure-speech.npy", np.concatenate(clips))


def child(*arguments):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")])}
    process = subprocess.Popen([sys.executable, __file__, *map(str, arguments)], cwd=ROOT, env=env, text=True,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    first = process.stdout.readline().strip()
    if first != "ready":
        sys.exit(f"{arguments[1]} did not start: {first or process.wait()}")
    return process


def speed(turns):
    """Average frames per second, those of the slowest one percent, and the longest frame in ms."""
    frames = np.sort(np.concatenate(turns))
    return 1 / frames.mean(), 1 / frames[-max(1, len(frames) // 100):].mean(), frames[-1] * 1000


def lost(alone, other):
    return [100 * (1 - after / before) for before, after in zip(speed(alone)[:2], speed(other)[:2])]


def spread(alone):
    """What two runs of the game alone differ by: 95 of 100 ways to halve its turns stay below this."""
    halves = []
    for _ in range(200):
        mixed = random.sample(alone, len(alone))
        halves.append(np.abs(lost(mixed[::2], mixed[1::2])))
    return np.percentile(halves, 95, axis=0)


class Lingua:
    def __init__(self, speech, translation):
        self.process, self.shown = child("--role", "listen", "--speech", speech, "--translation", translation), []
        self.usage = psutil.Process(self.process.pid)
        threading.Thread(target=self._read, daemon=True).start()
        self.usage.suspend()

    def _read(self):
        for line in self.process.stdout:
            what, *rest = line.split()
            if what != "shown":
                print(line, file=sys.stderr, flush=True)
                os._exit(1)
            self.shown.append((rest[0], float(rest[1]), float(rest[2])))

    def order(self, count, talks):
        self.process.stdin.write(f"{count} {'talk' if talks else 'silent'}\n")
        self.process.stdin.flush()

    def turn(self, case, result):
        """One turn of this case. Adds what it used, and returns when it began and ended."""
        self.usage.resume()
        self.order(*case)
        time.sleep(START)
        before, began = self.usage.cpu_times(), time.perf_counter()
        time.sleep(SECONDS)
        after, ended = self.usage.cpu_times(), time.perf_counter()
        result["cores"].append((after.user + after.system - before.user - before.system) / (ended - began))
        result["memory"].append(self.usage.memory_info().rss / 1e6)
        self.order(0, False)
        time.sleep(STOP)
        self.usage.suspend()
        for kind, at, delay in self.shown:
            if began <= at < ended:
                result[kind].append(delay)
        self.shown.clear()
        return began, ended


def measure(game_threads, cases, lingua):
    game = child("--role", "play", "--threads", game_threads)
    ended, alone, results = [], [], {case: {"at": [], "cores": [], "memory": [], "words": [], "translation": []} for case in cases}
    reader = threading.Thread(target=lambda: ended.extend(map(float, game.stdout)))
    reader.start()
    until = time.monotonic() + LATEST

    def cut(turns):
        times = np.array(ended)
        return [np.diff(times[(times >= began) & (times < end)]) for began, end in turns]

    def settled():
        return (spread(cut(alone)) < np.array(BUDGET) / 2).all()
    time.sleep(2)  # the processor gets warm and slower
    while len(alone) < TURNS or time.monotonic() < until and not settled():
        for case in cases if len(alone) // len(cases) % 2 else cases[::-1]:
            began = time.perf_counter()
            time.sleep(SECONDS)
            alone.append((began, time.perf_counter()))
            results[case]["at"].append(lingua.turn(case, results[case]))
    game.stdin.close()
    reader.join()
    game.wait()
    for result in results.values():
        result["frames"] = cut(result["at"])
    return cut(alone), results


def name(count, talks):
    return "1 source, silent" if not talks else "1 source that talks" if count == 1 else f"{count} sources that talk"


def after(result):
    return " / ".join(f"{statistics.median(result[kind]):.2f} s" if result[kind] else "none" for kind in ("words", "translation"))


def main(options):
    processors = len(psutil.Process().cpu_affinity())  # fewer than the PC has, when started with less
    talking = [(count, True) for count in range(1, options.sources + 1)]
    games = {f"needs all {processors} threads": (processors, [(1, False), *talking]),
             f"needs {processors // 2} of {processors} threads": (max(1, processors // 2), talking[:2][-1:])}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        folder = Path(options.folder or temporary).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        os.environ["LINGUA_DATA"] = str(folder)
        sys.path.insert(0, str(ROOT))
        prepare(folder)
        lingua = Lingua(options.speech, options.translation)
        threads = f"{options.speech or 'default'} for speech, {options.translation or 'default'} for translation"
        print(f"{platform.system()}, Python {platform.python_version()}, {processors} logical processors. "
              f"Threads of Lingua: {threads}. Turns of {SECONDS} s.", flush=True)
        for title, (threads, cases) in games.items():
            alone, results = measure(threads, cases, lingua)
            noise, own = spread(alone), speed(alone)
            print(f"\nA game that {title}. Alone: {own[0]:.1f} frames per second, slowest 1%: {own[1]:.1f}, longest frame "
                  f"{own[2]:.0f} ms. Two halves of its {len(alone)} runs alone differ by up to {noise[0]:.1f}% and {noise[1]:.1f}%.\n\n"
                  "| Lingua | Average frames | Slowest 1% | Longest frame | Processor | Memory | Words / translation after |\n"
                  "|---|---|---|---|---|---|---|")
            for case, result in results.items():
                now = speed(result["frames"])
                parts = [f"{new:.1f} ({-loss:+.1f}%{', noise' if abs(loss) <= most else ', over budget' if loss > budget else ''})"
                         for new, loss, most, budget in zip(now, lost(alone, result["frames"]), noise, BUDGET)]
                print(f"| {name(*case)} | {' | '.join(parts)} | {now[2]:.0f} ms | {statistics.mean(result['cores']):.2f} cores | "
                      f"{max(result['memory']):.0f} MB | {after(result)} |", flush=True)
        print("\nWithout a game:\n\n| Lingua | Processor | Words / translation after |\n|---|---|---|")
        for case in games.popitem()[1][1] + talking[:1]:
            result = {"cores": [], "memory": [], "words": [], "translation": []}
            for _ in range(2):
                lingua.turn(case, result)
            print(f"| {name(*case)} | {statistics.mean(result['cores']):.2f} cores | {after(result)} |", flush=True)
        lingua.usage.resume()
        lingua.process.kill()
        lingua.process.wait()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.platform != "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        os.environ.setdefault("QT_LOGGING_RULES", "default.warning=false")  # it cannot raise a window, and says so each time
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", nargs="?")
    parser.add_argument("--speech", type=int, default=0, help="threads, 0 is what Lingua uses by itself")
    parser.add_argument("--translation", type=int, default=0)
    parser.add_argument("--sources", type=int, default=2, choices=range(2, 5), help="how many talk at most")
    parser.add_argument("--role", choices=("play", "listen"), help=argparse.SUPPRESS)
    parser.add_argument("--threads", type=int, help=argparse.SUPPRESS)
    chosen = parser.parse_args()
    if chosen.role == "play":
        play(chosen.threads)
    elif chosen.role == "listen":
        listen(chosen.speech, chosen.translation)
    else:
        main(chosen)
