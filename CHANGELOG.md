# Changelog

All notable changes to **WeChat Group AI (微信群 AI 助手)** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.3.0] - 2026-12-25

### Added
- **3-Layer Single-Instance Protection**:
  - **OS-Level Named Kernel Mutex** (`Local\WeChatGroupAI_SingleInstance_v1` in `window_cloak.py` & `server.py`) prevents rapid double-click backend races.
  - **Native Single-Window Activation**: Re-launching the desktop shortcut restores and focuses the existing app window (`EnumWindows` + exact `--app` title match without interfering with regular browser tabs) instead of spawning duplicate windows; adds `boot_id` so the existing window reloads cleanly in place after restarts/upgrades.
  - **Browser Multi-Tab Conflict Guard**: Frontend `BroadcastChannel` detects manually opened duplicate `127.0.0.1:8765` tabs, pauses duplicate polling immediately, and provides one-click **「切换到已打开窗口」** / **「改在此窗口使用」**.
- **Privacy-Safe Rotating Diagnostic Logger (`app_logger.py`)**: Writes UTF-8 rotating logs (`3 MB × 5` backups) to `%LOCALAPPDATA%\WeChatGroupAI\logs\app.log` recording reader/nickname hit rates, backfill timings, stealth cloak actions, PowerShell diagnostics, and LLM/Agent metrics without logging raw API keys or private chat contents. Exposed via `GET /api/logs`, `POST /api/logs/open_dir`, and a 1-click **「打开日志」** button in `设置 → 通用与后台`.

### Fixed
- **Group Member Nickname Recognition Overhaul (17.6% → 85%+ real nicknames, 100% distinct speaker identity)**:
  - Fixed Windows 11 8px DWM invisible border offset by aligning `Capture-WindowBitmap` to `GetWindowRect` origin instead of UIA `BoundingRectangle` (improves both nickname strip extraction and HD image cropping).
  - Replaced backward avatar-edge scanning (which accidentally hit white message bubbles on short nicknames) with forward pure-background gutter scanning (`avLeft..avRight`) + automatic `v1 → v2` avatar hash migration.
  - Replaced sparse tall-sheet OCR with per-avatar CJK-sandwiched card OCR (`用户: ... 说`), capped contrast normalization denominator so emojis in nicknames never wash out gray text, and added standalone / `en-US` fallback.
  - Upgraded timeline alignment & backfill merging to **1-to-1 positional metadata sync** (so identical-text group-buying messages like 5 neighbors posting `"玉露香梨5斤"` never overwrite each other) + authoritative range reconciliation when `补录历史` reaches the date cutoff (healing legacy out-of-order duplicates while preserving older days).
  - Added consistent per-avatar fallback labels (`群成员#1 / #2…`) in LLM prompts for pure-emoji/pure-symbol nicknames until calibrated by `session_preview`.
  - Guarded `Collect-WeChatContext` against transient WeChat popup windows returning null `NativeWindowHandle`.

## [2.2.0] - 2026-12-25

### Added
- **Automatic Group Member Nickname Recognition**: Overcomes WeChat 4.x's leaf-node UIA limitation by combining deterministic left/right avatar detection (`我` vs other members), 12-char avatar perceptual fingerprinting (`avatars.json`), adaptive high-contrast 3x anchored batch WinRT OCR (~120ms/screen, 0ms on cached avatars), and retroactive exact Unicode calibration from `session_preview`.
- **High-Precision Group Image Capture (`FindTightImageRect`)**: Enabled `PerMonitorV2` DPI awareness and added a fast C# `LockBits` pixel bounding-box detector that strips chat canvas margins, avatars, and sender nicknames (Light & Dark mode), saving native 1:1 lossless PNGs while moving 2x/3x upscaling in-memory inside `ocr_helper.ps1` only when OCR is needed.
- **Auto Multimodal Vision Detection & Direct Image Forwarding**: Automatically recognizes vision-capable models (`glm-4v-flash`, `qwen-vl-plus`, `gpt-4o`, `gemini-*`, `claude-3/4`, `doubao-vision`, `doubao-seed-1.6`, `kimi-k2.5`, etc.) and auto-probes custom/unknown endpoints once (cached in `config.json`). When vision is supported, background OCR is skipped automatically and crisp group PNGs are forwarded directly to the LLM in Quick Mode, Deep Thinking Agent (`read_media_detail`), and Scheduled Tasks — with automatic on-demand OCR fallback for text-only models.
- **Silent Background History Backfill (`wechat_reader.ps1 -BackfillGroupB64`)**: Automatically backfills today's earlier messages when a newly added group's independent window connects (even while cloaked off-screen!) via background `WM_MOUSEWHEEL` messages, plus a 1-click top-bar **「补录历史 ▾」** menu (`Today / 3 Days / 7 Days`).
- **Bidirectional Chronological Timeline Merge**: Both manual upward scrolling and automated backfill now prepend older messages in exact chronological order without duplicating or inverting timestamps.

## [2.1.0] - 2026-12-25

### Added
- **True Stealth Window Cloaking (`window_cloak.py`)**: Automatically hides popped-out WeChat 4.x independent group windows completely off-screen (outside all physical monitors) and removes them from the Windows Taskbar & `Alt+Tab` via standard Win32 + COM `ITaskbarList` APIs — keeping `WS_VISIBLE=True` so live UIA reading and offline image OCR continue 24/7 with zero visual obstruction.
- **1-Click Summon & Auto-Recloak on Focus Loss**: Click **「呼出小窗」** (top header or sidebar quick pill) anytime to pop a hidden group window back to its original screen coordinates for chatting; once you switch back to another app, it automatically re-cloaks (with WeChat-PID awareness so emoji pickers, image viewers, and file dialogs never trigger accidental re-cloaking).
- **Double-Click Reactivation & Crash-Safe Restore**: Re-opening a cloaked group from WeChat's main window automatically restores it on-screen; original window styles and positions are persisted to `cloaked_windows.json` and automatically restored on app exit, group removal, toggle-off, or crash recovery, plus a 1-click **「恢复全部隐藏小窗」** escape hatch.
- **Settings**: Added `呼出小窗后，切走自动重新隐藏` toggle (`auto_recloak_on_blur`, enabled by default) and enabled `自动隐形托管微信独立小窗` (`auto_dock_windows`) by default.

## [2.0.0] - 2026-12-24

### Added
- **Stealth Background Docking (`window_dock.ps1`)**: Push popped-out WeChat 4.x group windows to `HWND_BOTTOM | SWP_NOACTIVATE` with one click or automatic docking so syncing continues silently without blocking other apps or stealing focus.
- **Multi-Step Deep Thinking Agent (`agent_engine.py`)**: ReAct JSON agent loop with 5 local tools (`query_messages`, `read_media_detail`, `read_ledger`, `upsert_ledger`, `export_csv`) and live step-by-step reasoning timeline in the UI.
- **Scheduled Collectors (`scheduler.py`)**: Human-readable daily, weekly, and interval schedules with 3 out-of-the-box templates (Secondhand Item Ledger, Parent Group Daily Notices, Quote/Signup Tracker), run history briefings, Windows native toast notifications (`notify.ps1`), and optional HKCU silent autostart on login.
- **Persistent Ledger Center**: Dedicated top-level Ledger tab with multi-ledger switching, status badges (`在售 / 降价 / 已出 / 待办 / 已完成`), sold-row dimming, search/status filtering, and one-click UTF-8 BOM Excel (`.csv`) export.
- **Markdown Strikethrough Rendering**: Support `~~text~~` rendering in tables and chat responses.
- **Portable Data Directory**: Support optional `WECHAT_GROUP_AI_DATA_DIR` environment variable to customize storage location.
- **Legacy WeChat 3.x Detection**: Automatically alerts users running legacy `WeChat.exe` 3.x to upgrade to WeChat 4.x.

### Changed
- **Complete Flagship UX Upgrade**: Redesigned client layout with 3-segment header navigation (`对话 / 定时任务 / 台账`), breathing stealth status chip, animated first-time double-click dock guide popover, and two-row Quick/Agent composer bar.
- **Unified 2-Tab Settings Modal**: Consolidated `AI 引擎` (6-tile single-select grid with per-provider draft memory & instant save + toast) and `通用与后台` (auto-dock, offline OCR, desktop toast, autostart switches).

## [1.1.0] - 2026-12-24

### Added
- **Group File Parsing (`file_parser.py`)**: Automatically discovers WeChat 4.x `msg\file\` directories and extracts text from PDF, DOCX, XLSX, PPTX, TXT, and CSV attachments.
- **Offline Image OCR (`ocr_helper.ps1`)**: Captures visible image bubbles via `PrintWindow` and extracts Chinese/English text using built-in Windows WinRT OCR (`zh-Hans-CN`).
- **Composer Attachments**: Support `Ctrl+V` screenshot pasting and `+` file uploads with multimodal vision support and automatic offline OCR fallback.

### Fixed
- Resolved API settings dual-highlight bug and slow/blocked modal saves when using reasoning models.
- Removed hardcoded sample group on fresh installation so first-run onboarding starts completely clean.

## [1.0.0] - 2026-12-24

### Added
- Initial public release of the standalone Windows desktop client for WeChat 4.x (`Weixin.exe`) using zero-hook Windows UI Automation.
- Multi-group monitoring, date-range context selection (`today / 2days / 3days / week / all`), structured Markdown table rendering with 1-click copy, BYOK multi-LLM client, interactive 3-minute beginner manual, and standalone Inno Setup Chinese Windows installer.
