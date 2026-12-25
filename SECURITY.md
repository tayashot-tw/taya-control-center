# Security Model & Hardening Architecture

This repository implements a multi-layered security model across the Windows host, Synology NAS gateway, Android native app, and GPU neural trading worker.

---

## 1. Zero-Secret Repository Policy

- **No credentials, private keys, certificates, mnemonics, keystores, exchange API keys, real payout wallets, or personal network endpoints** are stored in this repository.
- All default URLs and IPs use RFC 2606 / RFC 5737 documentation placeholders (`https://monitor.example.com`, `https://tak.example.com`, `https://review.example.com`, `192.0.2.1`, `192.0.2.20`).
- Every release can be automatically audited before publishing via:
  ```bash
  python scripts/audit_release.py
  ```

---

## 2. Authentication & Remote Control Security

### NAS Gateway (`nas-gateway/`)
- **Upstream Admin + MFA Gate**: Every browser/mobile monitoring and control endpoint delegates authentication and 2FA verification to an existing OpenTAKServer administrator account. Sessions require verified `administrator` role and completed MFA (`mfaVerified === true`) before control operations are permitted.
- **Strict Origin & CSRF Enforcement**: Non-GET requests validate `Origin` against an explicit allowlist (`PUBLIC_ORIGIN` + `ADDITIONAL_ORIGINS`), rejecting spoofed subdomains (e.g., `monitor.example.com.evil.example`).
- **CSP & No-Store Headers**: Control and dashboard pages enforce `Content-Security-Policy` (`frame-ancestors 'none'`, no inline untrusted scripts) and `Cache-Control: no-store`.
- **Signed Host-to-NAS Channels (No Arbitrary Commands)**:
  - **Mining Agent Poll (`/_taya/mining/agent/poll`)**: Outbound HTTPS from Windows only; signed with RSA-2048 SHA-256 covering `path`, timestamp, nonce, and payload with anti-replay protection. Only allowlisted operations (`start`, `stop`, `power`, `schedule`) are accepted.
  - **Connector Relay (`/_taya/edgeai/connector/*`)**: Outbound HTTPS from Windows `control-relay.mjs`; signed with Ed25519 (`connector-key.private.pem` stays on Windows, only public key is deployed to NAS).

### End-to-End Encrypted Mobile Credential Broker (`/_taya/control`)
- When the Windows host requires API credentials, router SSH credentials, or host-key approval, it publishes a short-lived one-time request containing a fresh RSA-2048 public key (private key protected at rest on Windows via **Windows DPAPI** `CurrentUser` scope).
- The mobile browser encrypts the submitted payload client-side using **RSA-OAEP (SHA-256) + AES-256-GCM** bound to the request ID (`AAD`).
- The NAS gateway **only handles ciphertext** and never possesses the decryption key.
- Consumed or expired requests are rejected and cannot be replayed (`test_mobile_ssh.py`).

---

## 3. Mining & Hardware Protection (`windows-control-center/`)

- **SHA-256 Binary Verification**: `MiningControl.cs` verifies the exact SHA-256 hash of `miner/wildrig.exe` before execution and validates pool endpoints, worker names, and wallet/login strings against command-injection patterns.
- **Official Sample Wallet Rejection**: Built-in unit tests (`NativeTests.exe` / `--rules-test`) assert that official sample/donation wallets cannot be accidentally injected into command arguments.
- **Automatic Hardware & Network Cutoffs**:
  - GPU temperature unreadable or `>= 85°C` → immediate stop.
  - AC power unplugged (battery mode) → immediate stop.
  - NAS sync enabled and unreachable for `> 30 seconds` → immediate stop.
  - Configurable scheduled rest (default: mine 6 hours, rest 30 minutes) with safe condition checks before resuming; manual or NAS stop cancels auto-resume.
- **Honest GPU Power Cap**: Power limit changes validate the NVIDIA driver's reported range and re-sample; unsupported (`N/A`) states are explicitly rejected instead of reporting false success.

---

## 4. Neural Trading Risk Controls (`neural-trader/`)

- **Fail-Closed Execution**: Live trading never auto-starts on app launch; requires explicit read-only API verification and user start action.
- **Order Safety & Idempotency**:
  - Passive `post_only` limit orders with deterministic `client_order_id` tracking and exchange-side identity verification.
  - `risk_controls.py` (`2.5.0-r11-risk`): hot-reloadable single-market position cap (default `65%`) and fee-aware partial take-profit (default `+3.0%` net, sell `50%` via passive `post_only`).
  - `stop_policy.py`: configurable profit target, max loss, drawdown, max runtime, and below-minimum-order halts.
- **De-Identified Broadcast View (`broadcast_view.py`)**: Strict allowlist projection ensures balances, API keys, wallet addresses, LAN IPs, and order IDs can never leak into OBS streaming overlays.

---

## 5. Reporting a Vulnerability

If you discover a security issue, please avoid posting live credentials or exploit targets in public issues. Open a minimal description or contact the repository maintainer via GitHub.
