"""Research data checker (prompt #12).

Two passes, results sorted into 已核實 / 待核實 / 有誤:
1. internal consistency of computed data (stale dates, impossible levels, R:R math)
2. every number Claude wrote is looked up in the JSON it was given. A number that
   cannot be found is 待核實 (not proven wrong - just not traceable).
"""
from __future__ import annotations

import datetime as dt
import json
import re

NUM_RE = re.compile(r"(?<![\w.])[-+−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])[-+−]?\d+(?:\.\d+)?")


def _numbers_in(obj) -> set[float]:
    text = json.dumps(obj, ensure_ascii=False, default=str)
    out = set()
    for m in NUM_RE.findall(text):
        try:
            out.add(float(m.replace(",", "").replace("−", "-")))
        except ValueError:
            pass
    return out


def _trivial(v: float, raw: str) -> bool:
    if abs(v) <= 20 and float(v).is_integer():
        return True                       # counts, list numbering, "3 個問題"
    if 1990 <= v <= 2100 and float(v).is_integer():
        return True                       # years
    if raw.count(".") == 0 and len(raw.lstrip("+-−")) <= 2:
        return True
    return False


def _found(v: float, pool: set[float]) -> bool:
    for p in pool:
        if p == 0:
            if abs(v) < 1e-9:
                return True
            continue
        if abs(v - p) <= max(abs(p) * 0.005, 0.011):
            return True
        # percentages written from ratios (0.523 -> 52.3) or large numbers abbreviated
        for scale in (100, 0.01, 1e-3, 1e-6, 1e-8, 1e-9, 1e-12):
            q = p * scale
            if q and abs(v - q) <= max(abs(q) * 0.01, 0.011):
                return True
    return False


def check_llm_numbers(text: str, source_payload, max_items: int = 30) -> dict:
    pool = _numbers_in(source_payload)
    # derived values that are legitimately quotable
    unverified, verified = [], 0
    for line in text.splitlines():
        for m in NUM_RE.finditer(line):
            raw = m.group(0)
            try:
                v = float(raw.replace(",", "").replace("−", "-"))
            except ValueError:
                continue
            if _trivial(v, raw):
                continue
            # skip dates like 2026-12-01 / 12/01
            ctx = line[max(0, m.start() - 1): m.end() + 1]
            if re.search(r"\d[-/]\d|\d[-/]$", ctx) or re.search(r"^[-/]\d", ctx):
                continue
            if _found(abs(v), {abs(p) for p in pool}):
                verified += 1
            else:
                unverified.append({"value": raw, "context": line.strip()[:160]})
    return {"verified_count": verified, "unverified": unverified[:max_items],
            "unverified_total": len(unverified)}


def check_ideas(ideas: list[dict]) -> tuple[list[str], list[str]]:
    ok, errors = [], []
    for i in ideas:
        tag = f"{i['symbol']} {i['setup_name']}"
        lo, hi = i["entry_zone"]
        t1, t2 = i["target_zone"]
        stop = i["stop"]
        if i["direction"] == "long":
            good = stop < lo <= hi < t1 <= t2
        else:
            good = stop > hi >= lo > t2 >= t1
        mid_e, mid_t = (lo + hi) / 2, (t1 + t2) / 2
        rr = abs(mid_t - mid_e) / abs(mid_e - stop) if mid_e != stop else None
        if not good:
            errors.append(f"{tag}：停損／進場／目標順序不合理（停損 {stop}、進場 {lo}–{hi}、目標 {t1}–{t2}）")
        elif rr is None or abs(rr - i["rr"]) > 0.02:
            errors.append(f"{tag}：風報比重算為 {rr:.2f}，與顯示的 {i['rr']} 不符")
        else:
            ok.append(f"{tag}：價位順序與風報比 {i['rr']} 重算一致")
    return ok, errors


def check_data(per_ticker: list[dict], gaps: dict[str, list[str]], today: dt.date) -> tuple[list[str], list[str], list[str]]:
    ok, pending, errors = [], [], []
    dates = {t["symbol"]: t["tech"]["date"] for t in per_ticker}
    if dates:
        latest = max(dates.values())
        for s, d in dates.items():
            if d < latest:
                pending.append(f"{s} 最新價格日 {d} 落後其他標的（{latest}），可能停牌或資料延遲")
        age = (today - dt.date.fromisoformat(latest)).days
        (ok if age <= 4 else errors).append(f"價格資料最新日期 {latest}（距今 {age} 天）")
    for t in per_ticker:
        un = t["tech"].get("unavailable") or []
        if un:
            pending.append(f"{t['symbol']} 無法計算：{'、'.join(un)}")
        c = t["tech"]["close"]
        lv = t["tech"]["levels"]
        if any(z["price"] >= c for z in lv.get("supports", [])) or any(z["price"] <= c for z in lv.get("resistances", [])):
            errors.append(f"{t['symbol']} 支撐／壓力與收盤價相對位置錯誤")
    for s, g in gaps.items():
        for x in g:
            pending.append(f"{s}：{x}")
    return ok, pending, errors
