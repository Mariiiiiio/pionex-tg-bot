"""Config 設定載入與 parse_user_ids 驗證測試。"""
from __future__ import annotations

import pytest

from src.config import Settings


def _make_settings(**kwargs) -> Settings:
    """建立測試用 Settings，注入最小必填欄位。"""
    defaults = {
        "telegram_bot_token": "1234567890:AAAA",
        "anthropic_api_key": "sk-ant-test",
        "pionex_api_key": "testkey",
        "pionex_api_secret": "testsecret",
    }
    defaults.update(kwargs)
    return Settings(**defaults)


def test_allowed_user_ids_empty_string():
    s = _make_settings(allowed_user_ids="")
    assert s.allowed_user_ids == []


def test_allowed_user_ids_single():
    s = _make_settings(allowed_user_ids="123456789")
    assert s.allowed_user_ids == [123456789]


def test_allowed_user_ids_comma_separated():
    s = _make_settings(allowed_user_ids="111,222,333")
    assert s.allowed_user_ids == [111, 222, 333]


def test_allowed_user_ids_json_array():
    s = _make_settings(allowed_user_ids="[111, 222]")
    assert s.allowed_user_ids == [111, 222]


def test_allowed_user_ids_explicit_empty():
    s = _make_settings(allowed_user_ids="")
    assert s.allowed_user_ids == []


def test_default_model():
    s = _make_settings()
    assert s.claude_model == "claude-sonnet-4-6"


def test_confirm_mode_default():
    s = _make_settings()
    assert s.confirm_mode == "large_only"
