"""Mini-only experiment boundaries; never performs inference or DB writes."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from eval.longmind_models import TokenBudget, Provider, Journal
from eval.longmind_runner import (load_dataset, writer_indices, run_condition, preflight,
                                 apply_writer_output_limit, valid_mini_length_recovery)
from eval.longmind_storage import Store

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data/longmindmemeval/mini-v4-20261027'

@unittest.skipUnless((DATA/'manifest.json').exists(), 'Requires local frozen mini experiment')
class MiniBoundaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.data=load_dataset(DATA)

    def test_reader_model_cannot_be_started_as_storage_condition(self):
        self.assertEqual(writer_indices(self.data['protocol']),[0])
        with patch('eval.longmind_runner.psycopg.connect',side_effect=AssertionError('DB must not be reached')):
            with self.assertRaises(ValueError):
                run_condition(self.data,1,1,Path('unused'),Path('missing'),dataset=DATA)

    def test_exact_full_prompt_no_legacy_appendix_or_gold_in_request(self):
        s=Store(None,'unused',self.data['protocol'],None,'gpt-5.4-mini',self.data['snapshot'])
        fragments=[dict(role='user',text='다음에는 전원 점검을 하자.',turn_id='U1')]
        request=s.extraction_request(fragments,'2026-09-03')
        prompt=(ROOT/'docs/기억/프롬프트초안_2026-10-27/gpt54mini_extraction_v4.txt').read_text(encoding='utf8')
        self.assertEqual(request[0]['content'],prompt)
        self.assertEqual(json.loads(request[1]['content']),dict(as_of_date='2026-09-03',dialogue=fragments))

    def test_adjusted_reconciliation_is_used_with_same_output_contract(self):
        provider=MagicMock();provider.chat.return_value={'action':'UPDATE','target_id':1}
        s=Store(None,'unused',self.data['protocol'],provider,'gpt-5.4-mini',self.data['snapshot'])
        s.decide(dict(content='새 날짜',memory_type='task',event_time='2026-10-29'),[dict(memory_id=1,content='옛 날짜')])
        request=provider.chat.call_args.args[1][0]['content']
        self.assertIn('UPDATE/CONFLICT는 기존 행 전체를 만료',request)
        self.assertIn('id=1',request)
        self.assertNotIn('expected_answer',request)

    def test_api_only_budget_needs_no_local_assets_and_checks_input_cap(self):
        budget=TokenBudget()
        self.assertGreater(budget.count([dict(role='user',content='안녕')]),0)
        with self.assertRaises(ValueError):budget.count([dict(role='user',content='안녕')],local=True)
        with tempfile.TemporaryDirectory() as tmp:
            journal=Journal(Path(tmp)/'run')
            provider=Provider(self.data['protocol'],budget,journal,live=False)
            with patch.object(budget,'count',return_value=272001):
                with self.assertRaises(ValueError):provider.chat('gpt-5.4-mini',[dict(role='user',content='test')],'extraction')
            self.assertEqual(journal.rows,[])

    def test_preflight_does_not_require_ollama(self):
        client=MagicMock();client.models.retrieve.side_effect=lambda name:type('Model',(),{'id':name})()
        with patch('eval.longmind_runner.psycopg.connect',side_effect=ConnectionError), \
             patch('openai.OpenAI',return_value=client), \
             patch('eval.longmind_runner.httpx.get',side_effect=AssertionError('Ollama forbidden')):
            report=preflight(self.data,Path('missing-local-tokenizer'))
        self.assertEqual(report['checks']['ollama'],{'required':False})
        self.assertEqual(report['checks']['storage_models'],['gpt-5.4-mini'])
        self.assertEqual(report['inference_calls'],0)
        self.assertEqual(len(report['problems']),1)
        client.chat.completions.create.assert_not_called()

    def test_source_and_gold_are_byte_identical_to_original(self):
        for name in ['sessions.json','questions_gold.json','events_gold.json','negative_controls.json','evaluation_schedule.json','source_settings_snapshot.json']:
            self.assertEqual((DATA/name).read_bytes(),(ROOT/'data/longmindmemeval/v3'/name).read_bytes())

    def test_output_amendment_preserves_prompts_reader_and_frozen_data(self):
        original=json.dumps(self.data,sort_keys=True)
        amended=apply_writer_output_limit(self.data,100000)
        self.assertEqual(amended['protocol']['models'][0]['output_limit'],100000)
        self.assertEqual(amended['protocol']['models'][1:],self.data['protocol']['models'][1:])
        amended['protocol']['models'][0]['output_limit']=10000
        self.assertEqual(amended,self.data)
        self.assertEqual(json.dumps(self.data,sort_keys=True),original)
        with self.assertRaises(ValueError):apply_writer_output_limit(self.data,128001)

    def test_length_recovery_rejects_other_failure_partial_writes_and_second_retry(self):
        rows=[dict(kind='consolidation_complete',processed_through=n) for n in [1,2,3]]
        rows += [dict(kind='request',request_id=100,purpose='extraction',output_limit=10000),
                 dict(kind='usage',request_id=100,purpose='extraction',finish_reason='length',
                      usage={'output_tokens':10000},visible_output_tokens_o200k=0),
                 dict(kind='call_error',request_id=100,event_id='P1:S04:scheduled_save')]
        completion=dict(status='failed',error_type='ValueError')
        def valid(r=rows,c=completion):return valid_mini_length_recovery(r,c,'gpt-5.4-mini',1,100000)
        self.assertTrue(valid())
        self.assertFalse(valid(c=dict(status='failed',error_type='RateLimitError')))
        self.assertFalse(valid(rows[:-1]+[dict(kind='usage',purpose='embedding')]+rows[-1:]))
        self.assertFalse(valid([dict(kind='manual_output_limit_recovery')]+rows))
        changed=json.loads(json.dumps(rows));changed[-2]['finish_reason']='stop'
        self.assertFalse(valid(changed))

if __name__=='__main__':unittest.main()
