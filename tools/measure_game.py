"""How many frames a game loses while Lingua listens, shows words and translates. Prints a Markdown table.

python tools/measure_game.py [folder that keeps the downloaded models] [--sources 4] [--game 6,12]
                             [--check processor]
The game is a process of its own that draws nothing: every frame is the same work on several threads, as fast as they go.
Lingua is the real app with the real models. Only the recording is replaced, by joined clips of the FLEURS test recordings
(CC BY 4.0). While the game plays alone, Lingua is stopped in its tracks, so both are measured in turns within seconds.
--check turns "Hear each sentence again" on. Nothing here draws, so what a game loses on the graphics card is not measured.
Outside Windows, LINGUA_WHISPER names the library of whisper.cpp for --check graphics.
"""
import argparse
import atexit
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
import traceback
import urllib.request
from contextlib import suppress
from pathlib import Path

import numpy as np
import psutil

ROOT = Path(__file__).resolve().parent.parent
FLEURS = "https://huggingface.co/datasets/google/fleurs/resolve/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us/audio/dev.tar.gz"
MODELS = "live", "fugumt-en-ja", "dictionary-en", "dictionary-ja"
SECONDS = 6  # of each turn. Windows lifts a thread that waited 4 s for a processor above the game, and that must be in it
MINUTE = 60
START, STOP = 2, 0.6  # seconds that do not count, while Lingua begins and ends
# The same three when sentences are heard again: some must end in a turn, and none may wait while Lingua stands still, or
# it is given up afterwards and the next 20 seconds are not heard again.
CHECKING = 4, 12, 6
KINDS = "cores", "memory", "words", "translation", "window", "again", "lines"
TURNS, LATEST = 4, 120  # of the game alone at least, and seconds after which it is over even when the numbers still jump
BUDGET = 3, 5  # percent of the average frames and of the slowest one percent


def play(threads):
    """The game. Prints when each frame was finished, until its input closes."""
    world = np.random.default_rng(1).random((8, 1 << 18), np.float32)  # 8 MB, more than the cache of one core

    def piece(number, out, rounds=2000):  # both parts let the other threads run, and pieces this long keep Python out of it
        hashlib.pbkdf2_hmac("sha256", b"game", b"frame", rounds)
        np.multiply(world[number % 8], world[0], out=out)
    took, own = [], np.empty(1 << 18, np.float32)
    for number in range(200):
        began = time.perf_counter()
        piece(number, own)
        took.append(time.perf_counter() - began)
    together = max(threads, round(0.008 * threads / statistics.median(took)))
    begin, done, todo = threading.Semaphore(0), threading.Semaphore(0), iter(())

    def work(out):
        while (number := next(todo, together)) < together:
            piece(number, out)

    def helper():
        out = np.empty(1 << 18, np.float32)
        while True:
            begin.acquire()
            work(out)
            done.release()
    for _ in range(threads - 1):
        threading.Thread(target=helper, daemon=True).start()
    over = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(), over.set()), daemon=True).start()
    print("ready", flush=True)
    while not over.is_set():
        piece(0, own, 1500)  # what a game does on one thread only
        todo = itertools.count()
        begin.release(threads - 1)
        work(own)
        for _ in range(threads - 1):
            done.acquire()
        print(time.perf_counter(), flush=True)


def listen(speech, translation, check):
    """Lingua. Each line it reads says how many sources to start, how they talk, and whether the game goes first."""
    faulthandler.enable()
    from lingua import app, engine, second, settings  # before Qt, which brings a C++ runtime too old for the speech engine
    from lingua.paths import data_dir
    import soxr
    from loguru import logger
    from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
    from PyQt5.QtWidgets import QApplication

    from voxgo.audio.capture import SystemAudioCapture
    from voxgo.runtime import priority

    logger.remove()
    logger.add(sys.stderr, level="WARNING")
    # PyQt ends the program after an error in a slot, and without a console Windows never shows which one it was.
    sys.excepthook = lambda *error: (traceback.print_exception(*error), os._exit(1))
    said = soxr.resample(np.load(data_dir() / "measure-speech.npy"), engine.RATE, 44100)
    said = (np.clip(said, -1, 1) * 32767).astype("<i2")
    quiet = np.zeros(4410, "<i2").tobytes()

    class Clip(SystemAudioCapture):
        talks, begins = "silent", itertools.count(0, 7)  # each source starts at another second of the clip

        def start(self):
            self._running = True
            threading.Thread(target=self._play, args=(next(self.begins) * 44100,), daemon=True).start()

        def _play(self, at):
            due = time.monotonic()
            for number in itertools.count():
                if not self._running:
                    return
                due = max(due + 0.1, time.monotonic() - 0.5)  # what would have come while Lingua stood still is gone
                time.sleep(max(0, due - time.monotonic()))
                at = at % (len(said) - 4410)
                self._enqueue_audio_block(said[at:at + 4410].tobytes() if self.talks == "talk"
                                          or self.talks == "pauses" and number % 100 < 50 else quiet)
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
        os.nice(10)  # this and the next lines stand in for the priorities that Lingua only gets on Windows
        priority._thread_ids = lambda: {int(name) for name in os.listdir("/proc/self/task")}
        priority._open_thread, priority._this_thread = lambda number: number, threading.get_native_id
        priority._set_thread = lambda number, idle: os.sched_setscheduler(
            number, os.SCHED_IDLE if idle else os.SCHED_OTHER, os.sched_param(0))
    second.LIBRARY = Path(os.environ.get("LINGUA_WHISPER", second.LIBRARY))
    lingua, shown = app.App(qt), {}

    def heard(subtitle):
        *before, delay, ended = shown.get(subtitle.line, ("", "", None, 0))
        if subtitle.delay != delay:  # words that were heard again keep the delay of the live ones
            ended = time.time() - subtitle.delay
        shown[subtitle.line] = subtitle.original, subtitle.translated, subtitle.delay, ended
        if before != [subtitle.original, subtitle.translated]:
            kind = "words" if subtitle.original != before[0] else "translation"
            print("shown", kind, time.perf_counter(), subtitle.delay, subtitle.line, subtitle.at, ended, flush=True)
    lingua.engine.subtitle.connect(heard)
    lingua.engine.status.connect(lambda _, state, message: state == engine.FAILED and print("failed", message, flush=True))
    lingua.engine.check_failed.connect(lambda message: print("failed", message, flush=True))

    def change(line):
        count, Clip.talks, first = line.split()
        lingua.engine.use_game_first(first == "first")
        kept = sources[:check != "off"]  # without any source the second model would be loaded again for each turn
        for source in sources:
            if source not in kept:
                lingua.engine.stop(source.id)
        for source in sources[:int(count)]:
            if source not in kept:
                lingua.start_source(source)

    class Orders(QObject):
        came = pyqtSignal(str)
    orders = Orders()
    orders.came.connect(change, Qt.QueuedConnection)
    lingua.engine.recognizer.load()
    lingua.engine.translator.translate("Hello.", "en", "ja")
    reader = threading.Thread(target=lambda: ([orders.came.emit(line) for line in sys.stdin], os._exit(0)), daemon=True)
    if check != "off":
        lingua.use_check(check)
        lingua.start_source(sources[0])
    last, began = [time.perf_counter()], []

    def tick():
        now, second_ears = time.perf_counter(), lingua.engine.check
        if not began and (check == "off" or second_ears._ready):
            began.append(print("ready", flush=True))
            reader.start()  # not before: on Windows the second model's process gets this pipe too, and waits for the reader
        elif began:
            print("late", "window", now, max(0, now - last[0] - 0.1), 0, 0, 0, flush=True)
        while second_ears.took:
            took = second_ears.took.popleft()
            print("late", "again", now, "nan" if took is None else took, 0, 0, 0, flush=True)
        last[0] = now
    timer = QTimer(interval=100, timerType=Qt.PreciseTimer, timeout=tick)
    timer.start()
    qt.exec_()


def prepare(folder, check):
    from lingua import models
    for key in (*MODELS, *([check] if check != "off" else ())):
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


def fair(turns, before, after):
    """Each turn measured by the game alone right before and after it, since the PC gets faster and slower with time."""
    return [turn / np.concatenate(around).mean() for turn, *around in zip(turns, before, after)]


def spread(alone, turns):
    """What the game alone seems to lose against itself, when as many of its own turns as a case has are taken for one
    with Lingua: 95 of 100 such choices stay below this."""
    turns, found = min(turns, len(alone) // 2), []
    for _ in range(200):
        mixed = random.sample(alone, len(alone))
        found.append(np.abs(lost(mixed[turns:], mixed[:turns])))
    return np.percentile(found, 95, axis=0)


class Lingua:
    def __init__(self, speech, translation, check):
        self.process, self.shown = child("--role", "listen", "--speech", speech, "--translation", translation, "--check", check), []
        self.checks = check != "off"
        self.start, self.seconds, self.stop = CHECKING if self.checks else (START, SECONDS, STOP)
        self.usage, self.ended = psutil.Process(self.process.pid), False
        threading.Thread(target=self._read, daemon=True).start()
        atexit.register(self.close)  # a stopped process would never notice that this one ended
        self.rest()

    def close(self):
        self.ended = True
        with suppress(psutil.NoSuchProcess):
            for process in self.processes():
                process.kill()
        self.process.wait()

    def processes(self):
        """Lingua and the process that hears sentences again."""
        return [self.usage, *self.usage.children(recursive=True)]

    def rest(self):
        for process in self.processes():
            process.suspend()

    def resume(self):
        for process in self.processes():
            process.resume()

    def busy(self):
        return {process.pid: sum(process.cpu_times()[:2]) for process in self.processes()}

    def _read(self):
        for line in self.process.stdout:
            what, *rest = line.split()
            if what not in ("shown", "late"):
                print(line, file=sys.stderr, flush=True)
                self.close()
                os._exit(1)
            self.shown.append((rest[0], *map(float, rest[1:])))
        if not self.ended:
            print(f"Lingua ended by itself: {self.process.wait() & 0xFFFFFFFF:#x}", file=sys.stderr, flush=True)
            os._exit(1)

    def order(self, count, talks, first=True):
        self.process.stdin.write(f"{count} {talks} {'first' if first else 'equal'}\n")
        self.process.stdin.flush()

    def turn(self, case, result, seconds=0):
        """One turn of this case. Adds what it used, and returns when it began and ended."""
        self.resume()
        self.order(*case)
        time.sleep(self.start)
        before, began = self.busy(), time.perf_counter()
        time.sleep(seconds or self.seconds)
        after, ended = self.busy(), time.perf_counter()
        result["cores"].append(sum(used - before.get(pid, 0) for pid, used in after.items()) / (ended - began))
        result["memory"].append(sum(process.memory_info().rss for process in self.processes()) / 1e6)
        self.order(0, "silent")
        time.sleep(self.stop)
        self.rest()
        for kind, at, delay, *line in self.shown:
            if began <= at < ended:
                result[kind].append(delay)
                if line[0]:
                    result["lines"].append((kind, delay, *line))
        self.shown.clear()
        return began, ended


def measure(game_threads, cases, lingua):
    """The turns of the game alone, how many threads it kept busy, the result of each case, and what is only noise."""
    game = child("--role", "play", "--threads", game_threads)
    ended, alone, busy = [], [], []  # when each frame was finished, when each turn alone began and ended
    results = {case: {kind: [] for kind in ("at", "after", *KINDS)} for case in cases}
    reader = threading.Thread(target=lambda: ended.extend(map(float, game.stdout)))
    reader.start()
    until = time.monotonic() + LATEST

    def rest():
        usage = psutil.Process(game.pid)
        before, began = usage.cpu_times(), time.perf_counter()
        time.sleep(SECONDS)
        after = usage.cpu_times()
        alone.append((began, time.perf_counter()))
        busy.append((after.user + after.system - before.user - before.system) / (alone[-1][1] - began))

    def cut(turns):
        times = np.array(ended)
        return [np.diff(times[(times >= began) & (times < end)]) for began, end in turns]

    def noise():
        turns = cut(alone)
        return spread(fair(turns[1:-1], turns, turns[2:]), len(alone) // len(cases))
    time.sleep(2)  # the processor gets warm and slower
    while len(alone) < max(TURNS + 2 * lingua.checks, 2 * len(cases)) or time.monotonic() < until and (noise() > np.array(BUDGET) / 2).any():
        for case in cases if len(alone) // len(cases) % 2 else cases[::-1]:
            rest()
            results[case]["after"].append(len(alone))
            results[case]["at"].append(lingua.turn(case, results[case]))
    rest()
    game.stdin.close()
    reader.join()
    game.wait()
    turns = cut(alone)
    calm = fair(turns[1:-1], turns, turns[2:])
    for result in results.values():
        result["frames"] = cut(result["at"])
        result["lost"] = lost(calm, fair(result["frames"], *([turns[n - side] for n in result["after"]] for side in (1, 0))))
    return turns, statistics.mean(busy), results, noise()


def name(count, talks, first):
    who = "1 source, silent" if talks == "silent" else "1 source that talks" if count == 1 else f"{count} sources that talk"
    return who if first else f"{who}, game first turned off"


def covered(result, kind, late=False):
    """Seconds of speech of which words or a translation came in time for the screen, or only for the history."""
    ends = {}
    for what, delay, line, began, ended in result["lines"]:
        if (delay > 10) == late and what == kind:
            ends[line] = max(ends.get(line, 0), ended - began)
    return sum(ends.values())


def minutes(game_threads, lingua):
    """What somebody sees who plays while another person talks for a minute, compared with no game."""
    print(f"\nOne source for {MINUTE} s:\n\n| | Speech with words on the screen | with a translation | only in the history | Words / translation after | "
          "Latest words | Processor | Window held up for | Heard again / given up |\n|---|---|---|---|---|---|---|---|---|", flush=True)
    for talks, threads, first in (("talk", 0, True), ("talk", game_threads, True), ("talk", game_threads, False),
                                  ("pauses", 0, True), ("pauses", game_threads, True)):
        game = threads and child("--role", "play", "--threads", threads)
        if game:
            threading.Thread(target=game.stdout.read, daemon=True).start()
        result = {kind: [] for kind in KINDS}
        lingua.turn((1, talks, first), result, MINUTE)
        if game:
            game.kill()
            game.wait()
        print(f"| {'without a pause' if talks == 'talk' else 'every other 5 s'}, {f'game with {threads} threads' if threads else 'no game'}{'' if first else ', subtitles first'} | "
              f"{covered(result, 'words'):.0f} s | {covered(result, 'translation'):.0f} s | {covered(result, 'words', True):.0f} s | {after(result)} | "
              f"{max((delay for delay in result['words'] if delay <= 10), default=0):.1f} s | {statistics.mean(result['cores']):.2f} cores | "
              f"{max(result['window'], default=0) * 1000:.0f} ms | {again(result)} |", flush=True)


def after(result):
    return " / ".join(f"{statistics.median(result[kind]):.2f} s" if result[kind] else "none" for kind in ("words", "translation"))


def again(result):
    """Sentences heard a second time, and those that kept their live words because there was no time."""
    late = int(np.isnan(result["again"]).sum())
    return f"{len(result['again']) - late} / {late}"


def main(options):
    processors = len(psutil.Process().cpu_affinity())  # fewer than the PC has, when started with less
    talking = [(count, "talk", True) for count in range(1, options.sources + 1)]
    sizes = [int(size) for size in options.game.split(",")] if options.game else [processors, max(1, processors // 2)]
    others = [(1, "silent", True), (1, "talk", False)] if options.check == "off" else []
    games = {f"uses {size} of {processors} threads": (size, talking[:2] if number else [*others, *talking])
             for number, size in enumerate(sizes)}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        folder = Path(options.folder or temporary).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        os.environ["LINGUA_DATA"] = str(folder)
        sys.path.insert(0, str(ROOT))
        prepare(folder, options.check)
        lingua = Lingua(options.speech, options.translation, options.check)
        threads = f"{options.speech or 'default'} for speech, {options.translation or 'default'} for translation"
        print(f"{platform.system()}, Python {platform.python_version()}, {processors} logical processors. "
              f"Threads of Lingua: {threads}. Turns of {lingua.seconds} s. Hear each sentence again: {options.check}.", flush=True)
        for title, (threads, cases) in games.items():
            alone, busy, results, noise = measure(threads, cases, lingua)
            own = speed(alone)
            print(f"\nA game that {title}. Alone: {own[0]:.1f} frames per second, slowest 1%: {own[1]:.1f}, longest frame "
                  f"{own[2]:.0f} ms. It keeps {busy:.1f} threads busy. Against itself it seems to lose up to {noise[0]:.1f}% and {noise[1]:.1f}%, less is noise.\n\n"
                  "| Lingua | Average frames | Slowest 1% | Longest frame | Processor | Memory | Words / translation after | Heard again / given up |\n"
                  "|---|---|---|---|---|---|---|---|")
            for case, result in results.items():
                now = speed(result["frames"])
                parts = [f"{new:.1f} ({-loss:+.1f}%{', noise' if abs(loss) <= most else ', over budget' if loss > budget else ''})"
                         for new, loss, most, budget in zip(now, result["lost"], noise, BUDGET)]
                print(f"| {name(*case)} | {' | '.join(parts)} | {now[2]:.0f} ms | {statistics.mean(result['cores']):.2f} cores | "
                      f"{max(result['memory']):.0f} MB | {after(result)} | {again(result)} |", flush=True)
        print("\nWithout a game:\n\n| Lingua | Processor | Words / translation after |\n|---|---|---|")
        for case in talking:
            result = {kind: [] for kind in KINDS}
            lingua.turn(case, result)
            print(f"| {name(*case)} | {statistics.mean(result['cores']):.2f} cores | {after(result)} |", flush=True)
        minutes(processors, lingua)
        lingua.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.platform != "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        os.environ.setdefault("QT_LOGGING_RULES", "default.warning=false")  # it cannot raise a window, and says so each time
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", nargs="?")
    parser.add_argument("--speech", type=int, default=0, help="threads, 0 is what Lingua uses by itself")
    parser.add_argument("--translation", type=int, default=0)
    parser.add_argument("--sources", type=int, default=2, choices=range(1, 5), help="how many talk at most")
    parser.add_argument("--game", default="", help="threads of each game, such as 6,12")
    parser.add_argument("--check", choices=("off", "processor", "graphics"), default="off", help="what hears each sentence again")
    parser.add_argument("--role", choices=("play", "listen"), help=argparse.SUPPRESS)
    parser.add_argument("--threads", type=int, help=argparse.SUPPRESS)
    chosen = parser.parse_args()
    if chosen.role == "play":
        play(chosen.threads)
    elif chosen.role == "listen":
        listen(chosen.speech, chosen.translation, chosen.check)
    else:
        main(chosen)
