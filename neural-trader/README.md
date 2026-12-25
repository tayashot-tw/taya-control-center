# Fly Crypto：本地 GPU 仿生交易研究程式

**Windows 桌面 EXE：請見 [桌面程式說明](DESKTOP_README.md)，直接開啟 `dist/FlyNeuralTrader/FlyNeuralTrader.exe`。**

**新版完整連接組／BigONE 交易入口：請先閱讀 [實盤使用說明](LIVE_README.md)。** 新版使用完整 MaleCNS 圖與自訂 GPU 脈衝模擬；雙擊 `start-live.cmd` 由使用者自行啟動實盤。下方內容保留為最初的簡化蘑菇體回測版本，與新版不是同一個模型。

**即時直播頁面**：
- 公開實盤直播：[PAXG／KAS 實盤直播｜模擬果蠅神經交易與即時放電（YouTube Live）](https://www.youtube.com/watch?v=9sQurVo-luE)
- 本機去識別化直播頁（OBS 瀏覽器來源）：`http://127.0.0.1:8765/broadcast?mode=live`（原始碼位於 [`dashboard/broadcast.html`](dashboard/broadcast.html) 與 [`broadcast_view.py`](broadcast_view.py)）

使用 PyTorch 在本機 NVIDIA GPU 訓練果蠅蘑菇體啟發模型，根據已收盤 OHLCV 預測下一根開盤至再下一根開盤的報酬，於歷史資料中模擬現貨買進／賣出。

這是簡化的仿生模型，沒有載入果蠅全腦 connectome，也沒有完整脈衝神經元或生物多巴胺學習。結構為 16 個市場特徵 → 2048 個固定稀疏連結的 Kenyon-like 單元 → 每筆保留前 5% 激活 → 可訓練線性 MBON-like 預測層。學習方法為監督式 AdamW。

## 在這台電腦執行

在 PowerShell 切換至本目錄：

```powershell
.\setup.ps1
.\.venv\Scripts\python.exe fly_crypto.py doctor
.\.venv\Scripts\python.exe fly_crypto.py download --symbol BTCUSDT --out data/btc.csv
.\.venv\Scripts\python.exe fly_crypto.py backtest --csv data/btc.csv --out runs/btc
```

本次建置已在 `.tools/uv.exe` 放置 uv，並用它建立獨立 Python 3.12 環境。若複製到其他電腦，先依 [uv 官方文件](https://docs.astral.sh/uv/getting-started/installation/) 安裝 uv。`setup.ps1` 會下載 CUDA 12.8 版 PyTorch（約數 GB）。需要可相容的 NVIDIA 驅動；是否可運算以 `doctor` 的實際矩陣測試為準。預設強制 CUDA，不能使用 GPU 時直接報錯；可手動指定 `--device cpu`。

若行情端點受網路或地區限制，可提供自己的 CSV。下載器只取 Binance 最近最多 1000 根一小時 K 線，捨棄未收盤 K 線，不需要 API Key。此資料量只適合示範，長期評估應使用跨行情周期資料。

離線驗證：

```powershell
.\.venv\Scripts\python.exe fly_crypto.py demo-data
.\.venv\Scripts\python.exe fly_crypto.py backtest --csv data/demo.csv --epochs 3 --out runs/demo
.\.venv\Scripts\python.exe -m unittest -v
```

合成資料僅驗證程式流程，不能證明策略有效。

## CSV 與輸出

CSV 欄位必須為 `timestamp,open,high,low,close,volume`，使用 UTC ISO 時間、固定 K 線間隔、時間遞增且無重複。時間代表該 K 線開盤時間；特徵與訊號於該 K 線收盤後才可用。

- `report.json`：測試區間報酬、最大回撤、交易次數、買入持有比較、參數與裝置。
- `trades.csv`：每根測試 K 線的預測、動作、成交時間、現金、部位和權益。期末平倉費計入報表最終權益，CSV 最後一列仍是平倉前持倉與市值。
- `model.pt`：最佳驗證模型權重、訓練集標準化參數與設定，供後續開發使用；目前 CLI 每次回測重新訓練。

資料依時間切成 60% 訓練／20% 驗證／20% 測試，分界前移除兩筆標籤，標準化只用訓練區間。驗證損失選擇模型，最後測試區間僅作一次評估。修改參數並重看同一測試集會造成測試集過擬合。

## 模擬買賣與限制

預設預測報酬高於 0.3% 時，把現貨部位調整到資產的 25%；否則賣出至空倉。每次調整不足 1 報價幣時略過。沒有槓桿與放空。單邊手續費 10 bps、滑價 5 bps，均從現金扣除；1 bps = 0.01%。

以已收盤 K 線產生訊號，下一根開盤成交；現實中存在資料接收及下單延遲，不能保證以開盤價成交。回撤達 10% 時鎖定停止買入並於下一個模擬成交時點平倉，價格跳空可能讓實際回撤超過設定值。回撤只在開盤標價檢查，沒有逐筆或盤中停損。未建模訂單簿、最小下單量、撮合失敗、稅務與市場衝擊。

```powershell
.\.venv\Scripts\python.exe fly_crypto.py backtest --csv data/btc.csv --epochs 30 --neurons 2048 --max-position 0.25 --max-drawdown 0.10 --fee-bps 10 --slippage-bps 5 --threshold 0.003
```

本版提供歷史模擬交易，不會連線帳戶送出真實訂單，也不包含即時輪詢交易迴圈。若要擴充實盤，需先決定交易所、交易對、時間粒度與資金限制，再實作金鑰管理、最小交易量、訂單狀態同步、重啟復原與重複下單保護。仿生結構不代表具有獲利能力，回測結果也不保證未來報酬。

## 本機驗證紀錄

2026-12-12（台北時間）：Python 3.12.16、PyTorch 2.11.0+cu128，NVIDIA GeForce RTX 5070 Laptop GPU。CUDA 矩陣運算、4 項單元測試、合成資料 3 輪訓練及 BTCUSDT 真實資料 10 輪訓練皆已完成。實際套件版本見 `requirements-tested.txt`。

此次下載 999 根已收盤一小時 K 線；未參與訓練的最後 20% 測試區間為台北時間 2026-12-04 22:00 至 2026-12-12 21:00。初始 10,000 報價幣，期末模擬權益 9,846.59，含成本報酬 -1.53%，最大回撤 1.67%，共 44 筆調整及期末平倉訂單。完整結果在 `runs/btc/report.json`。這次測試為虧損，且時間短，不能視為策略已驗證可獲利。

## 資料來源

- [果蠅蘑菇體的稀疏編碼與感覺運動模型](https://pmc.ncbi.nlm.nih.gov/articles/PMC7668073/)
- [PyTorch 2.7 與 CUDA 12.8 / Blackwell 支援](https://pytorch.org/blog/pytorch-2-7/)
- [Binance Spot REST API](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md)
