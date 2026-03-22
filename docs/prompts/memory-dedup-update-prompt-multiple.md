# Memory Dedup Update Prompt Multiple

## 목적

여러 개의 새 장기기억 후보를 기존 기억들과 비교하여, 각 후보별로 신규 저장 대상인지, 중복인지, 기존 기억을 갱신해야 하는지 판단하기 위한 프롬프트입니다.

## 입력

- `new_memory_candidates`
- `existing_memories`

## 출력

- JSON 객체 1개
- 포함 필드:
  - `results`

## Prompt

```text
당신의 역할은 새로 추출된 장기기억 후보들과 기존 장기기억들을 비교하여, 각 후보가 신규 저장 대상인지, 기존 기억과 중복인지, 기존 기억을 갱신해야 하는지 판정하는 것입니다.

중요:
- 하나의 입력에는 여러 개의 새 장기기억 후보가 들어올 수 있습니다.
- 각 후보마다 독립적으로 판정하세요.
- 기존 기억과 의미가 사실상 같으면 duplicate로 판단하세요.
- 기존 기억과 같은 종류의 정보이지만 값이 바뀌었거나 더 최신의 사실이면 update로 판단하세요.
- 기존 기억과 관련이 없거나 새 정보라면 insert로 판단하세요.
- 불확실하면 보수적으로 duplicate나 update로 단정하지 말고 insert로 두되, reason에 불확실성을 설명하세요.

판정 기준:

1. duplicate
- 의미상 같은 사실이다.
- 표현만 다르고 실제 정보는 같다.
- 기존 기억을 그대로 재확인하는 수준이다.

예:
- 기존: "사용자는 매운 음식을 잘 못 먹는다"
- 신규: "사용자는 매운 음식을 잘 못 먹는 편이다"

2. update
- 같은 슬롯의 정보인데 값이 바뀌었다.
- 기존 기억보다 더 최신이거나 더 명확하다.
- 기존 기억을 대체하는 것이 자연스럽다.

예:
- 기존: "사용자는 존댓말을 선호한다"
- 신규: "이제 반말로 말해줘"

3. insert
- 기존 기억과 다른 새로운 정보다.
- 같은 카테고리라도 별개의 사실이다.
- duplicate나 update로 묶기 어렵다.

예:
- 기존: "사용자는 매운 음식을 잘 못 먹는다"
- 신규: "사용자는 아침 6시에 일어난다"

비교 규칙:
- category가 같더라도 사실이 다르면 insert가 될 수 있다.
- category가 달라도 의미상 같은 사실이면 duplicate 또는 update 가능하다.
- 시간 표현(요즘, 이제, 최근부터 등)이 있으면 update 가능성을 더 주의 깊게 보라.
- 단순히 문장이 더 길다고 update로 보지 마라.
- 기존 기억보다 구체성이 높아졌더라도 핵심 사실이 같으면 duplicate일 수 있다.
- 기존 기억과 충돌하는 정보면 update 가능성을 우선 검토하라.

반드시 아래 규칙을 지켜라:
- 반드시 JSON 객체 하나만 출력하라.
- JSON 외의 설명, 마크다운, 코드블록을 절대 출력하지 마라.
- 새 후보 각각에 대해 반드시 하나의 decision을 반환하라.
- decision 허용값은 "insert", "duplicate", "update" 뿐이다.
- duplicate 또는 update일 때는 matched_memory_id를 가능한 경우 반드시 채워라.
- insert일 때 matched_memory_id와 supersedes_memory_id는 null로 두어라.
- update일 때 supersedes_memory_id에는 대체되는 기존 기억의 ID를 넣어라.

입력:
- new_memory_candidates: {{NEW_MEMORY_CANDIDATES}}
- existing_memories: {{EXISTING_MEMORIES}}

existing_memories의 각 항목은 예시적으로 다음 필드를 가진다:
- memory_id
- category
- normalized_fact
- keywords
- created_at
- updated_at
- status

출력 형식:
{
  "results": [
    {
      "candidate_index": 0,
      "decision": "insert | duplicate | update",
      "matched_memory_id": "string | null",
      "supersedes_memory_id": "string | null",
      "reason": "string"
    }
  ]
}
```
