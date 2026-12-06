"""사용자 허용 응답으로 작은 규칙 격자를 비교한다. 별도 ML 라이브러리는 필요 없다.

학습 대상은 질문 재생 직전 상황에 대한 사용자 YES/NO다. 규칙의 YES를 정답으로
사용하지 않는다. UNKNOWN 예측은 질문하지 않는 행동으로 평가하되 NO 정답을 만들지 않는다.
"""

from collections import Counter
from dataclasses import fields, replace
from datetime import datetime
from hashlib import sha256
from itertools import product
import json
import math
from typing import Any

from .config import Settings
from .models import InterruptibilityFeatures, jsonable
from .predictor import RuleBasedPredictor, motion_band


GRID = {'fallback_silence_seconds': (5, 8, 12, 20, 30),
        'quiet_speech_ratio': (.1, .2, .3), 'quiet_loud_sound_ratio': (.1, .2, .3),
        'motion_min_threshold': (0, .02, .08), 'motion_block_threshold': (.05, .15, .3, .6, 1),
        'motion_change_threshold': (.02, .08, .2, 1)}
MIN_SAMPLES = 40
MIN_CLASS_SAMPLES = 5
MIN_DAYS = 3
TRAIN_FRACTION = .7
MIN_LOSS_IMPROVEMENT = .03
MIN_PRECISION = .8


def settings_from_dict(data: dict[str, Any]) -> Settings:
    """저장된 JSON 설정을 원래 Settings 타입으로 복원한다."""
    values = dict(data)
    for key in ('work_states', 'rest_states'):
        if key in values:
            values[key] = tuple(values[key])
    return Settings(**values)


def fingerprint(value: Any) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def environment_key(settings: dict[str, Any], profile: dict[str, Any]) -> str:
    """튜닝 대상 외 조건이 같아야 과거 특징을 재평가할 수 있다. RMS/VAD/장치도 포함한다."""
    return fingerprint({'settings': {k: v for k, v in settings.items() if k not in GRID}, 'profile': profile})


def validate_parameters(values: dict[str, Any]) -> dict[str, float]:
    """화면 수동 조정도 검증한 탐색 범위 안에서만 허용한다."""
    if (set(values) != set(GRID) or any(type(v) not in (int, float) or v not in GRID[k] for k, v in values.items())
            or values.get('motion_min_threshold', 0) >= values.get('motion_block_threshold', 0)):
        raise ValueError('여섯 항목을 선택하고 움직임 하한을 상한보다 작게 지정하세요.')
    return dict(values)


def _time(value: str) -> datetime:
    at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise ValueError('시간대 없는 기록')
    return at


def prepare_samples(records: list[dict[str, Any]], settings: dict[str, Any],
                    profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """실제 전달/사용자 레이블/재생 직전 특징/동일 장치 조건을 만족하는 질문만 남긴다."""
    key = environment_key(settings, profile)
    samples, excluded, seen = [], Counter(), set()
    feature_names = {f.name for f in fields(InterruptibilityFeatures)}
    for record in records:
        reason = None
        try:
            identity = record['probe_id']
            f = record['pre_playback_feature_vector'] if record.get('pipeline_schema_version') == '3.0' else record['feature_vector']
            if not isinstance(f, dict):
                raise ValueError('재생 직전 특징 없음')
            if record.get('output_kind') != 'PERMISSION' or record.get('decision_id') != identity or identity in seen:
                reason = '질문 아님 또는 중복'
            elif record.get('permission_label') not in ('YES', 'NO') or record.get('permission_label_source') != 'USER':
                reason = '사용자 YES/NO 없음'
            elif (record.get('feature_schema_version') not in ('2.0', '3.0', '4.0')
                  or f.get('feature_schema_version') != record.get('feature_schema_version')
                  or record.get('feature_schema_version') != ('4.0' if settings.get('pose_context_enabled') else '3.0' if settings.get('require_motion_features') else '2.0')):
                reason = '이전 특징 버전'
            elif (record.get('sensor_profile') or {}).get('profile_version') not in ('laptop-face-v2', 'laptop-body-v3', 'laptop-pose-v4'):
                reason = '실장치 프로필 아님'
            elif environment_key(record['settings'], record['sensor_profile']) != key:
                reason = '장치 또는 측정 설정 다름'
            elif record.get('delivery_status') != 'DELIVERED' or record.get('probe_executed') is not True:
                reason = '질문 전달 미확인'
            else:
                ft, start = _time(f['timestamp']), _time(record['playback_started_at'])
                delivered, response = _time(record['delivered_at']), _time(record['permission_response_at'])
                if not ft <= start <= delivered <= response or (start-ft).total_seconds() > settings['sensor_max_age_seconds']:
                    reason = '질문 직전 특징/응답 시간 불일치'
                if record.get('pipeline_schema_version') == '3.0':
                    initial = _time(record['initial_decision_at'])
                    initial_ft = _time(record['initial_feature_vector']['timestamp'])
                    rechecked = _time(record['pre_playback_at'])
                    if not initial_ft <= initial <= ft <= rechecked <= start or record.get('pre_playback_allowed') is not True:
                        reason = '최초/재생 직전 인과 순서 불일치'
                required = ('speech_ratio_60s', 'silence_duration_sec', 'camera_data_age_sec',
                            'audio_data_age_sec', 'sound_rms_now', 'sound_data_age_sec',
                            'quiet_sound_duration_sec', 'loud_sound_ratio_60s')
                if settings.get('require_motion_features'):
                    required += ('motion_now', 'motion_data_age_sec')
                    change = f.get('motion_change')
                    if type(change) not in (int, float) or not math.isfinite(change) or not -1 <= change <= 1:
                        reason = '움직임 변화 누락/오류'
                    if type(f.get('motion_now')) in (int, float) and not 0 <= f['motion_now'] <= 1:
                        reason = '움직임 범위 오류'
                    if type(f.get('motion_data_age_sec')) in (int, float) and f['motion_data_age_sec'] + (start-ft).total_seconds() > settings['sensor_max_age_seconds']:
                        reason = '오래된 움직임'
                for name in required:
                    value = f.get(name)
                    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
                        reason = '필수 특징 누락/오류'
                    elif name in ('speech_ratio_60s', 'loud_sound_ratio_60s', 'sound_rms_now') and value > 1:
                        reason = '필수 특징 범위 오류'
                if f.get('person_present') is not True or type(f.get('speech_active_now')) is not bool:
                    reason = '사용자/음성 관측 불충분'
                if not reason:
                    delay = (start-ft).total_seconds()
                    if any(f[name]+delay > settings['sensor_max_age_seconds'] for name in
                           ('camera_data_age_sec', 'audio_data_age_sec', 'sound_data_age_sec')):
                        reason = '재생 시점에 오래된 관측'
                    if f.get('analysis_window_seconds') != settings['window_seconds']:
                        reason = '분석 구간 불일치'
                    for name in ('activity_state', 'activity_transition', 'presence_transition'):
                        if f.get(name) is not None and not isinstance(f[name], str):
                            reason = '활동 특징 형식 오류'
                    for name in ('time_since_transition_sec', 'time_since_presence_transition_sec', 'pose_data_age_sec',
                                 'upper_body_motion', 'activity_duration_sec', 'time_since_posture_transition_sec'):
                        value = f.get(name)
                        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
                            reason = '활동 특징 형식 오류'
                if not reason:
                    values = {k: v for k, v in f.items() if k in feature_names}
                    values['timestamp'] = ft
                    samples.append({'id': identity, 'at': start, 'label': record['permission_label'],
                                    'features': InterruptibilityFeatures(**values),
                                    'response_method': record.get('permission_response_method') or 'UNKNOWN',
                                    'motion_band': motion_band(f.get('motion_now')),
                                    'sampling_strategy': (record.get('policy') or {}).get('collection_strategy') or 'legacy_rule',
                                    'collection': bool((record.get('policy') or {}).get('collection'))})
                    seen.add(identity)
        except (KeyError, TypeError, ValueError, OverflowError):
            reason = '기록 형식 오류'
        if reason:
            excluded[reason] += 1
    return sorted(samples, key=lambda row: (row['at'], row['id'])), dict(excluded)


def dataset_hash(samples: list[dict[str, Any]]) -> str:
    return fingerprint(jsonable(samples))


def evaluate(samples: list[dict[str, Any]], settings: Settings) -> dict[str, Any]:
    """NO 사용자에게 질문하는 오류 비용을 2배로 둔 클래스별 평균 손실을 계산한다."""
    predictor, counts = RuleBasedPredictor(settings), Counter()
    for sample in samples:
        ask = predictor.predict(sample['features']).value.value == 'YES'
        yes = sample['label'] == 'YES'
        counts['tp' if ask and yes else 'fp' if ask else 'fn' if yes else 'tn'] += 1
    tp, fp, fn, tn = (counts[k] for k in ('tp', 'fp', 'fn', 'tn'))
    positive, negative = tp + fn, fp + tn
    return {'n': len(samples), 'yes': positive, 'no': negative, 'tp': tp, 'fp': fp, 'fn': fn, 'tn': tn,
            'predicted_yes': tp + fp, 'precision': tp/(tp+fp) if tp+fp else None,
            'false_positive_rate': fp/negative if negative else None,
            'recall': tp/positive if positive else None,
            'loss': (2*fp/negative + fn/positive)/3 if negative and positive else None}


def optimize(records: list[dict[str, Any]], settings: dict[str, Any], profile: dict[str, Any],
             parameters: dict[str, Any] | None = None) -> dict[str, Any]:
    """앞 70%로 선택하고 뒤 30%로 한 번 검증한다. 두 구간 사이 분석창 길이만큼 제거한다.

parameters가 있으면 화면에서 지정한 조합만 비교한다. 검증 표본을 보고 자동으로
다음 조합을 고르지 않는다. 적용 게이트는 작은 표본의 과도한 개인화를 제한하는 하한이다.
"""
    base = settings_from_dict(settings)
    if parameters is not None:
        validate_parameters(parameters)
    samples, excluded = prepare_samples(records, settings, profile)
    report = {'report_schema_version': '1.1', 'algorithm': 'grid-search-v2', 'base_settings': settings, 'sensor_profile': profile,
              'environment_key': environment_key(settings, profile), 'dataset_hash': dataset_hash(samples),
              'sample_count': len(samples), 'yes': sum(s['label'] == 'YES' for s in samples),
              'no': sum(s['label'] == 'NO' for s in samples), 'excluded': excluded,
              'collection_samples': sum(s['collection'] for s in samples),
              'eligible': False, 'reasons': [], 'validation': None, 'parameters': None,
              'method': 'manual' if parameters is not None else 'grid_search', 'split': None}
    if len(samples) < MIN_SAMPLES:
        report['reasons'] = [f'유효 질문 {len(samples)}개: 최소 {MIN_SAMPLES}개가 필요합니다.']
        return report
    cut = int(len(samples)*TRAIN_FRACTION)
    validation = samples[cut:]
    train = [s for s in samples[:cut] if (validation[0]['at']-s['at']).total_seconds() >= base.window_seconds]
    report['split'] = {'train_count': len(train), 'validation_count': len(validation),
                       'purged_count': cut-len(train), 'gap_seconds': base.window_seconds,
                       'train_end': train[-1]['at'].isoformat() if train else None,
                       'validation_start': validation[0]['at'].isoformat(),
                       'train_ids': [s['id'] for s in train], 'validation_ids': [s['id'] for s in validation]}
    if len({s['at'].date() for s in samples}) < MIN_DAYS:
        report['reasons'].append(f'최소 {MIN_DAYS}일에 걸친 응답이 필요합니다.')
    for name, subset in (('학습', train), ('검증', validation)):
        labels = Counter(s['label'] for s in subset)
        if labels['YES'] < MIN_CLASS_SAMPLES or labels['NO'] < MIN_CLASS_SAMPLES:
            report['reasons'].append(f'{name} 구간에 YES와 NO 각각 {MIN_CLASS_SAMPLES}개 이상이 필요합니다.')
    if report['reasons']:
        return report
    baseline = {key: getattr(base, key) for key in GRID}
    choices = [parameters] if parameters is not None else []
    if parameters is None:
        for values in product(*GRID.values()):
            choice = dict(zip(GRID, values))
            if choice['motion_min_threshold'] < choice['motion_block_threshold']:
                choices.append(choice)
        choices.append(baseline)
    # 같은 점수이면 기존 설정에 가까운 조합을 택한다. 검증 결과는 여기서 사용하지 않는다.
    def score(values):
        loss = evaluate(train, replace(base, **values))['loss']
        distance = sum(abs(values[k]-baseline[k]) / max(GRID[k]) for k in GRID)
        return loss, distance
    chosen = min(choices, key=score)
    report['parameters'] = chosen
    report['searched_combinations'] = len(choices)
    report['training'] = {'baseline': evaluate(train, base), 'candidate': evaluate(train, replace(base, **chosen))}
    original, candidate = evaluate(validation, base), evaluate(validation, replace(base, **chosen))
    report['validation'] = {'baseline': original, 'candidate': candidate}
    if chosen == baseline:
        report['reasons'].append('기존 설정보다 나은 학습 조합을 찾지 못했습니다.')
    if original['loss'] - candidate['loss'] < MIN_LOSS_IMPROVEMENT:
        report['reasons'].append(f'검증 손실 개선이 {MIN_LOSS_IMPROVEMENT} 미만입니다.')
    if candidate['false_positive_rate'] > original['false_positive_rate']:
        report['reasons'].append('검증에서 사용자 NO에 질문하는 비율이 증가했습니다.')
    if candidate['predicted_yes'] < MIN_CLASS_SAMPLES or (candidate['precision'] or 0) < MIN_PRECISION:
        report['reasons'].append(f'검증의 질문 예측이 {MIN_CLASS_SAMPLES}개 이상이고 그중 사용자 YES가 {MIN_PRECISION:.0%} 이상이어야 합니다.')
    report['eligible'] = not report['reasons']
    return report
