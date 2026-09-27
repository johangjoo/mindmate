"""공식 배포 모델을 검증해 준비한다. 센서·추론 라이브러리는 불러오지 않는다."""

import hashlib
import shutil
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen


MODELS = {
    "pose_landmarker_lite.task": (
        "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task",
        "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a",
    ),
    "face_landmarker.task": (
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
        "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
    ),
    "yolo26n.pt": (
        "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolo26n.pt",
        "9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef",
    ),
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_models(root: Path) -> None:
    """모델 3개를 내려받고 SHA-256 확인 후 저장한다. 기존 파일은 덮어쓰지 않는다."""
    root = root.resolve()
    directory = (root / "models").resolve()
    if root not in directory.parents:
        raise ValueError("모델 폴더는 프로젝트 내부여야 합니다.")
    directory.mkdir(parents=True, exist_ok=True)
    for name, (url, expected_hash) in MODELS.items():
        target = directory / name
        if target.exists():
            if _sha256(target) != expected_hash:
                raise ValueError(f"기존 모델이 지정 버전과 다릅니다: {target}. 별도 보관한 뒤 다시 준비하세요.")
            print(f"[모델 준비됨] {name}", flush=True)
            continue
        print(f"[모델 다운로드] {name}", flush=True)
        with NamedTemporaryFile(dir=directory, prefix=name + ".", suffix=".part", delete=False) as file:
            temporary = Path(file.name)
            try:
                request = Request(url, headers={"User-Agent": "MindMate-Proactive"})
                with urlopen(request, timeout=60) as response:
                    shutil.copyfileobj(response, file)
            except BaseException:
                file.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            if _sha256(temporary) != expected_hash:
                raise ValueError(f"다운로드한 모델의 SHA-256이 일치하지 않습니다: {name}")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        print(f"[모델 검증 완료] {name}", flush=True)
