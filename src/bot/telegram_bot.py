"""Telegram bot 主程式。將所有 handlers 註冊並啟動。"""
from __future__ import annotations

from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    filters,
)

from src import ora
from src.ai.agent import AIAgent
from src.bot.handlers import (
    balance_command,
    chat_handler,
    error_handler,
    help_command,
    monitor_command,
    reset_command,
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

    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("reset", reset_command))
    application.add_handler(CommandHandler("status", status_command))
    application.add_handler(CommandHandler("balance", balance_command))
    application.add_handler(CommandHandler("monitor", monitor_command))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, chat_handler))

    application.add_error_handler(error_handler)

    logger.info("Telegram application 設定完成")
    return application


async def _startup_hook(application: Application) -> None:
    """應用程式啟動後，若有授權用戶則啟動價格監控 daemon 與 Ora 訊號接收。"""
    if settings.ora_signal_key and settings.allowed_user_ids:
        application.job_queue.run_repeating(ora.poll, interval=settings.ora_poll_seconds, first=5)
        logger.info(f"Ora 訊號接收已啟動：{settings.ora_url}，模式 {settings.ora_mode}")
    if not settings.allowed_user_ids:
        logger.info("未設定 ALLOWED_USER_IDS，跳過監控 daemon")
        return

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
