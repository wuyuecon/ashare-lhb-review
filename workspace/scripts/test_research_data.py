import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import research_data as r


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.days=r.trade_days('2026-11-19',43)
        self.window=self.days[-30:]

    def test_atomic_save_retries_temporary_file_lock(self):
        replace=Path.replace
        attempts=[]
        def transient(source,target):
            attempts.append(target)
            if len(attempts)==1:raise PermissionError('temporarily locked')
            return replace(source,target)
        with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'replace',transient),patch.object(r.time,'sleep'):
            path=Path(tmp)/'sync.json'
            path.write_text('{"running":false}','utf-8')
            r.save(path,dict(running=True))
            self.assertEqual(r.read(path),dict(running=True))
            self.assertEqual(len(attempts),2)

    def test_thirty_actual_sessions(self):
        self.assertEqual(r.WINDOW,30)
        self.assertEqual(r.trade_days('2026-11-19'),self.window)
        self.assertEqual(len(self.window),30)
        self.assertEqual(self.window[0],'2026-10-09')
        self.assertNotIn('2026-11-14',self.window)
        self.assertEqual(r.trade_days('2026-10-09',3),['2026-09-30','2026-10-08','2026-10-09'])

    def test_prune_only_generated_day_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ['2026-10-08.json','2026-10-08.raw.json','2026-10-22.json','2026-11-19.json','notes.json','2026-10-08.note.json']:
                (root/name).write_text('{}')
            (root/'research').mkdir()
            (root/'research/2026-10-08.json').write_text('{}')
            removed=r.prune_records(root,set(self.window))
            self.assertEqual(set(removed),{'2026-10-08.json','2026-10-08.raw.json'})
            self.assertTrue((root/'2026-10-22.json').exists())
            self.assertTrue((root/'notes.json').exists())
            self.assertTrue((root/'2026-10-08.note.json').exists())
            self.assertTrue((root/'research/2026-10-08.json').exists())

    def test_prior_returns_exclude_today(self):
        bars={d:dict(close=100+i,volume=100) for i,d in enumerate(self.days)}
        q=r.quote_for('600001',self.days[-1],self.days,{'600001':bars})
        self.assertAlmostEqual(q['prior5'],(141/136-1)*100)
        self.assertAlmostEqual(q['prior10'],(141/131-1)*100)
        bars[self.days[-1]]['close']=1000
        self.assertEqual(q['prior5'],r.quote_for('600001',self.days[-1],self.days,{'600001':bars})['prior5'])
        self.assertIsNone(r.quote_for('000000',self.days[-1],self.days,{})['change'])

    def test_retention_needs_raw_and_normalized_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=self.window[0]
            r.save(Path(tmp)/(d+'.json'),dict(date=d,events=[]))
            self.assertFalse(r.complete_record(tmp,d))
            r.save(Path(tmp)/(d+'.raw.json'),dict(daily=[],buy=[],sell=[]))
            self.assertTrue(r.complete_record(tmp,d))

    def test_candle_ohlc_reaches_daily_context_without_substitution(self):
        day=self.days[-1]
        bar=dict(open=10.2,high=12.8,low=9.4,close=11.6,volume=100)
        prices={'600001':{day:bar,self.days[-2]:dict(open=10,high=11,low=9,close=10,volume=50)}}
        ctx=r.stock_context('600001','样本',day,self.days,{},prices)
        self.assertEqual({k:ctx[k] for k in ('open','high','low','close')},
                         {k:bar[k] for k in ('open','high','low','close')})
        self.assertAlmostEqual(ctx['change'],16)
        missing=r.stock_context('600001','样本',self.days[-3],self.days,{},prices)
        self.assertTrue(all(missing[k] is None for k in ('open','high','low','close')))

    def test_candle_history_matches_cached_ohlc(self):
        bars=[dict(date=d,open=10+i/10,high=11+i/10,low=9+i/10,
                   close=10.5+i/10,volume=100) for i,d in enumerate(self.days)]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            r.save(root/'research/prices/600001.json',dict(bars=bars))
            trajectory=r.build_trajectory('600001','2026-11-19','2026-11-19',cache=root)
        expected={b['date']:b for b in bars}
        self.assertEqual(len(trajectory['entries']),30)
        for entry in trajectory['entries']:
            for key in ('open','high','low','close'):
                self.assertEqual(entry['context'][key],expected[entry['date']][key])

    def test_study_thirty_days_matches_review_and_excludes_future(self):
        days=r.trade_days('2026-11-19',30)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for day in days:
                r.save(root/f'{day}.json',dict(date=day,events=[]))
            study=r.build_trajectory('600001',days[-1],days[-1],cache=root)
            self.assertEqual(study['dates'],days)
            self.assertEqual(study['complete_days'],30)
            self.assertTrue(all(e['record_available'] and not e['events'] for e in study['entries']))
            self.assertEqual(r.load_inputs(days[-1],root)[0],days[-30:])
            history=r.build_trajectory('600001',days[-2],days[-1],cache=root)
            self.assertEqual(history['dates'],days[:-1])

    def test_sync_retains_thirty_days_and_preserves_old_cache_on_failure(self):
        days=r.trade_days('2026-11-19',31)
        for fail in (False,True):
            with self.subTest(fail=fail),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                r.save(root/f'{days[0]}.json',dict(date=days[0],events=[]))
                r.save(root/'notes.json',dict(text='keep'))
                def collect(day):
                    if fail and day==days[1]:raise ValueError('offline')
                    return dict(date=day,events=[]),dict(daily=[],buy=[],sell=[])
                with patch.object(r,'collect',side_effect=collect),patch.object(r,'fetch_pool',side_effect=lambda d:dict(date=d,status='missing')):
                    store=r.ResearchStore(root)
                    store.sync(days[-1])
                self.assertEqual(store.status['window_days'],30)
                self.assertEqual(store.status['complete_days'],29 if fail else 30)
                self.assertEqual((root/f'{days[0]}.json').exists(),fail)
                self.assertTrue((root/f'{days[2]}.json').exists())
                self.assertTrue((root/'notes.json').exists())

    def test_turnover_only_from_unambiguous_daily_disclosure(self):
        ctx=dict(turnover=None)
        daily=dict(period='daily',turnover=51.3)
        multi=dict(period='multi',turnover=80)
        self.assertEqual(r.disclosed_turnover(ctx,[daily,multi])['turnover'],51.3)
        self.assertIsNone(r.disclosed_turnover(ctx,[multi])['turnover'])
        self.assertIsNone(r.disclosed_turnover(ctx,[daily,daily])['turnover'])

    def test_high_cohort_keeps_failures_and_uses_previous_day(self):
        a,b=self.days[-2:]
        def row(c,h):return dict(code=c,name='样本',height=h)
        pools={a:dict(status='ok',items=[row('600001',5),row('600002',4),row('600003',4),row('600004',1)]),
               b:dict(status='ok',items=[row('600001',6),row('600004',2),row('600005',3)])}
        prices={c:{a:dict(close=10,volume=10),b:dict(close=p,volume=10)} for c,p in [('600001',11),('600002',9),('600003',9.2)]}
        result=r.daily_phase(b,self.days,pools,prices)
        self.assertEqual(result['high_count'],3)
        self.assertEqual(result['high_promoted'],1)
        self.assertEqual({x['code'] for x in result['high']},{'600001','600002','600003'})
        self.assertEqual(result['high_deep'],2)
        self.assertEqual(result['low_promoted'],1)
        self.assertEqual(result['high'][1]['height'],0)
        self.assertEqual(result['high'][1]['style'],'断板')

    def test_missing_pool_is_not_zero(self):
        result=r.daily_phase(self.days[-1],self.days,{}, {})
        self.assertIsNone(result['high_count'])
        self.assertIsNone(result['high_promoted'])
        self.assertEqual(result['label'],'数据待核验')
        ctx=r.stock_context('600001','样本',self.days[-1],self.days,{}, {})
        self.assertIsNone(ctx['height'])

    def test_pool_date_mismatch_rejected(self):
        pool=dict(date=self.days[-1],status='pending',items=[dict(code='600001',pct=10)])
        prices={'600001':{self.days[-2]:dict(close=10),self.days[-1]:dict(close=9)}}
        self.assertEqual(r.verify_pool(pool,prices,self.days)['status'],'missing')
        prices['600001'][self.days[-1]]['close']=11
        self.assertEqual(r.verify_pool(pool,prices,self.days)['status'],'ok')
        self.assertEqual(r.verify_pool(pool,{},self.days)['status'],'missing')

    def test_review_shows_partial_pool_only_in_phase_summary(self):
        a,b=self.days[-2:]
        earlier=self.days[-3]
        pools={
            a:dict(date=a,status='pending',items=[
                dict(code='600001',name='已核对',height=1,pct=10),
                dict(code='600002',name='缺日线',height=4,pct=10),
            ]),
            b:dict(date=b,status='pending',items=[
                dict(code='600001',name='已核对',height=2,pct=10),
                dict(code='600003',name='缺日线',height=1,pct=10),
            ]),
        }
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for day,pool in pools.items():
                r.save(root/'research/pools'/f'{day}.json',pool)
            r.save(root/'research/prices/600001.json',dict(bars=[
                dict(date=earlier,close=10,volume=100),
                dict(date=a,close=11,volume=100),
                dict(date=b,close=12.1,volume=100),
            ]))
            review=r.build_review(b,b,root)
        phase=review['phase']
        self.assertEqual(phase['pool_checks']['today'],dict(status='partial',checked=1,total=2))
        self.assertEqual((phase['highest'],phase['first_count']), (2,1))
        self.assertEqual((phase['low_promoted'],phase['low_count']), (1,1))
        self.assertEqual(phase['label'],'涨停池部分核验')
        self.assertIsNone(phase['high_median'])
        self.assertFalse(review['market_coverage'][b])
        self.assertEqual(review['low'],[])

    def test_theme_snapshot_cannot_travel_backward(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(r,'SIBLING',Path(tmp)):
            d=self.days[-1]
            r.save(Path(tmp)/f'themes/membership_{d}.json',dict(date=d,items={
                '600001':dict(retrieved_at='2026-11-20T08:00:00',themes=[dict(code='x',name='未来概念')]),
                '600002':dict(retrieved_at='2026-11-19T17:00:00',themes=[dict(code='y',name='已归档')])}))
            self.assertEqual(set(r.themes_for(d)),{'600002'})

    def test_historical_review_cuts_off_future_appearances(self):
        event=dict(code='600001',name='样本',period='daily')
        records={d:dict(date=d,events=[]) for d in self.window}
        records[self.window[0]]['events']=[event,dict(event,period='multi')]
        records[self.window[-1]]['events']=[event]
        inputs=(self.window,self.days,records,{}, {})
        with patch.object(r,'load_inputs',return_value=inputs),patch.object(r,'themes_for',return_value={}):
            result=r.build_review(self.window[2],self.window[-1])
            self.assertEqual(result['recurring'][0]['dates'],[self.window[0]])
            self.assertEqual(result['observed_days'],3)
            trajectory=r.build_trajectory('600001',self.window[2],self.window[-1],30)
            self.assertEqual(len(trajectory['entries']),3)
            self.assertEqual(trajectory['appearance_days'],1)
            self.assertTrue(trajectory['entries'][1]['record_available'])
            self.assertEqual(trajectory['entries'][1]['events'],[])

    def test_focus_excludes_other_markets_and_st_but_not_records(self):
        self.assertTrue(r.mainboard('600001','正常股份'))
        for code,name in [('300001','创业'),('688001','科创'),('600001','ST样本'),('600001','退市样本')]:
            self.assertFalse(r.mainboard(code,name))

    def test_switch_label_needs_baseline_and_low_sample(self):
        base=[dict(label='高位分歧',low_rate=10,low_count=10,evidence=[]) for _ in range(3)]
        current=dict(label='高位走弱迹象',low_rate=20,low_count=10,evidence=[])
        self.assertEqual(r.classify_phases(copy.deepcopy(base+[current]))[-1]['label'],'高低切换候选')
        current['low_count']=2
        self.assertEqual(r.classify_phases(base+[current])[-1]['label'],'高位走弱迹象')

    def test_cache_isolation_and_future_price_cutoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            r.save(root/'research/prices/600001.json',dict(bars=[dict(date=self.window[-1],close=10),dict(date='2026-11-20',close=99)]))
            window,context,records,pools,prices=r.load_inputs(self.window[-1],root)
            self.assertNotIn('2026-11-20',prices['600001'])
            self.assertEqual(set(prices),{'600001'})
            self.assertTrue(all(v is None for v in records.values()))


if __name__=='__main__':unittest.main()
