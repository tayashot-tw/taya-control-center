# TAYA Control Center｜AI 維護交接（De-identified）

> 更新時間：2026-12-27 · 分支：`feat/colab-cloud-research` · 核心版本：`2.5.0-r14-kas-only`

## 可直接貼給下一位 AI

```text
請接手維護本倉庫（taya-control-center），並以繁體中文溝通。
請先讀取 HANDOFF.md 與 README.md，核對目前分支、最近提交與工作區狀態。
規則：
1. 本倉庫為公開／去識別化版本，嚴禁寫入真實網域、內網 IP、私鑰、API Key、憑證或個資；提交前必跑 scripts/audit_release.py 確認 0 leaks。
2. 每次完成修正或功能變更後，必須同步更新本 HANDOFF.md。
3. 回報時明確區分「已實測」與「尚未驗證」。
```

## 最新變更（`2.5.0-r14-kas-only`）

- **神經元核心 (`neural-trader/`)**：
  - 新增 `ACTIVE_PAIRS = ('KAS-USDT',)`（`bigone_client.py`），全面停用 `PAXG-USDT` 模型載入、K 線／深度抓取、GPU 推論與 checkpoint 寫入，專注 `KAS-USDT` 單幣實盤並保留 `PEARL` 自動換匯與帳本防呆（若帳本出現 `PAXG > 0`，`portfolio.check_universe` 強制 fail-closed 停機）。
  - 保留 R13 風控升格機制（`trailing_hysteresis_pct=0.01`、`RISK_REPRICE_DOWN`、`risk_escalate_seconds=60` 升格 0.15% 滑價保護限價、`STOP_LOSS` 立即保護限價、小時級波段模式）。
- **全介面同步**：
  - 本機儀表板與 OBS 直播頁（`neural-trader/dashboard.py`、`broadcast_view.py`、`dashboard/*`）：預設單欄 `KAS-USDT` 版面，OBS 支援 `fly-broadcast` meta 版本熱重載（`kas-20261227-1`）。
  - Windows 統一控制中心（`windows-control-center/Unified.cs`、`NativeTests.cs`）：報價健檢改測 `KAS-USDT/ticker`，移除 PAXG 資金輸入欄，保留 Colab／Google AI 免費額度護欄與 3 天自動離線研究排程。
  - NAS 閘道行動網頁（`nas-gateway/fly.js`）：支援依 `active_pairs` 動態單欄渲染 `KAS 單幣行情與決策`。

## 目錄結構

- `neural-trader/`：Python / PyTorch GPU 果蠅神經交易核心、本機 Dashboard、OBS 投影與測試套件（284 項 `unittest` + Node 前端測試）。
- `windows-control-center/`：C# WinForms 統一控制中心（神經元、Colab 研究、挖礦、SSH 日誌、本地稽核）。
- `nas-gateway/`：Node.js 遠端監控閘道與行動端網頁介面（支援端到端加密驗證與 Colab 設定同步）。
- `android-app/`：Android 監控 App（`6.1.5`）。
- `scripts/audit_release.py`：發佈前去識別化與機敏外洩掃描工具。

## 驗證指令

```powershell
# Python 單元測試
python -m unittest discover -s neural-trader -p "test_*.py"

# 去識別化與外洩稽核（推送前必跑）
python scripts/audit_release.py
```
