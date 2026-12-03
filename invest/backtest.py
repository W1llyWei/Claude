"""Rule backtester (prompt #4).

Assumptions (all shown in the report):
- signal is computed on bar t's close; entry at bar t+1's OPEN (no look-ahead)
- stop/target are fixed ATR multiples from entry, ATR measured at bar t
- if a bar's range touches both stop and target, the STOP is assumed first (conservative)
- gaps through the stop fill at the open, not at the stop price
- one position at a time, 100% of equity per trade, no leverage
- round-trip cost = commissions + tax + slippage (from config)
- parameters are fixed in advance, NOT optimised on this data; the last 30% of
  the sample is reported separately as out-of-sample
"""
from __future__ import annotations

import argparse
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .indicators import atr

OOS_FRACTION = 0.3
MIN_TRADES = 20


@dataclass
class Rule:
    direction: str      # "long" | "short"
    stop_atr: float
    target_atr: float
    max_hold: int


def round_trip_cost_pct(market: str, cost_cfg: dict) -> float:
    c = cost_cfg.get(market, {})
    return 2 * c.get("commission_pct", 0) + c.get("sell_tax_pct", 0) + 2 * c.get("slippage_pct", 0)


def simulate(df: pd.DataFrame, signal: pd.Series, rule: Rule, cost_pct: float) -> pd.DataFrame:
    o, h, l, c = (df[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    a = atr(df).to_numpy(float)
    sig = signal.reindex(df.index).fillna(False).to_numpy(bool)
    d = 1 if rule.direction == "long" else -1
    n, i, trades = len(df), 0, []
    while i < n - 1:
        if not sig[i] or np.isnan(a[i]):
            i += 1
            continue
        e = i + 1
        entry = o[e]
        stop = entry - d * rule.stop_atr * a[i]
        target = entry + d * rule.target_atr * a[i]
        exit_px = exit_idx = reason = None
        last_bar = min(e + rule.max_hold, n) - 1
        for j in range(e, last_bar + 1):
            if d == 1:
                if o[j] <= stop:
                    exit_px, reason = o[j], "停損(跳空)"
                elif l[j] <= stop:
                    exit_px, reason = stop, "停損"
                elif o[j] >= target:
                    exit_px, reason = o[j], "達標(跳空)"
                elif h[j] >= target:
                    exit_px, reason = target, "達標"
            else:
                if o[j] >= stop:
                    exit_px, reason = o[j], "停損(跳空)"
                elif h[j] >= stop:
                    exit_px, reason = stop, "停損"
                elif o[j] <= target:
                    exit_px, reason = o[j], "達標(跳空)"
                elif l[j] <= target:
                    exit_px, reason = target, "達標"
            if exit_px is not None:
                exit_idx = j
                break
        if exit_px is None:
            if last_bar == n - 1 and e + rule.max_hold > n:
                break  # still open at end of data: excluded from statistics
            exit_idx, exit_px, reason = last_bar, c[last_bar], "時間出場"
        ret = d * (exit_px / entry - 1) * 100 - cost_pct
        trades.append({"entry_date": df.index[e], "entry": entry, "exit_date": df.index[exit_idx],
                       "exit": exit_px, "ret_pct": ret, "bars": exit_idx - e + 1, "reason": reason})
        i = exit_idx + 1
    return pd.DataFrame(trades)


def weekly_ma_daily(df: pd.DataFrame, n: int = 40) -> tuple[pd.Series, pd.Series]:
    """Weekly SMA(n) of completed weekly closes, mapped onto daily bars, plus a flag
    marking each week's last daily bar (the only bar where a weekly close is known)."""
    from .indicators import to_weekly
    w = to_weekly(df)
    wma = w["Close"].rolling(n).mean()
    week = df.index.to_period("W-FRI")
    wk_end = pd.Series(week != np.roll(week, -1), index=df.index)
    wk_end.iloc[-1] = False  # current week may be unfinished
    daily = pd.Series(wma.to_numpy(), index=w.index.to_period("W-FRI")).reindex(week).to_numpy()
    return pd.Series(daily, index=df.index), wk_end


def simulate_trend(df: pd.DataFrame, signal: pd.Series, stop_atr: float, max_hold: int,
                   cost_pct: float, wma_n: int = 40) -> pd.DataFrame:
    """Mid/long-term long holding: entry next open, initial ATR stop, exit at the next open
    after a WEEKLY close below the weekly MA(wma_n), or at the close after max_hold bars."""
    o, l, c = (df[k].to_numpy(float) for k in ("Open", "Low", "Close"))
    a = atr(df).to_numpy(float)
    wma, wk_end = weekly_ma_daily(df, wma_n)
    wma, wk_end = wma.to_numpy(float), wk_end.to_numpy(bool)
    sig = signal.reindex(df.index).fillna(False).to_numpy(bool)
    n, i, trades = len(df), 0, []
    while i < n - 1:
        if not sig[i] or np.isnan(a[i]):
            i += 1
            continue
        e = i + 1
        entry = o[e]
        stop = entry - stop_atr * a[i]
        exit_px = exit_idx = reason = None
        last_bar = min(e + max_hold, n) - 1
        for j in range(e, last_bar + 1):
            if o[j] <= stop:
                exit_px, reason = o[j], "停損(跳空)"
            elif l[j] <= stop:
                exit_px, reason = stop, "停損"
            elif wk_end[j] and not np.isnan(wma[j]) and c[j] < wma[j] and j + 1 < n:
                exit_idx, exit_px, reason = j + 1, o[j + 1], "週線跌破均線"
                break
            if exit_px is not None:
                exit_idx = j
                break
        if exit_px is None:
            if last_bar == n - 1 and e + max_hold > n:
                break
            exit_idx, exit_px, reason = last_bar, c[last_bar], "時間出場"
        ret = (exit_px / entry - 1) * 100 - cost_pct
        trades.append({"entry_date": df.index[e], "entry": entry, "exit_date": df.index[exit_idx],
                       "exit": exit_px, "ret_pct": ret, "bars": exit_idx - e + 1, "reason": reason})
        i = exit_idx + 1
    return pd.DataFrame(trades)


def metrics(trades: pd.DataFrame) -> dict:
    if trades.empty:
        return {"trades": 0}
    r = trades["ret_pct"]
    wins, losses = r[r > 0].sum(), -r[r <= 0].sum()
    eq = (1 + r / 100).cumprod()
    dd = (eq / eq.cummax() - 1).min() * 100
    return {
        "trades": int(len(r)),
        "win_rate": round(float((r > 0).mean() * 100), 1),
        "avg_ret": round(float(r.mean()), 2),
        "median_ret": round(float(r.median()), 2),
        "profit_factor": round(float(wins / losses), 2) if losses > 0 else (math.inf if wins > 0 else None),
        "max_drawdown": round(float(dd), 1),
        "total_ret": round(float((eq.iloc[-1] - 1) * 100), 1),
        "avg_bars": round(float(trades["bars"].mean()), 1),
    }


def run(df: pd.DataFrame, signal: pd.Series, rule: Rule, cost_pct: float) -> dict:
    return summarize(df, simulate(df, signal, rule, cost_pct), rule.__dict__, cost_pct)


def summarize(df: pd.DataFrame, trades: pd.DataFrame, rule: dict, cost_pct: float,
              min_trades: int = MIN_TRADES) -> dict:
    split = df.index[int(len(df) * (1 - OOS_FRACTION))]
    out = {
        "period": f"{df.index[0].date()} ~ {df.index[-1].date()}",
        "oos_start": split.date().isoformat(),
        "cost_rt_pct": round(cost_pct, 3),
        "rule": rule,
        "all": metrics(trades),
        "in_sample": metrics(trades[trades["entry_date"] < split]) if not trades.empty else {"trades": 0},
        "out_of_sample": metrics(trades[trades["entry_date"] >= split]) if not trades.empty else {"trades": 0},
        "buy_hold_pct": round(float((df["Close"].iloc[-1] / df["Open"].iloc[1] - 1) * 100), 1) if len(df) > 1 else None,
    }
    out["warnings"] = diagnose(out, min_trades)
    return out


def diagnose(res: dict, min_trades: int = MIN_TRADES) -> list[str]:
    w = []
    n = res["all"].get("trades", 0)
    if n < min_trades:
        w.append(f"交易次數僅 {n} 筆（< {min_trades}），統計上樣本不足，勝率與獲利因子參考價值低")
    ins, oos = res["in_sample"], res["out_of_sample"]
    pf_i, pf_o = ins.get("profit_factor"), oos.get("profit_factor")
    if pf_i and pf_o is not None and pf_i not in (math.inf,) and pf_i > 1.3 and pf_o < 1:
        w.append(f"樣本內獲利因子 {pf_i} 但樣本外 {pf_o}，可能過度擬合或市場結構改變")
    if oos.get("trades", 0) < 5:
        w.append("樣本外交易少於 5 筆，無法有效驗證樣本外表現")
    return w


def fmt_pf(v) -> str:
    if v is None:
        return "無法計算"
    return "∞（無虧損交易）" if v == math.inf else f"{v:.2f}"


# ---------------------------------------------------------------- CLI
def _cli():
    from .config import Ticker, load_config
    from .data import fetch_prices
    from .setups import SETUPS

    p = argparse.ArgumentParser(description="回測預設策略規則")
    p.add_argument("symbol")
    p.add_argument("--market", choices=["us", "tw"], default="us")
    p.add_argument("--setup", choices=list(SETUPS), default="breakout")
    p.add_argument("--start")
    p.add_argument("--end")
    args = p.parse_args()
    cfg = load_config()
    df, sym = fetch_prices(Ticker(args.symbol, args.symbol, "", args.market), period="max")
    if args.start:
        df = df[df.index >= args.start]
    if args.end:
        df = df[df.index <= args.end]
    s = SETUPS[args.setup]
    res = run(df, s.signal(df, args.market), s.rule, round_trip_cost_pct(args.market, cfg.settings.get("cost", {})))
    import json
    print(f"資料來源：Yahoo Finance（{sym}）")
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    _cli()
