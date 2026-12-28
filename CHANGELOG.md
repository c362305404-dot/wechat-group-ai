# Changelog

All notable changes to **WeChat Group AI (微信群 AI 助手)** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.4.1] - 2026-12-28

### Added
- **Dual-Engine WeChat 4.x Compatibility (UIA Primary + Zero-Hook Vision OCR Auto-Fallback)**:
  - Automatically detects Windows 10/11 machines where WeChat 4.x runs GPU hardware rendering (`MMUIRenderSubWindowHW`) with its Qt UIA accessibility gate closed (`WM_GETOBJECT` returns `0`), seamlessly switching to **Vision Compatibility Mode** with zero hooks, zero DLL injection, and no Narrator required.
  - Built-in 3-stage pixel capture ladder in `wechat_reader.ps1` (`PrintWindow(parent)` → `PrintWindow(GPU child)` → unoccluded `DWM CopyFromScreen` with 4-point `WindowFromPoint` occlusion verification), fast viewport change hashing (0% idle CPU), pixel-segmented bubbles/avatars/nicknames/time-dividers, Windows offline Chinese OCR (`Windows.Media.Ocr`), smart wrapped-line joining, and Win32 coordinate fallback in `wechat_sender.ps1`.
  - GPU-only Vision windows automatically skip off-screen auto-cloaking so DirectComposition rendering never freezes.
- **Built-In Environment Diagnostics & 1-Click Recovery**:
  - Automatic Win32 Token elevation detection (`uipi_admin_mismatch`) with 1-click **「以管理员身份重启助手」** (standard Windows UAC relaunch + `--wait-takeover` single-instance mutex handoff).
  - Built-in 1-click **「软渲重开微信（尝试原生模式）」** launching `Weixin.exe` with `QT_OPENGL=software`, `QT_ANGLE_PLATFORM=warp`, `QT_ACCESSIBILITY=1`, and `--disable-gpu`, falling back cleanly to Vision Mode if WeChat ignores software rendering.
  - Multi-class / multi-locator UIA resilience (`Qt*QWindowIcon`, `mmui::RecyclerListView`, fallback title/session locators, `FromHandle` direct binding).
- **Native Windows System Tray Icon (`tray_icon.py`, +0 KB Dependencies)**:
  - Pure-Win32 `Shell_NotifyIconW` notification area icon: closing the main window (`×`) now folds cleanly to the bottom-right Windows system tray while keeping 24/7 monitoring, Smart Bots, and Scheduled Tasks active.
  - Left-click / double-click opens or restores the main window; right-click opens a native Windows context menu (`打开主界面` / `恢复全部隐形群小窗` / `退出微信群 AI 助手`); auto-recovers on Windows Explorer restarts (`TaskbarCreated`).

### Fixed
- **Instant Desktop, Start Menu & Window Icon Refresh**: Ships standalone `app.ico` in `{app}`, binds desktop and Start Menu `.lnk` shortcuts directly to `{app}\app.ico`, flushes Windows Shell icon cache (`SHChangeNotify` + `ie4uinit.exe -show`) post-install, sets `WM_SETICON` directly on the Edge/Chrome `--app` window, and disables stale favicon caching.

## [2.4.0] - 2026-12-26

### Added
- **Smart Agent Bots Studio (`🤖 智能机器人` — WeCom/Coze-Grade Local Bot Builder)**:
  - Upgraded flat keyword rules into full **AI Agent Bots** with customizable avatar, name, bio, role persona (system prompt), hard refusal boundaries, tone style, and 4 ready-to-use role templates (`🩺 医疗/产品答疑`, `💼 销售报价跟单`, `💬 个人微信分身`, `🛡️ 活动/团购/售后协助`).
  - Clean 3-Tab Studio (`① 人设与群聊` · `② 知识库` · `③ 触发与发送`) with zero-clutter `?` micro-tooltips, live 1-line option explanations, clickable readiness checklist pills, and custom manual numeric inputs for per-chat cooldown (`0–86400s`) and daily auto-send cap (`1–999/day`).
- **Zero-Dependency Local Shared Knowledge Base (`kb_engine.py`)**:
  - Pure-stdlib 3-source retrieval engine (<15ms, +0 KB binary bloat): drag-and-drop **local documents** (`PDF / DOCX / XLSX / PPTX / TXT / MD / CSV` with full-doc parsing, page tags & Excel header preservation) + deterministic **Standard Q&A pairs** + live **Group Ledgers** linkage.
  - Upload directly inside the Bot Builder and reuse shared documents/Q&As across multiple bots and chats with one click; updating a shared source syncs across all bound chats immediately.
- **3-Tier Trigger Intelligence + No-Grounding Safety Wall**:
  - Supports **Smart Semantic Gate** (0-token local noise filter dropping `"收到/好的/哈哈/+1"` before calling LLM, saving ~80% tokens), **Keywords / @Trigger** (unified trigger & call-name field), and **Full AI Semantic** mode.
  - Single-call structured decision outputs reply intent, confidence, reason, cited KB sources, and WeChat-ready prose; defaults to **silent fallback when ungrounded** (never hallucinates specs, certs, or prices) with optional **force human confirmation** mode.
- **Built-In Live Sandbox Simulator (`POST /api/replies/test_bot`)**:
  - Test any unsaved or saved bot right inside the configuration modal without touching real WeChat windows, displaying trigger decision badges, cited knowledge chips, config-dirty retest prompt, and 1-click **Auto / 1-on-1 Direct Chat / Group Chat** perspective switching.
- **Guarded WeChat Delivery & Daily Multi-Group Scheduled Messaging (`wechat_sender.ps1`, `reply_engine.py`, `scheduler.py`)**:
  - Safe zero-hook UIA + Clipboard sender supporting **Fill Input Box (recommended)** and **Verified Send** (double-verifies WeChat window title & foreground focus before pasting/sending), plus 10-second cancelable auto-send countdown, global master pause switch, and self-reply immunity.
  - Full **multi-group selection** across Smart Bots, Scheduled Tasks (staggered `+6s` countdowns + `{date}/{weekday}/{time}/{group}` zero-LLM fixed broadcasts), and Send-to-WeChat modal.
- **Open-Ended Human WeChat Tone & Agent Advisor Upgrade**:
  - Upgraded `agent_engine.py`, `llm_client.py`, and `reply_engine.py` into a proactive Agent Advisor (autonomously checks cross-day background, diagnoses key issues/risks, and proposes concrete next steps) with open-ended, intent-aware human WeChat phrasing (suits promos, daily news digests, risk alerts, management notices, and 1-on-1 follow-ups without rigid templates or AI clichés).
- **1-on-1 Private Chat & Group Chat Adaptive Perspective + Exact Sender Attribution**:
  - Automatically detects 1-on-1 direct chats (`member_count == ""`) in `wechat_reader.ps1` and `server.py`: uses exact title-bar contact names with zero bubble-OCR garbling, auto-heals legacy caches, adds `DetectSideOnly` for tall scrolled bubbles, and switches AI/Bot voice automatically to natural 1-on-1 dialogue (never speaking like a "group manager" in DMs).
- **Brand-New Floating Desktop App Icon (`app_icon.png` / `app.ico`)**: High-craft negative-space geometric chat bubble + 4-point AI star mark with clean alpha transparency across light and dark Windows themes.

### Fixed
- **Eliminated Raw Agent JSON Leaks**: Added `strict=False` + malformed/truncated JSON recovery (`unwrap_json_answer`) in `agent_engine.py` and last-mile sanitization in `reply_engine.py`, preventing raw `{"thought":...,"action":"final","answer":...}` strings from ever reaching chat answers or WeChat drafts.
- **UI/UX Polish Across Desktop & Narrow Viewports**: Promoted global navigation (`智能机器人 / 定时任务 / 数据台账`) to left sidebar, fixed `<1280px` slide-over raw chat drawer overflow, fixed Ledger dual-price numeric sorting (`~~380元~~ 299元`), unified status pills, added `×` close buttons to all modals, and prevented `session_preview` colons from overwriting `"我"` or 1-on-1 senders.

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
