"""Start one loopback service for the dedicated Windows app window."""
import asyncio
import os
import subprocess
import sys
import urllib.request
import webbrowser
from pathlib import Path

from . import STATE


def open_window(url):
    for base, binary in (
            ('ProgramFiles(x86)', 'Microsoft/Edge/Application/msedge.exe'),
            ('ProgramFiles', 'Microsoft/Edge/Application/msedge.exe'),
            ('ProgramFiles', 'Google/Chrome/Application/chrome.exe'),
            ('LOCALAPPDATA', 'Google/Chrome/Application/chrome.exe')):
        if not os.environ.get(base):
            continue
        exe = Path(os.environ[base]) / binary
        if exe.is_file():
            subprocess.Popen([str(exe), '--app=' + url, '--start-maximized', '--no-first-run',
                              '--no-default-browser-check', '--disable-sync',
                              '--user-data-dir=' + str(STATE / 'window')],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
    if not webbrowser.open(url):
        raise RuntimeError('browser')


async def run():
    from .app import ProductWindow, PORT, product_environment
    product_environment()
    window = ProductWindow()
    url = f'http://127.0.0.1:{PORT}/'
    try:
        await window.start(PORT)
    except OSError:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url+'product', timeout=1) as request:
            if request.geturl() != url+'product' or request.read(64) != b'mindmate-product-1':
                raise
        open_window(url)
        return
    try:
        open_window(url)
    except Exception:
        await window.close()
        raise
    await window.serve_window()


if __name__ == '__main__':
    # Shared console modules can print transcripts and provider error details.
    with open(os.devnull, 'w', encoding='utf-8') as quiet:
        sys.stdout = sys.stderr = quiet
        try:
            asyncio.run(run())
        except Exception as error:
            if os.name == 'nt':
                import ctypes
                message = ('기존 노트북 실행 환경을 확인해 주세요.' if isinstance(error, ImportError) else
                           '앱을 열지 못했습니다. 실행 중인 창과 18779 포트를 확인해 주세요.')
                ctypes.windll.user32.MessageBoxW(None, message, 'MindMate', 0x10)
            sys.exit(1)
