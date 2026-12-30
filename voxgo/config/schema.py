"""The slice of VoxGo's settings that the speech engine reads."""
from dataclasses import dataclass

from voxgo.asr.whisper_engine import WhisperConfig
from voxgo.audio.capture import AudioConfig
from voxgo.config.models import DebugConfig
from voxgo.translation import TranslationConfig


@dataclass
class AppConfig:
    audio: AudioConfig = None
    whisper: WhisperConfig = None
    translation: TranslationConfig = None
    debug: DebugConfig = None
