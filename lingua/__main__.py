import multiprocessing
import os
import sys

# Must be set before NumPy loads. It halves processor use and costs no speed.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

if __name__ == "__main__":
    # The installed Lingua.exe starts itself again for the process in lingua/second.py, which must never open the app.
    multiprocessing.freeze_support()
    from lingua.app import main
    sys.exit(main(sys.argv))
