# Build with: pyinstaller installer/lingua.spec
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
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Lingua", console=False,
          icon=str(root / "lingua" / "assets" / "lingua.ico"))
COLLECT(exe, a.binaries, a.datas, name="Lingua")
