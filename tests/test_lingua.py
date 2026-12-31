import hashlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PyQt5.QtCore import QPoint, QRect
from PyQt5.QtGui import QContextMenuEvent
from PyQt5.QtWidgets import QApplication, QMenu, QMessageBox

from lingua import app, engine, hotkeys, identity, models, overlay, settings, source_dialog, theme, translate, window
from lingua.discord import Speaker, Speakers
from lingua.history import History
from lingua.pages import dashboard
from lingua.paths import asset
from voxgo.audio.process_loopback import root_process


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    return tmp_path


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


def test_every_language_pair_has_a_translation_model():
    for pair in models.ALL_PAIRS:
        assert models.options(*pair)


def test_portuguese_and_german_use_the_small_models_first():
    for pair in ("en-pt", "pt-en", "en-de", "de-en"):
        assert models.options(*pair.split("-")) == [f"opus-{pair}", "m2m100", "m2m100-large"]
        assert models.size(f"opus-{pair}") < 90e6
    assert models.options("pt", "de") == ["m2m100", "m2m100-large"]


@pytest.mark.parametrize("pair, text, sent", [
    ("en-pt", "Can you hear me? I am here.", [[">>pt_br<<", "Can you hear me?", "</s>"], [">>pt_br<<", "I am here.", "</s>"]]),
    ("en-de", "I met Mr. Smith there. He left!", [["I met Mr. Smith there.", "</s>"], ["He left!", "</s>"]]),
    ("de-en", " Los ", [["Los", "</s>"]]),
    ("de-en", "Hallo! ... Wo?", [["Hallo!", "</s>"], ["Wo?", "</s>"]]),
    ("en-zh", "Wait. I need ammo.", [["<unk>", "Wait.", "</s>"], ["<unk>", "I need ammo.", "</s>"]]),
    ("pt-en", "", []),
    ("en-pt", '"..."', []),
    ("pt-de", "?!", []),
    ("de-pt", "Na? Los!", [["__de__", "Na? Los!", "</s>"]])])
def test_every_sentence_is_translated_and_the_language_word_stays_hidden(monkeypatch, pair, text, sent):
    translator, seen = fake_translator(monkeypatch, lambda part: part)
    source, target = pair.split("-")
    assert translator.translate(text, source, target) == text.strip()
    assert seen == sent


def fake_translator(monkeypatch, answer):
    seen = []

    def translate_batch(batch, target_prefix, **_):
        seen.extend(batch)
        return [SimpleNamespace(hypotheses=[(target_prefix[0] if target_prefix else []) + [answer(part[-2])]]) for part in batch]
    pieces = SimpleNamespace(encode=lambda part, out_type: [part], decode=" ".join)
    translator = translate.Translator()
    monkeypatch.setattr(translator, "_engine", lambda key: (
        SimpleNamespace(translate_batch=translate_batch), pieces, pieces, key.startswith("m2m"), {}))
    return translator, seen


def test_nothing_the_model_adds_reaches_the_subtitle(monkeypatch):
    answers = {"Hello!": "Olá! >>pt_br<<", "Please.": "Por favor. Não.", "No!": "Não! Não!"}
    translator, seen = fake_translator(monkeypatch, lambda part: answers.get(part, part))
    assert translator.translate("Hello! >>pt_br<<", "en", "pt") == "Olá!"
    assert ">>" not in "".join(part[-2] for part in seen)
    assert translator.translate("No! Please.", "en", "pt") == "Não! Por favor."
    answers["Where are you?"] = "你在哪里? ! !"
    assert translator.translate("Where are you?", "en", "zh") == "你在哪里?"
    answers["小心有人！"] = "Watch out! Someone's here."  # Chinese has no spaces, so this is more than one word
    assert translator.translate("小心有人！", "zh", "en") == "Watch out! Someone's here."


def test_only_simplified_chinese_is_allowed():
    for piece in ("▁我们", "嗨", "Minecraft", "！", "？", "。", "，", "“", "…", "—", "·", "3", "é", "</s>"):
        assert not translate.not_simplified(piece), piece
    for piece in ("我們", "麽", "說", "е", "禲", "\ue019", "か", "안"):
        assert translate.not_simplified(piece), piece


@pytest.mark.parametrize("language, parts", [
    ("en", ["Run.", "The door is closing."]),
    ("en", ["I'm out.", "Cover me."]),
    ("en", ["He said “wait.”", "Then he ran."]),
    ("en", ["“One!”", "“Two!”"]),
    ("en", ['"Stop!" he said.', "Nobody moved."]),
    ("en", ["What?!", "No!"]),
    ("en", ["Wait...", "They are here."]),
    ("en", ["Well... maybe not."]),
    ("en", ["Should we attack?", "..."]),
    ("en", ["Go! ", "—"]),
    ("en", ["I was talking to Prof. Smith."]),
    ("en", ["J. K. Rowling met Samuel L. Jackson.", "J.R.R. Tolkien did not."]),
    ("en", ["I joined the U.S. Army.", "I live in the U.S.", "My name is John."]),
    ("en", ["Go to site B.", "Rush!", "Press E.", "Now!"]),
    ("en", ["You have approx. 2.5 minutes, i.e. nothing.", "Bring food, etc.", "We leave at 5 p.m.", "Hurry!"]),
    ("en", ["No.", "No. 5 is ours."]),
    ("de", ["Er ist tot.", "Lauf weg."]),
    ("de", ["Er sagt „Halt!“", "Sie schießt."]),
    ("de", ["Er ist der 1000. Besucher."]),
    ("de", ["Heute, 12. Mai, ist frei.", "Es ist 2024.", "Los!"]),
    ("de", ["Nimm Obst, z. B. Äpfel, u. a. Birnen.", "Frag Prof. Dr. Klein."]),
    ("pt", ["Estou bem.", "Ele morreu.", "É.", "O Sr. Silva, p. ex. ele."]),
    ("pt", ["Ele disse «pare!»", "Ela atirou."]),
    ("ru", ["Я вижу его.", "Не стреляй.", "Это я.", "Возьми еду и т. д.", "Мы ждём."]),
    ("ru", ["А. С. Пушкин был на ул. Ленина."]),
    ("ko", ["그는 죽었어.", "도망쳐!"]),
    ("ko", ['그가 "멈춰!" 했어.', "그녀는 쐈어."])])
def test_every_sentence_is_found_and_names_stay_whole(language, parts):
    parts = [part.strip() for part in parts]
    assert translate.sentences(" ".join(parts), language) == parts


@pytest.mark.parametrize("space", ["", " "])
def test_chinese_sentences_need_no_space(space):
    for parts in (["快跑！", "不要回头！"], ["快跑!", "不要回头!"], ["他说：“站住！”", "她开枪了。"], ["等等……", "只要2.5元。"]):
        assert translate.sentences(space.join(parts), "zh") == parts


def test_picker_shows_size_and_other_languages():
    assert models.describe("fugumt-en-ja", "en", "ja") == (
        "FuguMT (recommended)", "124 MB", "Fast.\nEnglish to Japanese only.")
    title, size, note = models.describe("m2m100", "en", "ja")
    assert (title, size) == ("M2M100", "496 MB") and note.endswith("\nAlso supports Chinese, Korean, Russian, Portuguese, German.")


@pytest.mark.parametrize("sent, works", [(b"good", True), (b"evil", False), (b"go", False), (b"good+more", False)])
def test_download_is_only_kept_when_it_matches(monkeypatch, data, sent, works):
    good = models.File("model.bin", 4, hashlib.sha256(b"good").hexdigest())
    monkeypatch.setitem(models.SPEECH, "fake", models.Model("Fake", "", frozenset(), "a/b", "rev", "MIT", (good,)))
    monkeypatch.setattr(models.urllib.request, "urlopen", lambda *_, **__: io.BytesIO(sent))
    if works:
        models.download("fake")
    else:
        with pytest.raises(OSError):
            models.download("fake")
    assert models.installed("fake") is works
    assert [item.name for item in (data / "models").iterdir()] == (["fake"] if works else [])


def test_a_waiting_download_says_what_it_waits_for_and_can_be_cancelled_at_once(qt, monkeypatch):
    going, go = threading.Event(), threading.Event()

    class Slow(io.BytesIO):
        def read(self, size=-1):
            going.set()
            go.wait(10)
            return super().read(size)
    good = models.File("model.bin", 4, hashlib.sha256(b"good").hexdigest())
    for key in ("first", "second"):
        monkeypatch.setitem(models.SPEECH, key, models.Model(key.title(), "", frozenset(), "a/b", "rev", "MIT", (good,)))
    monkeypatch.setattr(models.urllib.request, "urlopen", lambda *_, **__: Slow(b"good"))
    first = threading.Thread(target=models.download, args=("first",))
    first.start()
    try:
        assert going.wait(5)
        form = source_dialog.SourceDialog(settings.Settings())
        monkeypatch.setattr(form, "_missing", lambda: ["second"])
        form.go.click()

        def until(done):
            end = time.monotonic() + 3
            while not done():
                assert time.monotonic() < end
                qt.processEvents()
        until(lambda: form.summary.text() == "Waiting for the download of First")
        form.cancel.click()
        until(lambda: form.cancel.isEnabled() and not form._job)
        form.go.click()  # and once more, to the end
        until(lambda: form.summary.text() == "Waiting for the download of First")
    finally:
        go.set()
        first.join(5)
    until(lambda: form.result())
    assert models.installed("first") and models.installed("second")


def test_settings_survive_a_restart():
    saved = settings.Settings(ready=True, sources=[
        settings.Source("Game", "C:/game.exe", learn="ko"), settings.Source("Chat", listen="pt", learn="de")])
    saved.sources[0].place.x = 0.1
    settings.save(saved)
    assert settings.load() == saved


def test_wrong_values_are_ignored_and_a_broken_file_is_kept(data):
    file = data / "settings.json"
    file.write_text(json.dumps({"ready": "yes", "new": 1, "sources": [{"name": "Game", "look": {"lines": "x"}}]}))
    loaded = settings.load()
    assert loaded.ready is False and loaded.sources[0].look.lines == settings.Look().lines
    file.write_text("{half a fi")
    assert settings.load() == settings.Settings()
    assert (data / "settings.broken.json").read_text() == "{half a fi"


def test_a_damaged_settings_file_is_told_with_the_name_of_the_kept_one(qt, data, monkeypatch):
    told = []
    monkeypatch.setattr(app.QSystemTrayIcon, "showMessage", lambda icon, *message: told.append(message[:2]))
    (data / "settings.broken.json").write_text("an older one")
    (data / "settings.json").write_text("{half a fi")
    app.App(qt).tray.hide()
    assert len(told) == 1 and "could not be read" in told[0][0] and "settings.broken2.json" in told[0][1]
    app.App(qt).tray.hide()
    assert len(told) == 1  # the next start has nothing to tell


def test_settings_load_never_stops_the_start(data, monkeypatch):
    file = data / "settings.json"
    file.write_text('{"hide_hotkey": "Hyper+Q", "voice_rate": 1e999, "sources": [7, {"path": "C:/x.exe"}, {"name": "Game", "look": '
                    '{"font_size": 500, "seconds": -3, "background_opacity": 1e999}}], "layouts": [{"name": 5}, '
                    '{"name": "Film", "sources": {"x": {"look": {"lines": 99}}}}]}')
    loaded = settings.load()
    assert loaded.hide_hotkey == "Ctrl+Alt+H" and loaded.voice_rate == 1.0
    look = loaded.sources[0].look
    assert [source.name for source in loaded.sources] == ["Game"] and (look.font_size, look.seconds) == (48, 2)
    assert look.background_opacity == settings.Look().background_opacity
    assert [profile.name for profile in loaded.layouts] == ["Film"] and loaded.layouts[0].sources["x"]["look"].lines == 4
    for text in ("{one", "{two"):
        file.write_text(text)
        assert settings.load() == settings.Settings()
    assert (data / "settings.broken.json").read_text() == "{one" and (data / "settings.broken2.json").read_text() == "{two"
    file.write_text('{"ready": true}')
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", lambda *_, **__: (_ for _ in ()).throw(PermissionError("denied")))
        assert settings.load() == settings.Settings() and settings.unreadable
        with pytest.raises(OSError):
            settings.save(settings.Settings())
    assert file.read_text() == '{"ready": true}' and settings.load().ready


def test_one_damaged_source_or_profile_is_dropped_alone(data):
    good = {"name": "Good", "path": "C:/good.exe", "id": "good"}
    (data / "settings.json").write_text(json.dumps({"layouts": 123, "sources": [
        good, {"name": "Path", "path": 5}, {"name": "Broken", "path": "bad\ud800.exe"}, {"name": "All"},
        {"name": "Big", "look": {"font_size": 10 ** 350}, "place": {"x": -10 ** 400}},
        {"name": "Words", "listen": "xx", "learn": 3, "custom_name": "Name\ud800"}, {**good, "name": "Twin"}]}))
    loaded = settings.load()
    names = {source.name: source for source in loaded.sources}
    assert list(names) == ["Good", "All", "Big", "Words"] and loaded.layouts == []  # four at most
    assert names["All"].path == "" and names["Big"].look.font_size == 48 and names["Big"].place.x == 0
    assert (names["Words"].listen, names["Words"].learn, names["Words"].custom_name) == ("en", "ja", "")
    (data / "settings.json").write_text(json.dumps({"sources": [good, {**good, "name": "Twin"}],
                                                    "layouts": [{"name": "Bad\ud800"}, {"name": "Fine"}]}))
    loaded = settings.load()
    assert [source.id for source in loaded.sources][0] == "good" and len({s.id for s in loaded.sources}) == 2
    assert [profile.name for profile in loaded.layouts] == ["Fine"]
    settings.save(loaded)


def test_damaged_records_never_reach_the_running_app(data, qt):
    (data / "settings.json").write_text(json.dumps({"ready": True, "sources": [
        {"name": "Game", "id": "game"}, {"name": "Chat", "id": "game"}, {"name": "Words", "listen": "xx"}]}))
    lingua = app.App(qt)
    lingua.tray.hide()
    assert len(lingua.overlays) == 3
    lingua.remove_source(lingua.settings.sources[1])
    lingua.toggle_visible()
    lingua.save()
    assert [source.name for source in settings.load().sources] == ["Game", "Words"]
    lingua.window.close()


def test_a_missing_speech_model_becomes_the_default(data):
    (data / "settings.json").write_text('{"speech_model": "missing"}')
    assert settings.load().speech_model == settings.Settings.speech_model


@pytest.mark.parametrize("damaged, pair", [
    ({"listen": "bad", "learn": "en"}, ("ja", "en")), ({"listen": "ja", "learn": "bad"}, ("ja", "en")),
    ({"listen": 5, "learn": "en"}, ("ja", "en")), ({"learn": "en"}, ("ja", "en")), ({"listen": [], "learn": "ko"}, ("en", "ko")),
    ({"listen": "ko", "learn": "ko"}, ("ko", "ja"))])
def test_a_repaired_source_keeps_its_good_language_and_can_be_edited(data, qt, damaged, pair):
    (data / "settings.json").write_text(json.dumps({"sources": [{"name": "Game", "model": "fugumt-en-ja", **damaged}]}))
    source, = settings.load().sources
    assert (source.listen, source.learn, source.model) == (*pair, "")
    form = source_dialog.SourceDialog(settings.Settings(ready=True), source)
    assert form.translation.checkedButton()


@pytest.mark.parametrize("sources, setups", [([], 1), ([settings.Source("Game")], 0)])
def test_first_run_setup_only_opens_without_sources(qt, monkeypatch, sources, setups):
    opened, left = [], []
    fake = SimpleNamespace(settings=settings.Settings(sources=sources), open=lambda: None,
                           engine=SimpleNamespace(stopping=lambda: bool(setups)),
                           tray=SimpleNamespace(hide=lambda: left.append("icon")),
                           updates=SimpleNamespace(check=lambda: None), add_source=lambda: opened.append(1))
    monkeypatch.setattr(app, "App", lambda _: fake)
    monkeypatch.setattr(app, "_ask_running", lambda *_: False)
    for name in ("QGuiApplication", "QLocalServer", "QIcon", "logger", "faulthandler", "apply_game_friendly_process_priority"):
        monkeypatch.setattr(app, name, MagicMock())
    monkeypatch.setattr(app, "QApplication", MagicMock(return_value=MagicMock(exec_=qt.processEvents)))
    monkeypatch.setattr(app.sys, "excepthook", app.sys.excepthook)
    monkeypatch.setattr(app.os, "_exit", lambda code: left.append("process"))
    app.main(["lingua"])
    assert len(opened) == setups
    # Python must not end in the usual way while a model is still loading in a thread, that crashes
    assert left == ["icon", "process"] * setups


def test_a_website_never_stands_above_words_another_one_said(qt, monkeypatch):
    saved = settings.Settings(ready=True, sources=[settings.Source("Chrome", "C:/chrome.exe", look=settings.Look(lines=4))])
    settings.save(saved)
    lingua = app.App(qt)
    source, now, answers = lingua.settings.sources[0], [100.0], []
    box, session = lingua.overlays[source.id], SimpleNamespace(paused=False, stop=lambda: None)
    monkeypatch.setattr(identity, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(identity, "threading", SimpleNamespace(Thread=lambda target, args, daemon: SimpleNamespace(
        start=lambda: target == lingua.identities._look and answers.append(args))))

    def say(text, site=None):
        """A subtitle, and what the look it starts finds. None: no answer yet."""
        lingua._show_subtitle(engine.Subtitle(source.id, "", text, 0.1))
        if site is not None:
            source_id, path, number = answers.pop()
            lingua.identities._take_site(source_id, path, site, number)
            now[0] += 4
        return box._name, [subtitle.translated for _, subtitle in box._lines]
    lingua.engine.sessions[source.id] = session
    say("one")
    now[0] += 1
    say("two")
    assert say("three", "YouTube") == ("YouTube", ["one", "two", "three"])  # nothing was known before
    assert say("four", "YouTube") == ("YouTube", ["one", "two", "three", "four"])
    assert say("five", "Netflix") == ("Netflix", ["five"])
    assert say("six", "") == ("Chrome", ["five", "six"])  # no website is named, so no words are given to a wrong one
    assert say("seven", "Twitch") == ("Twitch", ["seven"])
    lingua.engine.stop(source.id)
    assert not box._lines
    lingua.engine.sessions[source.id] = session
    assert say("eight", "Vimeo") == ("Vimeo", ["eight"])


def test_hotkey_text():
    assert hotkeys.parse("Ctrl+Alt+E") == (3, 0x45)
    assert hotkeys.parse("F9") == (0, 0x78)
    for bad in ("E", "Ctrl+", "Hyper+E", "Ctrl+F99", ""):
        with pytest.raises(ValueError):
            hotkeys.parse(bad)


def test_app_with_helper_processes_resolves_to_its_main_one():
    rows = [(1, 0, "explorer.exe"), (10, 1, "Discord.exe"), (11, 10, "Discord.exe"), (12, 11, "discord.exe"), (20, 1, "game.exe")]
    assert root_process(rows, "discord.exe") == [10]


def test_source_names_and_icons():
    assert identity.app_name(r"C:\Games\hades.exe") == "Hades" and identity.app_name("") == identity.EVERYTHING
    assert [identity.kind(path) for path in ("", r"C:\x\Discord.exe", "chrome.exe", "Spotify.exe", "Hades.exe")] == [
        "monitor-speaker", "headphones", "globe", "audio-lines", "gamepad-2"]


def test_every_icon_the_app_uses_exists():
    code = "".join(Path(module.__file__).read_text(encoding="utf-8") for module in (identity, theme, source_dialog, dashboard))
    names = {*identity.KINDS, *re.findall(r'line_icon\("([a-z0-9-]+)"', code), *re.findall(r'"icons/([a-z0-9-]+)\.svg"', code),
             "monitor-speaker", "gamepad-2", "check", "check-dark", "x", *(page.icon for page in window.PAGES)}
    assert "plus" in names and "chevron-up" in names
    for name in names:
        assert asset(f"icons/{name}.svg").is_file(), name


class Screen:
    def __init__(self, name, *area):
        self.name, self.availableGeometry = lambda: name, lambda: QRect(*area)


def test_overlay_position_follows_the_screen():
    big, small = Screen("A", 0, 0, 2560, 1400), Screen("B", 2560, 0, 1280, 700)
    placed = QRect(2560 + 320, 350, 640, 140)
    place = overlay.to_place(placed, small)
    assert overlay.to_rect(place, [big, small], big) == placed
    assert overlay.to_rect(place, [big], big) == QRect(640, 700, 1280, 280)  # its screen was unplugged
    assert big.availableGeometry().contains(overlay.to_rect(settings.Place("A", 5, -5), [big], big))


def line(source, text="こんにちは"):
    return engine.Subtitle(source.id, "Hello", text, 1.0)


def test_overlay_hides_when_empty_and_keeps_lines_while_editing(qt):
    source = settings.Source("Game")
    source.look.seconds = 0.5  # opening a window can take 0.1 s on Windows
    box = overlay.Overlay(source, identity.Identities())
    assert not box.isVisible()
    box.add(line(source))
    assert box.isVisible()
    box.set_editing(True)
    time.sleep(0.6)
    qt.processEvents()
    assert box._lines and box.isVisible()
    box.set_editing(False)
    time.sleep(0.6)
    qt.processEvents()
    assert not box._lines and not box.isVisible()


def test_hidden_overlay_still_receives_subtitles(qt):
    source = settings.Source("Game", visible=False)
    box = overlay.Overlay(source, identity.Identities())
    box.add(line(source))
    assert not box.isVisible()
    source.visible = True
    box.refresh()
    assert box.isVisible()


def test_big_text_gets_a_bigger_box(qt):
    source = settings.Source("Game")
    box = overlay.Overlay(source, identity.Identities())
    before = box.geometry()
    source.look.font_size = 48
    box.grow()
    assert box.height() > before.height() and box.geometry().bottom() <= before.bottom()


def test_the_live_model_brings_room_for_a_second_sentence(qt, monkeypatch):
    monkeypatch.setattr(app.Engine, "use_speech_model", lambda *_: None)
    small = settings.Place("", 0.33, 0.87, 0.34, 0.11)
    settings.save(settings.Settings(ready=True, speech_model="base", sources=[
        settings.Source("Game", look=settings.Look(lines=lines), place=small) for lines in (1, 3)]))
    lingua = app.App(qt)
    boxes = [lingua.overlays[source.id] for source in lingua.settings.sources]
    before = [box.height() for box in boxes]
    lingua.use_speech_model("small")
    assert [box.height() for box in boxes] == before
    lingua.use_speech_model("live")
    assert [source.look.lines for source in lingua.settings.sources] == [2, 3]
    assert all(box.height() > height for box, height in zip(boxes, before))
    assert not boxes[0].geometry().intersects(boxes[1].geometry())


def test_another_speech_model_leaves_a_paused_source_paused_and_one_line_chosen_again(qt, monkeypatch):
    began = []
    monkeypatch.setattr(app.Engine, "use_speech_model", lambda *_: None)
    monkeypatch.setattr(app.Engine, "begin", lambda self, source, started=None: began.append(source.name))
    settings.save(settings.Settings(ready=True, speech_model="base", sources=[settings.Source("Game"), settings.Source("Chat")]))
    lingua = app.App(qt)
    game, chat = lingua.settings.sources
    lingua.engine.sessions = {source.id: SimpleNamespace(source=source, paused=source is game, stop=lambda: None)
                              for source in (game, chat)}
    lingua.use_speech_model("live")
    assert began == ["Chat"] and lingua.engine.sessions[game.id].paused
    lingua._overlay_asked(game, "restart")  # another language in the quick settings
    assert began == ["Chat"]
    game.look.lines = 1
    lingua.use_speech_model("live")
    lingua.use_speech_model("base")
    lingua.use_speech_model("live")
    assert game.look.lines == 1 and settings.load().live_lines
    settings.save(settings.Settings(ready=True, speech_model="live"))  # from a version that did not write it down
    assert app.App(qt).settings.live_lines


def test_the_number_of_threads_reaches_every_model_and_never_exceeds_the_pc(qt, monkeypatch):
    began = []
    monkeypatch.setattr(settings, "RANGES", settings.RANGES | {"speech_threads": (1, 4), "translation_threads": (1, 4)})
    monkeypatch.setattr(app.Engine, "begin", lambda self, source, started=None: began.append(source.name))
    settings.save(settings.Settings(ready=True, speech_threads=3, translation_threads=99, sources=[
        settings.Source("Game"), settings.Source("Chat")]))
    lingua = app.App(qt)
    assert (lingua.engine.recognizer._threads, lingua.engine.translator._threads) == (3, 4)
    game, chat = lingua.settings.sources
    lingua.engine.sessions = {source.id: SimpleNamespace(source=source, paused=source is game, stop=lambda: None)
                              for source in (game, chat)}
    lingua.use_threads(1, 2)
    assert (lingua.engine.recognizer._threads, lingua.engine.translator._threads) == (1, 2) and not began
    lingua.use_speech_model("base")
    assert lingua.engine.recognizer.config.cpu_threads == 1
    first = []
    monkeypatch.setattr(app.Engine, "use_game_first", lambda self, on: first.append(on))
    lingua.use_game_first(False)
    assert first == [False] and not settings.load().game_first and app.App(qt) and first == [False, False]
    assert (settings.load().speech_threads, settings.load().translation_threads) == (1, 2)


def test_a_late_translation_only_goes_to_the_history_and_the_words_are_forgotten_with_it(qt, monkeypatch):
    settings.save(settings.Settings(ready=True, sources=[settings.Source("Game")]))
    lingua = app.App(qt)
    source, forgotten = lingua.settings.sources[0], []
    monkeypatch.setattr(lingua.dictionary, "forget", lambda: forgotten.append(True))
    lingua._show_subtitle(engine.Subtitle(source.id, "late", "spät", engine.STALE_SECONDS + 1, line=1))
    assert not lingua.overlays[source.id]._lines and [line.original for line in lingua.history.lines] == ["late"]
    lingua._show_subtitle(engine.Subtitle(source.id, "now", "jetzt", 1.0, line=2))
    assert len(lingua.overlays[source.id]._lines) == 1 and not forgotten
    lingua.window.dashboard.latency = 1.0
    lingua._show_subtitle(engine.Subtitle(source.id, "set aside", "weggelegt", engine.STALE_SECONDS - 0.1, line=3, late=True))
    assert len(lingua.overlays[source.id]._lines) == 1 and lingua.window.dashboard.latency == 1.0
    assert [line.late for line in lingua.history.lines] == [False, False, True]
    lingua.history.clear()
    assert forgotten


def test_clear_leaves_nothing_in_a_box_and_in_the_dictionary(qt):
    source = settings.Source("Chrome", "C:/chrome.exe")
    settings.save(settings.Settings(ready=True, sources=[source]))
    lingua = app.App(qt)
    box = lingua.overlays[source.id]
    box.set_state(engine.LISTENING)
    for editing in (False, True):
        if editing != lingua.editing:
            lingua.toggle_editing()
        lingua.engine.subtitle.emit(engine.Subtitle(source.id, "Secret", "秘密", 0.1, line=1))
        lingua.dictionary._rows["ja", "秘密"] = []
        box.open_sentence(QPoint(5, 5))
        assert box._lines and lingua.popup.sentence == "秘密"
        lingua.history.clear()
        assert not box._lines and not box._unread and not lingua.dictionary._rows and not lingua.popup.window.isVisible()
        box.open_sentence(QPoint(5, 5))
        assert not lingua.popup.sentence
        lingua.popup.window.reject()
    lingua.dictionary._rows["ja", "秘"] = []  # words that never became a subtitle
    lingua.history.clear()
    assert not lingua.dictionary._rows


def test_the_dashboard_never_shows_words_of_one_website_under_another(qt):
    source = settings.Source("Chrome", "C:/chrome.exe")
    settings.save(settings.Settings(ready=True, sources=[source]))
    lingua = app.App(qt)
    board, box = lingua.window.dashboard, lingua.overlays[source.id]
    box.set_state(engine.LISTENING)

    def say(number, text, final=True, delay=0.1):
        lingua.engine.subtitle.emit(engine.Subtitle(source.id, "", text, delay, line=number, final=final))

    def site(name):
        lingua.identities._set_site(source, (source.path, name, time.monotonic()) if name else None)

    def shown():
        board.show_said()
        return board.cards[source.id].said.text()
    site("YouTube")
    say(1, "one", False)
    say(2, "two", False)
    site("Netflix")
    say(1, "one")  # its translation comes late
    lingua.engine.status.emit(source.id, engine.PAUSED, "")
    assert shown() == ""
    lingua.engine.status.emit(source.id, engine.LISTENING, "")
    say(2, "two")
    assert shown() == "two"
    board.rebuild()
    assert shown() == "two"
    lingua.engine.status.emit(source.id, engine.PAUSED, "")
    site("Twitch")
    assert shown() == ""
    say(3, "three")
    assert shown() == "three"
    lingua.engine.status.emit(source.id, engine.STOPPED, "")  # the box forgets its lines and its website
    lingua.identities.forget(source.id)
    assert shown() == "three"  # beside the name of the browser
    lingua.engine.status.emit(source.id, engine.LISTENING, "")
    say(4, "four", False)
    site("YouTube")
    lingua.engine.status.emit(source.id, engine.PAUSED, "")
    assert shown() == ""
    say(5, "too late for the box", delay=engine.STALE_SECONDS + 1)
    assert shown() == "too late for the box"
    site("Netflix")
    assert shown() == ""
    assert [line.translated for line in lingua.history.lines] == ["one", "two", "three", "too late for the box"]


def test_dashboard_shows_what_a_source_is_doing(qt, monkeypatch):
    fake = SimpleNamespace(settings=settings.Settings(sources=[settings.Source("Discord", "C:/Discord.exe")]),
                           colors=theme.palette("dark"), engine=SimpleNamespace(sessions={}), editing=False,
                           identities=identity.Identities(), history=History(),
                           add_source=lambda: None, toggle_editing=lambda: None)
    key, board = fake.settings.sources[0].id, dashboard.Dashboard(fake)
    assert not board.cards[key].start.isHidden()
    board.cards[key].show_state(engine.LISTENING)
    board.cards[key].show_level(-20)
    card = board.cards[key]
    assert card.status.text() == "Speaking" and card.start.isHidden() and card.bar.value() > 50
    monkeypatch.setattr(dashboard.time, "monotonic", lambda: 7.0)
    board.show_numbers()
    board.show_numbers()  # twice in one step of the Windows clock
    board.rebuild()  # adding or hiding another source must not reset this one
    board.cards[key].show_level(-58)
    assert board.cards[key].status.text() == "Listening"
    board.cards[key].show_state(engine.FAILED, "No sound card")
    assert board.cards[key].said.text() == board.cards[key].said.hint == "No sound card"
    board.cards[key].show_state(engine.WAITING, "not open")
    assert board.cards[key].said.text() == "Waiting for Discord" and board.cards[key].said.hint == "not open"


def test_late_paused_and_stopped_subtitles_are_dropped(qt, monkeypatch):
    lingua = engine.Engine()
    monkeypatch.setattr(lingua.translator, "translate", lambda text, *_: text.upper())
    shown = []
    lingua.subtitle.connect(lambda subtitle: shown.append(subtitle.translated))

    class Session:
        def __init__(self, paused=False):
            self.source, self.paused = settings.Source("x"), paused
    live, paused, stopped = Session(), Session(True), Session()
    lingua.sessions = {item.source.id: item for item in (live, paused)}
    now = time.monotonic()
    for session, text, ended in ((live, "late", now - engine.FORGET_SECONDS - 1), (paused, "paused", now), (stopped, "stopped", now), (live, "ok", now)):
        lingua.queue_translation(session, text, ended)
    until = time.monotonic() + 5
    while not shown and time.monotonic() < until:
        qt.processEvents()
        time.sleep(0.01)
    assert shown == ["OK"]


def test_words_from_the_previous_app_never_show_under_the_new_one(qt, monkeypatch):
    lingua, source, shown, done = engine.Engine(), settings.Source("Game"), [], threading.Event()
    monkeypatch.setattr(lingua.translator, "translate", lambda text, *_: text)
    lingua._read = lambda *_: done.set() or {}
    lingua.subtitle.connect(lambda subtitle: shown.append(subtitle.translated))
    before, after = (SimpleNamespace(source=source, paused=False) for _ in range(2))
    lingua.sessions[source.id] = before
    lingua.queue_translation(before, "from the game", time.monotonic())
    assert done.wait(5)
    time.sleep(0.05)  # translated, but this thread has not seen it yet
    lingua.sessions[source.id] = after
    lingua.queue_translation(after, "from the browser", time.monotonic())
    until = time.monotonic() + 5
    while not shown and time.monotonic() < until:
        qt.processEvents()
        time.sleep(0.01)
    assert shown == ["from the browser"]


@pytest.mark.parametrize("value, kept", [("graphics", "graphics"), ("cloud", "off"), (3, "off"), (None, "off")])
def test_the_choice_of_a_second_hearing_is_checked(data, value, kept):
    settings.settings_file().write_text(json.dumps({"check": value, "graphics_card": 5}), encoding="utf-8")
    assert (settings.load().check, settings.load().graphics_card) == (kept, "")


def test_the_setup_form_downloads_the_second_hearing_only_when_it_is_chosen(qt, monkeypatch):
    monkeypatch.setattr(models, "installed", lambda key: key == "live")
    for chosen, listen, extra in (("off", "en", []), ("processor", "en", ["processor"]), ("processor", "ko", []),
                                  ("graphics", "ko", ["graphics"])):
        form = source_dialog.SourceDialog(settings.Settings(check=chosen), settings.Source("Game", listen=listen))
        assert form._missing()[1:] == extra
        assert models.size_text(sum(models.size(key) for key in form._missing())) in form.summary.text()


def test_setup_form(qt, monkeypatch):
    wanted = settings.Settings()
    form = source_dialog.SourceDialog(wanted)
    form.listen.setCurrentIndex(form.listen.findData("ja"))  # same as the subtitle language, so that one moves
    assert (form.listen.currentData(), form.learn.currentData()) == ("ja", "en")
    assert form.go.text() == "Download and start"
    monkeypatch.setattr(models, "installed", lambda key: True)
    form._summarise()
    form.go.click()
    assert (form.source.listen, form.source.learn, form.source.model, form.source.path) == ("ja", "en", "fugumt-ja-en", "")


def test_four_sources_stack_like_a_list_and_are_saved(qt, monkeypatch):
    class Form:  # someone choosing an app and pressing Start
        def __init__(self, *_):
            self.source = settings.Source("App", "C:/app.exe")

        def exec_(self):
            return True
    monkeypatch.setattr(app, "SourceDialog", Form)
    monkeypatch.setattr(app.Engine, "start", lambda *_: None)
    lingua = app.App(qt)
    for _ in range(4):
        lingua.add_source()

    def stacked():
        boxes = [lingua.overlays[source.id].geometry() for source in lingua.settings.sources]
        return all(above.bottom() < below.top() for below, above in zip(boxes, boxes[1:]))
    assert stacked()
    assert lingua.window.dashboard.add is None
    lingua.change_look("font_size", 30)
    assert lingua.overlays[lingua.settings.sources[0].id].height() > overlay.SMALLEST.height() and stacked()
    lingua.save()
    assert [source.look.font_size for source in settings.load().sources] == [30] * 4
    lingua.remove_source(lingua.settings.sources[0])
    assert len(settings.load().sources) == len(lingua.overlays) == 3 and lingua.window.dashboard.add.isEnabled()


def test_saved_source_opens_again_and_its_controls_follow_it(qt, monkeypatch):
    monkeypatch.setattr(app.Engine, "start", lambda *_: None)
    saved = settings.Settings(ready=True, sources=[settings.Source("Discord", "C:/Discord.exe"), settings.Source("Game")])
    settings.save(saved)
    lingua = app.App(qt)
    source = lingua.settings.sources[0]
    box, card = lingua.overlays[source.id], lingua.window.dashboard.cards[source.id]
    lingua.toggle_editing()
    lingua.engine.status.emit(source.id, engine.PAUSED, "")
    assert box._toolbar.pause.accessibleName() == "Resume"
    def actions():
        card._fill_menu()
        return {action.text(): action for action in card._menu.actions() if action.text()}
    assert list(actions()) == ["Resume", "Stop", "Hide subtitles", "Lock", "Quick settings", "Mark words",
                               "Click without edit mode", "Earlier subtitles", "Change…", "Remove"]
    actions()["Lock"].trigger()
    before = box.geometry()
    lingua.change_look("font_size", 48)
    assert source.locked and box.geometry() == before
    lingua.toggle_editing()
    actions()["Mark words"].trigger()
    actions()["Click without edit mode"].trigger()
    assert not source.look.show_words and not source.click_through and actions()["Click without edit mode"].isChecked()
    opened = []
    monkeypatch.setattr(lingua.popup, "show_word", lambda *args, **more: opened.append((args, more)))
    actions()["Earlier subtitles"].trigger()
    assert opened[0][0][:2] == ("", -1) and opened[0][1] == {"source_id": source.id, "line": None}
    actions()["Unlock"].trigger()
    source.learn = "de"
    assert not source.locked and "Mark words" not in actions()


def right_click(widget, point):
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Mouse, point, widget.mapToGlobal(point)))


def test_right_click_opens_the_same_menu_and_removing_asks_first(qt, monkeypatch):
    settings.save(settings.Settings(ready=True, sources=[settings.Source("Game", locked=True)]))
    lingua = app.App(qt)
    source, = lingua.settings.sources
    box, asked, menus = lingua.overlays[source.id], [], []
    monkeypatch.setattr(QMenu, "popup", lambda self, where: menus.append(self))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: asked.append(args) or answer)
    lingua.toggle_editing()
    right_click(box._toolbar.lock, QPoint(5, 5))
    right_click(box, QPoint(40, 60))
    lingua.window.show()
    right_click(lingua.window.dashboard.cards[source.id], QPoint(5, 5))
    texts = [[action.text() for action in menu.actions()] for menu in menus]
    lingua.window.open_page(2)
    assert lingua.window._nav.checkedId() == 2
    assert len(texts) == 3 and texts[0] == texts[1] == texts[2] and "Start" in texts[0]
    remove = menus[1].actions()[-1]
    answer = QMessageBox.No
    remove.trigger()
    assert lingua.settings.sources == [source] and asked[0][-1] == QMessageBox.No
    answer = QMessageBox.Yes
    remove.trigger()
    assert not lingua.settings.sources and not lingua.overlays and not box.isVisible()
    lingua.window.close()


def test_every_press_of_the_shortcut_is_visible_and_start_shows_a_hidden_source(qt, monkeypatch):
    settings.save(settings.Settings(ready=True, sources=[settings.Source("Game"), settings.Source("Chat", visible=False)]))
    lingua = app.App(qt)
    started, told = [], []
    monkeypatch.setattr(lingua.engine, "start", started.append)
    monkeypatch.setattr(lingua.tray, "showMessage", lambda *args: told.append(args))
    game, chat = lingua.settings.sources
    lingua.toggle_visible()
    assert told and game.visible and not chat.visible  # nothing is running, so nothing would change on the screen
    lingua.window.dashboard.cards[chat.id].start.click()
    assert chat.visible and started == [chat]
    lingua.engine.status.emit(chat.id, engine.LISTENING, "")
    chat_box = lingua.overlays[chat.id]
    assert chat_box.isVisible() and not lingua.overlays[game.id].isVisible()
    lingua.set_visible([chat], False)
    lingua.toggle_visible()  # the other one is not hidden, but it does not run
    assert chat_box.isVisible()
    lingua.toggle_visible()
    assert not chat_box.isVisible()
    lingua.toggle_visible()
    assert chat_box.isVisible() and len(told) == 1
    lingua.engine.status.emit(chat.id, engine.STOPPED, "")
    assert not chat_box.isVisible()


def test_many_names_leave_the_words_their_place_on_the_dashboard(qt, monkeypatch):
    monkeypatch.setattr(app.Engine, "start", lambda *_: None)
    settings.save(settings.Settings(ready=True, sources=[settings.Source("Discord", "C:/Discord.exe")]))
    lingua = app.App(qt)
    source, card = lingua.settings.sources[0], lingua.window.dashboard.cards[lingua.settings.sources[0].id]
    lingua.window.show()

    def said(*names):
        speaker = Speakers(tuple(Speaker(name, name) for name in names))
        lingua.history.add("Discord", source, engine.Subtitle(source.id, "Yes", "はい", 1.0, speaker=speaker))
        lingua.window._tick()
        return card.names.text(), card.said.text(), card.below.text(), card.names.isHidden()
    many = [f"Somebody {n}" for n in range(7)]
    assert said("Alice") == ("", "はい", "Alice: Yes", True)
    assert said(*many) == (" + ".join(many), "はい", "Yes", False) and card.height() == dashboard.HEIGHT
    assert said() == ("", "はい", "Unknown speaker: Yes", True)
    lingua.window.close()


def test_the_engine_asks_discord_who_took_over_only_with_names_on(qt, monkeypatch):
    monkeypatch.setattr(app.Engine, "start", lambda *_: None)
    lingua, source = app.App(qt), settings.Source("Discord", "C:/Discord.exe")
    lingua.discord = SimpleNamespace(turns=lambda *asked: [asked])
    assert lingua.engine.turns(source, 1, 2) == [("C:/Discord.exe", 1, 2)]
    source.speakers = False
    assert not lingua.engine.turns(source, 1, 2)
    lingua.window.close()


def test_quit_ends_lingua_also_while_the_first_form_is_open(tmp_path):
    """In a process of its own, with the form, both loops and the --quit of the uninstaller as they are."""
    env = {**os.environ, "LINGUA_DATA": str(tmp_path), "QT_QPA_PLATFORM": "offscreen"}
    script = tmp_path / "first.py"
    script.write_text("import sys\nfrom PyQt5.QtCore import QTimer\nfrom lingua import app, source_dialog\n"
                      "app.App.open = lambda self: None\napp.Update.check = lambda self: None\n"
                      "show = source_dialog.SourceDialog.showEvent\n"
                      "source_dialog.SourceDialog.showEvent = lambda self, event: (show(self, event), print('open', flush=True))[0]\n"
                      "sys.exit(app.main(['lingua']))\n", encoding="utf-8")
    lingua = subprocess.Popen([sys.executable, str(script)], env=env, cwd=Path(__file__).parents[1], stdout=subprocess.PIPE)
    try:
        assert lingua.stdout.readline().strip() == b"open"
        code = "from lingua import app; app.main(['lingua', '--quit'])"
        subprocess.run([sys.executable, "-c", code], env=env, cwd=Path(__file__).parents[1], timeout=10, check=True)
        assert lingua.wait(5) == 0
    finally:
        lingua.kill()
        lingua.stdout.close()
