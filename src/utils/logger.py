"""統一的日誌設定。使用 loguru 提供結構化日誌。"""
from __future__ import annotations

import sys

from loguru import logger

from src.config import settings


def setup_logger() -> None:
    """設定全域 logger。"""
    logger.remove()
    logger.add(
        sys.stderr,
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
            "<level>{message}</level>"
        ),
        level=settings.log_level,
        colorize=True,
    )
    logger.add(
        "logs/bot_{time:YYYY-MM-DD}.log",
        rotation="00:00",
        retention="14 days",
        level="DEBUG",
        encoding="utf-8",
    )


__all__ = ["logger", "setup_logger"]
