"""JSONL 측정 집계. 사용자 정답·DAC 기록이 없으면 성공이나 지연을 추정하지 않는다."""
import argparse
from collections import Counter
from datetime import datetime
import json
import math
from pathlib import Path
import statistics


def distribution(values: list[float]) -> dict:
    values=sorted(v for v in values if isinstance(v,(int,float)) and math.isfinite(v) and v>=0)
    n=len(values)
    return dict(n=n,mean=statistics.mean(values) if n else None,p50=statistics.median(values) if n else None,
        p95=values[math.ceil(n*.95)-1] if n>=20 else None,
        p95_note=None if n>=20 else '표본 20개 미만: P95를 보고하지 않음')


def _time(row: dict,key: str = 'recorded_at') -> float:
    value=row.get(key)
    return datetime.fromisoformat(value).timestamp() if value else float('nan')


def summarize(events: list[dict],labels: list[dict] | None = None, *, output_kind: str = 'PERMISSION') -> dict:
    """분석 ID→output_id→실제 DAC 시작을 연결하고 수동 마커를 독립 정답으로 사용한다."""
    events=sorted(events,key=_time)
    analyses={r['analysis_id']:r for r in events if r['type']=='analysis_complete'}
    starts={r['analysis_id']:r for r in events if r['type']=='analysis_start'}
    label_rows=labels or []
    labels={r['analysis_id']:r for r in label_rows}
    asks=[r for r in analyses.values() if (r.get('prediction') or {}).get('decision')=='ASK_PERMISSION']
    submissions={r['output_id']:r for r in events if r['type']=='voice_submission' and r.get('output_kind')==output_kind}
    audio={r['output_id']:r for r in events if r['type']=='audio_playback_started'
           and r.get('output_kind')==output_kind and r.get('timing_source')=='portaudio_dac'}
    finishes={r['output_id']:r for r in events if r['type']=='audio_playback_finished' and r.get('drained')}
    b=[];c=[];d=[];missed=0;closed=0;voice_trials=0;voice_missed=0;trials=[]
    approvals={r['output_id']:r for r in events if r['type']=='playback_approved'
               and r.get('output_kind','PERMISSION')==output_kind}
    for row in submissions.values():
        analysis=analyses.get(row.get('analysis_id'))
        if analysis:c.append(_time(row)-_time(analysis))
    markers=[r for r in events if r['type']=='behavior_marker']
    for marker in markers:
        at=_time(marker,'occurred_at');scenario=marker.get('scenario')
        boundaries=[_time(r) for r in events if _time(r)>at and (
            r['type']=='behavior_marker' or r['type']=='scenario_start' or r['type']=='live_closed' or
            r['type']=='scenario_end' and r.get('scenario')==scenario)]
        end=min(boundaries) if boundaries else float('inf')
        matched=[]
        for aid,analysis in analyses.items():
            label=labels.get(aid);start=starts.get(aid,{})
            expected={marker.get('intent')}
            if marker.get('intent')=='TAKING_BREAK':expected.add('RESTING')
            human_evidence=(label and label.get('participant_intent') in expected) or (
                marker.get('source')=='participant_console_entry' and not label)
            if (human_evidence and not analysis.get('model_error')
                    and (analysis.get('prediction') or {}).get('intent') in expected
                    and analysis.get('scenario')==scenario and at<=start.get('captured_at',-1)<end
                    and at<=_time(analysis)<end):matched.append(analysis)
        if matched:b.append(min(_time(r) for r in matched)-at)
        sounds=[r for r in audio.values() if r.get('analysis_id') in {a['analysis_id'] for a in matched}
                and at<=_time(r,'audio_started_at')<end]
        if sounds:d.append(min(_time(r,'audio_started_at') for r in sounds)-at)
        if marker.get('intent') in ('TAKING_BREAK','RESTING') and math.isfinite(end):
            closed+=1;missed+=int(not matched)
            if any(labels.get(a['analysis_id'],{}).get('expected_decision')=='ASK' for a in matched):
                voice_trials+=1;voice_missed+=int(not sounds)
            # 질문이 없거나 모델이 계속 WAIT인 마커도 전체 분모에 포함한다.
            sound=min(sounds,key=lambda r:_time(r,'audio_started_at')) if sounds else None
            interval_analyses=[a for aid,a in analyses.items() if a.get('scenario')==scenario
                and at<=starts.get(aid,{}).get('captured_at',-1)<end and at<=_time(a)<end]
            # 실패/WAIT/UNKNOWN도 T1~T3를 남긴다. 재생된 출력이 없으면 첫 실제 분석을 기준으로 한다.
            analysis=analyses.get(sound.get('analysis_id'),{}) if sound else next(iter(interval_analyses),{})
            start=starts.get(analysis.get('analysis_id'),{})
            approval=approvals.get(sound.get('output_id'),{}) if sound else next((r for r in approvals.values()
                if at<=_time(r)<end and r.get('scenario')==scenario),{})
            trials.append(dict(marker_id=marker.get('marker_id'),scenario=scenario,
                T0=marker.get('occurred_at'),T1=datetime.fromtimestamp(start['captured_at'],datetime.fromisoformat(marker['occurred_at']).tzinfo).isoformat() if start else None,
                T2=start.get('started_at',start.get('recorded_at')),T3=analysis.get('completed_at',analysis.get('recorded_at')),
                T4=approval.get('approved_at'),T5=sound.get('audio_started_at') if sound else None,
                T6=finishes.get(sound.get('output_id'),{}).get('recorded_at') if sound else None,
                output_kind=output_kind,
                delay_s=_time(sound,'audio_started_at')-at if sound else None,
                observation_seconds=end-at,recognition_found=bool(matched),
                hold_reason=analysis.get('hold_reason'),
                analysis_trace=[dict(analysis_id=a['analysis_id'],completed_at=a.get('completed_at',a.get('recorded_at')),
                    prediction=a.get('prediction'),model_error=a.get('model_error'),hold_reason=a.get('hold_reason')) for a in interval_analyses],
                timing_uncertainty=marker.get('timing_uncertainty','manual_entry_delay')))
    reviewed_audio=[r for r in audio.values() if r.get('analysis_id') in labels]
    false=sum(labels[r['analysis_id']].get('expected_decision')=='WAIT' and
              labels[r['analysis_id']].get('participant_intent') in ('CONTINUING_ACTIVITY','RESUMING_ACTIVITY')
              for r in reviewed_audio)
    def ratio(successes,total):return dict(successes=successes,total=total,rate=successes/total if total else None)
    yes={r['probe_id'] for r in events if r['type']=='permission_response' and r.get('accepted') and r.get('label')=='YES'}
    notifications={r['output_id']:r for r in events if r['type']=='voice_submission' and r.get('output_kind')=='NOTIFICATION'}
    started={r['output_id'] for r in events if r['type']=='audio_playback_started' and r.get('timing_source')=='portaudio_dac'}
    delivered={r['output_id'] for r in events if r['type']=='delivery' and r.get('delivered')}
    successful={r.get('probe_id') for oid,r in notifications.items() if oid in started & delivered} & yes
    result=dict(A_model_s=distribution([r.get('model_latency_s') for r in analyses.values()]),
        B_behavior_to_decision_s=distribution(b),C_ask_to_submission_s=distribution(c),D_behavior_to_audio_s=distribution(d),
        analysis_start_interval_s=distribution([r.get('start_interval_s') for r in starts.values()]),
        observation_to_decision_s=distribution([r.get('observation_to_decision_s') for r in analyses.values()]),
        model_asks=len(asks),voice_requests=len(submissions),actual_question_starts=len(audio),
        blocked_asks=sum(not r.get('usable') or bool(r.get('hold_reason')) for r in asks),
        block_reasons=dict(Counter(r.get('hold_reason') or 'invalid_or_changed' for r in asks
                                   if not r.get('usable') or r.get('hold_reason'))),
        false_activity_interventions=false if reviewed_audio else None,
        missed_breaks=missed if closed else None,closed_break_trials=closed,
        missed_voice_opportunities=voice_missed if voice_trials else None,reviewed_voice_trials=voice_trials,
        participant_labels=len(labels),behavior_markers=len(markers),
        timing_trials=trials,rest_voice_trials=len(trials),rest_without_question=sum(t['T5'] is None for t in trials),
        within_5_seconds=ratio(sum(t['delay_s'] is not None and t['delay_s']<=5 for t in trials),len(trials)),
        within_10_seconds=ratio(sum(t['delay_s'] is not None and t['delay_s']<=10 for t in trials),len(trials)),
        yes_notification_success=ratio(len(successful),len(yes)),
        scene_invalidations=sum(r['type']=='scene_invalidated' for r in events),
        scene_confirmations=sum(r['type']=='scene_confirmed' for r in events),
        limitations=['B/D는 참가자 수동 전환 마커가 있는 표본만 사용함; 별도 분석 라벨이 있으면 함께 검사함',
                     '수동 입력 지연이 포함됨; DAC 시각은 PortAudio 추정이며 음향 루프백 확인 아님',
                     '미검토 음성은 오개입 여부 미검증; ASK 차단은 분석 완료 시점 기준',
                     'missed_breaks는 라벨로 확인된 휴식 인식 누락; missed_voice_opportunities는 별도의 실제 질문 누락'])
    result['measured_output_kind']=output_kind
    if output_kind=='PERMISSION':
        direct=summarize(events,label_rows,output_kind='DIRECT')
        result['direct_speech']={key:direct[key] for key in (
            'timing_trials','within_5_seconds','within_10_seconds','D_behavior_to_audio_s',
            'C_ask_to_submission_s','false_activity_interventions','measured_output_kind')}
        result['direct_speech'].update(actual_starts=direct['actual_question_starts'],
            rest_without_speech=direct['rest_without_question'])
        for name,start,end in (('decision_to_approval_s','T3','T4'),('approval_to_audio_s','T4','T5'),('audio_duration_s','T5','T6')):
            result['direct_speech'][name]=distribution([
                (datetime.fromisoformat(t[end])-datetime.fromisoformat(t[start])).total_seconds()
                for t in direct['timing_trials'] if t.get(start) and t.get(end)])
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('run_directory',type=Path)
    args=parser.parse_args()
    def read(name):
        path=args.run_directory/name
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()] if path.exists() else []
    print(json.dumps(summarize(read('events.jsonl'),read('participant_labels.jsonl')),ensure_ascii=False,indent=2))
