# Build with: pyinstaller installer/lingua.spec
import os
import re
import sys
from pathlib import Path

root = Path(SPECPATH).parent
sys.path.insert(0, SPECPATH)
from build_ctranslate2 import refuse_not_free
from licences import OWN, collect

voices = root / "build" / "voices"
a = Analysis(
    [str(root / "lingua" / "__main__.py")],
    pathex=[str(root)],
    datas=[(str(root / "lingua" / "assets"), "lingua/assets"), (str(root / "LICENSE"), "."), (str(root / "NOTICE.md"), ".")],
    hiddenimports=["lingua.second"],  # the second process loads it by name
    runtime_hooks=[str(root / "installer" / "left_out.py")],
    # The first two: see left_out.py. google is only for a kind of answer of sentencepiece that Lingua never asks for, and the
    # last four are for NumPy's own tests and settings.
    # The Python package onnxruntime is only for faster-whisper's own silence filter, which Lingua never turns on. The live
    # speech model has an onnxruntime.dll of its own, and Windows would give it whichever one of that name is loaded first.
    excludes=["av", "huggingface_hub", "google", "onnxruntime", "tkinter", "PIL", "setuptools", "pytest", "_pytest", "yaml",
              "win32pdh"],
)
# No 3D is drawn (20 MB), nothing is shown in a browser, and Qt never uses the internet for Lingua.
a.binaries = [item for item in a.binaries if not re.search(
    r"opengl32sw|qwebgl|qt5(qml|quick|websockets)|lib(crypto|ssl)-1_1", item[0].lower())]
if sys.platform == "win32":
    refuse_not_free([source for _, source, _ in a.binaries])
    engines = [source for target, source, _ in a.binaries if Path(target).name.lower() == "onnxruntime.dll"]
    if len(engines) != 1 or "sherpa_onnx" not in Path(engines[0]).parts:
        raise SystemExit(f"The live speech model needs its own onnxruntime.dll and no other: {engines}")
    # Qt brings Microsoft's C++ runtime from 2020 and loads it first. The speech engine needs a newer one and crashes
    # on Qt's, so put the build machine's current files in the same places.
    runtime = {"msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140.dll", "vcruntime140_1.dll", "concrt140.dll"}
    system = Path(os.environ["SystemRoot"]) / "System32"
    a.binaries = [(target, str(system / Path(target).name), kind)
                  if Path(target).name.lower() in runtime else (target, source, kind)
                  for target, source, kind in a.binaries]
    # whisper.cpp for the graphics card, and Microsoft's OpenMP, which it and CTranslate2 need and a new PC does not have
    whisper = list((root / "build" / "whisper").glob("*.dll"))
    if len(whisper) != 5:
        raise SystemExit("Run python installer/fetch_whisper.py first.")
    a.binaries += [(f"whisper/{file.name}", str(file), "BINARY") for file in whisper]
    a.binaries += [(f"voices/{name}.dll", str(voices / f"{name}.dll"), "BINARY") for name in ("darian", "chotu")]
    a.binaries += [("tinyasr/tinyasr.dll", str(root / "build" / "tinyasr" / "tinyasr.dll"), "BINARY")]
    a.binaries += [("vcomp140.dll", str(system / "vcomp140.dll"), "BINARY")]
# onnxruntime is inside of sherpa-onnx, and PyInstaller's own start program is Lingua.exe.
licences = collect([source for _, source, _ in a.pure + a.binaries + a.datas], ["onnxruntime", "pyinstaller"])
licences += [(str(OWN / f"{name}.txt"), f"licenses/{name}") for name in ("python", "whisper", "mingw-w64", "lucide")]
licences += [(str(voices / "licenses" / name / "LICENSE"), f"licenses/{name}") for name in ("darian", "cmudict", "chotu-tts")]
licences += [(str(root / "build" / "tinyasr" / "LICENSE"), "licenses/tinyasr")]
a.datas += [(f"{target}/{Path(source).name}", source, "DATA") for source, target in licences]
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Lingua", console=False,
          icon=str(root / "lingua" / "assets" / "lingua.ico"))
folder = Path(COLLECT(exe, a.binaries, a.datas, name="Lingua").name)
for source, target in licences:
    if not list(folder.glob(f"**/{target}/{Path(source).name}")):
        raise SystemExit(f"The installed folder has no {target}/{Path(source).name}")
