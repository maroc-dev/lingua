"""The licence texts that go into the installer, because whoever passes these libraries on must pass on their licences."""
import os
import re
from importlib.metadata import distributions
from pathlib import Path

# The texts for what brings none, and for the libraries inside of others. A test fails when one of them is for another
# version than requirements.txt.
OWN = Path(__file__).with_name("licenses")
NOTICE = Path(__file__).parents[1] / "NOTICE.md"
TEXT = re.compile(r"licen[cs]e|copying|notice", re.I)


def _path(file):
    return os.path.normcase(os.path.realpath(file))


def collect(files, also=()):
    """[(text, folder in the program)] for the Python packages these files are from, and for the packages in `also`. Stops
    the build when one has no text."""
    left = {_path(file) for file in files}
    result, named = [], NOTICE.read_text("utf-8").lower()
    for package in distributions():
        name, contents = re.sub(r"[-_.]+", "-", package.name).lower(), package.files or []
        mine = left & {_path(file.locate()) for file in contents}
        if not mine and name not in also:
            continue
        left -= mine
        found = [(str(file.locate()), "/".join(["licenses", name, *(part for part in file.parts[1:-1] if part != "licenses")]))
                 for file in contents if TEXT.search(file.name) and (
                     ".dist-info" in file.parts[0] or file.name in ("LICENSE", "ThirdPartyNotices.txt"))]
        if (OWN / f"{name}.txt").is_file():
            found.append((str(OWN / f"{name}.txt"), f"licenses/{name}"))
        if not re.search(rf"\b{re.escape(name)}\b", named):
            raise SystemExit(f"NOTICE.md does not name {name}.")
        if not found:
            raise SystemExit(f"{name} has no licence text. Add it as installer/licenses/{name}.txt and name it in NOTICE.md.")
        result += found
    unknown = sorted(file for file in left if "site-packages" in Path(file).parts)
    if unknown:
        raise SystemExit(f"Nobody knows which packages these are from, so their licences are missing: {unknown}")
    return result
