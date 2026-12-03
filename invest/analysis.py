"""Per-ticker technical scenarios (prompt #2) and market-wide idea ranking (prompt #1)."""
from __future__ import annotations

import math

from .backtest import round_trip_cost_pct, run, simulate_trend, summarize
from .indicators import Technicals, compute, regime_score, to_weekly

MID_HOLD = 126          # 中長期最長持有：約 6 個月（交易日）
MID_MIN_TRADES = 10    # 中長期持有久、5 年內交易次數天生較少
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
    lt = long_term_context(td)
    for key, s in SETUPS.items():
        if len(td.prices) < 260:
            break
        idea = s.live(td.prices, t, market)
        if not idea:
            continue
        sig = s.signal(td.prices, market)
        bt = run(td.prices, sig, s.rule, cost)
        if idea["direction"] == "long":
            tr = simulate_trend(td.prices, sig, s.rule.stop_atr, MID_HOLD, cost)
            idea["mid_backtest"] = summarize(
                td.prices, tr, {"stop_atr": s.rule.stop_atr, "exit": "週收盤跌破 40 週均線，下一日開盤出場",
                                "max_hold": MID_HOLD}, cost, MID_MIN_TRADES)
        idea["long_term"] = lt
        idea.update({"setup": key, "setup_name": s.name, "symbol": td.ticker.symbol,
                     "name": td.ticker.name, "sector": td.ticker.sector, "close": t.close,
                     "date": t.date, "backtest": bt, "lean": out["scenarios"]["lean"],
                     "regime_score": out["scenarios"]["score"]})
        idea["fundamental_notes"] = fundamental_snapshot(td.info, td.ticker.sector)
        out["ideas"].append(idea)
    return out


def long_term_context(td) -> dict:
    """Weekly trend (40-week MA and its direction) and a basic growth check for the horizon call."""
    w = to_weekly(td.prices)
    m = w["Close"].rolling(40).mean()
    val = lambda x: None if x != x else round(float(x), 2)  # noqa: E731 - NaN check
    rg = (td.info or {}).get("revenueGrowth")
    return {"weekly_close": val(w["Close"].iloc[-1]) if len(w) else None,
            "wma40": val(m.iloc[-1]) if len(m) else None,
            "wma40_4w_ago": val(m.iloc[-5]) if len(m) >= 5 else None,
            "etf": td.ticker.sector.startswith("指數"),
            "rev_growth": round(rg * 100, 1) if isinstance(rg, (int, float)) else None}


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


LOSING_MIN_TRADES = 10


def _losing_history(bt: dict) -> bool:
    """Rule lost money on this ticker over >= LOSING_MIN_TRADES trades (PF < 1)."""
    a = bt.get("all", {})
    pf = a.get("profit_factor")
    return a.get("trades", 0) >= LOSING_MIN_TRADES and pf is not None and pf != math.inf and pf < 1


def rank_ideas(per_ticker: list[dict], n: int, min_rr: float = 1.5) -> list[dict]:
    """Ideas below `min_rr` are dropped: fewer, better ideas beat filling every slot.
    Core-list ideas rank ahead of floating-list (dynamic) ones; the floating list fills what is left."""
    pool = [i for t in per_ticker for i in t["ideas"]
            if i["rr"] >= min_rr and not _losing_history(i["backtest"])]
    for i in pool:
        i["rank_score"] = _score(i)
    pool.sort(key=lambda i: (bool(i.get("dynamic")), -i["rank_score"]))  # core list first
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


def verdict(idea: dict, min_rr: float = 2.0, min_pf: float = 1.2) -> dict:
    """Rule-based action label for one idea. Every check is listed so the call is auditable.

    可考慮進場: triggered, price still inside the entry zone (not chasing), trend not against
    the trade, risk/reward >= min_rr, and >= 20 backtest trades with PF >= min_pf
    (out-of-sample PF >= 1 when it has >= 5 trades). 等待觸發: everything passes except the
    trigger. 觀望: any other check fails.
    """
    long = idea["direction"] == "long"
    lo, hi = idea["entry_zone"]
    close, stop, score = idea["close"], idea["stop"], idea["regime_score"]
    allm, oos = idea["backtest"]["all"], idea["backtest"]["out_of_sample"]
    trades, pf = allm.get("trades", 0), allm.get("profit_factor")
    checks = []  # (passed, text)

    chasing = close > hi * 1.01 if long else close < lo * 0.99
    checks.append((not chasing, f"收盤 {close:,.2f} 已{'高' if long else '低'}於進場區間，追價風險" if chasing
                   else f"收盤 {close:,.2f} 未偏離進場區間"))
    against = score < 0 if long else score > 0
    checks.append((not against, f"逆勢（技術面分數 {score:+d}）" if against else f"不逆勢（技術面分數 {score:+d}）"))
    checks.append((idea["rr"] >= min_rr, f"風報比 {idea['rr']}" + ("" if idea["rr"] >= min_rr else f" < {min_rr}")))
    if trades < 20:
        checks.append((False, f"回測僅 {trades} 筆，樣本不足"))
    elif pf is None or pf == math.inf or pf >= min_pf:
        checks.append((True, f"回測 {trades} 筆、獲利因子 {'∞' if pf == math.inf else pf}"))
    else:
        checks.append((False, f"回測獲利因子 {pf} < {min_pf}，優勢偏弱"))
    opf = oos.get("profit_factor")
    if oos.get("trades", 0) >= 5 and opf is not None and opf != math.inf and opf < 1:
        checks.append((False, f"樣本外獲利因子 {opf} < 1，近期失效"))
    if idea.get("check_error"):
        checks.append((False, "價位查核有誤"))

    failed = [t for ok, t in checks if not ok]
    risk_pct = abs((lo + hi) / 2 - stop) / ((lo + hi) / 2) * 100
    triggered = idea["status"] == "已觸發"
    if not failed and triggered:
        label, level = ("可考慮買進" if long else "可考慮減碼／放空"), "go"
        reasons = [t for ok, t in checks if ok][1:]
    elif not failed:
        label, level = "等待觸發", "wait"
        reasons = ["條件成立才進場：" + idea["trigger"]]
    else:
        label, level = "觀望", "watch"
        reasons = failed + ([] if triggered else ["尚未觸發"])
    return {"label": label, "level": level, "reasons": reasons, "risk_pct": round(risk_pct, 1),
            "checks": [{"ok": ok, "text": t} for ok, t in checks]}


def _hold_text(bars: int) -> str:
    if bars <= 10:
        return "約 2 週"
    if bars <= 20:
        return "約 1 個月"
    return f"約 {bars / 20:g} 個月"


def horizon(idea: dict, min_pf: float = 1.2, min_trades: int = MID_MIN_TRADES) -> dict:
    """短期 vs 中長期. 中長期 (3–6 months, exit on a weekly close below the 40-week MA) needs:
    weekly close above a rising 40-week MA, revenue not shrinking (skipped for ETFs), and the
    mid-term backtest of this setup with >= min_trades and PF >= min_pf. Shorts are always 短期."""
    bars = idea["backtest"]["rule"]["max_hold"]
    short = {"term": "短期", "hold": _hold_text(bars),
             "exit": f"到目標、停損 {idea['stop']:,.2f}，或 {bars} 個交易日到期出場"}
    if idea["direction"] != "long":
        return dict(short, checks=[{"ok": False, "text": "偏空情境只做短期"}])
    lt, mb = idea.get("long_term") or {}, idea.get("mid_backtest") or {}
    checks = []
    wc, m, m4 = lt.get("weekly_close"), lt.get("wma40"), lt.get("wma40_4w_ago")
    if None in (wc, m, m4):
        checks.append((False, "週線資料不足，無法計算 40 週均線"))
    else:
        checks.append((wc > m, f"週收盤 {wc:,.2f} {'站上' if wc > m else '低於'} 40 週均線 {m:,.2f}"))
        checks.append((m > m4, f"40 週均線{'上升' if m > m4 else '走平或下降'}（4 週前 {m4:,.2f}）"))
    if not lt.get("etf"):
        rg = lt.get("rev_growth")
        checks.append((rg is not None and rg >= 0,
                       "最近一季營收年增：無資料，無法確認" if rg is None else f"最近一季營收年增 {rg:+.1f}%"))
    a = mb.get("all", {})
    n, pf = a.get("trades", 0), a.get("profit_factor")
    if n < min_trades:
        checks.append((False, f"中長期回測僅 {n} 筆（< {min_trades}），樣本不足"))
    else:
        good = pf is None or pf == math.inf or pf >= min_pf
        checks.append((good, f"中長期回測 {n} 筆、獲利因子 {'∞' if pf == math.inf else pf}"
                             + ("" if good else f" < {min_pf}") + f"、平均持有 {a.get('avg_bars')} 日"))
    out = [{"ok": ok, "text": t} for ok, t in checks]
    if all(ok for ok, _ in checks):
        return {"term": "中長期", "hold": "約 3～6 個月", "checks": out,
                "exit": f"週收盤跌破 40 週均線（目前 {m:,.2f}）出場；初始停損 {idea['stop']:,.2f}；最長約 6 個月"}
    return dict(short, checks=out)


def _ma(tech: dict, n: int):
    ma = tech.get("ma") or {}
    return ma.get(n, ma.get(str(n)))


def core_overview(per_ticker: list[dict], ideas: list[dict], market: str, min_rr: float) -> list[dict]:
    """One line per core-list ticker: where price sits vs MA20 / quarter MA, and what to wait for.
    Explains why a ticker has no idea today (no setup, filtered by R:R, or losing history)."""
    mid = 60 if market == "tw" else 50
    mid_name = "季線" if market == "tw" else "MA50"
    shown = {i["symbol"]: n for n, i in enumerate(ideas, 1)}
    rows = []
    for p in per_ticker:
        if p.get("dynamic"):
            continue
        t = p["tech"]
        c, m20, mm = t.get("close"), _ma(t, 20), _ma(t, mid)
        sc = p["scenarios"]
        if None in (c, m20, mm):
            pos, wait = "資料不足", "均線無法計算"
        elif c >= mm and c >= m20:
            pos = f"{mid_name}上多頭"
            wait = f"拉回 MA20 {m20:,.2f}／{mid_name} {mm:,.2f} 附近，或突破壓力 {sc['r1']:,.2f}"
        elif c >= mm:
            pos = f"{mid_name}上拉回"
            wait = f"守住{mid_name} {mm:,.2f} 有機會出現回測型態；跌破則轉弱"
        elif c >= m20:
            pos = f"{mid_name}下反彈"
            wait = f"站回{mid_name} {mm:,.2f} 才會出現偏多型態；跌回 MA20 {m20:,.2f} 以下代表反彈失敗"
        else:
            pos = "均線下弱勢"
            wait = f"止跌訊號：站回 MA20 {m20:,.2f}，或拉回支撐 {sc['s1']:,.2f} 出現超賣反彈"
        if p["symbol"] in shown:
            note = f"見情境 #{shown[p['symbol']]}"
        elif p["ideas"]:
            i = max(p["ideas"], key=lambda x: x["rr"])
            a = i["backtest"]["all"]
            if _losing_history(i["backtest"]):
                note = f"有「{i['setup_name']}」但歷史回測賠錢（{a.get('trades')} 筆、獲利因子 {a.get('profit_factor')}），已排除"
            elif i["rr"] < min_rr:
                note = f"有「{i['setup_name']}」但風報比 {i['rr']} < {min_rr}，已排除"
            else:
                note = f"有「{i['setup_name']}」但名額已滿"
        else:
            note = "今日無型態"
        rows.append({"symbol": p["symbol"], "name": p["name"], "close": c, "change_pct": t.get("change_pct"),
                     "position": pos, "wait": wait, "note": note, "lean": sc["lean"], "score": sc["score"]})
    return rows
