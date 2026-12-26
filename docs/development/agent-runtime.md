---
title: 🤖 Agent 运行时与场景协议
order: 8
---

# 🤖 Agent 运行时与场景协议

LLM 匹配增强基于通用 Agent 运行时（`app/services/agent/`）：通用层负责循环编排、崩溃恢复、观测与预算，业务差异以「场景」接入。本文同时涵盖支撑该生态的 **LLM 流式层**、**追番总结（Summary）** 与 **记忆层（Memory）**，以及 `agent_runs` / `agent_steps` 会话持久化模型。

## 分层与模块地图

| 层 | 模块 | 职责 |
| --- | --- | --- |
| 契约 | `agent/protocols.py`、`agent/chat_span.py` | 跨层协议（`StreamFn` / `ToolKind` / `ToolSchema` / `ChatSpan`），`PlainChatSpan` 纯聚合与落库 span 实现 |
| 循环 | `agent/loop.py` | 通用流式循环 `run_loop`（工具调用、终止捕获、预算提示、live 末轮兜底收尾） |
| 预算 | `agent/budget.py` | `IterationStrategy` 注册表、覆盖值解析 `resolve_match_iterations_override`、动态超时 `compute_match_run_timeout` |
| 工具执行 | `agent/execution/tools.py`、`agent/execution/streaming.py` | `ToolDefinition` / `ToolRegistry`（手写轻量 schema 校验、按幂等分段并行）与流式提前执行器 |
| 观测与重放 | `agent/observe/trace.py`、`agent/observe/recorder.py`、`agent/observe/delta.py` | span 落库、`replay()` 重建与 `replay_delta` 编解码 |
| 运行编排 | `agent/run/runtime.py` | `run()` 与唯一公开恢复入口 `continue_run()` |
| 场景协议 | `agent/run/scenario.py` | `RunInputs`、`TerminalHandler`、`RunFailure`、`ScenarioHooks` |
| 场景注册表 | `agent/run/registry.py` | `ScenarioRuntime` 与 `register_scenario` / `get_scenario`（纯机制，无业务依赖） |
| 装配层 | `app/services/scenarios.py` | Composition Root：静态 import 场景工厂并执行 `wire_scenarios()` |
| 匹配场景 | `app/services/matching/llm_assist.py` | 4 个只读工具（`search_bangumi` / `get_subject_detail` / `check_subject` / `get_related_subjects`）+ 1 个终止工具 `submit_suggestion` |

---

## ScenarioHooks 协议（`agent/run/scenario.py`）

通用层对场景上下文 `ctx: CtxT` **只约束 `RunInputs`（即必须具备 `ctx.seed: Sequence[Message]`）**，其余字段（如 `sync_record`、`bgm`）由场景自持。种子消息在 `new_ctx(sync_record)` 创建时一次性派生，不再作为钩子回调。

| 字段 / 签名 | 说明 |
| --- | --- |
| `task_type: str` | 任务类型标识（如 `"match"`） |
| `register_tools(registry, ctx) -> list[ToolDefinition]` | 注册 per-run 工具，隔离并发凭据 |
| `build_stream_fn(thinking_level) -> StreamFn` | 构建流式 LLM 调用函数 |
| `resolve_thinking_level() -> str` | 从场景配置读取思考强度（恢复路径复用） |
| `resolve_max_iterations(thinking_level) -> int` | 解析轮次上限（显式覆盖 > 策略映射 > 默认兜底） |
| `handle_terminal: TerminalHandler[CtxT]` | 签名为 `async (run_id, result, ctx, *, total_tokens, notification_service) -> str`；**不注入 `dbm`**，场景内部通过 `get_database_manager()` 自取 |
| `veto_terminal: Callable[[dict], str \| None] \| None = None` | 可选终止提交软护栏：返回 `None` 放行，返回提示文案则注入配对 `tool_result` 暂缓一轮（仅拦一次）。匹配场景在理由含不确定词且非 `give_up` 时触发 |
| `on_run_failed: Callable[[RunFailure], None] \| None = None` | 终态失败事件回调（通知等副作用属场景职责，runtime 在线程中触发） |

### 工具分类单一来源（`ToolKind`）

`app/services/agent/protocols.py` 定义四类互斥枚举：

- `ToolKind.READ`、`ToolKind.IDEMPOTENT_WRITE` → `is_idempotent()` 为真（支持并行、流式提前执行与恢复补执行）。
- `ToolKind.WRITE` → 顺序执行，恢复路径不自动重放副作用。
- `ToolKind.TERMINAL` → 捕获参数即结束循环，不执行 handler；**每个场景至多注册 1 个**（超限在 `run()` 入口 fail-fast 抛 `ValueError`）。

---

## 执行与恢复流程

### `run()`（正常路径）

1. `atomic_claim(run_id)` 原子抢占（失败返回 `"skipped"`）。
2. 构建 per-run `ToolRegistry`、注册工具并校验 `ToolKind.TERMINAL` 唯一性；读取 `ctx.seed` 写入 `seed` span。
3. 进入 `run_loop()`：每轮通过 `async with recorder.chat_span() as span:` 驱动流式调用——`__aenter__` 立即落轮首 INSERT，`span.feed(chunk)` 作为唯一聚合点，`__aexit__` 执行唯一一次 `finalize()` 并更新 span（保证控制流与 `replay_delta` 同源）。
4. 轮次预算：`MatchIterationStrategy.PRESET = {"off": 1, "low": 2, "medium": 5, "high": 10}`（未知回落 `medium`；未注册任务兜底 `{"off": 1, "low": 2, "medium": 3, "high": 5}`）。末轮强化提示引导模型提交或 `give_up`；live 路径循环自然结束时追加恰好一次兜底收尾调用（仅传 terminal schema）。
5. 异常分流：`LLMCallError(retryable=False)` → `mark_failed(stop_reason='llm_error')` + 触发 `on_run_failed`；可重试或其它异常 → `increment_attempts`（达 `MAX_RUN_ATTEMPTS = 3` 由仓储单点置 `failed`）。
6. 终局交 `hooks.handle_terminal()` 处理（匹配场景在单一事务内更新 `pending_candidates` 与 `agent_runs`）。

### `continue_run()`（唯一公开恢复入口）

1. `trace.replay(run_id)` 从 `agent_steps` 重建 `ReplayResult(messages, executed_iterations, missing_tool_calls, last_response, total_tokens)`。
2. 中断轮次若留有 `running` 的 `llm_chat` span，通过 `trace.reopen_interrupted_chat_span` 复用同行；启动与调度轮次兜底调用 `mark_residual_running_spans` 清理残留。
3. **终局优先**分派 `last_response`：`end_turn` → `mark_succeeded`；含 `ToolKind.TERMINAL` 调用 → `handle_terminal`；缺失只读工具 → 补执行（非只读/未注册写入占位文本）；预算够则续跑 loop，耗尽则直接落 `succeeded(stop_reason='exhausted')`（**恢复路径不再发起兜底收尾 LLM 调用**）。
4. 异常在函数内消化，不向调度器抛出。

### 超时闭环

`llm_match_scheduler` 用 `compute_match_run_timeout()` 动态推算单 run 超时：`max_iterations × (llm_timeout + 30s) + 120s`，整轮再加 `60s` tick 兜底；超时通过 `asyncio.wait_for` 取消协程，释放执行权后留待下一轮恢复扫描续跑。

---

## 会话存储、加密与去重语义

表结构总览见 [数据库仓储层](./database)；核心语义如下：

- **状态机**：`agent_runs.status` 为 `pending` / `processing` / `succeeded` / `failed` / `cancelled`。「无建议 / 放弃 / 预算耗尽」均以 `succeeded` 落终态，差异由 `stop_reason`（`exhausted` / `give_up` / `end_turn` / 终止工具名）承载。用户确认/忽略结果由 `pending_candidates` 承载，不回写 run 状态。
- **双职责 `agent_steps`**：既是观测 span 日志，也是 `replay()` 增量源。`replay_delta` 列存储完整载荷（`seed` / `llm_chat` / `tool_execute`），落库前由 `config_secret_crypto` 透明 Fernet 加密（`BGS1:` 前缀），读取透明解密。
- **API 预览与按需展开**（`app/api/agent_runs.py`）：列表接口对 `display_json` 按 `2KB` 预览裁剪、对 `thinking` 按 `300B` 裁剪；单 span 详情接口上限均为 `32KB`（`MAX_STEP_DETAIL_BYTES`）。
- **业务键去重与复用**：`agent_runs.business_key` 与 `pending_candidates.business_key` 格式均为 `match|{user_name}|{normalized_title}|{season}`。`AgentRunsRepository.enqueue_match_run()` 单事务决策：在途 → `in_flight`；最新 `failed` 且累计尝试 `< 10`（`MATCH_ASSIST_MAX_TOTAL_ATTEMPTS`）→ 新建，否则 `exhausted`；最新 `succeeded` → 按候选子状态决定 `reuse_accepted` / `reuse_holding`（`rejected` 复用窗口 `MATCH_ASSIST_REUSE_WINDOW_DAYS = 30` 天）或新建。
- **轮转清理**：`llm_match` 调度每轮调用 `cleanup_expired(retention_days)`（配置 `[sync] llm_match_retention_days`，默认 30 天，`<=0` 永不清理），按「终态且 `ended_at < cutoff` 或 活性且 `created_at < cutoff`」单条 DELETE 并由外键级联清理 `agent_steps` 与 `agent_run_sync_records`。

---

## LLM 流式层（`app/services/llm/`）

- **流式唯一入口**：`LLMClient.stream_chat()` 返回 `AsyncIterator[StreamChunk]`；需要完整响应的调用方统一通过 `collect(stream)`（`models.py`）聚合为 `ChatResponse`。
- **3 种 Provider**（`providers/`）：`openai_compat`（OpenAI 兼容 Chat Completions）、`anthropic_compat`（Anthropic Messages）、`openai_responses`（OpenAI Responses API）。SSE 解析在 `sse.py`。
- **参数拒绝与流式拒绝区分**（`client.py`）：对 400/422 命中 `_STREAM_REJECTION_PATTERNS` 时直接抛确定性 `LLMCallError`（端点须支持 SSE，无非流式兜底）；命中 `_PARAM_REJECTION_PATTERNS`（如 thinking / 强制 `tool_choice` 不被支持）则按降级策略处理。
- **用量记录**：每次调用自动写入 `llm_usage_logs` 表（默认保留 365 天）。

---

## 追番总结与记忆层（`app/services/summary/` & `app/services/memory/`）

- **SummaryService**（`summary/service.py`）：按 `SummaryJobConfig` 分 4 阶段执行——`query`（查询未消费观影记录并注入历史记忆上下文）→ `chat`（流式调用 LLM 生成总结，`generate_summary_stream` 支持预览试生成）→ `store`（提炼摘要并写入记忆 + 消费标记）→ `notify`（派发通知）。失败时按阶段发出区分文案的站内信与通知。
- **MemoryService**（`memory/service.py`）：封装 `MemoryExtractor`（写入热层 `agent_working_memory` 并在同一事务中更新 `sync_records_consumed`）与 `MemoryRetriever`（`recent` 最近摘要、`related` 同剧关联摘要含冷层 `agent_working_memory_archive`）。`agent_memory_fts` 虚拟表优先 `trigram` 分词器支持中文子串检索。
- **SummaryScheduler**（`summary/scheduler.py`）：独立多实例调度器，注册为 `scheduler_registry` 的 `instance`，配置变更经 `config_runtime.py` 调用 `apply_config_after_save()` 热更新。

---

## 新增场景与静态约束

1. 实现 `ScenarioHooks` 与 `ScenarioRuntime.new_ctx`，提供 `get_scenario_runtime()` 工厂。
2. 在 `app/services/scenarios.py::wire_scenarios()` 中**静态 import** 并 `register_scenario(task_type, factory())`（生产由 `scheduler_bootstrap.register_all()` 触发，测试由 `tests/conftest.py` 触发）。
3. 调度器经 `get_scenario(task_type)` 获取入口，禁止反向依赖场景模块。
4. **守卫约束**：
   - `tests/services/agent/test_import_style.py`：禁止 `app/`、`eval/`、`tests/` 中 agent 相关导入使用 `as` 别名（规避 `ty` 跳转跳过别名绑定点）；留真身用本地赋值，patch 用字符串路径。
   - `tests/services/agent/test_log_levels.py`：`except` 块内禁止 `logger.debug`。
   - `tests/services/agent/test_scenario_registry.py`：禁止 `importlib` 动态注册表与循环导入。
   - `tests/services/agent/test_chat_span.py` / `test_protocols.py`：校验单聚合契约与协议一致性。
   - 注意：日志统一由 `[mod:...]` 输出中文模块标签（见 [日志分级约定](./logging)），消息正文不再手写 `[match]` 等模块前缀。
