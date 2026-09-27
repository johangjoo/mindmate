from __future__ import annotations

import copy
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "proactive"
sys.path.insert(0, str(ROOT))

from app.config import load_settings
from app.models import ActionType
from app.models import AudioObservation, Decision, Observation, Situation, VisualObservation
from app.pipeline import ProactivePipeline
from app.perception import ModelStatus, VisualPerceptor
from scenarios import build_scenario
from app.state import TemporalState
from app.ui import draw_debug


class PipelineScenarioTests(unittest.TestCase):
    def setUp(self):
        self.settings = load_settings(ROOT)

    def run_scenario(self, name: str):
        pipeline = ProactivePipeline(self.settings, write_log=False)
        outputs = []
        for observation in build_scenario(name, long_seconds=self.settings.thresholds["long_activity_seconds"]).observations:
            outputs.append(pipeline.process(observation))
        return outputs, pipeline

    def test_arrival_creates_event(self):
        outputs, _ = self.run_scenario("arrival")
        self.assertIn("user_appeared", [event.kind for event in outputs[-1][0]])

    def test_no_trigger_defaults_to_wait(self):
        outputs, _ = self.run_scenario("arrival")
        self.assertEqual(ActionType.WAIT, outputs[0][3].action)

    def test_long_work_suggests_break(self):
        outputs, _ = self.run_scenario("long_work")
        self.assertIn("long_work", [trigger.kind for trigger in outputs[-1][1]])
        self.assertEqual(ActionType.SPEAK, outputs[-1][3].action)

    def test_conversation_forces_wait(self):
        outputs, _ = self.run_scenario("conversation")
        self.assertTrue(any("do_not_disturb" in [trigger.kind for trigger in item[1]] for item in outputs))
        relevant = [item for item in outputs if "do_not_disturb" in [trigger.kind for trigger in item[1]]]
        self.assertTrue(all(item[3].action == ActionType.WAIT for item in relevant))

    def test_possible_accident_does_not_repeat_immediate_safety_question(self):
        outputs, _ = self.run_scenario("accident")
        immediate = [item for item in outputs if "loud_impact_check" in [trigger.kind for trigger in item[1]]]
        triggered = [item for item in outputs if "possible_accident" in [trigger.kind for trigger in item[1]]]
        self.assertTrue(immediate)
        self.assertTrue(triggered)
        self.assertEqual(ActionType.ALERT, immediate[0][3].action)
        self.assertEqual("방금 큰 소리가 났는데, 괜찮으신가요?", immediate[0][3].utterance)
        self.assertEqual(ActionType.WAIT, triggered[0][3].action)
        self.assertIsNone(triggered[0][3].utterance)

    def test_high_probability_impact_asks_without_visual_fall(self):
        outputs, _ = self.run_scenario("loud_impact")
        decision = outputs[-1][3]
        self.assertIn("loud_impact_check", [trigger.kind for trigger in outputs[-1][1]])
        self.assertEqual(ActionType.ALERT, decision.action)
        self.assertEqual("방금 큰 소리가 났는데, 괜찮으신가요?", decision.utterance)

    def test_dropped_object_is_not_accident(self):
        outputs, _ = self.run_scenario("dropped_object")
        self.assertFalse(any("possible_accident" in [trigger.kind for trigger in item[1]] for item in outputs))

    def test_same_intervention_is_cooled_down(self):
        pipeline = ProactivePipeline(self.settings, write_log=False)
        first = build_scenario("long_work", long_seconds=self.settings.thresholds["long_activity_seconds"])
        for observation in first.observations:
            output = pipeline.process(observation)
        self.assertEqual(ActionType.SPEAK, output[3].action)
        later = copy.deepcopy(first.observations[-1])
        later.timestamp += timedelta(seconds=1)
        output = pipeline.process(later)
        self.assertEqual(ActionType.WAIT, output[3].action)

    def test_musical_behavior_asks_about_song(self):
        outputs, _ = self.run_scenario("music")
        decision = outputs[-1][3]
        self.assertEqual(ActionType.ASK, decision.action)
        self.assertEqual("음악 관련 작업을 하고 계신가요?", decision.utterance)

    def test_typing_waits_then_asks_only_once_per_activity(self):
        now = datetime.now().replace(microsecond=0)
        self.settings.thresholds["long_activity_seconds"] = 30.0
        pipeline = ProactivePipeline(self.settings, write_log=False)

        def typing_observation(seconds: float) -> Observation:
            return Observation(
                now + timedelta(seconds=seconds),
                VisualObservation(1, "sitting", near_desk=True, objects=["laptop"], confidence=0.9),
                AudioObservation(keyboard=0.8),
            )

        before_wait = pipeline.process(typing_observation(0))
        after_wait = pipeline.process(typing_observation(self.settings.thresholds["work_confirmation_seconds"] + 1))
        repeated = pipeline.process(typing_observation(self.settings.thresholds["work_confirmation_seconds"] + 2))

        self.assertNotIn("possible_desk_work", [item.kind for item in before_wait[1]])
        self.assertIn("possible_desk_work", [item.kind for item in after_wait[1]])
        self.assertEqual(ActionType.ASK, after_wait[3].action)
        self.assertEqual("지금 타이핑하고 계신 것 같은데, 작업 중인가요?", after_wait[3].utterance)
        self.assertNotIn("possible_desk_work", [item.kind for item in repeated[1]])

    def test_typing_audio_can_confirm_work_without_detected_desk_object(self):
        now = datetime.now().replace(microsecond=0)
        self.settings.thresholds["long_activity_seconds"] = 30.0
        pipeline = ProactivePipeline(self.settings, write_log=False)

        def audio_only_typing(seconds: float) -> Observation:
            return Observation(
                now + timedelta(seconds=seconds),
                VisualObservation(0, "unknown", near_desk=False, objects=[]),
                AudioObservation(keyboard=0.30),
            )

        pipeline.process(audio_only_typing(0))
        result = pipeline.process(audio_only_typing(self.settings.thresholds["work_confirmation_seconds"] + 0.1))

        self.assertEqual("desk_work", pipeline.state.activity)
        self.assertIn("possible_desk_work", [item.kind for item in result[1]])
        self.assertEqual("지금 타이핑하고 계신 것 같은데, 작업 중인가요?", result[3].utterance)

    def test_music_audio_can_ask_without_detected_person_or_posture(self):
        now = datetime.now().replace(microsecond=0)
        pipeline = ProactivePipeline(self.settings, write_log=False)

        def audio_only_music(seconds: float) -> Observation:
            return Observation(
                now + timedelta(seconds=seconds),
                VisualObservation(0, "unknown", near_desk=False, objects=[]),
                AudioObservation(humming=0.80),
            )

        pipeline.process(audio_only_music(0))
        result = pipeline.process(audio_only_music(self.settings.thresholds["musical_activity_seconds"] + 1))

        self.assertEqual("musical_activity", pipeline.state.activity)
        self.assertIn("musical_behavior", [item.kind for item in result[1]])
        self.assertEqual("음악 관련 작업을 하고 계신가요?", result[3].utterance)

    def test_sigh_audio_can_ask_without_detected_person_or_posture(self):
        now = datetime.now().replace(microsecond=0)
        pipeline = ProactivePipeline(self.settings, write_log=False)
        observation = Observation(
            now,
            VisualObservation(0, "unknown", near_desk=False, objects=[]),
            AudioObservation(sigh=0.70),
        )

        result = pipeline.process(observation)

        self.assertIn("possible_fatigue", [item.kind for item in result[1]])
        self.assertEqual(ActionType.ASK, result[3].action)
        self.assertEqual("조금 피곤하신가요?", result[3].utterance)

    def test_long_work_and_head_down_without_sigh_do_not_trigger_fatigue(self):
        now = datetime.now().replace(microsecond=0)
        pipeline = ProactivePipeline(self.settings, write_log=False)
        first = Observation(
            now,
            VisualObservation(1, "sitting", head_down=0.9),
            AudioObservation(keyboard=0.8),
        )
        later = Observation(
            now + timedelta(seconds=self.settings.thresholds["long_activity_seconds"] + 1),
            VisualObservation(1, "sitting", head_down=0.9),
            AudioObservation(keyboard=0.8),
        )

        pipeline.process(first)
        result = pipeline.process(later)

        self.assertNotIn("possible_fatigue", [item.kind for item in result[1]])

    def test_music_class_audio_can_ask_without_visual_detection(self):
        now = datetime.now().replace(microsecond=0)
        pipeline = ProactivePipeline(self.settings, write_log=False)

        def music(seconds: float) -> Observation:
            return Observation(
                now + timedelta(seconds=seconds),
                VisualObservation(),
                AudioObservation(music=0.70),
            )

        pipeline.process(music(0))
        result = pipeline.process(music(self.settings.thresholds["musical_activity_seconds"] + 1))

        self.assertIn("musical_behavior", [item.kind for item in result[1]])
        self.assertEqual("음악 관련 작업을 하고 계신가요?", result[3].utterance)

    def test_voice_audio_enables_do_not_disturb_without_detected_people(self):
        now = datetime.now().replace(microsecond=0)
        pipeline = ProactivePipeline(self.settings, write_log=False)
        observation = Observation(
            now,
            VisualObservation(0, "unknown", near_desk=False, objects=[]),
            AudioObservation(voice=0.90, conversation=0.90),
        )

        pipeline.process(observation)
        result = pipeline.process(Observation(
            now + timedelta(seconds=1),
            VisualObservation(0, "unknown", near_desk=False, objects=[]),
            AudioObservation(voice=0.90, conversation=0.90),
        ))

        self.assertEqual("conversation", pipeline.state.activity)
        self.assertIn("do_not_disturb", [item.kind for item in result[1]])

    def test_loud_impact_uses_more_sensitive_probability(self):
        now = datetime.now().replace(microsecond=0)
        pipeline = ProactivePipeline(self.settings, write_log=False)
        observation = Observation(
            now,
            VisualObservation(1, "standing", near_desk=False, objects=[]),
            AudioObservation(impact=0.71),
        )

        result = pipeline.process(observation)

        self.assertIn("loud_impact_check", [item.kind for item in result[1]])
        self.assertEqual("방금 큰 소리가 났는데, 괜찮으신가요?", result[3].utterance)

    def test_slightly_stricter_voice_and_tapping_thresholds(self):
        now = datetime.now().replace(microsecond=0)
        pipeline = ProactivePipeline(self.settings, write_log=False)
        observation = Observation(
            now,
            VisualObservation(1, "standing", near_desk=False, objects=[]),
            AudioObservation(voice=0.50, repetitive_tapping=0.60),
        )

        pipeline.process(observation)

        self.assertEqual("present", pipeline.state.activity)

    def test_imminent_schedule_is_used(self):
        now = datetime.now().replace(microsecond=0)
        memory = {"schedules": [{"title": "발표", "start": (now + timedelta(minutes=10)).isoformat()}], "preferences": {}}
        pipeline = ProactivePipeline(self.settings, memory=memory, write_log=False)
        observation = build_scenario("arrival", start=now).observations[0]
        output = pipeline.process(observation)
        self.assertIn("schedule_imminent", [trigger.kind for trigger in output[1]])

    def test_required_model_failure_raises_korean_error(self):
        perceptor = VisualPerceptor.__new__(VisualPerceptor)
        perceptor.settings = {"require_all_models": True}
        perceptor.status = [ModelStatus("테스트 모델", False, "가중치 없음")]
        with self.assertRaisesRegex(RuntimeError, "필수 시각 모델"):
            perceptor._raise_if_required_model_failed()

    def test_korean_debug_ui_renders(self):
        import numpy as np

        now = datetime.now().replace(microsecond=0)
        observation = Observation(now, VisualObservation(1, "sitting", objects=["cell phone"]), AudioObservation(voice=0.8))
        state = TemporalState(person_present=True, activity="desk_work", activity_started_at=now)
        situation = Situation("사용자가 책상에서 작업 중입니다.", [], 0.8, [], 0.5, ActionType.WAIT, "long_work")
        decision = Decision(ActionType.WAIT, "대화 중이므로 기다림")
        frame = np.zeros((480, 960, 3), dtype=np.uint8)
        rendered = draw_debug(frame, observation, state, situation, decision)
        self.assertEqual(frame.shape, rendered.shape)
        self.assertGreater(int(rendered.sum()), 0)

    def test_pose_classifier_uses_joint_geometry(self):
        from types import SimpleNamespace

        def point(x, y):
            return SimpleNamespace(x=x, y=y, visibility=1.0)

        standing = VisualPerceptor._classify_posture(
            point(.4, .2), point(.6, .2), point(.4, .4), point(.6, .4),
            point(.4, .65), point(.6, .65), point(.4, .9), point(.6, .9),
        )
        sitting = VisualPerceptor._classify_posture(
            point(.4, .2), point(.6, .2), point(.4, .4), point(.6, .4),
            point(.4, .65), point(.6, .65), point(.65, .65), point(.85, .65),
        )
        lying = VisualPerceptor._classify_posture(
            point(.2, .4), point(.2, .5), point(.6, .45), point(.6, .55),
            point(.75, .45), point(.75, .55), point(.9, .45), point(.9, .55),
        )
        self.assertEqual((standing, sitting, lying), ("standing", "sitting", "lying"))


if __name__ == "__main__":
    unittest.main()
