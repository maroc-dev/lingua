"""Where Lingua keeps its files. Never the install folder, so updates cannot lose them."""
import os
import sys
from pathlib import Path


def data_dir() -> Path:
    root = os.environ.get("LINGUA_DATA")
    if root:
        return Path(root)
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "Lingua"
    return Path.home() / ".local" / "share" / "lingua"


def models_dir() -> Path:
    return data_dir() / "models"


def asset(name) -> Path:
    return Path(__file__).parent / "assets" / name
