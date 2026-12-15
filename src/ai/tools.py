"""Claude tool 定義。

這些 tool schema 會傳給 Claude API，讓 Claude 知道有哪些操作可用。
工具的實際執行邏輯在 agent.py 中分發到 PionexClient。
"""
from __future__ import annotations

from typing import Any

_BOT_ID = {"type": "string", "description": "機器人 ID（buOrderId）"}
_CLOSE_SELL_MODEL = {
    "type": "string",
    "enum": ["NOT_SELL", "TO_QUOTE", "TO_USDT"],
    "description": "NOT_SELL=保留幣不賣（預設）；TO_QUOTE=市價賣成計價幣；TO_USDT=市價全部換成 USDT",
}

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
        "name": "get_symbol_info",
        "description": (
            "取得交易對規則（價格/數量精度、最小下單金額），回傳空清單代表交易對不存在。"
            "用戶給的交易對名稱可疑時，或需要確認最小投資額時使用。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {"symbol": {"type": "string", "description": "交易對，例如 'BTC_USDT'"}},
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
        "description": "查詢用戶的 Pionex 帳戶餘額。在建立機器人或追加投資前確認資金充足。",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_ai_recommended_grid",
        "description": (
            "向 Pionex 後端請求 AI 推薦的現貨網格參數，基於歷史回測。"
            "這是最可靠的參數來源，建議在用戶不指定具體參數時優先使用。"
            "回傳會包含上下限、網格數、預估年化、最大回撤等資訊。"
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
            "在實際建立機器人前，呼叫 Pionex 的參數驗證 endpoint，"
            "回傳最小/最大投資額與預估手續費。每次建立機器人前都要先呼叫。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "upper_price": {"type": "number"},
                "lower_price": {"type": "number"},
                "grid_count": {"type": "integer", "minimum": 2, "maximum": 200},
                "invest_quote": {"type": "number", "minimum": 10},
                "grid_type": {"type": "string", "enum": ["arithmetic", "geometric"]},
            },
            "required": ["symbol", "upper_price", "lower_price", "grid_count", "invest_quote"],
        },
    },
    {
        "name": "create_spot_grid_bot",
        "description": (
            "建立現貨網格機器人。⚠️ 真實下單，使用用戶的真實資金。"
            "只能在用戶明確確認參數後呼叫。系統會在建立前自動再驗證一次參數。"
            "強烈建議帶 stop_loss（建議設在 lower_price 的 90-95%）。"
            "若回傳「等待用戶按鈕確認」，代表尚未執行，請用戶點擊確認按鈕，不要重複呼叫。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "upper_price": {"type": "number"},
                "lower_price": {"type": "number"},
                "grid_count": {"type": "integer", "minimum": 2, "maximum": 200},
                "invest_quote": {"type": "number", "minimum": 10},
                "grid_type": {
                    "type": "string",
                    "enum": ["arithmetic", "geometric"],
                    "description": "arithmetic=等差（預設）；geometric=等比，適合區間很寬的情況",
                },
                "trigger_price": {
                    "type": ["number", "null"],
                    "description": "價格到達此值才啟動，留空則立即啟動",
                },
                "trigger_direction": {
                    "type": ["string", "null"],
                    "enum": ["up", "down", None],
                    "description": "有 trigger_price 時必填：up=漲到觸發價才啟動，down=跌到觸發價才啟動",
                },
                "stop_loss": {"type": ["number", "null"], "description": "止損價（強烈建議設定）"},
                "take_profit": {"type": ["number", "null"], "description": "止盈價（選填）"},
                "close_sell_model": {
                    **_CLOSE_SELL_MODEL,
                    "description": "止盈/止損觸發後如何處理持幣。" + _CLOSE_SELL_MODEL["description"],
                },
            },
            "required": ["symbol", "upper_price", "lower_price", "grid_count", "invest_quote"],
        },
    },
    {
        "name": "list_running_bots",
        "description": "列出網格機器人。status=running 看運行中，finished 看已結束的。",
        "input_schema": {
            "type": "object",
            "properties": {"status": {"type": "string", "enum": ["running", "finished"]}},
        },
    },
    {
        "name": "get_bot_details",
        "description": (
            "取得單一網格機器人的詳細狀態，包含盈虧、可提取利潤、成交次數、運行時間。"
            "提取利潤前要先用它查可提取金額。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {"bu_order_id": _BOT_ID},
            "required": ["bu_order_id"],
        },
    },
    {
        "name": "cancel_bot",
        "description": (
            "關閉網格機器人。⚠️ 不可逆。用 close_sell_model 決定持幣處理方式，"
            "呼叫前必須向用戶說明並確認選哪一種。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {"bu_order_id": _BOT_ID, "close_sell_model": _CLOSE_SELL_MODEL},
            "required": ["bu_order_id", "close_sell_model"],
        },
    },
    {
        "name": "extract_profit",
        "description": (
            "從網格機器人提取指定金額的已實現利潤到主帳戶（不會關閉機器人）。"
            "先用 get_bot_details 查可提取金額，amount 不可超過該值。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "bu_order_id": _BOT_ID,
                "amount": {"type": "number", "exclusiveMinimum": 0, "description": "提取金額（計價幣）"},
            },
            "required": ["bu_order_id", "amount"],
        },
    },
    {
        "name": "adjust_spot_grid_bot",
        "description": (
            "調整運行中網格的上下限、網格數，可同時追加投資，不需停止機器人。"
            "至少提供 upper_price、lower_price、grid_count、quote_invest 其中一項。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "bu_order_id": _BOT_ID,
                "upper_price": {"type": ["number", "null"], "description": "新的上限價格"},
                "lower_price": {"type": ["number", "null"], "description": "新的下限價格"},
                "grid_count": {"type": ["integer", "null"], "minimum": 2, "description": "新的網格數"},
                "quote_invest": {"type": ["number", "null"], "description": "同時追加的投資金額（USDT）"},
            },
            "required": ["bu_order_id"],
        },
    },
    {
        "name": "invest_in_bot",
        "description": "對運行中的網格追加投資，不改變區間。追加前先確認餘額足夠。",
        "input_schema": {
            "type": "object",
            "properties": {
                "bu_order_id": _BOT_ID,
                "quote_invest": {"type": "number", "exclusiveMinimum": 0, "description": "追加金額（USDT）"},
            },
            "required": ["bu_order_id", "quote_invest"],
        },
    },
]


FUTURES_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_futures_grids",
        "description": "列出運行中（含暫停）的合約網格機器人。",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_futures_grid_details",
        "description": "取得單一合約網格的詳情：區間、槓桿、方向、持倉、保證金、強平估計價、累計資金費。",
        "input_schema": {"type": "object", "properties": {"bu_order_id": _BOT_ID}, "required": ["bu_order_id"]},
    },
    {
        "name": "get_futures_ai_recommended_grid",
        "description": "取得 Pionex AI 推薦的合約網格區間與格數。方向用訊號給的 trend。",
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "幣種，例如 BTC、TSLAX"},
                "trend": {"type": "string", "enum": ["long", "short", "no_trend"]},
            },
            "required": ["symbol", "trend"],
        },
    },
    {
        "name": "futures_grid_create",
        "description": (
            "依訊號開合約網格。必須帶 signal_id；trend 必須等於訊號方向，leverage 不能高於訊號建議。"
            "系統會自動檢查名目上限、強平距離、幣種白名單，不通過會回傳拒絕原因。"
            "通過後需用戶按鈕確認才會開倉。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "signal_id": {"type": "string", "description": "訊號 ID"},
                "trend": {"type": "string", "enum": ["long", "short", "no_trend"]},
                "leverage": {"type": "integer", "minimum": 1, "maximum": 10},
                "top": {"type": "string", "description": "網格上限價格"},
                "bottom": {"type": "string", "description": "網格下限價格"},
                "row": {"type": "integer", "minimum": 2, "description": "網格數"},
                "quote_investment": {"type": "string", "description": "投資額 USDT（保證金，不含槓桿），最多 2 位小數"},
            },
            "required": ["signal_id", "trend", "leverage", "top", "bottom", "row", "quote_investment"],
        },
    },
    {
        "name": "futures_grid_cancel",
        "description": "關閉合約網格：平倉並換成 USDT。不可逆，需用戶按鈕確認。",
        "input_schema": {"type": "object", "properties": {"bu_order_id": _BOT_ID}, "required": ["bu_order_id"]},
    },
    {
        "name": "futures_grid_pause",
        "description": "立即暫停合約網格（停止掛單）。需用戶按鈕確認。",
        "input_schema": {"type": "object", "properties": {"bu_order_id": _BOT_ID}, "required": ["bu_order_id"]},
    },
    {
        "name": "futures_grid_resume",
        "description": "恢復已暫停的合約網格。系統會檢查恢復後的強平距離。需用戶按鈕確認。",
        "input_schema": {"type": "object", "properties": {"bu_order_id": _BOT_ID}, "required": ["bu_order_id"]},
    },
    {
        "name": "futures_grid_add_margin",
        "description": "追加保證金（USDT），會降低強平風險，但計入 10% 名目上限。需用戶按鈕確認。",
        "input_schema": {
            "type": "object",
            "properties": {"bu_order_id": _BOT_ID, "amount": {"type": "number", "exclusiveMinimum": 0}},
            "required": ["bu_order_id", "amount"],
        },
    },
    {
        "name": "futures_grid_reduce_margin",
        "description": "減少保證金（USDT）。減少後強平距離低於 15% 會被拒絕。需用戶按鈕確認。",
        "input_schema": {
            "type": "object",
            "properties": {"bu_order_id": _BOT_ID, "amount": {"type": "number", "exclusiveMinimum": 0}},
            "required": ["bu_order_id", "amount"],
        },
    },
]
