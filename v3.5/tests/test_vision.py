"""독립 워커의 JSONL 입력, 번들 프롬프트, 세 프레임 및 점수 응답을 검증한다."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


BUNDLE = Path(__file__).resolve().parents[1]
# 1 x 1 PNG. 테스트는 모델 호출만 대체하고 워커의 프레임 검사를 통과한다.
PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aTWQAAAAASUVORK5CYII='


class VisionTests(unittest.TestCase):
    def test_isolated_worker_uses_bundled_prompt_and_returns_scored_game(self):
        script = """
import json
from pathlib import Path
from unittest.mock import patch
from proactive_v2 import visual_intent_worker as worker
from proactive_v2.qwen_backend import image_content

def infer(prompt, *, frames, max_new_tokens):
    assert prompt == Path('prompt.txt').read_text(encoding='utf-8').removesuffix('\\n')
    content = image_content(frames)
    assert [item['type'] for item in content] == ['text', 'image'] * 3
    assert [item['text'].split(':')[0] for item in content[::2]] == ['T-10', 'T-5', 'T']
    assert all(frame['_path'].read(4) == bytes.fromhex('89504e47') for frame in frames)
    assert max_new_tokens == 160
    return dict(raw=json.dumps(dict(past='holding controller', now='playing game',
        intent='CONTINUING_ACTIVITY', attention='CASUAL', decision='ASK_PERMISSION',
        reason='game on screen', score=0.8)))

with patch.object(worker, 'QwenBackend') as backend:
    backend.return_value.metadata = {}
    backend.return_value.infer.side_effect = infer
    worker.main()
"""
        options = json.dumps(dict(max_pixels=262144, max_new_tokens=160, decision_policy='score_v3_5'))
        request = dict(id='game', frames=[dict(timestamp=t, png=PNG) for t in (100, 105, 110)])
        result = subprocess.run([sys.executable, '-B', '-S', '-c', script, options], cwd=BUNDLE,
                                env=dict(os.environ, PYTHONPATH='', PYTHONUTF8='1'),
                                input=json.dumps(request) + '\n', capture_output=True,
                                encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        ready, reply = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(ready['metadata']['decision_policy'], 'score_v3_5')
        self.assertEqual(reply['id'], 'game')
        self.assertIsNone(reply['error'])
        self.assertEqual((reply['prediction']['attention'], reply['prediction']['score']), ('CASUAL', .8))


if __name__ == '__main__':
    unittest.main()
