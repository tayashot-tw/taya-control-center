import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from order_history import recent_orders


class OrderHistoryTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / 'events.jsonl'

    def append(self, action, price=None, pair='PAXG-USDT', epoch=3, live=True):
        order = None if price is None else dict(asset_pair_name=pair, price=price,
            amount='0.0020', side='BID', client_order_id='PRIVATE')
        event = dict(time='2026-12-21T06:19:29.688+00:00', pair=pair, live=live,
                     capital_epoch=epoch, order=order, execution_note='PRIVATE',
                     decision=dict(pending_order_action=action, proposed_price='9999'))
        with self.path.open('a', encoding='utf8') as stream:
            stream.write(json.dumps(event) + '\n')

    def read(self):
        return recent_orders(self.folder, True)['rows']

    def test_preserves_actual_limit_across_hold_and_cancel_replace(self):
        self.append('NEW','3624.68')
        self.append('KEEP')
        self.assertEqual(len(self.read()),2)
        self.append('CANCEL','3624.70')
        self.append('CANCEL')
        for _ in range(50):
            self.append('NONE')
        rows=self.read()
        self.assertEqual([r['action'] for r in rows],['CANCEL','NEW','CANCEL','KEEP','NEW'])
        self.assertEqual([r['price'] for r in rows],['3624.70']*2+['3624.68']*3)
        self.assertNotIn('PRIVATE',str(rows))
        self.assertEqual(rows,self.read())

    def test_incomplete_line_rotation_and_no_cross_mode_or_coin(self):
        self.append('NEW','3624.68')
        self.append('KEEP',pair='KAS-USDT')
        self.assertNotIn('price', self.read()[0])
        self.append('NEW','0.02',pair='KAS-USDT',live=False)
        self.assertEqual(len(self.read()),2)
        self.path.write_bytes(b'{"broken":')
        self.assertEqual(self.read(),[])
        with self.path.open('ab') as stream:
            stream.write(b'\n')
        self.append('CANCEL')
        self.assertTrue(recent_orders(self.folder,True)['partial'])
        self.assertNotIn('price', self.read()[0])

    def test_limit_and_non_submitted_proposals(self):
        self.append('NEW')
        self.assertFalse(self.read())
        for _ in range(50):
            self.append('NEW','0.0213',pair='KAS-USDT')
        self.assertEqual(len(self.read()),40)

    def test_records_r12_risk_cancel_reasons(self):
        for code in ('TP_BELOW_THRESHOLD', 'ABOVE_POSITION_CAP', 'TRAILING_STOP_CLEARED', 'STOP_LOSS_RECOVERED', 'RISK_ESCALATE_MARKETABLE', 'RISK_REPRICE_DOWN'):
            self.append('NEW', '0.02400', pair='KAS-USDT')
            ev = dict(time='2026-12-26T05:00:00+00:00', pair='KAS-USDT', live=True,
                      capital_epoch=3, order=None,
                      decision=dict(pending_order_action='CANCEL', cancel_reason=code))
            with self.path.open('a', encoding='utf8') as stream:
                stream.write(json.dumps(ev) + '\n')
            rows = self.read()
            self.assertEqual(rows[0].get('reason'), code)
