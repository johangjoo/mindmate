from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Dict, List

import torch
from transformers import AutoTokenizer

try:
    from emotion_anal.classifier_pipeline.model.architectures.emotion_labels import EMOTION_LABELS
    from emotion_anal.classifier_pipeline.model.architectures.emotion_classifier import (
        EmotionClassifier,
        load_model_and_tokenizer,
    )
    from emotion_anal.classifier_pipeline.model.data.emotion_dataset import build_dataloader, load_records
    from emotion_anal.classifier_pipeline.model.train.emotion_finetune import evaluate, get_device
except ModuleNotFoundError:
    import sys

    sys.path.append(str(Path(__file__).resolve().parents[4]))
    from emotion_anal.classifier_pipeline.model.architectures.emotion_labels import EMOTION_LABELS
    from emotion_anal.classifier_pipeline.model.architectures.emotion_classifier import (
        EmotionClassifier,
        load_model_and_tokenizer,
    )
    from emotion_anal.classifier_pipeline.model.data.emotion_dataset import build_dataloader, load_records
    from emotion_anal.classifier_pipeline.model.train.emotion_finetune import evaluate, get_device

# 테스트 레코드별 예측 감정과 confidence를 계산한다.
def predict_batch(model: EmotionClassifier, tokenizer: AutoTokenizer, records: List[Dict[str, str]], max_length: int, device: torch.device) -> List[Dict[str, object]]:
    predictions: List[Dict[str, object]] = []
    model.eval()

    for record in records:
        encoded = tokenizer(
            record["text"],
            padding="max_length",
            truncation=True,
            max_length=max_length,
            return_tensors="pt",
        )
        encoded = {key: value.to(device) for key, value in encoded.items()}

        with torch.no_grad():
            logits = model(input_ids=encoded["input_ids"], attention_mask=encoded["attention_mask"])
            probabilities = torch.softmax(logits, dim=-1).squeeze(0)
            predicted_id = int(probabilities.argmax().item())
            confidence = float(probabilities.max().item())

        predictions.append(
            {
                "text": record["text"],
                "gold_emotion": record["emotion"],
                "predicted_emotion": EMOTION_LABELS[predicted_id],
                "confidence": round(confidence, 4),
                "correct": record["emotion"] == EMOTION_LABELS[predicted_id],
            }
        )

    return predictions

# 저장된 모델을 불러와 테스트셋 전체 지표와 샘플별 예측 결과를 만든다.
def run_test(model_dir: str, test_path: str, batch_size: int = 8, max_length: int = 128) -> Dict[str, object]:
    device = get_device()
    model_path = Path(model_dir) / "best_model.pt"
    if not model_path.exists():
        raise FileNotFoundError(f"학습된 모델 파일을 찾을 수 없음: {model_path}")

    model, tokenizer, metadata = load_model_and_tokenizer(model_dir, device)
    max_length = int(metadata.get("max_length", max_length))

    test_records = load_records(test_path)
    test_loader = build_dataloader(test_records, tokenizer=tokenizer, max_length=max_length, batch_size=batch_size, shuffle=False)
    metrics = evaluate(model, test_loader, device)
    predictions = predict_batch(model, tokenizer, test_records, max_length=max_length, device=device)

    return {
        "device": str(device),
        "test_size": len(test_records),
        "metrics": metrics,
        "predictions": predictions,
    }

# 테스트 실행 결과를 JSON 파일로 저장한다.
def save_results(results: Dict[str, object], output_path: str) -> None:
    Path(output_path).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

# 테스트 스크립트 실행에 필요한 CLI 인자를 파싱한다.
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="단일 감정 분류 모델 테스트 스크립트")
    parser.add_argument("--model-dir", required=True, help="학습된 모델이 저장된 디렉터리")
    parser.add_argument("--test-path", required=True, help="테스트 데이터 파일 경로 (.json 또는 .jsonl)")
    parser.add_argument(
        "--output-path",
        default="emotion_anal/classifier_pipeline/model/checkpoints/emotion/test_results.json",
        help="테스트 결과 저장 경로",
    )
    parser.add_argument("--batch-size", type=int, default=8, help="테스트 배치 크기")
    parser.add_argument("--max-length", type=int, default=128, help="최대 토큰 길이")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    results = run_test(
        model_dir=args.model_dir,
        test_path=args.test_path,
        batch_size=args.batch_size,
        max_length=args.max_length,
    )
    save_results(results, args.output_path)
    print(json.dumps({"device": results["device"], "test_size": results["test_size"], "metrics": results["metrics"]}, ensure_ascii=False, indent=2))
