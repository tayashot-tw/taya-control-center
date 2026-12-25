"""All authenticated clients and process spawning are mocked. No real trade path runs."""
import base64
import io
import json
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from unittest.mock import MagicMock,patch

import dashboard
from bigone_client import BigONE,D


class APIUIChecks(unittest.TestCase):
    def test_capital_submission_is_manual_stopped_only_and_never_starts_trading(self):
        with patch.object(dashboard,'start_live') as start:
            result=self.post('/api/capital',{'PAXG':'0','USDT':'10'})
            self.assertTrue(result['ok']);start.assert_not_called()
        request=json.loads((Path(self.temp.name)/'runs/bigone-dual-live/capital-request.json').read_text(encoding='utf-8'))
        self.assertEqual(request['USDT'],'10')
        self.assertNotIn('key',request)
        self.post('/api/capital',{'cancel':True})
        self.assertFalse((Path(self.temp.name)/'runs/bigone-dual-live/capital-request.json').exists())

    def test_active_runner_blocks_capital_registration(self):
        from trade_runner import Lock
        directory=Path(self.temp.name)/'runs/bigone-dual-live';directory.mkdir(parents=True)
        with Lock(directory/'runner.lock'):
            with self.assertRaises(HTTPError):self.post('/api/capital',{'USDT':'10'})
        self.assertFalse((directory/'capital-request.json').exists())

    def test_only_one_server_can_bind_address(self):
        server=dashboard.LoopbackServer(('127.0.0.1',0),dashboard.Handler)
        try:
            with self.assertRaises(OSError):
                dashboard.LoopbackServer(server.server_address,dashboard.Handler)
        finally:
            server.server_close()

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=patch.object(dashboard,'ROOT',Path(self.temp.name))
        self.root.start()
        dashboard.VERIFIED.clear()
        self.server=ThreadingHTTPServer(('127.0.0.1',0),dashboard.Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.origin=f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.root.stop()
        self.temp.cleanup()
        dashboard.VERIFIED.clear()

    def post(self,path,body,token=None,origin=None):
        headers={'Content-Type':'application/json','Origin':origin or self.origin,
                 'X-CSRF-Token':dashboard.CSRF if token is None else token}
        req=Request(self.origin+path,method='POST',headers=headers,data=json.dumps(body).encode())
        with urlopen(req) as response:
            return json.load(response)

    def test_verify_is_read_only_and_does_not_save_keys(self):
        fake=MagicMock()
        fake.balances.return_value={'PAXG':{'free':D(13),'total':D(13)},'USDT':{'free':D(0),'total':D(0)}}
        fake.request.return_value=[]
        with patch.object(dashboard,'BigONE',return_value=fake),patch.object(dashboard,'start_live') as start,patch('capital.load_request',return_value={'id':'test','PAXG':'13','USDT':'0'}):
            result=self.post('/api/verify',{'key':'FAKE-KEY','secret':'FAKE-SECRET'})
        self.assertTrue(result['ready'])
        start.assert_not_called()
        fake.create.assert_not_called()
        self.assertNotIn('FAKE',json.dumps(result))
        self.assertEqual(list(Path(self.temp.name).rglob('*')),[])

    def test_cross_origin_and_invalid_csrf_cannot_start(self):
        with patch.object(dashboard,'start_live') as start:
            for kwargs in ({'origin':'http://untrusted.example'},{'token':'wrong'}):
                with self.assertRaises(HTTPError) as error:
                    self.post('/api/start',{'key':'fake','secret':'fake','confirm_live':True},**kwargs)
                self.assertEqual(error.exception.code,403)
            start.assert_not_called()

    def test_extra_paxg_can_pass_without_becoming_capital(self):
        fake=MagicMock()
        fake.balances.return_value={'PAXG':{'free':D('13.80049204'),'total':D('13.80049204')},
                                    'USDT':{'free':D(0),'total':D(0)}}
        fake.request.return_value=[]
        with patch.object(dashboard,'BigONE',return_value=fake),patch('capital.load_request',return_value={'id':'test','PAXG':'13','USDT':'0'}):
            result=self.post('/api/verify',{'key':'FAKE-KEY','secret':'FAKE-SECRET'})
        self.assertTrue(result['ready'])
        self.assertEqual(list(Path(self.temp.name).rglob('*')),[])

    def test_start_requires_explicit_confirmation(self):
        with patch.object(dashboard,'start_live') as start:
            with self.assertRaises(HTTPError) as error:
                self.post('/api/start',{'key':'fake','secret':'fake'})
            self.assertEqual(error.exception.code,400)
            start.assert_not_called()

    def test_unverified_keys_never_spawn(self):
        with patch.object(dashboard.subprocess,'Popen') as spawn:
            with self.assertRaises(ValueError):
                dashboard.start_live('fake','fake')
            spawn.assert_not_called()

    def test_user_start_uses_pipe_not_command_line_or_file(self):
        fake=MagicMock()
        fake.stdin=io.BytesIO()
        # Keep a copy of data when the production code closes the pipe.
        class Pipe(io.BytesIO):
            def close(self):
                self.saved=self.getvalue()
                super().close()
        fake.stdin=Pipe()
        digest=dashboard.credential_digest('FAKE-KEY','FAKE-SECRET')
        dashboard.VERIFIED[digest]=time.time()+60
        with patch.object(dashboard,'CHILD',None),patch.object(dashboard.subprocess,'Popen',return_value=fake) as spawn:
            result=self.post('/api/start',{'key':'FAKE-KEY','secret':'FAKE-SECRET','confirm_live':True})
        self.assertTrue(result['ok'])
        self.assertNotIn('FAKE',str(spawn.call_args))
        self.assertEqual(json.loads(fake.stdin.saved),{'key':'FAKE-KEY','secret':'FAKE-SECRET'})
        for path in Path(self.temp.name).rglob('*'):
            if path.is_file():
                self.assertNotIn(b'FAKE-SECRET',path.read_bytes())

    def test_401_is_sanitized_and_more_specific(self):
        error=HTTPError('https://api.big.one/api/v3/viewer/accounts',401,'Unauthorized',{},
                        io.BytesIO(b'{"code":40106,"message":"DO-NOT-ECHO"}'))
        with patch('bigone_client.urlopen',side_effect=error):
            with self.assertRaises(RuntimeError) as raised:
                BigONE('fake','fake').balances()
        self.assertIn('40106',str(raised.exception))
        self.assertNotIn('DO-NOT-ECHO',str(raised.exception))

    def test_jwt_claims_and_nanosecond_nonce(self):
        token=BigONE('fake-key','fake-secret').token()
        payload=token.split('.')[1]
        claims=json.loads(base64.urlsafe_b64decode(payload+'='*(-len(payload)%4)))
        self.assertEqual(claims['type'],'OpenAPIV2')
        self.assertEqual(claims['sub'],'fake-key')
        self.assertLess(abs(int(claims['nonce'])-time.time_ns()),1_000_000_000)


if __name__=='__main__':
    unittest.main()
