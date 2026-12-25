import hashlib
import io
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile
import miner_updates as update


class MinerUpdateTests(unittest.TestCase):
    def test_new_cli_uses_only_bounded_offline_benchmark(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            exe=Path(tmp)/'wildrig.exe'
            raw=bytearray(256);raw[:2]=b'MZ';raw[0x3c:0x40]=(64).to_bytes(4,'little');raw[64:70]=b'PE\0\0\x64\x86';exe.write_bytes(raw)
            help_text='--algo --url --user --pass --watchdog --log-file --benchmark --benchmark-timeout pearlhash'
            outputs=['WildRig 1.0.13',help_text,'algo: pearlhash; benchmark mode: no pool connection; GPU #0: RTX [arch: sm120]']
            responses=[SimpleNamespace(returncode=0,stdout=s.encode(),stderr=b'') for s in outputs]
            with patch.object(update.subprocess,'run',side_effect=responses) as run:
                self.assertIn('nvidia_device',update.inspect_candidate(exe,'1.0.13')['checks'])
                args=run.call_args_list[-1].args[0]
                self.assertEqual(args[1:],['--algo','pearlhash','--benchmark','--benchmark-timeout','3'])
                self.assertNotIn('--url',args);self.assertNotIn('--user',args)

    def test_official_ng_filename_is_normalized_without_changing_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive=Path(tmp)/'official.zip';stage=Path(tmp)/'stage'
            with zipfile.ZipFile(archive,'w') as z:z.writestr('wildrig-ng.exe',b'verified-candidate')
            for _ in range(2):
                exe=update.unpack(archive,stage)
                self.assertEqual(exe.name,'wildrig.exe');self.assertEqual(exe.read_bytes(),b'verified-candidate')
            with zipfile.ZipFile(archive,'w') as z:
                z.writestr('wildrig.exe',b'a');z.writestr('wildrig-ng.exe',b'b')
            with self.assertRaises(ValueError):update.unpack(archive,stage)

    def release(self,tag='1.0.12'):
        name=f'wildrig-ng-windows-{tag}.zip'
        return {'tag_name':tag,'prerelease':False,'draft':False,'body':'Improved GPU support',
                'assets':[{'name':name,'size':10,'digest':'sha256:'+'a'*64,
                           'browser_download_url':f'https://github.com/andru-kun/wildrig-ng/releases/download/{tag}/{name}'}]}
    def test_only_new_official_windows_package_with_digest_is_eligible(self):
        self.assertEqual(update.select_release(self.release())['phase'],'available')
        self.assertEqual(update.select_release(self.release('1.0.10'))['phase'],'up_to_date')
        data=self.release();data['prerelease']=True;self.assertEqual(update.select_release(data)['phase'],'skipped_prerelease')
        data=self.release();data['body']='DO NOT USE this build';self.assertEqual(update.select_release(data)['phase'],'release_warning')
        data=self.release();data['assets'][0]['browser_download_url']='https://evil.example/miner.zip'
        with self.assertRaises(ValueError):update.select_release(data)
        data=self.release();data['assets'][0]['digest']=''
        with self.assertRaises(ValueError):update.select_release(data)
    def test_zip_slip_and_scripts_never_become_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive=Path(tmp)/'bad.zip'
            with zipfile.ZipFile(archive,'w') as z:z.writestr('../outside.exe',b'MZ')
            with self.assertRaises(ValueError):update.unpack(archive,Path(tmp)/'stage')
            self.assertFalse((Path(tmp)/'outside.exe').exists())
            with zipfile.ZipFile(archive,'w') as z:
                z.writestr('wildrig.exe',b'fake');z.writestr('autorun.bat','never execute');z.writestr('pool.json','private')
            update.unpack(archive,Path(tmp)/'stage')
            self.assertFalse((Path(tmp)/'stage/autorun.bat').exists())
            self.assertFalse((Path(tmp)/'stage/pool.json').exists())
    def test_activation_keeps_previous_and_rejects_changed_candidate(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(update,'MINER_HOME',Path(tmp)),patch.object(update,'ROOT',Path(tmp)):
            exe=Path(tmp)/'files/wildrig.exe';exe.parent.mkdir();exe.write_bytes(b'verified fixture')
            manifest={'version':'1.0.12','exe':str(exe),'sha256':hashlib.sha256(exe.read_bytes()).hexdigest()}
            update.atomic_json(Path(tmp)/'staged-miner.json',manifest)
            self.assertEqual(update.activate()['phase'],'activated')
            import json
            self.assertTrue(json.loads((Path(tmp)/'active-miner.json').read_text())['previous']['bundled'])
            update.atomic_json(Path(tmp)/'staged-miner.json',manifest);exe.write_bytes(b'modified')
            with self.assertRaises(ValueError):update.activate()
