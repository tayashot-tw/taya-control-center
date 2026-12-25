# Build with: .venv/Scripts/python.exe -m PyInstaller FlyNeuralTrader.spec --noconfirm
from pathlib import Path

root = Path(SPECPATH)
datas = [(str(root/'dashboard'), 'dashboard'),
         (str(root/'vendor/stonkfly/neural/arrays.lock.json'), 'vendor/stonkfly/neural'),
         (str(root/'THIRD_PARTY.md'), '.'),
         (str(root/'vendor/stonkfly/LICENSE'), 'vendor/stonkfly'),
         (str(root/'vendor/stonkfly/neural/datasets.json'), 'vendor/stonkfly/neural'),
         (str(root/'data/malecns/graph.npz'), 'data/malecns'),
         (str(root/'data/malecns/annotations.feather'), 'data/malecns'),
         (str(root/'data/malecns/normalized/neurons.feather'), 'data/malecns/normalized'),
         (str(root/'data/malecns/manifest.json'), 'data/malecns')]
a = Analysis([str(root/'desktop_entry.py')], pathex=[str(root)], datas=datas,
             hiddenimports=['desktop_app', 'dashboard', 'trade_runner', 'gpu_fly', 'pyarrow.feather', 'ssh_service','mobile_credentials','miner_updates','risk_controls'],
             excludes=['pytest', 'IPython', 'matplotlib', 'scipy', 'sympy.testing'], noarchive=False)
pyz = PYZ(a.pure)
gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name='FlyNeuralTrader',
          console=False, debug=False, upx=False)
worker = EXE(pyz, a.scripts, [('u',None,'OPTION'), ('X utf8',None,'OPTION')],
             exclude_binaries=True, name='FlyNeuralWorker', console=True, debug=False, upx=False)
bundle = COLLECT(worker, a.binaries, a.datas, strip=False, upx=False, name='TAYAControlCenter')
