# 행동 분석 비교: JHJ / YSI

2026-11-23 기준. YSI의 V2 추론 5.23초와 현재 PC의 약 30초 차이를 비교하기 위한 코드·환경·측정 기록이다. 현재 제품의 행동 분석 소스를 복사했으며, 이번 게시 과정에서 모델 추론이나 제품 변경은 하지 않았다.

## 실행환경

| 항목 | 현재 PC |
|---|---|
| OS / Python | Windows 11, native Windows 프로세스 / 3.12.10 |
| CPU | AMD Ryzen 5 9600X, 6코어 / 12논리 프로세서 |
| GPU / 드라이버 | RTX 5070 Ti, 16GB / 610.88 |
| PyTorch / CUDA 빌드 | 2.9.1+cu128 / 12.8 |
| transformers / bitsandbytes / accelerate | 4.57.6 / 0.49.2 / 1.12.0 |
| 모델 | Qwen3-VL-4B-Instruct |
| 로딩 | NF4 4bit, double quant, FP16 compute, `device_map={'': 0}`, SDPA, eval |
| 이미지 processor | min 4096 pixels; V1 max 196608, 나머지 max 262144 |

[환경 상세](environment/environment.json), [설치 패키지 목록](environment/requirements-installed.txt), [모델·생성 설정](environment/settings.json), [모델 파일 SHA256](environment/model-identity.json)을 제공한다. 환경 JSON의 idle GPU 수치는 추론 중 측정이 아니다. CPU thread 6/6은 새 Python 프로세스의 기본값이며 실행 중 서버에서 직접 읽은 값은 아니다.

## 입력과 처리 순서

```mermaid
flowchart TD
  A[노트북 수동 테스트] --> B{선택 모드}
  B -->|V1| C[새 사진 1장]
  B -->|V2 / J / V2 이전| D[0초·5초·10초 새 사진 3장]
  C --> E[JPEG들을 한 요청으로 전송]
  D --> E
  E --> F[공개 HTTPS FastAPI 중계]
  F --> G[같은 PC의 VLM endpoint]
  G --> H[JPEG 디코딩·템플릿·processor]
  H --> I[model.generate 1회]
  I --> J[JSON 파싱·모드별 판정]
  J --> K[노트북에 결과·시간 반환]
```

카메라 요청 해상도는 640×480, JPEG 품질은 75다. 3장 모드는 첫 촬영을 기준으로 0/5/10초, 허용오차 0.25초다. **사진을 모두 모은 뒤 한 요청·한 generate 호출로 처리한다.** 실제 장치가 수락한 해상도와 processor의 최종 `image_grid_thw`는 별도로 확인해야 한다.

현재 노트북 비교 화면은 사용자가 테스트를 눌러야 수집·추론을 시작한다. 미리보기나 모드 선택만으로 요청하지 않는다. 진행 중 중복 추론과 자동 알림은 차단한다. 수동 진단 경로에는 Task·PIR·사용자 허용시간·음성 입력을 넣지 않는다.

## 네 가지 비교 모드

| 모드 | 사진 | 프롬프트 / 출력 | 최대 생성 토큰 | 말 걸기 가능 기준 |
|---|---:|---|---:|---|
| V1 | 1장 | 영어, 휴식의 직접 증거, 8필드 | 256 | 1명·모호하지 않음·휴식 행동/증거 있음·작업 증거 없음 |
| V2 | 3장 | YSI 현재 focus 프롬프트, 영어, 6필드 | 160 | `CASUAL` + `ASK_PERMISSION` |
| J | 3장 | 현재 제품의 한국어 관찰·사람 수 추가, 7필드 | 192 | 1명 + `CASUAL` + `ASK_PERMISSION` |
| V2 이전 | 3장 | YSI 5.23초 기록 시기의 rest 프롬프트, 영어, 5필드 | 160 | `ASK_PERMISSION`이며 이전 정책의 검토 차단 사유 없음 |

모든 모드는 같은 모델·양자화·SDPA, `do_sample=False`를 사용한다. V2/J/V2 이전은 `repetition_penalty=1.1`; V1은 이 인자를 지정하지 않는다. V1은 단일 사진 판정이며 원본의 관측 누적 투표를 재현하지 않는다. V2 이전도 **프롬프트와 5필드 판정만 이전 정책으로 선택한 현재 PC 실행 경로**다.

실제 텍스트는 [prompts/](prompts/), messages·호출 인자는 [vlm_benchmark.py](snapshot/proactive/vlm_benchmark.py)와 [vlm_server.py](snapshot/proactive/vlm_server.py), 판정은 [benchmark_protocol.py](snapshot/proactive/benchmark_protocol.py)에 있다. J의 기존 `exactly eight fields` / 실제 7필드 불일치도 원본 그대로 보존했다.

V2 이전 프롬프트 출처는 `6ef65674de00b138c2968648a9faf32037b694fa:proactive_v1/visual_intent.py`, 2525자다.

```text
SHA256 00a57a106432d98ff2b3a5bcec86bda01c24baa03911de893c130b24bd97048a
```

[프롬프트 manifest](prompts/manifest.json)는 모두 텍스트 UTF-8 해시다. 실행 응답의 `prompt_sha256`는 V1/V2/J에서 **시각을 포함한 전체 messages 해시**이므로 정적 해시와 구분한다. V2 이전 응답만 고정 본문 해시이며 전체 messages는 `request_prompt_sha256`로 반환한다.

## 기존 측정 기록

| 입력 / 모드 | 수집 | generate | 서버 처리 | HTTP 왕복 | 입력 / 출력 토큰 |
|---|---:|---:|---:|---:|---:|
| 합성 회색 / V1 | 해당 없음 | 11.522초 | 12.169초 | 12.701초 | 424 / 48 |
| 합성 회색 / V2 | 해당 없음 | 29.720초 | 29.745초 | 30.343초 | 1380 / 29 |
| 합성 회색 / J | 해당 없음 | 30.681초 | 30.704초 | 31.182초 | 1607 / 55 |
| 합성 회색 / V2 이전 | 해당 없음 | 30.193초 | 30.288초 | 31.261초 | 1325 / 35 |
| 노트북 실제 촬영 / V2 이전 | 10.156초 | 29.575초 | 29.595초 | 31.234초 | 1324 / 40 |
| YSI 보고 / 이전 V2 | 비교 불가 | **5.23초¹** | 미기록 | 미기록 | 미기록 |

¹ YSI 보고의 “모델 추론” 값으로, 현재 `generation_s`와 타이머 경계가 동일한지 원시 계측으로 확인하지 못했다. RTX 5060 Laptop에서 공개 휴식사진 한 장을 세 시점에 재사용한 1회 측정이다. PC 기록과 입력·장비·환경을 통제한 비교가 아니다.

정확한 수치·출처는 [measurements.json](results/measurements.json), YSI 원문은 [replay-validation.md](reference/ysi/docs/replay-validation.md)에 있다. 개인 사진·장면 관찰 원문·대화·계정·키는 게시하지 않았다.

- `generation_s`: CUDA 동기화 후 `model.generate()` 시작부터 종료 후 동기화까지. vision/prefill/decode와 내부 CPU 처리·대기를 합친 wall time이다.
- `preprocess_s`: setup 이후 템플릿·processor·GPU 입력 전송 등 generate 직전까지. 별도 `setup_s`와 JPEG `decode_s`가 있다.
- `server_s`: 내부 VLM endpoint가 HTTP body를 전부 받은 이후 결과 반환 직전까지. generate를 포함한다.
- `roundtrip_s`: 노트북 요청 제출부터 검증된 응답까지. 수집을 제외하며 공개 중계·전송·클라이언트 처리 등을 포함한다.
- `total_s`: 사진 수집 + 왕복. 실제 촬영 예시는 41.390초다.

확인된 차이와 미확인 원인은 [ANALYSIS.md](ANALYSIS.md)에 정리했다.

## 포함 파일

| 경로 | 용도 |
|---|---|
| `snapshot/proactive/` | 현재 PC의 모델 로딩·4모드 추론·검증·내부 API 원본 |
| `reference/notebook-current/` | 최신 `benchmark_client.py`, `photo_round.py`, 수집 규격. 전체 앱은 아님 |
| `reference/ysi/` | YSI 현재 ref `d504e67` 및 이전 ref `6ef6567`의 행동 분석 소스·설정·검증 보고 |
| `environment/`, `prompts/`, `results/` | 환경, 모델 설정/해시, 프롬프트, 기존 수치 |
| `MANIFEST.json`, `verify_snapshot.py` | 원본 복사본·추출 프롬프트의 출처·SHA256 검증 |
| `benchmark.py` | 기존 J 추론 함수를 동일 사진 3장으로 직접 실행하는 도구 |
| `tests/`, `test_comparison.py` | GPU 없이 계약·시간 계측·모드 보존·소스 해시를 검사 |
| `AUDIT.json` | **11월 19일** CPU 토크나이저 기록. 현재 전체 입력 토큰과 다름 |

이전 공유본의 손바닥·음성·알림 통합 참고 코드는 이번 트리에서 제거했다. 모델 가중치는 파일 해시만 제공한다.

## 확인 및 독립 실행

소스·문서 확인만 하면 설치는 필요 없다. 아래 명령은 별도 비교 폴더에서 실행한다. 모델은 자동 다운로드하지 않는다.

```powershell
git clone --branch developTest --single-branch https://github.com/johangjoo/mindmate.git mindmate-vlm-compare
cd mindmate-vlm-compare/vlm-comparison
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install torch==2.9.1 torchvision==0.24.1 --index-url https://download.pytorch.org/whl/cu128
.venv/Scripts/python.exe -m pip install -r snapshot/proactive/requirements-pc.txt
.venv/Scripts/python.exe -m pip install httpx
.venv/Scripts/python.exe verify_snapshot.py
$env:PYTHONPATH = (Resolve-Path snapshot).Path
.venv/Scripts/python.exe -m unittest discover -s tests -v
.venv/Scripts/python.exe -m unittest test_comparison -v
```

정확한 설치 버전은 `environment/requirements-installed.txt`를 참고한다. API 모의 검사에 필요한 `httpx`는 검사 환경용 추가 패키지이며 원래 VLM 서버 환경에는 설치되지 않았다.

기존 J 단독 도구의 예시다. 네 모드의 구현은 `snapshot/proactive/vlm_benchmark.py`의 `BenchmarkRunner`이며 `benchmark.py` 자체는 J 전용이다.

```powershell
.venv/Scripts/python.exe benchmark.py --model D:/models/Qwen3-VL-4B-Instruct --images frames/0.jpg frames/1.jpg frames/2.jpg --repeat 5 --profile --output outputs/j.json
```

사진 순서는 과거→현재다. 첫 호출과 이후 호출, 모델 로딩과 generate를 나눠 비교한다. 입력은 RGB·최대 변 640px로 준비한다. 앱과 같은 JPEG 비교는 앱이 보낸 동일 JPEG를 입력으로 사용해야 한다. 로컬 결과에 관찰 내용이 포함될 수 있으며 사진·결과 폴더는 Git에서 제외한다.

이번 게시에서 원본·프롬프트 해시 29개와 GPU 없는 검사 20개를 통과했다. 새 촬영·모델 추론·서비스 재시작은 수행하지 않았다.
