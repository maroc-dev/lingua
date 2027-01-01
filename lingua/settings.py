"""Everything the user can change, saved as one JSON file."""
import itertools
import json
import math
import os
import re
import uuid
from dataclasses import asdict, dataclass, field, fields

from lingua.hotkeys import parse
from lingua.models import CHECK, LANGUAGES, SPEECH, options
from lingua.paths import data_dir

MAX_SOURCES = 4
LONGEST_NAME = 40
THREADS = os.cpu_count() or 1  # of this PC
# what the sliders and number boxes offer, so a hand-edited file cannot ask for more
RANGES = {"font_size": (14, 48), "background_opacity": (0, 1), "lines": (1, 4), "seconds": (2, 20),
          "speech_threads": (1, THREADS), "translation_threads": (1, THREADS), "voice_rate": (0.5, 1.5),
          "x": (0, 1), "y": (0, 1), "width": (0, 1), "height": (0, 1)}
unreadable = None  # the error, when settings.json is there but could not be read or set aside
kept = ""  # the name a damaged settings.json was set aside under


@dataclass
class Look:
    font_size: int = 22
    text_color: str = "#FFFFFF"
    accent: str = "#F2CF63"  # the words being said, and the picked things in the window of Lingua
    background_opacity: float = 0.85
    lines: int = 2  # with one, live words of the next sentence replace a translation nobody has read yet
    seconds: float = 6.0
    show_original: bool = True
    show_reading: bool = False  # furigana or pinyin above the words
    show_words: bool = True  # mark where each word ends, for languages without spaces
    font_family: str = ""  # empty means the Windows font
    align: str = "left"  # left, center or right


@dataclass
class Place:
    """Fractions of one screen, so a resolution or scaling change keeps the overlay in place."""
    screen: str = ""
    x: float = 0.33
    y: float = 0.78
    width: float = 0.34
    height: float = 0.2
    automatic: bool = False  # Lingua picked it and may move it to make room. False in older files: the user chose it


@dataclass
class Source:
    name: str
    path: str = ""  # empty means everything playing on this PC, process_loopback.MICROPHONE the microphone
    listen: str = "en"
    learn: str = "ja"
    model: str = ""  # translation model, empty means the recommended one
    visible: bool = True
    custom_name: str = ""
    custom_icon: str = ""  # an image file
    locked: bool = False  # stays put in edit mode
    speakers: bool = True  # names from Discord, if connected
    click_through: bool = True  # clicks reach the app below, except while moving subtitles
    look: Look = field(default_factory=Look)
    place: Place = field(default_factory=Place)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


@dataclass
class Profile:
    """A named arrangement of the subtitles."""
    name: str
    kind: str = "custom"  # whose defaults Reset brings back
    shortcut: str = ""
    apps: list = field(default_factory=list)  # program paths that bring this profile to the front
    sources: dict = field(default_factory=dict)  # source id: {"place": Place, "look": Look, "visible": bool}


@dataclass
class Settings:
    ready: bool = False  # first-run setup finished
    speech_model: str = "tiny"
    by_word: bool = True  # a live model shows words while people talk, or else each sentence once it is translated
    live_lines: bool = False  # a live model has raised Look.lines once
    check: str = "off"  # what hears each sentence again: off, processor or graphics
    graphics_card: str = ""  # its name, empty for the first one
    speech_threads: int = min(2, THREADS)
    translation_threads: int = 1
    game_first: bool = True  # speech and translation only get the processor time that everything else leaves free
    auto_update: bool = False  # download a new Lingua and install it at the next start
    theme: str = "dark"
    edit_hotkey: str = "Ctrl+Alt+E"
    hide_hotkey: str = "Ctrl+Alt+H"
    look: Look = field(default_factory=Look)  # what new sources start with
    word_order: bool = False  # the word window puts the original in the order of the translation
    voice_rate: float = 1.0
    voices: dict = field(default_factory=dict)  # language code: voice id
    discord_client_id: str = ""
    sources: list = field(default_factory=list)
    layouts: list = field(default_factory=list)  # Profile
    active_layout: str = "Custom"


def _text(value):
    """Text that can be written back as UTF-8. A lone surrogate from a hand-edited file cannot."""
    if not isinstance(value, str):
        return False
    try:
        value.encode()
    except UnicodeError:
        return False
    return True


def _build(kind, data):
    """Ignore unknown or wrongly typed values, so an old or edited file still loads."""
    result = {}
    for item in fields(kind):
        value = data.get(item.name)
        if item.name == "accent" and not (isinstance(value, str) and re.fullmatch("#[0-9a-fA-F]{6}", value)):
            continue
        if item.name in ("look", "place"):
            result[item.name] = _build({"look": Look, "place": Place}[item.name], value if isinstance(value, dict) else {})
        elif (item.type in (int, float) and isinstance(value, (int, float)) and not isinstance(value, bool)
              and not (isinstance(value, float) and not math.isfinite(value))):
            low, high = RANGES[item.name]
            result[item.name] = item.type(min(max(value, low), high))  # clamped first, so a huge int never overflows
        elif item.type is dict and isinstance(value, dict):
            result[item.name] = {key: text for key, text in value.items() if _text(key) and _text(text)}
        elif item.type is bool and isinstance(value, bool) or item.type is str and _text(value):
            result[item.name] = value
    return kind(**result)


def _shortcut(text, default=""):
    try:
        parse(text)
        return text
    except (ValueError, AttributeError):
        return default


def _source(data):
    source = _build(Source, data)
    if "path" in data and source.path != data["path"]:
        raise ValueError("a damaged app path must not turn into everything playing on this PC")
    # from the raw values, or a default would pass for the user's choice; a list, since a damaged one may not hash
    listen, learn, known = data.get("listen"), data.get("learn"), list(LANGUAGES)
    if listen not in known:
        listen = "ja" if learn == "en" else "en"
    if learn not in known or learn == listen:
        learn = "en" if listen == "ja" else "ja"
    source.listen, source.learn = listen, learn
    if source.model not in options(listen, learn):
        source.model = ""
    return source


def _profile(data):
    name, sources = data.get("name"), data.get("sources")
    if not _text(name) or not 1 <= len(name.strip()) <= LONGEST_NAME:
        raise ValueError("no usable name")
    return Profile(
        name.strip(), data["kind"] if _text(data.get("kind")) else "custom", _shortcut(data.get("shortcut")),
        [path for path in _listed(data.get("apps")) if _text(path) and path],
        {key: {"place": _build(Place, item.get("place") if isinstance(item.get("place"), dict) else {}),
               "look": _build(Look, item.get("look") if isinstance(item.get("look"), dict) else {}),
               "visible": item.get("visible") is not False}
         for key, item in (sources.items() if isinstance(sources, dict) else ()) if _text(key) and isinstance(item, dict)})


def _listed(value):
    return value if isinstance(value, list) else []


def _each(items, build):
    """One damaged record is dropped alone."""
    for item in _listed(items):
        try:
            yield build(item)
        except (ValueError, TypeError, OverflowError, UnicodeError, AttributeError):
            pass


def _pair(result):
    """Move and Hide never share keys. A valid one the user set stays, the other takes its own default, or the other
    default when that one is taken."""
    taken = []
    for name in sorted(("edit_hotkey", "hide_hotkey"), key=lambda name: not _shortcut(getattr(result, name))):
        text = next(text for text in (getattr(result, name), getattr(Settings, name), Settings.edit_hotkey,
                                      Settings.hide_hotkey) if _shortcut(text) and parse(text) not in taken)
        setattr(result, name, text)
        taken.append(parse(text))
    return taken


def settings_file():
    return data_dir() / "settings.json"


def load() -> Settings:
    """Never stops the start: anything wrong is dropped alone, and a damaged file is set aside under a name of its own."""
    global unreadable, kept
    unreadable, kept, path = None, "", settings_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        result, ids = _build(Settings, data), set()
        taken = _pair(result)
        if result.speech_model not in SPEECH:
            result.speech_model = Settings.speech_model
        if result.check != "off" and result.check not in CHECK:
            result.check = Settings.check
        for source in _each(data.get("sources"), _source):
            if len(result.sources) < MAX_SOURCES:
                source.id = source.id if source.id and source.id not in ids else uuid.uuid4().hex
                ids.add(source.id)
                result.sources.append(source)
        for profile in _each(data.get("layouts"), _profile):
            if profile.name.casefold() not in {other.name.casefold() for other in result.layouts}:
                if profile.shortcut and parse(profile.shortcut) in taken:
                    profile.shortcut = ""  # a duplicate would show as working and do nothing
                elif profile.shortcut:
                    taken.append(parse(profile.shortcut))
                result.layouts.append(profile)
        return result
    except FileNotFoundError:
        return Settings()
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
        try:
            backups = (path.with_suffix(".broken.json" if n == 1 else f".broken{n}.json") for n in itertools.count(1))
            backup = next(backup for backup in backups if not backup.exists())
            os.replace(path, backup)  # kept for repair, never deleted
            kept = backup.name
        except OSError as exc:
            unreadable = exc
    except OSError as exc:
        unreadable = exc
    return Settings()


def save(settings: Settings):
    if unreadable:  # writing now would replace settings the user may still get back
        raise OSError(f"Lingua could not read its settings file and leaves it as it is ({unreadable}). "
                      "Restart Lingua once the file can be opened.")
    path = settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(asdict(settings), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, path)
