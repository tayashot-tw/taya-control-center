# Repository Maintenance Rule

- After every fix or feature update in this repository, update `HANDOFF.md` with the latest summary, version, and verified test status.
- Always run `python scripts/audit_release.py` and confirm `0 leaks` before committing or pushing.
- Never commit real domains, internal LAN IPs, credentials, API keys, private keys, or personal identifiers.
