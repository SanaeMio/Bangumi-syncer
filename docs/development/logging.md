---
title: 🧾 日志分级约定
order: 11
---

# 🧾 日志分级约定

本项目使用自研 Logger（[`app/core/logging.py`](https://github.com/SanaeMio/Bangumi-syncer/blob/main/app/core/logging.py)，print 实现），
默认级别由 `[dev] log_level` 控制（**默认 `INFO`**）。因此：**`logger.debug` 在默认部署下不可见**，
它不能承载「发生了什么」的唯一记录。

## 统一格式与模块标签

所有日志（含应用内自研 Logger、使用标准库 `logging.getLogger(__name__)` 的模块、第三方库警告和 Uvicorn 日志）在应用启动后统一经标准库桥接器收口到自研 Logger，共用同一套级别阈值、日志文件、控制台输出和监听器。

```text
[2026/12/25 12:00:00.000] [INFO] [mod:同步编排] [run:sync_...] [req:...] [batch:...] 同步开始: ...
```

- 字段顺序固定为：时间、级别、`[mod:中文短标签]`、`[run:...]`、`[req:...]`、`[batch:...]`、消息；后四类标签没有值时不输出。
- `mod` 值由模块路径自动映射为中文短标签（如 `同步编排`、`匹配`、`LLM 匹配`、`升级`、`追番总结`）；`LLM`、`MCP`、`API`、`Trakt`、`Uvicorn` 等专有名词保留原词。
- 日志消息中**不再手写模块前缀**（如 `[升级]`、`[llm_assist]`、`[trace]`、`[pending_candidate]`），避免与 `[mod:...]` 重复。
- 旧日志没有 `mod` 字段仍可正常解析；日志页分组视图会在组头展示 `run`/`req`/`batch`，正文不再重复展示这些标签。

## 语言与消息规范

- 默认使用中文说明「发生了什么、对象是谁、结果或原因」；`run_id`、`status=success`、`HTTP 429`、`token`、`model`、配置键、API 路径、字段名等必要技术原文保持原样。
- 异常对象与 Python 堆栈保留原始文本，前面给出中文上下文；`logger.exception()` / `exc_info=True` 会把堆栈作为同一日志条目的续行输出，日志页按异常堆栈折叠展示。
- 机器解析关键字保持不翻译：`同步开始:`、`同步结束: status=...`、`bgm:`、`接收到同步请求`、日志分组规则依赖的状态字面量；`[ECH]` 作为固定协议标记保留。
- 日志消息禁止使用表情符号（`📚`、`🤖`、`⚠️` 等）和英文整句；通知标题、启动横幅不属于日志消息，不受此限制。
- 规范由 `tests/core/test_logging.py::TestUniformLogStyle` 静态守卫：新增日志若含表情符号、重复模块前缀或英文整句会在 CI 失败；纯技术模板与机器解析关键字在守卫白名单中维护。守卫仅覆盖 `app/` 下 `logger.{debug,info,warning,error,exception}` 调用中可直接解析的字符串 / f-string 模板，不覆盖 `logger.log(...)`、变量拼接消息、标准库 `logging` 与第三方日志；这些来源仍依赖代码评审与桥接后的统一格式。

## 级别判据

| 级别 | 适用场景 | 判据 |
| --- | --- | --- |
| `ERROR` | 终态失败 / 需人工干预 / 数据不可恢复 | 「这次彻底失败了」 |
| `WARNING` | 异常被捕获并降级、防御兜底触发、数据/协议异常被跳过、外部依赖不可达、降级到可能**过期**数据 | 「事情没按预期发生，但已兜住」——必须默认可见 |
| `INFO` | 关键决策点与分支流转：run/任务级跳过、恢复分派、降级到备用路径、协议降级、通知抑制、缓存策略切换 | 「本可以走另一条路，最后走了这条」——**低频**（每个 run/请求几条） |
| `DEBUG` | 高频细节：逐事件、逐候选、逐工具、逐轮、逐请求 | 量级约束：**新增日志不得使用 `debug` 进入「每轮/每事件」热路径** |

两条硬规则：

1. **`except` 块内禁止 `logger.debug`**：被吞异常/降级用 `WARNING`，重抛前的分支说明至少 `INFO`
   （有 AST 守卫 `tests/services/agent/test_log_levels.py`，范围为 agent 生态）。
2. **`debug` 不得作为唯一记录**：若同一信息已有 span / `match_trace` 等结构化记录，可留 `debug`；
   否则至少 `INFO`。

## agent 生态的落地口径（示例）

- 恢复续跑的**分派分支**（缺失工具无 name 跳过、非只读/未注册回填占位、收尾轮判定）→ `INFO`；
- 补执行工具**失败**、记录器违约、replay 数据异常、工具结果 JSON 降级 → `WARNING`；
- 每轮的停点/延迟执行/terminal 抑制等**轮内细节** → `DEBUG`（span 已覆盖）；
- 「本轮无停点 → 协议降级为轮级执行」按**轮**聚合为一条 `INFO`（避免逐工具刷屏）。

## 与测试配合

- 控制台/文件输出受 `log_level` 阈值过滤，但 **Logger 监听器不受阈值限制**
  （`logger.add_listener(callback)`，`callback(log_line, level)`）——测试用监听器可捕获
  任意级别，例如 `tests/services/agent/test_replay.py` 的 `log_records` fixture；
- **stdlib logging 与自研 Logger 统一收口**：应用启动后根 logger 安装桥接 Handler，
  `logging.getLogger(__name__)` 的记录会转发给自研 Logger（pytest `caplog` 仍可捕获）；
  应用内自研 Logger 记录须用 `logger.add_listener(callback)` 捕获；
- 级别调整应同步「级别断言」测试，防止后续被静默降回 `debug`。
