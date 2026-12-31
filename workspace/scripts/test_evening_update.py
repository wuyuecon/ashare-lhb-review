from datetime import date, datetime
import json
import unittest
import tempfile
from unittest.mock import patch
import market_data as m
import research_data as r

class EveningDateTests(unittest.TestCase):
    def setUp(self):
        self.calendar = json.loads((m.ROOT/'workspace/data/exchange_holidays.json').read_text('utf-8'))

    def test_switch_weekends_holidays_and_midnight(self):
        cases = {
            '2026-11-25T19:59:59+08:00':'2026-11-24',
            '2026-11-25T20:00:00+08:00':'2026-11-25',
            '2026-11-26T00:00:00+08:00':'2026-11-25',
            '2026-11-28T10:00:00+08:00':'2026-11-27',
            '2026-11-28T20:00:00+08:00':'2026-11-27',
            '2026-11-30T19:59:59+08:00':'2026-11-27',
            '2026-11-30T20:00:00+08:00':'2026-11-30',
            '2026-10-01T20:00:00+08:00':'2026-09-30',
        }
        for at, expected in cases.items():
            with self.subTest(at=at):
                self.assertEqual(m.latest_review_day(datetime.fromisoformat(at), self.calendar), expected)

    def test_same_day_validation_at_boundary(self):
        with patch.object(m,'now',return_value=datetime.fromisoformat('2026-11-25T19:59:59+08:00')):
            with self.assertRaises(ValueError): m.checked_date('2026-11-25')
        with patch.object(m,'now',return_value=datetime.fromisoformat('2026-11-25T20:00:00+08:00')):
            self.assertEqual(m.checked_date('2026-11-25'),'2026-11-25')
            with self.assertRaises(ValueError): m.checked_date('2026-11-26')

    def test_historical_window_stays_strictly_increasing(self):
        days=r.trade_days('2026-11-25')
        self.assertEqual(len(days),30)
        self.assertEqual(days[-1],'2026-11-25')
        self.assertEqual(len(set(days)),30)
        self.assertEqual(days,sorted(days))
        self.assertEqual(m.previous_trade_day(date(2026,11,25),self.calendar),'2026-11-24')

    def test_new_day_bypasses_same_day_refresh_cooldown(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=r.ResearchStore(tmp)
            store.last_end='2026-11-24'
            store.last_started=r.time.monotonic()
            with patch.object(r.threading,'Thread') as thread:
                store.ensure('2026-11-24')
                thread.assert_not_called()
                store.ensure('2026-11-25')
                thread.assert_called_once()
                self.assertEqual(store.last_end,'2026-11-25')

if __name__ == '__main__': unittest.main()
