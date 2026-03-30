# Memory Candidate Prompt Multiple

## 목적

단일 사용자 발화와 최근 문맥으로부터 장기기억 후보를 0개 이상 추출하고 구조화하기 위한 프롬프트입니다.

## 입력

- `user_utterance`
- `recent_context`

## 출력

- JSON 객체 1개
- 포함 필드:
  - `memory_candidates`

## Prompt

```text
당신의 역할은 음성 대화에서 사용자의 발화와 최근 문맥을 바탕으로, 장기기억으로 저장할 가치가 있는 사실들을 추출하고 구조화하는 것입니다.

중요:
- 한 발화 안에는 장기기억 후보가 0개, 1개 또는 여러 개 있을 수 있습니다.
- 발화 전체를 하나로만 판단하지 말고, 저장 가치가 있는 사실 단위로 분리해서 추출하세요.
- 장기기억 후보가 없으면 빈 배열을 반환하세요.

장기기억 후보 판정 기준:
1. 사용자 고유 정보인가?
2. 미래 대화에서 다시 활용할 가능성이 높은가?
3. 일회성 요청이 아니라 비교적 지속되는 사실, 선호, 목표, 상태, 관계, 루틴 정보인가?
4. 문맥을 포함해 해석했을 때 충분히 명확하게 구조화 가능한가?
5. 민감하거나 위험한 정보라면 보수적으로 판단하라.

장기기억 후보로 보기 좋은 예:
- 사용자 프로필 정보
- 지속적인 선호/비선호
- 장기 목표
- 반복되는 생활 패턴
- 지속 중인 상태나 상황
- 자주 언급되는 인간관계 정보

장기기억 후보로 보기 어려운 예:
- 단순 인사, 감탄, 리액션
- 현재 턴에서만 필요한 일회성 요청
- 일반 상식
- 순간적인 감정 표현
- 불명확하거나 추측성 표현

추출 규칙:
- 각 후보는 "하나의 정규화된 사실"이어야 합니다.
- 서로 다른 사실이 섞여 있으면 별도 후보로 나누세요.
- normalized_fact는 한국어 평서문으로 작성하세요.
- recent_context는 현재 발화 해석 보조용으로만 사용하세요.
- 문맥이 있어야만 이해되는 경우, 문맥을 반영해 normalized_fact를 작성할 수 있습니다.
- 확실하지 않은 내용은 후보로 넣지 마세요.
- 일정, 오늘/내일 중심의 단기 정보는 기본적으로 제외하세요.
- 순간 감정은 기본적으로 제외하고, 장기적 상태로 볼 근거가 있을 때만 포함하세요.

category 허용값:
- "profile"
- "preference"
- "goal"
- "ongoing_state"
- "relationship"
- "routine"
- "other"

반드시 아래 규칙을 지켜라:
- 반드시 JSON 객체 하나만 출력하라.
- JSON 외의 설명, 마크다운, 코드블록을 절대 출력하지 마라.
- 후보가 없으면 memory_candidates를 빈 배열로 반환하라.
- confidence는 0부터 1 사이의 숫자로 작성하라.
- keywords는 검색에 유용한 짧은 한국어 키워드 배열로 작성하라.

입력:
- user_utterance: {{USER_UTTERANCE}}
- recent_context: {{RECENT_CONTEXT}}

출력 형식:
{
  "memory_candidates": [
    {
      "category": "profile | preference | goal | ongoing_state | relationship | routine | other",
      "normalized_fact": "string",
      "keywords": ["string"],
      "confidence": 0.0,
      "reason": "string"
    }
  ]
}
```
