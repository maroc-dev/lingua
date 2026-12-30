"""The boundary between editable settings and independently owned runtime values."""
from copy import deepcopy
from dataclasses import fields

from voxgo.translation.base import TranslationConfig, normalize_translation_provider


def translation_snapshot(config, source_lang="", target_lang="") -> TranslationConfig:
    """Copy every setting, including nested user phrases and future fields."""
    if isinstance(config, TranslationConfig):
        result = deepcopy(config)
    else:
        # Older integrations may supply only a subset of settings.
        result = TranslationConfig(**{
            field.name: deepcopy(getattr(config, field.name))
            for field in fields(TranslationConfig) if field.init and hasattr(config, field.name)
        })
    result.provider = normalize_translation_provider(result.provider, default=result.provider)
    result.source_lang = source_lang or result.source_lang
    result.target_lang = target_lang or result.target_lang
    return result


def recognition_snapshot(whisper):
    return deepcopy(whisper)


def speech_snapshot(config):
    """Resolve the source-specific policy once per settings change."""
    from voxgo.asr.language_profiles import effective_speech_config
    from voxgo.config.schema import AppConfig

    return effective_speech_config(AppConfig(
        audio=deepcopy(config.audio), whisper=recognition_snapshot(config.whisper),
        debug=deepcopy(config.debug),
        # Speech work needs the live deadline and language policy, never the key.
        translation=TranslationConfig(
            local_model=getattr(config.translation, "local_model", "opus-mt-en-zh"),
            provider=config.translation.provider, source_lang=config.translation.source_lang,
            target_lang=config.translation.target_lang, timeout_seconds=config.translation.timeout_seconds,
        ),
    ))


def translation_route(config):
    """Compare locally only. This tuple contains credentials and must never be logged."""
    return (
        normalize_translation_provider(config.provider), config.api_key, config.model,
        config.endpoint, config.local_model, config.proxy_mode, config.proxy_host, config.proxy_port,
        config.subtitle_prompt, config.context_messages, config.incremental_subtitles,
        config.max_concurrent_requests if config.provider == "openai_compatible" else None,
    )


