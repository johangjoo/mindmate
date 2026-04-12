# LLM Pipeline

`llm_pipeline/` 폴더는 LLM API 기반 감정 분석 및 리포트 파이프라인을 개발하기 위한 공간이다.

현재는 아래 3단계 흐름을 포함한다.

1. `daily`
   - 전사문 1건을 읽고 하루 감정 상태를 분석
   - 문장형 감정 설명과 내부 집계용 감정 점수 분포 생성
2. `weekly`
   - 여러 `daily` 결과를 합쳐 주간 행동 추천 리포트 생성
3. `monthly`
   - 여러 `weekly` 결과를 합쳐 월간 감정 보고 및 회고 리포트 생성

## 목표

- 대화 전체 맥락을 함께 해석
- 감정만 분류하지 않고 감정 흐름과 상태를 함께 요약
- 주간은 행동 추천, 월간은 보고/회고를 유지
- 하위 기간 결과를 모아 상위 기간 리포트를 만드는 재귀적 구조 유지

## 운영 흐름

`llm_pipeline`은 일일 감정 분석 결과를 누적해 주간 리포트와 월간 리포트로 확장하는 구조를 따른다.

1. 하루가 끝날 때 그날의 전사문 1건을 입력으로 받아 `daily` 감정 분석을 수행한다.
2. 일일 분석 결과는 날짜별 감정 해석과 감정 점수 분포를 포함한 `daily_results` 형태로 누적한다.
3. `daily` 결과가 7일치 모이면, 해당 7일의 감정 데이터를 합산해 `weekly` 리포트를 생성한다.
4. `weekly` 리포트는 집계된 감정 흐름을 바탕으로 사용자에게 행동 추천 2개를 제공한다.
5. `weekly` 결과가 4개 모이면, 최근 4주의 주간 결과를 합산해 `monthly` 리포트를 생성한다.
6. `monthly` 리포트는 한 달 동안의 감정 흐름을 보고 형식으로 정리하고, 회고용 인사이트를 함께 제공한다.

## 현재 구성

```text
emotion_anal/llm_pipeline/
├── __init__.py
├── aggregation.py
├── client.py
├── preprocess.py
├── prompts.py
├── run_analysis.py
├── run_sample_flow.py
├── schemas.py
├── samples/
│   ├── week1_daily_inputs.json
│   ├── week2_daily_inputs.json
│   ├── week3_daily_inputs.json
│   ├── week4_daily_inputs.json
│   └── generated/
└── service.py
```

### `client.py`

- OpenAI 호환 Chat Completions API 호출
- `.env` 또는 환경 변수에서 API 설정 로드

### `aggregation.py`

- `daily -> weekly`, `weekly -> monthly` 집계 입력 생성
- 감정 점수 합산
- 상위 감정 2개 추출
- 혼합 상태 여부 계산

### `preprocess.py`

- `[timestamp] USER:` 형식 접두 제거
- 서버 저장 문자열과 `raw_text` 둘 다 받을 수 있게 전처리

### `prompts.py`

- `daily`, `weekly`, `monthly` 모드별 시스템 프롬프트 관리

### `schemas.py`

- 모드별 LLM 응답 검증용 출력 스키마
- daily 감정 점수 분포와 weekly/monthly 결과 구조 관리

### `service.py`

- daily 분석
- weekly 행동 추천 생성
- monthly 보고/회고 생성

### `run_analysis.py`

- CLI 진입점
- `--mode daily|weekly|monthly` 지원

### `run_sample_flow.py`

- 샘플 daily 입력 파일을 순서대로 읽어 전체 테스트 흐름 실행
- `daily -> weekly -> monthly` 결과 JSON 일괄 생성

### `samples/`

- 주차별 daily 전사문 샘플 입력 보관
- `generated/` 아래에 테스트 실행 결과 저장

## 환경 변수

아래 이름 중 하나를 사용하면 된다.

- `LLM_API_KEY` 또는 `OPENAI_API_KEY`
- `LLM_MODEL` 또는 `OPENAI_MODEL`
- `LLM_API_BASE_URL` 또는 `OPENAI_BASE_URL`
- `LLM_API_TIMEOUT`

기본값:

- 모델: `gpt-4.1-mini`
- base URL: `https://api.openai.com/v1`
- timeout: `60`

## 실행 예시

### daily 모드

직접 전사문 입력:

```bash
python3 -m emotion_anal.llm_pipeline.run_analysis \
  --mode daily \
  --text "오늘 하루는 계속 불안했는데, 저녁쯤엔 조금 진정된 것 같아. 그래도 내일이 걱정돼."
```

파일 입력:

```bash
python3 -m emotion_anal.llm_pipeline.run_analysis \
  --mode daily \
  --input-path sample_transcript.txt \
  --output-path emotion_anal/llm_pipeline/sample_result.json
```

### weekly 모드

입력 파일은 daily 결과 JSON 배열이어야 한다.

```bash
python3 -m emotion_anal.llm_pipeline.run_analysis \
  --mode weekly \
  --input-path daily_results.json \
  --week-start 2026-04-06 \
  --week-end 2026-04-12 \
  --output-path weekly_result.json
```

### monthly 모드

입력 파일은 weekly 결과 JSON 배열이어야 한다.

```bash
python3 -m emotion_anal.llm_pipeline.run_analysis \
  --mode monthly \
  --input-path weekly_results.json \
  --month 2026-04 \
  --output-path monthly_result.json
```

### 샘플 전체 흐름 실행

`samples/` 아래의 4주치 daily 입력을 사용해 `daily -> weekly -> monthly` 결과를 한 번에 생성한다.

```bash
python3 -m emotion_anal.llm_pipeline.run_sample_flow
```

기본 생성 위치:

- `emotion_anal/llm_pipeline/samples/generated/week1/daily_results.json`
- `emotion_anal/llm_pipeline/samples/generated/week1/weekly_result.json`
- `emotion_anal/llm_pipeline/samples/generated/weekly_results.json`
- `emotion_anal/llm_pipeline/samples/generated/monthly_result.json`

## 출력 형식 예시

### daily

```json
{
  "period": "daily",
  "date": "2026-04-12",
  "summary": "전반 상태 요약",
  "emotion_description": "앞으로 닥칠 일에 대한 걱정이 남아 있어 불안이 이어지지만, 한편으로는 스스로 진정해보려는 흐름도 보인다.",
  "emotional_flow": "초반 긴장이 크고 후반에 일부 완화되는 흐름",
  "confidence": 0.78,
  "evidence": [
    "내일을 걱정하는 표현이 반복됨",
    "저녁쯤 조금 진정됐다는 완화 표현이 있음"
  ],
  "emotion_scores": {
    "기쁨": 0.05,
    "슬픔": 0.22,
    "분노": 0.08,
    "공포": 0.48,
    "혐오": 0.04,
    "놀람": 0.13
  },
  "top_emotions": [
    {"label": "공포", "score": 0.48},
    {"label": "슬픔", "score": 0.22}
  ],
  "is_mixed": false
}
```

### weekly

```json
{
  "period": "weekly",
  "week_start": "2026-04-06",
  "week_end": "2026-04-12",
  "emotion_totals": {
    "기쁨": 0.91,
    "슬픔": 1.84,
    "분노": 0.72,
    "공포": 2.11,
    "혐오": 0.33,
    "놀람": 1.09
  },
  "top_emotions": [
    {"label": "공포", "score": 2.11},
    {"label": "슬픔", "score": 1.84}
  ],
  "is_mixed": false,
  "total_days": 7,
  "daily_summaries": [],
  "summary": "이번 주는 불안과 마음의 무거움이 반복되며 회복이 필요한 흐름으로 보인다.",
  "weekly_emotion_overview": "긴장과 걱정이 주간 전반에 이어졌고, 중간중간 감정 에너지가 내려가는 날도 함께 나타났다.",
  "confidence": 0.81,
  "actions": [
    {
      "action": "잠들기 전에 다음 날 해야 할 일 3가지만 짧게 적어보기",
      "tone": "실용적인 부담 완화형",
      "reason": "막연한 걱정을 구조화하면 긴장을 조금 줄이는 데 도움이 된다."
    },
    {
      "action": "주말 오전에 10분 정도 가볍게 바깥을 걸어보기",
      "tone": "부담이 적은 회복형",
      "reason": "감정 에너지가 눌린 주에는 무리 없는 움직임이 회복에 잘 맞는다."
    }
  ]
}
```

### monthly

```json
{
  "period": "monthly",
  "month": "2026-04",
  "emotion_totals": {
    "기쁨": 3.54,
    "슬픔": 6.22,
    "분노": 2.34,
    "공포": 7.11,
    "혐오": 1.25,
    "놀람": 3.54
  },
  "top_emotions": [
    {"label": "공포", "score": 7.11},
    {"label": "슬픔", "score": 6.22}
  ],
  "is_mixed": false,
  "total_weeks": 4,
  "weekly_summaries": [],
  "summary": "이번 달은 공포와 슬픔 계열 감정이 반복적으로 누적된 흐름이었다.",
  "emotion_overview": "앞으로의 일에 대한 걱정과 감정 에너지 저하가 함께 이어지며 전반적으로 회복이 필요한 한 달로 정리된다.",
  "retrospective": "불안이 높아지는 주와 감정이 가라앉는 주가 엇갈렸지만, 전체적으로는 긴장을 낮추는 생활 리듬을 만드는 것이 중요한 달이었다.",
  "confidence": 0.79
}
```

## 집계 입력 형식

### weekly 입력

```json
[
  {
    "period": "daily",
    "date": "2026-04-06",
    "summary": "...",
    "emotion_description": "...",
    "emotional_flow": "...",
    "confidence": 0.73,
    "evidence": ["...", "..."],
    "emotion_scores": {
      "기쁨": 0.1,
      "슬픔": 0.2,
      "분노": 0.1,
      "공포": 0.4,
      "혐오": 0.05,
      "놀람": 0.15
    }
  }
]
```

### monthly 입력

```json
[
  {
    "period": "weekly",
    "week_start": "2026-04-06",
    "week_end": "2026-04-12",
    "emotion_totals": {
      "기쁨": 0.91,
      "슬픔": 1.84,
      "분노": 0.72,
      "공포": 2.11,
      "혐오": 0.33,
      "놀람": 1.09
    },
    "top_emotions": [
      {"label": "공포", "score": 2.11},
      {"label": "슬픔", "score": 1.84}
    ],
    "summary": "...",
    "weekly_emotion_overview": "...",
    "confidence": 0.81,
    "actions": [
      {"action": "...", "tone": "...", "reason": "..."},
      {"action": "...", "tone": "...", "reason": "..."}
    ]
  }
]
```

## 연동 기준

- 실서비스 연동 시 1차 입력 후보는 `raw_text`다.
- 서버 저장 문자열을 사용할 경우 `[timestamp] USER:` 접두를 제거한 뒤 분석한다.
- daily는 사용자에게 보이는 문장형 감정 설명과 내부 집계용 `emotion_scores`를 함께 만든다.
- weekly는 daily 결과를 합산해 행동 추천 리포트를 만든다.
- monthly는 weekly 결과를 합산해 월간 보고와 회고 리포트를 만든다.

## 한 줄 정리

`llm_pipeline/`은 전사문에서 daily 감정 분석을 만들고, 그 결과를 weekly 행동 추천과 monthly 감정 보고/회고로 재귀적으로 올리는 LLM API 파이프라인이다.
