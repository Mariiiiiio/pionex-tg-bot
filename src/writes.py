"""所有寫入動作的共用流程：提案 → 確認 → 執行，每一步寫入稽核紀錄。

每個寫入動作是 REGISTRY 裡的一筆 WriteSpec。新增動作只要加一筆，
check、風控、確認、稽核都由 Writes 統一處理，沒有辦法跳過。
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import httpx

from src import audit
from src.risk import Allowed, Decision, Rejected
from src.utils.logger import logger

PENDING_NOTICE = "等待用戶按鈕確認：尚未執行。請告訴用戶點擊訊息下方的「✅ 確認執行」按鈕。"


class Confirm(Enum):
    BUTTON = "button"          # 一律要按鈕
    SPOT_LEGACY = "spot"       # 依 CONFIRM_MODE / LARGE_ORDER_THRESHOLD_USDT


Params = dict[str, Any]


@dataclass(frozen=True)
class WriteSpec:
    name: str
    label: str
    execute: Callable[[Params], Awaitable[Any]]
    # 執行前檢查：呼叫 Pionex 的 check 端點並跑風控。提案時跑一次，按確認時再跑一次
    preflight: Callable[[Params], Awaitable[Decision]] | None = None
    confirm: Confirm = Confirm.BUTTON
    amount_key: str | None = None  # SPOT_LEGACY 判斷是否達門檻用


@dataclass
class Proposal:
    id: str
    spec: WriteSpec
    params: Params
    source: str
    expires_at: float


@dataclass
class Outcome:
    ok: bool
    text: str
    unknown: bool = False


@dataclass
class Writes:
    registry: dict[str, WriteSpec]
    confirm_mode: str = "always"
    large_order_threshold: float = 0.0
    proposal_ttl_s: float = 300
    audit_path: Any = audit.AUDIT_PATH
    pending: dict[str, Proposal] = field(default_factory=dict)
    # ponytail: 全域一把鎖，所有寫入排隊執行。單一帳戶、低頻操作，不需要更細的鎖
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def __contains__(self, name: str) -> bool:
        return name in self.registry

    def _needs_button(self, spec: WriteSpec, params: Params) -> bool:
        if spec.confirm is Confirm.BUTTON:
            return True
        if self.confirm_mode == "never":
            return False
        if self.confirm_mode == "always" or spec.name == "cancel_bot":
            return True
        amount = params.get(spec.amount_key or "", 0) or 0
        return float(amount) >= self.large_order_threshold

    async def _preflight(self, spec: WriteSpec, params: Params) -> Decision:
        if spec.preflight is None:
            return Allowed()
        try:
            return await spec.preflight(params)
        except Exception as e:
            return Rejected((f"檢查失敗：{e}",))

    async def propose(self, name: str, params: Params, *, source: str) -> tuple[Proposal | None, str]:
        """回傳 (需要按鈕的提案, 給 Claude 看的結果)。不需要按鈕的動作會直接執行。"""
        spec = self.registry[name]
        decision = await self._preflight(spec, params)
        if isinstance(decision, Rejected):
            audit.append({"event": "rejected", "action": name, "params": params, "source": source,
                          "reasons": decision.reasons}, self.audit_path)
            return None, "已拒絕，未執行：" + "；".join(decision.reasons)

        if not self._needs_button(spec, params):
            outcome = await self._run(spec, params, source=source, recheck=False)
            return None, outcome.text

        p = Proposal(uuid.uuid4().hex[:8], spec, params, source, time.time() + self.proposal_ttl_s)
        self.pending[p.id] = p
        audit.append({"event": "proposed", "id": p.id, "action": name, "params": params, "source": source},
                     self.audit_path)
        return p, PENDING_NOTICE

    def discard(self, proposal_id: str) -> Proposal | None:
        p = self.pending.pop(proposal_id, None)
        if p:
            audit.append({"event": "declined", "id": p.id, "action": p.spec.name}, self.audit_path)
        return p

    async def commit(self, proposal_id: str, *, actor: str) -> Outcome:
        p = self.pending.pop(proposal_id, None)
        if p is None:
            return Outcome(False, "此確認已失效（已處理過或 bot 已重啟），請重新下指令。")
        if time.time() > p.expires_at:
            audit.append({"event": "expired", "id": p.id, "action": p.spec.name}, self.audit_path)
            return Outcome(False, "此確認已過期，價格可能已變動，請重新下指令。")
        return await self._run(p.spec, p.params, source=f"{p.source}/{actor}", recheck=True, proposal_id=p.id)

    async def _run(self, spec: WriteSpec, params: Params, *, source: str, recheck: bool,
                   proposal_id: str | None = None) -> Outcome:
        run_id = proposal_id or uuid.uuid4().hex[:8]
        async with self._lock:
            if recheck:
                decision = await self._preflight(spec, params)
                if isinstance(decision, Rejected):
                    audit.append({"event": "rejected", "id": run_id, "action": spec.name, "params": params,
                                  "source": source, "reasons": decision.reasons, "at": "commit"}, self.audit_path)
                    return Outcome(False, "確認時重新檢查未通過，未執行：" + "；".join(decision.reasons))

            audit.append({"event": "executing", "id": run_id, "action": spec.name, "params": params,
                          "source": source}, self.audit_path)
            try:
                result = await spec.execute(params)
            except (httpx.TimeoutException, httpx.NetworkError) as e:
                # 請求可能已送達 Pionex，不能當作失敗，也不能重送
                audit.append({"event": "result", "id": run_id, "status": "unknown", "error": repr(e)}, self.audit_path)
                return Outcome(False, f"網路中斷，無法確認「{spec.label}」是否已執行。請到 Pionex 確認後再操作。",
                               unknown=True)
            except Exception as e:
                logger.error(f"{spec.name} 執行失敗：{e}")
                audit.append({"event": "result", "id": run_id, "status": "error", "error": str(e)}, self.audit_path)
                return Outcome(False, f"執行失敗：{e}")

            audit.append({"event": "result", "id": run_id, "status": "ok", "response": result}, self.audit_path)
            return Outcome(True, json.dumps(result, ensure_ascii=False, default=str))
