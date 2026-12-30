import os
import sys

# Must be set before NumPy loads. It halves processor use and costs no speed.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from lingua.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv))
