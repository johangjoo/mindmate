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


def main() -> None:
    root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--devices', type=Path, default=root / 'laptop_settings.json')
    parser.add_argument('--intent-settings', type=Path, default=root / 'visual_intent_settings.json')
    parser.add_argument('--operations', type=Path, default=root / 'operations_settings.json',
                        help='PIR presence and data retention settings')
    args = parser.parse_args()
    # Load the existing application's .env and authentication settings.
    if __package__.startswith('mindmate.'):
        from .. import config
    else:
        import config
    if not os.environ.get('MINDMATE_VLM_SERVER_URL') or not os.environ.get('MINDMATE_VLM_SERVER_TOKEN'):
        parser.error('MINDMATE_VLM_SERVER_URL and MINDMATE_VLM_SERVER_TOKEN are required on the device')
    from .config import Settings
    from .laptop import LaptopSettings
    from .visual_intent_bridge import IntentBridgeSettings
    from .visual_intent_live import VisualIntentLiveService
    from .vlm_config import VLMSettings
    from .lifecycle import RetentionSettings
    from .presence import PresenceSettings, load_operations
    operations = load_operations(args.operations)
    presence = PresenceSettings.from_dict(operations.get('presence', {}))
    retention = RetentionSettings.from_dict(operations.get('retention', {}))
    if presence.enabled and presence.source == 'none':
        parser.error('presence.enabled requires a presence source (file or gpiozero) on the device')
    intent = replace(IntentBridgeSettings.from_json(args.intent_settings), enabled=True)
    settings = replace(VLMSettings(), enabled=True, max_pixels=intent.max_pixels,
                       max_new_tokens=intent.max_new_tokens, inference_interval_seconds=intent.analysis_interval_seconds)
    session = DeviceSession()
    service = VisualIntentLiveService(settings, session, intent_settings=intent,
        agent_settings=Settings.from_json(root / 'settings.json'),
        device_settings=replace(LaptopSettings.from_json(args.devices), semantic_models=False),
        presence_settings=presence, retention=retention)
    session.service = service
    previous = {}
    try:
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
