#!/usr/bin/env python3
"""Automated zero-leak and forbidden-binary audit for taya-control-center releases."""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_EXTS = {
    ".exe",
    ".dll",
    ".apk",
    ".aab",
    ".keystore",
    ".jks",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".bin",
    ".pt",
    ".pth",
    ".zip",
    ".gz",
    ".npz",
    ".feather",
    ".parquet",
    ".db",
    ".sqlite",
    ".log",
    ".jsonl",
}

FORBIDDEN_FILENAMES = {
    "settings.json",
    "identity.bin",
    "seed.txt",
    "mining-key.public.json",
    "connector-key.private.pem",
    "connector-key.public.pem",
    "app-home.json",
    "local.properties",
    "analytics.settings",
}

SKIP_DIRS = {".git", "__pycache__"}

LEAK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("personal_domain", re.compile(r"tayaweb\.net", re.I)),
    ("personal_lan_ip", re.compile(r"\b192\.168\.50\.\d+\b")),
    ("windows_user_path", re.compile(r"[A-Za-z]:\\Users\\[^\\/\s]+", re.I)),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("device_fingerprint", re.compile(r"d0beefbd", re.I)),
    ("real_prl_wallet", re.compile(r"\bprl1[a-z0-9]{25,}\b", re.I)),
]

# Allowed intentional strings (unit test sentinels, official WildRig sample prefix check, attribution & sponsor URL)
ALLOW_LINE_PATTERNS = [
    re.compile(r"prl1p50ltku"),  # Official WildRig sample wallet rejection test
    re.compile(r"prl1a{10,}"),   # Synthetic test wallet
    re.compile(r"https://paypal\.me/tayashot", re.I),
    re.compile(r"tayashot-tw", re.I),
]

ROUTER_USER_RE = re.compile(r"\btayashot\b", re.I)


def audit() -> int:
    findings: list[str] = []
    files_scanned = 0

    for path in sorted(REPO_ROOT.rglob("*")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_dir():
            continue
        rel = path.relative_to(REPO_ROOT).as_posix()
        files_scanned += 1

        # Skip self when scanning regex literals
        if rel == "scripts/audit_release.py":
            continue

        if path.name.lower() in FORBIDDEN_FILENAMES or ".before-" in path.name.lower():
            findings.append(f"[FORBIDDEN_FILE] {rel}")
            continue

        if path.suffix.lower() in FORBIDDEN_EXTS:
            findings.append(f"[FORBIDDEN_EXT] {rel}")
            continue

        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            findings.append(f"[NON_UTF8_BINARY] {rel}")
            continue

        for lineno, line in enumerate(text.splitlines(), 1):
            for label, pat in LEAK_PATTERNS:
                if pat.search(line):
                    if any(ap.search(line) for ap in ALLOW_LINE_PATTERNS):
                        continue
                    findings.append(f"[LEAK:{label}] {rel}:{lineno}: {line.strip()[:120]}")

            # Check bare personal username 'tayashot' outside allowed GitHub/PayPal links
            if ROUTER_USER_RE.search(line):
                cleaned = re.sub(r"https://paypal\.me/tayashot", "", line, flags=re.I)
                cleaned = re.sub(r"tayashot-tw", "", cleaned, flags=re.I)
                if ROUTER_USER_RE.search(cleaned):
                    findings.append(f"[LEAK:personal_username] {rel}:{lineno}: {line.strip()[:120]}")

    print(f"Scanned {files_scanned} files in {REPO_ROOT}")
    if findings:
        print(f"FAIL: {len(findings)} issue(s) found:")
        for item in findings:
            print("  " + item)
        return 1

    print("PASS: 0 leaks, 0 forbidden files, 0 unexpected binaries.")
    return 0


if __name__ == "__main__":
    sys.exit(audit())
