"""Lightweight pure-Python quantitative audit, bitemporal check, and tabular regression harness.

Inspired by three institutional financial engineering concepts, implemented with zero
heavy external dependencies (no JVM, no scipy, no institutional API required):
1. Risk Metrics (GS Quant style): hourly-resampled volatility, Sharpe, Sortino, drawdown, fee drag.
2. Bitemporal Look-Ahead Audit (Reladomo style): verifies business_time <= processing_time across
   candles, multi-timeframe bars, and external market feeds.
3. Tabular Regression Diff (Tablasco style): cell-level deterministic comparison of strategy/risk
   replay tables built directly on top of the live `risk_controls` module.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
from typing import Any

from bigone_client import D, decimal
import risk_controls

HOURS_PER_YEAR = 8760.0

DEFAULT_RULES = {
    'name': 'KAS-USDT',
    'base_scale': 2,
    'quote_scale': 5,
    'min_quote_value': '1.5',
    'max_quote_value': '100000',
    'min_base_amount': '1',
    'maker_fee_rate': '0.002',
    'taker_fee_rate': '0.002',
    'fee_source': 'audit-replay',
}


def _parse_ts(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        return v if math.isfinite(v) else None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return None
    return None


def resample_hourly(series: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Collapse irregular/20s equity snapshots into last-value-per-hour bars to avoid noise inflation."""
    if not series:
        return []
    ordered = sorted((float(t), float(v)) for t, v in series if math.isfinite(t) and math.isfinite(v))
    buckets: dict[int, tuple[float, float]] = {}
    for t, v in ordered:
        hr = int(t // 3600)
        buckets[hr] = (float((hr + 1) * 3600), v)
    return [buckets[k] for k in sorted(buckets)]


def compute_risk_metrics(
    equity_series: list[tuple[float, float]] | list[tuple[float, float, Any]],
    *,
    initial_capital: float | None = None,
    total_fees: float = 0.0,
    resample_to_hourly: bool = True,
) -> dict[str, Any]:
    """Compute realized volatility, Sharpe, Sortino, max drawdown, and fee drag.

    Supports optional 3-tuple `(ts, equity, capital_epoch)` so capital inflows/outflows
    across epoch transitions are excluded from return/volatility (time-weighted return).
    """
    raw_rows: list[tuple[float, float, Any]] = []
    for item in equity_series:
        if len(item) >= 3:
            t, v, ep = float(item[0]), float(item[1]), item[2]
        else:
            t, v, ep = float(item[0]), float(item[1]), None
        if math.isfinite(t) and math.isfinite(v) and v > 0:
            raw_rows.append((t, v, ep))
    raw_rows.sort(key=lambda r: r[0])

    if len(raw_rows) < 2:
        return {
            'bars_used': len(raw_rows),
            'window_hours': 0.0,
            'total_return_pct': 0.0,
            'twr_return_pct': 0.0,
            'max_drawdown_pct': 0.0,
            'max_dd_duration_hours': 0.0,
            'realized_vol_annual_pct': None,
            'sharpe_annual': None,
            'sortino_annual': None,
            'return_to_max_dd': None,
            'fee_drag_pct': 0.0,
            'epoch_transitions_skipped': 0,
        }

    # Build time-weighted wealth index (immune to capital deposit jumps across capital_epoch)
    wealth_pts: list[tuple[float, float, Any]] = [(raw_rows[0][0], 1.0, raw_rows[0][2])]
    epoch_skips = 0
    for i in range(1, len(raw_rows)):
        t_prev, v_prev, ep_prev = raw_rows[i - 1]
        t_cur, v_cur, ep_cur = raw_rows[i]
        prev_w = wealth_pts[-1][1]
        if ep_prev is not None and ep_cur is not None and ep_cur != ep_prev:
            epoch_skips += 1
            wealth_pts.append((t_cur, prev_w, ep_cur))
        else:
            wealth_pts.append((t_cur, prev_w * (v_cur / v_prev), ep_cur))

    # Exact peak-to-trough drawdown across full-resolution TWR wealth curve
    peak_val = wealth_pts[0][1]
    peak_ts = wealth_pts[0][0]
    max_dd = 0.0
    max_dd_dur_s = 0.0
    for t, w, _ in wealth_pts:
        if w >= peak_val:
            peak_val = w
            peak_ts = t
        else:
            dd = (peak_val - w) / peak_val
            if dd > max_dd:
                max_dd = dd
            dur = t - peak_ts
            if dur > max_dd_dur_s:
                max_dd_dur_s = dur

    start_val = float(initial_capital) if (initial_capital and initial_capital > 0) else raw_rows[0][1]
    end_val = raw_rows[-1][1]
    total_ret = (end_val / start_val) - 1.0
    twr_ret = wealth_pts[-1][1] - 1.0
    window_hours = max(0.0, (raw_rows[-1][0] - raw_rows[0][0]) / 3600.0)

    twr_pairs = [(t, w) for t, w, _ in wealth_pts]
    bars = resample_hourly(twr_pairs) if resample_to_hourly else twr_pairs
    rets: list[float] = []
    if len(bars) >= 2:
        for i in range(1, len(bars)):
            prev_v = bars[i - 1][1]
            curr_v = bars[i][1]
            if prev_v > 0:
                rets.append((curr_v / prev_v) - 1.0)

    vol_annual: float | None = None
    sharpe_annual: float | None = None
    sortino_annual: float | None = None
    if len(rets) >= 2:
        mean_r = sum(rets) / len(rets)
        var = sum((r - mean_r) ** 2 for r in rets) / (len(rets) - 1)
        std_r = math.sqrt(max(0.0, var))
        dt_hours = [max(1e-6, (bars[i][0] - bars[i - 1][0]) / 3600.0) for i in range(1, len(bars))]
        dt_hours.sort()
        med_h = dt_hours[len(dt_hours) // 2]
        periods_per_year = HOURS_PER_YEAR / med_h
        if std_r > 1e-12:
            vol_annual = std_r * math.sqrt(periods_per_year)
            sharpe_annual = (mean_r / std_r) * math.sqrt(periods_per_year)
        downside_sq = [min(0.0, r) ** 2 for r in rets]
        down_dev = math.sqrt(sum(downside_sq) / len(rets))
        if down_dev > 1e-12:
            sortino_annual = (mean_r / down_dev) * math.sqrt(periods_per_year)

    ret_to_dd = round(twr_ret / max_dd, 4) if max_dd > 1e-9 else None
    fee_drag = (total_fees / start_val) * 100.0 if start_val > 0 else 0.0

    return {
        'bars_used': len(bars),
        'window_hours': round(window_hours, 2),
        'total_return_pct': round(total_ret * 100.0, 4),
        'twr_return_pct': round(twr_ret * 100.0, 4),
        'max_drawdown_pct': round(max_dd * 100.0, 4),
        'max_dd_duration_hours': round(max_dd_dur_s / 3600.0, 2),
        'realized_vol_annual_pct': round(vol_annual * 100.0, 2) if vol_annual is not None else None,
        'sharpe_annual': round(sharpe_annual, 3) if sharpe_annual is not None else None,
        'sortino_annual': round(sortino_annual, 3) if sortino_annual is not None else None,
        'return_to_max_dd': ret_to_dd,
        'fee_drag_pct': round(fee_drag, 4),
        'epoch_transitions_skipped': epoch_skips,
    }


def audit_bitemporal(
    events: list[dict[str, Any]],
    *,
    clock_tolerance_s: float = 5.0,
) -> dict[str, Any]:
    """Verify bitemporal ordering: business_time <= observation_time <= processing_time.

    Detects look-ahead bias across candles, multi-timeframe bars, external trend feeds,
    and non-monotonic decision timestamps.
    """
    violations: list[dict[str, Any]] = []
    by_rule: Counter[str] = Counter()
    checked = 0
    max_lag_s = 0.0
    prev_slot_by_rev: dict[str, float] = {}

    def record(rule: str, idx: int, detail: str) -> None:
        by_rule[rule] += 1
        if len(violations) < 10:
            violations.append({'index': idx, 'rule': rule, 'detail': detail})

    for idx, ev in enumerate(events):
        proc_t = _parse_ts(ev.get('time'))
        if proc_t is None:
            record('MISSING_EVENT_TIME', idx, 'Event has no parseable ISO timestamp')
            continue
        checked += 1
        dec = ev.get('decision') or {}

        # 1. Primary closed candle must not be from the future relative to event time
        candle_t = _parse_ts(ev.get('candle'))
        if candle_t is not None:
            if candle_t > proc_t + clock_tolerance_s:
                record('FUTURE_CANDLE', idx, f'candle={ev.get("candle")} > event={ev.get("time")}')
            else:
                lag = proc_t - candle_t
                if lag > max_lag_s:
                    max_lag_s = lag

        # 2. Multi-timeframe closed bar timestamps
        for field in ('m15_last_time', 'h1_last_time', 'daily_last_time'):
            bt = _parse_ts(dec.get(field))
            if bt is not None and bt > proc_t + clock_tolerance_s:
                record('FUTURE_MULTISCALE_BAR', idx, f'{field}={dec.get(field)} > event={ev.get("time")}')

        # 3. External exchange trends (e.g. Binance, LBank)
        ext = dec.get('external_trends') or {}
        obs_t = _parse_ts(ext.get('observed_at'))
        if obs_t is not None and obs_t > proc_t + clock_tolerance_s:
            record('FUTURE_EXTERNAL_OBS', idx, f'observed_at={obs_t} > proc_t={proc_t}')
        sources = ext.get('sources') or {}
        for src_name, frames in sources.items():
            if not isinstance(frames, dict):
                continue
            for tf, item in frames.items():
                if not isinstance(item, dict) or item.get('status') != 'ok':
                    continue
                ct = _parse_ts(item.get('closed_at'))
                if ct is None:
                    continue
                ref_t = obs_t if obs_t is not None else proc_t
                if ct > ref_t + clock_tolerance_s:
                    record('FUTURE_EXTERNAL_BAR', idx, f'{src_name}.{tf} closed_at={ct} > obs={ref_t}')

        # 4. Monotonic decision_slot within the same worker revision
        rev = str(dec.get('worker_revision') or 'unknown')
        slot = _parse_ts(dec.get('decision_slot'))
        if slot is not None:
            prev_slot = prev_slot_by_rev.get(rev)
            if prev_slot is not None and slot < prev_slot - clock_tolerance_s:
                record('NON_MONOTONIC_SLOT', idx, f'rev={rev} slot={slot} < prev={prev_slot}')
            prev_slot_by_rev[rev] = slot

    return {
        'status': 'PASS' if not by_rule else 'FAIL',
        'checked_events': checked,
        'violations_count': sum(by_rule.values()),
        'violations_by_rule': dict(by_rule),
        'max_candle_lag_seconds': round(max_lag_s, 2),
        'sample_violations': violations,
    }


def replay_risk_policy(
    quotes: list[tuple[float, Decimal, Decimal]],
    *,
    policy: dict[str, Any],
    start_cash: Decimal,
    start_base: Decimal,
    start_cost_basis: Decimal,
    start_anchor: Decimal | None = None,
    rules: dict[str, Any] | None = None,
    pair: str = 'KAS-USDT',
) -> dict[str, Any]:
    """Deterministic Decimal-exact replay directly exercising production `risk_controls`."""
    rules = dict(rules or DEFAULT_RULES)
    validated = risk_controls.validate(policy)
    fee = max(D(0), decimal(rules['maker_fee_rate']), decimal(rules['taker_fee_rate']))

    cash = decimal(start_cash)
    base = decimal(start_base)
    memory: dict[str, Any] = {
        'base': str(base),
        'cost_basis_usdt': str(decimal(start_cost_basis)),
        'tp_anchor_price': str(decimal(start_anchor)) if start_anchor is not None else None,
        'peak_bid_price': None,
    }
    initial_eq = float(cash + base * quotes[0][1] * (D(1) - fee)) if quotes else float(cash)

    equity_pts: list[tuple[float, float]] = []
    trades: list[dict[str, Any]] = []
    total_fees = D(0)

    for ts, bid, ask in quotes:
        bid_d, ask_d = decimal(bid), decimal(ask)
        eq = cash + base * bid_d * (D(1) - fee)
        equity_pts.append((float(ts), float(eq)))
        if base <= 0:
            continue
        risk_controls.update_position_peak(memory, base, bid_d)
        payload, meta = risk_controls.plan_risk_exit(pair, memory, base, bid_d, ask_d, rules, validated)
        if payload is not None:
            qty = decimal(payload['amount'])
            px = decimal(payload['price'])
            gross = qty * px
            fee_paid = gross * decimal(rules['maker_fee_rate'])
            proceeds = gross - fee_paid
            total_fees += fee_paid
            prev_base, prev_cash = base, cash
            base = max(D(0), base - qty)
            cash = cash + proceeds
            intent = {'payload': payload, 'risk_reason': meta['risk_reason']}
            risk_controls.record_position_cost(memory, prev_base, prev_cash, base, cash, intent)
            trades.append({
                'ts': float(ts),
                'reason': meta['risk_reason'],
                'price': str(px),
                'amount': str(qty),
                'fee_usdt': round(float(fee_paid), 6),
            })

    end_bid = decimal(quotes[-1][1]) if quotes else D(0)
    end_eq = float(cash + base * end_bid * (D(1) - fee))
    metrics = compute_risk_metrics(
        equity_pts,
        initial_capital=initial_eq,
        total_fees=float(total_fees),
        resample_to_hourly=True,
    )
    return {
        'initial_eq': round(initial_eq, 4),
        'end_eq': round(end_eq, 4),
        'pnl_usdt': round(end_eq - initial_eq, 4),
        'end_base': round(float(base), 4),
        'end_cash': round(float(cash), 4),
        'trade_count': len(trades),
        'total_fees_usdt': round(float(total_fees), 6),
        'max_drawdown_pct': metrics['max_drawdown_pct'],
        'return_to_max_dd': metrics['return_to_max_dd'],
        'sharpe_annual': metrics['sharpe_annual'],
        'sortino_annual': metrics['sortino_annual'],
        'trades': trades,
    }


def compare_tables(
    baseline_rows: list[dict[str, Any]],
    candidate_rows: list[dict[str, Any]],
    *,
    key_col: str = 'scenario',
    tolerances: dict[str, float] | None = None,
    ignore_cols: set[str] | None = None,
) -> dict[str, Any]:
    """Tablasco-style cell-by-cell tabular regression diff with per-column tolerances."""
    tolerances = tolerances or {}
    ignore_cols = set(ignore_cols or set()) | {key_col}

    base_map = {str(r[key_col]): r for r in baseline_rows}
    cand_map = {str(r[key_col]): r for r in candidate_rows}

    missing_keys = sorted(set(base_map) - set(cand_map))
    extra_keys = sorted(set(cand_map) - set(base_map))
    common_keys = sorted(set(base_map) & set(cand_map))

    diffs: list[dict[str, Any]] = []
    total_cells = 0

    for k in common_keys:
        b_row = base_map[k]
        c_row = cand_map[k]
        cols = sorted((set(b_row) | set(c_row)) - ignore_cols)
        for col in cols:
            total_cells += 1
            bv = b_row.get(col)
            cv = c_row.get(col)
            if bv == cv:
                continue
            if isinstance(bv, (int, float)) and isinstance(cv, (int, float)) and not isinstance(bv, bool) and not isinstance(cv, bool):
                delta = float(cv) - float(bv)
                tol = float(tolerances.get(col, 1e-9))
                if abs(delta) <= tol:
                    continue
                diffs.append({
                    'key': k,
                    'column': col,
                    'baseline': bv,
                    'candidate': cv,
                    'delta': round(delta, 6),
                })
            else:
                diffs.append({
                    'key': k,
                    'column': col,
                    'baseline': bv,
                    'candidate': cv,
                    'delta': None,
                })

    passed = not missing_keys and not extra_keys and not diffs
    return {
        'status': 'PASS' if passed else 'DIFF',
        'total_cells': total_cells,
        'changed_cells': len(diffs),
        'missing_keys': missing_keys,
        'extra_keys': extra_keys,
        'diffs': diffs,
    }


def format_diff_markdown(report: dict[str, Any]) -> str:
    """Render a compact Markdown summary of a tabular regression comparison."""
    lines = [
        f"Status: **{report['status']}** ({report['changed_cells']}/{report['total_cells']} cells changed)",
    ]
    if report['missing_keys']:
        lines.append(f"Missing scenarios: {', '.join(report['missing_keys'])}")
    if report['extra_keys']:
        lines.append(f"Extra scenarios: {', '.join(report['extra_keys'])}")
    if report['diffs']:
        lines.append('')
        lines.append('| Scenario | Column | Baseline | Candidate | Delta |')
        lines.append('|---|---|---:|---:|---:|')
        for d in report['diffs']:
            delta = '' if d['delta'] is None else f"{d['delta']:+.6g}"
            lines.append(f"| {d['key']} | {d['column']} | {d['baseline']} | {d['candidate']} | {delta} |")
    return '\n'.join(lines)


def audit_live_directory(run_dir: Path, *, max_tail_events: int = 5000) -> dict[str, Any]:
    """Read-only live run audit: bitemporal integrity + equity risk metrics + R11 vs R12 comparison."""
    events_path = run_dir / 'events.jsonl'
    kas_path = run_dir / 'events-KAS.jsonl'
    state_path = run_dir / 'state.json'

    state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}

    # Read recent events cleanly (tail-bounded for fast routine checks)
    def load_tail(path: Path, limit: int) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        out: list[dict[str, Any]] = []
        with path.open('r', encoding='utf-8', errors='replace') as f:
            lines = f.readlines()[-limit:]
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except Exception:
                continue
        return out

    recent_main = load_tail(events_path, max_tail_events)
    recent_kas = load_tail(kas_path, max_tail_events)

    bitemporal_main = audit_bitemporal(recent_main)
    bitemporal_kas = audit_bitemporal(recent_kas)

    eq_pts: list[tuple[float, float, Any]] = []
    for ev in recent_main:
        t = _parse_ts(ev.get('time'))
        eq_raw = ev.get('equity_usdt') or ev.get('equity')
        if t is not None and eq_raw is not None:
            try:
                eq_pts.append((t, float(eq_raw), ev.get('capital_epoch')))
            except (ValueError, TypeError):
                pass
    basis = float(state.get('capital_basis_usdt', 0) or 0) or None
    live_metrics = compute_risk_metrics(eq_pts, initial_capital=basis, resample_to_hourly=True)

    # Compare R11 vs R12 on the recorded KAS window if quotes exist
    kas_quotes: list[tuple[float, Decimal, Decimal]] = []
    for ev in recent_kas:
        t = _parse_ts(ev.get('time'))
        dec = ev.get('decision') or {}
        b = dec.get('input_bid')
        a = dec.get('input_ask')
        if t is not None and b and a:
            kas_quotes.append((t, decimal(b), decimal(a)))

    r11_policy = {
        'enabled': True,
        'max_position_fraction': '0.65',
        'take_profit_net_pct': '0.03',
        'take_profit_sell_fraction': '0.5',
        'trailing_arm_net_pct': '0',
        'trailing_drawdown_pct': '0',
        'trailing_min_net_pct': '0',
        'trailing_sell_fraction': '1.0',
        'stop_loss_net_pct': '0',
        'stop_loss_sell_fraction': '1.0',
    }
    r12_policy = dict(risk_controls.DEFAULT)

    replay_comparison = None
    if len(kas_quotes) >= 10:
        # Synthetic -15% stress path appended after latest quote
        last_t, last_b, _ = kas_quotes[-1]
        stress_crash = [
            (last_t + i * 360.0, (last_b * (D(1) - D('0.15') * D(i) / D(59))).quantize(D('0.00001')),
             (last_b * (D(1) - D('0.15') * D(i) / D(59)) * D('1.0028')).quantize(D('0.00001')))
            for i in range(60)
        ]
        kas_track = (state.get('tracks') or {}).get('KAS-USDT') or {}
        cur_base = decimal(kas_track.get('base', '582.56798'))
        cur_cost = decimal(kas_track.get('cost_basis_usdt', '13.067607'))
        cur_cash = decimal(state.get('cash', '18.026968'))
        cur_anchor = decimal(kas_track['tp_anchor_price']) if kas_track.get('tp_anchor_price') else None

        rows_r11 = []
        rows_r12 = []
        for name, q_seq in (('recent_live_window', kas_quotes), ('stress_crash_15pct', stress_crash)):
            res11 = replay_risk_policy(
                q_seq, policy=r11_policy, start_cash=cur_cash, start_base=cur_base,
                start_cost_basis=cur_cost, start_anchor=cur_anchor,
            )
            res12 = replay_risk_policy(
                q_seq, policy=r12_policy, start_cash=cur_cash, start_base=cur_base,
                start_cost_basis=cur_cost, start_anchor=cur_anchor,
            )
            keep_cols = ('end_eq', 'pnl_usdt', 'max_drawdown_pct', 'trade_count', 'end_base')
            rows_r11.append({'scenario': name, **{c: res11[c] for c in keep_cols}})
            rows_r12.append({'scenario': name, **{c: res12[c] for c in keep_cols}})
        replay_comparison = {
            'r11': rows_r11,
            'r12': rows_r12,
            'diff': compare_tables(rows_r11, rows_r12, tolerances={'end_eq': 0.001, 'pnl_usdt': 0.001}),
        }

    return {
        'worker_revision': (state.get('last_decision') or {}).get('worker_revision'),
        'last_equity': state.get('last_equity'),
        'capital_basis_usdt': state.get('capital_basis_usdt'),
        'bitemporal_main': bitemporal_main,
        'bitemporal_kas': bitemporal_kas,
        'live_risk_metrics': live_metrics,
        'replay_r11_vs_r12': replay_comparison,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description='Read-only quantitative audit for neural-trader')
    parser.add_argument('--run-dir', type=Path, required=True, help='Path to live/paper run directory')
    parser.add_argument('--tail', type=int, default=5000, help='Max recent events to audit')
    args = parser.parse_args()
    report = audit_live_directory(args.run_dir, max_tail_events=args.tail)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if (report['bitemporal_main']['status'] == 'PASS' and report['bitemporal_kas']['status'] == 'PASS') else 2


if __name__ == '__main__':
    raise SystemExit(main())
