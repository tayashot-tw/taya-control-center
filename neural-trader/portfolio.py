"""Dual USDT portfolio with per-market inventory, reward and eligibility traces."""
from bigone_client import quote_levels, D, PAIR, PAIRS, decimal, asset, neural_plan, sizing_bounds, MarketDataUnavailable
import fill_memory
import risk_controls
import time


def quantity(state,pair):
    symbol=asset(pair)
    return decimal(state['base'] if pair==PAIR else state.get('positions',{}).get(symbol,'0'))


def position_update(state,pair,base,cash,intent=None):
    if min(base,cash)<0:
        raise RuntimeError('策略餘額不足')
    prev_base=quantity(state,pair)
    prev_cash=decimal(state['cash'])
    memory=track(state,pair)
    if intent:
        memory['cash']=state['cash']
        fill_memory.record_fill(memory,intent,base,cash,time.time())
        if pair!=PAIR:
            memory.pop('cash',None)
    risk_controls.record_position_cost(memory,prev_base,prev_cash,base,cash,intent)
    memory['flow']=str(decimal(memory.get('flow',0))+cash-decimal(state['cash']))
    memory['base']=str(base)
    if pair!=PAIR:
        state.setdefault('positions',{})[asset(pair)]=str(base)
    state['cash']=str(cash)


def track(state,pair):
    if pair==PAIR:
        return state
    memory=state.setdefault('tracks',{}).setdefault(pair,{})
    memory.update(base=str(quantity(state,pair)),capital_epoch=state.get('capital_epoch',0))
    return memory


def held(state):
    return [p for p in PAIRS if quantity(state,p)>0]


def check_universe(state,enabled):
    if PAIR not in enabled or not set(enabled)<=set(PAIRS):
        raise ValueError('不支援的交易對')
    if state:
        if any(k!='KAS' for k in state.get('positions',{})) or any(quantity(state,p)<0 for p in PAIRS):
            raise ValueError('帳本持倉異常')
        missing=set(held(state))-set(enabled)
        if missing:
            raise ValueError('帳本持有停用市場資產，需先核對')


def value(state,bids):
    total=decimal(state['cash'])
    for pair in held(state):
        bid=decimal(bids[pair])
        if bid<=0:
            raise ValueError('持倉報價異常')
        fees=state.get('rates',{}).get(pair,state.get('trading_fees',{}))
        total+=quantity(state,pair)*bid*(1-max(D(0),decimal(fees.get('taker_fee_rate',0))))
    return total


def book(client,pair):
    asset(pair)
    data=client.request('/asset_pairs/'+pair+'/depth',query={'limit':5})
    return quote_levels(data, pair, depth=True)


def wide_spread(bid,ask):
    return ask > bid*D('1.01')


def weak_repeated_buy(decision):
    history=decision.get('recent_execution_context') or {}
    baseline=history.get('buy_baseline') or {}
    return (decision['side']=='BUY' and bool(baseline.get('persistent'))
            and decision['directional_strength']<=baseline['median_buy'])


def confirmed_mark(client,pair):
    # Cross-check a thin ticker against a fresh book before valuing holdings.
    # A real price drop with a normal spread still goes straight to stop checks.
    b,a=client.ticker(pair) if pair!=PAIR else client.ticker()
    if wide_spread(b,a):
        b,a,_=book(client,pair)
    return b,a


def pullback_range(bars):
    """90th percentile of observed 5-minute pullbacks, using only closed bars."""
    window=bars[-61:]
    if len(window)<50 or not all('low' in c for c in window):
        return None
    lows=[decimal(c['low']) for c in window]
    closes=[decimal(c['close']) for c in window]
    if any(not 0<low<=close for low,close in zip(lows,closes)):
        raise MarketDataUnavailable('分時最低價異常')
    drops=sorted(max(D(0),1-min(lows[i+1:i+6])/closes[i]) for i in range(len(window)-5))
    return drops[(9*len(drops)-1)//10]


def resellable(base, amount, price, rules):
    maker=max(D(0),decimal(rules['maker_fee_rate']))
    return sizing_bounds('SELL',base+amount*(1-maker),D(0),price,rules)['feasible']


def bid_window(bid, tick, cap, floor5, drop):
    """Exact tick overlap of the existing fee and reach tests. Diagnostic only."""
    from decimal import ROUND_CEILING, ROUND_FLOOR
    if cap is None or floor5 is None or drop is None:
        return dict(fee_bid_max=None,reach_bid_min=None,window_gap_ticks=None)
    high=min(bid,decimal(cap)).quantize(tick,rounding=ROUND_FLOOR)
    low=max(tick,decimal(floor5),bid-bid*drop-tick).quantize(tick,rounding=ROUND_CEILING)
    return dict(fee_bid_max=str(high),reach_bid_min=str(low),
                window_gap_ticks=max(0,int((low-high)/tick)))


def rank(decision,base,cash,quote,rules,bars,*,total_equity=None,risk_policy=None,hourly_bars=None):
    """Compare a historical movement proxy with crossing and two-sided fees.
    Never veto a neural sell due to negative momentum or a sunk entry fee.
    """
    b,a,depth=quote
    spread=(a-b)/b
    maker=max(D(0),decimal(rules['maker_fee_rate']))
    taker=max(D(0),decimal(rules['taker_fee_rate']))
    # Apply fees to received assets on both legs, using the higher exit fee.
    cost=(1+spread)/((1-maker)*(1-max(taker,maker)))-1
    closes=[decimal(c['close']) for c in bars[-61:]]
    if len(closes)<16 or min(closes)<=0:
        raise ValueError('分時行情樣本不足')
    # Median of rolling 15-minute absolute moves over the last hour.
    from statistics import median
    changes=[y/x-1 for x,y in zip(closes,closes[15:])]
    move=median(map(abs,changes))
    trend=median(changes)
    strength=decimal(decision.get('evidence_confidence',0))
    if not 0<=strength<=1:
        raise ValueError('訊號可信度異常')
    side=decision['side']
    short=closes[-1]/closes[-6]-1
    quarter=closes[-1]/closes[-16]-1
    # A scenario, not a predicted fill. Never count a decline as upside.
    # Cap the 5m/15m continuation by typical magnitude and confidence.
    upside=max(D(0),min(short,quarter,move))*strength
    swing_mode=False
    h1_ret=None
    h4_ret=None
    if (side=='BUY' and move<cost and hourly_bars and len(hourly_bars)>=13):
        h_closes=[decimal(c['close']) for c in hourly_bars[-25:]]
        if len(h_closes)>=13 and min(h_closes)>0:
            h1_ret=h_closes[-1]/h_closes[-2]-1
            h4_ret=h_closes[-1]/h_closes[-5]-1
            h4_changes=[y/x-1 for x,y in zip(h_closes,h_closes[4:])]
            h4_move=median(map(abs,h4_changes))
            if h1_ret>0 and h4_ret>0 and short>=-D('0.0015'):
                swing_upside=max(D(0),min(h4_ret,h4_move))*strength
                if swing_upside>upside:
                    upside=swing_upside
                    swing_mode=True
    scenario_bid=b*(1+upside)
    after_fees=(1-maker)*(1-max(maker,taker))
    tick=D(1).scaleb(-int(rules['quote_scale']))
    mid=(a+b)/2
    adjusted=dict(decision)
    if side=='BUY' and upside>0:
        # Approach the bid only as far as net proceeds allow. Reserve one
        # full price tick. Never bid below the network's proposed range.
        ceiling=min(b,scenario_bid*after_fees-tick)
        required=max(D('.5'),(1-ceiling/mid)*10000)
        adjusted['limit_offset_bps']=min(decimal(decision['limit_offset_bps']),required)
    elif side=='SELL':
        # Keep passive neural sells near the ask (<= +5 bps behind ask) instead of 40-66 bps away.
        near_ask_bps=max(D('.5'),spread*D('5000')+D('5'))
        if short<0:
            adjusted['limit_offset_bps']=D('.5') if quarter<=0 else min(near_ask_bps,max(D('.5'),decimal(decision['limit_offset_bps'])/2))
        else:
            adjusted['limit_offset_bps']=min(decimal(decision['limit_offset_bps']),near_ask_bps)
    payload,meta=neural_plan(adjusted,base,cash,b,a,rules,buy_depth=depth)
    cap_why=''
    if payload and side=='BUY' and risk_policy and total_equity is not None:
        payload,cap_why,cap_meta=risk_controls.apply_position_cap(
            payload,base,b,total_equity,rules,risk_policy)
        meta.update(cap_meta)
    # A second ranking can use a different book. Don't inherit diagnostics
    # from the first quote if the replacement has no feasible quantity.
    meta.setdefault('depth_reduced',False)
    meta.setdefault('before_depth_amount',None)
    meta.update(reach_floor=None, outside_pullback=False, bid_gap_pct=None, pullback_p90_pct=None)
    meta.update(minute_p90_pct=None, outside_minute=False)
    edge=move*strength-cost
    room=None
    distant=False
    drop=None
    if payload and side=='BUY':
        # Compare rounded passive entry with a future BID, not a future mid.
        # This includes the exit spread once. Full crossing cost remains visible.
        entry=decimal(payload['price'])
        room=scenario_bid*after_fees-entry
        edge=room/entry
        reach=pullback_range(bars)
        if reach is not None:
            # Allow one tick for quote rounding. Reject unreachable bids
            # rather than lifting the price above the net fee ceiling.
            gap=max(D(0),b-entry)
            distant=gap>b*reach+tick
            meta.update(bid_gap_pct=round(float(gap/b*100),6),
                        pullback_p90_pct=round(float(reach*100),6),
                        outside_pullback=distant,reach_floor=str(b*(1-reach)-tick))
        # New orders and replacements only. Keep previously queued orders
        # governed by the original fee ceiling, hard reach floor and size policy.
        history=(decision.get('recent_execution_context') or {}).get('minute_bid_range') or {}
        if history.get('samples',0)>=24:
            drop=decimal(history['p90'])
            if not 0<=drop<=1:
                raise ValueError('買一回落統計異常')
            meta.update(minute_p90_pct=round(float(drop*100),6),
                        outside_minute=b-entry>b*drop+tick)
    meta.update(short_return_pct=round(float(short*100),5),quarter_return_pct=round(float(quarter*100),5),
                swing_mode=swing_mode,
                h1_return_pct=round(float(h1_ret*100),5) if h1_ret is not None else None,
                h4_return_pct=round(float(h4_ret*100),5) if h4_ret is not None else None,
                effective_offset_bps=float(adjusted['limit_offset_bps']) if side in ('BUY','SELL') else None,
                net_room_pct=round(float(edge*100),5) if room is not None else None,
                scenario_bid=str(scenario_bid) if room is not None else None,
                buy_ceiling=str(scenario_bid*after_fees-tick) if side=='BUY' and upside>0 else None)

    meta.update(bid_window(b,tick,meta['buy_ceiling'],meta['reach_floor'],drop))
    why=''
    repeated=weak_repeated_buy(decision)
    if wide_spread(b,a):why='價差超過 1%'
    elif side=='HOLD':why='神經元觀望'
    elif cap_why:why=cap_why
    elif not payload:why='未達最低額或餘額不足'
    elif depth<decimal(payload['amount'])*decimal(payload['price']):why='一檔深度不足'
    elif side=='BUY' and not swing_mode and (short<=0 or quarter<=0):why='5 分鐘與 15 分鐘走勢未同步轉強'
    elif side=='BUY' and (upside<=0 or room is None or room<tick):why='限價扣除雙邊費用後不足一個價位'
    elif repeated:why='近期訊號偏買，本次買入強度未超過中位數'
    elif distant:
        why=f"限價低於買一 {meta['bid_gap_pct']:.3f}%，超過近期 5 分鐘回落範圍 {meta['pullback_p90_pct']:.3f}%"
    elif side=='BUY' and meta['outside_minute']:
        why='限價超過近期 60 秒買一回落範圍，等待新報價'
    elif side=='BUY' and not resellable(base,decimal(payload['amount']),min(b,decimal(payload['price'])),rules):
        why='扣費後持倉不足最低賣出單額'
    meta.update(weak_repeated_buy=repeated,trend_pct=round(float(trend*100),5))
    if repeated and why not in ('近期訊號偏買，本次買入強度未超過中位數','價差超過 1%'):
        why+='；買訊未超過近期中位數'
    if why and meta['window_gap_ticks']:
        why+=f" · 費後買價上限低於回落範圍 {meta['window_gap_ticks']} 檔"
    return {'side':side,'spread_pct':round(float(spread*100),4),'cost_pct':round(float(cost*100),4),
            'short_pct':meta['short_return_pct'],'quarter_pct':meta['quarter_return_pct'],
            'net_room_pct':meta['net_room_pct'],'move_pct':round(float(move*100),4),'edge_pct':round(float(edge*100),5),
            'depth_usdt':round(float(depth),3),'minimum':str(rules['min_quote_value']),
            'eligible':not why,'reason':why},None if why else payload,meta


def choose(rows,pending,last_pair,last_change,now):
    # Never replace an outstanding intent with an order in another market.
    if pending:
        return pending['payload']['asset_pair_name']
    viable=[p for p,r in rows.items() if r.get('enabled') and r['eligible']]
    if not viable:
        return None
    sells=[p for p in viable if rows[p]['side']=='SELL']
    if sells:
        return max(sells,key=lambda p:rows[p]['edge_pct'])
    if last_pair and now-last_change<300:
        return last_pair if last_pair in viable else None
    return max(viable,key=lambda p:rows[p]['edge_pct'])
