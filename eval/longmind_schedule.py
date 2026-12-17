"""Deterministic evaluator schedule; never inject this plan or gold into memory."""
from __future__ import annotations


def build_schedule(sessions: list[dict], questions: list[dict], period: int) -> dict:
    if period not in (1, 3, 5):
        raise ValueError('Expected P1, P3, or P5')
    events, pairs, processed = [], [], 0
    indices = [s['session_index'] for s in sessions]
    if indices != list(range(1, len(sessions)+1)):
        raise ValueError('Sessions must be contiguous and chronological')
    byid = {q['question_id']: q for q in questions}
    def evaluate(q, phase, n, processed_at, suffix=''):
        if q['after_session'] != n:
            raise ValueError('Question belongs to a different session')
        ident = f'P{period}:S{n:02d}:{phase}:{q["question_id"]}{suffix}'
        events.append(dict(event_id=ident, action='evaluate', question_id=q['question_id'],
                           phase=phase, after_session=n, processed_through=processed_at,
                           visible_through=n, after_turn_id=q.get('after_turn_id'),
                           writeback=False, tools_enabled=False))
        return ident
    def store(n, phase):
        nonlocal processed
        if processed == n:
            raise ValueError('No pending raw to consolidate')
        events.append(dict(event_id=f'P{period}:S{n:02d}:{phase}', action='consolidate',
                           phase=phase, after_session=n, sessions=list(range(processed+1,n+1))))
        processed=n
    checkpoint_ids = {}
    for s in sessions:
        n=s['session_index']
        mid=sorted((q for q in questions if q['phase']=='in_session' and q['after_session']==n),
                   key=lambda q:q['after_turn_id'])
        for q in mid:evaluate(q,'in_session',n,processed)
        checkpoint=[q for q in questions if q['phase']=='checkpoint' and q['after_session']==n]
        before={}
        if n % period == 0:
            before={q['question_id']:evaluate(q,'pre_consolidation',n,processed) for q in checkpoint}
            store(n,'scheduled_save')
        for q in checkpoint:
            after=evaluate(q,'checkpoint',n,processed)
            checkpoint_ids[q['question_id']]=after
            if q['question_id'] in before:
                pairs.append(dict(question_id=q['question_id'],after_session=n,
                                  before=before[q['question_id']],after=after,kind='scheduled'))
    final=len(sessions)
    pending=processed<final
    if pending:store(final,'final_save')
    for q in (q for q in questions if q['phase']=='final_flush'):
        source=q['paired_question_id']
        original=byid[source]
        if (q['question'],q['expected_answer']) != (original['question'],original['expected_answer']):
            raise ValueError('Final pair must have identical question and gold')
        if pending:
            after=evaluate(q,'final_flush',final,processed)
            pairs.append(dict(question_id=source,after_session=final,
                              before=checkpoint_ids[source],after=after,kind='final'))
        else:
            events.append(dict(event_id=f'P{period}:final_alias:{q["question_id"]}',action='reuse_answer',
                               phase='final_flush',question_id=q['question_id'],
                               source_event_id=checkpoint_ids[source],reason='unchanged final state'))
    return dict(policy=f'P{period}',period_sessions=period,events=events,pairs=pairs,
                evaluation_calls=sum(e['action']=='evaluate' for e in events),
                consolidation_runs=sum(e['action']=='consolidate' for e in events),
                final_result_count=sum(q['phase']=='final_flush' for q in questions),
                no_evaluation_writeback=True)
