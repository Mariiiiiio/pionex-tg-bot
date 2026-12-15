"""應用程式設定管理。所有環境變數透過 pydantic-settings 載入並驗證。"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, field_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, DotEnvSettingsSource, EnvSettingsSource, SettingsConfigDict
from pydantic_settings.main import PydanticBaseSettingsSource

from src.risk import RiskLimits


_LIST_FIELDS = {"allowed_user_ids", "futures_allowed_symbols", "external_key_ids"}


def _comma_sep(base: type[PydanticBaseSettingsSource]) -> type[PydanticBaseSettingsSource]:
    """讓清單欄位接受逗號分隔字串，交給 field_validator 處理。"""

    class _Source(base):  # type: ignore[valid-type,misc]
        def prepare_field_value(
            self, field_name: str, field: FieldInfo, value: Any, value_is_complex: bool
        ) -> Any:
            if field_name in _LIST_FIELDS and isinstance(value, str):
                return value
            return super().prepare_field_value(field_name, field, value, value_is_complex)

    return _Source


class Settings(BaseSettings):
    """應用程式設定。從 .env 自動載入。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        env_ignore_empty=True,
    )

    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, **_kwargs):  # type: ignore[override]
        # 環境變數優先於 .env：Docker 容器裡沒有 .env 檔，設定由 compose 的 env_file 傳入
        return (
            init_settings,
            _comma_sep(EnvSettingsSource)(settings_cls),
            _comma_sep(DotEnvSettingsSource)(settings_cls, env_file=".env", env_file_encoding="utf-8"),
        )

    # Telegram
    telegram_bot_token: str = Field(..., description="Telegram bot token from @BotFather")
    allowed_user_ids: list[int] = Field(
        default_factory=list,
        description="授權使用 bot 的 Telegram user IDs（逗號分隔或 JSON 陣列）",
    )

    # Anthropic
    anthropic_api_key: str = Field(..., description="Anthropic API key")
    claude_model: str = Field(
        default="claude-opus-5-5",
        description="Claude 模型 ID",
    )

    # Pionex
    pionex_api_key: str = Field(..., description="Pionex API key")
    pionex_api_secret: str = Field(..., description="Pionex API secret")
    pionex_base_url: str = Field(default="https://api.pionex.com")

    # 安全與限流
    rate_limit_per_minute: int = Field(default=20, ge=1, le=100)
    confirm_mode: Literal["always", "never", "large_only"] = "large_only"
    large_order_threshold_usdt: float = Field(default=500.0, ge=0)

    # 合約網格（預設關閉）。上限只能調得更嚴，不能放寬
    feature_futures_grid: bool = False
    futures_allowed_symbols: list[str] = Field(default_factory=list, description="允許開倉的幣種，例如 BTC,ETH,TSLAX")
    external_key_ids: list[str] = Field(default_factory=list, description="舊 API key 的 keyId，這些機器人不算進上限")
    futures_max_leverage: int = Field(default=10, ge=1, le=10)
    futures_max_notional_pct: Decimal = Field(default=Decimal("0.10"), gt=0, le=Decimal("0.10"))
    futures_min_liq_distance: Decimal = Field(default=Decimal("0.15"), ge=Decimal("0.15"), lt=1)

    # Ora Probata 訊號接收（src/ora.py）；ORA_SIGNAL_KEY 留空 = 不啟用
    ora_signal_key: str = Field(default="", description="Ora Probata 雷達頁「產生新的 key」")
    ora_url: str = Field(default="http://127.0.0.1:8811", description="Docker 裡用 http://host.docker.internal:8811")
    ora_mode: Literal["dry", "live"] = "dry"
    ora_order_usdt: float = Field(default=10.0, gt=0, description="每筆開倉的名目金額（USDT）")
    ora_max_open: int = Field(default=3, ge=1, description="同時最多幾個 Ora 倉位")
    ora_max_age_min: int = Field(default=30, ge=1, description="訊號超過幾分鐘就不追")
    ora_poll_seconds: int = Field(default=10, ge=2)

    # 日誌
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("futures_allowed_symbols", "external_key_ids", mode="before")
    @classmethod
    def parse_str_list(cls, v: str | list[str] | None) -> list[str]:
        if isinstance(v, str):
            return [x.strip() for x in v.split(",") if x.strip()]
        return list(v or [])

    @field_validator("futures_allowed_symbols")
    @classmethod
    def upper_symbols(cls, v: list[str]) -> list[str]:
        return [x.upper().removesuffix(".PERP") for x in v]

    def risk_limits(self) -> RiskLimits:
        return RiskLimits(
            max_leverage=self.futures_max_leverage,
            max_notional_pct=self.futures_max_notional_pct,
            min_liq_distance=self.futures_min_liq_distance,
            allowed_symbols=frozenset(self.futures_allowed_symbols),
        )

    @field_validator("allowed_user_ids", mode="before")
    @classmethod
    def parse_user_ids(cls, v: str | list[int] | None) -> list[int]:
        """將逗號分隔的字串轉成 int list。支援空字串、逗號格式與 JSON 陣列格式。"""
        if v is None:
            return []
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return []
            # JSON array format: [123, 456]
            if v.startswith("["):
                import json
                return json.loads(v)
            return [int(uid.strip()) for uid in v.split(",") if uid.strip()]
        if isinstance(v, int):
            return [v]
        return list(v)


settings = Settings()
