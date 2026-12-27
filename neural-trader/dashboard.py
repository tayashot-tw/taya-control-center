"""Loopback dashboard with explicit user-operated API verification/start controls."""
import argparse
import json
import hashlib
import hmac
import os
import secrets
import socket
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import time
from urllib.parse import urlsplit,parse_qs
import webbrowser
from decimal import InvalidOperation

from bigone_client import BigONE, decimal, PAIR, PAIRS, ACTIVE_PAIRS, asset
import portfolio as pf
import pearlhash_status
from neural_activity import read_activity
from order_history import recent_orders
from broadcast_view import project as broadcast_project

from app_paths import ROOT, RESOURCES, worker_command
WEB = RESOURCES/'dashboard'
CACHE = {'time':0,'ticker':None,'candles':[],'daily':[],'daily_date':None,'daily_error':None,
         'm15':[],'m15_slot':None,'m15_error':None,'h1':[],'h1_slot':None,'h1_error':None,'error':None}
KAS_CACHE=dict(CACHE)
CACHE_LOCK = threading.Lock()
CONTROL_LOCK = threading.Lock()
CSRF = secrets.token_urlsafe(32)
VERIFIED = {}
CHILD = None
API_VERSION = 11


class LoopbackServer(ThreadingHTTPServer):
    # Allow restart during Windows TIME_WAIT, but protect the listener with an OS lock.
    allow_reuse_address = True
    _instance_lock = None

    def server_bind(self):
        if self.server_address[1]:
            try:
                with socket.create_connection(self.server_address,timeout=.5):
                    occupied=True
            except OSError:
                occupied=False
            if occupied:
                raise OSError('Dashboard port already has an active listener')
        super().server_bind()
        from trade_runner import Lock
        directory=ROOT/'runs'
        directory.mkdir(parents=True,exist_ok=True)
        self._instance_lock=Lock(directory/f'dashboard-{self.server_address[1]}.lock')
        try:
            self._instance_lock.__enter__()
        except (OSError,RuntimeError):
            self._instance_lock=None
            raise OSError('Dashboard instance is already running') from None

    def server_close(self):
        try:
            super().server_close()
        finally:
            if self._instance_lock:
                self._instance_lock.__exit__(None,None,None)
                self._instance_lock=None


def credentials(body):
    key,secret = body.get('key'),body.get('secret')
    if not isinstance(key,str) or not isinstance(secret,str):
        raise ValueError('請輸入 API Key 與 Secret')
    key,secret = key.strip(),secret.strip()
    if not key or not secret or len(key)>2048 or len(secret)>4096:
        raise ValueError('API Key／Secret 空白或長度不正確')
    if any(c in key+secret for c in '\r\n\0'):
        raise ValueError('金鑰含換行字元，請重新貼上純 Key／Secret')
    return key,secret


def credential_digest(key,secret):
    return hashlib.sha256((key+'\0'+secret).encode()).hexdigest()


def verify_connection(key,secret):
    """Authenticated GETs only. Does not create a ledger or a trade."""
    from trade_runner import PAIR,TERMINAL,open_orders
    client = BigONE(key,secret)
    account = client.balances()
    orders = open_orders(client)
    state = read_json(ROOT/'runs/bigone-dual-live/state.json')
    import capital
    request=capital.load_request(ROOT/'runs/bigone-dual-live')
    if not state:
        request=capital.initial_request(ROOT/'runs/bigone-dual-live',hashlib.sha256(key.encode()).hexdigest(),account,request)
    funding_pending=request and not capital.applied(state,request)
    issues = []
    if any(o.get('state') not in TERMINAL for o in orders):
        issues.append('帳戶有未完成訂單，請先自行核對')
    if any(a['free'] != a['total'] for a in account.values()):
        issues.append('帳戶有鎖定資金')
    if state:
        if state.get('pair')!=PAIR:issues.append('帳本幣別錯誤')
        if state.get('pending') or state.get('conversion_pending'):
            issues.append('本機有 pending 訂單，需先核對，不能重新啟動')
        if state.get('halt_reason') and not (funding_pending and state['halt_reason'] in ('capital_exhausted','exchange_assets_zero','below_minimum_order_value')):
            issues.append('此帳本已停止：'+str(state['halt_reason']))
        if state['key_fingerprint'] != hashlib.sha256(key.encode()).hexdigest():
            issues.append('API Key 與既有帳本不符')
        if not funding_pending:
            try:capital.outside_credit(state,account)
            except ValueError as exc:issues.append(str(exc))
    elif account['PAXG']['total']==0 and account['USDT']['total']==0 and account.get('PEARL',{}).get('free',0)==0:
        issues.append('尚無可分配策略資金，停止，不能啟動交易')
    elif not request:
        issues.append('首次啟動請先在程式手動登記 USDT 策略本金')
    if funding_pending:
        try:capital.validate_allocation(state,request,account)
        except ValueError as exc:issues.append(str(exc))
    allocated=decimal(state['cash']) if state else decimal(0)
    if funding_pending:
        allocated+=decimal(request['USDT'])
    unallocated=max(decimal(0),account['USDT']['free']-allocated)
    return {'authenticated':True,'allocated_usdt':str(allocated),'unallocated_usdt':str(unallocated),'ready':not issues,'issues':issues,
            'paxg':str(account['PAXG']['free']),'usdt':str(account['USDT']['free']),
            'note':('首次承接 '+request['carried_usdt']+' USDT。' if request and request.get('carried_usdt') else '')+
                   ('已核對換匯追加 '+request['sale_usdt']+' USDT。' if request and request.get('sale_usdt') else '')+
                   '策略 USDT '+str(allocated)+'，未分配 '+str(unallocated)+' USDT（要投入請至策略資金／追加登記）。'+
                   '可用 '+str(account.get('PEARL',{}).get('free',0))+' PEARL，實盤達最低單額後換入。'}


def start_live(key,secret):
    """Called ONLY by the user's CSRF-protected Start action. Never used in smoke tests."""
    global CHILD
    digest = credential_digest(key,secret)
    if VERIFIED.get(digest,0) < time.time():
        raise ValueError('請先驗證 API；驗證結果有效 3 分鐘，修改金鑰後需重新驗證')
    directory = ROOT/'runs/bigone-dual-live'
    directory.mkdir(parents=True,exist_ok=True)
    if CHILD and CHILD.poll() is None:
        raise ValueError('已有 UI 啟動的實盤程序，請勿重複啟動')
    from trade_runner import Lock
    # Verify the same OS lock used by console launchers. The child locks it again.
    with Lock(directory/'runner.lock'):
        state = read_json(directory/'state.json')
        import capital
        request=capital.load_request(directory)
        resumable=state and state.get('halt_reason') in ('capital_exhausted','exchange_assets_zero','below_minimum_order_value') and request and not capital.applied(state,request)
        if state and (state.get('pending') or state.get('conversion_pending') or (state.get('halt_reason') and not resumable)):
            raise ValueError('帳本有待核對委託或已停止，不能啟動')
        if (directory/'STOP').exists():
            (directory/'STOP').unlink()  # Explicit user Start resumes their prior STOP.
        from trade_runner import heartbeat
        heartbeat(directory,'starting','使用者已按下 UI 啟動，等待子程序檢查')
    # Keys are sent over a pipe, not argv, environment variables, URLs, or files.
    with (directory/'console.log').open('ab',buffering=0) as output:
        CHILD = subprocess.Popen(worker_command('trade','--live','--credentials-stdin'),cwd=str(ROOT),stdin=subprocess.PIPE,
            stdout=output,stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    try:
        CHILD.stdin.write((json.dumps({'key':key,'secret':secret})+'\n').encode('utf-8'))
        CHILD.stdin.close()
    except OSError:
        raise RuntimeError('無法傳遞本機憑證，請查看執行狀態') from None
    VERIFIED.pop(digest,None)
    return {'ok':True,'message':'已由你的操作啟動；請查看實盤狀態。啟動檢查通過後可能自動送單。'}


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):
        return None


def events(path):
    try:
        with path.open('rb') as f:
            f.seek(0,2)
            f.seek(max(0,f.tell()-384000))
            lines = f.read().decode('utf-8',errors='replace').splitlines()
        result = []
        for line in lines[-250:]:
            try:
                event = json.loads(line)
                result.append({k:event.get(k) for k in ('time','candle','decision','order',
                    'base','cash','equity_usdt','execution_note','policy')})
            except ValueError:
                continue
        return result
    except OSError:
        return []


def refresh_market(pair=PAIR):
    client = BigONE()
    cache=CACHE if pair==PAIR else KAS_CACHE
    while True:
        try:
            bid,ask = client.ticker(pair)
            candles = client.candles(pair=pair)
            with CACHE_LOCK:
                cache.update(time=time.time(),ticker={'pair':pair,'bid':str(bid),'ask':str(ask)},
                             candles=candles,error=None)
            from datetime import datetime,timezone
            for key,period,seconds in (('m15','MIN15',900),('h1','HOUR1',3600)):
                slot=int(client.exchange_time())//seconds
                if cache[key+'_slot']!=slot:
                    try:
                        bars=client.candles(period,pair)
                        with CACHE_LOCK:
                            cache.update({key:bars,key+'_slot':slot,key+'_error':None})
                    except Exception as exc:
                        with CACHE_LOCK:
                            cache[key+'_error']=str(exc)
            day=datetime.fromtimestamp(client.exchange_time(),timezone.utc).date().isoformat()
            if cache['daily_date']!=day:
                try:
                    daily=client.candles('DAY1',pair)
                    with CACHE_LOCK:
                        cache.update(daily=daily,daily_date=day,daily_error=None)
                except Exception as exc:
                    with CACHE_LOCK:
                        cache['daily_error']=str(exc)
        except Exception as exc:
            with CACHE_LOCK:
                cache['error'] = str(exc)
        time.sleep(10)


def pending_summary(intent):
    """Only this intent may supply the fill, timestamps and identity check."""
    if not intent:
        return None
    payload=intent.get('payload') or {}
    result={k:payload.get(k) for k in ('side','price','amount','asset_pair_name')}
    result.update({k:intent.get(k) for k in ('created','last_state','last_checked')})
    result['identity_verified']=False
    try:
        amount,price=decimal(payload['amount']),decimal(payload['price'])
        if amount<=0 or price<=0 or payload.get('side') not in ('ASK','BID'):
            raise ValueError()
        result['original_quote_usdt']=format(amount*price,'f')
        if intent.get('filled_amount') is None or intent.get('remaining_amount') is None:
            return result
        filled,remaining=decimal(intent['filled_amount']),decimal(intent['remaining_amount'])
        if not 0<=filled<=amount or remaining!=amount-filled:
            raise ValueError()
        result.update(filled_amount=format(filled,'f'),remaining_amount=format(remaining,'f'),
                      remaining_quote_usdt=format(remaining*price,'f'),
                      identity_verified=bool(intent.get('identity_verified') is True and intent.get('exchange_id')
                                             and intent.get('last_state')=='PENDING' and intent.get('last_checked')
                                             and remaining>0))
    except (KeyError,InvalidOperation,ValueError,TypeError):
        return {'identity_verified':False,'invalid':True}
    return result


def dual_quote(m):
    """Bounded public fields; the existing NAS relay has a 55k character ceiling."""
    ticker=m.get('ticker') or {}
    out=dict(time=m.get('time',0),bid=ticker.get('bid'),ask=ticker.get('ask'),
             unavailable=bool(m.get('error') or not ticker),series={})
    for key in ('candles','m15','h1','daily'):
        bars=(m.get(key) or [])[-40:]
        if not bars or m.get('error' if key=='candles' else key+'_error'):
            continue
        fields=('open','high','low','close') if key=='daily' else ('close',)
        try:
            values=[float(decimal(c[k])) for c in bars for k in fields]
            if min(values)>0:
                out['series'][key]=[bars[-1]['time'],values]
        except (ValueError,KeyError,InvalidOperation,TypeError):
            continue
    return out


def pair_readout(directory,pair,state):
    """Read only the last matching per-market event. Never substitute the focus signal."""
    if not state or state.get('comparison_time') is None:
        return {}
    path=directory/('events-'+asset(pair)+'.jsonl')
    try:
        with path.open('rb') as f:
            f.seek(0,2)
            f.seek(max(0,f.tell()-32768))
            raw=f.read().splitlines()
        if not raw:return {}
        event=json.loads(raw[-1])
        d=event['decision']
        slot=(state.get('last_decision') or {}).get('decision_slot')
        if (event.get('pair')!=pair or event.get('capital_epoch')!=state.get('capital_epoch')
                or event.get('live')!=state.get('live') or slot is None or d.get('decision_slot')!=slot):
            return {}
        summary={k:d[k] for k in ('raw_side','proposed_price','proposed_amount','proposed_quote_usdt',
                  'maker_fee_rate','taker_fee_rate','estimated_entry_fee_usdt','breakeven_exit_price',
                  'left_hz','right_hz','gate_spikes','total_spikes','directional_strength','short_return_pct',
                  'quarter_return_pct','net_room_pct','skipped','decision_slot',
                  'window_gap_ticks','fee_bid_max','reach_bid_min') if k in d and
                  isinstance(d[k],(float,int,str))}
        summary.update(action=d.get('side') if event.get('order') else 'HOLD',
                       submitted=bool(event.get('order')),candle=event.get('candle'))
        return summary
    except (OSError,ValueError,KeyError,AttributeError,TypeError):
        return {}


def snapshot(mode):
    from trade_runner import WORKER_REVISION
    directory = ROOT/'runs'/('bigone-dual-live' if mode=='live' else 'bigone-dual-paper')
    state = read_json(directory/'state.json')
    runtime = read_json(directory/'runtime.json')
    active=list(ACTIVE_PAIRS)
    if state and pf.quantity(state,PAIR)>0 and PAIR not in active:
        active=[PAIR,*active]
    pair=(state or {}).get('focus',active[0])
    if pair not in active:pair=active[0]
    if runtime:
        runtime['detail']=' + '.join(asset(p) for p in active)+' · '+runtime.get('detail','')
    with CACHE_LOCK:
        prices={PAIR:dict(CACHE),'KAS-USDT':dict(KAS_CACHE)}
    market=dict(prices[pair])
    positions={asset(p):str(pf.quantity(state,p)) if state else '0' for p in PAIRS}
    comparison={}
    for p,row in ((state or {}).get('comparison') or {}).items():
        if p in active:
            comparison[p]={k:row.get(k) for k in ('side','spread_pct','cost_pct','move_pct','edge_pct',
                                                    'minimum','reason','eligible','depth_usdt')}
            comparison[p].update(pair_readout(directory,p,state))
    dual={'active_pairs':active,'positions':positions,'rows':comparison,'time':(state or {}).get('comparison_time'),
          'order_history':recent_orders(directory,mode=='live'),
          'quotes':{p:dual_quote(prices[p]) for p in active},
          'interval':(state or {}).get('decision_interval_seconds'),
          'order_pair':(((state or {}).get('pending') or {}).get('payload') or {}).get('asset_pair_name'),
          'note':(state or {}).get('last_execution_note'),'focus':pair}
    if market.get('ticker'):
        market['ticker']={**market['ticker'],'pair':pair,'dual':dual}
    elif state or any(m.get('ticker') for m in prices.values()):
        market['ticker']={'pair':pair,'dual':dual,'unavailable':True}
    # Deliberately omit account-wide balance snapshots, key fingerprints and credentials.
    public_state = None
    if state:
        public_state = {k:state.get(k) for k in ('live','base','cash','initial_equity','last_equity',
            'profit_target_usdt','last_candle','halt_reason','last_decision','last_execution_note',
            'daily_orders','exit_requested','trading_fees','stop_policy','decision_interval_seconds','capital_basis_usdt','capital_epoch')}
        public_state.update(base=positions[asset(pair)],positions=positions,comparison=comparison,focus=pair)
        public_state['pending'] = bool(state.get('pending'))
        public_state['conversion_pending']=bool(state.get('conversion_pending'))
        public_state['last_conversion']=state.get('last_conversion')
        if runtime and mode=='live':
            if public_state['conversion_pending']:
                runtime['detail']+=' · PEARL 換匯待核對，禁止下新單'
            elif state.get('last_conversion'):
                c=state['last_conversion']
                runtime['detail']+=f" · 最近換匯 {c['sold_pearl']} PEARL → {c['net_usdt']} USDT"
            else:
                runtime['detail']+=' · PEARL 達最低單額後自動換入 USDT'
        public_state['pending_order']=pending_summary(state.get('pending'))
        public_state['last_order'] = {k:state.get('last_order',{}).get(k)
                                     for k in ('state','filled_amount')}
        bids={p:m['ticker']['bid'] for p,m in prices.items() if m.get('ticker') and not m.get('error')
              and (not m.get('time') or time.time()-m['time']<=45)}
        if state.get('halt_reason')!='exchange_assets_zero' and all(p in bids for p in pf.held(state)):
            equity=pf.value(state,bids)
            initial = decimal(state.get('capital_basis_usdt',state['initial_equity']))
            public_state.update(estimated_equity=str(equity),estimated_pnl=str(equity-initial),
                                estimated_return_pct=str((equity/initial-1)*100) if initial else '0')
    manifest = read_json(ROOT/'data/malecns/manifest.json')
    return {'pair':pair,'dual':dual,'api_version':API_VERSION,'dashboard_revision':WORKER_REVISION,
            'server_time':time.time(),'mode':mode,'state':public_state,'runtime':runtime,
            'stop_requested':(directory/'STOP').exists(), 'market':market,'mining':pearlhash_status.snapshot(),
            'events':events(directory/'events.jsonl'),'exits':events(directory/'exits.jsonl'),
            'neural_activity':read_activity(directory),
            'brain':{'prepared':bool(manifest),'neurons':manifest.get('neurons') if manifest else None,
                     'connections':manifest.get('edges') if manifest else None}}


class Handler(BaseHTTPRequestHandler):
    def reply(self,status,value):
        data=json.dumps(value,ensure_ascii=False,allow_nan=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        port=self.server.server_port
        host=self.headers.get('Host','').lower()
        if (host not in (f'127.0.0.1:{port}',f'localhost:{port}') or
            self.headers.get('Origin') != 'http://'+host or
            not hmac.compare_digest(self.headers.get('X-CSRF-Token',''),CSRF)):
            self.reply(403,{'error':'本機來源或驗證碼不符，請重新整理頁面'})
            return
        if self.headers.get('Content-Type','').split(';')[0] != 'application/json':
            self.reply(415,{'error':'只接受 JSON 請求'})
            return
        if self.path not in ('/api/verify','/api/start','/api/stop','/api/capital','/api/prepare'):
            self.reply(404,{'error':'不存在的操作'})
            return
        needs_lock=self.path!='/api/stop'
        if needs_lock and not CONTROL_LOCK.acquire(blocking=False):
            self.reply(409,{'error':'另一項操作尚未完成，請稍後再試'})
            return
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=16384:
                raise ValueError('請求大小不正確')
            body=json.loads(self.rfile.read(size))
            if not isinstance(body,dict):
                raise ValueError('無效資料格式')
            if self.path=='/api/capital':
                import capital
                from trade_runner import Lock
                directory=ROOT/'runs/bigone-dual-live'
                directory.mkdir(parents=True,exist_ok=True)
                with Lock(directory/'runner.lock'):
                    state=read_json(directory/'state.json')
                    if state and (state.get('pending') or state.get('conversion_pending')):raise ValueError('請先停止實盤並核對掛單，再登記追加資金')
                    if body.get('cancel') is True:
                        path=directory/'capital-request.json'
                        if path.exists():path.unlink()
                        result={'ok':True,'message':'已取消待核對資金登記；已入帳的資金不受影響'}
                    else:
                        request=capital.submit(directory,body,state)
                        result={'ok':True,'message':'資金數量已登記；重新驗證 API 後，於你下次啟動時核對並入帳。未送單。','request':request}
                    VERIFIED.clear()
            elif self.path=='/api/stop':
                directory=ROOT/'runs/bigone-dual-live'
                directory.mkdir(parents=True,exist_ok=True)
                (directory/'STOP').touch()
                result={'ok':True,'message':'已要求停止；交易程序會嘗試撤銷已追蹤掛單。持倉保留，狀態不明的委託仍須核對。'}
            else:
                key,secret=credentials(body)
                if self.path=='/api/prepare':
                    import spot_preparation
                    VERIFIED.clear()
                    if CHILD and CHILD.poll() is None:
                        raise ValueError('交易程序尚未停止')
                    result=spot_preparation.handle(ROOT/'runs/bigone-dual-live',key,secret,body)
                elif self.path=='/api/verify':
                    result=verify_connection(key,secret)
                    if result['ready']:
                        VERIFIED[credential_digest(key,secret)]=time.time()+180
                else:
                    if body.get('confirm_live') is not True:
                        raise ValueError('請勾選實盤啟動確認')
                    result=start_live(key,secret)
            self.reply(200,result)
        except (ValueError,RuntimeError) as exc:
            self.reply(400,{'error':str(exc)})
        except Exception:
            # Do not echo HTTP bodies, request payloads, or any credentials.
            self.reply(502,{'error':'API 連線或本機啟動失敗；請檢查網路與執行狀態'})
        finally:
            if needs_lock:
                CONTROL_LOCK.release()

    def do_GET(self):
        port = self.server.server_port
        if self.headers.get('Host','').lower() not in (f'127.0.0.1:{port}',f'localhost:{port}'):
            self.send_error(403)
            return
        url = urlsplit(self.path)
        if url.path=='/api/broadcast':
            mode=parse_qs(url.query).get('mode',['live'])[0]
            if mode not in ('paper','live'):
                self.send_error(400)
                return
            self.reply(200,broadcast_project(snapshot(mode)))
            return
        if url.path=='/api/neural':
            mode=parse_qs(url.query).get('mode',['paper'])[0]
            if mode not in ('paper','live'):
                self.send_error(400)
                return
            directory=ROOT/'runs'/('bigone-dual-live' if mode=='live' else 'bigone-dual-paper')
            self.reply(200,{'mode':mode,'neural_activity':read_activity(directory)})
            return
        if url.path=='/api/session':
            self.reply(200,{'csrf':CSRF,'api_version':API_VERSION})
            return
        if url.path == '/api/status':
            mode = parse_qs(url.query).get('mode',['paper'])[0]
            if mode not in ('paper','live'):
                self.send_error(400)
                return
            try:
                data = json.dumps(snapshot(mode),ensure_ascii=False,allow_nan=False).encode('utf-8')
            except Exception:
                self.send_error(503,'Status temporarily unavailable')
                return
            content_type = 'application/json; charset=utf-8'
        else:
            files = {'/':('index.html','text/html; charset=utf-8'),
                     '/broadcast':('broadcast.html','text/html; charset=utf-8'),
                     '/broadcast.js':('broadcast.js','text/javascript; charset=utf-8'),
                     '/broadcast.css':('broadcast.css','text/css; charset=utf-8'),
                     '/neural-activity.js':('neural-activity.js','text/javascript; charset=utf-8'),
                     '/app.js':('app.js','text/javascript; charset=utf-8'),
                     '/style.css':('style.css','text/css; charset=utf-8')}
            if url.path not in files:
                self.send_error(404)
                return
            name,content_type = files[url.path]
            data = (WEB/name).read_bytes()
        self.send_response(200)
        self.send_header('Content-Type',content_type)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self,*unused):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--port',type=int,default=8765)
    args = parser.parse_args()
    url = f'http://127.0.0.1:{args.port}'
    try:
        server = LoopbackServer(('127.0.0.1',args.port),Handler)
    except OSError:
        from urllib.request import urlopen
        # Reopening the launcher reuses an existing dashboard, never another service.
        try:
            with urlopen(url+'/api/session',timeout=3) as response:
                existing = json.load(response)
        except Exception:
            raise RuntimeError('此埠已有舊版儀表板或其他服務；請先關閉舊版儀表板，再重新開啟。') from None
        if existing.get('api_version')!=API_VERSION:
            raise RuntimeError('儀表板版本不一致；請先關閉舊版，再重新開啟。')
        print('儀表板已運行：'+url,flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        return
    for pair in ACTIVE_PAIRS:
        threading.Thread(target=refresh_market,args=(pair,),daemon=True).start()
    threading.Thread(target=pearlhash_status.refresh_loop,daemon=True).start()
    print('本機交易控制台：'+url,flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
