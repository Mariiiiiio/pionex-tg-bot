"""Pionex REST API 異步 client。

封裝以下功能：
- 公開行情 API（不需簽章）
- 現貨網格機器人 API（需簽章）
- 錯誤處理與重試

API 路徑版本：/api/v1/bot/orders/spotGrid/...（2025 版正確路徑）
"""
from __future__ import annotations

import json
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from src.pionex.auth import build_signed_request
from src.utils.exceptions import PionexAPIError
from src.utils.logger import logger


def _symbol_to_base_quote(symbol: str) -> tuple[str, str]:
    """將 'BTC_USDT' 拆成 ('BTC', 'USDT')。"""
    parts = symbol.split("_", 1)
    if len(parts) != 2:
        raise ValueError(f"無效的交易對格式：{symbol}，需為 BASE_QUOTE 格式")
    return parts[0], parts[1]


class PionexClient:
    """Pionex REST API 異步 client。

    使用方式：
        async with PionexClient(api_key, api_secret) as client:
            ticker = await client.get_ticker("BTC_USDT")
    """

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        base_url: str = "https://api.pionex.com",
        timeout: float = 30.0,
    ) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout,
            headers={"PIONEX-KEY": api_key},
        )

    async def __aenter__(self) -> PionexClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.close()

    async def close(self) -> None:
        """關閉底層 HTTP client。"""
        await self._client.aclose()

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        retry=retry_if_exception_type(httpx.NetworkError),
        reraise=True,
    )
    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        signed: bool = False,
    ) -> dict[str, Any]:
        """底層請求方法，自動處理簽章與重試。"""
        body_str = json.dumps(body, separators=(",", ":")) if body else None

        headers: dict[str, str] = {}
        query: str | None = None

        if signed:
            headers, query = build_signed_request(
                self.api_secret,
                method,
                path,
                params=params,
                body=body_str,
            )
            url = f"{path}?{query}"
        else:
            url = path
            if params:
                params_str = "&".join(f"{k}={v}" for k, v in params.items())
                url = f"{path}?{params_str}"

        log_url = url[:200]
        logger.debug(f"Pionex request: {method} {log_url}")

        try:
            response = await self._client.request(
                method,
                url,
                headers=headers,
                content=body_str,
            )
        except httpx.HTTPError as e:
            logger.error(f"HTTP error on {method} {path}: {e}")
            raise

        # 處理非 JSON 回應（例如 404 HTML）
        try:
            data = response.json()
        except ValueError as e:
            raise PionexAPIError(
                code=response.status_code,
                message=f"非 JSON 回應：{response.text[:200]}",
            ) from e

        # 統一錯誤回應格式：處理 {error_msg: "..."} 與 {result: false, code: ...}
        if "error_msg" in data:
            raise PionexAPIError(
                code=response.status_code,
                message=data["error_msg"],
                raw=data,
            )

        if not data.get("result", False):
            code = data.get("code") or "UNKNOWN"
            message = data.get("message") or "Unknown error"
            raise PionexAPIError(code=code, message=message, raw=data)

        return data.get("data", {})

    # ── 公開行情 API ──────────────────────────────────────────────────────────

    async def get_ticker(self, symbol: str) -> dict[str, Any]:
        """取得 24 小時價格統計。"""
        return await self._request(
            "GET",
            "/api/v1/market/tickers",
            params={"symbol": symbol},
        )

    async def get_klines(
        self,
        symbol: str,
        interval: str = "1H",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """取得 K 線資料。interval: 1M / 5M / 15M / 1H / 4H / 1D"""
        data = await self._request(
            "GET",
            "/api/v1/market/klines",
            params={"symbol": symbol, "interval": interval, "limit": limit},
        )
        return data.get("klines", [])

    # ── 帳戶 API ──────────────────────────────────────────────────────────────

    async def get_balance(self) -> list[dict[str, Any]]:
        """取得帳戶餘額。"""
        data = await self._request(
            "GET",
            "/api/v1/account/balances",
            signed=True,
        )
        return data.get("balances", [])

    # ── 網格機器人 API ────────────────────────────────────────────────────────

    async def get_spot_grid_ai_strategy(
        self,
        symbol: str,
        invest_quote: float,
    ) -> dict[str, Any]:
        """取得 AI 推薦的現貨網格參數。

        Args:
            symbol: 交易對，例如 "BTC_USDT"
            invest_quote: 投資金額（USDT），僅供 AI 判斷參考

        Returns:
            包含 high / low / gridCount / annualized / maxDrawDown 的推薦參數
        """
        base, quote = _symbol_to_base_quote(symbol)
        data = await self._request(
            "GET",
            "/api/v1/bot/orders/spotGrid/aiStrategy",
            params={"base": base, "quote": quote},
            signed=True,
        )
        # 將 top-level 推薦值加上投資金額方便外層使用
        data["investQuote"] = invest_quote
        data["symbol"] = symbol
        return data

    async def check_spot_grid_params(
        self,
        symbol: str,
        upper_price: float,
        lower_price: float,
        grid_count: int,
        invest_quote: float,
    ) -> dict[str, Any]:
        """建立前驗證網格參數。

        強烈建議在 create 之前先呼叫，避免無效參數造成資金鎖死。

        Returns:
            包含 minInvestment / maxInvestment / estimateFee 的驗證結果
        """
        base, quote = _symbol_to_base_quote(symbol)
        return await self._request(
            "POST",
            "/api/v1/bot/orders/spotGrid/checkParams",
            body={
                "base": base,
                "quote": quote,
                "buOrderData": {
                    "top": str(upper_price),
                    "bottom": str(lower_price),
                    "row": grid_count,
                    "grid_type": "arithmetic",
                    "quote_total_investment": str(invest_quote),
                },
            },
            signed=True,
        )

    async def create_spot_grid(
        self,
        symbol: str,
        upper_price: float,
        lower_price: float,
        grid_count: int,
        invest_quote: float,
        trigger_price: float | None = None,
        stop_loss: float | None = None,
    ) -> dict[str, Any]:
        """建立現貨網格機器人。

        ⚠️ 真實下單，會使用真實資金。建立前務必先呼叫 check_spot_grid_params。

        Returns:
            包含 buOrderId 的 dict
        """
        base, quote = _symbol_to_base_quote(symbol)
        bu_order_data: dict[str, Any] = {
            "top": str(upper_price),
            "bottom": str(lower_price),
            "row": grid_count,
            "gridType": "arithmetic",
            "quoteTotalInvestment": str(invest_quote),
        }
        if trigger_price is not None:
            bu_order_data["condition"] = str(trigger_price)
        if stop_loss is not None:
            bu_order_data["lossStopType"] = "price"
            bu_order_data["lossStop"] = str(stop_loss)

        return await self._request(
            "POST",
            "/api/v1/bot/orders/spotGrid/create",
            body={"base": base, "quote": quote, "buOrderData": bu_order_data},
            signed=True,
        )

    async def get_spot_grid_order(self, bu_order_id: str) -> dict[str, Any]:
        """取得單一網格機器人狀態。"""
        return await self._request(
            "GET",
            "/api/v1/bot/orders/spotGrid/order",
            params={"buOrderId": bu_order_id},
            signed=True,
        )

    async def list_spot_grid_orders(
        self,
        status: str = "running",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """列出網格機器人。status: 'running' / 'finished'"""
        data = await self._request(
            "GET",
            "/api/v1/bot/orders",
            params={"buOrderTypes": "spot_grid", "status": status},
            signed=True,
        )
        return data.get("results") or []

    async def cancel_spot_grid(self, bu_order_id: str) -> dict[str, Any]:
        """取消並關閉現貨網格機器人。

        ⚠️ 不可逆操作，所有部位會以市價平倉。
        """
        return await self._request(
            "POST",
            "/api/v1/bot/orders/spotGrid/cancel",
            body={"buOrderId": bu_order_id},
            signed=True,
        )

    async def extract_spot_grid_profit(self, bu_order_id: str) -> dict[str, Any]:
        """提取累積的網格利潤到主帳戶。"""
        return await self._request(
            "POST",
            "/api/v1/bot/orders/spotGrid/profit",
            body={"buOrderId": bu_order_id},
            signed=True,
        )

    async def adjust_spot_grid(
        self,
        bu_order_id: str,
        upper_price: float | None = None,
        lower_price: float | None = None,
        invest_increment: float | None = None,
    ) -> dict[str, Any]:
        """調整網格區間或追加投資。"""
        bu_order_data: dict[str, Any] = {}
        if upper_price is not None:
            bu_order_data["top"] = str(upper_price)
        if lower_price is not None:
            bu_order_data["bottom"] = str(lower_price)
        if invest_increment is not None:
            bu_order_data["investIncrement"] = str(invest_increment)

        return await self._request(
            "POST",
            "/api/v1/bot/orders/spotGrid/adjustParams",
            body={"buOrderId": bu_order_id, "buOrderData": bu_order_data},
            signed=True,
        )
