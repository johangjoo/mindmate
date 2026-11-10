"""V2 발화 정책: 서버 VAD 발화 보류, 소음 비차단, 관측 유효시간, 재생 직전/재생 중 검사.

실제 마이크/스피커/Realtime 서버 없이 Mock voice 연결과 FakeClock으로 검증한다.
"""
from dataclasses import replace
from datetime import timedelta
import json
import threading
import time
from unittest.mock import patch

import pytest

from proactive_v1.models import SensorSnapshot
from proactive_v1.output import CallbackOutputAdapter
from proactive_v1.tests.test_task_reminders import task_v2
from proactive_v2.tests.test_visual_intent_bridge import RAW
from proactive_v2.tests.test_visual_intent_live import attach_voice, generated, pixels, tmp_path  # noqa: F401


def live(tmp_path, *, max_age=20.0, recheck=.3):
    item, helper = task_v2(tmp_path)
    settings = replace(item.intent_settings, observation_max_age_seconds=max_age, voice_recheck_timeout_seconds=recheck)
    item.intent_settings = item.bridge.settings = settings
    voice, sent, played = attach_voice(item)
    item.agent.output = CallbackOutputAdapter(item._deliver)
    events = []
    item._console = events.append
    return item, voice, played, events


def refresh(item, **audio):
    """같은 장면의 최신 카메라 프레임과 오디오 관측을 현재 시각으로 공급한다."""
    frame = pixels()
    frame[0, 0, 0] ^= 1  # 장면은 같지만 바이트가 완전히 같은 정지 프레임으로 판정되지 않게 한다.
    item.publish_frame(frame, item.clock.now())
    item.agent.ingest(SensorSnapshot(item.clock.now(), person_count=1, camera_available=True, audio_available=True,
                                     **dict(dict(speech_activity=False, sound_rms=.001), **audio)))


def speak(voice, kind, item_id='u'):
    voice.handle_event(dict(type=f'input_audio_buffer.speech_{kind}', item_id=item_id))


def test_speech_holds_proactive_output_and_resumes_after_speech_end(tmp_path):
    item, voice, played, _ = live(tmp_path)
    speak(voice, 'started')
    result = item.agent.tick()
    assert result.action.value == 'WAIT' and result.reason == 'user_speaking'
    speak(voice, 'stopped')
    assert item.block_reason() == '일반 대화 뒤 대기'
    item.clock.advance(item.intent_settings.speech_end_hold_seconds + .1)
    refresh(item)
    result = item.agent.tick()
    assert result.action.value == 'INTERVENE'
    generated(voice, result, 'after-speech')
    voice.play_output(*voice._play_queue.get_nowait())
    assert played and item.agent.logger.get(result.output_id)['delivery_status'] == 'DELIVERED'
    item.close()


def test_typing_or_household_noise_does_not_block_without_vad_speech(tmp_path):
    item, voice, played, _ = live(tmp_path)
    item.clock.advance(.5)
    refresh(item, sound_rms=.3)  # 기존 기준 0.015의 20배. 서버 VAD는 발화 아님.
    result = item.agent.tick()
    assert result.action.value == 'INTERVENE'
    generated(voice, result, 'noisy')
    voice.play_output(*voice._play_queue.get_nowait())
    assert played
    item.close()


def test_speech_during_generation_is_checked_right_before_output(tmp_path):
    item, voice, played, events = live(tmp_path, recheck=.2)
    result = item.agent.tick()
    assert result.action.value == 'INTERVENE'
    speak(voice, 'started')  # 음성 생성 중 사용자가 말하기 시작
    generated(voice, result, 'tts')
    voice.play_output(*voice._play_queue.get_nowait())
    assert not played
    assert item.agent.logger.get(result.output_id)['delivery_status'] == 'FAILED'
    assert item.speech_stats['not_played'] == 1 and item.speech_stats['audio_generated'] == 1
    assert any(e['type'] == 'notification_recheck_wait' and e['hold_reason'] == 'user_speaking' for e in events)
    assert any(e['type'] == 'generated_audio_not_played' for e in events)
    item.close()


def test_generated_audio_waits_for_speech_end_instead_of_being_discarded(tmp_path):
    item, voice, played, _ = live(tmp_path, recheck=3)
    result = item.agent.tick()
    speak(voice, 'started')
    generated(voice, result, 'tts')

    def finish_speaking():
        time.sleep(.2)
        speak(voice, 'stopped')
        item.clock.advance(item.intent_settings.speech_end_hold_seconds + .1)
        refresh(item)
    worker = threading.Thread(target=finish_speaking)
    worker.start()
    voice.play_output(*voice._play_queue.get_nowait())
    worker.join()
    assert played and item.agent.logger.get(result.output_id)['delivery_status'] == 'DELIVERED'
    item.close()


def test_focus_resumed_before_output_rejects_without_waiting(tmp_path):
    item, voice, played, events = live(tmp_path, recheck=5)
    result = item.agent.tick()
    generated(voice, result, 'tts')
    item.clock.advance(1)
    refresh(item)
    wait = json.loads(RAW)
    wait.update(intent='RESUMING_ACTIVITY', decision='WAIT', reason='typing again')
    ticket = item.begin_analysis([dict(image=pixels(), timestamp=(item.clock.now() + timedelta(seconds=d)).timestamp())
                                  for d in (-10, -5, 0)])
    item.accept_result(ticket, dict(raw=json.dumps(wait), error=None, latency_s=1))
    started = time.monotonic()
    voice.play_output(*voice._play_queue.get_nowait())
    assert time.monotonic() - started < 1  # VLM WAIT는 일시적 보류가 아니다.
    assert not played and item.agent.logger.get(result.output_id)['delivery_status'] == 'FAILED'
    assert not any(e['type'] == 'notification_recheck_wait' for e in events)
    item.close()


@pytest.mark.parametrize('max_age,delay,expected', [(20.0, 15, True), (10.0, 15, False), (20.0, 25, False)])
def test_observation_delay_between_10_and_20_seconds(tmp_path, max_age, delay, expected):
    item, voice, played, _ = live(tmp_path, max_age=max_age, recheck=.2)
    result = item.agent.tick()
    assert result.action.value == 'INTERVENE'
    generated(voice, result, 'slow')
    item.clock.advance(delay)  # 추론 4.5~6초 + 음성 생성/Task 조회 지연을 모사
    refresh(item)
    voice.play_output(*voice._play_queue.get_nowait())
    assert bool(played) is expected
    status = item.agent.logger.get(result.output_id)['delivery_status']
    assert status == ('DELIVERED' if expected else 'FAILED')
    item.close()


def test_playback_yields_when_general_conversation_starts(tmp_path):
    item, voice, _, events = live(tmp_path)
    result = item.agent.tick()
    assert item.agent.prepare_playback(result.output_id)
    voice._playing_output_id = result.output_id

    def fake_play(pcm, device, stop, on_started=None):
        on_started(dict(audio_started_at=item.clock.now().isoformat(), timing_source='test'))
        item.session.is_responding = True  # 재생 중 본 앱 대화 응답 시작
        return not stop.wait(2) and True
    with patch('proactive_v2.visual_intent_live.play_pcm', side_effect=fake_play):
        assert not item._play(b'\0\0', None, voice.stop)
    assert item.speech_stats['yielded'] == 1 and item.speech_stats['playback_started'] == 1
    assert any(e['type'] == 'playback_yielded' and e['reason'] == 'conversation_started' for e in events)
    latency = next(e for e in events if e['type'] == 'speech_latency')
    assert latency['capture_to_audio_s'] is not None and latency['observation_max_age_seconds'] == 20.0
    item.close()


def test_speech_latency_breakdown():
    from proactive_v2.visual_intent_live import speech_latency
    record = dict(situation=dict(observation_at='2026-10-28T06:00:00+00:00'), timestamp='2026-10-28T06:00:06+00:00',
                  pre_playback_at='2026-10-28T06:00:09+00:00')
    value = speech_latency(record, '2026-10-28T06:00:09.200000+00:00')
    assert value == dict(capture_to_decision_s=6.0, decision_to_pre_playback_s=3.0, pre_playback_to_audio_s=.2,
                         capture_to_audio_s=9.2, observation_age_at_pre_playback_s=9.0)
    assert speech_latency({}, 'bad')['capture_to_audio_s'] is None
