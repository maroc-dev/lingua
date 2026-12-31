"""Temporary: does Lingua end by itself while somebody talks? python tools/measure_end.py folder fresh|stress"""
import os
import sys
import time
from pathlib import Path

import measure_game as measure

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    folder = Path(sys.argv[1]).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    os.environ["LINGUA_DATA"] = str(folder)
    sys.path.insert(0, str(measure.ROOT))
    measure.prepare(folder)
    lingua = measure.Lingua(0, 0)
    empty = {kind: [] for kind in ("cores", "memory", "words", "translation", "window", "lines")}
    until = time.monotonic() + 700
    while time.monotonic() < until:
        if sys.argv[2] == "stress":
            for count in (4, 3, 2, 1, 4):
                lingua.turn((count, "talk", True), empty, 4)
        lingua.turn((1, "talk", True), empty, 60)
        print(f"{time.monotonic() - until + 700:.0f} s, alive, {max(empty['memory']):.0f} MB", flush=True)
    lingua.ended = True
    lingua.process.kill()
