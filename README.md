# Render-VERITAS/质检翻译书 （Translation Audit）

**面向英译中图书的本地化 AI 翻译质检工具。**

Translation Audit 用于检查 EPUB、TXT 图书的英文原文与中文译文，帮助发现错译、漏译、语义偏移、术语不一致及其他翻译质量问题。

项目采用确定性文本处理与 AI 辅助审校相结合的方式。文本提取、段落对齐、证据校验和报告生成由本地程序负责；AI 审校由用户自行配置的 Provider 提供。

它不是自动改写工具，也不试图替代人工判断。每项审校结果都应能追溯到原文、译文及对应文本位置。

## 项目特点

- **本地运行**：提供本地 Web 界面，数据默认保存在用户自己的设备上。
- **原文只读**：导入的 EPUB、TXT 不会被修改或覆盖。
- **证据优先**：审校问题需要关联原文、译文及文本位置，避免仅凭语义差异判定错误。
- **谨慎对齐**：支持段落拆分、合并和未匹配情况，不强行建立一对一关系。
- **人工复核**：AI 结果、规则扫描和候选问题均保留人工判断空间。
- **过程可追溯**：记录任务、运行状态、模型信息、审校结果及恢复信息。
- **报告导出**：支持生成章节级和全书级 JSON、Markdown 报告。

## 工作方式

项目由两个相互配合的部分组成：

**1. 文本处理核心**

位于 `src/translation_audit`，负责：

- EPUB、TXT 导入与文本提取。
- 章节识别、段落切分与结构分类。
- 原文和译文的章节、段落对齐。
- 审校任务构建与上下文组织。
- JSON Schema、证据和章节覆盖率校验。
- 中断恢复、结果持久化及报告生成。

**2. 本地 Web 应用**

由 FastAPI 后端和 React/Vite 前端组成：

- 后端：`src/translation_audit/api`
- 前端：`apps/web`

用户通过浏览器管理项目、查看提取结果、调整文本对齐、配置 AI Provider、执行审校、复核问题并导出报告。

默认情况下，服务只监听本机回环地址，不向局域网或公网开放。

## 主要功能

### EPUB 与 TXT 处理

- 支持 EPUB 2、EPUB 3。
- 解析 ZIP 容器、OPF、Manifest、Spine。
- 支持 EPUB 3 Navigation 与 EPUB 2 NCX 导航结构。
- 识别章节标题、正文段落、列表、引用、脚注、尾注、图片说明、表格及页眉页脚等文本类型。
- 为文本单元分配稳定 ID、XPath 位置及原始文本 SHA-256。
- 支持 TXT 文本分段。

EPUB 通过 ZIP 与 XML 读取，不需要将原始文件解压到磁盘。

### 章节与段落对齐

对齐过程以保留原文结构和避免错误匹配为原则。

支持：

- 一对一章节匹配。
- 一对多、多对一章节匹配。
- 未匹配章节标记。
- 段落拆分与合并候选。
- 对齐位置及文本哈希记录。
- 人工检查和修正对齐结果。

文本长度或段落数量不同，不会直接被认定为漏译或错译。

### AI 翻译审校

用户可以配置自己的 AI Provider，并按章节执行审校。

审校任务包含原文、译文、对齐关系、文本位置、规则和必要上下文。

审校结果需要通过结构化数据校验，并检查原文与译文两侧的证据。章节覆盖情况也会参与验证。

支持检查的典型问题包括：

- 错译、漏译与误译。
- 语义偏移和信息增减。
- 人物、地点、组织及专有名词错误。
- 术语不一致。
- 上下文关系与指代错误。
- 政治概念、地缘实体、历史表述和观点变化。

系统分别保存模型原始严重程度、校准后的严重程度及置信度，不将这些指标混为一谈。

### 政治与地缘语义检查

Stage 28 引入了针对政治与地缘语义的专项检查，包括：

- 政治概念与相关术语。
- 地缘实体和政治行为主体。
- 实体之间的关系变化。
- 历史背景与叙述框架。
- 观点及立场表达的语义变化。
- 跨段落重复出现的概念或实体变化模式。

全书扫描产生的是待复核候选项，不会自动将其认定为翻译错误。重复模式也只是辅助证据，不能代替具体段落的问题记录。

系统不会根据翻译结果推断译者的动机、审查意图或政治立场。

### 结果管理与报告

- 章节级审校结果。
- 全书问题汇总。
- 原文、译文及证据定位。
- 严重程度和置信度记录。
- 历史运行与任务状态追踪。
- 中断后的恢复与续执行。
- Markdown 和 JSON 报告导出。

## 安装与运行

### Windows 便携版

推荐普通用户使用 GitHub Releases 提供的 Windows x64 便携版。

当前测试版本为 `v0.1.0-beta.4`（Pre-release，非稳定版）。

**[下载最新便携版](https://github.com/VANsMAN-BBS/Render-VERITAS/releases)**

下载 ZIP 后解压，双击：

`Start TranslationAudit.cmd`

即可启动应用。默认监听地址为：

`http://127.0.0.1:8010`

默认数据目录：

`%LOCALAPPDATA%\TranslationAudit`

便携版包含运行所需的 Python 环境和应用依赖，不需要单独安装 Python 或 Node.js。

### 开发环境

开发环境要求：

- Python 3.10 或更高版本。
- Node.js 18 或更高版本（仅前端开发需要）。
- 推荐使用 `uv` 管理 Python 环境。

Windows PowerShell：

```powershell
cd Translation_Audit

uv venv --python 3.12

uv pip install --python .venv\Scripts\python.exe -e ".[dev]"

cd apps\web

npm install
```

Linux / macOS：

```bash
cd Translation_Audit

python3 -m venv .venv

source .venv/bin/activate

python -m pip install -e ".[dev]"

cd apps/web

npm install
```

### 启动开发服务

回到项目根目录后：

```powershell
start-translation-audit.bat
```

### 启动生产服务

```powershell
start-translation-audit-production.bat
```

默认开发环境地址：

| 服务 | 地址 |
|---|---|
| API | `http://127.0.0.1:8010` |
| Web UI | `http://127.0.0.1:5173` |

生产模式下，前端由后端提供静态资源，实际访问地址以启动器输出为准。

命令行工具：

```bash
taudit --help
```

## 数据与隐私

Translation Audit 以本地数据存储为默认设计。

**保存在本地的数据包括：**

- 项目、运行记录和审校问题。
- 导入的 EPUB、TXT 文件。
- 文本提取与对齐结果。
- Provider 配置及 API 凭据。
- 审校历史、恢复数据和日志。

默认数据目录：

```text
%LOCALAPPDATA%\TranslationAudit
```

API 凭据通过本地界面配置，并保存在本地数据目录中。项目使用 Windows 本地凭据保护机制处理相关凭据。

**关于 AI Provider 的数据传输，需要特别说明：**

原始 EPUB/TXT 文件不会作为文件上传，也不会被程序自动修改。

但是，当用户主动启动 AI 审校时，程序会将对应任务所需的原文、译文及上下文文本发送给用户配置的 AI Provider。具体数据处理方式、保存期限和隐私政策取决于所使用的 Provider。

因此，本项目的本地运行不等于 AI 审校过程完全离线。

源码仓库不包含用户数据库、真实图书、API 凭据、运行日志和真实审校结果。相关本地数据及生成文件由 `.gitignore` 排除。

## 安全设计

- EPUB 以只读方式处理，不覆盖原始文件。
- ZIP 路径检查绝对路径、盘符和 `..` 路径穿越。
- 拒绝重复路径、加密条目、符号链接、超大条目及异常压缩比。
- XML 解析禁用网络访问、DTD 加载和实体扩展。
- 文件写入采用临时文件与原子替换。
- AI Provider 仅在用户主动启动审校任务后调用。
- 本地 Web 服务默认绑定 `127.0.0.1`。

## 当前状态

项目已完成主要文本处理、对齐、审校执行、结果验证、恢复机制和本地 Web 应用建设。

截至 2026 年 12 月：
- Stage 10–31 已完成，包含本地应用、审校流程、执行可靠性、语义检查、界面整理及 Windows 便携发行包。
- Stage 32 已完成 GitHub 仓库初始化和首次推送。
- Stage 33 修复了全书规则对齐中的段落分组排序缺陷：target-only 未匹配组按译文位置插入，避免译文段落序号回退。
- Stage 34 完成公开文档收束、隐私审计和便携包更新。
- Stage 35–38 完成结果页与 UI 信息层级整理、页面导航、并发配置一致性及 AGPL-3.0 许可整合。
- Stage 39–42 完成结果页、监控与项目任务导航，原译对照页整章连续阅读与一次性原文定位，全局顶栏稳定三栏布局，问题高亮与段落选择事件隔离，以及 SQLite 线程本地连接可靠性改造。
- `v0.1.0-beta.1`、`v0.1.0-beta.2`、`v0.1.0-beta.3` 已发布；当前测试发行版为 `v0.1.0-beta.4`（Pre-release）。
- 当前状态仍有若干事项需要进一步验证。

**当前已知限制与待办事项：**
- Prompt `translation_audit.chapter_audit` 1.3.0 已注册为新任务默认版本，但尚未完成真实 Provider 的全量验证。
- 政治与地缘词表并非完整知识库，未收录的实体和概念不保证能够识别。
- 全书扫描和跨段落模式均为辅助检查，需要人工复核。
- 目前主要审校 Spine 中的线性 XHTML，非线性条目会记录但跳过。
- 不会自动追踪 Spine 外部的脚注和尾注文档，相关链接会标记为未解析。
- 章节边界依赖导航结构及启发式规则。
- 默认采用严格 XML 解析，异常 HTML 恢复需要单独启用。
- 不处理 CSS 隐藏语义、页面视觉布局及印刷分页。
- Python 包版本为 `0.1.0`，前端/API 运行时版本为 `0.2.0`，产品发行标签为 `v0.1.0-beta.4`；三者属于不同层级，暂不强行统一。
- Windows 便携版尚未进行代码签名，首次运行可能出现 SmartScreen 提示。
- 第三方依赖的许可证声明仍建议进行法律复核。
- 项目采用 GNU AGPL version 3.0 许可证（`AGPL-3.0-only`）。

## 测试

运行后端测试：

```powershell
.venv\Scripts\python.exe -m pytest -q
```

运行前端测试：

```powershell
cd apps\web

npm test

npm run build
```

测试结果会随开发阶段变化，请以当前代码对应的测试报告为准。

## 文档

项目核心技术文档：

| 文档 | 内容 |
|---|---|
| [系统架构](docs/ARCHITECTURE.md) | 项目结构与组件关系 |
| [数据格式](docs/DATA_FORMAT.md) | 核心数据结构 |
| [EPUB 解析与安全](docs/EPUB_PARSING.md) | EPUB 读取和安全处理 |
| [文本对齐](docs/ALIGNMENT.md) | 章节与段落对齐 |
| [Agent 集成](docs/AGENT_INTEGRATION.md) | AI 审校任务与集成方式 |
| [结果验证](docs/VALIDATION.md) | 结构、证据和覆盖率验证 |
| [发布与隐私](docs/PUBLICATION_AND_PRIVACY.md) | 发布边界和隐私说明 |
| [文档结构](docs/DOCUMENTATION_STRUCTURE.md) | 文档组织方式 |

## 许可证

**本项目采用 GNU Affero General Public License version 3.0（`AGPL-3.0-only`）。**

完整许可证正文见仓库根目录的 [`LICENSE`](LICENSE)。

Copyright (c) 2026 Translation Audit Framework contributors

AGPL-3.0 允许使用、修改和分发本软件；若将修改后的程序作为网络服务提供给用户，需要按许可证要求向这些用户提供对应的完整源代码。分发本软件或其修改版本时，请保留许可证与版权声明，并遵守许可证的源代码提供要求。

第三方依赖分别适用其各自的许可证，详见依赖元数据及便携包中的第三方许可证声明。

---

**GitHub:** [VANsMAN-BBS/Render-VERITAS](https://github.com/VANsMAN-BBS/Render-VERITAS)

**Releases:** [下载发行版本](https://github.com/VANsMAN-BBS/Render-VERITAS/releases)
