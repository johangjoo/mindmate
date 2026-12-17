"""T111 PC session saving, using receipts only; no hardware, DB, or model calls."""
import asyncio
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from memory_server_client import MemoryProcessingError, MemoryServerHTTPError
from pc_test_app.backend import Desk
from pc_test_app.server import release_orphaned_session
from pc_test_app.save_status import empty_status, task_status_receipt

SID='12345678-1234-4567-8123-123456789012'
OTHER='12345678-1234-4567-8123-123456789013'
COUNTS=dict(created=1,updated=2,cancelled=0,completed=1,duplicates=0,stale=0)
TURNS=[{'role':'user','text':'시험 원문\n내일 일정 바꿔 줘'}, {'role':'assistant','text':'응답 원문'}]


def task_phase(sid=SID, *, status='done'):
    return dict(status=status,remaining=0 if status=='done' else 1,
                processed=[dict(status='done',processed=True,session_id=sid,result=dict(COUNTS))] if sid else [])


def saved_result(*,memory='waiting',sid=SID,task_sid=SID):
    return dict(session_id=sid,extract_result=dict(status=memory,pending_count=1 if memory=='waiting' else 0,
                processed_session_ids=[sid] if memory=='saved' else [],task_processing=task_phase(task_sid)))


def client(result=None,error=None,status=None):
    return Mock(save_session=AsyncMock(return_value=result,side_effect=error),
                get_task_processing_status=AsyncMock(return_value=status))


class ConversationSaveTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_id_does_not_accept_equivalent_hyphenated_receipt(self):
        legacy=SID.replace('-','')
        state=empty_status()
        state.update(raw='saved',tasks='unknown')
        payload=dict(session=dict(session_id=SID,status='done',result=COUNTS,
                                  processed_at='2026-12-01T12:00:00+09:00'))
        self.assertFalse(task_status_receipt(state,payload,legacy))
        self.assertEqual(state['tasks'],'unknown')
        payload['session']['session_id']=legacy
        self.assertTrue(task_status_receipt(state,payload,legacy))
        self.assertEqual(state['tasks'],'done')

    async def test_off_and_empty_do_not_upload_or_process(self):
        for enabled,turns in ((False,TURNS),(True,[])):
            desk=Desk();memory=client()
            await desk.save_conversation(memory,turns,enabled=enabled)
            memory.save_session.assert_not_awaited()
            memory.get_task_processing_status.assert_not_awaited()
            self.assertEqual(desk.conversation_save['raw'],'empty' if enabled else 'off')

    async def test_first_four_sessions_process_tasks_before_memory_threshold(self):
        desk=Desk();memory=client(saved_result());original=deepcopy(TURNS)
        await desk.save_conversation(memory,TURNS,enabled=True)
        memory.save_session.assert_awaited_once_with(original,extract=True)
        memory.get_task_processing_status.assert_not_awaited()
        state=desk.snapshot()['conversation_save']
        self.assertEqual((state['raw'],state['tasks'],state['memory']),('saved','done','waiting'))
        self.assertEqual(state['task_counts'],dict(create=1,update=2,cancel=0,complete=1))
        self.assertEqual(state['pending_count'],1)
        self.assertEqual(TURNS,original)
        self.assertNotIn('시험 원문',str(desk.snapshot()))

    async def test_fifth_session_and_older_batch_have_separate_memory_status(self):
        for ids,expected in (([SID],'saved'),([OTHER],'waiting')):
            result=saved_result(memory='saved')
            result['extract_result']['processed_session_ids']=ids
            desk=Desk();memory=client(result)
            await desk.save_conversation(memory,TURNS,enabled=True)
            self.assertEqual(desk.conversation_save['memory'],expected)

    async def test_assistant_only_upload_has_no_task_or_memory_processing_claim(self):
        desk=Desk();memory=client({'session_id':SID})
        await desk.save_conversation(memory,[{'role':'assistant','text':'안녕'}],enabled=True)
        self.assertEqual(desk.conversation_save['tasks'],'skipped')
        self.assertEqual(desk.conversation_save['memory'],'skipped')
        memory.get_task_processing_status.assert_not_awaited()

    async def test_other_session_latest_success_cannot_confirm_current_session(self):
        status=dict(last_session_id=OTHER,last_result=COUNTS,
                    session=dict(session_id=SID,status='pending',result=None,processed_at=None))
        desk=Desk();memory=client(saved_result(task_sid=OTHER),status=status)
        await desk.save_conversation(memory,TURNS,enabled=True)
        self.assertEqual(desk.conversation_save['tasks'],'waiting')
        self.assertIsNone(desk.conversation_save['task_counts'])
        memory.get_task_processing_status.assert_awaited_once_with(session_id=SID)
        memory.save_session.assert_awaited_once()

    async def test_malformed_receipt_and_unrelated_lookup_are_unknown(self):
        result=saved_result()
        result['extract_result']['task_processing']['processed'][0]['processed']='yes'
        status=dict(session=dict(session_id=OTHER,status='done',result=COUNTS))
        desk=Desk();memory=client(result,status=status)
        await desk.save_conversation(memory,TURNS,enabled=True)
        self.assertEqual(desk.conversation_save['tasks'],'unknown')
        self.assertEqual(desk.conversation_save['raw'],'saved')

    async def test_task_commit_then_memory_failure_preserves_task_success(self):
        error=MemoryProcessingError(SID,MemoryServerHTTPError(502,dict(task_processing=task_phase())))
        desk=Desk();memory=client(error=error)
        await desk.save_conversation(memory,TURNS,enabled=True)
        state=desk.conversation_save
        self.assertEqual((state['raw'],state['tasks'],state['memory']),('saved','done','failed'))
        memory.get_task_processing_status.assert_not_awaited()
        self.assertNotIn('원문 저장 실패',str(desk.logs))

    async def test_failed_task_phase_with_current_done_receipt_does_not_claim_p5_failure(self):
        error=MemoryProcessingError(SID,MemoryServerHTTPError(502,dict(task_processing=None)))
        status=dict(session=dict(session_id=SID,status='done',result=COUNTS,
                                 processed_at='2026-12-01T12:00:00+09:00'))
        desk=Desk();memory=client(error=error,status=status)
        await desk.save_conversation(memory,TURNS,enabled=True)
        self.assertEqual((desk.conversation_save['raw'],desk.conversation_save['tasks'],
                          desk.conversation_save['memory']),('saved','done','unknown'))
        memory.save_session.assert_awaited_once()
        memory.get_task_processing_status.assert_awaited_once_with(session_id=SID)

    async def test_busy_and_remaining_use_get_once_and_never_retry_post(self):
        for phase in ('busy','remaining'):
            error=MemoryProcessingError(SID,MemoryServerHTTPError(409,dict(task_processing=task_phase(None,status=phase))))
            memory=client(error=error,status=dict(session=dict(session_id=SID,status='pending',result=None,processed_at=None)))
            desk=Desk()
            await desk.save_conversation(memory,TURNS,enabled=True)
            self.assertEqual(desk.conversation_save['raw'],'saved')
            self.assertEqual(desk.conversation_save['tasks'],phase)
            self.assertEqual(desk.conversation_save['memory'],'waiting')
            memory.save_session.assert_awaited_once()
            memory.get_task_processing_status.assert_awaited_once_with(session_id=SID)

    async def test_timeout_recovers_only_matching_task_receipt(self):
        error=MemoryProcessingError(SID,TimeoutError('private response'))
        status=dict(session=dict(session_id=SID,status='done',result=COUNTS,processed_at='2026-12-01T12:00:00+09:00'))
        desk=Desk();memory=client(error=error,status=status)
        await desk.save_conversation(memory,TURNS,enabled=True)
        self.assertEqual((desk.conversation_save['tasks'],desk.conversation_save['memory']),('done','unknown'))
        self.assertNotIn('private response',str(desk.snapshot()))
        memory.save_session.assert_awaited_once()

    async def test_incomplete_get_receipts_do_not_claim_current_task_complete(self):
        base=dict(session_id=SID,status='done',result=COUNTS,processed_at='2026-12-01T12:00:00+09:00')
        cases=[]
        for field in ('processed_at','session_id'):
            item=deepcopy(base);item.pop(field);cases.append(item)
        for field in ('created','updated','cancelled','completed','duplicates','stale'):
            for value in (None,True,-1):
                item=deepcopy(base);item['result'][field]=value;cases.append(item)
        for stamp in ('invalid','2026-12-01T12:00:00',None):
            item=deepcopy(base);item['processed_at']=stamp;cases.append(item)
        item=deepcopy(base);item['status']='pending';cases.append(item)
        for item in cases:
            with self.subTest(receipt=item):
                desk=Desk();memory=client(error=MemoryProcessingError(SID,TimeoutError()),status=dict(session=item))
                await desk.save_conversation(memory,TURNS,enabled=True)
                self.assertEqual(desk.conversation_save['tasks'],'unknown')
                self.assertEqual(desk.conversation_save['raw'],'saved')

    async def test_unavailable_status_keeps_raw_ack_without_inventing_completion(self):
        memory=client(error=MemoryProcessingError(SID,TimeoutError()))
        memory.get_task_processing_status.side_effect=RuntimeError('offline')
        desk=Desk()
        await desk.save_conversation(memory,TURNS,enabled=True)
        self.assertEqual((desk.conversation_save['raw'],desk.conversation_save['tasks']),('saved','unknown'))
        memory.get_task_processing_status.assert_awaited_once()

    async def test_raw_failure_does_not_flush_or_claim_raw_saved(self):
        desk=Desk();memory=client(error=RuntimeError('private details'))
        await desk.save_conversation(memory,TURNS,enabled=True)
        self.assertEqual(desk.conversation_save['raw'],'failed')
        memory.get_task_processing_status.assert_not_awaited()
        memory.save_session.assert_awaited_once()
        self.assertNotIn('private details',str(desk.snapshot()))

    async def test_cancelled_response_stays_unconfirmed(self):
        entered=asyncio.Event()
        async def pending(*args,**kwargs):
            entered.set()
            await asyncio.Event().wait()
        desk=Desk();memory=client()
        memory.save_session.side_effect=pending
        task=asyncio.create_task(desk.save_conversation(memory,TURNS,enabled=True))
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        self.assertEqual(desk.conversation_save['raw'],'unknown')
        self.assertEqual(desk.conversation_save['tasks'],'unknown')
        memory.get_task_processing_status.assert_not_awaited()

    async def test_orphan_save_can_outlast_drain_then_closes_camera(self):
        finish=asyncio.Event()
        async def run(desk):
            desk.ui.update(mode='saving')
            await finish.wait()
        desk=Desk(session_runner=run)
        desk.close_camera=AsyncMock()
        desk.start_session()
        await asyncio.sleep(0)
        orphan=asyncio.create_task(release_orphaned_session(desk,lambda:False,grace_seconds=0,drain_seconds=.01))
        await asyncio.sleep(.03)
        self.assertTrue(desk.active)
        self.assertFalse(orphan.done())
        desk.close_camera.assert_not_awaited()
        finish.set()
        await orphan
        desk.close_camera.assert_awaited_once()
        await desk.close()

    async def test_orphan_while_connecting_cancels_child_and_closes_camera(self):
        desk=Desk(session_runner=lambda desk:asyncio.Event().wait())
        desk.close_camera=AsyncMock()
        desk.start_session()
        await release_orphaned_session(desk,lambda:False,grace_seconds=0,drain_seconds=.01)
        self.assertFalse(desk.active)
        desk.close_camera.assert_awaited_once()
        await desk.close()

    async def test_start_freezes_save_setting_before_session_task_runs(self):
        memory=client(saved_result())
        async def run(desk):
            await desk.save_conversation(memory,TURNS,enabled=desk._session_save_enabled)
        desk=Desk(session_runner=run)
        desk.save_raw=True
        desk.start_session()
        desk.save_raw=False
        await desk.session_task
        memory.save_session.assert_awaited_once_with(TURNS,extract=True)
        self.assertEqual(desk.conversation_save['raw'],'saved')
        await desk.close()

    async def test_new_viewer_cancels_cleanup_without_canceling_pending_save(self):
        finish=asyncio.Event()
        viewers=[]
        async def run(desk):
            desk.ui.update(mode='saving')
            await finish.wait()
        desk=Desk(session_runner=run)
        desk.close_camera=AsyncMock()
        desk.start_session()
        await asyncio.sleep(0)
        orphan=asyncio.create_task(release_orphaned_session(desk,lambda:bool(viewers),grace_seconds=0,drain_seconds=.01))
        await asyncio.sleep(.03)
        viewers.append('returned')
        orphan.cancel()
        with self.assertRaises(asyncio.CancelledError):await orphan
        self.assertTrue(desk.active)
        finish.set()
        await desk.session_task
        desk.close_camera.assert_not_awaited()
        await desk.close()


if __name__=='__main__':unittest.main()
