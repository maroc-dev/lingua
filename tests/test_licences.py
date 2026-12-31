"""Everything in the installer needs its licence text and a line in NOTICE.md."""
import re
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
VERSIONS = dict(re.findall(r"^([a-z0-9-]+)==(\S+)", (ROOT / "requirements.txt").read_text("utf-8"), re.M))


@pytest.fixture
def licences(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "installer"))
    import licences
    return licences


def module(package, name):
    return str(next(file.locate() for file in distribution(package).files if file.name == name))


def test_the_licence_of_every_package_is_found_and_only_of_those(licences):
    found = licences.collect([module("tqdm", "std.py"), module("ctranslate2", "version.py"), "C:/Windows/some.dll"], ["loguru"])
    assert {folder.split("/")[1] for _, folder in found} == {"tqdm", "ctranslate2", "loguru"}
    assert all(Path(text).is_file() for text, _ in found)


def test_a_package_in_any_other_folder_counts_too(licences, monkeypatch, tmp_path):
    (tmp_path / "zebra-1.0.dist-info").mkdir()
    (tmp_path / "zebra.py").touch()
    (tmp_path / "zebra-1.0.dist-info" / "METADATA").write_text("Metadata-Version: 2.1\nName: Zebra\nVersion: 1.0\n")
    (tmp_path / "zebra-1.0.dist-info" / "RECORD").write_text("zebra.py,,\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(SystemExit, match="NOTICE.md does not name zebra"):
        licences.collect([str(tmp_path / "zebra.py")])
    monkeypatch.setattr(licences, "NOTICE", tmp_path / "NOTICE.md")
    licences.NOTICE.write_text("Zebra")
    with pytest.raises(SystemExit, match="zebra has no licence"):
        licences.collect([str(tmp_path / "zebra.py")])


def test_a_package_without_a_licence_stops_the_build(licences, monkeypatch, tmp_path):
    monkeypatch.setattr(licences, "OWN", tmp_path)
    with pytest.raises(SystemExit, match="ctranslate2 has no licence"):
        licences.collect([module("ctranslate2", "version.py")])
    with pytest.raises(SystemExit, match="unknown.py"):
        licences.collect(["/x/site-packages/unknown.py"])


def test_the_kept_texts_are_for_the_versions_in_use(licences):
    for text in licences.OWN.glob("*.txt"):
        if text.stem in VERSIONS:
            assert VERSIONS[text.stem] in text.read_text("utf-8").split("=====")[0], f"{text.name}: look what is inside now"


def test_the_notice_names_what_the_voices_are_built_from():
    folders = (ROOT / "build" / "voices" / "licenses").glob("*")  # empty without installer/build_voices.py
    notice = (ROOT / "NOTICE.md").read_text("utf-8").lower()
    assert not [folder.name for folder in folders if folder.name.replace("cmudict", "cmu pronouncing") not in notice]


def test_lingua_starts_without_what_the_installer_leaves_out():
    """The two packages are replaced as in the installed program, and nothing may still ask for what they bring."""
    code = ("import runpy, sys; runpy.run_path('installer/left_out.py'); "
            "import lingua.app, lingua.second, voxgo.asr.encoder_reuse; "
            "assert not {'httpx2', 'click', 'fsspec', 'yaml', 'google'} & sys.modules.keys(); "
            "assert not hasattr(sys.modules['av'], '__file__')")
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True, timeout=60)
