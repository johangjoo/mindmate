# MindMate

MindMate는 혼자 생활하는 사용자가 음성으로 대화하고, 이전 이야기와 생활 일정을 이어갈 수 있도록 만든 대화 로봇 프로젝트입니다. PC 서버, Raspberry Pi 또는 노트북 클라이언트, 외부 음성 대화 API를 연결합니다.

## 필요한 기능과 구현

| 사용 상황 | 구현 |
|---|---|
| 새 대화마다 이전 이야기를 다시 설명해야 함 | 사용자별 기억을 서버에 저장하고 다음 대화에 필요한 내용을 조회합니다. 모델에 대화를 재학습하는 방식은 아닙니다. |
| 대화에서 말한 약속이 변경되거나 취소됨 | 저장한 대화가 끝나면 일정을 별도로 처리하고 현재 일정 목록으로 답합니다. 일반 기억은 사용자별 5세션 단위로 정리합니다. |
| 알림 시각이어도 사용자가 대화하기 어려울 수 있음 | 일정·허용 시간·사람 감지·장면 판단으로 먼저 말할 조건을 확인합니다. JHJ 연속 판정과 YSI 점수 판정을 비교할 수 있습니다. |
| 사용할 목소리를 직접 선택하고 싶음 | 기본 음성, 설명으로 생성한 Live 음성, CosyVoice·Qwen의 개인 음성을 제공합니다. 장치별 지원 범위는 아래와 같습니다. |
| 말하는 중간에 즉시 멈춰야 함 | 손바닥 STOP과 화면 조작으로 출력을 중단합니다. Realtime은 듣기를 이어가고, 노트북 Live는 해당 대화를 종료합니다. |

음성 API의 대화 세션만으로는 이 서비스의 사용자별 기억·일정·수정·삭제 정책이 유지되지 않습니다. 이를 위해 기억 서버와 조회 도구를 직접 구현했습니다. 개인 음성과 먼저 말하기는 사용 흐름을 위한 기능이며, 외로움 감소나 정서적 효과를 입증한 사용자 연구 결과는 아닙니다.

## 구성

| 위치 | 역할 |
|---|---|
| `server/` | FastAPI 인증, 기억·일정·알림 API, PostgreSQL + pgvector, 음성·VLM 중계 |
| `src/`, `pc_test_app/` | 루트 PC 음성 엔진과 시험 앱 |
| `raspberry_pi/` | Pi의 마이크·스피커·센서·화면 및 자동 실행 |
| `notebook/` | 최신 노트북 시험 앱과 VLM worker를 포함한 독립 실행 루트 |
| `tts_experiments/cosyvoice3/` | PC GPU에서 실행하는 CosyVoice·Qwen TTS 서버 |
| `proactive/`, `gesture/` | 대화 시작 조건, 장면 판단, 손바닥 STOP |
| `settings/`, `tools/` | 설정 예시, 설치·실행·점검 도구 |
| `tests/`, `docs/` | 기능 검사와 구조·운영 문서 |

PC는 API·DB·TTS를, 노트북은 시험 앱과 VLM을, Pi는 사용자 입출력을 담당하는 구성이 기준입니다. 루트 PC/Pi와 `notebook/`은 각각의 환경과 설정을 사용하며 두 클라이언트 모두 서버가 필요합니다. 모바일 앱은 같은 API를 사용하는 별도 저장소에서 관리합니다.

실시간 대화에는 외부 API가, 개인 TTS·VLM에는 별도 모델과 GPU 환경이 필요합니다. 이 저장소만으로 서버 없이 동작하거나 완전 오프라인으로 실행되지는 않습니다.

## 대화 모델과 음성

| 클라이언트 | 대화 모델 | 출력 |
|---|---|---|
| 루트 PC | Realtime 2.1 | Realtime 음성 또는 외부 TTS |
| Pi | Realtime 2.1 | 계정에서 선택한 Realtime 음성 또는 Qwen 1.7B 외부 TTS |
| 최신 노트북 수동 대화 | Realtime 2.1 | 기본 10종 또는 기존 개인 TTS |
| 최신 노트북 수동 대화 | Live 1.1 | 기본 38종, 설명으로 생성한 음성, 기존 개인 TTS |

외부 TTS는 CosyVoice3와 Qwen3-TTS Base 0.6B·1.7B를 지원합니다. CosyVoice는 기존 학습 모델·화자 프로필을 사용하고 새로 등록한 참조 음성은 Qwen 경로에서 사용합니다. 노트북의 모델별 음성 선택은 모바일·Pi의 공용 선택과 분리합니다. 노트북 자동 알림은 Realtime을 사용합니다.

Live는 PC 인증 중계를 통해 연결하고 도구 판단에 별도 `gpt-6-luna` 백엔드를 사용하므로 각각 API 사용 비용이 발생합니다. 설명 음성은 명시적으로 생성 요청한 뒤 직접 선택합니다. Live 외부 TTS는 전사를 문장 단위로 다시 합성하므로 자체 음성보다 지연이 추가될 수 있습니다.

## 실행 준비

Python 3.12.10을 기준으로 합니다. 저장소 루트에서 새 Python 환경과 설정 파일을 준비합니다.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

1. [.env.example](.env.example)을 따라 서버 주소·사용자 인증과 필요한 API 설정을 입력합니다. 실제 키와 기기별 설정은 Git에 넣지 않습니다.
2. PC 서버를 직접 운영하면 [서버 안내](server/README.md)에 따라 PostgreSQL + pgvector와 스키마를 준비합니다. 기존 서버를 이용하는 클라이언트에서 DB를 초기화하지 않습니다.
3. 외부 TTS는 [CosyVoice·Qwen 안내](tts_experiments/cosyvoice3/README.md)에 따라 GPU 환경·가중치·참조 음성을 준비합니다. VLM과 STOP 카메라도 별도 환경이 필요합니다.
4. 서비스 설정을 마친 Windows PC 서버는 `start_pc_server.cmd`로 시작하고 `stop_pc_server.cmd`로 종료합니다. 실행기가 GPU 모델과 가상환경을 모두 설치하는 것은 아닙니다.
5. 루트 PC 클라이언트는 `.venv\Scripts\python.exe src/main.py`로 실행합니다. PC 시험 앱은 먼저 `pc_test_app/`에서 `npm ci`, `npm run build`를 실행한 뒤 저장소 루트에서 `.venv\Scripts\python.exe -m pc_test_app.launch`로 엽니다. 최신 노트북은 [독립 실행 안내](notebook/README.md), Pi는 [설치·업데이트 안내](raspberry_pi/README.md)를 따릅니다.

DB 초기화·마이그레이션은 실제 DB 쓰기입니다. 서버는 `MINDMATE_AUTO_MIGRATE`가 `true`이거나 생략됐을 때 시작 과정에서 `schema.sql`과 마이그레이션을 실행합니다. 기존 DB에서 자동 적용을 막으려면 `false`로 설정하고 필요한 변경은 별도로 검토해 적용합니다. 소스를 받거나 문서를 읽는 행위 자체가 서버를 시작하거나 DB를 갱신하지는 않습니다.

대화 저장을 켜면 원문 업로드·일정 처리·기억 정리가 수행됩니다. 저장을 꺼도 실시간 모델 처리를 위한 음성·텍스트 전송은 발생합니다. 기억 팩 조회는 캐시를 다시 만들 수 있으므로 모든 GET 요청을 DB 읽기 전용으로 보지는 않습니다.

## 음성 연구와 결과 해석

CosyVoice는 10 epoch 개인 학습 모델과 기존 참조 음성을 함께 적용해 PC 음성 서버의 합성과 Pi 연동을 확인했습니다. 이는 모델 적용·연동 기록이며 음질 우월성을 입증한 결과는 아닙니다. Qwen은 추가 재학습 없이 참조 음성·대본을 이용합니다.

녹음 준비, CosyVoice 학습, 기본·학습 모델 비교 도구는 별도 [mindmate-lab](https://github.com/johangjoo/mindmate-lab/blob/6f8afe3a17d5512063b9785439e718cd2b3d5935/README.md)에서 관리합니다. [실험 설계](https://github.com/johangjoo/mindmate-lab/blob/6f8afe3a17d5512063b9785439e718cd2b3d5935/tts_experiments/cosyvoice3/README.md)는 동일 참조·평가 문장으로 합성 지연·RTF·CER·화자 유사도를 비교합니다. [공개 초기 결과](https://github.com/johangjoo/mindmate-lab/blob/6f8afe3a17d5512063b9785439e718cd2b3d5935/tts_experiments/cosyvoice3/RESULTS.md)는 2026-08-02 RTX 5070 Ti와 공식 예제의 중국어 참조 음성으로 측정한 첫 청크 2.8~4.3초입니다. 10 epoch 개인 모델이나 현재 제품의 전체 대화 지연을 뜻하지 않습니다.

Qwen의 제품 실행·스트리밍 코드는 이 저장소에 포함합니다. Qwen 비교 UI의 로컬 추가분은 위 고정 lab 커밋에 포함되지 않습니다. 개인 녹음·전사·데이터셋·모델 가중치와 생성 음원은 게시 대상에서 제외합니다.

## 검증 범위

기능 검사는 인증·소유권·쿼터, 기억·일정 처리, 음성 스트림·STOP·저장, 화면 상태와 실패 복구를 확인합니다. 모의 API·오디오 검사와 실제 GPU·마이크·스피커·Pi 검증은 구분합니다. 전체 검사는 일부 DB 의존 항목을 포함하므로 격리된 시험 환경에서 실행합니다.

루트 Python 환경에 검사 보조 패키지를 준비한 뒤 실행합니다.

```powershell
.venv\Scripts\python.exe -m pip install "numpy>=1.26,<3" "Pillow>=10,<13"
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

2026-12-03 게시용 소스 검증 결과입니다. 운영 DB·유료 API·사용자 장치를 호출하지 않는 격리 검사로 진행했습니다.

| 대상 | 결과 |
|---|---|
| 루트 Python 전체 | 794개 중 674개 통과, 명시적 활성화가 필요한 DB 검사 120개 제외 |
| 실제 노트북 음성 클라이언트↔PC API 계약 | 추가 1개 통과. 공급자는 모의 응답 사용 |
| 노트북 Python 전체 | 610개 통과 |
| 노트북 VLM HTTP·관리자·프로파일·스냅샷 검사 | 별도 프로세스에서 62개 통과 |
| 프런트엔드 | PC·노트북 빌드 통과, PC 브라우저 6개·노트북 고유 114개 통과 |

노트북 브라우저는 전체 실행 113개 통과 후 구형 음성 fixture를 수정하고 관련 3개를 재검증한 결과입니다. 전체 114개를 한 번에 다시 실행했다는 의미는 아닙니다. 새 GPU 환경 설치와 실제 음성 청취는 이 검사에 포함하지 않습니다.

실제 한국어 음질·에코·지연·장면 판단 정확도와 장기간 사용 효과는 자동 검사 통과만으로 보장하지 않습니다. 최신 Live·설명 음성·외부 TTS 조합의 실사용 청취와 휴대폰 OS 푸시 수신 등 남은 범위는 [현재 상태](HANDOFF.md)에 기록합니다.

## 문서

- [문서 목차](docs/README.md)
- [기억 시스템 구조](docs/기억/2026-09-21_기억시스템연구_구조와작업인계.md)
- [선제개입 실행·검증](docs/선제개입/통합_실행과검증.md)
- [서버와 저장소 안내](docs/전체발표/2026-09-21_프로젝트운영_서버와저장소안내.md)
- [STOP 카메라](gesture/README.md), [Pi 화면](raspberry_pi/kiosk/README.md)
