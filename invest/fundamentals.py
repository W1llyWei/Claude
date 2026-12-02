"""Weekly fundamentals: statement trends (#7), peer valuation (#9), DCF scenarios (#10).

Every number carries its period and source. Missing values stay None and are
listed as gaps; nothing is back-filled.
"""
from __future__ import annotations

import pandas as pd

SRC = "Yahoo Finance（yfinance）"


def _row(df: pd.DataFrame | None, name: str) -> pd.Series | None:
    if df is None or df.empty or name not in df.index:
        return None
    s = df.loc[name].dropna()
    s.index = pd.to_datetime(s.index)
    return s.sort_index()


def _period(ts) -> str:
    return pd.Timestamp(ts).date().isoformat()


# ---------------------------------------------------------------- #7 statements
def statement_trends(td) -> dict:
    st = td.statements
    q = st.get("quarterly_income_stmt")
    qc = st.get("quarterly_cashflow")
    qb = st.get("quarterly_balance_sheet")
    rows, flags, gaps = [], [], []
    rev, gp, op, ni = (_row(q, k) for k in ("Total Revenue", "Gross Profit", "Operating Income", "Net Income"))
    ocf, capex, fcf = (_row(qc, k) for k in ("Operating Cash Flow", "Capital Expenditure", "Free Cash Flow"))
    debt, cash, eq, shares = (_row(qb, k) for k in ("Total Debt", "Cash And Cash Equivalents",
                                                    "Stockholders Equity", "Ordinary Shares Number"))
    if rev is None:
        return {"rows": [], "flags": [], "gaps": ["季度損益表無營收資料"], "source": SRC}
    for ts in rev.index[-6:]:
        r = float(rev[ts])
        get = lambda s: float(s[ts]) if s is not None and ts in s.index else None  # noqa: E731
        g, o, n = get(gp), get(op), get(ni)
        yoy = None
        prev = [p for p in rev.index if abs((ts - p).days - 365) < 20]
        if prev:
            yoy = (r / float(rev[prev[0]]) - 1) * 100
        rows.append({
            "period": _period(ts), "revenue": r, "revenue_yoy_pct": yoy,
            "gross_margin_pct": g / r * 100 if g is not None and r else None,
            "op_margin_pct": o / r * 100 if o is not None and r else None,
            "net_income": n, "ocf": get(ocf), "capex": get(capex), "fcf": get(fcf),
            "total_debt": get(debt), "cash": get(cash), "equity": get(eq), "shares": get(shares),
        })
        # possible one-off: net income materially above operating income
        if n is not None and o is not None and o > 0 and n > o * 1.15:
            flags.append(f"{_period(ts)}：淨利 {n:,.0f} 高於營業利益 {o:,.0f} 逾 15%，可能含業外或一次性收益，需查證")
        if n is not None and o is not None and o > 0 and n < o * 0.5:
            flags.append(f"{_period(ts)}：淨利不到營業利益一半，可能有一次性費用或業外損失，需查證")
    if len(rows) >= 2 and rows[-1]["shares"] and rows[0]["shares"]:
        chg = (rows[-1]["shares"] / rows[0]["shares"] - 1) * 100
        if abs(chg) > 2:
            flags.append(f"流通股數 {rows[0]['period']}→{rows[-1]['period']} 變動 {chg:+.1f}%（{'稀釋' if chg > 0 else '庫藏股／減資'}）")
    for r in rows[-2:]:
        if r["fcf"] is not None and r["fcf"] < 0:
            flags.append(f"{r['period']}：自由現金流為負（{r['fcf']:,.0f}）")
    for name, s in (("毛利", gp), ("營業利益", op), ("現金流", ocf), ("負債", debt)):
        if s is None:
            gaps.append(f"缺少{name}資料")
    out = {"rows": rows, "flags": flags, "gaps": gaps, "source": f"{SRC} 季報"}
    if not td.monthly_revenue.empty:
        mr = td.monthly_revenue.tail(13)
        out["monthly_revenue"] = mr.to_dict("records")
        out["monthly_source"] = "FinMind（公開資訊觀測站月營收）"
    return out


# ---------------------------------------------------------------- #9 peers
VALUATION_BY_SECTOR = {
    "金融": ["priceToBook", "returnOnEquity", "dividendYield"],
    "電信": ["enterpriseToEbitda", "dividendYield", "trailingPE"],
    "航運": ["priceToBook", "enterpriseToEbitda", "trailingPE"],
}
DEFAULT_VALUATION = ["forwardPE", "trailingPE", "enterpriseToEbitda", "priceToSalesTrailing12Months"]

PEER_FIELDS = [
    ("marketCap", "市值"), ("trailingPE", "本益比TTM"), ("forwardPE", "預估本益比"),
    ("priceToBook", "股價淨值比"), ("enterpriseToEbitda", "EV/EBITDA"),
    ("priceToSalesTrailing12Months", "股價營收比"), ("revenueGrowth", "營收年增"),
    ("grossMargins", "毛利率"), ("operatingMargins", "營益率"), ("profitMargins", "淨利率"),
    ("returnOnEquity", "ROE"), ("debtToEquity", "負債/權益"), ("dividendYield", "殖利率"),
]
PCT_FIELDS = {"revenueGrowth", "grossMargins", "operatingMargins", "profitMargins", "returnOnEquity"}


def peer_table(group: str, infos: dict[str, dict], sector: str) -> dict:
    rows, missing = [], []
    for sym, info in infos.items():
        row = {"symbol": sym, "name": info.get("shortName") or info.get("longName") or sym,
               "currency": info.get("currency"), "price": info.get("currentPrice") or info.get("regularMarketPrice")}
        for k, _ in PEER_FIELDS:
            v = info.get(k)
            row[k] = float(v) if isinstance(v, (int, float)) else None
            if row[k] is None:
                missing.append(f"{sym} {dict(PEER_FIELDS)[k]}")
        rows.append(row)
    metrics = VALUATION_BY_SECTOR.get(sector, DEFAULT_VALUATION)
    return {"group": group, "rows": rows, "fields": PEER_FIELDS, "pct_fields": sorted(PCT_FIELDS),
            "suggested_metrics": metrics, "missing": missing,
            "source": f"{SRC} 快照（各欄位為 Yahoo 計算口徑，期間可能不一致）",
            "caveats": ["本益比低不代表便宜：需同時比較成長率、獲利品質與會計口徑",
                        "跨國／跨幣別比較時，會計準則（IFRS vs US GAAP）與幣別不同",
                        "Yahoo 的 TTM 與預估值更新時點不一，請以公司財報核對"]}


# ---------------------------------------------------------------- #10 DCF scenarios
def dcf_scenarios(td, market: str) -> dict:
    t = td.ticker
    if t.sector in ("金融",) or t.sector.startswith("指數"):
        return {"skipped": "金融股／ETF 的自由現金流不適用 DCF，建議改用股價淨值比、ROE 或股利折現"}
    st = td.statements
    rev_a = _row(st.get("income_stmt"), "Total Revenue")
    fcf_a = _row(st.get("cashflow"), "Free Cash Flow")
    rev_q = _row(st.get("quarterly_income_stmt"), "Total Revenue")
    fcf_q = _row(st.get("quarterly_cashflow"), "Free Cash Flow")
    qb = st.get("quarterly_balance_sheet")
    debt, cash, shares = (_row(qb, k) for k in ("Total Debt", "Cash And Cash Equivalents", "Ordinary Shares Number"))
    gaps = []
    if rev_q is None or len(rev_q) < 4:
        gaps.append("季度營收不足 4 季，無法計算 TTM 營收")
    if fcf_q is None or len(fcf_q) < 4:
        gaps.append("季度自由現金流不足 4 季")
    if shares is None:
        gaps.append("缺少流通股數")
    if rev_a is None or len(rev_a) < 2:
        gaps.append("年度營收不足 2 年，無法估計歷史成長率")
    if gaps:
        return {"gaps": gaps, "formula": FORMULA}

    rev0 = float(rev_q.tail(4).sum())
    fcf0 = float(fcf_q.tail(4).sum())
    yrs = len(rev_a) - 1
    hist_g = (float(rev_a.iloc[-1]) / float(rev_a.iloc[0])) ** (1 / yrs) - 1
    fcf_margins = (fcf_a / rev_a).dropna() if fcf_a is not None else pd.Series(dtype=float)
    hist_m = float(fcf_margins.mean()) if len(fcf_margins) else fcf0 / rev0
    net_cash = (float(cash.iloc[-1]) if cash is not None else 0.0) - (float(debt.iloc[-1]) if debt is not None else 0.0)
    if cash is None or debt is None:
        gaps.append("缺少現金或負債資料，淨現金以 0 代入")
    n_sh = float(shares.iloc[-1])
    base_g = max(min(hist_g, 0.25), -0.05)
    base_m = max(min(hist_m, 0.45), 0.01)
    wacc_base = 0.09 if market == "us" else 0.085
    assumptions = {
        "保守": {"growth": max(base_g - 0.05, -0.05), "fcf_margin": max(base_m - 0.03, 0.01), "wacc": wacc_base + 0.01, "terminal": 0.02},
        "基準": {"growth": base_g, "fcf_margin": base_m, "wacc": wacc_base, "terminal": 0.025},
        "樂觀": {"growth": base_g + 0.05, "fcf_margin": base_m + 0.03, "wacc": wacc_base - 0.01, "terminal": 0.03},
    }
    out = {"inputs": {
        "ttm_revenue": rev0, "ttm_fcf": fcf0, "ttm_fcf_margin_pct": fcf0 / rev0 * 100,
        "hist_revenue_cagr_pct": hist_g * 100, "hist_years": f"{_period(rev_a.index[0])}~{_period(rev_a.index[-1])}",
        "hist_avg_fcf_margin_pct": hist_m * 100, "net_cash": net_cash, "shares": n_sh,
        "price": td.prices["Close"].iloc[-1] if not td.prices.empty else None,
        "currency": td.info.get("financialCurrency") or td.info.get("currency"),
        "price_currency": td.info.get("currency"),
    }, "scenarios": {}, "gaps": gaps, "formula": FORMULA, "source": f"{SRC} 年報與季報",
        "assumption_basis": [
            f"基準成長率＝歷史營收年化成長 {hist_g * 100:.1f}%（限制在 −5%～25%）",
            f"基準 FCF 利潤率＝歷史平均 {hist_m * 100:.1f}%（限制在 1%～45%）",
            f"折現率：基準 {wacc_base * 100:.1f}%，為簡化假設，非公司實際 WACC",
            "資本支出已隱含在自由現金流（營業現金流 − 資本支出）中",
            "保守／樂觀為基準 ±5pp 成長、±3pp 利潤率、±1pp 折現率，不代表機率",
        ]}
    if out["inputs"]["currency"] and out["inputs"]["price_currency"] and out["inputs"]["currency"] != out["inputs"]["price_currency"]:
        gaps.append(f"財報幣別 {out['inputs']['currency']} 與股價幣別 {out['inputs']['price_currency']} 不同，每股價值未換匯，不可直接比較")
    for name, a in assumptions.items():
        out["scenarios"][name] = {**a, "per_share": _dcf(rev0, a["growth"], a["fcf_margin"], a["wacc"], a["terminal"], net_cash, n_sh)}
    # sensitivity: WACC x terminal growth around base
    b = assumptions["基準"]
    waccs = [b["wacc"] - 0.01, b["wacc"], b["wacc"] + 0.01]
    terms = [0.015, 0.025, 0.035]
    out["sensitivity"] = {"waccs": waccs, "terminals": terms,
                          "grid": [[_dcf(rev0, b["growth"], b["fcf_margin"], w, g, net_cash, n_sh) for g in terms] for w in waccs]}
    # one-at-a-time swing to find the most sensitive variable
    base_v = out["scenarios"]["基準"]["per_share"]
    swings = {}
    for var, d in (("growth", 0.05), ("fcf_margin", 0.03), ("wacc", 0.01), ("terminal", 0.005)):
        lo = dict(b, **{var: b[var] - d})
        hi = dict(b, **{var: b[var] + d})
        v_lo = _dcf(rev0, lo["growth"], lo["fcf_margin"], lo["wacc"], lo["terminal"], net_cash, n_sh)
        v_hi = _dcf(rev0, hi["growth"], hi["fcf_margin"], hi["wacc"], hi["terminal"], net_cash, n_sh)
        if v_lo is not None and v_hi is not None and base_v:
            swings[var] = {"delta": d, "low": v_lo, "high": v_hi, "range_pct": abs(v_hi - v_lo) / abs(base_v) * 100}
    out["swings"] = swings
    if swings:
        out["most_sensitive"] = max(swings, key=lambda k: swings[k]["range_pct"])
    return out


FORMULA = ("FCF_t = 營收_0 ×(1+g)^t × FCF利潤率（t=1..5）；終值 = FCF_5 ×(1+g_T)/(WACC−g_T)；"
           "企業價值 = Σ FCF_t/(1+WACC)^t + 終值/(1+WACC)^5；每股價值 = (企業價值 + 淨現金) ÷ 流通股數")


def _dcf(rev0, g, m, wacc, gt, net_cash, shares, years=5):
    if wacc <= gt or shares <= 0:
        return None
    pv, rev = 0.0, rev0
    for t in range(1, years + 1):
        rev *= 1 + g
        pv += rev * m / (1 + wacc) ** t
    tv = rev * m * (1 + gt) / (wacc - gt)
    pv += tv / (1 + wacc) ** years
    return round((pv + net_cash) / shares, 2)
