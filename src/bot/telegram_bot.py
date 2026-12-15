"""Telegram bot 主程式。將所有 handlers 註冊並啟動。"""
from __future__ import annotations

from telegram import BotCommand
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

from src import audit
from src import ora
from src.ai.agent import AIAgent
from src.bot.handlers import (
    balance_command,
    chat_handler,
    confirm_callback,
    error_handler,
    help_command,
    monitor_command,
    ora_command,
    reconcile_command,
    reset_command,
    signal_command,
    start_command,
    status_command,
)
from src.bot.monitor import start_monitor, stop_monitor
from src.config import settings
from src.pionex.client import PionexClient
from src.utils.logger import logger

# 價格監控間隔（分鐘）
MONITOR_INTERVAL_MINUTES = 15


def build_application() -> Application:
    """建立並設定 Telegram Application。"""
    pionex_client = PionexClient(
        api_key=settings.pionex_api_key,
        api_secret=settings.pionex_api_secret,
        base_url=settings.pionex_base_url,
    )

    agent = AIAgent(
        anthropic_api_key=settings.anthropic_api_key,
        pionex_client=pionex_client,
        model=settings.claude_model,
        confirm_mode=settings.confirm_mode,
        large_order_threshold=settings.large_order_threshold_usdt,
        futures=(settings.risk_limits(), frozenset(settings.external_key_ids)) if settings.feature_futures_grid else None,
    )

    application = (
        ApplicationBuilder()
        .token(settings.telegram_bot_token)
        .post_init(_startup_hook)
        .post_shutdown(_shutdown_hook)
        .build()
    )

    application.bot_data["agent"] = agent
    application.bot_data["pionex_client"] = pionex_client

    for name, handler, _ in COMMANDS:
        application.add_handler(CommandHandler(name, handler))
    application.add_handler(CallbackQueryHandler(confirm_callback, pattern=r"^(ok|no):"))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, chat_handler))

    application.add_error_handler(error_handler)

    logger.info("Telegram application 設定完成")
    return application


# 打 / 時 Telegram 跳出的選單，順序即顯示順序
COMMANDS = [
    ("status", status_command, "列出運行中的機器人"),
    ("balance", balance_command, "查詢餘額"),
    ("ora", ora_command, "Ora 計畫、倉位與最近訊號"),
    ("monitor", monitor_command, "價格監控狀態"),
    ("reconcile", reconcile_command, "比對稽核紀錄與 Pionex 合約網格"),
    ("signal", signal_command, "送入合約網格訊號（JSON）"),
    ("reset", reset_command, "清空對話歷史"),
    ("help", help_command, "所有指令與用法"),
    ("start", start_command, "啟動 bot"),
]


async def _startup_hook(application: Application) -> None:
    """應用程式啟動後，若有授權用戶則啟動價格監控 daemon 與 Ora 訊號接收。"""
    await application.bot.set_my_commands([BotCommand(n, d) for n, _, d in COMMANDS])
    if settings.ora_signal_key and settings.allowed_user_ids:
        application.job_queue.run_repeating(ora.poll, interval=settings.ora_poll_seconds, first=5)
        logger.info(f"Ora 訊號接收已啟動：{settings.ora_url}，模式 {settings.ora_mode}")
    if not settings.allowed_user_ids:
        logger.info("未設定 ALLOWED_USER_IDS，跳過監控 daemon")
        return

    for row in audit.unfinished():
        text = (f"⚠️ 上次執行「{row.get('action')}」時 bot 中斷，無法確認是否已在 Pionex 執行。\n"
                f"參數：{row.get('params')}\n請到 Pionex App 確認，並避免重複下單。")
        for uid in settings.allowed_user_ids:
            await application.bot.send_message(uid, text)
        audit.append({"event": "result", "id": row["id"], "status": "unknown", "error": "restart"})

    pionex_client: PionexClient = application.bot_data["pionex_client"]
    scheduler = start_monitor(
        bot=application.bot,
        pionex=pionex_client,
        user_ids=settings.allowed_user_ids,
        interval_minutes=MONITOR_INTERVAL_MINUTES,
    )
    application.bot_data["monitor_scheduler"] = scheduler


async def _shutdown_hook(application: Application) -> None:
    """應用程式關閉時清理資源。"""
    stop_monitor()

    pionex_client: PionexClient | None = application.bot_data.get("pionex_client")
    if pionex_client:
        await pionex_client.close()
        logger.info("Pionex client 已關閉")
