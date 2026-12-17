"""Telegram bot 指令處理器。

支援的指令：
- /start：歡迎訊息
- /help：說明
- /status：列出運行中的機器人
- /reset：清空對話歷史
- /balance：查詢餘額
- /monitor：價格監控狀態
- /ora：Ora 訊號接收狀態
- 自然語言訊息：交給 Claude AI agent 處理
- 寫入操作的 ✅/❌ 按鈕：confirm_callback
"""
from __future__ import annotations

import time
from collections import deque
from typing import Any

from pydantic import ValidationError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import ContextTypes

from src import ora
from src.ai.agent import AIAgent
from src.bot.monitor import all_bot_statuses
from src.config import settings
from src.utils.exceptions import PionexAPIError, UnauthorizedError
from src.futures import Signal, reconcile, record_signal
from src.writes import Proposal
from src.utils.logger import logger


WELCOME_MESSAGE = """🤖 Pionex AI 網格助理已啟動

我可以幫你：
• 查詢行情與帳戶餘額
• 取得 AI 推薦的網格參數
• 建立、調整、取消現貨網格機器人
• 提取網格累積利潤

🔹 直接用中文跟我說，例如：
「幫我看看 BTC 適不適合開網格」
「我想用 200U 開個 ETH 網格」
「目前有哪些機器人在跑？」

📋 指令清單請輸入 /help"""


HELP_MESSAGE = """📋 可用指令

/start - 啟動 bot
/help - 顯示此說明
/status - 列出運行中的機器人
/reset - 清空對話歷史
/balance - 查詢餘額
/monitor - 查看價格監控 daemon 狀態
/reconcile - 比對稽核紀錄與 Pionex 的合約網格
/ora - Ora 進行中的計畫、bot 的倉位、最近的交易訊號
/signal {JSON} - 送入合約網格訊號（需啟用 FEATURE_FUTURES_GRID）

💬 自然語言對話範例：
• 「BTC 現在多少錢？」
• 「幫我用 100U 開個 BTC 網格，AI 推薦的參數」
• 「取消 bot ID xxx」
• 「ETH 網格的利潤幫我提出來」
• 「把 bu_xxx 的上限調到 90000」

⚠️ 安全提醒
建立、調整、追加投資、提取利潤、關閉機器人前，
都會跳出 ✅/❌ 按鈕，按下確認才會實際執行。"""

def authorize(func):
    """裝飾器：檢查用戶是否在白名單中。"""

    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        if not user:
            return

        # 白名單為空時全部拒絕（fail closed），避免任何人都能動用資金
        if user.id not in settings.allowed_user_ids:
            logger.warning(f"未授權用戶嘗試存取：{user.id} ({user.username})")
            if update.effective_message:
                await update.effective_message.reply_text(
                    "❌ 你沒有使用此 bot 的權限。請聯絡管理員加入白名單。"
                )
            raise UnauthorizedError(f"User {user.id} not in allowlist")

        return await func(update, context)

    return wrapper


@authorize
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/start 指令。"""
    if update.effective_message:
        await update.effective_message.reply_text(WELCOME_MESSAGE)


@authorize
async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/help 指令。"""
    if update.effective_message:
        await update.effective_message.reply_text(HELP_MESSAGE)


@authorize
async def reset_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/reset 指令：清空對話歷史。"""
    if context.user_data is not None:
        context.user_data.pop("session", None)
        context.user_data.pop("notes", None)
    if update.effective_message:
        await update.effective_message.reply_text("✅ 對話歷史已清空。")


@authorize
async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/status 指令：列出運行中的機器人。直接查 Pionex，不經過 Claude。"""
    if not update.effective_message:
        return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)
    statuses = await all_bot_statuses(context.bot_data["pionex_client"])
    text = format_status_detail(statuses, time.time()) if statuses else "目前沒有運行中的機器人。"
    for i in range(0, len(text), 4000):
        await update.effective_message.reply_text(text[i : i + 4000])


@authorize
async def balance_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/balance 指令：查詢餘額。直接查 Pionex，不經過 Claude。"""
    if not update.effective_message:
        return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)
    pionex = context.bot_data["pionex_client"]
    wallet, balances = await pionex.get_wallet_balances_full(), await pionex.get_balance()
    await update.effective_message.reply_text(format_balance(wallet, balances))


def format_balance(wallet: dict[str, Any], balances: list[dict[str, Any]]) -> str:
    lines = [f"💰 總資產約 {float(wallet.get('totalInUsdt') or 0):,.2f} USDT（現貨、機器人、套利、合約合計）", "", "現貨帳戶："]
    held = [b for b in balances if float(b.get("free") or 0) + float(b.get("frozen") or 0) > 0]
    lines += [f"• {b['coin']}：可用 {float(b['free']):,.6g}，凍結 {float(b['frozen']):,.6g}" for b in held] or ["• 沒有餘額"]
    return "\n".join(lines)


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _bot_detail(st: dict[str, Any], now: float) -> str:
    d = st["bot"].get("buOrderData") or {}
    lines = [f"{st['icon']} {st['symbol']}"]
    if created := _num(d.get("createTime") or st["bot"].get("createTime")):
        hours = max(now - created / 1000, 0) / 3600
        lines[0] += f"｜運行 {int(hours // 24)} 天 {int(hours % 24)} 小時"
    invest, init = _num(d.get("quoteInvestment")), _num(d.get("initUsdtInvestment") or d.get("initQuoteInvestment"))
    grid = {"arithmetic": "等差", "geometric": "等比"}.get(d.get("gridType", ""), d.get("gridType") or "")
    if invest is not None:
        lines.append(f"   投資 {invest:,.2f} USDT" + (f"（初始 {init:,.2f}）" if init else "")
                     + (f"｜{d['row']} 格 {grid}" if d.get("row") else ""))
    lines.append(f"   現價 {st['price']:,.2f}｜區間 {st['lower']:,.2f}~{st['upper']:,.2f}")
    if (gp := _num(d.get("gridProfit"))) is not None:
        gp24 = _num(d.get("gridProfit24h"))
        lines.append(f"   網格利潤 {gp:+,.2f}" + (f"（24h {gp24:+,.2f}）" if gp24 is not None else ""))
    pos, open_px = _num(d.get("position")), _num(d.get("positionOpenPrice"))
    if pos and open_px:
        signed = -abs(pos) if d.get("trend") == "short" else pos
        lines.append(f"   持倉 {abs(pos):g} @ {open_px:,.2f}｜未實現 {signed * (st['price'] - open_px):+,.2f}（估算）")
    fees = [(label, _num(d.get(k))) for label, k in (("資金費", "fundingFeePayment"), ("手續費", "totalFee"))]
    if any(v is not None for _, v in fees):
        lines.append("   " + "｜".join(f"{label} {v:+,.2f}" for label, v in fees if v is not None))
    stops = [f"止盈 {d['profitStop']}" if d.get("stopProfitEnabled") and d.get("profitStop") else "",
             f"止損 {d['lossStop']}" if d.get("stopLossEnabled") and d.get("lossStop") else ""]
    if any(stops):
        lines.append("   " + "｜".join(s for s in stops if s))
    lines.append(f"   狀態：{st['note']}")
    return "\n".join(lines)


def format_status_detail(statuses: list[tuple[str, dict[str, Any] | None | Exception]], now: float) -> str:
    """/status：每個機器人的投資、利潤、持倉與風險，開頭附合計。"""
    ok = [st for _, st in statuses if isinstance(st, dict)]
    datas = [st["bot"].get("buOrderData") or {} for st in ok]
    total = sum(_num(d.get("quoteInvestment")) or 0 for d in datas)
    gp = sum(_num(d.get("gridProfit")) or 0 for d in datas)
    gp24 = sum(_num(d.get("gridProfit24h")) or 0 for d in datas)
    head = f"📊 共 {len(statuses)} 個機器人｜投資合計 {total:,.2f} USDT\n網格利潤合計 {gp:+,.2f}（24h {gp24:+,.2f}）"
    body = []
    for bu_order_id, st in statuses:
        if isinstance(st, Exception):
            body.append(f"❌ {bu_order_id} — 查詢失敗：{st}")
        elif not st:
            body.append(f"❓ {bu_order_id} — 資料不完整")
        else:
            body.append(_bot_detail(st, now))
    return "\n\n".join([head, *body])


def format_statuses(statuses: list[tuple[str, dict[str, Any] | None | Exception]]) -> str:
    lines = [f"共 {len(statuses)} 個機器人：\n"]
    for bu_order_id, st in statuses:
        if isinstance(st, Exception):
            lines.append(f"❌ {bu_order_id} — 查詢失敗：{st}")
        elif not st:
            lines.append(f"❓ {bu_order_id} — 資料不完整")
        else:
            lines.append(
                f"{st['icon']} {st['symbol']}\n"
                f"   現價 {st['price']:,.2f}｜區間 {st['lower']:,.2f}~{st['upper']:,.2f}\n"
                f"   狀態：{st['note']}"
            )
    return "\n\n".join(lines)


@authorize
async def chat_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """處理一般訊息。交給 AI agent 處理。"""
    message = update.effective_message
    if not message or not message.text:
        return

    user_text = message.text.strip()
    if not user_text:
        return

    user = update.effective_user
    logger.info(f"User {user.id if user else '?'}: {user_text[:100]}")

    user_data = context.user_data if context.user_data is not None else {}
    if _rate_limited(user_data):
        await message.reply_text(f"⏳ 請求太頻繁，每分鐘上限 {settings.rate_limit_per_minute} 次，請稍後再試。")
        return

    await _chat_and_reply(update, context, user_text)


async def _chat_and_reply(update: Update, context: ContextTypes.DEFAULT_TYPE, user_text: str) -> None:
    message = update.effective_message
    user_data = context.user_data if context.user_data is not None else {}
    agent: AIAgent = context.bot_data["agent"]
    # 按鈕確認的結果先接在這次訊息前面，讓 Claude 知道上一個動作做了沒
    notes = user_data.pop("notes", [])
    prompt = "\n".join([f"[系統通知] {n}" for n in notes] + [user_text])

    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id, action=ChatAction.TYPING
    )

    try:
        response_text, session, pending = await agent.chat(prompt, user_data.get("session"))
    except Exception:
        logger.exception("AI agent 執行失敗")
        await message.reply_text("❌ 系統錯誤，請稍後再試或輸入 /reset")
        return

    user_data["session"] = session

    for i in range(0, len(response_text), 4000):
        await message.reply_text(response_text[i : i + 4000])

    for proposal in pending:
        await send_proposal(message, proposal)


async def send_proposal(message: Any, proposal: Proposal) -> None:
    params = "\n".join(f"• {k}: {v}" for k, v in proposal.params.items() if v is not None)
    await message.reply_text(
        f"⚠️ 請確認：{proposal.spec.label}\n{params}\n\n按下確認時會重新檢查一次，{int(proposal.expires_at - time.time()) // 60} 分鐘內有效。",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ 確認執行", callback_data=f"ok:{proposal.id}"),
            InlineKeyboardButton("❌ 取消", callback_data=f"no:{proposal.id}"),
        ]]),
    )


@authorize
async def signal_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/signal {JSON}：手動送入外部訊號，交給 Claude 檢查並提出開倉。"""
    message = update.effective_message
    if not message or not message.text:
        return
    if not settings.feature_futures_grid:
        await message.reply_text("合約網格功能未啟用（FEATURE_FUTURES_GRID=false）。")
        return
    raw = message.text.partition(" ")[2].strip()
    try:
        sig = Signal.model_validate_json(raw)
    except ValidationError as e:
        await message.reply_text(f"❌ 訊號格式錯誤，未處理：\n{e.errors()[0]['loc']} {e.errors()[0]['msg']}")
        return
    if sig.expires_at < time.time():
        await message.reply_text("❌ 訊號已過期，未處理。")
        return
    record_signal(sig)
    await _chat_and_reply(update, context, f"[訊號] {sig.model_dump_json()}\n請檢查這個訊號，合理的話依訊號提出開倉。")


@authorize
async def ora_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/ora 指令：Ora 進行中的計畫、bot 記得的倉位、最近的交易訊號。"""
    if not update.effective_message:
        return
    if not settings.ora_signal_key:
        await update.effective_message.reply_text("還沒設定 ORA_SIGNAL_KEY，Ora 訊號接收沒有啟用。")
        return
    try:
        text = ora.report(await ora.all_events(), ora.load_state())
    except Exception as e:
        text = f"⚠️ 讀不到 Ora（{settings.ora_url}）：{e}"
    await update.effective_message.reply_text(text)


@authorize
async def reconcile_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/reconcile：比對稽核紀錄與 Pionex 實際的合約網格。"""
    message = update.effective_message
    if not message:
        return
    try:
        issues = await reconcile(context.bot_data["pionex_client"], frozenset(settings.external_key_ids))
    except Exception as e:
        logger.exception("reconcile 失敗")
        await message.reply_text(f"❌ 對帳失敗：{e}")
        return
    await message.reply_text("✅ 對帳一致。" if not issues else "⚠️ 對帳發現不一致：\n" + "\n".join(f"• {i}" for i in issues))


def _rate_limited(user_data: dict[str, Any]) -> bool:
    """每用戶每分鐘最多 rate_limit_per_minute 次（滑動視窗）。"""
    now = time.monotonic()
    stamps: deque[float] = user_data.setdefault("stamps", deque())
    while stamps and now - stamps[0] > 60:
        stamps.popleft()
    if len(stamps) >= settings.rate_limit_per_minute:
        return True
    stamps.append(now)
    return False


@authorize
async def confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """處理寫入操作的 ✅/❌ 按鈕。"""
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()

    user_data = context.user_data if context.user_data is not None else {}
    choice, _, proposal_id = query.data.partition(":")
    writes = context.bot_data["agent"].writes

    if choice != "ok":
        proposal = writes.discard(proposal_id)
        if not proposal:
            await query.edit_message_text("⌛ 此確認已失效（已處理過或 bot 已重啟），請重新下指令。")
            return
        note = f"用戶按下取消，未執行「{proposal.spec.label}」。"
        await query.edit_message_text(f"❌ 已取消：{proposal.spec.label}")
    else:
        label = writes.pending[proposal_id].spec.label if proposal_id in writes.pending else "動作"
        outcome = await writes.commit(proposal_id, actor=f"tg:{update.effective_user.id}")
        note = f"用戶已按鈕確認「{label}」，執行{'成功' if outcome.ok else '未成功'}：{outcome.text}"
        icon = "✅" if outcome.ok else ("⚠️" if outcome.unknown else "❌")
        await query.edit_message_text(f"{icon} {label}\n{outcome.text[:3500]}")

    # 讓 AI 下一輪知道結果
    user_data.setdefault("notes", []).append(note)


@authorize
async def monitor_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/monitor 指令：顯示價格監控 daemon 狀態，並立即執行一次檢查。"""
    if not update.effective_message:
        return

    from src.bot.monitor import _scheduler

    # 狀態報告
    if _scheduler and _scheduler.running:
        job = _scheduler.get_job("bot_monitor")
        next_run = job.next_run_time.strftime("%H:%M:%S") if job and job.next_run_time else "未知"
        status_text = f"✅ 監控 daemon 運行中\n下次檢查：{next_run}"
    else:
        status_text = "❌ 監控 daemon 未啟動"

    await update.effective_message.reply_text(
        f"📡 價格監控狀態\n\n{status_text}\n\n立即執行一次檢查中..."
    )

    # 立即執行一次檢查
    pionex_client = context.bot_data.get("pionex_client")
    if not pionex_client:
        await update.effective_message.reply_text("❌ 無法取得 Pionex client")
        return

    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id, action=ChatAction.TYPING
    )

    try:
        statuses = await all_bot_statuses(pionex_client)
        if not statuses:
            await update.effective_message.reply_text("目前沒有運行中的機器人，無需監控。")
            return

        await update.effective_message.reply_text(format_statuses(statuses))

    except Exception as e:
        logger.exception("monitor_command 執行失敗")
        await update.effective_message.reply_text(f"❌ 檢查失敗：{e}")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """全域錯誤處理：記錄後一定回覆使用者，不讓指令看起來沒反應。"""
    logger.exception(f"Update {update} 觸發錯誤：{context.error}")
    if isinstance(update, Update) and update.effective_message:
        e = context.error
        text = (f"❌ Pionex 回傳錯誤：{e.api_message}，請稍後再試" if isinstance(e, PionexAPIError)
                else "❌ 系統錯誤，請稍後再試")
        await update.effective_message.reply_text(text)
