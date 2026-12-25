"""Read-only Pearlhash.io miner data, cached independently of trading."""
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import Request,urlopen

LOCK=threading.Lock()
CACHE={'address':None,'time':0,'data':None,'error':None}


def configured_address():
    try:
        path=Path(os.environ['LOCALAPPDATA'])/'TAYA'/'MiningControl'/'settings.json'
        settings=json.loads(path.read_text(encoding='utf-8-sig'))
        host=(settings.get('Pool') or '').rsplit(':',1)[0].lower()
        if not any(host==domain or host.endswith('.'+domain)
                   for domain in ('pearlhash.io','pearlhash.xyz')):
            return None
        login=settings.get('PoolUser') or ''
        address=login.split('@nock=',1)[0] if login else settings.get('Wallet')
        if isinstance(address,str) and re.fullmatch(r'prl1[a-z0-9]{20,120}',address):
            return address
    except (KeyError,OSError,ValueError,TypeError,AttributeError):
        pass
    return None


def account_url(address):
    return f'https://pearlhash.io/coins/pearl/miner?address={address}' if address else None


def read(address,endpoint):
    req=Request(f'https://pearlhash.io/api/v1/pearl/miner/{address}/{endpoint}',
                headers={'Accept':'application/json','User-Agent':'TAYA-Monitor/1.0'})
    with urlopen(req,timeout=10) as response:
        raw=response.read(1000001)
    if len(raw)>1000000:
        raise ValueError('Pool response too large')
    data=json.loads(raw)
    if not isinstance(data,dict) or data.get('address')!=address:
        raise ValueError('Invalid miner response')
    return data


def refresh_once():
    address=configured_address()
    if not address:
        return
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            values=list(pool.map(lambda endpoint:read(address,endpoint),
                                 ('workers','balance','payments?limit=10','earnings?days=7')))
        workers,balance,payments,earnings=values
        data={'address':address,'url':account_url(address),'hashrate':workers['hashrate'],
              'workers_online':workers['workers_online'],'workers':workers['workers'][:100],
              'method':balance['method'],'balance':balance['balance'],'pending':balance['pending'],
              'payments':payments['payments'][:10],'paid':payments['paid'],
              'earnings':earnings['days'][:7],'earnings_total':earnings['total']}
        with LOCK:
            CACHE.update(address=address,time=time.time(),data=data,error=None)
    except Exception:
        with LOCK:
            if CACHE['address']!=address:
                CACHE.update(address=address,time=0,data=None)
            CACHE['error']='Pearlhash.io 暫時無法讀取'


def refresh_loop():
    while True:
        refresh_once()
        time.sleep(30)


def snapshot():
    address=configured_address()
    with LOCK:
        current=CACHE.copy() if CACHE['address']==address else {'time':0,'data':None,'error':None}
    return {**current,'address':address,'url':account_url(address),
            'stale':not current['time'] or time.time()-current['time']>90}
