"""Ora Probata 訊號接收：定時讀你本機 Ora Probata 的訊號 API（docs/signals.md），依交易計畫在 Pionex 合約開倉、
掛止損、平倉。

ORA_MODE=dry（預設）只把會做的動作傳到 Telegram，不下單；ORA_MODE=live 才會真的下單。照 Pionex 上的槓桿，止損會比
逐倉強平還遠時，先把那個合約的槓桿調到剛好放得下止損再開倉（dry 只說明會怎麼調；兩種模式都會讀帳戶槓桿，所以 dry 也要能讀帳戶的 key）。每則訊號用固定的 id 處理一次
（Pionex 的 clientOrderId 也會擋掉 2 小時內的重複單），開倉後止損單掛在交易所，Ora 或這台電腦停機時倉位仍有止損。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from telegram.ext import ContextTypes

from src.config import settings
from src.pionex.client import PionexClient
from src.utils.exceptions import PionexAPIError
from src.utils.logger import logger

STATE = Path("logs/ora_state.json")  # logs/ 在 Docker 裡也掛載到主機，重啟後保留


def load_state() -> dict[str, Any]:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"cursor": None, "done": [], "open": {}}


def save_state(st: dict[str, Any]) -> None:
    STATE.parent.mkdir(exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STATE)


def decide(ev: dict[str, Any], st: dict[str, Any], now: float, focus: list[str] = ()) -> dict[str, Any] | None:
    """一則 Ora 事件 → 一個動作（open / close / skip），或 None（不相關）。不碰網路。
    focus：Ora 的訊號關注清單（Pionex 合約代號）；有設定時只開清單內的倉，平倉不受影響。"""
    s = ev.get("sig")
    if not s or s["id"] in st["done"]:
        return None
    pid, typ = s["plan_id"], s["type"]
    if typ in ("plan.closed", "plan.cancelled"):
        return {"op": "close", "id": s["id"], "plan_id": pid, "why": s.get("why")} if pid in st["open"] else None
    if focus and s["sym"] not in focus:
        return {"op": "skip", "id": s["id"], "sym": s["sym"], "why": "不在 Ora 的訊號關注清單"}
    if typ == "plan.opened" and s["order"]["type"] == "limit":
        return {"op": "skip", "id": s["id"], "sym": s["sym"], "why": "Ora 掛限價單，成交時才開倉"}
    px = s["order"]["px"] if typ == "plan.opened" else s["px"]
    age = now - datetime.fromisoformat(ev["t"]).timestamp()
    why = ("訊號已過 %.0f 分鐘，不追" % (age / 60) if age > settings.ora_max_age_min * 60
           else "這個計畫已經有倉位" if pid in st["open"]
           else f"已有 {len(st['open'])} 個倉位，達到上限 ORA_MAX_OPEN" if len(st["open"]) >= settings.ora_max_open
           else None)
    if why:
        return {"op": "skip", "id": s["id"], "sym": s["sym"], "why": why}
    return {"op": "open", "id": s["id"], "plan_id": pid, "sym": s["sym"], "side": s["side"], "px": px, "stop": s["stop"],
            "strategy": s.get("strategy")}


def size_for(usdt: float, px: float, spec: dict[str, Any]) -> float:
    """名目金額換成合約數量，往下取到 baseStep；不到最小下單量回傳 0。"""
    step = float(spec["baseStep"])
    q = math.floor(usdt / px / step + 1e-9) * step
    return round(q, int(spec["basePrecision"])) if q >= float(spec["minSizeMarket"]) else 0.0


def _cid(event_id: str, tag: str) -> str:
    """Pionex clientOrderId：最多 64 字，只能英數字和連字號；同一則訊號永遠得到同一個。"""
    return f"ora-{tag}-{hashlib.sha256(event_id.encode()).hexdigest()[:40]}"


async def _spec(pionex: PionexClient, sym: str) -> dict[str, Any]:
    return (await pionex._request("GET", "/api/v1/common/symbols", params={"symbols": sym}))["symbols"][0]


LIQ_BUFFER = 0.005  # ponytail: 止損觸發到成交的滑價與手續費留 0.5 個百分點；實單滑價量過後再調


def fit_leverage(px: float, stop: float, mmr: float) -> int:
    """逐倉強平大約在反向 1/槓桿 − 維持保證金率 的地方。回傳止損還能比強平早 LIQ_BUFFER 觸發的最高整數槓桿
    （0 = 1x 也放不下）。"""
    return math.floor(1 / (abs(stop / px - 1) + mmr + LIQ_BUFFER))


async def _liq_inputs(pionex: PionexClient, sym: str, notional: float) -> tuple[float, float]:
    """這個合約目前在 Pionex 上的槓桿，以及這個名目金額所在級距的維持保證金率。"""
    got = await pionex._request("GET", "/uapi/v1/account/leverage", params={"symbol": sym}, signed=True)
    lev = float(next(x["leverage"] for x in got["leverages"] if x["symbol"] == sym))  # 實測是 leverages 陣列，和官方 yaml 寫的不同
    rows = (await pionex._request("GET", "/api/v1/common/riskTable", params={"symbol": sym}))["symbols"][0]["rows"]
    mmr = next(float(r["maintMarginRatio"]) for r in rows if float(r["notionalLimit"]) >= notional)
    return lev, mmr


async def execute(a: dict[str, Any], st: dict[str, Any], pionex: PionexClient, live: bool) -> str:
    """執行一個動作並回傳要傳到 Telegram 的文字。live=False 時只模擬。"""
    tag = "" if live else "［模擬，沒有下單］"
    if a["op"] == "skip":
        return f"{tag}略過 {a['sym']}：{a['why']}"
    if a["op"] == "open":
        spec = await _spec(pionex, a["sym"])
        size = size_for(settings.ora_order_usdt, a["px"], spec)
        if not size:
            return f"{tag}略過 {a['sym']}：ORA_ORDER_USDT={settings.ora_order_usdt} 不到最小下單量 {spec['minSizeMarket']}"
        lev, mmr = await _liq_inputs(pionex, a["sym"], size * a["px"])
        fit, dist = fit_leverage(a["px"], a["stop"], mmr), abs(a["stop"] / a["px"] - 1)
        if fit < 1:
            return f"{tag}略過 {a['sym']}：止損距離 {dist:.1%}，連 1x 逐倉都會先被強平"
        lev_note = ""
        if lev > fit:  # 照現在的槓桿會先被強平：先把這個合約的槓桿調到剛好放得下止損
            if live:
                try:
                    await pionex._request("POST", "/uapi/v1/account/leverage", signed=True,
                                          body={"symbol": a["sym"], "leverage": str(fit)})
                except PionexAPIError as e:
                    return f"略過 {a['sym']}：止損距離 {dist:.1%} 要把槓桿從 {lev:g}x 調到 {fit}x，但調整失敗（{e.api_message}）"
            lev_note = f"，槓桿 {lev:g}x → {fit}x（讓止損在強平前觸發）"
        long_ = a["side"] == "long"
        ps, stop = ("LONG" if long_ else "SHORT"), f"{a['stop']:.{spec['quotePrecision']}f}"
        rec = {"sym": a["sym"], "side": a["side"], "size": size, "trigger": None, "live": live}
        msg = f"{tag}開{'多' if long_ else '空'} {a['sym']} {size}（約 {size * a['px']:.2f} USDT，{a['strategy']}），止損 {stop}{lev_note}"
        if live:
            await pionex._request("POST", "/uapi/v1/trade/order", signed=True, body={
                "clientOrderId": _cid(a["id"], "o"), "symbol": a["sym"], "side": "BUY" if long_ else "SELL",
                "positionSide": ps, "type": "MARKET_QTY", "size": str(size)})
            st["open"][a["plan_id"]] = rec  # 倉位已開：就算止損單失敗，平倉訊號來時也要處理它
            try:
                t = await pionex._request("POST", "/uapi/v1/trade/trigger", signed=True, body={
                    "clientTriggerId": _cid(a["id"], "sl"), "symbol": a["sym"], "positionSide": ps,
                    "side": "SELL" if long_ else "BUY", "type": "MARKET_QTY", "size": str(size),
                    "triggerType": "LESS_EQUAL" if long_ else "GREATER_EQUAL", "triggerPriceType": "LASTPRICE",
                    "triggerPrice": stop})
                rec["trigger"] = t.get("triggerId")
            except PionexAPIError as e:
                return msg + f"\n⚠️ 止損單沒有掛上（{e.api_message}），請立刻到 Pionex 手動設定止損"
        st["open"][a["plan_id"]] = rec
        return msg
    rec = st["open"].pop(a["plan_id"])
    msg = f"{'' if rec['live'] else '［模擬，沒有下單］'}平倉 {rec['sym']}（Ora：{a['why']}）"
    if not rec["live"]:
        return msg
    if rec["trigger"]:
        try:
            await pionex._request("DELETE", "/uapi/v1/trade/trigger", signed=True,
                                  body={"symbol": rec["sym"], "triggerId": rec["trigger"]})
        except PionexAPIError:
            pass  # 已經觸發或被手動取消
    ps = "LONG" if rec["side"] == "long" else "SHORT"
    pos = (await pionex._request("GET", "/uapi/v1/account/positions", params={"symbol": rec["sym"]}, signed=True)).get("positions", [])
    held = sum(abs(float(p.get("netSize") or 0)) for p in pos if p.get("positionSide") == ps)
    size = min(held, rec["size"])
    if not size:
        return msg + "：交易所上已經沒有這個倉位（可能已觸發止損或被手動平倉）"
    await pionex._request("POST", "/uapi/v1/trade/order", signed=True, body={
        "clientOrderId": _cid(a["id"], "c"), "symbol": rec["sym"], "side": "SELL" if ps == "LONG" else "BUY",
        "positionSide": ps, "type": "MARKET_QTY", "size": str(size)})
    return msg + f" {size}"


async def _feed(after: int) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.get(f"{settings.ora_url}/api/v1/signals", params={"after": after},
                        headers={"Authorization": f"Bearer {settings.ora_signal_key}"})
        r.raise_for_status()
        return r.json()


SIG_WORD = {"plan.opened": "開倉", "plan.filled": "成交", "plan.closed": "平倉", "plan.cancelled": "取消"}


def _name(sym: str, side: str) -> str:
    return f"{sym.replace('_USDT_PERP', '')} {'多' if side == 'long' else '空'}"


def report(events: list[dict[str, Any]], st: dict[str, Any]) -> str:
    """/ora 的內容：Ora 進行中的計畫、這個 bot 記得的倉位、最近 5 則交易訊號。不碰網路。"""
    sigs = [(e["t"], e["sig"]) for e in events if e.get("sig")]
    last = {s["plan_id"]: s for _, s in sigs}
    going = [s for s in last.values() if s["type"] in ("plan.opened", "plan.filled")]
    live = settings.ora_mode == "live"
    out = [f"📡 Ora 訊號｜模式 {settings.ora_mode}（{'真的下單' if live else '只說明，不下單'}）", "",
           f"Ora 進行中的計畫：{len(going)}"]
    out += [f"• {_name(s['sym'], s['side'])}（{s.get('strategy')}），止損 {s['stop']:g}"
            + ("，掛限價單等成交" if s["type"] == "plan.opened" and s["order"]["type"] == "limit" else "") for s in going]
    out += ["", f"Bot 記得的倉位：{len(st['open'])}／上限 {settings.ora_max_open}"]
    out += [f"• {_name(r['sym'], r['side'])} {r['size']:g}{'' if r['live'] else '［模擬］'}" for r in st["open"].values()]
    out += ["", "最近的交易訊號：" + ("" if sigs else "還沒有")]
    for t, s in sigs[-5:][::-1]:
        ret = f" {s['ret']:+.1%}" if s["type"] == "plan.closed" else ""
        out.append(f"• {datetime.fromisoformat(t).astimezone():%m/%d %H:%M} {SIG_WORD[s['type']]} {_name(s['sym'], s['side'])}{ret}")
    return "\n".join(out)


def notice(ev: dict[str, Any]) -> str | None:
    """Ora 的每週研究（週日晚上一則）原文轉給使用者；其他沒有 sig 的提醒不轉。"""
    if ev.get("kind") != "weekly":
        return None
    return f"📚 {ev.get('title', '每週研究')}\n{ev.get('body', '')}\n\n完整清單在 Ora 的復盤頁「每週研究」。"


async def all_events() -> list[dict[str, Any]]:
    """Ora 訊號 API 上的全部事件，一頁 500 則。"""
    evs, after = [], 0
    while (j := await _feed(after))["events"]:
        evs += j["events"]
        after = j["next"]
    return evs


async def poll(context: ContextTypes.DEFAULT_TYPE) -> None:
    """JobQueue 每 ORA_POLL_SECONDS 秒呼叫一次。"""
    pionex: PionexClient = context.application.bot_data["pionex_client"]
    st = load_state()
    try:
        if st["cursor"] is None:  # 第一次啟動：從現在開始，不回頭處理舊訊號
            st["cursor"] = 0
            while (j := await _feed(st["cursor"]))["events"]:
                st["cursor"] = j["next"]
            save_state(st)
            logger.info(f"Ora 訊號：從 id {st['cursor']} 之後開始接收")
            return
        j = await _feed(st["cursor"])
    except (httpx.HTTPError, ValueError) as e:
        logger.warning(f"Ora 訊號讀取失敗：{e}")
        return
    for ev in j["events"]:
        text = notice(ev)
        if a := decide(ev, st, time.time(), j.get("focus") or ()):
            st["done"] = (st["done"] + [a["id"]])[-2000:]
            try:
                text = await execute(a, st, pionex, settings.ora_mode == "live")
            except Exception as e:  # 不重試：下一輪重送可能變成重複單
                text = f"⚠️ Ora 訊號 {a['id']} 執行失敗，請到 Pionex 確認：{e}"
        st["cursor"] = ev["id"]
        save_state(st)  # 先記下已處理，才通知：通知失敗也不會重複下單
        if text:
            logger.info(text)
            for uid in settings.allowed_user_ids:
                try:
                    await context.bot.send_message(chat_id=uid, text=text)
                except Exception as e:
                    logger.error(f"Telegram 通知失敗：{e}")
