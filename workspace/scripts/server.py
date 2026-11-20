"""仅在127.0.0.1提供页面与按日缓存。"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
import json
import threading
from market_data import ROOT, Store, checked_date, previous_trade_day, now
from research_data import ResearchStore, trade_days, WINDOW
import re

PORT = 8767
APP = 'lhb-review-local-v1'


def handler(store, research=None):
    research = research or ResearchStore()
    class Handler(BaseHTTPRequestHandler):
        def send(self, value, status=200, kind='application/json; charset=utf-8'):
            body = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def allowed(self):
            return self.headers.get('Host') in (f'127.0.0.1:{PORT}', f'localhost:{PORT}')

        def do_GET(self):
            if not self.allowed():
                return self.send({'error':'Host rejected'},403)
            url = urlsplit(self.path)
            if url.path == '/api/health':
                return self.send({'app': APP})
            if url.path == '/api/meta':
                try:
                    default, error = previous_trade_day(), None
                except ValueError as exc:
                    default, error = None, str(exc)
                dates = list(reversed(trade_days(default))) if default else []
                return self.send(dict(default_date=default, today=now().date().isoformat(), dates=dates, error=error,window_days=WINDOW))
            if url.path in ('/api/review','/api/trajectory'):
                try:
                    params=parse_qs(url.query)
                    day=checked_date(params.get('date',[''])[0])
                    end=previous_trade_day()
                    if day not in trade_days(end):
                        raise ValueError(f'请选择最近{WINDOW}个交易日范围内的日期')
                    research.ensure(end)
                    if url.path=='/api/review':
                        value=research.review(day,end)
                    else:
                        code=params.get('code',[''])[0]
                        span=int(params.get('span',[str(WINDOW)])[0])
                        if not re.fullmatch(r'\d{6}',code) or span not in (5,10,20,WINDOW):
                            raise ValueError('股票代码或观察区间无效')
                        value=research.trajectory(code,day,end,span)
                    return self.send(value)
                except ValueError as exc:
                    return self.send({'error':str(exc)},400)
            if url.path == '/api/day':
                try:
                    day = checked_date(parse_qs(url.query).get('date',[''])[0])
                    if day not in trade_days(previous_trade_day()):
                        raise ValueError(f'请选择最近{WINDOW}个交易日范围内的日期')
                except ValueError as exc:
                    return self.send({'error':str(exc)},400)
                store.ensure(day)
                return self.send(store.get(day))
            static = {'/':('index.html','text/html'), '/app.js':('app.js','text/javascript'), '/research.js':('research.js','text/javascript'), '/style.css':('style.css','text/css')}
            if url.path in static:
                name, kind = static[url.path]
                return self.send((ROOT/'workspace/web'/name).read_bytes(), kind=kind+'; charset=utf-8')
            return self.send({'error':'not found'},404)

        def do_POST(self):
            if not self.allowed() or self.headers.get('Origin') != 'http://'+self.headers.get('Host',''):
                return self.send({'error':'origin rejected'},403)
            url = urlsplit(self.path)
            if url.path == '/api/sync':
                research.ensure(previous_trade_day(),force=True)
                return self.send({'accepted':True},202)
            if url.path == '/api/refresh':
                try:
                    day = checked_date(parse_qs(url.query).get('date',[''])[0])
                    if day not in trade_days(previous_trade_day()):
                        raise ValueError(f'请选择最近{WINDOW}个交易日范围内的日期')
                except ValueError as exc:
                    return self.send({'error':str(exc)},400)
                store.ensure(day, force=True)
                return self.send({'accepted':True},202)
            return self.send({'error':'not found'},404)

        def log_message(self, *args):
            pass
    return Handler


def main():
    store = Store()
    research = ResearchStore()
    server = ThreadingHTTPServer(('127.0.0.1',PORT),handler(store,research))
    server.daemon_threads = True
    stop = threading.Event()
    def poll():
        last_refresh = None
        while not stop.is_set():
            try:
                day = previous_trade_day()
                # 初次启动、跨日以及每半小时复核一次来源；缓存保留真实获取时间。
                slot = (day, now().hour, now().minute//30)
                if slot != last_refresh:
                    store.ensure(day,force=True)
                    research.ensure(day)
                    last_refresh = slot
            except ValueError as exc:
                print(str(exc),flush=True)
            stop.wait(60)
    threading.Thread(target=poll,daemon=True).start()
    print(f'http://127.0.0.1:{PORT}/',flush=True)
    try:
        server.serve_forever()
    finally:
        stop.set()
        server.server_close()


if __name__ == '__main__':
    main()
