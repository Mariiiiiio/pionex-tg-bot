"""儀表板的對帳：Ora 訊號、bot 狀態檔、Pionex 合約倉位和止損單，對成每個（合約, 方向）一列。只讀，不碰網路。

欄位的取捨見 docs/specs/dashboard-fields.md。
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from src.bot.monitor import LIQ_ALERT_DISTANCE, liq_distance
from src.futures import grid_notional

# 判定 → (等級, 短標籤, 說明)。順序就是畫面上的排序：要處理的在最上面。
VERDICTS: dict[str, tuple[str, str, str]] = {
    "stopped": ("bad", "止損已觸發", "止損已在交易所觸發，bot 還記著倉位，要等 Ora 平倉訊號才會清掉"),
    "gone": ("bad", "交易所無倉位", "交易所沒有這個倉位，也沒有止損觸發紀錄，可能在 App 手動平倉"),
    "ora_closed": ("bad", "Ora 已平倉", "Ora 已經平倉，bot 還沒平"),
    "no_stop": ("bad", "缺止損", "倉位沒有生效中的止損單，到 App 補上"),
    "foreign": ("warn", "非 bot 倉位", "交易所有倉位，不是 bot 開的，可能在 App 手動開單"),
    "unhandled": ("warn", "bot 未處理", "Ora 有計畫，bot 沒有處理，可能是 bot 啟動前的訊號"),
    "dry": ("info", "模擬", "dry 模式只記錄，交易所沒有"),
    "skipped": ("info", "bot 略過", "原因在 Telegram 通知和 log"),
    "limit_wait": ("info", "等限價成交", "Ora 掛限價單，成交後 bot 才開倉"),
    "ok": ("ok", "一致", ""),
}
ACTIVE_TRIGGER = {"WAITING", "SUBMITTED"}
ENDED = {"plan.closed", "plan.cancelled"}


def _verdict(last: dict[str, Any] | None, rec: dict[str, Any] | None, held: float, trig: str | None, done: bool) -> str:
    if rec:
        if not rec["live"]:
            return "dry"
        if not held:
            return "stopped" if trig == "TRIGGERED" else "gone"
        if last and last["type"] in ENDED:
            return "ora_closed"
        return "ok" if trig in ACTIVE_TRIGGER else "no_stop"
    if last["type"] == "plan.opened" and last["order"]["type"] == "limit":
        return "limit_wait"
    return "skipped" if done else "unhandled"


def _side(p: dict[str, Any]) -> str:
    ps = p.get("positionSide")
    return "long" if ps == "LONG" or (ps == "BOTH" and float(p["netSize"]) > 0) else "short"


def reconcile(events: list[dict[str, Any]], st: dict[str, Any], positions: list[dict[str, Any]],
              triggers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """events：Ora 訊號 API 的事件（舊到新）；st：logs/ora_state.json；positions／triggers：Pionex 回應裡的陣列。"""
    last: dict[str, dict[str, Any]] = {}
    sig_ids: dict[str, set[str]] = {}
    for e in events:
        if s := e.get("sig"):
            last[s["plan_id"]] = s
            sig_ids.setdefault(s["plan_id"], set()).add(s["id"])
    pos: dict[tuple[str, str], dict[str, float]] = {}
    for p in positions:
        if size := abs(float(p.get("netSize") or 0)):
            a = pos.setdefault((p["symbol"], _side(p)), {"held": 0.0, "pnl": 0.0, "notional": 0.0})
            a["held"] += size
            a["pnl"] += float(p.get("unrealizedPnL") or 0)
            a["notional"] += size * float(p.get("markPrice") or 0)
    trig = {t["triggerId"]: t["state"] for t in triggers}
    done = set(st["done"])

    def row(sym: str, side: str, verdict: str, s: dict[str, Any] | None = None, rec: dict[str, Any] | None = None,
            plan_id: str | None = None) -> dict[str, Any]:
        a = pos.pop((sym, side), None) or {}
        level, label, why = VERDICTS[verdict]
        ora = s and ("limit" if s["type"] == "plan.opened" and s["order"]["type"] == "limit" else s["type"])
        return {"sym": sym, "side": side, "plan_id": plan_id, "verdict": verdict, "level": level, "label": label, "why": why,
                "ora": ora, "bot": rec and ("live" if rec["live"] else "dry"), "held": a.get("held", 0.0),
                "stop": rec and trig.get(rec["trigger"]), "stop_px": s and s.get("stop"),
                "notional": a.get("notional"), "pnl": a.get("pnl")}

    rows = []
    plans = [pid for pid, s in last.items() if s["type"] not in ENDED or pid in st["open"]]
    for pid in dict.fromkeys(plans + list(st["open"])):
        rec, s = st["open"].get(pid), last.get(pid)
        sym, side = (rec or s)["sym"], (rec or s)["side"]
        # ponytail: 同一合約同方向只假設一個計畫；bot 允許重複時要改成按 size 分配
        held = pos.get((sym, side), {}).get("held", 0.0)
        v = _verdict(s, rec, held, trig.get(rec["trigger"]) if rec else None, bool(sig_ids.get(pid, set()) & done))
        rows.append(row(sym, side, v, s, rec, pid))
    rows += [row(sym, side, "foreign") for sym, side in list(pos)]
    order = list(VERDICTS)
    rows.sort(key=lambda r: order.index(r["verdict"]))
    return rows


def _num(d: dict[str, Any], k: str) -> float | None:
    try:
        return float(d[k])
    except (KeyError, TypeError, ValueError):
        return None


def _futures_detail(d: dict[str, Any], price: float | None) -> dict[str, Any]:
    """合約網格的細項。未實現損益用現價和持倉均價估算，App 的數字可能因為用標記價格而略有差異。"""
    trend, pos, avg = d.get("trend"), _num(d, "position"), _num(d, "positionOpenPrice")
    sign = {"long": 1, "short": -1}.get(trend)
    liq_key = {"long": "estimateLiquidationPriceDown", "short": "estimateLiquidationPriceUp"}.get(trend)
    liq = _num(d, liq_key) if liq_key else None
    dist = (liq_distance(Decimal(str(price)), trend or "", d.get("estimateLiquidationPriceDown"),
                         d.get("estimateLiquidationPriceUp")) if price else None)
    return {
        "price": price, "position": pos, "avg_price": avg,
        "upnl": (price - avg) * abs(pos) * sign if price and pos and avg and sign else None,
        "liq_price": liq if liq else None, "liq_dist": float(dist) if dist is not None else None,
        "liq_alert": dist is not None and dist < LIQ_ALERT_DISTANCE,
        "margin": _num(d, "marginBalance"), "extra_margin": _num(d, "extraMargin"),
        "rows": d.get("row"), "grid_type": d.get("gridType"),
        "profit_24h": _num(d, "gridProfit24h"), "trades_24h": d.get("trx24h"),
        "funding": _num(d, "fundingFeePayment"),
        "take_profit": d.get("profitStop") if d.get("stopProfitEnabled") else None,
        "stop_loss": d.get("lossStop") if d.get("stopLossEnabled") else None,
    }


def _grid(g: dict[str, Any], price: float | None = None) -> dict[str, Any]:
    d = g["buOrderData"]
    invest = float(d.get("quoteInvestment") or 0)
    return {"base": g["base"].removesuffix(".PERP"), "type": g["buOrderType"], "trend": d.get("trend"),
            "leverage": d.get("leverage"), "bottom": d.get("bottom"), "top": d.get("top"), "invest": invest,
            "notional": float(grid_notional(g) or Decimal(str(invest))), "profit": float(d.get("gridProfit") or 0),
            "created": g.get("createTime"),
            "detail": _futures_detail(d, price) if g["buOrderType"] == "futures_grid" else None}


def view(events: list[dict[str, Any]], st: dict[str, Any], positions: list[dict[str, Any]], triggers: list[dict[str, Any]],
         grids: list[dict[str, Any]], *, mode: str, max_open: int, sources: dict[str, dict[str, Any]],
         updated: str, prices: dict[str, float] | None = None) -> dict[str, Any]:
    """網頁讀的 JSON。grids 是 /api/v1/bot/orders 的 results；prices 是合約網格的現價，鍵是 base（不含 .PERP）；
    sources 是每個來源的 {"at": ISO 時間, "error": 字串或 None}。"""
    rows = reconcile(events, st, positions, triggers)
    gs = [_grid(g, (prices or {}).get(g["base"].removesuffix(".PERP"))) for g in grids]
    sigs = [{"t": e["t"], **e["sig"]} for e in events if e.get("sig")][-5:][::-1]
    pnl_pos = sum(r["pnl"] or 0 for r in rows)
    pnl_grid = sum(g["profit"] for g in gs)
    return {
        "updated": updated, "sources": sources, "rows": rows, "grids": gs,
        "signals": [{k: s.get(k) for k in ("t", "type", "sym", "side", "ret", "why")} for s in sigs],
        "summary": {
            "bad": sum(r["level"] == "bad" for r in rows), "warn": sum(r["level"] == "warn" for r in rows),
            "mode": mode, "bot_open": len(st["open"]), "max_open": max_open,
            "exposure": sum(r["notional"] or 0 for r in rows) + sum(g["notional"] for g in gs),
            "pnl": pnl_pos + pnl_grid, "pnl_positions": pnl_pos, "pnl_grids": pnl_grid,
        },
    }
