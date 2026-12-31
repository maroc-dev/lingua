"""Which way to run Lingua costs a game the least. Only for the decision, not for later: python tools/measure_tries.py folder"""
import ctypes
import os
import statistics
import sys
from pathlib import Path

import psutil

import measure_game as measure

WINDOWS = sys.platform == "win32"
EVERY = psutil.Process().cpu_affinity()
BELOW, IDLE = (psutil.BELOW_NORMAL_PRIORITY_CLASS, psutil.IDLE_PRIORITY_CLASS) if WINDOWS else (10, 19)
# name: threads of the translator, priority, processors, efficiency mode
TRIES = {"below normal": (1, BELOW, EVERY, False), "translator with 2 threads": (2, BELOW, EVERY, False),
         "idle": (1, IDLE, EVERY, False), "efficiency mode": (1, BELOW, EVERY, True),
         "one logical processor": (1, BELOW, EVERY[-1:], False), "one core": (1, BELOW, EVERY[-2:], False),
         "idle, one logical processor": (1, IDLE, EVERY[-1:], False)}


def efficiency(process, on):
    if not WINDOWS:
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.SetProcessInformation.argtypes = ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong
    kernel32.CloseHandle.argtypes = ctypes.c_void_p,
    handle = kernel32.OpenProcess(0x0200, False, process.pid)  # PROCESS_SET_INFORMATION
    state = (ctypes.c_ulong * 3)(1, 1, 1 if on else 0)  # version, control mask and state mask: execution speed
    if not kernel32.SetProcessInformation(handle, 4, state, ctypes.sizeof(state)):  # ProcessPowerThrottling
        raise ctypes.WinError(ctypes.get_last_error())
    kernel32.CloseHandle(handle)


class Tries:
    def __init__(self):
        self.lingua = {threads: measure.Lingua(0, threads) for threads in (1, 2)}

    def turn(self, case, result):
        threads, priority, processors, slow = TRIES[case]
        lingua = self.lingua[threads]
        if WINDOWS or priority >= lingua.usage.nice():  # only Windows lets it go up again
            lingua.usage.nice(priority)
        lingua.usage.cpu_affinity(processors)
        efficiency(lingua.usage, slow)
        return lingua.turn((1, True), result)


def main():
    folder = Path(sys.argv[1]).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    os.environ["LINGUA_DATA"] = str(folder)
    sys.path.insert(0, str(measure.ROOT))
    measure.prepare(folder)
    measure.LATEST = float(sys.argv[2]) if len(sys.argv) > 2 else 420
    tries = Tries()
    for threads in (len(EVERY), len(EVERY) // 2):
        alone, busy, results, noise = measure.measure(threads, list(TRIES), tries)
        own = measure.speed(alone)
        print(f"\nA game with {threads} threads on {len(EVERY)} logical processors, {busy:.2f} busy. Alone {own[0]:.1f} frames, slowest 1% {own[1]:.1f}. "
              f"Noise {noise[0]:.1f}% and {noise[1]:.1f}%, {len(alone)} turns alone. One source that talks.\n\n"
              "| Lingua | Average lost | Slowest 1% lost | Processor | Words / translation after |\n|---|---|---|---|---|")
        for case, result in results.items():
            print(f"| {case} | {result['lost'][0]:.1f}% | {result['lost'][1]:.1f}% | {statistics.mean(result['cores']):.2f} cores | "
                  f"{measure.after(result)} |", flush=True)
    for lingua in tries.lingua.values():
        lingua.usage.resume()
        lingua.process.kill()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if not WINDOWS:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        os.environ.setdefault("QT_LOGGING_RULES", "default.warning=false")
    main()
