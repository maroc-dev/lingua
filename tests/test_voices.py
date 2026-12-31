import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtWidgets import QApplication, QComboBox, QPushButton, QSlider

from lingua import models, settings, source_dialog, speakers, voices
from lingua.models import LANGUAGES
from lingua.pages import pronunciation
from voxgo.audio import process_loopback
from voxgo.audio.capture import AudioConfig

VOICES = [("token-ja", "Haruka", {"ja"}), ("token-ja2", "Ayumi", {"ja"}), ("token-en", "Zira", {"en"})]
linux = pytest.mark.skipif(sys.platform == "win32", reason="uses the fake speaker")
windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    monkeypatch.setattr(speakers, "usable", lambda key: False)  # only the voices of Windows, see test_speakers.py


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


@pytest.fixture
def fake(monkeypatch):
    """A fake SAPI: `log` holds what the worker did with each fresh voice."""
    state = SimpleNamespace(log=[], broken=set(), unplayable=set(), fail_once=set(), done=threading.Event(),
                            hold=threading.Event(), entered=threading.Event(), com=[], com_fails=0)
    state.hold.set()

    class Speaker:
        def __init__(self, token, rate):
            state.log.append(("new", token, rate))
            state.entered.set()
            state.hold.wait(2)
            if token in state.broken or token in state.fail_once:
                state.fail_once.discard(token)
                raise OSError("cannot create")
            self.token = token

        def speak(self, text):
            state.log.append(("speak", self.token, text))

        def wait(self, ms):
            if self.token in state.unplayable:
                raise OSError("no sound device")
            return state.done.wait(ms / 1000)

        def stop(self):
            state.log.append(("stop", self.token))

        def close(self):
            state.log.append(("close", self.token))

    def com_start():
        if state.com_fails:
            state.com_fails -= 1
            raise OSError("no COM")
        state.com.append(("start", threading.get_ident()))

    monkeypatch.setattr(voices, "installed", lambda: VOICES)
    monkeypatch.setattr(voices, "Speaker", Speaker)
    monkeypatch.setattr(voices, "com_start", com_start)
    monkeypatch.setattr(voices, "com_end", lambda: state.com.append(("end", threading.get_ident())))
    state.said = lambda: [entry[1:] for entry in state.log if entry[0] == "speak"]
    return state


def speaker(**saved):
    speech = voices.Voices(settings.Settings(**saved))
    messages = []
    speech.failed.connect(messages.append, Qt.DirectConnection)
    return speech, messages


def wait_for(check):
    deadline = time.monotonic() + 2
    while not check() and time.monotonic() < deadline:
        time.sleep(0.005)
    return check()


def test_speed_maps_to_sapi_steps():
    assert [voices.sapi_rate(speed) for speed in (0.5, 1.0, 1.5, 0.1, 9)] == [-6, 0, 4, -6, 4]


def test_voices_match_any_region(fake):
    speech = voices.Voices(settings.Settings())
    assert speech.available("ja") and speech.available("en") and not speech.available("ko")
    assert [name for _, name in speech.choices("ja")] == ["Haruka", "Ayumi"]


class Registry:
    """Enough of winreg for installed(); QueryInfoKey gives a stale count like a voice removed mid-read."""
    HKEY_LOCAL_MACHINE = "HKLM"

    def __init__(self, tree):
        self.tree = {"HKLM": tree}

    def OpenKey(self, parent, path):
        node = self.tree["HKLM"] if parent == "HKLM" else parent.node
        for part in path.split("\\"):
            if not isinstance(node, dict) or part not in node:
                raise FileNotFoundError(path)
            node = node[part]
        return Key(node)

    def QueryInfoKey(self, key):
        return len(key.node) + 1, 0, 0

    def EnumKey(self, key, index):
        names = [name for name, value in key.node.items() if isinstance(value, dict)]
        if index >= len(names):
            raise OSError(259, "No more data is available")
        return names[index]

    def QueryValueEx(self, key, name):
        if name not in key.node:
            raise FileNotFoundError(name)
        return key.node[name], 1


class Key:
    def __init__(self, node):
        self.node = node

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


def registry(monkeypatch, onecore, classic):
    def tokens(found):
        return {key: {"Attributes": attributes} for key, attributes in found.items()}
    tree = {"SOFTWARE": {"Microsoft": {"Speech_OneCore": {"Voices": {"Tokens": tokens(onecore)}},
                                       "Speech": {"Voices": {"Tokens": tokens(classic)}}}}}
    monkeypatch.setattr(voices, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setitem(sys.modules, "winreg", Registry(tree))
    return voices.installed()


def names(found):
    return [(name, sorted(codes)) for _, name, codes in found]


def test_only_voices_microsoft_ships(monkeypatch):
    found = registry(monkeypatch, {"MSTTS_JA": {"Name": "Haruka", "Language": "411"}},
                     {"Zira": {"Name": "Zira", "Language": "409", "Vendor": "Microsoft"},
                      "Cloud": {"Name": "Joanna", "Language": "409", "Vendor": "Amazon", "Online": "1"},
                      "Nameless": {"Name": "Ivy", "Language": "409"}})
    assert names(found) == [("Haruka", ["ja"]), ("Zira", ["en"])]
    assert found[1][0] == "HKEY_LOCAL_MACHINE\\" + voices.CLASSIC + "\\Zira"


def test_portuguese_and_german_voices_from_any_region(monkeypatch):
    lcids = {"Maria": "416", "Helia": "816", "Hedda": "407", "Michael": "C07"}
    found = registry(monkeypatch, {name: {"Name": name, "Language": lcid} for name, lcid in lcids.items()}, {})
    assert names(found) == [("Maria", ["pt"]), ("Helia", ["pt"]), ("Hedda", ["de"]), ("Michael", ["de"])]
    assert set(voices.LANGUAGE_IDS.values()) == set(pronunciation.SAMPLES) == set(LANGUAGES)


@linux
def test_a_saved_cloud_voice_is_ignored(fake):
    fake.done.set()
    speech, messages = speaker(voices={"en": "cloud-token"})
    speech.say("private subtitle", "en")
    assert wait_for(lambda: fake.said() == [("token-en", "private subtitle")])
    assert not [entry for entry in fake.log if "cloud-token" in entry]
    speech.close()


def test_same_name_in_two_languages_and_a_voice_removed_while_reading(monkeypatch):
    found = registry(monkeypatch, {"A": {"Name": "Ana", "Language": "409"},
                                   "Odd": {"Name": "Odd", "Language": 0x409},
                                   "B": {"Name": "Ana", "Language": "411;C11"},
                                   "Gone": {}},
                     {"A": {"Name": "Ana", "Language": "409", "Vendor": "Microsoft"}})
    assert names(found) == [("Ana", ["en"]), ("Ana", ["ja"])]


@linux
def test_say_returns_at_once_keeps_only_the_newest_and_is_plain_text(fake):
    fake.done.set()
    fake.hold.clear()
    speech, _ = speaker(voices={"ja": "token-ja2"}, voice_rate=1.5)
    speech.say("一", "ja")
    assert fake.entered.wait(2)  # the worker holds the first request
    for text in ("二", "三", "<speak>四</speak>" + "x" * 600):
        started = time.perf_counter()
        speech.say(text, "ja")
        assert time.perf_counter() - started < 0.005
    fake.hold.set()
    assert wait_for(lambda: fake.said())
    [(token, text)] = fake.said()
    assert token == "token-ja2" and text.startswith("<speak>四") and len(text) == voices.LONGEST
    assert ("new", "token-ja2", 4) in fake.log
    speech.close()


@linux
def test_what_was_read_aloud_is_not_kept(fake):
    fake.done.set()
    speech, _ = speaker()
    speech.say("a secret", "en")
    assert wait_for(lambda: fake.log and fake.log[-1][0] == "close")

    def kept():
        frame, found = sys._current_frames().get(speech._thread.ident), []
        while frame:
            found += [value for name, value in frame.f_locals.items() if name in ("job", "text")]
            frame = frame.f_back
        return found

    try:
        assert wait_for(lambda: not any(kept())), kept()
    finally:
        speech.close()


def test_one_failure_does_not_spoil_the_next_request(fake):
    fake.done.set()
    fake.fail_once.add("token-en")
    speech, messages = speaker()
    speech.say("first", "en")
    assert wait_for(lambda: messages == [voices.FAILED])
    for number in range(5):
        speech.say(f"again {number}", "en")
        assert wait_for(lambda: len(fake.said()) == number + 1)
    assert messages == [voices.FAILED]
    speech.close()


@linux
def test_the_next_voice_takes_over_and_failure_is_reported_once(fake):
    fake.done.set()
    fake.broken.add("token-ja")
    speech, messages = speaker()
    speech.say("one", "ja")
    assert wait_for(lambda: fake.said() == [("token-ja2", "one")])
    fake.unplayable.add("token-ja2")
    speech.say("secret words", "ja")
    assert wait_for(lambda: messages)
    time.sleep(0.05)
    assert messages == [voices.FAILED] and "secret" not in messages[0]
    assert fake.log.count(("close", "token-ja2")) == 2  # every fresh voice is let go
    speech.close()


@linux
def test_a_new_request_or_empty_text_stops_the_old_one(fake):
    speech, messages = speaker()
    speech.say("long sentence", "en")
    assert wait_for(lambda: fake.said())
    speech.say("annyeong", "ko")  # no Korean voice
    assert wait_for(lambda: ("close", "token-en") in fake.log and messages == [voices.FAILED])
    assert fake.log.index(("stop", "token-en")) < fake.log.index(("close", "token-en"))
    fake.log.clear()
    speech.say("long sentence", "en")
    assert wait_for(lambda: fake.said())
    speech.say("", "en")
    assert wait_for(lambda: ("close", "token-en") in fake.log)
    assert ("stop", "token-en") in fake.log and [entry[0] for entry in fake.log].count("new") == 1
    speech.close()


@linux
def test_close_returns_at_once_and_nothing_speaks_after(fake):
    speech, _ = speaker()
    speech.say("long sentence", "en")
    assert wait_for(lambda: fake.said())
    started = time.perf_counter()
    speech.close()
    assert time.perf_counter() - started < 0.005
    assert wait_for(lambda: fake.log[-2:] == [("stop", "token-en"), ("close", "token-en")])

    fake.log.clear()
    fake.entered.clear()
    fake.hold.clear()
    speech, _ = speaker()
    speech.say("hello", "en")
    assert fake.entered.wait(2)  # the voice is being made
    speech.close()
    speech.say("after", "en")
    fake.hold.set()
    assert wait_for(lambda: ("close", "token-en") in fake.log)
    assert not fake.said()


@linux
def test_com_that_fails_to_start_does_not_strand_the_next_request(fake):
    fake.done.set()
    fake.com_fails = 3
    speech, messages = voices.Voices(settings.Settings()), []

    def failed(message):
        messages.append(message)
        if len(messages) == 3:
            for text in ("older", "newest"):  # while the failure is still being reported
                speech.say(text, "en")
    speech.failed.connect(failed, Qt.DirectConnection)
    speech.say("", "en")  # only stops, so there is nothing to fail
    for number in range(3):
        speech.say("lost", "en")
        assert wait_for(lambda: len(messages) == number + 1)
    assert wait_for(lambda: fake.said() == [("token-en", "newest")])
    assert messages == [voices.FAILED] * 3 and speech._jobs.empty()
    fake.broken.add("token-en")
    speech.say("two", "en")  # creation fails, COM still ends on that thread
    assert wait_for(lambda: len(messages) == 4)
    speech.close()
    assert wait_for(lambda: len(fake.com) == 2)
    (start, first), (end, last) = fake.com
    assert (start, end) == ("start", "end") and first == last


@linux
@pytest.mark.parametrize("stop_works", [True, False])
def test_a_voice_that_fails_while_speaking_is_stopped_before_the_next_one(fake, monkeypatch, stop_works):
    fake.done.set()
    fake.unplayable.add("token-ja")
    if not stop_works:
        def stop(self):
            fake.log.append(("stop", self.token))
            raise OSError("no sound device")
        monkeypatch.setattr(voices.Speaker, "stop", stop)
    speech, messages = speaker()
    speech.say("one", "ja")
    assert wait_for(lambda: fake.log[-1] == ("close", "token-ja2"))
    assert [entry[:2] for entry in fake.log] == [
        ("new", "token-ja"), ("speak", "token-ja"), ("stop", "token-ja"), ("close", "token-ja"),
        ("new", "token-ja2"), ("speak", "token-ja2"), ("close", "token-ja2")]
    assert not messages
    speech.close()


def page(qt, monkeypatch, found):
    reads = []
    monkeypatch.setattr(voices, "installed", lambda: reads.append(1) or found)
    spoken, opened = [], []
    monkeypatch.setattr(pronunciation.QDesktopServices, "openUrl", opened.append)
    speech = SimpleNamespace(say=lambda *job: spoken.append(job))
    app = SimpleNamespace(settings=settings.Settings(voices={"ja": "token-ja2"}), voices=speech, save_soon=lambda: None)
    result = pronunciation.Pronunciation(app)
    result.opened()
    assert len(reads) == 1
    result.resize(640, 760)
    return result, app, spoken, opened


def test_page_with_voices(qt, monkeypatch):
    view, app, spoken, opened = page(qt, monkeypatch, VOICES)
    japanese = [box for box in view.findChildren(QComboBox) if box.accessibleName() == "Japanese voice"][0]
    assert japanese.currentData() == "token-ja2"
    japanese.setCurrentIndex(0)
    assert app.settings.voices["ja"] == "token-ja"
    buttons = {button.accessibleName(): button for button in view.findChildren(QPushButton)}
    buttons["Try the Japanese voice"].click()
    assert spoken == [(pronunciation.SAMPLES["ja"], "ja")]
    buttons["Add a Korean voice"].click()
    assert opened == [QUrl("ms-settings:speech")]
    speed = view.findChild(QSlider)
    assert (speed.minimum(), speed.maximum(), speed.accessibleName()) == (50, 150, "Speed")
    speed.setValue(80)
    assert app.settings.voice_rate == 0.8


def test_page_without_voices(qt, monkeypatch):
    view, *_ = page(qt, monkeypatch, [])
    assert not view.findChildren(QComboBox)
    assert len([button for button in view.findChildren(QPushButton) if button.text() == "Open Speech settings"]) == len(LANGUAGES)


@windows
def test_installed_voices_are_read_from_windows():
    assert voices.uninitialize.restype is None
    for token, name, codes in voices.installed():
        assert token.startswith("HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech") and name
        assert codes <= set(voices.LANGUAGE_IDS.values())


def loudest(heard, start, end):
    """The peak of what was recorded between two moments; no sound data at all is a failure."""
    pcm = b"".join(data for at, data in heard if start <= at <= end)
    assert pcm, "nothing was recorded"
    return int(np.abs(np.frombuffer(pcm, dtype=np.int16).astype(int)).max())


# Speaks like the app, but in a process of its own, so that this test can play a sound that must be recorded.
SAY = """
import sys
from PyQt5.QtCore import Qt
from lingua import settings, speakers, voices
token, language, text = sys.argv[1:]
own = token == "darian:clear"
voices.installed = lambda: [] if own else [(token, "the only voice", {language})]
speakers.usable = lambda key: own and key == "darian"
kind = speakers if own else voices
class Speaker(kind.Speaker):
    def __init__(self, chosen, *more):
        super().__init__(chosen, *more)
        self.chosen = chosen
    def speak(self, text):
        print("speaks", flush=True)
        super().speak(text)
    def wait(self, ms):
        done = super().wait(ms)
        if done:
            print("done", self.chosen, flush=True)
        return done
kind.Speaker = Speaker
speech = voices.Voices(settings.Settings())
speech.failed.connect(lambda message: print("failed", flush=True), Qt.DirectConnection)
print("ready", flush=True)
sys.stdin.readline()
speech.say(text, language)
sys.stdin.readline()
"""


@pytest.mark.skipif(sys.platform != "win32" or not os.environ.get("LINGUA_SOUND_TESTS"),
                    reason="needs Windows with a sound card and LINGUA_SOUND_TESTS=1")
@pytest.mark.parametrize("root", [voices.CLASSIC, voices.ONECORE, "darian"], ids=["classic", "onecore", "darian"])
def test_whole_pc_capture_leaves_our_voice_out(root):
    import winsound

    token, language = next(((token, sorted(codes)[0]) for token, _, codes in voices.installed()
                            if token.split("\\", 1)[1].startswith(root) and codes), (None, None))
    if root == "darian" and speakers._library("darian").exists():
        token, language = "darian:clear", "en"
    if token is None:
        pytest.skip("no such voice installed")
    repo = Path(__file__).resolve().parents[1]
    process = subprocess.Popen([sys.executable, "-c", SAY, token, language, pronunciation.SAMPLES[language]], cwd=repo,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                               env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(repo)})
    cancel, recorders = threading.Event(), {}

    def play():
        """A sound from this process: only the recording of everything else may hear it."""
        start = time.monotonic()
        winsound.PlaySound(str(repo / "tests" / "data" / "en.wav"), winsound.SND_FILENAME)
        end = time.monotonic()
        time.sleep(1)  # let it fade before the next sound
        return start, end
    try:
        assert process.stdout.readline().strip() == "ready"
        # Both on their own threads like in the app, because Qt claims the main one; both hear the same sounds.
        for exclude in (True, False):
            ready, heard = threading.Event(), []
            worker = threading.Thread(target=process_loopback.stream_process, args=(
                process.pid, cancel, ready.set, lambda data, heard=heard: heard.append((time.monotonic(), data)), exclude))
            worker.start()
            recorders[exclude] = ready, heard, worker
        assert all(ready.wait(5) for ready, _, _ in recorders.values())
        before = play()
        process.stdin.write("\n")
        process.stdin.flush()
        assert process.stdout.readline().strip() == "speaks"
        start = time.monotonic()
        assert process.stdout.readline().strip() == f"done {token}"
        spoken = start, time.monotonic()
        time.sleep(1)
        after = play()
    finally:
        cancel.set()
        for _, _, worker in recorders.values():
            worker.join(10)
        process.kill()
        process.communicate()

    everything_else, voice = recorders[True][1], recorders[False][1]
    assert loudest(voice, *spoken) > 1000
    assert loudest(everything_else, *before) > 1000 and loudest(everything_else, *after) > 1000
    assert loudest([(spoken[0], b"\0\0"), *everything_else], *spoken) < 50  # Windows may send nothing while it is silent


@pytest.fixture
def running(monkeypatch):
    """The programs that run: (name, start time) by process number, each with the one that started it."""
    us = os.getpid()
    programs = {4: (0, "Explorer.exe", 1), 5: (4, "Steam.exe", 2), us: (5, "Lingua.exe", 3), 7: (4, "Game.exe", 4),
                8: (99, "Old.exe", 5)}
    monkeypatch.setattr(process_loopback, "support_error", lambda: "")
    monkeypatch.setattr(process_loopback, "_processes", lambda: [(pid, row[0], row[1]) for pid, row in programs.items()])
    monkeypatch.setattr(process_loopback, "process_identity", lambda pid: pid in programs and {
        "pid": pid, "path": f"C:/{programs[pid][1]}", "started": programs[pid][2]} or None)
    return programs


def test_no_app_that_contains_lingua_is_recorded(running):
    for name in ("Explorer", "Steam", "Lingua"):
        capture = process_loopback.ProcessAudioCapture(AudioConfig(source_mode="process", process_path=f"c:/{name}.exe"))
        with pytest.raises(process_loopback.OwnVoice, match="itself" if name == "Lingua" else "started Lingua"):
            capture.start()
    assert process_loopback.resolve_target(SimpleNamespace(process_path="C:/Game.exe"))["pid"] == 7
    running[5] = (8, *running[5][1:])  # what started Steam is closed, and Windows gave its number to a newer program
    assert process_loopback.resolve_target(SimpleNamespace(process_path="C:/Old.exe"))["pid"] == 8


def test_the_form_says_why_an_app_cannot_be_chosen(qt, running, monkeypatch):
    monkeypatch.setattr(models, "installed", lambda key: True)
    monkeypatch.setattr(source_dialog, "list_applications", lambda: [{"path": f"C:/{name}.exe"} for name in ("Steam", "Game")])
    form = source_dialog.SourceDialog(settings.Settings(ready=True))
    for path, reason in (("C:/Steam.exe", "started Lingua"), ("C:/Game.exe", ""), ("C:/Steam.exe", "started Lingua"), ("", "")):
        form.app.setCurrentIndex(form.app.findData(path))
        assert form.go.isEnabled() is not bool(reason) and reason in form.summary.text()
    saved = settings.Source("Steam", "C:/Steam.exe")
    form = source_dialog.SourceDialog(settings.Settings(ready=True), saved)
    assert "started Lingua" in form.summary.text() and form.app.currentData() == saved.path
    form.go.click()  # its other settings can still change
    assert form.result() and saved.path == "C:/Steam.exe"


@windows
def test_windows_program_that_started_us_is_refused(tmp_path):
    starter = shutil.copy(os.environ["COMSPEC"], tmp_path / "starter.exe")
    code = "import sys; from voxgo.audio import process_loopback; print(process_loopback.own_voice_problem(sys.argv[1]))"
    script = tmp_path / "ask.py"
    script.write_text(code, encoding="utf-8")
    repo = Path(__file__).resolve().parents[1]
    said = subprocess.run([starter, "/d", "/c", sys.executable, str(script), starter], cwd=repo, text=True, timeout=60,
                          stdout=subprocess.PIPE, env={**os.environ, "PYTHONPATH": str(repo)})
    assert "started Lingua" in said.stdout
