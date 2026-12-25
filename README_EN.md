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
  <img src="https://img.shields.io/badge/WeChat-4.0%2B%20Read--Only%20UIA-07C160?style=flat-square" alt="WeChat 4.x Read-Only" />
  <img src="https://img.shields.io/badge/Ban%20Risk-0%25%20Zero--Hook-16a34a?style=flat-square" alt="Zero Ban Risk" />
  <a href="./LICENSE">
    <img src="https://img.shields.io/github/license/c362305404-dot/wechat-group-ai?color=6366f1&style=flat-square" alt="MIT License" />
  </a>
</p>

<h3>
  Stop scrolling through 999+ unread WeChat group messages.<br/>
  A zero-ban, local-first desktop AI Copilot with Stealth Background Docking, Multi-Step ReAct Agent, Scheduled Collectors &amp; Structured Ledgers.
</h3>

<p>
  <a href="https://github.com/c362305404-dot/wechat-group-ai/releases/latest"><b>📥 Download Windows Installer (No Python Required)</b></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/c362305404-dot/wechat-group-ai/issues"><b>💬 Issues &amp; Feature Requests</b></a>
</p>

</div>

---

<div align="center">
  <img src="./docs/images/demo.gif" alt="WeChat Group AI v2.0 22-Second Feature Walkthrough" width="100%" />
  <p><sub>▲ 22s Walkthrough: Stealth background sync · 5-step Deep Thinking Agent · Persistent ledgers · Zero-cron schedules · 6-provider setup (<a href="https://github.com/c362305404-dot/wechat-group-ai/releases/download/v2.0.0/WeChatGroupAI-Demo-v2.0.0.mp4">Download 1080p MP4</a>)</sub></p>
</div>

## Why WeChat Group AI?

Busy WeChat groups (neighborhood secondhand markets, parent-teacher announcements, project ops, supplier quoting) bury actionable information inside hundreds of casual messages, screenshots, and attachments.

| Dimension | Hook-Based WeChat Bots | Manual Copy-Paste to ChatGPT | **WeChat Group AI** |
| :--- | :--- | :--- | :--- |
| **Account Ban Risk** | High (DLL injection / reverse protocols) | None | **Zero** (Official Windows UIA read-only, never sends messages) |
| **Background Sync** | Fragile protocol sessions | Manual copy-paste every time | **Stealth Background Dock** (`HWND_BOTTOM`), zero screen obstruction |
| **Files & Images** | Often breaks on `.dat` encryption | Tedious manual uploads | **Auto PDF/Office/TXT parsing** + **Offline Windows OCR** |
| **Ongoing Tracking** | One-off text replies | No deduplication or memory | **5-Tool Deep Thinking Agent + Scheduled Tasks + Persistent Ledgers** |
| **Setup & Privacy** | Complex, often cloud-relayed | Repetitive | **1-Click Windows Installer**, 100% local storage, BYOK direct API |

---

## Key Features

- **True Stealth Window Cloaking & 1-Click Summon (New in v2.1)**: Reads WeChat 4.x (`Weixin.exe`) solely via Windows UI Automation. Double-click any group in WeChat to pop it out, and the app automatically cloaks it completely off-screen and out of the Windows Taskbar / `Alt+Tab` while keeping UIA & offline OCR live 24/7. Click **Summon Window** inside the app anytime to chat — once you switch back to another app, it automatically re-cloaks, and exiting the app cleanly restores every window.
- **Multi-Step Deep Thinking Agent**: Toggle between **Fast Q&A** and **Deep Thinking Agent**. The ReAct engine autonomously invokes 5 local tools (`query_messages`, `read_media_detail`, `read_ledger`, `upsert_ledger`, `export_csv`) with a transparent live reasoning trace.
- **Scheduled Collectors & Persistent Ledgers**: Built-in templates for secondhand item tracking (`For Sale / Price Drop / Sold`), daily school notices, and supplier quote aggregation. Runs on human-readable schedules (daily, weekly, interval) with Windows native toast notifications and one-click UTF-8 BOM Excel `.csv` export.
- **Silent Background History Backfill & Accurate Nickname Recognition (Upgraded in v2.3)**: Automatically backfills today's earlier messages when a newly added group window connects (even while cloaked off-screen) via background `WM_MOUSEWHEEL`, with authoritative date-range reconciliation and DWM-corrected avatar/nickname recognition (including 1-to-1 positional matching for identical-text group-buying messages).
- **Single-Instance Desktop Guard & Rotating Diagnostics (New in v2.3)**: Combines an OS kernel mutex, native Win32 window activation (re-launching focuses the existing window instead of opening duplicates), frontend `BroadcastChannel` tab conflict guard, and a privacy-safe rotating logger (`%LOCALAPPDATA%\WeChatGroupAI\logs\app.log`, accessible in 1 click from Settings).
- **Automatic File & Image Understanding**: Automatically extracts text from downloaded WeChat PDF, DOCX, XLSX, PPTX, TXT, and CSV files, performs offline Windows OCR on visible chat images, and supports `Ctrl+V` screenshot pasting / file uploads in the composer.
- **BYOK Multi-Provider Setup**: Clean 6-provider picker supporting **DeepSeek**, **Zhipu GLM (free tier available)**, **Qwen (Alibaba Cloud)**, **Moonshot Kimi**, **Doubao (Volcano Ark)**, plus **Custom OpenAI-Compatible & Native Google Gemini** endpoints.

<table>
  <tr>
    <td width="50%">
      <img src="./docs/images/ledger-secondhand.png" alt="Persistent Ledger with Status Pills" width="100%" />
      <p align="center"><sub><b>Persistent Ledgers</b>: Status filtering, keyword search &amp; 1-click Excel (.csv) export</sub></p>
    </td>
    <td width="50%">
      <img src="./docs/images/schedules.png" alt="Scheduled Tasks & Briefings" width="100%" />
      <p align="center"><sub><b>Scheduled Collectors</b>: Zero-cron schedule builder with native Windows toasts</sub></p>
    </td>
  </tr>
</table>

---

## Quick Start

### Option 1: Standalone Windows Installer (Recommended)
- **Requirements**: Windows 10/11 + Windows WeChat **4.0+** (`Weixin.exe`).
- Download `WeChatGroupAI-Setup-v2.3.0.exe` from [**GitHub Releases**](https://github.com/c362305404-dot/wechat-group-ai/releases/latest) (~14 MB, no Python or admin rights required).
- Launch **WeChat Group AI**, pick your target group(s), paste your own LLM API key, and start querying.

### Option 2: Run from Source

```bash
git clone https://github.com/c362305404-dot/wechat-group-ai.git
cd wechat-group-ai
pip install -r requirements.txt
python server.py
```

Optional flags & environment variables:
- `python server.py --no-window`: Start background server without opening the desktop window.
- `WECHAT_GROUP_AI_DATA_DIR=D:\CustomData`: Override default data directory for portable usage.
- `build_installer.bat`: Build the frozen `WeChatGroupAI.exe` and Inno Setup Windows installer locally.

---

## Architecture & Security Principles

```mermaid
flowchart LR
    subgraph LocalPC["Local Windows Machine (100% Local)"]
        WX["WeChat 4.x<br/>Pop-out Group Window"] -->|"Read-Only UIA"| PS["wechat_reader.ps1<br/>+ window_dock.ps1"]
        WXFile["Unencrypted WeChat Files<br/>PDF / DOCX / XLSX / PPTX"] --> FP["file_parser.py<br/>+ Offline WinRT OCR"]
        PS --> SRV["server.py<br/>Local HTTP Server"]
        FP --> SRV
        SRV --> UI["Chromeless Desktop UI<br/>Edge/Chrome --app"]
        SRV --> AG["agent_engine.py<br/>5-Tool ReAct Agent"]
        SCH["scheduler.py<br/>Cron & Desktop Toast"] --> AG
        SRV --> DATA[("%LOCALAPPDATA%\\WeChatGroupAI")]
    end

    AG -->|"BYOK Direct HTTPS"| LLM["Your Chosen LLM Provider API"]
```

- **No Hooking / No Decryption**: Never injects into `Weixin.exe`, never touches encrypted `.db` databases or `.dat` image caches.
- **Strictly Read-Only**: Contains zero message-sending logic — the AI can never accidentally post to your groups.
- **Local-First Privacy**: All configs, API keys, cached messages, and ledgers stay in `%LOCALAPPDATA%\WeChatGroupAI\`. Requests go directly from your machine to your chosen LLM provider.

---

## Contributing & License

Contributions, bug reports, and new task templates are welcome! See [CONTRIBUTING.md](./CONTRIBUTING.md) and [SECURITY.md](./SECURITY.md).

Released under the [MIT License](./LICENSE).
