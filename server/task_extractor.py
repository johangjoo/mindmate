"""Task-only inference at session end. No writes, embeddings or memory-pack work."""
from __future__ import annotations

from datetime import date, datetime, time, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from server.future_tasks import ExtractedTask, normalize_task, _DATE_CLUE, _WEEK, _SPECIFIC_DAY, _SPECIFIC_TIME
from server.memory_lifecycle import SERVER_TIMEZONE
from server.task_language import check_date, foreign_clocks


PROMPT_VERSION = 'task-changes-v1-20261207-multilingual'
PROMPT_PATH = Path(__file__).parent / 'prompts/task_changes_v1.txt'
MAX_OPERATIONS = 50
MAX_EXISTING_TASKS = 500
MAX_INPUT_BYTES = 240_000
MAX_OUTPUT_TOKENS = 8192
MAX_SUPPORTING_EVIDENCE = 4
logger = logging.getLogger(__name__)

_SCHEDULE = {'title', 'due_date', 'due_time', 'time_precision'}
_SOURCE = {'action', 'source_turn_index', 'source_quote'}
_TARGET = {'target_task_id', 'expected_revision'}
_REFERENCE = re.compile(r'그\s*(?:예약|일정|약속|건|거)|아까\s*(?:말한|얘기한|예약|일정|약속)|'
                        r'その(?:予約|予定|約束|件)|(?:那|这|這)(?:个|個|次)?(?:预约|預約|安排|约会|約會)|'
                        r'\bthat (?:appointment|booking|reservation|meeting)\b', re.I)
_GENERIC_TITLE_WORDS = {'예약', '일정', '약속', '방문', '준비', '변경', '하기', '할일', '알림', '회의', '미팅'}
_TITLE_ALIASES = {
    '병원': ('病院', '医院', '醫院', 'hospital'),
    '치과': ('歯医者', '歯科', '牙医', '牙醫', '牙科', 'dentist'),
    '영화': ('映画', '电影', '電影', 'movie'),
}
_TIME_MENTION = re.compile(_SPECIFIC_TIME.pattern + r'|오전|오후|새벽|저녁', re.I)
_CLEAR_TIME = re.compile(r'시간.{0,12}(?:미정|모르|몰라|안\s*정|정하지|없애|지워|빼)|'
                         r'(?:시각|시간)\s*없이|날짜만|time\s+(?:unknown|unspecified|not\s+set)|'
                         r'時間(?:は|が)?未定|日付だけ|时间未定|只保留日期|date only', re.I)
_NEGATED_CREATE = re.compile(r'취소\s*(?:됐|되었|했)|없던\s*일|안\s*(?:갈|가기로|가겠|가려고|할|하기로|하겠)|'
                             r'(?:가지|하지|먹지|받지)\s*않|\bcancel(?:led|ed)?\b|\bwon.t\b|'
                             r'行かない|行きません|しません|しない|(?:キャンセル|中止)(?:した|になった|しました)|'
                             r'不去|不参加|不參加|不用提醒|不要提醒|已取消|取消了|\b(?:will not|not going to)\b', re.I)
_DENIED_CANCEL = re.compile(r'취소(?:하지|시키지|해주지)\s*마|취소\s*안|취소(?:되지|하지)\s*않|'
                            r'취소.{0,10}(?:아니|말고)|취소할까|(?:don.t|do not|did not|didn.t)\s+cancel|'
                            r'(?:キャンセル|取り消し|中止)(?:は)?(?:しない|しません|しなかった)|取り消さない|'
                            r'(?:不|没|沒|别|別|不要)(?:要|有|再)?取消', re.I)
_DENIED_COMPLETE = re.compile(r'(?:끝나|끝내|완료하)지\s*않|(?:안|못)\s*(?:끝|완료)|'
                              r'완료하지\s*마|완료.{0,8}아니|(?:아직|안)\s*했|not\s+(?:done|completed|finished)|'
                              r'まだ.{0,12}(?:ない|ません)|未完了|終わって(?:い)?ない|完了して(?:い)?ない|'
                              r'(?:未|没|沒|尚未)(?:有)?(?:完成|结束|結束|做完)', re.I)
_DENIED_UPDATE = re.compile(r'(?:바꾸|변경하|미루|연기하)지\s*마|(?:변경|연기)\s*안|'
                            r'(?:바꾸|변경하|미루|연기하)지\s*않|(?:don.t|do not)\s+(?:change|reschedule|move)|'
                            r'(?:変更|延期)しない|変えない|(?:不|不要|别|別)(?:改|更改|延期|推迟|推遲)', re.I)
_HOUR_WORDS = {'한':1,'두':2,'세':3,'네':4,'다섯':5,'여섯':6,'일곱':7,'여덟':8,
               '아홉':9,'열':10,'열한':11,'열두':12}
_CLOCK = re.compile(r'(오전|오후|아침|저녁|새벽|낮|밤)\s*'
                    r'(\d{1,2}|열두|열한|다섯|여섯|일곱|여덟|아홉|한|두|세|네|열)\s*시'
                    r'(?:\s*(?:(\d{1,2})\s*분|(반)))?')
_COLON_CLOCK = re.compile(r'(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)')
_PERIOD_COLON = re.compile(r'(오전|오후|아침|저녁|새벽|낮|밤)\s*(\d{1,2}):([0-5]\d)(?!\d)')
_24_CLOCK = re.compile(r'(?<!\d)(0|1[3-9]|2[0-3])\s*시(?:\s*(\d{1,2})\s*분)?')


def _parse_date(value):
    if type(value) is date:
        return value
    if isinstance(value, str):
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    raise ValueError('Task date must be YYYY-MM-DD')


def _parse_time(value):
    if value is None:
        return None
    if type(value) is time:
        if value.tzinfo is None and value.second == value.microsecond == 0:
            return value
    elif isinstance(value, str) and re.fullmatch(r'\d{2}:\d{2}', value):
        return time.fromisoformat(value)
    raise ValueError('Task time must be local HH:MM or null')


def _clocks(quote):
    values, quote = foreign_clocks(quote)
    if '정오' in quote:
        values.add(time(12))
    if '자정' in quote:
        values.add(time(0))
    for period, hour, minute, half in _CLOCK.findall(quote):
        hour = int(hour) if hour.isdigit() else _HOUR_WORDS[hour]
        if not 1 <= hour <= 12:
            raise ValueError('Invalid 12-hour clock evidence')
        # 밤12~5시 has a day-boundary ambiguity. Require 새벽/자정 instead.
        if period == '밤' and (hour == 12 or hour <= 5):
            continue
        hour = hour % 12 + (12 if period in {'오후', '저녁', '낮', '밤'} else 0)
        values.add(time(hour, 30 if half else int(minute or 0)))
    plain_colon = quote
    for match in _PERIOD_COLON.finditer(quote):
        period, hour_text, minute = match.groups()
        hour = int(hour_text)
        if not 1 <= hour <= 12:
            raise ValueError('Invalid 12-hour clock evidence')
        if not (period == '밤' and (hour == 12 or hour <= 5)):
            hour = hour % 12 + (12 if period in {'오후', '저녁', '낮', '밤'} else 0)
            values.add(time(hour, int(minute)))
        plain_colon = plain_colon.replace(match.group(0), ' ' * len(match.group(0)))
    for hour, minute in _COLON_CLOCK.findall(plain_colon):
        values.add(time(int(hour), int(minute)))
    for hour, minute in _24_CLOCK.findall(quote):
        values.add(time(int(hour), int(minute or 0)))
    return values


def _input(session, existing_tasks):
    if not isinstance(session, dict) or not isinstance(session.get('transcript'), list):
        raise ValueError('Task extraction requires a recorded transcript')
    if not isinstance(session.get('session_id'), str) or not session['session_id']:
        raise ValueError('Task extraction requires a session ID')
    day = _parse_date(session.get('session_date'))
    turns = session['transcript']
    for turn in turns:
        if (not isinstance(turn, dict) or turn.get('role') not in {'user', 'assistant'}
                or not isinstance(turn.get('text'), str)):
            raise ValueError('Invalid task source transcript')
    if not isinstance(existing_tasks, list) or len(existing_tasks) > MAX_EXISTING_TASKS:
        raise ValueError('Task context exceeds the complete-context limit')
    known = {}
    for task in existing_tasks:
        if (not isinstance(task, dict) or type(task.get('task_id')) is not int or task['task_id'] <= 0
                or type(task.get('revision')) is not int or task['revision'] < 0
                or task.get('status') not in {'pending', 'cancelled', 'completed'}
                or task['task_id'] in known):
            raise ValueError('Invalid or duplicate task context')
        if task.get('user_id') is not None and task['user_id'] != session.get('user_id'):
            raise ValueError('Task context belongs to another user')
        known[task['task_id']] = task
    return day, turns, known


def _evidence(item, turns):
    """Verify real provenance before combining evidence for one new occurrence."""
    index, quote = item['source_turn_index'], item['source_quote']
    if (type(index) is not int or not 0 <= index < len(turns) or turns[index]['role'] != 'user'
            or not isinstance(quote, str) or not quote.strip() or len(quote) > 4000
            or quote not in turns[index]['text']):
        raise ValueError('Task change must cite an original user utterance')
    supporting = item.get('supporting_evidence', [])
    if not isinstance(supporting, list) or len(supporting) > MAX_SUPPORTING_EVIDENCE:
        raise ValueError('Invalid supporting evidence count')
    result, seen = [], set()
    for source in supporting:
        if not isinstance(source, dict) or set(source) != {'source_turn_index', 'source_quote'}:
            raise ValueError('Invalid supporting evidence fields')
        earlier, text = source['source_turn_index'], source['source_quote']
        if (type(earlier) is not int or not 0 <= earlier < index or earlier in seen
                or turns[earlier]['role'] != 'user' or not isinstance(text, str)
                or not text.strip() or len(text) > 4000 or text not in turns[earlier]['text']):
            raise ValueError('Supporting evidence must cite a distinct earlier user utterance')
        seen.add(earlier)
        result.append(dict(source_turn_index=earlier, source_quote=text))
    result.sort(key=lambda source: source['source_turn_index'])
    result.append(dict(source_turn_index=index, source_quote=quote))
    if sum(len(source['source_quote']) for source in result) > 4000:
        raise ValueError('Combined task evidence exceeds the source limit')
    if supporting:
        title = item.get('title')
        if not isinstance(title, str):
            raise ValueError('Supporting evidence requires a task title')
        anchors = [word for word in re.findall(r'[가-힣A-Za-z0-9]{2,}|[一-鿿ぁ-んァ-ヶー]{2,}', title)
                   if word not in _GENERIC_TITLE_WORDS]
        anchors += [alias for word in anchors for alias in _TITLE_ALIASES.get(word, ())]
        def anchored(text):
            return any(word.casefold() in text.casefold() for word in anchors)
        if not anchors or not anchored(result[0]['source_quote']):
            raise ValueError('Supporting evidence must identify the same task')
        previous_index = result[0]['source_turn_index']
        for position, source in enumerate(result):
            text = source['source_quote']
            if not anchored(text) and not _REFERENCE.search(text):
                raise ValueError('Unrelated supporting task evidence')
            if position and not anchored(text):
                # A bare "that appointment" cannot safely jump over another
                # separately dated appointment. The model must cite a unique
                # event name instead of resolving an ambiguous reference.
                for turn in turns[previous_index + 1:source['source_turn_index']]:
                    other = turn['text']
                    if turn['role'] == 'user' and _DATE_CLUE.search(other) and not anchored(other):
                        raise ValueError('Ambiguous intervening task before a reference')
            if _NEGATED_CREATE.search(text) or '?' in text or '？' in text:
                raise ValueError('Denied or questioned supporting evidence')
            previous_index = source['source_turn_index']
    return result


def _latest_date(evidence):
    return next((s['source_quote'] for s in reversed(evidence)
                 if _DATE_CLUE.search(s['source_quote'])), '')


def _latest_clock(evidence):
    return next((s['source_quote'] for s in reversed(evidence)
                 if _TIME_MENTION.search(s['source_quote']) or _CLEAR_TIME.search(s['source_quote'])), '')


def normalize_task_change(operation, session, now=None):
    """Normalize create metadata; retain only real final-turn provenance in storage.

    The temporary normalization input is assembled exclusively after validating
    original user quotes. It is never stored or presented as an original quote.
    """
    day, turns, _ = _input(session, [])
    evidence = _evidence(operation, turns)
    if not operation.get('supporting_evidence'):
        return normalize_task(operation, turns, now=now, session_date=day)
    calendar_quote = _latest_date(evidence)
    if not calendar_quote:
        raise ValueError('Task requires calendar evidence')
    due_date, due_time = _parse_date(operation['due_date']), _parse_time(operation['due_time'])
    clock_quote = _latest_clock(evidence)
    if clock_quote:
        if due_time is not None and due_time not in _clocks(clock_quote):
            raise ValueError('Latest clock evidence does not match the final task')
        if due_time is None and _clocks(clock_quote) and not _CLEAR_TIME.search(clock_quote):
            raise ValueError('Do not drop the latest explicit clock')
    elif due_time is not None and not (_WEEK.search(calendar_quote) and due_time == time(23, 59)):
        raise ValueError('An exact alarm requires explicit matching clock evidence')
    check_date(calendar_quote, due_date, day)
    # Normalize calendar/past/DST metadata with the last calendar statement.
    # An already-proven later clock must prevent a weekly23:59 default from
    # replacing it. The added clock is internal normalized data, never evidence.
    normalized_text = calendar_quote
    if due_time is not None and clock_quote and due_time in _clocks(clock_quote):
        normalized_text += '\n' + due_time.isoformat(timespec='minutes')
    candidate = {key:operation[key] for key in _SCHEDULE}
    candidate.update(source_turn_index=0, source_quote=normalized_text)
    result = normalize_task(candidate, [dict(role='user', text=normalized_text)], now=now, session_date=day)
    result.update(source_turn_index=operation['source_turn_index'], source_quote=operation['source_quote'])
    key_data = dict(evidence=evidence, due_date=result['due_date'].isoformat(),
                    due_time=result['due_time'].isoformat() if result['due_time'] else None)
    result['source_key'] = hashlib.sha256(json.dumps(key_data, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
    return result


def _schedule(item, *, quote, index, turns, day, target, now, session, evidence):
    title = item['title']
    if not isinstance(title, str) or not title.strip() or len(title) > 500:
        raise ValueError('Invalid task title')
    # The model wire format is intentionally narrower than the storage model.
    if not isinstance(item['due_date'], str):
        raise ValueError('Task date must be a JSON string')
    due_date = _parse_date(item['due_date'])
    if item['due_time'] is not None and not isinstance(item['due_time'], str):
        raise ValueError('Task time must be a JSON string or null')
    due_time = _parse_time(item['due_time'])
    candidate = dict(title=title.strip(), due_date=due_date, due_time=due_time,
                     time_precision=item['time_precision'], source_turn_index=index, source_quote=quote)
    # Precision, minute boundaries and field sizes are checked in both paths.
    parsed = ExtractedTask.model_validate(candidate)
    if target is None:
        if _NEGATED_CREATE.search(quote) or '?' in quote or '？' in quote:
            raise ValueError('A denied or questioned plan cannot create an alarm')
        parsed_data = normalize_task_change(item, session, now=now)
        due_date, due_time = parsed_data['due_date'], parsed_data['due_time']
        precision = parsed_data['time_precision']
    else:
        old_date = _parse_date(target['due_date'])
        old_time = _parse_time(target.get('due_time'))
        calendar_quote = _latest_date(evidence)
        clock_quote = _latest_clock(evidence)
        if due_date != old_date and not calendar_quote:
            raise ValueError('A changed date requires calendar evidence')
        if due_time != old_time:
            if due_time is None:
                if not _CLEAR_TIME.search(clock_quote):
                    raise ValueError('Do not erase an inherited clock without user evidence')
            elif due_time not in _clocks(clock_quote):
                raise ValueError('A changed clock requires explicit matching evidence')
        zone = ZoneInfo(target.get('timezone') or SERVER_TIMEZONE)
        current = (now or datetime.now(timezone.utc)).astimezone(zone)
        if due_date < current.date():
            raise ValueError('Past pending task')
        if due_time is not None:
            local = datetime.combine(due_date, due_time)
            first, second = local.replace(tzinfo=zone, fold=0), local.replace(tzinfo=zone, fold=1)
            if first.utcoffset() != second.utcoffset() or first <= current:
                raise ValueError('Past or ambiguous pending task clock')
        precision = parsed.time_precision
    calendar_quote, clock_quote = _latest_date(evidence), _latest_clock(evidence)
    if calendar_quote:
        check_date(calendar_quote, due_date, day)
    week_default = bool(_WEEK.search(calendar_quote) and not _SPECIFIC_DAY.search(calendar_quote)
                        and due_time == time(23, 59))
    if target is None and due_time is not None and not week_default and due_time not in _clocks(clock_quote):
        raise ValueError('An exact alarm requires explicit matching clock evidence')
    return dict(title=title.strip(), due_date=due_date.isoformat(),
                due_time=due_time.isoformat(timespec='minutes') if due_time is not None else None,
                time_precision=precision)


def validate_task_changes(data, session, existing_tasks, *, now=None):
    """Validate the whole response before callers mutate tasks or receipts."""
    day, turns, known = _input(session, existing_tasks)
    if not isinstance(data, dict) or set(data) != {'operations'}:
        raise ValueError('Task response must contain only operations')
    operations = data['operations']
    if not isinstance(operations, list) or len(operations) > MAX_OPERATIONS:
        raise ValueError('Invalid task operation count')
    result, targets, created = [], set(), set()
    for item in operations:
        if not isinstance(item, dict) or item.get('action') not in {'create', 'update', 'cancel', 'complete'}:
            raise ValueError('Invalid task action')
        action = item['action']
        required = _SOURCE | (_SCHEDULE if action in {'create', 'update'} else set())
        if action != 'create':
            required |= _TARGET
        optional = {'supporting_evidence'} if action in {'create', 'update'} else set()
        if set(item) - optional != required:
            raise ValueError('Unexpected or missing task operation fields')
        index, quote = item['source_turn_index'], item['source_quote']
        evidence = _evidence(item, turns)
        operation = dict(action=action, source_turn_index=index, source_quote=quote)
        if item.get('supporting_evidence'):
            operation['supporting_evidence'] = evidence[:-1]
        denied = {'cancel':_DENIED_CANCEL, 'complete':_DENIED_COMPLETE, 'update':_DENIED_UPDATE}.get(action)
        if denied is not None and (denied.search(quote) or '?' in quote or '？' in quote):
            raise ValueError('A denied or questioned change cannot mutate a task')
        target = None
        if action != 'create':
            target_id, revision = item['target_task_id'], item['expected_revision']
            if (type(target_id) is not int or target_id not in known or target_id in targets
                    or type(revision) is not int or revision != known[target_id]['revision']):
                raise ValueError('Task target or revision is outside the supplied context')
            target = known[target_id]
            if target['status'] != 'pending' or target.get('deleted') is True:
                raise ValueError('Do not reopen or rewrite a finished task automatically')
            targets.add(target_id)
            operation.update(target_task_id=target_id, expected_revision=revision)
        if action in {'create', 'update'}:
            schedule = _schedule(item, quote=quote, index=index, turns=turns, day=day, target=target, now=now,
                                 session=session, evidence=evidence)
            operation.update(schedule)
            if action == 'create':
                fingerprint = (re.sub(r'\s+', '', schedule['title']).casefold(), schedule['due_date'], schedule['due_time'])
                if fingerprint in created:
                    raise ValueError('Duplicate task creation in one response')
                created.add(fingerprint)
                # Exact known occurrences are allowed through as validated
                # observations. The processor records them as duplicate/no-op,
                # including cancelled/deleted occurrences, without recreating.
        result.append(operation)
    return result


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key in task response')
        result[key] = value
    return result


def _nonfinite(value):
    raise ValueError('Non-finite JSON value in task response')


def extract_task_changes(session, existing_tasks):
    """One bounded task pass; a failed/partial answer is never an empty success."""
    day, turns, known = _input(session, existing_tasks)
    if not any(t['role'] == 'user' and t['text'].strip() for t in turns):
        return []
    current = datetime.now(timezone.utc)
    context = []
    for task in known.values():
        item = {key: task.get(key) for key in (
            'task_id', 'revision', 'title', 'due_date', 'due_time', 'time_precision', 'timezone',
            'status', 'deleted')}
        item['source_session_date'] = task.get('source_session_date') or task.get('origin_session_date')
        item['last_source_session_date'] = task.get('last_source_session_date') or task.get('_event_date')
        context.append(item)
    payload = json.dumps(dict(session_id=session['session_id'], session_date=day,
        processing_time=current.astimezone(ZoneInfo(SERVER_TIMEZONE)).isoformat(),
        timezone=SERVER_TIMEZONE, existing_tasks=context,
        dialogue=[dict(index=i, role=t['role'], text=t['text']) for i, t in enumerate(turns)]),
        ensure_ascii=False, default=lambda v:v.isoformat() if isinstance(v, (date, datetime, time)) else str(v))
    prompt = PROMPT_PATH.read_text(encoding='utf-8')
    if len((prompt + payload).encode('utf-8')) > MAX_INPUT_BYTES:
        raise ValueError('Task context too large; no dialogue or tasks were silently omitted')
    from server.memory import get_client, MODEL_EXTRACTION
    response = get_client().with_options(timeout=180.0, max_retries=0).chat.completions.create(
        model=MODEL_EXTRACTION, messages=[dict(role='system', content=prompt), dict(role='user', content=payload)],
        response_format={'type':'json_object'}, reasoning_effort='low', max_completion_tokens=MAX_OUTPUT_TOKENS)
    usage = response.usage
    logger.info('task_extractor model=%s prompt=%s input=%s output=%s', response.model, PROMPT_VERSION,
        getattr(usage, 'prompt_tokens', None), getattr(usage, 'completion_tokens', None))
    if not response.choices or response.choices[0].finish_reason != 'stop':
        raise ValueError('Task extractor did not finish successfully')
    message = response.choices[0].message
    if getattr(message, 'refusal', None):
        raise ValueError('Task extractor refused the request')
    try:
        data = json.loads(message.content or '', object_pairs_hook=_unique_object, parse_constant=_nonfinite)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError('Task extractor returned invalid JSON') from exc
    return validate_task_changes(data, session, existing_tasks, now=current)
