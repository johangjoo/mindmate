from types import SimpleNamespace
from unittest.mock import patch
import threading
import numpy as np
import pytest


@pytest.mark.parametrize('underflow',[False,True])
def test_dac_start_only_after_real_callback_and_drain(underflow):
    from proactive_v1.laptop_voice import play_pcm
    order=[];rows=[]
    class CallbackStop(Exception):pass
    class Stream:
        def __init__(self,**kwargs):self.kwargs=kwargs
        def start(self):
            order.append('device_start')
            try:self.kwargs['callback'](np.zeros((8,1),dtype='int16'),8,
                SimpleNamespace(outputBufferDacTime=10.02,currentTime=10.),underflow)
            except CallbackStop:pass
            order.append('drained');self.kwargs['finished_callback']()
        def abort(self):order.append('abort')
        def close(self):order.append('close')
    sd=SimpleNamespace(check_output_settings=lambda **kw:None,OutputStream=Stream,CallbackStop=CallbackStop)
    with patch.dict('sys.modules',sounddevice=sd):
        ok=play_pcm(b'\1\0'*4,None,threading.Event(),on_started=lambda row:rows.append(row))
    assert ok is (not underflow)
    assert len(rows)==1 and rows[0]['timing_source']=='portaudio_dac'
    assert rows[0]['output_buffer_dac_time']==10.02
    assert order==['device_start','drained','close']


def test_device_start_failure_never_reports_playback_start():
    from proactive_v1.laptop_voice import play_pcm
    rows=[]
    class Stream:
        def __init__(self,**kw):pass
        def start(self):raise RuntimeError('no speaker')
        def close(self):pass
    with patch.dict('sys.modules',sounddevice=SimpleNamespace(check_output_settings=lambda **kw:None,OutputStream=Stream)):
        with pytest.raises(RuntimeError):play_pcm(b'\1\0',None,threading.Event(),on_started=rows.append)
    assert rows==[]
