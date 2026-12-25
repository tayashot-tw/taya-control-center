"""Temporary loopback-only dual monitor. No order, credential or settings endpoints."""
import threading
import time
from urllib.parse import urlsplit
from urllib.request import urlopen
import json
import dashboard

PORT=18766

class Monitor(dashboard.Handler):
    def do_POST(self):
        self.send_error(405)

    def do_GET(self):
        if self.headers.get('Host')!=f'127.0.0.1:{PORT}':
            self.send_error(403)
            return
        path=urlsplit(self.path).path
        if path not in ('/','/style.css','/app.js','/api/status','/neural-activity.js','/api/neural'):
            self.send_error(404)
            return
        if path=='/app.js':
            js=(dashboard.WEB/'app.js').read_text('utf8')
            data=(js+"\nselectMode('live');\n").encode()
            self.send_response(200)
            self.send_header('Content-Type','text/javascript; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        super().do_GET()

def run():
    with dashboard.LoopbackServer(('127.0.0.1',PORT),Monitor) as server:
        for pair in dashboard.PAIRS:
            threading.Thread(target=dashboard.refresh_market,args=(pair,),daemon=True).start()
        threading.Thread(target=dashboard.pearlhash_status.refresh_loop,daemon=True).start()
        server.timeout=2
        # The companion runs only until the next dashboard update or logoff.
        next_check=time.monotonic()+60
        while True:
            server.handle_request()
            if time.monotonic()>=next_check:
                next_check=time.monotonic()+60
                try:
                    with urlopen('http://127.0.0.1:8765/api/status?mode=live',timeout=2) as r:
                        if json.load(r).get('dual',{}).get('quotes'):
                            break
                except (OSError,ValueError):
                    pass

if __name__=='__main__':
    run()
