"""Minimal BigONE spot client. No withdrawal/transfer methods, no automatic retries."""
import base64
import hashlib
import hmac
import json
import os
import threading
import time
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_UP
from urllib.error import HTTPError, URLError
import ssl
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from neural_policy import inventory_mode
from decision_context import remaining,DecisionDeadlineExceeded

D = Decimal
PAIR = 'PAXG-USDT'
SOURCE_PAIR = 'PEARL-USDT'
PAIRS = (PAIR,'KAS-USDT')
ACTIVE_PAIRS = ('KAS-USDT',)


def asset(pair):
    if pair not in PAIRS:
        raise ValueError('不支援的神經交易對')
    return pair.split('-')[0]


class TransientNetworkError(RuntimeError):
    """Transport outcome may be unknown; never replay a create request."""


class MarketDataUnavailable(RuntimeError):
    """Incomplete public data. Never use this for an order or private response."""


def quote_levels(data, pair, *, depth=False):
    label = '深度' if depth else '買賣報價'
    if isinstance(data, dict) and data.get('asset_pair_name',pair) != pair:
        raise ValueError('報價市場不一致')
    try:
        if depth:
            bid, ask = data['bids'][0], data['asks'][0]
        else:
            bid, ask = data['bid'], data['ask']
        b, a = decimal(bid['price']), decimal(ask['price'])
        if b <= 0 or a < b:
            raise ValueError
        if not depth:
            return b, a
        qb, qa = decimal(bid['quantity']), decimal(ask['quantity'])
        if min(qb, qa) <= 0:
            raise ValueError
        return b, a, min(b*qb, a*qa)
    except (TypeError, KeyError, IndexError, InvalidOperation, ValueError):
        raise MarketDataUnavailable(f'{pair} {label}缺漏或無效') from None


class MarketClockUnavailable(RuntimeError):
    """Skip the current signal when the exchange's close boundary is uncertain."""


def decimal(value):
    result = D(str(value))
    if not result.is_finite():
        raise ValueError('Nonfinite monetary value')
    return result


def floor(value, scale):
    return decimal(value).quantize(D(1).scaleb(-int(scale)), rounding=ROUND_DOWN)


class BigONE:
    def __init__(self, key=None, secret=None):
        self.key, self.secret = key, secret
        self.retry_reads = False
        self.on_network = None
        self.read_checkpoint = None
        self.retry_detail = ''
        self.retry_wait = time.sleep
        self.deadline = None
        self._exchange_anchor = None
        self._closed_bars = {}

    def token(self):
        if not self.key or not self.secret:
            raise RuntimeError('缺少本機 API Key / Secret')
        def encode(value):
            return base64.urlsafe_b64encode(value).rstrip(b'=')
        header = encode(b'{"alg":"HS256","typ":"JWT"}')
        payload = encode(json.dumps({'type':'OpenAPIV2', 'sub':self.key,
                         'nonce':str(time.time_ns())}, separators=(',',':')).encode())
        message = header + b'.' + payload
        return (message + b'.' + encode(hmac.new(self.secret.encode(), message, hashlib.sha256).digest())).decode()

    def request(self, path, method='GET', payload=None, private=False, query=None):
        failures = 0
        check = self.read_checkpoint if method == 'GET' else None
        while True:
            if check:
                check(path)
            remaining(self.deadline)
            try:
                result = self._request_once(path, method, payload, private, query)
                if check:
                    check(path)
                    remaining(self.deadline)
                if failures and self.on_network:
                    self.on_network('recovered', failures)
                return result
            except TransientNetworkError as exc:
                if method != 'GET' or not self.retry_reads:
                    raise
                failures += 1
                delay = min(30,2**min(failures,5))
                if self.deadline is not None:
                    delay=min(delay,remaining(self.deadline))
                if check:
                    check(path)
                task={'/ping':'校時','/viewer/accounts':'餘額','/viewer/order':'委託核對',
                      '/viewer/orders':'掛單','/viewer/trading_fees':'手續費','/asset_pairs':'交易規格'}.get(path)
                if not task:
                    task=next((p+' 行情' for p in (*PAIRS,SOURCE_PAIR) if path.startswith('/asset_pairs/'+p+'/')),'讀取')
                self.retry_detail=f'{task} {getattr(exc,"category","連線異常")}，{delay:.1f} 秒後重試'
                if self.on_network:
                    self.on_network('waiting', failures)
                while delay>0:
                    step=min(.25,delay) if check else delay
                    self.retry_wait(step)
                    delay-=step
                    if check:
                        check(path)
                        remaining(self.deadline)

    def _read_json(self, request, path, method):
        # A socket timeout may apply separately to every DNS address. Only GET
        # can be abandoned on an explicit stop. All mutations stay synchronous.
        timeout=min(3 if path=='/ping' else 4 if method=='GET' else 20,remaining(self.deadline))
        def read():
            with urlopen(request,timeout=timeout) as response:
                return json.load(response)
        if method!='GET' or not self.read_checkpoint:
            return read()
        finished=threading.Event()
        outcome=[]
        def fetch():
            try:
                outcome.append((True,read()))
            except BaseException as exc:
                outcome.append((False,exc))
            finally:
                finished.set()
        threading.Thread(target=fetch,name='BigONE-GET',daemon=True).start()
        while not finished.wait(.25):
            self.read_checkpoint(path)
        ok,value=outcome[0]
        if not ok:
            raise value
        return value

    def _request_once(self, path, method='GET', payload=None, private=False, query=None):
        url = 'https://api.big.one/api/v3' + path
        if query:
            url += '?' + urlencode(query)
        headers = {'User-Agent':'MaleCNS-GPU-Research/1.0', 'Content-Type':'application/json'}
        if path == '/ping':
            headers['Cache-Control'] = 'no-cache'
        if private:
            headers['Authorization'] = 'Bearer ' + self.token()
        request = Request(url, data=json.dumps(payload).encode() if payload is not None else None,
                          headers=headers, method=method)
        try:
            result = self._read_json(request,path,method)
        except (json.JSONDecodeError, UnicodeDecodeError):
            if method == 'GET' and not private and path.startswith('/asset_pairs/'):
                raise MarketDataUnavailable('公開行情格式異常') from None
            raise
        except HTTPError as exc:
            if exc.code in (408, 429, 500, 502, 503, 504):
                exc.close()
                error=TransientNetworkError('BigONE 暫時無法回應，等待恢復連線')
                error.category=f'HTTP {exc.code}'
                raise error from None
            try:
                body = json.loads(exc.read(16384))
                code = int(body.get('code',0))
            except (ValueError,TypeError,AttributeError):
                code = 0
            explanations = {
                40004:'缺少或無效的認證，請檢查 API Key 與 Secret 是否成對',
                40106:'JWT 驗證失敗，請檢查 Key／Secret 與電腦系統時間',
                40107:'認證標頭格式不符',
                10403:'權限不足或 IP 不在白名單',
                10013:'查詢的資源不存在',
            }
            detail = explanations.get(code,
                '身分驗證失敗，請檢查 Key／Secret、系統時間及 IP 限制' if exc.code==401
                else '請檢查 API 權限、參數與交易所狀態')
            raise RuntimeError(f'BigONE HTTP {exc.code} / code {code}：{detail}') from None
        except DecisionDeadlineExceeded:
            raise
        except (URLError, TimeoutError, ConnectionError) as exc:
            reason = getattr(exc, 'reason', exc)
            if isinstance(reason, ssl.SSLError):
                raise RuntimeError('BigONE TLS 憑證或安全連線驗證失敗，停止並請檢查系統時間與網路') from None
            error=TransientNetworkError('BigONE 網路中斷，尚未確認請求結果')
            error.category='逾時' if isinstance(reason,TimeoutError) else '連線異常'
            raise error from None
        if (method == 'GET' and not private and path.startswith('/asset_pairs/')
                and (result is None or (isinstance(result,dict) and result.get('code') == 0 and result.get('data') is None))):
            raise MarketDataUnavailable('公開行情為空')
        if not isinstance(result, dict) or result.get('code') != 0 or 'data' not in result:
            raise RuntimeError(f'BigONE API error code={result.get("code") if isinstance(result,dict) else "schema"}')
        return result['data']

    def rules(self,pair=PAIR):
        return self.rules_for((pair,))[pair]

    def rules_for(self,pairs):
        data = self.request('/asset_pairs')
        if not isinstance(data,list) or not data:
            raise MarketDataUnavailable('交易規格暫時無法讀取')
        result={}
        for pair in pairs:
            rows=[r for r in data if isinstance(r,dict) and r.get('name')==pair]
            if len(rows)!=1:
                raise RuntimeError(f'{pair} 無法唯一核對交易規格')
            result[pair]=dict(rows[0])
        return result

    def trading_fees(self,pair=PAIR):
        return self.fees_for((pair,))[pair]

    def fees_for(self,pairs):
        data=self.request('/viewer/trading_fees',private=True,query={'asset_pair_names':','.join(pairs)})
        result={}
        for pair in pairs:
            rows=[r for r in data if isinstance(r,dict) and r.get('asset_pair_name')==pair] if isinstance(data,list) else []
            if not rows and len(pairs)>1:
                # Never borrow another market's rate when a batch is incomplete.
                result[pair]=self.trading_fees(pair)
                continue
            if len(rows)!=1:
                raise RuntimeError(f'{pair} 無法核對費率')
            result[pair]=self._fees(rows[0])
        return result

    @staticmethod
    def _fees(row):
        fees={key:str(decimal(row[key])) for key in ('maker_fee_rate','taker_fee_rate')}
        if any(not D('-.05')<=decimal(v)<=D('.05') for v in fees.values()):
            raise ValueError('Invalid trading fee rate')
        return {**fees,'fee_source':'BigONE authenticated trading_fees'}

    def ticker(self,pair=PAIR):
        t = self.request(f'/asset_pairs/{pair}/ticker')
        return quote_levels(t, pair)

    def exchange_time(self):
        """Conservative exchange seconds for public market data only.

        Timestamp is nanoseconds at the server. Anchor to receipt (no positive
        RTT adjustment), then advance with the monotonic clock for at most 25s.
        The desktop's wall clock can never make a candle close early.
        """
        remaining(self.deadline)
        start = time.monotonic()
        if self._exchange_anchor is not None:
            seconds, sampled = self._exchange_anchor
            elapsed = start - sampled
            if elapsed < 0:
                self._exchange_anchor = None
                raise MarketClockUnavailable('本機計時器出現倒退，略過本輪行情')
            if elapsed < 25:
                return seconds + elapsed
        try:
            ping = self.request('/ping')
        except DecisionDeadlineExceeded:
            raise
        except (RuntimeError, ValueError, TimeoutError) as exc:
            raise MarketClockUnavailable('BigONE 校時失敗，略過本輪行情') from exc
        received = time.monotonic()
        remaining(self.deadline)
        stamp = ping.get('Timestamp') if isinstance(ping, dict) else None
        if isinstance(stamp, str) and len(stamp) == 19 and stamp.isascii() and stamp.isdigit():
            stamp = int(stamp)
        if type(stamp) is not int or not 10**18 <= stamp < 10**19:
            raise MarketClockUnavailable('BigONE 校時格式異常，略過本輪行情')
        if not 0 <= received - start <= 3:
            raise MarketClockUnavailable('BigONE 校時延遲過高，略過本輪行情')
        # Truncate rather than rounding a near-boundary timestamp into the next bar.
        seconds = (stamp // 1_000_000) / 1000
        if self._exchange_anchor is not None:
            prior, sampled = self._exchange_anchor
            if seconds <= prior or abs((seconds - prior) - (received - sampled)) > 4:
                self._exchange_anchor = None
                raise MarketClockUnavailable('BigONE 校時出現跳動，略過本輪行情')
        self._exchange_anchor = seconds, received
        return seconds

    def candles(self,period='MIN1',pair=PAIR):
        asset(pair)
        intervals={'MIN1':60,'MIN15':900,'HOUR1':3600,'DAY1':86400}
        if period not in intervals:
            raise ValueError('Unsupported candle period')
        duration=intervals[period]
        # A bar that was still open when the GET began may have been returned
        # partially even if the response reached us after the close boundary.
        now = self.exchange_time()
        # Reuse only a completed higher-timeframe series. A fresh exchange
        # clock, the same market and an exact close boundary are mandatory.
        # The minute chart is also used to recheck orders and is never cached.
        key = (pair, period)
        boundary = int(now // duration) * duration
        if duration > 60:
            cached = self._closed_bars.get(key)
            if cached and cached[0] == boundary and 0 <= now - cached[1] < 300:
                return [dict(bar) for bar in cached[2]]
            self._closed_bars.pop(key, None)
        data = self.request(f'/asset_pairs/{pair}/candles', query={'period':period,'limit':150})
        if self.exchange_time() // duration != now // duration:
            raise MarketClockUnavailable(f'{period} 讀取期間跨越收盤時間，略過本輪行情')
        from datetime import datetime
        bars = []
        if not isinstance(data,list) or not data:
            raise MarketDataUnavailable(f'{pair} {period} 無 K 線')
        for c in data:
            if not isinstance(c,dict) or not isinstance(c.get('time'),str):
                raise MarketDataUnavailable(f'{pair} {period} K 線缺漏')
            opened = datetime.fromisoformat(c['time'].replace('Z','+00:00'))
            if opened.tzinfo is None:
                raise RuntimeError('K 線缺少時區，不產生訂單')
            timestamp = opened.timestamp()
            if timestamp + duration <= now:
                if any(c.get(k) is None for k in ('open','high','low','close')):
                    raise MarketDataUnavailable(f'{pair} {period} K 線資料不完整')
                if any(decimal(c[k]) <= 0 for k in ('open','high','low','close')):
                    raise RuntimeError('Invalid candle price')
                bars.append((timestamp,c))
        bars.sort(key=lambda x:x[0])
        if len(bars) < (20 if period=='DAY1' else 50) or now - bars[-1][0] > duration*2+60:
            raise RuntimeError(f'{period} 行情 K 線不足或已過期')
        times = [t for t,_ in bars]
        if any(b-a != duration for a,b in zip(times,times[1:])):
            raise RuntimeError('K 線有缺漏／重複，不產生訂單')
        result = [c for _,c in bars]
        if duration > 60 and times[-1] + duration == boundary:
            self._closed_bars[key] = (boundary, now, [dict(bar) for bar in result])
        return result

    def spot_snapshot(self):
        """Read only. The manually managed asset is never a source of strategy funds."""
        accounts=self.request('/viewer/accounts',private=True)
        result={k:{'free':D(0),'total':D(0)} for k in ('USDT','PEARL',*map(asset,PAIRS))}
        seen=set()
        if not isinstance(accounts,list) or not accounts:
            raise RuntimeError('現貨帳戶回覆為空，停止核對')
        for a in accounts:
            if not isinstance(a,dict):
                raise RuntimeError('現貨帳戶回覆不完整，停止核對')
            symbol=a.get('asset_symbol') or (a.get('asset') or {}).get('symbol')
            if symbol=='BTC':
                continue
            total,locked=decimal(a['balance']),decimal(a['locked_balance'])
            if min(total-locked,locked)<0 or not symbol or symbol in seen:
                raise RuntimeError('現貨餘額資料異常')
            seen.add(symbol)
            if total or symbol in result:
                result[symbol]={'free':total-locked,'total':total}
        return result

    def balances(self):
        # Assets outside this strategy are never counted in equity or order size.
        account=self.spot_snapshot()
        tracked={'PEARL','USDT',*map(asset,PAIRS)}
        if any(v['total']!=v['free'] for k,v in account.items() if k not in tracked):
            raise RuntimeError('其他現貨仍有鎖定資金，請先核對')
        return {k:v for k,v in account.items() if k in tracked}

    def create(self, payload):
        pair = payload.get('asset_pair_name')
        if (pair not in (*PAIRS, SOURCE_PAIR) or payload.get('type') != 'LIMIT'
                or payload.get('side') not in ('BID','ASK')
                or (pair == SOURCE_PAIR and (payload['side'] != 'ASK'
                    or payload.get('immediate_or_cancel') is not True))):
            raise ValueError('僅允許 PAXG、KAS 限價交易及 PEARL 即時限價賣出')
        return self.request('/viewer/orders', 'POST', payload, private=True)

    def lookup(self, client_id):
        return self.request('/viewer/order', private=True, query={'client_order_id':client_id})

    def cancel(self, client_id):
        # Only the ledger owner can re-validate the full intent before a retry.
        return self.request('/viewer/order/cancel','POST', {'client_order_id':client_id}, private=True)


def proposal(side, base, cash, bid, ask, rules, max_order_usdt=D('5'),
             allocation_fraction=None, limit_price=None, post_only=False):
    """Create a rounded candidate; exchange min/max validation is separate."""
    if side not in ('BUY','SELL'):
        return None
    # IOC limit caps execution price; 20 bps tolerance, with 1% fee reserve.
    tick = D(1).scaleb(-int(rules['quote_scale']))
    if limit_price is None:
        price = floor(ask * D('1.002') if side == 'BUY' else bid * D('.998'), rules['quote_scale'])
    else:
        price=decimal(limit_price).quantize(tick,rounding=ROUND_DOWN if side=='BUY' else ROUND_UP)
    price = max(price,tick)
    reserve=fee_reserve(rules)
    available = cash / (price*reserve) if side == 'BUY' else base / reserve
    fraction=D(1) if allocation_fraction is None else decimal(allocation_fraction)
    if not 0<=fraction<=1 and allocation_fraction is not None:
        raise ValueError('神經提議不可超出實際可用資金')
    amount = floor(min(available*fraction, max_order_usdt / price), rules['base_scale'])
    payload={'asset_pair_name':rules.get('name',PAIR),'side':'BID' if side == 'BUY' else 'ASK',
             'type':'LIMIT','price':str(price),'amount':str(amount),'immediate_or_cancel':not post_only}
    if post_only:
        payload['post_only']=True
    return payload


def valid_order(payload,rules):
    if payload is None:
        return None
    amount,price=decimal(payload['amount']),decimal(payload['price'])
    value=amount*price
    maximum = decimal(rules.get('max_quote_value','100000'))
    if (amount <= 0 or value < decimal(rules['min_quote_value']) or value > maximum
            or amount < decimal(rules.get('min_base_amount','0'))
            or ('max_base_amount' in rules and amount > decimal(rules['max_base_amount']))):
        return None
    return payload


def fee_reserve(rules):
    return 1+max(D('.01'),decimal(rules.get('maker_fee_rate','0')),decimal(rules.get('taker_fee_rate','0')))


def affordable_order(payload,base,cash,account,rules):
    """Final lot-rounded clamp to BOTH strategy allocation and exchange FREE balances."""
    price=decimal(payload['price']);reserve=fee_reserve(rules)
    available=(min(decimal(cash),account['USDT']['free'])/(price*reserve)
               if payload['side']=='BID' else min(decimal(base),account[asset(payload.get('asset_pair_name',PAIR))]['free'])/reserve)
    result={**payload,'amount':str(floor(min(decimal(payload['amount']),available),rules['base_scale']))}
    return valid_order(result,rules)


def sizing_bounds(side,base,cash,price,rules):
    """Lot-rounded feasible interval from available funds and exchange rules only."""
    price=decimal(price)
    reserve=fee_reserve(rules)
    available=decimal(cash)/(price*reserve) if side=='BUY' else decimal(base)/reserve
    step=D(1).scaleb(-int(rules['base_scale']))
    minimum=max(step,decimal(rules.get('min_base_amount','0')),
                decimal(rules['min_quote_value'])/price).quantize(step,rounding=ROUND_UP)
    maximum=floor(min(available,decimal(rules['max_quote_value'])/price,
                      decimal(rules['max_base_amount']) if 'max_base_amount' in rules else D('Infinity')),rules['base_scale'])
    return {'feasible':maximum>=minimum,'minimum_amount':str(minimum),
            'maximum_amount':str(maximum),
            'minimum_fraction':str(minimum/available if available else D(1)),
            'maximum_fraction':str(maximum/available if available else D(0))}


def neural_trade_context(base,cash,bid,ask,rules):
    # Conservative prices cover the decoder's entire passive-price range.
    mid=(bid+ask)/2
    buy=max(D(1).scaleb(-int(rules['quote_scale'])),floor(min(bid,mid*D('.995')),rules['quote_scale']))
    return {'minimum_order_usdt':str(rules['min_quote_value']),
            'maximum_order_usdt':str(rules['max_quote_value']),
            'maker_fee_rate':str(rules.get('maker_fee_rate','0')),
            'taker_fee_rate':str(rules.get('taker_fee_rate','0')),
            'fee_source':rules.get('fee_source','not supplied'),
            'round_trip_fee_rate':str(1/(1-max(D(0),decimal(rules.get('maker_fee_rate','0'))))**2-1),
            'BUY':sizing_bounds('BUY',base,cash,buy,rules),
            'SELL':sizing_bounds('SELL',base,cash,ask,rules)}


def plan(side,base,cash,bid,ask,rules,max_order_usdt=D('5'),allocation_fraction=None):
    """Legacy IOC / user-selected profit-exit planner."""
    return valid_order(proposal(side,base,cash,bid,ask,rules,max_order_usdt,allocation_fraction),rules)


def neural_plan(decision,base,cash,bid,ask,rules,*,buy_depth=None):
    """Neural strength maps to both a passive limit price and a partial allocation."""
    side=decision['side']
    mode=inventory_mode(base,cash)
    if mode=='STOP' or (mode=='SELL_OR_HOLD' and side=='BUY'):
        return None,{'proposed_price':None,'proposed_amount':None,'proposed_quote_usdt':None,
                     'balance_veto':mode}
    if side not in ('BUY','SELL'):
        return None,{'proposed_price':None,'proposed_amount':None,'proposed_quote_usdt':None}
    offset=decimal(decision['limit_offset_bps'])/10000
    if not D('0.00005')<=offset<=D('.005'):
        raise ValueError('神經限價距離超出 0.5–50 bps 的讀出範圍')
    mid=(bid+ask)/2
    price=min(bid,mid*(1-offset)) if side=='BUY' else max(ask,mid*(1+offset))
    candidate=proposal(side,base,cash,bid,ask,rules,
        max_order_usdt=decimal(rules['max_quote_value']),
        allocation_fraction=decision['allocation_fraction'],limit_price=price,post_only=True)
    bounds=None
    if decision.get('trade_constraints') is not None:
        # Recompute at the fresh, rounded limit price; stale prices never relax limits.
        bounds=sizing_bounds(side,base,cash,decimal(candidate['price']),rules)
        if bounds['feasible']:
            strength=decimal(decision['sizing_strength'])
            if not D(0)<=strength<=D(1):
                raise ValueError('Invalid neural sizing strength')
            lo,hi=decimal(bounds['minimum_amount']),decimal(bounds['maximum_amount'])
            candidate['amount']=str(floor(lo+(hi-lo)*strength,rules['base_scale']))
    metadata={'proposed_price':candidate['price'],'proposed_amount':candidate['amount'],
              'proposed_quote_usdt':str(decimal(candidate['price'])*decimal(candidate['amount'])),
              'order_style':'NEURAL_POST_ONLY_LIMIT','order_lifetime':'UNTIL_NEXT_DECISION'}
    if bounds is not None:
        metadata.update(sizing_bounds=bounds,minimum_order_usdt=str(rules['min_quote_value']))
        if not bounds['feasible']:
            metadata['minimum_order_veto']='NO_FEASIBLE_PARTIAL_ORDER'
            return None,metadata
    # A shallow book may reduce a buy, never enlarge it. If even the
    # exchange minimum cannot fit, leave the depth veto to portfolio.rank.
    if side=='BUY' and buy_depth is not None:
        fit=floor(decimal(buy_depth)/decimal(candidate['price']),rules['base_scale'])
        if 0<fit<decimal(candidate['amount']) and valid_order({**candidate,'amount':str(fit)},rules):
            metadata.update(before_depth_amount=candidate['amount'],depth_reduced=True,
                            proposed_amount=str(fit),proposed_quote_usdt=str(fit*decimal(candidate['price'])))
            candidate['amount']=str(fit)
    fee=max(D(0),decimal(rules.get('maker_fee_rate','0')))
    value=decimal(candidate['price'])*decimal(candidate['amount'])
    metadata.update(maker_fee_rate=str(rules.get('maker_fee_rate','0')),
                    taker_fee_rate=str(rules.get('taker_fee_rate','0')),
                    fee_source=rules.get('fee_source','not supplied'),
                    estimated_entry_fee_usdt=str(value*fee),
                    estimated_round_trip_fee_usdt=str(value*fee*2),
                    fee_model='received_asset_no_rebate_assumption',
                    breakeven_exit_price=str(decimal(candidate['price'])/(1-fee)**2
                        if side=='BUY' else decimal(candidate['price'])*(1-fee)**2))
    return valid_order(candidate,rules),metadata
