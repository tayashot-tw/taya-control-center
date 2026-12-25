"""Explicit user allocations. Never transfer funds or treat deposits as profit."""
import copy
import json
import time
import uuid
from decimal import Decimal as D
from safe_storage import atomic_json


def amounts(values):
    result={k:D(str(values.get(k,'0'))) for k in ('PAXG','USDT')}
    if any(not v.is_finite() or v<0 for v in result.values()) or not any(result.values()):
        raise ValueError('請輸入非負 PAXG／USDT 數量，至少一項大於 0')
    return result


def load_request(directory):
    path=directory/'capital-request.json'
    if not path.exists():return None
    data=json.loads(path.read_text(encoding='utf-8'))
    amounts(data)
    if not isinstance(data.get('id'),str) or not data['id']:raise ValueError('資金登記識別碼遺失')
    return data


def applied(state,request):
    return bool(state and request and any(x['id']==request['id'] for x in state.get('capital_ledger',[])))


def submit(directory,values,state):
    value=amounts(values)
    previous=load_request(directory)
    if previous and not applied(state,previous):raise ValueError('已有待核對資金登記，請先套用或取消')
    request={'id':uuid.uuid4().hex,'created':time.time(),**{k:str(v) for k,v in value.items()}}
    atomic_json(directory/'capital-request.json',request)
    return request


def verify_other_assets(expected,account,exclude=None):
    for k in ('PAXG','KAS'):
        if k!=exclude and account.get(k,{}).get('total',0)!=D(expected.get(k,'0')):
            raise ValueError(k+' 餘額與策略紀錄不符，請核對')


def validate_allocation(state,request,account):
    if state:
        verify_other_assets(state['expected_account'],account,'PAXG')
    if not state and request.get('source')=='pearl-handoff' and D(request['USDT'])==D(request['PAXG'])==0 and account['PEARL']['free']>0:
        value={'PAXG':D(0),'USDT':D(0)}
    else:
        value=amounts(request)
    if state and (state.get('pending') or state.get('conversion_pending')):raise ValueError('追加資金前必須先核對掛單')
    if any(v['free']!=v['total'] for v in account.values()):raise ValueError('帳戶有鎖定資金，請先核對掛單')
    for asset,key in (('PAXG','base'),('USDT','cash')):
        allocated=D(state[key]) if state else D(0)
        if allocated+value[asset]>account[asset]['free']:
            raise ValueError('手動登記數量超過實際未分配可用餘額：'+asset)
        if state:
            change=account[asset]['total']-D(state['expected_account'][asset])
            if change<0 or change>value[asset]:
                raise ValueError('帳戶變動與手動資金登記不符：'+asset)
    if state and account.get('PEARL',{}).get('total',0)<D(state['expected_account'].get('PEARL','0')):
        raise ValueError('PEARL 餘額減少，請核對')
    return value


def outside_credit(state,account):
    expected=state['expected_account']
    verify_other_assets(expected,account)
    delta=account.get('PEARL',{}).get('total',0)-D(expected.get('PEARL','0'))
    if delta<0 or any(account[k]['total']!=D(expected[k]) for k in ('PAXG','USDT')):
        raise ValueError('帳戶資產與既有帳本不一致，請核對入出金及手動交易')
    return delta


def apply(state,request,account,bid,taker_fee=0):
    if not request or applied(state,request):return state
    value=validate_allocation(state,request,account)
    updated=copy.deepcopy(state)
    gross=value['USDT']+value['PAXG']*D(str(bid))
    net=value['USDT']+value['PAXG']*D(str(bid))*(1-max(D(0),D(str(taker_fee))))
    updated['capital_basis_usdt']=str(D(state.get('capital_basis_usdt',state['initial_equity']))+gross)
    updated['base']=str(D(state['base'])+value['PAXG'])
    updated['cash']=str(D(state['cash'])+value['USDT'])
    updated.pop('waiting_for_source',None)
    updated['peak_equity']=str(D(state.get('peak_equity',state['initial_equity']))+net)
    if state.get('reward_reference_equity') is not None:
        updated['reward_reference_equity']=str(D(state['reward_reference_equity'])+net)
    updated['last_equity']=str(D(state.get('last_equity',state['initial_equity']))+net)
    updated['expected_account']={k:str(v['total']) for k,v in account.items()}
    updated['capital_epoch']=state.get('capital_epoch',0)+1
    updated.setdefault('capital_ledger',[]).append({**request,'mark_bid':str(bid),'value_usdt':str(gross),'applied_at':time.time()})
    if updated.get('halt_reason') in ('capital_exhausted','exchange_assets_zero','below_minimum_order_value'):
        updated['halt_reason']=None
    return updated


def initial_request(directory,fingerprint,account,manual):
    """Read-only handoff. Never copy PEARL, reserved USDT or a PEARL checkpoint."""
    from spot_preparation import load
    record=load(directory,fingerprint)
    if record.get('pending'):
        raise ValueError('原現貨出售結果未確認，請先執行盤點核對')
    sold=sum((D(x['filled']) for x in record['receipts'] if x['symbol']=='PEARL'),D(0))
    proceeds=sum((D(x['net']) for x in record['receipts'] if x['allocate']),D(0))
    path=directory.parent/'bigone-btc-live'/'state.json'
    if not path.exists():
        path=directory.parent/'bigone-live'/'state.json'
    if not path.exists():
        if not proceeds:return manual
        request=dict(manual or {'id':'sale-handoff','PAXG':'0','USDT':'0'})
        request.update(sale_usdt=str(proceeds),USDT=str(proceeds+D(request['USDT'])))
        return request
    old=json.loads(path.read_text(encoding='utf-8'))
    if not old['live'] or old['key_fingerprint']!=fingerprint:
        raise ValueError('API Key 與原策略帳本不符')
    if old.get('conversion_pending') or old.get('pending') or old.get('exit_requested') or old.get('halt_reason'):
        raise ValueError('原策略帳本有待核對委託或停止條件，禁止承接')
    expected=old['expected_account']
    carry=D(old['cash'])
    if (carry<0 or carry>account['USDT']['free'] or account['USDT']['total']<D(expected['USDT'])
            or account['PEARL']['total']+sold<D(expected['PEARL'])):
        raise ValueError('原策略帳本與交易所不一致，請核對後再承接')
    request=dict(manual or {'id':'pearl-handoff','PAXG':'0','USDT':'0'})
    request.update(source='pearl-handoff',carried_usdt=str(carry),sale_usdt=str(proceeds),USDT=str(carry+proceeds+D(request['USDT'])))
    return request
