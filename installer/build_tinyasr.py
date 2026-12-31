"""Builds the program that runs TinyASR, Lingua's small speech model, into build/tinyasr, for the installer and for running
Lingua from its source. Needs git and Rust. GitHub's Windows machines have both."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from build_voices import fetch

# A commit is also the checksum of everything in it. It needs no other Rust package.
TINYASR = "https://github.com/dkaraush/tinyasr", "c2e03f26442ab2e4b9e14c3919a85eede2f86d84"
# What Lingua changes: functions for its own use in src/lingua.rs, and streams that keep what they heard for Japanese and
# Korean. TinyASR itself cuts their sound at the wrong places, which makes 40 to 80% of the words wrong, and hears all of
# the last seconds again for each step.
PATCH = Path(__file__).with_name("tinyasr.patch")
FOLDER = Path(__file__).parents[1] / "build" / "tinyasr"
NAME = "tinyasr.dll" if os.name == "nt" else "libtinyasr.so"


def change(source):
    patch = PATCH.read_text("utf-8").encode()  # as text, because git on Windows may give the file other line ends
    if subprocess.run(["git", "apply", "-"], cwd=source, input=patch).returncode:
        raise SystemExit(f"{PATCH.name} does not fit this version of TinyASR. Make it again for {TINYASR[1]}, or go back to "
                         "the commit it was made for.")


if __name__ == "__main__":
    shutil.rmtree(FOLDER, ignore_errors=True)
    FOLDER.mkdir(parents=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:  # git's files are read-only on Windows
        source, built = Path(work) / "tinyasr", Path(work) / "built"
        fetch(source, *TINYASR)
        change(source)
        # The kernels for newer processors are chosen while it runs. A fault inside becomes an error in Lingua and not the end
        # of it, so it does not abort. The runtime of Microsoft goes inside, or a new PC would not have it.
        flags = {"RUSTFLAGS": "-C target-feature=+crt-static"} if os.name == "nt" else {}
        subprocess.run(["cargo", "rustc", "--manifest-path", str(source / "Cargo.toml"), "--release", "--lib", "--crate-type",
                        "cdylib", "--offline"], cwd=FOLDER, check=True,
                       env={**os.environ, **flags, "CARGO_TARGET_DIR": str(built), "CARGO_PROFILE_RELEASE_PANIC": "unwind"})
        shutil.copy(built / "release" / NAME, FOLDER)
        shutil.copyfile(source / "LICENSE", FOLDER / "LICENSE")
    print(f"TinyASR is in {FOLDER}")
