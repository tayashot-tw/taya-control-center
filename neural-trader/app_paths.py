"""Separate bundled read-only assets from the user's existing trading ledger."""
import json
from pathlib import Path
import sys

FROZEN = getattr(sys, 'frozen', False)
RESOURCES = Path(__file__).resolve().parent
if FROZEN:
    config = Path(sys.executable).parent / 'app-home.json'
    ROOT = Path(json.loads(config.read_text(encoding='utf-8'))['home']).resolve() if config.exists() else Path(sys.executable).parent
else:
    ROOT = RESOURCES


def worker_command(kind, *args):
    if FROZEN:
        worker = Path(sys.executable).with_name('FlyNeuralWorker.exe')
        if not worker.is_file():
            raise RuntimeError('缺少 FlyNeuralWorker.exe，請保留完整程式資料夾')
        return [str(worker), '--' + kind, *args]
    script = 'dashboard.py' if kind == 'dashboard' else 'trade_runner.py'
    return [sys.executable, '-u', str(ROOT / script), *args]
