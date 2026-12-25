"""Read-only price evidence for new passive entries. No account/order methods."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
import math
import time

from bigone_client import PAIRS, decimal, MarketClockUnavailable
from decision_context import remaining


def _stamp(value):
    at = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if at.tzinfo is None:
        raise ValueError('missing timezone')
    return at.timestamp()


def _price(value, tick):
    n = decimal(value)
    if n <= 0 or n > Decimal('1e12') or n % tick:
        raise ValueError('off-tick price')
    return n


def price_range(bars, now, tick):
    """P90 of close-to-next-low moves, measured in integer ticks on traded minutes."""
    if len(bars) < 21:
        raise ValueError('short history')
    boundary = int(now // 60) * 60
    prev = None
    samples = []
    for i, bar in enumerate(bars[-21:]):
        if _stamp(bar['time']) != boundary - (21-i)*60:
            raise ValueError('incomplete minute series')
        close = _price(bar['close'], tick)
        low = _price(bar['low'], tick)
        volume = decimal(bar['volume'])
        if low > close or volume < 0:
            raise ValueError('invalid minute')
        if volume and prev is not None:
            samples.append(max(0, int((prev-low)/tick)))
        prev = close if volume else None
    if len(samples) < 12:
        raise ValueError('not enough traded minutes')
    return len(samples), sorted(samples)[(len(samples)*9-1)//10]


def assess(pair, price, bid, scale, bars, trades, now, *, after_cancel=None):
    """A price touch is evidence of proximity only, never a presumed fill."""
    if pair not in PAIRS or not math.isfinite(now):
        raise ValueError('invalid pair or time')
    tick = Decimal(1).scaleb(-int(scale))
    entry, best = _price(price, tick), _price(bid, tick)
    samples, drop = price_range(bars, now, tick)
    recent = []
    for trade in trades:
        if trade.get('asset_pair_name', pair) != pair:
            raise ValueError('mixed markets')
        t = _stamp(trade.get('inserted_at') or trade.get('created_at'))
        if t > now+2:
            raise ValueError('future print')
        if not now-60 < t <= now:
            continue
        if trade['taker_side'] not in ('ASK','BID') or decimal(trade['amount']) <= 0:
            raise ValueError('invalid public trade')
        recent.append((t, _price(trade['price'], tick), trade['taker_side']))
    record = dict(samples=samples, drop_ticks=drop, prints=len(recent),
                  bid_gap_ticks=int((best-entry)/tick))
    if entry > best:
        return dict(record, status='BOOK_MOVED')
    if not recent:
        return dict(record, status='NO_RECENT_PRINT')
    newest = max(t for t,_,_ in recent)
    last = max(p for t,p,_ in recent if t == newest)
    # An ask print from before a confirmed, unfilled cancellation must
    # not serve as evidence for another attempt in the same market.
    if after_cancel is not None and (not math.isfinite(after_cancel) or after_cancel>now+2):
        raise ValueError('inconsistent cancellation time')
    fresh = after_cancel is not None and after_cancel > now-60
    sales = [p for t,p,s in recent if s=='ASK' and (not fresh or t>after_cancel)]
    record['after_zero_cancel']=fresh
    record.update(last_gap_ticks=int((last-entry)/tick), sell_prints=len(sales),
                  latest_age_s=round(now-newest,3))
    if not sales:
        return dict(record, status='WAIT_FRESH_SELL' if fresh else 'NO_RECENT_SELL')
    record['sell_gap_ticks'] = int((min(sales)-entry)/tick)
    # Keep the fee-cleared price intact. One tick covers limit rounding.
    gap = max(0, record['bid_gap_ticks'], record['last_gap_ticks'], record['sell_gap_ticks'])
    return dict(record, required_ticks=gap, status='NEAR' if gap <= drop+1 else 'TOO_FAR')


def check_entry(client, payload, bid, rules, bars, deadline, *, after_cancel=None):
    """Only called for a qualified new buy. Shorten the public read budget, never extend it."""
    if payload['side'] != 'BID':
        raise ValueError('entry check requires BID')
    pair = payload['asset_pair_name']
    if pair not in PAIRS or rules['name'] != pair:
        raise ValueError('wrong market')
    old = client.deadline
    start = time.monotonic()
    limit = min(t for t in (old, deadline, start+2.5) if t is not None)
    try:
        client.deadline = limit
        remaining(limit)
        prints = client.request('/asset_pairs/'+pair+'/trades')
        now = client.exchange_time()
        remaining(limit)
        return assess(pair, payload['price'], bid, rules['quote_scale'], bars, prints, now, after_cancel=after_cancel)
    except MarketClockUnavailable:
        raise
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError, KeyError,
            OverflowError, InvalidOperation):
        # A failed public read neither retries an order nor relaxes the price.
        remaining(deadline)
        return {'status':'UNAVAILABLE'}
    finally:
        client.deadline = old


def wait_reason(record):
    status = record['status']
    if status == 'NEAR':
        return ''
    if status == 'TOO_FAR':
        return (f"暫不掛買單，成交距離 {record['required_ticks']} 檔，"
                f"近期一分鐘回落 {record['drop_ticks']} 檔加一檔容差")
    return {'NO_RECENT_PRINT':'近 60 秒無公開成交，等候下一輪',
            'WAIT_FRESH_SELL':'上次買單零成交撤銷後尚無新主動賣出，等待新成交',
            'NO_RECENT_SELL':'近 60 秒無主動賣出成交，暫不掛買單',
            'BOOK_MOVED':'限價已超過買一，等候新報價'}.get(status,
            '逐筆成交或分鐘資料不足，暫不掛買單')
