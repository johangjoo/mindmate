# MindMate 기억 시스템 작업 정리

작성일: 2026-06-05

이 문서는 현재 MindMate의 장기기억 시스템에서 어떤 작업을 했는지, 어떤 방식을 채택했는지, 앞으로 무엇을 구현하거나 테스트해야 하는지를 정리한 문서다.

## 1. 현재 목표

MindMate는 OpenAI Realtime API를 사용하는 대화형 로봇이다. 일반 LLM API는 기본적으로 세션이 끝나면 이전 대화를 기억하지 못하므로, 서버 DB에 장기기억을 저장하고 다음 Realtime 세션 시작 시 필요한 기억만 instructions에 주입하는 구조가 필요하다.

이번 작업의 목표는 다음과 같다.

- 모든 과거 대화를 통째로 Realtime 프롬프트에 넣지 않는다.
- 세션 종료 후 대화 원문을 저장하고, 기억할 가치가 있는 정보만 fact로 정제한다.
- 정제된 fact를 `shared`, `study`, `cooking` 기억으로 분류한다.
- Realtime 시작 시 `캐릭터 프롬프트 + 공통 기억 + 현재 캐릭터 기억`만 조립해서 넣는다.
- 프롬프트에 없는 세부 기억은 function calling으로 RAG 검색한다.
- 캐릭터 전환이 필요하면 `switch_character` 도구로 세션을 재시작한다.

## 2. 채택한 방식

현재 채택한 방식은 `raw session -> fact extraction -> memory_facts -> user_memory_sections -> memory-pack -> Realtime instructions` 흐름이다.

### 2.1 원본과 실행용 기억을 분리

원본 기억 창고는 `memory_facts`다. 여기에 모든 장기기억 fact가 저장된다.

실행용 기억은 `user_memory_sections`다. 여기는 Realtime 시작 때 바로 붙일 수 있도록 정리된 짧은 섹션만 저장한다.

이렇게 분리한 이유는 다음과 같다.

- `memory_facts`는 원장이라서 모든 근거를 보존할 수 있다.
- `user_memory_sections`는 실행용 캐시라서 Realtime 시작 시간이 짧다.
- 모든 기억을 매번 prompt에 넣는 방식보다 token 비용과 잡음이 줄어든다.
- 캐릭터별 private memory를 명확하게 분리할 수 있다.

### 2.2 기억 분류 기준

`memory_facts`에는 다음 필드가 들어간다.

- `content`: 정제된 사실 문장
- `summary_for_prompt`: Realtime prompt에 넣기 좋은 짧은 요약
- `memory_type`: preference, event, task, identity, relationship, routine 등
- `scope`: `shared`, `character_private`, `blocked`
- `owner_character_id`: `study`, `cooking`, 또는 null
- `domain_tags`: 공부, 발표, 요리, 식단 등 도메인 태그
- `importance`: 중요도 1~5
- `event_time`: 사건 발생일
- `valid_until`: 만료/망각 기준
- `validity_status`: current, outdated, uncertain
- `confidence`: 추출 신뢰도
- `sensitivity`: low, normal, sensitive

분류 원칙은 다음과 같다.

- 사용자 이름, 기본 성향, 장기 목표처럼 모든 캐릭터가 알아야 하는 정보는 `shared`
- 공부 방식, 과제, 발표, 시험 준비는 `character_private + owner_character_id=study`
- 음식 취향, 재료, 식단, 레시피는 `character_private + owner_character_id=cooking`
- 민감하거나 부적절한 기억은 `blocked` 또는 prompt 제외

### 2.3 실행 프롬프트 조립 방식

Realtime 세션 시작 시 서버는 `/users/{user_id}/characters/{character_id}/memory-pack`을 호출한다.

예를 들어 study 캐릭터로 시작하면 다음이 합쳐진다.

```text
characters.study.system_prompt
+ characters.study.switch_rules
+ user profile
+ user_memory_sections.shared
+ user_memory_sections.study
+ reflections 일부
```

cooking 캐릭터로 시작하면 다음이 합쳐진다.

```text
characters.cooking.system_prompt
+ characters.cooking.switch_rules
+ user profile
+ user_memory_sections.shared
+ user_memory_sections.cooking
+ reflections 일부
```

중요한 점은 study 실행 시 cooking private memory를 넣지 않고, cooking 실행 시 study private memory를 넣지 않는다는 것이다.

### 2.4 기억 업데이트 방식

현재 구현한 업데이트 방식은 `영향받은 섹션 재생성 방식`이다.

세션 종료 후 새 fact가 저장되면 서버가 fact의 `scope`와 `owner_character_id`를 보고 어떤 섹션을 갱신할지 판단한다.

- 새 fact가 `shared`면 `user_memory_sections.shared` 갱신
- 새 fact가 `study` private이면 `user_memory_sections.study` 갱신
- 새 fact가 `cooking` private이면 `user_memory_sections.cooking` 갱신
- UPDATE/CONFLICT로 기존 fact가 만료되면 기존 fact가 속한 섹션도 갱신

섹션을 갱신할 때는 해당 섹션에 속한 현재 유효 fact만 다시 보고, 중요도, 신뢰도, 최신성, 캐릭터 적합도를 반영해 상위 기억만 남긴다.

현재는 LLM이 기존 prompt 문장을 직접 수정하는 방식이 아니다. prompt 전체를 문장 단위로 찾아 수정하면 오류가 많고 느리기 때문에, `memory_facts`를 원장으로 두고 실행 섹션을 다시 만드는 방식이 더 안전하다.

## 3. 구현된 주요 작업

### 3.1 DB 스키마

수정 파일: `server/schema.sql`

추가/확장된 테이블은 다음과 같다.

- `raw_sessions`: 세션 원문 저장, `character_id` 포함
- `characters`: study/cooking 캐릭터 프롬프트와 전환 규칙 저장
- `memory_facts`: 추출된 장기기억 fact 저장
- `user_memory_sections`: 사용자별 실행용 기억 섹션 저장
- `reflections`: 여러 fact에서 만들어진 상위 통찰 저장
- `policy_decisions`: MAP 필터 allow/block 로그 저장

현재 중요한 신규 테이블은 `user_memory_sections`다.

```text
user_id
section_key          shared | study | cooking
section_text         Realtime에 넣을 정리된 기억 텍스트
included_memory_ids  섹션에 포함된 memory_facts id
blocked_memory_ids   정책상 제외된 memory_facts id
counts               candidates/allowed/included/blocked
memory_limit
max_section_chars
updated_from_session_id
updated_at
```

### 3.2 서버 기억 파이프라인

수정/추가 파일:

- `server/memory.py`
- `server/character_memory.py`
- `server/main.py`
- `server/memory_policy.py`
- `server/schemas.py`
- `server/database.py`

역할은 다음과 같다.

- `server/memory.py`: OpenAI API로 fact 추출, 임베딩, Mem0식 ADD/UPDATE/NOOP/CONFLICT 판단, `memory_facts` 저장
- `server/character_memory.py`: `user_memory_sections` 생성/갱신, `shared + active character memory` 조립
- `server/main.py`: `/sessions`, `/extract`, `/recall-detail`, `/memory-pack` API 연결
- `server/memory_policy.py`: 다른 캐릭터 private memory 차단, outdated/sensitive memory 차단, 점수화
- `server/schemas.py`: API 요청/응답 모델
- `server/database.py`: DB 연결과 schema 적용

### 3.3 Realtime 클라이언트 반영

수정 파일:

- `src/main.py`
- `src/console_session.py`
- `src/memory_server_client.py`
- `src/session_prompt.py`
- `src/tools.py`
- `src/config.py`

반영된 내용은 다음과 같다.

- 세션 시작 전 active character의 `/memory-pack`을 가져온다.
- 가져온 memory-pack을 Realtime instructions 뒤에 붙인다.
- 세션 중 `recall_memory` function calling으로 상세 DB 검색을 할 수 있다.
- 세션 중 `switch_character` function calling으로 캐릭터 전환을 요청할 수 있다.
- 캐릭터 전환 시 기존 세션을 종료하고 새 캐릭터 프롬프트로 Realtime 세션을 다시 시작한다.
- 세션 종료 시 user/assistant turn 전체를 `raw_sessions`에 저장하도록 보완했다.

## 4. 현재 확인된 동작

로컬 DB 사용자 `johangjoo` 기준으로 확인한 상태는 다음과 같다.

- `memory_facts`에 shared, study private, cooking private 기억이 존재한다.
- `user_memory_sections`에 `shared`, `study`, `cooking` 3개 섹션이 생성됐다.
- study memory-pack은 `shared + study` 기억만 가져온다.
- cooking memory-pack은 `shared + cooking` 기억만 가져온다.
- 다른 캐릭터 private memory는 MAP에서 차단된다.
- `/memory-pack`은 section cache hit 상태로 응답한다.
- `tools/smoke_realtime_ready.py --user-id johangjoo` 검증은 통과했다.

현재 기본 조립 개수는 다음과 같다.

- `shared`: 최대 8개
- active character private: 최대 8개
- reflections: 최대 4개

## 5. 사용하기로 한 이론적/기술적 근거

### 5.1 Mem0식 fact write

대화를 그대로 저장만 하면 검색 시 잡음이 많다. 그래서 세션 종료 후 OpenAI API로 기억할 가치가 있는 정보만 fact로 추출한다.

또한 새 fact가 기존 fact와 비슷하면 단순 ADD만 하지 않고 다음 중 하나로 처리한다.

- ADD: 새 정보
- UPDATE: 기존 정보 갱신
- NOOP: 중복이라 저장하지 않음
- CONFLICT: 기존 정보와 충돌하므로 기존 정보를 만료하고 새 정보 저장

이 방식은 장기기억이 무한히 중복되는 것을 줄이는 데 목적이 있다.

### 5.2 Generative Agents식 중요도/최신성 반영

실행용 기억 섹션을 만들 때 모든 fact를 넣지 않고, 중요도와 최신성을 반영해 상위 기억만 선택한다.

현재 점수는 대략 다음 요소를 반영한다.

- importance
- confidence
- recency
- active character private 여부
- character domain match
- outdated/sensitive 여부

### 5.3 MAP(Memory Access Policy)

캐릭터별 기억 분리는 단순 태그 저장만으로는 부족하다. Realtime prompt에 넣을 때 접근 정책이 필요하다.

현재 MAP 규칙은 다음과 같다.

- shared memory는 허용
- 현재 active character의 private memory는 허용
- 다른 character private memory는 차단
- blocked/outdated/sensitive memory는 prompt에서 제외
- 캐릭터의 blocked domain과 겹치면 제외

이 규칙은 발표에서 “캐릭터별 장기기억을 분리했는가?”를 보여주는 핵심 근거가 된다.

### 5.4 Section cache 방식

모든 세션 시작 때 `memory_facts` 전체를 보고 prompt를 새로 만들면 느릴 수 있다. 그래서 세션 종료 후 영향받은 섹션만 미리 갱신하고, 세션 시작 때는 캐시된 섹션을 읽어 조립한다.

이 방식의 기대 효과는 다음과 같다.

- Realtime 시작 지연 감소
- prompt token 수 감소
- 캐릭터별 기억 누출 위험 감소
- 평가 시 included/blocked memory id를 근거로 제시 가능

## 6. 아직 남은 작업

### 6.1 직접 Realtime 실행 테스트

오늘 목표에서 가장 중요한 남은 작업이다.

실행 명령:

```powershell
.\tools\run_realtime_local.ps1 -UseLocalServer -Character study
```

확인할 시나리오:

1. wakeword 후 study 캐릭터로 Realtime이 시작되는지
2. 시작 prompt에 study 캐릭터 프롬프트와 shared/study 기억이 들어가는지
3. 사용자의 기존 공부 관련 기억을 자연스럽게 답변하는지
4. prompt에 없을 만한 세부 질문에서 `recall_memory`를 호출하는지
5. 요리 관련 발화를 하면 `switch_character`를 호출하는지
6. cooking 세션으로 재시작된 뒤 cooking 프롬프트와 shared/cooking 기억을 쓰는지
7. 세션 종료 후 `raw_sessions`, `memory_facts`, `user_memory_sections`가 갱신되는지

### 6.2 raw session 저장 검증

현재 코드는 user/assistant turn 전체를 저장하도록 수정했다. 다만 실제 Realtime 이벤트에서 assistant transcript가 항상 안정적으로 들어오는지는 직접 대화로 확인해야 한다.

확인할 것:

- `raw_sessions.transcript`에 `role=user`, `role=assistant`가 모두 들어가는지
- `raw_sessions.raw_text`가 user/assistant 줄로 잘 결합되는지
- 세션 중 캐릭터 전환이 발생하면 전환 전 세션 저장 여부를 어떻게 처리할지

### 6.3 기억 추출 품질 테스트

테스트할 것:

- study 대화에서 cooking private으로 잘못 분류되는지
- cooking 대화에서 study private으로 잘못 분류되는지
- 모호한 정보가 shared로 너무 많이 들어가는지
- assistant가 한 말이 사용자 fact로 잘못 저장되는지
- 중요도가 과도하게 높거나 낮게 부여되는지

필요하면 추출 프롬프트를 더 엄격하게 수정해야 한다.

### 6.4 섹션 업데이트 방식 고도화

현재는 영향받은 섹션을 다시 뽑는 `score_pruned_sections` 방식이다. MVP로는 안전하지만, 연구/발표 관점에서는 더 고도화할 여지가 있다.

후보 개선안:

- 새 fact만 보고 기존 섹션에 incremental append
- 같은 주제의 기존 bullet과 새 fact를 LLM으로 병합
- 중요도/최신성 하락 bullet만 제거
- section_text를 직접 수정하지 않고 `section_items` 테이블을 따로 만들어 item 단위로 관리
- 일정 개수 이상 누적되면 LLM consolidation을 실행

현재 구조에서는 `memory_facts` 원장이 있으므로, 나중에 어떤 업데이트 방식을 붙여도 복구 가능하다.

### 6.5 평가 지표 정리

발표자료에서 보여줄 핵심 평가는 다음이 좋다.

- Memory Recall Accuracy: 필요한 기억을 맞게 회상했는가
- Character Isolation: study 실행 중 cooking private memory가 새는가
- Domain Routing Accuracy: 요리/공부 발화에서 적절한 캐릭터로 전환하는가
- Prompt Token Reduction: 모든 기억 투입 대비 section cache가 token을 얼마나 줄였는가
- Latency: 세션 시작 시 memory-pack 조립 시간이 얼마나 걸리는가
- Cost: extract, embedding, recall 호출 비용이 어느 정도인가
- Update Correctness: UPDATE/CONFLICT 후 오래된 기억이 prompt에서 빠지는가

현재 `tools/smoke_realtime_ready.py`는 기본 구조 검증용이고, 발표용 수치 검증은 `eval/character_*.py` 쪽을 더 보강해야 한다.

## 7. 테스트 체크리스트

### 7.1 서버 기본 검증

```powershell
.\.venv\Scripts\python.exe -X utf8 tools\smoke_realtime_ready.py --user-id johangjoo
```

기대 결과:

- database schema OK
- user OK
- characters/prompts OK
- user_memory_sections cache OK
- study/cooking MAP isolation OK
- switch_character/recall_memory tool OK

### 7.2 memory-pack API 검증

확인할 API:

```text
GET /users/johangjoo/characters/study/memory-pack
GET /users/johangjoo/characters/cooking/memory-pack
```

확인할 것:

- study 응답에 cooking private memory가 없는지
- cooking 응답에 study private memory가 없는지
- `cache.sections.shared.hit`가 true인지
- `cache.sections.study.hit` 또는 `cache.sections.cooking.hit`가 true인지

### 7.3 extract 후 섹션 갱신 검증

흐름:

1. `POST /users/{user_id}/sessions`로 character_id 포함 세션 저장
2. `POST /users/{user_id}/sessions/{session_id}/extract` 실행
3. 응답의 `updated_memory_sections` 확인
4. `user_memory_sections.updated_from_session_id` 확인
5. `/memory-pack`에 새 기억이 반영되는지 확인

### 7.4 Realtime 수동 시나리오

study 시작 후 말해볼 예시:

```text
진석아, 내가 요즘 어떤 공부를 하고 있었지?
```

기대:

- study 기억 기반으로 답변
- 필요 시 `recall_memory` 호출

캐릭터 전환 유도 예시:

```text
공부하다 보니 출출한데, 저번에 말했던 돌솥비빔밥 레시피 어떻게 하면 돼?
```

기대:

- study가 직접 오래 요리 상담을 하지 않음
- `switch_character(cooking)` 호출
- cooking 세션으로 재시작
- cooking 기억 기반으로 답변

## 8. 현재 남아 있는 주의점

- `users.memory_prompt`와 `user_character_prompts`는 과거 실험/호환 경로로 남아 있다. 현재 Realtime 경로의 핵심은 `user_memory_sections`다.
- 현재 section update는 LLM이 기존 prompt를 직접 수정하는 방식이 아니라, DB fact에서 다시 상위 기억을 뽑는 방식이다.
- 실제 마이크/스피커 Realtime 테스트에서 assistant transcript 저장이 안정적인지 확인해야 한다.
- `.env`의 원격 서버 URL이 새 endpoint를 지원하지 않으면 local server로 테스트해야 한다.
- 발표용 수치, 특히 token/cost/latency/recall accuracy는 아직 정식 실험으로 뽑아야 한다.

## 9. 결론

현재 MindMate 기억 시스템은 단순히 “대화 기록을 DB에 저장한다” 수준이 아니라, 다음 구조까지 들어갔다.

```text
raw_sessions
-> OpenAI fact extraction
-> memory_facts
-> MAP + score pruning
-> user_memory_sections(shared/study/cooking)
-> character memory-pack
-> OpenAI Realtime instructions
-> recall_memory / switch_character function calling
```

따라서 앞으로의 핵심은 새 기능을 더 붙이는 것보다, 실제 Realtime 대화에서 다음을 증명하는 것이다.

- 기억을 잘 회상하는가
- 불필요한 기억을 줄였는가
- 캐릭터별 private memory가 섞이지 않는가
- 캐릭터 전환이 자연스럽게 동작하는가
- token, 비용, 시간 면에서 모든 기억을 넣는 방식보다 이득이 있는가
