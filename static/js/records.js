/**
 * /records 同步记录页：列表（搜索 / 筛选 / 分页 / 刷新）、筛选底部面板与详情入口。
 *
 * 详情弹窗与历史记录由 records-detail.js 的 showRecordDetail 提供；
 * 拉黑关键词复用 blocked-keywords.js 的 BlockedKeywords 组件。
 * 加载态与筛选重置走 table-utils.js / ui-utils.js 的公共工具。
 */
let currentPage = 1;
let currentLimit = APP_TABLE_PAGE_SIZE;
let currentFilters = {};

// 已生效的筛选条件（搜索词 + 状态 + 来源 + 匹配方式）
let committedFilterState = { search: '', status: '', source: '', match_method: '' };

// 请求序号：快速切换筛选 / 翻页时丢弃过期响应
let recordsRequestSerial = 0;

// 加载态：只有请求超过 150ms 才显示骨架，刷新时保留旧行
const RECORDS_LOADING_DELAY = 150;
let recordsLoadingTimer = null;
let recordsLoadingShown = false;
let recordsHasRendered = false;

// 搜索（接口无 search 参数）：按结构化筛选分页拉取后在客户端过滤
const RECORDS_SEARCH_CHUNK = 200;
const RECORDS_SEARCH_MAX_SCAN = 2000;
let recordsSearchCache = null;
let recordsSearchDebounceTimer = null;

const RECORDS_MOBILE_QUERY = '(max-width: 991.98px)';
const RECORDS_FILTER_KEYS = ['search', 'status', 'source', 'match_method'];
const RECORDS_STATUS_LABELS = {
    success: '成功',
    error: '失败',
    ignored: '已忽略',
    queued: '已排队',
    retried: '已重试',
};
const RECORDS_POSTER_CACHE = new Map();

let recordsSheetPrevFocus = null;

function isRecordsMobile() {
    return window.matchMedia(RECORDS_MOBILE_QUERY).matches;
}

function normalizeSearchText(value) {
    return String(value == null ? '' : value).toLowerCase();
}

function buildApiFilters(state) {
    const filters = {};
    if (state.status) filters.status = state.status;
    if (state.match_method) filters.match_method = state.match_method;
    if (state.source) {
        if (state.source === 'retry') {
            filters.source_prefix = 'retry-';
        } else {
            filters.source = state.source;
        }
    }
    return filters;
}

function sameFilterState(a, b) {
    return RECORDS_FILTER_KEYS.every(function(key) {
        return (a[key] || '') === (b[key] || '');
    });
}

function hasActiveRecordFilters(state) {
    return RECORDS_FILTER_KEYS.some(function(key) {
        return Boolean(state[key]);
    });
}

function getDraftFromControls() {
    const searchEl = document.getElementById('filter-search');
    const statusEl = document.getElementById('filter-status');
    const sourceEl = document.getElementById('filter-source');
    const methodEl = document.getElementById('filter-match-method');
    return {
        search: searchEl ? searchEl.value.trim() : '',
        status: statusEl ? statusEl.value : '',
        source: sourceEl ? sourceEl.value : '',
        match_method: methodEl ? methodEl.value : '',
    };
}

function writeDraftToControls(state) {
    const searchEl = document.getElementById('filter-search');
    const statusEl = document.getElementById('filter-status');
    const sourceEl = document.getElementById('filter-source');
    const methodEl = document.getElementById('filter-match-method');
    const safe = state || { search: '', status: '', source: '', match_method: '' };
    const status = RECORDS_STATUS_LABELS[safe.status] ? safe.status : '';
    if (searchEl) searchEl.value = safe.search || '';
    if (statusEl) statusEl.value = status;
    if (sourceEl) sourceEl.value = safe.source || '';
    if (methodEl) methodEl.value = safe.match_method || '';
    updateSearchClearButton();
}

function updateSearchClearButton() {
    const searchEl = document.getElementById('filter-search');
    const clearBtn = document.getElementById('filter-search-clear');
    if (!searchEl || !clearBtn) return;
    clearBtn.classList.toggle('is-hidden', searchEl.value.length === 0);
}

function optionLabel(selectId, value, fallbackLabels) {
    if (!value) return '';
    const select = document.getElementById(selectId);
    if (select && select.options && select.options.length) {
        const option = Array.from(select.options).find(function(opt) {
            return opt.value === value;
        });
        if (option) return option.textContent.trim();
    }
    if (fallbackLabels && fallbackLabels[value]) return fallbackLabels[value];
    return value;
}

function updateSheetCounts(state) {
    const safe = state || { search: '', status: '', source: '', match_method: '' };
    const filterCount = RECORDS_FILTER_KEYS.filter(function(key) {
        return Boolean(safe[key]);
    }).length;

    const sheetCount = document.getElementById('records-sheet-count');
    if (sheetCount) {
        sheetCount.textContent = String(filterCount);
        sheetCount.classList.toggle('is-hidden', filterCount === 0);
    }
    const trigger = document.getElementById('records-sheet-open');
    if (trigger) {
        trigger.setAttribute(
            'aria-label',
            filterCount ? `打开筛选面板，当前 ${filterCount} 个条件已生效` : '打开筛选面板'
        );
    }
}

function updateActiveFilterChips() {
    const box = document.getElementById('records-active-filters');
    if (!box) return;
    const state = committedFilterState;
    const chips = [];
    if (state.search) {
        chips.push({ key: 'search', label: `搜索：${state.search}` });
    }
    if (state.status) {
        chips.push({
            key: 'status',
            label: `状态：${optionLabel('filter-status', state.status, RECORDS_STATUS_LABELS)}`,
        });
    }
    if (state.source) {
        chips.push({ key: 'source', label: `来源：${optionLabel('filter-source', state.source)}` });
    }
    if (state.match_method) {
        chips.push({
            key: 'match_method',
            label: `匹配方式：${optionLabel('filter-match-method', state.match_method)}`,
        });
    }

    if (chips.length === 0) {
        box.innerHTML = '';
        box.classList.add('is-hidden');
        return;
    }

    let html = chips.map(function(chip) {
        const label = escapeHtml(chip.label);
        return `<button type="button" class="records-active-chip" data-filter-key="${chip.key}" ` +
            `aria-label="移除已生效条件：${label}" title="移除该条件">` +
            `<span class="records-active-chip__label">${label}</span>` +
            `<i class="bi bi-x-lg" aria-hidden="true"></i></button>`;
    }).join('');
    if (chips.length > 1) {
        html += '<button type="button" class="records-active-clear" data-filter-key="all">清除全部</button>';
    }
    box.innerHTML = html;
    box.classList.remove('is-hidden');
}

function updateFilterUI() {
    updateSheetCounts(committedFilterState);
    updateActiveFilterChips();
    updateSearchClearButton();
}

function resetDraftOnly() {
    const empty = { search: '', status: '', source: '', match_method: '' };
    writeDraftToControls(empty);
    updateSheetCounts(empty);
}

function commitDraft() {
    clearTimeout(recordsSearchDebounceTimer);
    recordsSearchDebounceTimer = null;
    const draft = getDraftFromControls();
    const changed = !sameFilterState(draft, committedFilterState);
    committedFilterState = draft;
    currentFilters = buildApiFilters(draft);
    updateFilterUI();
    if (!changed) return false;
    loadRecords(1, currentLimit);
    return true;
}

function commitCommittedState() {
    currentFilters = buildApiFilters(committedFilterState);
    updateFilterUI();
    loadRecords(1, currentLimit);
}

function onSearchInput() {
    updateSearchClearButton();
    if (isRecordsMobile()) {
        // 手机在底部面板里编辑：先只更新计数，点「应用筛选」统一提交
        updateSheetCounts(getDraftFromControls());
        return;
    }
    clearTimeout(recordsSearchDebounceTimer);
    recordsSearchDebounceTimer = setTimeout(function() {
        recordsSearchDebounceTimer = null;
        commitDraft();
    }, 280);
}

function onSearchKeydown(event) {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    clearTimeout(recordsSearchDebounceTimer);
    recordsSearchDebounceTimer = null;
    if (isRecordsMobile()) {
        applyFilters();
    } else {
        commitDraft();
    }
}

function onFilterControlChange() {
    const draft = getDraftFromControls();
    writeDraftToControls(draft);
    if (isRecordsMobile()) {
        updateSheetCounts(draft);
        return;
    }
    commitDraft();
}

function onSearchClearClick() {
    const searchEl = document.getElementById('filter-search');
    if (!searchEl) return;
    searchEl.value = '';
    updateSearchClearButton();
    if (isRecordsMobile()) {
        updateSheetCounts(getDraftFromControls());
        searchEl.focus();
        return;
    }
    commitDraft();
    searchEl.focus();
}

function onActiveFilterClick(event) {
    const button = event.target.closest('[data-filter-key]');
    if (!button) return;
    const key = button.dataset.filterKey;
    if (key === 'all') {
        resetRecordFiltersAndReload();
        return;
    }
    if (!RECORDS_FILTER_KEYS.includes(key)) return;
    const next = Object.assign({}, committedFilterState);
    next[key] = '';
    writeDraftToControls(next);
    committedFilterState = next;
    commitCommittedState();
}

function applyFilters() {
    // 桌面端即时生效；手机端在底部面板点「应用筛选」统一提交后关闭面板
    const wasMobile = isRecordsMobile();
    const changed = commitDraft();
    if (wasMobile) {
        closeRecordFilterSheet({ restoreFocus: true });
    }
    return changed;
}

function clearRecordFilters() {
    // 重置当前编辑值；手机端仍需点「应用筛选」才提交，取消不改变结果
    clearFilters(['filter-status', 'filter-source', 'filter-match-method']);
    resetDraftOnly();
    if (isRecordsMobile()) return;
    commitDraft();
}

function resetRecordFiltersAndReload() {
    const empty = { search: '', status: '', source: '', match_method: '' };
    writeDraftToControls(empty);
    committedFilterState = empty;
    currentFilters = {};
    updateFilterUI();
    if (isRecordsMobile() && document.body.classList.contains('records-filters-open')) {
        closeRecordFilterSheet({ restoreFocus: true });
    }
    loadRecords(1, currentLimit, { force: true });
}

// ========== 手机底部筛选面板 ==========

function getRecordSheetFocusable(card) {
    return Array.from(
        card.querySelectorAll(
            'a[href], button:not([disabled]):not([tabindex="-1"]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )
    ).filter(function(el) {
        return el.offsetParent !== null;
    });
}

function onRecordSheetKeydown(event) {
    if (!document.body.classList.contains('records-filters-open')) return;
    if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        cancelRecordFilterSheet();
        return;
    }
    if (event.key !== 'Tab') return;
    const card = document.getElementById('records-filter-card');
    if (!card) return;
    const focusables = getRecordSheetFocusable(card);
    if (focusables.length === 0) return;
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

function openRecordFilterSheet() {
    if (!isRecordsMobile()) return;
    if (document.body.classList.contains('records-filters-open')) return;
    const card = document.getElementById('records-filter-card');
    const trigger = document.getElementById('records-sheet-open');
    if (!card) return;
    recordsSheetPrevFocus = document.activeElement instanceof HTMLElement ? document.activeElement : trigger;
    // 打开时总是从已生效条件开始编辑
    writeDraftToControls(committedFilterState);
    updateSheetCounts(committedFilterState);
    document.body.classList.add('records-filters-open', 'records-sheet-lock');
    if (trigger) trigger.setAttribute('aria-expanded', 'true');
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-modal', 'true');
    card.setAttribute('aria-label', '搜索与筛选');
    document.addEventListener('keydown', onRecordSheetKeydown, true);
    const searchEl = document.getElementById('filter-search');
    setTimeout(function() {
        if (document.body.classList.contains('records-filters-open')) {
            (searchEl || card).focus({ preventScroll: true });
        }
    }, 80);
}

function closeRecordFilterSheet(options) {
    const opts = options || {};
    const wasOpen = document.body.classList.contains('records-filters-open');
    if (!wasOpen) return;
    document.body.classList.remove('records-filters-open', 'records-sheet-lock');
    const card = document.getElementById('records-filter-card');
    const trigger = document.getElementById('records-sheet-open');
    if (trigger) trigger.setAttribute('aria-expanded', 'false');
    if (card) {
        card.setAttribute('role', 'region');
        card.removeAttribute('aria-modal');
        card.setAttribute('aria-label', '搜索与筛选');
    }
    document.removeEventListener('keydown', onRecordSheetKeydown, true);
    const prev = recordsSheetPrevFocus;
    recordsSheetPrevFocus = null;
    if (opts.restoreFocus === false) return;
    const target = prev && document.contains(prev) ? prev : trigger;
    if (target) {
        setTimeout(function() {
            if (!document.body.classList.contains('records-filters-open')) {
                target.focus({ preventScroll: true });
            }
        }, 0);
    }
}

function cancelRecordFilterSheet() {
    if (!document.body.classList.contains('records-filters-open')) return;
    // 取消：丢弃面板里的草稿，恢复为已生效条件
    writeDraftToControls(committedFilterState);
    updateSheetCounts(committedFilterState);
    closeRecordFilterSheet({ restoreFocus: true });
}

function onRecordsBreakpointChange(event) {
    if (event.matches) return;
    if (document.body.classList.contains('records-filters-open')) {
        writeDraftToControls(committedFilterState);
        updateSheetCounts(committedFilterState);
        closeRecordFilterSheet({ restoreFocus: false });
    }
}

// ========== 数据加载 ==========

function startRecordsBusy() {
    if (recordsLoadingTimer || recordsLoadingShown) return;
    recordsLoadingTimer = setTimeout(function() {
        recordsLoadingTimer = null;
        if (!recordsRequestSerial) return;
        recordsLoadingShown = true;
        setAppTableLoading(true, 'records-table-wrap');
        const wrap = document.getElementById('records-table-wrap');
        if (wrap) wrap.setAttribute('aria-busy', 'true');
    }, RECORDS_LOADING_DELAY);
}

function stopRecordsBusy() {
    if (recordsLoadingTimer) {
        clearTimeout(recordsLoadingTimer);
        recordsLoadingTimer = null;
    }
    if (recordsLoadingShown) {
        recordsLoadingShown = false;
        setAppTableLoading(false, 'records-table-wrap');
    }
    const wrap = document.getElementById('records-table-wrap');
    if (wrap) wrap.removeAttribute('aria-busy');
}

function buildRecordSearchHaystack(record) {
    return normalizeSearchText([
        record.title,
        record.ori_title,
        record.bgm_title,
        record.user_name,
        record.message,
        record.source,
        record.match_method,
        record.status,
        getSyncRecordStatusText(record.status),
        `S${record.season}E${record.episode}`,
    ].join(' '));
}

function matchesRecordTokens(record, tokens) {
    const haystack = buildRecordSearchHaystack(record);
    return tokens.every(function(token) {
        return haystack.indexOf(token) !== -1;
    });
}

async function fetchRecordsWithSearch(state, page, limit, serial) {
    const apiFilters = buildApiFilters(state);
    const tokens = normalizeSearchText(state.search).split(/\s+/).filter(Boolean);
    const cacheKey = JSON.stringify(apiFilters) + '|' + tokens.join(' ');

    if (!recordsSearchCache || recordsSearchCache.key !== cacheKey) {
        const all = [];
        let scannedTotal = 0;
        let offset = 0;
        while (offset < RECORDS_SEARCH_MAX_SCAN) {
            const chunkLimit = Math.min(RECORDS_SEARCH_CHUNK, RECORDS_SEARCH_MAX_SCAN - offset);
            const params = new URLSearchParams({
                limit: chunkLimit,
                offset: offset,
                ...apiFilters,
            });
            const response = await apiFetch(`/api/records?${params}`);
            if (serial !== recordsRequestSerial) return null;
            if (!response || response.status !== 'success' || !response.data) {
                throw new Error('加载记录失败');
            }
            const batch = Array.isArray(response.data.records) ? response.data.records : [];
            const total = Number(response.data.total) || 0;
            if (offset === 0) scannedTotal = total;
            all.push.apply(all, batch);
            offset += batch.length;
            if (batch.length < chunkLimit || offset >= scannedTotal) break;
        }
        const matched = all.filter(function(record) {
            return matchesRecordTokens(record, tokens);
        });
        recordsSearchCache = {
            key: cacheKey,
            records: matched,
            scanned: all.length,
            scannedTotal: scannedTotal,
        };
    }

    const matched = recordsSearchCache.records;
    const start = (page - 1) * limit;
    return {
        records: matched.slice(start, start + limit),
        total: matched.length,
        scanned: recordsSearchCache.scanned,
        scannedTotal: recordsSearchCache.scannedTotal,
        searchActive: true,
    };
}

async function loadRecords(page = 1, limit = currentLimit, options = {}) {
    const opts = options || {};
    const safePage = Math.max(1, parseInt(page, 10) || 1);
    const safeLimit = Math.max(1, parseInt(limit, 10) || currentLimit || APP_TABLE_PAGE_SIZE);
    const state = Object.assign({}, committedFilterState);
    const serial = ++recordsRequestSerial;

    currentPage = safePage;
    currentLimit = safeLimit;
    currentFilters = buildApiFilters(state);
    if (opts.force) recordsSearchCache = null;

    startRecordsBusy();

    try {
        let result;
        if (state.search) {
            result = await fetchRecordsWithSearch(state, safePage, safeLimit, serial);
            if (!result) return;
        } else {
            const params = new URLSearchParams({
                limit: safeLimit,
                offset: (safePage - 1) * safeLimit,
                ...buildApiFilters(state),
            });
            const response = await apiFetch(`/api/records?${params}`);
            if (serial !== recordsRequestSerial) return;
            if (!response || response.status !== 'success' || !response.data) {
                throw new Error('加载记录失败');
            }
            result = {
                records: Array.isArray(response.data.records) ? response.data.records : [],
                total: Number(response.data.total) || 0,
                searchActive: false,
            };
        }

        if (serial !== recordsRequestSerial) return;

        stopRecordsBusy();
        hideRecordsError();
        recordsHasRendered = true;
        displayRecords(result.records, {
            searchActive: Boolean(result.searchActive),
            searchTerm: state.search,
        });
        renderRecordsResultBar(result);
        renderAppPagination({
            total: result.total,
            currentPage: safePage,
            limit: safeLimit,
            onPageChange: function(p) {
                loadRecords(p, currentLimit);
            },
        });
        syncRecordsUrl(state, safePage);
    } catch (error) {
        if (serial !== recordsRequestSerial) return;
        stopRecordsBusy();
        console.error('加载记录失败:', error);
        showRecordsError(error && error.message ? error.message : '请求失败');
    }
}

function refreshRecords() {
    loadRecords(currentPage, currentLimit, { force: true });
}

function retryLoadRecords() {
    loadRecords(currentPage, currentLimit, { force: true });
}

function syncRecordsUrl(state, page) {
    try {
        const url = new URL(window.location.href);
        const sp = url.searchParams;
        ['q', 'status', 'source', 'source_prefix', 'match_method', 'page'].forEach(function(key) {
            sp.delete(key);
        });
        if (state.search) sp.set('q', state.search);
        if (state.status) sp.set('status', state.status);
        if (state.source === 'retry') {
            sp.set('source_prefix', 'retry-');
        } else if (state.source) {
            sp.set('source', state.source);
        }
        if (state.match_method) sp.set('match_method', state.match_method);
        if (page > 1) sp.set('page', String(page));
        const nextUrl = url.pathname + (sp.toString() ? `?${sp.toString()}` : '') + url.hash;
        if (nextUrl !== window.location.pathname + window.location.search + window.location.hash) {
            history.replaceState(history.state, '', nextUrl);
        }
    } catch (error) {
        console.warn('同步筛选地址失败:', error);
    }
}

// ========== 列表渲染 ==========

function renderRecordsResultBar(meta) {
    const noteEl = document.getElementById('records-search-note');
    if (!noteEl) return;
    if (meta.searchActive && meta.scannedTotal > meta.scanned) {
        noteEl.textContent = `仅扫描最近 ${meta.scanned} 条（共 ${meta.scannedTotal} 条），可缩小筛选范围`;
        noteEl.classList.remove('is-hidden');
    } else if (meta.searchActive && meta.searchTerm) {
        noteEl.textContent = `已扫描 ${meta.scanned} 条记录`;
        noteEl.classList.remove('is-hidden');
    } else {
        noteEl.textContent = '';
        noteEl.classList.add('is-hidden');
    }
}

function hideRecordsError() {
    const errorBox = document.getElementById('records-load-error');
    if (errorBox) errorBox.classList.add('is-hidden');
}

function showRecordsError(message) {
    const errorBox = document.getElementById('records-load-error');
    const errorText = document.getElementById('records-load-error-text');
    const detail = String(message || '请求失败').slice(0, 120);
    if (errorBox) {
        if (errorText) {
            errorText.textContent = recordsHasRendered
                ? `加载失败，下方显示的是上次加载的结果（${detail}）。`
                : `加载同步记录失败（${detail}）。`;
        }
        errorBox.classList.remove('is-hidden');
    }
    if (!recordsHasRendered) {
        renderRecordsErrorRow(detail);
    }
}

function renderRecordsErrorRow(detail) {
    const tbody = document.querySelector('#records-table tbody');
    if (!tbody) return;
    const row = document.createElement('tr');
    row.className = 'records-empty-row';
    row.innerHTML = `
        <td colspan="7">
            <div class="app-empty-state records-error-state" role="status">
                <i class="bi bi-wifi-off app-empty-state__icon" aria-hidden="true"></i>
                <div>加载同步记录失败</div>
                <div class="text-muted small mt-1">${escapeHtml(detail)}，请检查网络或稍后重试。</div>
                <button type="button" class="btn btn-sm btn-outline-primary mt-3" onclick="retryLoadRecords()">
                    <i class="bi bi-arrow-clockwise me-1" aria-hidden="true"></i>重新加载
                </button>
            </div>
        </td>`;
    tbody.innerHTML = '';
    tbody.appendChild(row);
}

function formatRecordListTime(raw) {
    if (!raw) return { date: '-', clock: '', full: '-', iso: '' };
    const date = new Date(raw);
    if (isNaN(date.getTime())) {
        const safe = escapeHtml(String(raw));
        return { date: safe, clock: '', full: safe, iso: '' };
    }
    const pad = function(n) {
        return String(n).padStart(2, '0');
    };
    const now = new Date();
    const sameYear = date.getFullYear() === now.getFullYear();
    const dateText = `${sameYear ? '' : `${date.getFullYear()}-`}${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
    const clockText = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
    let full = '';
    try {
        full = formatDate(raw) || date.toLocaleString();
    } catch (error) {
        full = date.toLocaleString();
    }
    return {
        date: escapeHtml(dateText),
        clock: escapeHtml(clockText),
        full: escapeHtml(full),
        iso: date.toISOString(),
    };
}

function getRecordTypeLabel(record) {
    const mt = String(record.media_type || 'episode').toLowerCase();
    return mt === 'movie' ? '电影' : '剧集';
}

function padEpisodeNumber(value) {
    const n = Number(value);
    if (!Number.isFinite(n) || n < 0) return '00';
    return String(Math.trunc(n)).padStart(2, '0');
}

function buildRecordStatusText(record) {
    return getSyncRecordStatusText(record.status);
}

function buildRecordActionsHtml(record) {
    const actions = [];
    actions.push(
        `<button type="button" class="btn btn-action btn-outline-primary" onclick="showRecordDetail(${record.id})" title="查看详情" aria-label="查看详情">` +
        '<i class="bi bi-eye" aria-hidden="true"></i></button>'
    );
    if (record.subject_id) {
        actions.push(
            `<a href="https://bgm.tv/subject/${record.subject_id}" target="_blank" rel="noopener" class="btn btn-action btn-outline-secondary" title="Bangumi 番剧" aria-label="在 Bangumi 打开条目">` +
            '<i class="bi bi-collection" aria-hidden="true"></i></a>'
        );
    }
    if (record.episode_id) {
        actions.push(
            `<a href="https://bgm.tv/ep/${record.episode_id}" target="_blank" rel="noopener" class="btn btn-action btn-outline-secondary" title="Bangumi 剧集" aria-label="在 Bangumi 打开单集">` +
            '<i class="bi bi-play-circle" aria-hidden="true"></i></a>'
        );
    }
    if (record.status === 'error' || record.status === 'ignored') {
        actions.push(
            `<button type="button" class="btn btn-action btn-outline-info" onclick="viewCandidateByRecord(${record.id})" title="查看候选" aria-label="查看匹配候选">` +
            '<i class="bi bi-list-ul" aria-hidden="true"></i></button>'
        );
        actions.push(
            `<button type="button" class="btn btn-action btn-outline-danger" data-blacklist-title="${escapeHtml(record.bgm_title || record.title || '')}" onclick="addRecordToBlacklistFromBtn(this)" title="加入屏蔽关键词" aria-label="加入屏蔽关键词">` +
            '<i class="bi bi-shield-x" aria-hidden="true"></i></button>'
        );
    }
    if (record.status !== 'success' && record.status !== 'retried') {
        actions.push(
            `<button type="button" class="btn btn-action btn-outline-warning" onclick="retrySync(${record.id})" title="重试同步" aria-label="重试同步">` +
            '<i class="bi bi-arrow-clockwise" aria-hidden="true"></i></button>'
        );
    }
    return actions.join('');
}

function getRecordPosterSid(record) {
    const raw = record && record.subject_id != null ? String(record.subject_id).trim() : '';
    return /^\d+$/.test(raw) && Number(raw) > 0 ? raw : '';
}

function buildRecordPosterHtml(record) {
    const sid = getRecordPosterSid(record);
    return `<span class="records-poster" data-poster-sid="${sid}" aria-hidden="true">` +
        '<i class="bi bi-film records-poster__icon" aria-hidden="true"></i></span>';
}

function buildRecordRowHtml(record) {
    const title = record.bgm_title || record.title || '（无标题）';
    const oriTitle = record.ori_title && record.ori_title !== title ? record.ori_title : '';
    const escapedTitle = escapeHtml(title);
    const epLabel = `S${padEpisodeNumber(record.season)}E${padEpisodeNumber(record.episode)}`;
    const typeLabel = getRecordTypeLabel(record);
    const statusColor = getSyncRecordStatusColor(record.status);
    const statusText = escapeHtml(buildRecordStatusText(record) || record.status || '未知');
    const methodLabel = record.match_method
        ? (typeof getMatchMethodMeta === 'function'
            ? getMatchMethodMeta(record.match_method)[1]
            : record.match_method)
        : '';
    const methodBadge = record.match_method
        ? (typeof renderMatchMethodBadge === 'function'
            ? renderMatchMethodBadge(record.match_method)
            : `<span class="badge rounded-pill bg-secondary">${escapeHtml(record.match_method)}</span>`)
        : '';
    const message = record.message ? String(record.message) : '';
    const escapedMessage = escapeHtml(message);
    const source = escapeHtml(record.source || '未知');
    const sourceClass = typeof getSourceTlClass === 'function' ? getSourceTlClass(record.source) : 'default';
    const time = formatRecordListTime(record.timestamp);
    const userName = escapeHtml(record.user_name || '');

    return `
        <td class="records-cell-main">
            ${buildRecordPosterHtml(record)}
            <div class="records-main-body">
                <div class="records-title" title="${escapedTitle}">${escapedTitle}</div>
                ${oriTitle ? `<div class="records-ori-title" title="${escapeHtml(oriTitle)}">${escapeHtml(oriTitle)}</div>` : ''}
                <div class="records-main-meta">
                    <span class="records-ep">${epLabel}</span>
                    <span class="records-type">${typeLabel}</span>
                    ${userName ? `<span class="records-user" title="同步用户"><i class="bi bi-person" aria-hidden="true"></i>${userName}</span>` : ''}
                </div>
            </div>
        </td>
        <td class="records-cell-source">
            <span class="badge rounded-pill tl-source--${escapeHtml(sourceClass)}" title="来源：${source}">${source}</span>
        </td>
        <td class="records-cell-result">
            <div class="records-result-line">
                <span class="badge rounded-pill bg-${escapeHtml(statusColor)}">${statusText}</span>
            </div>
        </td>
        <td class="records-cell-method">
            ${record.match_method
                ? `<div class="records-method" title="匹配方式：${escapeHtml(methodLabel)}">${methodBadge}</div>`
                : '<span class="records-method records-method--empty" aria-hidden="true">—</span>'}
        </td>
        <td class="records-cell-message">
            ${message ? `<div class="records-message" title="${escapedMessage}">${escapedMessage}</div>` : '<span class="records-message records-message--empty">—</span>'}
        </td>
        <td class="records-cell-actions">
            <div class="records-actions">${buildRecordActionsHtml(record)}</div>
        </td>
        <td class="records-cell-time">
            <time class="records-time__datetime" datetime="${escapeHtml(time.iso)}" title="${time.full}">
                <span class="records-time__date">${time.date}</span>
                ${time.clock ? `<span class="records-time__clock">${time.clock}</span>` : ''}
            </time>
        </td>`;
}

function buildRecordsEmptyHtml(meta) {
    const isFiltered = hasActiveRecordFilters(committedFilterState);
    if (isFiltered) {
        const term = meta && meta.searchTerm ? `「${escapeHtml(meta.searchTerm)}」` : '';
        const title = term ? `没有匹配${term}的记录` : '没有符合筛选条件的记录';
        return {
            html: `
                <div class="app-empty-state records-empty-state">
                    <i class="bi bi-search app-empty-state__icon" aria-hidden="true"></i>
                    <div>${title}</div>
                    <div class="text-muted small mt-1">可尝试减少关键词，或移除部分已生效条件后重试。</div>
                    <button type="button" class="btn btn-sm btn-outline-secondary mt-3" onclick="resetRecordFiltersAndReload()">
                        <i class="bi bi-arrow-counterclockwise me-1" aria-hidden="true"></i>清空搜索与筛选
                    </button>
                </div>`,
        };
    }
    return {
        html: `
            <div class="app-empty-state records-empty-state">
                <i class="bi bi-inbox app-empty-state__icon" aria-hidden="true"></i>
                <div>暂无同步记录</div>
                <div class="text-muted small mt-1">产生同步任务后，记录会显示在这里。</div>
                <button type="button" class="btn btn-sm btn-outline-secondary mt-3" onclick="refreshRecords()">
                    <i class="bi bi-arrow-clockwise me-1" aria-hidden="true"></i>刷新列表
                </button>
            </div>`,
    };
}

function applyRecordsPoster(sid, url) {
    if (!sid || !url) return;
    document.querySelectorAll('.records-poster[data-poster-sid="' + sid + '"]').forEach(function(box) {
        if (box.querySelector('img')) return;
        const img = document.createElement('img');
        img.alt = '';
        img.loading = 'lazy';
        img.decoding = 'async';
        img.addEventListener('load', function() {
            box.classList.add('is-loaded');
        });
        img.addEventListener('error', function() {
            img.remove();
            box.classList.remove('is-loaded');
        });
        img.src = url;
        box.appendChild(img);
    });
}

function hydrateRecordPosters(records) {
    if (!Array.isArray(records) || records.length === 0) return;
    const pending = [];
    const seen = new Set();
    records.forEach(function(record) {
        const sid = getRecordPosterSid(record);
        if (!sid || seen.has(sid)) return;
        seen.add(sid);
        if (RECORDS_POSTER_CACHE.has(sid)) {
            const cachedUrl = RECORDS_POSTER_CACHE.get(sid);
            if (cachedUrl) applyRecordsPoster(sid, cachedUrl);
            return;
        }
        pending.push(sid);
    });
    if (pending.length === 0) return;
    const params = new URLSearchParams();
    pending.forEach(function(sid) {
        params.append('subject_ids', sid);
    });
    apiFetch('/api/bgm/subjects/posters?' + params.toString())
        .then(function(data) {
            if (!data || data.status !== 'success') return;
            const posters = data.posters || {};
            pending.forEach(function(sid) {
                const url = posters[sid] || '';
                RECORDS_POSTER_CACHE.set(sid, url);
                if (url) applyRecordsPoster(sid, url);
            });
        })
        .catch(function(error) {
            console.warn('批量加载同步记录封面失败:', error);
        });
}

function displayRecords(records, meta) {
    const tbody = document.querySelector('#records-table tbody');
    if (!tbody) return;
    tbody.innerHTML = '';

    if (!records || records.length === 0) {
        const emptyRow = document.createElement('tr');
        emptyRow.className = 'records-empty-row';
        emptyRow.innerHTML = `<td colspan="7">${buildRecordsEmptyHtml(meta).html}</td>`;
        tbody.appendChild(emptyRow);
        return;
    }

    const fragment = document.createDocumentFragment();
    records.forEach(function(record) {
        const row = document.createElement('tr');
        row.className = `records-row records-row--${escapeHtml(record.status || 'unknown')}`;
        row.dataset.recordId = String(record.id);
        if (!isRecordsMobile()) {
            row.title = '双击查看明细';
        }
        row.innerHTML = buildRecordRowHtml(record);
        fragment.appendChild(row);
    });
    tbody.appendChild(fragment);
    hydrateRecordPosters(records);
}

// 一键加入屏蔽关键词（复用 blocked-keywords.js 的 BlockedKeywords 组件）
function addRecordToBlacklistFromBtn(btn) {
    const title = btn.dataset.blacklistTitle || '';
    if (!title.trim()) {
        showAlert('标题为空，无法加入黑名单', 'warning');
        return;
    }
    if (!window.BlockedKeywords) {
        showAlert('黑名单组件未加载', 'danger');
        return;
    }
    BlockedKeywords.addFromRecord(title);
}

// ========== 初始化 ==========

function initRecordFiltersFromUrl() {
    const sp = new URLSearchParams(window.location.search);
    const state = {
        search: sp.get('q') || '',
        status: sp.get('status') || '',
        source: sp.get('source_prefix') ? 'retry' : (sp.get('source') || ''),
        match_method: sp.get('match_method') || '',
    };
    writeDraftToControls(state);
    // 校验：URL 里的非法枚举值会在写入控件前被过滤，以控件实际值为准
    committedFilterState = getDraftFromControls();
    currentFilters = buildApiFilters(committedFilterState);
    updateFilterUI();
    const page = parseInt(sp.get('page') || '1', 10);
    return Number.isFinite(page) && page > 0 ? page : 1;
}

function bindRecordsFilterEvents() {
    const searchEl = document.getElementById('filter-search');
    if (searchEl) {
        searchEl.addEventListener('input', onSearchInput);
        searchEl.addEventListener('keydown', onSearchKeydown);
    }
    const clearSearchBtn = document.getElementById('filter-search-clear');
    if (clearSearchBtn) clearSearchBtn.addEventListener('click', onSearchClearClick);

    ['filter-status', 'filter-source', 'filter-match-method'].forEach(function(id) {
        const el = document.getElementById(id);
        if (el) el.addEventListener('change', onFilterControlChange);
    });

    const activeBox = document.getElementById('records-active-filters');
    if (activeBox) activeBox.addEventListener('click', onActiveFilterClick);

    const sheetTrigger = document.getElementById('records-sheet-open');
    if (sheetTrigger) {
        sheetTrigger.addEventListener('click', function() {
            openRecordFilterSheet();
        });
    }
    const sheetBackdrop = document.getElementById('records-filter-backdrop');
    if (sheetBackdrop) {
        sheetBackdrop.addEventListener('click', function() {
            cancelRecordFilterSheet();
        });
    }
    const closeBtn = document.querySelector('.records-filter-close');
    if (closeBtn) {
        closeBtn.addEventListener('click', function() {
            cancelRecordFilterSheet();
        });
    }

    const mq = window.matchMedia(RECORDS_MOBILE_QUERY);
    if (typeof mq.addEventListener === 'function') {
        mq.addEventListener('change', onRecordsBreakpointChange);
    } else if (typeof mq.addListener === 'function') {
        mq.addListener(onRecordsBreakpointChange);
    }
}

function bindRecordsRowDblClick() {
    const tbody = document.querySelector('#records-table tbody');
    if (!tbody) return;
    tbody.addEventListener('dblclick', function(event) {
        if (isRecordsMobile()) return;
        if (event.target.closest('a, button, input, select, textarea, .records-actions')) return;
        const row = event.target.closest('tr[data-record-id]');
        if (!row) return;
        const recordId = parseInt(row.dataset.recordId, 10);
        if (!isNaN(recordId) && recordId > 0) {
            showRecordDetail(recordId);
        }
    });
}

document.addEventListener('DOMContentLoaded', function() {
    bindAppTableMobileRowClick('#records-table', function(recordId) {
        showRecordDetail(recordId);
    });
    bindRecordsRowDblClick();
    bindRecordsFilterEvents();
    const initialPage = initRecordFiltersFromUrl();

    loadRecords(initialPage).then(function() {
        const params = new URLSearchParams(window.location.search);
        const openId = params.get('open');
        if (openId) {
            const rid = parseInt(openId, 10);
            if (!isNaN(rid) && rid > 0) {
                showRecordDetail(rid, {
                    scrollToMatch: params.get('tab') === 'match',
                    fromDeepLink: true,
                });
            }
        }
    });
});
