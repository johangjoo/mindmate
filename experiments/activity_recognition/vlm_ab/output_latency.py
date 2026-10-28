"""고정 판단 정책의 출력 계약 비교. 무정답 데이터에 정확도를 만들지 않는다."""
import json
import math
import statistics

from .root_cause import FOCUSED_POLICY,TIMELINE,_unique_pairs,parse_decision
from .schema import ACTIVITIES,DECISIONS,TRANSITIONS

CONTRACT_B='''Return ONLY compact JSON with exactly these four fields:
{"activity":"WORK|REST|UNKNOWN","transition":"WORK_TO_REST|REST_TO_WORK|STABLE|UNKNOWN","decision":"ASK_PERMISSION|WAIT","evidence":"decisive current evidence and any observed change"}.
Observe all three supplied times. Activity describes T; transition compares the earliest activity with T.
Do not output per-time descriptions or an intent hypothesis. Evidence must be at most 12 English words.'''
CONTRACT_C='''Return ONLY compact JSON with exactly these two fields:
{"decision":"ASK_PERMISSION|WAIT","evidence":"decisive current evidence and any observed change"}.
Observe all three supplied times and choose the decision for T.
Do not output per-time descriptions, activity labels or an intent hypothesis. Evidence must be at most 12 English words.'''


def prompts() -> dict[str,str]:
    return {'A':TIMELINE,'B':FOCUSED_POLICY+CONTRACT_B,'C':FOCUSED_POLICY+CONTRACT_C}


def parse_output(raw: str, format_name: str) -> tuple[dict | None,str | None]:
    if format_name=='A':return parse_decision(raw,'timeline',['T-10','T-5','T'])
    if format_name not in ('B','C'):raise ValueError('unsupported format')
    try:
        obj=json.loads(raw,object_pairs_hook=_unique_pairs)
        expected={'decision','evidence'}|({'activity','transition'} if format_name=='B' else set())
        if not isinstance(obj,dict) or set(obj)!=expected:raise ValueError('exact fields required')
        if obj['decision'] not in DECISIONS:raise ValueError('invalid decision')
        if not isinstance(obj['evidence'],str) or not obj['evidence'].strip():raise ValueError('nonempty evidence required')
        if format_name=='B' and (obj['activity'] not in ACTIVITIES or obj['transition'] not in TRANSITIONS):
            raise ValueError('invalid activity or transition')
        return obj,None
    except (ValueError,TypeError,KeyError) as error:
        return None,'invalid_output: '+str(error)


def schedule(case_ids: list[str], repeats: int = 3) -> list[dict]:
    if repeats<1 or not case_ids or len(set(case_ids))!=len(case_ids):raise ValueError('unique cases and positive repeats required')
    result=[]
    for repeat in range(repeats):
        indices=list(range(len(case_ids)))
        if repeat%2:indices.reverse()
        for i in indices:
            shift=(repeat+i)%3
            formats='ABC'[shift:]+'ABC'[:shift]
            for position,name in enumerate(formats):
                result.append(dict(case_id=case_ids[i],repeat=repeat,position=position,format=name))
    return result


def distribution(values: list[float]) -> dict:
    if not values:return dict(mean=None,median=None,p95=None,min=None,max=None)
    return dict(mean=statistics.mean(values),median=statistics.median(values),
                p95=sorted(values)[math.ceil(.95*len(values))-1],min=min(values),max=max(values))


def contract_flags(row: dict) -> list[str]:
    """JSON 형식과 별도인 길이/예산 제약. 원문과 Decision은 변경하지 않는다."""
    flags=[]
    if row.get('hit_token_limit'):flags.append('token_budget_reached')
    p=row.get('prediction')
    if p and row['format'] in ('B','C') and len(p['evidence'].split())>12:flags.append('evidence_word_limit')
    return flags


def summarize(rows: list[dict]) -> dict:
    results={}
    for name in sorted({r['format'] for r in rows}):
        group=[r for r in rows if r['format']==name]
        valid=[r for r in group if not r['error'] and r['prediction']]
        eligible=[r for r in valid if not contract_flags(r)]
        total=distribution([r['total_s'] for r in group])
        phases=sorted(set().union(*(r.get('phase_s',{}).keys() for r in group)))
        result=dict(n=len(group),valid=len(valid),invalid=len(group)-len(valid),schema_rate=len(valid)/len(group),
            ask=sum(r['prediction']['decision']=='ASK_PERMISSION' for r in valid),
            wait=sum(r['prediction']['decision']=='WAIT' for r in valid),
            mean_s=total['mean'],median_s=total['median'],p95_s=total['p95'],min_s=total['min'],max_s=total['max'],
            successful_total_s=distribution([r['total_s'] for r in valid]),
            eligible_count=len(eligible),complete_contract_rate=len(eligible)/len(group),
            eligible_total_s=distribution([r['total_s'] for r in eligible]),
            output_tokens_mean=statistics.mean(r['output_tokens'] for r in group),
            output_tokens=distribution([r['output_tokens'] for r in group]),
            input_tokens=distribution([r['input_tokens'] for r in group]),
            phase_s={k:distribution([r['phase_s'][k] for r in group if r['phase_s'].get(k) is not None]) for k in phases},
            peak_allocated_mib=max((r.get('peak_allocated_mib',0) for r in group),default=0),
            peak_reserved_mib=max((r.get('peak_reserved_mib',0) for r in group),default=0),
            token_limit_hits=sum(r.get('hit_token_limit',False) for r in group),
            oom_count=sum('OutOfMemory' in (r['error'] or '') for r in group),
            decision_accuracy=None,ask_precision=None,ask_recall=None)
        for field in ('prompt_text_tokens','system_tokens','policy_tokens','contract_tokens'):
            values=[r[field] for r in group if field in r]
            result[field]=distribution(values)
        results[name]=result
    return results
