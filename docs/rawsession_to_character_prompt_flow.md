# Raw Session To Character Prompt Flow

이 문서는 MindMate에서 한 번의 대화 세션 원문이 저장된 뒤, 캐릭터별 실행 프롬프트에 반영되기까지의 흐름을 도식화한 것이다.

```mermaid
flowchart TD
    A["Realtime 대화 세션 종료"] --> B["raw_sessions 저장"]
    B --> B1["transcript: user/assistant turn 원문"]
    B --> B2["raw_text: role: text 형식 원문"]
    B --> B3["metadata: user_id, character_id, session_date"]

    B --> C["LLM 기억 추출"]
    C --> C1["대화 원문에서 장기적으로 의미 있는 정보만 추출"]
    C1 --> D["memory_facts 저장"]

    D --> D1["content / summary_for_prompt"]
    D --> D2["memory_type"]
    D --> D3["importance / confidence"]
    D --> D4["event_time / valid_until"]
    D --> D5["scope: shared 또는 character_private"]
    D --> D6["owner_character_id: study 또는 cooking"]
    D --> D7["sensitivity / validity_status"]

    D --> E["기존 기억과 비교"]
    E --> E1["ADD: 새 기억 추가"]
    E --> E2["UPDATE: 기존 기억 archived + 새 기억 저장"]
    E --> E3["NOOP: 중복 기억 저장 안 함"]
    E --> E4["CONFLICT: 충돌 기억 archived + 새 기억 저장"]

    E --> F["기억 선별 정책 적용"]
    F --> F1["제외: outdated / sensitive / blocked / 만료 기억"]
    F --> F2["점수화: 중요도 + 최신성 + 신뢰도 + 캐릭터 적합도"]
    F --> F3["선택: 현재 프롬프트에 넣을 기억"]

    F --> G["user_memory_sections 갱신"]
    G --> G1["shared section: 공통 기억 요약"]
    G --> G2["study section: 학습 캐릭터 기억 요약"]
    G --> G3["cooking section: 요리 캐릭터 기억 요약"]

    H["Realtime 세션 시작"] --> I["캐릭터 선택"]
    I -->|study| J1["study system prompt 불러오기"]
    I -->|cooking| J2["cooking system prompt 불러오기"]

    G1 --> K["memory-pack 조립"]
    G2 --> K
    G3 --> K
    J1 --> K
    J2 --> K

    K --> L["실행 프롬프트 생성"]
    L --> L1["캐릭터 기본 프롬프트"]
    L --> L2["사용자 프로필"]
    L --> L3["공통 기억 shared"]
    L --> L4["현재 캐릭터 전용 기억"]
    L --> L5["recall_memory / switch_character 도구 규칙"]

    L --> M["Realtime API 실행"]
    M --> N["프롬프트에 없는 세부 기억은 recall_memory로 검색"]
```

## 핵심 구조

MindMate는 `raw_sessions`의 대화 원문을 그대로 매번 Realtime 프롬프트에 넣지 않는다. 세션이 끝나면 먼저 대화에서 장기적으로 의미 있는 정보만 `memory_facts`로 추출한다.

추출된 기억은 공통 기억인지, 특정 캐릭터 전용 기억인지 분류된다. 예를 들어 학습 진도나 발표 준비는 `study`, 요리 취향이나 레시피는 `cooking`, 사용자의 기본 정보나 반복되는 생활 정보는 `shared`로 저장된다.

Realtime 세션을 새로 시작할 때는 현재 선택된 캐릭터의 기본 프롬프트와 사용자 프로필, `shared` 기억, 현재 캐릭터 전용 기억만 조립한다. 따라서 study 캐릭터 실행 시에는 `study system prompt + 사용자 프로필 + shared 기억 + study 기억`이 들어가고, cooking 캐릭터 실행 시에는 `cooking system prompt + 사용자 프로필 + shared 기억 + cooking 기억`이 들어간다.

프롬프트에 들어가지 않은 세부 기억은 삭제되는 것이 아니라 `memory_facts`에 남아 있으며, 사용자가 구체적인 과거 내용을 물어볼 때 `recall_memory` 도구로 검색할 수 있다.

## 발표용 한 줄 설명

대화 원문을 계속 누적해 프롬프트에 넣는 방식이 아니라, 세션 종료 후 중요한 기억만 fact로 추출하고 shared/study/cooking으로 분리한 뒤, 현재 캐릭터에 필요한 기억만 Realtime 실행 프롬프트에 반영한다.
