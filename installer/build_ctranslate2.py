"""Builds CTranslate2 without the parts of its official Windows package that are not free software: Intel's oneMKL and OpenMP,
and NVIDIA's CUDA. The package goes to build/ctranslate2, for the tests and the installer.
Needs git, cmake and Microsoft's C++ compiler, which GitHub's Windows machines have, and what is in requirements.txt."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from build_voices import fetch

# A commit is also the checksum of everything in it. That of CTranslate2 names the commits of its submodules too.
CTRANSLATE2 = "https://github.com/OpenNMT/CTranslate2", "9682411cc1fe1251617838ea02e70fa91112159b"  # 4.9.5
ONEDNN = "https://github.com/uxlfoundation/oneDNN", "66f0cb9eb66affd2da3bf5f8d897376f04aae6af"  # 3.5.3, as in the official one
PYBIND11 = "https://github.com/pybind/pybind11", "a2e59f0e7065404b44dfe92a28aca47ba1378dc4"  # 2.13.6, the one it asks for
FOLDER = Path(__file__).parents[1] / "build" / "ctranslate2"
THREADS = os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL") or str(os.cpu_count())
# Only their own code has these words. CTranslate2 itself says "MKL" and "CUDA" in its messages.
NOT_FREE = {b"libiomp5md": "Intel's OpenMP", b"mkl_blas": "Intel's oneMKL", b"nvcuda": "NVIDIA's CUDA", b"cudnn64": "NVIDIA's cuDNN"}


def refuse_not_free(files):
    for file in files:
        content = Path(file).read_bytes()
        found = [owner for word, owner in NOT_FREE.items() if word in content]
        if found:
            raise SystemExit(f"{file} contains {' and '.join(found)}, which must not be in the installer. "
                             "Run python installer/build_ctranslate2.py and install its package.")


def cmake(source, installed, *options):
    build = source.with_name(f"{source.name}-build")
    several = {**os.environ, "CL": "/MP"}  # without it Microsoft's compiler takes the files of CTranslate2 one after another
    subprocess.run(["cmake", "-S", source, "-B", build, "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_POLICY_VERSION_MINIMUM=3.5",
                    f"-DCMAKE_INSTALL_PREFIX={installed}", f"-DCMAKE_PREFIX_PATH={installed}", *options], check=True, env=several)
    subprocess.run(["cmake", "--build", build, "--config", "Release", "--target", "install", "--parallel", THREADS], check=True,
                   env=several)


def build_libraries(work):
    """The options are those of the official package, python/tools/prepare_build_environment_windows.sh, without the three."""
    source, installed = work / "ct2", work / "installed"
    fetch(source, *CTRANSLATE2)
    subprocess.run(["git", "submodule", "update", "-q", "--init", "--depth", "1", "third_party/spdlog",
                    "third_party/cpu_features"], cwd=source, check=True)
    fetch(work / "dnn", *ONEDNN)
    fetch(work / "pybind11", *PYBIND11)
    cmake(work / "dnn", installed, "-DONEDNN_LIBRARY_TYPE=STATIC", "-DONEDNN_BUILD_EXAMPLES=OFF", "-DONEDNN_BUILD_TESTS=OFF",
          "-DONEDNN_ENABLE_WORKLOAD=INFERENCE", "-DONEDNN_ENABLE_PRIMITIVE=CONVOLUTION;REORDER", "-DONEDNN_BUILD_GRAPH=OFF")
    cmake(source, installed, "-DWITH_MKL=OFF", "-DWITH_DNNL=ON", "-DOPENMP_RUNTIME=COMP", "-DWITH_CUDA=OFF",
          "-DENABLE_CPU_DISPATCH=ON", "-DBUILD_CLI=OFF")


def build_package(work):
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--wheel-dir", FOLDER,
                    work / "ct2" / "python"], check=True, env={
        **os.environ, "CTRANSLATE2_ROOT": str(work / "installed"), "PYTHONPATH": str(work / "pybind11"),
        "CMAKE_BUILD_PARALLEL_LEVEL": THREADS})


if __name__ == "__main__":
    if os.name != "nt":
        raise SystemExit("Only for Windows. Elsewhere use the official package, which Lingua does not pass on.")
    shutil.rmtree(FOLDER, ignore_errors=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:  # git's files are read-only on Windows
        build_libraries(Path(folder))
        library = Path(folder) / "installed" / "bin" / "ctranslate2.dll"
        refuse_not_free([library])
        shutil.copy(library, Path(folder) / "ct2" / "python" / "ctranslate2")
        build_package(Path(folder))
    print("Install it with: python -m pip install --no-index --no-deps --force-reinstall --find-links build/ctranslate2 ctranslate2")
