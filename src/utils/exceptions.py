"""自訂異常類別。讓不同層的錯誤可以分類處理。"""
from __future__ import annotations


class BotError(Exception):
    """所有自訂異常的基底。"""


class UnauthorizedError(BotError):
    """用戶未在白名單中。"""


class PionexAPIError(BotError):
    """Pionex API 回傳錯誤。"""

    def __init__(self, code: str | int, message: str, raw: dict | None = None) -> None:
        super().__init__(f"[Pionex {code}] {message}")
        self.code = code
        self.api_message = message
        self.raw = raw


class ValidationError(BotError):
    """參數驗證失敗。"""


class RateLimitError(BotError):
    """超過 rate limit。"""
