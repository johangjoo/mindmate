"""Face Landmarker 특징, 위치 기반 대상 유지, 사용자 주시 휴리스틱과 보정."""

import json
import math
import statistics

from .attention import GazeSample
from .coordinates import gaze_target


class TargetTracker:
    """신원 인식 없이 가까운 얼굴 위치를 유지한다. 교차·모호함은 판단 보류."""
    def __init__(self):
        self.center = None
        self.last_seen = 0.0
        self.target_id = 0

    def select(self, faces, now):
        if not faces:
            return None
        if self.center is not None and now - self.last_seen <= 1.2:
            ranked = sorted(faces, key=lambda f: math.dist(f["center"], self.center))
            distance = math.dist(ranked[0]["center"], self.center)
            if distance > .20:
                return None
            if len(ranked) > 1 and abs(math.dist(ranked[1]["center"], self.center) - distance) < .035:
                return None
            face = ranked[0]
        else:
            face = max(faces, key=lambda f: f["size"])
            self.target_id += 1
        self.center = face["center"]
        self.last_seen = now
        return face


class Calibration:
    KEYS = ("yaw", "pitch", "iris_x", "iris_y")

    def __init__(self, path, required, signature):
        self.path, self.required, self.signature = path, required, signature
        self.baseline = {"yaw": 0.0, "pitch": 0.0, "iris_x": .5, "iris_y": .5}
        self.active = False
        self.samples = []
        self.target = None
        self.started = 0.0
        self.message = "보정 전 · 기본 기준"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("signature") == signature:
                values = data["baseline"]
                if all(isinstance(values.get(k), (int, float)) and math.isfinite(values[k]) for k in self.KEYS):
                    self.baseline = {k: values[k] for k in self.KEYS}
                    self.message = "저장된 보정 적용"

    def start(self, now):
        self.active, self.started = True, now
        self.samples, self.target = [], None
        self.message = "아바타의 두 눈 사이를 편안하게 바라봐 주세요"

    def collect(self, sample, now):
        if not self.active:
            return
        if now - self.started > 10:
            self.active = False
            self.message = "보정 보류 · 얼굴과 눈이 잘 보일 때 다시 시도하세요"
            return
        if not sample.valid:
            return
        if self.target != sample.target_id:
            self.target, self.samples = sample.target_id, []
        self.samples.append(sample.features)
        self.message = f"눈을 바라봐 주세요 · {len(self.samples)}/{self.required}"
        if len(self.samples) < self.required:
            return
        if any(statistics.pstdev([s[k] for s in self.samples]) > limit
               for k, limit in zip(self.KEYS, (5, 5, .07, .09))):
            self.samples = []
            self.message = "조금 더 안정적으로 바라봐 주세요"
            return
        self.baseline = {k: statistics.median(s[k] for s in self.samples) for k in self.KEYS}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"version": 1, "signature": self.signature, "baseline": self.baseline}, indent=2), encoding="utf-8")
        temporary.replace(self.path)
        self.active = False
        self.message = "보정 완료 · 현재 배치의 기준으로 저장했어요"


def is_looking(features, baseline, settings):
    """네 특징이 모두 허용 범위에 있어야 긍정. 확률이 아닌 보정 가능한 규칙."""
    return all(abs(features[key] - baseline[key]) <= limit for key, limit in (
        ("yaw", settings["max_yaw_degrees"]), ("pitch", settings["max_pitch_degrees"]),
        ("iris_x", settings["iris_horizontal_tolerance"]),
        ("iris_y", settings["iris_vertical_tolerance"]),
    ))


class FaceEstimator:
    def __init__(self, model_path, settings, calibration):
        import mediapipe as mp
        self.mp, self.settings, self.calibration = mp, settings, calibration
        self.tracker = TargetTracker()
        self.landmarker = mp.tasks.vision.FaceLandmarker.create_from_options(
            mp.tasks.vision.FaceLandmarkerOptions(
                base_options=mp.tasks.BaseOptions(model_asset_path=str(model_path)),
                running_mode=mp.tasks.vision.RunningMode.VIDEO,
                num_faces=3, min_face_detection_confidence=.6,
                min_face_presence_confidence=.6, min_tracking_confidence=.6,
                output_face_blendshapes=True, output_facial_transformation_matrixes=True,
            )
        )

    def close(self):
        self.landmarker.close()

    def observe(self, frame, captured_at):
        import cv2
        import numpy as np
        image = self.mp.Image(image_format=self.mp.ImageFormat.SRGB,
                              data=np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)))
        result = self.landmarker.detect_for_video(image, int(captured_at * 1000))
        faces = []
        for index, points in enumerate(result.face_landmarks):
            xs, ys = [p.x for p in points], [p.y for p in points]
            faces.append({"index": index, "points": points,
                          "center": ((points[468].x + points[473].x)/2, (points[468].y + points[473].y)/2),
                          "size": (max(xs)-min(xs))*(max(ys)-min(ys)),
                          "box": (min(xs), min(ys), max(xs), max(ys))})
        face = self.tracker.select(faces, captured_at)
        if face is None:
            return GazeSample(captured_at, quality="no_face" if not faces else "ambiguous_target")
        height, width = frame.shape[:2]
        sample = GazeSample(captured_at, self.tracker.target_id)
        sample.target = gaze_target(face["center"], width/height, self.settings["coordinates"])
        left, top, right, bottom = face["box"]
        sample.features = {"center": face["center"], "box": face["box"], "faces": len(faces)}
        region = frame[max(0,int(top*height)):min(height,int(bottom*height)),
                       max(0,int(left*width)):min(width,int(right*width))]
        if not region.size:
            sample.quality = "invalid_face_region"
            return sample
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        if (right-left)*width < self.settings["gaze"]["min_face_pixels"]:
            sample.quality = "face_too_small"
            return sample
        if sharpness < self.settings["gaze"]["min_sharpness"]:
            sample.quality = "blurred"
            return sample
        points = face["points"]
        iris = []
        for outer, inner, upper, lower, pupil in ((33,133,159,145,468), (362,263,386,374,473)):
            corners = sorted((points[outer], points[inner]), key=lambda p:p.x)
            eye_width = corners[1].x - corners[0].x
            eye_height = points[lower].y - points[upper].y
            if eye_width*width < 12 or eye_height <= eye_width*.10:
                sample.quality = "eyes_closed_or_occluded"
                return sample
            iris.append(((points[pupil].x-corners[0].x)/eye_width,
                         (points[pupil].y-points[upper].y)/eye_height))
        shapes = {s.category_name:s.score for s in result.face_blendshapes[face["index"]]}
        if max(shapes.get("eyeBlinkLeft",0), shapes.get("eyeBlinkRight",0)) > .55:
            sample.quality = "blink"
            return sample
        if any(not (-.1 <= value <= 1.1) for pair in iris for value in pair) or abs(iris[0][0]-iris[1][0]) > .25:
            sample.quality = "uncertain_eyes"
            return sample
        rotation = np.asarray(result.facial_transformation_matrixes[face["index"]])[:3,:3]
        pitch = math.degrees(math.atan2(rotation[2,1], rotation[2,2]))
        yaw = math.degrees(math.atan2(-rotation[2,0], math.hypot(rotation[0,0],rotation[1,0])))
        sample.features.update({"yaw":yaw, "pitch":pitch,
                                "iris_x":sum(p[0] for p in iris)/2, "iris_y":sum(p[1] for p in iris)/2,
                                "sharpness":sharpness, "eye_landmarks":[[points[i].x,points[i].y] for i in (33,133,468,362,263,473)]})
        sample.valid, sample.quality = True, "usable_geometry"
        sample.looking = is_looking(sample.features, self.calibration.baseline, self.settings["gaze"])
        return sample
