"""MindMate V3.5 웹, GUI, 기기 및 GPU 서버 실행기."""
import argparse
from importlib import import_module
import os
from pathlib import Path
import shlex
import sys


MODES = {
    'web': 'proactive_v3.web',
    'gui': 'proactive_v3.gui',
    'device': 'proactive_v3.device_runtime',
    'server': 'proactive_v2.visual_intent_server',
}


def device_command(launcher: Path) -> str:
    paths = [sys.executable, str(launcher)]
    if os.name == 'nt':
        # PowerShell은 따옴표로 감싼 실행 파일 앞에 호출 연산자가 필요하다.
        return '& ' + ' '.join("'" + path.replace("'", "''") + "'" for path in paths) + ' device'
    return shlex.join([*paths, 'device'])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, epilog='각 모드의 옵션은 <mode> --help로 확인하세요.')
    parser.add_argument('mode', choices=(*MODES, 'check'))
    mode = parser.parse_args(sys.argv[1:2]).mode
    launcher = Path(__file__).resolve()
    original_argv = sys.argv
    sys.path.insert(0, str(launcher.parent))
    try:
        import_module('config')  # 모든 역할에서 이 배포 폴더의 .env를 먼저 읽는다.
        sys.argv = [f'{parser.prog} {mode}', *original_argv[2:]]
        if mode == 'check':
            raise SystemExit(import_module('preflight').main())
        options = {'fixed_policy': 'score_v3_5'}
        if mode == 'gui':
            options['device_command'] = device_command(launcher)
        import_module(MODES[mode]).main(**options)
    finally:
        sys.path.remove(str(launcher.parent))
        sys.argv = original_argv


if __name__ == '__main__':
    main()
