"""What subtitle overlays cost without speech recognition. Prints a Markdown table in about 70 seconds.

python tools/measure_overlays.py
Each case runs in its own fresh process, one after the other, so they do not disturb each other's numbers.
"""
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CASES = {"No overlay": (0, ""), "1 overlay": (1, ""), "2 overlays": (2, ""), "4 overlays": (4, ""),
         "4 hidden": (4, "hidden"), "4 in Edit mode": (4, "edit")}
SECONDS, EVERY = 10, 2


def measure(count, mode):
    """Runs inside the child process. Returns processor share of one core, memory in MB, repaints, ms per repaint."""
    import psutil
    from PyQt5.QtCore import QEventLoop, QTimer
    from PyQt5.QtWidgets import QApplication

    from lingua import overlay, theme
    from lingua.engine import Subtitle
    from lingua.identity import Identities
    from lingua.settings import Place, Source

    qt = QApplication(["measure"])
    theme.apply(qt, "dark")
    painted = []
    paint = overlay.Overlay.paintEvent

    def timed(self, event):
        started = time.perf_counter()
        paint(self, event)
        painted.append(time.perf_counter() - started)
    overlay.Overlay.paintEvent = timed
    identities = Identities()
    boxes = [overlay.Overlay(Source(f"App {number}", visible=mode != "hidden", place=Place(y=0.87 - 0.12 * number)),
                             identities) for number in range(count)]
    for box in boxes:
        box.set_editing(mode == "edit")
        box.refresh()
    said = iter(range(10**6))

    def speak():
        number = next(said)
        for box in boxes:
            box.add(Subtitle(box.source.id, f"This is sentence number {number}, said in the game.",
                             f"これはゲームの中の{number}番目の文です。", 1.0))
    ticker = QTimer(interval=EVERY * 1000, timeout=speak)

    def run(seconds):
        loop = QEventLoop()
        QTimer.singleShot(round(seconds * 1000), loop.quit)
        loop.exec_()
    speak()  # an empty overlay stays hidden, so warm up with a real subtitle: its first show and fonts load here
    run(1)
    painted.clear()
    process = psutil.Process()
    before, wall = process.cpu_times(), time.monotonic()
    speak()
    ticker.start()
    run(SECONDS)
    after = process.cpu_times()
    share = 100 * (after.user + after.system - before.user - before.system) / (time.monotonic() - wall)
    each = 1000 * sum(painted) / len(painted) if painted else 0
    return share, process.memory_info().rss / 1e6, len(painted), each


def main():
    if len(sys.argv) == 3:
        print(*measure(int(sys.argv[1]), sys.argv[2] if sys.argv[2] != "-" else ""))
        return
    root = Path(__file__).resolve().parent.parent
    where = "Windows" if sys.platform == "win32" else f"{platform.system()}, {os.environ.get('QT_QPA_PLATFORM', 'desktop')}"
    print(f"{where}, Python {platform.python_version()}, {os.cpu_count()} logical processors. "
          f"A new subtitle every {EVERY} s for {SECONDS} s. Processor: share of one core.\n")
    print("| Case | Processor | Memory | Repaints | Time per repaint |\n|---|---|---|---|---|", flush=True)
    for name, (count, mode) in CASES.items():
        with tempfile.TemporaryDirectory() as data:  # never the real settings or icon cache
            result = subprocess.run([sys.executable, __file__, str(count), mode or "-"], cwd=root, capture_output=True,
                                    text=True, env={**os.environ, "LINGUA_DATA": data, "PYTHONPATH": str(root)})
        if result.returncode:
            sys.exit(f"{name} failed:\n{result.stderr}")
        share, memory, repaints, each = map(float, result.stdout.split()[-4:])
        print(f"| {name} | {share:.1f}% | {memory:.0f} MB | {repaints:.0f} | "
              f"{f'{each:.2f} ms' if repaints else '–'} |", flush=True)


if __name__ == "__main__":
    if sys.platform != "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # measures here without a screen
    main()
