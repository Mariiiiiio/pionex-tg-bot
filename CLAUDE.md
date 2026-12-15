# CLAUDE.md

此檔案為 Claude Code 在處理本專案時的工作指南。

## 專案目的

透過 Telegram bot 介面，整合 Claude AI 與 Pionex 交易所 API，實現自動化現貨網格交易。

## 技術棧

- Python 3.11+ (async/await)
- `python-telegram-bot` v20+ (異步 Telegram bot 框架)
- `claude-agent-sdk`（透過 Claude Code 使用訂閱登入，Pionex 工具以 in-process MCP 提供）
- `httpx` (異步 HTTP client)
- `pydantic-settings` (設定管理)
- `loguru` (結構化日誌)

## 開發守則

### 1. 安全第一
- 絕不在 log 或回傳訊息中印出 API Key、Secret
- 所有對 Pionex API 的寫入操作都要先呼叫 `check_params` 驗證
- Telegram 訊息接收後先用 `ALLOWED_USER_IDS` 過濾

### 2. 異步原則
- 所有 I/O 操作（HTTP 請求、Telegram、檔案讀寫）都使用 async
- 不要在 async 函式裡用 `requests`，改用 `httpx.AsyncClient`
- 使用 `asyncio.gather` 平行化多個獨立請求

### 3. AI Agent 設計
- Claude 的 system prompt 要明確聲明：建立或取消機器人時要先取得用戶確認
- 工具定義使用清晰的 JSON schema，欄位描述要精確
- 多步驟操作走 `tool_use` 循環，最多 10 輪避免無限迴圈

### 4. 錯誤處理
- Pionex API 錯誤要捕獲並翻譯成易懂訊息給用戶
- 網路錯誤要重試（指數退避，最多 3 次）
- 任何 unhandled exception 都要記錄並回傳「系統錯誤，請稍後再試」

## 重要檔案位置

- 設定中心：`src/config.py`
- 入口：`src/main.py`
- Pionex API 邏輯：`src/pionex/client.py`
- Claude tools 定義：`src/ai/tools.py`
- System prompt：`src/ai/prompts.py`

## 常見任務指令

```bash
# 安裝依賴
pip install -r requirements.txt

# 啟動 bot（開發模式）
python -m src.main

# 跑測試
pytest tests/

# 格式化程式碼
ruff format src/

# Lint
ruff check src/

# 型別檢查
mypy src/
```

## 部署目標

優先支援以下平台部署（依序嘗試）：
1. Railway（最簡單，free tier 夠用）
2. Fly.io（全球節點）
3. AWS ECS / Lambda（企業級）
4. 自架 VPS（極致客製）

## Spec-Driven Development

新增功能流程：
1. 在 `docs/specs/` 建立 spec markdown 描述需求
2. 在 spec 中列出：使用者故事、API 介面、測試條件
3. 用 Plan Mode 讓 Claude 先擬定實作計畫
4. 確認計畫後再執行
5. 完成後跑 `pytest` 確保測試通過

## 已知限制

- Pionex API rate limit：每 IP 每秒 10 次請求
- Telegram message 上限 4096 字元，超過要分段傳送
- Claude tool use 單次回應最多輸出 8192 tokens

## 待辦清單（Roadmap）

- [ ] 加入 PostgreSQL 持久化機器人狀態
- [ ] 整合 TradingView webhook 作為訊號來源
- [ ] 實作 stop-loss 自動觸發邏輯
- [ ] 多帳戶支援
- [ ] Web dashboard（FastAPI + React）
