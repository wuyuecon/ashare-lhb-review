"""保存已披露龙虎榜及30日研究窗口，只读本地数据，保留首份页面。"""
import argparse
import base64
import gzip
import json
import os
import re
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import research_data as research
from market_data import ROOT

WEB = ROOT / "workspace/web"
ARCHIVES = ROOT / "收盘数据"
START = '<script id="lhb-data" type="application/gzip">'
OFFLINE = """
const savedData = (async function() {
  const bytes = Uint8Array.from(atob(document.getElementById('lhb-data').textContent), c=>c.charCodeAt(0));
  const decoded = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
  return await new Response(decoded).json();
})();
async function offlineData(url) {
  const saved = await savedData;
  if(url==='/api/meta')return {default_date:saved.data.date,dates:[saved.data.date]};
  if(url.startsWith('/api/day?'))return {data:saved.data,loading:false};
  if(url.startsWith('/api/review?'))return saved.review;
  if(url.startsWith('/api/trajectory?')){
    const code=new URLSearchParams(url.split('?')[1]).get('code');
    const series=saved.history[code];
    if(!series)throw Error('本次归档未收录该股');
    const dates=saved.review.window_dates;
    const entries=dates.map((date,i)=>({
      date,record_available:saved.review.coverage[date],
      events:series[i].events,context:series[i].context
    }));
    return {code,name:entries.at(-1).context.name,as_of:saved.data.date,dates,entries,
      appearance_days:entries.filter(e=>e.events.length).length,complete_days:saved.review.complete_days};
  }
  throw Error('离线归档不提供刷新');
}
"""


def snapshot(day):
    review = research.build_review(day, day)
    dates, context, records, pools, prices = research.load_inputs(day)
    data = records.get(day)
    if not data or data.get("date") != day or not data.get("events"):
        raise ValueError("无当日有效披露，未生成归档")
    stocks = {}
    for key in ("recurring", "high", "new_high", "broken", "low"):
        stocks.update({r["code"]: r["name"] for r in review[key]})
    stocks.update({e["code"]: e["name"] for e in data["events"]})
    history = {code: [] for code in stocks}
    for d in dates:
        record = records.get(d) or {}
        valid = record.get("date") == d and bool(record.get("events"))
        review["coverage"][d] = valid
        by_code = {}
        if valid:
            for event in record["events"]:
                by_code.setdefault(event["code"], []).append(event)
        for code, name in stocks.items():
            events = by_code.get(code, [])
            row = research.stock_context(code, name, d, context, pools, prices)
            item = research.disclosed_turnover(row, events)
            history[code].append(dict(context=item, events=events))
    review["complete_days"] = sum(review["coverage"].values())
    return dict(data=data, review=review, history=history)


def render(payload):
    page = (WEB / "index.html").read_text("utf8")
    style = (WEB / "style.css").read_text("utf8")
    style += ".toolbar,#sync-window{display:none!important}"
    page = re.sub(r'<link rel="stylesheet".*?</script></head>',
                  lambda m: "<style>" + style + "</style></head>", page)
    page = page.replace("滚动保留30个交易日 · 服务运行时自动补齐", "盘后披露归档 · 离线只读")
    page = re.sub(r'<div class="links">.*?</div>', '', page)
    parts = [OFFLINE]
    for file, name in (("app.js", "json"), ("research.js", "get")):
        script = (WEB / file).read_text("utf8")
        script = re.sub(r'async function ' + name + r'\(url,options\).*',
                        "const " + name + "=offlineData;", script)
        script = re.sub(r'(?m)^[ \t]*setInterval\(.*$', "", script)
        script = script.replace("'最新交易日'", "'盘后披露 · 离线归档'")
        parts.append(script)
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    packed = gzip.compress(raw.encode("utf8"), compresslevel=5, mtime=0)
    scripts = START + base64.b64encode(packed).decode("ascii") + "</script>"
    scripts += "".join("<script>" + part + "</script>" for part in parts)
    return page.replace("</body>", scripts + "</body>")


def check(page, day):
    if not page.strip().endswith("</html>") or any(
        s in page for s in ("<script src=", "fetch(", "setInterval(", 'href="/style.css"')
    ) or not all(s in page for s in (START, "function renderReview(", "function offlineData(", "<style>")):
        raise ValueError("页面不完整或仍依赖在线资源")
    packed = page.split(START, 1)[1].split("</script>", 1)[0]
    payload = json.loads(gzip.decompress(base64.b64decode(packed, validate=True)))
    data, review = payload["data"], payload["review"]
    events = data["events"]
    dates = review["window_dates"]
    if not (data["date"] == review["date"] == dates[-1] == day):
        raise ValueError("榜单日期不一致")
    fetched = datetime.fromisoformat(data["fetched_at"]).astimezone(timezone(timedelta(hours=8)))
    if fetched.date().isoformat() < day or (fetched.date().isoformat() == day and fetched.hour < 15):
        raise ValueError("采集早于收盘")
    if not events or len(events) != data["event_count"] or len({e["code"] for e in events}) != data["stock_count"]:
        raise ValueError("当日榜单为空或数量不一致")
    if not all(e["name"] and e["code"] in payload["history"] for e in events):
        raise ValueError("缺少个股或席位明细")
    if not any(e["buy"] and e["sell"] for e in events):
        raise ValueError("当日没有可核验的买卖席位")
    missing_seats = sum(not e["buy"] or not e["sell"] for e in events)
    if dates != research.trade_days(day, research.WINDOW) or not review["coverage"][day]:
        raise ValueError("观察窗口不匹配")
    missing = [d for d in dates if not review["coverage"][d]]
    if any([item["context"]["day"] for item in series] != dates for series in payload["history"].values()):
        raise ValueError("个股历史日期不匹配")
    details = dict(stocks=data["stock_count"], events=len(events), fetched_at=data["fetched_at"],
                   previous_day=dates[-2], previous_ok=dates[-2] not in missing,
                   history_days=len(dates)-len(missing), missing_days=missing,
                   phase=review["phase"]["label"], pool_verified=review["market_coverage"][day],
                   missing_seats=missing_seats, offline=True)
    partial = missing or missing_seats or not details["pool_verified"]
    return ("partial" if partial else "complete"), details


def create_and_verify(day, verify_only=False, directory=ARCHIVES):
    path = Path(directory) / day / "收盘看板.html"
    result = dict(date=day, path=str(path), created=False)
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError("日期须为 YYYY-MM-DD")
        if research.previous_trade_day(date.fromisoformat(day) + timedelta(days=1)) != day:
            raise ValueError("非交易日，未生成归档")
        if not path.exists() and not verify_only:
            page = render(snapshot(day))
            check(page, day)
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as f:
                tmp = Path(f.name)
                f.write(page)
            try:
                # Windows 的 rename 拒绝覆盖已有目标，其他平台用排他硬链接发布。
                if os.name == "nt":
                    tmp.rename(path)
                else:
                    os.link(tmp, path)
                result["created"] = True
            except FileExistsError:
                pass
            finally:
                tmp.unlink(missing_ok=True)
        status, details = check(path.read_text("utf8"), day)
        result.update(status=status, details=details)
    except Exception as exc:
        result.update(status="error", details={"error": str(exc)})
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--day", required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    report = create_and_verify(args.day, args.verify_only)
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(1 if report["status"] == "error" else 0)
