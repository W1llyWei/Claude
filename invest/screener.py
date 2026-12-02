"""Daily screener: scan a wider universe cheaply, return the few tickers whose setups
are forming today so they can join the full analysis as a floating list.

US universe : Nasdaq-100 (Wikipedia constituents table, static fallback)
TW universe : top-N listed + OTC common stocks by previous day's trading value
              (TWSE / TPEx open data, static fallback)
Scanning uses one batched 2-year price download and the same setup rules as the
core list; backtests and AI only run later, on the shortlisted tickers.
"""
from __future__ import annotations

import io
import logging
import re
import time

import pandas as pd
import requests

from .config import Ticker
from .indicators import compute, regime_score
from .setups import SETUPS

log = logging.getLogger(__name__)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}

# Fallbacks used only when the live constituent sources fail. They can drift from
# the real index over time; tickers that no longer exist are simply skipped.
NDX_FALLBACK = (
    "AAPL MSFT NVDA AMZN META GOOGL GOOG AVGO TSLA COST NFLX TMUS ASML CSCO AMD PEP LIN ADBE INTU QCOM "
    "TXN AMGN ISRG CMCSA BKNG HON AMAT PANW VRTX ADP GILD SBUX ADI MU LRCX MELI KLAC MDLZ INTC CTAS "
    "PYPL SNPS CDNS REGN CRWD MAR CEG ORLY CSX FTNT ABNB MRVL DASH ROP ADSK WDAY NXPI PCAR CPRT CHTR "
    "MNST PAYX AEP ROST TTD KDP FAST ODFL DDOG BKR EA EXC VRSK XEL CTSH FANG CCEP KHC GEHC LULU IDXX "
    "TEAM CSGP ZS AZN ON ANSS DXCM CDW TTWO BIIB WBD GFS MDB ARM PLTR APP MSTR AXON SHOP LIN"
).split()
TW_FALLBACK = (
    "2330 2317 2454 2308 2382 2891 2881 2412 2882 3711 2303 2886 2884 1216 2885 2357 3231 2892 2345 "
    "2890 5880 2880 3034 2887 2379 3008 2327 1301 2002 2883 4938 3037 2395 1303 6669 2603 3017 2376 "
    "1101 2301 2207 2912 5871 3661 6505 2609 2615 1590 3045 4904 2059 3443 6446 8046 3653 2368 3533"
).split()


# ---------------------------------------------------------------- universes
def nasdaq100() -> tuple[list[dict], str]:
    try:
        r = requests.get("https://en.wikipedia.org/wiki/Nasdaq-100", headers=UA, timeout=20)
        r.raise_for_status()
        for tbl in pd.read_html(io.StringIO(r.text)):
            cols = {str(c).strip().lower(): c for c in tbl.columns}
            sym_col = cols.get("ticker") or cols.get("symbol")
            if sym_col is None or not 90 <= len(tbl) <= 110:
                continue
            name_col = cols.get("company") or cols.get("security")
            sec_col = next((cols[k] for k in cols if "sector" in k), None)
            out = [{"symbol": str(row[sym_col]).strip().replace(".", "-"),
                    "name": str(row[name_col]) if name_col is not None else str(row[sym_col]),
                    "sector": str(row[sec_col]) if sec_col is not None else "浮動"}
                   for _, row in tbl.iterrows()]
            return out, "Wikipedia Nasdaq-100 成分股"
        raise ValueError("找不到成分股表格")
    except Exception as e:  # noqa: BLE001
        log.warning("Nasdaq-100 list failed (%s); using fallback list", e)
        return [{"symbol": s, "name": s, "sector": "浮動"} for s in dict.fromkeys(NDX_FALLBACK)], f"內建備用清單（線上清單失敗：{e}）"


def _num(v) -> float:
    try:
        return float(str(v).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def _pick(row: dict, *keys):
    for k in keys:
        if k in row and row[k] not in (None, ""):
            return row[k]
    return None


def tw_top_turnover(n: int = 150) -> tuple[list[dict], str]:
    rows: list[dict] = []
    errs = []
    sources = (
        ("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", ".TW", "上市"),
        ("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes", ".TWO", "上櫃"),
    )
    for url, suffix, board in sources:
        try:
            r = requests.get(url, headers=UA, timeout=30)
            r.raise_for_status()
            for x in r.json():
                code = str(_pick(x, "Code", "SecuritiesCompanyCode") or "").strip()
                if not re.fullmatch(r"[1-9]\d{3}", code):      # common stocks only (no ETFs/warrants)
                    continue
                rows.append({"symbol": code + suffix, "code": code,
                             "name": str(_pick(x, "Name", "CompanyName") or code).strip(),
                             "value": _num(_pick(x, "TradeValue", "TransactionAmount", "TradingAmount")),
                             "sector": f"浮動（{board}）"})
        except Exception as e:  # noqa: BLE001
            errs.append(f"{board}：{e}")
            log.warning("TW turnover source failed %s: %s", url, e)
    rows = [r for r in rows if r["value"] > 0]
    if len(rows) >= n // 2:
        rows.sort(key=lambda r: -r["value"])
        src = "證交所／櫃買中心前一交易日成交值" + (f"（部分失敗：{'；'.join(errs)}）" if errs else "")
        return rows[:n], src
    return ([{"symbol": c + ".TW", "code": c, "name": c, "sector": "浮動"} for c in TW_FALLBACK],
            f"內建備用清單（成交值資料失敗：{'；'.join(errs) or '資料不足'}）")


# ---------------------------------------------------------------- scan
def batch_prices(symbols: list[str], period: str = "2y", chunk: int = 40) -> dict[str, pd.DataFrame]:
    import yfinance as yf

    out: dict[str, pd.DataFrame] = {}
    for i in range(0, len(symbols), chunk):
        part = symbols[i:i + chunk]
        for attempt in range(3):
            try:
                raw = yf.download(part, period=period, auto_adjust=True, group_by="ticker",
                                  threads=True, progress=False)
            except Exception as e:  # noqa: BLE001
                log.warning("batch download failed (%s)", e)
                raw = pd.DataFrame()
            if not raw.empty:
                break
            time.sleep(5 * (attempt + 1))
        if raw.empty:
            continue
        for s in part:
            try:
                df = raw[s] if isinstance(raw.columns, pd.MultiIndex) else raw
                df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
            except KeyError:
                continue
            if len(df) >= 260:
                df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
                out[s] = df
        time.sleep(1)
    return out


def scan(universe: list[dict], market: str, exclude: set[str], min_rr: float, shortlist: int = 15) -> dict:
    cands = [u for u in universe if u["symbol"] not in exclude and u["symbol"].split(".")[0] not in exclude]
    prices = batch_prices([u["symbol"] for u in cands])
    hits = []
    for u in cands:
        df = prices.get(u["symbol"])
        if df is None:
            continue
        try:
            t = compute(df, market)
        except Exception as e:  # noqa: BLE001
            log.warning("scan compute failed %s: %s", u["symbol"], e)
            continue
        score, _ = regime_score(t, market)
        best = None
        for key, s in SETUPS.items():
            idea = s.live(df, t, market)
            if not idea or idea["rr"] < min_rr:
                continue
            aligned = (idea["direction"] == "long") == (score > 0) if score else True
            sc = (2 if idea["status"] == "已觸發" else 1) + min(idea["rr"], 4) * 0.6 + (0.8 if aligned else -0.5)
            if best is None or sc > best["score"]:
                best = {"score": round(sc, 2), "setup": s.name, "status": idea["status"], "rr": idea["rr"]}
        if best:
            hits.append({**u, **best})
    hits.sort(key=lambda h: -h["score"])
    return {"universe": len(universe), "scanned": len(prices), "matched": len(hits), "shortlist": hits[:shortlist]}


def to_ticker(h: dict, market: str) -> Ticker:
    sym = h["symbol"]
    if market == "tw" and sym.endswith(".TW"):
        sym = sym[:-3]                       # listed: keep bare code like the core list
    return Ticker(sym, h.get("name", sym), h.get("sector", "浮動"), market)
