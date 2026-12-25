import base64
import gzip
import json
import tempfile
from pathlib import Path
import time
import unittest
from unittest.mock import MagicMock,patch
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa,padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
import mobile_credentials as mobile
import ssh_service as ssh


class MobileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    def envelope(self,expected):
        key=AESGCM.generate_key(bit_length=256);iv=b'123456789012'
        raw=json.dumps({**{k:expected[k] for k in ('id','kind','expires')},'values':{'key':'FAKE','secret':'SECRET-SENTINEL'}}).encode()
        cipher=AESGCM(key).encrypt(iv,raw,expected['id'].encode())
        wrapped=self.key.public_key().encrypt(key,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
        b64=lambda value:base64.b64encode(value).decode()
        return {**expected,'cipher':{'wrapped_key':b64(wrapped),'iv':b64(iv),'ciphertext':b64(cipher)}}
    def test_context_encryption_expiry_and_tampering(self):
        expected={'id':'a'*32,'kind':'bigone','expires':int(time.time()*1000)+60000}
        item=self.envelope(expected)
        self.assertNotIn('SECRET-SENTINEL',json.dumps(item))
        self.assertEqual(mobile.decrypt_submission(self.key,item,expected)['secret'],'SECRET-SENTINEL')
        with self.assertRaises(ValueError):mobile.decrypt_submission(self.key,{**item,'id':'b'*32},expected)
        with patch.object(mobile.time,'time',return_value=expected['expires']/1000+1):
            with self.assertRaises(ValueError):mobile.decrypt_submission(self.key,item,expected)
        item['cipher']['ciphertext']=base64.b64encode(b'corrupted').decode()
        with self.assertRaises(InvalidTag):mobile.decrypt_submission(self.key,item,expected)
    def test_consumed_ciphertext_cannot_recreate_one_use_secret(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(mobile,'RUNS',Path(tmp)):
            row={'id':'a'*32,'kind':'bigone','expires':int(time.time()*1000)+60000,'consumed':True}
            (Path(tmp)/'mobile-inbox').mkdir();(Path(tmp)/'mobile-inbox'/('a'*32+'.json')).write_text('{}')
            (Path(tmp)/'mobile-requests.json').write_text(json.dumps([row]))
            with patch.object(mobile,'private_key') as key:
                self.assertEqual(mobile.process_inbox()['ready'],[])
                key.assert_not_called()
    def test_windows_dpapi_roundtrip(self):
        self.assertEqual(mobile.protect(mobile.protect(b'FAKE-SECRET'),True),b'FAKE-SECRET')


class SSHTests(unittest.TestCase):
    def test_capture_is_bounded_redacted_and_does_not_save_credentials(self):
        client=MagicMock();client.__enter__.return_value=client
        client.get_transport.return_value.get_remote_server_key.return_value.asbytes.return_value=b'public-host-key'
        stdout=MagicMock();stdout.read.return_value=b'password=SECRET-SENTINEL event=up'
        stderr=MagicMock();stderr.read.return_value=b''
        client.exec_command.return_value=(MagicMock(),stdout,stderr)
        with tempfile.TemporaryDirectory() as tmp,patch.object(ssh,'LOGS',Path(tmp)),patch.object(ssh,'connect',return_value=client):
            name=ssh.capture({'password':'INPUT-SECRET'})
            text=gzip.decompress((Path(tmp)/name).read_bytes()).decode()
            self.assertNotIn('SECRET-SENTINEL',text);self.assertNotIn('INPUT-SECRET',text)
            self.assertEqual({call.args[0] for call in client.exec_command.call_args_list},set(ssh.COMMANDS.values()))
    def test_hourly_schedule_uses_3600_seconds(self):
        clock=[1000];captures=[]
        with tempfile.TemporaryDirectory() as tmp,patch.object(ssh,'ROOT',Path(tmp)),patch.object(ssh,'status'):
            stop=Path(tmp)/'runs/SSH_STOP';stop.parent.mkdir()
            def capture(config):
                captures.append(clock[0])
                if len(captures)==2:stop.touch()
                return 'snapshot.gz'
            def sleep(seconds):clock[0]+=1800
            with patch.object(ssh,'capture',side_effect=capture),patch.object(ssh.time,'time',side_effect=lambda:clock[0]),patch.object(ssh.time,'sleep',side_effect=sleep),patch.object(ssh.sys,'stdin') as stdin:
                stdin.readline.return_value='{"password":"fake"}'
                ssh.run()
            self.assertEqual(captures,[1000,4600])
