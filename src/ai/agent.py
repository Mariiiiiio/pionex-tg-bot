"""Claude AI agent。

負責：
1. 接收用戶訊息
2. 與 Claude API 對話（含 tool use 循環）
3. 將 tool calls 派發給 PionexClient
4. 將最終回應傳回給 telegram handler
"""
from __future__ import annotations

from typing import Any

from anthropic import AsyncAnthropic
from anthropic.types import Message

from src.ai.prompts import SYSTEM_PROMPT
from src.ai.tools import TOOLS
from src.pionex.client import PionexClient
from src.utils.exceptions import PionexAPIError
from src.utils.logger import logger


MAX_TOOL_USE_ITERATIONS = 10


class AIAgent:
    """Claude AI agent，負責解析用戶意圖並調用 Pionex 工具。"""

    def __init__(
        self,
        anthropic_api_key: str,
        pionex_client: PionexClient,
        model: str = "claude-opus-4-7",
    ) -> None:
        self.client = AsyncAnthropic(api_key=anthropic_api_key)
        self.pionex = pionex_client
        self.model = model

    async def chat(
        self,
        user_message: str,
        history: list[dict[str, Any]] | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        """發送訊息給 Claude 並執行 tool use 循環。

        Args:
            user_message: 用戶輸入
            history: 既有對話歷史（messages 格式）

        Returns:
            (Claude 最終回應文字, 更新後的對話歷史)
        """
        messages: list[dict[str, Any]] = list(history or [])
        messages.append({"role": "user", "content": user_message})

        for iteration in range(MAX_TOOL_USE_ITERATIONS):
            logger.debug(f"AI iteration {iteration + 1}")

            response: Message = await self.client.messages.create(
                model=self.model,
                max_tokens=4096,
                system=SYSTEM_PROMPT,
                tools=TOOLS,
                messages=messages,
            )

            assistant_content: list[dict[str, Any]] = []
            tool_results: list[dict[str, Any]] = []

            for block in response.content:
                if block.type == "text":
                    assistant_content.append({"type": "text", "text": block.text})
                elif block.type == "tool_use":
                    assistant_content.append(
                        {
                            "type": "tool_use",
                            "id": block.id,
                            "name": block.name,
                            "input": block.input,
                        }
                    )
                    tool_result = await self._execute_tool(block.name, block.input)
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": tool_result,
                        }
                    )

            messages.append({"role": "assistant", "content": assistant_content})

            if response.stop_reason == "end_turn" or not tool_results:
                final_text = "".join(
                    b["text"] for b in assistant_content if b["type"] == "text"
                )
                return final_text or "（無回應）", messages

            messages.append({"role": "user", "content": tool_results})

        logger.warning("達到 tool use 最大迭代次數")
        return "AI 思考時間過長，請簡化問題後再試。", messages

    async def _execute_tool(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
    ) -> str:
        """派發 tool call 到對應的 Pionex 方法。"""
        logger.info(f"Executing tool: {tool_name} with input: {tool_input}")

        try:
            if tool_name == "get_market_overview":
                result = await self.pionex.get_ticker(tool_input["symbol"])
            elif tool_name == "get_recent_klines":
                result = await self.pionex.get_klines(
                    symbol=tool_input["symbol"],
                    interval=tool_input["interval"],
                    limit=tool_input["limit"],
                )
            elif tool_name == "get_account_balance":
                result = await self.pionex.get_balance()
            elif tool_name == "get_ai_recommended_grid":
                result = await self.pionex.get_spot_grid_ai_strategy(
                    symbol=tool_input["symbol"],
                    invest_quote=tool_input["invest_quote"],
                )
            elif tool_name == "validate_grid_params":
                result = await self.pionex.check_spot_grid_params(
                    symbol=tool_input["symbol"],
                    upper_price=tool_input["upper_price"],
                    lower_price=tool_input["lower_price"],
                    grid_count=tool_input["grid_count"],
                    invest_quote=tool_input["invest_quote"],
                )
            elif tool_name == "create_spot_grid_bot":
                result = await self.pionex.create_spot_grid(
                    symbol=tool_input["symbol"],
                    upper_price=tool_input["upper_price"],
                    lower_price=tool_input["lower_price"],
                    grid_count=tool_input["grid_count"],
                    invest_quote=tool_input["invest_quote"],
                    trigger_price=tool_input.get("trigger_price"),
                    stop_loss=tool_input.get("stop_loss"),
                )
            elif tool_name == "list_running_bots":
                result = await self.pionex.list_spot_grid_orders(
                    status=tool_input.get("status", "running"),
                )
            elif tool_name == "get_bot_details":
                result = await self.pionex.get_spot_grid_order(tool_input["bu_order_id"])
            elif tool_name == "cancel_bot":
                result = await self.pionex.cancel_spot_grid(tool_input["bu_order_id"])
            elif tool_name == "extract_profit":
                result = await self.pionex.extract_spot_grid_profit(tool_input["bu_order_id"])
            elif tool_name == "adjust_spot_grid_bot":
                result = await self.pionex.adjust_spot_grid(
                    bu_order_id=tool_input["bu_order_id"],
                    upper_price=tool_input.get("upper_price"),
                    lower_price=tool_input.get("lower_price"),
                    invest_increment=tool_input.get("invest_increment"),
                )
            else:
                return f"未知的工具：{tool_name}"

            return str(result)

        except PionexAPIError as e:
            logger.error(f"Pionex API 錯誤：{e}")
            return f"執行失敗：{e}"
        except Exception as e:
            logger.exception(f"執行 {tool_name} 時發生例外")
            return f"系統錯誤：{type(e).__name__}: {e}"
