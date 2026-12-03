"""Offline tests: synthetic prices, no network, no API key."""
import datetime as dt
import math

import numpy as np
import pandas as pd
import pytest

from invest import backtest, factcheck, indicators
from invest.backtest import Rule
from invest.config import Ticker, load_config


def make_prices(n=1300, seed=0, drift=0.0005, start=100.0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=n)
    close = start * np.exp(np.cumsum(rng.normal(drift, 0.018, n)))
    open_ = close * (1 + rng.normal(0, 0.004, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.008, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.008, n)))
    vol = rng.integers(1_000_000, 5_000_000, n).astype(float)
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol}, index=idx)


def test_config_loads():
    cfg = load_config()
    assert set(cfg.markets) == {"us", "tw"}
    tw = cfg.markets["tw"]
    assert tw.tickers[1].yf_symbol == "2330.TW"
    assert Ticker("6488.TWO", "x", "y", "tw").yf_symbol == "6488.TWO"


def test_indicators_no_lookahead():
    df = make_prices()
    full = indicators.rsi(df["Close"])
    part = indicators.rsi(df["Close"].iloc[:800])
    assert np.allclose(full.iloc[:800].dropna(), part.dropna())
    t = indicators.compute(df, "tw")
    assert t.rsi is not None and 0 <= t.rsi <= 100
    assert all(z["price"] < t.close for z in t.levels["supports"])
    assert all(z["price"] > t.close for z in t.levels["resistances"])


def test_short_history_marks_unavailable():
    df = make_prices(n=80)
    t = indicators.compute(df, "tw")
    assert t.ma[240] is None
    assert any("MA240" in u for u in t.unavailable)


def test_backtest_entry_next_open_and_stop_first():
    idx = pd.bdate_range("2024-01-01", periods=60)
    df = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 1e6}, index=idx)
    # bar 31 has a huge range touching both stop and target -> stop must win
    df.iloc[31, df.columns.get_loc("High")] = 200
    df.iloc[31, df.columns.get_loc("Low")] = 50
    sig = pd.Series(False, index=idx)
    sig.iloc[30] = True
    trades = backtest.simulate(df, sig, Rule("long", 1.0, 1.0, 10), cost_pct=0)
    assert len(trades) == 1
    tr = trades.iloc[0]
    assert tr["entry_date"] == idx[31] and tr["entry"] == 100.0
    assert tr["reason"] == "停損" and tr["ret_pct"] < 0


def test_backtest_metrics_and_warnings():
    df = make_prices(seed=3)
    from invest.setups import SETUPS
    s = SETUPS["breakout"]
    res = backtest.run(df, s.signal(df, "us"), s.rule, 0.1)
    assert res["all"]["trades"] == res["in_sample"]["trades"] + res["out_of_sample"]["trades"]
    if res["all"]["trades"] < 20:
        assert any("樣本不足" in w for w in res["warnings"])


def test_tw_cost():
    cfg = load_config()
    c = backtest.round_trip_cost_pct("tw", cfg.settings["cost"])
    assert math.isclose(c, 2 * 0.1425 + 0.3 + 2 * 0.1)


def test_ideas_consistent():
    from invest.analysis import analyze_ticker
    from invest.data import TickerData
    found = []
    for seed in range(12):
        td = TickerData(ticker=Ticker("T%d" % seed, "test", "半導體", "us"), prices=make_prices(seed=seed))
        found += analyze_ticker(td, "us", None, {})["ideas"]
    assert found, "expected at least one setup across 12 random series"
    ok, errors = factcheck.check_ideas(found)
    assert not errors, errors


def test_factcheck_numbers():
    payload = {"close": 123.45, "rsi": 0.5234, "revenue": 1_234_000_000}
    text = "收盤 123.45，RSI 52.3%，營收 1.23B，另有 987.65 這個數字。2026 年有 3 個問題。"
    res = factcheck.check_llm_numbers(text, payload)
    vals = [u["value"] for u in res["unverified"]]
    assert "987.65" in vals
    assert "123.45" not in vals and "52.3" not in vals


def test_dcf_formula():
    from invest.fundamentals import _dcf
    v = _dcf(100.0, 0.0, 0.1, 0.1, 0.0, 0.0, 1.0)
    # flat FCF of 10 forever at 10% -> 100
    assert abs(v - 100.0) < 0.01


def test_full_report_renders(monkeypatch, tmp_path):
    """End-to-end with synthetic data and stubbed network."""
    from invest import data as data_mod
    from invest import main as main_mod
    from invest import report as report_mod

    def fake_load(t, with_news=True, fundamentals="info"):
        td = data_mod.TickerData(ticker=t, resolved_symbol=t.yf_symbol)
        td.prices = make_prices(seed=abs(hash(t.symbol)) % 1000)
        td.news = [{"title": f"{t.name} 測試新聞", "summary": "", "published": dt.datetime.now(dt.timezone.utc).isoformat(),
                    "publisher": "測試社", "url": "https://example.com", "source": "test"}]
        td.calendar = {"Earnings Date": [(dt.date.today() + dt.timedelta(days=10)).isoformat()]}
        td.info = {"trailingPE": 25.0, "revenueGrowth": 0.12}
        return td

    monkeypatch.setattr(main_mod, "load_ticker", fake_load)
    monkeypatch.setattr(main_mod, "run_screener", lambda *a, **k: {"enabled": False})
    monkeypatch.setattr(main_mod, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(report_mod, "SITE", tmp_path / "site")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    rep = main_mod.run_market("tw", weekly=False, use_llm=False)
    assert len(rep["ideas"]) <= 5
    main_mod.save(rep)
    monkeypatch.setattr(report_mod, "ROOT", tmp_path)
    report_mod.build_site()
    page = (tmp_path / "site" / "tw" / "latest.html").read_text(encoding="utf-8")
    assert "交易情境" in page and "研究資料查核" in page
    from invest.notify import summary_text
    assert "台股" in summary_text(rep, "https://x.github.io/claude/")


def test_rank_drops_low_rr():
    from invest.analysis import rank_ideas
    bt = {"all": {"trades": 0}, "out_of_sample": {"trades": 0}}
    mk = lambda sym, rr: {"symbol": sym, "rr": rr, "status": "已觸發", "direction": "long",  # noqa: E731
                          "regime_score": 2, "backtest": bt}
    chosen = rank_ideas([{"ideas": [mk("A", 0.5), mk("B", 2.0), mk("C", 1.49)]}], 5, min_rr=1.5)
    assert [i["symbol"] for i in chosen] == ["B"]


def test_rank_one_direction_per_ticker():
    from invest.analysis import rank_ideas
    bt = {"all": {"trades": 0}, "out_of_sample": {"trades": 0}}
    mk = lambda sym, d, rr: {"symbol": sym, "rr": rr, "status": "接近觸發", "direction": d,  # noqa: E731
                             "regime_score": -2, "backtest": bt}
    chosen = rank_ideas([{"ideas": [mk("MSFT", "short", 1.7), mk("MSFT", "long", 2.7), mk("AAPL", "long", 1.9)]}], 5)
    dirs = {(i["symbol"], i["direction"]) for i in chosen}
    assert len({d for s, d in dirs if s == "MSFT"}) == 1


def test_range_setups_on_sideways_data():
    from invest.analysis import analyze_ticker
    from invest.data import TickerData
    ideas = []
    for seed in range(40):
        td = TickerData(ticker=Ticker(f"R{seed}", "t", "x", "tw"), prices=make_prices(seed=seed, drift=0.0))
        ideas += [i for i in analyze_ticker(td, "tw", None, {})["ideas"] if i["setup"].startswith("range")]
    assert {i["setup"] for i in ideas} == {"range_long", "range_short"}
    assert not factcheck.check_ideas(ideas)[1]
    assert all(i["backtest"]["all"]["trades"] > 0 for i in ideas)


def test_rank_drops_losing_backtest():
    from invest.analysis import rank_ideas
    mk = lambda sym, trades, pf: {"symbol": sym, "rr": 2.0, "status": "已觸發", "direction": "long",  # noqa: E731
                                  "regime_score": 2, "backtest": {"all": {"trades": trades, "profit_factor": pf},
                                                                  "out_of_sample": {"trades": 0}}}
    chosen = rank_ideas([{"ideas": [mk("LOSE", 30, 0.6), mk("SMALL", 8, 0.5), mk("WIN", 30, 1.4)]}], 5)
    assert {i["symbol"] for i in chosen} == {"SMALL", "WIN"}


def test_data_gate_blocks_broken_market(monkeypatch, tmp_path):
    from invest import data as data_mod
    from invest import main as main_mod

    def broken_load(t, with_news=True, fundamentals="info"):
        td = data_mod.TickerData(ticker=t, resolved_symbol=t.yf_symbol)
        if t.symbol in ("0050", "2330"):
            td.prices = make_prices(seed=1)
        return td

    monkeypatch.setattr(main_mod, "load_ticker", broken_load)
    monkeypatch.setattr(main_mod, "run_screener", lambda *a, **k: {"enabled": False})
    monkeypatch.setattr(main_mod, "REPORTS", tmp_path / "reports")
    with pytest.raises(main_mod.DataSourceError):
        main_mod.run_market("tw", weekly=False, use_llm=False)
    assert not (tmp_path / "reports").exists()


def test_empty_yahoo_falls_back_to_finmind(monkeypatch):
    from invest import data as data_mod
    monkeypatch.setattr(data_mod, "_yahoo_failures", 0)
    monkeypatch.setattr(data_mod, "_yahoo_history", lambda sym, period: pd.DataFrame())
    monkeypatch.setattr(data_mod, "_finmind_prices", lambda code: make_prices(n=300))
    df, src = data_mod.fetch_prices(Ticker("2330", "台積電", "半導體", "tw"))
    assert len(df) == 300 and "FinMind" in src


def test_screener_adds_floating_tickers(monkeypatch):
    from invest import data as data_mod
    from invest import main as main_mod
    from invest import screener

    universe = [{"symbol": f"S{i}", "name": f"Stock{i}", "sector": "浮動"} for i in range(40)]
    monkeypatch.setattr(screener, "nasdaq100", lambda: (universe, "test"))
    monkeypatch.setattr(screener, "batch_prices",
                        lambda syms, **k: {s: make_prices(n=520, seed=int(s[1:]), drift=0.0) for s in syms})

    def fake_load(t, with_news=True, fundamentals="info"):
        seed = int(t.symbol[1:]) if t.symbol[1:].isdigit() else 999
        return data_mod.TickerData(ticker=t, resolved_symbol=t.symbol, prices=make_prices(seed=seed, drift=0.0))

    monkeypatch.setattr(main_mod, "load_ticker", fake_load)
    cfg = load_config()
    settings = dict(cfg.settings, screener={"us": {"enabled": True, "max_added": 3}})
    out = main_mod.run_screener("us", cfg.markets["us"], settings, "info", None, {}, 1.5)
    assert out["universe"] == 40 and out["scanned"] == 40
    assert 0 < len(out["added"]) <= 3
    assert all(pt["dynamic"] for _, pt in out["added_data"])
    from invest.analysis import _losing_history
    for _, pt in out["added_data"]:
        assert any(i["rr"] >= 1.5 and not _losing_history(i["backtest"]) for i in pt["ideas"])


def test_verdict_rules():
    from invest.analysis import verdict
    good_bt = {"all": {"trades": 30, "profit_factor": 1.5}, "out_of_sample": {"trades": 8, "profit_factor": 1.2}}
    base = {"direction": "long", "status": "已觸發", "entry_zone": [100, 102], "target_zone": [110, 112],
            "stop": 96, "rr": 2.4, "close": 101, "regime_score": 2, "backtest": good_bt, "trigger": "突破 102"}
    assert verdict(base)["level"] == "go"
    assert verdict(dict(base, status="接近觸發"))["level"] == "wait"
    assert verdict(dict(base, close=106))["level"] == "watch"            # chasing
    assert verdict(dict(base, regime_score=-3))["level"] == "watch"      # counter-trend
    assert verdict(dict(base, rr=1.6))["level"] == "watch"
    thin = {"all": {"trades": 8, "profit_factor": 3.0}, "out_of_sample": {"trades": 2}}
    v = verdict(dict(base, backtest=thin))
    assert v["level"] == "watch" and any("樣本不足" in r for r in v["reasons"])
    short = dict(base, direction="short", entry_zone=[100, 102], target_zone=[90, 92], stop=106,
                 close=101, regime_score=-2)
    assert verdict(short)["label"] == "可考慮減碼／放空"


def test_trend_backtest_exits_on_weekly_ma():
    from invest.backtest import simulate_trend
    idx = pd.bdate_range("2020-01-01", periods=600)
    up = np.linspace(100, 200, 400)
    down = np.linspace(200, 120, 200)
    close = np.concatenate([up, down])
    df = pd.DataFrame({"Open": close, "High": close * 1.001, "Low": close * 0.999, "Close": close,
                       "Volume": 1e6}, index=idx)
    sig = pd.Series(False, index=idx)
    sig.iloc[300] = True
    tr = simulate_trend(df, sig, stop_atr=50, max_hold=500, cost_pct=0)
    assert len(tr) == 1
    t = tr.iloc[0]
    assert t["reason"] == "週線跌破均線" and t["entry_date"] == idx[301]
    assert t["exit_date"] > idx[400]  # held through the up-leg, exited after the turn


def test_horizon_rules():
    from invest.analysis import horizon
    good_mid = {"all": {"trades": 12, "profit_factor": 1.6, "avg_bars": 70}, "out_of_sample": {"trades": 3}}
    base = {"direction": "long", "stop": 96.0, "backtest": {"rule": {"max_hold": 20}},
            "mid_backtest": good_mid,
            "long_term": {"weekly_close": 120, "wma40": 100, "wma40_4w_ago": 97, "etf": False, "rev_growth": 12.0}}
    assert horizon(base)["term"] == "中長期"
    s = horizon(dict(base, long_term=dict(base["long_term"], weekly_close=95)))
    assert s["term"] == "短期" and s["hold"] == "約 1 個月"
    assert horizon(dict(base, long_term=dict(base["long_term"], rev_growth=None)))["term"] == "短期"
    assert horizon(dict(base, long_term=dict(base["long_term"], etf=True, rev_growth=None)))["term"] == "中長期"
    assert horizon(dict(base, mid_backtest={"all": {"trades": 4}}))["term"] == "短期"
    assert horizon(dict(base, direction="short"))["term"] == "短期"


def test_losing_threshold_and_core_first():
    from invest.analysis import rank_ideas
    mk = lambda sym, trades, pf, dyn=False, rr=2.0: {  # noqa: E731
        "symbol": sym, "rr": rr, "status": "已觸發", "direction": "long", "regime_score": 2, "dynamic": dyn,
        "backtest": {"all": {"trades": trades, "profit_factor": pf}, "out_of_sample": {"trades": 0}}}
    chosen = rank_ideas([{"ideas": [mk("LOSE10", 12, 0.4), mk("FLOAT", 30, 2.0, True, 3.5), mk("CORE", 25, 1.1)]}], 5)
    assert [i["symbol"] for i in chosen] == ["CORE", "FLOAT"]


def test_core_overview_explains_missing_ideas():
    from invest.analysis import core_overview
    bt_lose = {"all": {"trades": 35, "profit_factor": 0.57}, "out_of_sample": {"trades": 0}}
    pts = [
        {"symbol": "2330", "name": "台積電", "tech": {"close": 2310, "change_pct": 1.3, "ma": {20: 2212, 60: 2366}},
         "scenarios": {"r1": 2400, "s1": 2200, "lean": "盤整", "score": 2}, "ideas": []},
        {"symbol": "2891", "name": "中信金", "tech": {"close": 66.5, "change_pct": -1.8, "ma": {20: 71.8, 60: 71.1}},
         "scenarios": {"r1": 70, "s1": 64, "lean": "盤整", "score": 0},
         "ideas": [{"setup_name": "盤整區間高出（偏空）", "rr": 2.37, "backtest": bt_lose}]},
        {"symbol": "X", "name": "浮動", "dynamic": True, "tech": {}, "scenarios": {}, "ideas": []},
    ]
    rows = core_overview(pts, [], "tw", 1.5)
    assert [r["symbol"] for r in rows] == ["2330", "2891"]
    assert rows[0]["position"] == "季線下反彈" and "2,366" in rows[0]["wait"]
    assert "賠錢" in rows[1]["note"] and rows[1]["position"] == "均線下弱勢"
