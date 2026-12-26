"""Zero-VRAM Cloud AI Operations Summarizer powered by Gemini API (Interactions API).

Replaces VRAM-heavy local LLMs (which competed with RTX 5070 mining/trading) by sending
ONLY strictly sanitized numeric telemetry to `gemini-helium` via `google-genai`.

Usage:
  1. Set GEMINI_API_KEY (from Google AI Studio / Google AI Pro Developer credits).
  2. Install current SDK if needed: pip install -U google-genai
  3. Run:
       python ai_ops_summary.py --run-dir runs/bigone-dual-live
     Or inspect the exact sanitized payload without calling the API:
       python ai_ops_summary.py --run-dir runs/bigone-dual-live --dry-run
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
from pathlib import Path
import re
from typing import Any

import quant_audit

DEFAULT_MODEL = 'gemini-3.5-flash-lite'

SYSTEM_INSTRUCTION = (
    '你是資深量化交易與居家伺服器維運工程師。'
    '請根據提供的去識別化系統遙測（神經元交易風控指標、GPU 挖礦能效、路由器記憶體狀態），'
    '用精簡繁體中文產出 5 點以內的異常診斷與具體行動建議。'
    '絕不臆測未提供的數據；若一切健康請明確標示正常。'
)


def _summarize_miner_log(miner_log: Path) -> dict[str, Any] | None:
    if not miner_log.exists():
        return None
    pat = re.compile(
        r'#0\s+\S+\s+.*?GPU\s+(?P<hr>[\d.]+)\s+(?P<unit>\w+/s)\s+(?P<temp>\d+)C\s+\S+\s+'
        r'(?P<w>[\d.]+)W\s+(?P<eff>[\d.]+)\s+(?P<cclk>\d+)'
    )
    samples = []
    with miner_log.open('r', encoding='utf-8', errors='replace') as f:
        for ln in f.readlines()[-1200:]:
            m = pat.search(ln)
            if m:
                samples.append((
                    float(m['hr']),
                    m['unit'],
                    int(m['temp']),
                    float(m['w']),
                    int(m['cclk']),
                ))
    if not samples:
        return None
    recent = samples[-60:]
    avg_w = sum(x[3] for x in recent) / len(recent)
    avg_hr = sum(x[0] for x in recent) / len(recent)
    avg_t = sum(x[2] for x in recent) / len(recent)
    max_t = max(x[2] for x in recent)
    return {
        'samples': len(recent),
        'unit': recent[-1][1],
        'avg_hashrate': round(avg_hr, 2),
        'avg_power_w': round(avg_w, 1),
        'avg_temp_c': round(avg_t, 1),
        'max_temp_c': max_t,
        'latest_cclk_mhz': recent[-1][4],
    }


def _summarize_router(router_dir: Path) -> dict[str, Any] | None:
    if not router_dir.exists():
        return None
    files = sorted(router_dir.glob('be92u-*.json.gz'))
    if not files:
        return None
    txt = gzip.decompress(files[-1].read_bytes()).decode('utf-8', errors='replace')
    out: dict[str, Any] = {'snapshot': files[-1].name}
    for key, pat in (
        ('uptime', r'up [^,"\\]+'),
        ('load_avg', r'load average: ([0-9., ]+)'),
        ('mem_available_kb', r'MemAvailable:\s*(\d+)\s*kB'),
        ('mem_free_kb', r'MemFree:\s*(\d+)\s*kB'),
        ('sunreclaim_kb', r'SUnreclaim:\s*(\d+)\s*kB'),
    ):
        m = re.search(pat, txt)
        if m:
            out[key] = m.group(1) if m.lastindex else m.group(0)
    return out


def collect_sanitized_telemetry(
    run_dir: Path,
    *,
    miner_log: Path | None = None,
    router_dir: Path | None = None,
    tail_events: int = 3000,
) -> dict[str, Any]:
    """Collect strictly sanitized numeric telemetry (zero keys, wallets, IPs, or IDs)."""
    audit = quant_audit.audit_live_directory(run_dir, max_tail_events=tail_events)
    m = audit.get('live_risk_metrics') or {}
    payload: dict[str, Any] = {
        'neural_trader': {
            'worker_revision': audit.get('worker_revision'),
            'bitemporal_main': (audit.get('bitemporal_main') or {}).get('status'),
            'bitemporal_kas': (audit.get('bitemporal_kas') or {}).get('status'),
            'window_hours': m.get('window_hours'),
            'total_return_pct': m.get('total_return_pct'),
            'twr_return_pct': m.get('twr_return_pct'),
            'max_drawdown_pct': m.get('max_drawdown_pct'),
            'realized_vol_annual_pct': m.get('realized_vol_annual_pct'),
        }
    }
    if miner_log is not None:
        miner_stats = _summarize_miner_log(miner_log)
        if miner_stats:
            payload['gpu_mining'] = miner_stats
    if router_dir is not None:
        router_stats = _summarize_router(router_dir)
        if router_stats:
            payload['router_health'] = router_stats
    return payload


def generate_summary(telemetry: dict[str, Any], *, model: str = DEFAULT_MODEL) -> str:
    """Call Gemini Interactions API (`google-genai >= 3.8.0`) with zero local VRAM usage."""
    api_key = os.environ.get('GEMINI_API_KEY') or os.environ.get('GOOGLE_API_KEY')
    if not api_key:
        raise RuntimeError(
            'Missing GEMINI_API_KEY environment variable. '
            'Create an API key in Google AI Studio and set GEMINI_API_KEY before calling without --dry-run.'
        )
    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError(
            'google-genai SDK is not installed. Run: pip install -U google-genai'
        ) from exc

    client = genai.Client(api_key=api_key, http_options={'timeout': 30_000})
    prompt = '以下是最新去識別化系統遙測 JSON，請進行健康評估與優化建議：\n' + json.dumps(
        telemetry, ensure_ascii=False, indent=2
    )
    interaction = client.interactions.create(
        model=model,
        system_instruction=SYSTEM_INSTRUCTION,
        input=prompt,
        store=False,
    )
    return interaction.output_text or ''


def main() -> int:
    parser = argparse.ArgumentParser(description='Zero-VRAM Gemini AI ops summarizer')
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--miner-log', type=Path, default=None)
    parser.add_argument('--router-dir', type=Path, default=None)
    parser.add_argument('--model', default=DEFAULT_MODEL)
    parser.add_argument('--dry-run', action='store_true', help='Print sanitized payload without API call')
    args = parser.parse_args()

    telemetry = collect_sanitized_telemetry(
        args.run_dir,
        miner_log=args.miner_log,
        router_dir=args.router_dir,
    )
    if args.dry_run:
        print(json.dumps({'dry_run': True, 'model': args.model, 'telemetry': telemetry}, ensure_ascii=False, indent=2))
        return 0

    print(generate_summary(telemetry, model=args.model))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
