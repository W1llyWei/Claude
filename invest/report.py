"""Static site builder (GitHub Pages). Reads reports/*/*.json → site/."""
from __future__ import annotations

import html
import json
import math
import re
import shutil

import markdown as md
from jinja2 import Environment, FileSystemLoader, Undefined, select_autoescape

from .backtest import fmt_pf
from .config import ROOT

SITE = ROOT / "site"
TEMPLATES = ROOT / "templates"


# ---------------------------------------------------------------- filters
def _missing(v):
    return v is None or isinstance(v, Undefined) or (isinstance(v, float) and math.isnan(v))


def f_num(v, nd=2):
    if _missing(v):
        return "—"
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    if isinstance(v, float) and math.isinf(v):
        return "∞"
    return f"{v:,.{nd}f}"


def f_pct(v, nd=1, ratio=False, sign=False):
    if _missing(v):
        return "—"
    v = v * 100 if ratio else v
    return f"{v:+.{nd}f}%" if sign else f"{v:.{nd}f}%"


def f_big(v, currency=""):
    if _missing(v):
        return "—"
    a = abs(v)
    if currency == "TWD":
        if a >= 1e8:
            return f"{v / 1e8:,.1f} 億"
        return f"{v / 1e4:,.0f} 萬"
    for div, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if a >= div:
            return f"{v / div:,.2f}{unit}"
    return f"{v:,.0f}"


def f_md(text):
    if not text:
        return ""
    safe = (text or "").replace("&", "&amp;").replace("<", "&lt;")
    out = md.markdown(safe, extensions=["tables", "sane_lists"])
    out = re.sub(r"【(已知事實|假設|待驗證)】", lambda m: f'<span class="tag tag-{m.group(1)}">{m.group(1)}</span>', out)
    return out


def f_pf(v):
    return fmt_pf(v)


# ---------------------------------------------------------------- chart
def price_chart(t: dict, prices: list[list] | None) -> str:
    """Inline SVG: close + two moving averages + nearest support/resistance.
    `prices` = [[date, close, ma_a, ma_b], ...] (last ~120 bars)."""
    if not prices:
        return ""
    W, H, P = 360, 180, 30
    vals = [v for row in prices for v in row[1:] if v is not None]
    lv = t["tech"]["levels"]
    s1 = lv["supports"][0]["price"] if lv.get("supports") else None
    r1 = lv["resistances"][0]["price"] if lv.get("resistances") else None
    vals += [x for x in (s1, r1) if x is not None]
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.06 or 1
    lo, hi = lo - pad, hi + pad
    n = len(prices)
    X = lambda i: P + i * (W - P - 8) / max(n - 1, 1)  # noqa: E731
    Y = lambda v: 8 + (hi - v) * (H - 30) / (hi - lo)  # noqa: E731

    def path(col):
        pts, cmd = [], "M"
        for i, row in enumerate(prices):
            if row[col] is None:
                cmd = "M"
                continue
            pts.append(f"{cmd}{X(i):.1f},{Y(row[col]):.1f}")
            cmd = "L"
        return " ".join(pts)

    grid = []
    for k in range(4):
        v = lo + (hi - lo) * (k + 0.5) / 4
        grid.append(f'<line x1="{P}" x2="{W - 8}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" class="grid"/>'
                    f'<text x="{P - 4}" y="{Y(v) + 3:.1f}" class="axis" text-anchor="end">{v:,.0f}</text>')
    levels = []
    for v, name, dy in ((s1, "支撐", 11), (r1, "壓力", -4)):   # support label below, resistance above
        if v is not None:
            levels.append(f'<line x1="{P}" x2="{W - 8}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" class="lvl"/>'
                          f'<text x="{P + 4}" y="{Y(v) + dy:.1f}" class="lvl-t">{name} {v:,.2f}</text>')
    labels = (f'<text x="{P}" y="{H - 6}" class="axis">{prices[0][0]}</text>'
              f'<text x="{W - 8}" y="{H - 6}" class="axis" text-anchor="end">{prices[-1][0]}</text>')
    data = html.escape(json.dumps(prices, separators=(",", ":")))
    return (f'<figure class="chart"><svg viewBox="0 0 {W} {H}" role="img" aria-label="{html.escape(t["symbol"])} 近 {n} 日收盤與均線" '
            f'data-series="{data}" data-lo="{lo}" data-hi="{hi}" data-p="{P}" data-w="{W}" data-h="{H}">'
            + "".join(grid) + "".join(levels)
            + f'<path d="{path(3)}" class="s3"/><path d="{path(2)}" class="s2"/><path d="{path(1)}" class="s1"/>'
            + labels + f'<line class="xhair" y1="8" y2="{H - 22}" x1="-10" x2="-10"/><circle class="dot" r="4" cx="-10" cy="-10"/>'
            + '<rect class="hit" x="0" y="0" width="100%" height="100%"/></svg><div class="tip" hidden></div></figure>')


# ---------------------------------------------------------------- build
def _env():
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    env.filters.update(num=f_num, pct=f_pct, big=f_big, md=f_md, pf=f_pf)
    env.globals["chart"] = price_chart
    return env


def build_site() -> None:
    env = _env()
    if SITE.exists():
        shutil.rmtree(SITE)
    SITE.mkdir(parents=True)
    shutil.copy(TEMPLATES / "style.css", SITE / "style.css")
    shutil.copy(TEMPLATES / "chart.js", SITE / "chart.js")
    index = {}
    for mk in ("us", "tw"):
        files = sorted((ROOT / "reports" / mk).glob("*.json"), reverse=True)
        (SITE / mk).mkdir(parents=True, exist_ok=True)
        index[mk] = []
        for f in files:
            rep = json.loads(f.read_text(encoding="utf-8"))
            page = env.get_template("report.html").render(r=rep, root="../", nav=mk)
            (SITE / mk / f"{f.stem}.html").write_text(page, encoding="utf-8")
            index[mk].append({"name": f.stem, "date": rep["date"], "weekly": rep["weekly"],
                              "ideas": len(rep["ideas"]), "rep": rep if not index[mk] else None})
        if files:
            shutil.copy(SITE / mk / f"{files[0].stem}.html", SITE / mk / "latest.html")
    (SITE / "index.html").write_text(env.get_template("index.html").render(idx=index, root="", nav=""), encoding="utf-8")
    (SITE / ".nojekyll").write_text("")
