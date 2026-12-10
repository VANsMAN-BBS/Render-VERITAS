# 工程验收报告

项目：Translation Audit Framework — EPUB 双语翻译审校预处理与任务管理框架  
验收日期：2026-12-06  
范围：本次仅交付 Python 基础设施，不交付最终审校提示词、模型 API 或 Agent 调度。

## 1. 验收结论

MVP 基础设施已完成，闭环可运行：

```text
导入两本 EPUB
  -> 解析与章节/段落匹配
  -> 生成单章节 Agent 任务包
  -> 外部 Agent 写回 JSON
  -> Python 验证 Schema、双侧证据、段落覆盖率、原始 EPUB 定位
  -> 4-5 星问题独立复核
  -> 生成章节与全书 Markdown/JSON 报告
```

最终自动化测试结果：

```text
44 passed, 1 warning in 5.87s
```

警告仅来自测试中用 `zipfile` 故意制造重复 ZIP 路径时 Python 标准库发出的告警；
项目自身随后正确拒绝了该恶意归档。

完整流程演示结果：

```text
book: BOOK_0067BA76_5BB47BF9
chapter groups: 2
CH001: NEEDS_REVIEW（4 星问题复核 PENDING）
CH002: VERIFIED
复核导入后 CH001: VERIFIED
book completion: COMPLETE
```

演示数据明确标记为 synthetic demo，不代表真实翻译审校结论。

## 2. 已完成模块

| 模块 | 状态 | 说明 |
|---|---|---|
| 项目骨架与配置 | 完成 | `pyproject.toml`、配置覆盖、版本文件、CLI |
| 数据模型 | 完成 | Book / Chapter / Paragraph / Alignment / Issue / Task |
| JSON Schema | 完成 | 6 个要求 Schema + 章节验证 Schema |
| EPUB ZIP 安全读取 | 完成 | 路径穿越、重复路径、压缩比、大小、实体攻击防护 |
| container/OPF/manifest/spine | 完成 | EPUB 2/3，命名空间无关解析 |
| EPUB3 Nav / EPUB2 NCX | 完成 | 层级导航、fragment、失败回退 |
| XHTML 提取 | 完成 | 块级节点、脚注、图片说明、表格、页眉页脚、未分类内容 |
| 原始定位 | 完成 | 路径、spine、绝对 XPath、文本模式、SHA-256 |
| 定位验证 | 完成 | 重新读取原 EPUB，禁止猜测替代位置 |
| 章节匹配 | 完成 | 1:1、1:N、N:1、未匹配、置信度、顺序保持 |
| 段落匹配 | 完成 | 1:1、拆分、合并、未匹配、低置信标记 |
| 任务包 | 完成 | 整章隔离、文件清单、Token/字节估算、受控分块 |
| 分块合并 | 完成 | 同 Schema 分块结果，Python 合并并整章验证 |
| 结果 Schema 验证 | 完成 | 字段、枚举、范围、ID、嵌套结构 |
| 双侧证据验证 | 完成 | 真实引用检查、ABSENT 缺失证据、对齐组一致性 |
| 覆盖率验证 | 完成 | 正文/特殊节点分开统计，例外清单 |
| 4-5 星复核 | 完成 | 独立任务、独立结果、Pending/Human 状态 |
| 状态管理 | 完成 | JSON + SQLite 内部索引、历史状态 |
| 断点恢复 | 完成 | 从任务包、结果、验证、复核文件恢复 |
| 章节报告 | 完成 | `audit.json`、`verification.json`、`report.md`、`status.json` |
| 全书报告 | 完成 | consolidated JSON/MD、critical、patterns、statistics |
| 测试 | 完成 | 44 个测试覆盖要求场景 |
| 模拟 EPUB 演示 | 完成 | 可重复脚本，实际跑通至 COMPLETE |

## 3. 未完成 / 明确不在本轮范围

以下项目**未实现**，不应被描述为已实现：

- 最终翻译审校 Agent 提示词；
- OpenAI / Anthropic / Google 等模型 API 集成；
- 自动 Agent 调度、队列或多 Agent 框架；
- GUI、在线服务、Web API；
- 自动翻译；
- 自动修改 EPUB 或写回建议译文；
- 复杂跨章节语义因果分析模型；
- 渲染型 EPUB 阅读器、CSS 布局与打印分页；
- 真实书籍的语义审校结果。

Python 只判断结构、证据、覆盖和定位，不判断自然语言翻译是否正确。

## 4. 测试通过情况

命令：

```bash
python -m pytest -q
```

结果：`44 passed`。

覆盖的验收场景：

| # | 要求场景 | 测试/实现 |
|---:|---|---|
| 1 | 正常一对一匹配 | `test_chapter_one_to_many_and_many_to_one`、CLI 全流程 |
| 2 | 英文一段拆成中文两段 | `test_paragraph_split_and_merge` |
| 3 | 英文两段合并成中文一段 | `test_paragraph_split_and_merge` |
| 4 | 原文段落缺失 | `test_source_paragraph_without_target_is_retained` |
| 5 | 译文存在额外段落 | `test_target_extra_paragraph_is_retained` |
| 6 | 章节拆分 | `test_chapter_one_to_many_and_many_to_one` |
| 7 | 章节合并 | 同上 |
| 8 | 脚注 | `test_node_classification_text_modes_and_footnotes` |
| 9 | 图片说明 | 同上 |
| 10 | 非正文内容 | 同上；`HEADER_FOOTER` 单独提取并默认排除审校覆盖 |
| 11 | 错误 XPath | `test_locator_detects_wrong_xpath` |
| 12 | 错误文本哈希 | `test_locator_detects_wrong_hash` |
| 13 | 非法 JSON | `test_schema_rejects_invalid_json` |
| 14 | 缺失/错误证据 | `test_evidence_quote_mismatch_fails` 等 |
| 15 | 4-5 星复核 | `test_high_severity_review_flow` |
| 16 | 任务中断和恢复 | `test_recovery_after_agent_result_and_validation` |

其他测试还覆盖：ZIP Slip、重复 ZIP 路径、XML 实体声明、同一 XHTML 多章节、
跨 XHTML 章节、稳定 ID、特殊内容独立统计、分块合并、报告完整性、CLI 全流程。

## 5. 已知问题与限制

1. 章节边界依赖导航层级启发式。复杂“部/卷/章”结构可能需要调整
   `epub.chapter_nav_depth`。
2. 仅审计 linear spine 中的 XHTML。非 linear 与非线性内容会记录后跳过，不会静默
   纳入正文。
3. spine 外的独立脚注 XHTML 文件不会自动跟随；脚注链接标记为 `UNRESOLVED`，不会
   猜测目标。
4. 严格 XML 解析是默认行为。畸形 HTML 恢复需要显式配置，并会产生警告。
5. 不执行 CSS 布局、隐藏内容计算或 JavaScript；`style="display:none"`、
   `hidden`、`aria-hidden` 的简单情况可识别。
6. 可选跨语言 Embedding 仅是协议接口，默认不依赖模型；无数字/专名锚点的普通短段
   落可能只能达到 LOW/MEDIUM，并标记需 Agent 复核。
7. 分块是超限异常路径；Agent 必须按 manifest 中的 chunk 路径逐个写回，全部到齐后
   Python 才合并。
8. SQLite 为单进程内部索引，不是多进程并发任务队列。JSON 文件仍是可移植数据源。
9. 报告中的 `systematic_patterns.md` 只做确定性计数聚合，不做语义因果推断。
10. 任务包 `input.json` 同时保留 raw/normalized 文本，体积会大于单一文本文件；
    这是为了证据校验与可追溯性。
11. 数据模型保留 `OUT_OF_ORDER` 状态，但自动章节匹配使用单调 DP，不会主动重排
    章节；确有章节顺序变化的书需要人工对齐/复核。

## 6. 当前不支持的 EPUB 特性

- DRM/加密 EPUB（加密 ZIP 条目会被拒绝）；
- 远程 OPF/正文资源（不会联网获取）；
- 非线性 spine 的完整审校；
- 外部脚注/尾注文档自动抓取；
- 固定版式 EPUB 的页面几何/CFI 定位；
- JavaScript 动态内容；
- 需要浏览器渲染才能确定的正文；
- 非 XHTML 正文格式（如仅 PDF/图片内容）；
- EPUB 1.x；
- 自动把建议译文写回 EPUB。

## 7. 如何启动

### Windows

```powershell
cd Translation_Audit
uv venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
.\.venv\Scripts\taudit.exe init
```

### Linux/macOS

```bash
cd Translation_Audit
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
taudit init
```

### 基本流程

```bash
taudit import --source source.epub --target translation.epub
taudit extract
taudit align
taudit chapters
taudit package --all
```

## 8. 如何向 Agent 分发任务

每个匹配章节组对应：

```text
workspace/books/BOOK_.../chapters/CH001/
```

将该目录交给任意可读写文件的 Agent。Agent 必须：

1. 只读取本任务目录；
2. 阅读 `task_manifest.json` 中的 schema 和输出路径；
3. 按 `schemas/audit_result.schema.json` 写 `agent_result.json`；
4. 不修改原始 EPUB、抽取 JSON、alignment 或其他章节；
5. 对整句漏译使用 `ABSENT` target evidence，不虚构译文。

框架不提供最终审校提示词，也不绑定任何 Agent 平台。

## 9. 如何导入 Agent 结果

```bash
taudit ingest --chapter CH001 --file /path/to/agent_result.json
taudit validate --chapter CH001
```

替换已有结果必须显式加 `--force`，避免误覆盖。

分块任务：

```bash
taudit ingest --chapter CH001 --chunk CH001_C001 --file /path/to/chunk_result.json
```

全部 chunk 到齐后自动生成整章 `agent_result.json`，随后执行整章验证。

## 10. 如何处理 4-5 星复核

```bash
taudit verify --chapter CH001
```

生成：

```text
verification/CH001/tasks/TASK_REV_....json
verification/CH001/results/...
verification/CH001/index.json
```

复核 Agent 按 `schemas/verification.schema.json` 写结果后：

```bash
taudit ingest-review --chapter CH001 --file /path/to/review.json
taudit validate --chapter CH001
```

复核结果单独保存，不覆盖初审。未完成或 `NEEDS_HUMAN_REVIEW` 时章节不会变成
`VERIFIED`。

## 11. 如何生成报告

```bash
taudit report --chapter CH001
taudit report --all
```

输出包括：

```text
chapters/CH001/audit.json
chapters/CH001/verification.json
chapters/CH001/report.md
chapters/CH001/status.json
reports/consolidated_report.json
reports/consolidated_report.md
reports/critical_issues.md
reports/systematic_patterns.md
reports/statistics.json
```

全书 `COMPLETE` 仅在所有匹配章节组 `VERIFIED`、无未匹配章节、无待处理复核时为真；
否则明确标记 `INCOMPLETE`。

## 12. 如何恢复中断任务

```bash
taudit recover
taudit progress
```

恢复逻辑从以下文件重建状态：

- `task_manifest.json`
- `agent_result.json`
- `verification.json`
- `report.md`
- `verification/CHxxx/results/*.json`

不会因为重新运行而自动覆盖已完成的 Agent 结果。重新打包如内容变化会保留旧结果并
标记 `NEEDS_REVIEW`。

## 13. 运行测试和演示

```bash
python -m pytest -q
python scripts/run_demo.py --force
```

测试结果见第 4 节。演示工作区位于 `workspace/demo_run`。
