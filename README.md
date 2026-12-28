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
  <img src="https://img.shields.io/badge/WeChat-4.0%2B%20UIA%20零外挂-07C160?style=flat-square" alt="WeChat 4.x Zero-Hook" />
  <img src="https://img.shields.io/badge/Local%20KB-PDF%2FOffice%2FQ%26A-6366f1?style=flat-square" alt="Local Knowledge Base" />
  <a href="./LICENSE">
    <img src="https://img.shields.io/github/license/c362305404-dot/wechat-group-ai?color=0ea5e9&style=flat-square" alt="MIT License" />
  </a>
</p>

<h3>
  不再爬 999+ 群楼，告别外挂封号焦虑。<br/>
  把 Windows 个人微信变成你的「智能机器人 + 本地知识库 + 深度思考参谋 + 定时群发与台账」私有 AI 工作台。
</h3>

<p>
  <a href="https://github.com/c362305404-dot/wechat-group-ai/releases/latest"><b>📥 直接下载 Windows 安装包（v2.4.1 · 约 15 MB · 无需 Python）</b></a>
  &nbsp;·&nbsp;
  <a href="./小白3分钟操作手册.md"><b>📖 3 分钟上手手册</b></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/c362305404-dot/wechat-group-ai/issues"><b>💬 反馈与需求许愿</b></a>
</p>

</div>

---

<div align="center">
  <img src="./docs/images/smart-bot-studio.png" alt="v2.4.0 智能机器人工作台：人设、共享知识库、3档触发与右侧实时沙盒试聊" width="98%" />
  <p><sub>▲ <b>v2.4.0 全新「🤖 智能机器人」工作台</b>：3-Tab 极简配置（人设/群聊 · 共享知识库 · 触发与防刷屏）+ 右侧实时沙盒试聊（支持自动/私聊/群聊视角切换与知识溯源）</sub></p>
</div>

## 为什么做这个项目？

每天几十个微信群与 1 对 1 客户私聊（产品咨询、销售报价、小区闲置、家长通知、项目协作），关键信息埋在几百条水话、图片和 PDF 文件里，还要反复回答同样的售后/价格问题。但现有方案几乎都有硬伤：

| 对比维度 | 传统 Hook / 协议外挂机器人 | 手动复制聊天扔给 ChatGPT | **微信群 AI 助手 (WeChat Group AI v2.4)** |
| :--- | :--- | :--- | :--- |
| **封号风险** | 高（DLL 注入 / 内存 Hook / 逆向协议） | 无 | **零外挂双引擎**（原生 UIA 优先 + 视觉 OCR 自动降级，不注入、不碰内存） |
| **后台持续监听** | 协议频繁掉线、极易风控 | 无法自动同步 | **系统托盘驻留 + 独立小窗隐形托管**（关窗默认折叠右下角托盘，右键退出） |
| **智能自动回复 & 知识库** | 死板关键词，极易胡言乱语误发 | 无法监听回复 | **企微级智能机器人**：人设 + 本地 PDF/Office/Q&A 知识库 + 沙盒试聊 + **人工确认优先 / 查无依据默认静默** |
| **多群定时发消息 & 总结** | 依赖第三方付费云平台 | 全靠手动复制群发 | **多群定时群发 / AI 参谋总结**：自动润色真人微信口吻、多群错峰安全发 |
| **文件图片 & 发言人识别** | 往往需破解 `.dat` 或失效 | 逐个手动上传 | **自动读 PDF/Office + 多模态原图直传 / 离线 OCR + 单聊/群聊精准发送人** |
| **上手门槛 & 数据隐私** | 部署复杂，数据经中转服务器 | 重复体力劳动 | **15 MB 单安装包双击即用**，100% 本地存储，BYOK 直连模型官网 |

---

## v2.4.0 核心功能全景

### 1. 🤖 智能机器人工作台 + 零依赖共享知识库（v2.4 重磅新增）
把个人微信武装成媲美企微 / Coze 的私有智能客服与个人分身，**群聊与 1 对 1 私聊全通用**：

- **企微级 3-Tab 配置工作台**：清晰拆分 **「① 人设与群聊」·「② 知识库」·「③ 触发与发送」**，内置 4 套开箱角色模板（`🩺 医疗/产品专业答疑`、`💼 销售报价跟单`、`💬 个人微信分身`、`🛡️ 活动/团购/售后协助`），支持**角色设定、禁答红线、语气风格、多选适用会话**。
- **三源合一本地共享知识库（纯标准库，安装包零膨胀）**：
  - **本地文档**：直接拖拽上传 **PDF / Word / Excel / PPT / TXT / MD / CSV**，自动保留 PDF 页码与 Excel 表头切片，内置中英文混合 BM25 检索（<15ms，不依赖向量库或付费 Embedding）。
  - **标准问答对（Q&A）**：高频口径（报价、质保、地址、售后）优先精确命中，零走样。
  - **实时关联群台账**：一键挂接群「数据台账」，自动按最新库存/报价/接龙回答。
  - **跨机器人共享复用**：建机器人时直传资料，其他机器人一键勾选共用；改一次手册，所有绑定群同步生效。
- **3 档智能触发 + 防胡编安全护栏**：
  - 支持 **智能语义门控（推荐，本地 0 Token 过滤“收到/好的/哈哈/+1”等水话，省约 80% 费用）**、**关键词 / @触发**、**全量 AI 语义** 三档切换。
  - **查无依据默认静默不回复**（绝不编造参数、注册证号或底价，也可切为「转人工待确认」）。
  - **人类在环安全阀**：默认 **「人工确认后发送」**（展示知识溯源徽章与判定理由，一键填入微信输入框或确认发送）；开启 **「10 秒倒计时自动发」** 时支持**自定义手填单群冷却秒数（0–86400s）与每日上限（1–999 次/天）**，并配备全局一键暂停开关、永不自发自回机制与**发送前逐窗标题双重校验**。
- **右侧实时沙盒试聊 + 私聊/群聊视角自适应**：
  - 编辑人设与知识库的同时，在右侧模拟对方发消息，实时看到 **「本地过滤 / 知识命中 / 查无静默」** 判定结果与引用来源，不碰真微信即可调到满意上线。
  - **自动区分 1 对 1 私聊与多人微信群**：私聊窗口自动切为真人直接对话视角（用「你/您/我/咱们」，绝不端着“群管家”架子喊“各位/大家”）。

<div align="center">
  <img src="./docs/images/smart-bots-overview.png" alt="智能机器人管理页与带知识溯源的待确认草稿箱" width="96%" />
  <p><sub>▲ <b>智能机器人与草稿箱</b>：顶部草稿展示触发判定与知识溯源徽章，一键「填入微信框」或「确认发送」；支持多机器人并行运行</sub></p>
</div>

### 2. ✦ 深度思考 Agent 参谋 + 开放式真人微信润色（v2.4 升级）
- 输入框自由切换 **「⚡ 快速模式」** 与 **「✦ 深度思考 Agent」**（内置 5 个本地工具：`query_messages`、`read_media_detail`、`read_ledger`、`upsert_ledger`、`export_csv`）。
- **不止是复读机，而是懂背景的业务参谋**：自动跨天检索前因后果、严守每位发送人边界、主动指出核心问题与潜在风险，并给出具体建议与下一步行动规划。
- **开放式「真人微信口吻」发送**：无论你是写**产品推广/软广、每日行业早报、风险预警、管理通知、还是日常总结**，点「发到微信群」即可按真实意图自动润色为像真人手打的纯文本（彻底杜绝原始 JSON 泄漏与僵硬 `｜` 报表腔），支持**一次多选多个群**逐群安全发送或填入。

<div align="center">
  <img src="./docs/images/hero-agent.png" alt="深度思考 Agent 自动检索群聊、识别图片并生成台账与 Excel" width="96%" />
</div>

### 3. ⏱ 多群定时发消息 + 定时收集与持久化台账
支持按「每天定点 / 每周几 / 每隔 N 小时」静默运行，全面支持**多选微信群**与开机后台驻留：
- **每日定时发群消息（零 AI 费用）**：支持 `{date}`、`{weekday}`、`{time}`、`{group}` 自动变量替换，早安提醒、打卡接龙、值日通知多群错峰准时发。
- **每日 AI 参谋总结自动播报**：每晚定点梳理当天重点、问题与建议，润色成自然微信口吻生成草稿或倒计时群发。
- **二手闲置 / 家长群作业 / 报价接龙台账**：自动去重更新持久化台账表（支持「在售 / 降价 / 已出」状态筛选、金额排序、全文检索与一键导出 Excel `.csv`）。

<table>
  <tr>
    <td width="50%">
      <img src="./docs/images/ledger-secondhand.png" alt="持久化台账与状态筛选" width="100%" />
      <p align="center"><sub><b>持久化台账中心</b>：状态筛选、数值排序、全文检索与一键导出 Excel</sub></p>
    </td>
    <td width="50%">
      <img src="./docs/images/schedules.png" alt="定时收集与每日定时发消息" width="100%" />
      <p align="center"><sub><b>可视化定时任务</b>：零 Cron 语法，支持多群固定文案直发与 AI 定时播报</sub></p>
    </td>
  </tr>
</table>

### 4. 彻底隐形托管 · 精准发送人 · 多模态原图直传
- **真正隐形托管 + 一键呼出**：在微信双击群聊或私聊弹出独立小窗后，助手通过标准 Win32 + COM `ITaskbarList` 将其移出桌面与任务栏/`Alt+Tab`，24h 无感后台同步；需手动聊天时一键「呼出小窗」，切回其他软件自动再隐形，退出助手自动还原。
- **后台静默补录历史**：新加群首次连接自动静默补齐今日历史记录，随时可一键补录今天 / 近 3 天 / 近 7 天。
- **单聊/群聊发送人精准归属（v2.4 全面加固）**：1 对 1 私聊直接取窗口标题真实联系人名（零乱码）；多人微信群基于 DWM 真实坐标 + 正向头像沟槽 + 夹心卡 OCR + 同一头像名锁定，多人发相同接龙文案也能准确落到具体发言人。
- **高清抠图 & 多模态直传**：自动识别模型是否支持视觉（支持则直传清晰 1:1 群原图，文字模型自动降级 Windows 离线 OCR）；支持自动解析微信已下载的 **PDF / Word / Excel / PPT / TXT / CSV**，输入框支持 `Ctrl+V` 贴图追问。
- **单实例防多开 + 脱敏日志**：内核互斥锁防多开 + 轮转运行日志（不记密钥与私密原文）。

### 5. 极简统一设置 · 主流国产与自定义大模型即插即用
内置 **DeepSeek、智谱清言（免费额度）、通义千问、Kimi、豆包（火山方舟）** 与 **自定义接口（OpenAI 兼容 / Google Gemini 原生）**，按平台独立记忆草稿、一键测试连通性并自动探测多模态识图能力。

<div align="center">
  <img src="./docs/images/settings-api.png" alt="统一大模型设置与通用后台开关" width="82%" />
</div>

---

## 快速上手

### 方式一：直接安装（推荐，小白 3 分钟零门槛）

> **环境要求**：Windows 10 / 11 + 桌面版微信 **4.0 及以上**（`设置 → 关于微信` 查看版本号，旧版 3.9 可在[微信官网](https://pc.weixin.qq.com/)无损升级）。

1. 前往 [**Releases 最新版本**](https://github.com/c362305404-dot/wechat-group-ai/releases/latest) 下载 `WeChatGroupAI-Setup-v2.4.0.exe`（约 15 MB，无需 Python，无需管理员权限）。
2. 双击安装完成后，启动桌面 **「微信群 AI 助手」**。
3. 2 步完成初始化：勾选微信群或 1 对 1 聊天窗口（推荐双击弹独立小窗开启隐形托管）→ 填入你自己的 AI 密钥（智谱免费额度或 DeepSeek 等），即可开始提问、建台账、配置智能机器人与定时群发。

完整图文指引 👉 [**小白 3 分钟操作手册**](./小白3分钟操作手册.md)

### 方式二：源码运行 / 自行编译打包

```bash
git clone https://github.com/c362305404-dot/wechat-group-ai.git
cd wechat-group-ai
pip install -r requirements.txt
python server.py

# 仅后台静默启动（不弹主窗）
python server.py --no-window

# 绿色便携模式（自定义数据目录）
set WECHAT_GROUP_AI_DATA_DIR=D:\MyWeChatAIData
python server.py
```

自行构建安装包（需 `pyinstaller` + [Inno Setup 6](https://jrsoftware.org/isinfo.php)）：

```bat
pip install pyinstaller
build_installer.bat
```

产物输出至 `release\WeChatGroupAI-Setup-v2.4.0.exe`（同时提供 [GitHub Actions 云端自动构建与 SHA-256 校验](./.github/workflows/release.yml)）。

---

## 技术架构与安全护栏

```mermaid
flowchart LR
    subgraph LocalWin["你的 Windows 电脑（100% 本地运行）"]
        WX["Windows 微信 4.x<br/>独立群/私聊小窗（隐形托管）"] -->|"UIA 只读树"| PS["wechat_reader.ps1<br/>+ window_cloak.py"]
        WXFile["本地群文件 & 知识库文档<br/>PDF / DOCX / XLSX / PPTX"] --> FP["file_parser.py<br/>+ kb_engine.py (BM25/Q&A)"]
        PS --> SRV["server.py<br/>本地 HTTP 服务 & 持久化存储"]
        FP --> SRV
        SRV --> UI["现代桌面客户端 UI<br/>Edge/Chrome --app 无边框窗口"]
        SRV --> AG["agent_engine.py<br/>5 工具 ReAct 深度思考参谋"]
        SRV --> BOT["reply_engine.py<br/>智能机器人 + 沙盒 + 兜底安全墙"]
        SCH["scheduler.py<br/>多群定时收集 & 定时发消息"] --> AG
        SCH --> BOT
        BOT -->|"人工确认 / 10s可拦截<br/>双校验窗口标题"| SND["wechat_sender.ps1<br/>UIA + 剪贴板安全写入"]
        SND -.->|"填入输入框 / 校验后发送"| WX
        SRV --> DATA[("%LOCALAPPDATA%\\WeChatGroupAI<br/>缓存 / 知识库 / 台账 / 密钥")]
    end

    AG -->|"BYOK 直连官网"| LLM["大模型官网 API<br/>DeepSeek / 智谱 / 通义 / Kimi / 豆包 / 自定义"]
    BOT -->|"BYOK 直连官网"| LLM
```

### 隐私与安全原则（透明可审计）
1. **零外挂、零逆向**：绝不使用 DLL 注入、内存 Hook、微信协议抓包，绝不破解微信加密数据库（`.db`）或加密图片（`.dat`）。
2. **发送能力全链路护栏**：微信发送模块仅通过系统级 UIA + 剪贴板操作你已打开的窗口，默认**「人工确认 / 填入输入框」**模式；启用自动发送时强制开启 **10 秒可拦截倒计时 + 自定义冷却与每日上限 + 查无依据默认静默 + 发送前逐窗校验标题 + 全局一键紧急暂停**，绝不盲发、绝不误发他群。
3. **100% 本地私有存储**：聊天缓存、知识库文档、Q&A、台账与 API 密钥全保存在本机 `%LOCALAPPDATA%\WeChatGroupAI\`，无任何中转服务器。
4. **极简纯透明开源**：MIT 协议开源，除 `pypdf` 外几乎全部基于 Python 标准库与原生 PowerShell，支持源码审查与自行编译。

---

## Roadmap

- [x] **v1.0–v1.1**：Windows 微信 4.x UIA 监听、6 大模型极简设置、PDF/Office 自动解析与离线 OCR
- [x] **v2.0–v2.1**：5 工具深度思考 Agent、持久化台账 & Excel 导出、定时任务、真正隐形托管与一键呼出
- [x] **v2.2–v2.3**：后台静默补录历史、高清抠图与多模态原图直传、群昵称高准度识别、单实例防多开与脱敏日志
- [x] **v2.4**：企微级「智能机器人」工作台（人设 + 共享知识库 + 3 档触发 + 查无静默 + 沙盒试聊）、多群定时发消息、真人微信润色、1 对 1 私聊与群聊自适应视角、全新悬浮品牌图标
- [ ] **v2.5 规划**：智能机器人「API 模式」（对接 Coze / Dify / 企业自有智能体 Webhook）、定时简报推送至飞书/钉钉/企微 Webhook、跟随系统暗黑模式与本地 Ollama 一键预设

欢迎在 [Issues](https://github.com/c362305404-dot/wechat-group-ai/issues) 提出你的业务场景与需求！

---

## 参与贡献 & 开源协议

- 欢迎提交 Bug 反馈、机器人角色模板与 Pull Request，请阅读 [**贡献指南**](./CONTRIBUTING.md) 与 [**安全政策**](./SECURITY.md)。
- 基于 [**MIT License**](./LICENSE) 开源，仅供个人效率提升与合规学习交流。

<div align="center">

### 如果这个项目帮你把微信群和客户咨询真正管起来了，欢迎点一颗免费的 ⭐ Star 支持！

[![Star History Chart](https://api.star-history.com/svg?repos=c362305404-dot/wechat-group-ai&type=Date)](https://star-history.com/#c362305404-dot/wechat-group-ai&Date)

</div>
