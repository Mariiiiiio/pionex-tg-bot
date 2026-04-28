"""Claude tool 定義。

這些 tool schema 會傳給 Claude API，讓 Claude 知道有哪些操作可用。
工具的實際執行邏輯在 agent.py 中分發到 PionexClient。
"""
from __future__ import annotations

from typing import Any


TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_market_overview",
        "description": (
            "取得指定交易對的當前市場概況，包含現價、24小時漲跌、最高最低價、成交量。"
            "在推薦網格參數或回應「現在價格多少」類的問題時使用。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "交易對，例如 'BTC_USDT'。注意 Pionex 用底線分隔。",
                },
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "get_recent_klines",
        "description": (
            "取得 K 線歷史資料，用於分析近期價格波動範圍。"
            "在判斷網格區間是否合理時使用。建議用 1H 看短線、1D 看長線。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "交易對"},
                "interval": {
                    "type": "string",
                    "enum": ["1M", "5M", "15M", "1H", "4H", "1D"],
                    "description": "時間框架",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 10,
                    "maximum": 500,
                    "description": "K 線筆數",
                },
            },
            "required": ["symbol", "interval", "limit"],
        },
    },
    {
        "name": "get_account_balance",
        "description": "查詢用戶的 Pionex 帳戶餘額。在建立機器人前確認資金充足。",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_ai_recommended_grid",
        "description": (
            "向 Pionex 後端請求 AI 推薦的現貨網格參數，基於 7/30/180 天回測。"
            "這是最可靠的參數來源，建議在用戶不指定具體參數時優先使用。"
            "回傳會包含 upperPrice、lowerPrice、gridCount、預估年化、最大回撤等資訊。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "交易對"},
                "invest_quote": {
                    "type": "number",
                    "description": "投資金額（USDT）",
                    "minimum": 10,
                },
            },
            "required": ["symbol", "invest_quote"],
        },
    },
    {
        "name": "validate_grid_params",
        "description": (
            "在實際建立機器人前，呼叫 Pionex 的參數驗證 endpoint。"
            "強烈建議：每次建立機器人前都先呼叫此工具。"
            "若驗證失敗會回傳具體錯誤原因。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "upper_price": {"type": "number"},
                "lower_price": {"type": "number"},
                "grid_count": {"type": "integer", "minimum": 2, "maximum": 270},
                "invest_quote": {"type": "number", "minimum": 10},
            },
            "required": [
                "symbol",
                "upper_price",
                "lower_price",
                "grid_count",
                "invest_quote",
            ],
        },
    },
    {
        "name": "create_spot_grid_bot",
        "description": (
            "建立現貨網格機器人。⚠️ 這是真實下單操作，會使用用戶的真實資金。"
            "使用前必須先呼叫 validate_grid_params 確認參數有效。"
            "強烈建議帶 stop_loss 參數（建議設在 lower_price 的 90-95%）。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "upper_price": {"type": "number"},
                "lower_price": {"type": "number"},
                "grid_count": {"type": "integer", "minimum": 2, "maximum": 270},
                "invest_quote": {"type": "number", "minimum": 10},
                "trigger_price": {
                    "type": ["number", "null"],
                    "description": "觸發啟動的價格，留空則立即啟動",
                },
                "stop_loss": {
                    "type": ["number", "null"],
                    "description": "止損價（強烈建議設定）",
                },
            },
            "required": [
                "symbol",
                "upper_price",
                "lower_price",
                "grid_count",
                "invest_quote",
            ],
        },
    },
    {
        "name": "list_running_bots",
        "description": "列出當前運行中的網格機器人。",
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["running", "canceled", "all"],
                },
            },
        },
    },
    {
        "name": "get_bot_details",
        "description": "取得單一網格機器人的詳細狀態，包含當前盈虧、成交次數、運行時間。",
        "input_schema": {
            "type": "object",
            "properties": {
                "bu_order_id": {"type": "string", "description": "機器人 ID"},
            },
            "required": ["bu_order_id"],
        },
    },
    {
        "name": "cancel_bot",
        "description": (
            "取消並關閉網格機器人。⚠️ 此操作不可逆，所有部位會以市價平倉。"
            "執行前務必向用戶確認。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "bu_order_id": {"type": "string"},
            },
            "required": ["bu_order_id"],
        },
    },
    {
        "name": "extract_profit",
        "description": "提取網格機器人累積的利潤到主帳戶（不會關閉機器人）。",
        "input_schema": {
            "type": "object",
            "properties": {
                "bu_order_id": {"type": "string"},
            },
            "required": ["bu_order_id"],
        },
    },
    {
        "name": "adjust_spot_grid_bot",
        "description": (
            "調整運行中的網格機器人的上下限區間，或追加投資金額。"
            "可用於市場走勢改變時，在不停止機器人的情況下重新設定網格範圍。"
            "至少需提供 upper_price、lower_price、invest_increment 其中一項。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "bu_order_id": {"type": "string", "description": "機器人 ID"},
                "upper_price": {
                    "type": ["number", "null"],
                    "description": "新的網格上限價格（選填）",
                },
                "lower_price": {
                    "type": ["number", "null"],
                    "description": "新的網格下限價格（選填）",
                },
                "invest_increment": {
                    "type": ["number", "null"],
                    "description": "追加投資金額 USDT（選填）",
                },
            },
            "required": ["bu_order_id"],
        },
    },
]
