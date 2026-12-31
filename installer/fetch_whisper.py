"""Puts whisper.cpp with Vulkan into build/whisper, for the installer and for running Lingua from its source."""
import hashlib
import io
import urllib.request
import zipfile
from pathlib import Path

URL = ("https://api.nuget.org/v3-flatcontainer/whisper.net.runtime.vulkan/1.9.6/"
       "whisper.net.runtime.vulkan.1.9.6.nupkg")
SHA256 = "d2fcb589269d1a70ae164f1402adba977aad3504579dfb50fe993674527be11e"
FILES = ("whisper.dll", "ggml-whisper.dll", "ggml-base-whisper.dll", "ggml-cpu-whisper.dll", "ggml-vulkan-whisper.dll")

if __name__ == "__main__":
    with urllib.request.urlopen(URL, timeout=60) as response:
        package = response.read()
    if hashlib.sha256(package).hexdigest() != SHA256:
        raise SystemExit("The Whisper.net package is not the pinned one.")
    folder = Path(__file__).parents[1] / "build" / "whisper"
    folder.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        for name in FILES:
            (folder / name).write_bytes(archive.read(f"build/win-x64/{name}"))
    print(f"{len(FILES)} files in {folder}")
