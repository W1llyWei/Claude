"""Load watchlist / settings."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "watchlist.yaml"


@dataclass
class Ticker:
    symbol: str          # as written by the user, e.g. "2330", "NVDA", "6488.TWO"
    name: str
    sector: str
    market: str          # "us" | "tw"

    @property
    def yf_symbol(self) -> str:
        """Symbol understood by Yahoo Finance."""
        if self.market == "tw" and "." not in self.symbol:
            return f"{self.symbol}.TW"
        return self.symbol

    @property
    def code(self) -> str:
        """Bare code without exchange suffix."""
        return self.symbol.split(".")[0]


@dataclass
class Market:
    key: str
    name: str
    currency: str
    benchmark: str
    tickers: list[Ticker]
    peer_groups: dict[str, list[str]] = field(default_factory=dict)

    def benchmark_ticker(self) -> Ticker:
        for t in self.tickers:
            if t.symbol == self.benchmark:
                return t
        return Ticker(self.benchmark, self.benchmark, "指數ETF", self.key)


@dataclass
class Config:
    settings: dict
    markets: dict[str, Market]
    manual_events: list[dict]


def load_config(path: Path = CONFIG_PATH) -> Config:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    markets = {}
    for key, m in raw["markets"].items():
        tickers = [
            Ticker(str(t["symbol"]), str(t.get("name", t["symbol"])), str(t.get("sector", "未分類")), key)
            for t in m["tickers"]
        ]
        markets[key] = Market(
            key=key,
            name=m.get("name", key),
            currency=m.get("currency", ""),
            benchmark=str(m.get("benchmark", tickers[0].symbol)),
            tickers=tickers,
            peer_groups={g: [str(s) for s in syms] for g, syms in (m.get("peer_groups") or {}).items()},
        )
    return Config(
        settings=raw.get("settings", {}),
        markets=markets,
        manual_events=raw.get("manual_events") or [],
    )
