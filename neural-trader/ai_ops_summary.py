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
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import re
from typing import Any

import quant_audit

DEFAULT_MODEL = 'gemini-3.5-flash-lite'
FREE_TIER_MODELS = ('gemini-3.5-flash-lite', 'gemini-3.1-flash-lite', 'gemini-helium')
DEFAULT_MAX_DAILY_CALLS = 20
DEFAULT_MAX_OUTPUT_TOKENS = 800
QUOTA_ERROR_MARKERS = ('429', 'RESOURCE_EXHAUSTED', 'QUOTA', 'RATE_LIMIT', 'BILLING')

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


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%d')


def _month_utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m')


def _estimated_call_usd(model: str) -> float:
    return 0.0005 if 'flash-lite' in model else 0.002


def _load_guard(guard_path: Path) -> dict[str, Any]:
    today = _today_utc()
    month = _month_utc()
    est_month = 0.0
    if guard_path.exists():
        try:
            data = json.loads(guard_path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                if data.get('month_utc') == month:
                    est_month = max(0.0, float(data.get('estimated_month_usd') or 0.0))
                if data.get('date_utc') == today:
                    data.setdefault('month_utc', month)
                    data.setdefault('estimated_month_usd', round(est_month, 6))
                    data.setdefault('mode', 'local_fallback' if data.get('halted_for_quota') else 'cloud')
                    return data
        except Exception:
            pass
    return {
        'date_utc': today,
        'calls_today': 0,
        'month_utc': month,
        'estimated_month_usd': round(est_month, 6),
        'halted_for_quota': False,
        'mode': 'cloud',
        'last_reason': '',
    }


def _save_guard(guard_path: Path, data: dict[str, Any]) -> None:
    guard_path.parent.mkdir(parents=True, exist_ok=True)
    guard_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def check_free_quota_guard(
    guard_path: Path,
    *,
    model: str,
    max_daily_calls: int = DEFAULT_MAX_DAILY_CALLS,
    free_tier_only: bool = True,
) -> dict[str, Any]:
    """Fail closed before any API call if free-tier cap or quota latch was reached."""
    if free_tier_only and model not in FREE_TIER_MODELS:
        raise RuntimeError(
            f'Blocked by free-tier guard: model "{model}" is not in free-tier allowlist {FREE_TIER_MODELS}.'
        )
    if max_daily_calls <= 0:
        raise RuntimeError('Cloud AI summary is disabled (max_daily_calls <= 0).')
    state = _load_guard(guard_path)
    if state.get('halted_for_quota'):
        raise RuntimeError(
            f'Stopped by free-quota guard for UTC day {state["date_utc"]}: '
            f'prior quota/429 stop latched ({state.get("last_reason")}). Zero extra charges incurred.'
        )
    if int(state.get('calls_today', 0)) >= max_daily_calls:
        raise RuntimeError(
            f'Stopped by free-quota guard: reached daily limit {state["calls_today"]}/{max_daily_calls} '
            f'for UTC day {state["date_utc"]}. Zero extra charges incurred.'
        )
    return state


def generate_local_fallback_summary(telemetry: dict[str, Any], reason: str) -> str:
    """Deterministic zero-VRAM, zero-cloud-cost local health summary when cloud quota is exhausted."""
    nt = telemetry.get('neural_trader') or {}
    gm = telemetry.get('gpu_mining') or {}
    rt = telemetry.get('router_health') or {}
    lines = [
        f'[本機備援模式] 雲端免費／Pro 額度已觸及上限並自動停止呼叫（{reason}）。',
        '所有本機核心程序（神經交易、挖礦、直播、NAS 備份）持續運行不中斷，以下為本機即時健檢：',
    ]
    bt_ok = nt.get('bitemporal_main') == 'PASS' and nt.get('bitemporal_kas') == 'PASS'
    lines.append(
        f"1. 神經元交易（{nt.get('worker_revision', '—')}）：雙時態稽核 {'PASS' if bt_ok else '需檢查'}，"
        f"對本金報酬 {nt.get('total_return_pct', '—')}%、近 {nt.get('window_hours', '—')}h 最大回撤 {nt.get('max_drawdown_pct', '—')}%。"
    )
    if gm:
        temp_note = '正常' if (gm.get('max_temp_c') or 0) < 78 else '偏高，建議檢查散熱'
        lines.append(
            f"2. GPU 挖礦：均算力 {gm.get('avg_hashrate')} {gm.get('unit')}、均功耗 {gm.get('avg_power_w')} W、"
            f"均溫 {gm.get('avg_temp_c')}°C（最高 {gm.get('max_temp_c')}°C，{temp_note}）。"
        )
    if rt:
        mem_mb = round(int(rt['mem_available_kb']) / 1024.0, 1) if str(rt.get('mem_available_kb', '')).isdigit() else '—'
        slab_mb = round(int(rt['sunreclaim_kb']) / 1024.0, 1) if str(rt.get('sunreclaim_kb', '')).isdigit() else '—'
        lines.append(
            f"3. 路由器（RT-BE92U）：{rt.get('uptime', '—')}、Load {rt.get('load_avg', '—')}、"
            f"MemAvailable {mem_mb} MB、SUnreclaim {slab_mb} MB。"
        )
    lines.append('4. 費用保護：今日已鎖定停止所有額外雲端付費呼叫，將於次日 UTC 00:00 自動重置計數。')
    return '\n'.join(lines)


def generate_summary(
    telemetry: dict[str, Any],
    *,
    model: str = DEFAULT_MODEL,
    guard_path: Path | None = None,
    max_daily_calls: int = DEFAULT_MAX_DAILY_CALLS,
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
    free_tier_only: bool = True,
    fallback_local: bool = True,
) -> str:
    """Call Gemini Interactions API (`google-genai >= 3.8.0`) with zero local VRAM usage,
    strict fail-closed free-quota protection, and seamless local fallback on exhaustion."""
    state = None
    if guard_path is not None:
        try:
            state = check_free_quota_guard(
                guard_path,
                model=model,
                max_daily_calls=max_daily_calls,
                free_tier_only=free_tier_only,
            )
        except RuntimeError as exc:
            if fallback_local:
                return generate_local_fallback_summary(telemetry, str(exc))
            raise
    api_key = os.environ.get('GEMINI_API_KEY') or os.environ.get('GOOGLE_API_KEY')
    if not api_key:
        msg = '尚未設定 GEMINI_API_KEY'
        if fallback_local:
            return generate_local_fallback_summary(telemetry, msg)
        raise RuntimeError(msg)
    try:
        from google import genai
    except ImportError as exc:
        if fallback_local:
            return generate_local_fallback_summary(telemetry, 'google-genai SDK 未安裝')
        raise RuntimeError(
            'google-genai SDK is not installed. Run: pip install -U google-genai'
        ) from exc

    client = genai.Client(api_key=api_key, http_options={'timeout': 30_000})
    prompt = '以下是最新去識別化系統遙測 JSON，請進行健康評估與優化建議：\n' + json.dumps(
        telemetry, ensure_ascii=False, indent=2
    )
    try:
        interaction = client.interactions.create(
            model=model,
            system_instruction=SYSTEM_INSTRUCTION,
            input=prompt,
            generation_config={'max_output_tokens': int(max_output_tokens)},
            store=False,
        )
    except Exception as exc:
        msg = f'{type(exc).__name__}: {exc}'
        if guard_path is not None and state is not None:
            if any(marker in msg.upper() for marker in QUOTA_ERROR_MARKERS):
                state['halted_for_quota'] = True
                state['mode'] = 'local_fallback'
                state['last_reason'] = msg[:160]
                _save_guard(guard_path, state)
                if fallback_local:
                    return generate_local_fallback_summary(telemetry, '雲端回應 429／額度已用罄，已自動鎖定停呼')
                raise RuntimeError(
                    'Free quota exhausted (429/quota response). Latched hard stop for today to prevent any paid overage.'
                ) from exc
        if fallback_local:
            return generate_local_fallback_summary(telemetry, f'雲端暫時無法連線（{type(exc).__name__}）')
        raise

    if guard_path is not None and state is not None:
        state['calls_today'] = int(state.get('calls_today', 0)) + 1
        state['month_utc'] = _month_utc()
        state['estimated_month_usd'] = round(
            float(state.get('estimated_month_usd') or 0.0) + _estimated_call_usd(model),
            6,
        )
        state['mode'] = 'cloud'
        state['last_reason'] = 'ok'
        _save_guard(guard_path, state)
    return interaction.output_text or ''


def main() -> int:
    parser = argparse.ArgumentParser(description='Zero-VRAM Gemini AI ops summarizer')
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--miner-log', type=Path, default=None)
    parser.add_argument('--router-dir', type=Path, default=None)
    parser.add_argument('--model', default=DEFAULT_MODEL)
    parser.add_argument('--guard-file', type=Path, default=None, help='Path to daily free-quota guard JSON')
    parser.add_argument('--max-daily-calls', type=int, default=DEFAULT_MAX_DAILY_CALLS)
    parser.add_argument('--max-output-tokens', type=int, default=DEFAULT_MAX_OUTPUT_TOKENS)
    parser.add_argument('--allow-paid-models', action='store_true', help='Disable free-tier model allowlist')
    parser.add_argument('--dry-run', action='store_true', help='Print sanitized payload without API call')
    args = parser.parse_args()

    guard_path = args.guard_file or (args.run_dir.parent / 'gemini-usage-guard.json')
    telemetry = collect_sanitized_telemetry(
        args.run_dir,
        miner_log=args.miner_log,
        router_dir=args.router_dir,
    )
    if args.dry_run:
        guard_state = _load_guard(guard_path)
        print(json.dumps({
            'dry_run': True,
            'model': args.model,
            'free_tier_only': not args.allow_paid_models,
            'max_daily_calls': args.max_daily_calls,
            'guard_state': guard_state,
            'telemetry': telemetry,
        }, ensure_ascii=False, indent=2))
        return 0

    print(generate_summary(
        telemetry,
        model=args.model,
        guard_path=guard_path,
        max_daily_calls=args.max_daily_calls,
        max_output_tokens=args.max_output_tokens,
        free_tier_only=not args.allow_paid_models,
    ))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
