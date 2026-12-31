"""Lingua's own build of CTranslate2, and what it needs to stay light."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


def test_the_installer_refuses_what_is_not_free_software(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "installer"))
    from build_ctranslate2 import NOT_FREE, refuse_not_free
    own = tmp_path / "ctranslate2.dll"
    own.write_bytes(b"MZ\0 - Use Intel MKL: {}\0This CTranslate2 package was not compiled with CUDA support\0VCOMP140.DLL")
    refuse_not_free([own])
    for word, owner in NOT_FREE.items():
        other = tmp_path / "other.dll"
        other.write_bytes(b"MZ\0" + word + b".dll\0")
        with pytest.raises(SystemExit, match=owner):
            refuse_not_free([own, other])


def test_the_own_build_is_the_version_everybody_else_uses():
    version = re.search(r"^ctranslate2==(\S+)", (ROOT / "requirements.txt").read_text(), re.MULTILINE)[1]
    assert re.search(rf"^CTRANSLATE2 = .*# {re.escape(version)}$", (ROOT / "installer" / "build_ctranslate2.py").read_text(), re.MULTILINE)


def test_waiting_threads_sleep_before_anything_loads_openmp():
    """Microsoft's and Intel's OpenMP read these only once, when CTranslate2 loads them."""
    code = ("import os, sys\n"
            "class Look:\n"
            "    def find_spec(self, name, *_):\n"
            "        if name == 'ctranslate2':\n"
            "            print(os.environ.get('OMP_WAIT_POLICY'), os.environ.get('KMP_BLOCKTIME'))\n"
            "sys.meta_path.insert(0, Look())\n"
            "import lingua.app")
    env = {name: value for name, value in os.environ.items() if name not in ("OMP_WAIT_POLICY", "KMP_BLOCKTIME")}
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, check=True, timeout=60, stdout=subprocess.PIPE, text=True)
    assert done.stdout.split() == ["passive", "1"]
