<div align="center">

<img src="./docs/images/banner.svg" alt="WeChat Group AI" width="100%" />

<br/>

[简体中文](./README.md) &nbsp;|&nbsp; **English** &nbsp;|&nbsp; [3-Min Quick Guide (CN)](./小白3分钟操作手册.md) &nbsp;|&nbsp; [Changelog](./CHANGELOG.md)

<p>
  <a href="https://github.com/c362305404-dot/wechat-group-ai/releases/latest">
    <img src="https://img.shields.io/github/v/release/c362305404-dot/wechat-group-ai?color=10b981&label=Latest%20Release&style=flat-square" alt="Latest Release" />
  </a>
  <a href="https://github.com/c362305404-dot/wechat-group-ai/actions/workflows/ci.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/c362305404-dot/wechat-group-ai/ci.yml?branch=main&label=CI&style=flat-square" alt="CI Status" />
  </a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/WeChat-4.0%2B%20Zero--Hook%20UIA-07C160?style=flat-square" alt="WeChat 4.x Zero-Hook" />
  <img src="https://img.shields.io/badge/Local%20RAG-BM25%20%2B%20Q%26A-6366f1?style=flat-square" alt="Local Knowledge Base" />
  <a href="./LICENSE">
    <img src="https://img.shields.io/github/license/c362305404-dot/wechat-group-ai?color=0ea5e9&style=flat-square" alt="MIT License" />
  </a>
</p>

<h3>
  Stop scrolling through 999+ unread WeChat messages.<br/>
  Turn Windows WeChat 4.x into a zero-hook, local-first AI Copilot — Smart Agent Bots, Shared Knowledge Base, Live Sandbox, Multi-Group Scheduled Messaging, Deep Thinking Advisor &amp; Structured Ledgers.
</h3>

<p>
  <a href="https://github.com/c362305404-dot/wechat-group-ai/releases/latest"><b>📥 Download Windows Installer (v2.4.1 · ~15 MB · No Python Required)</b></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/c362305404-dot/wechat-group-ai/issues"><b>💬 Issues &amp; Feature Requests</b></a>
</p>

</div>

---

<div align="center">
  <img src="./docs/images/smart-bot-studio.png" alt="WeChat Group AI v2.4 Smart Bot Studio with Shared Knowledge Base and Live Sandbox" width="98%" />
  <p><sub>▲ <b>New in v2.4.0 — Smart Agent Bot Studio</b>: 3-Tab Bot Builder (Persona &amp; Chats · Shared Local KB · Triggers &amp; Guardrails) + Real-Time Sandbox Simulator with citation chips &amp; 1-on-1 / Group perspective switching</sub></p>
</div>

## Why WeChat Group AI?

Busy WeChat groups and 1-on-1 client chats bury quotes, specs, action items, and FAQs inside hundreds of casual messages, screenshots, and PDFs.

| Dimension | Hook-Based WeChat Bots | Manual Copy-Paste to ChatGPT | **WeChat Group AI (v2.4)** |
| :--- | :--- | :--- | :--- |
| **Account Safety** | High ban risk (DLL injection / protocol reverse) | Safe | **Zero-Hook Dual Engine** (Native UIA Primary + Vision OCR Auto-Fallback, zero memory patching) |
| **Background Sync** | Fragile protocol sessions | Manual copy-paste | **Native Windows Tray + Stealth Cloaking** (close-to-tray by default, right-click menu to quit) |
| **Smart Bots & KB** | Rigid keyword regex, high hallucination risk | No live listener | **Smart Agent Bots**: Persona + Local PDF/Office/Q&A KB + Live Sandbox + **Silent Fallback on Unknowns** |
| **Scheduled Broadcasts** | Paid third-party SaaS | Manual forwarding | **Multi-Group Scheduled Messaging & AI Briefings** with natural human WeChat tone |
| **Files, Images & Senders** | Breaks on encrypted `.dat` | Tedious uploads | **Auto PDF/Office parsing + Direct Multimodal Vision / Offline OCR + Exact DM & Group Senders** |
| **Setup & Privacy** | Complex cloud relays | Repetitive | **~15 MB Standalone Installer**, 100% local storage, BYOK direct to official LLM APIs |

---

## Key Features (v2.4.0)

- **🤖 Smart Agent Bot Studio & Zero-Dependency Shared Knowledge Base (New in v2.4)**:
  - Build dedicated AI bots with custom avatar, persona prompt, refusal boundaries, tone style, and 4 starter templates (`Medical/Product FAQ`, `Sales Quote Copilot`, `Personal WeChat Twin`, `Event/After-Sales Helper`).
  - **3-Source Local RAG (`kb_engine.py`, pure Python stdlib, <15ms)**: drag-and-drop **PDF/DOCX/XLSX/PPTX/TXT/MD/CSV** documents (preserving page tags & Excel headers), curated **Standard Q&A pairs** (deterministic fast-path), and live **Group Ledgers** — shared and reusable across all bots and chats.
  - **3-Tier Trigger Intelligence**: *Smart Semantic Gate* (0-token local noise filter dropping `"ok/thanks/+1"` before calling LLM, saving ~80% tokens), *Keywords / @Trigger*, and *Full AI Semantic*.
  - **Guarded Delivery & Safety Walls**: Human-in-the-loop by default (**Fill Input Box** or **Verified Send** with per-window title double-verification). Optional **10-second cancelable auto-send** supports custom numeric per-chat cooldown (`0–86400s`), daily cap (`1–999/day`), self-reply immunity, global emergency pause, and **default silent fallback when ungrounded**.
  - **Built-In Live Sandbox & 1-on-1 / Group Adaptive Voice**: Test unsaved configs live without touching WeChat, see trigger reasoning & knowledge citations, and automatically switch between natural 1-on-1 DM tone and multi-party group tone.
- **✦ Deep Thinking Advisor Agent & Humanized WeChat Rewrite**:
  - Toggle between **Fast Q&A** and **5-Tool ReAct Agent** (`query_messages`, `read_media_detail`, `read_ledger`, `upsert_ledger`, `export_csv`) that proactively fetches cross-day context, attributes every speaker accurately, diagnoses risks/blockers, and proposes next-step plans.
  - Open-ended humanization rewrites reports, promos, daily news digests, risk alerts, or notices into natural human-typed WeChat prose with zero raw JSON or Markdown leaks, supporting **multi-group batch delivery**.
- **⏱ Multi-Group Scheduled Tasks & Persistent Ledgers**:
  - Run zero-LLM daily fixed messages (`{date}`, `{weekday}`, `{time}`, `{group}`) or AI briefings across multiple groups with staggered `+6s` auto-send timing.
  - Persistent Ledgers with status filters (`For Sale / Price Drop / Sold`), numeric price sorting, full-text search, and 1-click UTF-8 BOM Excel (`.csv`) export.
- **Stealth Window Cloaking, Silent History Backfill & Accurate Senders**:
  - Cloaks popped-out WeChat 4.x windows off-screen and out of Taskbar/`Alt+Tab` with 1-click Summon & auto-recloak; auto-backfills history via background `WM_MOUSEWHEEL`; uses authoritative title-bar names for 1-on-1 chats and DWM-corrected avatar OCR for groups; includes 3-layer single-instance protection and privacy-safe rotating logs.
- **BYOK Multi-Provider Setup**: Supports **DeepSeek**, **Zhipu GLM (free tier)**, **Alibaba Qwen**, **Moonshot Kimi**, **ByteDance Doubao**, plus **Custom OpenAI-Compatible & Native Google Gemini** endpoints with automatic multimodal vision probing.

<div align="center">
  <img src="./docs/images/smart-bots-overview.png" alt="Smart Bots & Grounded Draft Queue" width="96%" />
</div>

---

## Quick Start

### Option 1: Standalone Windows Installer (Recommended)
- **Requirements**: Windows 10/11 + Windows WeChat **4.0+** (`Weixin.exe`).
- Download `WeChatGroupAI-Setup-v2.4.0.exe` from [**GitHub Releases**](https://github.com/c362305404-dot/wechat-group-ai/releases/latest) (~15 MB, no Python or admin privileges required).
- Launch **WeChat Group AI**, bind your target group(s) or 1-on-1 chats, paste your own LLM API key, and start querying or building Smart Bots.

### Option 2: Run from Source

```bash
git clone https://github.com/c362305404-dot/wechat-group-ai.git
cd wechat-group-ai
pip install -r requirements.txt
python server.py
```

Optional flags & environment variables:
- `python server.py --no-window`: Start background service without opening the desktop window.
- `WECHAT_GROUP_AI_DATA_DIR=D:\CustomData`: Override data directory for portable mode.
- `build_installer.bat`: Build `WeChatGroupAI.exe` and Inno Setup installer locally.

---

## Architecture & Safety Principles

- **Zero-Hook / Zero-Decryption**: Never injects DLLs into `Weixin.exe`, never hooks memory or reverses protocols, never decrypts `.db` databases or `.dat` image caches.
- **Guarded Delivery**: Uses native Windows UIA + Clipboard only on explicitly bound open windows, with strict window-title & foreground double-verification, human-confirm-first default, 10s cancelable auto-send countdown, custom rate limits, and global kill switch.
- **100% Local-First Privacy**: All configs, API keys, local knowledge bases, cached chats, and ledgers stay in `%LOCALAPPDATA%\WeChatGroupAI\`. LLM requests go directly from your machine to your chosen provider.

---

## Contributing & License

Contributions, bug reports, and bot templates are welcome! See [CONTRIBUTING.md](./CONTRIBUTING.md) and [SECURITY.md](./SECURITY.md).

Released under the [MIT License](./LICENSE).
