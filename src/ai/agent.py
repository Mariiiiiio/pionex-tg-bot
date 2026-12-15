"""Claude AI agent。

負責：
1. 接收用戶訊息
2. 與 Claude API 對話（含 tool use 循環）
3. 將 tool calls 派發給 PionexClient
4. 寫入操作需確認時，不執行而是回傳待確認動作（由 Telegram 按鈕確認後再執行）
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from anthropic import AsyncAnthropic

from src.ai.prompts import FUTURES_PROMPT, SYSTEM_PROMPT
from src.ai.tools import FUTURES_TOOLS, TOOLS
from src.futures import futures_write_specs
from src.pionex.client import PionexClient
from src.risk import Allowed, Decision, RiskLimits
from src.writes import Confirm, Proposal, Writes, WriteSpec
from src.utils.exceptions import PionexAPIError
from src.utils.logger import logger

MAX_TOOL_USE_ITERATIONS = 10
MAX_HISTORY_MESSAGES = 20


# 這些模型支援 server-side refusal fallback（其他模型不送此參數）
_FALLBACK_MODEL_PREFIXES = ("claude-opus-5", "claude-fable-5", "claude-sonnet-5-5")


def trim_history(messages: list[dict[str, Any]], limit: int = MAX_HISTORY_MESSAGES) -> list[dict[str, Any]]:
    """保留最近的對話，並移除所有 thinking 區塊。

    - 從純文字的 user 訊息開始切，避免開頭是沒有對應 tool_use 的 tool_result（API 會 400）
    - thinking 區塊綁定原始對話前綴，截斷歷史後重送會被拒，所以跨回合一律不保留
    """
    start = max(len(messages) - limit, 0)
    while start < len(messages) and not isinstance(messages[start].get("content"), str):
        start += 1
    trimmed = []
    for msg in messages[start:]:
        content = msg["content"]
        if isinstance(content, list):
            content = [b for b in content if _block_type(b) not in ("thinking", "redacted_thinking")]
            if not content:
                continue
        trimmed.append({"role": msg["role"], "content": content})
    return trimmed


def _block_type(block: Any) -> str:
    return block.get("type") if isinstance(block, dict) else getattr(block, "type", "")


class AIAgent:
    """Claude AI agent，負責解析用戶意圖並調用 Pionex 工具。"""

    def __init__(
        self,
        anthropic_api_key: str,
        pionex_client: PionexClient,
        model: str = "claude-opus-5-5",
        confirm_mode: str = "always",
        large_order_threshold: float = 0.0,
        futures: tuple[RiskLimits, frozenset[str]] | None = None,
    ) -> None:
        """futures=(風控上限, 舊 key 的 keyId)。None 代表合約網格功能關閉。"""
        self.client = AsyncAnthropic(api_key=anthropic_api_key)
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
        history: list[dict[str, Any]] | None = None,
    ) -> tuple[str, list[dict[str, Any]], list[Proposal]]:
        """發送訊息給 Claude 並執行 tool use 循環。

        Returns:
            (Claude 最終回應文字, 更新後的對話歷史, 待用戶確認的寫入動作)
        """
        messages: list[dict[str, Any]] = list(history or [])
        messages.append({"role": "user", "content": user_message})
        pending: list[Proposal] = []

        extra: dict[str, Any] = {}
        if self.model.startswith(_FALLBACK_MODEL_PREFIXES):
            extra = {
                "extra_headers": {"anthropic-beta": "server-side-fallback-2026-07-01"},
                "extra_body": {"fallbacks": "default"},
            }

        for iteration in range(MAX_TOOL_USE_ITERATIONS):
            logger.debug(f"AI iteration {iteration + 1}")

            response = await self.client.messages.create(
                model=self.model,
                max_tokens=16000,
                system=self.system,
                tools=self.tools,
                messages=messages,
                cache_control={"type": "ephemeral"},
                **extra,
            )
            # 整包 content 原樣接回（含 thinking 區塊），回合內保持 append-only
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                return "⚠️ 這個請求被 Claude 的安全機制拒絕，請換個說法。", trim_history(messages), pending

            tool_blocks = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not tool_blocks:
                text = "".join(b.text for b in response.content if b.type == "text")
                return text or "（無回應）", trim_history(messages), pending

            results = await asyncio.gather(*(self._call_tool(b, pending) for b in tool_blocks))
            messages.append({"role": "user", "content": list(results)})

        logger.warning("達到 tool use 最大迭代次數")
        return "AI 思考時間過長，請簡化問題後再試。", trim_history(messages), pending

    async def _call_tool(self, block: Any, pending: list[Proposal]) -> dict[str, Any]:
        name, tool_input = block.name, dict(block.input)
        logger.info(f"Executing tool: {name} with input: {tool_input}")

        if name in self.writes:
            proposal, text = await self.writes.propose(name, tool_input, source="claude")
            if proposal:
                pending.append(proposal)
            return {"type": "tool_result", "tool_use_id": block.id, "content": text}

        content, is_error = await self.execute(name, tool_input)
        return {"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": is_error}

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
