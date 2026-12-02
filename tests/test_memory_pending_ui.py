"""A missing P5 context must remain actionable at the PC session boundary."""
import asyncio
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from memory_server_client import MemoryContextUnavailable
from pc_test_app.backend import Desk


class PendingUiTests(unittest.IsolatedAsyncioTestCase):
    async def test_context_error_is_shown_and_conversation_never_starts(self):
        message = '미정리 대화를 정리한 뒤 다시 시작해 주세요.'
        async def run(desk):
            raise MemoryContextUnavailable(message)
        desk = Desk(session_runner=run)
        try:
            await desk.command(dict(type='start'))
            async with asyncio.timeout(2):
                while desk.active:
                    await asyncio.sleep(.01)
            self.assertEqual(desk.ui.state['notice'], message)
            self.assertEqual(desk.ui.state['mode'], 'idle')
        finally:
            await desk.close()
