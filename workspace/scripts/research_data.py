"""30交易日研究窗。行情样本先于反馈确定；不从席位猜测成交时点。"""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path
from statistics import median
import json
import re
import threading
import time
import uuid
import requests

from market_data import ROOT, CACHE, now, previous_trade_day, latest_review_day, collect, number

RESEARCH = CACHE / 'research'
SIBLING = ROOT.parent / '每日涨停板分析/workspace/cache'
WINDOW = 30


def read(path, default=None):
    try:
        return json.loads(Path(path).read_text('utf-8'))
    except (OSError, ValueError):
        return default


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), 'utf-8')
    # Windows读文件或扫描程序可能短暂占用目标，稍后重试原子替换。
    for attempt in range(5):
        try:
            tmp.replace(path)
            break
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(.05*(attempt+1))


def trade_days(end, count=WINDOW):
    result = [end]
    for _ in range(count-1):
        result.append(previous_trade_day(date.fromisoformat(result[-1])))
    return list(reversed(result))


def mainboard(code, name):
    return bool(re.fullmatch(r'(?:600|601|603|605|000|001|002|003)\d{3}', code)) and not any(s in name.upper() for s in ('ST','退','N','C'))


def clock(value):
    s = str(value or '').zfill(6)
    return ':'.join((s[:2],s[2:4],s[4:])) if re.fullmatch(r'\d{6}',s) and s!='000000' else None


def fetch_json(url, params):
    response=requests.get(url,params=params,headers={'User-Agent':'Mozilla/5.0'},timeout=(6,18))
    response.raise_for_status()
    return response.json()


def fetch_pool(day):
    local=read(SIBLING/'pools'/f'{day}.json')
    if local and local.get('date')==day and local.get('verification') and local.get('items'):
        return dict(local,items=[r for r in local['items'] if mainboard(r['code'],r['name'])],status='ok',source='已有涨停板看板核验归档')
    b=fetch_json('https://push2ex.eastmoney.com/getTopicZTPool',dict(ut='7eea3edcaed734bea9cbfc24409ed989',dpt='wz.ztzt',Pageindex=0,pagesize=10000,sort='fbt:asc',date=day.replace('-','')))
    data=b.get('data') or {}
    raw=data.get('pool')
    if b.get('rc')!=0 or not isinstance(raw,list) or len(raw)!=data.get('tc') or len({r.get('c') for r in raw})!=len(raw):
        raise ValueError('涨停池不完整')
    # 历史接口的空列表可能表示不再提供该日期，不能据此判断当天没有涨停。
    if not raw:
        raise ValueError('历史涨停池返回空记录，无法确认历史覆盖')
    rows=[]
    for r in raw:
        if mainboard(str(r.get('c','')),str(r.get('n',''))):
            if number(r.get('lbc')) is None:
                raise ValueError('涨停池缺少连板数')
            rows.append(dict(code=r['c'],name=r['n'],industry=r.get('hybk') or '未分类',price=number(r.get('p'))/1000,
                             pct=number(r.get('zdp')),height=number(r.get('lbc')),first=clock(r.get('fbt')),last=clock(r.get('lbt')),
                             breaks=number(r.get('zbc')),turnover=number(r.get('hs')),amount=number(r.get('amount'))))
    return dict(date=day,items=rows,status='pending',raw_count=len(raw),retrieved_at=now().isoformat(timespec='seconds'),
                source='东方财富历史涨停池',verification='待与历史日线逐股核对日期和价格')


def fetch_bars(code, end, start):
    symbol=('sh' if code.startswith('6') else 'sz')+code
    b=fetch_json('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',dict(param=f'{symbol},day,{start},{end},140,qfq'))
    data=(b.get('data') or {}).get(symbol) or {}
    raw=data.get('qfqday',data.get('day'))
    if b.get('code')!=0 or not isinstance(raw,list) or not raw:
        raise ValueError('历史日线缺失')
    bars=[]
    seen=set()
    for r in raw:
        if len(r)<6 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(r[0])):
            raise ValueError('历史日线格式异常')
        if not start<=r[0]<=end:
            continue
        nums=[number(x) for x in r[1:6]]
        if any(x is None for x in nums) or min(nums[:4])<=0 or r[0] in seen:
            raise ValueError('历史日线数值或日期异常')
        seen.add(r[0])
        bars.append(dict(date=r[0],open=nums[0],close=nums[1],high=nums[2],low=nums[3],volume=nums[4]))
    return dict(code=code,end=end,start=start,bars=sorted(bars,key=lambda r:r['date']),source='腾讯前复权日线',retrieved_at=now().isoformat(timespec='seconds'))


def verify_pool(pool, prices, days):
    if not pool or pool.get('status')=='missing':
        return pool
    day=pool['date']; idx=days.index(day)
    before=days[idx-1] if idx else None
    mismatches=[]
    checked=0
    for row in pool['items']:
        bars=prices.get(row['code'],{})
        a,b=bars.get(before),bars.get(day)
        expected = row.get('pct')
        if a and b and expected is not None:
            checked+=1
            # 核对涨幅而非绝对复权价格，避免历史除权引发误报。
            actual=(b['close']/a['close']-1)*100
            if abs(actual-expected)>.4:
                mismatches.append(row['code'])
    if mismatches:
        return dict(pool,status='missing',error='历史池与对应日期行情不符：'+','.join(mismatches[:6]))
    if pool.get('status')=='ok':
        return dict(pool,quote_checked=checked)
    if not checked:
        return dict(pool,status='missing',error=f'历史池日期核验不足：{checked}/{len(pool["items"])}')
    if checked!=len(pool['items']):
        return dict(pool,status='partial',quote_checked=checked,error=f'历史池日期核验不足：{checked}/{len(pool["items"])}')
    return dict(pool,status='ok',quote_checked=checked,verification='历史涨停池与对应日期前复权日涨幅逐股核对')


def prune_records(cache, keep):
    """只清理自动生成的按日榜单文件；不动笔记、验证样本、其他项目。"""
    root=Path(cache).resolve()
    deleted=[]
    for path in root.iterdir():
        match=re.fullmatch(r'(\d{4}-\d{2}-\d{2})(?:\.raw)?\.json',path.name)
        if path.is_file() and match and match[1] not in keep:
            if path.resolve().parent != root:
                raise ValueError('清理路径越界')
            path.unlink()
            deleted.append(path.name)
    return deleted


def complete_record(cache, day):
    value=read(Path(cache)/f'{day}.json')
    return bool(value and value.get('date')==day and isinstance(value.get('events'),list)
                and read(Path(cache)/f'{day}.raw.json') is not None)


def disclosed_turnover(context, events):
    """断板股不在涨停池时，从无歧义单日榜补充当天换手。"""
    daily=[e for e in events if e['period']=='daily']
    if context.get('turnover') is None and len(daily)==1:
        context=dict(context,turnover=daily[0].get('turnover'))
    return context


def themes_for(day):
    value=read(SIBLING/f'themes/membership_{day}.json',{})
    if value.get('date')!=day:
        return {}
    # 不能用后来查询到的概念归属冒充当时题材。
    result={}
    for code, item in value.get('items',{}).items():
        stamp=str(item.get('retrieved_at') or value.get('retrieved_at') or '')
        if stamp and stamp[:10]<=day:
            result[code]=[{'code':t['code'],'name':t['name']} for t in item.get('themes',[]) if t.get('code') and t.get('name')]
    return result


def load_inputs(end, cache=CACHE):
    context=trade_days(end,WINDOW+13)
    window=context[-WINDOW:]
    records={d:read(Path(cache)/(d+'.json')) for d in window}
    research=Path(cache)/'research'
    raw_pools={d:read(research/'pools'/f'{d}.json') for d in context[-(WINDOW+2):]}
    prices={}
    for p in (research/'prices').glob('*.json'):
        value=read(p,{})
        prices[p.stem]={b['date']:b for b in value.get('bars',[]) if b['date']<=end}
    pools={d:verify_pool(p,prices,context) if p and p.get('date')==d else None for d,p in raw_pools.items()}
    return window,context,records,pools,prices


def quote_for(code, day, context, prices):
    index=context.index(day)
    bars=prices.get(code,{})
    bar=bars.get(day)
    if not bar:
        return dict(change=None,prior5=None,prior10=None,volume_ratio=None,open=None,high=None,low=None,close=None)
    prior=bars.get(context[index-1]) if index else None
    def change(a,b):
        return (b['close']/a['close']-1)*100 if a and b else None
    return dict(change=change(prior,bar),open=bar.get('open'),high=bar.get('high'),low=bar.get('low'),close=bar['close'],
                prior5=change(bars.get(context[index-6]),prior) if index>=6 else None,
                prior10=change(bars.get(context[index-11]),prior) if index>=11 else None,
                volume_ratio=bar['volume']/prior['volume'] if prior and prior['volume']>0 else None)


def valid_items(pools, day):
    pool=pools.get(day)
    return {r['code']:r for r in pool['items'] if mainboard(r['code'],r['name'])} if pool and pool.get('status')=='ok' else None


def phase_items(pools, day):
    pool=pools.get(day) or {}
    if pool.get('status')=='partial':
        # 01可展示来源池统计并标注核验范围。其他模块继续只用通过核验的池。
        return {r['code']:r for r in pool['items'] if mainboard(r['code'],r['name'])}
    return valid_items(pools,day)


def high_cohort(items):
    if items is None:
        return None, None
    threshold=max(3,max((r['height'] for r in items.values()),default=0)-1)
    return [r for r in items.values() if r['height']>=threshold],threshold


def stock_context(code, name, day, context, pools, prices):
    index=context.index(day)
    today=valid_items(pools,day)
    previous=valid_items(pools,context[index-1]) if index else None
    row=(today or {}).get(code)
    prior=(previous or {}).get(code)
    q=quote_for(code,day,context,prices)
    if row:
        style='炸板回封' if row.get('breaks') and row['breaks']>0 else ('开盘即封' if row.get('first') in ('09:25:00','09:30:00') else '首次封板后未开')
        if q['volume_ratio'] is not None:
            style+= ' · 放量' if q['volume_ratio']>=1.2 else ' · 缩量' if q['volume_ratio']<=.8 else ' · 量能相近'
    elif today is None:
        style='涨停记录待核验'
    elif prior:
        style='断板'
    else:
        style='未在当日涨停池'
    # 缺少当日日线时，不能把不在涨停池解释为确认断板（可能停牌）。
    if not row and today is not None and q['close'] is None:
        style='当日行情缺失，是否交易待核验'
    return dict(code=code,name=name,day=day,change=q['change'],prior5=q['prior5'],prior10=q['prior10'],
                open=q['open'],high=q['high'],low=q['low'],close=q['close'],
                previous_height=prior['height'] if prior else (0 if previous is not None else None),
                height=row['height'] if row else (0 if today is not None else None),
                first=row.get('first') if row else None,last=row.get('last') if row else None,
                breaks=row.get('breaks') if row else None,turnover=row.get('turnover') if row else None,
                industry=(row or prior or {}).get('industry'),volume_ratio=q['volume_ratio'],style=style)


def daily_phase(day, context, pools, prices, *, allow_partial=False):
    idx=context.index(day)
    previous_day=context[idx-1] if idx else None
    items_for=phase_items if allow_partial else valid_items
    current=items_for(pools,day)
    before=items_for(pools,previous_day)
    pool_checks={}
    for key, d in [('today',day),('previous',previous_day),('earlier',context[idx-2] if idx>=2 else None)]:
        pool=pools.get(d) or {}
        pool_checks[key]=dict(status=pool.get('status','missing'),checked=pool.get('quote_checked'),total=len(pool.get('items',[])))
    high,threshold=high_cohort(before)
    low=[r for r in before.values() if 1<=r['height']<=2] if before is not None else None
    result=dict(date=day,threshold=threshold,high_count=len(high) if high is not None else None,
                low_count=len(low) if low is not None else None,high_promoted=None,low_promoted=None,
                high_rate=None,low_rate=None,high_median=None,high_quotes=0,high_deep=None,
                broken_median=None,broken_count=None,broken_quotes=0,first_count=None,highest=None,
                label='数据待核验',evidence=[],high=[],broken=[],pool_checks=pool_checks)
    if current is not None:
        result.update(first_count=sum(r['height']==1 for r in current.values()),highest=max((r['height'] for r in current.values()),default=0))
    if high is not None:
        result['high']=[stock_context(r['code'],r['name'],day,context,pools,prices) for r in high]
        changes=[r['change'] for r in result['high'] if r['change'] is not None]
        result.update(high_median=median(changes) if changes else None,high_quotes=len(changes),
                      high_deep=sum(x<=-5 for x in changes) if len(changes)==len(high) or (allow_partial and changes) else None)
    if current is not None and before is not None:
        for key,rows in [('high',high),('low',low)]:
            promoted=sum(r['code'] in current and current[r['code']]['height']==r['height']+1 for r in rows)
            result[key+'_promoted']=promoted
            result[key+'_rate']=100*promoted/len(rows) if rows else None
    if idx>=2 and before is not None:
        oldhigh,_=high_cohort(items_for(pools,context[idx-2]))
        if oldhigh is not None:
            broken=[r for r in oldhigh if r['code'] not in before]
            result['broken']=[dict(stock_context(r['code'],r['name'],day,context,pools,prices),broken_from_height=r['height']) for r in broken]
            changes=[r['change'] for r in result['broken'] if r['change'] is not None]
            result.update(broken_count=len(broken),broken_quotes=len(changes),broken_median=median(changes) if changes else None)
    if current is None or before is None:
        missing='、'.join(label for rows,label in [(current,'当日'),(before,'前一交易日')] if rows is None)
        result['evidence']=[f'{missing}涨停池缺少可用核验，晋级率暂未计算。']
        return result
    if any(pool_checks[key]['status']=='partial' for key in ('today','previous')):
        result['label']='涨停池部分核验'
        result['evidence']=['板数和晋级率按来源涨停池暂列。完成核验后再判断高低位演变。']
        return result
    if not high or len(high)<3 or result['high_quotes']!=len(high):
        result['label']='高位样本不足'
        result['evidence']=[f'此前高位{len(high or [])}只，取得反馈{result["high_quotes"]}只；至少3只且反馈完整才给出观察标签。']
        return result
    rate=result['high_rate']; med=result['high_median']
    if rate>=50 and med>0:
        result['label']='高位延续迹象'
    elif rate<=25 and med<0:
        result['label']='高位走弱迹象'
    else:
        result['label']='高位分歧'
    result['evidence']=[f'此前高位{len(high)}只，晋级{result["high_promoted"]}只；反馈中位数{med:.2f}%。']
    return result


def classify_phases(phases):
    # 与此前5个可用交易日比较；不使用所选日之后信息。
    for i,row in enumerate(phases):
        trailing=[p['low_rate'] for p in phases[max(0,i-5):i]
                  if p['low_rate'] is not None and p['label']!='涨停池部分核验']
        base=median(trailing) if len(trailing)>=3 else None
        row['low_baseline']=base
        strong=base is not None and row['low_rate'] is not None and row['low_count']>=5 and row['low_rate']>base
        if base is not None and row['low_rate'] is not None and row['label']!='涨停池部分核验':
            row['evidence'].append(f'此前1–2板晋级率{row["low_rate"]:.1f}%，前5日可用中位数{base:.1f}%。')
        if row['label']=='高位走弱迹象' and strong:
            row['label']='高低切换候选'
            row['evidence'].append('高位走弱且低板晋级改善；尚需题材与后续持续性确认。')
        elif row['label']=='高位走弱迹象' and base is not None and row['low_rate'] is not None and row['low_rate']<=base:
            row['label']='高低同时承压'
        elif row['label']=='高位延续迹象' and strong:
            row['label']='高低共同活跃'
    return phases


def build_review(day, end, cache=CACHE):
    window,context,records,pools,prices=load_inputs(end,cache)
    if day not in window:
        raise ValueError('请选择保留窗口内的交易日')
    observed=[d for d in window if d<=day]
    phases=classify_phases([daily_phase(d,context,pools,prices,allow_partial=True) for d in observed])
    current=phases[-1]
    detail=daily_phase(day,context,pools,prices)
    membership=themes_for(day)
    daily_events=defaultdict(list)
    for e in (records.get(day) or {}).get('events',[]):
        daily_events[e['code']].append(e)
    def enrich(row):
        events=daily_events.get(row['code'],[])
        return dict(disclosed_turnover(row,events),events=events,themes=membership.get(row['code'],[]))
    high=[enrich(r) for r in detail['high']]
    broken=[enrich(r) for r in detail['broken']]
    items=valid_items(pools,day)
    high_codes={r['code'] for r in high}
    new_high=[dict(enrich(stock_context(r['code'],r['name'],day,context,pools,prices)),new_high=True)
              for r in (items or {}).values() if r['height']>=3 and r['code'] not in high_codes]
    lows=[]
    for r in (items or {}).values():
        if r['height']>2:
            continue
        row=stock_context(r['code'],r['name'],day,context,pools,prices)
        row['position']='低板·涨幅待核验' if row['prior5'] is None else ('低板·已有累涨' if row['prior5']>=20 else '低板·较低累涨')
        # 窗口首次涨停仅为已观察到的首次；若前段池缺失，明确“不完整”。
        dates=[d for d in observed if r['code'] in (valid_items(pools,d) or {})]
        row['first_seen_up']=dates[0] if dates else day
        row['up_history_complete']=all(valid_items(pools,d) is not None for d in observed)
        lows.append(enrich(row))
    lows.sort(key=lambda r:(r['first'] or '99:99:99',r['code']))
    recurring={}
    for d in observed:
        for e in (records.get(d) or {}).get('events',[]):
            if not mainboard(e['code'],e['name']):
                continue
            r=recurring.setdefault(e['code'],dict(code=e['code'],name=e['name'],dates=set(),daily_dates=set(),multi_dates=set()))
            r['dates'].add(d);r['daily_dates' if e['period']=='daily' else 'multi_dates'].add(d)
    for r in recurring.values():
        for key in ('dates','daily_dates','multi_dates'):
            r[key]=sorted(r[key])
        r['context']=stock_context(r['code'],r['name'],r['dates'][-1],context,pools,prices)
    recurring=sorted(recurring.values(),key=lambda r:(len(r['dates']),r['dates'][-1]),reverse=True)
    coverage={d:bool(records.get(d) and records[d].get('date')==d) for d in window}
    return dict(date=day,window_days=WINDOW,window_start=window[0],window_end=end,window_dates=window,observed_days=len(observed),
                coverage=coverage,complete_days=sum(coverage.values()),phases=phases[-5:],phase=current,
                high=high,new_high=new_high,broken=broken,broken_count=detail['broken_count'],low=lows,recurring=recurring,
                market_coverage={d:bool(valid_items(pools,d) is not None) for d in observed},
                pool_error=(pools.get(day) or {}).get('error'),theme_coverage=len(membership),
                rules='主板非ST；高位＝前日板数≥max(3,前日最高板−1)；低板＝当日1–2板，另列此前5日涨幅。观察标签是可核对的描述规则，不是买卖信号。')


def build_trajectory(code, day, end, span=WINDOW, cache=CACHE):
    window,context,records,pools,prices=load_inputs(end,cache)
    dates=[d for d in window if d<=day][-span:]
    entries=[]; name=code
    for d in dates:
        matches=[e for e in (records.get(d) or {}).get('events',[]) if e['code']==code]
        if matches:name=matches[0]['name']
        entries.append(dict(date=d,record_available=records.get(d) is not None,events=matches,
                            context=disclosed_turnover(stock_context(code,name,d,context,pools,prices),matches)))
    return dict(code=code,name=name,as_of=day,dates=dates,entries=entries,
                appearance_days=sum(bool(r['events']) for r in entries),
                complete_days=sum(r['record_available'] for r in entries))


class ResearchStore:
    def __init__(self, cache=CACHE):
        self.cache=Path(cache)
        self.research=self.cache/'research'
        self.lock=threading.Lock()
        self.running=False
        self.last_started=0
        self.last_end=None
        self.status=read(self.research/'sync.json',{})
        self.memo={}

    def progress(self, **kwargs):
        with self.lock:
            self.status.update(kwargs)
            save(self.research/'sync.json',self.status)

    def ensure(self,end,force=False):
        with self.lock:
            if self.running or (end == self.last_end and time.monotonic()-self.last_started<(60 if force else 1800)):
                return
            self.running=True;self.last_started=time.monotonic();self.last_end=end
        threading.Thread(target=self.sync,args=(end,),daemon=True).start()

    def sync(self,end):
        try:
            context=trade_days(end,WINDOW+13);window=context[-WINDOW:];support=context[-(WINDOW+2):]
            self.progress(running=True,end=end,window_days=WINDOW,stage=f'补齐{WINDOW}日龙虎榜',done=0,total=WINDOW,errors=[],started_at=now().isoformat(timespec='seconds'))
            errors=[]
            for i,d in enumerate(reversed(window)):
                saved=read(self.cache/f'{d}.json')
                raw=read(self.cache/f'{d}.raw.json')
                if not saved or saved.get('date')!=d or not isinstance(saved.get('events'),list) or raw is None:
                    try:
                        value,source=collect(d)
                        save(self.cache/f'{d}.raw.json',source);save(self.cache/f'{d}.json',value)
                    except Exception as exc:
                        errors.append(d+' 龙虎榜：'+str(exc)[:120])
                self.progress(done=i+1,errors=errors)
            self.progress(stage='核验涨停梯队',done=0,total=len(support))
            for i,d in enumerate(support):
                path=self.research/'pools'/f'{d}.json'
                saved=read(path)
                if not saved or saved.get('status')=='missing':
                    try:save(path,fetch_pool(d))
                    except Exception as exc:save(path,dict(date=d,status='missing',error=str(exc)[:160],retrieved_at=now().isoformat(timespec='seconds')))
                self.progress(done=i+1)
            codes=set()
            for d in support:
                for r in (read(self.research/'pools'/f'{d}.json',{}) or {}).get('items',[]):codes.add(r['code'])
            for d in window:
                for e in (read(self.cache/f'{d}.json',{}) or {}).get('events',[]):
                    if mainboard(e['code'],e['name']):codes.add(e['code'])
            self.progress(stage='补齐个股历史日线',done=0,total=len(codes))
            start=(date.fromisoformat(context[0])-timedelta(days=10)).isoformat()
            def job(code):
                path=self.research/'prices'/f'{code}.json';value=read(path)
                if value and value.get('end')==end and value.get('start','9999')<=start:return None
                try:save(path,fetch_bars(code,end,start));return None
                except Exception as exc:return code+' 日线：'+str(exc)[:100]
            with ThreadPoolExecutor(max_workers=5) as pool:
                for i,f in enumerate(as_completed([pool.submit(job,c) for c in codes])):
                    error=f.result()
                    if error:errors.append(error)
                    self.progress(done=i+1,errors=errors)
            # 新窗完整后清理自动榜单，失败时保留旧缓存，防止滚动期间数据丢失。
            complete=all(complete_record(self.cache,d) for d in window)
            removed=prune_records(self.cache,set(window)) if complete else []
            self.progress(stage='已完成' if not errors else '已完成，部分数据待核验',running=False,errors=errors,removed=removed,
                          finished_at=now().isoformat(timespec='seconds'),complete_days=sum(bool(read(self.cache/f'{d}.json')) for d in window))
            with self.lock:self.memo.clear()
        except Exception as exc:
            self.progress(running=False,stage='同步失败',errors=[str(exc)[:200]])
        finally:
            with self.lock:self.running=False

    def review(self,day,end):
        key=('review',day,end)
        with self.lock:
            cached=self.memo.get(key)
            status=dict(self.status)
        if cached and time.monotonic()-cached[0]<15:
            return dict(cached[1],sync=status)
        value=build_review(day,end,self.cache)
        with self.lock:self.memo[key]=(time.monotonic(),value)
        return dict(value,sync=status)

    def trajectory(self,code,day,end,span):
        return build_trajectory(code,day,end,span,self.cache)


if __name__=='__main__':
    store=ResearchStore();store.sync(latest_review_day());print(json.dumps(store.status,ensure_ascii=True))
