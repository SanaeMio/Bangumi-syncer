---
title: 🔄 同步服务
order: 2
---

# 🔄 同步服务

所有媒体服务器驱动最终都将各自的数据转换为统一的 `CustomItem`，再委托给单例 `sync_service.sync_custom_item(item, source)` 完成同步。

## CustomItem 统一模型

定义在 `app/models/sync.py`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `media_type` | `str` | `episode` / `movie` / `ova` / `oad` / `real_action` |
| `title` | `str` | 番剧标题（必填） |
| `ori_title` | `Optional[str]` | 原始标题（辅助匹配） |
| `season` | `int` | 季号（必填，剧集不允许 0） |
| `episode` | `int` | 集号（必填，不允许 0） |
| `release_date` | `str` | 首播日期（`YYYY-MM-DD`） |
| `user_name` | `str` | 媒体服务器用户名（路由到 Bangumi 账号） |
| `source` | `Optional[str]` | 来源标识（全局唯一，如 `"emby"`、`"feiniu"`） |
| `sync_action` | `Optional[str]` | `mark_watching` 时仅标记条目在看（`movie` / `real_action` 短路径） |
| `raw_payload` | `Optional[dict]` | 原始报文（供「接收请求」步骤展示） |
| `tmdb_id` | `Optional[str]` | 可选 TMDB 基 id（如 `tv/278043`），供 `bangumi-data` 集级起点解析条目归属与集号 |

---

## 整体编排（两段管线）

入口为 `app/services/sync_service/orchestrator.py` 的 `SyncOrchestrator.sync_custom_item()`：

```text
sync_custom_item(item, source)
  ├─ 前置: mark_watching 短路径 → 参数校验（含屏蔽关键词前置拦截）→ 入口幂等短路（600s）
  ├─ receive step + API 不可达短路（仅 bangumi-replay 开启且处于熔断 TTL 内）
  ├─ 第一段 MatchPipeline（app/services/matching/pipeline.py，命中即终止）
  │    1. normalize          NormalizeStep        标题归一化
  │    2. custom_mapping     CustomMappingStep    自定义映射（精确 / 季度感知 / 分段 / 正则）
  │    3. bangumi_data       BangumiDataStep      离线 bangumi-data 数据集
  │    4. archive            ArchiveShortcutStep  本地归档短路（命中后写入 ctx.bgm_data）
  │    5. api_search         APISearchStep        在线搜索 + 候选排序 + 裁决（archive 已有数据时跳过远程搜索）
  ├─ 第二段 SyncPipeline（app/services/sync_service/pipeline.py，顺序执行）
  │    6. episode_resolve    EpisodeResolveStep   季度与集 ID 解析（剧场版走短路径）
  │    7. cross_season       CrossSeasonStep      跨季链查找（未解析出集 ID 且非剧场版时执行）
  │    8. sync_action        SyncActionStep       标记 Bangumi 看过（不可达/限速时转入 Replay 队列）
  │    9. result             ResultStep           结算 final_* 汇总字段
  └─ 收尾: 多账号补标记 → 通知 → 收藏归档 → 写入 sync_records（含 match_trace）
```

::: tip `ArchiveShortcutStep` 与 `APISearchStep` 协作
`ArchiveShortcutStep` 命中时只填充 `ctx.bgm_data` 并标记 `ctx.match_stage = "archive"`，随后由 `APISearchStep` 复用同一套排序、改选、歧义检测与裁决逻辑；归档关闭或未命中时由 `APISearchStep` 在线搜索托底。`APISearchStep` 内部细分 `api_search_reset` / `api_search_date_exact` / `api_search_variant_fallback` / `api_search_finalize` 四个子步骤（`steps/api_search.py`）。
:::

### 匹配结果记忆化与入口幂等

- **入口幂等**（`_check_idempotent_skip`）：窗口 `_IDEMPOTENT_WINDOW_SECONDS = 600`（10 分钟）。仅对历史 `status='success'` 且 `episode > 0` 的请求短路；`retry*` 与 `test*` 来源始终放行。
- **匹配缓存**（`SyncService._match_cache`）：容量 `256`、TTL `300s`（FIFO 淘汰），**只缓存成功匹配结果**（避免把偶发网络抖动固化）。缓存键包含：
  `config_version`、`mapping_revision`（`bangumi_mapping.json` 的路径/mtime/size）、`title`、`ori_title`、`season`、`episode`、`media_type`、`release_date[:10]`、`user_name`。
  当 `mapping_target_episode is None`（与集号无关）时额外写入 `episode=0` 的「集无关键」，同标题多集可直接复用条目级结果。

---

## 匹配契约、裁决与门控

`app/services/matching/` 把匹配中的隐式约定收口为显式模块：

| 模块 | 职责 |
| --- | --- |
| `contracts.py` | 统一数据结构 `SubjectRef` / `EpisodeRef`、三方源 adapter（`archive` / `api_search` / `bangumi_data`）、步骤状态常量（`hit` / `miss` / `error` / `low_confidence` / `skipped`）与三态 `compute_margin`（`None` 无从比较 / `0.0` 并列 / `>0` 领先） |
| `arbiter.py` | 裁决层（默认关闭，`[matching] arbiter_enabled`）：跨源聚合取 `max(权重 × 分数)`（避免多源稀释），再按 `min_score`（默认 `0.85`）与 `min_margin`（默认 `0.10`）输出 `auto_confirm` / `needs_review` / `reject`。仅 `archive` 与 `api_search` 会进入裁决层 |
| `gates.py` | 声明式执行门集中表（`ALL_GATES` / `GATES_BY_NAME`）：`archive_disabled`、`bangumi_data_disabled`、`bgm_unavailable`、`no_valid_date`、`exact_search_hit`、`episode_already_resolved`、`movie_subject_marked`。命中仅记录 `status="skipped"` 与门名，不改变控制流 |
| `episode_weight.py` | 可选季集一致性排序加权（默认关闭，`[matching] episode_count_weight`）：章节数与明确声明的季号各做 `±0.02` 微调，只影响同分候选排序 |
| `identity.py` | `build_match_business_key(user_name, title, season)` → `match|{user_name}|{normalized_title}|{season}`，供 `agent_runs` 与 `pending_candidates` 去重复用 |

### SyncPipeline 结果链传参

执行阶段 `SyncPipeline` 维护 `current_outputs`：每步通过 `execute(ctx, prev)` 接收上游有效产物，返回值经过滤空值（`None` / `""`）后合并回 `current_outputs`（同键覆盖，支持 `cross_season` 跨季改选覆写 `subject_id`）。每步输入输出统一写入 `MatchTrace` 供前端「匹配记录」详情页展示。

---

## SyncService Mixin 拆分

`app/services/sync_service/__init__.py` 中的 `SyncService` 由 4 个 Mixin 组合而成（单例 `sync_service` 供所有驱动委托，勿继承）：

| Mixin | 文件 | 职责 |
| --- | --- | --- |
| `TaskManagerMixin` | `task_manager.py` | 线程池异步提交（`_submit_media_server_task`）、任务状态跟踪、清理与驱动委托 |
| `RetryMixin` | `retry.py` | 标记重试与 Replay 入队（`MARK_QUEUED`） |
| `SeasonInfoMixin` | `season_info.py` | 季度与集数解析 |
| `TitleNormalizeMixin` | `title_normalize.py` | 标题归一化 |

---

## BangumiApi 与降级策略

`app/utils/bangumi_api/__init__.py` 的 `BangumiApi` 通过 Mixin 组合同步与异步能力：

| 模块 | 职责 |
| --- | --- |
| `http_layer.py` | 同步请求层（`SyncHttpClient` 默认超时 10s；`_request_with_retry` 与直连回退在调用方未传 `timeout` 时默认 15s；代理/直连回退，统一限速与重试） |
| `async_http_layer.py` | 异步请求层 `AsyncHttpLayer`（供 Agent 只读工具调用，与同步路径共享同一令牌桶；每次请求临时创建 `AsyncHttpClient` 以避免跨 event loop 问题） |
| `rate_limit.py` | 进程级令牌桶 `RateLimiter`（`[sync] api_rate_limit` 默认 `1/s`，上限 `10/s`；`api_rate_burst` 默认 `3`）。支持 `acquire` / `acquire_async` 预扣预约；429 冻结冷却 `60→120→240…`（上限 `3600s`），预约超 `timeout`（默认 `30s`）快速失败抛 `RateLimitTimeoutError` |
| `failure.py` | 失败分类单一来源 `FailureKind`：`RATE_LIMITED`（429 / 限速超时，不熔断）、`UNREACHABLE`（连接失败/超时/5xx，触发熔断，默认 300s，由 `[bangumi-replay] api_probe_interval` 覆盖）、`CLIENT_ERROR`（其他 4xx / 业务异常，原样上抛） |
| `app/plugins/builtin/bangumi_archive/api_shortcut.py` | 本地归档短路器（条目、章节、关联、续作链与标题检索）；未命中或关闭时回源 API |
| `collection.py` | 写操作与 Replay 降级：API 不可达或限速时抛出 `_PendingSyncQueued`，上层写入 `pending_sync_queue` 供恢复后补发（仅 `is_replay_enabled()` 为真时启用短路/入队） |
| `subject_validation.py` | `validate_subject_id()` 共享校验（优先 Archive 短路，未命中回源 API，仅放行动画 `2` 与三次元 `6`；无账号或网络异常时降级放行以免阻塞编辑） |

---

## 调试入口

- **`sync_service.test_match(item)`**：仅跑匹配管线，不写库、不发通知，返回包含 `subject_id`、`is_season_matched_id`、`failure_detail` 与 `trace`（dict）的字典（非原始 `MatchTrace` 对象）。
- **同步记录重试**：失败记录支持 SSE 实时日志流重试。
- **日志检索关键字**：`同步开始:`、`同步结束: status=`、`bgm:`、`幂等命中`（需遵守 [日志分级约定](./logging) 不改写机器解析关键字）。
