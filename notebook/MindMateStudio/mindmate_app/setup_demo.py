"""One-time notebook pairing. Never put either key on the command line."""
import getpass
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

import httpx
from .configuration import (
    ROOT, ProductConfigError, _account_id, _server_url, _secret, default_connection_path,
)


def pair(key, path, *, server_url, user_id, transport=None):
    if not _secret(key):
        return False
    try:
        server_url = _server_url(server_url)
        user_id = _account_id(user_id)
        with httpx.Client(timeout=7, follow_redirects=False, trust_env=False, transport=transport) as client:
            verified = client.get(server_url + '/users/' + quote(user_id, safe=''),
                                  headers={'X-API-Key': key})
            if verified.status_code != 200 or verified.json().get('user_id') != user_id:
                return False
    except (httpx.HTTPError, ValueError, AttributeError, ProductConfigError):
        return False
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(dict(server_url=server_url, user_id=user_id, api_key=key), out)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
    return True


def main():
    path = default_connection_path()
    if not sys.stdin.isatty():
        return 1
    if (os.getenv("MINDMATE_APP_ENV_FILE", "").strip()
            or os.getenv("MINDMATE_APP_CONNECTION_FILE", "").strip()
            or (ROOT / "mindmate_app" / ".env").exists()):
        print("이 앱은 별도 연결 파일을 사용합니다. 해당 파일에서 연결 정보를 수정하세요.")
        return 1
    print("일반 앱과 촬영 앱의 공용 연결 설정입니다. 앱별 .env가 있으면 해당 파일을 우선합니다.")
    if path.exists() and input("기존 연결을 교체할까요? [y/N] ").strip().lower() != "y":
        return 0
    try:
        server_url = _server_url(input("신뢰하는 MindMate 서버 주소(HTTPS) > ").strip())
        user_id = _account_id(input("서버 사용자 ID > ").strip())
    except ProductConfigError as error:
        print(error)
        return 1
    print("위 서버로 연결 키를 보내 확인하고 Windows 사용자 폴더에 평문으로 저장합니다.")
    key = getpass.getpass("MindMate 연결 키(화면에 표시되지 않음) > ").strip()
    if not pair(key, path, server_url=server_url, user_id=user_id):
        print("연결 실패. 서버 주소, 계정과 연결 키를 확인하세요.")
        return 1
    print("연결 완료. Studio.cmd를 실행하세요.")
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (EOFError, KeyboardInterrupt, OSError):
        print('계정 설정이 중단됐습니다.')
        sys.exit(1)
