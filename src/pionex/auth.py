"""Pionex API 簽章工具。

Pionex 使用 HMAC-SHA256 對請求參數簽章。
規則：
1. 將所有 query params 依 key 字母排序
2. 拼接成 key1=val1&key2=val2 格式
3. 用 secret 做 HMAC-SHA256，輸出 hex
4. 放入 PIONEX-SIGNATURE header
"""
from __future__ import annotations

import hashlib
import hmac
import time
from urllib.parse import urlencode


def build_query_string(params: dict[str, str | int | float]) -> str:
    """將 params 依 key 排序後拼接成 query string（不 URL encode）。

    Args:
        params: 參數字典

    Returns:
        排序後的 query string，例如 "key1=val1&key2=val2"
    """
    sorted_items = sorted((k, str(v)) for k, v in params.items())
    return "&".join(f"{k}={v}" for k, v in sorted_items)


def sign(secret: str, payload: str) -> str:
    """使用 HMAC-SHA256 簽章。

    Args:
        secret: API secret
        payload: 待簽章字串

    Returns:
        hex 格式的簽章
    """
    return hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def current_timestamp_ms() -> int:
    """毫秒級時間戳記。"""
    return int(time.time() * 1000)


def build_signed_request(
    api_secret: str,
    method: str,
    path: str,
    params: dict[str, str | int | float] | None = None,
    body: str | None = None,
) -> tuple[dict[str, str], str]:
    """構建已簽章的請求 headers 與 query string。

    Args:
        api_secret: Pionex API secret
        method: HTTP method（GET / POST / DELETE）
        path: API path（例如 /api/v1/trade/order）
        params: query params
        body: JSON body 字串（POST/DELETE 用）

    Returns:
        (headers dict, query string)
    """
    params = dict(params or {})
    params["timestamp"] = current_timestamp_ms()

    query_string = build_query_string(params)

    # Pionex 簽章格式：METHOD + path + "?" + queryString + body
    payload = f"{method.upper()}{path}?{query_string}"
    if body:
        payload += body

    signature = sign(api_secret, payload)

    headers = {
        "PIONEX-SIGNATURE": signature,
        "Content-Type": "application/json",
    }

    return headers, query_string
