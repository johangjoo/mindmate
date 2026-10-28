"""선택적 CPU 자세/환경음 모델. 원본은 RAM에서만 처리하고 관측값만 반환한다."""

import math
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent / 'runtime'


def classify_posture(points: Any, aspect: float = 1.) -> str | None:
    """신뢰 가능한 관절의 몸통 방향과 무릎 각도로 자세를 추정한다. 행동 의도는 추측하지 않는다."""
    from types import SimpleNamespace
    points = [SimpleNamespace(x=p.x*aspect, y=p.y, visibility=p.visibility) for p in points]
    if len(points) < 29:
        return None
    if any((points[i].visibility or 0) < .6 for i in (11, 12, 23, 24)):
        return None
    shoulder = ((points[11].x+points[12].x)/2, (points[11].y+points[12].y)/2)
    hip = ((points[23].x+points[24].x)/2, (points[23].y+points[24].y)/2)
    dx, dy = hip[0]-shoulder[0], hip[1]-shoulder[1]
    if math.hypot(dx, dy) < .05:
        return None
    if abs(dy)/math.hypot(dx, dy) < .45:
        return 'lying_estimate'
    if any((points[i].visibility or 0) < .6 for i in (25, 26, 27, 28)):
        return None
    angles = []
    for h, k, a in ((23, 25, 27), (24, 26, 28)):
        u = (points[h].x-points[k].x, points[h].y-points[k].y)
        v = (points[a].x-points[k].x, points[a].y-points[k].y)
        length = math.hypot(*u)*math.hypot(*v)
        if length < .001:
            return None
        angles.append(math.degrees(math.acos(max(-1, min(1, (u[0]*v[0]+u[1]*v[1])/length)))))
    return 'standing_estimate' if min(angles) >= 150 else 'sitting_estimate' if max(angles) <= 130 else None


class PoseObserver:
    """MediaPipe Pose Landmarker Lite. 파일/런타임 미설치는 호출자가 상태로 표시한다."""

    def __init__(self) -> None:
        os.environ.setdefault('MPLCONFIGDIR', str(ROOT / 'matplotlib'))
        import mediapipe as mp
        self.mp = mp
        self.model = mp.tasks.vision.PoseLandmarker.create_from_options(mp.tasks.vision.PoseLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(ROOT/'models'/'pose_landmarker_lite.task')),
            running_mode=mp.tasks.vision.RunningMode.IMAGE, num_poses=1,
            min_pose_detection_confidence=.6, min_pose_presence_confidence=.6))

    def observe(self, rgb: Any) -> tuple[bool, str | None]:
        """자세가 UNKNOWN이어도 몸통을 신뢰할 수 있게 찾으면 사람 존재를 보고한다."""
        result = self.model.detect(self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb))
        self.last_points = result.pose_landmarks[0] if result.pose_landmarks else None
        if not result.pose_landmarks:
            return False, None
        points = result.pose_landmarks[0]
        present = all((points[i].visibility or 0) >= .6 for i in (11, 12, 13, 14, 15, 16))
        return present, classify_posture(points, rgb.shape[1]/rgb.shape[0]) if present else None

    def close(self) -> None:
        self.model.close()


class SoundObserver:
    """YAMNet 521종 환경음. 16kHz 0.975초 연속 파형을 LiteRT CPU에서 분석한다."""

    def __init__(self) -> None:
        import zipfile
        import numpy as np
        try:
            from ai_edge_litert.interpreter import Interpreter
        except ImportError:
            from tflite_runtime.interpreter import Interpreter
        path = ROOT/'models'/'yamnet.tflite'
        self.model = Interpreter(model_path=str(path), num_threads=1)
        self.model.allocate_tensors()
        self.input = self.model.get_input_details()[0]['index']
        self.output = self.model.get_output_details()[0]['index']
        with zipfile.ZipFile(path) as archive:
            self.labels = archive.read('yamnet_label_list.txt').decode().splitlines()
        self.buffer = np.empty(0, dtype=np.float32)

    def reset(self) -> None:
        self.buffer = self.buffer[:0]

    def observe(self, samples: Any, sample_rate: int) -> tuple[str | None, float | None] | None:
        """표본 부족은 None, 추론 완료는 (상위 사건/확신 점수). 불확실하면 사건은 UNKNOWN."""
        import numpy as np
        x = np.asarray(samples, dtype=np.float32).reshape(-1)
        count = round(x.size*16000/sample_rate)
        if count <= 0 or not np.isfinite(x).all():
            self.reset()
            return None
        if sample_rate != 16000:
            x = np.interp(np.arange(count)*sample_rate/16000, np.arange(x.size), x).astype(np.float32)
        self.buffer = np.concatenate((self.buffer, x))[-32000:]
        if self.buffer.size < 15600:
            return None
        self.model.set_tensor(self.input, self.buffer[-15600:].astype(np.float32))
        self.model.invoke()
        scores = self.model.get_tensor(self.output).reshape(-1)
        self.reset()
        index = int(np.argmax(scores))
        confidence = float(scores[index])
        return (self.labels[index] if confidence >= .5 else 'unknown', confidence)
