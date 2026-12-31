"""20:00定时入口：启动本机服务并核验同日龙虎榜已更新。"""
from datetime import datetime
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
import json
import subprocess
import sys
import time
from market_data import ROOT, now, latest_review_day

URL = 'http://127.0.0.1:8767'


def wait_for_research(day, opener, timeout=180):
    """先让同日涨停池、日线同步，再冻结页面。超时仍保存已取得的真实榜单。"""
    sync_path = ROOT / 'workspace/cache/research/sync.json'
    deadline = time.monotonic() + timeout
    try:
        # 启动当天的研究窗口。服务端对同一轮同步去重。
        with opener.open(URL + '/api/review?date=' + day, timeout=20) as response:
            json.load(response)
    except (OSError, ValueError):
        return "龙虎榜研究窗口启动未确认"
    while time.monotonic() < deadline:
        try:
            state = json.loads(sync_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            state = {}
        if state.get('end') == day and state.get('running') is False:
            if state.get('stage') == '同步失败':
                return "龙虎榜研究窗口同步失败"
            return None
        time.sleep(2)
    return "龙虎榜研究窗口同步超时"


def main():
    at = now()
    day = latest_review_day(at)
    if at.hour < 20 or day != at.date().isoformat():
        print('非交易日晚间，跳过：' + at.isoformat(timespec='seconds'))
        return
    shared = ROOT.parent / '看板采集'
    if not (shared / 'lhb_check.py').is_file():
        refresh(day)
        from archive_board import create_and_verify
        result = create_and_verify(day)
        if result['status'] == 'error':
            raise RuntimeError(result['details'])
        print(json.dumps(result, ensure_ascii=False))
        return
    sys.path.insert(0, str(shared))
    import lhb_check
    try:
        warning = refresh(day)
        result = lhb_check.check(day)
        if warning:
            result['details'].append(warning)
            result['status'] = 'partial'
    except Exception as exc:
        lhb_check.save_evening(dict(date=day, status='error', details=[str(exc)]))
        raise
    lhb_check.save_evening(result)
    print(json.dumps(result, ensure_ascii=False))


def refresh(day):
    subprocess.run([sys.executable, str(Path(__file__).with_name('launch.py')), '--no-browser'],
                   cwd=ROOT, check=True, timeout=25,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    opener = build_opener(ProxyHandler({}))
    started = now()
    request = Request(URL+'/api/refresh?date='+day, data=b'', method='POST', headers={'Origin':URL})
    with opener.open(request, timeout=10) as response:
        json.load(response)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        with opener.open(URL+'/api/day?date='+day, timeout=10) as response:
            result = json.load(response)
        if result.get('error'):
            raise RuntimeError(result['error'])
        data = result.get('data')
        if data and data.get('date') == day and not result.get('loading'):
            fetched = datetime.fromisoformat(data['fetched_at'])
            # 启动时的一轮取数也可以满足本次更新，不要求额外重复取数。
            if (started-fetched).total_seconds() <= 60:
                if not data.get('events'):
                    raise RuntimeError('当日榜单暂为空，等待来源更新后重试')
                print(json.dumps({k:data[k] for k in ('date','stock_count','fetched_at')}, ensure_ascii=False))
                return wait_for_research(day, opener)
        time.sleep(2)
    raise RuntimeError('180秒内未取得已更新的当日龙虎榜')

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
