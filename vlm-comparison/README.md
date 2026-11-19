# 행동 판단 비교: JHJ 통합본 / YSI

2026-11-19 기준. 사용자가 관측한 **사진 수집 10초 이후 약30초 추론**과 YSI의 약6초 판단을 비교하기 위한 소스다. 기존 프로그램을 수정하거나 최적화한 버전이 아니다.

## 포함 범위

| 경로 | 내용 |
|---|---|
| `snapshot/proactive/` | 기존 서버 PC의 VLM 로딩·추론·프롬프트·응답 검증 코드. 원본 바이트 복사 |
| `reference/integrated/` | 실제 공개 VLM 중계와 알림 유효시간 검사 코드. 구조 확인용이며 비교 도구에서 실행하지 않음 |
| `reference/notebook/` | 노트북 최신 사진 회차·공유 카메라·분석 요청·시간 표시·UI 및 직접 의존 코드21개. 원본 바이트 복사 |
| `reference/ysi/` | YSI `d504e67`의 프롬프트·GPU backend·실행 설정·검증 기록. 원본 바이트 복사 |
| `benchmark.py` | 같은 이미지3장으로 통합본 `QwenBackend.infer`를 실행하는 독립 비교 도구 |
| `MANIFEST.json`, `verify_snapshot.py` | 복사 원본의 출처와 SHA256 검증 |
| `AUDIT.json`, `ANALYSIS.md` | CPU 토크나이저 점검, 확인된 차이와 미확정 원인 |

운영 DB, Task 생성/삭제, 알림 발화, Realtime 대화, TTS, PIR은 비교 실행에 필요하지 않다. 계정/키/모델 가중치/개인 영상·캡처/대화·운영 로그는 포함하지 않았다. 원래 브랜치의 다른 파일은 그대로 유지한다.

`reference/integrated/server/inference_api.py`에는 같은 파일의 TTS 경로도 남아 있지만, VLM 중계 경로를 실제 원본과 대조하기 위한 참고 사본이며 실행 대상이 아니다. 제품 원본에서 일부 코드를 지워 다른 버전처럼 만들지 않았다.

노트북 참고 사본은 카메라를 손바닥 STOP과 공유하므로 해당 입력 의존 코드도 포함한다. 전체 앱/음성 대화 실행 패키지는 아니다. `SceneAnalysis.jsx`가 최신 사진0/3→3/3, 행동 설명, 가능/불가, 분석 경과·소요시간 표시의 실제 소스다. 독립 실행은 아래 `benchmark.py`를 사용한다.

실제 노트북 코드의 조건은 0/5/10초3장(허용오차0.25초), 카메라640×480 요청·JPEG품질75, 수신 버퍼80장, 분석 tick0.2초, HTTP timeout90초다. 성공 후 새 회차10초 수집과 최소10초 간격을 겹쳐 처리하며, 분석 중에는 다음 요청을 보내지 않는다. 실패 시20/40/80/120초 재시도 대기가 있다. 카메라 장치가 요청 해상도를 실제로 수락했는지는 이번에 촬영해 확인하지 않았다.

## 실행 준비

Windows, Python3.12, NVIDIA CUDA GPU와 기존 **Qwen3-VL-4B-Instruct** 모델 폴더가 필요하다. 기존 PC 모델 revision은 `ebb281ec70b05090aa6165b016eac8ec08e71b17`이다. 비교하려면 YSI도 같은 모델/정밀도/이미지 조건을 사용한다.

```powershell
git clone --branch developTest --single-branch https://github.com/johangjoo/mindmate.git mindmate-vlm-compare
cd mindmate-vlm-compare/vlm-comparison
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install torch==2.9.1 torchvision==0.24.1 --index-url https://download.pytorch.org/whl/cu128
.venv/Scripts/python.exe -m pip install -r snapshot/proactive/requirements-pc.txt
.venv/Scripts/python.exe verify_snapshot.py
```

모델은 자동 다운로드하지 않는다. 아래 `D:/models/Qwen3-VL-4B-Instruct`를 이미 설치된 자신의 모델 경로로 바꾼다. 서버 PC의 전체 `start_mindmate.cmd`나 운영 DB를 실행할 필요가 없다.

## 동일 이미지로 추론 비교

시간 순서대로 T−10, T−5, T 이미지3장을 사용한다. 반복 간에는 같은 이미지를 재사용하므로 입력이 동일하다.

```powershell
.venv/Scripts/python.exe benchmark.py --model D:/models/Qwen3-VL-4B-Instruct --images frames/0.png frames/1.png frames/2.png --repeat 5 --output outputs/integrated.json
```

- 결과의 `model_load_s`, `collection_s`, `analysis_s`를 분리한다. `analysis_s`는 모델 로딩과 사진 수집을 제외한 **기존 infer 함수 호출부터 응답 파싱까지**다. 네트워크도 포함하지 않는다.
- 첫 호출은 `first_after_load=true`로 남긴다. 첫 호출과 이후 호출을 분리해서 비교한다. 첫 호출만 숨기거나 최소값 하나를 대표값으로 삼지 않는다.
- `prediction`은 기존 모델 결과, `opportunity`는 사람1명 AND CASUAL AND ASK_PERMISSION이다. 운영 Task/PIR/허용시간/20초 유효성 검사를 모두 통과했다는 뜻은 아니다.
- 같은 이미지에 YSI 자체 실행기를 적용한 결과와 비교한다. YSI 참고 소스만으로 전체 YSI 프로그램이 설치되지는 않으며 YSI 본인의 실행 환경을 사용한다.

필요하면 생성 시간과 토큰 수를 추가 계측한다.

```powershell
.venv/Scripts/python.exe benchmark.py --model D:/models/Qwen3-VL-4B-Instruct --images frames/0.png frames/1.png frames/2.png --repeat 5 --profile --output outputs/integrated-profile.json
```

`--profile`은 실행 중인 비교 프로세스에서만 generate 호출 전후 CUDA 동기화를 추가한다. 프롬프트/생성 인자는 그대로 전달한다. `generation_s`는 영상·텍스트 입력 처리 이후 모델 generation 전체이며, vision 인코딩/prefill/토큰별 decode를 개별 분리한 값이 아니다. 프로파일 모드의 계측 오버헤드가 있으므로 기본 모드 결과와 구분한다. 토큰 수가192에 도달하면 현재 원본은 오류로 처리한다.

JSON 오류 원문이 필요하면 `--profile --save-raw`를 지정한다. 기본값은 원문 저장OFF이며 이 옵션은 로컬 결과/터미널에 모델 원문을 포함한다. 추가 decode 계측 비용이 있고, 원문에는 화면에서 읽힌 개인 정보가 있을 수 있으므로 공유 전 확인한다.

## 카메라로 비교용 입력 만들기

선택 기능이며 자동으로 카메라를 켜지 않는다. 실행할 때만 OpenCV가 필요하다.

```powershell
.venv/Scripts/python.exe -m pip install opencv-python
.venv/Scripts/python.exe benchmark.py --model D:/models/Qwen3-VL-4B-Instruct --camera 0 --repeat 3 --save-frames frames
```

이 도구의 카메라 입력은 초기2초를 버린 뒤 0/5/10초 시점의3장을 가져오는 **비교용 수집기**다. 최신 노트북 앱 전체를 재현하는 앱이 아니다. 최대 변640px RGB로 준비하고, `--save-frames`를 지정한 경우에만 로컬 PNG로 저장한다. 실제 앱의 JPEG 전송 조건과 완전히 같은 실험이 필요하면 앱에서 전송된 동일 JPEG3장을 별도로 준비해 `--images`로 사용한다. 얼굴만 보이는 장면과 책/손/휴대폰이 보이는 장면을 구분한다.

사진과 결과 파일은 `.gitignore` 대상이다. 결과 JSON의 행동 관찰도 개인 정보일 수 있으므로 필요 부분만 직접 확인하고 공유한다.

## 비교 때 기록할 항목

1. 같은 사진3장, 동일 model revision, 같은 GPU에서 각 구현 실행. 동시 실행하지 않는다.
2. GPU/드라이버, torch/transformers/bitsandbytes, 이미지 해상도·화각, 프로세스별 부하 기록.
3. 모델 로딩 / 사진 수집 / 첫 추론 / 이후 추론 / HTTP 왕복 / 발화 시작을 따로 기록.
4. 생성 토큰 수, 잘린 JSON·스키마 오류·WAIT·실제 행동 오분류를 구분.
5. `person_count`, `attention`, `decision`, 원본에 보이는 물체/자세를 대조. 최종 알림 거절이 모델 오분류인지 유효시간 만료인지 구분.

## 이번 패키지 검증 범위

```powershell
.venv/Scripts/python.exe -m unittest test_comparison -v
```

GPU/카메라/DB 없이 원본33개 해시와 관련6개 검사를 통과했다. 이미지 준비, 시간 순서, 스키마 거절, profile 인자/결과 보존을 검사했다. 이번 공유 작업에서 GPU 모델을 재가동하거나 실제 사용자 장면을 재추론하지 않았다. 약30초의 정확한 단계별 원인과 행동 정확도는 동일 입력 실측 전까지 미확정이다.
