"""재현 정보·원본 출력·사례별 paired 비교를 로컬 파일로 보존한다."""
import csv
import copy
from datetime import datetime,timezone
import json
from pathlib import Path

from .metrics import summarize


def attach_truth(rows: list[dict], doc: dict) -> list[dict]:
    from .data import validate_truth
    cases={c['case_id']:c for c in doc['cases']}
    if any(not c.get('reviewed') for c in cases.values()):
        raise ValueError('finish participant review before evaluation')
    result=[]
    variants={}
    for source in rows:
        if source['case_id'] not in cases:
            raise ValueError('prediction case missing from reviewed dataset')
        case=cases[source['case_id']]
        if source['image_sha256']!=case['frame']['sha256'] or source['timestamp']!=case['frame']['timestamp']:
            raise ValueError('prediction endpoint does not match reviewed image')
        if case.get('excluded'):
            continue
        validate_truth(case['truth'])
        row=copy.deepcopy(source); row['truth']=copy.deepcopy(case['truth'])
        row.pop('human_review',None)
        result.append(row)
        if row['variant'] in variants.setdefault(row['case_id'],set()):
            raise ValueError('duplicate prediction variant')
        variants[row['case_id']].add(row['variant'])
    included={c['case_id'] for c in cases.values() if not c.get('excluded')}
    if set(variants)!=included or any(v!={'A','B'} for v in variants.values()):
        raise ValueError('complete paired predictions required for every included case')
    return result


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def write_results(output: Path, rows: list[dict], calls: list[dict], metadata: dict) -> None:
    output.mkdir(parents=True,exist_ok=True)
    write_json(output/'metadata.json',dict(metadata,finished_at=datetime.now(timezone.utc).isoformat()))
    write_json(output/'metrics.json',summarize(rows))
    for name,values in [('predictions',rows),('calls',calls)]:
        with (output/(name+'.jsonl')).open('w',encoding='utf-8') as stream:
            for row in values:
                stream.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n')
    flat=[]
    pairs={}
    for row in rows:
        pred=row.get('prediction') or {}
        flat.append(dict(case_id=row['case_id'],variant=row['variant'],trial=row['trial'],timestamp=row['timestamp'],
            activity_truth=row['truth'].get('activity_state'),activity=pred.get('activity_state'),
            transition_truth=row['truth'].get('activity_transition'),transition=pred.get('activity_transition'),
            decision_truth=row['truth'].get('decision'),decision=pred.get('decision'),
            latency_s=row['latency_s'],history_generation_s=row['history_generation_s'],
            input_tokens=row['input_tokens'],output_tokens=row['output_tokens'],error=row['error'],
            intent=pred.get('intent_hypothesis'),evidence=json.dumps(pred.get('visual_evidence'),ensure_ascii=False)))
        pairs.setdefault(row['case_id'],{})[row['variant']]=row
    if flat:
        with (output/'predictions.csv').open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(flat[0]))
            writer.writeheader(); writer.writerows(flat)
    comparisons=[]
    for case_id,pair in pairs.items():
        if not all(v in pair for v in 'AB'):
            continue
        categories={}
        for field in ('activity_state','activity_transition','decision'):
            truth=pair['A']['truth'].get(field)
            a=(pair['A'].get('prediction') or {}).get(field)
            b=(pair['B'].get('prediction') or {}).get(field)
            categories[field]=dict(same=a==b and a is not None,truth_available=truth is not None,
                a_correct=a==truth if truth is not None else None,b_correct=b==truth if truth is not None else None)
        comparisons.append(dict(case_id=case_id,comparisons=categories,A=pair['A'],B=pair['B']))
    write_json(output/'case_comparisons.json',comparisons)
