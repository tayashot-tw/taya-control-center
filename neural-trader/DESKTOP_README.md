# Fly Neural Trader 桌面程式

雙擊 `dist/FlyNeuralTrader/FlyNeuralTrader.exe`。這是原生 Windows 視窗，內含 Python、PyTorch CUDA、介面及完整模型所需圖檔，不需先執行批次檔或安裝 Python。請保留整個 `FlyNeuralTrader` 資料夾（包括 `_internal` 與 `FlyNeuralWorker.exe`），不能只複製單一 EXE。

本機版本的 `app-home.json` 指向現有 `fly-crypto` 資料夾，沿用原本 `runs` 帳本、腦狀態與停止旗標，不建立新的 13 PEARL 本金。複製到另一台電腦時，請明確設定此路徑與遷移原帳本；不要同時運行兩份。模型資產隨程式附帶，NVIDIA 驅動仍須支援 CUDA 12.8。

開啟只啟動／連接本機顯示服務，不會啟動實盤。在程式輸入 API Key 和 Secret → 按「驗證 API（唯讀）」→ 由使用者按「啟動實盤」並確認，才會交由神經模型操盤。金鑰遮蔽顯示，只經本機 HTTP 與子程序 stdin 傳遞，不儲存於檔案／命令列。驗證逾時或修改金鑰後需重驗。

介面顯示程序錯誤、帳本、決策限價與數量、實測神經放電、樣本 raster 及人工獎懲。過期神經資料會標示為最後快照。完整 Dashboard 保留原有分時行情、礦池與其他面板。本視窗是私人控制台，不適合加入直播；OBS 繼續使用原本 `/broadcast?mode=live` 去識別頁面。

關閉桌面視窗只關閉顯示，不會停止或取消真實委託。請使用「要求停止實盤」，並核對控制台回報；訂單狀態不明時不自動重送。已停止的程序不會由修復或開啟桌面介面自動恢復。

## 本次修復

實際錯誤為 Windows `WinError 5`：替換 `runtime.partial → runtime.json` 被拒。狀態寫入改用唯一暫存檔與有上限的分享鎖重試。單純心跳／神經監測寫入失敗不再中止交易核對；交易帳本寫入失敗仍會拋出錯誤，禁止繼續送單。腦狀態替換也加入相同的短暫鎖重試。

## 重建與診斷

開發環境安裝 `pyinstaller==6.22.3`，執行 `.venv/Scripts/python.exe -m PyInstaller FlyNeuralTrader.spec --noconfirm`。套件使用 PyInstaller 的共享多執行檔資料夾封裝；不會封裝 API 金鑰或 `runs`。

`FlyNeuralWorker.exe --self-test --brain` 僅以合成 K 線做 GPU 完整圖測試，不連接交易 API、不修改交易帳本、不送單。`runs/desktop-server.log` 為桌面啟動的顯示服務紀錄。實盤仍需使用者親自啟動。
