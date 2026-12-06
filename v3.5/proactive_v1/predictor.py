"""기억 내용과 독립적인 V1 규칙 정책. 향후 ML 모델도 동일 계약을 구현한다."""

from typing import Protocol

from .config import Settings
from .models import InterruptibilityFeatures, Prediction, PredictionValue


class InterruptibilityPredictor(Protocol):
    def predict(self, features: InterruptibilityFeatures) -> Prediction: ...


class RuleBasedPredictor:
    """부재/발화/명시적 작업은 보수적으로 피하고 미관측은 UNKNOWN으로 돌린다."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def predict(self, features: InterruptibilityFeatures) -> Prediction:
        f, s = features, self.settings
        if (f.person_present is None or f.speech_active_now is None
                or f.camera_data_age_sec is None or f.audio_data_age_sec is None
                or not 0 <= f.camera_data_age_sec <= s.sensor_max_age_seconds
                or not 0 <= f.audio_data_age_sec <= s.sensor_max_age_seconds):
            return Prediction(PredictionValue.UNKNOWN, "사용자 존재/음성의 최신 관측이 부족합니다.")
        if f.person_present is False:
            return Prediction(PredictionValue.NO, "사용자가 현재 감지되지 않았습니다.")
        if f.speech_active_now:
            return Prediction(PredictionValue.NO, "현재 음성 활동이 있습니다.")
        if s.require_motion_features:
            if (f.motion_now is None or f.motion_change is None or f.motion_data_age_sec is None
                    or not 0 <= f.motion_data_age_sec <= s.sensor_max_age_seconds):
                return Prediction(PredictionValue.UNKNOWN, "움직임/변화량의 최신 관측이 부족합니다.")
            if f.motion_now < s.motion_min_threshold:
                return Prediction(PredictionValue.NO, f"움직임 {f.motion_now:.3f} < 개인화 하한 {s.motion_min_threshold:g}: 대기합니다. 집중을 단정한 결과는 아닙니다.")
            if s.motion_block_threshold < 1 and f.motion_now >= s.motion_block_threshold:
                return Prediction(PredictionValue.NO, f"화면 움직임 {f.motion_now:.3f} ≥ 기준 {s.motion_block_threshold:g}: 잠시 기다립니다.")
            if s.motion_change_threshold < 1 and abs(f.motion_change) >= s.motion_change_threshold:
                return Prediction(PredictionValue.NO, f"움직임 변화 {f.motion_change:+.3f}의 절댓값 ≥ 기준 {s.motion_change_threshold:g}: 전환이 안정되기를 기다립니다.")
        use_sound = s.require_sound_features or f.sound_data_age_sec is not None or f.sound_rms_now is not None
        if use_sound:
            if (f.sound_rms_now is None or f.sound_data_age_sec is None
                    or not 0 <= f.sound_data_age_sec <= s.sensor_max_age_seconds):
                return Prediction(PredictionValue.UNKNOWN, "소리 크기의 최신 관측이 부족합니다.")
            if f.sound_rms_now >= s.sound_block_rms:
                return Prediction(PredictionValue.NO, f"현재 소리 크기 RMS가 차단 기준 {s.sound_block_rms:g} 이상입니다.")
            if f.loud_sound_ratio_60s is not None and f.loud_sound_ratio_60s >= s.sustained_loud_sound_ratio:
                return Prediction(PredictionValue.NO, "최근 관측 구간에 큰 소리가 지속되었습니다.")
        if f.speech_ratio_60s is not None and f.speech_ratio_60s >= s.sustained_speech_ratio:
            return Prediction(PredictionValue.NO, "최근 관측 구간에 음성 활동이 지속되었습니다.")
        if s.pose_context_enabled and f.upper_body_motion is not None and f.pose_data_age_sec is not None and 0 <= f.pose_data_age_sec <= s.sensor_max_age_seconds:
            if f.upper_body_motion >= s.upper_body_block_threshold:
                return Prediction(PredictionValue.NO, "상체 관절 움직임이 커서 안정되기를 기다립니다.")
            if f.posture_transition and f.time_since_posture_transition_sec is not None and f.time_since_posture_transition_sec < s.pose_transition_settle_seconds:
                return Prediction(PredictionValue.NO, "자세 전환 직후이므로 잠시 기다립니다.")
        if f.activity_state in s.work_states:
            return Prediction(PredictionValue.NO, "센서가 작업 활동의 지속을 보고했습니다.")
        if f.silence_duration_sec is None:
            return Prediction(PredictionValue.UNKNOWN, "연속적으로 관측한 무음 구간이 부족합니다.")
        if f.silence_duration_sec < s.quiet_seconds:
            return Prediction(PredictionValue.NO, "충분한 무음 시간을 아직 관측하지 못했습니다.")
        quiet_duration = f.silence_duration_sec
        if use_sound:
            if f.quiet_sound_duration_sec is None:
                return Prediction(PredictionValue.UNKNOWN, "연속적으로 관측한 작은 소리 구간이 부족합니다.")
            quiet_duration = min(quiet_duration, f.quiet_sound_duration_sec)
            if quiet_duration < s.quiet_seconds:
                return Prediction(PredictionValue.NO, "충분한 조용한 시간을 아직 관측하지 못했습니다.")
        if (s.pose_context_enabled and f.upper_body_motion is not None
                and f.pose_data_age_sec is not None and 0 <= f.pose_data_age_sec <= s.sensor_max_age_seconds
                and f.upper_body_motion <= s.upper_body_still_threshold
                and f.activity_transition == 'upper_body_active->upper_body_still'
                and f.time_since_transition_sec is not None
                and s.pose_transition_settle_seconds <= f.time_since_transition_sec <= s.transition_max_age_seconds):
            return Prediction(PredictionValue.YES, "상체 움직임이 잦아든 안정된 전환과 조용한 구간을 관측했습니다. 휴식/집중을 단정하지 않습니다.")
        rest_transition = False
        if f.activity_transition and "->" in f.activity_transition:
            before, after = f.activity_transition.split("->", 1)
            rest_transition = before in s.work_states and after in s.rest_states
        if (rest_transition and f.time_since_transition_sec is not None
                and 0 <= f.time_since_transition_sec <= s.transition_max_age_seconds):
            return Prediction(PredictionValue.YES, "작업에서 휴식으로의 전환과 연속 무음을 관측했습니다.")
        if (f.presence_transition == "returned" and f.time_since_presence_transition_sec is not None
                and 0 <= f.time_since_presence_transition_sec <= s.transition_max_age_seconds):
            return Prediction(PredictionValue.YES, "사용자 복귀와 최신 무음 구간을 관측했습니다.")
        sound_history_ok = (not use_sound or (f.loud_sound_ratio_60s is not None
                                             and f.loud_sound_ratio_60s <= s.quiet_loud_sound_ratio))
        if (quiet_duration >= s.fallback_silence_seconds and f.speech_ratio_60s is not None
                and f.speech_ratio_60s <= s.quiet_speech_ratio and sound_history_ok):
            reason = ("연속 무음/작은 소리와 낮은 최근 음성/큰 소리 비율을 관측했습니다." if use_sound
                      else "충분한 연속 무음과 낮은 최근 음성 비율을 관측했습니다.")
            return Prediction(PredictionValue.YES, reason)
        return Prediction(PredictionValue.UNKNOWN, "개입 시점의 근거가 부족합니다. 움직임만으로 집중을 추정하지 않습니다.")


class RestEvidencePredictor:
    """휴식 근거 판단과 현재 센서 gate를 결합한다. 무음만으로 휴식으로 대체하지 않는다."""

    def __init__(self, settings: Settings, temporal, clock) -> None:
        self.settings, self.temporal, self.clock = settings, temporal, clock

    def predict(self, features: InterruptibilityFeatures) -> Prediction:
        f, s = features, self.settings
        ages = (f.camera_data_age_sec, f.audio_data_age_sec, f.sound_data_age_sec)
        if any(age is None or not 0 <= age <= s.sensor_max_age_seconds for age in ages):
            return Prediction(PredictionValue.UNKNOWN, '최신 카메라/음성/소리 관측이 부족합니다.')
        if f.person_count != 1 or f.person_present is not True or f.speech_active_now is not False:
            return Prediction(PredictionValue.NO, '단일 사용자 존재 또는 발화 종료가 확인되지 않았습니다.')
        if f.sound_rms_now is None or f.sound_rms_now >= s.sound_block_rms:
            return Prediction(PredictionValue.NO, '현재 소리 크기 때문에 대기합니다.')
        context = self.temporal.evaluate(self.clock.now())
        return Prediction(PredictionValue.YES if context['rest_candidate'] else PredictionValue.UNKNOWN,
                          context['reason'])


def motion_band(value: float | None) -> str:
    """수집 분포 표시용 고정 구간. 활동/집중도를 뜻하지 않는다."""
    if value is None or not 0 <= value <= 1:
        return 'unknown'
    return 'low' if value < .05 else 'medium' if value < .3 else 'high'


def predict_research_probe(f: InterruptibilityFeatures, s: Settings, quiet_seconds: float) -> Prediction:
    """연구 수집 질문의 최소 조건. 운영 예측을 유지하면서 움직임/활동이 다양한 표본을 얻는다.

    집중도나 작업 상태로 정답을 만들지 않는다. 현재 발화·큰 소리·부재·필수 관측
    부족은 막는다. 실제 알림은 별도로 받은 사용자 YES가 있어야 전달한다.
    """
    ages = (f.camera_data_age_sec, f.audio_data_age_sec)
    if f.person_present is None or f.speech_active_now is None or any(age is None or not 0 <= age <= s.sensor_max_age_seconds for age in ages):
        return Prediction(PredictionValue.UNKNOWN, '연구 질문에 필요한 최신 존재/음성 관측이 부족합니다.')
    if not f.person_present or f.speech_active_now:
        return Prediction(PredictionValue.NO, '부재 또는 현재 발화 중이므로 연구 질문을 기다립니다.')
    if s.require_motion_features and (f.motion_now is None or f.motion_change is None or f.motion_data_age_sec is None
            or not 0 <= f.motion_data_age_sec <= s.sensor_max_age_seconds):
        return Prediction(PredictionValue.UNKNOWN, '움직임 관측이 부족해 연구 질문을 기다립니다.')
    use_sound = s.require_sound_features or f.sound_rms_now is not None or f.sound_data_age_sec is not None
    if use_sound:
        if f.sound_rms_now is None or f.sound_data_age_sec is None or not 0 <= f.sound_data_age_sec <= s.sensor_max_age_seconds:
            return Prediction(PredictionValue.UNKNOWN, '연구 질문에 필요한 소리 크기 관측이 부족합니다.')
        if f.sound_rms_now >= s.sound_block_rms:
            return Prediction(PredictionValue.NO, '현재 큰 소리 때문에 연구 질문을 기다립니다.')
    duration = f.silence_duration_sec
    if use_sound:
        duration = min(duration, f.quiet_sound_duration_sec) if duration is not None and f.quiet_sound_duration_sec is not None else None
    if duration is None:
        return Prediction(PredictionValue.UNKNOWN, '연구 질문 전 연속적인 조용한 관측이 부족합니다.')
    if duration < quiet_seconds:
        return Prediction(PredictionValue.NO, f'연구 질문 전 조용한 시간 {quiet_seconds:g}초를 기다립니다.')
    if f.speech_ratio_60s is None or (use_sound and f.loud_sound_ratio_60s is None):
        return Prediction(PredictionValue.UNKNOWN, '학습에 필요한 최근 음성/큰 소리 비율을 모으고 있습니다. 관측 준비가 끝나면 질문합니다.')
    return Prediction(PredictionValue.YES, '다양한 움직임/활동의 사용자 허용 응답을 수집하는 연구 질문입니다.')
