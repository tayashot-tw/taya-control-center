"""Read the strategy event journal, independent of the short decision feed."""
from collections import deque
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import json
import os
import threading

PAIRS = ('PAXG-USDT', 'KAS-USDT')
LIMIT = 40


def _positive(value):
    number = Decimal(str(value))
    if not number.is_finite() or not -12 <= number.adjusted() <= 12 or number <= 0:
        raise ValueError('invalid order field')
    if len(number.as_tuple().digits) > 18:
        raise ValueError('invalid order precision')
    return format(number, 'f')


class Journal:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset(None)

    def reset(self, key):
        self.key = key
        self.offset = 0
        self.stamp = None
        self.rows = deque(maxlen=LIMIT)
        self.active = None
        self.partial = False

    def ingest(self, event, live):
        if event.get('live') is not live:
            return
        pair = event.get('pair')
        decision = event.get('decision') or {}
        action = decision.get('pending_order_action')
        order = event.get('order')
        if not order and action not in ('CANCEL', 'KEEP'):
            if action == 'NONE':
                self.active = None
            return
        if pair not in PAIRS:
            self.active = None
            return
        timestamp = datetime.fromisoformat(event['time'])
        if timestamp.tzinfo is None:
            raise ValueError('missing time zone')
        stamp = int(timestamp.timestamp() * 1000)
        scope = (pair, event.get('capital_epoch'))
        # A cancel and its replacement can share the same decision. Record the
        # prior limit before considering a new one. Never use a proposed price.
        if action in ('CANCEL', 'KEEP'):
            previous = self.active[1] if self.active and self.active[0] == scope else {}
            detail={}
            if action=='CANCEL' and previous:
                code=decision.get('cancel_reason')
                if code in ('TREND_LOST','ABOVE_NET_CEILING','BELOW_REACH_FLOOR',
                            'RESIZE','REPRICE','SIDE_CHANGED',
                            'TP_BELOW_THRESHOLD','ABOVE_POSITION_CAP',
                            'TRAILING_STOP_CLEARED','STOP_LOSS_RECOVERED',
                            'RISK_ESCALATE_MARKETABLE','RISK_REPRICE_DOWN'):
                    detail['reason']=code
                terminal=decision.get('cancel_final_state')
                if (terminal in ('CANCELLED','CANCELED','FILLED','REJECTED')
                        and decision.get('cancel_price')==previous['price']
                        and decision.get('cancel_amount')==previous['amount']):
                    amount=Decimal(str(decision.get('cancel_filled')))
                    size=Decimal(previous['amount'])
                    if (amount.is_finite() and 0<=amount<=size and
                            (terminal!='FILLED' or amount==size) and
                            (terminal!='REJECTED' or amount==0)):
                        detail['final_state']=terminal
                        detail['filled']='0' if not amount else _positive(amount)
            self.rows.appendleft(dict(t=stamp, pair=pair, action=action, **previous, **detail))
            if action == 'CANCEL' or not previous:
                self.active = None
        if order:
            self.active = None
            if order.get('asset_pair_name') != pair or order.get('side') not in ('BID', 'ASK'):
                raise ValueError('invalid order identity')
            public = dict(side=order['side'], price=_positive(order['price']),
                          amount=_positive(order['amount']))
            self.rows.appendleft(dict(t=stamp, pair=pair, action='NEW', **public))
            self.active = (scope, public)

    def read(self, path, live):
        with self.lock, path.open('rb') as stream:
            stat = os.fstat(stream.fileno())
            key = (stat.st_dev, stat.st_ino, live)
            if (key != self.key or stat.st_size < self.offset or
                    (stat.st_size == self.offset and self.stamp != stat.st_mtime_ns)):
                self.reset(key)
            stream.seek(self.offset)
            while stream.tell() < stat.st_size:
                line = stream.readline()
                if not line.endswith(b'\n'):
                    break  # Retry an unfinished append on the next snapshot.
                try:
                    self.ingest(json.loads(line), live)
                except (ValueError, KeyError, TypeError, AttributeError, InvalidOperation, OverflowError):
                    self.active = None
                    self.partial = True
                self.offset = stream.tell()
            self.stamp = stat.st_mtime_ns
            return {'rows': list(self.rows), 'partial': self.partial}


@lru_cache(maxsize=4)
def _reader(path, live):
    return Journal()


def recent_orders(directory, live):
    path = directory / 'events.jsonl'
    try:
        return _reader(path, live).read(path, live)
    except OSError:
        return {'rows': [], 'partial': True}
