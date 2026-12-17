"""One-time notebook pairing. Never put either key on the command line."""
import getpass
import json
import os
import sys
import tempfile
from pathlib import Path

import httpx
from .configuration import DEFAULT_SERVER_URL, EXHIBITION_USER_ID, default_connection_path, _server_url, ProductConfigError


def pair(key, path, *, transport=None):
    try:
        endpoint = _server_url(DEFAULT_SERVER_URL)
    except ProductConfigError:
        return False
    if transport is None and endpoint == "https://api.example.invalid":
        return False
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        return False
    try:
        with httpx.Client(timeout=7, follow_redirects=False, trust_env=False, transport=transport) as client:
            verified = client.get(endpoint + '/users/' + EXHIBITION_USER_ID,
                                  headers={'X-API-Key': key})
            if verified.status_code != 200 or verified.json().get('user_id') != EXHIBITION_USER_ID:
                return False
    except (httpx.HTTPError, ValueError, AttributeError):
        return False
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(dict(server_url=endpoint, user_id=EXHIBITION_USER_ID, api_key=key), out)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
    return True


def main():
    path = default_connection_path()
    if not sys.stdin.isatty():
        return 1
    print('MindMate · 전시 계정 연결')
    if path.exists() and input('이 기기의 전시 계정 연결을 교체할까요? [y/N] ').strip().lower() != 'y':
        return 0
    print('키는 이 Windows 사용자 프로필에만 저장됩니다.')
    if DEFAULT_SERVER_URL == "https://api.example.invalid":
        print("MINDMATE_DEMO_SERVER_URL 환경 변수에 전시 서버 HTTPS 주소를 설정하세요.")
        return 1
    try:
        endpoint = _server_url(DEFAULT_SERVER_URL)
    except ProductConfigError:
        print("전시 서버 HTTPS 주소를 확인하세요.")
        return 1
    print(f"서버 {endpoint} · 계정 {EXHIBITION_USER_ID}")
    key = getpass.getpass('전시 계정 연결 키 입력 (화면에 표시되지 않음) > ').strip()
    if not pair(key, path):
        print('연결 실패. 전시 계정 키와 네트워크를 확인해 주세요.')
        return 1
    print('연결 완료. Start.cmd를 실행해 주세요.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (EOFError, KeyboardInterrupt, OSError):
        print('전시 계정 설정이 중단됐습니다.')
        sys.exit(1)
