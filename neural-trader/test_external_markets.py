import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import numpy as np
from external_markets import trend, reference_image, ExternalMarkets


class ExternalChecks(unittest.TestCase):
    def test_closed_values_expire_at_boundary_and_failures_never_reuse_them(self):
        t = [86400]
        calls = []
        client = ExternalMarkets(clock=lambda:t[0])
        def read(venue,period,now):
            calls.append((venue,period))
            if now >= 87300:
                raise TimeoutError()
            return {'closed_at':86400,'return_1':.01,'return_8':.02}
        client._read = read
        first = client.snapshot()
        self.assertEqual(len(calls),6)
        first['sources']['Binance']['15m']['return_1'] = 99
        t[0] += 899
        self.assertEqual(client.snapshot()['sources']['Binance']['15m']['return_1'], .01)
        self.assertEqual(len(calls),6)
        t[0] += 1
        self.assertEqual(client.snapshot()['sources']['Binance']['15m']['status'],'unavailable')
        self.assertEqual(len(calls),9)
        t[0] += 10
        snapshot = client.snapshot()['sources']['Binance']
        self.assertEqual(snapshot['15m']['reason'], 'retry_wait')
        self.assertTrue(snapshot['1h']['cached'])
        self.assertEqual(len(calls),9)
        t[0] += 20
        client.snapshot()
        self.assertEqual(len(calls),12)

    def test_single_clock_sample_before_parallel_fetch_and_fallback(self):
        started = []
        reads = []
        def clock():
            started.append(threading.get_ident())
            return 86400 + 899
        def read(venue, period, now):
            reads.append((venue, period, now, len(started)))
            if venue == 'LBank' and period == '15m':
                raise TimeoutError()
            return {'closed_at':86400,'return_1':.01,'return_8':.02}
        client = ExternalMarkets(clock=clock)
        client._read = read
        data = client.snapshot()
        self.assertEqual(started, [threading.get_ident()])
        self.assertEqual(len(reads), 7)
        self.assertEqual({r[2:] for r in reads}, {(87299, 1)})
        self.assertEqual(list(data['sources']['CoinEx']), ['15m'])
        self.assertEqual(data['observed_at'], 87299)

    def test_missing_primary_period_uses_fallback_until_recovery(self):
        now = [10*86400]
        calls = []
        def read(venue, period, timestamp):
            calls.append((venue, period))
            if (venue, period) in [('LBank','1h'), ('Binance','1h')] and timestamp == 10*86400:
                raise ValueError('invalid_bars')
            return {'closed_at':10*86400,'return_1':.01,'return_8':.02}
        client = ExternalMarkets(clock=lambda:now[0])
        client._read = read
        first = client.snapshot()['sources']
        self.assertEqual(list(first['CoinEx']), ['1h'])
        self.assertEqual(first['LBank']['1h']['reason'], 'invalid_bars')
        now[0] += 10
        retry = client.snapshot()['sources']
        self.assertEqual(retry['LBank']['1h']['reason'], 'retry_wait')
        self.assertTrue(retry['CoinEx']['1h']['cached'])
        now[0] += 20
        recovered = client.snapshot()['sources']
        self.assertNotIn('CoinEx', recovered)
        self.assertEqual(recovered['LBank']['1h']['status'], 'ok')
        self.assertEqual([p for v,p in calls if v == 'CoinEx'], ['1h'])

    def test_lbank_spot_uses_full_utc_days_and_completed_bars(self):
        now = 12*86400 + 86399
        for period, interval, seconds, group in (
                ('15m','minute15',900,1), ('1h','hour1',3600,1), ('1d','hour4',86400,6)):
            with self.subTest(period=period):
                start = (now//seconds - 9) * seconds
                rows = [[start + i*(seconds//group),0,0,0,100+i,1] for i in range(group*9)]
                seen = []
                def fetch(url):
                    seen.append(urlsplit(url))
                    return {'result':'true','error_code':0,'data':rows}
                client = ExternalMarkets(fetch=fetch)
                bar = client._read('LBank', period, now)
                self.assertEqual(seen[0].netloc, 'api.lbank.info')
                self.assertEqual(parse_qs(seen[0].query), {
                    'symbol':['paxg_usdt'], 'size':[str(9*group)],
                    'type':[interval], 'time':[str(start)]})
                self.assertEqual(bar['closed_at'], (now//seconds)*seconds)
                self.assertAlmostEqual(bar['return_8'], (99+9*group)/(99+group)-1)
                self.assertAlmostEqual(bar['return_1'], (99+9*group)/(99+8*group)-1)
                rows[1][0] += 1
                with self.assertRaises(ValueError):
                    client._read('LBank', period, now)
                rows.pop(1)
                with self.assertRaises(ValueError):
                    client._read('LBank', period, now)

    def test_slow_workers_cannot_replace_cache_after_timeout(self):
        release = threading.Event()
        def read(venue, period, now):
            release.wait(2)
            return {'closed_at':86400,'return_1':.01,'return_8':.02}
        client = ExternalMarkets(clock=lambda:86401)
        client._read = read
        try:
            with patch('external_markets.READ_WINDOW', .01):
                data = client.snapshot()
            self.assertEqual(set(data['sources']), {'Binance','CoinEx','LBank'})
            self.assertTrue(all(v['status']=='unavailable' for s in data['sources'].values()
                                for v in s.values()))
        finally:
            release.set()
        self.assertFalse(client._closed)

    def test_closed_continuous_fresh_only(self):
        rows=[(i*900, 100+i) for i in range(12)]
        result=trend(rows,900,11*900+100)
        self.assertEqual(result['closed_at'],11*900)
        self.assertAlmostEqual(result['return_1'],110/109-1)
        for bad in (rows[:-4], rows[:5]+rows[6:], [(t, 0) for t,c in rows],
                    [(t+1, c) for t,c in rows], rows[:-2],
                    [(t, 1e-310 if i == 9 else c) for i,(t,c) in enumerate(rows)]):
            with self.assertRaises(ValueError): trend(bad,900,11*900+100)
        with self.assertRaises(ValueError): trend(rows,900,20*900)

    def test_missing_sources_leave_primary_unchanged(self):
        image=np.full((180,320),.4,dtype=np.float32)
        np.testing.assert_array_equal(reference_image(image,{'sources':{}}),image)
        def offline(url): raise TimeoutError()
        data=ExternalMarkets(fetch=offline).snapshot()
        self.assertTrue(all(x['status']=='unavailable' for s in data['sources'].values() for x in s.values()))
        np.testing.assert_array_equal(reference_image(image,data),image)

    def test_external_influence_bounded_and_constraints_untouched(self):
        image=np.zeros((180,320),dtype=np.float32)
        data={'sources':{'MEXC':{'15m':{'status':'ok','return_1':.1,'return_8':.2}}}}
        actual=reference_image(image,data)
        self.assertGreater(float(actual.sum()),0)
        self.assertLessEqual(float(actual.max()),.200001)
        np.testing.assert_array_equal(actual[:14],image[:14])
        np.testing.assert_array_equal(actual[26:],image[26:])

    def test_wrong_coinex_market_rejected(self):
        client=ExternalMarkets(fetch=lambda u:{'code':0,'data':[{'market':'OTHERUSDT'}]})
        with self.assertRaises(ValueError): client._read('CoinEx','15m',86400)

    def test_healthy_coinex_fallback_excludes_open_bar(self):
        now = 11*86400 + 899
        seen = []
        def fetch(url):
            seen.append(url)
            query = parse_qs(urlsplit(url).query)
            if 'period' not in query:
                raise TimeoutError()
            seconds = {'15min':900,'1hour':3600,'1day':86400}[query['period'][0]]
            start = now//seconds*seconds
            return {'code':0,'data':[
                {'created_at':(start - i*seconds)*1000,'market':'PAXGUSDT',
                 'close':str(100+i) if i else '9999'} for i in range(12)]}
        data = ExternalMarkets(fetch=fetch, clock=lambda:now).snapshot()
        self.assertEqual(len(seen), 9)
        self.assertIn('LBank', data['sources'])
        for value in data['sources']['CoinEx'].values():
            self.assertEqual(value['status'], 'ok')
            self.assertEqual(value['closed_at'], 11*86400)
            self.assertAlmostEqual(value['return_1'], 101/102-1)

    def test_hourly_protocol_and_closed_bar_parsing(self):
        seen=[]
        def fetch(url):
            seen.append(url)
            return [[i*3600*1000,'1','1','1',str(100+i)] for i in range(12)]
        result=ExternalMarkets(fetch=fetch)._read('MEXC','1h',11*3600+100)
        self.assertIn('interval=60m',seen[0])
        self.assertEqual(result['closed_at'],11*3600)


if __name__=='__main__': unittest.main()
