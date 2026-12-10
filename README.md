# Translation Audit（译文审校）

## 项目定位

Translation Audit 是一个本地运行的中英双语译文审校工具。它把英文原文与中文译文
按章节和段落对齐，生成结构化的审校任务，校验证据和覆盖范围，并输出可追溯的问题
报告。

项目同时提供两层能力：

- 确定性预处理与校验：EPUB/TXT 导入、提取、章节与段落对齐、任务打包、Schema
  与证据校验、恢复与报告。
- 本地 Web 应用：FastAPI 后端与 React 前端，默认只监听 `127.0.0.1`。

## 解决的问题

机器翻译或人工译文常出现漏译、误译、语义弱化、主体/责任变化、地名或政治概念被
替换等问题。仅靠通读很难稳定定位，也难以保留原文证据。本项目把这些检查拆成可
复核的任务，要求每条问题都带有原文证据、译文证据和影响说明。

## 主要功能

- 读取 EPUB 2/EPUB 3 与 TXT，原文文件只读，不自动改写。
- 章节匹配与段落对齐，支持一对一、一对多、多对一和未匹配项。
- 规则对齐：本地确定性匹配，不调用 AI Provider。
- AI 辅助审校：使用用户自行配置的 Provider 对章节任务进行审校。
- 证据校验：原文引用、译文引用、对齐组、覆盖范围、原文位置与哈希校验。
- Impact Dimensions 与 Severity 校准：模型原始等级、校准等级和置信度分开保存。
- 政治与地缘语义检查：政治概念、地缘实体、政治主体、历史与立场偏移，均要求证据。
- 跨段落模式：重复实体替换、概念泛化等以独立关联记录呈现，不替代单条问题。
- 恢复与复核：截断恢复、局部恢复、人工复核、报告导出。
- 本地 Web UI：项目、提取、对齐、审校运行、结果、恢复复核和 Provider 设置。

## 工作流程

```text
导入原文/译文
  -> 提取（章节、段落、位置、哈希）
  -> 对齐（规则对齐；可选 AI 辅助与人工修正）
  -> 生成审校任务
  -> AI 审校（使用用户配置的 Provider）
  -> 证据与覆盖校验、Impact/Severity 校准
  -> 人工复核
  -> 报告与导出
```

## 安装与运行

### 开发环境

要求：Windows（推荐）、Python 3.10+；前端开发需要 Node.js 18+。

```powershell
cd Translation_Audit
uv venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"

cd apps\web
npm install
```

启动开发模式：

```powershell
start-translation-audit.bat
```

启动生产模式（使用前端生产构建）：

```powershell
start-translation-audit-production.bat
```

默认地址：

- API：`http://127.0.0.1:8010`
- 开发前端：`http://127.0.0.1:5173`

### Windows 便携版

从 GitHub Releases 下载 Windows x64 便携包：

`https://github.com/VANsMAN-BBS/Render-VERITAS/releases`

当前测试版本为 `v0.1.0-beta.2`。解压后双击：

```text
Start TranslationAudit.cmd
```

便携版自带 Python 运行时和前端构建产物，不需要安装 Python、Node.js、npm 或 Git。
应用默认只监听 `127.0.0.1:8010`。

## 本地数据目录

用户数据保存在仓库之外：

```text
%LOCALAPPDATA%\TranslationAudit
```

包括项目数据库、导入记录、提取与对齐结果、人工修正、运行记录、日志、Provider
配置和本地凭据。重新解压或替换便携包不会主动删除该目录。

## AI Provider 与数据传输

- 项目不内置 AI Provider，也不包含任何 API Key。
- 用户在本地 UI 中配置 Provider、模型和 API Key。
- 执行 AI 审校时，相关章节/段落文本会发送给用户选择的 Provider。
- 规则对齐、提取、校验和报告生成在本地完成，不调用 Provider。
- Provider 凭据保存在本地数据目录，不写入公开仓库。

## 隐私边界

公开仓库包含：源代码、测试、Schema、Prompt 模板、非敏感配置模板、脱敏文档和
依赖清单。

本地私有数据包括：用户数据库、导入的 EPUB/TXT、提取与对齐结果、历史运行与审校
结果、Provider 凭据、日志和真实报告。这些内容不进入公开仓库，也不进入便携发行包。

`.gitignore` 排除了 `artifacts/`、`local_archive/`、`workspace/`、`.userdata/`、
数据库、日志、真实运行数据和历史阶段工作目录。

## 安全设计

- API 默认只绑定 `127.0.0.1`，拒绝非回环监听地址。
- 浏览器请求经过本地 Origin 校验和 CSRF 校验。
- EPUB 以只读方式打开，不自动修改原始文件。
- ZIP/XML 解析禁止网络访问、DTD 加载和实体扩展。
- 写文件使用临时文件和原子替换。
- 便携版退出时自动终止后端进程。
- 公开仓库不包含用户数据库、书籍文件、Provider 请求记录或 API Key。

## 当前项目状态

- 仓库：`https://github.com/VANsMAN-BBS/Render-VERITAS`（Public）。
- 默认分支：`main`。
- 当前测试发行版：`v0.1.0-beta.2`（Pre-release，非稳定版）。
- Stage 33 已修复规则对齐中的段落分组排序缺陷：未匹配的 target-only 组会按译文
  位置插入，避免译文段落序号回退。
- 该修复已纳入本版本源码和便携包；真实用户项目仍需在修复后的应用中重新执行
  规则对齐后才能确认实际效果。

### 版本说明

- Python 包版本：`0.1.0`（打包元数据）。
- 前端/API 运行时版本：`0.2.0`。
- 产品发行标签：`v0.1.0-beta.2`。

以上字段属于不同层级，暂不强行统一为同一数字；发行说明以产品标签为准。

## 已知限制

- Prompt `1.3.0` 尚未完成真实 Provider 的全量验证。
- 真实用户项目尚未完成修复后的重跑验证。
- Windows 便携版未进行代码签名，SmartScreen 可能提示。
- 项目 License 尚未最终确认（`LICENSE_CONFIRMATION_REQUIRED`）。
- 第三方许可证声明仍建议进行法律复核。
- 源码中存在 5 处可选恢复/异常范围功能的项目 ID 默认值；它们不是项目数据。
- 测试中有 49 个合成 fixture；不包含真实用户书籍或真实项目数据。
- 政治/地缘与全书扫描结果是候选发现，不是已确认的翻译错误。
- AI 审校结果是辅助证据，不等同于人工最终结论。

## 测试

后端：

```powershell
.venv\Scripts\python.exe -m pytest -q
```

前端：

```powershell
cd apps\web
npm test
npm run build
```

当前基线（`v0.1.0-beta.2`）：

- Backend：470 passed，2 skipped（缺少可选 Moon 项目 fixture）。
- Frontend：39 passed。
- TypeScript：通过。
- Production build：通过。
- Stage 33 排序专项：4 passed。
- 对齐定向测试：47 passed，1 skipped。
- 全书规则对齐探针：30/30 章节组有效。
- 独立便携版冒烟测试：通过。
- 便携版合成规则对齐 E2E：通过（含重启持久化与重复执行幂等性）。

## 技术文档

- [架构](docs/ARCHITECTURE.md)
- [数据格式](docs/DATA_FORMAT.md)
- [EPUB 解析与安全](docs/EPUB_PARSING.md)
- [对齐](docs/ALIGNMENT.md)
- [Agent 集成](docs/AGENT_INTEGRATION.md)
- [校验](docs/VALIDATION.md)
- [演示](docs/DEMO.md)
- [工程验收](docs/ENGINEERING_ACCEPTANCE.md)
- [公开发布与隐私边界](docs/PUBLICATION_AND_PRIVACY.md)
- [文档结构](docs/DOCUMENTATION_STRUCTURE.md)

## License

当前状态：`LICENSE_CONFIRMATION_REQUIRED`。

仓库为 Public 仅表示可公开查看，不代表已授予 MIT、Apache、GPL 或其他开源许可证。
仓库中的 `LICENSE` 文件为既有文件，其版权归属与授权方式仍需权利人确认；本阶段未新增、
修改或确认任何许可证，也不将本项目描述为已获得开源授权。
