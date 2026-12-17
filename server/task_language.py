"""Read-only evidence checks for common Japanese, Chinese and English utterances.

Only a temporary comparison string is normalized. Never translate or replace the
stored quotation. A bare 1–12 hour is not sufficient to schedule an alarm.
"""
from datetime import time, timedelta
import re
import unicodedata

_NUM = r'(?:\d{1,2}|[零〇一二两兩三四五六七八九十]{1,3})'
_PERIOD = r'(?:午前|午後|朝|夕方|上午|下午|早上|晚上|凌晨)'
_ASIAN_CLOCK = re.compile(
    rf'(?<![\d十])(?P<period>{_PERIOD})?\s*(?P<hour>{_NUM})\s*[時时点點](?!間|长|長)'
    rf'(?:\s*(?:(?P<minute>{_NUM})\s*分|(?P<half>半)))?'
)
_ASIAN_COLON = re.compile(rf'({_PERIOD})\s*(\d{{1,2}}):(\d{{2}})(?!\d)')
_EN_CLOCK = re.compile(r'(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?(?![a-z])', re.I)
_DIGITS = {digit: i for i, digit in enumerate('零一二三四五六七八九')}
_DIGITS.update({'〇': 0, '两': 2, '兩': 2})


def _number(text):
    if text.isdecimal():
        return int(text)
    tens, sep, units = text.partition('十')
    if sep:
        if len(tens) > 1 or len(units) > 1 or '十' in units:
            raise ValueError('Invalid clock numeral')
        return _DIGITS.get(tens, 1) * 10 + _DIGITS.get(units, 0)
    if len(text) == 2 and text[0] in '零〇':
        return _DIGITS[text[1]]
    if len(text) != 1:
        raise ValueError('Ambiguous clock numeral')
    return _DIGITS[text]


def _period_hour(hour, period):
    if not 0 <= hour <= 12:
        raise ValueError('Invalid period-qualified hour')
    if period in {'早上','朝','夕方','晚上'} and hour in {0, 12}:
        return None
    return hour % 12 + (12 if period in {'午後','下午','夕方','晚上'} else 0)


def foreign_clocks(text):
    """Return proven clocks and mask AM/PM forms before generic HH:MM parsing."""
    text = unicodedata.normalize('NFKC', text)
    values = set()
    if re.search(r'正午|中午(?!\s*[\d一二三四五六七八九十])|\bnoon\b', text, re.I):
        values.add(time(12))
    if re.search(r'午夜|\bmidnight\b', text, re.I):
        values.add(time(0))
    for period, hour, minute, half in _ASIAN_CLOCK.findall(text):
        hour = _number(hour)
        if period:
            hour = _period_hour(hour, period)
        elif 1 <= hour <= 12:
            continue
        if hour is not None:
            values.add(time(hour, 30 if half else _number(minute or '0')))
    for period, hour, minute in _ASIAN_COLON.findall(text):
        hour = _period_hour(int(hour), period)
        if hour is not None:
            values.add(time(hour, int(minute)))
    for hour, minute, suffix in _EN_CLOCK.findall(text):
        if not 1 <= int(hour) <= 12:
            raise ValueError('Invalid AM/PM evidence')
        values.add(time(int(hour) % 12 + (12 if suffix.lower() == 'p' else 0), int(minute or 0)))
    return values, _EN_CLOCK.sub(' ', _ASIAN_COLON.sub(' ', text))


_RELATIVE = {
    0: ('오늘','今日','きょう','今天','today'),
    1: ('내일','明日','あした','明天','tomorrow'),
    2: ('모레','明後日','あさって','后天','後天','day after tomorrow'),
    3: ('글피','大后天','大後天'),
}
_DAY_OFFSETS = {word: offset for offset, words in _RELATIVE.items() for word in words}
_RELATIVE_DAYS = re.compile('|'.join(sorted(_DAY_OFFSETS, key=len, reverse=True)))
_MONTH_DAY = re.compile(r'(?:(\d{4})年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*[日号號]')
_MONTHS = ('january','february','march','april','may','june',
           'july','august','september','october','november','december')
_MONTH_NAME = '(?:' + '|'.join(_MONTHS) + ')'
EN_DATE = rf'\b(?:{_MONTH_NAME}\s+\d{{1,2}}(?:st|nd|rd|th)?|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH_NAME})\b'
_EN_DATE = re.compile(EN_DATE + r'(?:,?\s+\d{4}\b)?', re.I)
_WEEKDAY = re.compile(
    r'([月火水木金土日])曜(?:日)?|(?:星期|礼拜|禮拜|周|週)([一二三四五六日天])|'
    r'\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b', re.I)
_EN_DAYS = ('monday','tuesday','wednesday','thursday','friday','saturday','sunday')


def check_date(quote, due_date, session_day):
    text = ' '.join(unicodedata.normalize('NFKC', quote).lower().split())
    clues = {_DAY_OFFSETS[word] for word in _RELATIVE_DAYS.findall(text)}
    if len(clues) == 1 and due_date != session_day + timedelta(days=clues.pop()):
        raise ValueError('Relative task date does not match the source session')
    dates = set(_MONTH_DAY.findall(text))
    for match in _EN_DATE.finditer(text):
        words = re.findall(_MONTH_NAME + r'|\d+', match.group())
        if words[0].isdecimal():
            words[0], words[1] = words[1], words[0]
        dates.add((words[2] if len(words) == 3 else '', str(_MONTHS.index(words[0])+1), words[1]))
    if len(dates) == 1:
        year, month, day = dates.pop()
        if (year and int(year) != due_date.year) or (int(month), int(day)) != (due_date.month, due_date.day):
            raise ValueError('Calendar task date does not match the source')
    weekdays = set()
    for ja, zh, en in _WEEKDAY.findall(text):
        if ja:
            weekdays.add('月火水木金土日'.index(ja))
        elif zh:
            weekdays.add('一二三四五六日'.index(zh.replace('天', '日')))
        else:
            weekdays.add(_EN_DAYS.index(en))
    if len(weekdays) == 1:
        if due_date.weekday() not in weekdays:
            raise ValueError('Weekday does not match the source')
        weeks = re.findall(r'今週|(?<!再)来週|(?<!下)(?:本|这|這|下)(?:周|週|星期)|\b(?:this|next) week\b', text)
        if len(weeks) == 1:
            offset = 7 if weeks[0].startswith(('来', '下', 'next')) else 0
            if due_date != session_day + timedelta(days=offset + due_date.weekday() - session_day.weekday()):
                raise ValueError('Week does not match the source')
