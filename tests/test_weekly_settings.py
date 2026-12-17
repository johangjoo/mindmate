from datetime import datetime
import unittest
from pydantic import ValidationError
from server.proactive_api import Settings
from proactive.policy import allowed


def week():
    return [dict(day=d, enabled=False, hours=[]) for d in range(7)]


def value(schedule):
    return Settings(enabled=True, timezone='Asia/Seoul', weekly_schedule=schedule,
                    pause_until=None, settings_version=0)


class WeeklySettingsTests(unittest.TestCase):
    def test_off_day_keeps_hours_but_never_allows_notification(self):
        schedule=week();schedule[1]['hours']=[9,10,23]
        s=value(schedule)
        self.assertEqual(s.windows,[])
        self.assertEqual(s.weekly_schedule[1].hours,[9,10,23])
        self.assertFalse(allowed(s.model_dump(),datetime.fromisoformat('2026-11-16T09:00:00+09:00')))

    def test_full_day_and_end_boundary(self):
        schedule=week();schedule[1].update(enabled=True,hours=list(range(24)))
        s=value(schedule).model_dump()
        self.assertEqual(s['windows'],[dict(day=1,start='00:00',end='24:00')])
        for clock in ('00:00:00','23:59:59'):
            self.assertTrue(allowed(s,datetime.fromisoformat('2026-11-16T'+clock+'+09:00')))
        self.assertFalse(allowed(s,datetime.fromisoformat('2026-11-17T00:00:00+09:00')))

    def test_weekday_order_and_interval_merging(self):
        schedule=week();schedule[0].update(enabled=True,hours=[23,0,10,9])
        s=value(list(reversed(schedule))).model_dump()
        self.assertEqual(s['windows'],[dict(day=0,start='00:00',end='01:00'),dict(day=0,start='09:00',end='11:00'),dict(day=0,start='23:00',end='24:00')])
        self.assertTrue(allowed(s,datetime.fromisoformat('2026-11-22T23:30:00+09:00')))
        self.assertFalse(allowed(s,datetime.fromisoformat('2026-11-23T00:00:00+09:00')))

    def test_all_alternating_hour_slots_and_server_derived_windows(self):
        schedule=[dict(day=d,enabled=True,hours=list(range(0,24,2))) for d in range(7)]
        s=value(schedule)
        self.assertEqual(len(s.windows),84)
        payload=s.model_dump();payload['windows']=[dict(day=0,start='00:00',end='24:00')]
        self.assertEqual(len(Settings(**payload).windows),84)

    def test_invalid_hours_duplicates_days_and_24_start_rejected(self):
        for hours in ([24],[-1],[1,1],[True],[1.5]):
            schedule=week();schedule[1]['hours']=hours
            with self.assertRaises(ValidationError):value(schedule)
        schedule=week();schedule[-1]['day']=0
        with self.assertRaises(ValidationError):value(schedule)
        with self.assertRaises(ValidationError):Settings(enabled=True,timezone='Asia/Seoul',settings_version=0,windows=[dict(day=1,start='24:00',end='01:00')])

    def test_legacy_overnight_and_pause_unchanged(self):
        s=Settings(enabled=True,timezone='Asia/Seoul',settings_version=0,windows=[dict(day=1,start='23:00',end='02:00')]).model_dump()
        self.assertTrue(allowed(s,datetime.fromisoformat('2026-11-17T01:30:00+09:00')))
        s['pause_until']='2026-11-17T02:00:00+09:00'
        self.assertFalse(allowed(s,datetime.fromisoformat('2026-11-17T01:30:00+09:00')))


if __name__=='__main__':unittest.main()
