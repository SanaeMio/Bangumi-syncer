/**
 * Agent run 步骤时间线渲染（共用组件）
 *
 * 消费者：
 * - /agent-runs 观测页（详情弹窗，force 重载）
 * - /pending-candidates 候选弹窗「AI 评估过程」（accordion 懒加载一次）
 *
 * 数据来源：GET /api/agent/runs/{run_id}/steps
 * step 字段：span_id / name / status / model / tokens / latency_ms / tool_name /
 *            input_summary / error / iteration / sequence / started_at / ended_at /
 *            display_json（读取时现场生成：llm_chat→stop_reason/content；
 *            tool_execute→tool_use_id/content/is_error；budget→budget_message）
 */

/** 单 span 状态徽章（running / ok / error / aborted） */
function agentRunSpanStatusBadge(status) {
    var map = {
        running: ['bg-warning', '进行中'],
        ok: ['bg-success', '正常'],
        error: ['bg-danger', '失败'],
        aborted: ['bg-secondary', '中断'],
    };
    var entry = map[status];
    if (!entry) {
        return '<span class="badge bg-light text-dark">' + escapeHtml(String(status || '')) + '</span>';
    }
    return '<span class="badge ' + entry[0] + '">' + entry[1] + '</span>';
}

/** 单行渲染（llm_chat / tool_execute / budget / 未知行） */
function renderAgentRunStepRow(step, runId) {
    var ms = Number(step.latency_ms) || 0;
    var preview = step.display_json && typeof step.display_json === 'object' ? step.display_json : {};

    if (step.name === 'llm_chat') {
        var content = preview.content ? String(preview.content) : '';
        var thinking = step.thinking ? String(step.thinking) : '';
        var safeRunId = escapeHtml(String(runId || ''));
        var safeSpanId = escapeHtml(String(step.span_id || ''));
        var contentId = 'agent-step-content-' + safeSpanId;
        var hasMore = content.length > 300 || !!thinking;
        var expandBtn = hasMore
            ? '<button type="button" class="btn btn-link btn-sm p-0" onclick="toggleAgentRunStep(this, \'' +
              safeRunId + '\', \'' + safeSpanId + '\', \'' + contentId + '\')">展开</button>'
            : '';
        var stop = preview.stop_reason ? escapeHtml(String(preview.stop_reason)) : '';
        return (
            '<div class="d-flex align-items-start gap-2 py-1">' +
            '<span class="badge bg-info">LLM</span>' +
            '<div class="flex-grow-1">' +
            '<div class="small">' +
            escapeHtml(String(step.model || '')) +
            ' · ' + ms + ' ms · ' + (Number(step.tokens) || 0) + ' tokens' +
            (stop ? ' · stop=' + stop : '') +
            ' ' + agentRunSpanStatusBadge(step.status) +
            '</div>' +
            (content
                ? '<div class="small text-muted text-break" id="' + contentId + '">' +
                  escapeHtml(content.slice(0, 300)) + (content.length > 300 ? '…' : '') + '</div>'
                : '<div id="' + contentId + '"></div>') +
            (thinking
                ? '<div class="small text-secondary text-break">思考：' +
                  escapeHtml(thinking.slice(0, 200)) +
                  (step.thinking_truncated || thinking.length > 200 ? '…' : '') + '</div>'
                : '') +
            expandBtn +
            (step.error ? '<div class="small text-danger text-break">' + escapeHtml(String(step.error)) + '</div>' : '') +
            '</div></div>'
        );
    }

    if (step.name === 'tool_execute') {
        var isError = step.status === 'error' || preview.is_error === true;
        var toolContent = preview.content ? String(preview.content) : '';
        var toolRunId = escapeHtml(String(runId || ''));
        var toolSpanId = escapeHtml(String(step.span_id || ''));
        var toolContentId = 'agent-step-content-' + toolSpanId;
        var toolHasMore = toolContent.length > 300;
        var toolExpandBtn = toolHasMore
            ? '<button type="button" class="btn btn-link btn-sm p-0" onclick="toggleAgentRunStep(this, \'' +
              toolRunId + '\', \'' + toolSpanId + '\', \'' + toolContentId + '\')">展开</button>'
            : '';
        return (
            '<div class="d-flex align-items-start gap-2 py-1">' +
            '<span class="badge ' + (isError ? 'bg-danger' : 'bg-secondary') + '">工具</span>' +
            '<div class="flex-grow-1">' +
            '<div class="small">' +
            escapeHtml(String(step.tool_name || '')) +
            ' · ' + ms + ' ms' +
            (step.input_summary ? ' · ' + escapeHtml(String(step.input_summary)) : '') +
            ' ' + agentRunSpanStatusBadge(step.status) +
            '</div>' +
            (step.error ? '<div class="small text-danger text-break">' + escapeHtml(String(step.error)) + '</div>' : '') +
            (toolContent
                ? '<div class="small text-muted text-break" id="' + toolContentId + '">' +
                  escapeHtml(toolContent.slice(0, 300)) + (toolHasMore ? '…' : '') + '</div>'
                : '') +
            toolExpandBtn +
            '</div></div>'
        );
    }

    if (step.name === 'budget') {
        var budget = preview.budget_message ? String(preview.budget_message) : '';
        return (
            '<div class="small text-muted py-1">' +
            '<i class="bi bi-hourglass-split me-1"></i>' +
            escapeHtml(budget.slice(0, 200)) +
            '</div>'
        );
    }

    return (
        '<div class="small text-muted py-1">' +
        escapeHtml(String(step.name || '')) +
        ' ' + agentRunSpanStatusBadge(step.status) +
        '</div>'
    );
}

/**
 * 完整时间线：按 iteration 分组（组内按 sequence），头部保留汇总信息
 * （LLM 调用 N 轮 / 工具 M 次 / 预算 K 条 / 合计 tokens，与旧简版口径一致）。
 * @param {Array} steps agent_steps 列表（已按 (iteration, sequence) 排序）
 */
function renderAgentRunSteps(steps, runId) {
    if (!Array.isArray(steps) || steps.length === 0) {
        return '<span class="text-muted">暂无评估过程记录</span>';
    }
    var llmCalls = steps.filter(function (s) { return s.name === 'llm_chat'; });
    var toolCalls = steps.filter(function (s) { return s.name === 'tool_execute'; });
    var budgets = steps.filter(function (s) { return s.name === 'budget'; });
    var totalTokens = llmCalls.reduce(function (acc, s) {
        return acc + (Number(s.tokens) || 0);
    }, 0);

    var html = '<div class="small text-muted mb-2">LLM 调用 ' + llmCalls.length +
        ' 轮 · 工具调用 ' + toolCalls.length + ' 次 · 预算消息 ' + budgets.length +
        ' 条 · 合计 ' + totalTokens + ' tokens</div>';

    var byIter = new Map();
    steps.forEach(function (s) {
        var it = Number.isInteger(s.iteration) ? s.iteration : 0;
        if (!byIter.has(it)) byIter.set(it, []);
        byIter.get(it).push(s);
    });

    html += '<div class="agent-run-timeline">';
    Array.from(byIter.keys()).sort(function (a, b) { return a - b; }).forEach(function (it) {
        var items = byIter.get(it).slice().sort(function (a, b) {
            return (Number(a.sequence) || 0) - (Number(b.sequence) || 0);
        });
        html += '<div class="border rounded p-2 mb-2">' +
            '<div class="small fw-semibold text-muted mb-1">第 ' + (it + 1) + ' 轮</div>';
        items.forEach(function (s) { html += renderAgentRunStepRow(s, runId); });
        html += '</div>';
    });
    html += '</div>';
    return html;
}

/**
 * 展开/收起单 span 详情：预览不足时按需加载完整 content/thinking。
 * @param {HTMLElement} btn 触发按钮（文案切换 展开/收起）
 * @param {string} runId
 * @param {string} spanId
 * @param {string} contentId 目标容器 id
 */
async function toggleAgentRunStep(btn, runId, spanId, contentId) {
    var el = document.getElementById(contentId);
    if (!el) return;
    if (el.dataset.expanded === '1') {
        el.innerHTML = el.dataset.previewHtml || '';
        el.dataset.expanded = '0';
        if (btn) btn.textContent = '展开';
        return;
    }
    el.dataset.previewHtml = el.innerHTML;
    el.innerHTML = '<span class="text-muted">加载中…</span>';
    try {
        var detail = await apiFetch(
            '/api/agent/runs/' + encodeURIComponent(runId) +
            '/steps/' + encodeURIComponent(spanId)
        );
        var full = detail && detail.display_json ? detail.display_json : {};
        var html = '';
        if (full.content) {
            html += '<div class="text-break" style="white-space:pre-wrap">' +
                escapeHtml(String(full.content)) + '</div>';
        }
        if (detail && detail.thinking) {
            html += '<div class="text-secondary text-break mt-2" style="white-space:pre-wrap">思考：' +
                escapeHtml(String(detail.thinking)) +
                (detail.thinking_truncated ? '（已截断）' : '') + '</div>';
        }
        el.dataset.expanded = '1';
        el.innerHTML = html || '<span class="text-muted">无更多内容</span>';
        if (btn) btn.textContent = '收起';
    } catch (error) {
        el.innerHTML = '<span class="text-danger">加载详情失败</span>';
    }
}

/**
 * 懒加载并渲染 run 的步骤时间线。
 * 默认只加载一次（dataset.loaded 守卫，候选页折叠区语义）；
 * options.force=true 时忽略守卫（观测页重复打开不同 run 时使用）。
 */
async function loadAgentRunSteps(runId, targetId, options) {
    var opts = options || {};
    var el = document.getElementById(targetId);
    if (!el) return;
    if (el.dataset.loaded === '1' && !opts.force) return;
    el.dataset.loaded = '1';
    el.innerHTML = '<span class="text-muted">加载中…</span>';
    try {
        var data = await apiFetch('/api/agent/runs/' + encodeURIComponent(runId) + '/steps');
        if (Array.isArray(data)) {
            el.innerHTML = renderAgentRunSteps(data, runId);
        } else {
            el.innerHTML = '<span class="text-muted">无评估过程数据</span>';
        }
    } catch (e) {
        el.dataset.loaded = '';
        el.innerHTML = '<span class="text-danger">加载评估过程失败</span>';
    }
}

/**
 * 候选列表行的 AI 徽标：
 * - agent_run_status ∈ {pending, processing} → "AI 评估中"
 * - agent_run_status == succeeded 且有 llm_subject_id → "AI 推荐"
 * - 其余（无 run / failed 等）→ 不显示
 */
function renderAgentRunBadge(status, llmSubjectId) {
    if (status === 'pending' || status === 'processing') {
        return '<span class="badge rounded-pill bg-warning bg-opacity-75 ms-1" title="AI 正在评估匹配建议">AI 评估中</span>';
    }
    if (status === 'succeeded' && llmSubjectId) {
        return '<span class="badge rounded-pill bg-primary ms-1" title="AI 已给出推荐">AI 推荐</span>';
    }
    return '';
}

/* ===== /agent-runs 详情时间线（折叠步骤 + 按需加载完整内容） =====
 * 旧 renderAgentRunSteps / toggleAgentRunStep / loadAgentRunSteps 原样保留，
 * 供 pending_candidates 候选弹窗继续使用；以下函数仅服务 agent_runs.js。
 */

/** runId → spanId → step 缓存（列表预览，用于复制与兜底展示）。 */
var _agentRunStepCache = {};
/** runId → spanId → 单 span 详情（完整 display_json / thinking）。 */
var _agentRunStepDetailCache = {};

function _agentRunStepDisplay(step) {
    return step && step.display_json && typeof step.display_json === 'object'
        ? step.display_json
        : {};
}

function _agentRunStepKey(step, index) {
    if (step && step.span_id != null && step.span_id !== '') return String(step.span_id);
    return 'idx-' + index;
}

/** 失败步骤：span 状态 error，或工具返回 is_error=true（预算消息除外）。 */
function _agentRunStepFailure(step) {
    if (!step) return false;
    if (step.status === 'error') return true;
    if (step.name === 'tool_execute' && _agentRunStepDisplay(step).is_error === true) return true;
    return false;
}

function _agentRunStepNodeClass(step) {
    if (_agentRunStepFailure(step)) return 'error';
    if (step && step.status === 'ok') return 'ok';
    if (step && step.status === 'running') return 'running';
    return 'aborted';
}

function _agentRunStepNodeIcon(step) {
    if (_agentRunStepFailure(step)) return 'bi-x-lg';
    if (step && step.status === 'ok') return 'bi-check-lg';
    if (step && step.status === 'running') return 'bi-hourglass-split';
    return 'bi-dash-lg';
}

function _agentRunStepStatusLabel(step) {
    if (_agentRunStepFailure(step)) return '失败';
    var map = { running: '进行中', ok: '正常', aborted: '中断' };
    return map[step && step.status] || String((step && step.status) || '未知');
}

/** 非成功步骤展示状态徽标；成功步骤折叠为「名称 + 耗时」，不重复状态。 */
function _agentRunStepStatusChip(step) {
    if (_agentRunStepFailure(step)) {
        return '<span class="badge rounded-pill bg-danger">失败</span>';
    }
    if (step && step.status === 'ok') return '';
    var map = {
        running: ['bg-warning', '进行中'],
        aborted: ['bg-secondary', '中断'],
    };
    var entry = map[step && step.status];
    if (!entry) {
        return '<span class="badge rounded-pill bg-light text-dark">' +
            escapeHtml(String((step && step.status) || '未知')) + '</span>';
    }
    return '<span class="badge rounded-pill ' + entry[0] + '">' + entry[1] + '</span>';
}

function _agentRunStepDurationLabel(step) {
    var ms = Number(step && step.latency_ms);
    if (isFinite(ms) && ms >= 0) {
        if (ms < 1000) return Math.round(ms) + ' ms';
        return (ms / 1000).toFixed(ms < 10000 ? 1 : 0) + ' s';
    }
    var started = step && step.started_at ? Date.parse(step.started_at) : NaN;
    var ended = step && step.ended_at ? Date.parse(step.ended_at) : NaN;
    if (!isNaN(started) && !isNaN(ended) && ended >= started) {
        var diff = ended - started;
        if (diff < 1000) return Math.round(diff) + ' ms';
        return (diff / 1000).toFixed(1) + ' s';
    }
    if (step && step.status === 'running') return '进行中';
    return '—';
}

function _agentRunStepDisplayName(step) {
    if (!step) return '未知步骤';
    if (step.name === 'llm_chat') return 'LLM 调用';
    if (step.name === 'tool_execute') {
        return '工具调用' + (step.tool_name ? ' · ' + String(step.tool_name) : '');
    }
    if (step.name === 'budget') return '预算消息';
    return step.name ? String(step.name) : '未知步骤';
}

function _agentRunStepStopLabel(reason) {
    if (typeof _agentRunStopReasonLabel === 'function') return _agentRunStopReasonLabel(reason);
    return reason ? String(reason) : '';
}

function _agentRunStepMetaHtml(step) {
    var items = [];
    var preview = _agentRunStepDisplay(step);
    if (step.name === 'llm_chat') {
        items.push('模型 ' + escapeHtml(String(step.model || '—')));
        items.push('Tokens ' + (Number(step.tokens) || 0));
        if (preview.stop_reason) {
            items.push('结束原因 ' + escapeHtml(_agentRunStepStopLabel(preview.stop_reason)));
        }
    } else if (step.name === 'tool_execute') {
        if (step.tool_name) items.push('工具 ' + escapeHtml(String(step.tool_name)));
        if (step.input_summary) items.push('输入 ' + escapeHtml(String(step.input_summary)));
    } else if (step.started_at) {
        items.push('开始 ' + escapeHtml(String(step.started_at)));
    }
    if (!items.length) return '';
    return '<div class="ar-step-meta">' + items.map(function (item) {
        return '<span>' + item + '</span>';
    }).join('') + '</div>';
}

function _agentRunStepPreviewHtml(step) {
    var preview = _agentRunStepDisplay(step);
    if (step.name === 'llm_chat') {
        var content = preview.content ? String(preview.content) : '';
        var thinking = step.thinking ? String(step.thinking) : '';
        var html = content
            ? '<div class="ar-step-text">' + escapeHtml(content) + '</div>'
            : '<div class="ar-step-empty">无文本输出</div>';
        if (thinking) {
            html += '<div class="ar-step-thinking">' +
                '<span class="ar-step-thinking-label">思考</span>' +
                '<span class="ar-step-thinking-text">' + escapeHtml(thinking) +
                (step.thinking_truncated ? '…（预览已截断）' : '') + '</span></div>';
        }
        return html;
    }
    if (step.name === 'tool_execute') {
        var toolOut = preview.content ? String(preview.content) : '';
        return toolOut
            ? '<div class="ar-step-text">' + escapeHtml(toolOut) + '</div>'
            : '<div class="ar-step-empty">无工具输出内容</div>';
    }
    if (step.name === 'budget') {
        var budget = preview.budget_message ? String(preview.budget_message) : '';
        return budget
            ? '<div class="ar-step-text">' + escapeHtml(budget) + '</div>'
            : '<div class="ar-step-empty">无预算消息</div>';
    }
    var raw = '';
    try { raw = JSON.stringify(preview); } catch (e) { raw = ''; }
    return '<div class="ar-step-text">' + escapeHtml(raw || '无内容') + '</div>';
}

function _agentRunStepDetailHtml(detail, stepName) {
    detail = detail || {};
    var display = detail.display_json && typeof detail.display_json === 'object'
        ? detail.display_json
        : {};
    if (stepName === 'llm_chat') {
        var content = display.content ? String(display.content) : '';
        var thinking = detail.thinking ? String(detail.thinking) : '';
        var html = content
            ? '<div class="ar-step-text">' + escapeHtml(content) + '</div>'
            : '<div class="ar-step-empty">无文本输出</div>';
        if (thinking) {
            html += '<div class="ar-step-thinking">' +
                '<span class="ar-step-thinking-label">思考</span>' +
                '<span class="ar-step-thinking-text">' + escapeHtml(thinking) +
                (detail.thinking_truncated ? '…（已截断）' : '') + '</span></div>';
        }
        return html;
    }
    if (stepName === 'tool_execute') {
        var output = display.content ? String(display.content) : '';
        var toolHtml = output
            ? '<div class="ar-step-text">' + escapeHtml(output) + '</div>'
            : '<div class="ar-step-empty">无工具输出内容</div>';
        if (display.is_error === true) {
            toolHtml += '<div class="ar-step-error">该工具调用返回错误（is_error=true）</div>';
        }
        return toolHtml;
    }
    return _agentRunStepPreviewHtml({ name: stepName, display_json: display });
}

function _agentRunStepBodyHtml(step) {
    var parts = [];
    if (step.error) {
        parts.push('<div class="ar-step-error">' + escapeHtml(String(step.error)) + '</div>');
    }
    var meta = _agentRunStepMetaHtml(step);
    if (meta) parts.push(meta);
    parts.push('<div class="ar-step-detail" data-step-detail>' + _agentRunStepPreviewHtml(step) + '</div>');
    parts.push('<div class="ar-step-detail-status" data-step-detail-status></div>');
    parts.push('<div class="ar-step-actions">' +
        '<button type="button" class="btn btn-link btn-sm p-0 ar-copy-link" onclick="copyAgentRunStepText(this)">' +
        '<i class="bi bi-clipboard" aria-hidden="true"></i><span>复制步骤内容</span></button></div>');
    return '<div class="ar-step-body">' + parts.join('') + '</div>';
}

/**
 * 观测页详情时间线：按 iteration 分组；每个 span 渲染为可折叠 details。
 * 默认展开首个失败步骤；options.expandedMap 存在时以显式展开状态为准
 *（用于刷新/重新打开时恢复用户展开位置）。
 * @param {Array} steps
 * @param {string} runId
 * @param {{expandedMap?: Object}} [options]
 */
function renderAgentRunTimeline(steps, runId, options) {
    var opts = options || {};
    var list = Array.isArray(steps) ? steps.filter(Boolean) : [];
    var runKey = String(runId || '');
    if (!list.length) {
        _agentRunStepCache[runKey] = {};
        return '<div class="ar-step-empty">暂无步骤记录</div>';
    }

    var cache = {};
    list.forEach(function (step, index) {
        cache[_agentRunStepKey(step, index)] = step;
    });
    _agentRunStepCache[runKey] = cache;
    if (!_agentRunStepDetailCache[runKey]) _agentRunStepDetailCache[runKey] = {};

    var firstFailureKey = null;
    list.forEach(function (step, index) {
        if (firstFailureKey === null && _agentRunStepFailure(step)) {
            firstFailureKey = _agentRunStepKey(step, index);
        }
    });

    var explicit = opts.expandedMap && typeof opts.expandedMap === 'object'
        ? opts.expandedMap
        : null;
    function isOpen(key) {
        if (explicit) {
            return Object.prototype.hasOwnProperty.call(explicit, key) && !!explicit[key];
        }
        return firstFailureKey !== null && key === firstFailureKey;
    }

    var llmCalls = list.filter(function (s) { return s.name === 'llm_chat'; });
    var toolCalls = list.filter(function (s) { return s.name === 'tool_execute'; });
    var budgets = list.filter(function (s) { return s.name === 'budget'; });
    var failedCount = list.filter(_agentRunStepFailure).length;
    var totalTokens = llmCalls.reduce(function (acc, s) {
        return acc + (Number(s.tokens) || 0);
    }, 0);

    var html = '<div class="ar-timeline-summary">' +
        '<span>LLM 调用 ' + llmCalls.length + ' 轮</span>' +
        '<span>工具调用 ' + toolCalls.length + ' 次</span>' +
        '<span>预算消息 ' + budgets.length + ' 条</span>' +
        '<span>合计 ' + totalTokens + ' tokens</span>' +
        (failedCount ? '<span class="ar-timeline-failure-count">失败 ' + failedCount + ' 步</span>' : '') +
        '</div>';

    var byIter = new Map();
    list.forEach(function (step, index) {
        var iteration = Number.isInteger(step.iteration) ? step.iteration : 0;
        if (!byIter.has(iteration)) byIter.set(iteration, []);
        byIter.get(iteration).push({ step: step, index: index });
    });

    Array.from(byIter.keys()).sort(function (a, b) { return a - b; }).forEach(function (iteration) {
        var items = byIter.get(iteration).slice().sort(function (a, b) {
            return (Number(a.step.sequence) || 0) - (Number(b.step.sequence) || 0);
        });
        html += '<section class="ar-iteration" aria-label="第 ' + (iteration + 1) + ' 轮">' +
            '<div class="ar-iteration-head">' +
            '<span class="ar-iteration-label">第 ' + (iteration + 1) + ' 轮</span>' +
            '<span class="ar-iteration-meta">' + items.length + ' 个步骤</span>' +
            '</div><ol class="ar-step-list">';
        items.forEach(function (entry) {
            var step = entry.step;
            var key = _agentRunStepKey(step, entry.index);
            var spanId = step.span_id != null ? String(step.span_id) : '';
            var failed = _agentRunStepFailure(step);
            var nodeClass = _agentRunStepNodeClass(step);
            var open = isOpen(key);
            html += '<li class="ar-step' + (failed ? ' ar-step--error' : '') + '">' +
                '<span class="ar-step-node ar-step-node--' + nodeClass + '" aria-hidden="true">' +
                '<i class="bi ' + _agentRunStepNodeIcon(step) + '"></i></span>' +
                '<details class="ar-step-panel" data-run-id="' + escapeHtml(runKey) +
                '" data-span-id="' + escapeHtml(spanId) +
                '" data-step-key="' + escapeHtml(key) +
                '" data-step-name="' + escapeHtml(String(step.name || '')) + '"' +
                (open ? ' open' : '') + '>' +
                '<summary class="ar-step-summary">' +
                '<span class="ar-step-name">' + escapeHtml(_agentRunStepDisplayName(step)) + '</span>' +
                _agentRunStepStatusChip(step) +
                '<span class="ar-step-duration">' + escapeHtml(_agentRunStepDurationLabel(step)) + '</span>' +
                '<span class="ar-step-chevron" aria-hidden="true"><i class="bi bi-chevron-down"></i></span>' +
                '</summary>' +
                _agentRunStepBodyHtml(step) +
                '</details></li>';
        });
        html += '</ol></section>';
    });
    return html;
}

function _applyAgentRunStepDetail(panel, detail) {
    if (!panel) return;
    var detailEl = panel.querySelector('[data-step-detail]');
    var statusEl = panel.querySelector('[data-step-detail-status]');
    if (detailEl) {
        detailEl.innerHTML = _agentRunStepDetailHtml(detail, panel.dataset.stepName || '');
    }
    panel.dataset.detailState = 'loaded';
    if (statusEl) statusEl.innerHTML = '';
}

/**
 * 展开某步骤时按需加载完整内容（llm_chat / tool_execute）。
 * 预览已先展示；加载成功替换为完整 content/thinking，失败保留预览并可重试。
 * @param {HTMLElement} panel details.ar-step-panel
 */
async function loadAgentRunStepDetail(panel) {
    if (!panel) return;
    var runId = panel.dataset.runId || '';
    var spanId = panel.dataset.spanId || '';
    var stepName = panel.dataset.stepName || '';
    var state = panel.dataset.detailState || '';
    if (state === 'loading' || state === 'loaded') return;
    if (stepName !== 'llm_chat' && stepName !== 'tool_execute') {
        panel.dataset.detailState = 'loaded';
        return;
    }
    if (!runId || !spanId) {
        panel.dataset.detailState = 'loaded';
        return;
    }
    var runCache = _agentRunStepDetailCache[runId] = _agentRunStepDetailCache[runId] || {};
    if (runCache[spanId]) {
        _applyAgentRunStepDetail(panel, runCache[spanId]);
        return;
    }
    panel.dataset.detailState = 'loading';
    var statusEl = panel.querySelector('[data-step-detail-status]');
    if (statusEl) {
        statusEl.innerHTML = '<span class="ar-step-loading">' +
            '<span class="spinner-border spinner-border-sm" aria-hidden="true"></span>正在加载完整内容…</span>';
    }
    try {
        var detail = await apiFetch(
            '/api/agent/runs/' + encodeURIComponent(runId) +
            '/steps/' + encodeURIComponent(spanId)
        );
        runCache[spanId] = detail;
        if (panel.dataset.runId !== runId) return;
        _applyAgentRunStepDetail(panel, detail);
    } catch (error) {
        if (panel.dataset.runId !== runId) return;
        panel.dataset.detailState = 'error';
        if (statusEl) {
            statusEl.innerHTML = '<span class="ar-step-error-note">' +
                '<i class="bi bi-exclamation-triangle" aria-hidden="true"></i>加载完整内容失败：' +
                escapeHtml(error && error.message ? error.message : '请稍后重试') + '</span> ' +
                '<button type="button" class="btn btn-link btn-sm p-0 ar-copy-link" onclick="retryAgentRunStepDetail(this)">' +
                '<i class="bi bi-arrow-clockwise" aria-hidden="true"></i><span>重试</span></button>';
        }
    }
}

function retryAgentRunStepDetail(btn) {
    var panel = btn && btn.closest ? btn.closest('details.ar-step-panel') : null;
    if (panel) loadAgentRunStepDetail(panel);
}

/** 拼接某步骤的纯文本（用于复制；未加载完整内容时复制当前预览）。 */
function getAgentRunStepCopyText(runId, spanId) {
    var runKey = String(runId || '');
    var spanKey = String(spanId || '');
    var step = (_agentRunStepCache[runKey] || {})[spanKey];
    var detail = (_agentRunStepDetailCache[runKey] || {})[spanKey];
    if (!step && !detail) return '';
    var source = step || {};
    var name = _agentRunStepDisplayName(source.name ? source : { name: detail.name });
    var lines = [];
    lines.push('步骤：' + name);
    if (spanKey) lines.push('Span：' + spanKey);
    lines.push('状态：' + _agentRunStepStatusLabel(source));
    lines.push('耗时：' + _agentRunStepDurationLabel(source));
    var preview = _agentRunStepDisplay(source);
    if (source.name === 'llm_chat') {
        if (source.model) lines.push('模型：' + String(source.model));
        lines.push('Tokens：' + (Number(source.tokens) || 0));
        if (preview.stop_reason) lines.push('结束原因：' + _agentRunStepStopLabel(preview.stop_reason));
    } else if (source.name === 'tool_execute') {
        if (source.tool_name) lines.push('工具：' + String(source.tool_name));
        if (source.input_summary) lines.push('输入摘要：' + String(source.input_summary));
    }
    var display = detail && detail.display_json && typeof detail.display_json === 'object'
        ? detail.display_json
        : preview;
    if (display.content) {
        lines.push('内容：\n' + String(display.content));
    } else if (display.budget_message) {
        lines.push('内容：\n' + String(display.budget_message));
    }
    var thinking = detail && detail.thinking
        ? String(detail.thinking)
        : (source.thinking ? String(source.thinking) : '');
    if (thinking) {
        lines.push('思考：\n' + thinking + (detail && detail.thinking_truncated ? '…（已截断）' : ''));
    }
    if (source.error) lines.push('错误：\n' + String(source.error));
    return lines.join('\n');
}

window.agentRunSpanStatusBadge = agentRunSpanStatusBadge;
window.renderAgentRunSteps = renderAgentRunSteps;
window.toggleAgentRunStep = toggleAgentRunStep;
window.loadAgentRunSteps = loadAgentRunSteps;
window.renderAgentRunBadge = renderAgentRunBadge;
window.renderAgentRunTimeline = renderAgentRunTimeline;
window.loadAgentRunStepDetail = loadAgentRunStepDetail;
window.retryAgentRunStepDetail = retryAgentRunStepDetail;
window.getAgentRunStepCopyText = getAgentRunStepCopyText;
// 历史别名：pending_candidates 内联 onclick 仍使用 _loadAgentRunSteps
window._loadAgentRunSteps = loadAgentRunSteps;
