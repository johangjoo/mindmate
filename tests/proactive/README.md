# Proactive 회귀 검증

이 폴더는 실제 실행에서 불러오지 않는 테스트와 가상 관찰 데이터만 보관합니다.

`mindmate` 폴더에서 실행:

```powershell
.\proactive\.venv\Scripts\python.exe -m unittest discover -s tests/proactive -v
```

- `test_pipeline.py`: 발화, 대화 중 대기, 일정, 충격음, 반복 제한, 자세·화면 검증
- `test_devices.py`: 센서 입력과 장치 해제 검증
- `test_launch.py`: Python 진입점과 조기 종료·오류 처리 검증
- `test_failure_paths.py`: 비활성화한 발화, 알림 종류별 반복 제한, 장치 오류·중단 시 해제 검증
- `test_avatar_coordinates.py`: 아바타 좌우 방향 보정과 높이·거리 보존 검증
- `test_avatar_publish.py`: 빈 얼굴 영역, 아바타 종료 실패 시 모든 자원 정리, 기본 마이크 검증
- `test_model_setup.py`: 모델 다운로드·해시 확인·기존 파일 보호·실패 파일 정리 검증
- `scenarios.py`: 테스트 전용 가상 관찰 데이터

실제 카메라·마이크를 여는 프로그램은 `proactive/run.py`입니다.

실제 모델·장치·화면·로그를 확인하고 종료 후 다시 시작하는 검증:

```powershell
.\proactive\.venv\Scripts\python.exe -u tests/proactive/check_live.py
```

실제 화면이 열리고 40프레임, 재시작 후 8프레임을 처리해 자동 종료합니다.
검증 로그는 `proactive/.tmp/verification-*.jsonl`에 저장하며 원본 영상·음성은 저장하지 않습니다.

`check_avatar_view.cjs`는 Node.js의 Playwright와 Edge를 사용하는 개발용 화면 검증입니다.
실행 중인 아바타 URL을 인자로 전달하면 합성 시선 입력으로 화면 크기·움직임·연결 중단 처리를 확인합니다.
이 검증은 카메라 시선 인식 정확도 시험이 아닙니다.
