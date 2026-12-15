"""錄製 Pionex 唯讀端點的真實回應，存成契約測試素材。

只打 GET，不會下單。輸出到 tests/fixtures/pionex/（已被 .gitignore 排除，含帳戶資料，不要 commit）。

    .venv/bin/python -m scripts.record_fixtures
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from src.config import settings
from src.pionex.client import PionexClient
from src.utils.exceptions import PionexAPIError

OUT = Path("tests/fixtures/pionex")

# (檔名, path, params, 是否簽章)
ENDPOINTS = [
    ("futures_grid_ai_strategy_btc_long", "/api/v1/bot/orders/futuresGrid/aiStrategy",
     {"base": "BTC.PERP", "quote": "USDT", "trend": "long"}, True),
    ("arbitrage_products_usdt", "/api/v1/earn/arbitrage/fetchProducts", {"coin": "USDT"}, True),
    ("arbitrage_user_balances", "/api/v1/earn/arbitrage/fetchUserBalances", {}, True),
    ("futures_account_detail", "/uapi/v1/account/detail", {}, True),
    ("wallet_balances_full", "/api/v1/wallet/balancesFull", {}, True),
    ("symbols_perp", "/api/v1/common/symbols", {"type": "PERP"}, False),
    ("funding_rates", "/api/v1/market/fundingRates", {}, False),
    ("bot_orders_finished", "/api/v1/bot/orders", {"status": "finished"}, True),
    ("bot_orders_running", "/api/v1/bot/orders", {"status": "running"}, True),
    ("bot_orders_running_spot_grid", "/api/v1/bot/orders", {"status": "running", "buOrderTypes": "spot_grid"}, True),
    ("futures_positions", "/uapi/v1/account/positions", {}, True),
    ("futures_open_orders", "/uapi/v1/trade/openOrders", {}, True),
    ("futures_triggers", "/uapi/v1/trade/allTriggers", {"limit": 100}, True),
    ("futures_history_orders", "/uapi/v1/trade/historyOrders", {}, True),
]


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    async with PionexClient(settings.pionex_api_key, settings.pionex_api_secret, settings.pionex_base_url) as c:
        for name, path, params, signed in ENDPOINTS:
            try:
                data = {"ok": True, "data": await c._request("GET", path, params=params or None, signed=signed)}
            except PionexAPIError as e:
                data = {"ok": False, "code": str(e.code), "message": e.api_message, "raw": e.raw}
            (OUT / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))
            print(f"{'✅' if data['ok'] else '❌'} {name}" + ("" if data["ok"] else f"  {data['code']} {data['message']}"))


if __name__ == "__main__":
    asyncio.run(main())
