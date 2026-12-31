"""Runs before Lingua in the installed program. faster-whisper imports these two at its start and uses them only to read
sound files and to download models. Lingua does neither with them, so they are left out, with all that they bring."""
import sys
from types import ModuleType

for name in ("av", "huggingface_hub"):
    sys.modules[name] = ModuleType(name)
