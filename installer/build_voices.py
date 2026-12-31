"""Builds the engines of Lingua's own voices into build/voices, for the installer and for running Lingua from its source.
Needs git and g++. GitHub's Windows machines have both."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import ModuleType

# A commit is also the checksum of everything in it.
DARIAN = "https://github.com/AustinAWay/Darian-Voice", "757bff9493bce7b95f9e99ead1dc57ad47288d60"
CHOTU = "https://github.com/KingNish24/chotu-tts", "30d1d3dd36adf39a04eb87bda7cde4e3535dafb7"
FLAGS = ["-O3", "-ffast-math", "-shared", *(["-static"] if os.name == "nt" else ["-fPIC", "-pthread"])]


def fetch(folder, url, commit):
    folder.mkdir()
    for command in (["init", "-q"], ["fetch", "-q", "--depth", "1", url, commit], ["checkout", "-q", "FETCH_HEAD"]):
        subprocess.run(["git", *command], cwd=folder, check=True)


def compile_to(name, *arguments):
    # No newer instructions than every 64 bit processor has. It is still many times faster than speech.
    target = FOLDER / (f"{name}.dll" if os.name == "nt" else f"lib{name}.so")
    subprocess.run(["g++", *FLAGS, *map(str, arguments), "-o", str(target)], check=True)


def darian_header(source):
    """The voice as C++ data. Darian's own script needs PyTorch only to find out how its model is built. darian.json has
    that for this commit, so it is not needed here."""
    shape = json.loads(Path(__file__).with_name("darian.json").read_text("utf-8"))
    web = ModuleType("darian.web")
    web.voice = lambda data: (shape["voice"], data[36 + int.from_bytes(data[32:36], "little"):])
    web.language = lambda data: shape["language"]
    sys.path.insert(0, str(source))
    sys.modules["darian.web"] = web
    from darian import VOICES, native
    voice, words = VOICES["clear"][:2]
    return "\n".join(native.emit(voice.read_bytes(), words.read_bytes()))


FOLDER = Path(__file__).parents[1] / "build" / "voices"

if __name__ == "__main__":
    shutil.rmtree(FOLDER, ignore_errors=True)
    FOLDER.mkdir(parents=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:  # git's files are read-only on Windows
        darian, chotu = Path(work) / "darian", Path(work) / "chotu"
        fetch(darian, *DARIAN)
        fetch(chotu, *CHOTU)
        (Path(work) / "voice.h").write_text(darian_header(darian), encoding="ascii")
        compile_to("darian", "-std=c++17", "-fno-exceptions", "-fno-rtti", "-I", work, "-I", darian / "darian",
                   darian / "darian" / "embed.cc")
        compile_to("chotu", "-std=c++20", chotu / "native" / "ctts_engine.cpp", chotu / "native" / "ctts_capi.cpp")
        for name, file in (("darian", darian / "LICENSE"), ("cmudict", darian / "darian" / "weights" / "CMUDICT-LICENSE"),
                           ("chotu-tts", chotu / "LICENSE")):
            (FOLDER / "licenses" / name).mkdir(parents=True)
            shutil.copyfile(file, FOLDER / "licenses" / name / "LICENSE")
    print(f"The voices are in {FOLDER}")
