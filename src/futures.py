"""合約網格：帳戶快照、訊號、寫入登錄項目。"""
from __future__ import annotations

import time
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src import audit
from src.pionex.client import PionexClient
from src.risk import AccountSnapshot, Allowed, Decision, Exposure, Rejected, RiskLimits, Trend, evaluate
from src.writes import Params, WriteSpec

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


# ---- 訊號 ----

class Signal(BaseModel):
    """外部訊號。開倉的方向與槓桿上限只能來自這裡，Claude 不能自己決定。"""

    model_config = ConfigDict(extra="forbid")

    signal_id: str = Field(min_length=1, max_length=64)
    symbol: str
    trend: Trend
    leverage: int = Field(ge=1, le=10)  # 超過 10 直接拒收，不幫忙調低
    expires_at: float
    top: Decimal | None = None
    bottom: Decimal | None = None
    grid_count: int | None = None
    invest_quote: Decimal | None = None
    note: str | None = Field(default=None, max_length=500)

    @field_validator("symbol")
    @classmethod
    def base_only(cls, v: str) -> str:
        return v.upper().removesuffix(".PERP").removesuffix("_USDT_PERP").removesuffix("_USDT")


def record_signal(sig: Signal, path: Path = audit.AUDIT_PATH) -> None:
    audit.append({"event": "signal", "signal": sig.model_dump(mode="json")}, path)


def find_signal(signal_id: str, path: Path = audit.AUDIT_PATH) -> tuple[Signal | None, bool]:
    """回傳 (訊號, 是否已經用它開過倉)。結果未知的開倉也算用過。"""
    rows = audit.read(path)
    sig = next((Signal(**r["signal"]) for r in reversed(rows)
                if r.get("event") == "signal" and r["signal"]["signal_id"] == signal_id), None)
    executing = {r["id"] for r in rows if r.get("event") == "executing" and r.get("action") == CREATE
                 and r["params"].get("signal_id") == signal_id}
    used = any(r.get("event") == "result" and r.get("id") in executing and r.get("status") != "error"
               for r in rows) or bool(executing - {r.get("id") for r in rows if r.get("event") == "result"})
    return sig, used


# ---- 寫入登錄項目 ----

def _dec(v: Any) -> Decimal | None:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, TypeError):
        return None
    return d if d.is_finite() else None


def _check_ok(resp: dict[str, Any]) -> list[str]:
    return [] if resp.get("checkResult", True) else [f"Pionex 檢查未通過：{resp.get('reason') or '未說明原因'}"]


def futures_write_specs(p: PionexClient, limits: RiskLimits, external_key_ids: frozenset[str],
                        audit_path: Path = audit.AUDIT_PATH) -> dict[str, WriteSpec]:

    async def bot_info(bu_order_id: str) -> tuple[str, str, Decimal]:
        o = await p.get_futures_grid_order(bu_order_id)
        return o["base"], o["buOrderData"]["trend"], Decimal(str(o["buOrderData"]["leverage"]))

    async def judge(exposure: Exposure, extra: list[str]) -> Decision:
        snapshot, _ = await build_snapshot(p, external_key_ids, audit_path)
        d = evaluate(exposure, snapshot, limits)
        reasons = tuple(extra) + (d.reasons if isinstance(d, Rejected) else ())
        return Rejected(reasons) if reasons else Allowed()

    # 開倉
    async def check_create(i: Params) -> Decision:
        sig, used = find_signal(str(i.get("signal_id")), audit_path)
        if sig is None:
            return Rejected(("找不到這個訊號，開倉必須對應一個已收到的訊號",))
        if used:
            return Rejected(("這個訊號已經開過倉",))
        if time.time() > sig.expires_at:
            return Rejected(("訊號已過期",))
        body = create_body(i, sig)
        check = await p.futures_grid_check_params(body)
        price = await p.get_price(f"{sig.symbol}_USDT_PERP")
        return await judge(Exposure(
            symbol=sig.symbol, notional_delta=create_notional(i), trend=i["trend"], leverage=int(i["leverage"]),
            signal_trend=sig.trend, signal_leverage=sig.leverage, check_liquidation=True, price=price,
            liq_down=_dec(check.get("estimateLiquidationPriceDown")),
            liq_up=_dec(check.get("estimateLiquidationPriceUp")),
        ), [])

    def create_body(i: Params, sig: Signal) -> dict[str, Any]:
        return PionexClient.futures_grid_create_body(
            base=sig.symbol, trend=i["trend"], leverage=int(i["leverage"]), top=_dec(i["top"]),
            bottom=_dec(i["bottom"]), row=int(i["row"]),
            # Pionex 只收到小數 2 位（實測 SOL checkParams 的錯誤訊息）
            quote_investment=Decimal(str(i["quote_investment"])).quantize(Decimal("0.01"), ROUND_DOWN),
        )

    async def create(i: Params) -> Any:
        sig, _ = find_signal(str(i["signal_id"]), audit_path)
        assert sig is not None
        return await p.futures_grid_create(create_body(i, sig))

    # 既有機器人
    async def check_pause(i: Params) -> Decision:
        r = _check_ok(await p.futures_grid_pause(i["bu_order_id"], check=True))
        return Rejected(tuple(r)) if r else Allowed()

    async def check_resume(i: Params) -> Decision:
        resp = await p.futures_grid_resume(i["bu_order_id"], check=True)
        base, trend, lev = await bot_info(i["bu_order_id"])
        price = await p.get_price(f"{base.removesuffix('.PERP')}_USDT_PERP")
        return await judge(Exposure(
            symbol=base.removesuffix(".PERP"), notional_delta=Decimal(0), trend=trend, check_liquidation=True,
            price=price, liq_down=_dec(resp.get("estimateLiquidationPriceDown")),
            liq_up=_dec(resp.get("estimateLiquidationPriceUp")),
        ), _check_ok(resp))

    def margin_check(add: bool):
        async def check(i: Params) -> Decision:
            resp = await p.futures_grid_margin(i["bu_order_id"], i["amount"], add=add, check=True)
            base, trend, lev = await bot_info(i["bu_order_id"])
            price = await p.get_price(f"{base.removesuffix('.PERP')}_USDT_PERP")
            # 加保證金會讓 quoteInvestment 變大，保守地以 amount × 槓桿 計入上限
            delta = Decimal(str(i["amount"])) * lev if add else Decimal(0)
            return await judge(Exposure(
                symbol=base.removesuffix(".PERP"), notional_delta=delta, trend=trend, check_liquidation=not add,
                price=price, liq_down=_dec(resp.get("estimateLiquidationPriceDownAfter")),
                liq_up=_dec(resp.get("estimateLiquidationPriceUpAfter")),
            ), _check_ok(resp))
        return check

    specs = [
        WriteSpec(CREATE, "開合約網格", create, check_create),
        WriteSpec("futures_grid_cancel", "關閉合約網格（平倉換成 USDT）",
                  lambda i: p.futures_grid_cancel(i["bu_order_id"])),
        WriteSpec("futures_grid_pause", "暫停合約網格", lambda i: p.futures_grid_pause(i["bu_order_id"], check=False),
                  check_pause),
        WriteSpec("futures_grid_resume", "恢復合約網格", lambda i: p.futures_grid_resume(i["bu_order_id"], check=False),
                  check_resume),
        WriteSpec("futures_grid_add_margin", "追加合約保證金",
                  lambda i: p.futures_grid_margin(i["bu_order_id"], i["amount"], add=True, check=False),
                  margin_check(add=True)),
        WriteSpec("futures_grid_reduce_margin", "減少合約保證金",
                  lambda i: p.futures_grid_margin(i["bu_order_id"], i["amount"], add=False, check=False),
                  margin_check(add=False)),
    ]
    return {s.name: s for s in specs}


# ---- 對帳 ----

async def reconcile(p: PionexClient, external_key_ids: frozenset[str], path: Path = audit.AUDIT_PATH) -> list[str]:
    """比對稽核紀錄與 Pionex 實際狀態，回傳不一致的項目（空清單代表一致）。唯讀。"""
    running = await p.list_bot_orders("futures_grid", "running")
    finished = await p.list_bot_orders("futures_grid", "finished")
    known = {b.get("buOrderId") for b in running + finished}
    rows = audit.read(path)
    executing = {r["id"]: r for r in rows if r.get("event") == "executing"}
    created: set[str] = set()
    issues = []
    for r in rows:
        if r.get("event") != "result" or r.get("id") not in executing:
            continue
        action = executing[r["id"]].get("action")
        if r.get("status") == "unknown":
            issues.append(f"結果未知：{action} {executing[r['id']].get('params')}，請到 Pionex App 確認")
        elif action == CREATE and r.get("status") == "ok":
            bu_id = (r.get("response") or {}).get("buOrderId")
            created.add(bu_id)
            if bu_id not in known:
                issues.append(f"稽核紀錄顯示已開倉 {bu_id}，但 Pionex 查無此機器人")
    for b in running:
        if b.get("keyId") not in external_key_ids and b.get("buOrderId") not in created:
            issues.append(f"{b.get('base')} {b.get('buOrderId')} 不是由本 bot 開的，但使用非舊 key，已計入 10% 上限")
    return issues
