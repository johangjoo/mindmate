"""Reconnect a PC-local TTS server to Pi loopback over an existing SSH identity."""
from __future__ import annotations

import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import subprocess
import time


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, help="Existing SSH user@host")
    parser.add_argument("--pi-port", type=int, default=18765)
    parser.add_argument("--tts-port", type=int, default=8765)
    args = parser.parse_args()
    if not re.fullmatch(r"[\w.-]+@[\w.-]+", args.target, flags=re.ASCII):
        parser.error("target must be user@host")
    if not all(1024 <= port <= 65535 for port in (args.pi_port, args.tts_port)):
        parser.error("ports must be between 1024 and 65535")
    state = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local/state"))) / "MindMate"
    state.mkdir(parents=True, exist_ok=True)
    # Retain the lock for this process's lifetime, including reconnect waits.
    with (state / f"pi-tts-{args.pi_port}.lock").open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0
        logger = logging.getLogger("pi-tts")
        logger.setLevel(logging.INFO)
        handler = RotatingFileHandler(state / "pi-tts-bridge.log", maxBytes=65536,
                                      backupCount=1, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        command = [
            "ssh", "-N", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=10",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
            "-R", f"127.0.0.1:{args.pi_port}:127.0.0.1:{args.tts_port}", args.target,
        ]
        logger.info("TTS bridge started for %s (pid=%s)", args.target, os.getpid())
        while True:
            try:
                result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                logger.warning("SSH ended (%s): %s", result.returncode, result.stderr[-500:].strip())
            except OSError as exc:
                logger.warning("SSH launch failed: %s", type(exc).__name__)
            except Exception:
                # pythonw has no visible stderr; retain failures and reconnect.
                logger.exception("Unexpected SSH bridge failure; reconnecting")
            time.sleep(5)


if __name__ == "__main__":
    raise SystemExit(main())
