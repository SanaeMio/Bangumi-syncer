/**
 * /agent-runs 运行观测页：列表（过滤 / 分页 / 刷新）+ 详情弹窗。
 *
 * 详情弹窗采用「顶部结论 + 下方步骤时间线」：
 * - 状态徽标与结论严格按 run.status 映射；进行中/待处理的历史 last_error 只作为
 *   「历史错误」提示，不误报为失败。
 * - 步骤渲染复用 agent-run-steps.js 的新时间线 renderAgentRunTimeline；旧
 *   renderAgentRunSteps / loadAgentRunSteps 继续留给 pending_candidates 使用。
 * - 展开步骤、原始载荷展开状态、滚动位置按 runId 存在 sessionStorage，
 *   刷新列表或重新打开详情时恢复；原始载荷只在展开时按需生成。
 */

var _agentRunsPage = 1;
var _agentRunsPageSize = 20;
var _agentRunsRequestSerial = 0;
var _agentRunsCommitted = { status: '', task_type: '', days: '30' };
var _agentRunSheetPrevFocus = null;

var AGENT_RUNS_MOBILE_QUERY = '(max-width: 991.98px)';
var AGENT_RUNS_DEFAULT_DAYS = '30';
var AGENT_RUNS_FILTER_IDS = ['filter-status', 'filter-task-type', 'filter-days'];
var AGENT_RUNS_DAYS_VALUES = { '1': true, '7': true, '30': true, '90': true };

var _agentRunDetailRunId = '';
var _agentRunDetailRequestSeq = 0;
var _agentRunDetailCurrent = null;
var _agentRunDetailSteps = [];
var _agentRunDetailErrors = { run: null, steps: null };
var _agentRunDetailDone = false;

var _agentRunScrollByRun = {};
var _agentRunScrollTimer = null;

var _AGENT_RUN_EXPAND_PREFIX = 'bangumi:agentRuns:expanded:';
var _AGENT_RUN_RAW_PREFIX = 'bangumi:agentRuns:raw:';
var _AGENT_RUN_SCROLL_PREFIX = 'bangumi:agentRuns:scroll:';

var _AGENT_RUN_STATUS_META = {
    pending: { label: '待处理', badge: 'bg-secondary', tone: 'neutral', icon: 'bi-clock' },
    processing: { label: '运行中', badge: 'bg-warning', tone: 'warning', icon: 'bi-arrow-repeat' },
    succeeded: { label: '成功', badge: 'bg-success', tone: 'success', icon: 'bi-check-circle-fill' },
    failed: { label: '失败', badge: 'bg-danger', tone: 'danger', icon: 'bi-x-circle-fill' },
    cancelled: { label: '已取消', badge: 'bg-dark', tone: 'neutral', icon: 'bi-slash-circle' },
};

/* ===== 通用小工具 ===== */

function _agentRunStoreGet(key) {
    try {
        return window.sessionStorage ? window.sessionStorage.getItem(key) : null;
    } catch (e) {
        return null;
    }
}

function _agentRunStoreSet(key, value) {
    try {
        if (window.sessionStorage) window.sessionStorage.setItem(key, value);
    } catch (e) {
        /* 隐私模式等场景禁用存储时静默降级为仅内存保留 */
    }
}

function _agentRunErrorMessage(error) {
    if (!error) return '未知错误';
    return error.message ? String(error.message) : String(error);
}

function isAgentRunsMobile() {
    return !!(window.matchMedia && window.matchMedia(AGENT_RUNS_MOBILE_QUERY).matches);
}

function _agentRunNormalizeDays(value) {
    var days = String(value == null ? '' : value);
    return AGENT_RUNS_DAYS_VALUES[days] ? days : AGENT_RUNS_DEFAULT_DAYS;
}

function getAgentRunDraftFromControls() {
    var statusEl = document.getElementById('filter-status');
    var typeEl = document.getElementById('filter-task-type');
    var daysEl = document.getElementById('filter-days');
    return {
        status: statusEl ? String(statusEl.value || '') : '',
        task_type: typeEl ? String(typeEl.value || '') : '',
        days: _agentRunNormalizeDays(daysEl ? daysEl.value : AGENT_RUNS_DEFAULT_DAYS),
    };
}

function writeAgentRunDraftToControls(state) {
    var safe = state || { status: '', task_type: '', days: AGENT_RUNS_DEFAULT_DAYS };
    var statusEl = document.getElementById('filter-status');
    var typeEl = document.getElementById('filter-task-type');
    var daysEl = document.getElementById('filter-days');
    if (statusEl) statusEl.value = safe.status || '';
    if (typeEl) typeEl.value = safe.task_type || '';
    if (daysEl) daysEl.value = _agentRunNormalizeDays(safe.days);
}

function sameAgentRunFilterState(a, b) {
    return (a.status || '') === (b.status || '') &&
        (a.task_type || '') === (b.task_type || '') &&
        _agentRunNormalizeDays(a.days) === _agentRunNormalizeDays(b.days);
}

function _agentRunOptionLabel(selectId, value) {
    if (!value) return '';
    var select = document.getElementById(selectId);
    if (select && select.options) {
        for (var i = 0; i < select.options.length; i++) {
            if (select.options[i].value === value) {
                return String(select.options[i].textContent || '').trim();
            }
        }
    }
    return String(value);
}

function _agentRunActiveFilterCount(state) {
    var safe = state || _agentRunsCommitted;
    var count = 0;
    if (safe.status) count += 1;
    if (safe.task_type) count += 1;
    if (_agentRunNormalizeDays(safe.days) !== AGENT_RUNS_DEFAULT_DAYS) count += 1;
    return count;
}

function updateAgentRunSheetCounts(state) {
    var count = _agentRunActiveFilterCount(state);
    var sheetCount = document.getElementById('agent-runs-sheet-count');
    if (sheetCount) {
        sheetCount.textContent = String(count);
        sheetCount.classList.toggle('is-hidden', count === 0);
    }
    var trigger = document.getElementById('agent-runs-sheet-open');
    if (trigger) {
        trigger.setAttribute(
            'aria-label',
            count ? ('打开筛选面板，当前 ' + count + ' 个条件已生效') : '打开筛选面板'
        );
    }
}

function updateAgentRunActiveFilterChips() {
    var box = document.getElementById('agent-runs-active-filters');
    if (!box) return;
    var state = _agentRunsCommitted;
    var chips = [];
    if (state.status) {
        chips.push({
            key: 'status',
            label: '状态：' + _agentRunOptionLabel('filter-status', state.status),
        });
    }
    if (state.task_type) {
        chips.push({
            key: 'task_type',
            label: '任务类型：' + _agentRunOptionLabel('filter-task-type', state.task_type),
        });
    }
    if (_agentRunNormalizeDays(state.days) !== AGENT_RUNS_DEFAULT_DAYS) {
        chips.push({
            key: 'days',
            label: '时间窗口：' + _agentRunOptionLabel('filter-days', state.days),
        });
    }
    if (!chips.length) {
        box.innerHTML = '';
        box.classList.add('is-hidden');
        return;
    }
    var html = chips.map(function (chip) {
        var label = escapeHtml(chip.label);
        return '<button type="button" class="ar-active-chip" data-filter-key="' + chip.key + '" ' +
            'aria-label="移除已生效条件：' + label + '" title="移除该条件">' +
            '<span class="ar-active-chip__label">' + label + '</span>' +
            '<i class="bi bi-x-lg" aria-hidden="true"></i></button>';
    }).join('');
    if (chips.length > 1) {
        html += '<button type="button" class="ar-active-clear" data-filter-key="all">清除全部</button>';
    }
    box.innerHTML = html;
    box.classList.remove('is-hidden');
}

function updateAgentRunFilterUI() {
    updateAgentRunSheetCounts(_agentRunsCommitted);
    updateAgentRunActiveFilterChips();
}

function commitAgentRunDraft() {
    var draft = getAgentRunDraftFromControls();
    var changed = !sameAgentRunFilterState(draft, _agentRunsCommitted);
    _agentRunsCommitted = draft;
    updateAgentRunFilterUI();
    if (!changed) return false;
    loadAgentRuns(1);
    return true;
}

function onAgentRunFilterControlChange() {
    var draft = getAgentRunDraftFromControls();
    writeAgentRunDraftToControls(draft);
    if (isAgentRunsMobile()) {
        updateAgentRunSheetCounts(draft);
        return;
    }
    commitAgentRunDraft();
}

function applyAgentRunFilters() {
    var wasMobile = isAgentRunsMobile();
    var changed = commitAgentRunDraft();
    if (wasMobile) closeAgentRunFilterSheet({ restoreFocus: true });
    return changed;
}

function resetAgentRunFiltersAndReload() {
    var empty = { status: '', task_type: '', days: AGENT_RUNS_DEFAULT_DAYS };
    writeAgentRunDraftToControls(empty);
    _agentRunsCommitted = empty;
    updateAgentRunFilterUI();
    if (isAgentRunsMobile() && document.body.classList.contains('ar-filters-open')) {
        closeAgentRunFilterSheet({ restoreFocus: true });
    }
    loadAgentRuns(1);
}

function onAgentRunActiveFilterClick(event) {
    var button = event.target && event.target.closest
        ? event.target.closest('[data-filter-key]')
        : null;
    if (!button) return;
    var key = button.dataset.filterKey;
    if (key === 'all') {
        resetAgentRunFiltersAndReload();
        return;
    }
    var next = {
        status: _agentRunsCommitted.status,
        task_type: _agentRunsCommitted.task_type,
        days: _agentRunsCommitted.days,
    };
    if (key === 'status') next.status = '';
    else if (key === 'task_type') next.task_type = '';
    else if (key === 'days') next.days = AGENT_RUNS_DEFAULT_DAYS;
    else return;
    writeAgentRunDraftToControls(next);
    _agentRunsCommitted = next;
    updateAgentRunFilterUI();
    loadAgentRuns(1);
}

function getAgentRunSheetFocusable(card) {
    var nodes = card.querySelectorAll(
        'a[href], button:not([disabled]):not([tabindex="-1"]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    );
    var out = [];
    for (var i = 0; i < nodes.length; i++) {
        if (nodes[i].offsetParent !== null) out.push(nodes[i]);
    }
    return out;
}

function onAgentRunSheetKeydown(event) {
    if (!document.body.classList.contains('ar-filters-open')) return;
    if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        cancelAgentRunFilterSheet();
        return;
    }
    if (event.key !== 'Tab') return;
    var card = document.getElementById('agent-runs-filter-card');
    if (!card) return;
    var focusables = getAgentRunSheetFocusable(card);
    if (!focusables.length) return;
    var first = focusables[0];
    var last = focusables[focusables.length - 1];
    if (event.shiftKey) {
        if (document.activeElement === first || !card.contains(document.activeElement)) {
            event.preventDefault();
            last.focus();
        }
    } else if (document.activeElement === last) {
        event.preventDefault();
        first.focus();
    }
}

function openAgentRunFilterSheet() {
    if (!isAgentRunsMobile()) return;
    if (document.body.classList.contains('ar-filters-open')) return;
    var card = document.getElementById('agent-runs-filter-card');
    var trigger = document.getElementById('agent-runs-sheet-open');
    if (!card) return;
    _agentRunSheetPrevFocus = document.activeElement instanceof HTMLElement
        ? document.activeElement
        : trigger;
    writeAgentRunDraftToControls(_agentRunsCommitted);
    updateAgentRunSheetCounts(_agentRunsCommitted);
    document.body.classList.add('ar-filters-open', 'ar-sheet-lock');
    if (trigger) trigger.setAttribute('aria-expanded', 'true');
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-modal', 'true');
    card.setAttribute('aria-label', '筛选条件');
    document.addEventListener('keydown', onAgentRunSheetKeydown, true);
    var firstSelect = document.getElementById('filter-status');
    setTimeout(function () {
        if (document.body.classList.contains('ar-filters-open')) {
            (firstSelect || card).focus({ preventScroll: true });
        }
    }, 80);
}

function closeAgentRunFilterSheet(options) {
    var opts = options || {};
    if (!document.body.classList.contains('ar-filters-open')) return;
    document.body.classList.remove('ar-filters-open', 'ar-sheet-lock');
    var card = document.getElementById('agent-runs-filter-card');
    var trigger = document.getElementById('agent-runs-sheet-open');
    if (trigger) trigger.setAttribute('aria-expanded', 'false');
    if (card) {
        card.setAttribute('role', 'region');
        card.removeAttribute('aria-modal');
        card.setAttribute('aria-label', '筛选条件');
    }
    document.removeEventListener('keydown', onAgentRunSheetKeydown, true);
    var prev = _agentRunSheetPrevFocus;
    _agentRunSheetPrevFocus = null;
    if (opts.restoreFocus === false) return;
    var target = prev && document.contains(prev) ? prev : trigger;
    if (target) {
        setTimeout(function () {
            if (!document.body.classList.contains('ar-filters-open')) {
                target.focus({ preventScroll: true });
            }
        }, 0);
    }
}

function cancelAgentRunFilterSheet() {
    if (!document.body.classList.contains('ar-filters-open')) return;
    writeAgentRunDraftToControls(_agentRunsCommitted);
    updateAgentRunSheetCounts(_agentRunsCommitted);
    closeAgentRunFilterSheet({ restoreFocus: true });
}

function onAgentRunsBreakpointChange(event) {
    if (event.matches) return;
    if (document.body.classList.contains('ar-filters-open')) {
        writeAgentRunDraftToControls(_agentRunsCommitted);
        updateAgentRunSheetCounts(_agentRunsCommitted);
        closeAgentRunFilterSheet({ restoreFocus: false });
    }
}

function bindAgentRunFilterEvents() {
    AGENT_RUNS_FILTER_IDS.forEach(function (id) {
        var el = document.getElementById(id);
        if (el) el.addEventListener('change', onAgentRunFilterControlChange);
    });
    var activeBox = document.getElementById('agent-runs-active-filters');
    if (activeBox) activeBox.addEventListener('click', onAgentRunActiveFilterClick);
    var sheetTrigger = document.getElementById('agent-runs-sheet-open');
    if (sheetTrigger) {
        sheetTrigger.addEventListener('click', function () { openAgentRunFilterSheet(); });
    }
    var sheetBackdrop = document.getElementById('agent-runs-filter-backdrop');
    if (sheetBackdrop) {
        sheetBackdrop.addEventListener('click', function () { cancelAgentRunFilterSheet(); });
    }
    var closeBtn = document.querySelector('.ar-filter-close');
    if (closeBtn) {
        closeBtn.addEventListener('click', function () { cancelAgentRunFilterSheet(); });
    }
    if (!window.matchMedia) return;
    var mq = window.matchMedia(AGENT_RUNS_MOBILE_QUERY);
    if (typeof mq.addEventListener === 'function') {
        mq.addEventListener('change', onAgentRunsBreakpointChange);
    } else if (typeof mq.addListener === 'function') {
        mq.addListener(onAgentRunsBreakpointChange);
    }
}

function _agentRunsFilterParams() {
    var state = _agentRunsCommitted || {};
    var params = new URLSearchParams({
        page: _agentRunsPage,
        page_size: _agentRunsPageSize,
        days: _agentRunNormalizeDays(state.days),
    });
    if (state.status) params.set('status', state.status);
    if (state.task_type) params.set('task_type', state.task_type);
    return params;
}

/** 状态 → 是否进行中/待处理（此时 last_error 仅为历史记录，不能当失败展示）。 */
function _agentRunIsActiveStatus(status) {
    return status === 'processing' || status === 'pending';
}

function _agentRunStatusPill(status) {
    var meta = _AGENT_RUN_STATUS_META[status];
    if (!meta) {
        return '<span class="badge rounded-pill bg-light text-dark">' +
            escapeHtml(String(status || '未知')) + '</span>';
    }
    return '<span class="badge rounded-pill ' + meta.badge + '">' + meta.label + '</span>';
}

function _agentRunTaskTypeLabel(taskType) {
    var map = { match: '匹配', summary: '摘要' };
    return map[taskType] || String(taskType || '—');
}

/** 结束原因 → 中文短标签（列表与详情共用；未知值原样展示）。 */
function _agentRunStopReasonLabel(reason) {
    var map = {
        submit_suggestion: '提交建议',
        end_turn: '正常结束',
        exhausted: '预算耗尽',
        give_up: '明确放弃',
        llm_error: 'LLM 错误',
        max_tokens: '输出超限',
        persist_error: '落库失败',
        user_resolved: '用户已处理',
        error: '错误',
    };
    return map[reason] || reason || '';
}

/** 长文本截断（展示用；完整值保留在 title/展开后的内容里）。 */
function _agentRunErrorPreview(text, limit) {
    var s = text ? String(text) : '';
    var max = limit || 200;
    return s.length > max ? s.slice(0, max) + '…' : s;
}

function _agentRunErrorFirstLine(text, limit) {
    var s = text ? String(text).replace(/\s+/g, ' ').trim() : '';
    if (!s) return '';
    return _agentRunErrorPreview(s, limit || 120);
}

/** ISO 时间 → 本地时间短串（解析失败时保留原值）。 */
function _agentRunTimeLabel(value) {
    if (!value) return '—';
    var d = new Date(String(value));
    if (isNaN(d.getTime())) return String(value);
    function pad(n) { return n < 10 ? '0' + n : String(n); }
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) +
        ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
}

function _agentRunDurationLabel(startedAt, endedAt, status) {
    if (!startedAt || !endedAt) {
        if (status === 'processing') return '进行中';
        return '—';
    }
    var start = Date.parse(startedAt);
    var end = Date.parse(endedAt);
    if (Number.isNaN(start) || Number.isNaN(end) || end < start) return '—';
    return ((end - start) / 1000).toFixed(1) + 's';
}

function _agentRunStartLabel(run) {
    if (run.started_at) return _agentRunTimeLabel(run.started_at);
    if (run.status === 'pending') return '未开始';
    return '—';
}

function _agentRunEndLabel(run) {
    if (run.ended_at) return _agentRunTimeLabel(run.ended_at);
    if (run.status === 'processing') return '进行中';
    return '—';
}

/* ===== 列表 ===== */

function _agentRunRowHtml(run) {
    run = run || {};
    var status = run.status || '';
    var failed = status === 'failed';
    var err = run.last_error ? String(run.last_error) : '';
    var reason = _agentRunStopReasonLabel(run.stop_reason);
    var reasonText = reason;
    if (!reasonText) {
        if (status === 'processing') reasonText = '正在执行，结果尚未写入';
        else if (status === 'pending') reasonText = '等待执行';
        else if (status === 'succeeded') reasonText = '正常结束';
        else if (status === 'cancelled') reasonText = '已取消';
    }
    var reasonClass = 'ar-result-reason' + (reason ? '' : ' ar-result-reason--muted');
    var noteHtml = '';
    if (err) {
        var note = failed
            ? _agentRunErrorPreview(err, 120)
            : '历史错误：' + _agentRunErrorPreview(err, 100);
        noteHtml = '<div class="ar-result-note ' +
            (failed ? 'ar-result-note--error' : 'ar-result-note--note') +
            '" title="' + escapeHtml(err) + '">' + escapeHtml(note) + '</div>';
    }
    var runId = String(run.run_id || '');
    var startLabel = _agentRunStartLabel(run);
    var durationLabel = _agentRunDurationLabel(run.started_at, run.ended_at, status);
    var attempts = Number(run.attempts) || 0;
    var tokens = Number(run.total_tokens) || 0;
    return (
        '<tr class="ar-run-row" tabindex="0" data-run-id="' + escapeHtml(runId) + '"' +
        ' onclick="openAgentRunDetail(this.dataset.runId)"' +
        ' onkeydown="agentRunRowKeydown(event)">' +
        '<td class="ar-col-object">' +
            '<div class="ar-run-object">' +
                '<span class="ar-run-task">' + escapeHtml(_agentRunTaskTypeLabel(run.task_type)) + '</span>' +
                (runId ? '<span class="ar-run-id" title="' + escapeHtml(runId) + '">' +
                    escapeHtml(runId) + '</span>' : '') +
            '</div>' +
            '<div class="ar-row-meta">' +
                '<span class="ar-row-meta-created"><i class="bi bi-clock" aria-hidden="true"></i> 创建 ' +
                    escapeHtml(_agentRunTimeLabel(run.created_at)) + '</span>' +
                '<span>开始 ' + escapeHtml(startLabel) + '</span>' +
                '<span>耗时 ' + escapeHtml(durationLabel) + '</span>' +
                '<span>尝试 ' + attempts + '</span>' +
                '<span>Tokens ' + tokens + '</span>' +
            '</div>' +
        '</td>' +
        '<td class="ar-col-result">' +
            '<div class="ar-result-main">' + _agentRunStatusPill(status) +
                (reasonText ? '<span class="' + reasonClass + '">' +
                    escapeHtml(reasonText) + '</span>' : '') +
            '</div>' + noteHtml +
        '</td>' +
        '<td class="ar-col-start ar-run-num">' + escapeHtml(startLabel) + '</td>' +
        '<td class="ar-col-duration ar-run-num">' + escapeHtml(durationLabel) + '</td>' +
        '<td class="ar-col-attempts ar-run-num">' + attempts + '</td>' +
        '<td class="ar-col-tokens ar-run-num">' + tokens + '</td>' +
        '</tr>'
    );
}

/** 行键盘可达性：Enter / Space 打开详情（仅行自身聚焦时响应）。 */
function agentRunRowKeydown(event) {
    if (!event || event.target !== event.currentTarget) return;
    if (event.key !== 'Enter' && event.key !== ' ' && event.key !== 'Spacebar') return;
    event.preventDefault();
    var row = event.currentTarget;
    if (row && row.dataset) openAgentRunDetail(row.dataset.runId);
}

function _setAgentRunsStatus(kind, message, error) {
    var el = document.getElementById('agent-runs-status');
    if (!el) return;
    if (!kind || !message) {
        el.hidden = true;
        el.className = 'ar-status';
        el.innerHTML = '';
        return;
    }
    el.hidden = false;
    el.className = 'ar-status is-' + kind;
    var detail = error ? '（' + escapeHtml(_agentRunErrorMessage(error)) + '）' : '';
    el.innerHTML = '<i class="bi bi-exclamation-triangle" aria-hidden="true"></i>' +
        '<div class="ar-status-body"><span>' + escapeHtml(message) + detail + '</span>' +
        '<button type="button" class="btn btn-link btn-sm p-0 ar-copy-link" onclick="retryLoadAgentRuns()">' +
        '<i class="bi bi-arrow-clockwise" aria-hidden="true"></i><span>重试</span></button></div>';
}

function retryLoadAgentRuns() {
    loadAgentRuns(_agentRunsPage);
}

async function loadAgentRuns(page) {
    if (page) _agentRunsPage = Math.max(1, Number(page) || 1);
    var tbody = document.querySelector('#agent-runs-table tbody');
    if (!tbody) return;
    var wrap = document.getElementById('agent-runs-table-wrap');
    var empty = document.getElementById('agent-runs-empty');
    var serial = ++_agentRunsRequestSerial;
    _setAgentRunsStatus('', '');
    setAppTableLoading(true, 'agent-runs-table-wrap');
    try {
        var data = await apiFetch('/api/agent/runs?' + _agentRunsFilterParams().toString());
        if (serial !== _agentRunsRequestSerial) return;
        var items = data && Array.isArray(data.items) ? data.items : [];
        _agentRunsPage = Number(data && data.page) || _agentRunsPage;
        if (!items.length) {
            tbody.innerHTML = '';
            if (wrap) wrap.classList.add('is-hidden');
            if (empty) empty.classList.remove('is-hidden');
        } else {
            tbody.innerHTML = items.map(_agentRunRowHtml).join('');
            if (wrap) wrap.classList.remove('is-hidden');
            if (empty) empty.classList.add('is-hidden');
            replayAppTableAnimation('agent-runs-table-wrap');
        }
        renderAppPagination({
            total: Number(data && data.total) || 0,
            currentPage: Number(data && data.page) || 1,
            limit: Number(data && data.page_size) || _agentRunsPageSize,
            onPageChange: loadAgentRuns,
        });
    } catch (error) {
        if (serial !== _agentRunsRequestSerial) return;
        console.error('加载运行列表失败:', error);
        tbody.innerHTML = '';
        if (wrap) wrap.classList.add('is-hidden');
        if (empty) empty.classList.add('is-hidden');
        _setAgentRunsStatus('error', '加载运行列表失败，请稍后重试', error);
        renderAppPagination({
            total: 0,
            currentPage: 1,
            limit: _agentRunsPageSize,
            onPageChange: loadAgentRuns,
        });
    } finally {
        if (serial === _agentRunsRequestSerial) {
            setAppTableLoading(false, 'agent-runs-table-wrap');
        }
    }
}

/* ===== 详情：顶部结论 + 元数据 + 错误块 ===== */

function _agentRunTone(status) {
    var meta = _AGENT_RUN_STATUS_META[status];
    return meta ? meta.tone : 'neutral';
}

function _agentRunSummaryHtml(run) {
    run = run || {};
    var status = run.status || '';
    var meta = _AGENT_RUN_STATUS_META[status] || {
        label: String(status || '未知'),
        badge: 'bg-light text-dark',
        tone: 'neutral',
        icon: 'bi-question-circle',
    };
    var reason = _agentRunStopReasonLabel(run.stop_reason);
    var err = run.last_error ? String(run.last_error) : '';
    var errLine = _agentRunErrorFirstLine(err, 160);
    // 状态已由左侧徽标给出，结论行只补原因/错误摘要，避免「失败 · 失败」重复。
    var text;
    if (status === 'failed') {
        text = (reason && errLine) ? reason + '：' + errLine : (errLine || reason || '执行失败');
    } else if (status === 'succeeded') {
        text = reason || '正常结束';
    } else if (status === 'processing') {
        text = '正在执行，结果尚未写入';
    } else if (status === 'pending') {
        text = '等待执行，尚未开始';
    } else if (status === 'cancelled') {
        text = reason || '已取消';
    } else {
        text = reason || '状态未知';
    }
    var titleAttr = status === 'failed' && err ? ' title="' + escapeHtml(err) + '"' : '';
    var iconHtml = status === 'processing'
        ? '<span class="spinner-border spinner-border-sm ar-summary-spinner" aria-hidden="true"></span>'
        : '<i class="bi ' + meta.icon + '" aria-hidden="true"></i>';
    var facts = [
        ['任务', _agentRunTaskTypeLabel(run.task_type)],
        ['耗时', _agentRunDurationLabel(run.started_at, run.ended_at, status)],
        ['Tokens', String(Number(run.total_tokens) || 0)],
    ];
    return (
        '<span class="badge rounded-pill ' + meta.badge + '">' + iconHtml +
            '<span class="ar-summary-badge-text">' + meta.label + '</span></span>' +
        '<span class="ar-summary-text"' + titleAttr + '>' + escapeHtml(text) + '</span>' +
        '<span class="ar-summary-facts">' + facts.map(function (pair) {
            return '<span class="ar-summary-fact"><span class="ar-summary-fact-label">' +
                pair[0] + '</span>' + escapeHtml(pair[1]) + '</span>';
        }).join('') + '</span>'
    );
}

function _agentRunApplySummary(run) {
    var el = document.getElementById('agent-run-detail-summary');
    if (!el) return;
    el.className = 'ar-summary ar-summary--' + _agentRunTone(run && run.status);
    el.innerHTML = _agentRunSummaryHtml(run);
}

function _agentRunApplySummaryError(message) {
    var el = document.getElementById('agent-run-detail-summary');
    if (!el) return;
    el.className = 'ar-summary ar-summary--danger';
    el.innerHTML = '<span class="badge rounded-pill bg-danger">' +
        '<i class="bi bi-exclamation-triangle" aria-hidden="true"></i>' +
        '<span class="ar-summary-badge-text">加载失败</span></span>' +
        '<span class="ar-summary-text" title="' + escapeHtml(message) + '">无法加载运行详情：' +
        escapeHtml(message) + '</span>';
}

/** 运行元数据：事实行 + last_error（失败=错误详情；非失败=历史错误提示）。 */
function renderAgentRunMeta(run) {
    run = run || {};
    var status = run.status || '';
    var isFailed = status === 'failed';
    var err = run.last_error ? String(run.last_error) : '';
    var facts = [
        ['任务', escapeHtml(_agentRunTaskTypeLabel(run.task_type))],
        ['结束原因', escapeHtml(_agentRunStopReasonLabel(run.stop_reason) || '—')],
        ['耗时', escapeHtml(_agentRunDurationLabel(run.started_at, run.ended_at, status))],
        ['尝试', (Number(run.attempts) || 0) + ' / ' + (Number(run.total_attempts) || 0)],
        ['Tokens', String(Number(run.total_tokens) || 0)],
        ['关联记录', run.sync_record_id == null ? '—' : escapeHtml(String(run.sync_record_id))],
        ['业务键', run.business_key
            ? '<code class="ar-code">' + escapeHtml(String(run.business_key)) + '</code>'
            : '—'],
        ['创建时间', escapeHtml(_agentRunTimeLabel(run.created_at))],
        ['开始时间', escapeHtml(_agentRunStartLabel(run))],
        ['结束时间', escapeHtml(_agentRunEndLabel(run))],
    ];
    var html = '<div class="ar-facts">' + facts.map(function (kv) {
        return '<span class="ar-fact"><span class="ar-fact-label">' + kv[0] +
            '</span><span class="ar-fact-value">' + kv[1] + '</span></span>';
    }).join('') + '</div>';

    if (err) {
        var title = '历史错误（仅供参考）';
        if (isFailed) {
            title = '错误详情';
        } else if (_agentRunIsActiveStatus(status)) {
            title = status === 'processing'
                ? '历史错误（当前仍在运行，仅供参考）'
                : '历史错误（当前仍在等待，仅供参考）';
        } else if (status === 'succeeded') {
            title = '历史错误（本次运行已成功）';
        } else if (status === 'cancelled') {
            title = '历史错误（仅供参考）';
        }
        var icon = isFailed ? 'bi-exclamation-triangle' : 'bi-info-circle';
        var preview = _agentRunErrorPreview(err, 200);
        var expandable = err.length > 200;
        var toggleBtn = expandable
            ? '<button type="button" class="btn btn-link btn-sm p-0 ar-copy-link" id="agent-run-error-toggle"' +
              ' aria-expanded="false" onclick="toggleAgentRunError(this)">' +
              '<i class="bi bi-chevron-down ar-toggle-icon" aria-hidden="true"></i><span>展开全文</span></button>'
            : '';
        var copyBtn = '<button type="button" class="btn btn-link btn-sm p-0 ar-copy-link"' +
            ' onclick="copyAgentRunError(this)">' +
            '<i class="bi bi-clipboard" aria-hidden="true"></i><span>复制</span></button>';
        html += '<div class="ar-error-block ' + (isFailed ? 'is-error' : 'is-note') +
            '" role="' + (isFailed ? 'alert' : 'note') + '">' +
            '<div class="ar-error-head">' +
                '<span class="ar-error-title"><i class="bi ' + icon + '" aria-hidden="true"></i>' +
                    title + '</span>' +
                '<span class="ar-error-actions">' + toggleBtn + copyBtn + '</span>' +
            '</div>' +
            '<div id="agent-run-meta-error" class="ar-error-text" data-expanded="0">' +
                escapeHtml(preview) + '</div>' +
            '</div>';
    }
    return html;
}

/** last_error 展开 / 收起（全文已在 run 元数据中，无需额外请求）。 */
function toggleAgentRunError(btn) {
    var run = _agentRunDetailCurrent || {};
    var el = document.getElementById('agent-run-meta-error');
    if (!el) return;
    var full = String(run.last_error || '');
    if (!full) return;
    var labelEl = btn && btn.querySelector ? btn.querySelector('span') : null;
    if (el.dataset.expanded === '1') {
        el.textContent = _agentRunErrorPreview(full);
        el.dataset.expanded = '0';
        if (btn) btn.setAttribute('aria-expanded', 'false');
        if (labelEl) labelEl.textContent = '展开全文';
        else if (btn) btn.textContent = '展开全文';
    } else {
        el.textContent = full;
        el.dataset.expanded = '1';
        if (btn) btn.setAttribute('aria-expanded', 'true');
        if (labelEl) labelEl.textContent = '收起';
        else if (btn) btn.textContent = '收起';
    }
}

function copyAgentRunError(btn) {
    var run = _agentRunDetailCurrent || {};
    var text = String(run.last_error || '');
    if (!text) {
        showAlert('没有可复制的错误信息', 'warning', 2500);
        return;
    }
    _agentRunCopyText(text, btn);
}

/* ===== 剪贴板与按钮反馈 ===== */

async function _agentRunCopyText(text, btn) {
    var value = text == null ? '' : String(text);
    if (!value) {
        showAlert('没有可复制的内容', 'warning', 2500);
        return false;
    }
    var ok = false;
    try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(value);
            ok = true;
        }
    } catch (e) {
        ok = false;
    }
    if (!ok) {
        try {
            var area = document.createElement('textarea');
            area.value = value;
            area.setAttribute('readonly', '');
            area.style.position = 'fixed';
            area.style.top = '-1000px';
            area.style.opacity = '0';
            document.body.appendChild(area);
            area.focus();
            area.select();
            ok = document.execCommand('copy');
            document.body.removeChild(area);
        } catch (e2) {
            ok = false;
        }
    }
    if (ok) {
        showAlert('已复制到剪贴板', 'success', 1800);
        _agentRunCopyFeedback(btn, '已复制', true);
    } else {
        showAlert('复制失败，请手动选择文本复制', 'warning', 2500);
        _agentRunCopyFeedback(btn, '复制失败', false);
    }
    return ok;
}

function _agentRunCopyFeedback(btn, label, ok) {
    if (!btn || !btn.querySelector) return;
    var labelEl = btn.querySelector('span');
    if (!labelEl) return;
    if (!btn.dataset.copyLabel) btn.dataset.copyLabel = labelEl.textContent || '复制';
    if (btn._agentRunCopyTimer) clearTimeout(btn._agentRunCopyTimer);
    labelEl.textContent = label;
    btn.classList.toggle('is-copied', !!ok);
    btn.classList.toggle('is-copy-failed', !ok);
    btn._agentRunCopyTimer = setTimeout(function () {
        btn._agentRunCopyTimer = null;
        labelEl.textContent = btn.dataset.copyLabel || '复制';
        btn.classList.remove('is-copied', 'is-copy-failed');
    }, 1600);
}

async function copyAgentRunStepText(btn) {
    var panel = btn && btn.closest ? btn.closest('details.ar-step-panel') : null;
    if (!panel) return;
    var runId = panel.dataset.runId || '';
    var spanId = panel.dataset.spanId || '';
    if (!runId || !spanId) {
        showAlert('没有可复制的步骤内容', 'warning', 2500);
        return;
    }
    if (panel.dataset.detailState !== 'loaded' && typeof loadAgentRunStepDetail === 'function') {
        try { await loadAgentRunStepDetail(panel); } catch (e) { /* 失败时退回预览文本 */ }
    }
    var text = typeof getAgentRunStepCopyText === 'function'
        ? getAgentRunStepCopyText(runId, spanId)
        : '';
    if (!text) {
        showAlert('没有可复制的步骤内容', 'warning', 2500);
        return;
    }
    await _agentRunCopyText(text, btn);
}

function copyAgentRunPayload(btn) {
    var raw = document.getElementById('agent-run-raw');
    if (raw && !raw.open) raw.open = true;
    if (!_agentRunDetailDone) {
        showAlert('原始载荷仍在加载，请稍后再试', 'warning', 2500);
        return;
    }
    var text = _agentRunRawText();
    if (!text) {
        showAlert('没有可复制的原始载荷', 'warning', 2500);
        return;
    }
    _agentRunCopyText(text, btn);
}

/* ===== 原始载荷（按需生成） ===== */

function _agentRunRawPayload() {
    var payload = {
        run: _agentRunDetailCurrent,
        steps: Array.isArray(_agentRunDetailSteps) ? _agentRunDetailSteps : [],
    };
    if (_agentRunDetailErrors.run || _agentRunDetailErrors.steps) {
        payload.errors = {};
        if (_agentRunDetailErrors.run) {
            payload.errors.run = _agentRunErrorMessage(_agentRunDetailErrors.run);
        }
        if (_agentRunDetailErrors.steps) {
            payload.errors.steps = _agentRunErrorMessage(_agentRunDetailErrors.steps);
        }
    }
    return payload;
}

function _agentRunRawText() {
    if (!_agentRunDetailRunId || !_agentRunDetailDone) return '';
    try {
        return JSON.stringify(_agentRunRawPayload(), null, 2);
    } catch (e) {
        return '';
    }
}

function _renderAgentRunRawJson() {
    var raw = document.getElementById('agent-run-raw');
    var pre = document.getElementById('agent-run-raw-json');
    if (!raw || !pre || !raw.open) return;
    if (!_agentRunDetailDone) {
        pre.textContent = '正在加载运行记录与步骤…';
        return;
    }
    pre.textContent = _agentRunRawText() || '生成原始载荷失败';
}

/* ===== 展开状态 / 滚动位置持久化 ===== */

function _agentRunReadExpandedState(runId) {
    var raw = _agentRunStoreGet(_AGENT_RUN_EXPAND_PREFIX + runId);
    if (!raw) return null;
    try {
        var parsed = JSON.parse(raw);
        return parsed && typeof parsed === 'object' ? parsed : null;
    } catch (e) {
        return null;
    }
}

function _agentRunSaveExpandedState(runId) {
    runId = runId || _agentRunDetailRunId;
    if (!runId) return;
    var panels = document.querySelectorAll('#agent-run-detail-steps details.ar-step-panel');
    if (!panels.length) return;
    var map = {};
    Array.prototype.forEach.call(panels, function (panel) {
        var key = panel.dataset.stepKey || panel.dataset.spanId || '';
        if (key) map[key] = !!panel.open;
    });
    _agentRunStoreSet(_AGENT_RUN_EXPAND_PREFIX + runId, JSON.stringify(map));
}

function _agentRunReadRawState(runId) {
    return _agentRunStoreGet(_AGENT_RUN_RAW_PREFIX + runId) === '1';
}

function _agentRunSaveRawState(runId) {
    runId = runId || _agentRunDetailRunId;
    if (!runId) return;
    var raw = document.getElementById('agent-run-raw');
    if (!raw) return;
    _agentRunStoreSet(_AGENT_RUN_RAW_PREFIX + runId, raw.open ? '1' : '0');
}

function _agentRunScrollGet(runId) {
    if (Object.prototype.hasOwnProperty.call(_agentRunScrollByRun, runId)) {
        return _agentRunScrollByRun[runId];
    }
    var raw = _agentRunStoreGet(_AGENT_RUN_SCROLL_PREFIX + runId);
    var value = raw != null ? Number(raw) : 0;
    return isFinite(value) && value > 0 ? value : 0;
}

function _agentRunSaveScroll(runId) {
    runId = runId || _agentRunDetailRunId;
    var content = document.getElementById('agent-run-detail-content');
    if (!runId || !content) return;
    var top = Math.max(0, Math.round(content.scrollTop || 0));
    _agentRunScrollByRun[runId] = top;
    _agentRunStoreSet(_AGENT_RUN_SCROLL_PREFIX + runId, String(top));
}

function _agentRunRestoreScroll(runId) {
    var content = document.getElementById('agent-run-detail-content');
    if (!content || !runId || runId !== _agentRunDetailRunId) return;
    content.scrollTop = _agentRunScrollGet(runId);
}

function _agentRunPersistScroll(runId) {
    runId = runId || _agentRunDetailRunId;
    if (!runId) return;
    _agentRunSaveScroll(runId);
    _agentRunSaveExpandedState(runId);
    _agentRunSaveRawState(runId);
}

function _bindAgentRunDetailScroll() {
    var content = document.getElementById('agent-run-detail-content');
    if (!content || content.dataset.arScrollBound === '1') return;
    content.dataset.arScrollBound = '1';
    content.addEventListener('scroll', function () {
        if (_agentRunScrollTimer) clearTimeout(_agentRunScrollTimer);
        _agentRunScrollTimer = setTimeout(function () {
            _agentRunScrollTimer = null;
            _agentRunSaveScroll();
        }, 120);
    }, { passive: true });
}

/* ===== 详情弹窗加载与交互 ===== */

function _agentRunRenderShell(runId) {
    var content = document.getElementById('agent-run-detail-content');
    if (!content) return null;
    var rawOpen = _agentRunReadRawState(runId);
    content.innerHTML =
        '<div id="agent-run-detail-summary" class="ar-summary ar-summary--neutral is-loading" aria-live="polite">' +
            '<span class="ar-summary-loading">' +
                '<span class="spinner-border spinner-border-sm" aria-hidden="true"></span>' +
                '<span>正在加载运行详情…</span>' +
            '</span>' +
        '</div>' +
        '<div id="agent-run-detail-meta"></div>' +
        '<div id="agent-run-detail-steps">' +
            '<div class="ar-detail-loading">' +
                '<span class="spinner-border spinner-border-sm" aria-hidden="true"></span>' +
                '<span>正在加载执行步骤…</span>' +
            '</div>' +
        '</div>' +
        '<details class="ar-raw" id="agent-run-raw" data-run-id="' + escapeHtml(runId) + '"' +
            (rawOpen ? ' open' : '') + '>' +
            '<summary class="ar-raw-summary">' +
                '<span class="ar-raw-title"><i class="bi bi-braces" aria-hidden="true"></i>原始载荷' +
                    '<span class="ar-raw-hint">运行与步骤 JSON，按需展开生成</span></span>' +
                '<span class="ar-step-chevron" aria-hidden="true"><i class="bi bi-chevron-down"></i></span>' +
            '</summary>' +
            '<div class="ar-raw-body">' +
                '<div class="ar-raw-toolbar">' +
                    '<span class="ar-section-hint">长文本自动换行；复制即可获得完整 JSON。</span>' +
                    '<button type="button" class="btn btn-link btn-sm p-0 ar-copy-link"' +
                        ' onclick="copyAgentRunPayload(this)">' +
                        '<i class="bi bi-clipboard" aria-hidden="true"></i><span>复制 JSON</span></button>' +
                '</div>' +
                '<pre class="ar-raw-json" id="agent-run-raw-json" tabindex="0">展开后生成…</pre>' +
            '</div>' +
        '</details>';
    _bindAgentRunDetailScroll();
    _bindAgentRunRawToggle();
    if (rawOpen) _renderAgentRunRawJson();
    return content;
}

function _bindAgentRunRawToggle() {
    var raw = document.getElementById('agent-run-raw');
    if (!raw || raw.dataset.bound === '1') return;
    raw.dataset.bound = '1';
    raw.addEventListener('toggle', function () {
        if (raw.dataset.runId !== _agentRunDetailRunId) return;
        _agentRunSaveRawState(_agentRunDetailRunId);
        if (raw.open) _renderAgentRunRawJson();
    });
}

function _agentRunActivateTimeline(runId) {
    var stepsEl = document.getElementById('agent-run-detail-steps');
    if (!stepsEl) return;
    var panels = stepsEl.querySelectorAll('details.ar-step-panel');
    Array.prototype.forEach.call(panels, function (panel) {
        if (panel.dataset.bound === '1') return;
        panel.dataset.bound = '1';
        panel.addEventListener('toggle', function () {
            if (panel.dataset.runId !== _agentRunDetailRunId) return;
            _agentRunSaveExpandedState(runId);
            if (panel.open && typeof loadAgentRunStepDetail === 'function') {
                loadAgentRunStepDetail(panel);
            }
        });
        if (panel.open && typeof loadAgentRunStepDetail === 'function') {
            loadAgentRunStepDetail(panel);
        }
    });
}

function _agentRunRenderDetailSteps(runId, seq) {
    if (runId !== _agentRunDetailRunId || seq !== _agentRunDetailRequestSeq) return;
    var stepsEl = document.getElementById('agent-run-detail-steps');
    if (!stepsEl) return;
    var expandedMap = _agentRunReadExpandedState(runId);
    var timelineHtml = typeof renderAgentRunTimeline === 'function'
        ? renderAgentRunTimeline(_agentRunDetailSteps, runId, { expandedMap: expandedMap })
        : '<div class="ar-inline-error" role="alert">时间线组件未加载</div>';
    stepsEl.innerHTML =
        '<div class="ar-section-head">' +
            '<h5 class="ar-section-title">执行时间线</h5>' +
            '<span class="ar-section-hint">默认展开首个失败步骤；展开步骤按需加载完整内容</span>' +
        '</div>' +
        '<div class="ar-timeline">' + timelineHtml + '</div>';
    _agentRunActivateTimeline(runId);
    _agentRunRestoreScroll(runId);
}

async function _loadAgentRunDetail(runId) {
    if (!runId) return;
    var seq = ++_agentRunDetailRequestSeq;
    _agentRunDetailRunId = runId;
    _agentRunDetailCurrent = null;
    _agentRunDetailSteps = [];
    _agentRunDetailErrors = { run: null, steps: null };
    _agentRunDetailDone = false;

    _agentRunRenderShell(runId);
    _agentRunRestoreScroll(runId);

    var runPromise = apiFetch('/api/agent/runs/' + encodeURIComponent(runId))
        .then(function (data) { return { ok: true, data: data }; })
        .catch(function (error) { return { ok: false, error: error }; });
    var stepsPromise = apiFetch('/api/agent/runs/' + encodeURIComponent(runId) + '/steps')
        .then(function (data) { return { ok: true, data: data }; })
        .catch(function (error) { return { ok: false, error: error }; });

    var results = await Promise.all([runPromise, stepsPromise]);
    if (seq !== _agentRunDetailRequestSeq || runId !== _agentRunDetailRunId) return;
    var runResult = results[0];
    var stepsResult = results[1];

    if (runResult.ok) {
        _agentRunDetailCurrent = runResult.data || {};
        _agentRunApplySummary(_agentRunDetailCurrent);
        var metaEl = document.getElementById('agent-run-detail-meta');
        if (metaEl) metaEl.innerHTML = renderAgentRunMeta(_agentRunDetailCurrent);
    } else {
        _agentRunDetailCurrent = null;
        _agentRunDetailErrors.run = runResult.error || new Error('加载失败');
        var runMsg = _agentRunErrorMessage(runResult.error);
        _agentRunApplySummaryError(runMsg);
        var metaErrEl = document.getElementById('agent-run-detail-meta');
        if (metaErrEl) {
            metaErrEl.innerHTML = '<div class="ar-inline-error" role="alert">' +
                '<i class="bi bi-exclamation-triangle" aria-hidden="true"></i>' +
                '<div class="ar-inline-error-body"><span>加载运行信息失败：' +
                escapeHtml(runMsg) + '</span>' +
                '<button type="button" class="btn btn-link btn-sm p-0 ar-copy-link"' +
                    ' onclick="retryAgentRunDetail()">' +
                    '<i class="bi bi-arrow-clockwise" aria-hidden="true"></i><span>重试</span></button>' +
                '</div></div>';
        }
        console.error('加载运行详情失败:', runResult.error);
    }

    if (stepsResult.ok) {
        _agentRunDetailSteps = Array.isArray(stepsResult.data) ? stepsResult.data : [];
        _agentRunRenderDetailSteps(runId, seq);
    } else {
        _agentRunDetailErrors.steps = stepsResult.error || new Error('加载失败');
        var stepsErrEl = document.getElementById('agent-run-detail-steps');
        if (stepsErrEl) {
            stepsErrEl.innerHTML = '<div class="ar-inline-error" role="alert">' +
                '<i class="bi bi-exclamation-triangle" aria-hidden="true"></i>' +
                '<div class="ar-inline-error-body"><span>加载执行步骤失败：' +
                escapeHtml(_agentRunErrorMessage(stepsResult.error)) + '</span>' +
                '<button type="button" class="btn btn-link btn-sm p-0 ar-copy-link"' +
                    ' onclick="retryAgentRunDetail()">' +
                    '<i class="bi bi-arrow-clockwise" aria-hidden="true"></i><span>重试</span></button>' +
                '</div></div>';
        }
        console.error('加载运行步骤失败:', stepsResult.error);
    }

    _agentRunDetailDone = true;
    if (runId !== _agentRunDetailRunId) return;
    _renderAgentRunRawJson();
    _agentRunRestoreScroll(runId);
}

function retryAgentRunDetail() {
    if (!_agentRunDetailRunId) return;
    _agentRunSaveScroll(_agentRunDetailRunId);
    _loadAgentRunDetail(_agentRunDetailRunId);
}

async function openAgentRunDetail(runId) {
    if (!runId) return;
    if (_agentRunDetailRunId && _agentRunDetailRunId !== runId) _agentRunPersistScroll();
    var label = document.getElementById('agent-run-detail-id');
    if (label) label.textContent = runId;
    _loadAgentRunDetail(runId);
    showModal('agentRunDetailModal');
    _agentRunRestoreScroll(runId);
}

/** 刷新按钮：刷新列表；详情弹窗打开时一并刷新同一运行并保留展开/滚动位置。 */
async function refreshAgentRuns() {
    var modalEl = document.getElementById('agentRunDetailModal');
    var detailOpen = !!(modalEl && modalEl.classList.contains('show'));
    var detailRunId = _agentRunDetailRunId;
    if (detailOpen && detailRunId) _agentRunPersistScroll();
    var jobs = [loadAgentRuns(_agentRunsPage)];
    if (detailOpen && detailRunId) jobs.push(_loadAgentRunDetail(detailRunId));
    await Promise.all(jobs);
}

function clearAgentRunFilters() {
    clearFilters(
        ['filter-status', 'filter-task-type', { id: 'filter-days', value: AGENT_RUNS_DEFAULT_DAYS }]
    );
    var empty = { status: '', task_type: '', days: AGENT_RUNS_DEFAULT_DAYS };
    writeAgentRunDraftToControls(empty);
    updateAgentRunSheetCounts(empty);
    if (isAgentRunsMobile()) return;
    commitAgentRunDraft();
}

document.addEventListener('DOMContentLoaded', function () {
    var modalEl = document.getElementById('agentRunDetailModal');
    if (modalEl) {
        modalEl.addEventListener('hidden.bs.modal', function () {
            _agentRunPersistScroll();
        });
    }
    bindAgentRunFilterEvents();
    _agentRunsCommitted = getAgentRunDraftFromControls();
    updateAgentRunFilterUI();
    loadAgentRuns(1);
});

window.loadAgentRuns = loadAgentRuns;
window.openAgentRunDetail = openAgentRunDetail;
window.clearAgentRunFilters = clearAgentRunFilters;
window.applyAgentRunFilters = applyAgentRunFilters;
window.cancelAgentRunFilterSheet = cancelAgentRunFilterSheet;
window.toggleAgentRunError = toggleAgentRunError;
window.copyAgentRunError = copyAgentRunError;
window.refreshAgentRuns = refreshAgentRuns;
window.retryLoadAgentRuns = retryLoadAgentRuns;
window.retryAgentRunDetail = retryAgentRunDetail;
window.agentRunRowKeydown = agentRunRowKeydown;
window.copyAgentRunStepText = copyAgentRunStepText;
window.copyAgentRunPayload = copyAgentRunPayload;
