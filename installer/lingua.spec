# Build with: pyinstaller installer/lingua.spec
import os
import sys
from importlib.metadata import distribution
from pathlib import Path

root = Path(SPECPATH).parent
licences = []  # whoever passes these on must pass on their licences
for package, words in (("sherpa-onnx", "Apache License"), ("onnxruntime", "Permission is hereby granted"),
                       ("uccharan", "Apache License")):
    found = [str(file.locate()) for file in distribution(package).files if file.name == "LICENSE"]
    if len(found) != 1 or words not in Path(found[0]).read_text("utf-8"):
        raise SystemExit(f"The licence of {package} is missing: {found}")
    licences.append((found[0], f"licenses/{package}"))
voices = root / "build" / "voices"
for name in "darian", "cmudict", "chotu-tts":
    licences.append((str(voices / "licenses" / name / "LICENSE"), f"licenses/{name}"))
notice, = (str(file.locate()) for file in distribution("uccharan").files if file.name == "NOTICE")
a = Analysis(
    [str(root / "lingua" / "__main__.py")],
    pathex=[str(root)],
    datas=[(str(root / "lingua" / "assets"), "lingua/assets"), (str(root / "LICENSE"), "."), (str(root / "NOTICE.md"), "."),
           (notice, "licenses/uccharan"), *licences],
    hiddenimports=["lingua.second"],  # the second process loads it by name
    # This Python package is only for faster-whisper's own silence filter, which Lingua never turns on. The live speech
    # model has an onnxruntime.dll of its own, and Windows would give it whichever one of that name is loaded first.
    excludes=["onnxruntime", "hf_xet", "tkinter", "PIL", "pytest", "setuptools"],
)
a.binaries = [item for item in a.binaries if "opengl32sw" not in item[0].lower()]  # 20 MB, no 3D is drawn
if sys.platform == "win32":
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
    # whisper.cpp for the graphics card, and Microsoft's OpenMP, which it needs and a new PC does not have
    whisper = list((root / "build" / "whisper").glob("*.dll"))
    if len(whisper) != 5:
        raise SystemExit("Run python installer/fetch_whisper.py first.")
    a.binaries += [(f"whisper/{file.name}", str(file), "BINARY") for file in whisper]
    a.binaries += [(f"voices/{name}.dll", str(voices / f"{name}.dll"), "BINARY") for name in ("darian", "chotu")]
    a.binaries += [("vcomp140.dll", str(system / "vcomp140.dll"), "BINARY")]
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Lingua", console=False,
          icon=str(root / "lingua" / "assets" / "lingua.ico"))
folder = Path(COLLECT(exe, a.binaries, a.datas, name="Lingua").name)
for _, target in licences:
    if not list(folder.glob(f"**/{target}/LICENSE")):
        raise SystemExit(f"The installed folder has no {target}/LICENSE")
