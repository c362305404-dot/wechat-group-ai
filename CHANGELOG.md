# Changelog

All notable changes to **WeChat Group AI (微信群 AI 助手)** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
