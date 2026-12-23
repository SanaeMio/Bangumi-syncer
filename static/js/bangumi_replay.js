/**
 * /bangumi-replay 待同步队列页：队列列表（筛选 / 分页 / 刷新）、调度器状态、
 * 手动补发（单条 / 全队列）、删除与任务详情弹窗。
 *
 * 任务详情弹窗是页面自带的 #replayDetailModal（结构化任务信息 + 可折叠的原始 JSON），
 * 与 base.html 的 #recordDetailModal（records-detail.js 的同步记录详情）是两套东西，
 * 函数名 showReplayDetail 与 records 页的 showRecordDetail 刻意区分开。
 *
 * 约定：
 * - 所有错误/结果除页内持久反馈（#replay-feedback / #replay-detail-feedback）外不再只靠 Toast；
 * - 批量补发作用于服务端整个待补发队列（最多 20 条），不受当前状态筛选影响；
 * - 单条补发/删除只作用于当前任务；失败保留可处理项与重试入口。
 */
let currentPage = 1;
const pageLimit = APP_TABLE_PAGE_SIZE;

const REPLAY_COLSPAN = 6;
const REPLAY_MOBILE_QUERY = '(max-width: 991.98px)';
const REPLAY_STATUS_VALUES = { pending: true, synced: true, abandoned: true };

var _replayCommitted = { status: '' };
var _replaySheetPrevFocus = null;

let _queueSeq = 0;              // 请求序号：丢弃过期的队列响应
let _queueLoading = false;
let _lastQueueRecords = new Map(); // id -> record（当前列表已知记录，用于确认文案）
let _detailRecordId = null;     // 当前详情弹窗对应的任务 id
let _detailRecordCache = null;
let _detailTriggerEl = null;    // 打开详情前的焦点元素
let _detailPendingFocus = null; // 详情内删除成功后的待恢复焦点：{ recordId }
let _singleInFlight = new Set();
let _deleteInFlight = new Set();
let _batchBusy = false;
let _probeInFlight = false;

document.addEventListener('DOMContentLoaded', function () {
    bindAppTableMobileRowClick('#replay-queue-table', function (recordId) {
        showReplayDetail(recordId);
    });
    bindReplayFilterEvents();
    _replayCommitted = getReplayDraftFromControls();
    updateReplayFilterUI();
    document.addEventListener('hidden.bs.modal', _onReplayDetailHidden);
    loadQueue();
    loadStatus();
});

// ---------------------------------------------------------------------------
// 小工具
// ---------------------------------------------------------------------------

function _statusLabel(status) {
    const map = { '': '全部', pending: '待补发', synced: '已同步', abandoned: '已放弃' };
    const key = status == null ? '' : String(status);
    return map[key] || key;
}

function isReplayMobile() {
    return !!(window.matchMedia && window.matchMedia(REPLAY_MOBILE_QUERY).matches);
}

function _normalizeReplayStatus(value) {
    const status = String(value == null ? '' : value);
    return REPLAY_STATUS_VALUES[status] ? status : '';
}

function getReplayDraftFromControls() {
    const statusEl = document.getElementById('filter-status');
    return { status: _normalizeReplayStatus(statusEl ? statusEl.value : '') };
}

function writeReplayDraftToControls(state) {
    const statusEl = document.getElementById('filter-status');
    if (statusEl) statusEl.value = _normalizeReplayStatus(state && state.status);
}

function sameReplayFilterState(a, b) {
    return _normalizeReplayStatus(a && a.status) === _normalizeReplayStatus(b && b.status);
}

function _replayOptionLabel(selectId, value) {
    if (!value) return '';
    const select = document.getElementById(selectId);
    if (select && select.options) {
        for (let i = 0; i < select.options.length; i++) {
            if (select.options[i].value === value) {
                return String(select.options[i].textContent || '').trim();
            }
        }
    }
    return _statusLabel(value);
}

function _replayActiveFilterCount(state) {
    return (state && state.status) ? 1 : 0;
}

function updateReplaySheetCounts(state) {
    const count = _replayActiveFilterCount(state);
    const sheetCount = document.getElementById('replay-sheet-count');
    if (sheetCount) {
        sheetCount.textContent = String(count);
        sheetCount.classList.toggle('is-hidden', count === 0);
    }
    const trigger = document.getElementById('replay-sheet-open');
    if (trigger) {
        trigger.setAttribute(
            'aria-label',
            count ? `打开筛选面板，当前 ${count} 个条件已生效` : '打开筛选面板'
        );
    }
}

function updateReplayActiveFilterChips() {
    const box = document.getElementById('replay-active-filters');
    if (!box) return;
    const status = _replayCommitted.status;
    if (!status) {
        box.innerHTML = '';
        box.classList.add('is-hidden');
        return;
    }
    const label = escapeHtml('状态：' + _replayOptionLabel('filter-status', status));
    box.innerHTML = `<button type="button" class="rp-active-chip" data-filter-key="status" `
        + `aria-label="移除已生效条件：${label}" title="移除该条件">`
        + `<span class="rp-active-chip__label">${label}</span>`
        + `<i class="bi bi-x-lg" aria-hidden="true"></i></button>`;
    box.classList.remove('is-hidden');
}

function updateReplayFilterUI() {
    updateReplaySheetCounts(_replayCommitted);
    updateReplayActiveFilterChips();
}

function commitReplayDraft() {
    const draft = getReplayDraftFromControls();
    const changed = !sameReplayFilterState(draft, _replayCommitted);
    _replayCommitted = draft;
    updateReplayFilterUI();
    if (!changed) return false;
    loadQueue(1);
    return true;
}

function onReplayFilterControlChange() {
    const draft = getReplayDraftFromControls();
    writeReplayDraftToControls(draft);
    if (isReplayMobile()) {
        updateReplaySheetCounts(draft);
        return;
    }
    commitReplayDraft();
}

function applyReplayFilters() {
    const wasMobile = isReplayMobile();
    const changed = commitReplayDraft();
    if (wasMobile) closeReplayFilterSheet({ restoreFocus: true });
    return changed;
}

function resetReplayFiltersAndReload() {
    writeReplayDraftToControls({ status: '' });
    _replayCommitted = { status: '' };
    updateReplayFilterUI();
    if (isReplayMobile() && document.body.classList.contains('rp-filters-open')) {
        closeReplayFilterSheet({ restoreFocus: true });
    }
    loadQueue(1);
}

function onReplayActiveFilterClick(event) {
    const button = event.target && event.target.closest
        ? event.target.closest('[data-filter-key]')
        : null;
    if (!button) return;
    const key = button.dataset.filterKey;
    if (key === 'all' || key === 'status') {
        resetReplayFiltersAndReload();
    }
}

function getReplaySheetFocusable(card) {
    const nodes = card.querySelectorAll(
        'a[href], button:not([disabled]):not([tabindex="-1"]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    );
    const out = [];
    for (let i = 0; i < nodes.length; i++) {
        if (nodes[i].offsetParent !== null) out.push(nodes[i]);
    }
    return out;
}

function onReplaySheetKeydown(event) {
    if (!document.body.classList.contains('rp-filters-open')) return;
    if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        cancelReplayFilterSheet();
        return;
    }
    if (event.key !== 'Tab') return;
    const card = document.getElementById('replay-filter-card');
    if (!card) return;
    const focusables = getReplaySheetFocusable(card);
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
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

function openReplayFilterSheet() {
    if (!isReplayMobile()) return;
    if (document.body.classList.contains('rp-filters-open')) return;
    const card = document.getElementById('replay-filter-card');
    const trigger = document.getElementById('replay-sheet-open');
    if (!card) return;
    _replaySheetPrevFocus = document.activeElement instanceof HTMLElement
        ? document.activeElement
        : trigger;
    writeReplayDraftToControls(_replayCommitted);
    updateReplaySheetCounts(_replayCommitted);
    document.body.classList.add('rp-filters-open', 'rp-sheet-lock');
    if (trigger) trigger.setAttribute('aria-expanded', 'true');
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-modal', 'true');
    card.setAttribute('aria-label', '筛选条件');
    document.addEventListener('keydown', onReplaySheetKeydown, true);
    const firstSelect = document.getElementById('filter-status');
    setTimeout(function () {
        if (document.body.classList.contains('rp-filters-open')) {
            (firstSelect || card).focus({ preventScroll: true });
        }
    }, 80);
}

function closeReplayFilterSheet(options) {
    const opts = options || {};
    if (!document.body.classList.contains('rp-filters-open')) return;
    document.body.classList.remove('rp-filters-open', 'rp-sheet-lock');
    const card = document.getElementById('replay-filter-card');
    const trigger = document.getElementById('replay-sheet-open');
    if (trigger) trigger.setAttribute('aria-expanded', 'false');
    if (card) {
        card.setAttribute('role', 'region');
        card.removeAttribute('aria-modal');
        card.setAttribute('aria-label', '筛选条件');
    }
    document.removeEventListener('keydown', onReplaySheetKeydown, true);
    const prev = _replaySheetPrevFocus;
    _replaySheetPrevFocus = null;
    if (opts.restoreFocus === false) return;
    const target = prev && document.contains(prev) ? prev : trigger;
    if (target) {
        setTimeout(function () {
            if (!document.body.classList.contains('rp-filters-open')) {
                target.focus({ preventScroll: true });
            }
        }, 0);
    }
}

function cancelReplayFilterSheet() {
    if (!document.body.classList.contains('rp-filters-open')) return;
    writeReplayDraftToControls(_replayCommitted);
    updateReplaySheetCounts(_replayCommitted);
    closeReplayFilterSheet({ restoreFocus: true });
}

function onReplayBreakpointChange(event) {
    if (event.matches) return;
    if (document.body.classList.contains('rp-filters-open')) {
        writeReplayDraftToControls(_replayCommitted);
        updateReplaySheetCounts(_replayCommitted);
        closeReplayFilterSheet({ restoreFocus: false });
    }
}

function bindReplayFilterEvents() {
    const statusEl = document.getElementById('filter-status');
    if (statusEl) statusEl.addEventListener('change', onReplayFilterControlChange);
    const activeBox = document.getElementById('replay-active-filters');
    if (activeBox) activeBox.addEventListener('click', onReplayActiveFilterClick);
    const sheetTrigger = document.getElementById('replay-sheet-open');
    if (sheetTrigger) {
        sheetTrigger.addEventListener('click', function () { openReplayFilterSheet(); });
    }
    const sheetBackdrop = document.getElementById('replay-filter-backdrop');
    if (sheetBackdrop) {
        sheetBackdrop.addEventListener('click', function () { cancelReplayFilterSheet(); });
    }
    const closeBtn = document.querySelector('.rp-filter-close');
    if (closeBtn) {
        closeBtn.addEventListener('click', function () { cancelReplayFilterSheet(); });
    }
    if (!window.matchMedia) return;
    const mq = window.matchMedia(REPLAY_MOBILE_QUERY);
    if (typeof mq.addEventListener === 'function') {
        mq.addEventListener('change', onReplayBreakpointChange);
    } else if (typeof mq.addListener === 'function') {
        mq.addListener(onReplayBreakpointChange);
    }
}

function _seasonEpisodeLabel(record) {
    const season = record && record.season != null && record.season !== '' ? String(record.season).padStart(2, '0') : '--';
    const episode = record && record.episode != null && record.episode !== '' ? String(record.episode).padStart(2, '0') : '--';
    return `S${season}E${episode}`;
}

function _safeFormatDate(value) {
    if (!value) return '—';
    try {
        const out = formatDate(value);
        return out && out !== 'Invalid Date' ? out : String(value);
    } catch (error) {
        return String(value);
    }
}

function _nextStepShort(status) {
    switch (status) {
        case 'pending': return '等待自动重放，或手动补发';
        case 'synced': return '已写入 Bangumi，无需操作';
        case 'abandoned': return '已达重试上限，不再自动补发';
        default: return '查看详情后处理';
    }
}

function _nextStepLong(status) {
    switch (status) {
        case 'pending':
            return '等待补发调度器按 Cron 周期自动重放，或点击「手动补发此任务」立即重试；若 Bangumi API 持续不可达，失败原因会更新、重试次数会累加。';
        case 'synced':
            return '任务已成功写入 Bangumi 并标记为已同步，无需继续操作；如需清理可删除队列记录（不会撤销已写入的进度）。';
        case 'abandoned':
            return '任务已达到最大重试次数，不再自动补发；确认不再需要后可删除任务，若是暂时性故障可先探测 API 后再手动处理。';
        default:
            return '请查看失败原因与任务信息后决定是否重试或删除。';
    }
}

function _findKnownRecord(recordId) {
    const id = Number(recordId);
    if (_lastQueueRecords.has(id)) return _lastQueueRecords.get(id);
    if (_detailRecordCache && Number(_detailRecordCache.id) === id) return _detailRecordCache;
    return null;
}

function _rememberRecord(record) {
    if (!record || record.id == null) return;
    _lastQueueRecords.set(Number(record.id), record);
}

function _forgetKnownRecord(recordId) {
    const id = Number(recordId);
    _lastQueueRecords.delete(id);
    if (_detailRecordCache && Number(_detailRecordCache.id) === id) _detailRecordCache = null;
}

function _findQueueRow(recordId) {
    const id = String(recordId);
    const rows = document.querySelectorAll('#replay-queue-table tr[data-record-id]');
    for (let i = 0; i < rows.length; i++) {
        if (rows[i].dataset.recordId === id) return rows[i];
    }
    return null;
}

function _findNextRecordId(recordId) {
    const rows = document.querySelectorAll('#replay-queue-table tr[data-record-id]');
    const id = String(recordId);
    let idx = -1;
    for (let i = 0; i < rows.length; i++) {
        if (rows[i].dataset.recordId === id) { idx = i; break; }
    }
    if (idx === -1) return null;
    const next = rows[idx + 1] || rows[idx - 1] || null;
    return next ? next.dataset.recordId : null;
}

// ---------------------------------------------------------------------------
// 页内反馈 / 焦点
// ---------------------------------------------------------------------------

function _renderFeedbackInto(el, kind, html, opts) {
    if (!el) return;
    opts = opts || {};
    const iconMap = {
        info: 'info-circle-fill',
        success: 'check-circle-fill',
        warning: 'exclamation-triangle-fill',
        error: 'x-circle-fill',
    };
    const icon = iconMap[kind] || iconMap.info;
    let retry = '';
    if (opts.retryLabel && opts.retry) {
        retry = `<button type="button" class="btn btn-sm btn-outline-secondary rp-feedback__retry" onclick="${opts.retry}"><i class="bi bi-arrow-clockwise me-1" aria-hidden="true"></i>${escapeHtml(String(opts.retryLabel))}</button>`;
    }
    el.className = `rp-feedback is-${kind}`;
    el.innerHTML = `<i class="bi bi-${icon} rp-feedback__icon" aria-hidden="true"></i>`
        + `<div class="rp-feedback__body"><span class="rp-feedback__text">${html}</span>${retry}</div>`;
    el.hidden = false;
    el.dataset.kind = kind;
}

function _setQueueFeedback(kind, html, opts) {
    _renderFeedbackInto(document.getElementById('replay-feedback'), kind, html, opts);
}

function _setDetailFeedback(kind, html, opts) {
    _renderFeedbackInto(document.getElementById('replay-detail-feedback'), kind, html, opts);
}

function _clearDetailFeedback() {
    const el = document.getElementById('replay-detail-feedback');
    if (!el) return;
    el.hidden = true;
    el.innerHTML = '';
    el.className = 'rp-feedback';
    delete el.dataset.kind;
}

function _queueFeedbackVisible() {
    const el = document.getElementById('replay-feedback');
    return !!(el && !el.hidden && el.innerHTML.trim() !== '');
}

function _focusQueueHeading() {
    const heading = document.querySelector('#replay-queue-card .card-header-title');
    if (!heading) return;
    if (!heading.hasAttribute('tabindex')) heading.setAttribute('tabindex', '-1');
    heading.classList.add('rp-focus-anchor');
    try { heading.focus({ preventScroll: true }); } catch (error) { heading.focus(); }
    if (typeof heading.scrollIntoView === 'function') heading.scrollIntoView({ block: 'nearest' });
}

function _focusQueueRow(recordId, preferredSelector) {
    let row = null;
    if (recordId != null && recordId !== '') {
        row = _findQueueRow(recordId);
    }
    if (!row) row = document.querySelector('#replay-queue-table tr[data-record-id]');
    if (row) {
        const candidates = [];
        if (preferredSelector) {
            const preferred = row.querySelector(preferredSelector);
            if (preferred) candidates.push(preferred);
        }
        row.querySelectorAll('button, a').forEach(function (el) { candidates.push(el); });
        for (let i = 0; i < candidates.length; i++) {
            const el = candidates[i];
            if (el.disabled || el.offsetParent === null) continue;
            try { el.focus(); } catch (error) { /* 忽略不可聚焦元素 */ }
            return;
        }
    }
    _focusQueueHeading();
}

function _focusAfterDetailClose() {
    if (!_detailPendingFocus) return;
    const modal = document.getElementById('replayDetailModal');
    if (modal && modal.classList.contains('show')) return; // 关闭动画还没结束
    if (_queueLoading) return; // 等列表刷新完成后再恢复焦点
    const target = _detailPendingFocus;
    _detailPendingFocus = null;
    _focusQueueRow(target.recordId, 'button[data-view-id]');
}

function _onReplayDetailHidden(event) {
    if (!event.target || event.target.id !== 'replayDetailModal') return;
    const pending = _detailPendingFocus;
    const trigger = _detailTriggerEl;
    const detailId = _detailRecordId;
    _detailPendingFocus = null;
    _detailTriggerEl = null;
    _detailRecordId = null;
    // 等 Bootstrap 自己处理完焦点回收后再接管，避免焦点被抢回已移除的触发按钮
    setTimeout(function () {
        if (pending) {
            _detailPendingFocus = pending;
            _focusAfterDetailClose();
            return;
        }
        if (trigger && document.contains(trigger) && typeof trigger.focus === 'function'
            && trigger.offsetParent !== null && !trigger.disabled) {
            try { trigger.focus(); } catch (error) { /* 忽略 */ }
            return;
        }
        if (detailId != null) {
            _focusQueueRow(detailId, 'button[data-view-id]');
        }
    }, 0);
}

// ---------------------------------------------------------------------------
// 队列加载 / 列表渲染
// ---------------------------------------------------------------------------

async function loadQueue(page, opts) {
    opts = opts || {};
    if (page) currentPage = page;
    const seq = ++_queueSeq;
    _queueLoading = true;
    showLoading(true, 'replay-queue-table-wrap');
    const status = _normalizeReplayStatus(_replayCommitted && _replayCommitted.status);
    const params = new URLSearchParams({ page: currentPage, limit: pageLimit });
    if (status) params.append('status', status);
    try {
        const data = await apiFetch('/api/bangumi_replay/queue?' + params);
        if (seq !== _queueSeq) return;
        if (data && data.status === 'success') {
            const payload = data.data || {};
            const records = payload.records || [];
            const total = Number(payload.total) || 0;
            // 当前页被删空但总数仍有：回退到最后一页，避免停在空页
            if (records.length === 0 && total > 0 && currentPage > 1) {
                currentPage = Math.max(1, Math.ceil(total / pageLimit));
                await loadQueue(currentPage, opts);
                return;
            }
            displayQueue(records, status);
            renderAppPagination({
                total: total,
                currentPage: currentPage,
                limit: pageLimit,
                onPageChange: function (nextPage) { loadQueue(nextPage); },
            });
        } else {
            _handleQueueLoadError((data && data.message) || '服务端未返回成功状态', opts);
        }
    } catch (error) {
        if (seq !== _queueSeq) return;
        _handleQueueLoadError((error && error.message) || '网络异常', opts);
    } finally {
        if (seq === _queueSeq) {
            showLoading(false, 'replay-queue-table-wrap');
            _queueLoading = false;
            _focusAfterDetailClose();
        }
    }
}

function _handleQueueLoadError(message, opts) {
    const safeMsg = escapeHtml(String(message));
    const tbody = document.querySelector('#replay-queue-table tbody');
    const hasRows = !!(tbody && tbody.querySelector('tr[data-record-id]'));
    if (hasRows) {
        // 刷新失败：保留上次结果，标明可能不是最新，并给出重试
        if (!(opts && opts.preserveFeedback && _queueFeedbackVisible())) {
            _setQueueFeedback('error',
                `加载队列失败：${safeMsg}。当前显示的是上次读取的队列结果，可能不是最新。`,
                { retryLabel: '重试刷新', retry: 'loadQueue()' });
        }
        return;
    }
    // 首次加载失败 / 当前没有可保留的行：表格内展示错误态与重试
    _renderQueueLoadErrorRow(message);
}

function _renderQueueLoadErrorRow(message) {
    const tbody = document.querySelector('#replay-queue-table tbody');
    if (!tbody) return;
    const safeMsg = escapeHtml(String(message));
    tbody.innerHTML = `<tr><td colspan="${REPLAY_COLSPAN}" class="rp-state-cell">`
        + `<div class="app-error-state" role="alert">`
        + `<i class="bi bi-exclamation-triangle-fill app-error-state__icon" aria-hidden="true"></i>`
        + `<p class="app-error-state__title">队列读取失败</p>`
        + `<p class="app-error-state__description">${safeMsg}。队列数据本身未受影响，请检查网络或稍后重试。</p>`
        + `<div class="app-error-state__actions">`
        + `<button type="button" class="btn btn-outline-primary app-error-state__retry" onclick="loadQueue()"><i class="bi bi-arrow-clockwise me-1" aria-hidden="true"></i>重试加载</button>`
        + `</div></div></td></tr>`;
    replayAppTableAnimation('replay-queue-table-wrap');
}

function _queueEmptyHtml(filterLabel, filtered) {
    if (filtered) {
        return `<div class="app-empty-state rp-empty-state">`
            + `<i class="bi bi-funnel app-empty-state__icon" aria-hidden="true"></i>`
            + `<p class="app-empty-state__title">没有符合条件的任务</p>`
            + `<p class="app-empty-state__description">当前状态筛选为「${escapeHtml(filterLabel)}」，队列中没有对应任务。可重置筛选查看全部任务。</p>`
            + `<div class="app-empty-state__actions">`
            + `<button type="button" class="btn btn-outline-primary btn-sm" onclick="resetReplayFiltersAndReload()"><i class="bi bi-arrow-counterclockwise me-1" aria-hidden="true"></i>查看全部状态</button>`
            + `</div></div>`;
    }
    return `<div class="app-empty-state rp-empty-state">`
        + `<i class="bi bi-inbox app-empty-state__icon" aria-hidden="true"></i>`
        + `<p class="app-empty-state__title">队列为空</p>`
        + `<p class="app-empty-state__description">当前没有待同步任务。当 Bangumi API 不可达（5xx / 超时 / 429）时，已匹配的同步任务会自动进入此队列；API 恢复后由补发调度器自动重放，也可手动批量补发。</p>`
        + `<div class="app-empty-state__actions">`
        + `<button type="button" class="btn btn-outline-primary btn-sm" onclick="loadQueue()"><i class="bi bi-arrow-clockwise me-1" aria-hidden="true"></i>刷新队列</button>`
        + `<button type="button" class="btn btn-outline-info btn-sm" onclick="probeApi()"><i class="bi bi-wifi me-1" aria-hidden="true"></i>探测 API 可达性</button>`
        + `</div></div>`;
}

function _errorLineHtml(record) {
    const err = record.last_error ? String(record.last_error).trim() : '';
    if (err) {
        const label = record.status === 'synced' ? '上次错误（已恢复）：' : '失败原因：';
        return `<div class="rp-error-line"><i class="bi bi-exclamation-triangle-fill" aria-hidden="true"></i>`
            + `<span class="rp-error-text" title="${escapeHtml(label + err)}">${escapeHtml(label + err)}</span></div>`;
    }
    if (record.status === 'pending') {
        return `<div class="rp-error-line rp-error-line--none"><span class="rp-error-text">暂无失败记录</span></div>`;
    }
    return '';
}

function _workCellHtml(record, statusBadge) {
    const title = escapeHtml(record.title || '（无标题）');
    const se = escapeHtml(_seasonEpisodeLabel(record));
    const source = escapeHtml(record.source || '未知来源');
    const attempts = Number(record.attempts) || 0;
    const createdAt = escapeHtml(_safeFormatDate(record.created_at));
    return `<td class="records-table-col-title rp-col-work" title="${title}">`
        + `<span class="rp-work-main"><span class="rp-work-title">${title}</span><span class="rp-status-inline">${statusBadge}</span></span>`
        + `<span class="rp-work-sub">${se} · ${source}</span>`
        + `<span class="rp-mobile-meta"><span>${se}</span><span aria-hidden="true">·</span><span>${source}</span><span aria-hidden="true">·</span><span>入队 ${createdAt}</span><span aria-hidden="true">·</span><span>重试 ${attempts} 次</span></span>`
        + `</td>`;
}

function _reasonCellHtml(record, statusBadge) {
    const next = escapeHtml(_nextStepShort(record.status));
    const longNext = escapeHtml(_nextStepLong(record.status));
    return `<td class="rp-col-reason">`
        + `<div class="rp-reason-status">${statusBadge}</div>`
        + `<div class="rp-next" title="${longNext}">${next}</div>`
        + `${_errorLineHtml(record)}`
        + `</td>`;
}

function _renderRowHtml(record) {
    const id = Number(record.id);
    const safeId = Number.isFinite(id) ? id : 0;
    const statusBadge = renderStatusBadge(record.status);
    const attempts = Number(record.attempts) || 0;
    const subjectId = record.subject_id != null && record.subject_id !== '' ? escapeHtml(String(record.subject_id)) : '—';
    const episodeId = record.episode_id != null && record.episode_id !== '' ? escapeHtml(String(record.episode_id)) : '—';
    const createdAt = escapeHtml(_safeFormatDate(record.created_at));
    const lastAttempt = record.last_attempt_at ? escapeHtml(_safeFormatDate(record.last_attempt_at)) : '尚未尝试';
    const isPending = record.status === 'pending';
    const actionButtons = [
        `<button type="button" class="btn btn-action btn-outline-primary" data-view-id="${safeId}" onclick="showReplayDetail(${safeId})" title="查看详情" aria-label="查看任务 #${safeId} 详情"><i class="bi bi-list-ul" aria-hidden="true"></i></button>`,
        isPending
            ? `<button type="button" class="btn btn-action btn-outline-success" data-replay-id="${safeId}" onclick="replaySingle(${safeId})" title="手动补发" aria-label="手动补发任务 #${safeId}"><i class="bi bi-play-fill" aria-hidden="true"></i></button>`
            : '',
        `<button type="button" class="btn btn-action btn-outline-danger" data-delete-id="${safeId}" onclick="deleteRecord(${safeId})" title="删除" aria-label="删除任务 #${safeId}"><i class="bi bi-trash" aria-hidden="true"></i></button>`,
    ].join('');
    return _workCellHtml(record, statusBadge)
        + _reasonCellHtml(record, statusBadge)
        + `<td class="col-hide-sm rp-col-attempts"><span class="rp-attempts" title="已尝试补发 ${attempts} 次"><span class="rp-attempts-num">${attempts}</span> 次</span></td>`
        + `<td class="col-hide-sm rp-col-time">`
        + `<div class="rp-time-line"><span class="rp-time-label">入队</span><span class="rp-time-value">${createdAt}</span></div>`
        + `<div class="rp-time-line"><span class="rp-time-label">最近尝试</span><span class="rp-time-value">${lastAttempt}</span></div>`
        + `</td>`
        + `<td class="col-hide-sm col-hide-md rp-col-queue">`
        + `<div class="rp-queue-line"><span class="rp-queue-label">任务</span><span class="rp-mono">#${safeId}</span></div>`
        + `<div class="rp-queue-line"><span class="rp-queue-label">条目</span><span class="rp-mono">${subjectId}</span><span class="rp-queue-label">章节</span><span class="rp-mono">${episodeId}</span></div>`
        + `</td>`
        + `<td class="col-hide-sm text-nowrap records-table-actions">${actionButtons}</td>`;
}

function displayQueue(records, statusFilter) {
    const tbody = document.querySelector('#replay-queue-table tbody');
    if (!tbody) return;
    const rawFilter = _normalizeReplayStatus(
        statusFilter != null ? statusFilter : (_replayCommitted && _replayCommitted.status)
    );
    const filterLabel = _statusLabel(rawFilter);
    _lastQueueRecords = new Map();
    (records || []).forEach(function (record) { _rememberRecord(record); });
    tbody.innerHTML = '';
    if (!records || records.length === 0) {
        const emptyRow = document.createElement('tr');
        applyAppTableRowEnter(emptyRow, 0);
        emptyRow.innerHTML = `<td colspan="${REPLAY_COLSPAN}" class="rp-state-cell">${_queueEmptyHtml(filterLabel, !!rawFilter)}</td>`;
        tbody.appendChild(emptyRow);
        replayAppTableAnimation('replay-queue-table-wrap');
        return;
    }
    records.forEach(function (record, index) {
        const row = document.createElement('tr');
        row.dataset.recordId = String(record.id);
        applyAppTableRowEnter(row, index);
        row.innerHTML = _renderRowHtml(record);
        tbody.appendChild(row);
    });
    replayAppTableAnimation('replay-queue-table-wrap');
}

function renderStatusBadge(status) {
    const map = {
        pending: { cls: 'bg-warning', text: '待补发' },
        synced: { cls: 'bg-success', text: '已同步' },
        abandoned: { cls: 'bg-secondary', text: '已放弃' },
    };
    const info = map[status] || { cls: 'bg-secondary', text: status || '-' };
    return `<span class="badge rounded-pill ${info.cls}">${escapeHtml(info.text)}</span>`;
}

function clearReplayFilters() {
    // 重置当前编辑值；手机端仍需点「应用筛选」才提交，取消不改变结果
    clearFilters(['filter-status']);
    writeReplayDraftToControls({ status: '' });
    updateReplaySheetCounts({ status: '' });
    if (isReplayMobile()) return;
    commitReplayDraft();
}

// ---------------------------------------------------------------------------
// 调度器状态
// ---------------------------------------------------------------------------

function _statusItem(label, contentHtml) {
    return `<span class="rp-status-item"><span class="rp-status-label">${escapeHtml(label)}</span>${contentHtml}</span>`;
}

function _renderStatusError(message) {
    const bar = document.getElementById('replay-status-bar');
    if (!bar) return;
    bar.dataset.state = 'error';
    bar.removeAttribute('aria-busy');
    bar.innerHTML = `<span class="rp-status-error" role="alert"><i class="bi bi-exclamation-triangle-fill" aria-hidden="true"></i>无法获取调度器状态：${escapeHtml(String(message))}</span>`
        + `<button type="button" class="btn btn-sm btn-outline-secondary" onclick="loadStatus()"><i class="bi bi-arrow-clockwise me-1" aria-hidden="true"></i>重试</button>`;
}

async function loadStatus() {
    const bar = document.getElementById('replay-status-bar');
    if (!bar) return;
    if (!bar.dataset.loaded) {
        bar.innerHTML = '<span class="text-muted">正在读取调度器状态...</span>';
    }
    bar.setAttribute('aria-busy', 'true');
    try {
        const data = await apiFetch('/api/bangumi_replay/status');
        if (!data || data.enabled == null) {
            _renderStatusError((data && data.message) || '服务端未返回调度器状态');
            return;
        }
        const stats = data.queue_stats || {};
        const pendingCount = Number(stats.pending) || 0;
        const syncedCount = Number(stats.synced) || 0;
        const abandonedCount = Number(stats.abandoned) || 0;
        const enabledBadge = data.enabled
            ? '<span class="badge bg-primary">已启用</span>'
            : '<span class="badge bg-secondary">未启用</span>';
        const runningBadge = data.running
            ? '<span class="badge bg-success">运行中</span>'
            : '<span class="badge bg-secondary">已停止</span>';
        const cron = data.cron ? escapeHtml(String(data.cron)) : '';
        bar.innerHTML = [
            _statusItem('补发调度器', `${enabledBadge}${runningBadge}`),
            _statusItem('Cron', cron ? `<code class="rp-mono">${cron}</code>` : '<span class="text-muted">未配置</span>'),
            _statusItem('队列', `<span class="badge rounded-pill bg-warning" title="待补发任务数">待补发 ${pendingCount}</span>`
                + `<span class="badge rounded-pill bg-success" title="已同步任务数">已同步 ${syncedCount}</span>`
                + `<span class="badge rounded-pill bg-secondary" title="已放弃任务数">已放弃 ${abandonedCount}</span>`),
        ].join('');
        bar.dataset.state = 'ok';
        bar.dataset.loaded = '1';
        bar.removeAttribute('aria-busy');
    } catch (error) {
        _renderStatusError((error && error.message) || '网络异常');
    }
}

// ---------------------------------------------------------------------------
// 任务详情弹窗
// ---------------------------------------------------------------------------

function _clearDetailActions() {
    const actions = document.getElementById('replay-detail-actions');
    if (actions) actions.innerHTML = '';
}

function _clearDetailRaw() {
    const raw = document.getElementById('replay-detail-content');
    if (raw) raw.textContent = '';
}

function _renderDetailGone(recordId) {
    const body = document.getElementById('replay-detail-body');
    if (body) {
        body.innerHTML = `<div class="app-empty-state rp-detail-gone">`
            + `<i class="bi bi-check2-circle app-empty-state__icon" aria-hidden="true"></i>`
            + `<p class="app-empty-state__title">任务 #${escapeHtml(String(recordId))} 已不在队列中</p>`
            + `<p class="app-empty-state__description">可能已同步完成或已被删除，列表已刷新为最新结果。</p>`
            + `</div>`;
    }
    _clearDetailActions();
    _clearDetailRaw();
}

function _renderDetailError(recordId, message) {
    const body = document.getElementById('replay-detail-body');
    if (body) {
        body.innerHTML = `<div class="rp-detail-error-state" role="alert">`
            + `<i class="bi bi-exclamation-triangle-fill" aria-hidden="true"></i>`
            + `<div>`
            + `<p class="fw-semibold mb-1">读取任务 #${escapeHtml(String(recordId))} 详情失败</p>`
            + `<p class="mb-2">${escapeHtml(String(message))}。任务本身未受影响，可重试读取，或关闭弹窗刷新列表。</p>`
            + `<button type="button" class="btn btn-sm btn-outline-primary" onclick="showReplayDetail(${Number(recordId)})"><i class="bi bi-arrow-clockwise me-1" aria-hidden="true"></i>重试读取</button>`
            + `</div></div>`;
    }
    _clearDetailActions();
    _clearDetailRaw();
}

function _renderDetailActions(record) {
    const wrap = document.getElementById('replay-detail-actions');
    if (!wrap) return;
    const id = Number(record.id) || 0;
    let html = '';
    if (record.status === 'pending') {
        html += `<button type="button" class="btn btn-success" data-replay-id="${id}" onclick="replaySingleFromDetail(${id})"><i class="bi bi-play-fill me-1" aria-hidden="true"></i>手动补发此任务</button>`;
    }
    html += `<button type="button" class="btn btn-outline-danger" data-delete-id="${id}" onclick="deleteRecord(${id}, { fromDetail: true })"><i class="bi bi-trash me-1" aria-hidden="true"></i>删除任务</button>`;
    wrap.innerHTML = html;
}

function _renderReplayDetail(record) {
    _rememberRecord(record);
    _detailRecordCache = record;
    _detailRecordId = Number(record.id);
    const body = document.getElementById('replay-detail-body');
    if (!body) return;
    const id = Number(record.id) || 0;
    const status = record.status || '';
    const title = escapeHtml(record.title || '（无标题）');
    const se = escapeHtml(_seasonEpisodeLabel(record));
    const source = escapeHtml(record.source || '—');
    const mediaType = record.media_type ? escapeHtml(String(record.media_type)) : '';
    const userName = record.user_name ? escapeHtml(String(record.user_name)) : '';
    const subjectId = record.subject_id != null && record.subject_id !== '' ? String(record.subject_id) : '';
    const episodeId = record.episode_id != null && record.episode_id !== '' ? String(record.episode_id) : '';
    const subjectHtml = subjectId
        ? `<a href="https://bgm.tv/subject/${encodeURIComponent(subjectId)}" target="_blank" rel="noopener noreferrer" class="rp-detail-link">subject/${escapeHtml(subjectId)}<i class="bi bi-box-arrow-up-right ms-1" aria-hidden="true"></i><span class="visually-hidden">（在新窗口打开 Bangumi 条目）</span></a>`
        : '<span class="text-muted">—</span>';
    const err = record.last_error ? String(record.last_error).trim() : '';
    let errHtml;
    if (err) {
        const isRecovered = status === 'synced';
        errHtml = `<div class="rp-detail-callout ${isRecovered ? 'rp-detail-callout--muted' : 'rp-detail-callout--error'}">`
            + `<div class="rp-detail-callout__label"><i class="bi bi-exclamation-triangle-fill" aria-hidden="true"></i>${isRecovered ? '上次错误（已恢复）' : '失败原因'}</div>`
            + `<p class="mb-0 rp-detail-error-text">${escapeHtml(err)}</p></div>`;
    } else {
        errHtml = `<div class="rp-detail-callout rp-detail-callout--muted">`
            + `<div class="rp-detail-callout__label"><i class="bi bi-info-circle" aria-hidden="true"></i>失败原因</div>`
            + `<p class="mb-0 text-muted">${status === 'pending' ? '暂无失败记录，等待补发。' : '未记录失败原因。'}</p></div>`;
    }
    const attempts = Number(record.attempts) || 0;
    const createdAt = escapeHtml(_safeFormatDate(record.created_at));
    const lastAttemptHtml = record.last_attempt_at
        ? `<span class="rp-mono">${escapeHtml(_safeFormatDate(record.last_attempt_at))}</span>`
        : '<span class="text-muted">尚未尝试</span>';
    const syncRecordHtml = record.sync_record_id != null && record.sync_record_id !== ''
        ? `<span class="rp-mono">#${escapeHtml(String(record.sync_record_id))}</span>`
        : '<span class="text-muted">—</span>';
    body.innerHTML = `<div class="rp-detail-head">`
        + `<h5 class="rp-detail-title">${title}</h5>`
        + `<div class="rp-detail-head-meta">${renderStatusBadge(status)}<span class="rp-mono">任务 #${escapeHtml(String(id))}</span><span>${se}</span></div>`
        + `</div>`
        + `<dl class="rp-detail-grid">`
        + `<div class="rp-detail-item"><dt>Bangumi 条目</dt><dd>${subjectHtml}</dd></div>`
        + `<div class="rp-detail-item"><dt>章节 ID</dt><dd>${episodeId ? `<span class="rp-mono">${escapeHtml(episodeId)}</span>` : '<span class="text-muted">—</span>'}</dd></div>`
        + `<div class="rp-detail-item"><dt>来源${mediaType ? ' / 媒体类型' : ''}</dt><dd>${source}${mediaType ? ` · ${mediaType}` : ''}</dd></div>`
        + `<div class="rp-detail-item"><dt>队列所属用户</dt><dd>${userName || '<span class="text-muted">—</span>'}</dd></div>`
        + `<div class="rp-detail-item"><dt>入队时间</dt><dd><span class="rp-mono">${createdAt}</span></dd></div>`
        + `<div class="rp-detail-item"><dt>最近尝试</dt><dd>${lastAttemptHtml}</dd></div>`
        + `<div class="rp-detail-item"><dt>重试次数</dt><dd>${attempts} 次</dd></div>`
        + `<div class="rp-detail-item"><dt>关联同步记录</dt><dd>${syncRecordHtml}</dd></div>`
        + `<div class="rp-detail-item rp-detail-item--wide"><dt>下一步</dt><dd>${escapeHtml(_nextStepLong(status))}</dd></div>`
        + `</dl>`
        + errHtml;
    const raw = document.getElementById('replay-detail-content');
    if (raw) raw.textContent = JSON.stringify(record, null, 2);
    _renderDetailActions(record);
}

async function _fetchDetail(recordId) {
    try {
        const data = await apiFetch(`/api/bangumi_replay/queue/${recordId}`);
        if (_detailRecordId !== recordId) return;
        if (!data || data.status !== 'success' || !data.data || !data.data.record) {
            _renderDetailError(recordId, (data && data.message) || '服务端未返回任务数据');
            return;
        }
        _renderReplayDetail(data.data.record);
    } catch (error) {
        if (_detailRecordId !== recordId) return;
        const message = (error && error.message) || '网络异常';
        if (/不存在|未找到|not\s*found/i.test(message)) {
            _renderDetailGone(recordId);
            _setDetailFeedback('info', `任务 #${recordId} 已不在队列中（可能已同步或已被删除）。`);
        } else {
            _renderDetailError(recordId, message);
        }
    }
}

async function showReplayDetail(recordId) {
    const id = Number(recordId);
    if (!Number.isFinite(id) || id <= 0) return;
    const active = document.activeElement;
    const modalEl = document.getElementById('replayDetailModal');
    _detailTriggerEl = active && active !== document.body && !(modalEl && modalEl.contains(active)) ? active : null;
    _detailRecordId = id;
    _detailPendingFocus = null;
    _detailRecordCache = _findKnownRecord(id) || null;
    _clearDetailFeedback();
    _clearDetailActions();
    _clearDetailRaw();
    const body = document.getElementById('replay-detail-body');
    if (body) {
        body.innerHTML = `<p class="rp-detail-loading text-muted mb-0"><span class="spinner-border spinner-border-sm" aria-hidden="true"></span><span>正在读取任务 #${id} 的信息...</span></p>`;
    }
    showModal('replayDetailModal');
    await _fetchDetail(id);
}

// ---------------------------------------------------------------------------
// 单条手动补发
// ---------------------------------------------------------------------------

function _setSingleButtonsBusy(id, busy) {
    const selector = `#replay-queue-table button[data-replay-id="${id}"], #replay-detail-actions button[data-replay-id="${id}"]`;
    document.querySelectorAll(selector).forEach(function (btn) {
        btn.disabled = busy;
        if (busy) btn.setAttribute('aria-busy', 'true');
        else btn.removeAttribute('aria-busy');
    });
}

function _setDeleteButtonsBusy(id, busy) {
    const selector = `#replay-queue-table button[data-delete-id="${id}"], #replay-detail-actions button[data-delete-id="${id}"]`;
    document.querySelectorAll(selector).forEach(function (btn) {
        btn.disabled = busy;
        if (busy) btn.setAttribute('aria-busy', 'true');
        else btn.removeAttribute('aria-busy');
    });
}

function _setBatchBusy(busy) {
    const btn = document.getElementById('replay-batch-btn');
    if (!btn) return;
    btn.disabled = busy;
    if (busy) btn.setAttribute('aria-busy', 'true');
    else btn.removeAttribute('aria-busy');
    const label = btn.querySelector('.rp-btn-label');
    if (label) label.textContent = busy ? '补发中…' : '立即补发';
}

function _replayOutcomeTarget(fromDetail) {
    if (fromDetail) return { set: _setDetailFeedback, retry: (id) => `replaySingleFromDetail(${id})` };
    return { set: _setQueueFeedback, retry: (id) => `replaySingle(${id})` };
}

async function _replaySingleCore(recordId, options) {
    const id = Number(recordId);
    const fromDetail = !!(options && options.fromDetail);
    if (!Number.isFinite(id) || id <= 0) return;
    if (_singleInFlight.has(id)) return;
    _singleInFlight.add(id);
    _setSingleButtonsBusy(id, true);
    const target = _replayOutcomeTarget(fromDetail);
    target.set('info', `正在补发任务 #${id}，等待服务端响应...`);
    try {
        const data = await apiFetch(`/api/bangumi_replay/replay/${id}`, { method: 'POST' });
        if (!data || data.status !== 'success') {
            const msg = (data && data.message) || '服务端未返回成功状态';
            target.set('error', `补发任务 #${id} 失败：${escapeHtml(String(msg))}。任务未被移出队列，可稍后重试。`,
                { retryLabel: '重试手动补发', retry: target.retry(id) });
        } else {
            const result = data.data || {};
            const raw = result.message ? String(result.message) : '';
            const safeRaw = escapeHtml(raw);
            if (result.success) {
                const extra = raw && raw !== '补发成功' ? `（服务端返回：${safeRaw}）` : '';
                target.set('success', `同步成功：任务 #${id} 已写入 Bangumi 并标记为已同步${extra}。`, null);
            } else if (/不可达/.test(raw)) {
                target.set('warning', `请求已接收，但 Bangumi API 仍不可达：任务 #${id} 尚未写入，仍保留在待补发队列${raw ? `（${safeRaw}）` : ''}。可稍后重试。`,
                    { retryLabel: '再次尝试补发', retry: target.retry(id) });
            } else {
                target.set('error', `补发失败：任务 #${id} 尚未写入${raw ? `（${safeRaw}）` : ''}。失败原因已更新，可查看后重试。`,
                    { retryLabel: '重试手动补发', retry: target.retry(id) });
            }
        }
    } catch (error) {
        const msg = (error && error.message) || '网络异常';
        target.set('error', `补发任务 #${id} 请求失败：${escapeHtml(String(msg))}。任务是否已写入未知，可刷新列表确认后重试。`,
            { retryLabel: '重试手动补发', retry: target.retry(id) });
    } finally {
        _singleInFlight.delete(id);
        _setSingleButtonsBusy(id, false);
    }
    await loadQueue(currentPage, { preserveFeedback: true });
    await loadStatus();
    if (fromDetail) {
        if (_detailRecordId === id) await _fetchDetail(id);
    } else {
        _focusQueueRow(id, 'button[data-view-id]');
    }
}

async function replaySingle(recordId) {
    return _replaySingleCore(recordId, { fromDetail: false });
}

async function replaySingleFromDetail(recordId) {
    return _replaySingleCore(recordId, { fromDetail: true });
}

// ---------------------------------------------------------------------------
// 批量补发（全队列）
// ---------------------------------------------------------------------------

function _batchOutcome(stats) {
    const total = Number(stats.total) || 0;
    const success = Number(stats.success) || 0;
    const failed = Number(stats.failed) || 0;
    const still = Number(stats.still_unreachable) || 0;
    if (total === 0) {
        return { kind: 'info', text: '没有可补发的任务：服务端当前没有待补发（pending）且未超过重试上限的任务。' };
    }
    const breakdown = `总计 ${total} 条：同步成功 ${success} 条、失败 ${failed} 条、仍不可达 ${still} 条`;
    if (success > 0 && failed === 0 && still === 0) {
        return {
            kind: 'success',
            text: `同步成功：${breakdown}。${success} 条任务已写入 Bangumi 并标记为已同步。`,
        };
    }
    if (still > 0 && success === 0 && failed === 0) {
        return {
            kind: 'warning',
            text: `请求已接收，但 Bangumi API 仍不可达：${breakdown}。本次没有任务写入 Bangumi，${still} 条仍保留在待补发队列，可稍后重试。`,
        };
    }
    if (success > 0) {
        return {
            kind: 'warning',
            text: `请求已接收，部分完成：${breakdown}。成功写入的已标记为已同步；失败/仍不可达的任务保留在队列中，可稍后重试（达到重试上限的会被标记为已放弃）。`,
        };
    }
    return {
        kind: 'error',
        text: `请求已接收，但本次没有任务同步成功：${breakdown}。任务保留在队列中，请查看各任务失败原因后稍后重试。`,
    };
}

async function replayBatch() {
    if (_batchBusy) return;
    _batchBusy = true;
    try {
        const confirmed = await appConfirm({
            title: '批量补发待同步任务',
            message: '将立即补发服务端待补发（pending）队列中按入队顺序最早的最多 20 条任务。作用范围是整个待补发队列，不受当前「状态」筛选影响（筛选只决定列表显示哪些任务）；多用户模式下只处理当前账号名下的任务。仍不可达的任务会保留在队列中，不计为同步成功。',
            confirmText: '开始补发',
            cancelText: '取消',
        });
        if (!confirmed) return;
        _setBatchBusy(true);
        _setQueueFeedback('info', '正在补发：已提交批量补发请求，等待服务端处理...');
        let response = null;
        let requestError = null;
        try {
            response = await apiFetch('/api/bangumi_replay/replay?limit=20', { method: 'POST' });
        } catch (error) {
            requestError = error;
        }
        if (requestError) {
            const msg = (requestError && requestError.message) || '网络异常';
            _setQueueFeedback('error',
                `批量补发请求失败：${escapeHtml(String(msg))}。请求是否已被服务端处理未知，已为你刷新队列；可核对列表后重试。`,
                { retryLabel: '重新发起批量补发', retry: 'replayBatch()' });
        } else if (!response || response.status !== 'success') {
            const msg = (response && response.message) || '服务端未返回成功状态';
            _setQueueFeedback('error',
                `批量补发请求失败：${escapeHtml(String(msg))}。队列未被修改，可重试。`,
                { retryLabel: '重新发起批量补发', retry: 'replayBatch()' });
        } else {
            const outcome = _batchOutcome(response.data || {});
            _setQueueFeedback(outcome.kind, outcome.text, null);
        }
        await loadQueue(currentPage, { preserveFeedback: true });
        await loadStatus();
        _focusAfterDetailClose();
    } finally {
        _batchBusy = false;
        _setBatchBusy(false);
    }
}

// ---------------------------------------------------------------------------
// 删除队列任务
// ---------------------------------------------------------------------------

function _deleteFailureFeedback(fromDetail, html, id) {
    if (fromDetail) {
        _setDetailFeedback('error', html, { retryLabel: '重试删除', retry: `deleteRecord(${id}, { fromDetail: true })` });
    } else {
        _setQueueFeedback('error', html, { retryLabel: '重试删除', retry: `deleteRecord(${id})` });
    }
}

async function deleteRecord(recordId, options) {
    options = options || {};
    const id = Number(recordId);
    const fromDetail = !!options.fromDetail;
    if (!Number.isFinite(id) || id <= 0) return;
    if (_deleteInFlight.has(id)) return;
    _deleteInFlight.add(id);
    let deleted = false;
    let nextId = null;
    try {
        const record = _findKnownRecord(id);
        const title = record && record.title ? String(record.title) : '';
        const se = record ? _seasonEpisodeLabel(record) : '';
        const label = title ? `「${title}」${se !== 'S--E--' ? `（${se}）` : ''}` : '';
        const confirmed = await appConfirm({
            title: '删除队列任务',
            message: `将永久删除队列任务 #${id}${label}。此操作不可撤销：仅从待同步队列移除这条任务，不会撤销已写入 Bangumi 的进度；若任务仍待补发，删除后不会再自动补发。`,
            confirmText: '删除任务',
            cancelText: '取消',
            danger: true,
        });
        if (!confirmed) return;
        _setDeleteButtonsBusy(id, true);
        if (fromDetail) _setDetailFeedback('info', `正在删除任务 #${id}...`);
        else _setQueueFeedback('info', `正在删除任务 #${id}...`);
        try {
            const data = await apiFetch(`/api/bangumi_replay/queue/${id}`, { method: 'DELETE' });
            if (data && data.status === 'success') {
                nextId = _findNextRecordId(id);
                const row = _findQueueRow(id);
                if (row) row.remove();
                _forgetKnownRecord(id);
                if (fromDetail) {
                    _detailPendingFocus = { recordId: nextId };
                    _detailTriggerEl = null;
                    _detailRecordId = null;
                    hideModal('replayDetailModal');
                }
                _setQueueFeedback('success', `已删除队列任务 #${id}${label}。`);
                deleted = true;
            } else {
                const msg = (data && data.message) || '服务端未返回成功状态';
                _deleteFailureFeedback(fromDetail, `删除任务 #${id} 失败：${escapeHtml(String(msg))}。任务仍在队列中，可重试。`, id);
            }
        } catch (error) {
            const msg = (error && error.message) || '网络异常';
            _deleteFailureFeedback(fromDetail, `删除任务 #${id} 失败：${escapeHtml(String(msg))}。任务仍在队列中，可重试。`, id);
        }
    } finally {
        _deleteInFlight.delete(id);
        _setDeleteButtonsBusy(id, false);
    }
    if (deleted) {
        await loadQueue(currentPage, { preserveFeedback: true });
        await loadStatus();
        if (fromDetail) {
            _focusAfterDetailClose();
        } else {
            _focusQueueRow(nextId, 'button[data-view-id]');
        }
    }
}

// ---------------------------------------------------------------------------
// API 可达性探测
// ---------------------------------------------------------------------------

async function probeApi() {
    if (_probeInFlight) return;
    _probeInFlight = true;
    _setQueueFeedback('info', '正在探测 Bangumi API 可达性...');
    try {
        const data = await apiFetch('/api/bangumi_replay/probe', { method: 'POST' });
        if (data && data.status === 'success') {
            const result = data.data || {};
            const raw = result.message ? String(result.message) : '';
            const extra = raw && raw !== 'API 可达' && raw !== 'API 不可达' ? `（${escapeHtml(raw)}）` : '';
            if (result.reachable) {
                _setQueueFeedback('success', `探测完成：Bangumi API 可达，可继续补发待同步任务。${extra}`);
            } else {
                _setQueueFeedback('warning', `探测完成：Bangumi API 不可达，已匹配的同步任务会继续进入/保留在待补发队列，恢复后可补发。${extra}`);
            }
        } else {
            _setQueueFeedback('error',
                `探测 API 失败：${escapeHtml(String((data && data.message) || '服务端未返回成功状态'))}。可重试。`,
                { retryLabel: '重新探测', retry: 'probeApi()' });
        }
    } catch (error) {
        _setQueueFeedback('error',
            `探测 API 失败：${escapeHtml(String((error && error.message) || '网络异常'))}。可重试。`,
            { retryLabel: '重新探测', retry: 'probeApi()' });
    } finally {
        _probeInFlight = false;
    }
}
