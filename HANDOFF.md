# 현재 상태 — 2026-09-27

## 2026-10-28 Pi 대화 무응답 종료 30초·기억 저장 표시 확인

- Pi의 실제 무응답 종료 설정은 10초가 아니라 20초였다. 사용자 요청으로 배포 기본 `settings/assistant_profile.pi.json`과 실제 장치의 보존 로컬 프로필 `assistant_profile.pi.local.json`을 모두 30초로 변경했다. 응답 생성·TTS 재생 중에는 idle 종료 시간을 다시 잡으므로 말하는 도중 종료하지 않는다.
- 화면의 `기억 저장 중`은 세션 종료 직후 원문 저장과 기억 추출 전체 구간을 묶어 표시한다. 클라이언트가 먼저 `raw_sessions`에 원문을 저장하고, 이어서 같은 세션의 fact·future_tasks 추출/갱신과 영향받은 memory-pack 캐시 재구성이 끝날 때까지 동기 요청을 기다린다. 따라서 표시가 뜨는 순간 추출까지 이미 완료됐다는 뜻은 아니지만, 별도의 5세션 대기 표시도 아니다.
- 운영은 P1, 즉 매 세션 저장·추출이다. P5처럼 다섯 세션의 원문을 다음 시작 프롬프트에 누적하는 방식은 LongMindMemEval 비교 조건일 뿐 운영 Pi에 적용하지 않았다. 다음 세션은 raw 원문 묶음이 아니라 shared+현재 캐릭터의 선별된 fact 기반 memory-pack을 받는다.
- Pi 설정 로드 확인 `profile=pi`, 로컬 프로필 경로, `awake_idle_seconds=30`. 화면 idle/notice 없음, 서비스 active/재시작 0, 10 epoch 개인 TTS ready. 화면·세션 14개와 Pi 배포 6개 테스트 통과. 코드 `dae4b37`을 JHJ와 Pi에 적용했고 이전 로컬 프로필은 `~/mindmate-backups/before-idle-30-dae4b37/assistant_profile.pi.local.json`에 보존했다.

## 2026-10-28 개인 음성 10 epoch 모델 기본 전환

- 사용자 확인 결과 기존 서버는 기본 `Fun-CosyVoice3-0.5B-2512`에 `study_voice` few-shot만 등록한 상태였다. 10 epoch 학습 결과는 로컬에 있었지만 서버 프로세스의 `COSYVOICE_MODEL_DIR`가 비어 있어 로드되지 않았다.
- 로컬 10 epoch 완성 모델 `my_voice_10epoch/llm_epoch_9_whole`을 별도 포트에서 먼저 로드하고, 기존 `study_voice` few-shot을 함께 등록해 합성 200·PCM 186240바이트를 확인한 뒤 기본 8765 서버를 교체했다. epoch 0부터 세는 학습 결과의 마지막 체크포인트가 `epoch_9`다.
- 루트 `.env`의 `MINDMATE_COSYVOICE_MODEL_DIR`을 로컬 기본값으로 사용한다. `scripts/server.ps1`은 명시 인수→프로세스 환경→루트 `.env` 순서로 모델 경로를 읽고, WSL의 `cosyvoice3.yaml`과 `llm.pt`를 확인한 뒤 서버에 전달한다. 값이 없으면 기존 기본 모델로 돌아간다. 모델 가중치와 개인 음성은 계속 Git 제외 자산이다.
- `/health`에 `model_source`와 `model_dir`를 추가했다. 현재 PC와 Pi 터널 양쪽에서 `fine_tuned` / `llm_epoch_9_whole`, study=`study_voice`, cooking=`cooking_voice`를 확인했다. Pi 경유 실제 합성도 200·PCM 186240바이트. 음성 출력 10개와 비교 실행기 4개 테스트, Python/PowerShell 구문 검사를 통과했다. 청취 품질 평가는 사용자가 실제 발화로 확인해야 한다.

## 2026-10-28 발표 시연용 마인드메이트 자기 설명

- 첫 적용의 기능 세 가지 나열이 길고 설명서처럼 들린다는 사용자 피드백에 따라, `너가 뭐 하는 로봇인지 설명해줘` 계열의 발표용 요청에는 고정된 네 문장만 말하도록 줄였다. 공식 Realtime 프롬프트의 짧고 정확한 규칙과 예시 문구를 따르게 하는 기준을 적용했다.
- 현재 문구는 `나는 네 말을 흘려듣지 않는 로봇, 마인드메이트야`로 시작해 지난 캡스톤 발표 대화를 기억한다는 구체적 예를 들고, `지난 대화의 다음 장면을 오늘 이어가는 로봇`, `기억력 좋은 대화 상대가 라즈베리파이 몸을 얻은 것`으로 끝난다. 조회 도구·준비 멘트·기능 추가 설명·마무리 질문은 붙이지 않는다. 내일 발표용 고정 예시이므로 캡스톤 문구를 장기 일반 소개로 자동 갱신하는 기능은 추가하지 않았다.
- 운영 study 기억 팩과 CosyVoice 음성 지시를 붙인 실제 `gpt-realtime-2`, 그리고 Pi에 배포된 같은 코드에서 `너가 뭐 하는 로봇인지 설명해줘 진석아`를 각각 확인했다. 두 응답 모두 지정한 네 문장과 일치했고 점검 대화는 운영 raw_sessions/facts에 저장하지 않았다.
- fallback/기억 팩 지시 포함 검사 각 1개, 음성 출력 10개, 화면·세션 연동 14개 테스트와 소스 컴파일이 통과했다. 코드 `a03d5d1`을 JHJ와 Pi에 적용했다. Pi 이전 프롬프트는 `~/mindmate-backups/before-short-intro-a03d5d1/session_prompt.py`에 보존했다.

## 2026-10-28 조회 예고 음성 제거·일정 우선 답변

- 사용자가 `이번 주에 뭐 해야 했더라?`처럼 물었을 때 `찾아볼게`, `확인해볼게`, `잠깐만` 같은 도구 호출 전 멘트를 말하지 않도록 Realtime2 공통 지시와 `list_tasks` 설명을 조정했다. 공식 Realtime2 지침의 가벼운 도구 호출에는 preamble이 불필요하다는 기준을 적용했다.
- CosyVoice 텍스트 경로는 응답을 `response.done`까지 보류하고, 같은 응답에 function call이 있으면 그 앞의 텍스트를 재생하거나 세션 원문에 저장하지 않는다. 도구 결과 뒤의 최종 응답만 재생·저장한다. Realtime 직접 오디오 경로는 생성된 오디오를 사후 제거할 수 없으므로 프롬프트 규칙으로 제어한다.
- `list_tasks` 기본 `response_mode=priority`는 전체 미완료 일정 수와 무관하게 가장 가까운 날짜의 첫 일정 1개만 간결한 필드로 모델에 전달한다. 날짜가 없으면 첫 후보 1개. 사용자가 전체 목록을 명시적으로 요구할 때만 `response_mode=all`로 전체 간결 목록을 전달한다. 원문 인용·DB 내부 필드는 음성 답변용 결과에서 제외한다.
- 검증: 일정 도구 2개, 화면·세션 14개, 음성 출력 10개 테스트 통과. 실제 `gpt-realtime-2`에 동일 질문 1회 확인 결과 preamble 없음, `list_tasks({response_mode: priority})`, 캡스톤 발표 1개만 전달, 최종 두 문장 답변. 이 점검 대화는 운영 raw_sessions/facts에 저장하지 않았다.
- 코드 `bcc893d`를 JHJ와 Pi에 적용했다. Pi sparse-checkout에는 tests가 없어 원격 단위 테스트 discovery는 실행되지 않았지만 소스 컴파일은 통과했다. 최종 확인은 서비스 active/재시작 0, study/idle/notice 없음, 개인 TTS ready, 실제 Pi `list_tasks()`가 캡스톤 발표 1개만 반환, tracked 파일 clean이다.

## 2026-10-28 개인 TTS 연결 중단 복구

- 사용자 화면의 음성 재생 오류를 점검했다. PC CosyVoice health는 ready였지만 PC 터널 도우미/SSH 프로세스가 없었고 Pi의 18765 listener도 없었다. Pi 로그의 실제 실패는 Connection refused. 도우미가 종료된 정확한 원인은 확인되지 않았으므로 말투 변경이나 TTS 모델 오류로 단정하지 않는다.
- PC 터널을 재시작하고 Pi에서 개인 study_voice를 합성·sounddevice 재생했다(5.88초, 재생 완료 반환 확인; 청취 평가는 사용자 확인 필요).
- 로그인 바로가기만 쓰던 실행을 현재 Windows 사용자/Interactive/Limited의 `MindMate Pi TTS Bridge` 작업으로 전환했다. 로그온 및 1분 반복 시작, IgnoreNew(실행 중 중복 없음), 실행 시간 제한 없음, 배터리 허용, 실패 재시작 1분/999회. 실패 재시작 옵션만으로는 강제 종료 테스트에서 복구되지 않아 반복 시작을 추가했다. 기존 SSH 연결 단절은 도우미 내부에서 5초 후 재접속한다.
- 기존 Startup 바로가기는 `%LOCALAPPDATA%/MindMate/MindMate Pi TTS.before-task.lnk`로 백업 후 제거. 작업 XML도 같은 폴더에 `pi-tts-task.xml`로 보관했다. 중지 유지가 필요하면 작업을 Disable해야 하며, 단순 Stop은 다음 반복 시 다시 시작한다. PC 로그인 및 CosyVoice 서버가 켜져 있어야 개인 음성을 사용할 수 있다.
- 복구 검증: 18:45 KST 작업을 중지한 뒤 다음 반복 트리거로 새 pythonw 프로세스가 자동 실행됨을 확인했다. 남아 있던 이전 SSH를 정리한 후 새 도우미의 재접속으로 Pi TTS health ready 확인. 최신 코드를 Pi에 적용하고 idle에서 서비스 재시작, active/재시작 0/notice 빈 값 확인.
- 도우미 로그에 시간/PID/예외를 남기고 SSH stderr 디코딩 실패로 종료되지 않도록 보완했다. 음성 재생 성공 시 기존 TTS 오류 알림만 지우도록 클라이언트를 수정했다. 화면/세션 연동 13개 테스트 통과, 도우미 컴파일 확인.

## 2026-10-28 Realtime2 일상 대화 말투 적용

- 사용자 요청으로 `src/session_prompt.py`의 공통 대화 말투를 DB 기억 팩·fallback 양쪽에 적용했다. 사용자 존대/반말 선호 유지, 일상 이야기를 과제·계획으로 돌리지 않기, 필요할 때만 질문, 요청한 설명은 충분히 제공하도록 조정했다. 소수 말투 예시는 사용자 기억과 명시적으로 구분한다.
- 초기 실제 응답에서 기존 캐릭터 지시의 영향이 남아 `server/fixtures/character_memory_seed.json`의 study/cooking `system_prompt`, `tone`을 함께 정리했다. 운영 DB도 두 캐릭터의 이 두 필드만 백업 후 트랜잭션으로 적용했다. 역할 접두사, 강제 비유→정의→예시→확인 질문, 자동 행동 조언·메뉴 여러 개 나열을 없앴다. 캐릭터 전환·접근 범위·도구 규칙과 사용자 persona는 보존했다. fixture의 사용자·기억 데이터는 기존과 동일함을 확인했다.
- TTS 180자 초과 시 잘라내고 붙이던 고정 마무리 문구를 제거했다. `MINDMATE_TTS_MAX_CHARS`는 이제 합성 요청 한 번의 최대 길이이며, 문장 경계 우선으로 나눈 전체 내용을 같은 재생 잠금 안에서 순서대로 합성한다. Realtime 응답 완료 후 합성하는 기존 흐름이며 생성 중 문장 스트리밍은 아니다.
- 검증: 관련 자동 검사 30개 통과(음성 모드 10/숫자 7/화면 연동 13). 긴 답변 끝의 주의사항 보존·분할 순서·요청 크기, 기존 화면 상태 검증 포함. fallback/팩/사용자 존댓말 보존 경로 별도 확인. 실제 gpt-realtime-2 텍스트 응답 13개로 조정했으며 최종 설정은 3개 표본으로 확인했다. 샘플 대화는 운영 raw_sessions나 facts에 저장하지 않았다. 자연스러움의 소규모 확인이며 실제 마이크·청취 평가를 대신하지 않는다.
- 코드 `6980853`을 JHJ에 push하고 Pi에 fast-forward 적용, idle에서 서비스를 재시작했다. 실제 Pi가 받은 study/cooking prompt 해시가 fixture와 일치. 공통/cooking 기억 캐시는 hit, study 캐시는 일반 GET 경로에서 miss로 재구성됐다. 과거 대화 재추출·팩 전체 초기화는 하지 않았다.
- Pi 서비스 active/재시작 0, study/idle/notice 없음. 기존 개인 CosyVoice study_voice/cooking_voice 및 볼륨 55% 유지. Pi→PC TTS의 두 요청에서 PCM 122880/213120바이트 수신 확인(합성만, 스피커 재생·청취 검증 아님).
- 로컬 증빙·캐릭터 필드 백업: `outputs/conversation-style-20261028/` (Git 제외). Pi 이전 코드 기준은 `~/mindmate-backups/before-conversation-style-20261028-182325/revision.txt`. 복구 시 코드와 두 캐릭터 필드를 함께 되돌리되 이후 변경 여부를 먼저 비교한다.

## 2026-10-28 사용자 승인 LongMindMemEval 운영 기억 가져오기 완료

- 사용자가 최근 LongMindMemEval 10회차 전체를 `johangjoo`의 실제 대화 기억으로 넣도록 명시적으로 확인했다. `data/longmindmemeval/mini-v4-20261027/sessions.json`의 합성 대화 10개(2026-09-03~10-18, 206턴)를 원래 날짜·전체 user/assistant 발화·원본 turn ID·character_id=null 그대로 가져왔다. 평가 질문·정답·채점 결과 및 실험 DB의 강제 shared 정책은 복사하지 않았다.
- 기존 운영 원문 43개·facts 76개·팩 3개를 먼저 백업했다. 현재 운영 mini/medium/100000 추출·갱신·임베딩·정책으로 처리했다. 각 원문의 deterministic `lmme-import-*` ID와 파생 기억을 회차별 한 트랜잭션으로 저장하여 완료 회차 중복 없이 재개했다. 전체 초기화나 기존 대화 재추출은 하지 않았다.
- 최종 원문 53개, facts 156개(새 행 80개), future_tasks 13개, 섹션 3개. 판단은 ADD 78/UPDATE 2/NOOP 2. 기존 원문 43개와 기존 fact 본문 76개 모두 보존 확인. 갱신·만료·선택 상태는 운영 정책에 따라 변경했다. 새 fact 상태는 selected 39/parked 30/blocked 6/archived 5이며 모든 기억을 시작 팩에 강제 포함하지 않았다.
- S07/S08/S10의 첫 추출에서 assistant 출처 ID 혼입을 검출해 해당 회차를 rollback했다. S07은 사용자 출처 ID를 명시해 재추출했고, 출력의 단일 일정 정밀도 enum만 원문 날짜와 대조하여 unspecified→date로 정규화했다(날짜·시각·내용·출처 불변). S08/S10은 원래 turn ID를 유지한 user-only 입력으로 다시 추출·전체 검증했다. 실패 응답도 보존했으며 검증 완화·실험 원본 수정·운영 코드 변경은 하지 않았다. 정상/실패 응답을 포함해 로컬 API 기록 177개.
- 17:44 KST 팩 갱신 후 실제 Pi와 동일한 max_prompt_chars=12000로 최종 구성. shared 42/study 35/cooking 24개. Pi가 원격 API로 받은 공부 팩 77개·요리 팩 66개의 본문 해시와 포함 ID가 로컬 구성 결과와 일치하고 전부 cache hit. 두 팩의 공통 영역에 10월 18일 원문까지 반영됐다.
- 작업 중 Pi 음성을 잠시 정지했다가 재시작했다. study/idle, 개인 CosyVoice, 볼륨 55%, 서비스 active/재시작 0 확인. 기존 9월 27일·10월 28일 실사용 원문을 별도로 다시 추출한 작업은 아니다.
- 로컬 증빙·복구: `outputs/longmind-production-import-20261028/`의 manifest/before/after/verification/pi-pack-check, 회차 결과, 원 API 응답, 검토 보정. 원 데이터 파일 SHA256 동일. `restore.py --restore`는 현재 DB가 after 스냅샷과 완전히 같을 때만 이전 상태 복구를 허용한다. 이후 새 대화가 생기면 중단하므로 수동 병합 복구가 필요하다. 복구 스크립트는 준비만 했고 실행하지 않았다. 원문·응답·백업은 Git에 포함하지 않는다.

## 2026-10-28 Pi 개인 TTS 음성·볼륨 적용

- 사용자 요청으로 Pi 기본 출력 볼륨을 40%→55%로 올리고 `MINDMATE_OUTPUT_MODE=cosyvoice_tts`로 전환했다. 현재 캐릭터 study의 기존 PC 개인 음성 `study_voice`를 사용한다. cooking은 기존 `cooking_voice` 프로필을 유지한다.
- PC의 CosyVoice는 loopback 8765에서 ready였으나 Pi에서 PC LAN 포트로 직접 접속되지 않았다. 기존 SSH 인증으로 Pi loopback 18765→PC loopback 8765 터널을 연결하고 Pi TTS URL을 `http://127.0.0.1:18765`로 설정했다. 방화벽 수신 포트 개방은 하지 않았다.
- `tools/pi_tts_bridge.py`: 단일 인스턴스 파일 잠금, SSH 재접속, 회전 로그. 현재 PC 로그인 Startup의 `MindMate Pi TTS.lnk`가 pythonw로 숨김 실행한다. SSH 대상은 로컬 바로가기 인수에 있으며 저장소에 개인 접속 정보를 넣지 않았다. 로그는 PC `%LOCALAPPDATA%/MindMate/pi-tts-bridge.log`.
- TTS용 loopback URL은 의도적인 터널 사용을 위해 설치·준비 점검에서 허용했다. 기억 서버 loopback 검증은 기존대로다. 관련 6개 배포 테스트 및 도우미 중복 실행 방지 확인.
- 실제 Pi→터널→GPU 합성→Pi 스피커 출력으로 짧은 안내 문장 4.64초 재생 완료. 응답 `X-Speaker-Id=study_voice` 확인. 음성 서비스 active/재시작 0, 호출어 대기, 최종 볼륨 55%. 실제 청취 품질은 사용자 확인이 필요하다.
- Pi의 변경 전 `.env`는 `~/mindmate-backups/before-personal-tts-*/env`에 보존했다. PC가 켜져 있고 CosyVoice 서버가 실행 중이어야 개인 음성을 사용할 수 있다. 연결 도우미가 GPU 서버를 자동 시작하지는 않는다.

## 2026-10-28 Raspberry Pi 실기기 배포 완료

- `JHJ`에 로컬 제품 변경(화면/터치, 한국어 숫자, PC 음성 비교, 미래 일정, mini 저장)과 Pi 통합 설치를 반영했다. 실행 코드 커밋 `1f5ceb4`, 실기기 보완 `beca04e`. 연구 원문·데이터셋·모델·키·하드웨어 CAD는 새 커밋에 포함하지 않았다.
- `raspberry_pi/setup.sh`: 설치 → 기존 설정 보존/누락 설정 입력 → 오디오·모델·사용자 GET 인증 → 자동실행·즉시 음성 시작. `update.sh`: JHJ fast-forward 및 재설치. 수정된 추적 파일이 있으면 중단한다. cone sparse-checkout은 디렉터리 단위로 정정했다.
- Pi 전용 `settings/assistant_profile.pi.local.json`을 우선 읽는다. 기존 `.env`, 사용자/키/서버/Realtime 모델, Python 3.12.10 가상환경, 호출어 모델을 유지했다. sherpa-onnx 1.13.2. 새 환경은 64비트 OS와 Python 3.11 이상 필요.
- 실제 Pi: Debian 13 aarch64, labwc, DSI-2 90도 가로 화면. 옛 file:// 키오스크를 HTTP/WebSocket 화면으로 교체했고 기존 터치 설정은 보존했다. 실행 상태는 study/realtime_audio/idle, HTTP 200, 서비스 active·자동 재시작 0. 부팅 자동로그인·user 서비스 enable·linger·labwc autostart 확인. 전원 재부팅과 실제 발화/스피커 청취는 아직 별도 확인이 필요하다.
- 기존 기억 서버 사용자 인증과 `/health/memory`의 mini/medium/100000 확인. schema 실행·extract-all·memory-pack 재구축·테스트 대화 저장·유료 API 생성은 이번 설치 점검에서 수행하지 않았다. idle 캐릭터 전환 cooking→study 왕복 확인.
- 실기기에서 Chromium의 HTTP 연결 재사용 오류를 발견해 응답에 Connection: close를 명시했다. 호출어 큐 대기에는 시간 제한을 넣어 서비스 종료 시 executor가 남지 않도록 했다. 최종 서비스 재시작 0.21초, 약 3초 후 idle 복귀. 이후 로그에서 기존 연결 오류 재발 없음.
- 검증: 최종 커밋을 별도 폴더에 export한 깨끗한 소스에서 64개 테스트 중 59 통과/선택 DB 5 건너뜀. 셸 구문, 새 설치/반복 설정, 실제 Pi `update.sh`, 인증 유지, 마이크/스피커 설정 호환성, 화면 1280×720 캡처 확인. 기록은 로컬 `outputs/pi-release-final-tests.txt`, `outputs/pi-deployment-screen.png`.
- 비공개 GitHub 인증이 없던 Pi에는 저장소 한정 읽기 전용 deploy key `MindMate Pi (readonly, 2026-10-28)`를 등록했다. 개인키는 Pi `~/.ssh/mindmate_github`에만 있으며 core.sshCommand와 공식 GitHub host key 파일을 사용한다. origin은 SSH URL. PC GitHub 토큰은 Pi에 복사하지 않았다.
- Pi 복구 자료: `~/mindmate-backups/before-deploy-20261028-162745/`에 이전 .env·Pi 프로필·labwc 자동실행·옛 화면 시작 스크립트·원래 Git HEAD. 개인 설정 백업은 권한 600. 이후 자동실행 재등록도 기존 파일을 백업한다.
- 다음 업데이트: Pi의 `~/mindmate`에서 `bash raspberry_pi/update.sh`. 대화를 종료하고 대기 화면에서 실행한다. 실제 장치에서 user journal이 비어 있으면 `sudo journalctl _SYSTEMD_USER_UNIT=mindmate-voice.service -n 60 --no-pager`로 확인한다.

## 2026-10-28 기억 저장 mini 운영 전환 완료

- 사용자 요청으로 일반 세션 추출·갱신을 `gpt-5.4-mini-2026-03-17`/medium/출력상한100000으로 전환. 실행 중 8000 서버 `/health/memory`에서 확인. P1 유지, P5 미적용. 운영 정책에 맞춘 mini v4 프롬프트 사용, 실험 원본 불변.
- 갱신 실패 시 ADD 폴백 대신 저장 트랜잭션 rollback, 원문 유지. source/JSON/필드/대상 ID 검증. 클라이언트 추출 대기만900초. 일반조회10초. 기존 데이터 재추출·캐시 전체 재구축 없음.
- 93개 테스트(85 통과/선택DB8 skip), 별도 격리 PostgreSQL 미래 일정18검사 모두 통과. 운영6개테이블 전후 해시 동일. 실제 mini3호출 통과, 응답 재사용 격리 DB 저장/팩/실패 rollback 확인. 기록 `outputs/mini-production-migration-20261028/`. 유지보수 추출·reflection은5.5 유지.
- 자세한 설정·검증 한계·복구는 기존 기억 시스템 구조와 작업 인계의 10월28일 운영 변경 절 참조. 추가 실험 자동 실행 불필요.


## 2026-10-28 최종 완료 보고서 저장

- P1/P3/P5 모두 정상 완료. mini 자동 최종19/13/17, Codex 답변 근거 검토 반영20/14/18(각24문항). 기존5.5 사용자 승인 포함21/16/18 유지. mini checkpoint54/51/57 각66문항. 검토 보정은 outputs/longmind-mini-report-20261028/mini_final_review.json, 자동 원본 불변.
- 기존 DOCX를 5.5/mini 저장 모델 비교로 갱신 완료: docs/기억/2026-10-19_LongMindMemEval_실험설계와원문정답.docx. 원본 백업 outputs/longmind-mini-report-20261028/original-before-mini.docx. 사건·질문·원문 부록은 그대로 보존. 56페이지 Word PDF 및 packaged rasterizer 이미지 확인. 비교 수치 comparison_final.json. 정상운영비 mini P1$0.50560951/P3$0.44541408/P5$0.31660110; 실패비$0.04682235 별도. 전체mini 실제API$9.79388854는 평가비와실패비 포함, 가상시작비 제외.
- P3 날짜 필드로 인한 parked와 reader 오답 사례, mini 출력한도100000 변경 및 초기10k 성공결과재사용 조건 명시. 자동·검토점수 분리. heartbeat mini PAUSED로 완료 종료. 모델/API 추가 호출 불필요.

## 2026-10-28 최우선 이어할 작업 P5 결과 검토와 DOCX 완료

- 사용자 최신 요청: P3~P5 전부 끝내고 보고서 즉시 작성. P3 완료 자동 checkpoint51/66 final13/24. P5 PID2808 숨김 실행 시작, 아직 완료 확인 전. P3가 저점수 경보 기준 6/24 이하는 아니므로 P5 진행. 현재 출력 한도 100000 유지.
- Codex 기본 100% 소진/ordinaryUsageAllowed=false. 이번 마무리 작업 계정 잔액321.604375→313.575650으로 8.028725 감소 확인. 사용자 추가 크레딧 최대10을 지키기 위해 여기서 Codex 작업 대기. P5 API 프로세스는 계속 실행. heartbeat mini ACTIVE, 기본 복구 후 완료 결과를 재호출하지 말고 아래 문서 작업 수행.
- 문서 스킬 읽었음. 기존 DOCX 원본 56쪽. LibreOffice 없음으로 공식 render_docx.py 실패 확인. 설치된 Word의 읽기전용 COM PDF export는 성공. `outputs/longmind-mini-report-20261028/render_word.ps1`, `render_with_word_pdf.py` 준비. 후자는 Word PDF를 convert_to_pdf 대체 함수로 사용하고 패키지 render_docx의 rasterize로 페이지 PNG 생성한다. bundled Python/Node 사용.
- 보고서 빌더 준비: `outputs/longmind-mini-report-20261028/build_report.py`. **아직 실행하지 않았고 DOCX 수정 안 됨.** 기존 A/B/C 사건·정답·원문 부록을 보존, front 모델설정표 수정, 4o/Qwen 저장 비교 제거, 앞쪽 결과 요약 및 D/E/F 비용·토큰·검토 부록 새로 작성. 기존 문서 원본 백업을 빌더가 만들며 원본 JSON은 변경하지 않는다. 대상 `docs/기억/2026-10-19_LongMindMemEval_실험설계와원문정답.docx`.
- 먼저 P5 완료/오류/낮은점수 확인. 정상 완료면 P5 최종24문항 답변과 gold를 읽어 검토하고 `mini_final_review.json`의 P5 변경 목록 추가. P1 자동19→검토20: Q057 정확금액 미상 +1, Q082 메뉴명 미상 +1, Q090 알릴 일정 존재 조건 누락 -1. P3 자동13→검토14: Q057 +1. 자동점수는 원본 유지, 기존5.5 사용자 승인21/24 유지. Q092는 저장+원문비용만 언급하여 전체 시작프롬프트 범위가 불명확한 원래 오답을 유지했음; 재검토 시 근거를 명확히 남길 것. P1 라멘Q055는 정답 유지. 이 검토는 Codex 직접 검토이며 검토자 모델명을 임의로 GPT6Astra라 단정하지 말 것.
- P3 원인 근거: 최종 pack fact_trace memory_id37에 발표29일 정확히 저장됐으나 task.event_time=2026-10-15여서 10/18 과거 task 제외 정책으로 parked. Q051/Q052 미전달. P3 Q081은 팩에 핵심부터 짧게 선호가 남았는데 reader가 발표 구성 순서로 오답. 빌더에 이 두 원인 추가함.
- 첫 DOCX authoring 직전에 documents/container_tools/mark_artifact_operation_started.mjs --operation-kind edit --expected-output-count 1 --output-format docx 를 bundled Node로 **한 번 실행 필요(아직 안 함)**. 그 다음 bundled Python으로 build_report.py. 저장 후 Word PDF export, packaged rasterizer fallback, 페이지 이미지 시각검증. 원문부록 보존 자동 assert와 comparison_final.json 출력 있음. 수정한 쪽은 모두 확인하고 전체 페이지 배치도 검수.
- 결과 채팅에 5.5/mini P1/P3/P5 자동 및 검토정답, 정상운영비(정상저장+시작추정), 실패분 별도, 평가비와실제API총비용, 토큰합계 표시. miniP1 실패입력4849+출력10000 및$0.04682235를 정상운영에서 제외하고 실제지출에는 포함. 4o는 reader/judge 이력과 고정 합성원문에만 유지.
- DOCX 완성·채팅보고까지 끝낸 뒤 heartbeat mini PAUSED. 제작 전에 모니터 중복 실행이나 새 유료실험을 만들지 말 것.

## 2026-10-28 P1 완료·P3 시작

- mini P1 10세션 완료. 잠정 자동 채점 중간 54/66, 세션내 5/5, 최종 19/24. 수동 검토 전. 실제 저장·임베딩 $0.50473186(이전 실패 $0.04682235 포함), 시작 입력 추정 $0.0477, 평가 $3.30436750. 실제 API 합계 $3.80909936. S04 재추출은 출력 8,570/추론 6,952로 성공; 한도 증가만의 효과로 단정하지 않는다.
- 기본 사용량 39%/주간47%, 크레딧321.604375 확인 후 컨트롤러로 P3 시작(PID20112). P5 대기. source lock·100,000 한도 유지.

## 2026-10-28 mini 출력 100,000 한도로 P1 재개

- 사용자가 출력 한도 100,000으로 변경 후 재개 승인. runner에 runtime override와 관측된 P1 S04 length 실패만 허용하는 단회 복구 추가. S01~S03 DB commit 및 완료 질답 재사용, S04 실패 지출은 유지. 프롬프트·medium 추론·데이터 변경 없음. 이후 P1 및 P3/P5는 100,000, 기존 S01~S03과 GPT-5.5는 10,000이었음을 보고서에 명시해야 한다.
- 검사 32개 통과/선택 DB 3개 건너뜀. 세 조건 격리 DB fixture 통과·운영 데이터 동일. 복사본/모의 DB 복구에서 S04 추출만 100,000으로 재호출 확인. 새 준비 설정 `data/longmindmemeval/runtime/ready-mini-v4-output100k-20261028.json`. 이전 결과·코드·config 백업 `outputs/longmind-mini-supervision-20261027/before-output100k-20261028`.
- 컨트롤러 `--launch-next --recover-output-limit` 실행, PID 2096. 실제 journal의 S04 새 요청 `output_limit=100000` 확인. P1 running / P3·P5 pending. heartbeat `mini` ACTIVE 180분 간격, 기본 한도 여유에서 다음 조건만 시작. 추가 자동 재시도 금지, 최종 24문항 중 6개 이하 경보 시 다음 조건 중단. 보고서 교체·채팅 비용/정답 비교까지 수행 후 자동화 종료하도록 설정.

## 2026-10-28 mini 본 실험 중단 — S04 추출 출력 한도

- P1은 S01~S03 저장 완료 후 S04 추출에서 `finish_reason=length`로 실패. 출력 한도 10,000토큰 전부 추론에 사용되어 가시 출력 0토큰. 최종 정답률은 산출되지 않았으므로 0점으로 취급하지 않는다. P3/P5 미시작, heartbeat `mini` PAUSED, 유료 재시도 없음.
- 기록된 실제 API 비용 총 $0.50214663: 저장·임베딩 $0.18680413 + 답변·채점 $0.31534250. 실패 호출 비용 포함, 세션 시작 추정 비용 미포함. `outputs/longmind-mini-supervision-20261027/failure_diagnosis_20261028.json` 참조.
- 사용자 요청: 정상 완료·검토 후 보고서 저장 모델 비교의 기존 4o를 mini로 교체하고 5.5/mini 정답 수·토큰·비용을 채팅에도 보고. reader/judge의 실제 4o 이력은 유지. mini 3/24 대 5.5 21/24처럼 터무니없는 결과는 다음 조건을 중단하고 원인 보고. 원본 실험 로그 보존. 현재 불완전 결과로 보고서 비교표를 교체하지 않는다.

## 2026-10-28 mini 본 실험 시작·한도 기반 자동 후속 진행

- 사용자 재개 요청 후 Codex 기본 한도 0% 사용/주간 35% 확인, 읽기 전용 preflight와 동결 소스 검증 통과. `outputs/mini_experiment_controller_20261027.py --launch-next`로 M1-P1을 숨김 백그라운드 시작(PID 12472). P3/P5는 대기. 초기 journal의 실제 유료 호출 진행·오류 없음 확인. 결과: `outputs/longmind-mini-v4-live-20261027`.
- 기존 heartbeat `mini` ACTIVE, 180분 간격. 기본 5시간/주간 사용률 중 하나가 90% 초과하거나 ordinaryUsageAllowed=false이면 새 조건을 시작하지 않는다. 실행 중인 API 프로세스는 완료까지 두고 다음 조건 경계에서 대기한다. 복구 후 미완료 다음 조건만 시작. 추가 Codex 크레딧 10 허용 요청이지만 강제 청구 차단은 불가능하므로 의도적으로 추가 크레딧을 쓰지 않는 보수적 운영. 완료 조건 재실행·실패 자동 재시도 금지.

## 2026-10-27 mini v4 단독 본 실험 실행 준비 완료

- 사용자 요청: 저장 모델은 5.4 mini만. 10세션·P1/P3/P5 세 조건, reader/judge는 기존 4o 유지. 추출 v4+조정 갱신 프롬프트를 실행기에 연결하고 모델 입력/문맥 제한 272K/400K 등록. 5.5·5.1·Qwen 저장 조건 제외, Ollama 불필요.
- `data/longmindmemeval/mini-v4-20261027` 새 불변 프로토콜과 dataset_id 등록. 원문·정답·일정은 v3와 동일. 운영 데이터 전후 해시 동일. 준비 설정 `data/longmindmemeval/runtime/ready-mini-v4-20261027.json`.
- 관련 검사 30개 통과/선택적 DB 3개 건너뜀. 별도로 실제 격리 DB에서 P1/P3/P5 전체 fixture 통과, 스키마 rollback 확인. 유료 호출 0회. `outputs/longmind-mini-v4-dry-20261027-final`, `outputs/longmind-mini-full-preparation-20261027/final_verification.json`.
- [실행 명령·조건·비용](docs/기억/2026-10-27_GPT54mini_본실험실행준비.md). 본 실험은 미시작. 캐시 할인 없는 과거 사용량 재가격 시나리오 약 $16.07~16.89(대부분 4o 평가 연구비), 상한 아님. 이전 8회 예비 계획을 다시 실행하지 않는다.

## 2026-10-27 mini 마지막 집중 예비 실험 완료

- 사용자 요청으로 한 라운드만 실행: 합성 대화 추출 각 1회 + 고정 사실/후보 갱신 각 5회, 총 12호출. 5.5 기본 프롬프트와 mini v3+기존 조정 갱신 비교. 기본 갱신 양쪽 4/4, R5 복합 행 손실은 공통 구조 한계. 신규 환산 비용 $0.181910. DB·팩·최종 답변 미실행.
- mini의 비교 선호 recent_meal 결합·발표일 future_tasks 누락을 추출 v4에서 보완, 추가 예비 호출 없이 최종 후보 해시 고정. [보고서](docs/기억/2026-10-27_GPT54mini_마지막예비실험과최종후보.md), `docs/기억/프롬프트초안_2026-10-27/final_candidate_manifest.json`. v4 효과 미검증. 본 실험 연결·격리 DB 점검 필요. 아래 8회 v2/v3 계획은 실행하지 않고 이번 집중 실험으로 대체, 자동 재실행 금지.

## 2026-10-27 GPT-5.4 mini v3 예비 실험 준비 완료

- 두 규칙(후속 작업 facts 포함, 요약 조건 보존)만 보완하고 v3를 별도 보존했다. S01+새 검증 대화 3개에 v2/v3를 각각 적용하는 8회 추출 실행기와 입력·평가 기준·해시 고정 완료. 기본 실행은 오프라인, `--execute`만 유료 호출. 최대 출력 가정 계획액 약 $0.382. [준비 문서](docs/기억/2026-10-27_GPT54mini_v3_실험준비.md). API·DB 미접근, 운영 미적용. 10세션 P1/P3/P5 전체 실행 준비와 구분한다.

## 2026-10-27 GPT-5.4 mini 추출 프롬프트 v2 초안

- **후속 S01 실행 완료:** 사용자 재비교 요청으로 v2 mini만 1회 호출했다. 입력 4,677 + 출력 6,423(추론 4,540 포함), $0.03241125, 41.42초, facts 10/future_tasks 2. 기존 5.5 대비 추출 비용 67.6% 감소. 발표일·발표 근거 선호·기억 처리 흐름 복구, 다음 작업은 future_tasks에만 있어 팩 경로 차이 잔존. [재비교 보고서](docs/기억/2026-10-27_첫세션_GPT54mini_v2재비교.md). 프롬프트 추가 수정 없음. DB·갱신·팩·질의응답 미실행. 아래 미실행 표기는 초안 작성 당시 상태다.

- S01에서 관찰한 누락·요약 과압축·일정 facts 누락을 대상으로 추출 계약을 재구성했다. [설계와 검증 계획](docs/기억/2026-10-27_GPT54mini_추출프롬프트v2_개선안.md), `docs/기억/프롬프트초안_2026-10-27/gpt54mini_extraction_v2.txt` 참조. v1과 원 결과 보존. API 미실행, DB·운영 코드 변경 없음. 효과는 미검증이며 S01 재사용은 개발·회귀 비교다.

## 2026-10-26 기억 저장 모델 추가 실험 계획

- **S01 추출 비교 완료:** 사용자 요청으로 5.5의 기존 첫 세션 추출 기록을 재사용하고, 5.1/5.4 mini 조정 프롬프트를 각 1회 실제 호출했다. 추출 비용 $0.10012(기존)/$0.06646625/$0.02230350, 신규 환산 지출 $0.08876975. facts 11/11/6개. mini는 일부 내용 및 facts의 발표일 누락, future_tasks에는 날짜 존재. source_turn_index 누락은 기존 어댑터가 재계산하므로 저장 실패로 단정하지 않음. DB·임베딩·갱신·질의응답 호출 없음. [첫 세션 결과](docs/기억/2026-10-26_첫세션추출비교_GPT55_GPT51_GPT54mini.md), `outputs/longmind-s01-prompt-probe-20261026` 참조. 본 실험 미실행.

- GPT-5.1·GPT-5.4 mini의 추출·갱신 프롬프트 초안과 기존/조정 프롬프트 비교 계획을 작성했다. [계획 문서](docs/기억/2026-10-26_GPT51_GPT54mini_프롬프트재정립과추가실험계획.md), `docs/기억/프롬프트초안_2026-10-26` 참조. 두 모델 모두 medium에서 시작하는 제안이며 실행기 연결·독립 개발 자료 검증·API 실행은 아직 하지 않았다. 운영 코드·DB 변경 없음.
- 앞선 직접 검토의 Q055 감점은 사용자와 논의 후 기존 의미 기준을 유지하기로 했다. GPT-5.5 P1 최종 합의 점수는 **21/24**이며, 아래의 20점 검토안은 합의 점수를 대체하지 않는다. 추가 실험 전 같은 의미의 답에 동일 판정을 적용하도록 문항 기준을 고정한다.

## 2026-10-25 LongMindMemEval 크레딧 충전 후 재개

- **직접 재검토안:** 사용자 요청으로 Qwen 제외 6조건의 최종 24문항 × 6 = 144개 답변을 Codex가 원문·정답표와 대조했다. 제안 점수는 M1 P1/P3/P5 = 20/16/19, M2 = 12/10/4. Q055 부분정답·Q088 미정 상태 회상 등 경계 해석을 명시했으며 원 자동 점수 및 앞서 사용자 승인한 M1-P1 21점은 덮어쓰지 않았다. 중간 66문항은 이번에 전체 재검토하지 않음. 추가 API/DB 접근 없음. [직접 검토 보고서](docs/기억/2026-10-25_LongMindMemEval_최종답변직접재검토.md)와 `outputs/longmind-live-20261025-02/codex-final-review-20261025` 참조. 독립 사람 채점 또는 블라인드 검토로 표현하지 않는다.

- **후속 보정·검색 실험:** 사용자 승인으로 M1-P1 Q085 및 동일 답변 재사용 Q069를 정답 처리해 최종 21/24, 공통 55/66으로 보정했다. 원 자동 점수와 DOCX 부록 E/F는 당시 기록으로 보존하며 최신 보정은 `outputs/longmind-live-20261025-02/adjudication.json` 및 `comparison.adjudicated.csv`에 있다. Qwen은 주 비교에서 제외한다. 남은 최종 오답 3개에 실제 function calling+격리 DB 검색을 실행했다. Q058/Q086은 실패, Q092는 내용상 복구됐으나 자동 채점은 0으로 남아 별도 검토 표시. 추가 API 환산액 $0.13133888. 상세: `outputs/longmind-live-20261025-02/P1-wrong-only-recall-probe/검색재실험_결과.md`. 운영 코드·DB 변경 없음.

- **최신 상태:** 2026-10-25 LongMindMemEval 9/9조건 실제 실행 완료. 본 실행 확인 API 환산액 $29.0009, 충전 이후 증가 $25.4010. 운영 데이터 전후 해시 동일. 자동 점수는 수동 확정 전 잠정값이며, Qwen 출처 형식 준수와 일정 필터 영향을 따로 해석한다. 결과는 outputs/longmind-live-20261025-02 및 기존 실험 DOCX 부록 E/F.

- **과거 중단: API 크레딧 소진(429 / credit_balance_exhausted).** 당시 GPT-5.5 P1의 9회차 저장까지 완료, 10회차 평가 중 중단. 완전 완료 0개였음. 운영 데이터 전후 해시 동일. 당시 확인된 전체 API 비용 약 4.0053달러와 미확정 요청 1건. 당시 부분 결과는 outputs/longmind-live-20261025-02/interruption-summary.json. 이후 명시적 복구 완료.

- 사용자가 실제 실행과 계속 진행을 요청했다. 준비 모의 실행 후 첫 실실행의 채점 근거 누락을 발견해 중단했고, 정답 데이터는 유지한 채 채점기에 평가 시점까지의 원문을 제공하도록 보정했다. 답변 모델의 검색 금지·팩과 미정리 원문 입력은 동일하다.
- 채점 근거 보정 후 25개, 부가 라벨 복구 후 관련 검사 27개 통과. Q016 라벨 검증 중단은 기존 4회 저장과 이미 받은 응답을 재사용해 추가 호출 없이 복구했다. 준비 해시를 갱신한 새 실행은 `outputs/longmind-live-20261025-02`다. 이전 `-01` 결과는 순위에서 제외하고 비용과 중단 기록을 보존했다.
- 자세한 상태와 제한은 기존 [기억 인계 문서](docs/기억/2026-09-21_기억시스템연구_구조와작업인계.md) 10절을 확인한다. 운영 사용자 원문·기억은 수정하지 않는다.

## 2026-09-27 미래 일정 저장

- `future_tasks` 테이블을 추가했다. 세션 종료/캐릭터 전환 뒤 기존 `/extract`의 LLM 1회 호출로 facts와 미래 일정을 함께 추출하고 별도로 저장한다. 장기기억 저장 정책은 유지한다.
- 날짜·시·분·시간대, 시간 명시 수준, 원문 구절/턴/세션, pending 상태를 보존한다. 시각 미정은 `needs_clarification=true`, `scheduled_at=null`로 남긴다. 과거 시각/잘못된 시간/assistant 출처는 검증에서 제외한다.
- `GET /users/{user_id}/future-tasks`와 기존 `list_tasks` 도구를 연결했다. 기존 facts 할 일 결과도 유지하고 future_tasks를 추가 반환한다. 신규 함수 정의를 받으려면 음성 클라이언트를 다시 실행한다.
- 기존 실행 서버의 자동 reload로 마이그레이션과 API가 반영됐다. 로컬 DB 테이블 존재 및 로컬/기존 외부 주소의 사용자 인증 조회 200 확인. 운영 원문 재추출·테스트 일정 삽입은 하지 않았다.
- 검증: 전체 49개 테스트(격리 PostgreSQL 5개 포함), 실제 모델에 합성 대화 1건을 보내 날짜·분·모호한 시각·AI 제안/과거 제외 확인. 테스트 DB 스키마와 데이터는 rollback했다.
- 범위: 저장·조회까지. 즉시 저장 함수/실제 알람 실행/반복 일정/세션 간 수정·취소·의미 중복 정리는 후속 작업이다. 같은 세션·출처·시각의 재추출은 중복 행을 만들지 않는다. extract-all은 future_tasks에 영향을 주지 않는다.

## 2026-09-27 CosyVoice 숫자 발음

- 사용자 보고: `2026년`을 영어 숫자로 읽음. 설치된 공식 CosyVoice `frontend.py`의 비중국어 경로에서 영어 숫자 변환(`spell_out_number`)을 호출하는 코드를 확인했다.
- `src/korean_numbers.py`와 `spoken_response.py`: 외부 TTS에 보내기 전에 일반 숫자를 한국어 발음으로 변환하고, 모델에도 문맥에 맞는 한글 숫자 출력을 지시한다. 예: `2026년 → 이천이십육년`, `3개 → 세개`, `30분 → 삼십분`.
- 소수·금액·일반 수량·월 예외(유월/시월)를 처리한다. 문장 첫 소수를 번호 목록으로 오인하던 정리 규칙도 수정했다. 식별자·버전은 유지하며 분수·주소 등 복잡한 표기는 LLM의 한글 표현에 의존한다.
- Realtime 직접 음성과 DB 원문 저장 경로는 변경하지 않았다. 적용하려면 음성 클라이언트를 종료하고 비교 메뉴의 2번으로 다시 실행한다. CosyVoice 서버 재시작은 필요 없다.
- 검증: 전체 오프라인 테스트 31개 통과. 실제 로컬 TTS 서버에 `올해는 이천이십육년입니다`를 보내 WAV 생성까지 확인했다. 발음 청취 판단은 사용자 확인용 샘플로 제공했다.

## 2026-09-27 PC 음성 비교 실행기

- `compare_voice.cmd`: 1=Realtime 음성, 2=Realtime + CosyVoice 메뉴. 모드별 바로 실행 파일도 제공한다.
- `tools/compare_voice.py`: 기존 `.env`의 기억 서버·사용자·키·캐릭터를 유지한다. 자식 프로세스에 PC 프로필·출력 모드·화면 활성화만 지정하며 `.env`는 수정하지 않는다.
- 준비 확인은 사용자 GET 인증과 오디오/모델 점검만 수행한다. DB 인증 실패 시 실행하지 않는다. schema·extract-all·memory-pack 생성은 준비 검사에 포함하지 않는다.
- CosyVoice 준비 상태를 확인하고 필요 시 기존 로컬 WSL 서버 스크립트를 실행한다. 기존 서버는 재사용한다. 합성 서버는 메뉴 종료 후에도 유지한다.
- 실행 확인: 기존 원격 기억 서버 사용자 인증 성공, 로컬 CosyVoice ready, USB 마이크·기본 헤드폰과 호출어 모델 확인. 실제 발화 비교와 지연 측정은 사용자 대기.
- 오프라인 회귀 테스트는 기존 20개 + 비교 실행기 4개다.

## 2026-09-27 Pi 화면·음성 연결

- `src/ui_bridge.py`: loopback 8766에서 화면 HTTP + WebSocket 제공. Pi 기본 활성화, PC는 `MINDMATE_UI_ENABLED=true`로 활성화.
- 화면의 대기·연결·듣기·응답 준비·말하기·저장 상태를 실제 음성 이벤트와 출력 버퍼에 연결했다. 연결 단절 안내·재연결·서버 상태 복원도 구현했다.
- 대기 중 터치는 다음 세션의 캐릭터만 바꾼다. 대화 중 터치는 재생을 멈추고 이전 캐릭터로 저장한 뒤 새 memory-pack으로 전환한다. 터치 전환은 이전 대화 텍스트를 재전송하지 않는다. 음성 도구 전환은 기존 이어가기 동작을 유지한다.
- 서비스의 닫힌 표준입력 때문에 대화가 종료되던 문제를 수정했다. 터미널 입력은 프로세스당 하나의 선택적 daemon reader로 처리하고 `/sleep`, `/exit`를 지원한다.
- Realtime 연결 종료 시 세션 원문을 반환해 기존 저장 경로로 전달한다. 기억 추출 실패의 재시도 큐는 여전히 미구현이다.
- Chromium은 HTTP 화면이 준비될 때까지 기다린다. 새 자동실행 설치 시 활성화된 이전 시스템 서비스는 중지·비활성화한다.
- 검증: 오프라인 테스트 20개, 브라우저 캐릭터 전환·새로고침·연결 단절/복구·800×480 배치. Pi 실기기, 실제 음성 API·GPU 합성·운영 DB는 미검증.
- 재현: `python tools/preview_kiosk.py` → `http://127.0.0.1:8766/`. 실제 음성 실행 전 미리보기 프로세스를 종료한다.

아래는 이전 연구·구현 상태를 포함한 인계다.

기억 관련 작업은 [기억 시스템 구조와 작업 인계](docs/기억/2026-09-21_기억시스템연구_구조와작업인계.md)를 먼저 읽는다. 구현 흐름·코드 위치·현재 한계·다음 작업의 완료 기준은 이 문서 한 곳에서 관리한다.
2026-09-21에는 코드 정적 검토와 문서 정리만 수행했다. 아래 실행 기능은 2026-09-12 상태이며, 이번에 운영 DB·하드웨어를 재검증하지 않았다.

## 구현

- 기억 서버: FastAPI + PostgreSQL/pgvector. 원문 → fact → 정책 → 캐릭터별 섹션 → memory-pack.
- 클라이언트: memory-pack, sessions/extract, recall-detail 엔드포인트 연결.
- 음성: Realtime 직접 출력 / CosyVoice HTTP PCM 출력 선택, 중단 및 짧은 발화 처리.
- CosyVoice: FunAudioLLM/Fun-CosyVoice3-0.5B-2512, WSL2/Linux NVIDIA GPU 런타임.
- Pi 디스플레이: 캐릭터 UI·음성 상태·터치 전환·자동실행 코드 구현. 실제 Pi 통합 검증은 후속 작업.
- 웨이크워드: sherpa 기본, porcupine 선택. openWakeWord 학습 도구는 개인 저장소 legacy로 이동.

## 우선 작업

1. 실제 한국어 음성 품질·첫 출력 지연·중단 응답을 측정한다.
2. 사용자 선호 음성과 캐릭터 역할을 분리하는 설정을 설계한다.
3. 선제 대화에 필요한 장기 선호·최근 맥락·만료되는 거절 상태를 연결한다.
4. 고정 규칙 / 상황 인식 / 상황 인식+기억 조건을 비교한다.

6월의 기억 평가는 제한된 자체 실험이다. 과거 자료의 T3와 T3R 표기를 구분하고, 전체 벤치마크 정확도로 일반화하지 않는다.
현재 기본 음성 경로는 전체 응답 텍스트를 받은 뒤 TTS를 호출하므로, 모델 자체 스트리밍 지원과 전체 대화 지연을 구분한다.

## 작업 기준

현재 실행·API 안내는 [README](README.md), [프로젝트 운영 안내](docs/전체발표/2026-09-21_프로젝트운영_서버와저장소안내.md), server/main.py를 기준으로 확인한다.
연구·발표 자료는 [docs 목차](docs/README.md)의 기억/목소리/전체발표로 분류했다. 과거 작업 노트와 생성 스크립트는 mindmate-lab/docs/history에 남겼으며 현재 구현 명세로 사용하지 않는다.
모델·참조 음성·개인 설정은 로컬 파일이다. 새 환경에서는 다운로드 및 참조 음성 설정을 먼저 진행한다.
