import os
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtWidgets import QApplication, QComboBox, QPushButton, QSlider

from lingua import settings, voices
from lingua.models import LANGUAGES
from lingua.pages import pronunciation

VOICES = [("token-ja", "Haruka", {"ja"}), ("token-ja2", "Ayumi", {"ja"}), ("token-en", "Zira", {"en"})]
linux = pytest.mark.skipif(sys.platform == "win32", reason="uses the fake speaker")
windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))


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
def test_com_starts_and_ends_once_per_thread(fake):
    fake.done.set()
    fake.com_fails = 1
    fake.broken.add("token-en")
    speech, messages = speaker()
    speech.say("one", "en")
    assert wait_for(lambda: messages == [voices.FAILED])
    assert wait_for(lambda: not speech._thread.is_alive())
    speech.say("two", "en")  # creation fails, COM still ends on that thread
    assert wait_for(lambda: len(messages) == 2)
    speech.close()
    assert wait_for(lambda: len(fake.com) == 2)
    (start, first), (end, last) = fake.com
    assert (start, end) == ("start", "end") and first == last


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


def first_voice(root):
    return next(((token, codes) for token, _, codes in voices.installed() if token.split("\\", 1)[1].startswith(root)
                 and codes), None)


@pytest.mark.skipif(sys.platform != "win32" or not os.environ.get("LINGUA_SOUND_TESTS"),
                    reason="needs Windows with a sound card and LINGUA_SOUND_TESTS=1")
@pytest.mark.parametrize("root", [voices.CLASSIC, voices.ONECORE], ids=["classic", "onecore"])
def test_whole_pc_capture_leaves_our_voice_out(root, monkeypatch):
    from voxgo.audio import process_loopback
    voice = first_voice(root)
    if voice is None:
        pytest.skip("no such voice installed")
    token, codes = voice
    language = sorted(codes)[0]
    finished = threading.Event()

    class Speaker(voices.Speaker):
        def wait(self, ms):
            done = super().wait(ms)
            if done:
                finished.set()
            return done
    monkeypatch.setattr(voices, "Speaker", Speaker)
    speech, messages = speaker(voices={language: token})
    cancel, recorders = threading.Event(), {}
    # Both on their own threads like in the app, because Qt claims the main one; both hear the same utterance.
    for exclude in (True, False):
        ready, heard = threading.Event(), []
        worker = threading.Thread(target=process_loopback.stream_process,
                                  args=(os.getpid(), cancel, ready.set, heard.append, exclude))
        worker.start()
        recorders[exclude] = ready, heard, worker
    try:
        assert all(ready.wait(5) for ready, _, _ in recorders.values())
        speech.say(pronunciation.SAMPLES[language], language)
        assert finished.wait(20) and not messages
        assert all(worker.is_alive() for _, _, worker in recorders.values())
    finally:
        cancel.set()
        for _, _, worker in recorders.values():
            worker.join(10)
        speech.close()

    def loudest(heard):
        return int(np.abs(np.frombuffer(b"".join(heard) or b"\0\0", dtype=np.int16).astype(int)).max())
    assert loudest(recorders[False][1]) > 1000
    assert loudest(recorders[True][1]) < 50
