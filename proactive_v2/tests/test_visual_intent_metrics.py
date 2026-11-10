from datetime import timedelta
from proactive_v2.tests.test_visual_intent_bridge import NOW


def test_metrics_never_count_submission_or_preparation_as_actual_audio():
    from proactive_v2.visual_intent_metrics import summarize
    def row(kind,seconds,**kwargs):return dict(type=kind,recorded_at=(NOW+timedelta(seconds=seconds)).isoformat(),scenario='phone',**kwargs)
    events=[row('behavior_marker',0,intent='TAKING_BREAK',occurred_at=NOW.isoformat(),marker_id='m'),
        row('analysis_start',1,analysis_id='a',captured_at=(NOW+timedelta(seconds=1)).timestamp()),
        row('analysis_complete',4,analysis_id='a',model_latency_s=3,usable=True,
            prediction=dict(intent='TAKING_BREAK',decision='ASK_PERMISSION'),hold_reason=None),
        row('voice_submission',5,analysis_id='a',output_id='o',output_kind='PERMISSION',delivery_status='ACCEPTED'),
        row('speaking',6,analysis_id='a',output_id='o')]
    missing=summarize(events)
    assert missing['actual_question_starts']==0 and missing['D_behavior_to_audio_s']['n']==0
    events.append(row('audio_playback_started',7,analysis_id='a',output_id='o',output_kind='PERMISSION',
        audio_started_at=(NOW+timedelta(seconds=7)).isoformat(),timing_source='portaudio_dac'))
    measured=summarize(events,labels=[dict(analysis_id='a',expected_decision='ASK',participant_intent='TAKING_BREAK')])
    assert measured['A_model_s']['mean']==3
    assert measured['B_behavior_to_decision_s']['mean']==4
    assert measured['C_ask_to_submission_s']['mean']==1
    assert measured['D_behavior_to_audio_s']['mean']==7
    assert measured['D_behavior_to_audio_s']['p95'] is None
    assert measured['missed_breaks'] is None  # 시나리오가 아직 끝나지 않았다.


def test_activity_false_intervention_and_closed_miss_require_participant_evidence():
    from proactive_v2.visual_intent_metrics import summarize
    at=NOW.isoformat()
    rows=[dict(type='behavior_marker',recorded_at=at,occurred_at=at,intent='TAKING_BREAK',marker_id='m',scenario='rest'),
          dict(type='scenario_end',recorded_at=(NOW+timedelta(seconds=15)).isoformat(),scenario='rest')]
    result=summarize(rows)
    assert result['missed_breaks']==1 and result['false_activity_interventions'] is None


def test_recognized_break_without_audio_is_still_a_missed_voice_opportunity():
    from proactive_v2.visual_intent_metrics import summarize
    def row(kind,second,**extra):return dict(type=kind,recorded_at=(NOW+timedelta(seconds=second)).isoformat(),scenario='rest',**extra)
    rows=[row('behavior_marker',0,occurred_at=NOW.isoformat(),intent='TAKING_BREAK',marker_id='m'),
        row('analysis_start',1,analysis_id='a',captured_at=(NOW+timedelta(seconds=1)).timestamp()),
        row('analysis_complete',4,analysis_id='a',usable=True,prediction=dict(intent='TAKING_BREAK',decision='WAIT')),
        row('scenario_end',15)]
    report=summarize(rows,[dict(analysis_id='a',expected_decision='ASK',participant_intent='TAKING_BREAK')])
    assert report['missed_breaks']==0
    assert report['missed_voice_opportunities']==1


def test_participant_transition_marker_can_time_rest_confirmation_without_model_truth():
    from proactive_v2.visual_intent_metrics import summarize
    def row(kind,second,**extra):return dict(type=kind,recorded_at=(NOW+timedelta(seconds=second)).isoformat(),scenario='phone',**extra)
    rows=[row('behavior_marker',0,occurred_at=NOW.isoformat(),intent='TAKING_BREAK',marker_id='m',source='participant_console_entry'),
        row('analysis_start',1,analysis_id='a',captured_at=(NOW+timedelta(seconds=1)).timestamp()),
        row('analysis_complete',4,analysis_id='a',usable=True,prediction=dict(intent='RESTING',decision='ASK_PERMISSION'))]
    assert summarize(rows)['B_behavior_to_decision_s']['mean']==4


def test_model_recognition_latency_is_separate_from_voice_freshness_gate():
    from proactive_v2.visual_intent_metrics import summarize
    def row(kind,second,**extra):return dict(type=kind,recorded_at=(NOW+timedelta(seconds=second)).isoformat(),scenario='phone',**extra)
    rows=[row('behavior_marker',0,occurred_at=NOW.isoformat(),intent='TAKING_BREAK',marker_id='m',source='participant_console_entry'),
        row('analysis_start',1,analysis_id='a',captured_at=(NOW+timedelta(seconds=1)).timestamp()),
        row('analysis_complete',4,analysis_id='a',usable=False,hold_reason='scene_changed_since_analysis',
            prediction=dict(intent='TAKING_BREAK',decision='ASK_PERMISSION'))]
    result=summarize(rows)
    assert result['B_behavior_to_decision_s']['mean']==4
    assert result['D_behavior_to_audio_s']['n']==0 and result['blocked_asks']==1


def test_all_closed_rest_markers_count_in_latency_success_denominator():
    from proactive_v2.visual_intent_metrics import summarize
    def row(kind,second,**extra):return dict(type=kind,recorded_at=(NOW+timedelta(seconds=second)).isoformat(),scenario='rest',**extra)
    rows=[row('behavior_marker',0,occurred_at=NOW.isoformat(),intent='TAKING_BREAK',marker_id='m1',source='participant_console_entry'),
          row('analysis_start',1,analysis_id='a',captured_at=(NOW+timedelta(seconds=1)).timestamp()),
          row('analysis_complete',3,analysis_id='a',prediction=dict(intent='TAKING_BREAK',decision='ASK_PERMISSION')),
          row('playback_approved',3.5,analysis_id='a',output_id='o',approved_at=(NOW+timedelta(seconds=3.5)).isoformat()),
          row('audio_playback_started',4,analysis_id='a',output_id='o',output_kind='PERMISSION',timing_source='portaudio_dac',audio_started_at=(NOW+timedelta(seconds=4)).isoformat()),
          row('behavior_marker',20,occurred_at=(NOW+timedelta(seconds=20)).isoformat(),intent='TAKING_BREAK',marker_id='m2',source='participant_console_entry'),
          row('live_closed',40)]
    report=summarize(rows)
    assert report['rest_voice_trials']==2
    assert report['within_5_seconds']==dict(successes=1,total=2,rate=.5)
    assert report['within_10_seconds']==dict(successes=1,total=2,rate=.5)
    assert report['rest_without_question']==1
    trial=report['timing_trials'][0]
    assert trial['T4']==(NOW+timedelta(seconds=3.5)).isoformat()
    assert trial['delay_s']==4


def test_yes_notification_success_requires_actual_start_and_delivery_ack():
    from proactive_v2.visual_intent_metrics import summarize
    def row(kind,second,**extra):return dict(type=kind,recorded_at=(NOW+timedelta(seconds=second)).isoformat(),**extra)
    events=[row('permission_response',0,probe_id='p1',accepted=True,label='YES'),
            row('permission_response',1,probe_id='p2',accepted=True,label='YES'),
            row('voice_submission',2,probe_id='p1',output_id='n1',output_kind='NOTIFICATION'),
            row('audio_playback_started',3,output_id='n1',output_kind='NOTIFICATION',timing_source='portaudio_dac',audio_started_at=(NOW+timedelta(seconds=3)).isoformat()),
            row('delivery',5,output_id='n1',delivered=True)]
    assert summarize(events)['yes_notification_success']==dict(successes=1,total=2,rate=.5)


def test_resting_marker_and_blocked_ask_keep_failed_timing_evidence():
    from proactive_v2.visual_intent_metrics import summarize
    def row(kind,second,**extra):return dict(type=kind,recorded_at=(NOW+timedelta(seconds=second)).isoformat(),scenario='rest',**extra)
    rows=[row('behavior_marker',0,occurred_at=NOW.isoformat(),intent='RESTING',marker_id='m',source='participant_console_entry'),
          row('analysis_start',1,analysis_id='a',captured_at=(NOW+timedelta(seconds=1)).timestamp()),
          row('analysis_complete',4,analysis_id='a',prediction=dict(intent='RESTING',decision='ASK_PERMISSION'),hold_reason='scene_changed_since_analysis'),
          row('live_closed',20)]
    result=summarize(rows)
    assert result['rest_voice_trials']==1 and result['within_5_seconds']['rate']==0
    trial=result['timing_trials'][0]
    assert trial['T1']==(NOW+timedelta(seconds=1)).isoformat()
    assert trial['T3']==(NOW+timedelta(seconds=4)).isoformat()
    assert trial['T5'] is None and trial['hold_reason']=='scene_changed_since_analysis'


def test_direct_timing_separates_question_and_keeps_completion_and_misses():
    from proactive_v2.visual_intent_metrics import summarize
    def row(kind,second,**extra):return dict(type=kind,recorded_at=(NOW+timedelta(seconds=second)).isoformat(),scenario='rest',**extra)
    rows=[row('behavior_marker',0,occurred_at=NOW.isoformat(),intent='RESTING',marker_id='m',source='participant_console_entry'),
          row('playback_approved',2,output_id='p',output_kind='PERMISSION',approved_at=(NOW+timedelta(seconds=2)).isoformat()),
          row('scenario_end',20)]
    assert summarize(rows)['direct_speech']['timing_trials'][0]['T4'] is None
    rows[2:2]=[
        row('analysis_start',1,analysis_id='a',captured_at=(NOW+timedelta(seconds=1)).timestamp()),
        row('analysis_complete',2,analysis_id='a',prediction=dict(intent='RESTING',decision='ASK_PERMISSION')),
        row('playback_approved',3,output_id='d',output_kind='DIRECT',approved_at=(NOW+timedelta(seconds=3)).isoformat()),
        row('audio_playback_started',4,output_id='d',analysis_id='a',output_kind='DIRECT',timing_source='portaudio_dac',audio_started_at=(NOW+timedelta(seconds=4)).isoformat()),
        row('audio_playback_finished',6,output_id='d',output_kind='DIRECT',drained=True)]
    report=summarize(rows)
    assert report['actual_question_starts']==0
    direct=report['direct_speech']
    assert direct['actual_starts']==1
    assert direct['within_5_seconds']==dict(successes=1,total=1,rate=1)
    assert direct['timing_trials'][0]['T6']==(NOW+timedelta(seconds=6)).isoformat()
    assert direct['decision_to_approval_s']['mean']==1
    assert direct['approval_to_audio_s']['mean']==1
    assert direct['audio_duration_s']['mean']==2
