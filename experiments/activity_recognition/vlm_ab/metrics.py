"""명시적 분모, 실패 포함 정확도, paired 사례. 없는 정답의 정확도는 null."""
from statistics import mean,median

from .schema import ACTIVITIES,DECISIONS,TRANSITIONS


def ratio(numerator: int, denominator: int) -> float | None:
    return numerator/denominator if denominator else None


def distribution(values: list[float]) -> dict:
    values=sorted(values)
    if not values:
        return dict(n=0,mean_s=None,median_s=None,p95_s=None)
    position=(len(values)-1)*.95
    low=int(position)
    high=min(low+1,len(values)-1)
    return dict(n=len(values),mean_s=mean(values),median_s=median(values),
                p95_s=values[low]+(values[high]-values[low])*(position-low))


def classification(rows: list[dict], field: str, classes: tuple) -> dict:
    selected=[r for r in rows if r.get('truth',{}).get(field) in classes]
    matrix={actual:{pred:0 for pred in (*classes,'INVALID')} for actual in classes}
    for row in selected:
        actual=row['truth'][field]
        pred=(row.get('prediction') or {}).get(field,'INVALID')
        matrix[actual][pred if pred in classes else 'INVALID']+=1
    f1={}
    for label in classes:
        tp=matrix[label][label]
        fp=sum(matrix[other][label] for other in classes if other!=label)
        fn=sum(n for pred,n in matrix[label].items() if pred!=label)
        f1[label]=ratio(2*tp,2*tp+fp+fn)
    # 고정 클래스 macro 평균: 정답/예측이 모두 없는 클래스는 0, 정의 가능한 클래스 평균도 별도 공개.
    defined=[v for v in f1.values() if v is not None]
    return dict(n=len(selected),missing_truth=len(rows)-len(selected),
        accuracy=ratio(sum(matrix[c][c] for c in classes),len(selected)),
        macro_f1=mean(v if v is not None else 0 for v in f1.values()) if selected else None,
        macro_f1_defined=mean(defined) if defined else None,per_class_f1=f1,confusion=matrix,
        support={c:sum(matrix[c].values()) for c in classes})


def summarize(rows: list[dict]) -> dict:
    result={}
    for variant in sorted({r['variant'] for r in rows}):
        selected=[r for r in rows if r['variant']==variant]
        decision=classification(selected,'decision',DECISIONS)
        matrix=decision['confusion']
        tp=matrix['ASK_PERMISSION']['ASK_PERMISSION']
        fp=matrix['WAIT']['ASK_PERMISSION']
        ask_truth=sum(matrix['ASK_PERMISSION'].values())
        wait_truth=sum(matrix['WAIT'].values())
        uncertain=[r for r in selected if r.get('truth',{}).get('decision_uncertain') is True]
        asks=sum((r.get('prediction') or {}).get('decision')=='ASK_PERMISSION' for r in selected)
        review=[r['human_review'] for r in selected if r.get('human_review',{}).get('reviewer')]
        intent=[r for r in selected if r.get('truth',{}).get('intent')]
        unscored=[r for r in intent if r.get('prediction') is not None and
                  (not r.get('human_review',{}).get('reviewer') or r['human_review'].get('intent_correct') not in (0,1))]
        intent_correct=sum(r.get('prediction') is not None and bool(r.get('human_review',{}).get('reviewer')) and
                           r.get('human_review',{}).get('intent_correct')==1 for r in intent)
        quality={field:dict(n=sum(x.get(field) in (0,1,2) for x in review),
                    mean=mean([x[field] for x in review if x.get(field) in (0,1,2)])
                         if any(x.get(field) in (0,1,2) for x in review) else None)
                 for field in ('visual_grounding','temporal_link','intent_caution','alternative_quality')}
        result[variant]=dict(n=len(selected),invalid_outputs=sum(r.get('prediction') is None for r in selected),
            activity=classification(selected,'activity_state',ACTIVITIES),
            transition=classification(selected,'activity_transition',TRANSITIONS),decision=decision,
            ask_precision=ratio(tp,tp+fp),ask_recall=ratio(tp,ask_truth),
            inappropriate_ask_rate=ratio(fp,tp+fp),false_ask_among_wait_truth=ratio(fp,wait_truth),
            inappropriate_ask_over_labeled=ratio(fp,decision['n']),ask_output_count=asks,
            uncertain_truth_n=len(uncertain),
            uncertain_truth_wait_rate=ratio(sum((r.get('prediction') or {}).get('decision')=='WAIT' for r in uncertain),len(uncertain)),
            intent=dict(n=len(intent),unscored=len(unscored),invalid=sum(r.get('prediction') is None for r in intent),
                        accuracy=ratio(intent_correct,len(intent)) if not unscored else None),
            evidence_quality=quality,latency=distribution([r['latency_s'] for r in selected]),
            system_latency=distribution([r['latency_s']+r.get('history_generation_s',0) for r in selected]),
            input_tokens_mean=mean(r['input_tokens'] for r in selected),
            output_tokens_mean=mean(r['output_tokens'] for r in selected),
            peak_allocated_mb=max(r['peak_allocated_mb'] for r in selected),
            peak_reserved_mb=max(r['peak_reserved_mb'] for r in selected),
            history_generation_total_s=sum(r.get('history_generation_s',0) for r in selected),
            history_generation_input_tokens=sum(r.get('history_input_tokens',0) for r in selected),
            history_generation_output_tokens=sum(r.get('history_output_tokens',0) for r in selected))
    groups={}
    for row in rows:
        groups.setdefault(row['case_id'],{})[row['variant']]=row
    pairs=[g for g in groups.values() if 'A' in g and 'B' in g]
    paired={}
    for name,field,classes in [('activity','activity_state',ACTIVITIES),('decision','decision',DECISIONS),('transition','activity_transition',TRANSITIONS)]:
        counts=dict(both_correct=0,a_only_correct=0,b_only_correct=0,both_wrong=0)
        eligible=[]
        for pair in pairs:
            actual=pair['A'].get('truth',{}).get(field)
            if actual not in classes or pair['B'].get('truth',{}).get(field)!=actual:
                continue
            eligible.append(pair)
            a=(pair['A'].get('prediction') or {}).get(field)==actual
            b=(pair['B'].get('prediction') or {}).get(field)==actual
            key='both_correct' if a and b else 'a_only_correct' if a else 'b_only_correct' if b else 'both_wrong'
            counts[key]+=1
        paired[name]=dict(n=len(eligible),**counts,
            accuracy_delta_b_minus_a=ratio(counts['b_only_correct']-counts['a_only_correct'],len(eligible)))
    paired['input_token_delta_mean']=mean(p['B']['input_tokens']-p['A']['input_tokens'] for p in pairs) if pairs else None
    paired['latency_delta_mean_s']=mean(p['B']['latency_s']-p['A']['latency_s'] for p in pairs) if pairs else None
    result['paired']=paired
    return result
