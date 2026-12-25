import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from neural_policy import decode_activity
from safe_storage import atomic_json
from strategy_update import Rules, StrategyUpdates, read_config
from trade_runner import pending_policy


class UpdateTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.updates=StrategyUpdates(self.folder)
        self.examples=Path(__file__).resolve().parent.parent/'windows-control-center'/'strategies'

    def send(self, raw):
        atomic_json(self.updates.request,dict(request_id=uuid4().hex,rules=raw))

    def test_active_round_pinned_and_restart_keeps_rollback(self):
        current=self.updates.for_decision()
        self.assertEqual(current,Rules.parse(read_config(self.examples/'2.3.4.json')))
        self.send((self.examples/'2.3.3.json').read_text())
        self.assertEqual(self.updates.active,current)
        next_round=self.updates.for_decision()
        self.assertEqual(next_round.version,'2.3.3')
        pending={'payload':{'side':'BID','price':'1.5','amount':'2'}}
        new={'side':'BID','price':'1.501','amount':'2'}
        for strategy,amount,action in [(current,.25,'KEEP'),(next_round,.5,'CANCEL')]:
            decision=decode_activity(0,1/.3,1,strategy=strategy)
            decision['maker_fee_rate']='0.002'
            self.assertAlmostEqual(decision['sizing_strength'],amount)
            self.assertEqual(pending_policy(pending,decision,new,4),action)
        restored=StrategyUpdates(self.folder)
        self.assertEqual(restored.for_decision(),next_round)
        self.assertEqual(restored.previous,current)
        self.send(json.dumps(read_config(restored.status)['previous']))
        self.assertEqual(restored.for_decision(),current)
        self.assertEqual(restored.previous,next_round)
        self.assertEqual(restored.for_decision(),current)
        self.assertEqual(restored.previous,next_round)

    def test_bad_pack_never_changes_rules(self):
        pack=read_config(self.examples/'2.3.3.json')
        for changes in [dict(schema=2),dict(confidence_power=True),dict(confidence_power=0),
                        dict(reprice_fee_fraction=1.5),dict(orders=1),dict(version='../bad')]:
            self.send(json.dumps({**pack,**changes}))
            self.assertEqual(self.updates.for_decision(),Rules())
            self.assertEqual(read_config(self.updates.status)['phase'],'rejected')
        self.send('{"schema":1,'+json.dumps(pack)[1:])
        self.assertEqual(self.updates.for_decision(),Rules())
        self.assertEqual(read_config(self.updates.status)['phase'],'rejected')

    def test_uncommitted_update_retries_next_round(self):
        self.send((self.examples/'2.3.3.json').read_text())
        with patch('strategy_update.atomic_json',side_effect=PermissionError()):
            self.assertEqual(self.updates.for_decision(),Rules())
        self.assertEqual(self.updates.for_decision().version,'2.3.3')
