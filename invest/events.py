"""Event tracking & research calendar (prompt #11)."""
from __future__ import annotations

import datetime as dt

LABELS = {
    "Earnings Date": ("財報發布", "Yahoo Finance 預估／公告日期，請以公司投資人關係網站確認"),
    "Ex-Dividend Date": ("除息日", "Yahoo Finance"),
    "Dividend Date": ("股利發放日", "Yahoo Finance"),
}

HYPOTHESES = {
    "財報發布": ("營收與毛利率是否延續近幾季趨勢；管理層指引是否變動",
               "事件前：更新近 4 季營收、毛利率、市場預期（如有）；事件後：比對實際數字、指引、隔日成交量與跳空幅度"),
    "除息日": ("殖利率與填息能力；除息造成的價格缺口不代表基本面變化",
             "事件前：確認股利金額與殖利率；事件後：觀察填息天數，技術指標需留意除息缺口失真"),
    "股利發放日": ("現金流入帳，通常不影響股價", "確認入帳金額"),
}

OFFICIAL_SOURCES = {
    "us": "公司 IR 網站 / SEC EDGAR（sec.gov）",
    "tw": "公開資訊觀測站（mops.twse.com.tw）法說會與重大訊息",
}


def build_calendar(per_ticker_calendars: dict[str, dict], names: dict[str, str], market: str,
                   manual: list[dict], today: dt.date, horizon_days: int = 45,
                   skip_unknown: set[str] | None = None) -> dict:
    end = today + dt.timedelta(days=horizon_days)
    items, unknown = [], []
    for sym, cal in per_ticker_calendars.items():
        has_earn = False
        for key, dates in (cal or {}).items():
            label, src = LABELS.get(key, (key, "Yahoo Finance"))
            for d in dates:
                day = dt.date.fromisoformat(d)
                if key == "Earnings Date":
                    has_earn = True
                if today - dt.timedelta(days=1) <= day <= end:
                    hyp, upd = HYPOTHESES.get(label, ("", ""))
                    items.append({"date": d, "symbol": sym, "name": names.get(sym, sym), "event": label,
                                  "source": src, "status": "待確認" if key == "Earnings Date" else "已公布",
                                  "hypothesis": hyp, "update": upd})
        if not has_earn and sym not in (skip_unknown or set()):
            unknown.append(sym)
    for ev in manual:
        if ev.get("market", market) != market:
            continue
        d = str(ev["date"])
        day = dt.date.fromisoformat(d)
        if today - dt.timedelta(days=1) <= day <= end:
            items.append({"date": d, "symbol": ev.get("symbol", "—"), "name": ev.get("symbol", "市場"),
                          "event": ev["title"], "source": ev.get("source", "使用者手動輸入"), "status": "已確認（手動）",
                          "hypothesis": ev.get("hypothesis", ""), "update": ev.get("update", "")})
    items.sort(key=lambda x: x["date"])
    return {
        "items": items,
        "unknown": unknown,
        "official_source": OFFICIAL_SOURCES[market],
        "weekly_checklist": {
            "事實更新（可查證）": [
                "本週已公布的財報／月營收數字與上期比較",
                "公司公告：法說會日期、股利、增資、庫藏股",
                "觀察清單價格是否觸發情境中的觸發或失效條件",
                "主要總經數據公布值（與前值比較）",
            ],
            "市場猜測（未證實，僅作參考）": [
                "分析師預估與目標價變動",
                "媒體引述的「供應鏈消息」或傳聞",
                "對事件結果的市場預期（不視為事實）",
            ],
        },
        "note": "事件不必然為利多或利空；本系統不預測事件後的價格反應。",
    }
