# AGENTS.md — Mandatory Sync & Deploy Rules

These rules apply automatically whenever this project is opened on any computer (home PC, office PC, or a fresh chat session).

## 1. Single Source of Truth (VPS First)
- The live VPS directory `/opt/aiscore/app/` is the **single source of truth** for the 3 core Python files:
  - `football_predictor_bot.py`
  - `ldplayer_aiscore_sync.py`
  - `local_aiscore_sync.py`
- Local SSH connection details are stored ONLY in the gitignored file `vps_sync.local.env` (`VPS_HOST`, `VPS_KEY`, `VPS_APP_DIR`). Never hardcode VPS IPs or keys in tracked files.

## 2. Mandatory Pre-Edit Sync Gate (NEVER Overwrite Newer VPS Code)
Before editing **or** deploying any of the 3 `.py` files:
1. If `vps_sync.local.env` exists, compare the SHA256 hashes of all 3 `.py` files between local and the VPS (`VPS_APP_DIR`).
2. If **any** hash differs, **pull the latest file(s) from the VPS to local FIRST** before making edits (or run `Sync_Tu_VPS.bat --silent`).
3. **Never** deploy stale local files over a newer VPS version without reconciling the diff first.

## 3. Safe Deploy & Verification
- Before uploading to the VPS:
  1. Run `python -m py_compile` on every modified `.py` file.
  2. Extract and run `node --check` on the inline `<script>` blocks from `local_aiscore_sync.build_ui_html()`.
- When deploying code:
  - Upload **only** the modified `.py` files.
  - **Never** overwrite live state/config/secrets (`football_bot_config.json`, `football_bot_state.json`, `football_dna.db`, `/opt/aiscore/shared/gemini_monthly_budget.json`, `gemini_api_key.txt`, `gemini_free_api_key.txt`, `webapp_url.txt`, `.session_secret`).
- After uploading:
  - Restart `aiscore-sync` (`sudo systemctl restart aiscore-sync`).
  - Confirm `systemctl is-active aiscore-sync` is `active` and SHA256 hashes match 100% between local and VPS.
  - Sync clean code changes to GitHub (`main`) after passing the secret scan below.

## 4. Public GitHub Hygiene (Zero Secrets)
- This repository is **public**. NEVER commit or push:
  - API keys (`AIza...`, `AQ.Ab8...`), Telegram bot tokens, personal Chat IDs, Apps Script URLs, SSH private keys, or VPS IP addresses.
  - `vps_sync.local.env`, `.env`, `.session_secret`, `football_dna.db*`, `football_bot_config.json`, `football_bot_state.json`, or runtime JSON caches.
- Always run a regex secret scan across every modified file and `git diff` before every `git commit` / `git push`.

## 5. Key Architecture Invariants
- **Dual-Key Gemini Routing:** Paid Key runs `gemini-helium` for key `prematch_45m_final` calls; Free Key handles `gemini-3.8-flash` / `gemini-3.6-flash` / `gemini-3.5-flash-lite` / `gemini-3.1-flash-lite` and all OCR tasks (`$0`).
- **Shared Monthly Credit Guardrail:** Keep the `$10.00` monthly budget tracker (`$8.00` auto-downgrade / `$9.50` hard stop) intact; only explicit `gemini-helium-unlimited` mode may bypass the `$9.50` hard stop (with Telegram alerts at `$10 / $15 / $20 / $30`).
- **Telegram Thresholds:** O/U uses `min_score_telegram`; all non-O/U markets (AH / 1X2 / other) share `min_score_ah_telegram`.
- **Windows Shell:** On Windows PowerShell 5.1, use `;` instead of `&&`, and pipe multi-line Python scripts to SSH via `@' ... '@ | ssh ... "sudo /opt/aiscore/venv/bin/python -"`.
