---
title: 🧪 LLM 匹配 Eval 方案
order: 9
---

# 🧪 LLM 匹配 Eval 方案

面向 LLM 匹配增强的两层评测体系：**L1 离线 VCR 回放**（零成本、进 CI、防回归）+ **L2 真实模型 eval**（本地/手动、量质量）。

## 两层定位

| 维度 | L1 离线回放 | L2 真实模型 eval |
| --- | --- | --- |
| 执行时机 | 每个 PR（`tests/eval/` 自动随 `pytest tests/` 运行） | 本地 / 手动 |
| 成本 | **0**（不触网） | 按量计费 |
| 数据 | cassette（录制好的响应与工具结果） | 黄金集 + 真实 LLM + 异源 judge |
| 验证目标 | prompt 构建、消息序列、工具协议、状态流转未回归 | 命中率与推理质量变化 |

核心机制：首次本地真实执行录制 cassette，之后离线回放逐轮校验请求指纹；指纹不匹配即失败（提示重录）。**`CI=true` 时 `--mode record` 会直接报错退出，物理上禁止 CI 录制。**

## 目录结构

```text
eval/
├── golden/public_v1.jsonl   # 黄金集（当前 21 条人工标注案例）
├── fixtures/<case_id>.json  # VCR cassette（含每轮请求指纹与 expected_outcome）
├── lib.py                   # harness：临时 DB、FixtureDriver、指纹、cassette IO
├── run_eval.py              # CLI：record / replay / live
├── judge.py                 # LLM-as-judge（经本地 opencode CLI 调异源模型）
└── report.py                # markdown 报告
```

## 数据格式

### 黄金集（`eval/golden/public_v1.jsonl`，每行一条）

```json
{"id": "m001", "source": "issue#182", "scenario": "S11_同名不同年份",
 "input": {"title": "无职转生：到了异世界就拿出真本事", "ori_title": "", "season": 3,
           "episode": 1, "release_date": "2026-07-04", "media_type": "episode"},
 "expect": {"subject_id": 501963, "acceptable_ids": [501963], "expect_stop": "submit_suggestion"},
 "tags": ["cjk", "season-shift"], "note": "期望 501963"}
```

- `scenario`：单向对齐 `scripts/gen_golden_cases.py` 的 `SCENARIOS` 词汇（见下节）。
- `expect_stop`：`submit_suggestion`（应推荐）或 `no_suggestion`（负例，期望放弃）。这是用例规格词汇，与 `agent_runs.status` 无关（状态机中放弃终态仍为 `succeeded`）。

### cassette（`eval/fixtures/<case_id>.json`）

```json
{"schema_version": 1, "case_id": "m001",
 "meta": {"model": "deepseek-chat", "provider": "anthropic_compat", "thinking_level": "medium"},
 "rounds": [{"request_fingerprint": "sha256:...",
             "response": {"stop_reason": "...", "content": "...", "tool_calls": [], "usage": {}},
             "tool_results": [{"tool_use_id": "...", "tool_name": "...", "input": {},
                                "content": "...", "is_error": false}]}],
 "expected_outcome": {"run_status": "succeeded", "stop_reason": "submit_suggestion",
                      "candidate_subject_id": "501963", "notifications": 1}}
```

- **指纹算法**：`sha256(模型 + tools schema + tool_choice + 规范化消息序列)`（`eval/lib.py::fingerprint()`）。拦截点在 `stream_fn` 层（provider 之上），传输层参数（如 `stream: true`）不影响指纹。
- 提交前须确保 cassette 不含 token/key 等敏感信息（`tests/eval/test_golden_replay.py` 含扫描与零网络守卫）。

## 与 `scripts/golden_data/` 的区分

| | `eval/golden/`（本文） | `scripts/golden_data/` |
| --- | --- | --- |
| 被测对象 | 规则层失手后的 LLM 兜底 | 规则匹配管线本身 |
| 数据来源 | 真实 issue/PR 误配案例（人工标注） | bangumi-data / archive 固定种子采样 |
| 运行入口 | `eval/run_eval.py` / `tests/eval/` | `scripts/golden_check.py`（手动） |

### 当前 `public_v1.jsonl` 分布（21 条）

| `scenario` | 数量 | 覆盖形态 |
| --- | --- | --- |
| `S11_同名不同年份` | 8 | 季偏移、同名多版本年份消歧 |
| `S14_罗马音或英文名` | 4 | 罗马音/英文原名（无中文/日文标题） |
| `S13_无匹配负例` | 3 | 特典命名 / 非番剧 / 多部作品歧义（期望放弃） |
| `S8_模糊typo` | 2 | 错字、繁简混用 |
| `S9_全角半角` | 2 | 全角化英文原名 |
| `S5_剧场版前缀剥离` | 1 | 剧场版前缀差异 |
| `S7_短标题碰撞` | 1 | 短标题易被长标题包含 |

## 运行手册

```bash
# 离线回放（CI 同款，零网络）
uv run pytest tests/eval/ -q
uv run python eval/run_eval.py --mode replay --all

# 本地录制（需要 key；CI=true 下硬拒绝）
EVAL_LLM_API_KEY=... uv run python eval/run_eval.py --mode record --all

# 真实模型评测 + 异源 judge
EVAL_LLM_API_KEY=... uv run python eval/run_eval.py --mode live --all --judge
```

### 环境变量（`eval/lib.py`）

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `EVAL_LLM_API_KEY` | （必填） | record / live 用密钥，**禁止入库** |
| `EVAL_LLM_PROVIDER` | `anthropic_compat` | 或 `openai_compat` / `openai_responses` |
| `EVAL_LLM_BASE` | `https://api.deepseek.com/anthropic/v1` | OpenAI 兼容端点按供应商填写 |
| `EVAL_LLM_MODEL` | `deepseek-chat` | 思考模型建议调大 `EVAL_LLM_MAX_TOKENS` |
| `EVAL_LLM_MAX_TOKENS` | `2000` | 思考模型需显著调大（如 `16000`）防截断 |
| `EVAL_LLM_TEMPERATURE` | `0.0` | 评测稳定性 |
| `EVAL_LLM_TIMEOUT` | `120` | 单次 LLM 请求超时（秒） |
| `--judge-model`（CLI 参数，非环境变量） | `opencode-go/qwen3.7-plus` | judge 走本地 opencode CLI（异源） |

## 评测注意事项

- **端点须支持 SSE**：底层为流式唯一形态（`LLMClient.stream_chat()`），不接受流式请求的端点会确定性失败。
- **跨时间对比**：cassette 中工具结果包含录制时的外部 API 快照；L2 报告应注明模型、日期与环境。
- **judge 定位**：主指标以人工标注 ground truth 命中率为准；异源 judge 输出 `{"verdict","score","issues"}` 仅作开放质量补充。
- **CI 策略**：`tests/eval/test_golden_replay.py` 校验 `run_status`、`stop_reason`、`candidate_subject_id`、`notifications` 四项与录制终局一致；L2 因成本与非确定性不入 PR 门禁。
