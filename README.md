<div align="center">

# 🤖 Pionex Telegram AI Bot

**Manage your Pionex spot grid bots through natural language conversations — powered by Claude AI**

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![Claude](https://img.shields.io/badge/Claude-Sonnet_4.6-CC785C?style=flat&logo=anthropic&logoColor=white)](https://www.anthropic.com/)
[![Telegram](https://img.shields.io/badge/Telegram-Bot-26A5E4?style=flat&logo=telegram&logoColor=white)](https://core.telegram.org/bots)
[![License](https://img.shields.io/badge/License-MIT-22C55E?style=flat)](LICENSE)
[![Tests](https://img.shields.io/badge/Tests-16_passed-22C55E?style=flat&logo=pytest&logoColor=white)](#testing)
[![Docker](https://img.shields.io/badge/Docker-ready-2496ED?style=flat&logo=docker&logoColor=white)](Dockerfile)

[Features](#-features) · [Quick Start](#-quick-start) · [Commands](#-commands) · [Architecture](#-architecture) · [Deployment](#-deployment) · [Security](#-security)

</div>

---

## 🎯 What is this?

A production-ready **Telegram bot** that lets you manage [Pionex](https://www.pionex.com) spot grid trading bots using plain conversational language. Powered by **Anthropic Claude**, the bot understands your intent, fetches live market data, gets AI-recommended grid parameters, validates them, and always asks for your confirmation before placing any real order.

```
You:  「幫我用 50 USDT 開個 BTC 網格，AI 建議的參數」
Bot:  ① Fetches BTC/USDT price
      ② Checks your balance
      ③ Gets AI-recommended grid range
      ④ Validates parameters
      ⑤ Shows you a summary and waits for confirmation
You:  「確認」
Bot:  ✅ Grid bot created — ID: bu_xxxxxxxx
```

> ⚠️ **Disclaimer**: This software is for education and research. It is not investment advice or a recommendation to trade. The authors run no signal service, manage no accounts, take no payment of any kind and have no referral or promotion deal with any exchange. Each user runs it with their own exchange key, chooses their own settings and decides alone whether it trades, at their own risk. Start in dry mode with small amounts, and check that the rules where you live allow automated trading.

---

## ✨ Features

| Feature | Description |
|---------|-------------|
| 💬 **Natural Language** | Just chat in Chinese or English — Claude handles the intent |
| 🤖 **AI Grid Recommendations** | Pionex AI-backed grid parameters based on 7/30/180-day backtests |
| ✅ **Confirmation Gate** | All real-money operations require explicit user confirmation |
| 📡 **Price Monitor Daemon** | Background job alerts you when price approaches grid boundaries |
| 🔐 **Allowlist Security** | Only whitelisted Telegram user IDs can interact |
| 🔁 **Retry & Error Handling** | Exponential backoff for network errors, human-readable Pionex error messages |
| 🐳 **Docker Ready** | One-command deployment with `docker-compose up` |
| 🧪 **Test Suite** | 16 unit tests covering auth, config, and API client |

---

## 🚀 Quick Start

### Prerequisites

- Python 3.11+
- A [Pionex](https://www.pionex.com) account with API key (Read + Bot Reading + Bot Trading — **never Withdraw**)
- A [Telegram Bot Token](https://t.me/BotFather) from `@BotFather`
- A Claude subscription. Run `claude setup-token` and put the token in `CLAUDE_CODE_OAUTH_TOKEN`

### 1. Clone & Install

```bash
git clone https://github.com/Mariiiiiio/pionex-tg-bot.git
cd pionex-tg-bot

python3.11 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -r requirements.txt
```

### 2. Configure Environment

```bash
cp .env.example .env
```

Open `.env` and fill in your keys:

```env
TELEGRAM_BOT_TOKEN=1234567890:AAxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
CLAUDE_CODE_OAUTH_TOKEN=from_claude_setup_token
PIONEX_API_KEY=your_pionex_api_key
PIONEX_API_SECRET=your_pionex_api_secret
ALLOWED_USER_IDS=123456789          # your Telegram user ID from @userinfobot
```

### 3. Run

```bash
python -m src.main
```

Open Telegram, find your bot, and send `/start`. Done.

---

## 📋 Commands

| Command | Description |
|---------|-------------|
| `/start` | Welcome message |
| `/help` | Show all commands |
| `/balance` | Check your Pionex account balance |
| `/status` | List all running grid bots |
| `/monitor` | Inspect price monitor daemon status + immediate health check |
| `/reset` | Clear conversation history |

### Natural Language Examples

```
「BTC 現在多少錢？」
「幫我用 100U 開個 ETH 網格，AI 推薦的參數」
「我目前有哪些網格機器人在跑？」
「把 bu_xxxxxx 的上限調到 90,000」
「取消 bu_xxxxxx 這個機器人」
「把 bu_xxxxxx 的利潤提出來」
```

---

## 🏗 Architecture

```
┌─────────────┐     ┌──────────────────────────────────────────┐
│   Telegram  │────▶│              Bot Server                  │
│    User     │◀────│                                          │
└─────────────┘     │  ┌─────────────┐   ┌─────────────────┐  │
                    │  │  Handlers   │──▶│   Claude Agent  │  │
                    │  │  /commands  │   │  (tool_use loop)│  │
                    │  └─────────────┘   └────────┬────────┘  │
                    │                             │           │
                    │  ┌──────────────────────────▼────────┐  │
                    │  │         Pionex Client              │  │
                    │  │  get_ticker / get_balance /        │  │
                    │  │  create_grid / cancel / adjust...  │  │
                    │  └──────────────────────────┬─────────┘  │
                    │                             │            │
                    │  ┌──────────────────────────▼─────────┐  │
                    │  │     Price Monitor Daemon            │  │
                    │  │  APScheduler · every 15 min        │  │
                    │  └────────────────────────────────────┘  │
                    └──────────────────────────────────────────┘
                                         │
                                         ▼
                              ┌──────────────────┐
                              │   Pionex REST API│
                              │  api.pionex.com  │
                              └──────────────────┘
```

### Key Design Decisions

- **Tool Use Loop** — Claude calls Pionex tools iteratively (max 10 rounds) to gather data before responding
- **Confirmation Gate** — System prompt strictly requires user confirmation before any write operation
- **Daemon vs. AI** — The price monitor runs on APScheduler and calls Pionex directly (zero Claude token cost)
- **Custom Env Source** — Overrides pydantic-settings 2.6.x to support comma-separated `ALLOWED_USER_IDS`

---

## 📁 Project Structure

```
pionex-tg-bot/
├── src/
│   ├── main.py                  # Entry point
│   ├── config.py                # Settings (pydantic-settings)
│   ├── ai/
│   │   ├── agent.py             # Claude tool-use loop
│   │   ├── tools.py             # 11 tool definitions
│   │   └── prompts.py           # System prompt
│   ├── bot/
│   │   ├── telegram_bot.py      # App builder + startup/shutdown hooks
│   │   ├── handlers.py          # Command & message handlers
│   │   └── monitor.py           # Price monitoring daemon
│   ├── pionex/
│   │   ├── client.py            # Async REST client (httpx + tenacity)
│   │   └── auth.py              # HMAC-SHA256 signing
│   └── utils/
│       ├── exceptions.py        # Custom exception hierarchy
│       └── logger.py            # Loguru structured logging
├── tests/
│   ├── test_auth.py             # Signing algorithm (6 tests)
│   ├── test_client.py           # API client mock tests (3 tests)
│   └── test_config.py           # Settings validation (7 tests)
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── requirements.txt
```

---

## ⚙️ Configuration Reference

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `TELEGRAM_BOT_TOKEN` | ✅ | — | From `@BotFather` |
| `CLAUDE_CODE_OAUTH_TOKEN` | ✅ in Docker | — | From `claude setup-token` (Claude subscription login) |
| `PIONEX_API_KEY` | ✅ | — | From Pionex → API Management |
| `PIONEX_API_SECRET` | ✅ | — | Paired with API Key |
| `ALLOWED_USER_IDS` | ✅ | — | Comma-separated Telegram user IDs |
| `CLAUDE_MODEL` | ❌ | `claude-opus-5-5` | Claude model ID |
| `LOG_LEVEL` | ❌ | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `CONFIRM_MODE` | ❌ | `large_only` | `always` / `never` / `large_only` |
| `LARGE_ORDER_THRESHOLD_USDT` | ❌ | `500` | Confirmation threshold (USDT) |
| `RATE_LIMIT_PER_MINUTE` | ❌ | `20` | Max requests per user per minute |
| `PIONEX_BASE_URL` | ❌ | `https://api.pionex.com` | Pionex API base URL |
| `ORA_SIGNAL_KEY` | ❌ | — | Read key from your own Ora Probata; empty turns the signal intake off |
| `ORA_URL` | ❌ | `http://127.0.0.1:8811` | Use `http://host.docker.internal:8811` inside Docker |
| `ORA_MODE` | ❌ | `dry` | `dry` messages what it would do; `live` places futures orders |
| `ORA_ORDER_USDT` | ❌ | `10` | Notional of each position |
| `ORA_MAX_OPEN` | ❌ | `3` | Most Ora positions open at once |
| `ORA_MAX_AGE_MIN` | ❌ | `30` | Older signals are skipped |

### Ora Probata signal intake

With `ORA_SIGNAL_KEY` set, the bot reads the trade plans of your own [Ora Probata](https://github.com/Mariiiiiio/Ora-Probata) on the same machine every 10 seconds and messages each step to the allowed users.

- A market plan (or a limit plan once Ora reports it filled) opens a Pionex futures position of `ORA_ORDER_USDT`, then places the plan's stop as a trigger order on the exchange, so the position keeps its stop while Ora or this machine is off.
- Ora's close of the plan cancels that stop and closes the position at market.
- Before opening, it reads the symbol's leverage on Pionex and the maintenance margin rate, and estimates the isolated liquidation distance as 1 / leverage minus that rate. If the plan's stop would not fire at least 0.5 percentage point before liquidation, it first lowers that symbol's leverage to the highest whole number that fits, then opens (dry mode only says so). The lower leverage stays on that symbol afterwards. A stop that even 1x cannot hold, or a leverage change Pionex refuses, skips the signal. Dry mode reads the account too, so the Pionex key needs read access there as well.
- Each signal is handled once: its id is kept in `logs/ora_state.json`, and the Pionex `clientOrderId` is derived from it.
- The first start begins after the latest signal; it never replays old ones. Signals older than `ORA_MAX_AGE_MIN` are skipped.
- `ORA_MODE=dry` (the default) places nothing. Switch to `live` only after watching it in dry mode. The account must be in hedge mode (`OPENCLOSE`), and the key needs futures trading permission.

---

## 🐳 Deployment

### Docker Compose (Recommended)

```bash
docker-compose up -d
docker-compose logs -f        # stream logs
docker-compose down           # stop
```

### Railway (Easiest Cloud Option)

1. Fork this repo
2. Connect to [Railway](https://railway.app)
3. Add all variables from `.env.example` in the **Variables** tab
4. Deploy — Railway auto-detects the Dockerfile

### Fly.io

```bash
fly launch
fly secrets set \
  TELEGRAM_BOT_TOKEN=xxx \
  CLAUDE_CODE_OAUTH_TOKEN=xxx \
  PIONEX_API_KEY=xxx \
  PIONEX_API_SECRET=xxx \
  ALLOWED_USER_IDS=123456789
fly deploy
fly logs
```

> After deploying, add the server's public IP to your **Pionex API IP whitelist**.

---

## 🧪 Testing

```bash
source .venv/bin/activate
pytest tests/ -v
```

```
tests/test_auth.py::test_build_query_string_sorted          PASSED
tests/test_auth.py::test_sign_deterministic                 PASSED
tests/test_auth.py::test_build_signed_request_payload_...  PASSED
tests/test_client.py::test_get_ticker_success               PASSED
tests/test_client.py::test_api_error_raises                 PASSED
tests/test_config.py::test_allowed_user_ids_comma_sep...    PASSED
...
16 passed in 0.15s
```

---

## 🔐 Security

- **`.env` is git-ignored** — never committed
- **Allowlist** — only `ALLOWED_USER_IDS` can interact; all others are silently rejected
- **No Withdraw permission** — API key should have Read + Bot Reading + Bot Trading only
- **IP Whitelist** — enable on Pionex after deploying to lock down your key
- **Confirmation required** — write operations (create, cancel, adjust) always ask before executing
- **Prompt injection resistant** — system prompt explicitly rejects attempts to override instructions
- **Rotate keys every 90 days** — both Pionex and Anthropic keys

---

## 📈 Roadmap

- [ ] PostgreSQL persistence for bot history & conversation logs
- [ ] Sentry integration for real-time error alerting
- [ ] Multi-user support (each user binds their own Pionex API key)
- [ ] TradingView webhook for external signal-triggered grids
- [ ] Stop-loss monitor daemon
- [ ] Web dashboard (FastAPI + React)
- [ ] Backtesting simulator

---

## 🤝 Contributing

1. Fork the repo
2. Create a feature branch: `git checkout -b feat/my-feature`
3. Follow [Spec-Driven Development](CLAUDE.md#spec-driven-development) — write a spec in `docs/specs/` first
4. Run `pytest` and `ruff check src/` before committing
5. Open a pull request

---

## 📄 License

MIT © 2025 — See [LICENSE](LICENSE) for details.

---

<div align="center">
Built with <a href="https://www.anthropic.com/">Claude AI</a> · <a href="https://www.pionex.com/">Pionex</a> · <a href="https://python-telegram-bot.org/">python-telegram-bot</a>
</div>
