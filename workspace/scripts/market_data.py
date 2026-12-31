"""公开龙虎榜：按披露事件存储，单日同口径披露折叠展示。"""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import math
import re
import threading
import time
import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / 'workspace/cache'
API = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
REPORTS = {'daily': 'RPT_DAILYBILLBOARD_DETAILSNEW',
           'buy': 'RPT_BILLBOARD_DAILYDETAILSBUY', 'sell': 'RPT_BILLBOARD_DAILYDETAILSSELL'}
CN = timezone(timedelta(hours=8))
CALENDAR_URL = 'https://www.sse.com.cn/disclosure/dealinstruc/closed/'
calendar_lock = threading.Lock()
calendar_attempts = {}


def now():
    return datetime.now(CN)


def checked_date(value):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('日期格式应为 YYYY-MM-DD')
    d = date.fromisoformat(value)
    at = now()
    if d > at.date() or (d == at.date() and at.hour < 20):
        raise ValueError('当天龙虎榜在北京时间20:00后开放，请先查看上一交易日')
    if d < date(2017, 1, 1):
        raise ValueError('本看板支持2017年起的日期')
    return d.isoformat()


def parse_holiday_page(html, year):
    text = BeautifulSoup(html, 'html.parser').get_text(' ', strip=True)
    marker = re.search(rf'{year}\s*年休市安排', text)
    if not marker:
        raise ValueError('官方页面尚无所需年度日历')
    section = text[marker.end():].split('相关公告')[0]
    ranges = []
    for m, d, m2, d2 in re.findall(r'(\d{1,2})月(\d{1,2})日(?:[（(]星期.[）)])?至(?:(\d{1,2})月)?(\d{1,2})日', section):
        a, b = date(year,int(m),int(d)), date(year,int(m2 or m),int(d2))
        if not 0 <= (b-a).days <= 16:
            raise ValueError('官方日历日期范围异常')
        ranges.append([a.isoformat(),b.isoformat()])
    if len(ranges) != 7 or any(name not in section for name in ('元旦','春节','清明','劳动','端午','中秋','国庆')):
        raise ValueError('官方日历解析不完整')
    return dict(year=year,closed_ranges=ranges,url=CALENDAR_URL,source='上海证券交易所年度休市安排')


def load_calendar(year):
    base = ROOT / 'workspace/data/exchange_holidays.json'
    path = base.with_name(f'exchange_holidays_{year}.json')
    for candidate in (base,path):
        if candidate.exists():
            value = json.loads(candidate.read_text('utf-8'))
            if value.get('year') == year:
                return value
    with calendar_lock:
        if time.monotonic()-calendar_attempts.get(year,-1e9)<3600:
            raise ValueError(f'{year}年休市日历尚未核验，请手动选择日期')
        calendar_attempts[year]=time.monotonic()
        try:
            response=requests.get(CALENDAR_URL,headers={'User-Agent':'Mozilla/5.0'},timeout=(5,10))
            response.raise_for_status()
            value=parse_holiday_page(response.content,year)
            path.write_text(json.dumps(value,ensure_ascii=False),'utf-8')
            return value
        except (requests.RequestException,ValueError) as exc:
            raise ValueError(f'{year}年官方休市日历暂未核验，请手动选择日期') from exc


def previous_trade_day(today=None, calendar=None):
    today = today or now().date()
    d = today - timedelta(days=1)
    for _ in range(40):
        active = calendar if calendar is not None else load_calendar(d.year)
        if d.year != active['year']:
            raise ValueError(f'{d.year}年交易所休市日历尚未核验，请手动选择历史日期；不要按工作日猜测')
        if d.weekday() < 5 and not any(a <= d.isoformat() <= b for a, b in active['closed_ranges']):
            return d.isoformat()
        d -= timedelta(days=1)
    raise ValueError('交易日历异常')


def latest_review_day(at=None, calendar=None):
    """20:00起纳入当日，休市日仍回退到最近交易日。"""
    at = at or now()
    # previous_trade_day始终严格向前，历史窗口不受晚间切换影响。
    boundary = at.date() + timedelta(days=1) if at.hour >= 20 else at.date()
    return previous_trade_day(boundary, calendar)


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def period(reason):
    return 'multi' if any(s in reason for s in ('连续', '累计', '三个交易日', '三日', '3个交易日')) else 'daily'


def event_key(row):
    # 原始披露ID优先，不按股票代码盲目合并单日与累计榜。
    return str(row.get('SECURITY_CODE', '')), str(row.get('TRADE_ID') or row.get('EXPLANATION', ''))


def request_report(report, day):
    rows = []
    pages = 1
    with requests.Session() as session:
        session.headers.update({'User-Agent': 'Mozilla/5.0', 'Referer': 'https://data.eastmoney.com/'})
        page = 1
        while page <= pages:
            params = dict(reportName=report, columns='ALL', pageSize=500, pageNumber=page,
                          sortColumns='TRADE_DATE,SECURITY_CODE,TRADE_ID', sortTypes='-1,1,1',
                          filter=f"(TRADE_DATE='{day}')", source='WEB', client='WEB')
            for attempt in range(2):
                try:
                    response = session.get(API, params=params, timeout=(6, 20))
                    response.raise_for_status()
                    body = response.json()
                    # 东方财富明确的无记录响应；其余错误不得解释为无榜。
                    if body.get('code') == 9201 and any(s in str(body.get('message','')) for s in ('没有','为空','无数据')):
                        return []
                    if body.get('success') is not True or not isinstance(body.get('result'), dict):
                        raise ValueError('数据源返回异常：' + str(body.get('message', '未知错误'))[:120])
                    result = body['result']
                    batch = result.get('data')
                    if not isinstance(batch, list):
                        raise ValueError('返回数据缺少列表')
                    pages = int(result['pages'])
                    if pages > 40:
                        raise ValueError('分页数量异常，已停止采集')
                    if any(str(r.get('TRADE_DATE', ''))[:10] != day for r in batch):
                        raise ValueError('返回交易日期与请求日期不一致')
                    rows.extend(batch)
                    break
                except (requests.RequestException, ValueError, KeyError):
                    if attempt:
                        raise
                    time.sleep(.6)
            page += 1
    if len(rows) != int(result['count']):
        raise ValueError(f'分页不完整：收到{len(rows)}条，来源声明{result["count"]}条')
    return rows


def normalize(raw, day):
    indices = {side: defaultdict(list) for side in ('buy', 'sell')}
    for side in indices:
        for r in raw[side]:
            indices[side][event_key(r)].append(r)
    events = []
    seen = set()
    included = 0
    for r in raw['daily']:
        if not r.get('SECURITY_TYPE_CODE'):
            raise ValueError('来源缺少证券类型，无法核验A股范围')
        # 该接口还会返回B股和可转债。本看板明确采用沪深京A股口径。
        if r.get('SECURITY_TYPE_CODE') != '058001001':
            continue
        included += 1
        key = event_key(r)
        if key in seen:
            continue
        seen.add(key)
        if not re.fullmatch(r'\d{6}', key[0]) or not r.get('SECURITY_NAME_ABBR'):
            raise ValueError('榜单股票字段缺失')
        reason = str(r.get('EXPLANATION') or '')
        e = dict(id=key[0]+'-'+key[1], code=key[0], name=r['SECURITY_NAME_ABBR'],
                 market=r.get('TRADE_MARKET', r.get('MARKET', '')), exchange=r.get('MARKET',''), period=period(reason),
                 reasons=[reason], source_ids=[key[1]], close=number(r.get('CLOSE_PRICE')),
                 change=number(r.get('CHANGE_RATE')), turnover=number(r.get('TURNOVERRATE')),
                 float_cap=number(r.get('FREE_MARKET_CAP')), amount=number(r.get('ACCUM_AMOUNT')),
                 buy_total=number(r.get('BILLBOARD_BUY_AMT')), sell_total=number(r.get('BILLBOARD_SELL_AMT')),
                 net=number(r.get('BILLBOARD_NET_AMT')), net_ratio=number(r.get('DEAL_NET_RATIO')),
                 warnings=[])
        for side in indices:
            source = sorted(indices[side].get(key, []), key=lambda x: number(x.get(side.upper())) or 0, reverse=True)
            e[side] = [dict(rank=i+1, name=str(s.get('OPERATEDEPT_NAME') or '未披露'),
                           seat_id=str(s.get('OPERATEDEPT_CODE') or ''),
                           buy=number(s.get('BUY')), sell=number(s.get('SELL')),
                           net=(round(number(s['BUY'])-number(s['SELL']), 2)
                                if number(s.get('BUY')) is not None and number(s.get('SELL')) is not None else None))
                       for i, s in enumerate(source)]
            if len(source) != 5:
                e['warnings'].append(('买' if side == 'buy' else '卖')+f'榜返回{len(source)}席（通常为5席），请核对来源')
        if all(e[k] is not None for k in ('net', 'buy_total', 'sell_total')) and abs(e['buy_total']-e['sell_total']-e['net']) > 1:
            e['warnings'].append('来源汇总买卖净额不一致')
        events.append(e)
    # 仅折叠单日、股票相同、全部金额及两侧席位完全相同的披露；累计期间不明时保留事件。
    merged = {}
    out = []
    for e in events:
        sig = json.dumps([e['code'], e['amount'], e['buy_total'], e['sell_total'], e['net'], e['buy'], e['sell']], sort_keys=True)
        if e['period'] == 'daily' and sig in merged:
            existing = merged[sig]
            existing['reasons'].extend(x for x in e['reasons'] if x not in existing['reasons'])
            existing['source_ids'].extend(e['source_ids'])
        else:
            if e['period'] == 'daily':
                merged[sig] = e
            out.append(e)
    groups = defaultdict(list)
    for e in out:
        groups[(e['code'],e['period'])].append(e)
    for group in groups.values():
        if len(group) > 1:
            for e in group:
                e['warnings'].append('同股存在其他披露口径；本条保留独立，不与其相加')
    out.sort(key=lambda e: (e['net'] is not None, e['net'] or 0), reverse=True)
    return dict(date=day, events=out, raw_count=included, source_raw_count=len(raw['daily']), excluded=len(raw['daily'])-included, event_count=len(out),
                stock_count=len({e['code'] for e in out}), collapsed=len(events)-len(out),
                source='东方财富 · 交易公开信息', source_url='https://data.eastmoney.com/stock/tradedetail.html')


def collect(day):
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = dict(zip(REPORTS, pool.map(lambda key: request_report(REPORTS[key], day), REPORTS)))
    if not results['daily'] and (results['buy'] or results['sell']):
        raise ValueError('总表为空但席位有记录，来源尚不一致')
    snapshot = normalize(results, day)
    snapshot.update(fetched_at=now().isoformat(timespec='seconds'))
    return snapshot, results


class Store:
    def __init__(self, cache=CACHE):
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.busy = set()
        self.errors = {}
        self.last_attempt = {}

    def get(self, day):
        with self.lock:
            busy = day in self.busy
            error = self.errors.get(day)
        path = self.cache / (day+'.json')
        data = None
        if path.exists():
            try:
                data = json.loads(path.read_text('utf-8'))
                if data.get('date') != day:
                    data = None
            except (ValueError, OSError):
                pass
        return dict(data=data, loading=busy, error=error)

    def ensure(self, day, force=False):
        with self.lock:
            if day in self.busy or time.monotonic()-self.last_attempt.get(day, -1e9) < (15 if force else 300):
                return
            if not force and (self.cache/(day+'.json')).exists():
                try:
                    cached = json.loads((self.cache/(day+'.json')).read_text('utf-8'))
                    if cached.get('date') == day and isinstance(cached.get('events'),list):
                        return
                except (OSError,ValueError,AttributeError):
                    pass
            self.busy.add(day)
            self.last_attempt[day] = time.monotonic()
        threading.Thread(target=self.refresh, args=(day,), daemon=True).start()

    def refresh(self, day):
        try:
            data, raw = collect(day)
            for name, value in [(day+'.raw.json', raw), (day+'.json', data)]:
                target = self.cache/name
                temporary = target.with_suffix(target.suffix+'.tmp')
                temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), 'utf-8')
                temporary.replace(target)
            with self.lock:
                self.errors.pop(day, None)
        except Exception as exc:
            with self.lock:
                self.errors[day] = '取数失败，保留原缓存：'+type(exc).__name__+'；请稍后刷新或查看网络连接'
            print(f'{day}: {type(exc).__name__}: {exc}', flush=True)
        finally:
            with self.lock:
                self.busy.discard(day)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--date')
    args = parser.parse_args()
    day = checked_date(args.date or latest_review_day())
    store = Store()
    store.refresh(day)
    result = store.get(day)
    if result['error']:
        raise SystemExit(result['error'])
    print(json.dumps({k: result['data'][k] for k in ('date','stock_count','raw_count','event_count','collapsed','fetched_at')},ensure_ascii=True))
