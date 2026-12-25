"""First-run inventory review. Quotes are ephemeral, receipts survive a restart."""
import hashlib
import json
import re
import secrets
import time
import uuid
from contextlib import ExitStack
from bigone_client import D,BigONE,decimal,floor,valid_order,TransientNetworkError
from safe_storage import atomic_json

QUOTES={}
BLOCKED={'BTC','USDT'}


def load(directory,fingerprint):
    path=directory/'spot-preparation.json'
    data=json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(owner=fingerprint,receipts=[])
    if data['owner']!=fingerprint:
        raise ValueError('盤點帳戶與原 API 不符')
    return data


def checked_amount(symbol,rules,available,price):
    if (symbol.upper() in BLOCKED or not re.fullmatch(r'[\w.]{1,32}',symbol)
            or rules['name']!=symbol+'-USDT' or rules['base_asset']['symbol']!=symbol
            or rules['quote_asset']['symbol']!='USDT' or price<=0):
        raise ValueError('不允許此交易對')
    cap=min(available,decimal(rules['max_quote_value'])/price,
            decimal(rules.get('max_base_amount',available)))
    return floor(cap,rules['base_scale'])


def quote(client,symbol,balance,rules):
    pair=symbol+'-USDT'
    if symbol.upper() in BLOCKED or pair not in rules:
        return None,'不支援直接換 USDT'
    if balance['total']!=balance['free']:
        return None,'有鎖定資金'
    rule=rules[pair]
    bid,_=client.ticker(pair)
    price=floor(bid,rule['quote_scale'])
    amount=checked_amount(symbol,rule,balance['free'],price)
    order=dict(asset_pair_name=pair,side='ASK',type='LIMIT',immediate_or_cancel=True,
               price=str(price),amount=str(amount))
    if not valid_order(order,rule):
        return None,'低於最低額 '+str(rule['min_quote_value'])+' USDT 或交易精度'
    fee=decimal(client.trading_fees(pair)['taker_fee_rate'])
    gross=amount*price
    return dict(symbol=symbol,order=order,fee=str(fee),available=str(balance['free']),
                created=time.time()),(f'{symbol} 賣 {amount}，最低單價 {price} USDT，按限價全數成交估計費用 '
                f'{gross*fee:.8f}，實收 {gross*(1-fee):.8f} USDT，餘 {balance["free"]-amount} {symbol}')


def reconcile_sale(client,path,record):
    from trade_runner import verify_order,TERMINAL
    intent=record['pending']
    order=intent['order']
    symbol=intent['symbol']
    pair=symbol+'-USDT'
    if symbol.upper() in BLOCKED or order['side']!='ASK' or order.get('immediate_or_cancel') is not True:
        raise RuntimeError('盤點單不符')
    last=D(0)
    exchange_id=None
    terminal=None
    for i in range(5):
        if i:time.sleep(.6)
        result=client.lookup(order['client_order_id'])
        filled=verify_order(order,result,last,exchange_id,pair)
        if terminal and (result['state']!=terminal or last!=filled):
            raise RuntimeError('成交紀錄發生變動')
        last,exchange_id=filled,result['id']
        if result['state'] not in TERMINAL:
            continue
        terminal=result['state']
        account=client.spot_snapshot()
        remain=account.get(symbol,{'total':D(0),'free':D(0)})
        net=account['USDT']['total']-decimal(intent['before'])
        if (remain['free']!=remain['total'] or account['USDT']['total']!=account['USDT']['free']
                or decimal(intent['available'])-remain['total']!=filled):
            continue
        if filled:
            avg=decimal(result['avg_deal_price'])
            expected=avg*filled*(1-decimal(intent['fee']))
            if avg<decimal(order['price']) or net<=0 or abs(net-expected)>D('0.00000001')*(1+filled):
                continue
        elif net:continue
        record['receipts'].append(dict(id=order['client_order_id'],symbol=symbol,filled=str(filled),
            net=str(net),allocate=intent['allocate'],time=time.time(),status=terminal))
        record['pending']=None
        atomic_json(path,record)
        return f'{symbol} 成交 {filled}，實收 {net} USDT，剩餘 {remain["total"]} {symbol}。實盤未啟動。'
    raise RuntimeError('盤點單尚未核對，請再按盤點查原單，不會重送')


def handle(directory,key,secret,body):
    from trade_runner import Lock
    fingerprint=hashlib.sha256(key.encode()).hexdigest()
    with ExitStack() as locks:
        for name in ('bigone-live','bigone-btc-live',directory.name):
            folder=directory.parent/name
            folder.mkdir(parents=True,exist_ok=True)
            locks.enter_context(Lock(folder/'runner.lock'))
        if (directory/'state.json').exists():
            raise ValueError('雙幣帳本已啟用，禁止將策略持倉當作舊資產出售')
        for name in ('bigone-btc-live','bigone-live'):
            old=directory.parent/name/'state.json'
            if not old.exists():continue
            state=json.loads(old.read_text(encoding='utf-8'))
            if state['key_fingerprint']!=fingerprint or any(state.get(k) for k in ('pending','conversion_pending','exit_requested')):
                raise ValueError('舊帳戶或掛單狀態不符')
            break
        path=directory/'spot-preparation.json'
        record=load(directory,fingerprint)
        client=BigONE(key,secret)
        client.deadline=time.monotonic()+40
        if record.get('pending'):
            return dict(message=reconcile_sale(client,path,record),candidates=[])
        token=body.get('quote')
        if not token:
            QUOTES.clear()
            rules={r['name']:r for r in client.request('/asset_pairs')}
            account=client.spot_snapshot()
            candidates=[]
            messages=[]
            for symbol,balance in account.items():
                if symbol.upper() in BLOCKED or balance['total']<=0:continue
                try:
                    info,text=quote(client,symbol,balance,rules)
                except (ValueError,RuntimeError,KeyError,StopIteration):
                    info,text=None,'未取得有效報價或費率'
                if info:
                    token=secrets.token_hex(16)
                    QUOTES[token]=(fingerprint,info)
                    candidates.append(dict(token=token,text=text))
                else:
                    messages.append(f'{symbol} {balance["total"]} · {text}')
            return dict(candidates=candidates,message='\n'.join(messages) or
                        ('請逐筆確認，報價 90 秒有效。' if candidates else '沒有可處理的現貨。'))
        saved=QUOTES.pop(token,None)
        if (not saved or saved[0]!=fingerprint or body.get('confirm_sell') is not True
                or type(body.get('allocate')) is not bool or time.time()-saved[1]['created']>90):
            raise ValueError('尚未確認或報價已失效，請重新盤點')
        info=saved[1]
        symbol=info['symbol']
        pair=symbol+'-USDT'
        order=info['order']
        snapshot=client.spot_snapshot()
        if (snapshot['USDT']['total']!=snapshot['USDT']['free'] or symbol not in snapshot
                or snapshot[symbol]['free']!=decimal(info['available'])
                or snapshot[symbol]['free']!=snapshot[symbol]['total']):
            raise ValueError('可動用餘額已變動，請重新盤點')
        rules=client.rules(pair)
        fee=client.trading_fees(pair)['taker_fee_rate']
        price=decimal(order['price'])
        if (checked_amount(symbol,rules,snapshot[symbol]['free'],price)!=decimal(order['amount'])
                or not valid_order(order,rules) or order['side']!='ASK' or order['type']!='LIMIT'
                or order.get('immediate_or_cancel') is not True or order['asset_pair_name']!=pair
                or decimal(fee)!=decimal(info['fee']) or client.ticker(pair)[0]<price
                or time.time()-info['created']>90):
            raise ValueError('價格、限額或費率已改變，未送單，請重新盤點')
        order['client_order_id']='prep-'+uuid.uuid4().hex
        record['pending']={**info,'before':str(snapshot['USDT']['total']),'allocate':body['allocate']}
        atomic_json(path,record)
        try:
            client.request('/viewer/orders','POST',order,private=True)
        except TransientNetworkError:
            pass
        return dict(message=reconcile_sale(client,path,record),candidates=[])
