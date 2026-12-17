"""Interactive Pi setup. No API calls, no secrets in stdout, no shell sourcing."""
from __future__ import annotations

import argparse
from getpass import getpass
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit, quote

from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parents[1]


def valid_remote_url(value: str, *, allow_loopback: bool = False) -> bool:
    try:
        parsed = urlsplit(value)
        return bool(
            parsed.scheme in {"http", "https"} and parsed.hostname
            and parsed.hostname != "0.0.0.0"
            and (allow_loopback or parsed.hostname not in {"localhost", "127.0.0.1", "::1"})
            and not parsed.username and not parsed.password
            and not parsed.query and not parsed.fragment
            and not any(c in value for c in "<> \r\n")
        )
    except ValueError:
        return False


def configure(root: Path, *, kiosk: bool, interactive: bool) -> None:
    env_path = root / ".env"
    values = dict(dotenv_values(env_path, interpolate=False))
    changes: dict[str, str] = {}

    def require(key, label, validator=bool, secret=False):
        current = values.get(key) or ""
        if validator(current):
            print(f"[keep] {key}")
            return
        if not interactive:
            raise ValueError(f"Set {key} in .env, then rerun setup.")
        while True:
            value = (getpass(label + ": ") if secret else input(label + ": ")).strip()
            if validator(value):
                changes[key] = value
                values[key] = value
                return
            print("[invalid] Enter a valid value; Pi server URLs must point to the PC/server.")

    require("OPENAI_API_KEY", "OpenAI API key", secret=True)
    require("MINDMATE_SERVER_URL", "Server URL (HTTPS)",
            lambda value: valid_remote_url(value) and urlsplit(value).scheme == 'https')
    require("MINDMATE_USER_ID", "Existing server user ID")
    require("MINDMATE_API_KEY", "Existing user's memory API key", secret=True)
    if not values.get("MINDMATE_CHARACTER_ID"):
        changes["MINDMATE_CHARACTER_ID"] = values["MINDMATE_CHARACTER_ID"] = "study"
    require("MINDMATE_CHARACTER_ID", "Character (study/cooking)", lambda x: x in {"study", "cooking"})
    mode = "cosyvoice_tts"
    if mode not in {"realtime_audio", "cosyvoice_tts"}:
        raise ValueError("MINDMATE_OUTPUT_MODE must be realtime_audio or cosyvoice_tts")
    changes["MINDMATE_OUTPUT_MODE"] = mode
    changes["MINDMATE_TTS_MODEL"] = "qwen-1.7b"
    if not values.get("MINDMATE_GESTURE_HOLD_SECONDS"):
        changes["MINDMATE_GESTURE_HOLD_SECONDS"] = "0.6"
    for key in ('MINDMATE_GESTURE_ENABLED', 'MINDMATE_PROACTIVE_ENABLED',
                'MINDMATE_PROACTIVE_SPEAK', 'MINDMATE_PIR_CONFIGURE_INPUT'):
        if not values.get(key):
            changes[key] = 'true'
    if mode == "cosyvoice_tts":
        if not values.get("MINDMATE_TTS_SERVER_URL"):
            changes['MINDMATE_TTS_SERVER_URL'] = (values['MINDMATE_SERVER_URL'].rstrip('/') +
                '/users/' + quote(values['MINDMATE_USER_ID'], safe='') + '/inference/tts')
    changes.update(MINDMATE_PROFILE="pi", MINDMATE_UI_ENABLED="true" if kiosk else "false")
    # Pi voice is fixed; keep identity, credentials and device selections.
    for key, value in changes.items():
        set_key(str(env_path), key, value, quote_mode="always")
    if os.name != "nt":
        env_path.chmod(0o600)
    local = root / "settings/assistant_profile.pi.local.json"
    if not local.exists():
        profile = json.loads((root / "settings/assistant_profile.pi.json").read_text(encoding="utf-8"))
        if profile.get("wake_engine", "sherpa") == "sherpa":
            profile["wake_model_path"] = "models/icefall-asr-ko-streaming-zipformer-174m"
        local.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (root / "logs").mkdir(exist_ok=True)
    print("[ok] .env and local Pi audio profile ready. Existing settings preserved.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--kiosk", action="store_true")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    try:
        configure(ROOT, kiosk=not args.headless, interactive=sys.stdin.isatty())
    except (ValueError, EOFError, KeyboardInterrupt) as exc:
        print(f"[setup] {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
