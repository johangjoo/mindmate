"""실험과 본 앱이 공유하는 기술적 카메라 불량 검사. 활동/감정 분류와 무관하다."""
import hashlib


class QualityGuard:
    """검은 화면, 알려진 차단 아이콘, 바이트가 완전히 동일한 정지 입력만 검사한다."""

    def __init__(self, reference=None, freeze_s: float = 3) -> None:
        self.reference = self._signature(reference) if reference is not None else None
        self.freeze_s = freeze_s
        self.last_digest = None
        self.same_since = None

    @staticmethod
    def _signature(image):
        import cv2
        return cv2.resize(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (32, 24)).astype(float)

    def check(self, image, timestamp: float) -> list[str]:
        import cv2
        import numpy as np
        if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
                or image.ndim != 3 or image.shape[2] != 3 or min(image.shape[:2]) < 16):
            return ['camera_read_error']
        reasons = []
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        if float(gray.std()) < 1 or (float(gray.mean()) < 3 and float(gray.std()) < 5):
            reasons.append('blank_or_dark')
        if self.reference is not None and float(np.mean(np.abs(self._signature(image)-self.reference))) < 5:
            reasons.append('camera_blocked_reference')
        digest = hashlib.sha256(image.tobytes()).digest()
        if digest != self.last_digest:
            self.same_since = timestamp
        elif self.same_since is not None and timestamp-self.same_since >= self.freeze_s:
            reasons.append('suspected_frozen_frame')
        self.last_digest = digest
        return reasons
