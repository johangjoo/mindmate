"""Viewer cleanup uses fake sessions and camera; no services or devices."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from pc_test_app.server import release_orphaned_session


class FakeDesk:
    def __init__(self, session, mode='saving'):
        self.session_task = session
        self.ui = SimpleNamespace(state={'mode': mode})
        self.command_lock = asyncio.Lock()
        self.record = Mock()
        self.stop_camera = AsyncMock()
        self.end_called = asyncio.Event()

    @property
    def active(self):
        return not self.session_task.done()

    async def end(self):
        self.end_called.set()
        if self.ui.state['mode'] == 'connecting':
            self.session_task.cancel()


class MemoryDisconnectTests(unittest.IsolatedAsyncioTestCase):
    async def session_fixture(self, mode='saving'):
        finished = asyncio.Event()
        session = asyncio.create_task(finished.wait())
        desk = FakeDesk(session, mode)

        async def clean_session():
            finished.set()
            if not session.done():
                session.cancel()
            await asyncio.gather(session, return_exceptions=True)
        self.addAsyncCleanup(clean_session)
        await asyncio.sleep(0)
        return desk, finished

    async def wait_past_deadline(self, desk):
        await asyncio.wait_for(desk.end_called.wait(), 1)
        await asyncio.sleep(.03)

    async def test_save_outlives_deadline_then_closes_camera_after_completion(self):
        desk, finished = await self.session_fixture()
        cleanup = asyncio.create_task(release_orphaned_session(
            desk, set(), disconnect_delay=0, session_timeout=.005))
        await self.wait_past_deadline(desk)
        self.assertFalse(desk.session_task.done())
        self.assertFalse(cleanup.done())
        desk.stop_camera.assert_not_awaited()
        finished.set()
        await asyncio.wait_for(cleanup, 1)
        self.assertFalse(desk.session_task.cancelled())
        desk.stop_camera.assert_awaited_once()

    async def test_reconnect_cancels_cleanup_without_cancelling_save(self):
        desk, finished = await self.session_fixture()
        clients = set()
        cleanup = asyncio.create_task(release_orphaned_session(
            desk, clients, disconnect_delay=0, session_timeout=.005))
        await self.wait_past_deadline(desk)
        clients.add('reconnected-viewer')
        cleanup.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await cleanup
        self.assertFalse(desk.session_task.done())
        desk.stop_camera.assert_not_awaited()
        finished.set()
        await asyncio.wait_for(desk.session_task, 1)
        self.assertFalse(desk.session_task.cancelled())

    async def test_live_final_transcript_drain_outlives_viewer_deadline(self):
        desk, finished = await self.session_fixture(mode='closing')
        cleanup = asyncio.create_task(release_orphaned_session(
            desk, set(), disconnect_delay=0, session_timeout=.005))
        await self.wait_past_deadline(desk)
        self.assertFalse(desk.session_task.done())
        self.assertFalse(cleanup.done())
        finished.set()
        await asyncio.wait_for(cleanup, 1)
        self.assertFalse(desk.session_task.cancelled())
        desk.stop_camera.assert_awaited_once()

    async def test_reconnect_during_initial_wait_does_not_cancel_session(self):
        desk, finished = await self.session_fixture()
        clients = set()
        cleanup = asyncio.create_task(release_orphaned_session(
            desk, clients, disconnect_delay=0, session_timeout=10))
        await asyncio.wait_for(desk.end_called.wait(), 1)
        clients.add('reconnected-viewer')
        cleanup.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await cleanup
        self.assertFalse(desk.session_task.done())
        desk.stop_camera.assert_not_awaited()
        finished.set()
        await asyncio.wait_for(desk.session_task, 1)

    async def test_connecting_session_cancellation_still_closes_camera(self):
        desk, _ = await self.session_fixture(mode='connecting')
        await asyncio.wait_for(release_orphaned_session(
            desk, set(), disconnect_delay=0, session_timeout=.005), 1)
        self.assertTrue(desk.session_task.cancelled())
        desk.stop_camera.assert_awaited_once()

    async def test_non_saving_timeout_retains_existing_cancellation_cleanup(self):
        desk, _ = await self.session_fixture(mode='listening')
        await asyncio.wait_for(release_orphaned_session(
            desk, set(), disconnect_delay=0, session_timeout=.005), 1)
        self.assertTrue(desk.session_task.cancelled())
        desk.stop_camera.assert_awaited_once()

    async def test_reconnected_viewer_prevents_camera_close_after_save(self):
        desk, finished = await self.session_fixture()
        clients = set()
        cleanup = asyncio.create_task(release_orphaned_session(
            desk, clients, disconnect_delay=0, session_timeout=.005))
        await self.wait_past_deadline(desk)
        clients.add('reconnected-viewer')
        finished.set()
        await asyncio.wait_for(cleanup, 1)
        desk.stop_camera.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
