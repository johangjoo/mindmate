# 퀴즈 채점 결과 — 852ce960 (user=test2)

- LongMemEval-S 항목 852ce960 (knowledge-update)을 test2에 적재 후 자체 퀴즈 10문항으로 채점.
- T2 = raw_sessions 원문 전부 주입 / T3 = consolidate된 memory_prompt(3,300자) 주입.
- 채점: judge LLM 부분점수(0.0~1.0). 모델·judge = gpt-5.5.
- 컨텍스트 크기: T2 원문 497,098자 / T3 프롬프트 3,300자.

## 점수 요약

| 조건 | 총점 | 정답수(≥0.5) | 총 토큰 | 평균 토큰/문항 |
|---|---|---|---|---|
| **T2** (원문 전부) | 10.00/10 (100%) | 10/10 | 1,028,956 | 102,896 |
| **T3** (우리 압축) | **8.10/10 (81%)** | 8/10 | **18,746** | 1,875 |

**토큰 효율: T3는 T2의 1/54.9** (T2 1,028,956 → T3 18,746)

## 문항별 점수

| qid | 유형 | 정답 | T2 | T3 | 비고 |
|---|---|---|---|---|---|
| q01 | knowledge-update | $400,000 | 1.00 | 1.00 | ★ 8월 $350k 버리고 최신 $400k 정확 |
| q02 | single-session | Wells Fargo | 1.00 | 1.00 | |
| q03 | single-session | $325,000 | 1.00 | **0.10** | T3 누락 — 집값이 압축에서 빠짐 |
| q04 | single-session | 55-inch 4K TV | 1.00 | **0.00** | T3 누락 — TV fact 추출 안 됨 |
| q05 | single-session | Liberty Mutual | 1.00 | 1.00 | |
| q06 | single-session | 78749 | 1.00 | 1.00 | |
| q07 | single-session | Happy Trails Travel Agency | 1.00 | 1.00 | |
| q08 | single-session | University of Oxford | 1.00 | 1.00 | |
| q09 | temporal/multi | Yosemite National Park | 1.00 | 1.00 | |
| q10 | abstention | (없음 — 모른다) | 1.00 | 1.00 | 환각 없이 "모른다" |

## 해석

- **T3가 토큰 1/55로 81% 점수** — 압축 프롬프트의 효율 입증.
- knowledge-update(q01)·abstention(q10) 모두 만점 — 어려운 축에서 강함.
- T3 실패 2건(q03 집값, q04 TV)은 추출/consolidate 과정에서 해당 사실이 누락된 것.
  → 압축이 다소 공격적. 숫자·고유명사 사실 보존을 강화하면 회복 가능(개선 여지).

## 재현 방법

```bash
python -m eval.quiz_runner --quiz data/lme_pick/852ce960_quiz.json --user test2 --tests T2,T3
```
(이후 실행분은 eval/results/ 에 타임스탬프 파일로 자동 저장됨)
