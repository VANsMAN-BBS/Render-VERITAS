export type UiLanguage = "zh-CN" | "en-US";

type LabelPair = readonly [zh: string, en: string];

const STATUS_LABELS: Record<string, LabelPair> = {
  CREATED: ["已创建", "Created"],
  QUEUED: ["排队中", "Queued"],
  PENDING: ["等待中", "Pending"],
  RUNNING: ["运行中", "Running"],
  PROCESSING: ["处理中", "Processing"],
  IMPORTING: ["导入中", "Importing"],
  EXTRACTING: ["提取中", "Extracting"],
  ALIGNING: ["对齐中", "Aligning"],
  IDLE: ["空闲", "Idle"],
  ALIGNED: ["已对齐", "Aligned"],
  NOT_ALIGNED: ["未对齐", "Not aligned"],
  NOT_RUN: ["未运行", "Not run"],
  NOT_REQUIRED: ["无需处理", "Not required"],
  NOT_BUILT: ["未构建", "Not built"],
  MISSING: ["缺失", "Missing"],
  UNKNOWN: ["未知", "Unknown"],
  OK: ["正常", "OK"],
  CANCEL_REQUESTED: ["取消请求中", "Cancel requested"],
  INTERRUPTED: ["已中断", "Interrupted"],
  COMPLETED: ["已完成", "Completed"],
  COMPLETED_WITH_ERRORS: ["已完成（含错误）", "Completed with errors"],
  PARTIALLY_COMPLETED: ["部分完成", "Partially completed"],
  SUCCEEDED: ["已完成", "Succeeded"],
  RETRYING: ["等待重试", "Waiting to retry"],
  INVALIDATED: ["已失效（已重新拆分）", "Invalidated (split)"],
  SUPERSEDED: ["已被新任务替代", "Superseded"],
  FAILED: ["失败", "Failed"],
  CANCELLED: ["已取消", "Cancelled"],
  STALE: ["已过期", "Stale"],
  NEW: ["新建", "New"],
  REVIEWED: ["已复核", "Reviewed"],
  NEEDS_REVIEW: ["待复核", "Needs review"],
  CONFLICTED: ["有冲突", "Conflicted"],
  VERIFIED: ["已验证", "Verified"],
  ACTIVE: ["生效", "Active"],
  INACTIVE: ["未生效", "Inactive"],
  IN_PROGRESS: ["进行中", "In progress"],
  NEEDS_REPLAN: ["需要重新规划", "Needs replan"],
  EXTRACTED: ["已提取", "Extracted"],
  IMPORTED: ["已导入", "Imported"],
  READY: ["已就绪", "Ready"],
  DRAFT: ["草稿", "Draft"],
  VALIDATED: ["已验证", "Validated"],
  VALID: ["有效", "Valid"],
  INVALID: ["无效", "Invalid"],
  APPROVED: ["已批准", "Approved"],
  APPLIED: ["已应用", "Applied"],
  UNDONE: ["已撤销", "Undone"],
  REJECTED: ["已拒绝", "Rejected"],
  OPEN: ["待处理", "Open"],
  RESOLVED: ["已解决", "Resolved"],
  DEFERRED: ["已暂缓", "Deferred"],
  DISMISSED: ["已忽略", "Dismissed"],
  CONFIRMED: ["已确认", "Confirmed"],
  SUGGESTION_AVAILABLE: ["有可用建议", "Suggestion available"],
  HIGH: ["高置信", "High"],
  MEDIUM: ["中置信", "Medium"],
  LOW: ["低置信", "Low"],
  ORIGINAL: ["原始", "Original"],
  RETRY: ["重试", "Retry"],
  REPAIR: ["修复", "Repair"],
  UNRESOLVED: ["待确认", "Unresolved"],
  UNMATCHED_SOURCE: ["未匹配原文", "Unmatched source"],
  UNMATCHED_TARGET: ["未匹配译文", "Unmatched target"],
  ONE_TO_ONE: ["一对一", "One-to-one"],
  ONE_TO_MANY: ["一对多", "One-to-many"],
  MANY_TO_ONE: ["多对一", "Many-to-one"],
  MANY_TO_MANY: ["多对多", "Many-to-many"],
  RULE: ["规则", "Rule"],
  MANUAL: ["人工", "Manual"],
  AI: ["AI", "AI"],
  AI_ACCEPTED: ["AI 已接受", "AI accepted"],
  INFO: ["信息", "Info"],
  WARN: ["警告", "Warning"],
  WARNING: ["警告", "Warning"],
  ERROR: ["错误", "Error"],
  DEBUG: ["调试", "Debug"],
};

const EVENT_LABELS: Record<string, LabelPair> = {
  RUN_CREATED: ["Run 已创建", "Run created"],
  RUN_STARTED: ["Run 已启动", "Run started"],
  RUN_RESUMED: ["Run 已恢复", "Run resumed"],
  RUN_CANCELLED: ["Run 已取消", "Run cancelled"],
  RUN_INTERRUPTED: ["Run 已中断", "Run interrupted"],
  RUN_FINISHED: ["Run 已结束", "Run finished"],
  RUN_FAILED: ["Run 失败", "Run failed"],
  TASK_QUEUED: ["任务已排队", "Task queued"],
  TASK_CLAIMED: ["任务已被领取", "Task claimed"],
  TASK_STARTED: ["任务开始执行", "Task started"],
  TASK_COMPLETED: ["任务已完成", "Task completed"],
  TASK_FAILED: ["任务执行失败", "Task failed"],
  TASK_RETRYING: ["任务重试中", "Task retrying"],
  TASK_CANCELLED: ["任务已取消", "Task cancelled"],
  TASK_VALIDATION_FAILED: ["任务校验失败", "Task validation failed"],
  TASK_SPLIT_FOR_RECOVERY: ["任务已拆分以便恢复", "Task split for recovery"],
  TASK_ISSUE_DUPLICATE_SKIPPED: ["已跳过重复问题证据", "Duplicate issue evidence skipped"],
  TASK_RECOVERY_COVERAGE_FAILED: ["恢复覆盖不完整，已拒绝拆分", "Recovery coverage incomplete; split refused"],
  REQUEST_PREPARING: ["正在准备请求", "Preparing request"],
  REQUEST_SENT: ["已发送请求", "Request sent"],
  RESPONSE_FIRST_TOKEN: ["收到首个响应片段", "First response token received"],
  RESPONSE_DELTA: ["流式响应片段", "Streaming response delta"],
  RESPONSE_COMPLETED: ["响应接收完成", "Response completed"],
  RESPONSE_FAILED: ["响应接收失败", "Response failed"],
  PARSE_STARTED: ["开始解析 JSON", "Parsing JSON"],
  PARSE_COMPLETED: ["JSON 解析完成", "JSON parsed"],
  VALIDATION_STARTED: ["开始 Schema 校验", "Schema validation started"],
  VALIDATION_COMPLETED: ["Schema 校验完成", "Schema validation completed"],
  SEMANTIC_CHECK_STARTED: ["开始语义与证据校验", "Semantic/evidence checks started"],
  SEMANTIC_CHECK_COMPLETED: ["语义与证据校验完成", "Semantic/evidence checks completed"],
  REPAIR_STARTED: ["开始修复响应", "Response repair started"],
  REPAIR_COMPLETED: ["响应修复完成", "Response repair completed"],
  PERSISTENCE_STARTED: ["开始保存结果", "Persisting results"],
  PERSISTENCE_COMPLETED: ["结果保存完成", "Results persisted"],
  OUTPUT_TRUNCATED: ["输出被截断，任务已进入拆分流程", "Output truncated; task sent to split recovery"],
  OUTPUT_TRUNCATED_SALVAGED: ["输出截断，历史版本曾尝试保留有效结果", "Truncated output (legacy salvage event)"],
};

const EVENT_DESCRIPTIONS: Record<string, LabelPair> = {
  RUN_CREATED: ["已创建本次审校任务。", "The audit run was created."],
  RUN_STARTED: ["本地工作线程已开始处理任务。", "The local worker started processing."],
  RUN_RESUMED: ["已从检查点恢复运行。", "The run resumed from its checkpoint."],
  RUN_CANCELLED: ["用户取消了本次运行。", "The run was cancelled by the user."],
  RUN_INTERRUPTED: ["检测到进程重启，未完成任务已重置。", "Process restart detected; incomplete tasks were reset."],
  RUN_FINISHED: ["本次运行已结束。", "The run finished."],
  RUN_FAILED: ["本次运行因错误终止。", "The run stopped because of an error."],
  TASK_QUEUED: ["任务已进入执行队列。", "The task entered the execution queue."],
  TASK_CLAIMED: ["工作线程已领取该任务。", "A worker claimed the task."],
  TASK_STARTED: ["任务开始调用模型并生成结果。", "The task started calling the model."],
  TASK_COMPLETED: ["任务结果已通过校验并保存。", "The validated task result was stored."],
  TASK_FAILED: ["任务执行失败，详情见任务错误信息。", "The task failed; see the task error details."],
  TASK_RETRYING: ["任务即将重试。", "The task is being retried."],
  TASK_CANCELLED: ["任务已取消。", "The task was cancelled."],
  TASK_VALIDATION_FAILED: ["任务结果未通过校验。", "The task result failed validation."],
  TASK_SPLIT_FOR_RECOVERY: ["输出截断后，任务被拆分为更小的完整分组。", "The task was split into smaller complete groups after truncation."],
  TASK_ISSUE_DUPLICATE_SKIPPED: ["恢复合并时跳过了重复的问题证据。", "Duplicate issue evidence was skipped during recovery merge."],
  TASK_RECOVERY_COVERAGE_FAILED: ["子窗口未覆盖完整原文，已拒绝拆分。", "The split was refused because child windows did not cover the full source."],
  REQUEST_PREPARING: ["正在准备发送给 Provider 的请求。", "Preparing the provider request."],
  REQUEST_SENT: ["请求已发送，等待模型响应。", "The request was sent; waiting for the model."],
  RESPONSE_FIRST_TOKEN: ["已收到模型的第一个流式片段。", "The first streaming token arrived."],
  RESPONSE_DELTA: ["模型正在流式返回内容，尚未完成校验。", "The model is streaming content that has not been validated yet."],
  RESPONSE_COMPLETED: ["模型响应已完整接收。", "The model response was fully received."],
  RESPONSE_FAILED: ["模型响应失败。", "The model response failed."],
  PARSE_STARTED: ["正在解析模型返回的 JSON。", "Parsing the model JSON response."],
  PARSE_COMPLETED: ["JSON 解析结束。", "JSON parsing finished."],
  VALIDATION_STARTED: ["正在校验响应结构。", "Validating the response schema."],
  VALIDATION_COMPLETED: ["响应结构校验结束。", "Schema validation finished."],
  SEMANTIC_CHECK_STARTED: ["正在检查语义、证据与覆盖范围。", "Checking semantics, evidence and coverage."],
  SEMANTIC_CHECK_COMPLETED: ["语义与证据校验结束。", "Semantic and evidence checks finished."],
  REPAIR_STARTED: ["正在尝试修复不合格的响应。", "Attempting to repair the invalid response."],
  REPAIR_COMPLETED: ["响应修复流程结束。", "The response repair step finished."],
  PERSISTENCE_STARTED: ["正在写入已验证的结果。", "Writing the validated results."],
  PERSISTENCE_COMPLETED: ["结果已写入本地存储。", "Results were written to local storage."],
  OUTPUT_TRUNCATED: ["模型输出达到 Token 上限被截断，未写入正式结果，任务进入拆分恢复流程。", "The model output reached the output limit and was truncated. It was not stored as a formal result; the task entered split recovery."],
  OUTPUT_TRUNCATED_SALVAGED: ["历史版本曾保留截断响应中的完整对象；当前版本不再将截断输出作为正式结果。", "Historical runs may have salvaged complete objects from truncated output; truncated output is no longer stored as a formal result."],
};

function pairLabel(
  mapping: Record<string, LabelPair>,
  value: string | null | undefined,
  language: UiLanguage,
): string | null {
  if (!value) return null;
  const entry = mapping[value.toUpperCase()];
  if (!entry) return null;
  return language === "zh-CN" ? entry[0] : entry[1];
}

export function statusLabel(value: string | null | undefined, language: UiLanguage): string {
  return pairLabel(STATUS_LABELS, value, language) ?? value ?? "—";
}

export function eventTypeLabel(value: string | null | undefined, language: UiLanguage): string {
  return pairLabel(EVENT_LABELS, value, language) ?? value ?? "—";
}

export function eventDescription(value: string | null | undefined, language: UiLanguage): string | null {
  return pairLabel(EVENT_DESCRIPTIONS, value, language);
}

export function relationTypeLabel(value: string | null | undefined, language: UiLanguage): string {
  return pairLabel(STATUS_LABELS, value, language) ?? value ?? "—";
}

export function originLabel(value: string | null | undefined, language: UiLanguage): string {
  return pairLabel(STATUS_LABELS, value, language) ?? value ?? "—";
}

const STRUCTURE_LABELS: Record<string, LabelPair> = {
  FRONT_MATTER: ["前置内容", "Front matter"],
  BODY_TEXT: ["正文", "Body text"],
  BACK_MATTER: ["后置内容", "Back matter"],
  APPENDIX: ["附录", "Appendix"],
  CHAPTER: ["章节", "Chapter"],
  NON_FORMAL: ["非正式章节", "Non-formal"],
  TABLE: ["表格", "Table"],
  LIST: ["列表", "List"],
  POETRY: ["诗歌", "Poetry"],
  BLOCKQUOTE: ["引用", "Blockquote"],
  FOOTNOTE: ["脚注", "Footnote"],
  ENDNOTE: ["尾注", "Endnote"],
  IMAGE_CAPTION: ["图片说明", "Image caption"],
  DECORATIVE: ["装饰内容", "Decorative"],
  HEADER_FOOTER: ["页眉页脚", "Header/footer"],
  UNCLASSIFIED_CONTENT: ["未分类内容", "Unclassified content"],
};

const NODE_TYPE_LABELS: Record<string, LabelPair> = {
  BODY_PARAGRAPH: ["正文段落", "Body paragraph"],
  CHAPTER_TITLE: ["章节标题", "Chapter title"],
  SECTION_HEADING: ["小节标题", "Section heading"],
  LIST_ITEM: ["列表项", "List item"],
  BLOCKQUOTE: ["引用", "Blockquote"],
  FOOTNOTE: ["脚注", "Footnote"],
  ENDNOTE: ["尾注", "Endnote"],
  IMAGE_CAPTION: ["图片说明", "Image caption"],
  TABLE: ["表格", "Table"],
  POETRY: ["诗歌", "Poetry"],
  HEADER_FOOTER: ["页眉页脚", "Header/footer"],
};

const RISK_FLAG_LABELS: Record<string, LabelPair> = {
  POLITICAL_CONCEPT_OMISSION: ["政治概念省略", "Political concept omission"],
  POLITICAL_CONCEPT_SUBSTITUTION: ["政治概念替换", "Political concept substitution"],
  POLITICAL_CONCEPT_GENERALIZATION: ["政治概念泛化", "Political concept generalization"],
  POLITICAL_CONCEPT_DISTORTION: ["政治概念扭曲", "Political concept distortion"],
  GEOPOLITICAL_ENTITY_OMISSION: ["地缘实体省略", "Geopolitical entity omission"],
  GEOPOLITICAL_ENTITY_SUBSTITUTION: ["地缘实体替换", "Geopolitical entity substitution"],
  GEOPOLITICAL_ENTITY_ADDITION: ["地缘实体增补", "Geopolitical entity addition"],
  GEOPOLITICAL_ENTITY_IDENTITY_MISMATCH: ["地缘实体身份不符", "Geopolitical entity identity mismatch"],
  GEOPOLITICAL_ENTITY_RELATIONSHIP_DISTORTION: ["地缘实体关系扭曲", "Geopolitical entity relationship distortion"],
  POLITICAL_ACTOR_OMISSION: ["政治主体省略", "Political actor omission"],
  POLITICAL_ACTOR_SUBSTITUTION: ["政治主体替换", "Political actor substitution"],
  POLITICAL_ACTOR_IDENTITY_DISTORTION: ["政治主体身份扭曲", "Political actor identity distortion"],
  POLITICAL_AGENCY_DISTORTION: ["政治施动性扭曲", "Political agency distortion"],
  POLITICAL_RELATIONSHIP_DISTORTION: ["政治关系扭曲", "Political relationship distortion"],
  SOVEREIGNTY_OR_TERRITORIAL_DISTORTION: ["主权或领土表述扭曲", "Sovereignty/territorial distortion"],
  DIPLOMATIC_RELATIONSHIP_DISTORTION: ["外交关系扭曲", "Diplomatic relationship distortion"],
  POLITICAL_RESPONSIBILITY_SHIFT: ["政治责任转移", "Political responsibility shift"],
  IDEOLOGICAL_POSITION_SHIFT: ["意识形态立场偏移", "Ideological position shift"],
  POLITICAL_VIEWPOINT_WEAKENING: ["政治观点弱化", "Political viewpoint weakening"],
  POLITICAL_VIEWPOINT_STRENGTHENING: ["政治观点强化", "Political viewpoint strengthening"],
  HISTORICAL_EVENT_DISTORTION: ["历史事件扭曲", "Historical event distortion"],
  HISTORICAL_CONTEXT_OMISSION: ["历史背景省略", "Historical context omission"],
  HISTORICAL_FACT_SUBSTITUTION: ["历史事实替换", "Historical fact substitution"],
  ACTION_SUBJECT_CHANGED: ["动作主体变更", "Action subject changed"],
  ACTOR_OMISSION: ["行为主体省略", "Actor omission"],
  HISTORICAL_REFRAMING: ["历史重构", "Historical reframing"],
  HISTORICALLY_SALIENT_CONTENT_LOSS: ["历史关键内容丢失", "Historically salient content loss"],
  IDEOLOGICAL_VIEWPOINT_SHIFT: ["意识形态或观点偏移", "Ideological viewpoint shift"],
  NEGATION_REVERSED: ["否定反转", "Negation reversed"],
  POLITICALLY_SALIENT_CONTENT_LOSS: ["政治关键内容丢失", "Politically salient content loss"],
  RESPONSIBILITY_HIDDEN: ["责任主体隐去", "Responsibility hidden"],
  VIEWPOINT_REVERSAL_OR_SHIFT: ["观点反转或偏移", "Viewpoint reversal or shift"],
  TEXT_INTERVENTION_CANDIDATE: ["可能涉及文本干预", "Possible text intervention"],
};

export function structureTypeLabel(value: string | null | undefined, language: UiLanguage): string {
  return pairLabel(STRUCTURE_LABELS, value, language) ?? value ?? "—";
}

export function nodeTypeLabel(value: string | null | undefined, language: UiLanguage): string {
  return pairLabel(NODE_TYPE_LABELS, value, language) ?? value ?? "—";
}

export function riskFlagLabel(value: string | null | undefined, language: UiLanguage): string {
  return pairLabel(RISK_FLAG_LABELS, value, language) ?? value ?? "—";
}

const ANOMALY_TYPE_LABELS: Record<string, LabelPair> = {
  UNCOVERED_BODY_PARAGRAPH: ["正文段落未覆盖", "Uncovered body paragraph"],
  CONSECUTIVE_UNCOVERED_PARAGRAPHS: ["连续正文段落未覆盖", "Consecutive uncovered paragraphs"],
  LOCAL_ORDER_INVERSION: ["局部顺序反转", "Local order inversion"],
  ORDER_JUMP: ["顺序跳跃", "Order jump"],
  CASCADE_SUSPICION: ["级联疑点", "Cascade suspicion"],
  CONTEXT_DISCONTINUITY: ["上下文不连续", "Context discontinuity"],
  ABNORMAL_GROUPING: ["异常分组", "Abnormal grouping"],
  LOW_CONFIDENCE_RELATION: ["低置信关系", "Low-confidence relation"],
  EXPECTED_UNRESOLVED: ["预期未决", "Expected unresolved"],
  HARD_DUPLICATE_OWNERSHIP: ["重复归属", "Duplicate ownership"],
  HARD_CROSS_CHAPTER: ["跨章节引用", "Cross-chapter reference"],
  HARD_EMPTY_RELATION: ["空关系", "Empty relation"],
  HARD_UNKNOWN_PARAGRAPH: ["未知段落", "Unknown paragraph"],
  HARD_CHAPTER_MAPPING_MISMATCH: ["章节映射不一致", "Chapter mapping mismatch"],
  HARD_STATUS_CARDINALITY_MISMATCH: ["状态与单侧内容不一致", "Status/cardinality mismatch"],
  HARD_PROVENANCE_MISMATCH: ["来源版本不一致", "Provenance mismatch"],
};

const ANOMALY_CLASSIFICATION_LABELS: Record<string, LabelPair> = {
  HARD_INTEGRITY_ERROR: ["硬性完整性问题", "Hard integrity error"],
  STRUCTURAL_SUSPICION: ["结构性疑点", "Structural suspicion"],
  LOW_CONFIDENCE: ["低置信度", "Low confidence"],
  EXPECTED_UNRESOLVED: ["预期未决", "Expected unresolved"],
};

const CHANGE_TYPE_LABELS: Record<string, LabelPair> = {
  KEEP_CURRENT: ["保留当前关系", "Keep current"],
  REPLACE_RELATION: ["替换关系", "Replace relation"],
  SPLIT_RELATION: ["拆分关系", "Split relation"],
  MERGE_RELATIONS: ["合并关系", "Merge relations"],
  MARK_UNRESOLVED: ["标记待确认", "Mark pending"],
  SHIFT_ALIGNMENT: ["移动对齐", "Shift alignment"],
  INSUFFICIENT_EVIDENCE: ["证据不足", "Insufficient evidence"],
};

export function anomalyTypeLabel(value: string | null | undefined, language: UiLanguage): string {
  return pairLabel(ANOMALY_TYPE_LABELS, value, language) ?? value ?? "—";
}

export function anomalyClassificationLabel(value: string | null | undefined, language: UiLanguage): string {
  return pairLabel(ANOMALY_CLASSIFICATION_LABELS, value, language) ?? value ?? "—";
}

export function changeTypeLabel(value: string | null | undefined, language: UiLanguage): string {
  return pairLabel(CHANGE_TYPE_LABELS, value, language) ?? value ?? "—";
}
