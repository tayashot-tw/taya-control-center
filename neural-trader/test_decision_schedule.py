"""Offline timing checks. No exchange credentials, network or order creation."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

import trade_runner as t
from bigone_client import BigONE,MarketClockUnavailable

EPOCH=1800000000  # exact minute

class SchedulerTests(unittest.TestCase):
    def window(self,second,last=None):
        state={} if last is None else {'last_decision_slot':EPOCH+last}
        slot,delay,budget=t.decision_window(state,EPOCH+second)
        return slot-EPOCH,delay,budget

    def test_minute_rollover_and_close_margin(self):
        self.assertEqual(self.window(0),(2,2,0))
        self.assertEqual(self.window(2),(2,0,20))
        self.assertEqual(self.window(22),(22,0,20))
        self.assertEqual(self.window(42),(42,0,16))
        self.assertEqual(self.window(47),(42,0,11))
        self.assertEqual(self.window(59),(62,3,0))
        self.assertEqual(self.window(60,42),(62,2,0))
        self.assertEqual(self.window(62,42),(62,0,20))

    def test_late_wakeup_and_restart_cannot_duplicate(self):
        self.assertEqual(self.window(4,2),(22,18,0))
        self.assertEqual(self.window(28,2),(42,14,0))
        self.assertEqual(self.window(41,2),(42,1,0))
        self.assertEqual(self.window(45,42),(62,17,0))
        self.assertEqual(self.window(50,2),(62,12,0))
        self.assertEqual(self.window(602,2),(602,0,20))
        with self.assertRaises(MarketClockUnavailable):
            self.window(2,32)

    def test_migrate_from_old_half_minute_without_duplicate(self):
        state=dict(last_decision_slot=EPOCH+32,decision_interval_seconds=30)
        for second in [33,42,43,55]:
            self.assertEqual(t.decision_window(state,EPOCH+second),(EPOCH+62,62-second,0.))
        self.assertEqual(t.decision_window(state,EPOCH+62),(EPOCH+62,0.,20.))

    def test_every_twenty_seconds_unique_despite_variable_overheads(self):
        # Engine, account and conversion timing do not shift later target slots.
        prev=None
        slots=[]
        now=0.
        while now<3600:
            slot,delay,budget=self.window(now,prev)
            if delay:
                now+=min(5,delay)+.33
                continue
            self.assertGreaterEqual(budget,11)
            self.assertLessEqual(budget,20)
            self.assertLessEqual((EPOCH+now)%60+budget,58)
            slots.append(slot)
            prev=slot
            now+=[6.5,10.91,7.9,12.5][len(slots)%4]+5
        self.assertEqual(slots,list(range(2,3600,20)))

    def test_calibration_failure_restores_deadline(self):
        client=Mock(deadline=None)
        client.exchange_time.side_effect=t.DecisionDeadlineExceeded()
        with self.assertRaises(MarketClockUnavailable):
            t.schedule_read(client,{})
        self.assertIsNone(client.deadline)

    def run_cycle(self,samples,stop_during_wait=False):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            client=BigONE()
            client.rules=Mock(side_effect=lambda p:dict(name=p,min_quote_value='1'))
            client.ticker=Mock(return_value=(t.D(100),t.D('100.1')))
            client.exchange_time=Mock(side_effect=[EPOCH+x for x in samples])
            model=Mock()
            model.decide.return_value=False
            sleeps=[]
            def sleep(delay):
                self.assertIsNone(client.deadline)
                sleeps.append(delay)
                if stop_during_wait:(root/'STOP').touch()
            with (patch.object(t,'PAPER',root),patch.object(t,'ROOT',root),patch.object(t,'ACTIVE_DIR',None),
                  patch.object(sys,'argv',['paper']),patch.object(t,'BigONE',return_value=client),
                  patch.object(t,'MultiEngine',return_value=model),patch.object(t.time,'sleep',side_effect=sleep),
                  patch.object(client,'request',side_effect=AssertionError('network')),
                  patch('builtins.print')):
                t.main()
            self.assertIsNone(client.deadline)
            return sleeps,model.decide

    def test_stop_during_slot_wait(self):
        waits,decide=self.run_cycle([51],True)
        self.assertEqual(waits,[5])
        decide.assert_not_called()

    def test_slow_preflight_uses_next_slot_only_after_new_checks(self):
        waits,decide=self.run_cycle([42,57,58,62,62])
        self.assertEqual(waits,[4])
        decide.assert_called_once()
        start,end=decide.call_args.args
        self.assertEqual(end-start,20)

    def test_final_slot_passes_shorter_budget(self):
        waits,decide=self.run_cycle([42,43])
        self.assertEqual(waits,[])
        start,end=decide.call_args.args
        self.assertEqual(end-start,15)
