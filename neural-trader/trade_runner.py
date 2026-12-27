"""User-started trading loop. Default paper; never run live as an assistant test."""
import argparse
from contextlib import nullcontext
from bigone_client import SOURCE_PAIR, floor, valid_order
import getpass
import json
import os
import sys
from pathlib import Path
import time
import uuid
from datetime import datetime, timezone
from decimal import InvalidOperation

from bigone_client import BigONE, D, PAIR, decimal, plan, neural_plan, neural_trade_context, TransientNetworkError, affordable_order
from bigone_client import MarketClockUnavailable, MarketDataUnavailable
import entry_quality
import risk_controls
WORKER_REVISION = '2.5.0-r14-kas-only'
from external_markets import ExternalMarkets
from neural_policy import inventory_mode
from reward_signal import reward_signal
import stop_policy
import capital
import fill_memory
import portfolio as pf
from bigone_client import ACTIVE_PAIRS,PAIRS,asset
from strategy_update import StrategyUpdates
from decision_context import DecisionDeadlineExceeded, remaining, recent_execution

from app_paths import ROOT
from safe_storage import atomic_json
LIVE = ROOT / 'runs' / 'bigone-dual-live'
PAPER = ROOT / 'runs' / 'bigone-dual-paper'
PREVIOUS = ROOT/'runs'/'bigone-btc-live'
LEGACY = ROOT / 'runs' / 'bigone-live'
PROFIT_TARGET = D('1000')
DECISION_INTERVAL = 20
SLOT_OFFSET = 2          # Let the new minute bar close before reading it.
MAX_SLOT_LATENESS = 5    # Never catch up a missed start near the next close.
CLOSE_MARGIN = 2         # Extra time for clock/transport uncertainty.
PAPER_FEES = {'maker_fee_rate':'0.002','taker_fee_rate':'0.002',
              'fee_source':'paper assumption 0.2% per side, simulation only'}
TERMINAL = {'FILLED','CANCELLED','CANCELED','REJECTED'}
ACTIVE_DIR = None
STARTED = time.time()


class ReadStopped(Exception):
    """STOP during a read. Distinct from an exchange, clock or deadline error."""


def install_recovery(client,ledger,directory,*,reconcile_only=False):
    stop=directory/'STOP'
    def checkpoint(path):
        if not stop.exists():
            return
        state=ledger.state or {}
        # Unknown writes must still be checked against the exact order and
        # balances. A pending order never requires a fresh price to cancel.
        if state.get('conversion_pending'):
            return
        if state.get('pending') and path in ('/viewer/order','/viewer/accounts'):
            return
        raise ReadStopped()

    def network_status(phase, failures):
        if phase=='waiting':
            state=ledger.state or {}
            pending=state.get('pending') or state.get('conversion_pending')
            task='已要求停止，待連線恢復核對原委託' if stop.exists() and pending else '等待重連'
            detail=f"{task} · 第 {failures} 次 · {client.retry_detail}，不重送委託"
            heartbeat(directory,'network_wait',detail)
            if failures==1 or failures%5==0:
                print(f'[{WORKER_REVISION}] {detail}',flush=True)
        else:
            heartbeat(directory,'reconnecting','連線恢復，重新核對狀態')

    client.retry_reads=True
    client.read_checkpoint=None if reconcile_only else checkpoint
    client.on_network=network_status


def decision_due(state,now=None):
    return (time.time() if now is None else now)-state.get('last_decision_started_at',0)>=DECISION_INTERVAL


def decision_window(state, exchange_now):
    """Return (slot, wait, budget) from BigONE time. No drifting or replaying slots."""
    slot=int(exchange_now//DECISION_INTERVAL)*DECISION_INTERVAL+SLOT_OFFSET
    last=state.get('last_decision_slot')
    # First start after switching from 02/32 to 02/22/42. An old :32
    # slot must not be interpreted as clock rollback or followed by :42.
    if last is not None and state.get('decision_interval_seconds')==30 and last%60==32 and last<=exchange_now<last+20:
        return last+30,last+30-exchange_now,0.
    if last is not None and last>slot:
        raise MarketClockUnavailable('交易所時間早於上次決策時段')
    if last==slot or exchange_now-slot>MAX_SLOT_LATENESS:
        slot+=DECISION_INTERVAL
    wait=max(0.,slot-exchange_now)
    if wait:
        return slot,wait,0.
    # Relative time only from here on. A clock change on the PC cannot extend
    # a signal beyond the close. Submission rechecks this same deadline.
    return slot,0.,min(float(DECISION_INTERVAL),60-exchange_now%60-CLOSE_MARGIN)


def schedule_read(client,state):
    # Limit calibration even when GET retries are enabled. On an unavailable
    # clock, return to STOP, pending reconciliation and balance checks.
    previous=client.deadline
    client.deadline=time.monotonic()+4
    try:
        now=client.exchange_time()
        return now,decision_window(state,now)
    except DecisionDeadlineExceeded as exc:
        raise MarketClockUnavailable('交易所排程校時逾時') from exc
    finally:
        client.deadline=previous


def heartbeat(directory, phase, detail=''):
    try:
        atomic_json(directory/'runtime.json',{'phase':phase,'detail':detail,'time':time.time(),
                    'worker_revision':WORKER_REVISION,'started':STARTED,'pid':os.getpid(),'live':directory==LIVE})
        return True
    except OSError:
        # Telemetry is not the ledger. A brief dashboard/antivirus read lock must not
        # abort reconciliation. Ledger.save still raises and prevents new orders.
        print('警告：執行狀態暫時無法寫入；交易帳本仍須成功保存。',file=sys.stderr,flush=True)
        return False


class Lock:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        self.file = self.path.open('a+b')
        self.file.seek(0)
        if not self.path.stat().st_size:
            self.file.write(b'0')
        self.file.flush()
        self.file.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            raise RuntimeError('已有另一個交易程序執行中') from None
        return self

    def __exit__(self,*unused):
        self.file.close()


class Ledger:
    def __init__(self, directory, live):
        self.path = directory / 'state.json'
        self.live = live
        self.enabled=PAIRS
        self.bids={}
        self.minimums={}
        self.state = json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else None
        if self.state and self.state.get('pair') != PAIR:
            raise RuntimeError('帳本幣別不符，拒絕載入')
        if self.state and self.state['live'] != live:
            raise RuntimeError('混用模擬／實盤狀態')

    def save(self):
        atomic_json(self.path,self.state)

    def initialize(self, bid, account=None, key=None,allocation=None):
        if self.state:
            if key and self.state['key_fingerprint'] != key:
                raise RuntimeError('API Key 與此資金帳本不一致')
            return
        if self.live and not allocation:
            raise RuntimeError('未核對實盤資金')
        selected=capital.validate_allocation(None,allocation,account) if allocation else {'PAXG':D(0),'USDT':D('21')}
        if self.live:
            if any(account[k]['free']<v for k,v in selected.items()):
                raise RuntimeError('登記本金超出交易所可用餘額')
            if any(v['free'] != v['total'] for v in account.values()):
                raise RuntimeError('PAXG/USDT 已有鎖定資金，請自行檢查掛單後重試')
        initial=selected['USDT']+selected['PAXG']*bid
        self.state = {'pair':PAIR,'live':self.live,'base':str(selected['PAXG']),'cash':str(selected['USDT']),
                      'initial_equity':str(initial),'last_equity':str(initial),'capital_basis_usdt':str(initial),
                      'profit_target_usdt':str(PROFIT_TARGET),'pending':None,'last_candle':None,
                      'halt_reason':None,'daily_orders':{},'key_fingerprint':key,
                      'expected_account':totals(account) if account else None}
        if allocation:
            if not initial:
                self.state['waiting_for_source']=True
            self.state['capital_ledger']=[{**allocation,'value_usdt':str(initial),'mark_bid':str(bid),'applied_at':time.time()}]
            self.state['capital_epoch']=1
        self.save()

    def inventory(self,pair=PAIR):
        return pf.quantity(self.state,pair),decimal(self.state['cash'])

    def marks(self,client):
        held=pf.held(self.state)
        primary=PAIR if (PAIR in self.enabled or PAIR in held) else self.enabled[0]
        self.bids={p:pf.confirmed_mark(client,p)[0] for p in held if p!=primary}
        bid,ask=pf.confirmed_mark(client,primary) if primary in held else (client.ticker() if primary==PAIR else client.ticker(primary))
        self.bids[primary]=bid
        return bid,ask

    def stop_reason(self,bid,minimum,pair=PAIR):
        base,cash = self.inventory()
        self.bids[pair]=bid
        equity=pf.value(self.state,self.bids)
        if equity <= 0:
            return 'capital_exhausted'
        policy=stop_policy.load(ROOT/'runs/stop-policy.json')
        self.state['stop_policy']=policy
        peak=max(equity,decimal(self.state.get('peak_equity',self.state['initial_equity'])))
        self.state['peak_equity']=str(peak)
        self.state.setdefault('policy_started_at',time.time())
        result=stop_policy.reason(policy,equity,decimal(self.state.get('capital_basis_usdt',self.state['initial_equity'])),peak,
                                  max(0,time.time()-self.state['policy_started_at'])/60)
        if result:
            return result
        if (policy['below_minimum'] and minimum>0 and
                all(max(cash,pf.quantity(self.state,p)*self.bids.get(p,D(0)))<self.minimums.get(p,minimum)
                    for p in self.enabled)):
            return 'below_minimum_order_value'
        return None


def totals(account):
    return {k:str(v['total']) for k,v in account.items()}


def check_account(state,account,ledger=None):
    try:
        credit=capital.outside_credit(state,account)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    if credit:
        if ledger is None or ledger.state is not state:
            raise RuntimeError('帳本尚未準備好核對額外入帳')
        state['expected_account']=totals(account)
        state['last_unallocated_pearl']={'amount':str(credit),'time':time.time()}
        ledger.save()


def halt_if_empty(ledger,exchange_empty=False):
    if not exchange_empty and (pf.held(ledger.state) or ledger.inventory()[1]>0):
        return False
    reason='exchange_assets_zero' if exchange_empty else 'capital_exhausted'
    ledger.state['halt_reason']=reason
    ledger.save()
    heartbeat(ledger.path.parent,'halted','策略資產皆為 0，停止；不再推論或新增委託')
    return True


def verify_order(payload,order,previous_filled,exchange_id=None,pair=PAIR):
    """Validate the exchange response before acting on it, even after a reconnect."""
    try:
        if (not isinstance(order,dict) or not payload.get('client_order_id')
                or payload.get('asset_pair_name')!=pair or payload.get('side') not in ('BID','ASK')
                or payload.get('type')!='LIMIT' or order.get('type','LIMIT')!='LIMIT'
                or any(order.get(k)!=payload[k] for k in ('asset_pair_name','client_order_id','side'))
                or not order.get('id') or (exchange_id is not None and str(order['id'])!=str(exchange_id))):
            raise ValueError('訂單身分或方向不符')
        amount,price=decimal(payload['amount']),decimal(payload['price'])
        if amount<=0 or price<=0 or decimal(order['price'])!=price or decimal(order['amount'])!=amount:
            raise ValueError('價格或數量不符')
        filled=decimal(order['filled_amount'])
        if (order['state'] not in TERMINAL and order['state']!='PENDING'
                or not 0<=previous_filled<=filled<=amount
                or (order['state']=='FILLED' and filled!=amount)
                or (order['state']=='PENDING' and filled==amount)):
            raise ValueError('成交量或狀態異常')
        return filled
    except (KeyError,TypeError,ValueError,InvalidOperation) as exc:
        raise RuntimeError('BigONE 訂單身分、方向、限價、數量或狀態核對失敗，保留原紀錄並停止操作') from exc


def open_orders(client):
    return [row for pair in (*PAIRS,SOURCE_PAIR)
            for row in client.request('/viewer/orders',private=True,
                query={'asset_pair_name':pair,'state':'PENDING','limit':200})]


def settle_conversion(client,ledger):
    """Only read the persisted IOC. Credit its actual net proceeds exactly once."""
    state=ledger.state
    intent=state.get('conversion_pending')
    if not intent:
        return False
    payload,before=intent['payload'],intent['before']
    if (not ledger.live or state['pending'] or payload['side']!='ASK'
            or payload.get('immediate_or_cancel') is not True or before!=state['expected_account']):
        raise RuntimeError('PEARL 換匯紀錄異常')
    cid=payload['client_order_id']
    previous=D(0)
    exchange_id=None
    terminal=None
    for attempt in range(6):
        if attempt:
            time.sleep(1)
        order=client.lookup(cid)
        filled=verify_order(payload,order,previous,exchange_id,pair=SOURCE_PAIR)
        exchange_id=order['id']
        if terminal and (order['state']!=terminal or previous!=filled):
            raise RuntimeError('換匯成交紀錄變動，暫停待核對')
        previous=filled
        if order['state'] not in TERMINAL:
            continue
        terminal=order['state']
        account=client.balances()
        capital.verify_other_assets(before,account)
        if (any(x['free']!=x['total'] for x in account.values())
                or account['PAXG']['total']!=decimal(before['PAXG'])
                or decimal(before['PEARL'])-account['PEARL']['total']!=filled):
            continue
        net=account['USDT']['total']-decimal(before['USDT'])
        if filled:
            average=decimal(order['avg_deal_price'])
            expected=filled*average*(1-decimal(intent['fee']))
            tolerance=D('0.00000001')*(1+filled)
            if average<decimal(payload['price']) or net<=0 or abs(net-expected)>tolerance:
                continue
        elif net!=0:
            continue
        updated=dict(state,conversion_pending=None)
        if net:
            credit={'id':cid,'source':SOURCE_PAIR,'USDT':str(net),'PAXG':'0',
                    'sold_pearl':str(filled),'created':intent['created']}
            # PEARL was external capital. Its verified debit is not a PAXG withdrawal.
            updated['expected_account']={**before,'PEARL':str(account['PEARL']['total'])}
            updated=capital.apply(updated,credit,account,decimal(intent['paxg_bid']))
        if net:
            updated.pop('waiting_for_source',None)
        updated['last_conversion']={'time':time.time(),'sold_pearl':str(filled),'net_usdt':str(net),
                                    'status':terminal}
        ledger.state=updated
        ledger.save()
        return True
    raise RuntimeError('PEARL 換匯尚未核對完成，禁止重送及 PAXG 下單')


def convert_pearl(client,ledger,account):
    state=ledger.state
    stop=ledger.path.parent/'STOP'
    if (not ledger.live or state['pending'] or state.get('conversion_pending') or stop.exists()
            or state.get('halt_reason') or state.get('exit_requested')
            or any(x['total']!=x['free'] for x in account.values())):
        return False
    rules=client.rules(SOURCE_PAIR)
    if rules['name']!=SOURCE_PAIR:
        raise RuntimeError('換匯市場錯誤')
    bid,ask=client.ticker(SOURCE_PAIR)
    if bid*account['PEARL']['free']<decimal(rules['min_quote_value']):
        return False
    fee=client.trading_fees(SOURCE_PAIR)['taker_fee_rate']
    account=client.balances()
    check_account(state,account,ledger)
    if any(x['total']!=x['free'] for x in account.values()):
        return False
    paxg_bid,_=ledger.marks(client)
    if (pf.held(state) or ledger.inventory()[1]) and ledger.stop_reason(paxg_bid,D(0)):
        return False
    quoted=time.monotonic()
    bid,ask=client.ticker(SOURCE_PAIR)
    price=floor(bid,rules['quote_scale'])
    if price<=0:
        return False
    amount=floor(min(account['PEARL']['free'],decimal(rules['max_quote_value'])/price,
                     decimal(rules.get('max_base_amount',account['PEARL']['free']))),rules['base_scale'])
    payload={'asset_pair_name':SOURCE_PAIR,'side':'ASK','type':'LIMIT','price':str(price),
             'amount':str(amount),'immediate_or_cancel':True,'client_order_id':'prl-'+uuid.uuid4().hex}
    if not valid_order(payload,rules) or stop.exists() or time.monotonic()-quoted>15:
        return False
    state['conversion_pending']={'payload':payload,'created':time.time(),'before':totals(account),
                                 'fee':fee,'paxg_bid':str(paxg_bid)}
    ledger.save()
    if stop.exists() or time.monotonic()-quoted>15:
        state['conversion_pending']=None
        ledger.save()
        return False
    try:
        client.create(payload)
    except TransientNetworkError:
        pass  # Outcome unknown. Only query by the saved client ID.
    return settle_conversion(client,ledger)


def reconcile(client,ledger,cancel_open=True):
    """Poll/account this exact intent; optionally cancel. Never submit another order."""
    state=ledger.state
    intent=state['pending']
    if not intent:
        return
    payload=intent['payload']
    pair=payload['asset_pair_name']
    symbol=asset(pair)
    cid=payload['client_order_id']
    exchange_id=intent.get('exchange_id')
    prior=state.get('last_order') or {}
    if exchange_id is None and prior.get('client_order_id')==cid:
        exchange_id=prior.get('id')
    filled=decimal(intent.get('filled_amount','0'))
    checked=None
    terminal_state=None
    def lookup():
        nonlocal filled,exchange_id,checked,terminal_state
        result=client.lookup(cid)
        observed=verify_order(payload,result,filled,exchange_id,pair)
        if terminal_state and (result['state']!=terminal_state or observed!=filled):
            raise RuntimeError('已結束委託的成交量或狀態變動，保留原紀錄並停止操作')
        if result['state'] in TERMINAL:
            terminal_state=result['state']
        filled,exchange_id,checked=observed,str(result['id']),time.time()
        return result
    order=lookup()
    if order.get('state') not in TERMINAL and cancel_open:
        for attempt in range(3):
            try:
                client.cancel(cid)
                break
            except Exception as exc:
                # A fill can race a cancellation. Never replay a POST on identity alone.
                order=lookup()
                if order['state'] in TERMINAL:
                    break
                if attempt==2 or not isinstance(exc,TransientNetworkError) or not getattr(client,'retry_reads',False):
                    raise
                time.sleep(1)
        for _ in range(5):
            if order['state'] in TERMINAL:
                break
            order=lookup()
            if order.get('state') in TERMINAL:
                break
            time.sleep(1)
        if order.get('state') not in TERMINAL:
            raise RuntimeError('撤單結果未確定；保留 pending，禁止下新單')
    amount,price=decimal(payload['amount']),decimal(payload['price'])
    budget=intent.get('budget_before') or {'base':str(pf.quantity(state,pair)),'cash':state['cash']}
    for attempt in range(6):
        terminal=order.get('state') in TERMINAL
        account=client.balances()
        capital.verify_other_assets(intent['before'],account,symbol)
        db=account[symbol]['total']-decimal(intent['before'][symbol])
        dq=account['USDT']['total']-decimal(intent['before']['USDT'])
        # Mining credits are a different asset and never influence PAXG fills.
        if account.get('PEARL',{}).get('total',0)<decimal(state['expected_account'].get('PEARL','0')):
            raise RuntimeError('掛單期間 PEARL 減少，保留委託待核對')
        if not filled:
            valid=(db==0 and dq==0)
        elif payload['side']=='BID':
            valid=(filled*D('.99')<=db<=filled and -filled*price*D('1.01')<=dq<0)
        else:
            valid=(-filled*D('1.01')<=db<=-filled and dq>=filled*price*D('.99'))
        if terminal and any(v['free']!=v['total'] for v in account.values()):
            valid=False
        if valid:
            break
        if attempt==5:
            raise RuntimeError('成交與餘額不一致；保留 pending，禁止重送')
        time.sleep(1)
        order=lookup()
    # Cumulative deltas are always applied to the original budget, never double-counted.
    base,cash=decimal(budget['base'])+db,decimal(budget['cash'])+dq
    if min(base,cash)<0:
        raise RuntimeError('交易將超出已登記的策略資金，停止核對')
    pf.position_update(state,pair,base,cash,intent if filled>decimal(intent.get('filled_amount','0')) else None)
    intent.update(budget_before=budget,filled_amount=str(filled),remaining_amount=str(amount-filled),
                  last_state=order['state'],last_checked=checked,exchange_id=exchange_id,identity_verified=True)
    state.update(pending=None if terminal else intent,
        expected_account=totals(account),last_order={'id':str(order.get('id')),
        'client_order_id':cid,'state':order['state'],'filled_amount':str(filled),
        'remaining_amount':str(amount-filled),'is_open':not terminal})
    ledger.save()
    return account


def execute(client,ledger,payload,quote_at=None,rules=None,decision_deadline=None,observation_cursor=None,risk_reason=None):
    state = ledger.state
    if state['pending'] or state.get('conversion_pending'):
        raise RuntimeError('尚有未核對訂單')
    pair=payload.get('asset_pair_name')
    if pair not in ledger.enabled or (rules and rules.get('name',PAIR)!=pair):
        raise RuntimeError('交易對未開放或規格不符')
    symbol=asset(pair)
    if pair!=PAIR and not rules:
        raise RuntimeError('缺少交易對規格')
    if (ledger.path.parent/'STOP').exists():
        return False
    if halt_if_empty(ledger):
        raise RuntimeError('策略資產皆為 0，已停止')
    base,cash=ledger.inventory(pair)
    if cash==0 and payload['side']=='BID':
        raise RuntimeError('USDT 為 0，只允許 SELL 或 HOLD')
    account = client.balances()
    if not any(account.get(k,{}).get('total',0) for k in ('USDT','PAXG','KAS')):
        halt_if_empty(ledger,exchange_empty=True)
        raise RuntimeError('交易所 策略資產皆為 0，已停止；帳本需核對')
    check_account(state,account,ledger)
    base,cash = ledger.inventory(pair)
    if rules is not None:
        adjusted=affordable_order(payload,base,cash,account,rules)
        if adjusted is None:
            state['last_execution_note']='最新可用餘額不足最低單額，本輪不送單'
            ledger.save()
            return False
        if (adjusted['side']=='BID' and adjusted.get('post_only')
                and decimal(adjusted['amount'])<decimal(payload['amount'])
                and not pf.resellable(min(base,account[symbol]['free']),decimal(adjusted['amount']),
                                      decimal(adjusted['price']),rules)):
            state['last_execution_note']='可動用餘額縮減後不足最低賣出單額，本輪不送單'
            ledger.save()
            return False
        payload.update(adjusted)
    amount,price = decimal(payload['amount']),decimal(payload['price'])
    if payload['side']=='BID' and min(cash,account['USDT']['free']) < amount*price*D('1.01'):
        raise RuntimeError('USDT 可用資金不足，不使用其他資金補足')
    if payload['side']=='ASK' and min(base,account[symbol]['free']) < amount*D('1.01'):
        raise RuntimeError(symbol+' 可用資金不足')
    payload = {**payload,'client_order_id':'fly-'+uuid.uuid4().hex}
    if quote_at is not None and time.monotonic()-quote_at > 15:
        raise RuntimeError('報價已超過 15 秒，不送單')
    remaining(decision_deadline)
    # Persist BEFORE any network mutation. Even timeout/crash requires reconciliation.
    pending_entry = {'payload':payload,'before':totals(account),'created':time.time(),
                     **fill_memory.origin(state, observation_cursor),
                     'budget_before':{'base':str(base),'cash':str(cash)}}
    if risk_reason:
        pending_entry['risk_reason']=risk_reason
    state['pending'] = pending_entry
    ledger.save()
    # Once creation begins, reconciliation must run to completion even if the
    # decision budget expires; never abandon an ambiguous accepted order.
    try:
        remaining(decision_deadline)
    except DecisionDeadlineExceeded:
        state['pending']=None  # No network mutation has occurred yet.
        ledger.save()
        raise
    if (ledger.path.parent/'STOP').exists() or (quote_at is not None and time.monotonic()-quote_at>15):
        state['pending']=None
        state['last_execution_note']='停止要求或行情已過期，未送出'
        ledger.save()
        return False
    client.deadline=None
    try:
        client.create(payload)  # Never replay an order creation, including after timeout.
    except TransientNetworkError:
        if not getattr(client,'retry_reads',False):
            raise
        heartbeat(ledger.path.parent,'network_wait','送單結果尚未確認；連線恢復後只查詢原委託，不重送')
        # lookup retries are read-only. Missing/unknown orders remain pending and fail closed.
        reconcile(client,ledger,cancel_open=payload.get('immediate_or_cancel',False))
        return True
    reconcile(client,ledger,cancel_open=payload.get('immediate_or_cancel',False))
    return True


def paper_fill(ledger,payload,bid,ask,close_pending=False):
    pair=payload.get('asset_pair_name',PAIR)
    base,cash = ledger.inventory(pair)
    amount = decimal(payload['amount'])
    price = ask if payload['side']=='BID' else bid
    limit=decimal(payload['price'])
    if (payload['side']=='BID' and ask>limit) or (payload['side']=='ASK' and bid<limit):
        return False
    rates=ledger.state.get('rates',{}).get(pair,ledger.state.get('trading_fees',{}))
    fee_type = 'maker_fee_rate' if payload.get('post_only') else 'taker_fee_rate'
    fee = decimal(rates.get(fee_type,PAPER_FEES[fee_type]))
    # A resting maker order trades at its limit in this conservative model.
    # The observed PAXG pair deducts fees from the received asset.
    if payload.get('post_only'):
        price=limit
    if payload['side']=='BID':
        base += amount*(1-fee)
        cash -= amount*price
    else:
        base -= amount
        cash += amount*price*(1-fee)
    if min(base,cash)<0:
        raise RuntimeError('Paper accounting error')
    pf.position_update(ledger.state,pair,base,cash,ledger.state['pending'] if close_pending else None)
    if close_pending:
        ledger.state.update(pending=None,last_order={'state':'FILLED','filled_amount':str(amount),
            'remaining_amount':'0','is_open':False})
    ledger.save()
    return True


def paper_poll(ledger,bid,ask):
    intent=ledger.state['pending']
    if intent and paper_fill(ledger,intent['payload'],bid,ask,close_pending=True):
        return '模擬限價成交'
    return '模擬掛單保留，等待下次神經決策'


def paper_open(ledger,payload,bid,ask,observation_cursor=None,risk_reason=None):
    if ledger.state['pending']:
        raise RuntimeError('已有模擬掛單')
    if payload.get('post_only') and (decimal(payload['price']) >= ask if payload['side']=='BID'
                                     else decimal(payload['price']) <= bid):
        return '模擬限價會立即成交，依 Post Only 規則取消'
    pending_entry={'payload':{**payload,'client_order_id':'paper-'+uuid.uuid4().hex},
        **fill_memory.origin(ledger.state, observation_cursor),
        'created':time.time(),'filled_amount':'0','remaining_amount':payload['amount']}
    if risk_reason:
        pending_entry['risk_reason']=risk_reason
    ledger.state['pending']=pending_entry
    ledger.save()
    return paper_poll(ledger,bid,ask)


def cancel_pending(client,ledger):
    if not ledger.state['pending']:
        return
    if ledger.live:
        reconcile(client,ledger,cancel_open=True)
    else:
        ledger.state.update(pending=None,last_order={'state':'CANCELLED','filled_amount':'0',
            'remaining_amount':'0','is_open':False})
        ledger.save()


def pending_policy(intent,decision,payload,quote_scale=None):
    if not intent:
        return 'NEW' if payload else 'NONE'
    previous=intent['payload']
    if intent.get('risk_reason') in risk_controls.RISK_EXIT_REASONS:
        if decision.get('risk_reason') != intent.get('risk_reason') or payload is None:
            decision['cancel_reason'] = {
                'PARTIAL_TAKE_PROFIT': 'TP_BELOW_THRESHOLD',
                'TRAILING_PROFIT_LOCK': 'TRAILING_STOP_CLEARED',
                'STOP_LOSS': 'STOP_LOSS_RECOVERED',
            }[intent['risk_reason']]
            return 'CANCEL'
        if bool(previous.get('post_only')) != bool(payload.get('post_only')):
            decision['cancel_reason'] = 'RISK_ESCALATE_MARKETABLE'
            return 'CANCEL'
        if decimal(payload['price']) < decimal(previous['price']):
            decision['cancel_reason'] = 'RISK_REPRICE_DOWN'
            return 'CANCEL'
    if previous['side']=='BID' and decision.get('position_cap_veto'):
        decision['cancel_reason']='ABOVE_POSITION_CAP'
        return 'CANCEL'
    if decision['side']=='HOLD':
        return 'KEEP'
    requested_side = {'BUY': 'BID', 'SELL': 'ASK'}[decision['side']]
    if previous['side'] != requested_side:
        decision['cancel_reason']='SIDE_CHANGED'
        return 'CANCEL'
    if requested_side=='BID' and 'buy_ceiling' in decision:
        cap=decision['buy_ceiling']
        if cap is None or decimal(previous['price'])>decimal(cap):
            decision['cancel_reason']='TREND_LOST' if cap is None else 'ABOVE_NET_CEILING'
            return 'CANCEL'
        if decision.get('reach_floor') is not None and decimal(previous['price'])<decimal(decision['reach_floor']):
            decision['cancel_reason']='BELOW_REACH_FLOOR'
            return 'CANCEL'
    if payload is None:
        return 'KEEP'
    tick = D(0) if quote_scale is None else D(1).scaleb(-int(quote_scale))
    price_change = abs(decimal(previous['price']) - decimal(payload['price']))
    remaining_amount = decimal(intent.get('remaining_amount', previous['amount']))
    partially_filled = 0 < remaining_amount < decimal(previous['amount'])
    if payload['side'] == requested_side and price_change <= tick:
        if partially_filled or remaining_amount == decimal(payload['amount']):
            return 'KEEP'
    if payload['side']==requested_side and remaining_amount<=decimal(payload['amount']):
        # Preserve queue priority for a small move towards the opposite
        # touch. Always honour a smaller or more protective new quote.
        old_price=decimal(previous['price'])
        move=decimal(payload['price'])-old_price
        concession=move if requested_side=='BID' else -move
        fee=decimal(decision.get('maker_fee_rate','0'))*decimal(decision.get('reprice_fee_fraction',1))
        if fee>0 and 0<=concession<=old_price*fee:
            decision['keep_reason']='REPRICE_WITHIN_MAKER_FEE'
            return 'KEEP'
    decision['cancel_reason']='RESIZE' if remaining_amount>decimal(payload['amount']) else 'REPRICE'
    return 'CANCEL'


def review_quote(client, pair, deadline):
    """One public recheck if final book disagrees with the neural observation."""
    remaining(deadline)
    quote=pf.book(client,pair)
    if pf.wide_spread(*quote[:2]):
        remaining(deadline)
        quote=pf.book(client,pair)
    remaining(deadline)
    return quote


DEFER_REBID='已確認買單零成交撤銷，下一輪取得新報價後再評估'


def last_empty_cancel(state, pair):
    record=state.get('zero_bid_cancel',{}).get(pair)
    if record and record.get('epoch')==state.get('capital_epoch',0):
        return record['time']
    return None


def record_cancel(state, decision, previous, verified, started):
    # Store only whitelisted exchange results, never order or account IDs.
    if verified.get('state') not in TERMINAL or verified.get('is_open') is not False:
        raise RuntimeError('撤單尚未核對完成')
    filled=decimal(verified['filled_amount'])
    empty=verified['state'] in ('CANCELLED','CANCELED') and filled==0
    decision.update(cancel_zero_fill=empty, cancel_final_state=verified['state'],
                    cancel_filled=str(filled),cancel_price=previous['price'],
                    cancel_amount=previous['amount'])
    if empty and previous['side']=='BID' and 'decision_exchange_start' in state:
        # Advance the same BigONE clock sample used to schedule this cycle.
        at=state['decision_exchange_start']+max(0.,time.monotonic()-started)
        state.setdefault('zero_bid_cancel',{})[previous['asset_pair_name']]=dict(
            epoch=state.get('capital_epoch',0),time=at)
    return empty


def replacement_hold(previous, filled, last, candidate):
    """Only consider replacement after terminal reconciliation."""
    if not candidate:
        return ''
    if decimal(last.get('filled_amount','0'))>filled:
        return '撤單核對期間發生成交，等待下一輪按新持倉判斷'
    if (previous['side']==candidate['side']=='BID' and last.get('state') in ('CANCELLED','CANCELED')
            and last.get('is_open') is False and decimal(last['filled_amount'])==0):
        return DEFER_REBID
    if (previous['side']==candidate['side']=='BID' and
            decimal(previous['price'])==decimal(candidate['price'])):
        return '已核對撤單，買價未變，等待下一輪再判斷'
    return ''


def profit_exit(client,ledger,rules):
    """User-selected exit policy, independent of the neural decoder. Bounded attempts."""
    ledger.state['exit_requested'] = True
    ledger.save()
    heartbeat(ledger.path.parent,'profit_exit','已觸發使用者停止條件，嘗試換成 USDT')
    results=[]
    for pair in pf.held(ledger.state):
        if pair not in ledger.enabled:
            raise RuntimeError('平倉市場未開放')
        try:
            market=rules if rules.get('name',PAIR)==pair else client.rules(pair)
            if market.get('name',PAIR)!=pair:
                raise RuntimeError('平倉市場不符')
            market.update(ledger.state.get('rates',{}).get(pair,{}))
            results.append(exit_one(client,ledger,market,pair))
        except ReadStopped:
            results.append('profit_target_exit_stopped_by_user')
            break
    reason=next((x for x in results if x!='profit_target_exit_complete_with_possible_dust'),
                'profit_target_exit_complete_with_possible_dust')
    ledger.state.update(halt_reason=reason,exit_requested=False)
    ledger.save()
    print('停止：'+reason+'，請查看帳本實際剩餘資產。')


def exit_one(client,ledger,rules,pair):
    reason = 'profit_target_exit_incomplete'
    for _ in range(5):
        if (ledger.path.parent / 'STOP').exists():
            reason = 'profit_target_exit_stopped_by_user'
            break
        base,cash = ledger.inventory(pair)
        bid,ask = client.ticker() if pair==PAIR else client.ticker(pair)
        quote_at = time.monotonic()
        payload = plan('SELL',base,cash,bid,ask,rules,
                       max_order_usdt=decimal(rules['max_quote_value']))
        if payload is None:
            reason = ('profit_target_exit_complete_with_possible_dust' if base*bid<decimal(rules['min_quote_value'])
                      else 'profit_target_exit_blocked_by_order_limits')
            break
        if ledger.live:
            execute(client,ledger,payload,quote_at,rules=rules)
        else:
            paper_fill(ledger,payload,bid,ask)
        with (ledger.path.parent / 'exits.jsonl').open('a',encoding='utf-8') as f:
            f.write(json.dumps({'time':time.time(),'policy':'user_profit_exit','order':payload,
                    'base':str(pf.quantity(ledger.state,pair)),'cash':ledger.state['cash']})+'\n')
        if ledger.inventory(pair)[0] >= base:
            break  # No fill: do not hammer an illiquid market.
    else:
        # Last attempt can leave only fee-reserve dust.
        base,cash = ledger.inventory(pair)
        bid,ask = client.ticker() if pair==PAIR else client.ticker(pair)
        if plan('SELL',base,cash,bid,ask,rules,
                max_order_usdt=decimal(rules['max_quote_value'])) is None:
            reason = 'profit_target_exit_complete_with_possible_dust'
    return reason


def handle_stop(reason,client,ledger,rules):
    cancel_pending(client,ledger)
    policy=ledger.state.get('stop_policy') or stop_policy.DEFAULT
    action=policy['profit_action'] if reason.startswith('profit_target') else policy['loss_action']
    if action=='sell_to_usdt' and reason not in ('capital_exhausted','below_minimum_order_value'):
        ledger.state['exit_trigger']=reason
        profit_exit(client,ledger,rules)
    else:
        ledger.state['halt_reason'] = reason
        ledger.save()
        print('停止：'+reason+'；現有資產保留。')


class MultiEngine:
    """One order slot, independent neural state and separate execution histories."""
    def __init__(self,client,ledger,directory):
        from gpu_fly import GPUFly
        from neural_activity import ActivityPublisher
        self.client,self.ledger,self.directory=client,ledger,directory
        self.activity=ActivityPublisher(directory)
        self.updates=StrategyUpdates(directory)
        self.books={}
        self.brain={}
        self.refs={}
        self.paths={}
        self.events={}
        for p in ledger.enabled:
            symbol=asset(p)
            folder,owner=directory,ledger
            self.books[p]=owner
            suffix='' if p==PAIR else '-'+symbol
            path=folder/('brain'+suffix+'.pt')
            self.paths[p]=path
            self.events[p]=folder/('events-'+symbol+'.jsonl')
            if owner.live and pf.track(owner.state,p).get('last_candle') and not path.exists():
                raise RuntimeError(symbol+' 神經 checkpoint 遺失，停止避免重置學習狀態')
            heartbeat(directory,'loading_brain','載入 '+symbol+' GPU 神經狀態')
            self.brain[p]=GPUFly(path)
            self.refs[p]=ExternalMarkets(clock=client.exchange_time,pair=p)

    def reload(self):
        from gpu_fly import GPUFly
        for p in self.ledger.enabled:
            self.brain[p]=GPUFly(self.paths[p])

    def analyze(self,p,rules,strategy,available,deadline,*,total_equity=None,risk_policy=None):
        client=self.client
        owner=self.books[p]
        state=owner.state
        symbol=asset(p)
        memory=pf.track(state,p)
        heartbeat(self.directory,'computing',symbol+' 讀取已收盤 K 線及深度')
        candles,daily,m15,hourly=[client.candles(period,p) for period in ('MIN1','DAY1','MIN15','HOUR1')]
        trends=self.refs[p].snapshot()
        quote=pf.book(client,p)
        b,a,_=quote
        base,cash=owner.inventory(p)
        if pf.wide_spread(b,a):
            # Reject before credit assignment, stimulus, inference or checkpoint writes.
            d=dict(side='HOLD',skipped='WIDE_SPREAD',pair=p,input_bid=str(b),input_ask=str(a),
                   minimum_order_usdt=str(rules['min_quote_value']),maker_fee_rate=str(rules['maker_fee_rate']),
                   taker_fee_rate=str(rules['taker_fee_rate']))
            row,_,_=pf.rank(d,base,cash,quote,rules,candles)
            row.update(enabled=True,holding=str(base),bid=str(b),reason='價差超過 1%，跳過推論及學習')
            getattr(self,'_last_hourly',{})[p]=hourly
            return row,d,candles
        brain=self.brain[p]
        memory=pf.track(state,p)
        # Each network learns from its own net changes, not the shared cash of other pairs.
        local=base*b*(1-max(D(0),decimal(rules['taker_fee_rate'])))+decimal(memory.get('flow',0))
        reference=decimal(state.get('capital_basis_usdt',state['initial_equity']))
        baseline=memory.get('local_mark') if memory.get('mark_epoch')==state.get('capital_epoch',0) else None
        stimulus=reward_signal(reference+local-decimal(baseline),reference) if baseline is not None and reference>0 else reward_signal(reference,None)
        pending=state['pending']
        if pending and pending['payload']['asset_pair_name']!=p:
            pending=None
        credit=fill_memory.evaluate({**memory,'pending':pending},brain.last_fill_seq,b,a,time.time())
        if owner.live:
            base=min(base,available[symbol]['free'])
            cash=min(cash,available['USDT']['free'])
        context=neural_trade_context(base,cash,b,a,rules)
        history=recent_execution(self.events[p],state.get('capital_epoch',0),pair=p,candle=candles[-1]['time'])
        heartbeat(self.directory,'computing',symbol+' GPU 神經推論')
        remaining(deadline)
        d=brain.observe(candles,stimulus['value'],sell_only=inventory_mode(base,cash)=='SELL_OR_HOLD',
            daily_candles=daily,quarter_hour_candles=m15,hourly_candles=hourly,
            trade_constraints=context,activity_callback=lambda frame:self.activity.publish({**frame,'pair':p}),
            external_trends=trends,recent_context=history,deadline=deadline,credit_batch=credit,strategy=strategy)
        remaining(deadline)
        brain.save(self.paths[p])
        memory.update(unscored_fills=credit['waiting'],local_mark=str(local),
                      mark_epoch=state.get('capital_epoch',0),last_candle=candles[-1]['time'])
        state['reward_reference_equity']=str(reference)
        owner.save()
        d.update(pair=p,input_bid=str(b),input_ask=str(a),reward_signal=stimulus,
                 decision_budget_seconds=DECISION_INTERVAL,price_updated_before_history=True)
        full_base=owner.inventory(p)[0]
        if owner is self.ledger:
            risk_controls.update_position_peak(memory,full_base,b)
            owner.save()
        row,payload,meta=pf.rank(d,base,cash,quote,rules,candles,
                                 total_equity=total_equity,risk_policy=risk_policy,hourly_bars=hourly)
        d.update(meta)
        active_pending=(state.get('pending')
                        if owner is self.ledger and state.get('pending')
                        and state['pending']['payload'].get('asset_pair_name')==p else None)
        tp_payload,tp_meta=risk_controls.plan_risk_exit(
            p,memory,full_base,b,a,rules,risk_policy,pending_intent=active_pending,now=time.time())
        d.update(tp_meta)
        if tp_payload is not None and owner is self.ledger:
            d['raw_neural_side']=d.get('side')
            d['side']='SELL'
            d['risk_reason']=tp_meta['risk_reason']
            edge_val=tp_meta['tp_net_gain_pct'] if tp_meta['risk_reason']=='PARTIAL_TAKE_PROFIT' else tp_meta.get('risk_curr_net_pct',0.0)
            row.update(side='SELL',eligible=True,reason='',edge_pct=edge_val)
        row.update(enabled=owner is self.ledger,holding=str(full_base),bid=str(b))
        if not hasattr(self,'_last_hourly'):
            self._last_hourly={}
        self._last_hourly[p]=hourly
        return row,d,candles

    def decide(self,started,deadline):
        client,ledger=self.client,self.ledger
        state=ledger.state
        state.update(last_decision_started_at=time.time(),decision_interval_seconds=DECISION_INTERVAL)
        ledger.save()
        strategy=self.updates.for_decision()
        risk_policy=risk_controls.load(ROOT/'runs/risk-controls.json')
        state['risk_controls']=risk_policy
        pre_equity=decimal(state.get('last_equity',state['initial_equity']))
        available=None
        if ledger.live:
            available=reconcile(client,ledger,cancel_open=False) if state['pending'] else client.balances()
            check_account(state,available,ledger)
        # One fresh market and fee snapshot per cycle, with no cross-cycle cache.
        if len(ledger.enabled)>1:
            markets=client.rules_for(ledger.enabled)
            rates=client.fees_for(ledger.enabled) if ledger.live else {}
        else:
            markets={p:client.rules(p).copy() for p in ledger.enabled}
            rates={p:client.trading_fees(p) for p in ledger.enabled} if ledger.live else {}
        rows,signals,bars={},{},{}
        if not hasattr(self,'_last_hourly'):
            self._last_hourly={}
        for p,rules in markets.items():
            if rules.get('name')!=p:
                raise RuntimeError('交易所幣別與規格不符')
            owner=self.books[p]
            fees=rates[p] if owner.live else PAPER_FEES.copy()
            rules.update(fees)
            owner.state.setdefault('rates',{})[p]=fees
            if p==PAIR or len(ledger.enabled)==1:
                state['trading_fees']=fees
            ledger.minimums[p]=decimal(rules['min_quote_value'])
            rows[p],signals[p],bars[p]=self.analyze(p,rules,strategy,available,deadline,
                                                    total_equity=pre_equity,risk_policy=risk_policy)
        remaining(deadline)
        if (self.directory/'STOP').exists():
            cancel_pending(client,ledger)
            return False
        chosen=pf.choose(rows,state['pending'],state.get('last_market'),state.get('market_changed_at',0),time.time())
        focus=chosen or next((p for p in ledger.enabled if not signals[p].get('skipped')),ledger.enabled[0])
        d=signals[focus]
        rules=markets[focus]
        candle=bars[focus][-1]['time']
        if client.candles('MIN1',focus)[-1]['time']!=candle:
            raise MarketClockUnavailable('計算期間已收盤，略過舊訊號')
        if ledger.live and state['pending']:
            reconcile(client,ledger,cancel_open=False)
        mark_pair=PAIR if (PAIR in ledger.enabled or PAIR in pf.held(state)) else ledger.enabled[0]
        mark_bid,_=ledger.marks(client)
        reason=ledger.stop_reason(mark_bid,ledger.minimums[focus],pair=mark_pair)
        if reason:
            handle_stop(reason,client,ledger,markets[focus])
            return False
        equity=pf.value(state,ledger.bids)
        payload=None
        note='本輪觀望'
        action='NONE'
        if chosen and d.get('skipped'):
            action='KEEP'
            note='價差異常，略過推論並保留原掛單，持續核對'
        elif chosen:
            quote_at=time.monotonic()
            quote=review_quote(client,focus,deadline)
            bid,ask,_=quote
            is_risk_exit=(d.get('risk_reason') in risk_controls.RISK_EXIT_REASONS
                          or (state['pending'] and state['pending'].get('risk_reason') in risk_controls.RISK_EXIT_REASONS
                              and state['pending']['payload']['asset_pair_name']==focus))
            if is_risk_exit:
                focus_mem=pf.track(state,focus)
                focus_base=ledger.inventory(focus)[0]
                risk_controls.update_position_peak(focus_mem,focus_base,bid)
                focus_pending=(state['pending']
                               if state.get('pending') and state['pending']['payload'].get('asset_pair_name')==focus else None)
                tp_payload,tp_meta=risk_controls.plan_risk_exit(
                    focus,focus_mem,focus_base,bid,ask,rules,risk_policy,
                    pending_intent=focus_pending,now=time.time())
                d.update(tp_meta)
                if tp_payload is not None:
                    d['side']='SELL'
                    d['risk_reason']=tp_meta['risk_reason']
                    payload=tp_payload
                    edge_val=tp_meta['tp_net_gain_pct'] if tp_meta['risk_reason']=='PARTIAL_TAKE_PROFIT' else tp_meta.get('risk_curr_net_pct',0.0)
                    latest={**rows[focus],'side':'SELL','eligible':True,'reason':'','edge_pct':edge_val}
                else:
                    d['risk_reason']=None
                    payload=None
                    latest={**rows[focus],'eligible':False,'reason':'價格未達風控賣出門檻，暫不賣出'}
                meta={}
            else:
                latest,payload,meta=pf.rank(d,*ledger.inventory(focus),quote,rules,bars[focus],
                                            total_equity=equity,risk_policy=risk_policy,
                                            hourly_bars=getattr(self,'_last_hourly',{}).get(focus))
            rows[focus].update(latest)
            d.update(meta)
            d.update(review_bid=str(bid),review_ask=str(ask))
            if pf.wide_spread(bid,ask):
                # As at initial analysis, a bad book is not a new neural
                # instruction. Never cancel/reprice from a distorted fee cap.
                note='複核價差仍超過 1%，略過撤換並繼續核對' if state['pending'] else '複核價差仍超過 1%，不送單'
                d['quote_review_skipped']=True
                action='KEEP' if state['pending'] else 'NONE'
                payload=None
            else:
                action=pending_policy(state['pending'],d,payload,rules['quote_scale'])
            if action=='KEEP':
                payload=None
                if not d.get('quote_review_skipped'):
                    note='保留原掛單，等待下輪核對'
            elif action=='CANCEL':
                remaining(deadline)
                cancelled_intent=dict(state['pending'])
                previous=cancelled_intent['payload']
                filled=decimal(cancelled_intent.get('filled_amount','0'))
                cancel_pending(client,ledger)
                verified=state.get('last_order') or {}
                record_cancel(state,d,previous,verified,started)
                ledger.save()
                if d['cancel_zero_fill'] and previous['side']=='BID' and d['side']=='BUY':
                    # No same-cycle resubmission. Avoid a redundant book request
                    # between a confirmed cancellation and writing its journal.
                    hold=DEFER_REBID
                    d['deferred_rebid']=True
                else:
                    quote_at=time.monotonic()
                    quote=review_quote(client,focus,deadline)
                    bid,ask,_=quote
                    if d.get('risk_reason') in risk_controls.RISK_EXIT_REASONS:
                        focus_mem=pf.track(state,focus)
                        focus_base=ledger.inventory(focus)[0]
                        risk_controls.update_position_peak(focus_mem,focus_base,bid)
                        carry_intent=(cancelled_intent
                                      if d.get('cancel_reason') in ('RISK_ESCALATE_MARKETABLE','RISK_REPRICE_DOWN')
                                      else None)
                        tp_payload,tp_meta=risk_controls.plan_risk_exit(
                            focus,focus_mem,focus_base,bid,ask,rules,risk_policy,
                            pending_intent=carry_intent,now=time.time())
                        d.update(tp_meta)
                        payload=tp_payload
                        if tp_payload is not None:
                            d['risk_reason']=tp_meta['risk_reason']
                            edge_val=tp_meta['tp_net_gain_pct'] if tp_meta['risk_reason']=='PARTIAL_TAKE_PROFIT' else tp_meta.get('risk_curr_net_pct',0.0)
                            latest={**rows[focus],'side':'SELL','eligible':True,'reason':'','edge_pct':edge_val}
                        else:
                            d['risk_reason']=None
                            latest={**rows[focus],'eligible':False,'reason':'價格未達風控賣出門檻，暫不賣出'}
                        meta={}
                    else:
                        latest,payload,meta=pf.rank(d,*ledger.inventory(focus),quote,rules,bars[focus],
                                                    total_equity=equity,risk_policy=risk_policy,
                                                    hourly_bars=getattr(self,'_last_hourly',{}).get(focus))
                    d.update(meta)
                    d.update(review_bid=str(bid),review_ask=str(ask))
                    hold=replacement_hold(previous,filled,verified,payload)
                if hold:
                    payload=None
                    latest.update(eligible=False,reason=hold)
                rows[focus].update(latest)
                note='已核對撤單結果'
                mark_pair=PAIR if (PAIR in ledger.enabled or PAIR in pf.held(state)) else ledger.enabled[0]
                mark_bid,_=ledger.marks(client)
                reason=ledger.stop_reason(mark_bid,ledger.minimums[focus],pair=mark_pair)
                if reason:
                    handle_stop(reason,client,ledger,markets[focus])
                    return False
                equity=pf.value(state,ledger.bids)
            if not payload and action!='KEEP' and not d.get('quote_review_skipped'):
                note=latest['reason'] or note
        elif any(row['enabled'] and row['eligible'] for row in rows.values()):
            note='換幣冷卻中，保留 USDT'
        else:
            note=' ｜ '.join(asset(p)+' '+rows[p]['reason'] for p in ledger.enabled)
        # Screen only a new passive buy after all pending-order and budget checks.
        # A watch observation has no order ID and cannot be mistaken for a fill.
        if payload and payload['side']=='BID':
            quality=entry_quality.check_entry(client,payload,bid,rules,bars[focus],deadline,
                after_cancel=last_empty_cancel(state,focus))
            d['entry_quality']=quality
            reason=entry_quality.wait_reason(quality)
            if reason:
                note=reason
                rows[focus].update(eligible=False,reason=note)
                d['watch_only']=True
                if action=='NEW':
                    action='NONE'
                payload=None
        for p,signal in signals.items():
            signal['selection']=dict(rows[p])
            signal['worker_revision']=WORKER_REVISION
            if 'last_decision_slot' in state:
                signal.update(decision_slot=state['last_decision_slot'],
                              start_lag_seconds=round(state['decision_exchange_start']-state['last_decision_slot'],3),
                              decision_budget_seconds=round(deadline-started,3))
            if p!=focus or (not payload and action!='KEEP'):
                signal.update(raw_signal=signal['side'],side='HOLD')
        if payload and (client.candles('MIN1',focus)[-1]['time']!=candle or time.monotonic()-quote_at>15):
            raise MarketClockUnavailable('送單前行情已過期')
        remaining(deadline)
        if (self.directory/'STOP').exists():
            cancel_pending(client,ledger)
            return False
        d.update(pending_order_action=action,planned_amount=payload['amount'] if payload else None,
                 planned_quote_usdt=str(decimal(payload['amount'])*decimal(payload['price'])) if payload else None,
                 compute_seconds=round(time.monotonic()-started,3))
        state.update(last_candle=candle,focus=focus,comparison=rows,comparison_time=time.time(),last_equity=str(equity),
                     last_decision=d,last_execution_note=note)
        ledger.save()
        if payload:
            heartbeat(self.directory,'ordering',focus+' 送單及核對')
            if ledger.live:
                is_risk=d.get('risk_reason') in risk_controls.RISK_EXIT_REASONS
                sent=execute(client,ledger,payload,quote_at,rules=rules,decision_deadline=deadline,
                             observation_cursor=None if is_risk else d['observation_cursor'],
                             risk_reason=d.get('risk_reason'))
                if not sent:
                    payload=None
                    d['planned_amount']=d['planned_quote_usdt']=None
                    d.update(raw_signal=d['side'],side='HOLD')
                    if action=='NEW':
                        d['pending_order_action']='NONE'
                    note=state['last_execution_note']
                    rows[focus].update(eligible=False,reason=note)
                    d['selection']=dict(rows[focus])
                else:
                    d['submitted_amount']=payload['amount']
                    last=state['last_order']
                    note=f"{focus} {last['state']}，成交 {last['filled_amount']}"
            else:
                is_risk=d.get('risk_reason') in risk_controls.RISK_EXIT_REASONS
                note=paper_open(ledger,payload,bid,ask,
                                observation_cursor=None if is_risk else d['observation_cursor'],
                                risk_reason=d.get('risk_reason'))
            if payload:
                day=datetime.now(timezone.utc).date().isoformat()
                state['daily_orders'][day]=state['daily_orders'].get(day,0)+1
                if state.get('last_market')!=focus:
                    state.update(last_market=focus,market_changed_at=time.time())
            state['last_execution_note']=note
            ledger.save()
        stamp=datetime.now(timezone.utc).isoformat()
        for p in ledger.enabled:
            owner=self.books[p]
            s=owner.state
            signal=signals[p]
            event={'time':stamp,'pair':p,'candle':bars[p][-1]['time'],'decision':signal,
                   'selected':p==chosen,'order':payload if p==focus else None,
                   'mark_bid':signal['input_bid'],'mark_ask':signal['input_ask'],
                   'base':str(pf.quantity(s,p)),'cash':s['cash'],'capital_epoch':s.get('capital_epoch',0),
                   'equity_usdt':str(equity),
                   'live':owner.live,'execution_note':note if p==focus else
                   (rows[p]['reason'] or '本輪未選中，此市場未送單')}
            with self.events[p].open('a',encoding='utf-8') as f:
                f.write(json.dumps(event,ensure_ascii=False)+'\n')
            if p==focus:
                with (self.directory/'events.jsonl').open('a',encoding='utf-8') as f:
                    f.write(json.dumps(event,ensure_ascii=False)+'\n')
                print(json.dumps(event,ensure_ascii=False),flush=True)
        return True


def main():
    global ACTIVE_DIR
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true',help='啟用真實資金；僅由使用者自行執行')
    parser.add_argument('--once',action='store_true',help='僅允許模擬模式的一次測試')
    parser.add_argument('--check',action='store_true',help='只讀公開市場檢查，不讀密鑰、不載入神經模型')
    parser.add_argument('--reconcile',action='store_true',help='只核對既有實盤 pending，必要時撤銷該筆訂單')
    parser.add_argument('--credentials-stdin',action='store_true',help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.live and args.once:
        parser.error('--once 不可與 --live 一起使用')
    if args.credentials_stdin and not args.live:
        parser.error('stdin credentials 僅供 UI 實盤啟動使用')
    if args.check:
        client = BigONE()
        primary = ACTIVE_PAIRS[0]
        rules = client.rules(primary)
        bid,ask = client.ticker(primary)
        candles = client.candles(pair=primary)
        daily=client.candles('DAY1',primary)
        m15,h1=client.candles('MIN15',primary),client.candles('HOUR1',primary)
        public={}
        for p in ACTIVE_PAIRS:
            market=client.rules(p)
            buy,sell,depth=pf.book(client,p)
            public[p]={'minimum_usdt':market['min_quote_value'],'bid':str(buy),'ask':str(sell),
                       'depth_usdt':str(depth),'bars':{period:len(client.candles(period,p))
                       for period in ('MIN1','MIN15','HOUR1','DAY1')}}
        print(json.dumps({'markets':public,'active_pairs':list(ACTIVE_PAIRS),'capital_mode':'usdt_handoff_pearl_conversion',
            'bid':str(bid),'ask':str(ask),'minimum_order_usdt':rules['min_quote_value'],
            'profit_target_net_usdt':stop_policy.load(ROOT/'runs/stop-policy.json')['profit_target_usdt'],'closed_candles':len(candles),
            'last_candle':candles[-1]['time'],'daily_candles':len(daily),
            'last_daily':daily[-1]['time'],'m15_candles':len(m15),'h1_candles':len(h1),
            'mode':'public-read-only'},indent=2))
        return
    if args.reconcile and not args.live:
        parser.error('--reconcile 必須搭配 --live')
    directory = LIVE if args.live else PAPER
    directory.mkdir(parents=True,exist_ok=True)
    if args.live:
        LEGACY.mkdir(parents=True,exist_ok=True)
        previous=PREVIOUS
        previous.mkdir(parents=True,exist_ok=True)
    with (Lock(LEGACY/'runner.lock') if args.live else nullcontext()), (Lock(previous/'runner.lock') if args.live else nullcontext()), Lock(directory / 'runner.lock'):
        ACTIVE_DIR = directory
        heartbeat(directory,'starting','啟動檢查；實盤模式會等待本機密鑰輸入')
        ledger = Ledger(directory,args.live)
        ledger.enabled=ACTIVE_PAIRS
        pf.check_universe(ledger.state,ledger.enabled)
        funding=capital.load_request(directory) if args.live else None
        funding_pending=funding and not capital.applied(ledger.state,funding)
        waiting_for_source=ledger.state and ledger.state.get('waiting_for_source')
        if not args.reconcile and ledger.state and not funding_pending and not waiting_for_source and halt_if_empty(ledger):
            print('策略資產皆為 0，已停止。')
            return
        key = secret = None
        if args.live:
            print('實盤模式：KAS/USDT，PEARL 僅賣出追加本金；依使用者停止條件運行。')
            if args.credentials_stdin:
                credentials = json.loads(sys.stdin.readline(16385))
                key,secret = credentials.pop('key',''),credentials.pop('secret','')
                credentials.clear()
            else:
                key = os.environ.get('BIGONE_API_KEY') or getpass.getpass('API Key（隱藏輸入）：')
                secret = os.environ.get('BIGONE_API_SECRET') or getpass.getpass('API Secret（隱藏輸入）：')
            key,secret = key.strip(),secret.strip()
            if not key or not secret:
                raise RuntimeError('API Key 與 Secret 不可空白')
        client = BigONE(key,secret)
        install_recovery(client,ledger,directory,reconcile_only=args.reconcile)
        if args.reconcile:
            heartbeat(directory,'reconciling','核對既有訂單，不建立新單')
            if not ledger.state:
                raise RuntimeError('沒有既有實盤帳本')
            import hashlib
            if ledger.state['key_fingerprint'] != hashlib.sha256(key.encode()).hexdigest():
                raise RuntimeError('API Key 不符')
            if ledger.state.get('conversion_pending'):
                settle_conversion(client,ledger)
            else:
                reconcile(client,ledger)
            print('既有訂單已核對；沒有建立新訂單。')
            heartbeat(directory,'stopped','既有訂單已核對；沒有建立新訂單')
            return
        if args.live and ledger.state and (ledger.state['pending'] or ledger.state.get('conversion_pending')):
            raise RuntimeError('尚有 pending；請先自行執行 --live --reconcile，不會自動重送')
        if ledger.state and ledger.state['halt_reason'] and not (funding_pending and ledger.state['halt_reason'] in ('capital_exhausted','exchange_assets_zero','below_minimum_order_value')):
            print('已停止：'+ledger.state['halt_reason'])
            heartbeat(directory,'halted',ledger.state['halt_reason'])
            return
        primary=ledger.enabled[0]
        for attempt in range(3):
            try:
                markets={p:client.rules(p) for p in ledger.enabled}
                rules=markets[primary]
                ledger.minimums={p:decimal(row['min_quote_value']) for p,row in markets.items()}
                bid,ask = client.ticker() if primary==PAIR else client.ticker(primary)
                break
            except MarketDataUnavailable as exc:
                if args.once or attempt == 2:
                    raise
                heartbeat(directory,'network_wait',f'{exc}，5 秒後重試啟動檢查')
                time.sleep(5)
                if (directory/'STOP').exists():
                    heartbeat(directory,'stopped','已停止啟動檢查')
                    return
        account = client.balances() if args.live else None
        if args.live:
            existing = open_orders(client)
            if any(order.get('state') not in TERMINAL for order in existing):
                raise RuntimeError('帳戶存在未完成訂單，請先自行核對；不會接管舊訂單')
        import hashlib
        fingerprint = hashlib.sha256(key.encode()).hexdigest() if key else None
        if args.live and not ledger.state:
            funding=capital.initial_request(directory,fingerprint,account,funding)
        if args.live and not ledger.state and not funding:
            raise RuntimeError('首次啟動請先在程式手動登記 USDT 策略本金')
        alloc_bid=client.ticker()[0] if (funding and decimal(funding.get('PAXG','0'))>0 and primary!=PAIR) else bid
        ledger.initialize(alloc_bid,account,fingerprint,allocation=funding if args.live and not ledger.state else None)
        fees=(client.trading_fees() if primary==PAIR else client.trading_fees(primary)) if args.live else PAPER_FEES.copy()
        rules.update(fees)
        if args.live:
            ledger.state=capital.apply(ledger.state,funding,account,alloc_bid,fees['taker_fee_rate'])
        ledger.state['trading_fees']=fees
        ledger.save()
        if account:
            check_account(ledger.state,account,ledger)
        if ledger.state.get('exit_requested'):
            profit_exit(client,ledger,rules)
            heartbeat(directory,'halted',ledger.state['halt_reason'])
            return
        engine=MultiEngine(client,ledger,directory)
        market_failures=0
        # Only pre-r4 ledgers lack an exchange slot. Respect their remaining
        # interval once on upgrade, without using local time for bar boundaries.
        legacy_wait=0.
        if 'last_decision_slot' not in ledger.state and not decision_due(ledger.state):
            legacy_wait=min(DECISION_INTERVAL,max(0.,ledger.state['last_decision_started_at']+DECISION_INTERVAL-time.time()))
        legacy_until=time.monotonic()+legacy_wait
        while True:
            try:
                heartbeat(directory,'waiting','等待下一個 20 秒決策週期；行情使用已收盤 K 線')
                if args.live and ledger.state.get('waiting_for_source') and not any(ledger.inventory()):
                    if (directory/'STOP').exists():
                        break
                    source=client.balances()
                    check_account(ledger.state,source,ledger)
                    if source['PEARL']['free']>0:
                        heartbeat(directory,'funding','等待首筆 PEARL 換匯，未動用其他餘額')
                        convert_pearl(client,ledger,source)
                        if not any(ledger.inventory()):
                            time.sleep(DECISION_INTERVAL)
                            continue
                if halt_if_empty(ledger):
                    break
                if (directory / 'STOP').exists():
                    cancel_pending(client,ledger)
                    print('STOP 檔案存在，停止新增訂單；持倉保留。')
                    break
                if args.live:
                    if ledger.state['pending']:
                        current_account=reconcile(client,ledger,cancel_open=False)
                    else:
                        current_account=client.balances()
                    if not any(current_account[k]['total'] for k in ('PAXG','KAS','USDT')):
                        halt_if_empty(ledger,exchange_empty=True)
                        break
                    check_account(ledger.state,current_account,ledger)
                if not args.live and ledger.state['pending']:
                    order_pair=ledger.state['pending']['payload']['asset_pair_name']
                    ledger.state['last_execution_note']=paper_poll(ledger,*client.ticker(order_pair))
                    ledger.save()
                if ledger.state['pending']:
                    heartbeat(directory,'waiting_order','限價掛單保留；持續核對，等待下次決策')
                bid,ask=ledger.marks(client)
                reason = ledger.stop_reason(bid,decimal(rules['min_quote_value']),pair=primary)
                can_fund=(args.live and not ledger.state['pending'] and current_account['PEARL']['free']>0)
                if reason and not (can_fund and reason=='below_minimum_order_value'):
                    handle_stop(reason,client,ledger,rules)
                    break
                if time.monotonic()<legacy_until:
                    if args.once:break
                    time.sleep(min(5,max(.05,legacy_until-time.monotonic())))
                    continue
                exchange_now,(slot,wait,budget)=schedule_read(client,ledger.state)
                if wait:
                    phase='waiting_order' if ledger.state['pending'] else 'waiting'
                    prefix='保留掛單，持續核對；' if ledger.state['pending'] else ''
                    heartbeat(directory,phase,prefix+f'按 BigONE 時間每分鐘第 02、22、42 秒決策，約 {wait:.1f} 秒後開始')
                    time.sleep(min(5,wait))
                    continue
                if can_fund:
                    heartbeat(directory,'funding','核對 PEARL 換匯條件')
                    if convert_pearl(client,ledger,current_account):
                        bid,ask=ledger.marks(client)
                        reason=ledger.stop_reason(bid,decimal(rules['min_quote_value']),pair=primary)
                    if (directory/'STOP').exists():
                        break
                if reason:
                    handle_stop(reason,client,ledger,rules)
                    break
                # Conversion may have taken us into a different window. Never
                # infer on delayed preflight data or carry it to another slot.
                exchange_now,(fresh_slot,wait,budget)=schedule_read(client,ledger.state)
                if wait or fresh_slot!=slot:
                    continue
                if (directory/'STOP').exists():
                    cancel_pending(client,ledger)
                    break
                started=time.monotonic()
                deadline=started+budget
                ledger.state.update(last_decision_slot=slot,decision_exchange_start=exchange_now)

                client.deadline=deadline
                try:
                    if not engine.decide(started,deadline):
                        break
                except MarketClockUnavailable as exc:
                    heartbeat(directory,'clock_wait',str(exc)+'，本輪略過，等待重新校時')
                    if args.once:break
                    time.sleep(5)
                    continue
                except DecisionDeadlineExceeded:
                    heartbeat(directory,'decision_timeout','已到決策期限或接近收盤，未送新單，等待下個時段')
                    engine.reload()
                    if args.once:break
                    continue
                finally:
                    client.deadline=None
                market_failures=0
                if args.once:
                    break
                until_next=slot+DECISION_INTERVAL-exchange_now-(time.monotonic()-started)
                time.sleep(min(5,max(0.,until_next-1)))
            except ReadStopped:
                client.deadline=None
                cancel_pending(client,ledger)
                break
            except MarketClockUnavailable as exc:
                heartbeat(directory,'clock_wait',str(exc)+'，暫停新決策並重新校時')
                if args.once:raise
                time.sleep(5)
            except MarketDataUnavailable as exc:
                # Only public reads can enter this branch. Re-enter from the
                # account/order checks; never retry a mutation or reuse a signal.
                if args.once or ledger.state.get('conversion_pending') or ledger.state.get('exit_requested'):
                    raise
                market_failures+=1
                message=f'{exc}，暫停新增委託，5 秒後重新核對（第 {market_failures} 次）'
                heartbeat(directory,'network_wait',message)
                if market_failures==1 or market_failures%12==0:
                    print(message,flush=True)
                time.sleep(5)
        heartbeat(directory,'halted' if ledger.state['halt_reason'] else 'stopped',
                  ledger.state['halt_reason'] or '程序已結束；持倉保留')


def run_cli():
    try:
        main()
    except ReadStopped:
        if ACTIVE_DIR:
            heartbeat(ACTIVE_DIR,'stopped','已依停止要求中斷連線等待，持倉保留')
        print('已停止讀取，不再重連或新增委託。',flush=True)
    except KeyboardInterrupt:
        if ACTIVE_DIR:
            heartbeat(ACTIVE_DIR,'stopped','使用者中斷；若有 pending 請先核對')
        print('\n已停止新增委託；若中斷時有 pending，重新啟動前須核對。')
    except Exception as exc:
        if ACTIVE_DIR:
            heartbeat(ACTIVE_DIR,'error',str(exc))
        import traceback
        frames=traceback.extract_tb(exc.__traceback__)
        where=' > '.join(f'{Path(f.filename).name}:{f.lineno} {f.name}' for f in frames)
        print(f'[{WORKER_REVISION}] {type(exc).__name__} {where}',file=sys.stderr,flush=True)
        print(f'停止：{exc}',flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    run_cli()
