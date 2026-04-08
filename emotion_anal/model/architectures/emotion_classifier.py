from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Tuple

import torch
import torch.nn as nn
from transformers import AutoModel, AutoTokenizer

from .emotion_labels import EMOTION_LABELS, ID_TO_LABEL, LABEL_TO_ID, MODEL_NAME

# 저장된 metadata.json을 읽어 학습 당시 설정을 복원한다.
def load_training_metadata(model_dir: str) -> Dict[str, object]:
    metadata_path = Path(model_dir) / "metadata.json"
    if not metadata_path.exists():
        return {
            "model_name": MODEL_NAME,
            "labels": EMOTION_LABELS,
            "max_length": 128,
        }
    return json.loads(metadata_path.read_text(encoding="utf-8"))

# tokenizer를 로드하고 fast tokenizer 실패 시 fallback을 적용한다.
def load_tokenizer(model_name_or_path: str) -> AutoTokenizer:
    try:
        return AutoTokenizer.from_pretrained(model_name_or_path)
    except ValueError:
        return AutoTokenizer.from_pretrained(model_name_or_path, use_fast=False)

# RoBERTa backbone 위에 단일 감정 분류 head를 얹은 분류 모델이다.
class EmotionClassifier(nn.Module):
    def __init__(self, model_name: str = MODEL_NAME, dropout_prob: float = 0.1) -> None:
        super().__init__()
        # 한국어 문장 표현을 만드는 backbone임.
        self.backbone = AutoModel.from_pretrained(model_name)
        hidden_size = self.backbone.config.hidden_size

        # 분류 전에 과적합을 줄이기 위한 dropout임.
        self.dropout = nn.Dropout(dropout_prob)
        # 단일 감정 라벨을 예측하는 분류 head임.
        self.classifier = nn.Linear(hidden_size, len(EMOTION_LABELS))

    # 토큰화된 입력을 받아 감정 클래스 logits를 반환한다.
    def forward(self, input_ids: torch.Tensor, attention_mask: torch.Tensor) -> torch.Tensor:
        outputs = self.backbone(input_ids=input_ids, attention_mask=attention_mask)
        pooled_output = self.dropout(outputs.last_hidden_state[:, 0])
        return self.classifier(pooled_output)

# 저장된 checkpoint와 tokenizer, metadata를 한 번에 복원한다.
def load_model_and_tokenizer(model_dir: str, device: torch.device) -> Tuple[EmotionClassifier, AutoTokenizer, Dict[str, object]]:
    metadata = load_training_metadata(model_dir)
    model_name = str(metadata.get("model_name", MODEL_NAME))

    tokenizer = load_tokenizer(model_dir)
    model = EmotionClassifier(model_name=model_name)
    model.load_state_dict(torch.load(Path(model_dir) / "best_model.pt", map_location=device))
    model.to(device)
    model.eval()
    return model, tokenizer, metadata
