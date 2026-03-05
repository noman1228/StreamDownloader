# Copilot Instructions for StreamDownloader

## Project snapshot
- This repo is currently a single-script desktop utility centered in `PluginDown.py`.
- Purpose: install Stream Deck marketplace plugins into StreamDock/VSD plugin folders on Windows.
- Main execution paths:
  - **GUI mode (default)**: PySide6 app with async worker thread.
  - **Protocol mode**: `--protocol <scheme://plugins/install/<uuid>>` for browser-triggered auto-install.
  - **No-GUI mode**: `--no-gui` currently only prints a debug message.

## Core architecture and flow
- Treat this as a pipeline with clear stages:
  1. Parse/validate plugin UUID (`is_uuid`, `extract_uuid_from_protocol_url`).
  2. Acquire marketplace auth cookies via Playwright persistent Chromium profile (`get_marketplace_cookies`).
  3. Resolve marketplace purchase API to `direct_link` (`fetch_purchase_link`).
  4. Download `.streamDeckPlugin` file with streamed progress (`download_with_progress`).
  5. Extract zip directly into configured plugins root (`install_streamdeckplugin`).
- GUI uses `InstallWorker(QThread)` to keep UI responsive and map download percentage into progress bar range (25→80).
- Protocol-mode installs reuse persisted settings from `QSettings` (`ORG_NAME=JMT`, `APP_NAME=StreamDeck to StreamDock Auto Installer`).

## Platform and integration boundaries
- Windows-first behavior is intentional:
  - Protocol handler registration writes under `HKCU\Software\Classes\<scheme>` (`register_protocol_handler`, `unregister_protocol_handler`).
  - Default directories rely on `%APPDATA%` / `%LOCALAPPDATA%`.
- External systems:
  - Elgato marketplace domain/API (`marketplace.elgato.com`, `api/proxy/items/{item_id}/purchase-link`).
  - Chromium profile persistence for auth cookies.
  - Plugin package format is a zip-like `.streamDeckPlugin` archive.

## Existing conventions to preserve
- Keep code changes localized and procedural; this codebase is intentionally single-file and function-oriented.
- Reuse existing status callback pattern (`status_cb`) for user-visible progress, instead of introducing new logging frameworks.
- Preserve `QSettings` keys when adding settings (`profile_dir`, `plugins_root`, `download_dir`, `protocol_scheme`, `headless`, `keep_download`).
- Keep protocol URL semantics aligned with current parser expectations: `scheme://plugins/install/<uuid>`.
- Avoid changing plugin extraction behavior unless explicitly requested (current behavior replaces an existing top-level plugin folder if detected).

## Developer workflows
- Run app locally:
  - `python PluginDown.py`
  - `python PluginDown.py --protocol "streamdeck://plugins/install/<uuid>"`
  - `python PluginDown.py --no-gui`
- Required Python packages implied by imports:
  - `PySide6`, `playwright`, `requests`
  - Plus Playwright browser install (`python -m playwright install chromium`) when environment is new.
- VS Code workspace tasks available (from `.vscode/tasks.json` context):
  - `[GULP]`, `[FS-UP]`, `[ALL]`, `[OPENOCD]`, `$(chip)$(cloud-upload)`, `$(folder)`.
  - These appear to target broader device/firmware workflows and are not required for core `PluginDown.py` GUI/protocol execution.

## Guidance for AI coding agents
- Prioritize fixes that keep all three modes consistent (GUI install, protocol install, no-gui behavior).
- When touching install logic, verify both call paths:
  - `InstallWorker.run()`
  - `run_protocol_install()`
- When adding UI options, wire them through `_load_settings`, `_save_settings`, and worker/protocol codepaths.
- Validate Windows-only assumptions before introducing cross-platform behavior.