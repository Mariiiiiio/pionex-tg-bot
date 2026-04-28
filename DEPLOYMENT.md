# 部署指南

## 推薦部署平台

### 方案 1：Railway（最簡單，5 分鐘上線）

1. 將專案 push 到 GitHub
2. 到 [railway.app](https://railway.app) 用 GitHub 登入
3. 點 New Project → Deploy from GitHub → 選你的 repo
4. 在 Variables 頁面貼上 `.env` 的所有變數
5. Railway 會自動偵測 Python 並用 `Dockerfile` build
6. 完成後在 Settings → Networking 啟用 health check

成本：約 $5/月（512MB RAM）

### 方案 2：Fly.io（全球節點）

```bash
brew install flyctl
fly auth login
fly launch  # 會自動讀取 Dockerfile
fly secrets set TELEGRAM_BOT_TOKEN=xxx ANTHROPIC_API_KEY=xxx ...
fly deploy
```

成本：免費額度（256MB RAM，每月 3 GB 流量）

### 方案 3：Cloudflare Workers（不建議）

❌ Cloudflare Workers 對長連線、polling 支援不好，不適合本專案。

### 方案 4：自架 VPS（DigitalOcean / Linode）

```bash
ssh user@your-server
git clone <your-repo>
cd pionex-tg-bot
cp .env.example .env
nano .env  # 編輯填入 keys
docker-compose up -d
docker-compose logs -f
```

## 安全 Checklist

部署到生產環境前確認：

- [ ] `.env` 沒有被 commit 到 git
- [ ] Pionex API Key 已啟用 IP 白名單，只允許部署伺服器 IP
- [ ] Pionex API Key 沒有開啟 Withdraw 權限
- [ ] `ALLOWED_USER_IDS` 已設定，只有自己的 Telegram ID
- [ ] `CONFIRM_MODE` 設為 `always` 或 `large_only`
- [ ] 設置監控告警（例如 UptimeRobot）
- [ ] 先用 50 USDT 等小額測試一週再放大
- [ ] 定期檢查 `logs/` 目錄看是否有異常

## CI/CD 設置（GitHub Actions）

建立 `.github/workflows/deploy.yml`：

```yaml
name: Deploy

on:
  push:
    branches: [main]

jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: superfly/flyctl-actions/setup-flyctl@master
      - run: flyctl deploy --remote-only
        env:
          FLY_API_TOKEN: ${{ secrets.FLY_API_TOKEN }}
```

## 監控建議

1. **應用健康度**：UptimeRobot 監控 webhook（如果用 webhook）
2. **錯誤追蹤**：整合 Sentry
   ```python
   import sentry_sdk
   sentry_sdk.init(dsn="https://xxx@sentry.io/xxx")
   ```
3. **交易記錄**：把所有 `create_spot_grid_bot` 的結果寫入資料庫
4. **警報**：當餘額低於閾值或 bot 連續失敗時透過 Telegram 通知自己

## 故障排除

### Bot 沒回應
1. 檢查 `docker-compose logs bot`
2. 確認 Telegram Bot Token 正確
3. 確認 webhook 沒被別人佔用：`curl https://api.telegram.org/bot<TOKEN>/deleteWebhook`

### Pionex API 401 錯誤
- 檢查 timestamp 是否與 Pionex 伺服器同步（差 < 5 秒）
- 確認 API Key 還在效期內
- 確認 IP 白名單包含你的伺服器 IP

### Claude API rate limit
- 切換成 Sonnet 4.6 降低成本
- 加入訊息冷卻時間（每用戶 5 秒一次）
