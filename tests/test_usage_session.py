import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_gesture_session import FakeAudio, FakeClient, until
from console_session import run_console_session


class UsageLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_success_tracks_without_transcript_and_finishes_before_audio_cleanup(self):
        client, audio = FakeClient(), FakeAudio()
        recorder = Mock(); recorder.close = AsyncMock()
        def stop():
            recorder.finish.assert_called_once_with('sleep')
        audio.stop.side_effect=stop
        with patch('console_session.UsageRecorder',return_value=recorder) as factory, patch('console_session.poll_console_command',return_value='/sleep'):
            result = await run_console_session(client,audio,60,False,memory_server_client=SimpleNamespace(enabled=True))
        factory.assert_called_once(); recorder.start.assert_called_once(); recorder.close.assert_awaited_once()
        self.assertEqual(result[1],[])

    async def test_connect_failure_does_not_create_usage(self):
        client,audio=FakeClient(),FakeAudio(); client.connect.side_effect=RuntimeError('no connection')
        with patch('console_session.UsageRecorder') as factory:
            with self.assertRaises(RuntimeError):
                await run_console_session(client,audio,60,False,memory_server_client=SimpleNamespace(enabled=True))
        factory.assert_not_called()

    async def test_cancel_and_receiver_disconnect_finish_as_interrupted(self):
        for cancelled in (True,False):
            client,audio=FakeClient(),FakeAudio()
            if not cancelled: client.receive_forever=AsyncMock()
            recorder=Mock(); recorder.close=AsyncMock()
            with patch('console_session.UsageRecorder',return_value=recorder), patch('console_session.poll_console_command',return_value=None):
                task=asyncio.create_task(run_console_session(client,audio,60,False,memory_server_client=SimpleNamespace(enabled=True)))
                await until(lambda:recorder.start.called)
                if cancelled:
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError): await task
                else:
                    self.assertEqual((await asyncio.wait_for(task,2))[0],'error')
            self.assertEqual(recorder.finish.call_args_list[0].args[0], 'cancelled' if cancelled else 'error')
            recorder.close.assert_awaited_once()


if __name__=='__main__': unittest.main()
