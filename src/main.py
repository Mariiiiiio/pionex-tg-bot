"""程式入口：啟動 Telegram bot。

使用方式：
    python -m src.main
"""
from __future__ import annotations

from src.bot.telegram_bot import build_application
from src.config import settings
from src.utils.logger import logger, setup_logger


def main() -> None:
    setup_logger()

    logger.info("=" * 60)
    logger.info("Pionex Telegram AI Bot 啟動中")
    logger.info(f"Claude 模型：{settings.claude_model}")
    logger.info(f"授權用戶數：{len(settings.allowed_user_ids)}")
    logger.info(f"確認模式：{settings.confirm_mode}")
    logger.info("=" * 60)

    if not settings.allowed_user_ids:
        logger.warning("⚠️  未設置 ALLOWED_USER_IDS：所有人都會被拒絕，請在 .env 填入你的 Telegram user ID")

    application = build_application()

    logger.info("開始 polling...")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
