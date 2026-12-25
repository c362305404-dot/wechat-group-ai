# Contributing to WeChat Group AI

感谢你对 **微信群 AI 助手 (WeChat Group AI)** 的关注！欢迎提交 Issue、场景模板、文档改进或 Pull Request。

---

## 核心原则（提交 PR 前请务必确认）

本项目能够安全、长期运行的基石是 **「零侵入、纯只读、本地优先」**，以下属于**明确拒绝合入的红线**：

1. **禁止任何微信逆向/外挂行为**：不接受 DLL 注入、内存 Hook、协议逆向或模拟键鼠点击操作。
2. **禁止解密微信隐私存储**：不接受破解/解密微信 SQLCipher `.db` 数据库或 AES `.dat` 加密图片的代码。
3. **禁止向微信发送消息**：本工具严格定位为「只读分析与个人台账整理」，不接受任何自动回复或往群里发消息的功能。
4. **严禁夹带隐私数据**：提交前请确认未包含个人 API Key、真实聊天记录或真实群聊名称。

---

## 本地开发环境搭建

- **系统要求**：Windows 10 / 11 + Python 3.10+ + Windows 微信 4.0+

```bash
git clone https://github.com/c362305404-dot/wechat-group-ai.git
cd wechat-group-ai
pip install -r requirements.txt
python server.py
```

### 目录说明

| 文件 | 职责 |
| :--- | :--- |
| `server.py` | 本地 HTTP 服务、多群状态与持久化存储、无边框桌面窗口启动器 |
| `agent_engine.py` | 5 工具 ReAct 多步深度思考 Agent 与 UTF-8 BOM CSV 导出 |
| `scheduler.py` | 定时任务调度引擎、内置场景模板、桌面通知触发与开机自启 |
| `llm_client.py` | 6 大模型统一接口适配（OpenAI 兼容 + Gemini 原生）与错误分类 |
| `file_parser.py` | 微信本地非加密文件解析（PDF/DOCX/XLSX/PPTX/TXT/CSV）与 OCR 调用 |
| `wechat_reader.ps1` | Windows UIA 只读采集微信 4.x 群聊文本与可见图片裁切（**纯 ASCII 源码**） |
| `window_cloak.py` | 纯标准库 `ctypes` + COM `ITaskbarList` 微信独立小窗彻底隐形托管、呼出、失焦自动收回与退出还原引擎 |
| `ocr_helper.ps1` / `notify.ps1` | Windows 原生 WinRT 离线中文 OCR 与系统通知脚本（**纯 ASCII 源码**） |
| `index.html` / `manual.html` | 零构建单文件前端客户端与内嵌交互式操作手册 |
| `installer.iss` / `build_installer.bat` | PyInstaller + Inno Setup 6 一键构建脚本 |

### 编码约定

1. **PowerShell 脚本保持纯 ASCII**：为避免 Windows PowerShell 5.1 在中文系统下因 GBK / UTF-8 BOM 解析异常，所有 `.ps1` 文件源码必须保持纯 ASCII（中文内容通过 UTF-8 JSON 文件或 Base64 参数传递）。
2. **UTF-8 BOM 兼容**：Python 读取用户本地配置文件时统一使用 `encoding="utf-8-sig"`。
3. **保持依赖极简**：优先使用 Python 标准库，避免引入体积庞大的科学计算/重型框架，确保安装包保持在 15 MB 左右的轻量级体验。

---

## 提交流程

1. Fork 本仓库并创建特性分支：`git checkout -b feat/your-feature`
2. 完成修改后，确保 `python -m py_compile *.py` 全部通过，并本地实测核心页面无控制台报错。
3. 提交遵循语义化 Commit（如 `feat: ...`、`fix: ...`、`docs: ...`）并发起 Pull Request。
