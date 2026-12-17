"""價格監控 daemon。

定期檢查運行中的網格機器人，當價格接近或突破網格區間時透過 Telegram 發送警示。
同一機器人只在狀態「改變」時通知一次，不會每 15 分鐘重複洗版。

監控條件：
- 價格在區間上方 8% 內 / 下方 8% 內 → 提醒
- 價格突破區間 → 緊急警示
- 合約網格距強平低於 15% → 緊急警示
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from telegram import Bot

from src.pionex.client import PionexClient
from src.utils.logger import logger

_scheduler: AsyncIOScheduler | None = None
# ponytail: 狀態存在記憶體，重啟後會對異常中的機器人再通知一次
_last_state: dict[str, str] = {}

_ADVICE = {
    "above": "建議：上調網格上限或等待回落。",
    "below": "建議：確認是否觸發止損，或重新設定區間。",
    "near_liq": "建議：追加保證金、減倉或關閉機器人。",
}
LIQ_ALERT_DISTANCE = Decimal("0.15")


def liq_distance(price: Decimal, trend: str, liq_down: Any, liq_up: Any) -> Decimal | None:
    """現價到強平價的距離（比例）。做多看下方、做空看上方、中性兩側取近的。無法計算時回傳 None。"""
    sides = {"long": [liq_down], "short": [liq_up], "no_trend": [liq_down, liq_up]}.get(trend, [])
    dists = []
    for liq in sides:
        try:
            v = Decimal(str(liq))
        except (InvalidOperation, TypeError):
            return None
        if v <= 0:
            return None
        dists.append(abs(price - v) / price)
    return min(dists) if dists else None


def classify(price: float, lower: float, upper: float) -> tuple[str, str, str]:
    """回傳 (state, icon, 說明)。state: above / below / near_top / near_bottom / ok"""
    ratio = (price - lower) / (upper - lower)
    if price > upper:
        return "above", "🚨", "突破上限"
    if price < lower:
        return "below", "🚨", "跌破下限"
    if ratio >= 0.92:
        return "near_top", "⚠️", f"接近上限（區間內 {ratio * 100:.0f}%）"
    if ratio <= 0.08:
        return "near_bottom", "⚠️", f"接近下限（區間內 {ratio * 100:.0f}%）"
    return "ok", "✅", f"正常（區間內 {ratio * 100:.0f}%）"


async def bot_price_status(pionex: PionexClient, bot_order: dict[str, Any]) -> dict[str, Any] | None:
    """查詢單一機器人的現價與區間狀態，資料不完整時回傳 None。"""
    base, quote = bot_order.get("base", ""), bot_order.get("quote", "")
    data = bot_order.get("buOrderData") or {}
    upper, lower = float(data.get("top") or 0), float(data.get("bottom") or 0)
    if not base or not quote or upper <= lower or lower <= 0:
        return None

    symbol = f"{base}_{quote}"
    tickers = (await pionex.get_ticker(symbol)).get("tickers", [])
    price = float(tickers[0].get("close", 0)) if tickers else 0
    if price <= 0:
        return None

    state, icon, note = classify(price, lower, upper)
    return {"symbol": symbol, "price": price, "lower": lower, "upper": upper,
            "state": state, "icon": icon, "note": note}


async def futures_status(pionex: PionexClient, bot_order: dict[str, Any]) -> dict[str, Any] | None:
    """合約網格：強平距離優先，其次才是區間位置。"""
    base = bot_order.get("base", "").removesuffix(".PERP")
    data = bot_order.get("buOrderData") or {}
    upper, lower = float(data.get("top") or 0), float(data.get("bottom") or 0)
    if not base or upper <= lower or lower <= 0:
        return None
    price = await pionex.get_price(f"{base}_USDT_PERP")
    dist = liq_distance(price, data.get("trend", ""), data.get("estimateLiquidationPriceDown"),
                        data.get("estimateLiquidationPriceUp"))
    state, icon, note = classify(float(price), lower, upper)
    note += f"｜距強平 {dist:.1%}" if dist is not None else "｜強平距離未知"
    if dist is not None and dist < LIQ_ALERT_DISTANCE:
        state, icon = "near_liq", "🚨"
    return {"symbol": f"{base}.PERP（{data.get('trend')} {data.get('leverage')}x）", "price": float(price),
            "lower": lower, "upper": upper, "state": state, "icon": icon, "note": note}


async def all_bot_statuses(pionex: PionexClient) -> list[tuple[str, dict[str, Any] | None | Exception]]:
    """(buOrderId, 狀態)。現貨與合約網格都包含；單一機器人查詢失敗以 Exception 表示。"""
    spot = await pionex.list_spot_grid_orders("running")
    futures = await pionex.list_bot_orders("futures_grid")
    out: list[tuple[str, dict[str, Any] | None | Exception]] = []
    for bot_order, fn in [(b, bot_price_status) for b in spot] + [(b, futures_status) for b in futures]:
        try:
            st = await fn(pionex, bot_order)
            if st:
                st["bot"] = bot_order  # /status 要用投資額、利潤等原始欄位
            out.append((bot_order.get("buOrderId", ""), st))
        except Exception as e:
            out.append((bot_order.get("buOrderId", ""), e))
    return out


async def _check_bots(bot: Bot, pionex: PionexClient, user_ids: list[int]) -> None:
    """檢查所有運行中的機器人，狀態變成異常時發送 Telegram 警示。"""
    try:
        statuses = await all_bot_statuses(pionex)
    except Exception as e:
        logger.warning(f"監控：取得機器人列表失敗：{e}")
        return

    for bu_order_id, s in statuses:
        if isinstance(s, Exception):
            logger.warning(f"監控：檢查機器人 {bu_order_id} 失敗：{s}")
            continue
        if not s or _last_state.get(bu_order_id) == s["state"]:
            continue
        _last_state[bu_order_id] = s["state"]
        if s["state"] == "ok":
            continue

        msg = (
            f"{s['icon']} 網格警示：{s['note']}\n"
            f"機器人：{bu_order_id}\n"
            f"交易對：{s['symbol']}\n"
            f"現價：{s['price']:,.2f}｜區間 {s['lower']:,.2f} ~ {s['upper']:,.2f}\n"
            f"{_ADVICE.get(s['state'], '')}"
        )
        for uid in user_ids:
            try:
                await bot.send_message(chat_id=uid, text=msg)
                logger.info(f"監控警示已發送給用戶 {uid}：{s['symbol']}")
            except Exception as e:
                logger.warning(f"發送監控警示失敗（uid={uid}）：{e}")


def start_monitor(
    bot: Bot,
    pionex: PionexClient,
    user_ids: list[int],
    interval_minutes: int = 15,
) -> AsyncIOScheduler:
    """啟動背景監控排程器。"""
    global _scheduler
    _scheduler = AsyncIOScheduler()
    _scheduler.add_job(
        _check_bots,
        trigger="interval",
        minutes=interval_minutes,
        args=[bot, pionex, user_ids],
        id="bot_monitor",
        max_instances=1,
        misfire_grace_time=60,
    )
    _scheduler.start()
    logger.info(f"價格監控 daemon 已啟動，每 {interval_minutes} 分鐘檢查一次")
    return _scheduler


def stop_monitor() -> None:
    """停止背景監控排程器。"""
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("價格監控 daemon 已停止")
    _scheduler = None
