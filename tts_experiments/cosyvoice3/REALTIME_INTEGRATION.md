# 음성 출력 연동

현재 설치·모델·참조 준비는 [CosyVoice·Qwen 서버 안내](README.md)를 따른다.

1. 루트 `src/config.py`가 출력 경로와 서버 설정을 읽는다.
2. `realtime_audio`는 Realtime의 음성을 재생한다. `cosyvoice_tts`는 CosyVoice와 Qwen을 포함하는 외부 TTS 경로 이름이다.
3. Realtime 외부 TTS는 응답 텍스트를 준비한 뒤 `src/tts_client.py`에서 합성을 요청하고 반환된 PCM16을 재생한다.
4. `MINDMATE_TTS_SERVER_URL`이 비어 있으면 `MINDMATE_SERVER_URL`과 사용자 ID로 인증된 `/users/{user_id}/inference/tts` 주소를 만든다. `127.0.0.1:8765`는 개발용 직접 연결 예시이며 현재 기본값이 아니다.
5. Pi는 대화 시작 때 공용 계정의 음성 선택을 읽는다. Realtime 기본 음성 또는 등록 참조를 적용한 Qwen 1.7B를 사용하며, 선택이 없으면 기존 설정을 따른다.

최신 노트북은 별도 실행 루트에서 대화 모델별 음성을 선택한다. Live 외부 TTS는 전사를 문장 단위로 합성하며 Realtime의 완성 응답 처리와 구분한다. [노트북 안내](../../notebook/README.md)를 따른다.

`MINDMATE_TTS_BARGE_IN_ENABLED`는 외부 TTS 재생 중 사용자 음성 중단 설정이다. `MINDMATE_TTS_MAX_CHARS`는 한 합성 요청의 최대 글자 수이며 긴 응답은 나누어 읽는다. 합성 첫 청크 시간과 사용자 발화 종료부터 실제 재생까지의 전체 지연은 별도로 측정한다.
