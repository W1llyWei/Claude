"""Per-ticker technical scenarios (prompt #2) and market-wide idea ranking (prompt #1)."""
from __future__ import annotations

import math

from .backtest import round_trip_cost_pct, run
from .indicators import Technicals, compute, regime_score
from .setups import SETUPS


def scenarios(t: Technicals, market: str) -> dict:
    """Bullish / range / bearish scenarios with conditions built from computed levels.
    The 'lean' is a transparent score, explicitly not a forecast."""
    score, evidence = regime_score(t, market)
    sup = t.levels.get("supports") or []
    res = t.levels.get("resistances") or []
    a = t.atr or t.close * 0.02
    s1 = sup[0]["price"] if sup else round(t.close - 2 * a, 2)
    r1 = res[0]["price"] if res else round(t.close + 2 * a, 2)
    s1_src = "最近支撐" if sup else "收盤 − 2×ATR（無明確支撐）"
    r1_src = "最近壓力" if res else "收盤 + 2×ATR（無明確壓力）"
    mid = 20
    ma_mid = t.ma.get(mid)
    lean = "偏多" if score >= 3 else "偏空" if score <= -3 else "盤整"
    track = [f"日線 RSI {t.rsi if t.rsi is not None else '無法計算'}",
             f"MACD 柱狀體 {t.macd['hist'] if t.macd else '無法計算'}",
             f"量比 {t.vol_ratio if t.vol_ratio is not None else '無法計算'}",
             f"週 RSI {t.weekly_rsi if t.weekly_rsi is not None else '無法計算'}"]
    return {
        "lean": lean,
        "score": score,
        "evidence": evidence,
        "s1": s1, "r1": r1, "s1_src": s1_src, "r1_src": r1_src,
        "bull": {
            "condition": f"收盤站上{r1_src} {r1}，且量比 > 1.2；週線維持在週MA10 {t.weekly_ma.get(10)} 之上",
            "invalidation": f"突破後 3 日內跌回 {r1} 以下，或跌破 MA{mid} {ma_mid}",
            "signals": ["MACD 柱狀體由負轉正或擴大", "RSI 站上 55", "突破日成交量放大"],
        },
        "range": {
            "condition": f"價格在 {s1}（{s1_src}）與 {r1}（{r1_src}）之間震盪，均線走平",
            "invalidation": f"收盤有效突破 {r1} 或跌破 {s1}",
            "signals": ["布林帶寬收斂程度", "KD 在 20–80 間來回", "量能萎縮"],
        },
        "bear": {
            "condition": f"收盤跌破{s1_src} {s1}，且 MACD 柱狀體為負",
            "invalidation": f"跌破後迅速站回 {s1} 之上，或重新站上 MA{mid} {ma_mid}",
            "signals": ["RSI 跌破 45", "週線跌破週MA10", "下跌放量、反彈縮量"],
        },
        "tracking": track,
        "note": "情境為條件式推演，「目前偏向」只是依下列依據加總的分數，不是價格預測。",
    }


def analyze_ticker(td, market: str, bench_df, cost_cfg: dict) -> dict:
    t = compute(td.prices, market, bench_df)
    out = {
        "symbol": td.ticker.symbol, "name": td.ticker.name, "sector": td.ticker.sector,
        "resolved_symbol": td.resolved_symbol, "tech": t.as_dict(),
        "scenarios": scenarios(t, market), "ideas": [], "chart": chart_series(td.prices, market),
    }
    cost = round_trip_cost_pct(market, cost_cfg)
    for key, s in SETUPS.items():
        if len(td.prices) < 260:
            break
        idea = s.live(td.prices, t, market)
        if not idea:
            continue
        bt = run(td.prices, s.signal(td.prices, market), s.rule, cost)
        idea.update({"setup": key, "setup_name": s.name, "symbol": td.ticker.symbol,
                     "name": td.ticker.name, "sector": td.ticker.sector, "close": t.close,
                     "date": t.date, "backtest": bt, "lean": out["scenarios"]["lean"],
                     "regime_score": out["scenarios"]["score"]})
        idea["fundamental_notes"] = fundamental_snapshot(td.info, td.ticker.sector)
        out["ideas"].append(idea)
    return out


def chart_series(df, market: str, n: int = 120) -> list[list]:
    from .indicators import sma
    c = df["Close"]
    a, b = (20, 60) if market == "tw" else (20, 50)
    ma_a, ma_b = sma(c, a), sma(c, b)
    rnd = lambda v: None if v != v else round(float(v), 2)  # noqa: E731 - NaN check
    return [[ts.date().isoformat(), rnd(c[ts]), rnd(ma_a[ts]), rnd(ma_b[ts])] for ts in c.index[-n:]]


def fundamental_snapshot(info: dict, sector: str) -> list[str]:
    """Short factual lines from Yahoo info; missing fields are stated, not filled."""
    if sector.startswith("指數"):
        return ["ETF／指數，不做個別公司基本面"]
    if not info:
        return ["基本面資料未取得（資料缺口）"]
    lines = []

    def pct(k, label):
        v = info.get(k)
        lines.append(f"{label} {v * 100:.1f}%" if isinstance(v, (int, float)) else f"{label}：無資料")

    def num(k, label):
        v = info.get(k)
        lines.append(f"{label} {v:.1f}" if isinstance(v, (int, float)) else f"{label}：無資料")

    num("trailingPE", "本益比(TTM)")
    num("forwardPE", "預估本益比")
    num("priceToBook", "股價淨值比")
    pct("revenueGrowth", "最近一季營收年增")
    pct("grossMargins", "毛利率(TTM)")
    pct("operatingMargins", "營益率(TTM)")
    return lines


def _score(idea: dict) -> float:
    s = 2.0 if idea["status"] == "已觸發" else 1.0
    s += min(idea["rr"], 4) * 0.6
    aligned = (idea["direction"] == "long" and idea["regime_score"] > 0) or \
              (idea["direction"] == "short" and idea["regime_score"] < 0)
    s += 0.8 if aligned else -0.5
    oos = idea["backtest"]["out_of_sample"]
    allm = idea["backtest"]["all"]
    pf = allm.get("profit_factor")
    if allm.get("trades", 0) >= 20 and pf not in (None, math.inf):
        s += max(min(pf - 1, 1), -1)
    if oos.get("trades", 0) >= 5 and oos.get("profit_factor") not in (None, math.inf):
        s += 0.5 if oos["profit_factor"] > 1 else -0.5
    if idea["rr"] < 1:
        s -= 2
    return round(s, 2)


def _losing_history(bt: dict) -> bool:
    """Rule lost money on this ticker with a meaningful sample (>= 20 trades, PF < 1)."""
    a = bt.get("all", {})
    pf = a.get("profit_factor")
    return a.get("trades", 0) >= 20 and pf is not None and pf != math.inf and pf < 1


def rank_ideas(per_ticker: list[dict], n: int, min_rr: float = 1.5) -> list[dict]:
    """Ideas below `min_rr` are dropped: fewer, better ideas beat filling every slot."""
    pool = [i for t in per_ticker for i in t["ideas"]
            if i["rr"] >= min_rr and not _losing_history(i["backtest"])]
    for i in pool:
        i["rank_score"] = _score(i)
    pool.sort(key=lambda i: -i["rank_score"])
    chosen, used = [], set()
    for i in pool:                      # first pass: one idea per ticker
        if i["symbol"] not in used:
            chosen.append(i)
            used.add(i["symbol"])
        if len(chosen) == n:
            break
    # fill remaining slots, but never list opposite directions for the same ticker:
    # the ticker's best-scored idea decides its direction
    direction = {i["symbol"]: i["direction"] for i in chosen}
    for i in pool:
        if len(chosen) == n:
            break
        if i not in chosen and direction.get(i["symbol"]) == i["direction"]:
            chosen.append(i)
    return chosen
