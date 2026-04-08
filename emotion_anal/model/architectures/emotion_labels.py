from __future__ import annotations


# 모델/집계 코드가 같은 라벨 정의를 공유하도록 상수를 분리했다.
MODEL_NAME = "klue/roberta-base"
EMOTION_LABELS = [
    "기쁨",
    "슬픔",
    "분노",
    "공포",
    "혐오",
    "놀람",
]
LABEL_TO_ID = {label: index for index, label in enumerate(EMOTION_LABELS)}
ID_TO_LABEL = {index: label for label, index in LABEL_TO_ID.items()}
