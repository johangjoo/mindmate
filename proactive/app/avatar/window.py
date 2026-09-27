"""플랫폼별 독립 Chromium 앱 창. 사용자 브라우저 프로필과 프로세스를 공유하지 않는다."""

import os
import shutil
import subprocess
import time
from pathlib import Path


def find_browser():
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)","C:/Program Files (x86)"))/"Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES","C:/Program Files"))/"Google/Chrome/Application/chrome.exe",
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    for name in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge"):
        if path := shutil.which(name):
            return path
    raise RuntimeError("Chromium 또는 Edge/Chrome이 필요합니다.")


class AvatarWindow:
    def __init__(self, root, url, settings):
        self.profile = root/".tmp"/f"avatar-browser-{time.time_ns()}"
        # 새 프로필에 자동 설치되는 확장 기능의 광고·설치 안내 탭을 차단한다.
        # 아바타는 로컬 페이지와 WebGL만 사용하므로 확장 기능이 필요 없다.
        self.process = subprocess.Popen([
            find_browser(), f"--app={url}", f"--user-data-dir={self.profile}",
            "--no-first-run", "--no-default-browser-check", "--disable-background-mode",
            "--disable-extensions",
            f"--window-size={settings['window_width']},{settings['window_height']}",
            "--autoplay-policy=no-user-gesture-required",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def is_open(self):
        return self.process.poll() is None

    def close(self):
        if self.is_open():
            if os.name == "nt":
                subprocess.run(["taskkill","/PID",str(self.process.pid),"/T","/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                self.process.terminate()
            self.process.wait(timeout=10)
