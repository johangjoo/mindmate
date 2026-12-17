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
    *,
    prefer_name: bool = False,
):
    if config.profile.wake_engine == "sherpa":
        detector_class = load_sherpa_detector()
        return detector_class(
            wake_phrases=config.profile.wake_phrases,
            model_dir=config.profile.wake_model_path,
            threshold=config.profile.wake_sensitivity,
            debounce_seconds=0.0 if prefer_name else config.profile.wake_debounce_seconds,
            input_device=config.profile.input_device,
            on_recognition=on_recognition,
            prefer_name=prefer_name,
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
        "sherpa engine is selected, but the sherpa detector could not be loaded.\n"
        "Check PYTHONPATH and Pi dependencies with: cd raspberry_pi && bash check.sh\n"
        f"{_format_import_errors(errors)}"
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
        "Porcupine engine is selected, but the detector could not be loaded.\n"
        "Install pvporcupine separately with `pip install pvporcupine==4.0.2`.\n"
        f"{_format_import_errors(errors)}"
    ) from errors[-1]


def _format_import_errors(errors: list[ModuleNotFoundError]) -> str:
    if not errors:
        return ""
    details = []
    for exc in errors:
        missing = getattr(exc, "name", None) or "unknown"
        details.append(f"- missing {missing}: {exc}")
    return "Import errors:\n" + "\n".join(details)
