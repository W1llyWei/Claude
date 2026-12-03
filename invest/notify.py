"""Telegram push (mobile summary)."""
from __future__ import annotations

import html
import logging
import os

import requests

log = logging.getLogger(__name__)
LIMIT = 4000


def send_telegram(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        log.info("Telegram not configured; skipping push")
        return False
    chunks, buf = [], ""
    for line in text.split("\n"):
        if len(buf) + len(line) + 1 > LIMIT:
            chunks.append(buf)
            buf = ""
        buf += line + "\n"
    if buf.strip():
        chunks.append(buf)
    ok = True
    for c in chunks:
        try:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                              json={"chat_id": chat, "text": c, "parse_mode": "HTML",
                                    "disable_web_page_preview": True}, timeout=20)
            if not r.ok:
                log.warning("Telegram error %s: %s", r.status_code, r.text[:200])
                ok = False
        except requests.RequestException as e:
            log.warning("Telegram request failed: %s", e)
            ok = False
    return ok


def _f(v, nd=2):
    return "—" if v is None else f"{v:,.{nd}f}"


def summary_text(rep: dict, site_url: str) -> str:
    e = html.escape
    flag = "🇺🇸" if rep["market"] == "us" else "🇹🇼"
    lines = [f"{flag} <b>{e(rep['market_name'])}{'週報' if rep['weekly'] else '每日研究'}</b> {rep['date']}",
             f"資料日期：{rep.get('data_date') or '—'}"]
    b = rep.get("benchmark")
    if b:
        t = b["tech"]
        lines.append(f"大盤 {e(b['symbol'])} 收 {_f(t['close'])}（{_f(t['change_pct'])}%）"
                     f"｜技術面分數 {b['scenarios']['score']:+d} → {b['scenarios']['lean']}")
    lines.append("")
    if rep["ideas"]:
        lines.append(f"🎯 <b>{len(rep['ideas'])} 個研究情境</b>")
        lines.append("<i>✅可考慮 ⏳等待觸發 👀觀望：依固定規則判斷，不知道你的資金與持股</i>")
        for n, i in enumerate(rep["ideas"], 1):
            bt = i["backtest"]["all"]
            arrow = "📈" if i["direction"] == "long" else "📉"
            tag = "🆕" if i.get("dynamic") else ""
            v = i.get("verdict") or {}
            icon = {"go": "✅", "wait": "⏳", "watch": "👀"}.get(v.get("level"), "")
            head = f"{n}. {arrow}{tag} <b>{e(i['symbol'])} {e(i['name'])}</b>｜{e(i['setup_name'])}【{i['status']}】"
            if v:
                head += f"\n   {icon} <b>{e(v['label'])}</b>：{e('；'.join(v['reasons'][:3]))}"
            hz = i.get("horizon")
            if hz:
                head += f"\n   ⏱ <b>{e(hz['term'])}（{e(hz['hold'])}）</b>：{e(hz['exit'])}"
            risk = f"（距離 {v['risk_pct']}%）" if v else ""
            lines.append(
                head + "\n"
                f"   進場 {_f(i['entry_zone'][0])}–{_f(i['entry_zone'][1])}｜目標 {_f(i['target_zone'][0])}–{_f(i['target_zone'][1])}"
                f"｜停損 {_f(i['stop'])}{risk}｜風報比 {i['rr']}\n"
                f"   回測 {bt.get('trades', 0)} 筆"
                + (f"、勝率 {bt['win_rate']}%" if bt.get("trades") else "")
                + ("（樣本不足）" if bt.get("trades", 0) < 20 else ""))
    else:
        lines.append("🎯 今日沒有符合條件的情境")
    core = rep.get("core") or []
    if core:
        lines.append("")
        lines.append("📋 <b>核心清單一覽</b>")
        for c in core:
            chg = f"（{c['change_pct']:+.2f}%）" if isinstance(c.get("change_pct"), (int, float)) else ""
            lines.append(f"• <b>{e(c['symbol'])} {e(c['name'])}</b> {_f(c['close'])}{chg}｜{e(c['position'])}\n"
                         f"   {e(c['note'])}｜等：{e(c['wait'])}")
    sc = rep.get("screen") or {}
    if sc.get("enabled"):
        lines.append("")
        if sc.get("error"):
            lines.append(f"🔍 浮動名單：{e(sc['error'])}")
        else:
            added = "、".join(f"{a['symbol']} {a['name']}" for a in sc.get("added", [])) or "今天無"
            lines.append(f"🔍 浮動名單（掃描 {sc.get('scanned', 0)}/{sc.get('universe', 0)} 檔）：{e(added)}")
    items = rep["calendar"]["items"][:6]
    if items:
        lines.append("")
        lines.append("📅 <b>近期事件</b>")
        for it in items:
            lines.append(f"• {it['date']} {e(it['name'])} {e(it['event'])}（{it['status']}）")
    ov = (rep.get("llm", {}).get("news") or {}).get("overview")
    if ov:
        lines.append("")
        lines.append("📰 <b>新聞重點</b>")
        lines.append(e(ov[:700]))
    fc = rep.get("factcheck", {})
    unv = sum(v.get("unverified_total", 0) for v in fc.get("llm", {}).values())
    lines.append("")
    lines.append(f"🔎 查核：有誤 {len(fc.get('errors', []))}｜待核實 {len(fc.get('pending', [])) + unv}")
    if site_url:
        page = f"{site_url.rstrip('/')}/{rep['market']}/{rep['date']}{'-weekly' if rep['weekly'] else ''}.html"
        lines.append(f'🔗 <a href="{e(page)}">完整報告</a>')
    lines.append("<i>研究用途，不構成投資建議。</i>")
    return "\n".join(lines)
