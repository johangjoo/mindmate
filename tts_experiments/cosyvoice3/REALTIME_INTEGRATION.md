# Realtime / CosyVoice 연동

1. src/config.py에서 MINDMATE_OUTPUT_MODE를 읽는다.
2. realtime_audio는 기존 Realtime 음성을 재생한다.
3. cosyvoice_tts는 Realtime 출력 모드를 text로 설정한다.
4. src/console_session.py가 응답 텍스트를 준비하고 src/tts_client.py에서 POST /v1/tts로 전송한다.
5. 반환된 PCM16 스트림을 기존 오디오 출력으로 재생한다.

MINDMATE_TTS_SERVER_URL의 기본값은 http://127.0.0.1:8765다.
MINDMATE_TTS_BARGE_IN_ENABLED는 외부 TTS 재생 중 사용자 음성 중단 처리 설정이다.
MINDMATE_TTS_MAX_CHARS는 발화 길이 설정이다.

서버는 character_id에 따라 로컬 speaker_profiles/voices.json의 study/cooking 화자를 선택한다.
현재 선택 기준은 캐릭터이며, 사용자 선호 음성을 역할과 분리하는 것은 후속 개선 사항이다.

전체 응답 텍스트 수신 후 합성이 시작되므로 첫 발화까지의 전체 지연을 따로 측정해야 한다.
개인 녹음·훈련·모델 비교는 mindmate-lab에서 진행한다.
