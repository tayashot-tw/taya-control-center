"""Shared entry for windowed UI and hidden console worker binaries."""
import sys


def main():
    if sys.argv[1:2] == ['--idle-check']:
        import json
        from app_paths import ROOT
        from trade_runner import Lock
        directory=ROOT/'runs/bigone-live';directory.mkdir(parents=True,exist_ok=True)
        try:
            btc=ROOT/'runs/bigone-btc-live';btc.mkdir(parents=True,exist_ok=True)
            dual=ROOT/'runs/bigone-dual-live';dual.mkdir(parents=True,exist_ok=True)
            with Lock(directory/'runner.lock'), Lock(btc/'runner.lock'), Lock(dual/'runner.lock'):pass
            idle=True
        except RuntimeError:idle=False
        print(json.dumps({'idle':idle}),flush=True)
    elif sys.argv[1:2] and sys.argv[1] in ('--miner-check','--miner-stage','--miner-activate'):
        from miner_updates import run
        run(sys.argv[1][2:])
    elif sys.argv[1:2] and sys.argv[1] in ('--mobile-request','--mobile-process','--mobile-read'):
        from mobile_credentials import run
        run(sys.argv[1][2:])
    elif sys.argv[1:2] in (['--ssh-check'], ['--ssh-service']):
        from ssh_service import run
        run(check=sys.argv[1]=='--ssh-check')
    elif sys.argv[1:2] == ['--dashboard']:
        del sys.argv[1]
        import dashboard
        dashboard.main()
    elif sys.argv[1:2] == ['--trade']:
        del sys.argv[1]
        import trade_runner
        trade_runner.run_cli()
    elif sys.argv[1:2] == ['--self-test']:
        # No network, secrets, ledgers or trading. Validate the packaged CUDA/model assets.
        import json
        import numpy
        import pandas
        import pyarrow.feather
        import torch
        from gpu_fly import DATA
        from app_paths import ROOT, RESOURCES
        from safe_storage import atomic_json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            atomic_json(Path(tmp)/'test.json', {'ok': True})
        if not (DATA/'graph.npz').is_file():
            raise RuntimeError('Missing packaged graph')
        if not (RESOURCES/'dashboard/index.html').is_file():
            raise RuntimeError('Missing dashboard assets')
        from trade_runner import WORKER_REVISION
        result = {'worker_revision': WORKER_REVISION, 'packaged': bool(getattr(sys, 'frozen', False)), 'cuda': torch.cuda.is_available(),
                  'graph_available': True, 'state_home': str(ROOT), 'trading_started': False}
        if result['cuda']:
            x = torch.ones((32,32), device='cuda')
            result['cuda_result'] = float((x@x)[0,0].item())
            result['gpu'] = torch.cuda.get_device_name(0)
        if '--brain' in sys.argv:
            from gpu_fly import GPUFly
            brain = GPUFly()
            bars = [{'time':str(i), 'open':'1', 'high':'1.2', 'low':'.9', 'close':str(1+i*.001)} for i in range(100)]
            frames = []
            decision = brain.observe(bars, daily_candles=bars, quarter_hour_candles=bars,
                                     hourly_candles=bars, activity_callback=frames.append)
            result.update(neurons=decision['neurons'], connections=decision['connections'],
                          retina=decision['retina_version'], coverage=decision['retina_coverage'],
                          learning=decision['learning']['version'],
                          total_spikes=decision['total_spikes'], frames=len(frames),
                          fixture='synthetic_candles_no_trading')
        print(json.dumps(result, ensure_ascii=False), flush=True)
    else:
        if getattr(sys,'frozen',False) and 'Worker' in sys.executable:
            print('Background service engine: launch TAYAControlCenter.exe for the user interface.')
            return
        from desktop_app import main as desktop_main
        desktop_main()


if __name__ == '__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    main()
