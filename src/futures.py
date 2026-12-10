"""合約網格：帳戶快照、訊號、寫入登錄項目。"""
from __future__ import annotations

import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from src import audit
from src.pionex.client import PionexClient
from src.risk import AccountSnapshot

CREATE = "futures_grid_create"
INFLIGHT_WINDOW_S = 15 * 60
_INVEST_FIELDS = ("quoteInvestment", "initQuoteInvestment", "usdtInvestment")
# setLeverage 不採用：實測一個機器人 leverage=10、setLeverage=50，
# 而實際持倉與 10 倍的上限相符，用 50 倍會高估 5 倍
_LEVERAGE_FIELDS = ("leverage",)


def _max_decimal(d: dict[str, Any], keys: tuple[str, ...]) -> Decimal | None:
    vals = []
    for k in keys:
        try:
            vals.append(Decimal(str(d[k])))
        except (KeyError, InvalidOperation, TypeError):
            continue
    return max(vals) if vals else None


def grid_notional(bot: dict[str, Any]) -> Decimal | None:
    """最壞情況的名目金額：投資額 × 槓桿，各取所有欄位中最大的值。"""
    d = bot.get("buOrderData") or {}
    invest, lev = _max_decimal(d, _INVEST_FIELDS), _max_decimal(d, _LEVERAGE_FIELDS)
    return None if invest is None or lev is None else invest * lev


def create_notional(params: dict[str, Any]) -> Decimal:
    return Decimal(str(params["quote_investment"])) * Decimal(str(params["leverage"]))


def inflight_notional(running_ids: set[str], path: Path = audit.AUDIT_PATH, now: float | None = None) -> Decimal:
    """剛送出、Pionex 清單上還看不到的開倉。結果未知的也算進去。"""
    now = now or time.time()
    rows = audit.read(path)
    executing = {r["id"]: r for r in rows if r.get("event") == "executing" and r.get("action") == CREATE}
    total = Decimal(0)
    for r in rows:
        if r.get("event") != "result" or r.get("id") not in executing or now - r["ts"] > INFLIGHT_WINDOW_S:
            continue
        if r.get("status") == "error":
            continue
        bu_id = (r.get("response") or {}).get("buOrderId")
        if bu_id not in running_ids:
            total += create_notional(executing[r["id"]]["params"])
    return total


async def build_snapshot(client: PionexClient, external_key_ids: frozenset[str],
                         audit_path: Path = audit.AUDIT_PATH) -> tuple[AccountSnapshot, list[dict[str, Any]]]:
    """回傳 (快照, 運行中的合約網格)。任何資料取不到或看不懂，快照都標記為不完整。"""
    try:
        wallet = await client.get_wallet_balances_full()
        total = Decimal(str(wallet["totalInUsdt"]))
        bots = await client.list_bot_orders("futures_grid")
    except Exception:
        return AccountSnapshot(Decimal(0), Decimal(0), complete=False), []

    complete, notional = True, Decimal(0)
    for bot in bots:
        if bot.get("keyId") in external_key_ids:
            continue
        n = grid_notional(bot)
        if n is None:
            complete = False
        else:
            notional += n
    notional += inflight_notional({b.get("buOrderId") for b in bots}, audit_path)
    return AccountSnapshot(total, notional, complete), bots
