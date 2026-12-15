"""Claude AI agent。

負責：
1. 接收用戶訊息
2. 透過 Claude Agent SDK（Claude Code）與 Claude 對話，使用訂閱登入的額度，不走 API key 計費
3. 將 tool calls 派發給 PionexClient
4. 寫入操作需確認時，不執行而是回傳待確認動作（由 Telegram 按鈕確認後再執行）
"""
from __future__ import annotations

import json
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKError,
    ResultMessage,
    SdkMcpTool,
    TextBlock,
    create_sdk_mcp_server,
    query,
)

from src.ai.prompts import FUTURES_PROMPT, SYSTEM_PROMPT
from src.ai.tools import FUTURES_TOOLS, TOOLS
from src.futures import futures_write_specs
from src.pionex.client import PionexClient
from src.risk import Allowed, Decision, RiskLimits
from src.writes import Confirm, Proposal, Writes, WriteSpec
from src.utils.exceptions import PionexAPIError
from src.utils.logger import logger

MAX_TOOL_USE_ITERATIONS = 10
SERVER = "pionex"

_ERROR_TEXT = {
    "authentication_failed": "Claude 登入失效，請重新產生 CLAUDE_CODE_OAUTH_TOKEN（claude setup-token）。",
    "billing_error": "Claude 訂閱方案無法使用，請確認登入的帳號有有效訂閱。",
    "rate_limit": "Claude 訂閱額度暫時用完，請稍後再試。",
}


class AIAgent:
    """Claude AI agent，負責解析用戶意圖並調用 Pionex 工具。"""

    def __init__(
        self,
        pionex_client: PionexClient,
        model: str = "claude-opus-5-5",
        confirm_mode: str = "always",
        large_order_threshold: float = 0.0,
        futures: tuple[RiskLimits, frozenset[str]] | None = None,
    ) -> None:
        """futures=(風控上限, 舊 key 的 keyId)。None 代表合約網格功能關閉。"""
        self.pionex = pionex_client
        self.model = model
        p = pionex_client
        self._handlers = {
            "get_market_overview": lambda i: p.get_ticker(i["symbol"]),
            "get_symbol_info": lambda i: p.get_symbol_info(i["symbol"]),
            "get_recent_klines": lambda i: p.get_klines(i["symbol"], i["interval"], i["limit"]),
            "get_account_balance": lambda i: p.get_balance(),
            "get_ai_recommended_grid": lambda i: p.get_spot_grid_ai_strategy(i["symbol"], i["invest_quote"]),
            "validate_grid_params": lambda i: p.check_spot_grid_params(
                i["symbol"], i["upper_price"], i["lower_price"], i["grid_count"], i["invest_quote"],
                i.get("grid_type") or "arithmetic",
            ),
            "list_running_bots": lambda i: p.list_spot_grid_orders(i.get("status") or "running"),
            "get_bot_details": lambda i: p.get_spot_grid_order(i["bu_order_id"]),
        }
        registry = spot_write_specs(p)
        self.tools, self.system = TOOLS, SYSTEM_PROMPT
        if futures:
            registry |= futures_write_specs(p, *futures)
            self.tools, self.system = TOOLS + FUTURES_TOOLS, SYSTEM_PROMPT + FUTURES_PROMPT
            self._handlers |= {
                "list_futures_grids": lambda i: p.list_bot_orders("futures_grid"),
                "get_futures_grid_details": lambda i: p.get_futures_grid_order(i["bu_order_id"]),
                "get_futures_ai_recommended_grid": lambda i: p.get_futures_grid_ai_strategy(i["symbol"], i["trend"]),
            }
        self.writes = Writes(registry, confirm_mode=confirm_mode, large_order_threshold=large_order_threshold)

    async def run_tool(self, tool_name: str, tool_input: dict[str, Any]) -> Any:
        """直接執行唯讀工具，找不到工具時拋 KeyError。寫入一律走 self.writes。"""
        return await self._handlers[tool_name](tool_input)

    async def chat(
        self,
        user_message: str,
        session: str | None = None,
    ) -> tuple[str, str | None, list[Proposal]]:
        """發送訊息給 Claude，工具由 Claude Code 在同一個程序內回呼。

        session 是 Claude Code 的 session id，用來延續對話；None 代表新對話。

        Returns:
            (Claude 最終回應文字, 新的 session id, 待用戶確認的寫入動作)
        """
        pending: list[Proposal] = []
        server = create_sdk_mcp_server(SERVER, tools=[self._sdk_tool(t, pending) for t in self.tools])
        options = ClaudeAgentOptions(
            model=self.model,
            system_prompt=self.system,
            mcp_servers={SERVER: server},
            strict_mcp_config=True,
            # 只給 Pionex 工具：關掉 Bash、讀寫檔案、上網等 Claude Code 內建工具，其他一律拒絕
            tools=[],
            allowed_tools=[f"mcp__{SERVER}__{t['name']}" for t in self.tools],
            permission_mode="dontAsk",
            setting_sources=[],
            max_turns=MAX_TOOL_USE_ITERATIONS,
            resume=session,
            # 容器會從 .env 繼承 ANTHROPIC_API_KEY；清空它，Claude Code 才會用訂閱登入
            env={"ANTHROPIC_API_KEY": ""},
        )

        texts: list[str] = []
        error: str | None = None
        result: ResultMessage | None = None
        try:
            async for msg in query(prompt=user_message, options=options):
                if isinstance(msg, AssistantMessage):
                    texts += [b.text for b in msg.content if isinstance(b, TextBlock)]
                    error = msg.error or error
                elif isinstance(msg, ResultMessage):
                    result = msg
        except ClaudeSDKError as e:
            logger.error(f"Claude Code 執行失敗：{e}")
            if "Not logged in" in str(e) or "/login" in str(e):
                error = "authentication_failed"
            elif not error:
                return "⚠️ Claude 暫時無法回應，請稍後再試或輸入 /reset。", session, pending

        new_session = result.session_id if result else session
        if error:
            logger.error(f"Claude 回應錯誤：{error}")
            return "⚠️ " + _ERROR_TEXT.get(error, f"Claude 暫時無法回應（{error}），請稍後再試。"), new_session, pending
        if result and result.subtype == "error_max_turns":
            logger.warning("達到 tool use 最大迭代次數")
            return "AI 思考時間過長，請簡化問題後再試。", new_session, pending
        text = (result.result if result and result.result else "") or (texts[-1] if texts else "")
        return text or "（無回應）", new_session, pending

    def _sdk_tool(self, spec: dict[str, Any], pending: list[Proposal]) -> SdkMcpTool[Any]:
        name = spec["name"]

        async def handler(args: dict[str, Any]) -> dict[str, Any]:
            logger.info(f"Executing tool: {name} with input: {args}")
            if name in self.writes:
                proposal, text = await self.writes.propose(name, dict(args), source="claude")
                if proposal:
                    pending.append(proposal)
                return {"content": [{"type": "text", "text": text}]}
            content, is_error = await self.execute(name, dict(args))
            return {"content": [{"type": "text", "text": content}], "is_error": is_error}

        return SdkMcpTool(name=name, description=spec["description"], input_schema=spec["input_schema"], handler=handler)

    async def execute(self, name: str, tool_input: dict[str, Any]) -> tuple[str, bool]:
        """執行工具並把結果/錯誤轉成給 Claude 或用戶看的字串。"""
        try:
            result = await self.run_tool(name, tool_input)
            return json.dumps(result, ensure_ascii=False, default=str), False
        except KeyError:
            return f"未知的工具或缺少參數：{name}", True
        except PionexAPIError as e:
            logger.error(f"Pionex API 錯誤：{e}")
            return f"執行失敗：{e}", True
        except Exception as e:
            logger.exception(f"執行 {name} 時發生例外")
            return f"系統錯誤：{type(e).__name__}", True


def spot_write_specs(p: PionexClient) -> dict[str, WriteSpec]:
    async def check_create(i: dict[str, Any]) -> Decision:
        # checkParams 不通過會拋 PionexAPIError，由 Writes 轉成拒絕
        await p.check_spot_grid_params(
            i["symbol"], i["upper_price"], i["lower_price"], i["grid_count"], i["invest_quote"],
            i.get("grid_type") or "arithmetic",
        )
        return Allowed()

    async def create(i: dict[str, Any]) -> Any:
        return await p.create_spot_grid(
            symbol=i["symbol"],
            upper_price=i["upper_price"],
            lower_price=i["lower_price"],
            grid_count=i["grid_count"],
            invest_quote=i["invest_quote"],
            grid_type=i.get("grid_type") or "arithmetic",
            trigger_price=i.get("trigger_price"),
            trigger_direction=i.get("trigger_direction"),
            stop_loss=i.get("stop_loss"),
            take_profit=i.get("take_profit"),
            close_sell_model=i.get("close_sell_model"),
        )

    specs = [
        WriteSpec("create_spot_grid_bot", "建立網格機器人", create, check_create, Confirm.SPOT_LEGACY, "invest_quote"),
        WriteSpec("cancel_bot", "關閉網格機器人",
                  lambda i: p.cancel_spot_grid(i["bu_order_id"], i.get("close_sell_model") or "NOT_SELL"),
                  confirm=Confirm.SPOT_LEGACY),
        WriteSpec("extract_profit", "提取利潤", lambda i: p.extract_spot_grid_profit(i["bu_order_id"], i["amount"]),
                  confirm=Confirm.SPOT_LEGACY),
        WriteSpec("adjust_spot_grid_bot", "調整網格參數", lambda i: p.adjust_spot_grid(
            i["bu_order_id"], i.get("upper_price"), i.get("lower_price"), i.get("grid_count"), i.get("quote_invest"),
        ), confirm=Confirm.SPOT_LEGACY, amount_key="quote_invest"),
        WriteSpec("invest_in_bot", "追加投資", lambda i: p.invest_in_spot_grid(i["bu_order_id"], i["quote_invest"]),
                  confirm=Confirm.SPOT_LEGACY, amount_key="quote_invest"),
    ]
    return {s.name: s for s in specs}
