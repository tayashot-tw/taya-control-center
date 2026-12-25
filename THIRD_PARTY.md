# Third-Party Licenses and Attributions

The original code in this repository is licensed under the [MIT License](LICENSE), **excluding** third-party code, external tools, and scientific datasets listed below, each of which remains subject to its own license and terms.

---

## 1. Included Third-Party Source Code

### `nftechie/stonkfly` (MIT License)
- **Repository**: <https://github.com/nftechie/stonkfly>
- **Pinned Commit**: `78ef3e05ab0fa086032098558d893667068944a0`
- **Copyright**: `Copyright (c) 2026 nftechie and DOOMFLY contributors`
- **License**: MIT License — full unmodified text is preserved at [`neural-trader/vendor/stonkfly/LICENSE`](neural-trader/vendor/stonkfly/LICENSE).
- **Usage**: Data preparation and connectome source locking subset under `neural-trader/vendor/stonkfly/` (`neural/datasets.json`, `neural/data_prep.py`, `neural/sources.lock.json`, and helpers). Used to download, verify checksums, and prepare the MaleCNS v1.0 connectome tables into local LIF neuron tensors.

---

## 2. External Scientific Datasets (Not Bundled)

### MaleCNS v1.0 Connectome Dataset
- **Provider**: Howard Hughes Medical Institute (HHMI) Janelia Research Campus
- **Download Source**: <https://male-cns.janelia.org/download/>
- **Publication DOI**: `10.1016/j.cell.2026.08.015`
- **Distribution Policy**: No `.npz`, `.feather`, `.parquet`, or connectome data files are bundled in this repository. Users running `neural-trader` download the dataset directly from the official Janelia endpoint using the SHA-256 checksums pinned in `neural-trader/vendor/stonkfly/neural/sources.lock.json` and must comply with the dataset's upstream license and citation requirements.

---

## 3. External Binaries & Services (Not Bundled)

None of the following executables or upstream services are included in this repository. Users must obtain them directly from their official releases and verify their checksums.

| Component | Upstream Project | License | Role & Policy |
| :--- | :--- | :--- | :--- |
| **WildRig NG** | <https://github.com/andru-kun/wildrig-ng> | Proprietary / Closed-Source | GPU miner launched by `windows-control-center`. Must be downloaded from official releases and verified via SHA-256 (`BundledHash`). Official developer fee is never bypassed or modified. |
| **Beszel** | <https://github.com/henrygd/beszel> | MIT License | Lightweight host telemetry agent/hub integrated as an external process (`beszel-agent`) and Docker service (`compose.example.yaml`). |
| **OpenTAKServer** | <https://github.com/brian7704/OpenTAKServer> | GPL-3.0 | External identity & MFA provider consumed over HTTP API (`/api/me`, `/api/tf-validate`) by `nas-gateway`. Not linked or bundled. |
| **OpenTAKServer-Docker (DSM Companion)** | <https://github.com/tayashot-tw/OpenTAKServer-Docker> | GPL-3.0 | Companion Synology DSM Docker stack hosting OpenTAKServer and the TAK user registration / admin approval portal (`register/`), integrated with `nas-gateway` over HTTPS Monitor SSO (`REVIEW_ORIGIN` ↔ `MONITOR_GATEWAY_ORIGIN`). Maintained in its own GPL-3.0 repository and not bundled here. |
| **OBS Studio** | <https://github.com/obsproject/obs-studio> | GPL-2.0 | Optional external broadcast tool viewing the de-identified local `broadcast.html` page. Not bundled. |

---

## 4. Language Runtimes & Library Dependencies (Not Bundled)

- **Windows Control Center**: .NET Framework 4.x (`csc.exe`, WinForms, `System.Security.Cryptography.ProtectedData`), Node.js (for `control-relay.mjs` and gateway tests).
- **NAS Gateway**: Node.js 20+ (standard library only — `node:http`, `node:crypto`, `node:fs`, `node:test`; zero npm runtime dependencies).
- **Android App**: Android SDK 35, JDK 17, Gradle 8.x, Android Gradle Plugin (zero third-party runtime SDKs or trackers).
- **Neural Trader**: Python 3.11+, PyTorch + CUDA, NumPy, PyArrow/Pandas, Cryptography, Paramiko, PyInstaller (see `neural-trader/requirements.txt` and `neural-trader/requirements-tested.txt`).
