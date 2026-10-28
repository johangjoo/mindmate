"""시간 가중 관측을 안정적인 Feature 스키마로 변환한다.

표본 수를 세는 평균 대신 각 관측의 유지 시간을 적분한다. 관측은 다음 표본까지,
최대 max_sample_gap_seconds 동안만 유효하다. 관측되지 않은 공백은 UNKNOWN이다.
"""

from datetime import datetime, timedelta
import math
from typing import Any

from .clock import Clock, utc
from .config import Settings
from .context import ContextManager
from .models import InterruptibilityFeatures, SensorSnapshot


Series = list[tuple[datetime, Any]]
_CAMERA_FIELDS = ("person_count", "motion_score", "activity_state", "objects", "posture", "presence_source", "upper_body_motion", "pose_observed", "observed_activity_duration_sec")
_AUDIO_FIELDS = ("speech_activity", "sound_rms", "sound_kind", "sound_event", "sound_event_score")


class FeatureExtractor:
    """Context만 읽으며 하드웨어·기억·출력 시스템에 의존하지 않는다."""

    def __init__(self, settings: Settings, clock: Clock) -> None:
        self.settings, self.clock = settings, clock

    def _series(self, history: tuple[SensorSnapshot, ...], field: str) -> Series:
        camera = field in _CAMERA_FIELDS
        result: Series = []
        for snapshot in history:
            available = snapshot.camera_available if camera else snapshot.audio_available
            confidence = snapshot.camera_confidence if camera else snapshot.audio_confidence
            channel_confidence_reported = confidence is not None
            confidence = snapshot.confidence if confidence is None else confidence
            channel_fields = _CAMERA_FIELDS if camera else _AUDIO_FIELDS
            reported = (available is not None or channel_confidence_reported
                        or any(getattr(snapshot, name) is not None for name in channel_fields))
            if not reported:
                continue
            invalid = available is False or (confidence is not None and confidence < self.settings.min_confidence)
            if field == 'person_count' and snapshot.presence_source == 'unknown':
                invalid = True
            if field == 'motion_score' and snapshot.presence_source is not None and snapshot.motion_score is None:
                invalid = True
            if field == 'sound_event_score' and snapshot.sound_event is not None and snapshot.sound_event_score is None:
                invalid = True
            if field in ('upper_body_motion', 'observed_activity_duration_sec') and snapshot.pose_observed is True and getattr(snapshot, field) is None:
                invalid = True
            if field in ('activity_state', 'posture', 'sound_event') and getattr(snapshot, field) == 'unknown':
                invalid = True
            value = None if invalid else getattr(snapshot, field)
            if value is None and not invalid:
                continue
            timestamp = utc(snapshot.timestamp)
            if result and result[-1][0] == timestamp:
                result[-1] = (timestamp, value)
            else:
                result.append((timestamp, value))
        return result

    def _latest(self, series: Series, now: datetime) -> tuple[Any, float | None]:
        if not series:
            return None, None
        timestamp, value = series[-1]
        age = (now - timestamp).total_seconds()
        return (value if 0 <= age <= self.settings.sensor_max_age_seconds else None), age

    def _weighted(self, series: Series, now: datetime) -> tuple[float | None, float]:
        start = now - timedelta(seconds=self.settings.window_seconds)
        weighted, covered = 0.0, 0.0
        gap = timedelta(seconds=self.settings.max_sample_gap_seconds)
        for index, (timestamp, value) in enumerate(series):
            if value is None:
                continue
            next_time = series[index + 1][0] if index + 1 < len(series) else now
            end = min(next_time, timestamp + gap, now)
            seconds = max(0.0, (end - max(timestamp, start)).total_seconds())
            weighted += float(value) * seconds
            covered += seconds
        coverage = min(1.0, covered / self.settings.window_seconds)
        mean = weighted / covered if covered > 0 and coverage >= self.settings.min_window_coverage else None
        return mean, coverage

    def _duration(self, series: Series, now: datetime, predicate: Any) -> float | None:
        """마지막 정상 관측부터 역방향으로 연결된 실제 관측 구간만 계산한다."""
        latest, _ = self._latest(series, now)
        if latest is None or not predicate(latest):
            return None if latest is None else 0.0
        if (now - series[-1][0]).total_seconds() > self.settings.max_sample_gap_seconds:
            return None
        start = series[-1][0]
        for index in range(len(series) - 2, -1, -1):
            timestamp, value = series[index]
            if value is None or not predicate(value):
                break
            if (start - timestamp).total_seconds() > self.settings.max_sample_gap_seconds:
                break
            start = timestamp
        return (now - start).total_seconds()

    def _transition(self, series: Series, now: datetime, *, presence: bool = False) -> tuple[str | None, float | None]:
        if self._latest(series, now)[0] is None:
            return None, None
        for index in range(len(series) - 1, 0, -1):
            timestamp, value = series[index]
            previous_time, previous = series[index - 1]
            if value is None or previous is None or (timestamp - previous_time).total_seconds() > self.settings.max_sample_gap_seconds:
                break
            changed = bool(value) != bool(previous) if presence else value != previous
            if changed:
                transition = ("returned" if value > 0 else "left") if presence else f"{previous}->{value}"
                return transition, (now - timestamp).total_seconds()
        return None, None

    def extract(self, context: ContextManager) -> InterruptibilityFeatures:
        """부분 입력은 각 필드의 관측 시각을 보존하고 오래된 필수 Feature는 None으로 만든다."""
        now, history = utc(self.clock.now()), context.history()
        persons = self._series(history, "person_count")
        audio = self._series(history, "speech_activity")
        sound = self._series(history, "sound_rms")
        motion = self._series(history, "motion_score")
        activity = self._series(history, "activity_state")
        person_count, camera_age = self._latest(persons, now)
        speech, audio_age = self._latest(audio, now)
        sound_now, sound_age = self._latest(sound, now)
        motion_now, motion_age = self._latest(motion, now)
        activity_now, _ = self._latest(activity, now)
        speech_ratio, audio_coverage = self._weighted(audio, now)
        mean_sound, sound_coverage = self._weighted(sound, now)
        loud_series = [(at, value >= self.settings.sound_block_rms if value is not None else None)
                       for at, value in sound]
        loud_ratio, _ = self._weighted(loud_series, now)
        mean_motion, camera_coverage = self._weighted(motion, now)
        transition, transition_age = self._transition(activity, now)
        presence_transition, presence_age = self._transition(persons, now, presence=True)
        motion_change = None
        if motion_now is not None and len(motion) >= 2:
            prev_time, prev = motion[-2]
            if prev is not None and (motion[-1][0] - prev_time).total_seconds() <= self.settings.max_sample_gap_seconds:
                motion_change = float(motion_now) - float(prev)
        posture_series = self._series(history, "posture")
        posture_transition, posture_age = self._transition(posture_series, now)
        joint, joint_age = self._latest(self._series(history, "upper_body_motion"), now)
        values = dict(
            upper_body_motion=joint, pose_data_age_sec=joint_age,
            posture_transition=posture_transition, time_since_posture_transition_sec=posture_age,
            activity_duration_sec=(self._latest(self._series(history, "observed_activity_duration_sec"), now)[0]
                                   if self.settings.pose_context_enabled else self._duration(activity, now, lambda value: value == activity_now)),
            sound_event=self._latest(self._series(history, 'sound_event'), now)[0],
            sound_event_score=self._latest(self._series(history, 'sound_event_score'), now)[0],
            sound_event_age_sec=self._latest(self._series(history, 'sound_event'), now)[1],
            motion_now=motion_now, motion_data_age_sec=motion_age,
            objects=self._latest(self._series(history, 'objects'), now)[0],
            posture=self._latest(self._series(history, 'posture'), now)[0],
            sound_kind=self._latest(self._series(history, 'sound_kind'), now)[0],
            presence_source=self._latest(self._series(history, 'presence_source'), now)[0],
            person_present=person_count > 0 if person_count is not None else None,
            person_count=person_count, speech_active_now=speech,
            speech_ratio_60s=speech_ratio if speech is not None else None,
            silence_duration_sec=self._duration(audio, now, lambda value: value is False),
            mean_motion_60s=mean_motion if motion_now is not None else None,
            motion_change=motion_change,
            inactivity_seconds=self._duration(motion, now, lambda value: value <= self.settings.inactivity_motion_threshold),
            activity_state=activity_now, activity_transition=transition,
            time_since_transition_sec=transition_age, presence_transition=presence_transition,
            time_since_presence_transition_sec=presence_age,
            camera_data_age_sec=camera_age, audio_data_age_sec=audio_age,
            sound_rms_now=sound_now,
            # 디지털 완전 무음의 -inf는 JSON/학습 수치로 만들지 않고 null로 둔다.
            sound_dbfs_now=20 * math.log10(sound_now) if sound_now is not None and sound_now > 0 else None,
            mean_sound_rms_60s=mean_sound if sound_now is not None else None,
            loud_sound_now=sound_now >= self.settings.sound_block_rms if sound_now is not None else None,
            loud_sound_ratio_60s=loud_ratio if sound_now is not None else None,
            quiet_sound_duration_sec=self._duration(sound, now, lambda value: value < self.settings.sound_block_rms),
            sound_data_age_sec=sound_age,
        )
        validity = {name: value is not None for name, value in values.items()}
        return InterruptibilityFeatures(now, feature_schema_version='4.0' if self.settings.pose_context_enabled else '3.0' if self.settings.require_motion_features else '2.0',
                                        analysis_window_seconds=self.settings.window_seconds,
                                        camera_window_coverage=camera_coverage,
                                        audio_window_coverage=audio_coverage,
                                        sound_window_coverage=sound_coverage,
                                        feature_validity=validity, **values)
