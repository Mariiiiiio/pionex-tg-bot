"""合約網格風控。純函式，不碰網路，所有金額用 Decimal。

每個會動到合約部位的寫入動作，都先轉成 Exposure，再交給 evaluate() 判斷。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

Trend = Literal["long", "short", "no_trend"]


@dataclass(frozen=True)
class RiskLimits:
    max_leverage: int = 10
    max_notional_pct: Decimal = Decimal("0.10")
    min_liq_distance: Decimal = Decimal("0.15")
    allowed_symbols: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Exposure:
    """一個寫入動作造成的曝險變化。

    notional_delta > 0 代表增加曝險（開倉、加碼），受名目上限與幣種白名單約束。
    check_liquidation 為 True 時，必須帶 price 與對應方向的強平估計值。
    """

    symbol: str
    notional_delta: Decimal
    trend: Trend | None = None
    leverage: int | None = None
    signal_trend: Trend | None = None
    signal_leverage: int | None = None
    check_liquidation: bool = False
    price: Decimal | None = None
    liq_down: Decimal | None = None
    liq_up: Decimal | None = None


@dataclass(frozen=True)
class AccountSnapshot:
    total_usdt: Decimal
    bot_notional: Decimal
    complete: bool


@dataclass(frozen=True)
class Allowed:
    pass


@dataclass(frozen=True)
class Rejected:
    reasons: tuple[str, ...]


Decision = Allowed | Rejected


def evaluate(p: Exposure, a: AccountSnapshot, lim: RiskLimits) -> Decision:
    reasons: list[str] = []

    if p.leverage is not None and p.leverage > lim.max_leverage:
        reasons.append(f"槓桿 {p.leverage}x 超過上限 {lim.max_leverage}x")
    if p.signal_trend is not None and p.trend != p.signal_trend:
        reasons.append(f"方向 {p.trend} 與訊號 {p.signal_trend} 不一致")
    if p.signal_leverage is not None and p.leverage is not None and p.leverage > p.signal_leverage:
        reasons.append(f"槓桿 {p.leverage}x 高於訊號建議 {p.signal_leverage}x")

    if p.notional_delta > 0:
        if p.symbol not in lim.allowed_symbols:
            reasons.append(f"{p.symbol} 不在允許交易清單")
        if not a.complete:
            reasons.append("帳戶快照不完整，無法確認曝險")
        elif a.total_usdt <= 0:
            reasons.append("無法取得總資產")
        else:
            cap = a.total_usdt * lim.max_notional_pct
            after = a.bot_notional + p.notional_delta
            if after > cap:
                reasons.append(f"合約名目 {after:.2f} USDT 將超過上限 {cap:.2f} USDT（總資產 {lim.max_notional_pct:.0%}）")

    if p.check_liquidation:
        reasons.extend(_liquidation_reasons(p, lim.min_liq_distance))

    return Rejected(tuple(reasons)) if reasons else Allowed()


def _liquidation_reasons(p: Exposure, min_distance: Decimal) -> list[str]:
    if p.price is None or p.price <= 0:
        return ["缺少現價，無法計算強平距離"]
    if p.trend is None:
        return ["缺少方向，無法判斷強平側"]

    sides = {"long": ("down",), "short": ("up",), "no_trend": ("down", "up")}[p.trend]
    reasons = []
    for side in sides:
        liq = p.liq_down if side == "down" else p.liq_up
        if liq is None or liq <= 0:
            reasons.append(f"Pionex 未提供{'下' if side == 'down' else '上'}方強平估計值")
            continue
        distance = abs(p.price - liq) / p.price
        if distance < min_distance:
            reasons.append(f"距強平僅 {distance:.1%}，低於 {min_distance:.0%}")
    return reasons
