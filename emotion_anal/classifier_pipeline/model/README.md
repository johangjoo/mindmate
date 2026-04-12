# 감정 분석 모델 구조 안내

## 📌 목적

`emotion_anal/classifier_pipeline/model/` 폴더는 텍스트 기반 감정 분석 모델의 정의, 데이터 로딩, 학습, 테스트 코드를 역할별로 분리해 관리하기 위한 공간임.

현재 범위는 Paul Ekman의 기본 감정 6가지를 분류하는 단일 감정 분류 태스크임.

### 현재 감정 라벨

- `기쁨`
- `슬픔`
- `분노`
- `공포`
- `혐오`
- `놀람`

## 🗂 폴더 구조

```text
emotion_anal/
├── __init__.py
└── classifier_pipeline/
    ├── aggre/
    │   ├── __init__.py
    │   └── emotion_aggregation.py
    └── model/
        ├── README.md
        ├── __init__.py
        ├── architectures/
        │   ├── __init__.py
        │   ├── emotion_classifier.py
        │   ├── emotion_labels.py
        │   └── test.ipynb
        ├── data/
        │   ├── __init__.py
        │   ├── emotion_dataset.py
        │   ├── emotion_dataset_500.json
        │   └── emotion_test_dataset_100.json
        ├── train/
        │   ├── __init__.py
        │   ├── emotion_finetune.py
        │   └── emotion_finetune_colab.ipynb
        └── test/
            ├── __init__.py
            ├── emotion_test.py
            └── emotion_test_colab.ipynb
```

## 🧩 폴더별 역할

| 폴더 | 역할 | 주요 파일 |
|---|---|---|
| `../aggre/` | 일간/주간/월간 감정 집계 로직 | `emotion_aggregation.py` |
| `architectures/` | 모델 구조 정의 | `emotion_classifier.py`, `emotion_labels.py`, `test.ipynb` |
| `data/` | 데이터 로딩 및 데이터 파일 보관 | `emotion_dataset.py`, `emotion_dataset_500.json`, `emotion_test_dataset_100.json` |
| `train/` | 학습 엔트리포인트 | `emotion_finetune.py`, `emotion_finetune_colab.ipynb` |
| `test/` | 테스트 및 평가 엔트리포인트 | `emotion_test.py`, `emotion_test_colab.ipynb` |

### `../aggre/`

- `aggre/emotion_aggregation.py`
  - 문장별 감정 결과 생성
  - 일간 감정 집계
  - 주간 감정 집계
  - 월간 감정 집계
  - 상위 감정 2개 추출

### `architectures/`

- `architectures/emotion_classifier.py`
  - backbone 설정
  - 감정 라벨 목록
  - `EmotionClassifier` 모델 클래스
  - 저장된 모델과 tokenizer 복원 함수

- `architectures/emotion_labels.py`
  - 감정 라벨 상수
  - 라벨-인덱스 매핑

- `architectures/test.ipynb`
  - 모델 구조 실험 및 학습 전 확인용 노트북

### `data/`

- `data/emotion_dataset.py`
  - JSON / JSONL 로딩
  - stratified split
  - 라벨 검증
  - `EmotionDataset`
  - `DataLoader` 생성

- `data/emotion_dataset_500.json`
  - 학습용 원본 데이터
  - 감정 6개 × 각 50개, 총 300개 샘플

- `data/emotion_test_dataset_100.json`
  - 테스트용 데이터
  - 감정 6개 × 각 10개, 총 60개 샘플

### `train/`

- `train/emotion_finetune.py`
  - 학습 설정
  - 학습 루프
  - 검증 루프
  - 체크포인트 저장
  - 추론용 `predict_texts` 함수

- `train/emotion_finetune_colab.ipynb`
  - Colab / VS Code Colab 환경에서 학습 실험용 노트북

### `test/`

- `test/emotion_test.py`
  - 저장된 모델 로드
  - 테스트 데이터 평가
  - 샘플별 예측 결과 저장

- `test/emotion_test_colab.ipynb`
  - Colab / VS Code Colab 환경에서 테스트 실행용 노트북

## 🔄 실행 흐름

전체 흐름은 아래 순서로 진행함.

1. `emotion_anal/classifier_pipeline/model/architectures/`에서 모델 구조를 정의함.
2. `emotion_anal/classifier_pipeline/model/data/`에서 학습 데이터를 로딩하고 train/valid를 분할함.
3. `emotion_anal/classifier_pipeline/model/train/`에서 모델을 학습하고 checkpoint를 저장함.
4. `emotion_anal/classifier_pipeline/model/test/`에서 저장된 모델을 다시 불러와 테스트 데이터를 평가함.
5. `emotion_anal/classifier_pipeline/aggre/`에서 문장별 감정 결과를 일간/주간/월간 리포트 입력으로 집계함.

## 🚀 학습 실행 방법

### 기본 실행

```bash
python3 emotion_anal/classifier_pipeline/model/train/emotion_finetune.py \
  --dataset-path emotion_anal/classifier_pipeline/model/data/emotion_dataset_500.json \
  --output-dir emotion_anal/classifier_pipeline/model/checkpoints/emotion
```

### 별도 검증 데이터 지정

```bash
python3 emotion_anal/classifier_pipeline/model/train/emotion_finetune.py \
  --dataset-path emotion_anal/classifier_pipeline/model/data/emotion_dataset_500.json \
  --valid-path emotion_anal/classifier_pipeline/model/data/emotion_test_dataset_100.json \
  --output-dir emotion_anal/classifier_pipeline/model/checkpoints/emotion
```

### 기본 동작

- `dataset_path`에서 데이터 로드
- `valid_path`가 없으면 내부에서 stratified split 수행
- 가장 높은 검증 정확도를 기록한 모델을 `best_model.pt`로 저장
- `metadata.json`과 tokenizer도 함께 저장

## 🧪 테스트 실행 방법

```bash
python3 emotion_anal/classifier_pipeline/model/test/emotion_test.py \
  --model-dir emotion_anal/classifier_pipeline/model/checkpoints/emotion \
  --test-path emotion_anal/classifier_pipeline/model/data/emotion_test_dataset_100.json \
  --output-path emotion_anal/classifier_pipeline/model/checkpoints/emotion/test_results.json
```

### 테스트 결과 항목

- `device`
- `test_size`
- `metrics`
  - `loss`
  - `accuracy`
- `predictions`
  - `text`
  - `gold_emotion`
  - `predicted_emotion`
  - `confidence`
  - `correct`

## 📦 저장 산출물

### 학습 완료 후

- `emotion_anal/classifier_pipeline/model/checkpoints/emotion/best_model.pt`
- `emotion_anal/classifier_pipeline/model/checkpoints/emotion/metadata.json`
- tokenizer 관련 파일들

### 테스트 완료 후

- `emotion_anal/classifier_pipeline/model/checkpoints/emotion/test_results.json`

## 📓 노트북 사용 기준

노트북은 실험과 확인 용도로 사용함.

- 구조 실험
- 경로 확인
- 샘플 예측
- Colab 환경 실행

본학습과 재현 가능한 실행은 가능하면 `.py` 스크립트를 기준으로 사용함.

## ✅ 현재 기준 요약

| 항목 | 내용 |
|---|---|
| 감정 분류 기준 | Ekman 기본 감정 6가지 |
| backbone 기본값 | `klue/roberta-base` |
| 데이터 위치 | `emotion_anal/classifier_pipeline/model/data/` |
| 학습 엔트리포인트 | `emotion_anal/classifier_pipeline/model/train/` |
| 테스트 엔트리포인트 | `emotion_anal/classifier_pipeline/model/test/` |
| 모델 정의 위치 | `emotion_anal/classifier_pipeline/model/architectures/` |
