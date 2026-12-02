"""Portfolio risk (prompt #5) - LOCAL ONLY. Input lives in private/ (git-ignored).

    python -m invest.portfolio private/portfolio.yaml

private/portfolio.yaml example:
    base_currency: TWD
    horizon: 3年
    max_loss_pct: 15
    cash_pct: 10
    holdings:
      - { symbol: "2330", market: tw, weight: 35, sector: 半導體 }
      - { symbol: NVDA,  market: us, weight: 20, sector: 半導體 }
      - { symbol: "0050", market: tw, weight: 20, sector: 指數ETF }
      - { symbol: QQQ,   market: us, weight: 15, sector: 指數ETF }
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from .config import Ticker

BENCH = {"us": "SPY", "tw": "0050"}
REGION = {"us": "美國", "tw": "台灣"}
CCY = {"us": "USD", "tw": "TWD"}


def load(path: Path) -> dict:
    p = yaml.safe_load(path.read_text(encoding="utf-8"))
    hs = p["holdings"]
    total = sum(h["weight"] for h in hs) + p.get("cash_pct", 0)
    if abs(total - 100) > 0.5:
        print(f"⚠️ 權重加總 {total:.1f}%，已依比例調整為 100%", file=sys.stderr)
        for h in hs:
            h["weight"] = h["weight"] * 100 / total
        p["cash_pct"] = p.get("cash_pct", 0) * 100 / total
    return p


def concentration(p: dict) -> dict:
    hs = pd.DataFrame(p["holdings"])
    hs["region"] = hs["market"].map(REGION)
    hs["currency"] = hs["market"].map(CCY)
    out = {}
    for col in ("symbol", "sector", "region", "currency"):
        g = hs.groupby(col)["weight"].sum().sort_values(ascending=False)
        out[col] = g.round(1).to_dict()
    w = hs["weight"] / 100
    out["hhi"] = round(float((w ** 2).sum()), 3)
    out["effective_n"] = round(1 / out["hhi"], 1) if out["hhi"] else None
    return out


def returns(p: dict, period: str = "1y") -> tuple[pd.DataFrame, list[str]]:
    from .data import fetch_prices
    series, gaps = {}, []
    syms = {(h["symbol"], h["market"]) for h in p["holdings"]} | {(BENCH[m], m) for m in ("us", "tw")}
    for sym, mk in syms:
        df, _ = fetch_prices(Ticker(str(sym), str(sym), "", mk), period=period)
        if df.empty:
            gaps.append(f"{sym} 無法取得價格")
            continue
        series[f"{sym}"] = df["Close"]
    if not series:
        return pd.DataFrame(), gaps
    # Taiwan and US trade on different calendars: weekly returns avoid async-close bias
    px = pd.DataFrame(series).resample("W-FRI").last()
    return px.pct_change().dropna(how="all"), gaps


def stress(p: dict, rets: pd.DataFrame, shock: float = -0.20) -> pd.DataFrame:
    rows = []
    for h in p["holdings"]:
        s, b = str(h["symbol"]), BENCH[h["market"]]
        beta = None
        if s in rets and b in rets:
            d = rets[[s, b]].dropna()
            if len(d) > 20 and d[b].var() > 0:
                beta = float(d[s].cov(d[b]) / d[b].var())
        rows.append({"symbol": s, "weight": h["weight"], "beta": beta,
                     "loss_pct_of_portfolio": h["weight"] * (beta if beta is not None else 1.0) * shock})
    return pd.DataFrame(rows)


def rebalance_options(p: dict, cap: float = 20.0, cash_target: float = 20.0) -> dict:
    base = {h["symbol"]: h["weight"] for h in p["holdings"]}
    opts = {"現況": dict(base)}
    # A: cap single names, excess to cash
    capped = {s: min(w, cap) for s, w in base.items()}
    opts[f"A. 單一標的上限 {cap:.0f}%（超出轉現金）"] = capped
    # B: equal weight of invested portion
    inv = sum(base.values())
    opts["B. 持股等權重"] = {s: inv / len(base) for s in base}
    # C: raise cash to target, scale others
    scale = (100 - max(cash_target, p.get("cash_pct", 0))) / inv if inv else 1
    opts[f"C. 現金提高到 {cash_target:.0f}%（等比例減碼）"] = {s: w * scale for s, w in base.items()}
    out = {}
    for name, ws in opts.items():
        cash_delta = (100 - sum(ws.values())) - (100 - sum(base.values()))
        turnover = (sum(abs(ws[s] - base[s]) for s in base) + abs(cash_delta)) / 2
        w = np.array(list(ws.values())) / 100
        out[name] = {"weights": {s: round(v, 1) for s, v in ws.items()}, "cash": round(100 - sum(ws.values()), 1),
                     "max_single": round(max(ws.values()), 1), "hhi": round(float((w ** 2).sum()), 3),
                     "turnover_pct": round(turnover, 1)}
    return out


def report(path: Path) -> str:
    p = load(path)
    c = concentration(p)
    lines = [f"# 投資組合風險檢查（{path.name}）", "",
             f"投資期間：{p.get('horizon', '未提供')}｜可承受損失：{p.get('max_loss_pct', '未提供')}%｜現金 {p.get('cash_pct', 0):.1f}%", "",
             "## 集中度（依你提供的權重計算）"]
    for col, lbl in (("symbol", "單一標的"), ("sector", "產業"), ("region", "區域"), ("currency", "幣別")):
        lines.append(f"- {lbl}：" + "、".join(f"{k} {v}%" for k, v in c[col].items()))
    lines.append(f"- HHI {c['hhi']}（有效持股數約 {c['effective_n']} 檔）")
    try:
        rets, gaps = returns(p)
    except Exception as e:  # noqa: BLE001
        rets, gaps = pd.DataFrame(), [f"價格資料取得失敗：{e}"]
    lines += ["", "## 相關性（近 1 年週報酬；台美交易時間不同，故用週資料）"]
    if not rets.empty:
        held = [str(h["symbol"]) for h in p["holdings"] if str(h["symbol"]) in rets]
        lines.append("```\n" + rets[held].corr().round(2).to_string() + "\n```")
    for g in gaps:
        lines.append(f"- 資料缺口：{g}")
    st = stress(p, rets)
    total = st["loss_pct_of_portfolio"].sum()
    lines += ["", "## 壓力測試：市場下跌 20%（假設）",
              "以各標的對所屬市場基準（SPY／0050）的 1 年週 beta 估算；無 beta 者以 1.0 代入。"]
    for _, r in st.iterrows():
        b = f"{r['beta']:.2f}" if r["beta"] is not None and not pd.isna(r["beta"]) else "無資料→1.0"
        lines.append(f"- {r['symbol']}：權重 {r['weight']:.1f}% × beta {b} × −20% = {r['loss_pct_of_portfolio']:.1f}%")
    lines.append(f"- **組合估計損失 {total:.1f}%**（現金不變動）")
    if p.get("max_loss_pct") is not None:
        lines.append(f"- 與可承受損失 {p['max_loss_pct']}% 相比：{'超過' if -total > p['max_loss_pct'] else '在範圍內'}")
    lines += ["- 限制：beta 會在危機時上升、相關性趨近 1；未計匯率變動（台幣升值時美股部位以台幣計價會額外虧損）；僅線性估算。"]
    lines += ["", "## 再平衡方案比較（不保證避開虧損）"]
    for name, o in rebalance_options(p).items():
        lines.append(f"- **{name}**：最大單一 {o['max_single']}%｜HHI {o['hhi']}｜現金 {o['cash']}%｜需調整 {o['turnover_pct']}% 部位（交易成本與稅負約與此成正比）")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path", type=Path)
    print(report(ap.parse_args().path))
