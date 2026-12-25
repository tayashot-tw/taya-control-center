import os
"""Reconcile the saved intent using exchange reads only; never start the trader."""
import base64
import hashlib
import json
import subprocess
import sys
import time
import uuid

from bigone_client import BigONE
from mobile_credentials import decrypt_submission, RUNS
from trade_runner import LIVE, Ledger, Lock, heartbeat, reconcile, settle_conversion


class RecoveryClient(BigONE):
    def lookup(self, client_id):
        try:
            return super().lookup(client_id)
        except RuntimeError as exc:
            if 'HTTP 404 / code 10013' not in str(exc):
                raise
        for state in ('ALL', 'NONE_FILLED'):
            orders = self.request('/viewer/orders', private=True, query={
                'asset_pair_name': self.recovery_pair, 'state': state, 'limit': 100,
            })
            if not isinstance(orders, list):
                raise RuntimeError('交易所訂單清單格式無法核對')
            for order in orders:
                if order.get('client_order_id') == client_id:
                    return order
        raise RuntimeError('單筆查詢及近期訂單清單皆未找到原委託，保留待核對紀錄')


def recover(key, secret):
    with Lock(LIVE / 'runner.lock'):
        ledger = Ledger(LIVE, True)
        if not ledger.state or ledger.state['key_fingerprint'] != hashlib.sha256(key.encode()).hexdigest():
            raise ValueError('API Key 與原帳本不符')
        if not ledger.state['pending'] and not ledger.state.get('conversion_pending'):
            return '沒有待核對委託'
        client = RecoveryClient(key, secret)
        client.recovery_pair=(ledger.state.get('conversion_pending') or ledger.state['pending'])['payload']['asset_pair_name']
        client.deadline = time.monotonic() + 45
        try:
            client.balances()
        except RuntimeError as exc:
            raise RuntimeError(f'帳戶讀取失敗：{exc}') from None
        try:
            if ledger.state.get('conversion_pending'):
                settle_conversion(client,ledger)
            else:
                reconcile(client, ledger, cancel_open=False)
        except RuntimeError as exc:
            raise RuntimeError(f'帳戶讀取成功，原委託核對失敗：{exc}') from None
        detail = ('原委託仍在交易所掛單中，請在 BigONE 檢查；未撤單或下單'
                  if ledger.state['pending'] else '原委託已完成核對，實盤尚未啟動')
        heartbeat(LIVE, 'stopped', detail)
        return detail


def mobile(node, publisher):
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    modulus = key.public_key().public_numbers().n.to_bytes(256, 'big')
    row = {'id': uuid.uuid4().hex, 'kind': 'bigone', 'expires': int(time.time()*1000)+600000,
           'public_key': {'kty': 'RSA', 'n': base64.urlsafe_b64encode(modulus).decode().rstrip('='), 'e': 'AQAB'},
           'target': {}}
    result = subprocess.run([node, publisher], input=json.dumps(row), text=True, capture_output=True, timeout=25)
    if result.returncode:
        raise RuntimeError('無法建立手機核對待辦')
    gateway=os.environ.get('TAYA_GATEWAY_URL','https://monitor.example.com').rstrip('/')
    print(f'手機核對待辦已建立：{gateway}/_taya/control', flush=True)
    path = RUNS / 'mobile-inbox' / (row['id']+'.json')
    while time.time()*1000 < row['expires']:
        if path.exists():
            values = decrypt_submission(key, json.loads(path.read_text()), row)
            path.unlink()
            return recover(values['key'], values['secret'])
        time.sleep(1)
    raise RuntimeError('手機核對待辦已逾時')


if __name__ == '__main__':
    try:
        print(mobile(*sys.argv[1:]), flush=True)
    except (RuntimeError, ValueError) as exc:
        print(str(exc), flush=True)
        raise SystemExit(1)
