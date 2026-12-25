"""Read-only packaged-app smoke check. Never launches live trading."""
import hashlib
import json
from pathlib import Path
import subprocess
import time
from urllib.request import urlopen

root = Path(__file__).resolve().parent
exe = root/'dist/FlyNeuralTrader/FlyNeuralWorker.exe'
state = root/'runs/bigone-dual-live/state.json'
before = hashlib.sha256(state.read_bytes()).hexdigest() if state.exists() else None
with (root/'runs/desktop-smoke.log').open('wb') as output:
    process = subprocess.Popen([str(exe),'--dashboard','--no-browser','--port','8766'],
        stdout=output, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        result = {}
        for attempt in range(60):
            try:
                with urlopen('http://127.0.0.1:8766/api/session', timeout=1) as response:
                    result = json.load(response)
                break
            except OSError:
                time.sleep(.2)
        assert result.get('api_version') == 2, 'Compiled server did not start'
        with urlopen('http://127.0.0.1:8766/') as response:
            assert b'html' in response.read().lower()
        print('PASS: compiled dashboard and assets; no live start')
    finally:
        process.terminate()
        process.wait(timeout=10)
after = hashlib.sha256(state.read_bytes()).hexdigest() if state.exists() else None
assert after == before, 'Existing live ledger changed'
print('PASS: original live ledger unchanged')
help_result = subprocess.run([str(exe),'--trade','--help'], capture_output=True,
    creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
assert help_result.returncode == 0 and b'--live' in help_result.stdout
print('PASS: packaged trade worker dispatch; no trading started')
