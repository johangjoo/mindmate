from __future__ import annotations

"""원시 영상·오디오를 파이프라인 공통 Observation 형식으로 변환합니다.

하드웨어 접근은 devices/hardware 모듈이 담당합니다. 이 파일은 전달받은 배열만
처리하므로 Pi용 카메라 백엔드를 추가해도 인식 규칙은 그대로 재사용할 수 있습니다.
"""

import os
import csv
import logging
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import AudioObservation, VisualObservation


@dataclass
class ModelStatus:
    """선택 모델 하나의 초기화 성공 여부와 사용자용 설명."""
    name: str
    available: bool
    detail: str


class VisualPerceptor:
    """OpenCV 기본 관찰과 선택 모델을 감싸는 교체 가능한 시각 어댑터."""

    def __init__(self, settings: dict[str, Any]):
        self.settings = settings
        self.previous_gray = None
        self.pose = None
        self.mp = None
        self.detector = None
        self.cached_person_count = 0
        self.cached_objects: list[str] = []
        self.cached_object_confidence = 0.0
        self.previous_pose_center_y: float | None = None
        self.status: list[ModelStatus] = []
        self._load_optional_models()
        self._raise_if_required_model_failed()

    def _raise_if_required_model_failed(self) -> None:
        """require_all_models가 켜졌을 때 부분 초기화 상태로 실행되는 것을 막습니다."""
        if not self.settings.get("require_all_models", True):
            return
        failed = [f"{item.name}: {item.detail}" for item in self.status if not item.available]
        if failed:
            raise RuntimeError("필수 시각 모델을 불러오지 못했습니다. " + " | ".join(failed))

    def _load_optional_models(self) -> None:
        """설정에 맞는 자세·객체 모델을 로드하고 상태를 기록합니다."""
        # 서드파티 라이브러리의 설정·가중치 캐시도 프로젝트 외부에 생성되지 않게 한다.
        root = Path(__file__).resolve().parents[1]
        yolo_config = root / ".cache" / "ultralytics"
        # Ultralytics는 지정 경로 아래에 다시 Ultralytics 폴더를 만들므로 부모까지 먼저 준비한다.
        (yolo_config / "Ultralytics").mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("YOLO_CONFIG_DIR", str(yolo_config))
        os.environ.setdefault("TORCH_HOME", str(root / ".cache" / "torch"))
        os.environ.setdefault("TFHUB_CACHE_DIR", str(root / ".cache" / "tfhub"))
        try:
            import mediapipe as mp
            model_path = root / "models" / "pose_landmarker_lite.task"
            options = mp.tasks.vision.PoseLandmarkerOptions(
                base_options=mp.tasks.BaseOptions(model_asset_path=str(model_path)),
                running_mode=mp.tasks.vision.RunningMode.IMAGE,
                num_poses=1,
                min_pose_detection_confidence=0.5,
                min_pose_presence_confidence=0.5,
            )
            self.pose = mp.tasks.vision.PoseLandmarker.create_from_options(options)
            self.mp = mp
            self.status.append(ModelStatus("MediaPipe Pose Landmarker Lite", True, "Tasks API 경량 pose 모델"))
        except Exception as error:
            self.status.append(ModelStatus("MediaPipe Pose", False, str(error)))
        if self.settings["model"].get("object_backend") != "yolo26n":
            self.status.append(ModelStatus("YOLO26n", False, "설정에서 비활성화됨"))
            return
        try:
            from ultralytics import YOLO
            weights = root / self.settings["model"]["object_weights"]
            weights.parent.mkdir(parents=True, exist_ok=True)
            self.detector = YOLO(str(weights))
            self.status.append(ModelStatus("YOLO26n", True, "사람과 관심 객체 탐지"))
        except Exception as error:
            self.status.append(ModelStatus("YOLO26n", False, str(error)))

    def observe(self, frame: Any, frame_index: int) -> VisualObservation:
        """BGR 프레임 하나를 분석합니다.

        YOLO는 object_every_n_frames 간격으로만 실행하고 그 사이에는 마지막 객체
        결과를 재사용합니다. Pi에서 속도를 조정할 때 이 설정값을 먼저 높이세요.
        """
        import cv2
        import numpy as np

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        motion = 0.0 if self.previous_gray is None else float(np.mean(cv2.absdiff(gray, self.previous_gray)) / 255.0)
        self.previous_gray = gray
        result = VisualObservation(motion=min(1.0, motion * 4))
        result.person_count = self.cached_person_count
        result.objects = list(self.cached_objects)
        result.confidence = self.cached_object_confidence

        if self.detector is not None and frame_index % self.settings["model"]["object_every_n_frames"] == 0:
            try:
                prediction = self.detector.predict(frame, verbose=False, imgsz=416)[0]
                names = prediction.names
                object_threshold = self.settings["model"]["minimum_confidence"]
                person_threshold = self.settings["model"].get("person_confidence", 0.5)
                labels = [names[int(box.cls.item())] for box in prediction.boxes if float(box.conf.item()) >= object_threshold]
                result.person_count = sum(
                    1 for box in prediction.boxes
                    if names[int(box.cls.item())] == "person" and float(box.conf.item()) >= person_threshold
                )
                # COCO가 제공하는 일상 객체를 넓게 보여 준다. person은 별도 숫자로 표시한다.
                result.objects = sorted({label for label in labels if label != "person"})
                result.confidence = max([float(box.conf.item()) for box in prediction.boxes], default=0.0)
                self.cached_person_count = result.person_count
                self.cached_objects = list(result.objects)
                self.cached_object_confidence = result.confidence
            except Exception as error:
                raise RuntimeError(f"YOLO26n 객체 탐지 중 오류가 발생했습니다: {error}") from error

        if self.pose is not None:
            try:
                rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                pose = self.pose.detect(self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb))
                if pose.pose_landmarks:
                    lm = pose.pose_landmarks[0]
                    left_hip, right_hip = lm[23], lm[24]
                    left_knee, right_knee = lm[25], lm[26]
                    left_ankle, right_ankle = lm[27], lm[28]
                    left_shoulder, right_shoulder = lm[11], lm[12]
                    nose = lm[0]
                    hip_y = (left_hip.y + right_hip.y) / 2
                    shoulder_y = (left_shoulder.y + right_shoulder.y) / 2
                    center_y = (hip_y + shoulder_y) / 2
                    result.person_count = max(1, result.person_count)
                    result.head_down = max(0.0, min(1.0, (nose.y - shoulder_y + 0.20) * 5))
                    result.posture = self._classify_posture(
                        left_shoulder, right_shoulder, left_hip, right_hip,
                        left_knee, right_knee, left_ankle, right_ankle,
                    )
                    result.near_desk = any(item in result.objects for item in ("laptop", "book", "keyboard", "mouse", "dining table"))
                    if self.previous_pose_center_y is not None:
                        result.vertical_drop = max(0.0, min(1.0, (center_y - self.previous_pose_center_y) * 4))
                    self.previous_pose_center_y = center_y
                    result.confidence = max(result.confidence, 0.7)
            except Exception as error:
                raise RuntimeError(f"MediaPipe 자세 추론 중 오류가 발생했습니다: {error}") from error
        return result

    @staticmethod
    def _classify_posture(left_shoulder, right_shoulder, left_hip, right_hip, left_knee, right_knee, left_ankle, right_ankle) -> str:
        """화면상의 한 점이 아니라 몸통 방향과 무릎 각도를 함께 사용한다."""
        import math

        shoulder_x = (left_shoulder.x + right_shoulder.x) / 2
        shoulder_y = (left_shoulder.y + right_shoulder.y) / 2
        hip_x = (left_hip.x + right_hip.x) / 2
        hip_y = (left_hip.y + right_hip.y) / 2
        torso_dx, torso_dy = hip_x - shoulder_x, hip_y - shoulder_y
        torso_length = math.hypot(torso_dx, torso_dy)
        # 0.48을 높이면 비스듬히 기대는 자세도 누움으로 잡기 쉬워지고,
        # 낮추면 거의 수평인 경우만 누움으로 판정한다.
        if torso_length > 0.05 and abs(torso_dy) / torso_length < 0.48:
            return "lying"

        lower_body = (left_knee, right_knee, left_ankle, right_ankle)
        # visibility 0.45 미만의 무릎·발목 좌표는 화면 밖에서 추정된 값일 수 있다.
        # 이 값을 낮추면 자세 결과는 늘지만 앉기/서기 오판도 함께 증가한다.
        if min(float(point.visibility or 0.0) for point in lower_body) < 0.45:
            # 다리가 화면 밖인데 hip 위치만으로 앉았다고 단정하지 않는다.
            return "unknown"

        def angle(hip, knee, ankle) -> float:
            first = (hip.x - knee.x, hip.y - knee.y)
            second = (ankle.x - knee.x, ankle.y - knee.y)
            denominator = max(1e-6, math.hypot(*first) * math.hypot(*second))
            cosine = max(-1.0, min(1.0, (first[0] * second[0] + first[1] * second[1]) / denominator))
            return math.degrees(math.acos(cosine))

        knee_angle = (angle(left_hip, left_knee, left_ankle) + angle(right_hip, right_knee, right_ankle)) / 2
        # 무릎이 거의 펴진 150도 이상을 서기로 본다. 값을 높이면 서기를 놓치기 쉽고,
        # 낮추면 의자에 걸터앉은 자세를 서기로 오해할 수 있다.
        return "standing" if knee_angle >= 150 else "sitting"


class AudioPerceptor:
    """Silero VAD와 YAMNet을 결합해 오디오 블록을 분류합니다."""

    TARGET_RATE = 16000

    def __init__(self, settings: dict[str, Any]):
        self.settings = settings
        self.vad = None
        self.torch = None
        self.yamnet = None
        self.class_names: list[str] = []
        self.rolling_audio = None
        self.status: list[ModelStatus] = []
        self._load_optional_models()
        self._raise_if_required_model_failed()

    def _raise_if_required_model_failed(self) -> None:
        """필수 오디오 모델 초기화 실패를 실행 전에 명확한 오류로 바꿉니다."""
        if not self.settings.get("require_all_models", True):
            return
        failed = [f"{item.name}: {item.detail}" for item in self.status if not item.available]
        if failed:
            raise RuntimeError("필수 오디오 모델을 불러오지 못했습니다. " + " | ".join(failed))

    def _load_optional_models(self) -> None:
        """설정의 audio_backend 문자열에 포함된 모델만 로드합니다."""
        root = Path(__file__).resolve().parents[1]
        os.environ.setdefault("TORCH_HOME", str(root / ".cache" / "torch"))
        os.environ.setdefault("TFHUB_CACHE_DIR", str(root / ".cache" / "tfhub"))
        os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
        os.environ.setdefault("GLOG_minloglevel", "2")
        logging.getLogger("tensorflow").setLevel(logging.ERROR)
        warnings.filterwarnings("ignore", message="pkg_resources is deprecated as an API.*")
        if "silero" in self.settings["model"].get("audio_backend", ""):
            try:
                import torch
                from silero_vad import load_silero_vad
                torch.set_num_threads(1)
                self.torch = torch
                self.vad = load_silero_vad()
                self.status.append(ModelStatus("Silero VAD", True, "16 kHz streaming VAD"))
            except Exception as error:
                self.status.append(ModelStatus("Silero VAD", False, str(error)))
        if "yamnet" in self.settings["model"].get("audio_backend", ""):
            try:
                import tensorflow_hub as hub
                self.yamnet = hub.load("https://tfhub.dev/google/yamnet/1")
                class_map = self.yamnet.class_map_path().numpy().decode("utf-8")
                with open(class_map, encoding="utf-8") as file:
                    self.class_names = [row["display_name"] for row in csv.DictReader(file)]
                self.status.append(ModelStatus("YAMNet", True, "AudioSet 521개 환경음 클래스"))
            except Exception as error:
                self.status.append(ModelStatus("YAMNet", False, str(error)))

    def observe(self, samples: Any, sample_rate: int) -> AudioObservation:
        """mono/stereo 입력을 1차원 mono로 바꾸고 16 kHz 기준으로 분석합니다.

        하드웨어가 44.1/48 kHz를 제공해도 내부에서 리샘플링하므로 백엔드는 실제
        장치 sample_rate를 정확하게 전달해야 합니다.
        """
        import numpy as np

        mono = np.asarray(samples, dtype=np.float32).reshape(-1)
        raw_rms = float(np.sqrt(np.mean(np.square(mono)))) if mono.size else 0.0
        max_gain = float(self.settings.get("audio_input_gain", 1.0))
        # 작은 노트북 마이크 신호만 목표 음량까지 올리고, 이미 큰 신호는 증폭해 클리핑하지 않는다.
        gain = min(max_gain, max(1.0, 0.03 / raw_rms)) if raw_rms >= 0.00005 else 1.0
        mono = np.clip(mono * gain, -1.0, 1.0)
        rms = float(np.sqrt(np.mean(np.square(mono)))) if mono.size else 0.0
        waveform = self._resample(mono, sample_rate)
        # energy는 화면에 보여 주는 원시 진단값일 뿐 사건 분류 fallback으로 사용하지 않는다.
        result = AudioObservation(energy=min(1.0, rms * 8))
        if self.vad is not None and waveform.size:
            try:
                probabilities = []
                for offset in range(0, waveform.size - 511, 512):
                    chunk = self.torch.from_numpy(waveform[offset:offset + 512])
                    probabilities.append(float(self.vad(chunk, self.TARGET_RATE).item()))
                if probabilities:
                    result.voice = max(result.voice, sum(probabilities) / len(probabilities), max(probabilities) * 0.85)
            except Exception as error:
                raise RuntimeError(f"Silero VAD 음성 추론 중 오류가 발생했습니다: {error}") from error
        if self.yamnet is not None and waveform.size:
            try:
                self.rolling_audio = waveform if self.rolling_audio is None else np.concatenate((self.rolling_audio, waveform))
                self.rolling_audio = self.rolling_audio[-self.TARGET_RATE * 2:]
                model_input = self.rolling_audio
                if model_input.size < self.TARGET_RATE:
                    model_input = np.pad(model_input, (0, self.TARGET_RATE - model_input.size))
                scores, _, _ = self.yamnet(model_input)
                class_scores = np.max(scores.numpy(), axis=0)
                self._apply_yamnet_scores(result, class_scores)
            except Exception as error:
                raise RuntimeError(f"YAMNet 환경음 추론 중 오류가 발생했습니다: {error}") from error
        return result

    def _resample(self, mono: Any, sample_rate: int):
        """외부 DSP 의존성 없이 선형 보간으로 TARGET_RATE에 맞춥니다."""
        import numpy as np
        if sample_rate == self.TARGET_RATE or mono.size == 0:
            return mono.astype(np.float32, copy=False)
        target_size = max(1, round(mono.size * self.TARGET_RATE / sample_rate))
        source_x = np.linspace(0.0, 1.0, mono.size, endpoint=False)
        target_x = np.linspace(0.0, 1.0, target_size, endpoint=False)
        return np.interp(target_x, source_x, mono).astype(np.float32)

    def _apply_yamnet_scores(self, result: AudioObservation, scores: Any) -> None:
        """YAMNet의 521개 클래스 중 프로젝트에서 사용하는 항목만 매핑합니다."""
        def score(*labels: str) -> float:
            wanted = set(labels)
            return max((float(scores[index]) for index, name in enumerate(self.class_names) if name in wanted), default=0.0)

        result.voice = max(result.voice, score("Speech", "Conversation", "Narration, monologue"))
        result.conversation = score("Conversation", "Hubbub, speech noise, speech babble")
        result.keyboard = score("Typing", "Computer keyboard")
        result.door = score("Door", "Doorbell", "Sliding door", "Slam")
        result.footsteps = score("Walk, footsteps")
        result.impact = max(result.impact, score("Thump, thud", "Bang", "Breaking", "Crack"))
        result.sigh = score("Sigh")
        result.laughter = score("Laughter", "Giggle", "Snicker", "Belly laugh")
        result.music = score("Music", "Musical instrument", "Background music")
        result.humming = score("Humming")
        result.repetitive_tapping = score("Tap", "Tapping (guitar technique)")
