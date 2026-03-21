# mindmate

로컬 PC와 Raspberry Pi에서 `웨이크워드 대기 -> 호출 시 Realtime 활성화 -> 일정 시간 후 다시 대기` 흐름을 검증하기 위한 Mindmate 프로토타입입니다.

## 현재 구조

- 프로그램 실행 후 평소에는 로컬 웨이크워드만 감지합니다.
- 설정한 호출어를 들으면 그때 Realtime 세션을 연결합니다.
- 대화 중에는 마이크 입력을 Realtime으로 전송하고, 응답은 스피커로 재생합니다.
- 일정 시간 입력이 없으면 다시 대기 모드로 돌아갑니다.

## 설정 파일

- `.env`
  - OpenAI API 키
- `settings/assistant_profile.json`
  - 캐릭터 설정
  - 음성 설정
  - 웨이크워드 문구와 별칭
  - 웨이크워드 모델 경로
  - 대기 복귀 시간

## 실행 전 준비

1. 가상환경 활성화

```powershell
cd C:\Mindmate
.\.venv\Scripts\Activate.ps1
```

2. 의존성 설치

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

3. Vosk 한국어 모델 다운로드

```powershell
python .\scripts\download_vosk_model.py
```

모델은 `models/vosk-model-small-ko-0.22` 아래에 저장됩니다.

## 실행

```powershell
python .\src\main.py
```

실행 후 흐름:

1. 대기 모드에서 호출어를 기다립니다.
2. 예: `민드야`
3. 호출어가 감지되면 Realtime 대화 모드로 들어갑니다.
4. 일정 시간 입력이 없으면 다시 대기 모드로 돌아갑니다.

## 주요 설정 항목

`settings/assistant_profile.json`에서 직접 수정할 수 있습니다.

- `wake_phrases`
- `wake_aliases`
- `wake_model_path`
- `wake_sample_rate`
- `awake_idle_seconds`
- `voice`
- `instructions`

## 웨이크워드 디버그

호출어가 잘 안 잡히면 아래 스크립트로 실제 인식 문구를 확인할 수 있습니다.

```powershell
python .\scripts\test_wakeword.py
```

콘솔에 `[partial]`, `[final]`로 뜨는 문구를 보고 `wake_aliases`를 조정하면 됩니다.

## 참고 문서

- [Vosk API](https://github.com/alphacep/vosk-api)
- [Vosk models](https://alphacephei.com/vosk/models)
- [Realtime API reference](https://developers.openai.com/api/reference/resources/realtime)
