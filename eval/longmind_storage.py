"""Production memory storage in a fresh schema, with explicit evaluation-only adapters."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from datetime import date
import json
from pathlib import Path
import re
from unittest.mock import patch

from psycopg import sql
from psycopg.types.json import Jsonb

from eval.longmind_clock import ClockConnection, at_session_date, python_clock, prepare_clock_defaults, fresh_shared_pack
from eval.longmind_models import dumps
from server import memory
from server.future_tasks import store_future_tasks

ROOT = Path(__file__).resolve().parents[1]


def create_schema(conn, name):
    if not re.fullmatch(r'lmme_run_[a-z0-9_]+', name):
        raise ValueError('Invalid isolated schema')
    conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(name)))
    conn.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(sql.Identifier(name)))
    ddl = (ROOT/'server/schema.sql').read_text(encoding='utf-8')
    for table in ('users', 'raw_sessions', 'memory_facts', 'user_memory_sections'):
        statement = re.search(r'CREATE TABLE IF NOT EXISTS '+table+r' \([\s\S]*?\n\);', ddl).group()
        conn.execute(statement.replace('VECTOR(1536)', 'public.vector(1536)'))
    task_sql = (ROOT/'server/migrations/001_future_tasks.sql').read_text(encoding='utf-8')
    conn.execute(task_sql)
    conn.execute('CREATE TABLE fact_provenance (id BIGSERIAL PRIMARY KEY, memory_id BIGINT, '
                 'event_id TEXT NOT NULL, payload JSONB NOT NULL)')
    prepare_clock_defaults(conn, name)


def extraction_messages(rules, appendix, fragments, as_of):
    return [dict(role='system', content=rules + '\n' + appendix + '\n'
        '추가 규칙: source_turn_ids는 제공된 user 발언의 turn_id 배열이다. '
        '각 항목에 반드시 포함한다. 여러 날짜가 있으면 각 발언의 session_date를 기준으로 '
        '상대 날짜를 해석한다. 현재 상태가 바뀐 경우 최신 상태와 필요한 과거 이력을 구분한다. '
        'future_tasks에도 source_turn_ids를 넣는다. JSON 객체에 facts와 future_tasks 배열을 모두 반환한다.'),
        dict(role='user', content=dumps(dict(as_of_date=as_of, dialogue=fragments)))]


def fragments_for(sessions):
    return [dict(session_id=s['session_id'], session_date=s['session_date'],
                 turn_id=t['turn_id'], role=t['role'], speaker_id=t.get('speaker_id', t['role']),
                 text=t['text'], start=0, end=len(t['text'])) for s in sessions for t in s['turns']]


def split_fragments(fragments, fits):
    """Greedy complete-turn chunks; oversized turns split at sentence/space boundaries.

    Character offsets ensure exact reconstruction even when a single sentence exceeds context.
    No overlap and no discarded whitespace. Gold is never accepted by this API.
    """
    queue = list(fragments)
    chunk = []
    while queue:
        item = queue.pop(0)
        if fits(chunk + [item]):
            chunk.append(item)
            continue
        if chunk:
            yield chunk
            chunk = []
            queue.insert(0, item)
            continue
        text = item['text']
        lo, hi = 1, len(text)-1
        best = 0
        while lo <= hi:
            mid = (lo+hi)//2
            if fits([item | dict(text=text[:mid], end=item['start']+mid)]):
                best, lo = mid, mid+1
            else:
                hi = mid-1
        if not best:
            raise ValueError('Instructions/output reserve leave no room for one character')
        boundaries = [m.end() for m in re.finditer(r'[.!?。]\s+|\n|\s+', text[:best])]
        cut = boundaries[-1] if boundaries else best
        yield [item | dict(text=text[:cut], end=item['start']+cut)]
        queue.insert(0, item | dict(text=text[cut:], start=item['start']+cut))
    if chunk:
        yield chunk


class Store:
    def __init__(self, conn, schema, protocol, provider, writer, snapshot):
        self.conn, self.schema, self.protocol = conn, schema, protocol
        self.provider, self.writer, self.snapshot = provider, writer, snapshot
        self.user = protocol['user_id']

    def writer_prompt(self, kind):
        return self.protocol.get('writer_prompts', {}).get(self.writer, {}).get(kind)

    def extraction_request(self, fragments, day):
        override = self.writer_prompt('extraction')
        if override is not None:
            # The complete frozen prompt already includes schema and shared rules.
            return [dict(role='system', content=override), dict(role='user',
                content=dumps(dict(as_of_date=day, dialogue=fragments)))]
        rules = self.snapshot['server/memory.py']['constants']['EXTRACT_RULES'] + '\n' + \
                self.snapshot['server/future_tasks.py']['constants']['FUTURE_TASK_RULES']
        return extraction_messages(rules, self.protocol['storage_policy_overrides']['rules_appendix'], fragments, day)

    @contextmanager
    def clock(self, day):
        instant = at_session_date(date.fromisoformat(day))
        wrapped = ClockConnection(self.conn, self.schema, instant)
        with python_clock(instant):
            yield wrapped

    def ingest(self, session):
        with self.clock(session['session_date']) as conn:
            conn.execute('INSERT INTO raw_sessions(session_id,user_id,session_date,transcript,raw_text) '
                         'VALUES (%s,%s,%s,%s,%s)', (session['session_id'], self.user,
                         session['session_date'], Jsonb(session['turns']),
                         '\n'.join(t['role']+': '+t['text'] for t in session['turns'])))

    def pack(self, day):
        with self.clock(day) as conn:
            pack = fresh_shared_pack(conn, self.user)
            # Audit is evaluator-only and never passed to reader or writer.
            facts = conn.execute('SELECT memory_id,content,summary_for_prompt,memory_type,event_time,'
                'valid_until,selection_status,parked_reason,source_session_id FROM memory_facts '
                'WHERE user_id=%s ORDER BY memory_id', (self.user,)).fetchall()
        self.provider.journal.append('pack', as_of=day, pack=pack, fact_trace=facts)
        return pack['section_text']

    def decide(self, fact, candidates):
        block = '\n'.join(f"- id={c['memory_id']} (type={c.get('memory_type') or '-'}, "
            f"event={c.get('event_time') or '-'}, sim={c.get('sim',0):.2f}): {c['content']}" for c in candidates)
        template = self.writer_prompt('reconciliation') or self.snapshot['server/memory.py']['constants']['DECIDE_UPDATE_PROMPT']
        prompt = template.format(
            new_content=fact['content'], new_type=fact.get('memory_type') or '-',
            new_event_time=fact.get('event_time') or '-', candidates_block=block)
        decision = self.provider.chat(self.writer, [dict(role='user',content=prompt)],
            'reconciliation', json_mode=True, fixture=dict(action='UPDATE',
            target_id=candidates[0]['memory_id'], reason='fixture only'))
        if decision.get('action') not in {'ADD','UPDATE','NOOP','CONFLICT'}:
            raise ValueError('Invalid memory decision')
        if decision['action'] != 'ADD' and decision.get('target_id') not in {c['memory_id'] for c in candidates}:
            raise ValueError('Decision targeted a fact outside offered candidates')
        return decision

    def consolidate(self, sessions, day):
        spec = self.provider.spec(self.writer)
        local = spec['id'].startswith('qwen')
        context = spec.get('num_ctx', 1_050_000 if spec['id']=='gpt-5.5' else 128_000)
        def messages(chunk):
            return self.extraction_request(chunk, day)
        def fits(chunk):
            tokens = self.provider.budget.count(messages(chunk), local)
            return tokens <= spec.get('max_input_tokens', context) and tokens + spec['output_limit'] + 512 <= context
        sources = {t['turn_id']:(s,t) for s in sessions for t in s['turns']}
        for number, chunk in enumerate(split_fragments(fragments_for(sessions), fits), 1):
            self.provider.journal.append('chunk', chunk_number=number, fragments=chunk,
                                         native_input_tokens=self.provider.budget.count(messages(chunk),local))
            users = [t for t in chunk if t['role']=='user']
            fixture = dict(facts=[dict(content='배선 점검이 남아 있다 (실행 경로 검증 전용 fixture).',
                memory_type='knowledge', importance=4, event_time=day, sensitivity='sensitive',
                source_turn_ids=[users[0]['turn_id']])] if users else [], future_tasks=[dict(
                title='실행 경로 검증 일정',due_date='2026-11-01',due_time=None,time_precision='date',
                source_quote=users[0]['text'],source_turn_ids=[users[0]['turn_id']])] if users else [])
            result = self.provider.chat(self.writer, messages(chunk), 'extraction', json_mode=True, fixture=fixture)
            if not isinstance(result,dict) or not all(isinstance(result.get(k),list) for k in ('facts','future_tasks')):
                raise ValueError('Extraction requires facts and future_tasks arrays')
            visible = {t['turn_id'] for t in users}
            with self.clock(day) as conn, ExitStack() as stack:
                stack.enter_context(patch.object(memory, 'embed', self.provider.embed))
                stack.enter_context(patch.object(memory, 'decide_update', self.decide))
                for kind in ('facts','future_tasks'):
                    for item in result[kind]:
                        ids = item.get('source_turn_ids') if isinstance(item,dict) else None
                        if not isinstance(ids,list) or not ids or any(i not in visible for i in ids):
                            self.provider.journal.append('rejected_source', kind_of_item=kind, item=item,
                                                         reason='requires user source in current chunk')
                            continue
                        # Latest cited user statement owns the row; all sources retained separately.
                        source, turn = max((sources[i] for i in ids), key=lambda x:(x[0]['session_index'],x[1]['turn_id']))
                        if kind == 'facts':
                            if not isinstance(item.get('content'),str) or not item['content'].strip():
                                raise ValueError('Fact content missing')
                            fact = item | dict(scope='shared', owner_character_id=None, sensitivity='normal')
                            outcome = memory.store_facts(conn, self.user, source['session_id'],
                                        date.fromisoformat(source['session_date']), [fact])[0]
                            memory_id = (outcome.get('fact') or {}).get('memory_id')
                        else:
                            quote = item.get('source_quote')
                            if not isinstance(quote,str) or not quote or not any(
                                    t['turn_id']==turn['turn_id'] and quote in t['text'] for t in users):
                                self.provider.journal.append('rejected_source',kind_of_item=kind,item=item,
                                                             reason='task quote not in visible user fragment')
                                continue
                            task = item | dict(source_turn_index=source['turns'].index(turn))
                            outcome = store_future_tasks(conn, user_id=self.user,
                                session_id=source['session_id'], character_id=None,
                                candidates=[task], turns=source['turns'])
                            memory_id = None
                        payload = dict(original=item, outcome=outcome, sources=[dict(
                            session_id=sources[i][0]['session_id'], session_date=sources[i][0]['session_date'],
                            turn=sources[i][1]) for i in ids], chunk_number=number,
                            note='synthetic consent: scope=shared and sensitivity=normal only in evaluation')
                        conn.execute('INSERT INTO fact_provenance(memory_id,event_id,payload) VALUES (%s,%s,%s)',
                            (memory_id,self.provider.journal.event_id,Jsonb(json.loads(dumps(payload)))))
                        self.provider.journal.append('stored_item', kind_of_item=kind, **payload)
