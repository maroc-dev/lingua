# Build with: pyinstaller installer/lingua.spec
import os
import sys
from pathlib import Path

root = Path(SPECPATH).parent
a = Analysis(
    [str(root / "lingua" / "__main__.py")],
    pathex=[str(root)],
    datas=[(str(root / "lingua" / "assets"), "lingua/assets"), (str(root / "LICENSE"), "."), (str(root / "NOTICE.md"), ".")],
    # onnxruntime is only for faster-whisper's own silence filter, which Lingua never turns on.
    excludes=["onnxruntime", "hf_xet", "tkinter", "PIL", "pytest", "setuptools"],
)
a.binaries = [item for item in a.binaries if "opengl32sw" not in item[0].lower()]  # 20 MB, no 3D is drawn
if sys.platform == "win32":
    # Qt brings Microsoft's C++ runtime from 2020 and loads it first. The speech engine needs a newer one and crashes
    # on Qt's, so put the build machine's current files in the same places.
    runtime = {"msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140.dll", "vcruntime140_1.dll", "concrt140.dll"}
    system = Path(os.environ["SystemRoot"]) / "System32"
    a.binaries = [(target, str(system / Path(target).name), kind)
                  if Path(target).name.lower() in runtime else (target, source, kind)
                  for target, source, kind in a.binaries]
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Lingua", console=False,
          icon=str(root / "lingua" / "assets" / "lingua.ico"))
COLLECT(exe, a.binaries, a.datas, name="Lingua")
