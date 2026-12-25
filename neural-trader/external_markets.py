"""Public spot trends only. Never carries credentials or places orders."""
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.error import HTTPError
from urllib.request import Request, urlopen

PERIODS = {'15m': 900, '1h': 3600, '1d': 86400}
READ_WINDOW = 3.5  # seconds per parallel batch, including slow DNS or a stalled read


def get_json(url):
    with urlopen(Request(url, headers={'User-Agent': 'TAYA-PAXG-Trends/1.0'}), timeout=3) as response:
        return json.loads(response.read(2_000_000))


def trend(rows, seconds, now):
    """Validate sorted, continuous CLOSED bars; return one-bar and 8-bar returns."""
    bars = sorted((float(t), float(c)) for t, c in rows if float(t)+seconds <= now)
    if len(bars) < 9:
        raise ValueError('insufficient_closed_bars')
    bars = bars[-9:]
    if (any(not math.isfinite(t+c) or t % seconds or c <= 0 for t, c in bars)
            or any(b[0]-a[0] != seconds for a, b in zip(bars, bars[1:]))
            or not 0 <= now-(bars[-1][0]+seconds) < seconds):
        raise ValueError('stale_or_invalid_bars')
    moves = {'return_1': bars[-1][1]/bars[-2][1]-1,
             'return_8': bars[-1][1]/bars[0][1]-1}
    if not all(math.isfinite(value) for value in moves.values()):
        raise ValueError('invalid_return')
    return {'closed_at': bars[-1][0]+seconds, **moves}


class ExternalMarkets:
    def __init__(self, fetch=get_json, clock=time.time, pair='PAXG-USDT'):
        from bigone_client import asset
        self.base=asset(pair)
        # Use the public spot feed observed to work for each exact USDT pair.
        # One fallback per period, never more than two votes on the same bar.
        self.venues=('Binance' if self.base=='PAXG' else 'MEXC','LBank')
        self.fetch, self.clock = fetch, clock
        self._closed = {}
        self._retry = {}

    def _lbank_rows(self, period, now):
        # LBank day1 starts at 00:00 UTC+8. Build each UTC day's close
        # from six consecutive 4h candles, checking the entire input window.
        interval = {'15m': 'minute15', '1h': 'hour1', '1d': 'hour4'}[period]
        seconds = PERIODS[period]
        group = 6 if period == '1d' else 1
        step = seconds // group
        start = (int(now) // seconds - 9) * seconds
        count = 9 * group
        data = self.fetch(f'https://api.lbank.info/v2/kline.do?symbol={self.base.lower()}_usdt'
                          f'&size={count}&type={interval}&time={start}')
        if data.get('result') != 'true' or data.get('error_code') != 0:
            raise ValueError('api_error')
        rows = sorted((float(r[0]), float(r[4])) for r in data['data'])
        if len(rows) != count or any(t != start + i * step or not math.isfinite(c) or c <= 0
                                     for i, (t, c) in enumerate(rows)):
            raise ValueError('invalid_lbank_window')
        return [(rows[i][0], rows[i + group - 1][1]) for i in range(0, count, group)]

    def _read(self, venue, period, now):
        seconds = PERIODS[period]
        if venue == 'Binance':
            if self.base != 'PAXG':
                raise ValueError('wrong_market')
            data=self.fetch('https://data-api.binance.vision/api/v3/klines?symbol=PAXGUSDT'
                            f'&interval={period}&limit=12')
            if not isinstance(data,list) or not data or any(
                    not isinstance(r,list) or len(r)<7 or type(r[0]) is not int or
                    type(r[6]) is not int or r[6]!=r[0]+seconds*1000-1 for r in data):
                raise ValueError('invalid_binance_window')
            rows=[(r[0]/1000, r[4]) for r in data]
        elif venue == 'MEXC':
            interval = '60m' if period == '1h' else period
            data = self.fetch(f'https://api.mexc.com/api/v3/klines?symbol={self.base}USDT&interval='+interval+'&limit=12')
            rows = [(float(r[0])/1000, r[4]) for r in data]
        elif venue == 'CoinEx':
            interval = {'15m': '15min', '1h': '1hour', '1d': '1day'}[period]
            data = self.fetch(f'https://api.coinex.com/v2/spot/kline?market={self.base}USDT&period='+interval+'&limit=12')
            if data.get('code') != 0:
                raise ValueError('api_error')
            if any(r.get('market') != self.base+'USDT' for r in data['data']):
                raise ValueError('wrong_market')
            rows = [(float(r['created_at'])/1000, r['close']) for r in data['data']]
        elif venue == 'LBank':
            rows = self._lbank_rows(period, now)
        else:
            raise ValueError('unknown_venue')
        return trend(rows, seconds, now)

    def snapshot(self):
        # The exchange clock may use the network. Sample it once, on the caller,
        # so all requests use the same cut-off even across a candle boundary.
        now = self.clock()
        sources = {}
        self._collect(sources, now, ((v, p) for v in self.venues for p in PERIODS))
        missing = [p for p in PERIODS if any(sources[v][p]['status']!='ok' for v in self.venues)]
        if missing:
            self._collect(sources, now, (('CoinEx', p) for p in missing))
        return {'primary': 'BigONE', 'external_input_weight': .2,
                'observed_at': now, 'sources': sources}

    def _collect(self, sources, now, requests):
        # Reuse only a closed bar that still covers this interval. A venue
        # failure cannot carry a stale observation into the new interval.
        pool = ThreadPoolExecutor(max_workers=6)
        try:
            jobs = {}
            for venue, period in requests:
                entry = sources.setdefault(venue, {})
                key = venue, period
                cached = self._closed.get(key)
                retry_at = self._retry.get(key, (0, 0))[0]
                if cached and 0 <= now - cached['closed_at'] < PERIODS[period]:
                    entry[period] = {'status':'ok', 'cached':True, **cached}
                elif 0 < retry_at - now <= 300:
                    entry[period] = {'status':'unavailable', 'reason':'retry_wait'}
                else:
                    jobs[key] = pool.submit(self._read, venue, period, now)
            done, _ = wait(jobs.values(), timeout=READ_WINDOW)
            for (venue, period), future in jobs.items():
                key = venue, period
                entry = sources[venue]
                try:
                    if future not in done:
                        raise TimeoutError()
                    bar = future.result()
                    if not 0 <= now - bar['closed_at'] < PERIODS[period]:
                        raise ValueError('waiting_for_closed_bar')
                    self._closed[key] = bar
                    self._retry.pop(key, None)
                    entry[period] = {'status':'ok', **bar}
                except Exception as exc:
                    self._closed.pop(key, None)
                    failures = min(5, self._retry.get(key, (0, 0))[1] + 1)
                    self._retry[key] = (now + min(300, 30 * 2**(failures-1)), failures)
                    reason = 'invalid_bars' if isinstance(exc, ValueError) else 'network'
                    if isinstance(exc, HTTPError):
                        reason = 'http_' + str(exc.code)
                        exc.close()
                    entry[period] = {'status':'unavailable', 'reason':reason}
        finally:
            # A timed-out worker only computes a value. Only the caller can
            # update the cache, so a late reply cannot replace newer data.
            pool.shutdown(wait=False, cancel_futures=True)


def reference_image(image, snapshot):
    """Bounded sensory influence, not an imposed BUY/SELL vote. BigONE retains >=80%."""
    import numpy as np
    result = image.copy()
    if not snapshot:
        return result
    for index, period in enumerate(PERIODS):
        values = [s[period] for s in snapshot['sources'].values()
                  if s.get(period, {}).get('status') == 'ok']
        if not values:
            continue
        for j, key in enumerate(('return_1', 'return_8')):
            value = float(np.median([v[key] for v in values]))
            if not math.isfinite(value):
                continue
            signal = .5+.5*math.tanh(value/.03)
            row = 14+index*4+j*2
            result[row:row+2] = .8*result[row:row+2]+.2*signal
    return result
