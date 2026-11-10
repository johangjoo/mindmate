"""호환 wrapper: 이 모듈은 proactive_v2.visual_intent_process 으로 이동했다.

기존 연구 코드와 이전 실행 명령(`python -m proactive_v1.visual_intent_process`)을 위해 남겨 둔다.
새 코드는 proactive_v2.visual_intent_process 을 직접 사용한다. V1 기능 모듈은 이 wrapper를 import하지 않는다.
"""
import importlib
import runpy
import sys

_TARGET = __spec__.name.replace('proactive_v1', 'proactive_v2', 1)
if __name__ == '__main__':
    runpy.run_module(_TARGET, run_name='__main__', alter_sys=True)
else:
    # 같은 모듈 객체를 공유해 기존 경로의 import·patch가 새 모듈에 그대로 적용되게 한다.
    sys.modules[__name__] = importlib.import_module(_TARGET)
