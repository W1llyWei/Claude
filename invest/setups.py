"""Trade-idea setups (prompt #1). Each setup has
- a historical `signal` used by the backtester (bar-t data only), and
- a `live` evaluator producing today's scenario with concrete levels taken from
  support/resistance and ATR, plus its trigger status.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import pandas as pd

from .backtest import Rule
from .indicators import Technicals, atr, rsi, sma


def _mids(market: str) -> tuple[int, int]:
    return (20, 60) if market == "tw" else (20, 50)


def _long_ma(market: str) -> int:
    return 240 if market == "tw" else 200


def _vol_ok(df: pd.DataFrame) -> pd.Series:
    v = df["Volume"]
    if (v.fillna(0) == 0).all():
        return pd.Series(True, index=df.index)   # no volume data: don't filter
    return v > 1.2 * sma(v, 20)


# ---------------------------------------------------------------- signals
def sig_breakout(df, market):
    hh = df["High"].shift(1).rolling(55).max()
    return (df["Close"] > hh) & (df["Close"] > sma(df["Close"], 50)) & _vol_ok(df)


def sig_pullback(df, market):
    s, m = _mids(market)
    c = df["Close"]
    ms, mm, ml = sma(c, s), sma(c, m), sma(c, _long_ma(market))
    a = atr(df)
    r = rsi(c)
    return (ms > mm) & (c > ml) & (df["Low"] <= ms + 0.25 * a) & (c > ms) & r.between(40, 60)


def sig_oversold(df, market):
    c = df["Close"]
    return (rsi(c) < 30) & (c > sma(c, _long_ma(market)))


def sig_golden(df, market):
    s, m = _mids(market)
    ms, mm = sma(df["Close"], s), sma(df["Close"], m)
    cross = (ms > mm) & (ms.shift(1) <= mm.shift(1))
    return cross.rolling(3).max().fillna(0).astype(bool) & (df["Close"] > ms)


def sig_squeeze(df, market):
    c = df["Close"]
    mid, sd = sma(c, 20), c.rolling(20).std()
    bw = 4 * sd / mid
    rank = bw.rolling(250, min_periods=120).apply(lambda x: (x <= x[-1]).mean(), raw=True)
    return (rank.shift(1) < 0.15) & (c > df["High"].shift(1).rolling(20).max())


def sig_breakdown(df, market):
    ll = df["Low"].shift(1).rolling(55).min()
    return (df["Close"] < ll) & (df["Close"] < sma(df["Close"], 50)) & _vol_ok(df)


def _flat(df, market):
    """Sideways filter: short and mid moving averages within 4% of each other."""
    s, m = _mids(market)
    c = df["Close"]
    return (sma(c, s) / sma(c, m) - 1).abs() < 0.04


def _donchian_range(df):
    """60-day range known at bar t (shifted: excludes today) and its width in ATR."""
    hh = df["High"].shift(1).rolling(60).max()
    ll = df["Low"].shift(1).rolling(60).min()
    width = (hh - ll) / atr(df)
    return hh, ll, width


def sig_range_long(df, market):
    hh, ll, width = _donchian_range(df)
    a = atr(df)
    return _flat(df, market) & width.between(3, 12) & (df["Low"] <= ll + 0.5 * a) & (df["Close"] > ll)


def sig_range_short(df, market):
    hh, ll, width = _donchian_range(df)
    a = atr(df)
    return _flat(df, market) & width.between(3, 12) & (df["High"] >= hh - 0.5 * a) & (df["Close"] < hh)


# ---------------------------------------------------------------- live helpers
def _next_res(t: Technicals, above: float):
    for z in t.levels.get("resistances", []):
        if z["price"] > above:
            return z["price"]
    return None


def _next_sup(t: Technicals, below: float):
    for z in t.levels.get("supports", []):
        if z["price"] < below:
            return z["price"]
    return None


def _idea(status, trigger, entry, target, stop, invalid, direction, tech_reasons, distance_pct):
    lo, hi = sorted(entry)
    t1, t2 = sorted(target)
    mid_e = (lo + hi) / 2
    mid_t = (t1 + t2) / 2
    risk = abs(mid_e - stop)
    reward = (mid_t - mid_e) if direction == "long" else (mid_e - mid_t)
    if risk <= 0 or reward <= 0:
        return None
    # levels must be ordered: stop < entry < target (long) / target < entry < stop (short)
    ordered = stop < lo <= hi < t1 <= t2 if direction == "long" else t1 <= t2 < lo <= hi < stop
    if not ordered:
        return None
    return {
        "status": status, "trigger": trigger, "direction": direction,
        "entry_zone": [round(lo, 2), round(hi, 2)], "target_zone": [round(t1, 2), round(t2, 2)],
        "stop": round(stop, 2), "invalidation": invalid,
        "rr": round(reward / risk, 2),
        "rr_calc": f"報酬 = |{mid_t:.2f} − {mid_e:.2f}| = {reward:.2f}；風險 = |{mid_e:.2f} − {stop:.2f}| = {risk:.2f}；"
                   f"風報比 = {reward:.2f} ÷ {risk:.2f} = {reward / risk:.2f}",
        "tech_reasons": tech_reasons, "distance_pct": round(distance_pct, 2),
    }


def live_breakout(df, t: Technicals, market):
    hh = float(df["High"].iloc[-56:-1].max())
    a = t.atr or t.close * 0.02
    ma50 = float(sma(df["Close"], 50).iloc[-1])
    if t.close < ma50:
        return None
    dist = (hh - t.close) / t.close * 100
    if t.close > hh:
        status = "已觸發"
    elif dist <= 3:
        status = "接近觸發"
    else:
        return None
    t1 = _next_res(t, hh + 0.5 * a) or hh + 3 * a
    return _idea(status, f"收盤突破前 55 日高點 {hh:.2f}，且量比 > 1.2、股價在 MA50 {ma50:.2f} 之上",
                 (hh, hh + 0.5 * a), (t1, t1 + a), hh - 1.5 * a,
                 f"收盤跌回 {hh - 1.5 * a:.2f}（突破點 − 1.5×ATR）以下，突破視為失敗", "long",
                 [f"距 55 日高點 {dist:+.2f}%", f"ATR {a:.2f}（{t.atr_pct}%）", f"量比 {t.vol_ratio}"], max(dist, 0))


def live_pullback(df, t: Technicals, market):
    s, m = _mids(market)
    ms, mm, ml = t.ma.get(s), t.ma.get(m), t.ma.get(_long_ma(market))
    a = t.atr or t.close * 0.02
    if not (ms and mm and ml) or not (ms > mm and t.close > ml):
        return None
    dist = (t.close - ms) / t.close * 100
    if t.close < ms or dist > 2 * a / t.close * 100:
        return None
    status = "已觸發" if dist <= 0.25 * a / t.close * 100 + 0.5 and t.rsi and 40 <= t.rsi <= 60 else "接近觸發"
    sup = _next_sup(t, ms) or mm
    stop = min(sup, mm) - 0.5 * a
    t1 = _next_res(t, ms + 0.5 * a) or ms + 3 * a
    return _idea(status, f"多頭排列（MA{s} > MA{m}）中回測 MA{s} {ms:.2f} 不破，RSI 介於 40–60",
                 (ms, ms + 0.5 * a), (t1, t1 + a), stop,
                 f"收盤跌破 {stop:.2f}（MA{m}/支撐 − 0.5×ATR），多頭結構受損", "long",
                 [f"距 MA{s} {dist:+.2f}%", f"RSI {t.rsi}", f"MA{m} {mm:.2f}"], max(dist, 0))


def live_oversold(df, t: Technicals, market):
    ml = t.ma.get(_long_ma(market))
    if not ml or t.rsi is None or t.close < ml or t.rsi >= 38:
        return None
    a = t.atr or t.close * 0.02
    status = "已觸發" if t.rsi < 30 else "接近觸發"
    low10 = float(df["Low"].tail(10).min())
    stop = low10 - 0.5 * a
    ma20 = t.ma.get(20) or t.close + 2 * a
    if ma20 <= t.close:
        return None
    return _idea(status, f"RSI(14) < 30 超賣，但仍在長期均線 MA{_long_ma(market)} {ml:.2f} 之上",
                 (t.close - 0.5 * a, t.close), (ma20 - 0.5 * a, ma20), stop,
                 f"跌破近 10 日低點 − 0.5×ATR（{stop:.2f}）", "long",
                 [f"RSI {t.rsi}", f"近10日低 {low10:.2f}", f"MA20 {ma20:.2f}"], max(t.rsi - 30, 0))


def live_golden(df, t: Technicals, market):
    s, m = _mids(market)
    c = df["Close"]
    ms, mm = sma(c, s), sma(c, m)
    if pd.isna(mm.iloc[-1]):
        return None
    a = t.atr or t.close * 0.02
    crossed = ((ms > mm) & (ms.shift(1) <= mm.shift(1))).tail(3).any()
    gap = (mm.iloc[-1] - ms.iloc[-1]) / mm.iloc[-1] * 100
    rising = ms.iloc[-1] > ms.iloc[-6]
    if crossed and t.close > ms.iloc[-1]:
        status = "已觸發"
    elif 0 < gap < 1 and rising:
        status = "接近觸發"
    else:
        return None
    stop = float(mm.iloc[-1]) - a
    t1 = _next_res(t, t.close + 0.5 * a) or t.close + 3 * a
    return _idea(status, f"MA{s} 上穿 MA{m}（黃金交叉），收盤在 MA{s} 之上",
                 (t.close - 0.5 * a, t.close + 0.25 * a), (t1, t1 + a), stop,
                 f"收盤跌破 MA{m} − 1×ATR（{stop:.2f}）", "long",
                 [f"MA{s} {ms.iloc[-1]:.2f} / MA{m} {mm.iloc[-1]:.2f}", f"差距 {gap:+.2f}%"], max(gap, 0))


def live_squeeze(df, t: Technicals, market):
    if t.bb_width_pct_rank is None or t.bb_width_pct_rank > 15:
        return None
    a = t.atr or t.close * 0.02
    hh = float(df["High"].iloc[-21:-1].max())
    status = "已觸發" if t.close > hh else "接近觸發"
    ll = float(df["Low"].tail(20).min())
    t1 = _next_res(t, hh + 0.5 * a) or hh + 3 * a
    dist = max((hh - t.close) / t.close * 100, 0)
    return _idea(status, f"布林帶寬處於近一年 {t.bb_width_pct_rank}% 分位（收斂），收盤突破 20 日高 {hh:.2f}",
                 (hh, hh + 0.4 * a), (t1, t1 + a), max(ll, hh - 1.5 * a),
                 f"跌回 {max(ll, hh - 1.5 * a):.2f} 以下（若反向跌破 20 日低 {ll:.2f}，改看偏空情境）", "long",
                 [f"帶寬分位 {t.bb_width_pct_rank}%", f"20日區間 {ll:.2f}–{hh:.2f}"], dist)


def live_breakdown(df, t: Technicals, market):
    ll = float(df["Low"].iloc[-56:-1].min())
    a = t.atr or t.close * 0.02
    ma50 = float(sma(df["Close"], 50).iloc[-1])
    if t.close > ma50:
        return None
    dist = (t.close - ll) / t.close * 100
    if t.close < ll:
        status = "已觸發"
    elif dist <= 3:
        status = "接近觸發"
    else:
        return None
    t1 = _next_sup(t, ll - 0.5 * a) or ll - 3 * a
    return _idea(status, f"收盤跌破前 55 日低點 {ll:.2f}，股價在 MA50 {ma50:.2f} 之下（偏空／減碼參考）",
                 (ll - 0.5 * a, ll), (t1 - a, t1), ll + 1.5 * a,
                 f"收盤站回 {ll + 1.5 * a:.2f}（跌破點 + 1.5×ATR）以上，跌破視為假跌破", "short",
                 [f"距 55 日低點 {dist:+.2f}%", f"ATR {a:.2f}"], max(dist, 0))


def _range_bounds(df, t: Technicals, market):
    """A usable range: sideways MAs, plus the support/resistance pair (from the 3 nearest
    of each) with the most combined touches whose width is 3-12 ATR and where at least
    one side was touched twice. Returns (support, resistance, atr) or None."""
    s, m = _mids(market)
    ms, mm = t.ma.get(s), t.ma.get(m)
    sup, res = t.levels.get("supports") or [], t.levels.get("resistances") or []
    a = t.atr
    if not (ms and mm and sup and res and a) or abs(ms / mm - 1) >= 0.04:
        return None
    best = None
    for s1 in sup:
        for r1 in res:
            width = (r1["price"] - s1["price"]) / a
            if not 3 <= width <= 12 or max(s1["touches"], r1["touches"]) < 2:
                continue
            key = (s1["touches"] + r1["touches"], -width)
            if best is None or key > best[0]:
                best = (key, s1, r1)
    return (best[1], best[2], a) if best else None


def live_range_long(df, t: Technicals, market):
    b = _range_bounds(df, t, market)
    if not b:
        return None
    s1, r1, a = b
    S, R = s1["price"], r1["price"]
    dist = (t.close - S) / a                      # distance from support in ATR
    if dist > 1.5:
        return None
    status = "已觸發" if dist <= 0.5 else "接近觸發"
    return _idea(status, f"盤整區間 {S:.2f}–{R:.2f} 內（MA 走平），股價回到支撐 {S:.2f}（觸及 {s1['touches']} 次）附近",
                 (S, S + 0.5 * a), (R - 0.5 * a, R), S - a,
                 f"收盤跌破支撐 − 1×ATR（{S - a:.2f}），區間被向下破壞", "long",
                 [f"區間寬 {(R - S) / a:.1f}×ATR", f"距支撐 {dist:.2f}×ATR", f"壓力觸及 {r1['touches']} 次"],
                 max((t.close - S) / t.close * 100, 0))


def live_range_short(df, t: Technicals, market):
    b = _range_bounds(df, t, market)
    if not b:
        return None
    s1, r1, a = b
    S, R = s1["price"], r1["price"]
    dist = (R - t.close) / a                      # distance from resistance in ATR
    if dist > 1.5:
        return None
    status = "已觸發" if dist <= 0.5 else "接近觸發"
    return _idea(status, f"盤整區間 {S:.2f}–{R:.2f} 內（MA 走平），股價來到壓力 {R:.2f}（觸及 {r1['touches']} 次）附近（減碼／偏空參考）",
                 (R - 0.5 * a, R), (S, S + 0.5 * a), R + a,
                 f"收盤站上壓力 + 1×ATR（{R + a:.2f}），區間被向上突破", "short",
                 [f"區間寬 {(R - S) / a:.1f}×ATR", f"距壓力 {dist:.2f}×ATR", f"支撐觸及 {s1['touches']} 次"],
                 max((R - t.close) / t.close * 100, 0))


@dataclass
class Setup:
    key: str
    name: str
    signal: Callable
    live: Callable
    rule: Rule


SETUPS: dict[str, Setup] = {
    "breakout": Setup("breakout", "55 日新高突破", sig_breakout, live_breakout, Rule("long", 1.5, 3.0, 30)),
    "pullback": Setup("pullback", "多頭回測均線", sig_pullback, live_pullback, Rule("long", 1.5, 3.0, 20)),
    "oversold": Setup("oversold", "長多中的超賣反彈", sig_oversold, live_oversold, Rule("long", 1.5, 2.0, 10)),
    "golden": Setup("golden", "均線黃金交叉", sig_golden, live_golden, Rule("long", 2.0, 4.0, 40)),
    "squeeze": Setup("squeeze", "盤整收斂後突破", sig_squeeze, live_squeeze, Rule("long", 1.5, 3.0, 20)),
    "breakdown": Setup("breakdown", "55 日新低跌破（偏空）", sig_breakdown, live_breakdown, Rule("short", 1.5, 3.0, 30)),
    # range setups: backtest approximates the S/R range with the prior 60-day high/low
    "range_long": Setup("range_long", "盤整區間低接", sig_range_long, live_range_long, Rule("long", 1.25, 3.0, 20)),
    "range_short": Setup("range_short", "盤整區間高出（偏空）", sig_range_short, live_range_short, Rule("short", 1.25, 3.0, 20)),
}
