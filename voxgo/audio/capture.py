"""Turn captured PCM into speech segments. The capture itself lives in process_loopback."""

import queue
import time
from dataclasses import dataclass, field
from typing import Optional, Callable

import numpy as np
import webrtcvad
from loguru import logger


LATENCY_MODE_FAST = "fast"
LATENCY_MODE_BALANCED = "balanced"
LATENCY_MODE_ACCURATE = "accurate"
LATENCY_MODE_CUSTOM = "custom"
LATENCY_MODES = {LATENCY_MODE_FAST, LATENCY_MODE_BALANCED, LATENCY_MODE_ACCURATE, LATENCY_MODE_CUSTOM}
SAFE_MAX_SPEECH_THRESHOLD_DBFS = -30.0
LATENCY_PRESET_MATCH_KEYS = (
    "chunk_duration_ms",
    "speech_threshold_blocks",
    "silence_limit_blocks",
    "max_buffer_blocks",
    "max_speech_seconds",
    "pre_roll_ms",
    "speech_idle_timeout_ms",
)
DEFAULT_AUDIO_QUEUE_MAX_BLOCKS = 5
# PortAudio's Windows/WASAPI host APIs are process-global. Initializing or
# tearing down a second PyAudio instance while another thread enumerates or
# opens a stream can corrupt native state. Keep every lifecycle call under one
# reentrant lock; never hold it while processing speech on the UI thread.
AUDIO_LATENCY_PRESETS = {
    LATENCY_MODE_FAST: {
        "chunk_duration_ms": 120,
        "speech_threshold_blocks": 2,
        "silence_limit_blocks": 3,
        "max_buffer_blocks": 100,
        "max_speech_seconds": 3.0,
        "pre_roll_ms": 300,
        "speech_idle_timeout_ms": 350,
        "min_segment_seconds": 0.30,
        "min_segment_peak_margin_db": 1.0,
    },
    LATENCY_MODE_BALANCED: {
        "chunk_duration_ms": 200,
        "speech_threshold_blocks": 2,
        "silence_limit_blocks": 3,
        "max_buffer_blocks": 120,
        "max_speech_seconds": 4.5,
        "pre_roll_ms": 450,
        "speech_idle_timeout_ms": 450,
        "min_segment_seconds": 0.35,
        "min_segment_peak_margin_db": 1.5,
    },
    LATENCY_MODE_ACCURATE: {
        "chunk_duration_ms": 300,
        "speech_threshold_blocks": 2,
        "silence_limit_blocks": 5,
        "max_buffer_blocks": 120,
        "max_speech_seconds": 8.0,
        "pre_roll_ms": 600,
        "speech_idle_timeout_ms": 900,
        "min_segment_seconds": 0.45,
        "min_segment_peak_margin_db": 2.0,
    },
}

ENGLISH_AUDIO_LATENCY_BIAS = {
    LATENCY_MODE_FAST: {
        "speech_idle_timeout_ms": 280,
        "max_speech_seconds": 2.5,
        "pre_roll_ms": 250,
    },
    LATENCY_MODE_BALANCED: {
        "speech_idle_timeout_ms": 400,
        "max_speech_seconds": 4.0,
        "pre_roll_ms": 350,
    },
}


def normalize_latency_mode(value: str) -> str:
    normalized = (value or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "": LATENCY_MODE_BALANCED,
        "default": LATENCY_MODE_BALANCED,
        "normal": LATENCY_MODE_BALANCED,
        "standard": LATENCY_MODE_BALANCED,
        "balanced": LATENCY_MODE_BALANCED,
        "balance": LATENCY_MODE_BALANCED,
        "均衡": LATENCY_MODE_BALANCED,
        "平衡": LATENCY_MODE_BALANCED,
        "fast": LATENCY_MODE_FAST,
        "quick": LATENCY_MODE_FAST,
        "speed": LATENCY_MODE_FAST,
        "ultra": LATENCY_MODE_FAST,
        "极速": LATENCY_MODE_FAST,
        "極速": LATENCY_MODE_FAST,
        "低延迟": LATENCY_MODE_FAST,
        "低延時": LATENCY_MODE_FAST,
        "low": LATENCY_MODE_FAST,
        "low_latency": LATENCY_MODE_FAST,
        "accurate": LATENCY_MODE_ACCURATE,
        "accuracy": LATENCY_MODE_ACCURATE,
        "quality": LATENCY_MODE_ACCURATE,
        "precise": LATENCY_MODE_ACCURATE,
        "准确": LATENCY_MODE_ACCURATE,
        "準確": LATENCY_MODE_ACCURATE,
        "高准确": LATENCY_MODE_ACCURATE,
        "高準確": LATENCY_MODE_ACCURATE,
        "custom": LATENCY_MODE_CUSTOM,
        "manual": LATENCY_MODE_CUSTOM,
        "自定义": LATENCY_MODE_CUSTOM,
        "自定義": LATENCY_MODE_CUSTOM,
    }
    return aliases.get(normalized, normalized if normalized in LATENCY_MODES else LATENCY_MODE_BALANCED)


def _values_match(left, right) -> bool:
    try:
        return abs(float(left) - float(right)) < 0.001
    except Exception:
        return left == right


def infer_latency_mode(config) -> str:
    """Infer whether existing tuning matches a built-in latency preset."""
    configured_raw = getattr(config, "latency_mode", "")
    configured = normalize_latency_mode(configured_raw)
    if configured_raw and configured in LATENCY_MODES:
        return configured
    for mode, preset in AUDIO_LATENCY_PRESETS.items():
        if all(_values_match(getattr(config, key, None), preset[key]) for key in LATENCY_PRESET_MATCH_KEYS):
            return mode
    return LATENCY_MODE_CUSTOM


def apply_audio_latency_preset(config) -> str:
    """Apply built-in latency tuning in-place and return the normalized mode."""
    mode = normalize_latency_mode(getattr(config, "latency_mode", LATENCY_MODE_BALANCED))
    setattr(config, "latency_mode", mode)
    preset = AUDIO_LATENCY_PRESETS.get(mode)
    if not preset:
        return mode
    for key, value in preset.items():
        if hasattr(config, key):
            setattr(config, key, value)
    return mode


def apply_english_realtime_latency_bias(config, latency_mode: str = "") -> bool:
    """Use shorter English-source timing without changing speech capture gates."""
    mode = normalize_latency_mode(latency_mode or getattr(config, "latency_mode", LATENCY_MODE_BALANCED))
    bias = ENGLISH_AUDIO_LATENCY_BIAS.get(mode)
    if not bias:
        return False
    for key, value in bias.items():
        if hasattr(config, key):
            setattr(config, key, value)
    return True


apply_english_audio_latency_bias = apply_english_realtime_latency_bias


@dataclass
class AudioConfig:
    latency_mode: str = LATENCY_MODE_FAST
    sample_rate: int = 16000
    channels: int = 1
    chunk_duration_ms: int = 120
    vad_aggressiveness: int = 2
    silence_threshold: float = -40.0
    speech_threshold_blocks: int = 2
    silence_limit_blocks: int = 3
    max_buffer_blocks: int = 100
    max_speech_seconds: float = 3.0
    pre_roll_ms: int = 300
    speech_idle_timeout_ms: int = 350
    soft_silence_margin_db: float = 10.0
    soft_silence_gate_margin_db: float = 5.0
    noise_calibration_seconds: float = 2.0
    noise_margin_db: float = 7.0
    min_speech_threshold: float = -45.0
    max_speech_threshold: float = SAFE_MAX_SPEECH_THRESHOLD_DBFS
    min_segment_seconds: float = 0.30
    min_segment_peak_margin_db: float = 1.0
    source_mode: str = "system"
    process_path: str = ""
    process_id: int = 0
    process_started: int = 0
    audio_queue_max_blocks: int = DEFAULT_AUDIO_QUEUE_MAX_BLOCKS
    initial_noise_floor_dbfs: Optional[float] = None
    initial_energy_threshold_dbfs: Optional[float] = None


@dataclass
class SpeechSegment:
    audio_data: bytes
    sample_rate: int
    duration_seconds: float
    voice_duration_seconds: float
    block_count: int
    voice_blocks: int
    peak_rms_dbfs: float
    energy_threshold_dbfs: float
    noise_floor_dbfs: Optional[float]
    reason: str
    vad_voice_blocks: int = 0
    energy_voice_blocks: int = 0
    vad_confidence: float = 0.0
    activity_source: str = ""
    # Fixed at capture emission, before callbacks or analytics queues can lag.
    latency_mode: str = ""
    # Monotonic arrival time of the last capture window classified as speech.
    voice_end_monotonic: float = 0.0
    # Count only observed trailing PCM, never queue lag, idle time or pre-roll.
    confirmed_silence_seconds: float = 0.0
    # Opaque identity shared only by cumulative snapshots of one utterance.
    window: object = field(default=None, repr=False, compare=False)
    partial: bool = False


def calculate_rms_dbfs(audio_np: np.ndarray) -> float:
    """Calculate RMS in dBFS for int16 PCM samples."""
    if len(audio_np) == 0:
        return -120.0
    normalized = audio_np.astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(normalized ** 2)))
    return 20 * np.log10(max(rms, 1e-10))


def _float_or_default(value, default: float) -> float:
    return float(default if value is None else value)


def should_drop_speech_segment(segment: SpeechSegment, config: AudioConfig) -> str:
    """Return a human-readable drop reason for obvious non-speech triggers."""
    if not segment or not getattr(segment, "audio_data", b""):
        return "空音频片段"

    has_capture_metadata = bool(getattr(segment, "block_count", 0) or getattr(segment, "voice_blocks", 0))
    if not has_capture_metadata:
        return ""

    try:
        min_seconds = max(0.0, float(getattr(config, "min_segment_seconds", 0.45) or 0.0))
    except Exception:
        min_seconds = 0.45
    voice_seconds = float(getattr(segment, "voice_duration_seconds", 0.0) or 0.0)
    if voice_seconds <= 0:
        voice_seconds = float(getattr(segment, "duration_seconds", 0.0) or 0.0)
    if min_seconds > 0 and voice_seconds < min_seconds:
        return f"语音活跃时长 {voice_seconds:.2f}s < {min_seconds:.2f}s"

    try:
        min_peak_margin = max(0.0, float(getattr(config, "min_segment_peak_margin_db", 2.0) or 0.0))
    except Exception:
        min_peak_margin = 2.0
    peak_margin = float(getattr(segment, "peak_rms_dbfs", -120.0)) - float(
        getattr(segment, "energy_threshold_dbfs", -120.0)
    )
    if min_peak_margin > 0 and peak_margin < min_peak_margin:
        return f"峰值余量 {peak_margin:.1f} dB < {min_peak_margin:.1f} dB"

    return ""


class SystemAudioCapture:
    """Segments whatever PCM a subclass feeds to _enqueue_audio_block."""

    def __init__(self, config: AudioConfig = None):
        self.config = config or AudioConfig()
        self.last_level_dbfs = -120.0
        self.last_level_at = 0.0
        self._running = False
        self._capture_fault = None
        self._audio_queue_max_blocks = max(
            1,
            min(600, int(getattr(self.config, "audio_queue_max_blocks", DEFAULT_AUDIO_QUEUE_MAX_BLOCKS) or DEFAULT_AUDIO_QUEUE_MAX_BLOCKS)),
        )
        self._discard_before = 0.0
        self._audio_queue = queue.Queue(maxsize=self._audio_queue_max_blocks)
        self._dropped_audio_queue_blocks = 0
        self._last_audio_queue_drop_log_at = 0.0
        self._on_speech_callback: Optional[Callable] = None
        self._opening_turn = True
        self._between_turn_samples = 0
        self._speech_buffer = []
        self._speech_buffer_samples = 0
        self._speech_voice_samples = 0
        self._speech_voice_blocks = 0
        self._speech_vad_voice_blocks = 0
        self._speech_energy_voice_blocks = 0
        self._speech_peak_rms = None
        self._last_tail_silence_reason = ""
        self._stream_channels = max(1, self.config.channels)
        self._capture_sample_rate = self.config.sample_rate
        self.selected_device = None
        self._silence_counter = 0
        self._inactive_peak_rms = None
        self._speech_threshold = self.config.speech_threshold_blocks
        self._silence_limit = self.config.silence_limit_blocks
        configured_min_speech_threshold = _float_or_default(self.config.min_speech_threshold, -45.0)
        configured_max_speech_threshold = _float_or_default(
            self.config.max_speech_threshold,
            SAFE_MAX_SPEECH_THRESHOLD_DBFS,
        )
        if configured_min_speech_threshold > configured_max_speech_threshold:
            configured_min_speech_threshold, configured_max_speech_threshold = (
                configured_max_speech_threshold,
                configured_min_speech_threshold,
            )
        self._max_speech_threshold = min(
            configured_max_speech_threshold,
            SAFE_MAX_SPEECH_THRESHOLD_DBFS,
        )
        self._min_speech_threshold = min(configured_min_speech_threshold, self._max_speech_threshold)
        if configured_max_speech_threshold > self._max_speech_threshold + 0.1:
            logger.info(
                "语音门限上限已收紧: configured={:.1f} dBFS, effective={:.1f} dBFS",
                configured_max_speech_threshold,
                self._max_speech_threshold,
            )
        self._static_energy_threshold = self._clamp_threshold(
            _float_or_default(self.config.silence_threshold, -40.0)
        )
        self._energy_threshold = self._static_energy_threshold
        self._noise_calibration_seconds = max(
            0.0,
            _float_or_default(self.config.noise_calibration_seconds, 0.0),
        )
        self._noise_margin_db = _float_or_default(self.config.noise_margin_db, 7.0)
        self._noise_rms_values = []
        self._noise_samples = 0
        self._noise_floor = None
        self._noise_calibrated = self._noise_calibration_seconds <= 0
        initial_gate = getattr(self.config, "initial_energy_threshold_dbfs", None)
        initial_floor = getattr(self.config, "initial_noise_floor_dbfs", None)
        if initial_gate is not None:
            try:
                requested_gate = float(initial_gate)
                self._energy_threshold = self._clamp_threshold(requested_gate)
                self._noise_floor = float(initial_floor) if initial_floor is not None else None
                self._noise_calibrated = True
                gate_note = ""
                if requested_gate > self._energy_threshold + 0.1:
                    gate_note = f" (从 {requested_gate:.1f} dBFS 收紧)"
                logger.info(
                    "沿用上次背景噪声门限: noise_floor={}, speech_threshold={:.1f} dBFS{}",
                    f"{self._noise_floor:.1f} dBFS" if self._noise_floor is not None else "unknown",
                    self._energy_threshold,
                    gate_note,
                )
            except Exception:
                pass
        self._max_buffer_blocks = self.config.max_buffer_blocks
        self._max_speech_seconds = float(self.config.max_speech_seconds or 0)
        strategy = getattr(self.config, "speech_strategy", "")
        self._adaptive_limit = {"english_incremental": 3.36, "english_adaptive_short": 3.6,
                                "english_adaptive": 5.0}.get(strategy)
        self._incremental = strategy == "english_incremental"
        self._window = None
        self._checkpoint = 0
        self._probe_debt_seconds = 0.0
        self._pre_roll_ms = max(0.0, _float_or_default(getattr(self.config, "pre_roll_ms", 600), 600.0))
        self._speech_idle_timeout_ms = max(
            0.0,
            _float_or_default(getattr(self.config, "speech_idle_timeout_ms", 900), 900.0),
        )
        self._soft_silence_margin_db = max(
            0.0,
            _float_or_default(getattr(self.config, "soft_silence_margin_db", 10.0), 10.0),
        )
        self._soft_silence_gate_margin_db = max(
            0.0,
            _float_or_default(getattr(self.config, "soft_silence_gate_margin_db", 5.0), 5.0),
        )
        self._pre_roll_buffer = []
        self._pre_roll_samples = 0
        self._last_audio_activity_at = None
        aggressiveness = max(0, min(3, int(getattr(self.config, "vad_aggressiveness", 2) or 2)))
        self._vad = webrtcvad.Vad(aggressiveness)
        self._vad_sample_rate = 16000

    def _enqueue_audio_block(self, data: bytes, captured_at=None):
        captured_at = time.perf_counter_ns() if captured_at is None else captured_at
        if captured_at <= self._discard_before:
            return
        block = (data, time.monotonic(), captured_at)
        try:
            self._audio_queue.put_nowait(block)
            return
        except queue.Full:
            pass

        dropped = 0
        try:
            self._audio_queue.get_nowait()
            dropped = 1
        except queue.Empty:
            pass

        try:
            self._audio_queue.put_nowait(block)
        except queue.Full:
            dropped += 1

        if dropped:
            self._dropped_audio_queue_blocks += dropped
            now = time.monotonic()
            if now - self._last_audio_queue_drop_log_at >= 5.0:
                self._last_audio_queue_drop_log_at = now
                logger.warning(
                    "raw audio queue full: dropped old blocks, queue_max={}, total_dropped={}",
                    self._audio_queue_max_blocks,
                    self._dropped_audio_queue_blocks,
                )

    def cancel(self):
        """No more sound from now on. Unlike stop() it waits for nothing."""
        self._running = False

    def wait(self):
        """Until the thread that records is really gone."""

    def stop(self):
        self._running = False

    def set_speech_callback(self, callback: Callable):
        """设置语音检测回调"""
        self._on_speech_callback = callback

    def current_noise_gate(self):
        return self._noise_floor, self._energy_threshold, self._noise_calibrated

    def discard_before(self, cutoff):
        """Consumer-side fence, including pre-roll and speech spanning a switch."""
        if cutoff <= self._discard_before:
            return 0
        self._discard_before = cutoff
        cleared = len(self._speech_buffer) + len(self._pre_roll_buffer)
        self._reset_speech_buffer()
        self._probe_debt_seconds = 0.0
        self._opening_turn = True
        self._between_turn_samples = 0
        self._clear_pre_roll()
        self._last_audio_activity_at = None
        return cleared

    def clear_pending_audio(self) -> int:
        cleared = self.discard_before(time.perf_counter_ns())
        while True:
            try:
                self._audio_queue.get_nowait()
                cleared += 1
            except queue.Empty:
                break
        logger.info("audio pending buffers cleared: blocks={}", cleared)
        return cleared

    def _quiet_short_turn(self) -> bool:
        # Only the opt-in profile can change segmentation. Count actual VAD
        # speech, excluding the pre-roll and energy-only activity.
        if (getattr(self.config, "speech_strategy", "") != "english_fast"
                or self._speech_peak_rms is None or self._speech_peak_rms > -30
                or self._speech_voice_blocks < self._speech_threshold):
            return False
        rate = max(1, self.config.sample_rate)
        return .4 <= self._speech_voice_samples / rate < .8

    def _take_blocks(self):
        blocks = []
        while not self._audio_queue.empty():
            try:
                block = self._audio_queue.get_nowait()
                # Untimed PCM is also accepted by replay tools.
                data, stamp = block[:2] if isinstance(block, tuple) else (block, 0.0)
                # Keep the monotonic clock for latency, but use a high-resolution
                # fence for callbacks on Windows where monotonic ticks can tie.
                block_start = block[2] if isinstance(block, tuple) and len(block) == 3 else 0
                # A callback may finish enqueuing after clear_pending_audio drained the queue.
                if self._discard_before and block_start <= self._discard_before:
                    continue
                blocks.append((data, stamp))
            except queue.Empty:
                break
        return blocks

    def waiting_blocks(self):
        """[(PCM, time.monotonic() of its arrival)] of all new sound, for a listener that finds the sentences itself."""
        blocks = self._take_blocks()
        if blocks:
            self.last_level_dbfs = calculate_rms_dbfs(np.frombuffer(b"".join(data for data, _ in blocks), dtype=np.int16))
        return blocks

    def process_audio(self) -> Optional[SpeechSegment]:
        """处理音频队列，检测语音片段"""
        blocks = self._take_blocks()
        frames = [data for data, _ in blocks]
        captured_at = blocks[-1][1] if blocks else 0.0

        if not frames:
            return self._handle_idle_timeout(time.monotonic())

        audio_data = b"".join(frames)
        self._last_audio_activity_at = time.monotonic()
        logger.debug(f'收到音频块: {len(audio_data)} 字节')

        # 基于 dBFS 能量的语音活动检测，启动后会用背景噪声自动校准阈值。
        audio_np = np.frombuffer(audio_data, dtype=np.int16).astype(np.float32)
        if len(audio_np) == 0:
            return None
        rms = calculate_rms_dbfs(audio_np)
        self.last_level_dbfs = rms
        self.last_level_at = time.monotonic()
        self._update_noise_gate(rms, len(audio_np))
        vad_speech, vad_ratio = self._is_vad_speech(audio_np)
        energy_activity = rms > self._energy_threshold
        is_activity = bool(vad_speech or energy_activity)
        # Compare an energy-only onset with the preceding inactive windows.
        # A steady low-level tail may pass the absolute energy gate while still
        # being a tail; it must not keep resetting silence forever.
        energy_reentry = bool(
            energy_activity
            and self._inactive_peak_rms is not None
            and rms > self._inactive_peak_rms + min(4.0, self._soft_silence_margin_db)
        )
        renewed_activity = bool(vad_speech or energy_reentry)
        emitted_on_reentry = None
        quiet_turn = self._quiet_short_turn()
        # Split after just one quiet block only for a strong onset. A
        # relative rise alone can also be emphasis inside faint speech.
        louder_onset = (getattr(self.config, "speech_strategy", "") == "english_fast"
                        and self._silence_counter == 1 and vad_speech and rms >= -24
                        and self._speech_voice_samples >= .4 * self.config.sample_rate
                        and self._speech_peak_rms is not None and self._speech_peak_rms <= -20
                        and self._inactive_peak_rms is not None
                        and rms >= self._speech_peak_rms + 5 and rms >= self._inactive_peak_rms + 14)
        # A brief pause *within* faint speech often precedes the last word.
        # Only bridge a clean pause with a similar-level voiced continuation.
        continuation = (quiet_turn and self._silence_counter >= self._silence_limit
                        and not louder_onset and vad_speech and abs(rms - self._speech_peak_rms) < 15)
        phrase = False
        if (getattr(self.config, "speech_strategy", "") == "english_fast"
                and is_activity and self._silence_counter < max(1, self._silence_limit - 1)
                and self._speech_peak_rms is not None and self._speech_peak_rms >= self._energy_threshold + 8
                and self._speech_voice_samples >= .8 * self.config.sample_rate
                and self._buffer_duration_seconds() >= 1.25):
            from .phrase_boundary import phrase_boundary
            # Only the opening can use a brief pause. Interior words retain
            # the longer pause requirement even after a forced segment cut.
            # A speculative cut in the last 300 ms of the segment buys
            # little time and may split a word just before the normal cut.
            duration = self._buffer_duration_seconds()
            early = (self._opening_turn and vad_speech and 1.44 <= duration <= self._max_speech_seconds - .30
                     and self._speech_peak_rms >= -26.)
            phrase = phrase_boundary(self._speech_buffer, audio_np, self.config.sample_rate,
                                     self._energy_threshold, opening=early)
        if (self._adaptive_limit and self._buffer_duration_seconds() >= 2.04
                and is_activity and self._speech_voice_blocks >= self._speech_threshold):
            # Look across the block boundary. A relative level dip in the
            # middle of a word alone is not evidence for a new phrase.
            from .phrase_boundary import phrase_boundary
            phrase = phrase_boundary(self._speech_buffer, audio_np, self.config.sample_rate,
                                     self._energy_threshold, opening=self._buffer_duration_seconds() >= 2.5)
        # A new voice window after an established pause belongs to the next
        # utterance.  The soft-tail gate below can otherwise classify a quiet
        # new onset as more of the previous tail, append it to the old segment,
        # and make Whisper decode an unfinished phrase with the wrong boundary.
        if (
            self._speech_buffer
            and self._speech_voice_blocks >= self._speech_threshold
            and (louder_onset or phrase or (self._silence_counter >= max(1, self._silence_limit - 1)
                                  and renewed_activity and not continuation))
        ):
            logger.debug(
                "speech reentry after {} inactive windows: rms={:.1f} dBFS, vad={}, energy={}",
                self._silence_counter, rms, vad_speech, energy_activity,
            )
            reason = "speech_level_change" if louder_onset else "speech_reentry"
            emitted_on_reentry = self._emit_speech_buffer("phrase_pause" if phrase and not louder_onset else reason)
        tail_silence_reason = ""
        if self._speech_buffer and self._speech_peak_rms is not None:
            enough_voice = self._speech_voice_blocks >= self._speech_threshold
            relative_tail = (
                self._soft_silence_margin_db > 0
                and rms <= self._speech_peak_rms - self._soft_silence_margin_db
            )
            near_noise_gate = (
                self._soft_silence_gate_margin_db > 0
                and rms <= self._energy_threshold + self._soft_silence_gate_margin_db
                and rms <= self._speech_peak_rms - min(4.0, self._soft_silence_margin_db)
            )
            # An accepted onset after an inactive window is renewed speech,
            # even when its level is still far below the earlier speech peak.
            if enough_voice and (relative_tail or near_noise_gate) and not (
                self._silence_counter > 0 and renewed_activity
            ):
                is_activity = False
                tail_silence_reason = "尾音下降" if relative_tail else "接近噪声门限"
                self._last_tail_silence_reason = tail_silence_reason
        logger.debug(
            "audio activity: rms={:.1f} dBFS, gate={:.1f} dBFS, noise={}, vad={}, vad_ratio={:.2f}, energy={}, active={}{}",
            rms,
            self._energy_threshold,
            f"{self._noise_floor:.1f} dBFS" if self._noise_floor is not None else "calibrating",
            vad_speech,
            vad_ratio,
            energy_activity,
            is_activity,
            f' ({tail_silence_reason})' if tail_silence_reason else '',
        )

        if is_activity:
            self._between_turn_samples = 0
            self._voice_end_monotonic = captured_at
            if not self._speech_buffer and self._pre_roll_buffer:
                for pre_roll_data, pre_roll_samples in self._pre_roll_buffer:
                    self._speech_buffer.append(pre_roll_data)
                    self._speech_buffer_samples += pre_roll_samples
                logger.debug(
                    '补入语音开头预缓冲: {} 块, {:.0f}ms',
                    len(self._pre_roll_buffer),
                    self._pre_roll_samples * 1000 / max(1, int(self._capture_sample_rate or self.config.sample_rate or 16000)),
                )
                self._clear_pre_roll()
            self._speech_buffer.append(audio_data)
            self._speech_buffer_samples += len(audio_np)
            if vad_speech:
                self._speech_voice_samples += len(audio_np)
                self._speech_voice_blocks += 1
                self._speech_vad_voice_blocks += 1
            elif energy_activity:
                self._speech_energy_voice_blocks += 1
            self._speech_peak_rms = rms if self._speech_peak_rms is None else max(self._speech_peak_rms, rms)
            self._silence_counter = 0
            self._inactive_peak_rms = None
            self._last_tail_silence_reason = ""
            logger.debug(
                '语音缓冲区: {} 块, {:.1f}s',
                len(self._speech_buffer),
                self._buffer_duration_seconds(),
            )
            should_split, reason = self._should_force_split()
            if should_split:
                logger.warning('连续有声，强制切分语音片段: {}', reason)
                return self._emit_speech_buffer(reason)
            if self._incremental and self._on_speech_callback and self._checkpoint < 3:
                self._offer_checkpoint(vad_speech)
        elif self._speech_buffer:
            self._speech_buffer.append(audio_data)
            self._speech_buffer_samples += len(audio_np)
            self._silence_counter += 1
            self._inactive_peak_rms = (
                rms if self._inactive_peak_rms is None else max(self._inactive_peak_rms, rms)
            )
            if not self._last_tail_silence_reason:
                self._last_tail_silence_reason = tail_silence_reason or "低于语音门限"
            logger.debug(f'静音计数: {self._silence_counter}/{self._silence_limit}')
            if (self._silence_counter >= self._silence_limit
                    and self._speech_voice_blocks < self._speech_threshold):
                logger.debug(
                    "capture short segment promoted to candidate: voice_blocks={}",
                    self._speech_voice_blocks,
                )
                reason = "candidate_short_segment/silence_end"
                if self._last_tail_silence_reason:
                    reason = f"{reason}/{self._last_tail_silence_reason}"
                logger.info(
                    "capture candidate short segment: vad_blocks={}, energy_blocks={}, total_blocks={}",
                    self._speech_vad_voice_blocks,
                    self._speech_energy_voice_blocks,
                    len(self._speech_buffer),
                )
                return self._emit_speech_buffer(reason)
        else:
            self._between_turn_samples += len(audio_np)
            if self._between_turn_samples >= .6 * self.config.sample_rate:
                self._opening_turn = True
            self._append_pre_roll(audio_data, len(audio_np))

        # 检测语音片段结束
        if (self._silence_counter >= self._silence_limit
                and self._speech_voice_blocks >= self._speech_threshold):
            if (quiet_turn and self._silence_counter < self._silence_limit + 2
                    and self._inactive_peak_rms is not None and self._inactive_peak_rms < -60
                    and self._buffer_duration_seconds() < self._max_speech_seconds):
                return None
            reason = "静音结束"
            if self._last_tail_silence_reason:
                reason = f"{reason}/{self._last_tail_silence_reason}"
            return self._emit_speech_buffer(reason)

        return emitted_on_reentry

    def _clamp_threshold(self, threshold: float) -> float:
        return max(self._min_speech_threshold, min(self._max_speech_threshold, float(threshold)))

    def _update_noise_gate(self, rms: float, sample_count: int):
        if self._noise_calibrated:
            return
        self._noise_rms_values.append(rms)
        self._noise_samples += sample_count
        sample_rate = max(1, int(self._capture_sample_rate or self.config.sample_rate or 16000))
        if self._noise_samples < self._noise_calibration_seconds * sample_rate:
            return

        # Use a low percentile so a brief voice/game burst during startup does
        # not raise the floor enough to swallow quiet speech.
        self._noise_floor = float(np.percentile(self._noise_rms_values, 20))
        dynamic_threshold = self._noise_floor + self._noise_margin_db
        self._energy_threshold = self._clamp_threshold(dynamic_threshold)
        self._noise_calibrated = True
        gate_note = ""
        if dynamic_threshold > self._energy_threshold + 0.1:
            gate_note = f" (动态值 {dynamic_threshold:.1f} dBFS 已收紧)"
        logger.info(
            "背景噪声校准完成: noise_floor={:.1f} dBFS, speech_threshold={:.1f} dBFS{}",
            self._noise_floor,
            self._energy_threshold,
            gate_note,
        )

    def _append_pre_roll(self, audio_data: bytes, sample_count: int):
        if self._pre_roll_ms <= 0 or sample_count <= 0:
            return
        self._pre_roll_buffer.append((audio_data, sample_count))
        self._pre_roll_samples += sample_count
        sample_rate = max(1, int(self._capture_sample_rate or self.config.sample_rate or 16000))
        max_samples = max(1, int(sample_rate * self._pre_roll_ms / 1000))
        while len(self._pre_roll_buffer) > 1 and self._pre_roll_samples > max_samples:
            _, removed_samples = self._pre_roll_buffer.pop(0)
            self._pre_roll_samples -= removed_samples

    def _clear_pre_roll(self):
        self._pre_roll_buffer.clear()
        self._pre_roll_samples = 0

    def _is_vad_speech(self, audio_np: np.ndarray) -> tuple:
        if len(audio_np) == 0:
            return False, 0.0
        try:
            source_rate = max(1, int(self._capture_sample_rate or self.config.sample_rate or 16000))
            mono = audio_np.astype(np.float32, copy=False)
            if source_rate != self._vad_sample_rate:
                target_len = max(1, int(len(mono) * self._vad_sample_rate / source_rate))
                x_old = np.linspace(0, 1, len(mono), dtype=np.float32)
                x_new = np.linspace(0, 1, target_len, dtype=np.float32)
                mono = np.interp(x_new, x_old, mono).astype(np.float32)
            samples = np.clip(mono, -32768, 32767).astype(np.int16)
            frame_samples = int(self._vad_sample_rate * 0.02)
            if len(samples) < frame_samples:
                return False, 0.0
            voiced = 0
            total = 0
            for start in range(0, len(samples) - frame_samples + 1, frame_samples):
                frame = samples[start:start + frame_samples]
                if len(frame) != frame_samples:
                    continue
                total += 1
                if self._vad.is_speech(frame.tobytes(), self._vad_sample_rate):
                    voiced += 1
            if total <= 0:
                return False, 0.0
            ratio = voiced / total
            return ratio >= 0.35, ratio
        except Exception as exc:
            logger.debug("WebRTC VAD failed, keeping energy activity as candidate context: {}", exc)
            return False, 0.0

    def _handle_idle_timeout(self, now: float) -> Optional[bytes]:
        if self._last_audio_activity_at is None:
            return None

        idle_ms = (now - self._last_audio_activity_at) * 1000
        if not self._speech_buffer:
            if idle_ms >= 600:
                self._opening_turn = True
            if self._pre_roll_buffer and idle_ms >= max(self._pre_roll_ms, self._speech_idle_timeout_ms):
                self._clear_pre_roll()
            return None

        if self._speech_idle_timeout_ms <= 0 or idle_ms < self._speech_idle_timeout_ms:
            return None

        return self._emit_speech_buffer(f"idle {idle_ms:.0f}ms")

    def _buffer_duration_seconds(self) -> float:
        sample_rate = max(1, int(self.config.sample_rate or self._capture_sample_rate or 16000))
        return self._speech_buffer_samples / sample_rate

    def _continuous_voice(self):
        # Require real VAD coverage, not just persistent music above the gate.
        return (self._speech_vad_voice_blocks >= .55 * len(self._speech_buffer)
                and self._speech_peak_rms is not None
                and self._speech_peak_rms >= self._energy_threshold + 6)

    def _offer_checkpoint(self, voiced):
        # Reserve a long window first. Only pay for a draft if speech is
        # still sustained three capture blocks later. The final cut is
        # independent of whether the worker accepts a checkpoint.
        at = (1.56, 1.92, 3.00)[self._checkpoint]
        duration = self._buffer_duration_seconds()
        if duration < at:
            return
        self._checkpoint += 1
        if (duration > at + .24 or not voiced or not self._continuous_voice()
                or self._speech_voice_samples < self.config.sample_rate):
            self._checkpoint = 3
            return
        if self._checkpoint == 1:
            # Reserve two extra passes only for dense speech. Refill from
            # time actually carried beyond the old cut, never from silence.
            if self._probe_debt_seconds > 0 or self._speech_vad_voice_blocks < .80 * len(self._speech_buffer):
                self._checkpoint = 3
                return
            self._probe_debt_seconds = 2 * self._max_speech_seconds
            self._window = object()
            return
        if self._checkpoint == 2:
            # VAD hangover can persist into a quiet tail. Require at least
            # one recent block within 12 dB of the utterance peak.
            floor = 32768 ** 2 * 10 ** ((self._speech_peak_rms - 12) / 10)
            if not any(np.mean(np.frombuffer(b, dtype="<i2").astype(np.float32) ** 2) >= floor
                       for b in self._speech_buffer[-3:]):
                self._checkpoint = 3
                return
        self._on_speech_callback(self._snapshot_speech("asr_checkpoint", partial=True))

    def _should_force_split(self):
        limit = self._max_speech_seconds
        if self._adaptive_limit and self._continuous_voice():
            limit = 5.0 if self._window is not None else self._adaptive_limit
        if limit > 0 and self._buffer_duration_seconds() >= limit:
            return True, f"达到最长 {limit:g}s"
        if self._max_buffer_blocks > 0 and len(self._speech_buffer) >= self._max_buffer_blocks:
            return True, f"达到块数上限 {self._max_buffer_blocks}"
        return False, ""

    def _reset_speech_buffer(self):
        self._window = None
        self._checkpoint = 0
        self._voice_end_monotonic = 0.0
        self._speech_buffer.clear()
        self._speech_buffer_samples = 0
        self._speech_voice_samples = 0
        self._speech_voice_blocks = 0
        self._speech_vad_voice_blocks = 0
        self._speech_energy_voice_blocks = 0
        self._speech_peak_rms = None
        self._last_tail_silence_reason = ""
        self._silence_counter = 0
        self._inactive_peak_rms = None

    def _snapshot_speech(self, reason: str, *, partial=False) -> SpeechSegment:
        speech_data = b"".join(self._speech_buffer)
        sample_rate = max(1, int(self.config.sample_rate or self._capture_sample_rate or 16000))
        duration = self._buffer_duration_seconds()
        voice_duration = self._speech_voice_samples / sample_rate
        block_count = len(self._speech_buffer)
        voice_blocks = self._speech_voice_blocks
        vad_voice_blocks = self._speech_vad_voice_blocks
        energy_voice_blocks = self._speech_energy_voice_blocks
        vad_confidence = vad_voice_blocks / max(1, block_count)
        activity_source = "vad" if vad_voice_blocks else ("energy" if energy_voice_blocks else "unknown")
        peak_rms = float(self._speech_peak_rms if self._speech_peak_rms is not None else -120.0)
        tail_seconds = 0.0
        if self._silence_counter >= self._silence_limit > 0:
            tail = self._speech_buffer[-self._silence_counter:]
            tail_seconds = sum(map(len, tail)) / (2 * sample_rate)
        return SpeechSegment(
            window=self._window,
            partial=partial,
            audio_data=speech_data,
            confirmed_silence_seconds=tail_seconds,
            sample_rate=sample_rate,
            duration_seconds=duration,
            voice_duration_seconds=voice_duration,
            block_count=block_count,
            voice_blocks=voice_blocks,
            peak_rms_dbfs=peak_rms,
            energy_threshold_dbfs=float(self._energy_threshold),
            noise_floor_dbfs=self._noise_floor,
            reason=reason,
            vad_voice_blocks=vad_voice_blocks,
            energy_voice_blocks=energy_voice_blocks,
            vad_confidence=vad_confidence,
            activity_source=activity_source,
            voice_end_monotonic=getattr(self, "_voice_end_monotonic", 0.0),
            latency_mode=normalize_latency_mode(getattr(self.config, 'diagnostics_latency_mode', '') or getattr(self.config, 'latency_mode', '')),
        )

    def _emit_speech_buffer(self, reason: str) -> SpeechSegment:
        segment = self._snapshot_speech(reason)
        if self._probe_debt_seconds and self._continuous_voice():
            extra = max(0.0, segment.duration_seconds - self._max_speech_seconds
                        - self._silence_counter * self.config.chunk_duration_ms / 1000)
            self._probe_debt_seconds = max(0.0, self._probe_debt_seconds - extra)
        logger.info(
            '检测到语音片段: {} 字节, {:.1f}s/{:.1f}s 语音, {} 块/{} 语音块, peak={:.1f} dBFS, gate={:.1f} dBFS ({})',
            len(segment.audio_data),
            segment.duration_seconds,
            segment.voice_duration_seconds,
            segment.block_count,
            segment.voice_blocks,
            segment.peak_rms_dbfs,
            self._energy_threshold,
            reason,
        )
        # Even a short confirmed answer ends the opening. Do not treat
        # the next speaker as a continuation of the initial silence.
        if segment.voice_blocks >= self._speech_threshold:
            self._opening_turn = False
        self._reset_speech_buffer()

        if self._on_speech_callback:
            self._on_speech_callback(segment)

        return segment

