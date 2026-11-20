"""隐藏后台窗口，复用已运行服务。"""
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
import argparse
import json
import socket
import subprocess
import sys
import time
import webbrowser

ROOT = Path(__file__).resolve().parents[2]
URL = 'http://127.0.0.1:8767/'


def healthy():
    try:
        with build_opener(ProxyHandler({})).open(URL+'api/health',timeout=1) as r:
            return json.loads(r.read()).get('app') == 'lhb-review-local-v1'
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-browser',action='store_true')
    args = parser.parse_args()
    if not healthy():
        with socket.socket() as sock:
            if sock.connect_ex(('127.0.0.1',8767)) == 0:
                raise SystemExit('8767端口已被其他程序占用，请先检查；不会终止其他程序。')
        cache = ROOT/'workspace/cache'
        cache.mkdir(parents=True,exist_ok=True)
        with (cache/'service.log').open('ab') as log:
            subprocess.Popen([sys.executable,str(Path(__file__).with_name('server.py'))],cwd=ROOT,
                             stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        for _ in range(40):
            if healthy():
                break
            time.sleep(.25)
        else:
            raise SystemExit('服务启动失败，请检查 workspace/cache/service.log')
    if not args.no_browser:
        webbrowser.open(URL)
    print(URL)


if __name__ == '__main__':
    main()
