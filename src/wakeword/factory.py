from __future__ import annotations

from collections.abc import Callable
from typing import Any

try:
    from config import AppConfig
except ModuleNotFoundError:
    from src.config import AppConfig


def create_wakeword_detector(
    config: AppConfig,
    on_recognition: Callable[[str, str], None] | None = None,
):
    if config.profile.wake_engine == "openwakeword":
        detector_class = load_openwakeword_detector()
        return detector_class(
            wake_phrases=config.profile.wake_phrases,
            model_paths=config.profile.wake_openwakeword_model_paths,
            threshold=config.profile.wake_sensitivity,
            debounce_seconds=config.profile.wake_debounce_seconds,
            input_device=config.profile.input_device,
            on_recognition=on_recognition,
        )

    if config.profile.wake_engine == "sherpa":
        detector_class = load_sherpa_detector()
        return detector_class(
            wake_phrases=config.profile.wake_phrases,
            model_dir=config.profile.wake_model_path,
            threshold=config.profile.wake_sensitivity,
            debounce_seconds=config.profile.wake_debounce_seconds,
            input_device=config.profile.input_device,
            on_recognition=on_recognition,
        )

    if config.profile.wake_engine == "porcupine":
        detector_class = load_porcupine_detector()
        return detector_class(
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

    raise RuntimeError(f"Unsupported wake_engine: {config.profile.wake_engine!r}")


def load_openwakeword_detector() -> type[Any]:
    errors: list[ModuleNotFoundError] = []

    try:
        from wakeword.openwakeword_detector import OpenWakeWordDetector

        return OpenWakeWordDetector
    except ModuleNotFoundError as exc:
        errors.append(exc)

    try:
        from src.wakeword.openwakeword_detector import OpenWakeWordDetector

        return OpenWakeWordDetector
    except ModuleNotFoundError as exc:
        errors.append(exc)

    raise RuntimeError(
        "openWakeWord engine is selected, but the dependency is not installed. "
        "Install common dependencies with `pip install -r requirements.txt`."
    ) from errors[-1]


def load_sherpa_detector() -> type[Any]:
    errors: list[ModuleNotFoundError] = []

    try:
        from wakeword.sherpa_detector import SherpaWakeWordDetector
        return SherpaWakeWordDetector
    except ModuleNotFoundError as exc:
        errors.append(exc)

    try:
        from src.wakeword.sherpa_detector import SherpaWakeWordDetector
        return SherpaWakeWordDetector
    except ModuleNotFoundError as exc:
        errors.append(exc)

    raise RuntimeError(
        "sherpa engine is selected, but sherpa-onnx is not installed. "
        "Run: pip install sherpa-onnx"
    ) from errors[-1]


def load_porcupine_detector() -> type[Any]:
    errors: list[ModuleNotFoundError] = []

    try:
        from wakeword.porcupine_detector import PorcupineWakeWordDetector

        return PorcupineWakeWordDetector
    except ModuleNotFoundError as exc:
        errors.append(exc)

    try:
        from src.wakeword.porcupine_detector import PorcupineWakeWordDetector

        return PorcupineWakeWordDetector
    except ModuleNotFoundError as exc:
        errors.append(exc)

    raise RuntimeError(
        "Porcupine engine is selected, but the dependency is not installed. "
        "Install pvporcupine separately with `pip install pvporcupine==4.0.2`."
    ) from errors[-1]
