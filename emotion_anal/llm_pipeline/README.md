# LLM Pipeline

`llm_pipeline/` 폴더는 LLM API 기반 감정 분석 및 주간 리포트 파이프라인을 개발하기 위한 공간이다.

현재는 아래 2단계 흐름을 포함한다.

1. `daily`
   - 전사문 1건을 읽고 하루 감정 상태를 분석
   - 저장용 `summary`, `emotion_overview`, `actions` 필드 생성
2. `weekly`
   - 여러 `daily` 결과를 합쳐 주간 행동 추천 리포트 생성

CLI 모드는 `daily`, `weekly`를 사용하고, 실제 저장 payload의 `period_type`은 각각 `day`, `week`로 저장한다.

## 목표

- 대화 전체 맥락을 함께 해석
- 저장 필드를 `daily`와 `weekly`에서 최대한 비슷하게 유지
- 주간 행동 추천을 메인 결과물로 유지
- 일일 결과를 모아 주간 리포트를 만드는 구조 유지

## 운영 흐름

`llm_pipeline`은 일일 감정 분석 결과를 누적해 주간 리포트로 확장하는 구조를 따른다.

1. 하루가 끝날 때 그날의 전사문 1건을 입력으로 받아 `daily` 감정 분석을 수행한다.
2. 일일 분석 결과는 `period_type`, `period_key`, `summary`, `emotion_overview`, `actions` 형태로 누적한다.
3. `daily` 결과가 7일치 모이면, 해당 7일의 요약 데이터를 기반으로 `weekly` 리포트를 생성한다.
4. `weekly` 리포트는 `period_type`, `period_key`, `summary`, `emotion_overview`, `actions` 형태로 저장한다.
5. `daily`의 `actions`는 `null`로 유지하고, `weekly`의 `actions`에는 행동 추천 목록 문자열을 넣는다.
6. `weekly`는 연속된 정확한 7일치 `daily` 결과가 있을 때만 생성한다.

## 현재 구성

```text
emotion_anal/llm_pipeline/
├── __init__.py
├── aggregation.py
├── client.py
├── memory_client.py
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

### `memory_client.py`

- 메모리 서버의 `GET /users/{user_id}/interactions` 호출
- 특정 날짜의 `conversation_text` 조회

### `aggregation.py`

- `daily -> weekly` 입력용 요약 데이터 생성

### `preprocess.py`

- `[timestamp] USER:` 형식 접두 제거
- 서버 저장 문자열과 `raw_text` 둘 다 받을 수 있게 전처리

### `prompts.py`

- `daily`, `weekly` 모드별 시스템 프롬프트 관리

### `schemas.py`

- 모드별 LLM 응답 검증용 출력 스키마
- `daily`, `weekly` 공통 저장 필드 구조 관리

### `service.py`

- daily 분석
- 서버 전사문 조회 후 daily 분석
- weekly 행동 추천 생성
- weekly의 `period_key`를 `YYYY-Www` 형식으로 생성
- 생성된 day/week 결과를 서버 저장 API로 전송

### `run_analysis.py`

- CLI 진입점
- `--mode daily|weekly` 지원
- `--from-server`로 서버 저장 전사문을 직접 읽어 daily 분석 가능
- `--post-to-server`로 생성 결과를 바로 서버에 저장 가능

### `run_sample_flow.py`

- 샘플 daily 입력 파일을 순서대로 읽어 전체 테스트 흐름 실행
- `daily -> weekly` 결과 JSON 일괄 생성

## 출력 형식 예시

### daily

```json
{
  "period_type": "day",
  "period_key": "2026-04-12",
  "summary": "하루 전반에 긴장과 걱정이 이어졌지만 후반에는 조금 가라앉았다.",
  "emotion_overview": "내일 일정에 대한 걱정이 반복되며 긴장이 유지됐고, 저녁에는 스스로 진정해보려는 흐름이 나타났다.",
  "actions": null
}
```

### weekly

```json
{
  "period_type": "week",
  "period_key": "2026-W15",
  "summary": "이번 주는 불안과 마음의 무거움이 반복되며 회복이 필요한 흐름으로 보인다.",
  "emotion_overview": "긴장과 걱정이 주간 전반에 이어졌고, 중간중간 감정 에너지가 내려가는 날도 함께 나타났다.",
  "actions": "잠들기 전에 다음 날 해야 할 일 3가지만 짧게 적어보기, 주말 오전에 10분 정도 가볍게 바깥을 걸어보기"
}
```

## 한 줄 정리

`llm_pipeline/`은 전사문에서 daily 감정 분석을 만들고, 그 결과를 서버 저장 구조에 맞는 weekly 행동 추천으로 올리는 LLM API 파이프라인이다.
