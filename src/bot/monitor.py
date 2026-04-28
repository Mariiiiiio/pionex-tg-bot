"""價格監控 daemon。

定期檢查運行中的網格機器人，當價格突破網格區間時透過 Telegram 發送警示。
使用 APScheduler 在背景異步執行，不影響主要 bot 功能。

支援的監控條件：
- 價格接近上限（超過 95%）→ 警示可考慮上調區間
- 價格接近下限（低於 5%） → 警示可考慮下調區間或止損
- 價格完全突破區間       → 緊急警示
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from telegram import Bot

from src.pionex.client import PionexClient
from src.utils.logger import logger

if TYPE_CHECKING:
    pass

_scheduler: AsyncIOScheduler | None = None


async def _check_bots(bot: Bot, pionex: PionexClient, user_ids: list[int]) -> None:
    """檢查所有運行中的機器人，價格接近邊界時發送 Telegram 警示。"""
    if not user_ids:
        return

    try:
        bots = await pionex.list_spot_grid_orders("running")
    except Exception as e:
        logger.warning(f"監控：取得機器人列表失敗：{e}")
        return

    if not bots:
        return

    for bot_order in bots:
        try:
            await _check_single_bot(bot, pionex, bot_order, user_ids)
        except Exception as e:
            logger.warning(f"監控：檢查機器人 {bot_order.get('buOrderId', '?')} 失敗：{e}")


async def _check_single_bot(
    bot: Bot,
    pionex: PionexClient,
    bot_order: dict[str, Any],
    user_ids: list[int],
) -> None:
    bu_order_id = bot_order.get("buOrderId", "")
    base = bot_order.get("base", "")
    quote = bot_order.get("quote", "")
    if not base or not quote or not bu_order_id:
        return

    symbol = f"{base}_{quote}"

    # 上下限直接從 list 回應的 buOrderData 取得，不需再打一次 API
    bu_order_data = bot_order.get("buOrderData") or {}
    upper = float(bu_order_data.get("top") or 0)
    lower = float(bu_order_data.get("bottom") or 0)
    if upper == 0 or lower == 0:
        return

    # 取得現價
    ticker_data = await pionex.get_ticker(symbol)
    tickers = ticker_data.get("tickers", [])
    if not tickers:
        return
    current_price = float(tickers[0].get("close", 0))
    if current_price == 0:
        return

    price_range = upper - lower
    ratio = (current_price - lower) / price_range  # 0.0 = 下限，1.0 = 上限

    msg: str | None = None

    if current_price > upper:
        msg = (
            f"🚨 **網格警示：價格突破上限**\n"
            f"機器人：`{bu_order_id[:12]}...`\n"
            f"交易對：{symbol}\n"
            f"現價：{current_price:,.2f} USDT\n"
            f"上限：{upper:,.2f} USDT\n\n"
            f"建議：上調網格上限或等待回落。"
        )
    elif current_price < lower:
        msg = (
            f"🚨 **網格警示：價格跌破下限**\n"
            f"機器人：`{bu_order_id[:12]}...`\n"
            f"交易對：{symbol}\n"
            f"現價：{current_price:,.2f} USDT\n"
            f"下限：{lower:,.2f} USDT\n\n"
            f"建議：確認是否觸發止損，或重新設定區間。"
        )
    elif ratio >= 0.92:
        msg = (
            f"⚠️ **網格提醒：價格接近上限**\n"
            f"機器人：`{bu_order_id[:12]}...`\n"
            f"現價 {current_price:,.2f}，距上限 {upper:,.2f} 僅剩 {(1-ratio)*100:.1f}%"
        )
    elif ratio <= 0.08:
        msg = (
            f"⚠️ **網格提醒：價格接近下限**\n"
            f"機器人：`{bu_order_id[:12]}...`\n"
            f"現價 {current_price:,.2f}，距下限 {lower:,.2f} 僅剩 {ratio*100:.1f}%"
        )

    if msg:
        for uid in user_ids:
            try:
                await bot.send_message(chat_id=uid, text=msg, parse_mode="Markdown")
                logger.info(f"監控警示已發送給用戶 {uid}：{symbol}")
            except Exception as e:
                logger.warning(f"發送監控警示失敗（uid={uid}）：{e}")


def start_monitor(
    bot: Bot,
    pionex: PionexClient,
    user_ids: list[int],
    interval_minutes: int = 15,
) -> AsyncIOScheduler:
    """啟動背景監控排程器。

    Args:
        bot: Telegram Bot 實例
        pionex: Pionex client 實例
        user_ids: 要發送警示的 Telegram user ID 列表
        interval_minutes: 檢查間隔（分鐘），預設 15 分鐘

    Returns:
        已啟動的 scheduler 實例（呼叫 .shutdown() 可停止）
    """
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
