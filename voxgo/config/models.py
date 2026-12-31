"""Shared configuration values used by persistence and editable UI copies."""

DEFAULT_CPU_THREADS = 2
MAX_CPU_THREADS = 4


def normalize_cpu_threads(value) -> int:
    """Keep the old zero/unspecified default and bound manual CPU inference."""
    try:
        count = int(value) if not isinstance(value, bool) else DEFAULT_CPU_THREADS
    except (ValueError, TypeError, OverflowError):
        count = DEFAULT_CPU_THREADS
    return max(1, min(MAX_CPU_THREADS, count or DEFAULT_CPU_THREADS))
