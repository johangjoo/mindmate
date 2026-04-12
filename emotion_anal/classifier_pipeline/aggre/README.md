# 감정 집계 로직 안내

## 📌 목적

`emotion_anal/classifier_pipeline/aggre/` 폴더는 감정 분류 모델이 추출한 결과를 일간·주간·월간 단위로 집계하는 로직을 관리하는 공간이다.

이 폴더는 **감정 추출 이후의 누계 처리**만 담당한다.

## 🗂 현재 구조

```text
emotion_anal/classifier_pipeline/aggre/
├── README.md
├── __init__.py
├── emotion_aggregation.py
└── test/
    ├── test_cases.json
    └── test_emotion_aggregation.py
```

## 🧩 파일 역할

### `emotion_aggregation.py`

- 문장별 감정 결과 생성
- 일간 감정 집계
- 주간 감정 집계
- 월간 감정 집계
- 상위 감정 2개 추출
- 감정 count 병합

### `test/`

- 집계 로직 검증용 테스트 데이터
- `unittest` 기반 테스트 스크립트
- 일간/주간/월간 집계와 동률 정렬, 예외 케이스 검증

## 🔄 집계 흐름

현재 집계 구조는 아래 순서를 따른다.

1. 문장별 감정 결과 생성
2. 문장별 결과를 합쳐 일간 집계 생성
3. 일간 집계 7개를 합쳐 주간 집계 생성
4. 주간 집계 4개를 합쳐 월간 집계 생성

즉 주간과 월간은 원문 전사문을 다시 읽지 않고, 하위 기간 집계 결과를 다시 합산하는 **재귀적 누계 방식**을 사용한다.

## ✅ 현재 규칙

- 문장별 감정 결과에는 `date`, `text`, `emotion`을 포함한다.
- 일간/주간/월간 집계 결과에는 `text`를 넣지 않는다.
- 리포트 입력에 사용하는 상위 감정은 항상 `2개`다.
- 일간은 집계 데이터 생성용이다.
- 주간은 메인 행동 추천 리포트 입력이다.
- 월간은 최근 4주 요약/회고 리포트 입력이다.

## 📦 주요 함수

- `build_sentence_emotion_records`
- `aggregate_daily_emotions`
- `aggregate_weekly_emotions`
- `aggregate_monthly_emotions`
- `extract_top_emotions`
- `merge_emotion_counts`

## 한 줄 정리

`emotion_anal/classifier_pipeline/aggre/`는 문장별 감정 결과를 일간→주간→월간으로 누계하고, 리포트 생성에 필요한 상위 감정 2개를 계산하는 집계 전용 폴더다.
