"""Strict public stream projection. Only selected strategy amounts, no identifiers, order details or host data."""
import math
from bigone_client import ACTIVE_PAIRS

GROUPS=('視網膜','視覺中繼','KC','左 DNp20','右 DNp20','Gate','PAM11','PPL101')


def number(value,maximum=1e18):
    try:
        value=float(value)
        return value if math.isfinite(value) and 0<=value<=maximum else None
    except (ValueError,TypeError,OverflowError):
        return None


def symbol(pair):
    return 'PAXG' if pair=='PAXG-USDT' else 'KAS' if pair=='KAS-USDT' else None


def public_portfolio(data):
    """Only strategy positions and public quotes, never the full dashboard."""
    dual=data.get('dual') or {}
    state=data.get('state') or {}
    if not dual or state.get('live') is not (data.get('mode')=='live'):
        return None
    if dual.get('active_pairs'):
        active_pairs=dual['active_pairs']
    elif any(k=='PAXG-USDT' for k in (*(dual.get('rows') or {}),*(dual.get('quotes') or {}))):
        active_pairs=['PAXG-USDT','KAS-USDT']
    else:
        active_pairs=list(ACTIVE_PAIRS)
    assets=[symbol(p) for p in active_pairs if symbol(p)]
    if not assets:
        assets=['KAS']
    markets={}
    for a in assets:
        pair=a+'-USDT'
        q=(dual.get('quotes') or {}).get(pair) or {}
        row=(dual.get('rows') or {}).get(pair) or {}
        action=row.get('action')
        bid=number(q.get('bid'))
        ask=number(q.get('ask'))
        valid=bid and ask and bid<=ask and not q.get('unavailable')
        bars=(q.get('series') or {}).get('candles') or []
        values=bars[1] if isinstance(bars,list) and len(bars)==2 and isinstance(bars[1],list) else []
        markets[a]=dict(time=number(q.get('time')) if valid else None,
            bid=bid if valid else None,ask=ask if valid else None,
            bars=[number(v) for v in values[-40:]] if valid else [],
            pending=state.get('pending') is True and dual.get('order_pair')==pair,
            amount=number((dual.get('positions') or {}).get(a)),
            action=action if action in ('BUY','SELL','HOLD') else None)
    return dict(at=number(dual.get('time')),focus=symbol(dual.get('focus')),
                assets=assets,cash=number(state.get('cash')),interval=number(dual.get('interval'),3600),
                markets=markets)


def project(data):
    state=data.get('state') or {}
    decision=state.get('last_decision') or {}
    reward=decision.get('reward_signal') or {}
    runtime=data.get('runtime') or {}
    phase=runtime.get('phase')
    phases={'starting','loading_brain','waiting','waiting_order','computing','ordering',
            'profit_exit','reconciling','halted','stopped','error','network_wait','reconnecting','decision_timeout'}
    frames=[]
    activity=data.get('neural_activity') or {}
    if activity.get('source')=='measured_gpu_lif':
        for f in activity.get('frames',[])[-24:]:
            frames.append({'asset':symbol(f.get('pair')), 'observed_at':number(f.get('observed_at')),
                'simulation_ms':number(f.get('simulation_ms')),
                'total_spikes':number(f.get('total_spikes')),
                'groups_hz':{key:number((f.get('groups_hz') or {}).get(key),5000) for key in GROUPS},
                'sample_counts':[number(v,1000) for v in f.get('sample_counts',[])[:96]]})
    market=data.get('market') or {}
    bars=[]
    for c in market.get('candles',[])[-100:]:
        close=number(c.get('close'))
        if close is not None:bars.append(close)
    return {'schema':'public-neural-stream-v1','portfolio':public_portfolio(data),
            'decision_asset':symbol(decision.get('pair')),'time':number(data.get('server_time')),
            'phase':phase if phase in phases else 'unknown','heartbeat':number(runtime.get('time')),
            'mode':'live' if data.get('mode')=='live' else 'paper',
            'side':decision.get('side') if decision.get('side') in ('BUY','SELL','HOLD') else None,
            'left_hz':number(decision.get('left_hz'),5000),'right_hz':number(decision.get('right_hz'),5000),
            'gate_spikes':number(decision.get('gate_spikes')),
            'reward_kind':reward.get('kind') if reward.get('kind') in ('REWARD','PUNISHMENT','NEUTRAL') else None,
            'reward_strength':number(abs(reward.get('value',0)),1) if isinstance(reward.get('value',0),(int,float)) else None,
            'bars':bars,'market_time':number(market.get('time')),
            'activity':frames}
