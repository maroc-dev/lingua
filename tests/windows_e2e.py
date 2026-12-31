"""Installs Lingua, sets it up by clicking, checks the subtitles on screen, then uninstalls it.

Run on a throwaway Windows machine with a sound card: python windows_e2e.py Lingua-Setup.exe screenshots
"""
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

import psutil
from PIL import ImageGrab
from pywinauto import Desktop, keyboard, mouse

LOCAL = Path(os.environ["LOCALAPPDATA"])
EXE, DATA = LOCAL / "Programs" / "Lingua" / "Lingua.exe", LOCAL / "Lingua"
# A plain window over the whole screen, so every other colour in the place of the subtitles is theirs.
COLOUR = (255, 0, 255)
BACKDROP = """
import sys, tkinter
root = tkinter.Tk()
root.title("Lingua test backdrop")
root.configure(background="#%02X%02X%02X")
root.attributes("-fullscreen", True, "-topmost", True)
root.update()
root.attributes("-topmost", sys.argv[1] == "topmost")
root.mainloop()
""" % COLOUR
SPEECH = Path(__file__).parent / "data" / "en.wav"
user32 = ctypes.WinDLL("user32")
user32.FindWindowW.restype = user32.WindowFromPoint.restype = user32.GetAncestor.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]


def step(text):
    print(f"[{time.strftime('%H:%M:%S')}] {text}", flush=True)


def wait(what, check, seconds):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        result = check()
        if result:
            return result
        time.sleep(0.25)
    raise AssertionError(f"Did not happen in {seconds} s: {what}")


def overlay():
    handle = user32.FindWindowW(None, "Lingua subtitles: All PC audio")
    return handle if handle and user32.IsWindowVisible(handle) else None


def find(title):
    """By handle, because Windows lists a dialog under its parent window and not on the desktop."""
    handle = wait(f"the window {title}", lambda: user32.FindWindowW(None, title), 60)
    return Desktop(backend="uia").window(handle=handle)


def rect(handle):
    result = wintypes.RECT()
    user32.GetWindowRect(handle, ctypes.byref(result))
    return result.left, result.top, result.right, result.bottom


def grab(handle):
    return ImageGrab.grab(rect(handle), all_screens=True).convert("RGB")


def changed(before, after):
    """The share of the pixels that are different."""
    return sum(max(abs(a - b) for a, b in zip(*pair)) > 24
               for pair in zip(before.getdata(), after.getdata())) / (before.width * before.height)


@contextmanager
def backdrop(topmost=False):
    """The plain window behind the subtitles, clicked last, the way a game is."""
    process = subprocess.Popen([sys.executable, "-c", BACKDROP, "topmost" if topmost else "normal"])
    try:
        window = wait("the backdrop opens", lambda: user32.FindWindowW(None, "Lingua test backdrop"), 30)
        time.sleep(1)
        mouse.click(coords=(20, 20))
        wait("the backdrop is in front", lambda: user32.GetForegroundWindow() == window, 10)
        time.sleep(1)
        yield
    finally:
        process.kill()
        process.wait()


def check_drawn(where, shots, topmost=False):
    """IsWindowVisible also says yes for a window that is covered or was never drawn, so look at the screen itself."""
    ImageGrab.grab(all_screens=True).save(shots / f"{where}.png")
    handle = wait(f"the box has a window: {where}", overlay, 10)
    with backdrop(topmost):
        ImageGrab.grab(all_screens=True).save(shots / f"{where}-over-a-window.png")
        pixels = list(grab(handle).getdata())
        card = sum(max(pixel) < 90 for pixel in pixels)
        text = sum(pixel[1] > 130 for pixel in pixels)  # the backdrop has no green, words being said may have no blue
        assert card > 3000 and text > 50, f"the box is not on the screen, {where}: {card} card and {text} text pixels"
        assert user32.GetForegroundWindow() != handle, "the box must not take the keyboard"
        step(f"on the screen: {where}, {card} card and {text} text pixels")


def takes_clicks(handle):
    """Whether a click in the middle of the subtitles lands on them or on the app below."""
    left, top, right, bottom = rect(handle)
    under = user32.WindowFromPoint(wintypes.POINT((left + right) // 2, (top + bottom) // 2))
    return user32.GetAncestor(under, 2) == handle


def running():
    return [p for p in psutil.process_iter(["exe"]) if p.info["exe"] and Path(p.info["exe"]) == EXE]


def menus():
    return Desktop(backend="win32").windows(process=running()[0].pid, class_name_re="Qt.*Popup.*")


def word_window():
    handle = user32.FindWindowW(None, "Lingua words")
    return handle if handle and user32.IsWindowVisible(handle) else None


def main(setup, shots):
    def picture(name):
        ImageGrab.grab(all_screens=True).save(shots / f"{name}.png")

    ctypes.windll.kernel32.SetErrorMode(0)  # GitHub's own setting would hide a crash of Lingua from Windows
    for process in psutil.process_iter(["cmdline"]):  # the sound of a test that crashed would fill the box too early
        if "Media.SoundPlayer" in " ".join(process.info["cmdline"] or ()):
            process.kill()
    step("install")
    subprocess.run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True, timeout=300)
    size = sum(file.stat().st_size for file in EXE.parent.rglob("*") if file.is_file())
    step(f"installed, {size / 1e6:.0f} MB on disk")
    script = (f"$p = New-Object Media.SoundPlayer '{SPEECH}'; $p.Load(); "
              "[Console]::Out.WriteLine('now'); while ($true) { $p.PlaySync(); Start-Sleep 1 }")
    player = None
    try:
        subprocess.Popen([EXE])
        form = find("Welcome to Lingua")
        form.wait("visible", timeout=30)
        picture("1-setup")
        started = time.monotonic()
        form.child_window(title="Download and start", control_type="Button").click_input()
        window = find("Lingua")
        window.child_window(title_re="Listening|Speaking", control_type="Text").wait("exists", timeout=1800)  # about 160 MB
        step(f"downloaded and listening after {time.monotonic() - started:.0f} s")
        picture("2-listening")
        check_drawn("2a-before-the-first-subtitle", shots)

        handle = wait("the small card", overlay, 10)
        with backdrop():
            before = grab(handle)
            player = subprocess.Popen(["powershell", "-NoProfile", "-Command", script], stdout=subprocess.PIPE)
            player.stdout.readline()  # PowerShell itself takes a second or more to start
            started = time.monotonic()
            wait("a subtitle takes the place of the small card", lambda: changed(before, grab(handle)) > 0.3, 60)
            step(f"first subtitle {time.monotonic() - started:.1f} s after the sound started")
        time.sleep(1)
        picture("3-subtitle")
        assert user32.GetWindowLongW(handle, -20) & 0x8, "subtitles must stay on top"
        assert user32.GetForegroundWindow() != handle, "subtitles must not take the keyboard"
        assert not takes_clicks(handle), "clicks must reach the game"

        step("measure for 20 s with one source")
        process = running()[0]
        process.cpu_percent()
        time.sleep(20)
        step(f"{process.cpu_percent() / 100:.2f} processor cores, {process.memory_info().rss / 1e6:.0f} MB memory")

        step("edit mode")
        keyboard.send_keys("^%e")
        handle = wait("the subtitles take clicks", lambda: overlay() and takes_clicks(overlay()) and overlay(), 10)
        left, top, right, bottom = before = rect(handle)
        middle = (left + right) // 2, (top + bottom) // 2
        mouse.press(coords=middle)
        mouse.move(coords=(middle[0] - 40, middle[1] - 60))
        mouse.move(coords=(middle[0] - 90, middle[1] - 150))
        mouse.release(coords=(middle[0] - 90, middle[1] - 150))
        picture("4-editing")
        mouse.right_click(coords=(middle[0] - 90, middle[1] - 150))
        wait("the menu opens", menus, 10)
        picture("4a-menu")
        keyboard.send_keys("{ESC}")
        wait("the menu closes", lambda: not menus(), 10)
        with backdrop():
            left, top, right, bottom = rect(handle)
            for name, leave in (("with Escape", lambda: keyboard.send_keys("{ESC}")),
                                ("with a click elsewhere", lambda: mouse.click(coords=(20, 20)))):
                for y in range(bottom - 16, top + 60, -8):  # upwards until a click hits the text, not the empty card
                    mouse.click(coords=(left + 40, y))
                    time.sleep(0.5)
                    if word_window():
                        break
                time.sleep(2)
                picture("4a-word-window")
                assert word_window(), "the word window did not open over another program, or closed by itself"
                leave()
                wait(f"the word window closes {name}", lambda: not word_window(), 10)
        after = rect(handle)
        assert after[0] < before[0] and after[1] < before[1], f"dragging did nothing: {before} {after}"
        wait("the new place is saved", lambda: json.loads(
            (DATA / "settings.json").read_text(encoding="utf-8"))["sources"][0]["place"]["y"] < 0.75, 5)
        keyboard.send_keys("^%e")
        wait("clicks pass through again", lambda: overlay() and not takes_clicks(overlay()), 30)
        check_drawn("4b-after-edit-mode", shots)
        check_drawn("4c-above-a-window-that-is-always-on-top", shots, topmost=True)

        step("10 s without sound")
        player.kill()
        time.sleep(10)
        check_drawn("4d-10-s-after-the-sound", shots)

        for number, name in enumerate(("Languages", "Settings"), 5):
            window.child_window(title=name, found_index=0).click_input()
            time.sleep(1)
            picture(f"{number}-{name.lower()}")

        window.child_window(title="Dashboard", found_index=0).click_input()

        step("hide and show")
        keyboard.send_keys("^%h")
        wait("the subtitles hide", lambda: not overlay(), 5)
        time.sleep(8)
        assert not overlay(), "hidden subtitles came back by themselves"
        assert window.child_window(title_re="Listening|Speaking", control_type="Text").exists(), "hiding stopped the source"
        keyboard.send_keys("^%h")
        wait("the subtitles return", overlay, 5)
        check_drawn("6a-after-hide-and-show", shots)

        step("a second start only opens the window")
        subprocess.run([EXE], check=True, timeout=30)
        assert len(running()) == 1

        step("update while it is running, the way Lingua's own update does")
        before = running()[0].pid
        installer = subprocess.Popen([setup, "/SILENT", "/NORESTART", "/UPDATE=yes"])
        subprocess.run([EXE, "--quit"], check=True, timeout=30)
        wait("Lingua opens again", lambda: installer.poll() is not None and running() and running()[0].pid != before, 180)
        assert installer.returncode == 0, f"the update failed with {installer.returncode}"
        find("Lingua").child_window(title_re="Start.*", control_type="Button", found_index=0).wait("exists", timeout=60)
        picture("7-updated")

        step("an update that was prepared installs itself at the next start")
        subprocess.run([EXE, "--quit"], check=True, timeout=30)
        wait("Lingua ends", lambda: not running(), 30)
        settings = json.loads((DATA / "settings.json").read_text(encoding="utf-8"))
        (DATA / "settings.json").write_text(json.dumps({**settings, "auto_update": True}), encoding="utf-8")
        ready, prepared = DATA / "update" / "ready.json", DATA / "update" / "Lingua-Setup.exe"
        ready.parent.mkdir(exist_ok=True)
        shutil.copyfile(setup, prepared)
        ready.write_text(json.dumps({"version": "9999.0", "size": prepared.stat().st_size,
                                     "sha256": hashlib.sha256(prepared.read_bytes()).hexdigest()}), encoding="utf-8")
        log = EXE.with_name("unins000.dat")  # every installation writes it
        written = log.stat().st_mtime
        assert subprocess.run([EXE], timeout=60).returncode == 0  # it only starts the setup
        wait("the setup ran and Lingua opens again", lambda: log.stat().st_mtime > written and running(), 180)
        find("Lingua").child_window(title_re="Start.*", control_type="Button", found_index=0).wait("exists", timeout=60)
        assert not ready.exists(), "the prepared update is still there, and would be installed at every start"
        picture("8-updated-by-itself")
    except BaseException:
        picture("failure")
        raise
    finally:
        if player:
            player.kill()
        for log in (DATA / "lingua.log", DATA / "crash.log"):
            if log.exists():
                print(f"--- {log.name}\n{log.read_text(encoding='utf-8')[-6000:]}")

    step("uninstall while it is running")
    subprocess.run([EXE.parent / "unins000.exe", "/VERYSILENT", "/SUPPRESSMSGBOXES"], check=True, timeout=120)
    wait("the program is gone", lambda: not running() and not EXE.exists(), 60)
    assert not (DATA / "models").exists(), "the models were left behind"
    assert (DATA / "settings.json").exists(), "the settings must survive"
    step("passed")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    folder = Path(sys.argv[2])
    folder.mkdir(parents=True, exist_ok=True)
    main(str(Path(sys.argv[1]).resolve()), folder)
