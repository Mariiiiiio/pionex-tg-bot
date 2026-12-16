"""產生儀表板靜態稿的假資料（src/web/mock-full.json、mock-empty.json），走真的 view()，數字都是編的。

mock-full 是最壞情境：10 種判定全部出現、13 列、很長的合約名稱、Pionex 讀取逾時。

    .venv/bin/python -m scripts.dashboard_mock
"""
from __future__ import annotations

import json
from pathlib import Path

from src.dashboard import view

OUT = Path("src/web")
NOW = "2026-12-15T11:42:00"


def sig(n, t, typ, plan, sym, side, stop, **kw):
    s = {"type": typ, "id": f"{typ}:{sym}:{plan}", "plan_id": plan, "sym": f"{sym}_USDT_PERP", "side": side, "stop": stop,
         "strategy": "breakout", **kw}
    if typ == "plan.opened":
        s.setdefault("order", {"type": "market", "px": 2.0})
    return {"id": n, "t": f"2026-12-15T{t}:00", "sig": s}


def rec(sym, side, live=True, trigger=None):
    return {"sym": f"{sym}_USDT_PERP", "side": side, "size": 0.01, "trigger": trigger, "live": live}


def pos(sym, side, size, mark, pnl):
    return {"symbol": f"{sym}_USDT_PERP", "positionSide": side, "netSize": str(size), "markPrice": str(mark),
            "unrealizedPnL": str(pnl)}


EVENTS = [
    sig(1, "10:41", "plan.opened", "eth", "ETH", "long", 3480),
    sig(2, "10:44", "plan.opened", "xrp", "XRP", "long", 2.31),
    sig(3, "10:52", "plan.opened", "sol", "SOL", "short", 214.5),
    sig(4, "10:58", "plan.opened", "doge", "DOGE", "long", 0.372),
    sig(5, "11:03", "plan.opened", "btc", "BTC", "long", 96200),
    sig(6, "11:06", "plan.opened", "bonk", "1000BONK", "long", 0.0214),
    sig(7, "11:10", "plan.opened", "zec", "ZEC", "long", 612),
    sig(8, "11:14", "plan.opened", "tslax", "TSLAX", "short", 431, order={"type": "limit", "px": 410.5}),
    sig(9, "11:20", "plan.opened", "bnb", "BNB", "short", 742),
    sig(10, "11:24", "plan.opened", "link", "LINK", "long", 21.8),
    sig(11, "11:27", "plan.opened", "avax", "AVAX", "short", 41.2),
    sig(12, "11:38", "plan.closed", "doge", "DOGE", "long", 0.372, px=0.41, why="target", ret=0.062),
    sig(13, "11:40", "plan.opened", "ada", "ADA", "long", 0.88),
]
UNSEEN = {"plan.opened:ZEC:zec", "plan.opened:1000BONK:bonk"}
STATE = {"cursor": 13, "done": [e["sig"]["id"] for e in EVENTS if e["sig"]["id"] not in UNSEEN], "open": {
    "eth": rec("ETH", "long", trigger="t-eth"), "xrp": rec("XRP", "long", trigger="t-xrp"),
    "sol": rec("SOL", "short", trigger="t-sol"), "doge": rec("DOGE", "long", trigger="t-doge"),
    "btc": rec("BTC", "long", live=False), "bnb": rec("BNB", "short", trigger="t-bnb"),
    "link": rec("LINK", "long", trigger="t-link"), "avax": rec("AVAX", "short", trigger="t-avax"),
}}
POSITIONS = [
    pos("SOL", "SHORT", -0.05, 208.4, -1.84), pos("DOGE", "LONG", 25, 0.405, 0.82), pos("NVDAX", "SHORT", -0.1, 178.2, -0.21),
    pos("BNB", "SHORT", -0.013, 731.0, 0.73), pos("LINK", "LONG", 0.45, 22.9, 0.27), pos("AVAX", "SHORT", -0.25, 39.6, 0.41),
]
TRIGGERS = [{"triggerId": "t-eth", "state": "TRIGGERED"}, {"triggerId": "t-xrp", "state": "SUBMITTED"},
            {"triggerId": "t-sol", "state": "CANCELED"}, {"triggerId": "t-doge", "state": "SUBMITTED"},
            {"triggerId": "t-bnb", "state": "SUBMITTED"}, {"triggerId": "t-link", "state": "SUBMITTED"},
            {"triggerId": "t-avax", "state": "WAITING"}]
GRIDS = [
    {"base": "TSMX.PERP", "buOrderType": "futures_grid", "buOrderData": {
        "trend": "long", "leverage": "5", "bottom": "180", "top": "240", "quoteInvestment": "20", "gridProfit": "3.41",
        "position": "0.42", "positionOpenPrice": "214.37", "estimateLiquidationPriceDown": "163.2", "marginBalance": "23.85",
        "extraMargin": "4", "row": 60, "gridType": "arithmetic", "gridProfit24h": "0.31", "trx24h": 14,
        "fundingFeePayment": "-0.42", "stopProfitEnabled": True, "profitStop": "260", "stopLossEnabled": False},
     "createTime": 1795251705486},
    {"base": "1000BONK.PERP", "buOrderType": "futures_grid", "buOrderData": {
        "trend": "short", "leverage": "10", "bottom": "0.018", "top": "0.026", "quoteInvestment": "30",
        "gridProfit": "-1.27", "position": "12000", "positionOpenPrice": "0.0213", "estimateLiquidationPriceUp": "0.0241",
        "marginBalance": "18.4", "extraMargin": "0", "row": 120, "gridType": "geometric", "gridProfit24h": "-0.08",
        "trx24h": 3, "fundingFeePayment": "0.11"}, "createTime": 1797000000000},
    {"base": "BTC", "buOrderType": "spot_grid", "buOrderData": {
        "bottom": "88000", "top": "104000", "quoteInvestment": "50", "gridProfit": "-0.37"}},
]
PRICES = {"TSMX": 221.8, "1000BONK": 0.02265}
OK = {"at": NOW, "error": None}


def main() -> None:
    full = view(EVENTS, STATE, POSITIONS, TRIGGERS, GRIDS, mode="dry", max_open=3, updated=NOW, prices=PRICES, sources={
        "ora": OK, "bot": OK, "pionex": {"at": "2026-12-15T11:37:00", "error": "逾時 10 秒，顯示的是上一次的資料"}})
    empty = view([], {"cursor": 0, "done": [], "open": {}}, [], [], GRIDS[:1], mode="dry", max_open=3, updated=NOW, prices=PRICES,
                 sources={"ora": OK, "bot": OK, "pionex": OK})
    for name, data in (("mock-full", full), ("mock-empty", empty)):
        (OUT / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(*(f"{r['level']:5} {r['verdict']:11} {r['sym']} {r['side']}" for r in full["rows"]), sep="\n")
    print(full["summary"])


if __name__ == "__main__":
    main()
