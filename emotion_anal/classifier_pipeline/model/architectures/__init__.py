"""감정 분류 모델 정의를 모아두는 패키지."""

from .emotion_labels import EMOTION_LABELS, ID_TO_LABEL, LABEL_TO_ID, MODEL_NAME

__all__ = [
    "MODEL_NAME",
    "EMOTION_LABELS",
    "LABEL_TO_ID",
    "ID_TO_LABEL",
    "EmotionClassifier",
    "load_training_metadata",
    "load_tokenizer",
    "load_model_and_tokenizer",
]


def __getattr__(name: str):
    if name in {"EmotionClassifier", "load_training_metadata", "load_tokenizer", "load_model_and_tokenizer"}:
        from .emotion_classifier import (
            EmotionClassifier,
            load_model_and_tokenizer,
            load_tokenizer,
            load_training_metadata,
        )

        exports = {
            "EmotionClassifier": EmotionClassifier,
            "load_training_metadata": load_training_metadata,
            "load_tokenizer": load_tokenizer,
            "load_model_and_tokenizer": load_model_and_tokenizer,
        }
        return exports[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
