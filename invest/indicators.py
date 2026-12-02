"""Technical indicators (prompt #2). Pure pandas, no look-ahead.

Any indicator without enough history returns None, which the report renders as
「無法計算」 rather than a guessed value.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

MA_SETS = {
    "tw": [5, 10, 20, 60, 120, 240],     # 週、雙週、月、季、半年、年線
    "us": [10, 20, 50, 100, 200],
}
WEEKLY_MA = [10, 20, 40]


# ---------------------------------------------------------------- series helpers
def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = up / dn.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(dn != 0, 100.0).where(up.notna())


def macd(close: pd.Series, fast=12, slow=26, sig=9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    signal = line.ewm(span=sig, adjust=False, min_periods=sig).mean()
    return pd.DataFrame({"macd": line, "signal": signal, "hist": line - signal})


def kd(df: pd.DataFrame, n: int = 9) -> pd.DataFrame:
    """Taiwan-style stochastic (9,3,3) using 1/3 smoothing."""
    low_n = df["Low"].rolling(n, min_periods=n).min()
    high_n = df["High"].rolling(n, min_periods=n).max()
    rsv = ((df["Close"] - low_n) / (high_n - low_n).replace(0, np.nan) * 100)
    k_vals, d_vals = [], []
    k = d = 50.0
    for v in rsv:
        if np.isnan(v):
            k_vals.append(np.nan)
            d_vals.append(np.nan)
            continue
        k = k * 2 / 3 + v / 3
        d = d * 2 / 3 + k / 3
        k_vals.append(k)
        d_vals.append(d)
    return pd.DataFrame({"K": k_vals, "D": d_vals}, index=df.index)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["Close"].shift(1)
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - pc).abs(), (df["Low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def to_weekly(df: pd.DataFrame) -> pd.DataFrame:
    w = df.resample("W-FRI").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"})
    return w.dropna(subset=["Close"])


def last(s: pd.Series | None):
    if s is None or len(s) == 0:
        return None
    v = s.iloc[-1]
    return None if pd.isna(v) else float(v)


# ---------------------------------------------------------------- levels
def swing_points(df: pd.DataFrame, window: int = 5) -> tuple[pd.Series, pd.Series]:
    """Fractal pivots: a high/low that is the extreme of +/- `window` bars.
    The last `window` bars cannot be confirmed yet (avoids look-ahead)."""
    h, l = df["High"], df["Low"]
    span = 2 * window + 1
    hi = h[(h == h.rolling(span, center=True).max())]
    lo = l[(l == l.rolling(span, center=True).min())]
    return hi.dropna(), lo.dropna()


def cluster_levels(points: pd.Series, tol: float) -> list[dict]:
    """Merge pivot prices closer than `tol` into zones; strength = number of touches."""
    zones: list[dict] = []
    for date, price in sorted(points.items(), key=lambda x: x[1]):
        if zones and abs(price - zones[-1]["price"]) <= tol:
            z = zones[-1]
            z["touches"] += 1
            z["price"] = (z["price"] * (z["touches"] - 1) + price) / z["touches"]
            z["last"] = max(z["last"], date)
        else:
            zones.append({"price": float(price), "touches": 1, "last": date})
    return zones


def support_resistance(df: pd.DataFrame, lookback: int = 250, n: int = 3) -> dict:
    d = df.tail(lookback)
    close = float(d["Close"].iloc[-1])
    a = last(atr(df)) or close * 0.02
    hi, lo = swing_points(d)
    zones = cluster_levels(pd.concat([hi, lo]), tol=max(a * 0.6, close * 0.005))
    supports = sorted([z for z in zones if z["price"] < close], key=lambda z: -z["price"])[:n]
    resist = sorted([z for z in zones if z["price"] > close], key=lambda z: z["price"])[:n]
    fmt = lambda zs: [{"price": round(z["price"], 2), "touches": z["touches"],
                       "last": z["last"].date().isoformat()} for z in zs]
    return {
        "supports": fmt(supports),
        "resistances": fmt(resist),
        "high_52w": round(float(d["High"].tail(252).max()), 2),
        "low_52w": round(float(d["Low"].tail(252).min()), 2),
        "method": f"近 {len(d)} 根日K 的擺動高低點（前後各 5 根）聚類，容差 0.6×ATR",
    }


def trendlines(df: pd.DataFrame, lookback: int = 180) -> dict:
    """Line through the last two confirmed swing lows (rising support) and highs
    (falling resistance), projected to the latest bar. Validated: no close may
    breach the line by > 1% between the anchor points."""
    d = df.tail(lookback)
    hi, lo = swing_points(d)
    idx = {ts: i for i, ts in enumerate(d.index)}
    out = {}
    for name, pts, sign in (("up", lo, 1), ("down", hi, -1)):
        if len(pts) < 2:
            out[name] = None
            continue
        (t1, p1), (t2, p2) = list(pts.items())[-2:]
        i1, i2 = idx[t1], idx[t2]
        if i2 == i1:
            out[name] = None
            continue
        slope = (p2 - p1) / (i2 - i1)
        if (name == "up" and slope <= 0) or (name == "down" and slope >= 0):
            out[name] = None
            continue
        seg = d["Close"].iloc[i1:i2 + 1]
        line = p1 + slope * np.arange(len(seg))
        breach = ((seg.values - line) * sign < -0.01 * line).any()
        if breach:
            out[name] = None
            continue
        proj = p1 + slope * (len(d) - 1 - i1)
        out[name] = {"anchors": [(t1.date().isoformat(), round(float(p1), 2)), (t2.date().isoformat(), round(float(p2), 2))],
                     "value_today": round(float(proj), 2), "slope_per_day": round(float(slope), 4)}
    return out


# ---------------------------------------------------------------- snapshot
@dataclass
class Technicals:
    close: float
    date: str
    change_pct: float | None
    ma: dict = field(default_factory=dict)
    weekly_ma: dict = field(default_factory=dict)
    weekly_close: float | None = None
    rsi: float | None = None
    weekly_rsi: float | None = None
    macd: dict | None = None
    weekly_macd: dict | None = None
    kd: dict | None = None
    atr: float | None = None
    atr_pct: float | None = None
    vol_ratio: float | None = None
    bb_width_pct_rank: float | None = None
    ret: dict = field(default_factory=dict)
    rel_strength: dict = field(default_factory=dict)
    levels: dict = field(default_factory=dict)
    trend: dict = field(default_factory=dict)
    unavailable: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def compute(df: pd.DataFrame, market: str, bench: pd.DataFrame | None = None) -> Technicals:
    c = df["Close"]
    t = Technicals(close=round(float(c.iloc[-1]), 2), date=df.index[-1].date().isoformat(),
                   change_pct=round((c.iloc[-1] / c.iloc[-2] - 1) * 100, 2) if len(c) > 1 else None)
    for n in MA_SETS[market]:
        v = last(sma(c, n))
        t.ma[n] = round(v, 2) if v is not None else None
        if v is None:
            t.unavailable.append(f"MA{n}（資料僅 {len(c)} 根）")
    w = to_weekly(df)
    t.weekly_close = round(float(w["Close"].iloc[-1]), 2) if len(w) else None
    for n in WEEKLY_MA:
        v = last(sma(w["Close"], n))
        t.weekly_ma[n] = round(v, 2) if v is not None else None
        if v is None:
            t.unavailable.append(f"週MA{n}")
    t.rsi = _r(last(rsi(c)))
    t.weekly_rsi = _r(last(rsi(w["Close"])))
    m = macd(c)
    if last(m["hist"]) is not None:
        t.macd = {k: round(float(m[k].iloc[-1]), 3) for k in m.columns}
        t.macd["hist_prev"] = round(float(m["hist"].iloc[-2]), 3)
    else:
        t.unavailable.append("MACD")
    wm = macd(w["Close"])
    if last(wm["hist"]) is not None:
        t.weekly_macd = {k: round(float(wm[k].iloc[-1]), 3) for k in wm.columns}
    k = kd(df)
    if last(k["K"]) is not None:
        t.kd = {"K": round(float(k["K"].iloc[-1]), 1), "D": round(float(k["D"].iloc[-1]), 1)}
    a = last(atr(df))
    t.atr = round(a, 2) if a else None
    t.atr_pct = round(a / t.close * 100, 2) if a else None
    vol20 = last(sma(df["Volume"], 20))
    if vol20:
        t.vol_ratio = round(float(df["Volume"].iloc[-1]) / vol20, 2)
    else:
        t.unavailable.append("量比（無成交量資料）")
    mid = sma(c, 20)
    sd = c.rolling(20).std()
    bw = (4 * sd / mid).dropna().tail(250)
    if len(bw) > 60:
        t.bb_width_pct_rank = round(float((bw <= bw.iloc[-1]).mean() * 100), 1)
    for n, label in ((5, "1週"), (21, "1月"), (63, "3月"), (252, "1年")):
        if len(c) > n:
            t.ret[label] = round((c.iloc[-1] / c.iloc[-1 - n] - 1) * 100, 2)
    if bench is not None and not bench.empty:
        bc = bench["Close"].reindex(c.index).ffill()
        for n, label in ((21, "1月"), (63, "3月")):
            if len(c) > n and not pd.isna(bc.iloc[-1 - n]):
                r_s = c.iloc[-1] / c.iloc[-1 - n] - 1
                r_b = bc.iloc[-1] / bc.iloc[-1 - n] - 1
                t.rel_strength[label] = round((r_s - r_b) * 100, 2)
    t.levels = support_resistance(df)
    t.trend = trendlines(df)
    return t


def _r(v, nd=1):
    return round(v, nd) if v is not None else None


def regime_score(t: Technicals, market: str) -> tuple[int, list[str]]:
    """Transparent additive score in [-6, 6]; each point lists its evidence."""
    short, mid, long_ = (20, 60, 240) if market == "tw" else (20, 50, 200)
    score, ev = 0, []

    def add(cond, pts, yes, no):
        nonlocal score
        if cond is None:
            return
        score += pts if cond else -pts
        ev.append(("＋" if cond else "－") + (yes if cond else no))

    ms, mm, ml = t.ma.get(short), t.ma.get(mid), t.ma.get(long_)
    add(t.close > ms if ms else None, 1, f"收盤 {t.close} 站上 MA{short} {ms}", f"收盤 {t.close} 低於 MA{short} {ms}")
    add(ms > mm if ms and mm else None, 1, f"MA{short} 在 MA{mid} 之上（多頭排列）", f"MA{short} 在 MA{mid} 之下")
    add(t.close > ml if ml else None, 1, f"位於長期均線 MA{long_} {ml} 之上", f"位於長期均線 MA{long_} {ml} 之下")
    wm10, wm40 = t.weekly_ma.get(10), t.weekly_ma.get(40)
    add(t.weekly_close > wm10 if wm10 and t.weekly_close else None, 1, f"週收盤站上週MA10 {wm10}", f"週收盤低於週MA10 {wm10}")
    add(wm10 > wm40 if wm10 and wm40 else None, 1, "週MA10 > 週MA40（中期趨勢向上）", "週MA10 < 週MA40（中期趨勢向下）")
    if t.macd:
        add(t.macd["hist"] > 0, 1, f"日MACD 柱狀體為正 {t.macd['hist']}", f"日MACD 柱狀體為負 {t.macd['hist']}")
    return score, ev
