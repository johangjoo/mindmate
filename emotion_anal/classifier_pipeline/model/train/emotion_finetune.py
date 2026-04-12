from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import torch
import torch.nn as nn
from torch.optim import AdamW

try:
    from emotion_anal.classifier_pipeline.model.architectures.emotion_labels import EMOTION_LABELS, ID_TO_LABEL, MODEL_NAME
    from emotion_anal.classifier_pipeline.model.architectures.emotion_classifier import (
        EmotionClassifier,
        load_model_and_tokenizer,
        load_tokenizer,
    )
    from emotion_anal.classifier_pipeline.model.data.emotion_dataset import (
        build_dataloader,
        load_records,
        split_records,
        validate_dataset_labels,
    )
except ModuleNotFoundError:
    import sys

    sys.path.append(str(Path(__file__).resolve().parents[4]))
    from emotion_anal.classifier_pipeline.model.architectures.emotion_labels import EMOTION_LABELS, ID_TO_LABEL, MODEL_NAME
    from emotion_anal.classifier_pipeline.model.architectures.emotion_classifier import (
        EmotionClassifier,
        load_model_and_tokenizer,
        load_tokenizer,
    )
    from emotion_anal.classifier_pipeline.model.data.emotion_dataset import (
        build_dataloader,
        load_records,
        split_records,
        validate_dataset_labels,
    )

# 학습 실행에 필요한 설정값을 한 객체로 묶는다.
@dataclass
class TrainConfig:
    dataset_path: str
    valid_path: Optional[str] = None
    output_dir: str = "emotion_anal/classifier_pipeline/model/checkpoints/emotion"
    model_name: str = MODEL_NAME
    max_length: int = 128
    batch_size: int = 8
    learning_rate: float = 2e-5
    epochs: int = 3
    dropout_prob: float = 0.1
    seed: int = 42
    valid_ratio: float = 0.2
    early_stopping_patience: int = 2
    early_stopping_min_delta: float = 0.0

# 재현 가능한 학습을 위해 난수 시드를 고정한다.
def set_seed(seed: int) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)

# 현재 환경에서 사용할 학습 장치를 선택한다.
def get_device() -> torch.device:
    # Apple Silicon 환경에서는 MPS를 우선 사용함.
    if torch.backends.mps.is_available():
        return torch.device("mps")
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")

# 예측값과 정답 라벨로 정확도를 계산한다.
def compute_accuracy(predictions: Iterable[int], labels: Iterable[int]) -> float:
    prediction_list = list(predictions)
    label_list = list(labels)
    if not label_list:
        return 0.0
    correct = sum(int(pred == label) for pred, label in zip(prediction_list, label_list))
    return correct / len(label_list)

# 검증 또는 테스트용 dataloader를 돌며 평균 loss와 accuracy를 계산한다.
def evaluate(model: EmotionClassifier, dataloader, device: torch.device) -> Dict[str, float]:
    criterion = nn.CrossEntropyLoss()
    model.eval()

    total_loss = 0.0
    all_predictions: List[int] = []
    all_labels: List[int] = []

    with torch.no_grad():
        for batch in dataloader:
            input_ids = batch["input_ids"].to(device)
            attention_mask = batch["attention_mask"].to(device)
            labels = batch["labels"].to(device)

            logits = model(input_ids=input_ids, attention_mask=attention_mask)
            loss = criterion(logits, labels)

            total_loss += loss.item()
            all_predictions.extend(logits.argmax(dim=-1).cpu().tolist())
            all_labels.extend(labels.cpu().tolist())

    average_loss = total_loss / max(len(dataloader), 1)
    accuracy = compute_accuracy(all_predictions, all_labels)
    return {"loss": average_loss, "accuracy": accuracy}

# 단일 감정 분류 모델을 학습하고 최고 성능 checkpoint를 저장한다.
def train(config: TrainConfig) -> None:
    set_seed(config.seed)
    device = get_device()

    tokenizer = load_tokenizer(config.model_name)
    all_records = load_records(config.dataset_path)
    validate_dataset_labels(all_records)
    if config.valid_path:
        train_records = all_records
        valid_records = load_records(config.valid_path)
    else:
        train_records, valid_records = split_records(all_records, valid_ratio=config.valid_ratio, seed=config.seed)

    train_loader = build_dataloader(
        train_records,
        tokenizer=tokenizer,
        max_length=config.max_length,
        batch_size=config.batch_size,
        shuffle=True,
    )
    valid_loader = build_dataloader(
        valid_records,
        tokenizer=tokenizer,
        max_length=config.max_length,
        batch_size=config.batch_size,
        shuffle=False,
    )

    model = EmotionClassifier(model_name=config.model_name, dropout_prob=config.dropout_prob).to(device)
    optimizer = AdamW(model.parameters(), lr=config.learning_rate)
    criterion = nn.CrossEntropyLoss()

    best_valid_accuracy = 0.0
    epochs_without_improvement = 0
    output_dir = Path(config.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    for epoch in range(1, config.epochs + 1):
        model.train()
        running_loss = 0.0

        for batch in train_loader:
            input_ids = batch["input_ids"].to(device)
            attention_mask = batch["attention_mask"].to(device)
            labels = batch["labels"].to(device)

            optimizer.zero_grad()
            logits = model(input_ids=input_ids, attention_mask=attention_mask)
            loss = criterion(logits, labels)
            loss.backward()
            optimizer.step()

            running_loss += loss.item()

        train_loss = running_loss / max(len(train_loader), 1)
        valid_metrics = evaluate(model, valid_loader, device)

        print(
            f"[Epoch {epoch}] "
            f"train_loss={train_loss:.4f} "
            f"valid_loss={valid_metrics['loss']:.4f} "
            f"valid_accuracy={valid_metrics['accuracy']:.4f}"
        )

        if valid_metrics["accuracy"] > best_valid_accuracy + config.early_stopping_min_delta:
            best_valid_accuracy = valid_metrics["accuracy"]
            epochs_without_improvement = 0
            torch.save(model.state_dict(), output_dir / "best_model.pt")
            tokenizer.save_pretrained(output_dir)
        else:
            epochs_without_improvement += 1
            if epochs_without_improvement >= config.early_stopping_patience:
                print(
                    f"Early stopping: 검증 정확도 개선이 "
                    f"{config.early_stopping_patience} epoch 동안 없어 학습을 중단함"
                )
                break

    metadata = {
        "model_name": config.model_name,
        "labels": EMOTION_LABELS,
        "max_length": config.max_length,
        "best_valid_accuracy": best_valid_accuracy,
        "early_stopping_patience": config.early_stopping_patience,
        "early_stopping_min_delta": config.early_stopping_min_delta,
    }
    (output_dir / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"학습 완료. 최고 검증 정확도: {best_valid_accuracy:.4f}")
    print(f"device: {device}")
    print(f"train_samples: {len(train_records)}, valid_samples: {len(valid_records)}")

# 저장된 모델로 여러 문장의 감정과 confidence를 추론한다.
def predict_texts(model_dir: str, texts: List[str]) -> List[Dict[str, float | str]]:
    device = get_device()
    model, tokenizer, metadata = load_model_and_tokenizer(model_dir, device)
    max_length = int(metadata.get("max_length", 128))

    encoded = tokenizer(
        texts,
        padding=True,
        truncation=True,
        max_length=max_length,
        return_tensors="pt",
    )
    encoded = {key: value.to(device) for key, value in encoded.items()}

    with torch.no_grad():
        logits = model(input_ids=encoded["input_ids"], attention_mask=encoded["attention_mask"])
        probabilities = torch.softmax(logits, dim=-1)
        predicted_ids = probabilities.argmax(dim=-1).tolist()
        confidence_scores = probabilities.max(dim=-1).values.tolist()

    results = []
    for text, predicted_id, confidence in zip(texts, predicted_ids, confidence_scores):
        results.append(
            {
                "text": text,
                "emotion": ID_TO_LABEL[predicted_id],
                "confidence": round(float(confidence), 4),
            }
        )
    return results

# CLI 인자를 읽어 TrainConfig 객체로 변환한다.
def parse_args() -> TrainConfig:
    parser = argparse.ArgumentParser(description="단일 감정 분류 태스크 파인튜닝 스크립트")
    parser.add_argument("--dataset-path", required=True, help="전체 데이터 파일 경로 (.json 또는 .jsonl)")
    parser.add_argument("--valid-path", default=None, help="별도 검증 데이터 파일 경로")
    parser.add_argument(
        "--output-dir",
        default="emotion_anal/classifier_pipeline/model/checkpoints/emotion",
        help="모델 저장 경로",
    )
    parser.add_argument("--model-name", default=MODEL_NAME, help="backbone 모델 이름")
    parser.add_argument("--max-length", type=int, default=128, help="최대 토큰 길이")
    parser.add_argument("--batch-size", type=int, default=8, help="배치 크기")
    parser.add_argument("--learning-rate", type=float, default=2e-5, help="학습률")
    parser.add_argument("--epochs", type=int, default=3, help="학습 epoch 수")
    parser.add_argument("--dropout-prob", type=float, default=0.1, help="dropout 비율")
    parser.add_argument("--seed", type=int, default=42, help="랜덤 시드")
    parser.add_argument("--valid-ratio", type=float, default=0.2, help="자동 분할 시 검증 데이터 비율")
    parser.add_argument("--early-stopping-patience", type=int, default=2, help="개선이 없을 때 허용할 epoch 수")
    parser.add_argument(
        "--early-stopping-min-delta",
        type=float,
        default=0.0,
        help="개선으로 인정할 최소 valid accuracy 증가폭",
    )
    args = parser.parse_args()

    return TrainConfig(
        dataset_path=args.dataset_path,
        valid_path=args.valid_path,
        output_dir=args.output_dir,
        model_name=args.model_name,
        max_length=args.max_length,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        epochs=args.epochs,
        dropout_prob=args.dropout_prob,
        seed=args.seed,
        valid_ratio=args.valid_ratio,
        early_stopping_patience=args.early_stopping_patience,
        early_stopping_min_delta=args.early_stopping_min_delta,
    )


if __name__ == "__main__":
    train(parse_args())
