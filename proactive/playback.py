"""Prepare a bounded reminder, recheck, claim once, play using the host audio device."""
import asyncio


async def play_reminder(runtime, offer, tts, audio, character_id, on_started, on_completed, *,
                        make_text=None, make_audio=None, should_cancel=None, on_caption=None, stream_pcm=None):
    """Return a short reason for a skipped opening, without exposing the task."""
    delivery_id = None
    claim_task = None
    started = False
    cancelled = should_cancel or (lambda: False)
    status, reason = 'failed', 'preparation_failed'
    try:
        if cancelled() or (tts is None and make_audio is None) or not await runtime.validate(offer):
            return
        text = runtime.text(offer)
        if make_audio is not None:
            text, pcm = await make_audio(offer.task, text)
        else:
            if make_text is not None:
                text = await make_text(offer.task, text)
                if not await runtime.validate(offer):
                    return
            pcm = bytearray()
            async with asyncio.timeout(60):
                synthesize = stream_pcm or tts.stream_pcm
                async for chunk in synthesize(text, character_id=character_id):
                    pcm.extend(chunk)
                    # At 24 kHz PCM16 mono, maximum 30 seconds.
                    if len(pcm) > 24000*2*30:
                        raise ValueError('reminder audio too long')
        if not pcm:
            return '합성 음성 없음'
        if cancelled() or not await runtime.validate(offer) or cancelled():
            return
        # Cancellation may race an already committed claim. Keep that request
        # alive long enough to retain its receipt and close it without replay.
        claim_task = asyncio.create_task(runtime.api.claim(offer.task,offer.settings_version))
        claim = await asyncio.shield(claim_task)
        delivery_id = claim['delivery_id']
        if cancelled() or not await runtime.validate(offer) or cancelled():
            status,reason = 'deferred','conditions_changed'
            return
        await runtime.api.outcome(delivery_id,'playing')
        # No await between final local check and queueing the first sample.
        hold = '알림 취소' if cancelled() else runtime.gate(offer)
        if hold:
            status,reason = 'interrupted','conditions_changed'
            return hold
        audio.reset_output_tracking()
        queued_seconds = audio.queue_output_audio(bytes(pcm))
        if queued_seconds <= 0:
            return '재생할 음성 없음'
        started = True
        on_started()
        status,reason = 'unknown','playback_not_confirmed'
        if on_caption is not None:
            on_caption(text)
        since_check = 0.0
        while audio.get_buffered_output_duration() > 0:
            if cancelled() or runtime.gate(offer,playing=True):
                status,reason = 'interrupted','conditions_changed'
                audio.clear_output_audio()
                return
            # Poll settings/Task changes during playback without blocking the audio callback.
            if since_check >= 2:
                if not await runtime.validate(offer,playing=True):
                    status,reason = 'interrupted','conditions_changed'
                    audio.clear_output_audio()
                    return
                since_check = 0
            await asyncio.sleep(.05)
            since_check += .05
        # An empty buffer can also mean an output interruption cleared the
        # queue. Only acknowledge speech consumed by the audio callback.
        expected_ms = int(queued_seconds * 1000)
        if expected_ms < 1 or audio.get_played_output_duration_ms() < expected_ms:
            return
        status,reason = 'completed',None
    except asyncio.CancelledError:
        if started:
            audio.clear_output_audio()
        if delivery_id is None and claim_task is not None:
            try:
                claim = await asyncio.wait_for(asyncio.shield(claim_task),12)
                delivery_id = claim['delivery_id']
            except (Exception,asyncio.CancelledError):
                # Server keeps any unknown claim non-replayable.
                claim_task.cancel()
                await asyncio.gather(claim_task,return_exceptions=True)
        status = 'interrupted' if started else 'deferred'
        reason = 'user_preempted' if cancelled() else 'host_cancelled'
        raise
    finally:
        if delivery_id:
            try:
                await runtime.api.outcome(delivery_id,status,reason)
            except Exception:
                # A server claim remains after lost ACK. Never blindly replay it.
                runtime.ui.update(proactive='알림 결과 전송 확인 필요')
    if status == 'completed':
        await on_completed(text)
