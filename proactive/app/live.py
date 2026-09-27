"""센서 입력 → 판단 → 화면·발화 출력을 연결하는 실시간 실행 루프."""

from __future__ import annotations

from contextlib import closing

from .config import Settings
from .devices import SensorSource
from .pipeline import ProactivePipeline
from .ui import draw_debug


def run_live(settings: Settings) -> int:
    """q, Esc 또는 Ctrl+C로 종료하며 열린 센서와 화면을 정리합니다."""
    import cv2

    pipeline = ProactivePipeline(settings)
    try:
        source = SensorSource(settings.raw)
    except RuntimeError as error:
        print(f"[모델 초기화 오류] {error}")
        return 2

    for status in source.visual.status + source.audio.status:
        print(f"[모델 정상] {status.name}: {status.detail}")
    print("실시간 관찰을 시작합니다. q 또는 ESC로 종료합니다.")
    try:
        with closing(source.stream()) as observations:
            for observation, frame in observations:
                _, _, situation, decision = pipeline.process(observation)
                if decision.utterance:
                    print(f"[{decision.action.value}] {decision.utterance}")
                cv2.imshow("MindMate Proactive V1", draw_debug(frame, observation, pipeline.state, situation, decision))
                if cv2.waitKey(1) & 0xFF in (ord("q"), 27):
                    break
        return 0
    except RuntimeError as error:
        print(f"[실행 오류] {error}")
        return 3
    finally:
        cv2.destroyAllWindows()
