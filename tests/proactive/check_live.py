"""수동 실장치 검증: 실제 화면·추론·로그·장치 해제 후 재시작을 확인합니다.

proactive/.venv의 Python으로 이 파일을 실행합니다. 원본 영상·음성은 저장하지 않습니다.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2] / "proactive"
sys.path.insert(0, str(ROOT))

import run


def main() -> int:
    run.configure_environment()
    import cv2
    from app.config import load_settings
    from app.hardware import OpenCVCamera, SoundDeviceMicrophone
    from app.perception import AudioPerceptor

    report = []
    for session, target_frames in enumerate((40, 8), start=1):
        settings = load_settings(ROOT)
        settings.raw["paths"]["log"] = f".tmp/verification-{time.time_ns()}-{session}.jsonl"
        counts = {"frames": 0, "audio_blocks": 0, "camera_closed": 0, "microphone_closed": 0}
        wait_key = cv2.waitKey
        audio_observe = AudioPerceptor.observe
        camera_close = OpenCVCamera.close
        microphone_close = SoundDeviceMicrophone.close

        def finish_after_frames(delay):
            pressed = wait_key(delay)
            counts["frames"] += 1
            return ord("q") if counts["frames"] >= target_frames else pressed

        def observe_audio(self, samples, sample_rate):
            result = audio_observe(self, samples, sample_rate)
            counts["audio_blocks"] += 1
            return result

        def close_camera(self):
            camera_close(self)
            assert not self.is_open(), "Camera is still open"
            counts["camera_closed"] += 1

        def close_microphone(self):
            microphone_close(self)
            assert self._stream.closed, "Microphone is still open"
            counts["microphone_closed"] += 1

        started = time.monotonic()
        with patch.object(sys, "argv", [str(ROOT / "run.py")]), \
             patch("app.config.load_settings", return_value=settings), \
             patch.object(cv2, "waitKey", finish_after_frames), \
             patch.object(AudioPerceptor, "observe", observe_audio), \
             patch.object(OpenCVCamera, "close", close_camera), \
             patch.object(SoundDeviceMicrophone, "close", close_microphone):
            code = run.main()

        assert code == 0, f"Live session failed: {code}"
        assert counts["frames"] == target_frames, counts
        assert counts["audio_blocks"] > 0, "No real audio inference was performed"
        assert counts["camera_closed"] == counts["microphone_closed"] == 1, counts
        rows = [json.loads(line) for line in settings.project_path("log").read_text(encoding="utf-8").splitlines()]
        assert len(rows) == target_frames
        assert all(row["observation"]["source"] == "live" for row in rows)
        assert all({"events", "triggers", "situation", "decision"} <= row.keys() for row in rows)
        report.append({"session": session, **counts, "log_rows": len(rows), "elapsed_seconds": round(time.monotonic() - started, 2)})
        print("LIVE_SESSION_OK", json.dumps(report[-1]), flush=True)

    print("LIVE_VALIDATION_OK", json.dumps(report), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
