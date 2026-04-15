"""텍스트, 오디오, 전사 관련 응답 이벤트를 누적하고 출력하는 핸들러."""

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
    """새 응답이 시작되면 이전 응답 버퍼를 비우고 상태를 초기화한다."""
    response = event.get("response", {})
    session_state.is_responding = True
    session_state.current_response_id = response.get("id")
    session_state.accumulated_text.clear()
    session_state.accumulated_transcript.clear()
    session_state.accumulated_audio_chunks.clear()
    print(f"\n[RESPONSE] Started: {session_state.current_response_id}")


@on("response.output_text.delta")
def handle_text_delta(event: dict) -> None:
    """스트리밍 텍스트 조각을 누적하고 콘솔에 바로 출력한다."""
    delta = str(event.get("delta", ""))
    if delta:
        session_state.accumulated_text.append(delta)
        print(delta, end="", flush=True)


@on("response.audio_transcript.delta")
@on("response.output_audio_transcript.delta")
def handle_transcript_delta(event: dict) -> None:
    """스트리밍 음성 전사 조각을 누적하고 콘솔에 바로 출력한다."""
    delta = str(event.get("delta", ""))
    if delta:
        session_state.accumulated_transcript.append(delta)
        print(delta, end="", flush=True)


@on("response.audio_transcript.done")
@on("response.output_audio_transcript.done")
def handle_transcript_done(event: dict) -> None:
    """전사가 한 번에 완성되어 들어온 경우를 대비해 최종 전사본을 보정한다."""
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
    """응답이 끝나면 누적 결과를 요약 출력하고 상태를 정리한다."""
    response = event.get("response", {})
    status = response.get("status", "unknown")
    outputs = response.get("output", [])
    has_function_call = any(item.get("type") == "function_call" for item in outputs)
    if has_function_call:
        # function call이 있으면 실제 마무리 처리는 function_call_handler가 이어서 담당한다.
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
    """사용자 음성 전사가 끝나면 콘솔에 보여주고 자동 저장도 예약한다."""
    transcript = str(event.get("transcript", "")).strip()
    if transcript:
        print(f"[USER] {transcript}")

        # 사용자가 실제로 말한 내용이 확정된 시점이므로 메모리 저장 대상으로 삼는다.
        schedule_user_utterance_save(
            transcript,
            source="input_audio_transcription.completed",
        )
