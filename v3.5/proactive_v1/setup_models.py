"""python -m proactive_v1.setup_models: 고정된 모델을 프로젝트 내부에만 설치한다."""

from hashlib import sha256
import json
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent


def main() -> None:
    """모델 해시를 확인한 뒤 저장한다. 이미 같은 파일이면 네트워크를 사용하지 않는다."""
    manifest = json.loads((ROOT/'model_manifest.json').read_text(encoding='utf-8'))
    destination = ROOT/'runtime'/'models'
    destination.mkdir(parents=True, exist_ok=True)
    for name, spec in manifest.items():
        path = destination/name
        if path.is_file() and sha256(path.read_bytes()).hexdigest() == spec['sha256']:
            print(f'{name}: verified')
            continue
        with urlopen(spec['url'], timeout=60) as response:
            data = response.read(spec['bytes']+1)
        if len(data) != spec['bytes'] or sha256(data).hexdigest() != spec['sha256']:
            raise ValueError(f'{name}: 모델 크기/해시가 달라 설치하지 않았습니다.')
        pending = path.with_suffix(path.suffix+'.download')
        pending.write_bytes(data)
        pending.replace(path)
        print(f'{name}: installed')


if __name__ == '__main__':
    main()
