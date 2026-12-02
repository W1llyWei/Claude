"""Trade journal statistics (prompt #6) - LOCAL ONLY. Input in private/ (git-ignored).

    python -m invest.journal private/trades.csv

CSV columns (one row per closed trade):
    entry_date,exit_date,symbol,side,qty,entry_price,exit_price,fees,planned_stop,reason,followed_plan
side = long|short ; planned_stop / followed_plan (yes|no) optional.

Prints only what the records prove; behavioural interpretation is left to the
analyst and must be labelled as inference.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

MIN_SAMPLE = 20


def load(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    df["entry_date"] = pd.to_datetime(df["entry_date"])
    df["exit_date"] = pd.to_datetime(df["exit_date"])
    d = df["side"].str.lower().map({"long": 1, "short": -1}).fillna(1)
    gross = d * (df["exit_price"] - df["entry_price"]) * df["qty"]
    df["pnl"] = gross - df.get("fees", 0).fillna(0)
    df["ret_pct"] = d * (df["exit_price"] / df["entry_price"] - 1) * 100
    df["days"] = (df["exit_date"] - df["entry_date"]).dt.days
    if "planned_stop" in df:
        risk = (df["entry_price"] - df["planned_stop"]).abs() * df["qty"]
        df["r_multiple"] = df["pnl"] / risk.where(risk > 0)
    return df.sort_values("exit_date").reset_index(drop=True)


def stats(df: pd.DataFrame) -> list[str]:
    win, loss = df[df["pnl"] > 0], df[df["pnl"] <= 0]
    out = [f"交易筆數 {len(df)}（{df['exit_date'].min().date()} ~ {df['exit_date'].max().date()}）"]
    if len(df) < MIN_SAMPLE:
        out.append(f"⚠️ 樣本只有 {len(df)} 筆（< {MIN_SAMPLE}），以下統計只能當線索，不能當結論")
    out.append(f"勝率 {len(win) / len(df) * 100:.1f}%｜總損益 {df['pnl'].sum():,.0f}")
    if len(win) and len(loss):
        aw, al = win["pnl"].mean(), -loss["pnl"].mean()
        out.append(f"平均獲利 {aw:,.0f}｜平均虧損 {al:,.0f}｜賺賠比 {aw / al:.2f}｜獲利因子 {win['pnl'].sum() / -loss['pnl'].sum():.2f}")
        out.append(f"持有天數中位數：獲利單 {win['days'].median():.0f} 天、虧損單 {loss['days'].median():.0f} 天")
    streak = mx = 0
    for p in df["pnl"]:
        streak = streak + 1 if p <= 0 else 0
        mx = max(mx, streak)
    out.append(f"最長連續虧損 {mx} 筆")
    big = loss.nsmallest(3, "pnl")[["exit_date", "symbol", "pnl", "ret_pct", "reason"]]
    if len(big):
        out.append(f"最大 {len(big)} 筆虧損：" + "；".join(f"{r.exit_date.date()} {r.symbol} {r.pnl:,.0f}（{r.ret_pct:+.1f}%）理由：{r.reason}" for r in big.itertuples()))
    if "r_multiple" in df and df["r_multiple"].notna().any():
        over = df[df["r_multiple"] < -1.2]
        out.append(f"虧損超過原定停損 1.2R 的交易：{len(over)} 筆" + (f"（{', '.join(over['symbol'].astype(str))}）" if len(over) else ""))
    if "followed_plan" in df:
        fp = df["followed_plan"].astype(str).str.lower().isin(["yes", "y", "true", "1", "是"])
        for flag, lbl in ((True, "有遵守計畫"), (False, "未遵守計畫")):
            sub = df[fp == flag]
            if len(sub):
                out.append(f"{lbl}：{len(sub)} 筆，勝率 {(sub['pnl'] > 0).mean() * 100:.0f}%，平均損益 {sub['pnl'].mean():,.0f}")
    if "reason" in df:
        g = df.groupby("reason")["pnl"].agg(["count", "sum", "mean"]).sort_values("count", ascending=False).head(8)
        out.append("依進場理由：" + "；".join(f"{k}（{int(r['count'])} 筆，合計 {r['sum']:,.0f}）" for k, r in g.iterrows()))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path", type=Path)
    df = load(ap.parse_args().path)
    print("# 交易日誌統計（紀錄能證明的事實）\n")
    for line in stats(df):
        print("- " + line)
