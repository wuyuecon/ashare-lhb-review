import copy
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import market_data as m
from sample_data import fixture


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.cal=json.loads((m.ROOT/'workspace/data/exchange_holidays.json').read_text('utf-8'))

    def test_daily_weekend_and_holiday(self):
        for current, expected in [('2026-11-20','2026-11-19'),('2026-11-21','2026-11-20'),('2026-11-23','2026-11-20'),('2026-10-08','2026-09-30'),('2026-02-24','2026-02-13')]:
            self.assertEqual(m.previous_trade_day(date.fromisoformat(current),self.cal),expected)

    def test_unknown_year_never_guessed(self):
        with self.assertRaises(ValueError):
            m.previous_trade_day(date(2027,1,5),self.cal)

    def test_bad_future_paths_rejected(self):
        for value in ['../../a','2026-2-03','2026-02-30',m.now().date().isoformat(),'2099-01-01']:
            with self.assertRaises(ValueError):
                m.checked_date(value)

    def test_calendar_parser_requires_full_year(self):
        html='2027年休市安排 元旦 春节 清明 劳动 端午 中秋 国庆 '+ ' '.join(f'{i}月1日（星期一）至{i}月3日' for i in range(1,8))+' 相关公告'
        self.assertEqual(len(m.parse_holiday_page(html,2027)['closed_ranges']),7)
        with self.assertRaises(ValueError):
            m.parse_holiday_page(html,2028)
        with self.assertRaises(ValueError):
            m.parse_holiday_page(html.replace('7月1日（星期一）至7月3日',''),2027)


class DataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw=fixture()
        cls.data=m.normalize(cls.raw,'2026-11-19')

    def test_counts_and_scope(self):
        self.assertEqual(self.data['source_raw_count'],6)
        self.assertEqual(self.data['excluded'],2)
        self.assertEqual(self.data['stock_count'],2)
        self.assertEqual(self.data['collapsed'],1)
        self.assertTrue(all(e['code'] not in ('123255','200488') for e in self.data['events']))

    def test_seat_amount_and_null(self):
        e=next(e for e in self.data['events'] if e['code']=='600101' and e['period']=='daily')
        self.assertEqual(len(e['reasons']),2)
        self.assertEqual(e['net'],600)
        self.assertEqual(e['buy'][0]['buy'],600)
        self.assertIsNone(e['buy'][0]['sell'])
        self.assertIsNone(e['buy'][0]['net'])

    def test_aggregate_is_not_buy_five_sum(self):
        e=next(e for e in self.data['events'] if e['code']=='002101' and e['period']=='daily')
        self.assertAlmostEqual(e['buy_total'],10000)
        self.assertNotAlmostEqual(e['buy_total'],sum(s['buy'] for s in e['buy']))
        institutions=[s for s in e['buy'] if s['name']=='机构专用']
        self.assertEqual(len(institutions),2)

    def test_cumulative_kept_apart(self):
        groups={}
        for e in self.data['events']:
            groups.setdefault(e['code'],set()).add(e['period'])
        self.assertTrue(any(len(p)==2 for p in groups.values()))
        self.assertEqual(m.period('连续三个交易日累计偏离值达20%'),'multi')
        self.assertEqual(m.period('日换手率达到20%'),'daily')

    def test_conflicting_disclosures_not_summed(self):
        raw=copy.deepcopy(self.raw)
        row=next(r for r in raw['daily'] if r['SECURITY_CODE']=='600101')
        row['BILLBOARD_BUY_AMT']+=100
        result=m.normalize(raw,'2026-11-19')
        group=[e for e in result['events'] if e['code']=='600101' and e['period']=='daily']
        self.assertEqual(len(group),2)
        self.assertTrue(all(any('不与其相加' in w for w in e['warnings']) for e in group))

    def test_missing_type_is_error(self):
        with self.assertRaises(ValueError):
            m.normalize({'daily':[{'SECURITY_CODE':'600103'}],'buy':[],'sell':[]},'2026-11-19')

    def test_refresh_failure_preserves_cache_date(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'2026-11-19.json'
            p.write_text(json.dumps(self.data),'utf-8')
            store=m.Store(d)
            with patch.object(m,'collect',side_effect=ValueError('offline')):
                store.refresh('2026-11-19')
            result=store.get('2026-11-19')
            self.assertEqual(result['data']['date'],'2026-11-19')
            self.assertIsNotNone(result['error'])
            self.assertIsNone(store.get('2026-11-18')['data'])

    def test_pages_and_dates_validated(self):
        row={'TRADE_DATE':'2026-11-19 00:00:00'}
        response=MagicMock()
        response.json.return_value={'success':True,'result':{'pages':1,'count':2,'data':[row]}}
        with patch.object(m.requests,'Session') as session, patch.object(m.time,'sleep'):
            session.return_value.__enter__.return_value.get.return_value=response
            with self.assertRaisesRegex(ValueError,'分页不完整'):
                m.request_report('test','2026-11-19')
            response.json.return_value={'success':True,'result':{'pages':1,'count':1,'data':[row]}}
            with self.assertRaisesRegex(ValueError,'日期'):
                m.request_report('test','2026-11-18')

    def test_two_pages_fetched_once_each(self):
        rows=[{'TRADE_DATE':'2026-11-19 00:00:00','id':i} for i in range(2)]
        responses=[]
        for row in rows:
            r=MagicMock(); r.json.return_value={'success':True,'result':{'pages':2,'count':2,'data':[row]}}
            responses.append(r)
        with patch.object(m.requests,'Session') as session:
            get=session.return_value.__enter__.return_value.get
            get.side_effect=responses
            self.assertEqual(m.request_report('test','2026-11-19'),rows)
            self.assertEqual([c.kwargs['params']['pageNumber'] for c in get.call_args_list],[1,2])


if __name__=='__main__':
    unittest.main()
