"""Pionex REST API 異步 client。

封裝以下功能：
- 公開行情 API（不需簽章）
- 現貨網格機器人 API（需簽章）
- 錯誤處理與重試

API 路徑版本：/api/v1/bot/orders/spotGrid/...（2025 版正確路徑）
"""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import httpx
from tenacity import RetryCallState, retry, stop_after_attempt, wait_exponential

from src.pionex.auth import build_signed_request
from src.utils.exceptions import PionexAPIError
from src.utils.logger import logger


def _retry_safe_read(state: RetryCallState) -> bool:
    """只重試 GET 的網路錯誤，以及 Pionex 驗證服務暫時沒回應（AUTH_UNAVAILABLE）。

    寫入請求可能已送達 Pionex 只是回應遺失，重送會重複開倉，所以一律不重試。
    AUTH_UNAVAILABLE 實測只出現在 /api/v1/bot/orders，是 Pionex 那端的問題，重打就會過。
    """
    method = state.args[1] if len(state.args) > 1 else state.kwargs.get("method")
    e = state.outcome.exception() if state.outcome is not None else None
    return method == "GET" and (
        isinstance(e, httpx.NetworkError) or (isinstance(e, PionexAPIError) and e.code == "AUTH_UNAVAILABLE")
    )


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
        # AUTH_UNAVAILABLE 實測約一半機率、最多連續 5 次，所以多試幾次、等短一點；最壞約 11 秒
        stop=stop_after_attempt(6),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
        retry=_retry_safe_read,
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

    async def get_price(self, symbol: str) -> Decimal:
        """最新成交價。合約用 BTC_USDT_PERP 格式。"""
        data = await self._request("GET", "/api/v1/market/tickers", params={"symbol": symbol})
        return Decimal(data["tickers"][0]["close"])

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

    async def get_symbol_info(self, symbol: str) -> list[dict[str, Any]]:
        """取得交易對規則（精度、最小下單量等），也可用來確認交易對是否存在。"""
        data = await self._request(
            "GET",
            "/api/v1/common/symbols",
            params={"symbols": symbol},
        )
        return data.get("symbols", [])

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
        grid_type: str = "arithmetic",
    ) -> dict[str, Any]:
        """建立前驗證網格參數（此端點欄位為 snake_case）。

        Returns:
            包含 min_investment / max_investment / estimate_fee 的驗證結果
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
                    "grid_type": grid_type,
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
        grid_type: str = "arithmetic",
        trigger_price: float | None = None,
        trigger_direction: str | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        close_sell_model: str | None = None,
    ) -> dict[str, Any]:
        """建立現貨網格機器人（此端點欄位為 camelCase）。

        ⚠️ 真實下單，會使用真實資金。建立前務必先呼叫 check_spot_grid_params。

        Args:
            trigger_direction: "up"（價格漲到 trigger_price 才啟動）或 "down"（跌到才啟動）
            close_sell_model: 止盈/止損觸發後的處理：NOT_SELL / TO_QUOTE / TO_USDT

        Returns:
            包含 buOrderId 的 dict
        """
        base, quote = _symbol_to_base_quote(symbol)
        bu_order_data: dict[str, Any] = {
            "top": str(upper_price),
            "bottom": str(lower_price),
            "row": grid_count,
            "gridType": grid_type,
            "quoteTotalInvestment": str(invest_quote),
        }
        if trigger_price is not None:
            bu_order_data["condition"] = str(trigger_price)
            if trigger_direction:
                bu_order_data["conditionDirection"] = "1" if trigger_direction == "up" else "-1"
        if stop_loss is not None:
            bu_order_data["lossStopType"] = "price"
            bu_order_data["lossStop"] = str(stop_loss)
        if take_profit is not None:
            bu_order_data["profitStopType"] = "price"
            bu_order_data["profitStop"] = str(take_profit)
        if close_sell_model:
            bu_order_data["closeSellModel"] = close_sell_model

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

    async def list_bot_orders(self, bu_order_type: str, status: str = "running") -> list[dict[str, Any]]:
        """列出指定類型的機器人，翻完所有分頁。任何一頁失敗就拋例外，不回傳不完整的清單。"""
        params: dict[str, Any] = {"buOrderTypes": bu_order_type, "status": status}
        results: list[dict[str, Any]] = []
        for _ in range(100):
            data = await self._request("GET", "/api/v1/bot/orders", params=params, signed=True)
            results.extend(data.get("results") or [])
            token = data.get("nextPageToken")
            if not token:
                return results
            params = {**params, "pageToken": token}
        raise PionexAPIError(code="PAGINATION", message="機器人清單超過 100 頁")

    async def list_spot_grid_orders(self, status: str = "running") -> list[dict[str, Any]]:
        """列出現貨網格機器人。status: 'running' / 'finished'"""
        return await self.list_bot_orders("spot_grid", status)

    async def cancel_spot_grid(
        self,
        bu_order_id: str,
        close_sell_model: str = "NOT_SELL",
    ) -> dict[str, Any]:
        """關閉現貨網格機器人。⚠️ 不可逆。

        close_sell_model:
            NOT_SELL（預設）：保留機器人內的幣，不賣出
            TO_QUOTE：以市價把幣賣成計價幣（例如 USDT）
            TO_USDT：以市價全部換成 USDT
        """
        return await self._request(
            "POST",
            "/api/v1/bot/orders/spotGrid/cancel",
            body={"buOrderId": bu_order_id, "closeSellModel": close_sell_model},
            signed=True,
        )

    async def extract_spot_grid_profit(self, bu_order_id: str, amount: float) -> dict[str, Any]:
        """提取指定金額的網格利潤到主帳戶（不會關閉機器人）。"""
        return await self._request(
            "POST",
            "/api/v1/bot/orders/spotGrid/profit",
            body={"buOrderId": bu_order_id, "amount": str(amount)},
            signed=True,
        )

    async def adjust_spot_grid(
        self,
        bu_order_id: str,
        upper_price: float | None = None,
        lower_price: float | None = None,
        grid_count: int | None = None,
        quote_invest: float | None = None,
    ) -> dict[str, Any]:
        """調整網格區間 / 網格數，可同時追加投資（body 為扁平結構）。"""
        body: dict[str, Any] = {"buOrderId": bu_order_id}
        if upper_price is not None:
            body["top"] = str(upper_price)
        if lower_price is not None:
            body["bottom"] = str(lower_price)
        if grid_count is not None:
            body["row"] = grid_count
        if quote_invest is not None:
            body["quoteInvest"] = str(quote_invest)

        return await self._request(
            "POST",
            "/api/v1/bot/orders/spotGrid/adjustParams",
            body=body,
            signed=True,
        )

    async def invest_in_spot_grid(self, bu_order_id: str, quote_invest: float) -> dict[str, Any]:
        """對運行中的網格追加投資，不改變區間。"""
        return await self._request(
            "POST",
            "/api/v1/bot/orders/spotGrid/investIn",
            body={"buOrderId": bu_order_id, "quoteInvest": str(quote_invest)},
            signed=True,
        )

    async def get_wallet_balances_full(self) -> dict[str, Any]:
        """全帳戶資產（現貨、機器人、合約），totalInUsdt 為總資產。"""
        return await self._request("GET", "/api/v1/wallet/balancesFull", signed=True)

    # ---- 合約網格 ----
    # 欄位型別對照官方 MCP 套件 @pionex/pionex-trade-mcp 與 Pionex Bot API 文件：
    # 價格與投資額是字串，row、leverage、保證金 amount、reduceNum 是數字。

    async def _futures_grid(self, endpoint: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/api/v1/bot/orders/futuresGrid/{endpoint}", body=body, signed=True)

    @staticmethod
    def futures_grid_create_body(
        base: str, trend: str, leverage: int, top: Any, bottom: Any, row: int, quote_investment: Any,
        grid_type: str = "arithmetic", quote: str = "USDT",
    ) -> dict[str, Any]:
        base = base if base.endswith(".PERP") else f"{base}.PERP"
        return {
            "base": base,
            "quote": quote,
            "buOrderData": {
                "top": str(top),
                "bottom": str(bottom),
                "row": int(row),
                "grid_type": grid_type,
                "trend": trend,
                "leverage": int(leverage),
                "quoteInvestment": str(quote_investment),
            },
        }

    async def get_futures_grid_ai_strategy(self, base: str, trend: str) -> dict[str, Any]:
        base = base if base.endswith(".PERP") else f"{base}.PERP"
        return await self._request("GET", "/api/v1/bot/orders/futuresGrid/aiStrategy",
                                   params={"base": base, "quote": "USDT", "trend": trend}, signed=True)

    async def futures_grid_check_params(self, body: dict[str, Any]) -> dict[str, Any]:
        return await self._futures_grid("checkParams", body)

    async def futures_grid_create(self, body: dict[str, Any]) -> dict[str, Any]:
        return await self._futures_grid("create", body)

    async def get_futures_grid_order(self, bu_order_id: str) -> dict[str, Any]:
        return await self._request(
            "GET", "/api/v1/bot/orders/futuresGrid/order", params={"buOrderId": bu_order_id}, signed=True
        )

    async def futures_grid_cancel(self, bu_order_id: str, close_sell_model: str = "TO_USDT") -> dict[str, Any]:
        return await self._futures_grid("cancel", {"buOrderId": bu_order_id, "closeSellModel": close_sell_model})

    async def futures_grid_pause(self, bu_order_id: str, *, check: bool) -> dict[str, Any]:
        return await self._futures_grid("pauseCheck" if check else "pause",
                                        {"buOrderId": bu_order_id, "mode": "immediate"})

    async def futures_grid_resume(self, bu_order_id: str, *, check: bool) -> dict[str, Any]:
        return await self._futures_grid("resumeCheck" if check else "resume", {"buOrderId": bu_order_id})

    async def futures_grid_margin(self, bu_order_id: str, amount: float, *, add: bool, check: bool) -> dict[str, Any]:
        endpoint = ("addMargin" if add else "reduceMargin") + ("Check" if check else "")
        body: dict[str, Any] = {"buOrderId": bu_order_id, "amount": float(amount)}
        if not check:
            body["coin"] = "USDT"
        return await self._futures_grid(endpoint, body)

    async def futures_grid_reduce(self, bu_order_id: str, reduce_num: int, open_price: str, *,
                                  check: bool) -> dict[str, Any]:
        return await self._futures_grid("reduceCheck" if check else "reduce",
                                        {"buOrderId": bu_order_id, "reduceNum": int(reduce_num), "openPrice": open_price})

    async def futures_grid_invest_in(self, bu_order_id: str, quote_investment: float, open_price: float, *,
                                     check: bool) -> dict[str, Any]:
        return await self._futures_grid("adjustParamsCheck" if check else "adjustParams", {
            "buOrderId": bu_order_id, "type": "invest_in", "extraMargin": False,
            "quoteInvestment": float(quote_investment), "openPrice": float(open_price),
        })
