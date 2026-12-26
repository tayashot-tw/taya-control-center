"""Export a strictly de-identified market + neural firing CSV dataset for Google Colab GPU research.

Contains ONLY public market quotes and aggregate neural readout telemetry.
NEVER exports account balances, order IDs, wallet addresses, API keys, or host identifiers.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path

import quant_audit

COLUMNS = [
    'ts_unix',
    'time_utc',
    'pair',
    'bid',
    'ask',
    'spread_pct',
    'left_hz',
    'right_hz',
    'gate_spikes',
    'total_spikes',
    'directional_strength',
    'evidence_confidence',
    'short_return_pct',
    'quarter_return_pct',
    'move_pct',
    'trend_pct',
    'worker_revision',
]


def _ts_unix(value: str | None) -> float | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return round(dt.timestamp(), 3)
    except ValueError:
        return None


def export_dataset(run_dir: Path, out_csv: Path, *, max_per_pair: int = 25000) -> dict:
    rows: list[dict] = []
    audit_events: list[dict] = []

    for fn, pair in (('events-KAS.jsonl', 'KAS-USDT'), ('events-PAXG.jsonl', 'PAXG-USDT')):
        path = run_dir / fn
        if not path.exists():
            continue
        with path.open('r', encoding='utf-8', errors='replace') as f:
            lines = f.readlines()[-max_per_pair:]
        for ln in lines:
            try:
                ev = json.loads(ln)
            except Exception:
                continue
            dec = ev.get('decision') or {}
            bid = dec.get('input_bid')
            ask = dec.get('input_ask')
            ts_u = _ts_unix(ev.get('time'))
            if ts_u is None or not bid or not ask:
                continue
            sel = dec.get('selection') or {}
            rows.append({
                'ts_unix': ts_u,
                'time_utc': ev.get('time'),
                'pair': pair,
                'bid': bid,
                'ask': ask,
                'spread_pct': sel.get('spread_pct', ''),
                'left_hz': dec.get('left_hz', ''),
                'right_hz': dec.get('right_hz', ''),
                'gate_spikes': dec.get('gate_spikes', ''),
                'total_spikes': dec.get('total_spikes', ''),
                'directional_strength': dec.get('directional_strength', ''),
                'evidence_confidence': dec.get('evidence_confidence', ''),
                'short_return_pct': dec.get('short_return_pct', ''),
                'quarter_return_pct': dec.get('quarter_return_pct', ''),
                'move_pct': sel.get('move_pct', ''),
                'trend_pct': dec.get('trend_pct', ''),
                'worker_revision': dec.get('worker_revision', ''),
            })
            audit_events.append(ev)

    rows.sort(key=lambda r: (r['pair'], r['ts_unix']))
    bitemporal = quant_audit.audit_bitemporal(audit_events[-6000:])

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    return {
        'output_csv': str(out_csv),
        'rows': len(rows),
        'bytes': out_csv.stat().st_size,
        'bitemporal_status': bitemporal['status'],
        'bitemporal_violations': bitemporal['violations_count'],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description='Export de-identified dataset for Google Colab GPU research')
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--max-per-pair', type=int, default=25000)
    args = parser.parse_args()
    summary = export_dataset(args.run_dir, args.out, max_per_pair=args.max_per_pair)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary['bitemporal_status'] == 'PASS' else 2


if __name__ == '__main__':
    raise SystemExit(main())
