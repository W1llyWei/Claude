"""Data acquisition. Every function records where data came from and what is missing.

Nothing here invents values: on failure we return empty data plus a gap note, so the
report can say "資料缺口" instead of guessing (required by every prompt in the brief).
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import time
from dataclasses import dataclass, field
from urllib.parse import quote

import pandas as pd
import requests

from .config import Ticker

log = logging.getLogger(__name__)

YF_SOURCE = "Yahoo Finance（yfinance）"
FINMIND_SOURCE = "FinMind（公開資訊觀測站月營收）"
GNEWS_SOURCE = "Google News RSS"


@dataclass
class TickerData:
    ticker: Ticker
    prices: pd.DataFrame = field(default_factory=pd.DataFrame)   # daily OHLCV, adjusted
    info: dict = field(default_factory=dict)
    statements: dict = field(default_factory=dict)               # name -> DataFrame
    monthly_revenue: pd.DataFrame = field(default_factory=pd.DataFrame)
    news: list[dict] = field(default_factory=list)
    calendar: dict = field(default_factory=dict)
    gaps: list[str] = field(default_factory=list)
    resolved_symbol: str = ""

    @property
    def ok(self) -> bool:
        return not self.prices.empty


def _retry(fn, tries: int = 3, wait: float = 2.0):
    last = None
    for i in range(tries):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 - network libs raise many types
            last = e
            time.sleep(wait * (i + 1))
    raise last  # type: ignore[misc]


# ---------------------------------------------------------------- prices
_yahoo_failures = 0          # consecutive tickers Yahoo failed on (circuit breaker)
YAHOO_BREAKER = 3


def _yahoo_history(sym: str, period: str, tries: int = 3) -> pd.DataFrame:
    """yfinance returns an EMPTY frame (no exception) on timeouts/throttling, so treat
    empty as a failure and retry with backoff."""
    import yfinance as yf

    for i in range(tries):
        try:
            df = yf.Ticker(sym).history(period=period, auto_adjust=True)
            if df is not None and not df.empty:
                return df
        except Exception as e:  # noqa: BLE001
            log.warning("yahoo history %s attempt %d: %s", sym, i + 1, e)
        time.sleep(5 * (i + 1))
    return pd.DataFrame()


def _finmind_prices(code: str, years: int = 5) -> pd.DataFrame:
    """Taiwan fallback: FinMind daily prices (NOT dividend-adjusted)."""
    start = (dt.date.today() - dt.timedelta(days=365 * years)).isoformat()
    headers = {}
    if os.environ.get("FINMIND_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['FINMIND_TOKEN']}"
    r = requests.get("https://api.finmindtrade.com/api/v4/data", timeout=30, headers=headers,
                     params={"dataset": "TaiwanStockPrice", "data_id": code, "start_date": start})
    rows = r.json().get("data") or []
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df = df.rename(columns={"open": "Open", "max": "High", "min": "Low", "close": "Close", "Trading_Volume": "Volume"})
    df.index = pd.to_datetime(df["date"])
    df = df[["Open", "High", "Low", "Close", "Volume"]].astype(float)
    return df[df["Close"] > 0]


def fetch_prices(t: Ticker, period: str = "5y") -> tuple[pd.DataFrame, str]:
    global _yahoo_failures
    candidates = [t.yf_symbol]
    if t.market == "tw" and "." not in t.symbol:
        candidates.append(f"{t.symbol}.TWO")   # OTC fallback
    if _yahoo_failures < YAHOO_BREAKER:
        for sym in candidates:
            df = _yahoo_history(sym, period)
            if not df.empty:
                _yahoo_failures = 0
                df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
                df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
                return df, sym
        _yahoo_failures += 1
        if _yahoo_failures == YAHOO_BREAKER:
            log.warning("Yahoo failed for %d tickers in a row; using fallback sources only", YAHOO_BREAKER)
    if t.market == "tw":
        try:
            df = _finmind_prices(t.code)
            if not df.empty:
                return df, f"{t.code}（FinMind 備援，未還原權值）"
        except Exception as e:  # noqa: BLE001
            log.warning("FinMind price fallback failed %s: %s", t.code, e)
    return pd.DataFrame(), candidates[0]


# ---------------------------------------------------------------- fundamentals
_STATEMENT_ROWS = {
    "quarterly_income_stmt": ["Total Revenue", "Gross Profit", "Operating Income", "Net Income", "Diluted EPS"],
    "income_stmt": ["Total Revenue", "Gross Profit", "Operating Income", "Net Income", "Diluted EPS"],
    "quarterly_cashflow": ["Operating Cash Flow", "Capital Expenditure", "Free Cash Flow"],
    "cashflow": ["Operating Cash Flow", "Capital Expenditure", "Free Cash Flow"],
    "quarterly_balance_sheet": ["Total Debt", "Cash And Cash Equivalents", "Stockholders Equity", "Ordinary Shares Number"],
}


def fetch_fundamentals(symbol: str) -> tuple[dict, dict, list[str]]:
    import yfinance as yf

    gaps: list[str] = []
    tk = yf.Ticker(symbol)
    try:
        info = _retry(lambda: tk.info) or {}
    except Exception as e:  # noqa: BLE001
        info = {}
        gaps.append(f"基本資料（info）無法取得：{e}")
    statements = {}
    for attr, rows in _STATEMENT_ROWS.items():
        try:
            df = getattr(tk, attr)
            if df is None or df.empty:
                gaps.append(f"{attr} 無資料")
                continue
            keep = [r for r in rows if r in df.index]
            missing = [r for r in rows if r not in df.index]
            if missing:
                gaps.append(f"{attr} 缺少欄位：{', '.join(missing)}")
            statements[attr] = df.loc[keep]
        except Exception as e:  # noqa: BLE001
            gaps.append(f"{attr} 讀取失敗：{e}")
    return info, statements, gaps


def fetch_tw_monthly_revenue(code: str, months: int = 26) -> tuple[pd.DataFrame, str | None]:
    """Taiwan monthly revenue via FinMind (token optional, raises rate limit if set)."""
    start = (dt.date.today() - dt.timedelta(days=31 * months)).isoformat()
    params = {"dataset": "TaiwanStockMonthRevenue", "data_id": code, "start_date": start}
    headers = {}
    token = os.environ.get("FINMIND_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        r = _retry(lambda: requests.get("https://api.finmindtrade.com/api/v4/data",
                                        params=params, headers=headers, timeout=20))
        payload = r.json()
        rows = payload.get("data") or []
        if not rows:
            return pd.DataFrame(), f"月營收無資料（FinMind 回應：{payload.get('msg', '')}）"
        df = pd.DataFrame(rows)
        df["period"] = df["revenue_year"].astype(int).astype(str) + "-" + df["revenue_month"].astype(int).map("{:02d}".format)
        df = df.sort_values("period")[["period", "revenue", "date"]].reset_index(drop=True)
        df["yoy_pct"] = (df["revenue"] / df["revenue"].shift(12) - 1) * 100
        df["mom_pct"] = (df["revenue"] / df["revenue"].shift(1) - 1) * 100
        return df, None
    except Exception as e:  # noqa: BLE001
        return pd.DataFrame(), f"月營收讀取失敗：{e}"


# ---------------------------------------------------------------- news
def _parse_yf_news(items: list[dict]) -> list[dict]:
    out = []
    for it in items or []:
        c = it.get("content") if isinstance(it.get("content"), dict) else None
        if c:  # yfinance >= 0.2.48 format
            url = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url")
            out.append({
                "title": c.get("title", ""),
                "summary": (c.get("summary") or "")[:400],
                "published": c.get("pubDate") or c.get("displayTime") or "",
                "publisher": (c.get("provider") or {}).get("displayName", ""),
                "url": url or "",
                "source": YF_SOURCE,
            })
        else:  # legacy format
            ts = it.get("providerPublishTime")
            out.append({
                "title": it.get("title", ""),
                "summary": "",
                "published": dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat() if ts else "",
                "publisher": it.get("publisher", ""),
                "url": it.get("link", ""),
                "source": YF_SOURCE,
            })
    return [n for n in out if n["title"]]


def _google_news(query: str, lang: str) -> list[dict]:
    import feedparser

    if lang == "zh":
        url = f"https://news.google.com/rss/search?q={quote(query)}+when:3d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
    else:
        url = f"https://news.google.com/rss/search?q={quote(query)}+when:3d&hl=en-US&gl=US&ceid=US:en"
    r = requests.get(url, timeout=20, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8" if lang == "zh" else "en-US,en;q=0.9",
    })
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    feed = feedparser.parse(r.content)
    if not feed.entries and "<rss" not in r.text[:500]:
        raise RuntimeError("回傳內容不是 RSS（可能被 Google 擋下）")
    out = []
    for e in feed.entries:
        published = ""
        if getattr(e, "published_parsed", None):
            published = dt.datetime(*e.published_parsed[:6], tzinfo=dt.timezone.utc).isoformat()
        src = getattr(e, "source", None)
        out.append({
            "title": e.get("title", ""),
            "summary": "",
            "published": published,
            "publisher": src.get("title", "") if isinstance(src, dict) else "",
            "url": e.get("link", ""),
            "source": GNEWS_SOURCE,
        })
    return out


def fetch_news(t: Ticker, resolved_symbol: str, max_items: int = 8, days: int = 3) -> tuple[list[dict], str | None]:
    import yfinance as yf

    items: list[dict] = []
    errs = []
    try:
        items += _parse_yf_news(_retry(lambda: yf.Ticker(resolved_symbol).news))
    except Exception as e:  # noqa: BLE001
        errs.append(f"Yahoo 新聞失敗：{e}")
    if t.market == "tw" or len(items) < 3:
        query = f"{t.name} {t.code}" if t.market == "tw" else f"{t.symbol} stock"
        try:
            items += _google_news(query, "zh" if t.market == "tw" else "en")
        except Exception as e:  # noqa: BLE001
            errs.append(f"Google News 失敗：{e}")
            log.warning("Google News failed for %s: %s", t.symbol, e)

    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    seen, fresh = set(), []
    for n in items:
        key = n["title"].strip().lower()[:80]
        if key in seen:
            continue
        seen.add(key)
        try:
            ts = pd.Timestamp(n["published"])
            ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts
            if ts.to_pydatetime() < cutoff:
                continue
        except Exception:  # noqa: BLE001 - keep undated items but they are labelled
            n["published"] = n["published"] or "日期不明"
        fresh.append(n)
    fresh.sort(key=lambda n: n["published"], reverse=True)
    err = "；".join(errs) if errs else None
    if not fresh and not err:
        err = f"近 {days} 日無抓到新聞"
    return fresh[:max_items], err


# ---------------------------------------------------------------- calendar
def fetch_calendar(symbol: str) -> tuple[dict, str | None]:
    import yfinance as yf

    try:
        cal = _retry(lambda: yf.Ticker(symbol).calendar)
    except Exception as e:  # noqa: BLE001
        return {}, f"事件日曆讀取失敗：{e}"
    if cal is None:
        return {}, "無事件日曆資料"
    if isinstance(cal, pd.DataFrame):
        cal = {str(k): v for k, v in cal.iloc[:, 0].to_dict().items()} if not cal.empty else {}
    out = {}
    for k in ("Earnings Date", "Ex-Dividend Date", "Dividend Date"):
        v = cal.get(k)
        if v is None:
            continue
        vals = v if isinstance(v, (list, tuple)) else [v]
        dates = []
        for x in vals:
            try:
                dates.append(pd.Timestamp(x).date().isoformat())
            except Exception:  # noqa: BLE001
                pass
        if dates:
            out[k] = dates
    return out, None if out else "無已公布的事件日期"


# ---------------------------------------------------------------- orchestrator
def fetch_info(symbol: str) -> tuple[dict, str | None]:
    import yfinance as yf

    try:
        return _retry(lambda: yf.Ticker(symbol).info) or {}, None
    except Exception as e:  # noqa: BLE001
        return {}, f"基本資料（info）無法取得：{e}"


def load_ticker(t: Ticker, with_news: bool = True, fundamentals: str = "info") -> TickerData:
    """fundamentals: "none" | "info" (valuation snapshot, daily) | "full" (statements, weekly)."""
    td = TickerData(ticker=t)
    td.prices, td.resolved_symbol = fetch_prices(t)
    if td.prices.empty:
        td.gaps.append("價格資料無法取得，此標的不做技術分析")
        return td
    if "FinMind" in td.resolved_symbol:
        td.gaps.append("Yahoo 價格無法取得，改用 FinMind 備援資料（未還原權值，除權息日附近的指標與回測可能失真）")
        td.resolved_symbol = td.ticker.yf_symbol   # news/calendar lookups still use the Yahoo symbol
    last = td.prices.index[-1].date()
    if (dt.date.today() - last).days > 5:
        td.gaps.append(f"最新價格日期為 {last}，資料可能過期")
    cal, err = fetch_calendar(td.resolved_symbol)
    td.calendar = cal
    if err:
        td.gaps.append(err)
    if with_news:
        td.news, err = fetch_news(t, td.resolved_symbol)
        if err:
            td.gaps.append(err)
    if fundamentals == "info":
        td.info, err = fetch_info(td.resolved_symbol)
        if err:
            td.gaps.append(err)
    elif fundamentals == "full":
        td.info, td.statements, g = fetch_fundamentals(td.resolved_symbol)
        if not t.sector.startswith("指數"):
            td.gaps += g
        if t.market == "tw" and not t.sector.startswith("指數"):
            td.monthly_revenue, err = fetch_tw_monthly_revenue(t.code)
            if err:
                td.gaps.append(err)
    return td
