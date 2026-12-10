# Spec：合約網格與定期套利

狀態：D1–D4 已決定，D1b、D5–D8 待決（見「待決事項」）。日期：2026-12-10。

## 目標

讓 bot 能開設與管理 Pionex 合約網格，並把閒置 USDT 自動存入套利產品。所有資金風險由程式寫死的上限把關，不依賴 Claude 的判斷。每個寫入動作都留下可稽核的紀錄。結果要能用 Pionex 自己的回應驗證，不只靠我們的測試。

## 使用者故事

1. 收到訊號後，bot 依訊號的方向與槓桿擬好合約網格參數，送 Telegram 按鈕給我確認，我按下確認後才開倉。
2. 任何會讓合約總曝險超過上限的動作（開倉、加碼、加保證金、恢復），bot 直接拒絕並說明原因，連按鈕都不出現。
3. 我的合約網格離強平價太近，或資金費率成本變高時，bot 通知我一次，狀態恢復後不重複通知。
4. 帳上閒置的 USDT 自動存進套利產品，存完通知我存了多少、目前年化多少。
5. 每天 bot 比對 Pionex 實際狀態和它自己的紀錄，有出入就通知我。

## 已驗證的事實

以下全部來自 2026-12-10 用你的 key 打唯讀端點的實際回應（錄在 `tests/fixtures/pionex/`，只存本機），以及官方 MCP 套件 `@pionex/pionex-trade-mcp@0.2.51` 的原始碼。

### 帳戶現況（實測）

- 合約帳戶已開通：`/uapi/v1/account/detail` 回傳 28 個 quote 的 `riskState` 全部是 `TRADING`。
- 帳上可能已有在 App 開的合約網格。現有的價格監控只看現貨網格，所以**這些機器人目前沒被 bot 監控**。
- 總資產來源：`/api/v1/wallet/balancesFull` 的 `totalInUsdt`，涵蓋現貨、機器人、套利、合約帳戶。

### 合約網格欄位（官方 MCP 原始碼）

| 端點 | 欄位格式 |
|---|---|
| `futuresGrid/create`、`futuresGrid/checkParams` | 同一組 `buOrderData`：`top`、`bottom`（字串）、`row`（數字）、`grid_type`（snake_case）、`trend`（`long` / `short` / `no_trend`）、`leverage`（數字）、`quoteInvestment`（camelCase 字串）、`extraMargin`（**十進位字串**）。`base` 要加 `.PERP` |
| `futuresGrid/adjustParams` | 扁平 body：`buOrderId`、`type`（`invest_in` / `adjust_params` / `invest_in_trigger`）、`extraMargin`（**布林**）、`extraMarginAmount`（數字）、`quoteInvestment`（數字）、`top`、`bottom`、`row` |
| `futuresGrid/reduce` | `buOrderId`、`reduceNum`（整數） |
| `futuresGrid/cancel` | `buOrderId`、`closeSellModel`（只有 `TO_QUOTE` / `TO_USDT`，沒有 `NOT_SELL`）、`immediate`、`closeSlippage` |

文件中的 `extra_margin`（布林）+ `extra_margin_amount` 寫法，官方套件沒有使用。我們以官方套件為準：create 和 checkParams 用 `extraMargin` 字串，adjustParams 用 `extraMargin` 布林。

官方套件沒有實作的端點：`pause`、`resume`、`addMargin`、`reduceMargin`、`updateTriggerProfitLoss`，以及所有 `*Check`（`checkParams` 除外）。這些只能以 API 文件為準，靠 Pionex 的 `*Check` 端點驗證。

### checkParams 的回應（實測，未下單）

- BTC 1x 投資 20 USDT：被拒，`less than min investment`，最小投資 42.9 USDT。
- BTC 10x 投資 20 USDT：通過。回傳 `estimatePosition`（0.002 BTC）、`estimateLiquidationPriceDown`（39892.76）、`estimateLiquidationPriceUp`、`estimateExtraMargin`、`estimateFee`。

所以**開倉前距強平價的距離可以直接用 Pionex 自己的估計值**，不需要自己寫強平公式。名目金額可以用 `estimatePosition × 現價` 算出。

### 可行性：10% 名目上限下能開多大（實測）

名目上限是總資產的 10%。以下以總資產 100 USDT 為例，名目上限是 **10 USDT**。每個交易對用 2 格的網格，以 checkParams 測最小投資額：

| 交易對 | 1x 最小投資 | 10x 最小投資 | 10x 開倉時距強平 |
|---|---|---|---|
| BTC | 5.1 | 0.5 | 30.0% |
| ETH | 1.56 | 0.16 | 10.4% |
| SPYX | 7.62 | 0.77 | 9.7% |
| NVDAX | 1.42 | 0.15 | 10.2% |
| AAPLX | 2.94 | 0.38 | 10.0% |
| QQQX | 5.49 | 0.56 | 27.9% |
| TSLAX | 2.98 | 0.31 | 28.0% |

結論：

- 功能可行，但在目前資產規模下只能開很小的網格。10x 時投資額上限約 1 USDT，1x 時約 10 USDT。
- 10 格的 BTC 10x 網格最少約 21 USDT 名目，**超過上限，無法開設**。
- 多數交易對在 10x 時距強平只有約 10%，**低於 15% 門檻，會被擋下**。要通過門檻，實際上得用較低槓桿。
- SOL 的投資額必須四捨五入到小數 2 位，否則 Pionex 拒絕（`quote_investment not match spending precision`）。

### 其他

- `common/symbols?type=PERP` 有 543 個合約，**沒有最大槓桿欄位**。最大槓桿的來源只剩 `futuresGrid/aiStrategy` 的建議（BTC 做多：保守 5x、穩健 10x、激進 15x）和 checkParams 的錯誤訊息。
- 美股代幣合約存在：`AAPLX`、`NVDAX`、`TSLAX`、`SPYX`、`QQQX`、`COINX`、`MSTRX`、`TQQQX` 等，都有 `_USDT_PERP`。
- 資金費率：`/api/v1/market/fundingRates` 必須帶 `symbol`（例如 `BTC_USDT_PERP`）。合約網格本身的回應另有 `totalFundingFee`、`fundingFeePayment`。
- 套利產品（USDT）有 4 個：新用戶專屬（上限 $1500）、Stable、Stable (USDC)、VIP 專屬。**回應中沒有期限、鎖倉期或提前贖回欄位**，只有 `apr`、`publicLendingApr`（1/7/30 天年化）和收益發放時間。產品描述寫的是「自動再平衡」，看起來不是固定期限產品（推測）。
- 套利 `stake` / `unStake` 支援 `uniqueId` 冪等鍵。

## 設計

### 資料形狀

核心是一張寫入動作登錄表。每個寫入動作是一筆資料，執行流程只寫一次：

```
WriteSpec
  name            工具名稱，例如 futures_grid_create
  check           對應的 Pionex *Check 呼叫，沒有就是 None
  exposure        (輸入, check 回應, 帳戶快照) -> 這個動作造成的曝險變化
  confirm         ConfirmPolicy：BUTTON / AUTO_NOTIFY
  execute         真正的 Pionex 呼叫

執行流程（所有寫入共用，不可略過任何一步）：
  解析輸入 → check → 風險評估 → 確認 → 執行 → 稽核紀錄
```

風險評估是純函式，不碰網路：

```
evaluate(proposal: Exposure, account: AccountSnapshot, limits: RiskLimits) -> Allowed | Rejected(原因清單)
```

- `RiskLimits` 在啟動時從 `.env` 解析一次，之後內部只信任型別。
- `AccountSnapshot`：總資產（`totalInUsdt`），加上所有運行中合約網格目前的曝險。
- `Exposure`：保證金、名目金額、槓桿、方向、交易對、開倉時 Pionex 估計的強平價。

**名目金額的定義：最壞情況，`投資額 × 槓桿`**。不採用 checkParams 的 `estimatePosition × 現價`，因為實測多個交易對開倉時的初始部位是 0（例如 QQQX、TSLAX），用它算會讓任何金額都通過上限。網格之後成交買單，部位會一路長到接近 `投資額 × 槓桿`，所以上限要用這個值算。

**「只算 bot 開的」的判定**：機器人回應中有 `keyId` 欄位。在 App 或舊 API key 開的機器人，`keyId` 是舊 key 的值。規則反過來寫：`.env` 的 `EXTERNAL_KEY_IDS` 列出舊 key 的 `keyId`，**不在這份清單裡的機器人一律算進上限**。這樣不需要先開一次倉才知道自己的 `keyId`，判定錯誤時也會偏向保守（例如在 App 新開的機器人也會被算進去）。這個判定直接從 Pionex 的資料推導，重啟或本機紀錄遺失都不影響。

**名目金額取哪個欄位**：運行中的機器人有 `quoteInvestment`、`initQuoteInvestment`、`usdtInvestment`、`leverage`、`setLeverage` 等欄位（實測）。取投資類欄位的最大值，乘以槓桿類欄位的最大值，並用契約測試鎖定。暫停中、或 `canceling=true` 的機器人仍然算進去。

### 訊號介面

訊號來自你另一個專案，傳輸方式還在設計中（D1b）。這裡先定資料契約，傳輸層之後再接：

```
Signal
  signal_id      字串，冪等鍵。同一個 signal_id 只處理一次
  symbol         例如 ETH、NVDAX（自動補 .PERP）
  trend          long / short / no_trend
  leverage       整數，超過 10 直接拒絕，不會自動降成 10
  top, bottom    選填。缺少時用 aiStrategy 的區間
  grid_count     選填
  invest_quote   選填。缺少時用名目上限內的最大值
  expires_at     過期的訊號直接丟棄
```

在另一個專案接上之前，先用 Telegram 指令 `/signal {JSON}` 手動送訊號，走完全相同的流程。訊號只產生「待確認的開倉提案」，仍然要你按 ✅ 才會開倉。

**合約開倉只能由訊號觸發**。Claude 拿不到開倉工具，所以不能自己決定槓桿或方向。Claude 只能對已存在的機器人做調整、暫停、關閉，而且同樣要經過登錄表的檢查與按鈕確認。

現有的現貨寫入工具搬進同一張表，`agent.py` 裡依工具名稱分支的 `needs_confirmation` 刪掉。

### 設計候選

| | A. 登錄表加單一流程（建議） | B. 每個產品一個模組 |
|---|---|---|
| 形狀 | `WriteSpec` 表加一個通用執行器 | `futures.py`、`arbitrage.py` 各自呼叫 check、風險、稽核 |
| 新增一個寫入動作 | 在表裡加一筆 | 寫一個函式，並記得呼叫 check、風險、稽核三步 |
| 漏掉風險檢查或稽核的可能 | 結構上不可能 | 照抄最近的範例就可能漏 |
| 程式量 | 較少 | 較多，重複的流程程式碼 |

建議 A。理由是「不能略過 check 和風險」是這個功能最重要的不變條件，A 把它變成結構，B 只能靠紀律。

### 風險上限（程式強制）

| 上限 | 執行位置 | 數值 |
|---|---|---|
| 槓桿上限 | 開倉、調整前 | **10x** |
| 允許方向 | 開倉前 | 只允許訊號給的方向 |
| 可交易幣種 | 開倉前 | 白名單（D6） |
| bot 開的合約網格總名目金額 | 開倉、加碼、加保證金、恢復前 | **總資產 10%**，以 `投資額 × 槓桿` 計，不含外部機器人 |
| 開倉時距強平價最小距離 | 開倉前，用 checkParams 的 `estimateLiquidationPriceDown/Up` | **15%** |

被拒絕的動作不出確認按鈕，直接回覆原因，並寫入稽核紀錄。

**按下確認時重新評估一次**。提案只保存參數和到期時間（預設 5 分鐘），不保存當時的判斷結果。按下 ✅ 時，程式重打一次 check、重建帳戶快照、重跑 `evaluate`，通過才執行。強平距離會隨價格變，10 分鐘前的結果不能用。所有執行都在同一把 `asyncio.Lock` 下排隊，避免兩個提案各自通過、合起來卻超過上限。

**快照必須完整**：運行中機器人清單要翻完所有分頁。任何一頁失敗，快照標記為不完整，增加曝險的動作一律拒絕。剛建立、還沒出現在 Pionex 清單上的機器人，從稽核紀錄補進快照。

**降低風險的動作永遠放行**：cancel、reduce、reduceMargin 不檢查曝險上限，也不因快照失敗而被擋。

**做多、做空檢查一側的強平價，中性（`no_trend`）兩側都檢查**。距離用最新報價計算。Pionex 沒回傳強平估計值、或值 ≤ 0 時，直接拒絕。

**寫入請求不重試**。目前 `_request` 遇到網路錯誤會重試所有請求，包含 POST。建立網格沒有冪等鍵，重試可能重複開倉。修正後只有 GET 會重試。寫入逾時記為「結果未知」，觸發對帳。

**`CONFIRM_MODE` 只管現貨網格**。合約網格和套利的確認方式寫在各自的登錄項目上，不受 `large_only` 門檻影響。

### 每個合約寫入動作對應的 Check

| 寫入動作 | 先打的 Check |
|---|---|
| create | `checkParams` |
| adjustParams（調區間、加碼） | `adjustParamsCheck` |
| reduce | `reduceCheck` |
| addMargin | `addMarginCheck` |
| reduceMargin | `reduceMarginCheck` |
| pause | `pauseCheck` |
| resume | `resumeCheck` |
| **cancel** | **沒有 Check** |
| **updateTriggerProfitLoss** | **沒有 Check** |
| **套利 stake / unStake** | **沒有 Check** |

沒有 Check 的動作改用前置條件把關：cancel 先確認機器人還在運行。updateTriggerProfitLoss 的止損價必須在強平價安全側。stake 金額不能超過可用餘額減保留額，unStake 金額不能超過已存入金額。

### 確認

- 合約網格的所有寫入：走現有 ✅/❌ 按鈕，確認後才執行。
- 套利自動存入：依你的決定，不出按鈕，執行後通知（`AUTO_NOTIFY`）。**這是「全部寫入都要按鈕確認」原則的唯一例外**，在登錄表中明確標記，並寫入稽核紀錄。
- 套利贖回：走按鈕確認。

### 監控擴充

沿用現有的「狀態改變才通知」，狀態表擴充成：

| 狀態 | 條件 |
|---|---|
| 價格出區間、接近邊界 | 沿用現有規則，加入合約網格 |
| 接近強平 | 現價距 `liquidationPrice` 小於 15% |
| 資金費率偏高 | `totalFundingFee` 累計值或目前費率超過門檻（D7） |

監控範圍包含所有運行中的合約網格，不論是不是由這個 bot 開的，所以在 App 開的機器人也會被監控。

### 對帳

每天跑一次，也可以用 `/reconcile` 手動觸發：

- 稽核紀錄中「已建立且未關閉」的機器人，必須出現在 Pionex 的運行中清單。反過來，不在紀錄中的機器人標記為外部建立，只回報，不動它。
- 合約總曝險重新計算，超過上限就通知（例如價格變動或外部建立的機器人造成）。
- 套利：`fetchUserBalances` 的本金，應等於開啟功能時的基準值，加上存入、減去贖回，並允許小額誤差。收益（`profit`）和體驗金（`trialFundAmount`）不計入。贖回可能延遲到帳，所以已送出但未到帳的贖回另外列出，不算錯誤。

對帳只讀不寫，而且每次都從目前狀態重新算，可以安全地重複執行。

### 自動存入套利

- 觸發：每次對帳後。
- 金額：現貨帳戶可用 USDT 減去保留額（D5），超過最小金額才存。
- 產品：從 `fetchProducts` 自動選年化最高、且帳戶有資格的產品，或固定選某個產品（D5）。
- 冪等：每個 UTC 日最多自動存入一次，以稽核紀錄判斷。`uniqueId` 用 `autostake-{日期}`，Pionex 端的去重只當第二道防線，因為它的去重時間窗沒有文件說明。
- 年化變動：存入當下的年化記在稽核紀錄裡。之後跟 `publicLendingApr` 比較，變動超過門檻就通知。

### 稽核紀錄

- 位置：`logs/audit.jsonl`，只能附加。
- 每筆欄位：時間、動作、輸入、check 回應摘要、風險判斷結果、確認方式（按鈕 / 自動）、Pionex 回應或錯誤。
- 執行前先寫一筆 `executing`，完成後寫 `result`。啟動時若發現有 `executing` 沒有對應的 `result`，代表上次在送出後當機，發出「結果未知」通知並立即對帳。
- 每次寫入後 `fsync`。讀取時容忍最後一行不完整。
- 不記錄 API key、secret 或簽章。

### `.env` 功能開關

```
FEATURE_FUTURES_GRID=false
FEATURE_ARBITRAGE=false
FEATURE_ARBITRAGE_AUTO_STAKE=false
```

開關關閉時，相關工具不傳給 Claude，指令也不會註冊。風險上限的數值也放在 `.env`，啟動時驗證，格式不合法就拒絕啟動。

### System prompt「禁止槓桿」條款

| 方案 | 內容 | 取捨 |
|---|---|---|
| P1 | 刪掉禁止條款，改成「合約網格可用槓桿，上限由系統強制」 | 最簡單。但 Claude 可能主動推薦高槓桿 |
| P2 | 保留「不要主動建議提高槓桿」，槓桿只能來自訊號，Claude 不得自行決定 | Claude 只負責轉述訊號，判斷交給程式 |
| P3 | 現貨保持禁止，另立合約網格段落，列出允許的槓桿範圍與風險說明義務 | 最明確。prompt 較長 |

選哪一個由你決定（D8）。

## 待決事項

### 已決定

| # | 問題 | 決定 |
|---|---|---|
| D1 | 訊號來源 | 你自己的另一個專案 |
| D2 | 槓桿硬上限、強平距離 | 10x，開倉時距強平 ≥ 15% |
| D3 | 10% 的計算基準 | 名目金額，只算 bot 開的 |
| D4 | 真錢測試預算 | 小額。實際上受 10% 名目上限限制 |

### 仍待決

| # | 問題 | 說明 |
|---|---|---|
| D1b | 訊號傳輸方式 | HTTP webhook（需要 bot 開一個對外 port，加 HMAC 簽章驗證）、MCP，或繼續用 Telegram。要配合另一個專案的設計 |
| D5 | 自動存入的保留額與產品 | 現貨帳戶要保留多少 USDT 不存入。產品要選年化最高的，還是固定 Stable。新用戶產品上限 $1500 |
| D6 | 可交易幣種清單 | 例如 BTC、ETH、SPYX、QQQX、NVDAX、TSLAX、AAPLX |
| D7 | 資金費率通知門檻 | 例如累計資金費超過投資額的 X% |
| D8 | System prompt 方案 | P1、P2、P3 選一。D1 決定訊號來自外部專案後，P2（槓桿只能來自訊號）最貼近你的流程 |

## 驗收

1. **契約測試**：用 `tests/fixtures/pionex/` 的真實回應測解析與流程。Pionex 欄位一改，測試就要失敗。素材可以用 `python -m scripts.record_fixtures` 重錄。
2. **Property-based testing（hypothesis）**：測 `evaluate()`。任何輸入組合下，通過的提案都不超過槓桿上限、曝險上限、強平距離；任何輸入都不會讓它丟例外。
3. **與官方套件比對**：用官方套件的 `__dryRun` 模式取得同一組參數的 body，和我們的 body 逐欄比對。這只涵蓋 create。其他動作官方套件沒有 dry-run 或沒實作，改用 Pionex 的 `*Check` 端點驗證。
4. **真錢驗收**：用最小金額，一次一個動作，每步做完確認三件事：
   - Pionex App 顯示的區間、槓桿、方向、止損，與 Telegram 確認時一致。
   - 開倉後機器人回應的 `liquidationPrice`，與開倉前 checkParams 的估計值差距在 1% 內。這是跟 Pionex 自己的估計比，不另寫強平公式。
   - 套利動作後，`fetchUserBalances` 與稽核紀錄的存入減贖回一致。

## 不做的事

- 跟單（Smart Copy）、雙幣投資：不在範圍內。
- 自己實作強平價公式：改用 Pionex 的估計值。
- 合約直接下單：Pionex 未開放。

## 實作計畫

### 檔案

| 檔案 | 內容 |
|---|---|
| `src/risk.py`（新） | 純函式，不碰網路。`RiskLimits`、`Exposure`、`AccountSnapshot`、`evaluate()`。金額一律用 `Decimal` |
| `src/audit.py`（新） | 稽核紀錄的寫入與查詢 |
| `src/writes.py`（新） | `WriteSpec` 登錄表、`propose()`、`commit()`、快照建立 |
| `src/signals.py`（新） | `Signal` 資料契約與轉換成開倉參數 |
| `src/pionex/client.py` | 寫入不重試、分頁、合約網格與套利端點 |
| `src/ai/agent.py` | 刪除 `needs_confirmation` 與寫入分支，寫入改走登錄表 |
| `src/bot/handlers.py` | 確認按鈕改呼叫 `commit()`，新增 `/signal`、`/reconcile` |
| `src/bot/monitor.py` | 合約網格納入監控，新增「接近強平」「資金費率偏高」狀態，新增對帳 |
| `src/config.py` | 功能開關、風險上限、`EXTERNAL_KEY_IDS`，啟動時驗證 |

### 階段（每階段結束都有檢查）

| # | 內容 | 檢查 | 可否現在做 |
|---|---|---|---|
| 1 | 寫入不重試、分頁 | 模擬 POST 網路錯誤，只送出 1 次 | 可以 |
| 2 | `risk.py` | hypothesis 性質測試全過（性質清單見下） | 可以 |
| 3 | `audit.py`、`writes.py`，現貨寫入搬進登錄表 | 現有確認行為不變。兩個各自通過但合計超限的提案，第二個在確認時被拒。`executing` 沒有結果時會發出通知 | 可以 |
| 4 | 合約網格 client 方法 | 契約測試、與官方套件 dry-run 逐欄比對、真實 checkParams（唯讀） | 可以 |
| 5 | 帳戶快照 | 真實唯讀執行，快照完整，舊 key 開的機器人判定為外部 | 可以 |
| 6 | 合約寫入登錄項目、`/signal` | 允許幣種清單為空時全部拒絕 | 程式可以寫。啟用要等 D6、D8 |
| 7 | 監控：接近強平 | `/monitor` 顯示既有合約網格與強平距離 | 可以。資金費率要等 D7 |
| 8 | 對帳、`/reconcile` | 真實執行，0 筆不一致 | 可以 |
| 9 | 套利登錄項目、自動存入 | 同一天重跑不會二次存入 | 等 D5 |
| 10 | 真錢驗收 | 依「驗收」清單 | 等 D5、D6、D8 |

### `evaluate()` 的性質測試

1. 任何輸入都不丟例外，結果一定是 `Allowed`，或附帶至少一個原因的 `Rejected`。
2. 通過時，槓桿 ≤ 10。
3. 通過且增加曝險時，既有曝險 + 未入帳曝險 + 本次增加 ≤ 總資產 × 10%。
4. 通過且開倉時，需要檢查的那一側（中性則兩側）強平距離 ≥ 15%。
5. 開倉時缺少強平估計值或報價，一定拒絕。
6. 總資產 ≤ 0 或快照不完整時，增加曝險的動作一定拒絕。
7. 降低曝險的動作不會因為上限或快照問題被拒。
8. 單調性：通過的提案，在總資產增加或既有曝險減少時仍然通過。
9. 方向與訊號不同時拒絕。
10. 幣種不在允許清單時拒絕。

### 與官方套件比對的方法

用 node 執行官方套件，送 `pionex_bot_futures_grid_create` 並帶 `__dryRun: true`，取回 `resolvedBody`，與我們的 body 逐欄比對，包含 JSON 型別。執行時用假的 key、把 `PIONEX_BASE_URL` 指到本機不存在的 port、把 `HOME` 指到暫存目錄，確保就算 dry-run 失效也連不到 Pionex。比對結果存成測試素材，之後跑測試不需要 node。這只涵蓋 create。adjust、reduce、cancel 對照官方套件原始碼的欄位清單；pause、resume、加減保證金官方套件沒有實作，只能靠 Pionex 的 `*Check` 端點驗證。

### 工作分配

- **先做、會卡住後續的**：階段 1、2。其餘都依賴「寫入不重試」和 `evaluate()`。
- **可以平行的**：階段 4（client 端點）、階段 7（監控）互不相干。
- **共用狀態**：`writes.py` 登錄表和 `agent.py` 由同一人依序修改，不平行。稽核紀錄只有一個寫入者，在同一把鎖下寫。
- **最小安全拆法**：一個人負責整條，依階段順序提交。這是同一個功能的連續修改，拆給多人只會在登錄表上互相衝突。

## 實作紀錄（2026-12-10）

### 計畫之後的決定
- **Claude 可以開合約網格，但必須綁定訊號**（用戶決定）。`futures_grid_create` 必須帶 `signal_id`，該訊號必須是 `/signal` 收到、未過期、尚未開過倉的。方向必須等於訊號，槓桿不能高於訊號建議。區間、格數、投資額由 Claude 決定。這等同 P2 的變形，D8 結案。
- **名目金額只用 `leverage`，不用 `setLeverage`**。實測一個既有的合約網格：`leverage=10`、`setLeverage=50`，實際持倉與 10 倍的上限相符。審查建議的「槓桿欄位取最大值」會高估 5 倍。
- **登錄項目只做用戶要求的動作**：開倉、關閉、暫停、恢復、加減保證金。client 已有 invest_in、reduce，但沒有開放給 Claude。改區間與 `updateTriggerProfitLoss` 不做。
- **`.env` 只能讓上限更嚴**。`FUTURES_MAX_LEVERAGE` > 10、`FUTURES_MAX_NOTIONAL_PCT` > 0.10、`FUTURES_MIN_LIQ_DISTANCE` < 0.15 都會讓啟動失敗。

### 實測發現
- 機器人詳情的 `liquidationPrice` 是 `"0"`，強平估計要看 `estimateLiquidationPriceDown/Up`。後者與 `addMarginCheck` 回傳的 Before 值一致。
- 既有的合約網格可能已低於 15% 強平距離，監控啟動後會發一次警示。
- `pauseCheck`、`addMarginCheck`、`reduceMarginCheck`、`reduceCheck` 都接受我們的 body。`resumeCheck` 回 `ORDER_NOT_PAUSED`（正確），`adjustParamsCheck` 回 `LESS_THAN_MIN_INVESTMENT`（金額太小，格式正確）。
- 與官方套件比對的方法改為：從 `dist/index.js` 抽出 body 組裝的純函式（195 行，無網路存取）用 node 執行，不安裝套件依賴。重錄指令：`python -m scripts.record_mcp_bodies <body.js>`。

### 階段狀態
| # | 狀態 |
|---|---|
| 1–8 | 完成，各自一個 commit |
| 9 套利 | 等 D5 |
| 10 真錢驗收 | 等用戶設定 `FUTURES_ALLOWED_SYMBOLS`、`EXTERNAL_KEY_IDS` 並開啟 `FEATURE_FUTURES_GRID` |

### 刻意省略
- 每日自動對帳排程。目前靠啟動時的「結果未知」檢查加上手動 `/reconcile`。
- 資金費率警示（D7）。

## Ora Probata 訊號路徑（2026-12-10，用戶決定）

`src/ora.py` 依 Ora 的交易計畫直接下合約市價單，和上面的合約網格是兩條獨立路徑。用戶決定測試期間：
- **全自動**，不經按鈕確認。
- **槓桿沿用 Pionex 上各合約的設定**。Ora 訊號本身沒有槓桿欄位。帳戶使用逐倉，持倉模式 OPENCLOSE。
- 10x、10%、15%、幣種白名單這幾條上限**只適用於合約網格路徑**，不適用於 Ora 路徑。Ora 路徑的上限只有 `ORA_ORDER_USDT`（每筆名目）和 `ORA_MAX_OPEN`（同時倉位數）。

已知風險（推算，未實測）：逐倉 50x 約在價格反向 2% 時強平。Ora 計畫的止損若比強平價遠，倉位會先被強平，交易所上的止損單來不及觸發。
