from __future__ import annotations

from collections.abc import Callable

try:
    from config import AppConfig
    from wakeword.openwakeword_detector import OpenWakeWordDetector
    from wakeword.porcupine_detector import PorcupineWakeWordDetector
except ModuleNotFoundError:
    from src.config import AppConfig
    from src.wakeword.openwakeword_detector import OpenWakeWordDetector
    from src.wakeword.porcupine_detector import PorcupineWakeWordDetector


def create_wakeword_detector(
    config: AppConfig,
    on_recognition: Callable[[str, str], None] | None = None,
):
    if config.profile.wake_engine == "openwakeword":
        return OpenWakeWordDetector(
            wake_phrases=config.profile.wake_phrases,
            model_paths=config.profile.wake_openwakeword_model_paths,
            threshold=config.profile.wake_sensitivity,
            debounce_seconds=config.profile.wake_debounce_seconds,
            input_device=config.profile.input_device,
            on_recognition=on_recognition,
        )

    if config.profile.wake_engine == "porcupine":
        return PorcupineWakeWordDetector(
            access_key=config.picovoice_access_key,
            wake_phrases=config.profile.wake_phrases,
            builtin_keywords=config.profile.wake_builtin_keywords,
            keyword_paths=config.profile.wake_keyword_paths,
            model_path=config.profile.wake_model_path,
            sensitivity=config.profile.wake_sensitivity,
            debounce_seconds=config.profile.wake_debounce_seconds,
            input_device=config.profile.input_device,
            on_recognition=on_recognition,
        )

    raise RuntimeError(f"Unsupported wake_engine: {config.profile.wake_engine}")
