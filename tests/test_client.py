"""PionexClient 基本行為測試（使用 httpx mock，不打真實 API）。"""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from src.pionex.client import PionexClient
from src.utils.exceptions import PionexAPIError


@pytest.fixture
def client():
    return PionexClient(api_key="testkey", api_secret="testsecret")


@pytest.mark.asyncio
async def test_get_ticker_success(client):
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "result": True,
        "data": {"tickers": [{"symbol": "BTC_USDT", "close": "50000"}]},
    }

    with patch.object(client._client, "request", new_callable=AsyncMock) as mock_req:
        mock_req.return_value = mock_response
        result = await client.get_ticker("BTC_USDT")

    assert result == {"tickers": [{"symbol": "BTC_USDT", "close": "50000"}]}


@pytest.mark.asyncio
async def test_api_error_raises(client):
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "result": False,
        "code": "INVALID_SYMBOL",
        "message": "Symbol not found",
    }

    with patch.object(client._client, "request", new_callable=AsyncMock) as mock_req:
        mock_req.return_value = mock_response
        with pytest.raises(PionexAPIError) as exc_info:
            await client.get_ticker("INVALID")

    assert "INVALID_SYMBOL" in str(exc_info.value)


@pytest.mark.asyncio
async def test_get_klines_extracts_list(client):
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "result": True,
        "data": {"klines": [{"open": "48000", "close": "50000"}]},
    }

    with patch.object(client._client, "request", new_callable=AsyncMock) as mock_req:
        mock_req.return_value = mock_response
        result = await client.get_klines("BTC_USDT", interval="1H", limit=10)

    assert isinstance(result, list)
    assert result[0]["close"] == "50000"
