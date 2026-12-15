# 儀表板欄位盤點（2026-12-15）

來源是 `tests/fixtures/pionex/` 的真實回應、`logs/ora_state.json` 和 Ora 訊號 API 的 `sig`。
「App 名稱」是推測的 Pionex App 用語，還沒對照 App 截圖核對。

## 對帳表（每個合約和方向一列）

| 欄 | 來源欄位 | 處理 | App 名稱 | 理由 |
|---|---|---|---|---|
| 合約 | sig `sym`、bot `sym`、倉位 `symbol` | 保留，去掉 `_USDT_PERP` | 合約 | 串接鍵 |
| 方向 | sig `side`、bot `side`、倉位 `positionSide` | 保留，顯示多或空 | 方向 | 串接鍵，hedge mode 下同一合約可以多空並存 |
| 判定 | `reconcile()` 的 verdict | 保留，短標籤，說明句放在第二行 | 無 | 回答「哪裡不對」 |
| Ora | sig `type`、`order.type` | 合併成一格：開倉、等限價、成交、平倉、取消 | 無 | 三方之一 |
| Bot | 狀態檔 `live`，有沒有記錄 | 合併成一格：真單、模擬、無紀錄 | 無 | 三方之一 |
| 交易所數量 | 倉位 `netSize` 的絕對值 | 保留 | 持倉數量 | 三方之一，對 App 的依據 |
| 止損 | 止損單 `state`、sig `stop` | 合併：狀態加觸發價 | 止盈止損 | 最常見的不一致來源 |
| 名目 USDT | `netSize` × `markPrice` | 保留，算總曝險 | 倉位價值 | 摘要的總曝險 |
| 未實現損益 USDT | 倉位 `unrealizedPnL` | 保留，紅綠加正負號 | 未實現盈虧 | 摘要的總損益 |
| 開倉均價、標記價格、強平價格、保證金 | 倉位 `avgPrice`、`markPrice`、`liquidationPrice`、`initialMargin` | 刪除 | 開倉均價等 | 對帳用不到，App 上有 |
| plan_id、triggerId、clientOrderId | sig、狀態檔、止損單 | 刪除 | 無 | 內部串接用 |

## 網格機器人

| 欄 | 來源欄位 | 處理 | 理由 |
|---|---|---|---|
| 幣種、類型 | `base`、`buOrderType` | 保留 | |
| 方向和槓桿 | `buOrderData.trend`、`leverage` | 合併成一格 | 現貨網格沒有 |
| 區間 | `bottom`、`top` | 保留 | |
| 投入 USDT | `quoteInvestment` | 保留 | |
| 名目 USDT | `grid_notional()`，也就是投資額乘以槓桿；現貨網格用投資額 | 保留，算總曝險 | 和 bot 的風控同一套算法 |
| 網格利潤 USDT | `gridProfit` | 保留，算總損益 | 回應沒有未實現損益，這是已實現的 |
| 24 小時利潤、資金費、強平價 | `gridProfit24h`、`fundingFeePayment`、`liquidationPrice` | 刪除 | 不影響對帳 |

## 摘要條

- 待處理：判定等級為 bad 和 warn 的筆數，分開算。
- Bot：模式（dry 或 live）和狀態檔的倉位數相對於 `ORA_MAX_OPEN`。
- 總曝險：合約倉位名目加上網格名目。
- 總損益：合約未實現損益加上網格利潤，旁邊分開列出兩者，因為一個還沒實現、一個已經實現。
- 每個來源（Ora、bot 狀態檔、Pionex）的讀取時間和錯誤，一定要顯示。
