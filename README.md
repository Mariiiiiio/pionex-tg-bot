# Pionex Telegram AI Bot

透過 Telegram 對話介面，使用 Claude AI 自動化管理 Pionex 現貨網格機器人。

## 架構概覽

```
用戶 → Telegram → Bot Server → Claude AI Agent → Pionex API → 交易所
```

- **Telegram Bot** — 用戶介面，接收指令與自然語言訊息
- **Claude AI Agent** — 解析意圖，決定要呼叫哪些工具
- **Pionex API Client** — 封裝 8 個現貨網格工具與行情查詢
- **權限系統** — 只有授權的 Telegram User ID 可以操作

## 功能

| 指令 | 範例 | 說明 |
|------|------|------|
| `/start` | `/start` | 啟動 bot 並驗證權限 |
| `/help` | `/help` | 顯示所有指令 |
| `/status` | `/status` | 列出運行中的網格機器人 |
| `/ai_recommend` | `/ai_recommend BTC_USDT` | 取得 AI 推薦的網格參數 |
| `/create` | `/create BTC_USDT 50000 70000 20 1000` | 手動建立網格 |
| `/cancel` | `/cancel <bot_id>` | 取消網格機器人 |
| `/profit` | `/profit <bot_id>` | 提取網格利潤 |
| 自然語言 | `「幫我在 BTC 上開個 1000U 的網格，AI 推薦的範圍」` | Claude 解析並執行 |

## 環境需求

- Python 3.11+
- Pionex 帳戶 + API Key（Bot 交易權限）
- Telegram Bot Token（從 @BotFather 取得）
- Anthropic API Key

## 快速開始

### 1. 安裝依賴

```bash
git clone <your-repo>
cd pionex-tg-bot
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. 設定環境變數

複製 `.env.example` 為 `.env` 並填入你的 keys：

```bash
cp .env.example .env
```

編輯 `.env`：

```
TELEGRAM_BOT_TOKEN=從_BotFather_取得的_token
ANTHROPIC_API_KEY=sk-ant-...
PIONEX_API_KEY=你的_Pionex_API_KEY
PIONEX_API_SECRET=你的_Pionex_SECRET
ALLOWED_USER_IDS=123456789,987654321
```

### 3. 取得各個 keys

- **Telegram Bot Token**：在 Telegram 對話 [@BotFather](https://t.me/BotFather) → `/newbot` → 取得 token
- **Telegram User ID**：對話 [@userinfobot](https://t.me/userinfobot) → 取得你的數字 ID
- **Pionex API Key**：登入 Pionex → 帳戶設定 → API Management → Create API → 勾選 Read + Trade 權限，建議啟用 IP 白名單
- **Anthropic API Key**：[console.anthropic.com](https://console.anthropic.com) → API Keys

### 4. 啟動

```bash
python -m src.main
```

### 5. （選用）Docker 部署

```bash
docker-compose up -d
```

## 專案結構

```
pionex-tg-bot/
├── README.md              # 本文件
├── CLAUDE.md              # Claude Code 工作指南
├── .env.example           # 環境變數範本
├── requirements.txt       # Python 依賴
├── docker-compose.yml     # Docker 部署設定
├── Dockerfile
└── src/
    ├── main.py            # 程式入口
    ├── config.py          # 設定管理
    ├── bot/
    │   ├── telegram_bot.py    # Telegram bot 主程式
    │   └── handlers.py        # 指令處理器
    ├── pionex/
    │   ├── client.py          # Pionex REST API client
    │   └── auth.py            # API 簽章
    ├── ai/
    │   ├── agent.py           # Claude AI agent
    │   ├── tools.py           # 工具定義
    │   └── prompts.py         # System prompt
    └── utils/
        ├── logger.py          # 日誌
        └── exceptions.py      # 自訂異常
```

## 安全性建議

1. **絕對不要** 將 `.env` 檔案提交到 git（已在 `.gitignore` 中）
2. **Pionex API Key 啟用 IP 白名單**，限制只有部署伺服器可存取
3. **使用 `ALLOWED_USER_IDS`** 限制只有你自己能操作 bot
4. **永遠不要** 給 API Key 提現權限，只給 Read + Trade
5. 部署到雲端時使用 secret manager（如 AWS Secrets Manager、Doppler）
6. 定期輪換 API Key

## 風險提醒

⚠️ **這只是技術框架，不構成投資建議**

- 自動化交易有風險，可能造成虧損
- 在投入大額資金前先用小額測試
- Claude AI 可能誤判意圖，**所有交易動作都應該有人工二次確認**
- 設置 `ALLOWED_USER_IDS` 防止他人惡意操作
- 建議在 staging 環境跑一週後再上生產

## 開發指南

請參考 [CLAUDE.md](./CLAUDE.md) 了解 Claude Code 工作流程。

## License

MIT
