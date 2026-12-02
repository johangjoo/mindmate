"""Offline regression coverage for manual conversation priority."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from pc_test_app.backend import Desk


class StartPriorityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.running = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = []

        async def runner(desk):
            self.calls.append(desk.notification)
            self.running.set()
            await self.release.wait()

        self.desk = Desk(session_runner=runner)

    async def asyncTearDown(self):
        self.release.set()
        await self.desk.close()

    async def test_manual_voice_lookup_reserves_start_before_await(self):
        entered, finish = asyncio.Event(), asyncio.Event()
        self.desk.voice_library = object()

        async def lookup(*args):
            entered.set()
            await finish.wait()

        with patch.object(self.desk, 'voice_request', side_effect=lookup):
            command = asyncio.create_task(self.desk.command({'type': 'start'}))
            try:
                await entered.wait()
                self.assertTrue(self.desk.manual_start_pending)
                initial_operation = self.desk.memory_operation
                self.assertFalse(self.desk.start_session(object()))
                self.assertEqual(self.desk.memory_operation, initial_operation)
                self.assertFalse(self.desk.active)
                finish.set()
                await command
                await self.running.wait()
                self.assertEqual(self.calls, [None])
                self.assertFalse(self.desk.manual_start_pending)
            finally:
                finish.set()
                await asyncio.gather(command, return_exceptions=True)

    async def test_lookup_failure_and_cancellation_release_reservation(self):
        self.desk.voice_library = object()
        for failure in (RuntimeError('synthetic'), asyncio.CancelledError()):
            with self.subTest(error=type(failure).__name__):
                with patch.object(self.desk, 'voice_request', new=AsyncMock(side_effect=failure)):
                    with self.assertRaises(type(failure)):
                        await self.desk.command({'type': 'start'})
                self.assertFalse(self.desk.manual_start_pending)
                self.assertFalse(self.desk.active)
                self.assertEqual(self.desk.memory_operation, 0)

    async def test_start_waiting_for_command_lock_has_priority_and_independent_reservation(self):
        await self.desk.command_lock.acquire()
        first = asyncio.create_task(self.desk.command({'type': 'start'}))
        second = asyncio.create_task(self.desk.command({'type': 'start'}))
        try:
            await asyncio.sleep(0)
            self.assertTrue(self.desk.manual_start_pending)
            self.assertFalse(self.desk.start_session(object()))
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            self.assertTrue(self.desk.manual_start_pending)
            self.assertFalse(self.desk.start_session(object()))
            self.desk.command_lock.release()
            await second
            await self.running.wait()
            self.assertFalse(self.desk.manual_start_pending)
            self.assertEqual(self.calls, [None])
        finally:
            if self.desk.command_lock.locked():
                self.desk.command_lock.release()
            for command in (first, second):
                if not command.done():
                    command.cancel()
            await asyncio.gather(first, second, return_exceptions=True)

    async def test_active_session_is_not_replaced_or_reset_by_auto_start(self):
        self.assertTrue(self.desk.start_session())
        await self.running.wait()
        session = self.desk.session_task
        operation = self.desk.memory_operation
        self.desk.ui.update(mode='saving')
        self.desk.memory_save['raw']['status'] = 'saved'
        self.assertFalse(self.desk.start_session(object()))
        self.assertFalse(self.desk.start_session())
        self.assertIs(self.desk.session_task, session)
        self.assertEqual(self.desk.memory_operation, operation)
        self.assertEqual(self.desk.memory_save['raw']['status'], 'saved')
        self.assertEqual(self.calls, [None])

    async def test_diagnostic_blocks_automatic_session_and_runtime_only(self):
        self.desk.diagnostic = True
        self.desk.config_ready = True
        with patch('pc_test_app.reminders.configured') as configured:
            self.desk.start_reminders()
            configured.assert_not_called()
        self.assertIsNone(self.desk.reminders)
        self.assertFalse(self.desk.start_session(object()))
        self.assertEqual(self.desk.memory_operation, 0)
        await self.desk.command({'type': 'start'})
        await self.running.wait()
        self.assertEqual(self.calls, [None])

    async def test_voice_operation_and_stopping_block_auto_without_side_effects(self):
        for flag in ('voice_operation', 'stopping', '_manual_start_requests'):
            with self.subTest(flag=flag):
                setattr(self.desk, flag, True)
                try:
                    self.assertFalse(self.desk.start_session(object()))
                    self.assertFalse(self.desk.active)
                    self.assertEqual(self.desk.memory_operation, 0)
                finally:
                    setattr(self.desk, flag, False)


if __name__ == '__main__':
    unittest.main()
