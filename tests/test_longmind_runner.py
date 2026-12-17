"""Integration boundaries: no gold leakage, no network inference in fixtures, correct accounting."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch, MagicMock

from eval.longmind_models import Journal, Provider, TokenBudget, usd
from eval.longmind_runner import load_dataset, DEFAULT_DATA, DEFAULT_TOKENIZER, judge_answer, judge_history, summarize, cost_timeline
from eval.longmind_storage import split_fragments, extraction_messages, Store


@unittest.skipUnless((DEFAULT_DATA/'manifest.json').exists() and (DEFAULT_TOKENIZER/'tokenizer.json').exists(),
                     'requires private LongMind dataset and native tokenizer')
class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=load_dataset(DEFAULT_DATA)
        cls.budget=TokenBudget(DEFAULT_TOKENIZER)

    def provider(self, live=False):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        journal=Journal(Path(temp.name)/'run')
        return Provider(self.data['protocol'],self.budget,journal,live=live)

    def test_native_chunk_split_preserves_every_character_and_offset(self):
        source=dict(session_id='s1',session_date='2026-09-03',turn_id='t1',role='user',
                    text='첫 문장이다. 다음 문장이 길다. '+('한글공백없는아주긴문장'*100),start=0)
        source['end']=len(source['text'])
        chunks=list(split_fragments([source],lambda c:sum(len(x['text']) for x in c)<=70))
        self.assertGreater(len(chunks),3)
        self.assertEqual(''.join(x['text'] for c in chunks for x in c),source['text'])
        last=0
        for c in chunks:
            for x in c:
                self.assertEqual(x['start'],last)
                self.assertEqual(x['text'],source['text'][x['start']:x['end']])
                last=x['end']
        self.assertEqual(last,source['end'])
        with self.assertRaises(ValueError):
            list(split_fragments([source],lambda c:False))

    def test_qwen_native_template_is_non_thinking_and_output_reserve_guarded(self):
        text=self.budget.render([dict(role='user',content='안녕')])
        self.assertTrue(text.endswith('<think>\n\n</think>\n\n'))
        provider=self.provider()
        with self.assertRaises(ValueError):
            provider.chat('qwen3:8b-q8_0',[dict(role='user',content='가'*50000)],'extraction',fixture={})
        self.assertFalse(provider.journal.rows)

    def test_no_inference_in_fixture_and_no_fake_dollar_measurements(self):
        provider=self.provider()
        with patch('openai.OpenAI',side_effect=AssertionError('network forbidden')), \
             patch('httpx.post',side_effect=AssertionError('network forbidden')):
            answer=provider.chat('gpt-4o',[dict(role='user',content='a')],'reader',fixture='b')
            vector=provider.embed('fact')
        self.assertEqual(answer,'b')
        self.assertEqual(len(vector),1536)
        rows=[x for x in provider.journal.rows if x['kind']=='usage']
        self.assertTrue(all(x['simulated'] and x['usd'] is None for x in rows))
        with self.assertRaises(RuntimeError):
            _=provider.client

    def test_cached_tokens_and_reasoning_not_double_charged(self):
        rate=dict(input=5,cached_input=.5,output=30)
        usage=dict(input_tokens=1000,cached_tokens=800,output_tokens=100,reasoning_tokens=90)
        self.assertAlmostEqual(usd(usage,rate),.0044)
        self.assertAlmostEqual(usd(usage,rate,no_cache=True),.008)
        with self.assertRaises(ValueError):
            usd(usage|dict(cached_tokens=1001),rate)

    def test_live_openai_contract_and_usage_saved_on_truncated_output(self):
        provider=self.provider(live=True)
        raw=dict(prompt_tokens=100,completion_tokens=30,
                 prompt_tokens_details=dict(cached_tokens=50),completion_tokens_details=dict(reasoning_tokens=20))
        response=NS(usage=NS(model_dump=lambda:raw),model='gpt-5.5-2026-04-23',
                    choices=[NS(message=NS(content='{}'),finish_reason='length')])
        client=MagicMock()
        client.chat.completions.create.return_value=response
        provider._client=client
        with self.assertRaises(ValueError):
            provider.chat('gpt-5.5',[dict(role='user',content='JSON')],'extraction',json_mode=True)
        kwargs=client.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs['model'],'gpt-5.5-2026-04-23')
        self.assertEqual(kwargs['reasoning_effort'],'medium')
        self.assertEqual(kwargs['max_completion_tokens'],10000)
        self.assertNotIn('tools',kwargs)
        self.assertNotIn('temperature',kwargs)
        self.assertEqual([x['kind'] for x in provider.journal.rows],['request','usage','call_error'])
        self.assertEqual(client.chat.completions.create.call_count,1)

    def test_live_ollama_contract_uses_exact_counted_prompt(self):
        provider=self.provider(live=True)
        messages=[dict(role='user',content='JSON으로 답하라')]
        response=NS(raise_for_status=lambda:None,json=lambda:dict(response='{"facts":[]}',
            done_reason='stop',model='qwen3:8b-q8_0',prompt_eval_count=20,eval_count=5))
        with patch('httpx.post',return_value=response) as post, patch('eval.longmind_models.PowerSampler') as power:
            power.return_value.__enter__.return_value.energy.return_value=None
            result=provider.chat('qwen3:8b-q8_0',messages,'extraction',json_mode=True)
        body=post.call_args.kwargs['json']
        self.assertEqual(body['prompt'],self.budget.render(messages))
        self.assertTrue(body['raw'])
        self.assertFalse(body['think'])
        self.assertEqual(body['options']['num_ctx'],16384)
        self.assertEqual(result,{'facts':[]})

    def test_judge_receives_gold_but_no_condition_or_pack(self):
        provider=self.provider()
        q=self.data['questions'][0]
        turns={t['turn_id']:t for s in self.data['sessions'] for t in s['turns']}
        judge_answer(provider,q,'모른다',turns,self.data['sessions'])
        request=next(r for r in provider.journal.rows if r['kind']=='request')
        body=json.loads(request['messages'][2]['content'])
        self.assertEqual(body['expected_answer'],q['expected_answer'])
        self.assertNotIn('model',body)
        self.assertNotIn('memory_pack',body)
        self.assertNotIn('question_id',body)

    def test_judge_has_supporting_details_outside_curated_evidence(self):
        q=next(q for q in self.data['questions'] if q['question_id']=='Q002')
        history=judge_history(self.data['sessions'],q)
        self.assertTrue(any('라즈베리파이에' in t['text'] for t in history if t['role']=='user'))
        self.assertTrue(all(t['session_id']==self.data['sessions'][0]['session_id'] for t in history))
        self.assertNotIn('LMME-v1-S01-T013',q['evidence_turn_ids'])

    def test_judge_non_schedule_label_does_not_invalidate_correct_answer(self):
        provider=self.provider()
        q=next(q for q in self.data['questions'] if q['question_id']=='Q016')
        turns={t['turn_id']:t for s in self.data['sessions'] for t in s['turns']}
        with patch.object(provider,'chat',return_value=dict(correct=1,reason='복용 종료',date_label='CURRENT_26',needs_review=False)):
            result=judge_answer(provider,q,'복용 종료',turns,self.data['sessions'])
        self.assertEqual(result['correct'],1)
        self.assertEqual(result['date_label'],'OTHER')

    def test_judge_unknown_schedule_label_is_flagged_for_review(self):
        provider=self.provider();q=self.data['questions'][0]
        turns={t['turn_id']:t for s in self.data['sessions'] for t in s['turns']}
        with patch.object(provider,'chat',return_value=dict(correct=1,reason='22일',date_label='DAY_22',needs_review=False)):
            result=judge_answer(provider,q,'22일',turns,self.data['sessions'])
        self.assertEqual(result['correct'],1)
        self.assertEqual(result['raw_date_label'],'DAY_22')
        self.assertTrue(result['needs_review'])

    def test_judge_midpoint_stops_before_following_assistant(self):
        for q in (q for q in self.data['questions'] if q.get('after_turn_id')):
            history=judge_history(self.data['sessions'],q)
            self.assertEqual(history[-1]['turn_id'],q['after_turn_id'])
            self.assertEqual(history[-1]['role'],'user')
        bad=self.data['questions'][0]|dict(after_turn_id='absent')
        with self.assertRaises(ValueError):judge_history(self.data['sessions'],bad)

    def test_reconciliation_rejects_outside_candidate_target(self):
        provider=self.provider()
        store=Store(None,'lmme_run_test',self.data['protocol'],provider,'gpt-4o',self.data['snapshot'])
        with patch.object(provider,'chat',return_value={'action':'UPDATE','target_id':999}):
            with self.assertRaises(ValueError):
                store.decide({'content':'a'},[dict(memory_id=1,content='b')])

    def test_operating_and_evaluation_costs_separate(self):
        provider=self.provider()
        journal=provider.journal
        for purpose,price in [('extraction',1),('reconciliation',2),('embedding',3),('reader',4),('judge',5)]:
            journal.append('usage',purpose=purpose,usage=dict(input_tokens=10,output_tokens=2),
                           usd=price,usd_zero_cache=price)
        journal.append('session_start',input_tokens_estimate=100,usd_estimate_zero_cache=.2)
        result=summarize(journal,{},dict(pairs=[]),True)
        self.assertEqual(result['operating_api']['usd'],6)
        self.assertEqual(result['evaluation_overhead']['usd'],9)
        self.assertEqual(result['combined_actual_api_usd'],15)
        self.assertEqual(result['operating_total_usd_estimate'],6.2)

    def test_cost_timeline_has_no_reader_cost_and_includes_residual_flush(self):
        journal=self.provider().journal
        for n in range(1,11):
            journal.append('session_start',session=n,input_tokens_estimate=100,usd_estimate_zero_cache=.1)
        journal.event_id='P3:S10:final_save'
        journal.append('usage',purpose='extraction',usage=dict(input_tokens=20,output_tokens=5,cached_tokens=10),usd=.2)
        journal.event_id='P3:S10:final_flush:Q051'
        journal.append('usage',purpose='reader',usage=dict(input_tokens=900,output_tokens=5),usd=100)
        rows=cost_timeline(journal,True)
        self.assertEqual(len(rows),20)
        self.assertEqual(rows[-1]['delta_tokens'],25)
        self.assertEqual(rows[-1]['cumulative_tokens'],1025)
        self.assertAlmostEqual(rows[-1]['cumulative_usd_estimate'],1.2)


if __name__=='__main__':
    unittest.main()
