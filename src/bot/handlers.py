"""Telegram bot 指令處理器。

支援的指令：
- /start：歡迎訊息
- /help：說明
- /status：列出運行中的機器人
- /reset：清空對話歷史
- 自然語言訊息：交給 Claude AI agent 處理
"""
from __future__ import annotations

from typing import Any

from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import ContextTypes

from src.ai.agent import AIAgent
from src.config import settings
from src.utils.exceptions import UnauthorizedError
from src.utils.logger import logger


WELCOME_MESSAGE = """🤖 Pionex AI 網格助理已啟動

我可以幫你：
• 查詢行情與帳戶餘額
• 取得 AI 推薦的網格參數
• 建立、調整、取消現貨網格機器人
• 提取網格累積利潤

🔹 直接用中文跟我說，例如：
「幫我看看 BTC 適不適合開網格」
「我想用 200U 開個 ETH 網格」
「目前有哪些機器人在跑？」

📋 指令清單請輸入 /help"""


HELP_MESSAGE = """📋 可用指令

/start - 啟動 bot
/help - 顯示此說明
/status - 列出運行中的機器人
/reset - 清空對話歷史
/balance - 查詢餘額
/monitor - 查看價格監控 daemon 狀態

💬 自然語言對話範例：
• 「BTC 現在多少錢？」
• 「幫我用 100U 開個 BTC 網格，AI 推薦的參數」
• 「取消 bot ID xxx」
• 「ETH 網格的利潤幫我提出來」
• 「把 bu_xxx 的上限調到 90000」

⚠️ 安全提醒
所有建立或取消機器人的操作都會先列出參數讓你確認，
確認後才會實際執行。"""


def authorize(func):
    """裝飾器：檢查用戶是否在白名單中。"""

    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        if not user:
            return

        if settings.allowed_user_ids and user.id not in settings.allowed_user_ids:
            logger.warning(f"未授權用戶嘗試存取：{user.id} ({user.username})")
            if update.effective_message:
                await update.effective_message.reply_text(
                    "❌ 你沒有使用此 bot 的權限。請聯絡管理員加入白名單。"
                )
            raise UnauthorizedError(f"User {user.id} not in allowlist")

        return await func(update, context)

    return wrapper


@authorize
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/start 指令。"""
    if update.effective_message:
        await update.effective_message.reply_text(WELCOME_MESSAGE)


@authorize
async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/help 指令。"""
    if update.effective_message:
        await update.effective_message.reply_text(HELP_MESSAGE)


@authorize
async def reset_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/reset 指令：清空對話歷史。"""
    if context.user_data is not None:
        context.user_data["history"] = []
    if update.effective_message:
        await update.effective_message.reply_text("✅ 對話歷史已清空。")


@authorize
async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/status 指令：列出運行中的機器人。"""
    agent: AIAgent = context.bot_data["agent"]
    if not update.effective_message:
        return

    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id, action=ChatAction.TYPING
    )

    response, _ = await agent.chat("列出我目前所有運行中的網格機器人，用簡潔的表格呈現。")
    await update.effective_message.reply_text(response)


@authorize
async def balance_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/balance 指令：查詢餘額。"""
    agent: AIAgent = context.bot_data["agent"]
    if not update.effective_message:
        return

    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id, action=ChatAction.TYPING
    )

    response, _ = await agent.chat("查詢我的帳戶餘額，只列出有餘額的幣種。")
    await update.effective_message.reply_text(response)


@authorize
async def chat_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """處理一般訊息。交給 AI agent 處理。"""
    message = update.effective_message
    if not message or not message.text:
        return

    user_text = message.text.strip()
    if not user_text:
        return

    user = update.effective_user
    logger.info(f"User {user.id if user else '?'}: {user_text[:100]}")

    agent: AIAgent = context.bot_data["agent"]
    history: list[dict[str, Any]] = (
        context.user_data.get("history", []) if context.user_data is not None else []
    )

    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id, action=ChatAction.TYPING
    )

    try:
        response_text, new_history = await agent.chat(user_text, history)
    except Exception as e:
        logger.exception("AI agent 執行失敗")
        await message.reply_text(f"❌ 系統錯誤：{type(e).__name__}\n請稍後再試或輸入 /reset")
        return

    if context.user_data is not None:
        context.user_data["history"] = new_history[-20:]

    if len(response_text) <= 4000:
        await message.reply_text(response_text)
    else:
        for chunk in [response_text[i : i + 4000] for i in range(0, len(response_text), 4000)]:
            await message.reply_text(chunk)


@authorize
async def monitor_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/monitor 指令：顯示價格監控 daemon 狀態，並立即執行一次檢查。"""
    if not update.effective_message:
        return

    from src.bot.monitor import _scheduler, _check_bots
    from src.config import settings

    # 狀態報告
    if _scheduler and _scheduler.running:
        job = _scheduler.get_job("bot_monitor")
        next_run = job.next_run_time.strftime("%H:%M:%S") if job and job.next_run_time else "未知"
        status_text = f"✅ 監控 daemon 運行中\n下次檢查：{next_run}"
    else:
        status_text = "❌ 監控 daemon 未啟動"

    await update.effective_message.reply_text(
        f"📡 價格監控狀態\n\n{status_text}\n\n立即執行一次檢查中..."
    )

    # 立即執行一次檢查
    pionex_client = context.bot_data.get("pionex_client")
    if not pionex_client:
        await update.effective_message.reply_text("❌ 無法取得 Pionex client")
        return

    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id, action="typing"
    )

    try:
        bots = await pionex_client.list_spot_grid_orders("running")
        if not bots:
            await update.effective_message.reply_text("目前沒有運行中的機器人，無需監控。")
            return

        lines = [f"共 {len(bots)} 個機器人，逐一檢查中：\n"]
        for bot_order in bots:
            bu_order_id = bot_order.get("buOrderId", "?")
            base = bot_order.get("base", "")
            quote = bot_order.get("quote", "")
            symbol = f"{base}_{quote}" if base and quote else "?"

            try:
                # 上下限直接從 list 回應取得，不需再打一次 API
                bu_data = bot_order.get("buOrderData") or {}
                upper = float(bu_data.get("top") or 0)
                lower = float(bu_data.get("bottom") or 0)

                ticker_data = await pionex_client.get_ticker(symbol)
                tickers = ticker_data.get("tickers", [])
                price = float(tickers[0].get("close", 0)) if tickers else 0

                if upper > 0 and lower > 0 and price > 0:
                    ratio = (price - lower) / (upper - lower)
                    if price > upper:
                        icon = "🚨"
                        note = "突破上限"
                    elif price < lower:
                        icon = "🚨"
                        note = "跌破下限"
                    elif ratio >= 0.92:
                        icon = "⚠️"
                        note = f"接近上限（{ratio*100:.0f}%）"
                    elif ratio <= 0.08:
                        icon = "⚠️"
                        note = f"接近下限（{ratio*100:.0f}%）"
                    else:
                        icon = "✅"
                        note = f"正常（區間內 {ratio*100:.0f}%）"

                    lines.append(
                        f"{icon} {symbol}\n"
                        f"   現價 {price:,.2f}｜區間 {lower:,.0f}~{upper:,.0f}\n"
                        f"   狀態：{note}"
                    )
                else:
                    lines.append(f"❓ {symbol}（`{bu_order_id[:10]}...`）— 資料不完整")

            except Exception as e:
                lines.append(f"❌ {symbol}（`{bu_order_id[:10]}...`）— 查詢失敗：{e}")

        await update.effective_message.reply_text("\n\n".join(lines))

    except Exception as e:
        logger.exception("monitor_command 執行失敗")
        await update.effective_message.reply_text(f"❌ 檢查失敗：{e}")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """全域錯誤處理。"""
    logger.exception(f"Update {update} 觸發錯誤：{context.error}")
