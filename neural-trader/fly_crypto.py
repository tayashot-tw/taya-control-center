"""Mushroom-body-inspired GPU research trader. Spot simulation only."""
import argparse
import copy
import csv
import json
import math
from pathlib import Path
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd
import torch
from torch import nn


def device_for(name):
    if name == 'cuda' and not torch.cuda.is_available():
        raise RuntimeError('CUDA 無法使用；請執行 setup.ps1 或明確指定 --device cpu。')
    return torch.device(name)


def load_bars(path):
    df = pd.read_csv(path)
    required = ['timestamp', 'open', 'high', 'low', 'close', 'volume']
    if not set(required).issubset(df.columns):
        raise ValueError(f'CSV 必須包含 {required}')
    df = df[required].copy()
    df['timestamp'] = pd.to_datetime(df.timestamp, utc=True, errors='raise')
    for col in required[1:]:
        df[col] = pd.to_numeric(df[col], errors='raise')
    if df.timestamp.duplicated().any() or not df.timestamp.is_monotonic_increasing:
        raise ValueError('時間必須遞增且不可重複')
    if not np.isfinite(df[required[1:]].to_numpy()).all():
        raise ValueError('價格與成交量不可包含 NaN/Inf')
    if (df[required[1:5]] <= 0).any().any() or (df.volume < 0).any():
        raise ValueError('價格必須大於零，成交量不可為負')
    if ((df.high < df[['open', 'close', 'low']].max(axis=1)) |
            (df.low > df[['open', 'close', 'high']].min(axis=1))).any():
        raise ValueError('OHLC 價格範圍不一致')
    if len(df) < 400:
        raise ValueError('至少需要 400 根 K 線')
    if df.timestamp.diff().dropna().nunique() != 1:
        raise ValueError('K 線間隔不一致，請先修復缺漏資料')
    return df


def features(df):
    # All features use only the current closed candle and its past.
    c = df.close
    r = np.log(c).diff()
    cols = [r, (df.high - df.low) / c, (c - df.open) / df.open,
            np.log1p(df.volume).diff()]
    for w in (4, 12, 24, 48):
        cols += [c / c.rolling(w).mean() - 1,
                 r.rolling(w).std(), r.rolling(w).mean()]
    return pd.concat(cols, axis=1).iloc[48:-2].to_numpy(dtype=np.float32)


class FlyBrain(nn.Module):
    def __init__(self, inputs, neurons=2048):
        super().__init__()
        # Fixed sparse PN -> KC connections; train only the MBON readout.
        weights = torch.zeros(inputs, neurons)
        for k in range(neurons):
            ix = torch.randperm(inputs)[:min(6, inputs)]
            weights[ix, k] = torch.randn(len(ix)) / math.sqrt(len(ix))
        self.register_buffer('projection', weights)
        self.readout = nn.Linear(neurons, 1)
        self.active = max(1, int(neurons * 0.05))

    def forward(self, x):
        kc = torch.relu(x @ self.projection)
        values, indices = kc.topk(self.active, dim=-1)
        sparse = torch.zeros_like(kc).scatter(-1, indices, values)
        return self.readout(sparse).squeeze(-1)


def simulate(pred, df, rows, args):
    cash, units = args.capital, 0.0
    peak, halted = cash, False
    log = []
    cost = (args.fee_bps + args.slippage_bps) / 10000
    # A signal at close[t] executes at open[t+1]; mark equity at open[t+2].
    for forecast, t in zip(pred, rows):
        price = float(df.open.iloc[t + 1])
        equity = cash + units * price
        peak = max(peak, equity)
        halted = halted or equity <= peak * (1 - args.max_drawdown)
        target = args.max_position if forecast > args.threshold and not halted else 0.0
        delta = target * equity / price - units
        action = 'HOLD'
        if abs(delta * price) >= 1:
            if delta > 0:
                delta = min(delta, cash / (price * (1 + cost)))
                cash -= delta * price * (1 + cost)
                action = 'BUY'
            else:
                cash -= delta * price * (1 - cost)
                action = 'SELL'
            units += delta
        next_equity = cash + units * float(df.open.iloc[t + 2])
        peak = max(peak, next_equity)
        halted = halted or next_equity <= peak * (1 - args.max_drawdown)
        log.append({'signal_time': str(df.timestamp.iloc[t]),
                    'execution_time': str(df.timestamp.iloc[t + 1]),
                    'mark_time': str(df.timestamp.iloc[t + 2]),
                    'prediction': float(forecast), 'action': action,
                    'price': price, 'cash': cash, 'units': units,
                    'equity': next_equity, 'halted': halted})
    # Liquidate at the final observed mark, including exit costs.
    final = cash + units * float(df.open.iloc[rows[-1] + 2]) * (1 - cost)
    curve = np.array([args.capital] + [x['equity'] for x in log] + [final])
    dd = 1 - curve / np.maximum.accumulate(curve)
    baseline = (float(df.open.iloc[rows[-1] + 2]) /
                float(df.open.iloc[rows[0] + 1]) * (1 - cost) / (1 + cost) - 1)
    return log, {'final_equity_after_exit': final,
                 'return_pct': (final / args.capital - 1) * 100,
                 'max_drawdown_pct': float(dd.max() * 100),
                 'buy_hold_return_pct': baseline * 100,
                 'orders': sum(x['action'] != 'HOLD' for x in log) + int(units > 0),
                 'risk_halted': bool(halted), 'mode': 'historical_paper_only'}


def run(args):
    dev = device_for(args.device)
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    df = load_bars(args.csv)
    x = features(df)
    rows = np.arange(48, len(df) - 2)
    y = np.log(df.open.shift(-2) / df.open.shift(-1)).iloc[48:-2].to_numpy(np.float32)
    n = len(x)
    a, b = int(n * .6), int(n * .8)
    # Purge the last two labels from train/validation at each boundary.
    mean, std = x[:a-2].mean(0), x[:a-2].std(0).clip(1e-6)
    x = np.clip((x - mean) / std, -10, 10)
    xt = torch.tensor(x, device=dev)
    yt = torch.tensor(y * 100, device=dev)
    model = FlyBrain(x.shape[1], args.neurons).to(dev)
    optimizer = torch.optim.AdamW(model.readout.parameters(), lr=.001)
    best_loss, best_state = float('inf'), None
    for epoch in range(args.epochs):
        model.train()
        order = torch.randperm(a - 2, device=dev)
        for batch in order.split(args.batch_size):
            optimizer.zero_grad()
            loss = nn.functional.mse_loss(model(xt[batch]), yt[batch])
            loss.backward()
            optimizer.step()
        model.eval()
        with torch.no_grad():
            val = float(nn.functional.mse_loss(model(xt[a:b-2]), yt[a:b-2]))
        if val < best_loss:
            best_loss, best_state = val, copy.deepcopy(model.state_dict())
        print(f'epoch={epoch+1} validation_mse={val:.6f}', flush=True)
    model.load_state_dict(best_state)
    with torch.no_grad():
        pred = torch.cat([model(batch) for batch in xt[b:].split(args.batch_size)]).cpu().numpy() / 100
    log, report = simulate(pred, df, rows[b:], args)
    report.update({'device': str(dev), 'test_start': log[0]['signal_time'],
                   'test_end': log[-1]['mark_time'], 'validation_mse': best_loss,
                   'config': vars(args)})
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with (out / 'trades.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=log[0].keys())
        writer.writeheader()
        writer.writerows(log)
    (out / 'report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    torch.save({'state_dict': best_state, 'mean': mean.tolist(), 'std': std.tolist(),
                'inputs': x.shape[1], 'neurons': args.neurons, 'config': vars(args)}, out / 'model.pt')
    print(json.dumps(report, indent=2, ensure_ascii=False))


def download(args):
    if not args.symbol.isalnum():
        raise ValueError('symbol 只能包含英文字母與數字')
    query = urllib.parse.urlencode({'symbol': args.symbol.upper(), 'interval': '1h', 'limit': 1000})
    req = urllib.request.Request('https://api.binance.com/api/v3/klines?' + query,
                                 headers={'User-Agent': 'fly-crypto-research/1.0'})
    with urllib.request.urlopen(req, timeout=30) as response:
        data = json.load(response)
    now = pd.Timestamp.now(tz='UTC').timestamp() * 1000
    records = [[pd.to_datetime(k[0], unit='ms', utc=True).isoformat(), *k[1:6]]
               for k in data if k[6] < now]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(records, columns=['timestamp','open','high','low','close','volume']).to_csv(out, index=False)
    print(f'已儲存 {len(records)} 根已收盤 K 線：{out}')


def demo(args):
    rng = np.random.default_rng(42)
    n = 2000
    close = 100 * np.exp(np.cumsum(rng.normal(0, .007, n)))
    opening = np.r_[close[0], close[:-1]]
    df = pd.DataFrame({'timestamp': pd.date_range('2024-01-01', periods=n, freq='h', tz='UTC'),
                       'open': opening, 'high': np.maximum(opening, close) * 1.002,
                       'low': np.minimum(opening, close) * .998,
                       'close': close, 'volume': rng.lognormal(5, 1, n)})
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(args.out, index=False)
    print('已建立合成資料；不可用於評估獲利能力。')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('doctor')
    d = sub.add_parser('download')
    d.add_argument('--symbol', default='PAXGUSDT')
    d.add_argument('--out', default='data/paxg.csv')
    s = sub.add_parser('demo-data')
    s.add_argument('--out', default='data/demo.csv')
    p = sub.add_parser('backtest')
    p.add_argument('--csv', required=True)
    p.add_argument('--device', choices=['cuda', 'cpu'], default='cuda')
    p.add_argument('--epochs', type=int, default=30)
    p.add_argument('--neurons', type=int, default=2048)
    p.add_argument('--batch-size', type=int, default=256)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--capital', type=float, default=10000)
    p.add_argument('--max-position', type=float, default=.25)
    p.add_argument('--max-drawdown', type=float, default=.10)
    p.add_argument('--fee-bps', type=float, default=10)
    p.add_argument('--slippage-bps', type=float, default=5)
    p.add_argument('--threshold', type=float, default=.003)
    p.add_argument('--out', default='runs/latest')
    args = parser.parse_args()
    if args.command == 'doctor':
        print('PyTorch:', torch.__version__, 'CUDA:', torch.version.cuda)
        dev = device_for('cuda')
        print('GPU:', torch.cuda.get_device_name(0))
        print('GPU matrix check:', (torch.ones((128,128), device=dev) @ torch.ones((128,128), device=dev)).mean().item())
    elif args.command == 'download':
        download(args)
    elif args.command == 'demo-data':
        demo(args)
    else:
        if not (args.epochs > 0 and args.neurons > 0 and args.batch_size > 0 and
                args.capital > 0 and 0 < args.max_position <= 1 and
                0 < args.max_drawdown < 1 and args.threshold >= 0 and
                args.fee_bps >= 0 and args.slippage_bps >= 0 and
                args.fee_bps + args.slippage_bps < 10000):
            parser.error('無效的訓練或風險參數')
        run(args)


if __name__ == '__main__':
    main()
