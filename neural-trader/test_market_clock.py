"""Offline coverage of BigONE public clock and close-boundary safeguards."""
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from bigone_client import BigONE, MarketClockUnavailable, TransientNetworkError
from decision_context import DecisionDeadlineExceeded


MIDNIGHT = int(datetime(2026, 12, 19, tzinfo=timezone.utc).timestamp())
NS = 1_000_000_000


def bars(period):
    duration = {'MIN1': 60, 'MIN15': 900, 'HOUR1': 3600, 'DAY1': 86400}[period]
    return [
        {'time': datetime.fromtimestamp(MIDNIGHT - i * duration, timezone.utc).isoformat(),
         'open': '1', 'high': '1', 'low': '1', 'close': '1'}
        for i in range(1, 62)
    ]


class MarketClockTests(unittest.TestCase):
    def setUp(self):
        self.client = BigONE()
        self.tick = self.enterContext(patch('bigone_client.time.monotonic', return_value=100.0))
        self.request = self.enterContext(patch.object(self.client, 'request'))

    def test_fast_desktop_cannot_close_last_bar_in_any_timeframe(self):
        def public_data(path, *, query=None):
            if path == '/ping':
                return {'Timestamp': MIDNIGHT * NS - 1}
            return bars(query['period'])

        self.request.side_effect = public_data
        with patch('bigone_client.time.time', return_value=MIDNIGHT + 7.36):
            for period in ('MIN1', 'MIN15', 'HOUR1', 'DAY1'):
                with self.subTest(period=period):
                    self.assertEqual(self.client.candles(period)[-1], bars(period)[1])
        self.assertEqual([c.args[0] for c in self.request.call_args_list].count('/ping'), 1)

    def test_exact_close_includes_completed_bar(self):
        self.request.side_effect = [{'Timestamp': str(MIDNIGHT * NS)}, bars('MIN1')]
        self.assertEqual(self.client.candles()[-1], bars('MIN1')[0])

    def test_bar_download_crossing_close_is_discarded(self):
        self.tick.side_effect = [100, 100.1, 101.2]
        self.request.side_effect = [{'Timestamp': (MIDNIGHT - 1) * NS}, bars('MIN1')]
        with self.assertRaises(MarketClockUnavailable):
            self.client.candles()

    def test_monotonic_progress_starts_on_receipt_and_refreshes_at_25_seconds(self):
        self.tick.side_effect = [100, 102, 126.5, 127, 127.25]
        self.request.side_effect = [{'Timestamp': MIDNIGHT * NS}, {'Timestamp': (MIDNIGHT + 25) * NS}]
        self.assertEqual(self.client.exchange_time(), MIDNIGHT)
        self.assertEqual(self.client.exchange_time(), MIDNIGHT + 24.5)
        self.assertEqual(self.client.exchange_time(), MIDNIGHT + 25)
        self.assertEqual(self.request.call_count, 2)

    def test_expired_sample_cannot_cover_a_failed_refresh(self):
        self.request.side_effect = [{'Timestamp': MIDNIGHT * NS}, TransientNetworkError(),
                                    {'Timestamp': (MIDNIGHT + 26) * NS}]
        self.client.exchange_time()
        self.tick.return_value = 125
        with self.assertRaises(MarketClockUnavailable):
            self.client.candles()
        self.tick.return_value = 126
        self.assertEqual(self.client.exchange_time(), MIDNIGHT + 26)
        self.assertTrue(all(c.args == ('/ping',) for c in self.request.call_args_list))

    def test_malformed_or_wrong_unit_timestamp_does_not_use_local_clock(self):
        for stamp in (None, True, -1, 'invalid', MIDNIGHT, MIDNIGHT * 1000, float(MIDNIGHT * NS)):
            with self.subTest(stamp=stamp):
                self.request.return_value = {'Timestamp': stamp}
                with self.assertRaises(MarketClockUnavailable):
                    self.client.exchange_time()

    def test_stale_inconsistent_or_slow_sample_rejected(self):
        for delta in (0, 5, 45):
            with self.subTest(delta=delta):
                self.tick.side_effect = [100, 100, 125, 125]
                self.request.side_effect = [{'Timestamp': MIDNIGHT * NS},
                                            {'Timestamp': (MIDNIGHT + delta) * NS}]
                self.client.exchange_time()
                with self.assertRaises(MarketClockUnavailable):
                    self.client.exchange_time()
        self.tick.side_effect = [100, 103.01]
        self.request.side_effect = [{'Timestamp': MIDNIGHT * NS}]
        with self.assertRaises(MarketClockUnavailable):
            self.client.exchange_time()

    def test_monotonic_rollback_invalidates_sample(self):
        self.request.return_value = {'Timestamp': MIDNIGHT * NS}
        self.client.exchange_time()
        self.tick.return_value = 99
        with self.assertRaises(MarketClockUnavailable):
            self.client.exchange_time()

    def test_decision_deadline_applies_even_to_cached_sample(self):
        self.request.return_value = {'Timestamp': MIDNIGHT * NS}
        self.client.exchange_time()
        self.client.deadline = -1
        with self.assertRaises(DecisionDeadlineExceeded):
            self.client.candles()
        self.request.assert_called_once_with('/ping')

    def test_deadline_during_ping_keeps_distinct_exception(self):
        self.request.side_effect = DecisionDeadlineExceeded()
        with self.assertRaises(DecisionDeadlineExceeded):
            self.client.exchange_time()


if __name__ == '__main__':
    unittest.main()
