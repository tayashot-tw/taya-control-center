# TAYA Unified Control Center (`taya-control-center`)

> Windows 11 統一控制中心（GPU 挖礦安全控制、果蠅連接體神經網路交易實驗、Beszel 採集監督、路由器 SSH 定時日誌）、Synology NAS 安全監控閘道，以及原生 Android 監控 App 的完整去識別化開源套件。
>
> *A de-identified, security-hardened monorepo combining a Windows C# WinForms Control Center, Synology NAS MFA Monitoring Gateway, Native Android Companion App, and GPU Fruit-Fly Connectome Neural Trading Worker.*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

---

## 系統架構（Architecture）

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ Windows 11 Host (RTX GPU / .NET WinForms + Python CUDA + Node Relay)    │
│  ├── windows-control-center/   統一控制中心 UI、挖礦安全守衛、採集監督   │
│  ├── neural-trader/            GPU 果蠅神經網路交易核心 (2.5.0-r12-risk) │
│  └── External (not bundled):   WildRig NG (SHA-256 校驗)、Beszel Agent  │
└───────────────┬─────────────────────────────────────────┬───────────────┘
                │ Outbound HTTPS (RSA-2048 / Ed25519      │ Outbound HTTPS
                │ anti-replay signatures; no inbound port)│ E2E Ciphertext
                ▼                                         ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Synology NAS / Docker (nas-gateway/)                                    │
│  ├── OpenTAKServer Admin + MFA Session Verification                     │
│  ├── Mining / Neural Status & Remote Control API (Allowlisted Actions)  │
│  ├── E2E Mobile Credential Broker (RSA-OAEP + AES-GCM; NAS sees cipher) │
│  └── NUT UPS Power & Electricity Estimation                             │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    │ HTTPS + MFA Session
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Android Native App (android-app/, v6.1.3)                               │
│  └── 原生挖礦啟停、算力/礦池/UPS 總覽、神經盤面與手機驗證中心入口         │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## 模組一覽（Repository Layout）

| 目錄 | 技術棧 | 核心功能 |
| :--- | :--- | :--- |
| [`windows-control-center/`](windows-control-center/) | C# (.NET Framework 4.x WinForms), PowerShell, Node.js | 統一控制中心主程式：WildRig NG 挖礦控制（85°C／拔電／斷線 30 秒保護、定時休息）、Beszel 採集監督、神經交易啟動與策略管理、BE92U／路由器每小時 SSH 唯讀日誌採集與本機稽核。 |
| [`nas-gateway/`](nas-gateway/) | Node.js 20+ (Zero npm deps), Docker Compose | Synology NAS 安全監控閘道：串接 OpenTAKServer 管理員＋MFA 驗證、RSA/Ed25519 簽章防重放、手機端到端加密憑證中繼（`/_taya/control`）、神經盤面即時轉發、PearlHash 與 UPS 狀態。 |
| [`android-app/`](android-app/) | Java, Android SDK 35, Gradle 8.x | 原生 Android 控制與監控 App（`6.1.3`，已移除舊 Armor EdgeAI 模組）：原生獨立挖礦開關、即時算力與狀態、UPS 電費估算與手機驗證中心入口。 |
| [`neural-trader/`](neural-trader/) | Python 3.11+, PyTorch (CUDA), Cryptography, Paramiko | 基於 Janelia MaleCNS v1.0 果蠅連接體拓撲的 GPU LIF 脈衝神經交易實驗系統（`2.5.0-r12-risk`）：支援 BigONE 雙幣被動掛單（`post_only`）、R12 純風控模組（單幣倉位上限＋費後分批停利＋移動止盈鎖利＋硬停損）、離線回放測試，以及去識別化直播畫面（[`dashboard/broadcast.html`](neural-trader/dashboard/broadcast.html)｜[YouTube 即時實盤直播](https://www.youtube.com/watch?v=9sQurVo-luE)）。 |
| [`scripts/audit_release.py`](scripts/audit_release.py) | Python 3 | 自動化去識別化與零外洩掃描工具，確保發布前不含金鑰、帳密、私網 IP、個人網域或二進位執行檔。 |

---

## 關聯專案：OpenTAKServer for Synology DSM（TAK 註冊與管理員審核）

本專案的登入驗證與 TAK 審核入口直接串聯姊妹專案 **[`tayashot-tw/OpenTAKServer-Docker`](https://github.com/tayashot-tw/OpenTAKServer-Docker)**（Synology DSM Container Manager 整合包，GPL-3.0）：

- **OpenTAKServer 身分與 MFA 核心**：`nas-gateway` 透過 `OTS_URL` 呼叫 OpenTAKServer `/api/login`、`/api/tf-validate`、`/api/me`，確保僅 OpenTAKServer 管理員且完成二階段驗證（MFA）才可操作控制中心。
- **TAK 使用者註冊與管理審核頁（`OpenTAKServer-Docker/register/`）**：提供使用者申請帳號／呼號／群組、進度查詢、ATAK 設定包下載，以及管理員審核佇列（`/admin`）。
- **雙向 Monitor SSO 串接（無須重複輸入帳密／OTP）**：
  - 在本專案 [`nas-gateway/compose.example.yaml`](nas-gateway/compose.example.yaml) 設定 `PUBLIC_ORIGIN=https://monitor.example.com` 與 `REVIEW_ORIGIN=https://register.example.com`。
  - 在 [`OpenTAKServer-Docker`](https://github.com/tayashot-tw/OpenTAKServer-Docker) 的 `.env` 設定對應的 `MONITOR_GATEWAY_ORIGIN=https://monitor.example.com`。
  - 監控 App／網頁即可經由 `/_taya/review/start` 核發 60 秒一次性 HTTPS POST 票證，直接單一登入至 TAK 管理審核頁（`/admin/monitor-sso`），且監控登出時同步撤銷審核授權。

---

## 安全設計重點（Security Highlights）

完整威脅模型與驗證清單請見 [`SECURITY.md`](SECURITY.md)：

- **零入站連接埠**：Windows 主機全部採「主動 HTTPS 輪詢／回報」連線至 NAS，搭配 RSA-2048 SHA-256 或 Ed25519 簽章＋時間戳＋nonce 防重放。
- **管理員＋MFA 強驗證**：所有監控與遠端控制操作皆須通過 OpenTAKServer 管理員登入與二階段驗證（MFA），且僅開放白名單操作（`start` / `stop` / `power` / `schedule`）。
- **手機端到端加密憑證提交**：手機端以 `RSA-OAEP (SHA-256) + AES-256-GCM` 直接加密敏感憑證，NAS 僅中轉密文；解密私鑰於 Windows 端以 DPAPI `CurrentUser` 保護。
- **礦工完整性與硬體保護**：強制比對官方 WildRig NG 的 SHA-256 雜湊值、不修改官方開發者費；溫度無法讀取或達 `85°C`、拔除電源或 NAS 失聯超過 `30 秒` 立即停止挖礦。
- **交易 Fail-Closed 與去識別化直播**：實盤需手動驗證唯讀 API 後方可啟動；內建 `broadcast_view.py` 白名單投影，防止餘額、錢包或 API 資訊外洩至直播畫面。

---

## 快速開始（Quick Start）

> 本專案所有預設網址與 IP 皆為 RFC 文件佔位值（`https://monitor.example.com`、`192.0.2.1` 等），請透過環境變數或設定檔替換為您自己的基礎設施。

### 1. 發布前去識別化安全掃描
```bash
python scripts/audit_release.py
```

### 2. NAS 安全監控閘道（`nas-gateway/`）
1. 複製 `nas-gateway/compose.example.yaml` 並依自身環境設定 `OTS_URL`、`PUBLIC_ORIGIN`、`ADDITIONAL_ORIGINS`、`REVIEW_ORIGIN`、`MONITOR_EMAIL`、`UPS_HOST`。
2. 執行內建完整測試套件（無需安裝任何 npm 套件）：
   ```bash
   cd nas-gateway
   node --test *.test.mjs auth-test.mjs http-test.mjs overview-test.mjs pearlhash-test.mjs review-sso-test.mjs test.mjs ups-test.mjs
   ```
3. 使用 `node provision-connector.mjs` 產生 Ed25519 配對金鑰，將公鑰部署至 NAS，私鑰僅留存於 Windows 本機。

### 3. GPU 神經交易核心（`neural-trader/`）
1. 建立虛擬環境並安裝相依套件（詳見 [`neural-trader/README.md`](neural-trader/README.md) 與 [`neural-trader/LIVE_README.md`](neural-trader/LIVE_README.md)）：
   ```powershell
   cd neural-trader
   .\setup.ps1
   ```
2. 執行 `prepare_brain.py` 從 Janelia 官方來源下載並校驗 MaleCNS v1.0 資料集（本專案不包含資料集檔案）。
3. 複製 `risk-controls.example.json` 至 `runs/risk-controls.json`、複製 `stop-policy.example.json` 至 `runs/stop-policy.json` 並依需求調整風控參數。
4. 執行完整單元測試：
   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s . -p "test_*.py"
   ```
5. **果蠅神經交易即時直播頁面**：
   - 公開 YouTube 實盤直播：[PAXG／KAS 實盤直播｜模擬果蠅神經交易與即時放電](https://www.youtube.com/watch?v=9sQurVo-luE)
   - 本機去識別化 OBS 瀏覽器來源頁面：啟動後開啟 `http://127.0.0.1:8765/broadcast?mode=live`（原始碼位於 [`neural-trader/dashboard/broadcast.html`](neural-trader/dashboard/broadcast.html)、[`broadcast_view.py`](neural-trader/broadcast_view.py)），採嚴格白名單投影，僅呈現報價、神經即時放電與公開動作，絕不輸出 API 金鑰、錢包或訂單編號。

### 4. Windows 統一控制中心（`windows-control-center/`）
1. 設定環境變數（選用，未設定時使用預設佔位路徑）：
   - `TAYA_GATEWAY_URL`：您的 NAS 監控網域（例如 `https://monitor.yourdomain.tld`）
   - `TAYA_AGENT_ROOT`：Beszel 本機採集代理目錄
   - `TAYA_CONNECTOR_HOME`：存放 `connector-key.private.pem` 的本機目錄
2. 從 [WildRig NG 官方 Releases](https://github.com/andru-kun/wildrig-ng/releases) 下載官方版本，核對 SHA-256 後放入 `miner/wildrig.exe`（請勿修改官方開發者費）。
3. 編譯原生單元測試與控制中心：
   ```powershell
   cd windows-control-center
   & 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe' /nologo /main:Unified.NativeTests /out:NativeTests.exe /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll /reference:System.Management.dll /reference:System.Security.dll NativeTests.cs ReleaseVersion.cs MiningControl.cs LaptopBridge.cs MinerRuntime.cs Unified.cs
   .\NativeTests.exe
   ```

### 5. Android 原生 App（`android-app/`）
請參考 [`android-app/README.md`](android-app/README.md) 修改 `ORIGIN`／`REVIEW` 網域並以您自己的簽章金鑰建置 APK。

---

## 風險與實驗性質聲明（Disclaimer）

- 本專案包含實驗性質的加密貨幣挖礦控制與 GPU 神經網路實盤交易工具，**不構成任何投資、理財或獲利保證**。
- 實際挖礦與實盤交易涉及硬體發熱磨損、電費成本、交易所流動性與本金虧損風險；歷史回測／離線回放結果不代表未來表現。請先於模擬（Paper）模式與小額環境充分驗證後再使用。

---

## 授權與第三方致謝（License & Third-Party Notices）

- 本專案原創程式碼採用 **[MIT License](LICENSE)** 釋出。
- 本專案部分資料前處理程式碼衍生自 [`nftechie/stonkfly`](https://github.com/nftechie/stonkfly)（MIT License），並使用 HHMI Janelia **MaleCNS v1.0** 資料集規範（DOI: `10.1016/j.cell.2026.08.015`，本庫不附帶資料檔）。
- 所有第三方套件、外部工具與資料集之完整授權條款與引用來源，請務必參閱 **[`THIRD_PARTY.md`](THIRD_PARTY.md)**。

---

## 支持與贊助（Support）

如果這個專案對你有幫助，歡迎請我喝杯咖啡支持持續開發與維護：

- **PayPal.Me**: <https://paypal.me/tayashot>
