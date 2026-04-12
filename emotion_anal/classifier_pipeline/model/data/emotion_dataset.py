from __future__ import annotations

import json
import random
import warnings
from pathlib import Path
from typing import Dict, List, Tuple

import torch
from torch.utils.data import DataLoader, Dataset
from transformers import AutoTokenizer

from emotion_anal.classifier_pipeline.model.architectures.emotion_labels import EMOTION_LABELS, LABEL_TO_ID

# JSON 또는 JSONL 파일에서 학습/평가 레코드를 읽어온다.
def load_records(path: str) -> List[Dict[str, str]]:
    file_path = Path(path)
    suffix = file_path.suffix.lower()

    if suffix == ".jsonl":
        records: List[Dict[str, str]] = []
        with file_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                records.append(json.loads(line))
        return records

    if suffix == ".json":
        data = json.loads(file_path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError("JSON 데이터는 배열 형태여야 함.")
        return data

    raise ValueError("지원하지 않는 파일 형식임. .json 또는 .jsonl 사용 필요.")

# 감정 라벨 비율을 유지하면서 train/valid로 나누는 stratified split 함수다.
def split_records(records: List[Dict[str, str]], valid_ratio: float, seed: int) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    if not 0.0 < valid_ratio < 1.0:
        raise ValueError("valid_ratio는 0과 1 사이 값이어야 함.")
    if len(records) < 2:
        raise ValueError("학습/검증 분할을 위해 최소 2개 이상 데이터가 필요함.")

    rng = random.Random(seed)
    records_by_label: Dict[str, List[Dict[str, str]]] = {}
    for record in records:
        label = record["emotion"]
        records_by_label.setdefault(label, []).append(record)

    train_records: List[Dict[str, str]] = []
    valid_records: List[Dict[str, str]] = []

    for label, label_records in records_by_label.items():
        if len(label_records) < 2:
            raise ValueError(f"라벨 '{label}'은 stratified split을 위해 최소 2개 이상 필요함.")

        shuffled_label_records = list(label_records)
        rng.shuffle(shuffled_label_records)

        label_valid_size = max(1, int(len(shuffled_label_records) * valid_ratio))
        label_train_size = len(shuffled_label_records) - label_valid_size
        if label_train_size < 1:
            raise ValueError(f"라벨 '{label}'의 학습 데이터가 1개 이상 남도록 valid_ratio를 조정해야 함.")

        train_records.extend(shuffled_label_records[:label_train_size])
        valid_records.extend(shuffled_label_records[label_train_size:])

    rng.shuffle(train_records)
    rng.shuffle(valid_records)
    return train_records, valid_records

# 데이터셋에 정의되지 않은 라벨이나 누락된 라벨이 있는지 확인한다.
def validate_dataset_labels(records: List[Dict[str, str]]) -> None:
    dataset_labels = {record["emotion"] for record in records}
    unknown_labels = sorted(dataset_labels - set(EMOTION_LABELS))
    if unknown_labels:
        raise ValueError(f"정의되지 않은 감정 라벨이 데이터에 포함되어 있음: {unknown_labels}")

    missing_labels = sorted(set(EMOTION_LABELS) - dataset_labels)
    if missing_labels:
        warnings.warn(
            f"현재 데이터셋에 포함되지 않은 감정 라벨이 있음: {missing_labels}. "
            "이 라벨들은 현재 학습 실행에서 사실상 학습되지 않음.",
            UserWarning,
        )

# 텍스트와 감정 라벨을 토크나이즈해 학습 가능한 샘플로 바꾸는 Dataset이다.
class EmotionDataset(Dataset):
    def __init__(self, records: List[Dict[str, str]], tokenizer: AutoTokenizer, max_length: int) -> None:
        self.records = records
        self.tokenizer = tokenizer
        self.max_length = max_length

    # 전체 샘플 수를 반환한다.
    def __len__(self) -> int:
        return len(self.records)

    # 지정한 인덱스의 샘플을 모델 입력 텐서 형태로 변환한다.
    def __getitem__(self, index: int) -> Dict[str, torch.Tensor]:
        record = self.records[index]
        text = record["text"]
        emotion = record["emotion"]

        encoded = self.tokenizer(
            text,
            padding="max_length",
            truncation=True,
            max_length=self.max_length,
            return_tensors="pt",
        )

        return {
            "input_ids": encoded["input_ids"].squeeze(0),
            "attention_mask": encoded["attention_mask"].squeeze(0),
            "labels": torch.tensor(LABEL_TO_ID[emotion], dtype=torch.long),
        }

# 레코드 리스트를 PyTorch DataLoader로 감싸 학습/평가에 사용한다.
def build_dataloader(records: List[Dict[str, str]], tokenizer: AutoTokenizer, max_length: int, batch_size: int, shuffle: bool) -> DataLoader:
    dataset = EmotionDataset(records, tokenizer=tokenizer, max_length=max_length)
    return DataLoader(dataset, batch_size=batch_size, shuffle=shuffle)
