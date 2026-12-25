<div align="center">

<img src="./docs/images/banner.svg" alt="微信群 AI 助手 WeChat Group AI" width="100%" />

<br/>

**简体中文** &nbsp;|&nbsp; [English](./README_EN.md) &nbsp;|&nbsp; [3 分钟小白手册](./小白3分钟操作手册.md) &nbsp;|&nbsp; [更新日志](./CHANGELOG.md)

<p>
  <a href="https://github.com/c362305404-dot/wechat-group-ai/releases/latest">
    <img src="https://img.shields.io/github/v/release/c362305404-dot/wechat-group-ai?color=10b981&label=下载最新版&style=flat-square" alt="Latest Release" />
  </a>
  <a href="https://github.com/c362305404-dot/wechat-group-ai/actions/workflows/ci.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/c362305404-dot/wechat-group-ai/ci.yml?branch=main&label=CI&style=flat-square" alt="CI Status" />
  </a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/WeChat-4.0%2B%20UIA%20只读-07C160?style=flat-square" alt="WeChat 4.x Read-Only" />
  <img src="https://img.shields.io/badge/Ban%20Risk-0%25%20零封号-16a34a?style=flat-square" alt="Zero Ban Risk" />
  <a href="./LICENSE">
    <img src="https://img.shields.io/github/license/c362305404-dot/wechat-group-ai?color=6366f1&style=flat-square" alt="MIT License" />
  </a>
</p>

<h3>
  不再爬 999+ 群楼，告别外挂封号焦虑。<br/>
  把你的 Windows 微信群变成「后台静默监听 · 深度思考 · 定时制表」的私有 AI 台账引擎。
</h3>

<p>
  <a href="https://github.com/c362305404-dot/wechat-group-ai/releases/latest"><b>📥 直接下载 Windows 安装包（无需 Python）</b></a>
  &nbsp;·&nbsp;
  <a href="./小白3分钟操作手册.md"><b>📖 3 分钟上手手册</b></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/c362305404-dot/wechat-group-ai/issues"><b>💬 反馈与需求许愿</b></a>
</p>

</div>

---

<div align="center">
  <img src="./docs/images/demo.gif" alt="微信群 AI 助手 v2.0 22 秒核心功能演示" width="100%" />
  <p><sub>▲ 22 秒速览：后台藏身监听 · 5 步深度思考 Agent · 二手闲置台账 · 零 Cron 定时任务 · 6 大模型极简配置（<a href="https://github.com/c362305404-dot/wechat-group-ai/releases/download/v2.0.0/WeChatGroupAI-Demo-v2.0.0.mp4">下载 1080p 高清原片</a>）</sub></p>
</div>

## 为什么做这个项目？

每天几十个微信群（小区闲置群、家长通知群、工作项目群、采购询价群），核心信息全埋在几百条水话、图片和 PDF 文件里。但现有方案几乎都有硬伤：

| 对比维度 | 传统微信机器人 / Hook 外挂 | 手动复制聊天扔给 ChatGPT | **微信群 AI 助手 (WeChat Group AI)** |
| :--- | :--- | :--- | :--- |
| **封号风险** | 高（内存注入 / 逆向协议 / 模拟点击） | 无 | **零封号**（纯系统级 UIA 只读，绝不代发消息） |
| **持续后台监听** | 依赖协议在线，易掉线封号 | 无法自动同步，全靠手动搬运 | **独立小窗自动置底藏身**，不挡屏、不抢焦点 |
| **文件与图片理解** | 往往需要破解 `.dat` 或失效 | 逐个手动上传，极繁琐 | **自动读取 PDF / Office / TXT** + **Windows 离线中文 OCR** |
| **长期跟踪与制表** | 一次性回复，无结构化沉淀 | 每次从零粘贴，无法去重 | **内置深度思考 Agent + 定时任务 + 持久化台账（自动导出 Excel）** |
| **使用门槛 & 隐私** | 配置复杂，常需中转服务器 | 复制粘贴费时 | **标准安装包双击即用**，100% 本地存储，BYOK 直连模型官网 |

---

## 核心功能亮点

### 1. 彻底隐形托管 · 零干扰、随时呼出、零封号
- **纯只读架构**：基于 Windows 官方 UI Automation (UIA) 读取微信 4.x 界面文本，**不注入进程、不修改微信程序、不破解加密数据库、绝不往群里自动发消息**。
- **真正隐形托管 + 一键呼出（v2.1 新增）**：在微信双击群聊弹出独立小窗后，助手自动将其**移出桌面与任务栏 / `Alt+Tab`**（通过纯 Win32 + COM `ITaskbarList` 标准窗口 API，即使 `Win+D` 回到桌面也完全不可见），同时保持后台 24 小时持续同步文字与图片 OCR。
- **用完自动收回 + 防丢安全网**：想回复群消息时，在助手侧边栏或顶栏一键点击 **「呼出小窗」** 秒级调回原位置置顶聊天，切回其他办公软件后自动重新隐形（发图/选表情弹窗不会误收）；**退出助手或异常重启时自动全部还原显示**。
- **后台静默补录历史（v2.2 新增）**：新加群首次连上独立小窗时自动后台静默上翻补齐今日历史记录，无需手动滚屏；随时可点顶栏 **「补录历史 ▾」** 一键补录今天 / 近 3 天 / 近 7 天并按时间正序精准去重。

### 2. 多步深度思考 Agent · 像助理一样主动核对
- 输入框自由切换 **「⚡ 快速模式」**（秒级爬楼总结）与 **「✦ 深度思考 Agent」**（多步自主推理）。
- Agent 内置 5 个本地工具：`query_messages`（跨天关键词检索）、`read_media_detail`（深读文件正文与图片 OCR）、`read_ledger`（读取历史台账对比）、`upsert_ledger`（去重更新持久化台账）、`export_csv`（自动生成带 UTF-8 BOM 的 Excel 表格）。
- 全程可视化展示每一步思考轨迹，结果自带结构化表格、状态标签与一键复制/导出按钮。

<div align="center">
  <img src="./docs/images/hero-agent.png" alt="深度思考 Agent 自动检索群聊、识别图片 OCR 并生成台账与 Excel" width="96%" />
</div>

### 3. 定时收集任务 + 持久化台账（杀手级场景）
内置 **3 套高频开箱模板**，支持按「每天定点 / 每周几 / 每隔 N 小时」静默运行，完成后自动更新台账并弹出 Windows 原生桌面通知：

- **二手闲置收集台账**：每天定时扫小区/园区闲置群，结合实拍图 OCR 核对成色，自动去重合并并追踪 **「在售 / 降价 / 已出」** 状态变化。
- **家长群每日通知与作业清单**：过滤满屏“收到”与寒暄，提取作业要求、截止时间、PDF/Word 附件重点，生成每日待办表。
- **报价 / 接龙 / 采购统计表**：自动识别多人改口与补充报价，按最新共识输出带合计行的对比表。

<table>
  <tr>
    <td width="50%">
      <img src="./docs/images/ledger-secondhand.png" alt="持久化台账与状态筛选" width="100%" />
      <p align="center"><sub><b>持久化台账中心</b>：按在售/降价/已出快速筛选，支持全文搜索与一键导出 Excel (.csv)</sub></p>
    </td>
    <td width="50%">
      <img src="./docs/images/schedules.png" alt="定时收集任务与执行简报" width="100%" />
      <p align="center"><sub><b>可视化定时任务</b>：零 Cron 语法，支持开机静默运行与 Windows 桌面通知</sub></p>
    </td>
  </tr>
</table>

### 4. 群文件、高清图片与发言人昵称全自动解析（v2.3 全面升级）
- **群成员昵称高准度识别**：针对微信 4.x 界面树不暴露群昵称的难题，基于 DWM 真实窗口坐标 + 正向头像沟槽定位 + 单头像高对比夹心卡 OCR + 位置一对一元数据回填，多人团购接龙发相同文案也能精准落到具体发言人；极少数纯符号/纯表情昵称自动按唯一头像指纹区分成员。
- **高清精准抠图 + 多模态原图直传**：开启 DPI 原生高分并自动剥离灰底背景、头像与昵称白边，仅截取清晰 1:1 群原图；**自动识别当前模型是否支持多模态**（支持时跳过 OCR 直接把群原图发给大模型看图理解，文字模型自动无缝降级离线 OCR）。
- **群文件自动读 & 自由贴图追问**：自动提取微信本地已下载的 **PDF / Word / Excel / PPT / TXT / CSV** 正文；输入框支持 **`Ctrl+V` 贴图** 或点 **`+`** 上传外部文档交叉分析。
- **原生单实例防多开 & 脱敏运行日志（v2.3 新增）**：内核互斥锁 + 原生单窗口唤醒 + 浏览器多标签拦截，重复双击快捷方式自动拉起已有窗口不重开；内置本地轮转日志（设置页一键「打开日志」），不记录 API 密钥与私密原文，排障一目了然。

### 5. 极简统一设置 · 主流大模型开箱即用
- 内置 **DeepSeek、智谱清言（免费额度）、通义千问、Kimi、豆包（火山方舟）** 与 **自定义接口（OpenAI 兼容 / Google Gemini 原生）**。
- 密钥按平台独立记忆草稿、一键测试连通性、提供清晰中文故障指引，彻底告别晦涩报错。

<div align="center">
  <img src="./docs/images/settings-api.png" alt="统一大模型设置与通用后台开关" width="82%" />
  <p><sub>▲ 极简双栏设置中心：6 大模型单选卡片 + 后台自动置底 / 离线 OCR / 开机静默自启开关</sub></p>
</div>

---

## 快速上手

### 方式一：普通用户直接安装（推荐，零门槛）

> **环境要求**：Windows 10 / 11 + 桌面版微信 **4.0 及以上**（`设置 → 关于微信` 查看版本号，旧版 3.9 可在[微信官网](https://pc.weixin.qq.com/)直接无损升级）。

1. 前往 [**Releases 最新版本**](https://github.com/c362305404-dot/wechat-group-ai/releases/latest) 下载 `WeChatGroupAI-Setup-v2.3.0.exe`（约 14 MB，无需安装 Python，无需管理员权限）。
2. 双击安装包完成安装，启动桌面 **「微信群 AI 助手」**。
3. 跟着新手引导完成 2 步：
   - 勾选你想关注的微信群（推荐在微信左侧**双击群聊弹出独立小窗**并开启「后台藏身」）；
   - 填入你的 AI 密钥（如智谱免费额度或 DeepSeek API Key），30 秒内即可开始提问、建台账、设定时任务。

完整图文指引请查看 👉 [**小白 3 分钟操作手册**](./小白3分钟操作手册.md)

### 方式二：开发者源码运行 / 自行打包

```bash
# 1. 克隆仓库
git clone https://github.com/c362305404-dot/wechat-group-ai.git
cd wechat-group-ai

# 2. 安装可选依赖（核心全基于 Python 标准库，pypdf 用于本地解析 PDF 附件）
pip install -r requirements.txt

# 3. 启动客户端（自动拉起无边框桌面窗口）
python server.py

# （可选）仅启动后台服务，不自动弹窗
python server.py --no-window

# （可选）指定自定义数据目录（绿色便携模式）
set WECHAT_GROUP_AI_DATA_DIR=D:\MyWeChatAIData
python server.py
```

**自行构建 Windows 安装包**（需安装 `pyinstaller` 与 [Inno Setup 6](https://jrsoftware.org/isinfo.php)）：

```bat
pip install pyinstaller
build_installer.bat
```

打包产物会输出至 `release\WeChatGroupAI-Setup-v2.3.0.exe`。本项目同时配置了 [GitHub Actions 云端打包工作流](./.github/workflows/release.yml)，每个 Release 安装包均可溯源验证。

---

## 技术架构与零封号原理

```mermaid
flowchart LR
    subgraph LocalWin["你的 Windows 电脑（100% 本地运行）"]
        WX["Windows 微信 4.x<br/>独立群小窗（后台置底）"] -->|"UIA 只读树"| PS["wechat_reader.ps1<br/>+ window_dock.ps1"]
        WXFile["本地已下载群文件<br/>PDF / DOCX / XLSX / PPTX"] -->|"本地解析"| FP["file_parser.py<br/>+ WinRT 离线 OCR"]
        PS --> SRV["server.py<br/>本地 HTTP 服务 & 持久化存储"]
        FP --> SRV
        SRV --> UI["现代桌面客户端 UI<br/>Edge/Chrome --app 无边框窗口"]
        SRV --> AG["agent_engine.py<br/>5 工具 ReAct 深度思考引擎"]
        SCH["scheduler.py<br/>定时任务 & 桌面通知"] --> AG
        SRV --> DATA[("%LOCALAPPDATA%\\WeChatGroupAI<br/>聊天缓存 / 台账 / 密钥配置")]
    end

    AG -->|"仅在提问/定时任务时<br/>使用你自己的 API Key 直连"| LLM["大模型官网 API<br/>DeepSeek / 智谱 / 通义 / Kimi / 豆包 / 自定义"]
```

### 隐私与安全承诺（硬红线）
1. **绝不触碰微信风控红线**：不使用 DLL 注入、内存 Hook、抓包逆向或模拟键鼠，不破解微信加密数据库（`.db`）或加密图片（`.dat`）。
2. **严格只读，绝不代发**：软件不具备向任何微信群发送消息的代码能力，彻底杜绝 AI 误发社死风险。
3. **无任何中转服务器**：聊天缓存、台账数据与 API 密钥全部保存在你本机 `%LOCALAPPDATA%\WeChatGroupAI\` 目录；模型请求直接从你电脑发往你选择的 AI 官方接口。
4. **代码与构建完全透明**：100% MIT 开源，核心依赖极简（几乎全为 Python 标准库 + 原生 PowerShell），支持源码审查与自行编译。

---

## Roadmap（演进路线图）

- [x] **v1.0**：Windows 微信 4.x UIA 只读同步、多群管理、自动制表、标准 Windows 一键安装包
- [x] **v1.1**：统一 6 大模型极简设置中心、群文件（PDF/Office）自动解析、离线中文 OCR、贴图/上传附件直问
- [x] **v2.0**：独立小窗后台无感藏身、5 工具多步深度思考 Agent、可视化定时收集任务、持久化台账 & Excel 导出、桌面通知与开机静默自启
- [x] **v2.1**：真正隐形托管（桌面/任务栏/Alt+Tab 完全隐藏）、程序内一键呼出小窗、切走自动重新隐形与退出自动还原保护
- [x] **v2.2**：后台静默补录历史（新加群免手动滚屏）+ 群成员昵称自动识别 + 高清精准图片抠图 + 多模态模型自动识别原图直传（免 OCR）
- [ ] **v2.3**：支持定时任务简报推送至飞书 / 钉钉 / 企业微信 Webhook、跨多群联合检索汇总、跟随系统暗黑模式
- [ ] **长期规划**：支持本地 Ollama / LM Studio 零成本完全离线推理指南与一键配置预设

欢迎在 [Issues](https://github.com/c362305404-dot/wechat-group-ai/issues) 提出你最希望落地的群聊自动化场景！

---

## 参与贡献 & 开源协议

- 欢迎提交 Bug 反馈、场景模板与 Pull Request，请先阅读 [**贡献指南 (CONTRIBUTING.md)**](./CONTRIBUTING.md) 与 [**安全政策 (SECURITY.md)**](./SECURITY.md)。
- 本项目基于 [**MIT License**](./LICENSE) 开源，仅供个人效率提升与合规学习交流，请勿用于任何侵犯他人隐私或违反平台规范的用途。

<div align="center">

### 如果这个项目帮你省下了每天爬楼的时间，请点一颗免费的 ⭐ Star 支持！

[![Star History Chart](https://api.star-history.com/svg?repos=c362305404-dot/wechat-group-ai&type=Date)](https://star-history.com/#c362305404-dot/wechat-group-ai&Date)

</div>
