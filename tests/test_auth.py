"""簽章工具的基本測試。"""
from __future__ import annotations
from unittest.mock import patch

from src.pionex.auth import build_query_string, build_signed_request, sign


def test_build_query_string_sorted():
    """params 應該依 key 字母排序。"""
    params = {"symbol": "BTC_USDT", "limit": 100, "interval": "1H"}
    result = build_query_string(params)
    assert result == "interval=1H&limit=100&symbol=BTC_USDT"


def test_build_query_string_empty():
    """空 dict 回傳空字串。"""
    assert build_query_string({}) == ""


def test_sign_deterministic():
    """相同輸入應該產生相同簽章。"""
    secret = "test_secret"
    # 正確格式：METHOD + path + "?" + queryString
    payload = "GET/api/v1/market/tickers?symbol=BTC_USDT&timestamp=1700000000000"

    sig1 = sign(secret, payload)
    sig2 = sign(secret, payload)

    assert sig1 == sig2
    assert len(sig1) == 64
    assert all(c in "0123456789abcdef" for c in sig1)


def test_sign_different_secrets():
    """不同 secret 產生不同簽章。"""
    payload = "test"
    assert sign("secret1", payload) != sign("secret2", payload)


def test_build_signed_request_payload_has_question_mark():
    """簽章 payload 必須包含 ? 分隔 path 與 query string（Pionex 規格）。"""
    captured = {}

    with patch("src.pionex.auth.sign", side_effect=lambda secret, payload: captured.update({"payload": payload}) or "fakesig"):
        with patch("src.pionex.auth.current_timestamp_ms", return_value=1700000000000):
            build_signed_request("secret", "GET", "/api/v1/account/balances")

    assert "?" in captured["payload"]
    assert captured["payload"].startswith("GET/api/v1/account/balances?")


def test_build_signed_request_post_includes_body():
    """POST 簽章 payload 應包含 request body。"""
    captured = {}

    with patch("src.pionex.auth.sign", side_effect=lambda secret, payload: captured.update({"payload": payload}) or "fakesig"):
        with patch("src.pionex.auth.current_timestamp_ms", return_value=1700000000000):
            build_signed_request("secret", "POST", "/api/v1/trade/bot/spotGrid/order", body='{"symbol":"BTC_USDT"}')

    assert '{"symbol":"BTC_USDT"}' in captured["payload"]
