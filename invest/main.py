"""Daily / weekly pipeline.

    python -m invest.main --market us            # daily run
    python -m invest.main --market tw --weekly   # adds fundamentals, peers, DCF
    python -m invest.main --market us --no-llm   # numbers only
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from zoneinfo import ZoneInfo

from . import factcheck
from .analysis import analyze_ticker, core_overview, horizon, rank_ideas, verdict
from .config import ROOT, Ticker, load_config
from .data import fetch_info, load_ticker
from .events import build_calendar
from .fundamentals import dcf_scenarios, peer_table, statement_trends
from .llm import LLM

log = logging.getLogger("invest")
TZ = ZoneInfo("Asia/Taipei")
REPORTS = ROOT / "reports"


def run_market(market_key: str, weekly: bool, use_llm: bool, skip_if_data_date: str | None = None) -> dict | None:
    cfg = load_config()
    m = cfg.markets[market_key]
    settings = cfg.settings
    now = dt.datetime.now(TZ)
    today = now.date()
    log.info("=== %s %s weekly=%s", m.name, today, weekly)

    fund_mode = "full" if weekly else "info"
    bench_t = m.benchmark_ticker()
    bench = load_ticker(bench_t, with_news=False, fundamentals="none")
    data = []
    for t in m.tickers:
        td = load_ticker(t, with_news=True, fundamentals=fund_mode)
        log.info("%s rows=%d news=%d gaps=%d", t.symbol, len(td.prices), len(td.news), len(td.gaps))
        data.append(td)

    newest = max((td.prices.index[-1].date().isoformat() for td in data if td.ok), default=None)
    if skip_if_data_date and newest == skip_if_data_date:
        log.info("%s: no new trading day since %s (holiday?) - skipping", market_key, newest)
        return None
    gaps = {td.ticker.symbol: td.gaps for td in data if td.gaps}
    usable = [td for td in data if td.ok]
    # data-quality gate: don't publish (or pay for AI on) a report built on broken data
    if not bench.ok or len(usable) < 0.6 * len(data):
        raise DataSourceError(f"{m.name}價格資料不足：{len(usable)}/{len(data)} 檔可用，"
                              f"大盤基準 {bench_t.symbol} {'正常' if bench.ok else '無資料'}。"
                              "可能是資料源暫時異常，本次不產生報告，請稍後手動重跑。")
    bench_px = bench.prices if bench.ok else None
    cost_cfg = settings.get("cost", {})
    min_rr = float(settings.get("min_rr", 1.5))
    per_ticker = [analyze_ticker(td, market_key, bench_px, cost_cfg) for td in usable]

    # ---------------------------------------------------------------- floating list
    screen = run_screener(market_key, m, settings, fund_mode, bench_px, cost_cfg, min_rr)
    for td, pt in screen.pop("added_data", []):
        data.append(td)
        per_ticker.append(pt)
        if td.gaps:
            gaps[td.ticker.symbol] = td.gaps
    ideas = rank_ideas(per_ticker, int(settings.get("ideas_per_market", 5)), min_rr)
    for n, i in enumerate(ideas, 1):
        i["idea_id"] = f"{n}-{i['symbol']}-{i['setup']}"
        i["check_error"] = bool(factcheck.check_ideas([i])[1])
        vcfg = settings.get("verdict", {})
        i["verdict"] = verdict(i, float(vcfg.get("min_rr", 2.0)), float(vcfg.get("min_pf", 1.2)))
        i["horizon"] = horizon(i, float(vcfg.get("min_pf", 1.2)))

    calendar = build_calendar({td.ticker.symbol: td.calendar for td in data},
                              {td.ticker.symbol: td.ticker.name for td in data}, market_key, cfg.manual_events, today,
                              skip_unknown={t.symbol for t in m.tickers if t.sector.startswith("指數")})
    bench_view = next((p for p in per_ticker if p["symbol"] == bench_t.symbol), None)
    if bench_view is None and bench.ok:
        from .analysis import scenarios
        from .indicators import compute
        tb = compute(bench.prices, market_key)
        bench_view = {"symbol": bench_t.symbol, "name": bench_t.name, "tech": tb.as_dict(),
                      "scenarios": scenarios(tb, market_key)}

    report = {
        "market": market_key, "market_name": m.name, "currency": m.currency,
        "generated_at": now.isoformat(timespec="minutes"), "date": today.isoformat(),
        "data_date": max((p["tech"]["date"] for p in per_ticker), default=None),
        "weekly": weekly, "benchmark": bench_view, "tickers": per_ticker, "ideas": ideas,
        "calendar": calendar, "gaps": gaps, "screen": screen,
        "core": core_overview(per_ticker, ideas, market_key, min_rr),
        "news": {td.ticker.symbol: td.news for td in data},
        "llm": {}, "fundamentals": {}, "peers": [], "dcf": {},
        "settings": {"model": settings.get("llm_model"), "cost": settings.get("cost", {}).get(market_key)},
    }

    # ---------------------------------------------------------------- weekly fundamentals
    if weekly:
        for td in usable:
            if td.ticker.sector.startswith("指數"):
                continue
            report["fundamentals"][td.ticker.symbol] = statement_trends(td)
            report["dcf"][td.ticker.symbol] = dcf_scenarios(td, market_key)
        info_cache = {td.ticker.symbol: td.info for td in data}
        sector_of = {t.symbol: t.sector for t in m.tickers}
        for group, syms in m.peer_groups.items():
            infos = {}
            for s in syms:
                if s not in info_cache:
                    info_cache[s], _ = fetch_info(Ticker(s, s, "", market_key).yf_symbol)
                infos[s] = info_cache[s]
            report["peers"].append(peer_table(group, infos, sector_of.get(syms[0], group)))

    # ---------------------------------------------------------------- Claude interpretation
    llm = LLM(settings.get("llm_model", "claude-sonnet-5-5"), settings.get("llm_effort", "medium")) if use_llm else None
    payloads = {}
    if llm:
        payloads["news"] = {"market": m.name, "as_of": now.isoformat(timespec="minutes"),
                            "tickers": {td.ticker.symbol: {"name": td.ticker.name,
                                                           "price": _price_brief(td), "news": td.news}
                                        for td in data}}
        report["llm"]["news"] = llm.run("news", payloads["news"])

        digest = {k: v[:600] for k, v in report["llm"]["news"].get("sections", {}).items()}
        payloads["ideas"] = {"market": m.name, "benchmark": _slim_ticker(bench_view) if bench_view else None,
                             "ideas": [_slim_idea(i, per_ticker) for i in ideas], "news_digest": digest}
        report["llm"]["ideas"] = llm.run("ideas", payloads["ideas"])

        payloads["devil"] = {"ideas": payloads["ideas"]["ideas"],
                             "analyst_view": report["llm"]["ideas"].get("sections", {}),
                             "news_digest": digest, "calendar": calendar["items"][:15]}
        report["llm"]["devil"] = llm.run("devil", payloads["devil"])

        if weekly and (report["fundamentals"] or report["peers"]):
            payloads["fundamentals"] = {"statements": report["fundamentals"], "dcf": report["dcf"],
                                        "peers": [{k: v for k, v in p.items() if k != "fields"} for p in report["peers"]]}
            report["llm"]["fundamentals"] = llm.run("fundamentals", payloads["fundamentals"])
        report["llm_usage"] = llm.usage

    # ---------------------------------------------------------------- fact check (#12)
    ok, pending, errors = factcheck.check_data(per_ticker, gaps, today)
    i_ok, i_err = factcheck.check_ideas(ideas)
    llm_checks = {}
    for task, res in report["llm"].items():
        text = res.get("overview", "") + "\n" + "\n".join(res.get("sections", {}).values())
        if text.strip():
            # an analyst may quote anything in its own input plus the report numbers
            llm_checks[task] = factcheck.check_llm_numbers(text, [payloads.get(task), ideas, bench_view])
        if res.get("error"):
            pending.append(f"AI 解讀（{task}）：{res['error']}")
    report["factcheck"] = {"verified": ok + i_ok, "pending": pending, "errors": errors + i_err, "llm": llm_checks}
    return report


def run_screener(market_key, m, settings, fund_mode, bench_px, cost_cfg, min_rr) -> dict:
    """Scan the wider universe, then fully analyse shortlisted tickers and keep the
    first N that still have an eligible idea after backtesting."""
    from . import screener
    from .analysis import _losing_history, _score

    cfg = (settings.get("screener") or {}).get(market_key) or {}
    if not cfg.get("enabled", False):
        return {"enabled": False}
    out = {"enabled": True, "added": [], "rejected": []}
    try:
        if market_key == "us":
            universe, src = screener.nasdaq100()
        else:
            universe, src = screener.tw_top_turnover(int(cfg.get("universe_size", 150)))
        out["source"] = src
        core = {t.symbol for t in m.tickers} | {t.yf_symbol for t in m.tickers}
        res = screener.scan(universe, market_key, core, min_rr)
        out.update({k: res[k] for k in ("universe", "scanned", "matched")})
    except Exception as e:  # noqa: BLE001
        log.exception("screener failed")
        out["error"] = f"篩選失敗：{e}"
        return out
    added_data = []
    for h in res["shortlist"]:
        if len(added_data) >= int(cfg.get("max_added", 5)):
            break
        t = screener.to_ticker(h, market_key)
        td = load_ticker(t, with_news=True, fundamentals=fund_mode)
        if not td.ok:
            out["rejected"].append(f"{t.symbol}：價格資料無法取得")
            continue
        if market_key == "us" and td.info:
            t.name = td.info.get("shortName") or t.name
        pt = analyze_ticker(td, market_key, bench_px, cost_cfg)
        good = [i for i in pt["ideas"] if i["rr"] >= min_rr and not _losing_history(i["backtest"])]
        if not good:
            out["rejected"].append(f"{t.symbol} {t.name}（{h['setup']}）")
            continue
        best = max(good, key=_score)          # report the idea that will actually be shown
        pt["dynamic"] = True
        for i in pt["ideas"]:
            i["dynamic"] = True
        added_data.append((td, pt))
        out["added"].append({"symbol": t.symbol, "name": t.name, "setup": best["setup_name"], "status": best["status"]})
    out["added_data"] = added_data
    return out


class DataSourceError(RuntimeError):
    pass


def _price_brief(td) -> dict:
    if not td.ok:
        return {}
    c = td.prices["Close"]
    return {"date": td.prices.index[-1].date().isoformat(), "close": round(float(c.iloc[-1]), 2),
            "chg_1d_pct": round(float(c.iloc[-1] / c.iloc[-2] - 1) * 100, 2) if len(c) > 1 else None,
            "chg_5d_pct": round(float(c.iloc[-1] / c.iloc[-6] - 1) * 100, 2) if len(c) > 5 else None}


def _slim_ticker(t: dict) -> dict:
    tech = {k: v for k, v in t["tech"].items() if k not in ("unavailable",)}
    return {"symbol": t["symbol"], "name": t["name"], "tech": tech, "scenarios": t["scenarios"]}


def _slim_idea(i: dict, per_ticker: list[dict]) -> dict:
    t = next(p for p in per_ticker if p["symbol"] == i["symbol"])
    bt = i["backtest"]
    return {"idea_id": i["idea_id"], "symbol": i["symbol"], "name": i["name"], "setup": i["setup_name"],
            "status": i["status"], "direction": i["direction"], "trigger": i["trigger"],
            "entry_zone": i["entry_zone"], "target_zone": i["target_zone"], "stop": i["stop"],
            "invalidation": i["invalidation"], "rr": i["rr"], "close": i["close"],
            "verdict": {k: i["verdict"][k] for k in ("label", "reasons")},
            "horizon": {k: i["horizon"][k] for k in ("term", "hold", "exit")},
            "tech_reasons": i["tech_reasons"], "fundamental_notes": i["fundamental_notes"],
            "technicals": _slim_ticker(t)["tech"], "scenarios": t["scenarios"],
            "backtest": {"period": bt["period"], "all": bt["all"], "in_sample": bt["in_sample"],
                         "out_of_sample": bt["out_of_sample"], "warnings": bt["warnings"],
                         "cost_rt_pct": bt["cost_rt_pct"], "buy_hold_pct": bt["buy_hold_pct"]}}


def last_data_date(market: str) -> str | None:
    files = sorted((REPORTS / market).glob("*.json"))
    for f in reversed(files):
        try:
            return json.loads(f.read_text(encoding="utf-8")).get("data_date")
        except (OSError, json.JSONDecodeError):
            continue
    return None


def save(report: dict) -> None:
    d = REPORTS / report["market"]
    d.mkdir(parents=True, exist_ok=True)
    name = report["date"] + ("-weekly" if report["weekly"] else "")
    (d / f"{name}.json").write_text(json.dumps(report, ensure_ascii=False, default=_json_default), encoding="utf-8")
    # keep 120 days of full json to bound repo size
    files = sorted(d.glob("*.json"))
    cutoff = (dt.date.fromisoformat(report["date"]) - dt.timedelta(days=120)).isoformat()
    for f in files:
        if f.name[:10] < cutoff:
            f.unlink()


def _json_default(o):
    import math

    import numpy as np
    import pandas as pd
    if isinstance(o, (pd.Timestamp, dt.date, dt.datetime)):
        return o.isoformat()
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return None if math.isnan(o) else float(o)
    return str(o)


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--market", choices=["us", "tw", "all"], default="all")
    p.add_argument("--weekly", action="store_true")
    p.add_argument("--no-llm", action="store_true")
    p.add_argument("--no-notify", action="store_true")
    p.add_argument("--force", action="store_true", help="run even if no new trading day")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    from .notify import send_telegram, summary_text
    from .report import build_site

    markets = ["us", "tw"] if args.market == "all" else [args.market]
    failed = False
    for mk in markets:
        try:
            skip = None if (args.weekly or args.force) else last_data_date(mk)
            rep = run_market(mk, args.weekly, not args.no_llm, skip_if_data_date=skip)
        except DataSourceError as e:
            log.error("%s", e)
            failed = True
            if not args.no_notify:
                send_telegram(f"⚠️ {e}")
            continue
        except Exception:  # noqa: BLE001
            log.exception("market %s failed", mk)
            failed = True
            if not args.no_notify:
                send_telegram(f"⚠️ {mk} 分析執行失敗，請查看 GitHub Actions 紀錄。")
            continue
        if rep is None:
            continue
        save(rep)
        build_site()
        if not args.no_notify:
            send_telegram(summary_text(rep, load_config().settings.get("site_url", "")))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
