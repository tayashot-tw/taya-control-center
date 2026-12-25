import json
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch
import app_paths
import desktop_app


class DesktopTests(unittest.TestCase):
    def test_opening_ui_reuses_server_and_never_starts_a_trader(self):
        with patch.object(desktop_app,'api',return_value={'api_version':11,'csrf':'test'}) as api, patch.object(desktop_app.subprocess,'Popen') as spawn:
            session = desktop_app.ensure_dashboard()
        api.assert_called_once_with('/api/session')
        spawn.assert_not_called()
        self.assertEqual(session['csrf'],'test')

    def test_frozen_worker_uses_exe_instead_of_reopening_gui(self):
        with patch.object(app_paths,'FROZEN',True), patch.object(app_paths.sys,'executable','C:/bundle/FlyNeuralTrader.exe'), patch.object(Path,'is_file',return_value=True):
            command = app_paths.worker_command('trade','--live','--credentials-stdin')
        self.assertEqual(Path(command[0]).name,'FlyNeuralWorker.exe')
        self.assertEqual(command[1:],['--trade','--live','--credentials-stdin'])

    def test_credentials_stay_in_body_and_csrf_is_required(self):
        response = MagicMock()
        response.read.return_value = b'{"ready":true}'
        response.__enter__.return_value = response
        with patch.object(desktop_app,'urlopen',return_value=response) as request:
            desktop_app.api('/api/verify',{'key':'fake','secret':'secret-sentinel'},'csrf-sentinel')
        sent = request.call_args.args[0]
        self.assertNotIn('secret-sentinel',sent.full_url)
        self.assertEqual(sent.get_header('X-csrf-token'),'csrf-sentinel')
        self.assertEqual(json.loads(sent.data)['secret'],'secret-sentinel')

    def test_start_without_fresh_verification_cannot_issue_request(self):
        app = desktop_app.App.__new__(desktop_app.App)
        app.verified = None
        app.start_button = MagicMock()
        app.control = MagicMock()
        app.start()
        app.control.assert_not_called()
