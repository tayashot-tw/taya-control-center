from datetime import datetime,timezone,timedelta
import unittest
from unittest.mock import patch
import numpy as np
from bigone_client import BigONE
from gpu_fly import multiscale_chart,GPUFly,constraint_image
from bigone_client import neural_trade_context,D


def bars(count,seconds):
    now=datetime.now(timezone.utc)
    anchor=datetime.fromtimestamp(int(now.timestamp())//seconds*seconds,timezone.utc)
    return [{'time':(anchor-timedelta(seconds=seconds*i)).isoformat(),
             'open':str(100+i*.1),'high':str(102+i*.1),'low':str(98+i*.1),
             'close':str(101+i*.1),'volume':'100'} for i in range(count)]


class MultiScaleChecks(unittest.TestCase):
    def test_fees_change_neural_input_without_changing_price_chart(self):
        image=np.zeros((180,320),dtype=np.float32)
        rules={'base_scale':4,'quote_scale':4,'min_quote_value':'2','max_quote_value':'500000'}
        a=constraint_image(image,neural_trade_context(D(13),D(10),D('1.6'),D('1.61'),rules))
        b=constraint_image(image,neural_trade_context(D(13),D(10),D('1.6'),D('1.61'),{**rules,'maker_fee_rate':'.002','taker_fee_rate':'.003'}))
        self.assertFalse(np.array_equal(a[8:14],b[8:14]))
        np.testing.assert_array_equal(a[14:],b[14:])

    def test_exchange_minimum_changes_neural_sensory_input(self):
        image=np.zeros((180,320),dtype=np.float32)
        rules={'base_scale':4,'quote_scale':4,'min_quote_value':'2','max_quote_value':'500000'}
        low=constraint_image(image,neural_trade_context(D(13),D(10),D('1.6'),D('1.61'),rules))
        high=constraint_image(image,neural_trade_context(D(13),D(10),D('1.6'),D('1.61'),{**rules,'min_quote_value':'4'}))
        self.assertFalse(np.array_equal(low[:8],high[:8]))
        np.testing.assert_array_equal(low[8:],image[8:])

    def test_unclosed_daily_candle_is_excluded_and_sorted(self):
        data=bars(31,86400)
        with patch.object(BigONE,'request',return_value=data), patch.object(
                BigONE,'exchange_time',return_value=datetime.fromisoformat(data[0]['time']).timestamp()+1):
            result=BigONE().candles('DAY1')
        self.assertEqual(len(result),30)
        self.assertNotIn(data[0],result)
        self.assertEqual(result[-1],data[1])

    def test_daily_gap_prevents_new_decision(self):
        data=bars(31,86400)
        del data[15]
        with patch.object(BigONE,'request',return_value=data), patch.object(
                BigONE,'exchange_time',return_value=datetime.fromisoformat(data[0]['time']).timestamp()+1):
            with self.assertRaises(RuntimeError):
                BigONE().candles('DAY1')

    def test_each_timeframe_influences_its_own_visual_quadrant(self):
        minute=list(reversed(bars(100,60)))
        daily=list(reversed(bars(40,86400)))
        m15=list(reversed(bars(100,900)))
        h1=list(reversed(bars(100,3600)))
        sources=[minute,daily,m15,h1]
        regions=[(slice(0,90),slice(0,160)),(slice(90,180),slice(160,320)),
                 (slice(0,90),slice(160,320)),(slice(90,180),slice(0,160))]
        before=multiscale_chart(*sources)
        for index,region in enumerate(regions):
            with self.subTest(timeframe=index):
                changed=[[dict(c) for c in source] for source in sources]
                changed[index][-1]['close']='99'
                after=multiscale_chart(*changed)
                self.assertFalse(np.array_equal(before[region],after[region]))
                mask=np.ones(before.shape,dtype=bool)
                mask[region]=False
                np.testing.assert_array_equal(before[mask],after[mask])

    def test_intermediate_timeframes_exclude_unclosed_bars(self):
        for period,seconds in (('MIN15',900),('HOUR1',3600)):
            with self.subTest(period=period):
                data=bars(61,seconds)
                with patch.object(BigONE,'request',return_value=data), patch.object(
                        BigONE,'exchange_time',return_value=datetime.fromisoformat(data[0]['time']).timestamp()+1):
                    result=BigONE().candles(period)
                self.assertEqual(len(result),60)
                self.assertNotIn(data[0],result)
                self.assertEqual(result[-1],data[1])

    def test_missing_intermediate_timeframe_cannot_run(self):
        brain=GPUFly.__new__(GPUFly)
        with self.assertRaises(ValueError):
            brain.observe([],daily_candles=[],hourly_candles=[])

    def test_no_daily_data_cannot_run_neural_observation(self):
        brain=GPUFly.__new__(GPUFly)
        with self.assertRaises(ValueError):
            brain.observe([])


if __name__=='__main__':
    unittest.main()
