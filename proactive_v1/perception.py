"""CPU 관측기. 기본 HOG 사람 검출, 선택적 MobileNet SSD 사물 검출을 제공한다.

움직임은 사람의 의도나 집중도가 아니라 화면 변화다. 카메라가 이동하면 배경도
변하므로 이동 중 로봇에서는 별도 정지 신호로 관측을 무효화해야 한다.
"""

from pathlib import Path
from typing import Any


VOC_LABELS = ('background', 'aeroplane', 'bicycle', 'bird', 'boat', 'bottle', 'bus',
              'car', 'cat', 'chair', 'cow', 'diningtable', 'dog', 'horse', 'motorbike',
              'person', 'pottedplant', 'sheep', 'sofa', 'train', 'tvmonitor')


def motion_rate(mean_difference: float, elapsed_seconds: float) -> float | None:
    """0..1 밝기 차이를 초당 변화량으로 환산한다. 긴 관측 공백은 연결하지 않는다."""
    if not .01 <= elapsed_seconds <= 3:
        return None
    return min(1.0, max(0.0, mean_difference / elapsed_seconds))


class VisualObserver:
    """추가 가중치 없이 몸 검출 가능. SSD 파일 두 개가 있으면 사물도 관측한다."""

    def __init__(self) -> None:
        import cv2
        self.hog = cv2.HOGDescriptor()
        self.hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        root = Path(__file__).parent / 'runtime' / 'models'
        config, weights = root / 'mobilenet.prototxt', root / 'mobilenet.caffemodel'
        self.net = cv2.dnn.readNetFromCaffe(str(config), str(weights)) if config.is_file() and weights.is_file() else None
        self.backend = 'MobileNet-SSD VOC' if self.net is not None else 'OpenCV HOG/SVM'

    def observe(self, frame: Any) -> tuple[list[tuple[int, int, int, int]], tuple[str, ...] | None]:
        """반환 박스는 320×240 기준. None 사물 목록은 미지원이며 빈 tuple과 다르다."""
        import cv2
        if self.net is None:
            boxes, weights = self.hog.detectMultiScale(frame, winStride=(8, 8), padding=(8, 8), scale=1.1)
            return [tuple(map(int, box)) for box, score in zip(boxes, weights) if float(score) >= .5], None
        self.net.setInput(cv2.dnn.blobFromImage(frame, 1 / 127.5, (300, 300), 127.5))
        boxes, objects = [], set()
        for item in self.net.forward().reshape(-1, 7):
            if float(item[2]) < .6:
                continue
            index = int(item[1])
            if not 0 <= index < len(VOC_LABELS):
                continue
            label = VOC_LABELS[index]
            if label == 'person':
                x1, y1, x2, y2 = item[3:7] * [320, 240, 320, 240]
                boxes.append((int(x1), int(y1), int(x2-x1), int(y2-y1)))
            elif label != 'background':
                objects.add(label)
        return boxes, tuple(sorted(objects))


def acoustic_kind(samples: Any, vad_active: bool | None, quiet_rms: float = .001) -> str | None:
    """파형의 물리적 모양만 분류한다. 음악/문소리/기침 등의 사건 이름은 추측하지 않는다.

    speech는 VAD 근거, impulsive는 peak/RMS ≥ 6인 충격형 파형이다.
    그 외 신호는 other_sound로 저장한다. 소리 의미 분류 모델의 정답이 아니다.
    """
    import numpy as np
    x = np.asarray(samples, dtype=np.float32).reshape(-1)
    if not x.size or not np.isfinite(x).all() or vad_active is None:
        return None
    if vad_active:
        return 'speech'
    rms = float(np.sqrt(np.mean(x*x)))
    if rms < quiet_rms:
        return 'quiet'
    return 'impulsive' if float(np.max(np.abs(x))) / max(rms, 1e-9) >= 6 else 'other_sound'
