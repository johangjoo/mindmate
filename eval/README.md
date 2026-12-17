# Eval — T1/T2/T3 검증 하네스

장기기억 ON/OFF 격차를 LongMemEval로 비교 측정.

- **T1**: 기억 OFF (system + 질문만)
- **T2**: full-context (세션 turn 전부 펼침)
- **T3**: 우리 시스템 — 가중 검색(`retrieve_ranked`)된 fact 블록 주입
- **T4**: Realtime — `gpt-realtime-*` 모델에 T3의 fact 블록을 `instructions`로 주입.
  1차 구현은 text-in/text-out(`eval/realtime_ask.py`). 음성 입출력 전체 루프와
  전사 손실(3 vs 4 격차)을 측정하려면 후속 단계에서 audio 모달리티 추가.

결과는 Postgres `eval_results` 테이블에 적립.

## 빠른 실행

```bash
# 1) 사전: Postgres 컨테이너 + OPENAI_API_KEY가 .env에 있어야 함
docker compose -f docker-compose.postgres.yml up -d

# 2) 스모크 (2문항, T1/T2/T3 모두) — 비용 적음
python -m eval.runner --limit 2

# 3) 본격 (50문항부터 권장 — 시간/비용 주의)
python -m eval.runner --limit 50 --variant s

# 4) T3만 따로 (검색 품질 평가용)
python -m eval.runner --limit 50 --tests T3

# 5) T4(Realtime)까지 포함 — gpt-realtime-* 모델 필요(.env의 OPENAI_REALTIME_MODEL)
python -m eval.runner --limit 10 --tests T1,T2,T3,T4 --variant oracle

# 5) 집계
python -m eval.report --dataset longmemeval_s
```

## 환경변수

| 변수 | 기본 | 용도 |
|---|---|---|
| `OPENAI_API_KEY` | 필수 | 호출 |
| `MINDMATE_EXTRACTION_MODEL` | `gpt-5.5` | fact 추출 |
| `MINDMATE_EMBEDDING_MODEL` | `text-embedding-3-small` | 임베딩(1536) |
| `MINDMATE_GENERATION_MODEL` | `gpt-5.5` | T1/T2/T3 응답 생성 |
| `MINDMATE_JUDGE_MODEL` | `gpt-5.5` | LLM-as-judge 채점 |
| `MINDMATE_W_RELEVANCE/W_RECENCY/W_IMPORTANCE` | 1.0 | T3 가중치 |
| `MINDMATE_RECENCY_DECAY` | 0.99 | T3 recency 일별 감쇠 |

## 데이터셋 (`data/` 는 gitignored)

- `data/longmemeval/longmemeval_s_cleaned.json` (500문항, 짧은 haystack)
- `data/longmemeval/longmemeval_m_cleaned.json` (500문항, 긴 haystack)
- `data/longmemeval/longmemeval_oracle.json` (정답 기여 세션만)
- `data/locomo10.json` (2차에서 다룸)

## 주의

- LongMemEval은 `user_id = question_id`로 격리해서 적재한다(매 항목마다 `reset_user`로 정리). `users` 테이블에는 별도로 만들지 않으며, `memory_facts/raw_sessions`는 `users` FK가 없어 가능.
- T3 적재 시 매 세션에 대해 `extract_facts`+`store_facts`를 호출한다. 비용·시간이 크면 `--no-extract`로 끌 수 있다(이 경우 T3는 빈 컨텍스트).
- 같은 (variant, question_id, test_name) 조합으로 여러 번 돌리면 `eval_results`에 중복 행이 쌓인다. 집계 시 평균이 희석될 수 있으니, 비교를 깔끔히 하려면 SQL로 최신만 골라 보거나 테이블을 비우고 다시 돌리세요:
  `TRUNCATE eval_results;`

## LongMind 평가

`longmind_runner.py`는 평가 조건과 실행을 관리한다. `longmind_context.py`와 `longmind_schedule.py`는 입력과 일정 조건을 만들며, `longmind_clock.py`와 `longmind_storage.py`는 가상 시각과 평가 스키마를 처리한다. `longmind_models.py`에는 모델 호출과 사용량 기록이 있다.

1. 루트 의존성에 더해 `python -m pip install -r eval/requirements-longmind.txt`를 실행한다. 별도 평가 데이터와 프로토콜, 매니페스트를 `data/longmindmemeval/v3/`에 준비한다. 로컬 평가에 필요한 토크나이저 경로는 `data/longmindmemeval/runtime/qwen3-8b-tokenizer/`다. 데이터와 모델은 배포본에서 제외했다.
2. 운영 데이터와 분리된 PostgreSQL 인스턴스를 사용하고 `LONGMIND_DATABASE_URL`을 지정한다. 기준 데이터 변동 검사 대상은 `LONGMIND_REFERENCE_USER`로 지정한다. 기본값은 `reference_fixture`다.
3. 루트에서 `python -m eval.longmind_runner --help`로 실행 인수를 확인한다. 실행 방식에 따라 데이터베이스 쓰기, 모델 다운로드, 유료 API 호출이 발생할 수 있다. 결과나 원문은 저장소에 추가하지 않는다.
