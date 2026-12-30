"""Everything the user can change, saved as one JSON file."""
import json
import os
import uuid
from dataclasses import asdict, dataclass, field, fields

from lingua.paths import data_dir

MAX_SOURCES = 4


@dataclass
class Look:
    font_size: int = 22
    text_color: str = "#FFFFFF"
    background_opacity: float = 0.85
    lines: int = 1
    seconds: float = 6.0
    show_original: bool = True
    show_reading: bool = False  # furigana or pinyin above the words
    font_family: str = ""  # empty means the Windows font
    align: str = "left"  # left, center or right


@dataclass
class Place:
    """Fractions of one screen, so a resolution or scaling change keeps the overlay in place."""
    screen: str = ""
    x: float = 0.33
    y: float = 0.87
    width: float = 0.34
    height: float = 0.11


@dataclass
class Source:
    name: str
    path: str = ""  # empty means everything playing on this PC
    listen: str = "en"
    learn: str = "ja"
    model: str = ""  # translation model, empty means the recommended one
    visible: bool = True
    custom_name: str = ""
    custom_icon: str = ""  # an image file
    locked: bool = False  # stays put in edit mode
    speakers: bool = True  # names from Discord, if connected
    look: Look = field(default_factory=Look)
    place: Place = field(default_factory=Place)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


@dataclass
class Settings:
    ready: bool = False  # first-run setup finished
    speech_model: str = "base"
    theme: str = "dark"
    edit_hotkey: str = "Ctrl+Alt+E"
    hide_hotkey: str = "Ctrl+Alt+H"
    look: Look = field(default_factory=Look)  # what new sources start with
    save_history: bool = False
    voice_rate: float = 1.0
    voices: dict = field(default_factory=dict)  # language code: voice id
    discord_client_id: str = ""
    sources: list = field(default_factory=list)


def _build(kind, data):
    """Ignore unknown or wrongly typed values, so an old or edited file still loads."""
    result = {}
    for item in fields(kind):
        value = data.get(item.name)
        if item.name in ("look", "place"):
            result[item.name] = _build({"look": Look, "place": Place}[item.name], value if isinstance(value, dict) else {})
        elif item.type in (int, float) and isinstance(value, (int, float)) and not isinstance(value, bool):
            result[item.name] = item.type(value)
        elif item.type is dict and isinstance(value, dict):
            result[item.name] = {key: text for key, text in value.items() if isinstance(text, str)}
        elif item.type in (str, bool) and isinstance(value, item.type):
            result[item.name] = value
    return kind(**result)


def settings_file():
    return data_dir() / "settings.json"


def load() -> Settings:
    path = settings_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        result = _build(Settings, data)
        result.sources = [_build(Source, item) for item in data.get("sources", [])[:MAX_SOURCES]]
        return result
    except FileNotFoundError:
        return Settings()
    except (ValueError, TypeError, AttributeError, KeyError):
        os.replace(path, path.with_suffix(".broken.json"))  # keep it for repair, never delete it
        return Settings()


def save(settings: Settings):
    path = settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(asdict(settings), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, path)
