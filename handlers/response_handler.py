"""텍스트, 오디오, 전사 결과 등 응답 이벤트를 누적하고 출력한다."""

from __future__ import annotations

import base64

if __package__ and "." in __package__:
    from ..auto_persistence import schedule_user_utterance_save
    from ..event_router import on
    from ..state import session_state
else:
    from auto_persistence import schedule_user_utterance_save
    from event_router import on
    from state import session_state


@on("response.created")
def handle_response_created(event: dict) -> None:
    """새 응답이 시작되면 누적 버퍼를 비우고 상태를 초기화한다."""
    response = event.get("response", {})
    session_state.is_responding = True
    session_state.current_response_id = response.get("id")
    session_state.accumulated_text.clear()
    session_state.accumulated_transcript.clear()
    session_state.accumulated_audio_chunks.clear()
    print(f"\n[RESPONSE] Started: {session_state.current_response_id}")


@on("response.output_text.delta")
def handle_text_delta(event: dict) -> None:
    """조금씩 도착하는 텍스트 응답 조각을 저장하고 바로 출력한다."""
    delta = str(event.get("delta", ""))
    if delta:
        session_state.accumulated_text.append(delta)
        print(delta, end="", flush=True)


@on("response.audio_transcript.delta")
@on("response.output_audio_transcript.delta")
def handle_transcript_delta(event: dict) -> None:
    """오디오 응답의 자막 조각을 저장하고 바로 출력한다."""
    delta = str(event.get("delta", ""))
    if delta:
        session_state.accumulated_transcript.append(delta)
        print(delta, end="", flush=True)


@on("response.audio_transcript.done")
@on("response.output_audio_transcript.done")
def handle_transcript_done(event: dict) -> None:
    """전사 완료 이벤트에서 최종 문장을 보정 저장한다."""
    transcript = str(event.get("transcript", "")).strip()
    if transcript and not session_state.accumulated_transcript:
        session_state.accumulated_transcript.append(transcript)


@on("response.audio.delta")
@on("response.output_audio.delta")
def handle_audio_delta(event: dict) -> None:
    """오디오 바이트 조각을 누적하고 필요하면 콜백으로 전달한다."""
    delta = str(event.get("delta", ""))
    if not delta:
        return

    audio_bytes = base64.b64decode(delta)
    session_state.accumulated_audio_chunks.append(audio_bytes)
    if session_state.on_audio_delta:
        try:
            session_state.on_audio_delta(audio_bytes)
        except Exception as exc:
            print(f"[AUDIO] on_audio_delta callback error: {exc}")


@on("response.done")
def handle_response_done(event: dict) -> None:
    """응답이 끝나면 누적된 결과를 요약 출력하고 상태를 정리한다."""
    response = event.get("response", {})
    status = response.get("status", "unknown")
    outputs = response.get("output", [])
    has_function_call = any(item.get("type") == "function_call" for item in outputs)
    if has_function_call:
        # function_call이 있으면 실제 종료 처리는 function_call_handler가 이어서 맡는다.
        return

    full_text = session_state.get_full_text()
    full_transcript = session_state.get_full_transcript()
    display = full_text or full_transcript

    if display:
        print()
        preview = display[:200]
        suffix = "..." if len(display) > 200 else ""
        print(f"[RESPONSE] Done ({status}): {preview}{suffix}")
    else:
        print(f"\n[RESPONSE] Done ({status}) - no text output")

    session_state.reset_response()


@on("conversation.item.input_audio_transcription.completed")
def handle_user_transcription(event: dict) -> None:
    """사용자가 말한 내용이 문자로 변환되면 로그로 보여준다."""
    transcript = str(event.get("transcript", "")).strip()
    if transcript:
        print(f"[USER] {transcript}")
        # 음성 전사 완료 시점이 실제 사용자 발화가 확정된 순간이므로
        # 이때 메모리 API의 ingest_text를 자동으로 호출해 하루치 원문에 누적한다.
        schedule_user_utterance_save(
            transcript,
            source="input_audio_transcription.completed",
        )
