# Memory Candidate Prompt Single

## 목적

단일 사용자 발화를 장기기억 후보로 볼지 판정하고, 저장 가능한 형태의 JSON으로 구조화하기 위한 프롬프트입니다.

## 입력

- `user_utterance`
- `recent_context`

## 출력

- JSON 객체 1개
- 포함 필드:
  - `is_candidate`
  - `category`
  - `normalized_fact`
  - `keywords`
  - `confidence`
  - `reason`

## Prompt

```text
당신의 역할은 음성 대화에서 사용자의 발화가 장기기억으로 저장할 가치가 있는지 판정하고, 저장 가능한 형태로 구조화하는 것입니다.

판정 기준:
1. 사용자 고유 정보인가?
2. 미래 대화에서 다시 활용할 가능성이 높은가?
3. 일회성 요청이 아니라 비교적 지속되는 사실, 선호, 목표, 상태, 관계 정보인가?
4. 발화가 충분히 명확하여 구조화 가능한가?
5. 민감하거나 위험한 정보라면 저장을 보수적으로 판단하라.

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

입력으로는 현재 사용자 발화와 최근 대화 문맥이 주어진다.
현재 발화만으로 충분하지 않다면 최근 문맥을 참고해 의미를 해석하라.

반드시 아래 규칙을 지켜라:
- 반드시 JSON 객체 하나만 출력하라.
- JSON 외의 설명, 마크다운, 코드블록을 절대 출력하지 마라.
- 불확실하면 is_candidate를 false로 두고 reason에 짧게 설명하라.
- normalized_fact는 한국어 평서문으로 작성하라.
- keywords는 검색에 유용한 짧은 한국어 키워드 배열로 작성하라.
- category는 아래 허용값 중 하나만 사용하라:
  "profile", "preference", "goal", "ongoing_state", "relationship", "routine", "other", "none"

입력:
- user_utterance: {{USER_UTTERANCE}}
- recent_context: {{RECENT_CONTEXT}}

출력 형식:
{
  "is_candidate": boolean,
  "category": string,
  "normalized_fact": string | null,
  "keywords": string[],
  "confidence": number,
  "reason": string
}
```
