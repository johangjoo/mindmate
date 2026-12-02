"""Notebook common-memory integration: synthetic sessions, no device/API work."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from pc_test_app.backend import Desk
from memory_server_client import (MemoryContextUnavailable, MemoryServerClient,
                                 MemoryProcessingError, MemoryServerHTTPError)
from pc_test_app.memory_status import initial_status
import tools

TURNS=[{'role':'user','text':'synthetic user turn'},{'role':'assistant','text':'synthetic reply'}]
SID='11111111-1111-4111-8111-111111111111'
OTHER='22222222-2222-4222-8222-222222222222'
COUNTS=dict(created=1,updated=0,cancelled=0,completed=0,duplicates=0,stale=0)

def task_receipt(session_id=SID):
    return dict(status='done',remaining=0,processed=[dict(status='done',processed=True,
        session_id=session_id,result=dict(COUNTS))],counts=dict(COUNTS))

def saved_response(status='waiting',pending_count=1):
    return dict(session_id=SID,memory_queue={'enqueued':True},extract_result=dict(
        status=status,pending_count=pending_count,task_processing=task_receipt()))

class CommonMemoryAppTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from config import load_config
        with patch('config.resolve_assistant_profile_path', return_value=(
                'pc', Path(__file__).resolve().parents[1] / 'settings/assistant_profile.pc.example.json')), \
             patch.dict('os.environ',{'OPENAI_API_KEY':'synthetic','MINDMATE_PROFILE':'pc',
                'MINDMATE_USER_ID':'synthetic','MINDMATE_OUTPUT_MODE':'realtime_audio'}):
            self.config=replace(load_config(),memory_api_key='synthetic',memory_server_url='https://example.invalid')
        self.desk=Desk();self.desk._config=self.config;self.desk.output='realtime_audio'
        self.desk.session_started=time.monotonic()
        self.memory=Mock(verify=AsyncMock(return_value=True),
            get_memory_pack=AsyncMock(return_value={'text':'common facts and all pending dialogue'}),
            save_session=AsyncMock(return_value=saved_response()),
            get_task_processing_status=AsyncMock(return_value={'session':{'session_id':SID,'status':'pending'}}))
        self.desk.memory=lambda:self.memory
        self.audio=self.enterContext(patch('pc_test_app.backend.ObservedAudio'))
        self.client=self.enterContext(patch('pc_test_app.backend.ObservedClient'))
        self.run=self.enterContext(patch('console_session.run_console_session',new=AsyncMock(return_value=('sleep',TURNS,None,None))))
        self.enterContext(patch('tools.set_memory_server_config'))
        self.enterContext(patch('tools.set_default_location'))
        self.addAsyncCleanup(self.desk.close)

    async def test_context_failures_never_open_realtime_or_audio(self):
        for error in (MemoryContextUnavailable('safe context error'),RuntimeError('private transport detail')):
            self.memory.get_memory_pack.side_effect=error
            with self.assertRaises(MemoryContextUnavailable): await self.desk._real_session()
        self.client.assert_not_called();self.audio.assert_not_called();self.run.assert_not_awaited()
        self.memory.save_session.assert_not_awaited()

    async def test_missing_and_malformed_pack_cannot_fall_back(self):
        for value in (None,{},[],{'text':''},{'text':17},{'text':'  '}):
            self.memory.get_memory_pack.return_value=value
            with self.assertRaises(MemoryContextUnavailable): await self.desk._real_session()
        self.client.assert_not_called();self.audio.assert_not_called()

    async def test_context_failure_notice_is_explicit_not_generic_audio_error(self):
        self.memory.get_memory_pack.side_effect=MemoryContextUnavailable('safe memory failure')
        await self.desk._session()
        self.assertEqual(self.desk.ui.state['notice'],'safe memory failure')
        self.assertFalse(self.desk.active)

    async def test_off_does_not_save_or_flush_and_original_turns_reach_opt_in_save(self):
        await self.desk._real_session()
        self.memory.save_session.assert_not_awaited()
        self.desk.save_raw=True
        await self.desk._real_session()
        self.memory.save_session.assert_awaited_once_with(TURNS,extract=True)
        self.assertEqual(self.desk.memory_save['memory'],dict(status='waiting',pending_count=1))
        self.assertEqual(self.desk.memory_save['raw']['status'],'saved')
        self.assertEqual(self.desk.memory_save['tasks']['status'],'done')
        self.memory.get_task_processing_status.assert_not_awaited()

    async def test_five_waiting_counts_do_not_report_completion_without_saved(self):
        self.desk.save_raw=True
        for count in (1,2,3,4,5,6):
            self.memory.save_session.return_value=saved_response(pending_count=count)
            await self.desk._real_session()
            self.assertEqual(self.desk.memory_save['memory']['status'],'waiting')
            self.assertEqual(self.desk.memory_save['memory']['pending_count'],count)
        self.memory.save_session.return_value=saved_response('saved',0)
        await self.desk._real_session()
        self.assertEqual(self.desk.memory_save['memory']['status'],'saved')

    async def test_save_error_or_malformed_result_never_reports_completion_or_zero(self):
        self.desk.save_raw=True
        for result in (None,{}, {'session_id':'synthetic','memory_queue':{'enqueued':True},'extract_result':{'status':'failed'}},
                {'session_id':'synthetic','memory_queue':{'enqueued':True},'extract_result':{'status':'waiting','pending_count':True}}):
            self.memory.save_session.return_value=result
            await self.desk._real_session()
            self.assertEqual(self.desk.memory_save['memory']['status'],'unknown')
            self.assertIsNone(self.desk.memory_save['memory']['pending_count'])
        self.memory.save_session.side_effect=RuntimeError('private synthetic transport text')
        await self.desk._real_session()
        self.assertNotIn('private synthetic',json.dumps(self.desk.snapshot()))

    async def test_upload_failure_leaves_original_turns_in_outbox_with_queue_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            client=MemoryServerClient('https://example.invalid','synthetic','not-a-key',outbox_directory=directory)
            self.desk.memory=lambda:client;self.desk.save_raw=True
            with patch.object(MemoryServerClient,'verify',new=AsyncMock(return_value=True)), \
                 patch.object(MemoryServerClient,'get_memory_pack',new=AsyncMock(return_value={'text':'common'})), \
                 patch.object(MemoryServerClient,'_post_json',side_effect=RuntimeError('offline')):
                await self.desk._real_session()
            files=list(Path(directory).rglob('*.json'));self.assertEqual(len(files),1)
            saved=json.loads(files[0].read_text(encoding='utf-8'))
            self.assertEqual(saved['turns'],TURNS);self.assertTrue(saved['enqueue_memory'])
            self.assertEqual(self.desk.memory_save['raw']['status'],'unknown')

    async def test_p5_failure_preserves_raw_and_matching_task_success_without_retry(self):
        self.desk.save_raw=True
        self.memory.save_session.side_effect=MemoryProcessingError(SID, MemoryServerHTTPError(502,dict(
            code='memory_or_task_processing_failed',task_processing=task_receipt(),message='private detail')))
        await self.desk._real_session()
        state=self.desk.memory_save
        self.assertEqual(state['raw']['status'],'saved')
        self.assertEqual(state['tasks']['status'],'done')
        self.assertEqual(state['memory']['status'],'unknown')
        self.memory.save_session.assert_awaited_once()
        self.memory.get_task_processing_status.assert_not_awaited()
        self.assertIn('일정 처리 완료',self.desk.ui.state['notice'])
        self.assertNotIn('private detail',json.dumps(self.desk.snapshot()))

    async def test_unknown_or_other_session_receipt_recovers_once_by_exact_session_get(self):
        self.desk.save_raw=True
        for cause in (TimeoutError('private'), MemoryServerHTTPError(409,dict(
                code='task_processing_pending',task_processing=task_receipt(OTHER)))):
            self.memory.save_session.reset_mock()
            self.memory.get_task_processing_status.reset_mock()
            self.memory.save_session.side_effect=MemoryProcessingError(SID,cause)
            self.memory.get_task_processing_status.return_value=dict(last_session_id=OTHER,
                last_result=COUNTS,session=dict(session_id=SID,status='done',processed_at='2026-12-01T10:00:00+09:00',result=COUNTS))
            await self.desk._real_session()
            self.memory.get_task_processing_status.assert_awaited_once_with(SID)
            self.memory.save_session.assert_awaited_once()
            self.assertEqual(self.desk.memory_save['tasks']['status'],'done')
            self.assertEqual(self.desk.memory_save['memory']['status'],'unknown')

    async def test_global_done_and_mismatched_get_never_claim_this_session_done(self):
        self.desk.save_raw=True
        value=saved_response()
        value['extract_result']['task_processing']=task_receipt(OTHER)
        self.memory.save_session.return_value=value
        self.memory.get_task_processing_status.return_value=dict(last_session_id=SID,last_result=COUNTS,
            session=dict(session_id=OTHER,status='done',processed_at='2026-12-01T10:00:00+09:00',result=COUNTS))
        await self.desk._real_session()
        self.memory.get_task_processing_status.assert_awaited_once_with(SID)
        self.assertEqual(self.desk.memory_save['tasks']['status'],'unknown')
        self.assertEqual(self.desk.memory_save['memory']['status'],'waiting')

    async def test_get_failure_does_not_repeat_processing_or_lose_raw_ack(self):
        self.desk.save_raw=True
        self.memory.save_session.side_effect=MemoryProcessingError(SID,TimeoutError('private'))
        self.memory.get_task_processing_status.side_effect=RuntimeError('private')
        await self.desk._real_session()
        self.assertEqual(self.desk.memory_save['raw']['status'],'saved')
        self.assertEqual(self.desk.memory_save['tasks']['status'],'unknown')
        self.memory.save_session.assert_awaited_once()
        self.memory.get_task_processing_status.assert_awaited_once_with(SID)

    async def test_late_get_cannot_overwrite_new_operation_or_account_scope(self):
        for change in ('operation','account'):
            started,release=asyncio.Event(),asyncio.Event()
            self.memory.save_session.side_effect=MemoryProcessingError(SID,TimeoutError('private'))
            async def get_status(session_id):
                started.set();await release.wait()
                return dict(session=dict(session_id=session_id,status='done',processed_at='2026-12-01T10:00:00+09:00',result=COUNTS))
            self.memory.get_task_processing_status.side_effect=get_status
            scope=self.desk._memory_scope();operation=self.desk.memory_operation
            work=asyncio.create_task(self.desk._save_conversation(self.memory,TURNS,operation,scope))
            await started.wait()
            if change=='operation':self.desk.memory_operation+=1
            else:self.desk._config=replace(self.desk._config,memory_user_id='different-synthetic-account')
            self.desk.memory_save=initial_status(self.desk.memory_operation)
            expected=dict(self.desk.memory_save)
            release.set();await work
            self.assertEqual(self.desk.memory_save,expected)

    async def test_new_conversation_clears_previous_receipt_without_save_or_status_call(self):
        self.desk.memory_save=saved_response()
        self.desk._session_runner=lambda desk: asyncio.sleep(0)
        self.desk.start_session()
        self.assertEqual(self.desk.memory_save,initial_status(1))
        await self.desk.session_task
        self.memory.save_session.assert_not_awaited()
        self.memory.get_task_processing_status.assert_not_awaited()

    async def test_real_client_partial_error_to_app_and_single_get_preserves_raw_uuid(self):
        with tempfile.TemporaryDirectory() as directory:
            client=MemoryServerClient('https://example.invalid','synthetic','not-a-key',outbox_directory=directory)
            self.desk.memory=lambda:client;self.desk.save_raw=True
            calls=[];uploaded={}
            def post(url,body,**kwargs):
                calls.append(('POST',url))
                if url.endswith('/sessions'):
                    uploaded.update(body)
                    return dict(session_id=body['client_session_id'],memory_queue=dict(enqueued=True))
                self.assertTrue(url.endswith('/memory-pending/flush'))
                self.assertEqual(body,dict(force=False))
                raise MemoryServerHTTPError(502,dict(code='memory_or_task_processing_failed',
                    task_processing=task_receipt(OTHER),message='private server error'))
            def get(url):
                calls.append(('GET',url))
                self.assertTrue(url.endswith('/task-processing/status?session_id='+uploaded['client_session_id']))
                return dict(pending_count=999,last_session_id=OTHER,last_result=COUNTS,
                    session=dict(session_id=uploaded['client_session_id'],status='done',
                        processed_at='2026-12-01T10:00:00+09:00',result=COUNTS))
            with patch.object(MemoryServerClient,'verify',new=AsyncMock(return_value=True)), \
                 patch.object(MemoryServerClient,'get_memory_pack',new=AsyncMock(return_value={'text':'common'})), \
                 patch.object(MemoryServerClient,'_post_json',side_effect=post), \
                 patch.object(MemoryServerClient,'_get_json',side_effect=get):
                await self.desk._real_session()
            self.assertEqual([method for method,_ in calls],['POST','POST','GET'])
            self.assertEqual(uploaded['turns'],TURNS)
            self.assertTrue(uploaded['enqueue_memory'])
            self.assertEqual(list(Path(directory).rglob('*.json')),[])
            state=self.desk.memory_save
            self.assertEqual(state['session_id'],uploaded['client_session_id'])
            self.assertEqual(state['raw']['status'],'saved')
            self.assertEqual(state['tasks']['status'],'done')
            self.assertEqual(state['tasks']['counts']['created'],1)
            self.assertEqual(state['memory'],dict(status='unknown',pending_count=None))
            self.assertNotIn('private server error',json.dumps(self.desk.snapshot()))

    async def test_character_change_rejected_but_legacy_voice_id_preserved(self):
        self.desk.ui.activate_character('cooking')
        await self.desk.command({'type':'options','save_raw':True})
        self.assertEqual(self.desk.ui.character_id,'cooking')
        with self.assertRaises(ValueError): await self.desk.command({'type':'options','character':'study'})
        self.assertEqual(self.desk.ui.character_id,'cooking')

class CommonToolTests(unittest.TestCase):
    def test_shared_recall_and_no_character_task_filter_or_advertised_switch(self):
        self.assertNotIn('switch_character',[tool['name'] for tool in tools.TOOL_DEFINITIONS])
        with patch.multiple(tools,_MEMORY_SERVER_URL='https://example.invalid',_MEMORY_USER_ID='synthetic',_MEMORY_CHARACTER_ID='cooking'), \
             patch.object(tools,'_memory_post',return_value={'results':[]}) as post, \
             patch.object(tools,'_memory_get',return_value=[]) as get:
            tools.recall_memory('synthetic');tools.list_tasks()
        self.assertEqual(post.call_args.args[1]['active_character_id'],'shared')
        self.assertNotIn('character_id',get.call_args_list[0].args[1])
