# Wakeword

이 폴더는 wakeword 감지 엔진 추상화와 실제 구현을 담고 있습니다.

## 파일 설명

- `factory.py`: 프로필 설정(`wake_engine`)에 따라 감지기 구현을 선택
- `sherpa_detector.py`: **sherpa-onnx 한국어 스트리밍 ASR 기반 감지기 (현재 기본)**
- `openwakeword_detector.py`: openWakeWord 기반 감지기 (영어 중심, 레거시)
- `porcupine_detector.py`: Porcupine 기반 감지기 (유료 API 키 필요)

---

## 현재 기본 엔진: sherpa-onnx

### 배경

기존 openWakeWord는 영어 발음 기반 커스텀 모델 학습이 필요해 한국어 호출어("진석아" 등)를
정확히 감지하기 어려웠습니다. sherpa-onnx의 한국어 스트리밍 ASR 모델로 교체하여
별도 학습 없이 한국어 호출어를 인식합니다.

### 동작 방식

```
마이크 (16 kHz float32)
    ↓  200ms 청크
sherpa-onnx OnlineRecognizer (한국어 zipformer int8)
    ↓  실시간 부분 전사
텍스트에 wake_phrases 중 하나 포함 여부 확인
    ↓  감지 시
OpenAI Realtime API 세션 시작
```

호출어 후보를 여러 개 등록하는 방식으로 연음(진석아 → 진서가 등)을 커버합니다.

### 아키텍처 (라즈베리파이 기준)

```
[라즈베리파이 로컬]                  [클라우드]
  sherpa-onnx 상시 대기
  마이크 → 호출어 감지  ──감지 시──→  OpenAI Realtime API (WebSocket)
                                      ↕
                                      메모리 서버 (FastAPI + PostgreSQL + pgvector)
```

- 웨이크워드 감지는 **로컬**에서 처리 → 서버 미연결 상태에서도 항상 대기 가능
- 대화 중에는 sherpa-onnx가 종료되고 Realtime API가 오디오를 처리 → 리소스 중복 없음
- sherpa-onnx는 ARM aarch64 공식 지원 → 라즈베리파이 4/5 에서 정상 동작

### 필요 모델

| 파일 | 크기 |
|------|------|
| encoder-epoch-99-avg-1.int8.onnx | ~121 MB |
| decoder-epoch-99-avg-1.int8.onnx | ~2.7 MB |
| joiner-epoch-99-avg-1.int8.onnx  | ~2.5 MB |
| tokens.txt + bpe.model           | ~360 KB |

모델 다운로드:
```bash
python tools/download_korean_model.py
```
또는 수동:
```
https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-korean-2024-06-16.tar.bz2
→ 압축 해제 후 models/ 폴더에 저장
```

### 설치

```bash
# Windows (cp312)
pip install "https://files.pythonhosted.org/packages/6a/6c/4f15592dde8c32f5f17f45067c5310afb55057b26b5ae95b1345eea38f55/sherpa_onnx-1.12.28-cp312-cp312-win_amd64.whl"

# 라즈베리파이 (aarch64) — PyPI에서 자동 선택
pip install sherpa-onnx
```

### 프로필 설정 (`settings/assistant_profile.pi.json`)

```json
"wake_engine": "sherpa",
"wake_phrases": ["진석", "진석아", "진서가", "진스기", ...],
"wake_model_path": "models/sherpa-onnx-streaming-zipformer-korean-2024-06-16",
"wake_sensitivity": 1.0
```

- `wake_phrases`: 텍스트에 포함되면 감지로 판정하는 키워드 목록 (연음 변형 포함)
- `wake_sensitivity`: 0~1 사이 임계치 (1.0 = 완전 포함 시에만 감지)

### 테스트

```bash
# 실시간 마이크 테스트 (임계치/유사도 시각화)
python tools/test_sherpa_wakeword.py

# 키워드 커스텀
python tools/test_sherpa_wakeword.py --wakeword 진석,진석아,진서가
```
