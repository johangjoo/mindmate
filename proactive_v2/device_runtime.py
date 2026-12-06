"""Headless MindMate proactive device host with remote GPU inference."""
import argparse
from dataclasses import replace
import os
from pathlib import Path
import signal


class DeviceSession:
    """Use the owned audio session, without opening an extra console websocket."""
    service = None
    is_responding = False
    agent_mode_switch_requested = False

    @property
    def is_connected(self) -> bool:
        return self.service is not None and self.service.voice._connection_ready()

    @property
    def is_session_configured(self) -> bool:
        return self.is_connected


def main(*, score_v3: bool = False, fixed_policy: str | None = None) -> None:
    root = Path(__file__).resolve().parent
    # 장치·Agent 설정은 V1과 공용이므로 proactive_v1에 그대로 둔다. V2 전용 설정만 이 폴더에 있다.
    v1_root = root.parent / 'proactive_v1'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--devices', type=Path, default=v1_root / 'laptop_settings.json')
    parser.add_argument('--intent-settings', type=Path, default=root / 'visual_intent_settings.json')
    parser.add_argument('--operations', type=Path, default=root / 'operations_settings.json',
                        help='PIR presence and data retention settings')
    if score_v3:
        from .intent_protocol import SCORE_POLICIES
        from .score_policy import THRESHOLDS
        parser.add_argument('--policy', choices=(fixed_policy,) if fixed_policy else SCORE_POLICIES,
                            default=fixed_policy or 'score_v3',
                            help='GPU 서버와 같은 점수 정책을 선택합니다.')
        parser.add_argument('--proactive-level', choices=THRESHOLDS,
                            help='기기 강도 설정. 생략하면 저장된 강도(초기 medium)를 사용합니다.')
    args = parser.parse_args()
    # Load the existing application's .env and authentication settings.
    if __package__.startswith('mindmate.'):
        from .. import config
    else:
        import config
    if not os.environ.get('MINDMATE_VLM_SERVER_URL') or not os.environ.get('MINDMATE_VLM_SERVER_TOKEN'):
        parser.error('MINDMATE_VLM_SERVER_URL and MINDMATE_VLM_SERVER_TOKEN are required on the device')
    if __package__.startswith('mindmate.'):
        from ..proactive_v1.config import Settings
        from ..proactive_v1.laptop import LaptopSettings
        from ..proactive_v1.vlm_config import VLMSettings
    else:
        from proactive_v1.config import Settings
        from proactive_v1.laptop import LaptopSettings
        from proactive_v1.vlm_config import VLMSettings
    from .visual_intent_bridge import IntentBridgeSettings
    from .visual_intent_live import VisualIntentLiveService
    from .lifecycle import RetentionSettings
    from .presence import PresenceSettings, load_operations
    operations = load_operations(args.operations)
    presence = PresenceSettings.from_dict(operations.get('presence', {}))
    retention = RetentionSettings.from_dict(operations.get('retention', {}))
    if presence.enabled and presence.source == 'none':
        parser.error('presence.enabled requires a presence source (file or gpiozero) on the device')
    intent = replace(IntentBridgeSettings.from_json(args.intent_settings), enabled=True)
    if score_v3:
        intent = replace(intent, decision_policy=args.policy, inference_requires_task=True)
    settings = replace(VLMSettings(), enabled=True, max_pixels=intent.max_pixels,
                       max_new_tokens=intent.max_new_tokens, inference_interval_seconds=intent.analysis_interval_seconds)
    session = DeviceSession()
    service = VisualIntentLiveService(settings, session, intent_settings=intent,
        agent_settings=Settings.from_json(v1_root / 'settings.json'),
        device_settings=replace(LaptopSettings.from_json(args.devices), semantic_models=False),
        presence_settings=presence, retention=retention)
    session.service = service
    previous = {}
    try:
        if score_v3 and args.proactive_level is not None:
            service.agent.companion.preferences.update(proactive_level=args.proactive_level)
        for kind in (signal.SIGINT, signal.SIGTERM):
            previous[kind] = signal.signal(kind, lambda *_: service.stop.set())
        service.start()
        while not service.stop.wait(1):
            pass
    finally:
        service.close()
        for kind, handler in previous.items():
            signal.signal(kind, handler)


if __name__ == '__main__':
    main()
