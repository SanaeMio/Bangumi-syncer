/**
 * 日志管理页：分组视图、筛选、自动刷新、一键复制、跟随最新
 *
 * 渲染层把每条日志解析成「时间 / 级别 / 消息」三列（消息列内可含 run/req/batch 标签与折叠堆栈），
 * 业务接口与参数保持不变；跟随状态只在用户停留末尾且没有选中文字时生效。
 */
(function () {
    'use strict';

    const DEFAULT_EXPAND_RECENT = 3;
    const COPY_FEEDBACK_MS = 2000;
    const FOCUS_HIGHLIGHT_MS = 3000;
    const FOLLOW_BOTTOM_THRESHOLD = 48;

    const TIMESTAMP_RE = /^\[(\d{4}\/\d{2}\/\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?)\]\s?/;
    const LEVEL_RE = /^\[(DEBUG|INFO|WARN(?:ING)?|ERROR)\]\s?/;
    const TAG_RE = /^\[(run|req|batch|mod):([^\]]+)\]\s?/;
    const STACK_HINT_RE = new RegExp(
        'Traceback \\(most recent call last\\):' +
        '|^\\s+File ".*", line \\d+' +
        '|^\\s+at\\s+[\\w.$<>]+' +
        '|^\\s*Caused by:' +
        '|^(?:[A-Za-z_$][\\w.$]*(?:Error|Exception|Warning)|Exception|Error)\\s*:',
        'm',
    );

    let autoRefreshInterval = null;
    let clearLogsModal = null;
    let lastModified = null;
    let lastSize = null;
    let lastGrouped = null;
    let lastDataSignature = null;
    /** @type {Record<string, boolean>} run_id -> true 表示折叠 */
    let groupCollapseState = {};
    /** 已展开的堆栈 key（跨轮询/重绘保留展开状态） */
    let openStackKeys = new Set();
    /** @type {?string} 待定位高亮的 run_id（来自 URL ?run_id=xxx，定位后清空） */
    let pendingFocusRunId = null;
    /** 选中文字期间延迟渲染，避免刷新破坏选区 */
    let pendingRender = null;
    let requestSeq = 0;
    /** loading | content | empty | error */
    let currentLogState = 'loading';
    let appliedFilter = { level: '', search: '', limit: '100', grouped: true };
    let logWrapEnabled = true;
    /** 用户离开末尾或选中文字时暂停自动跟随 */
    let followPaused = false;
    /** 暂停期间是否又来了新日志（「回到最新」上显示小圆点） */
    let hasNewLogs = false;
    /** 应用筛选/清空后强制重建分组卡片，重置折叠默认值 */
    let forceGroupRebuild = false;

    document.addEventListener('DOMContentLoaded', function () {
        const modalEl = document.getElementById('clearLogsModal');
        if (modalEl && typeof bootstrap !== 'undefined') {
            clearLogsModal = new bootstrap.Modal(modalEl);
        }
        applyUrlRunIdFocus();
        initFilterControls();
        initWrapToggle();
        initFollowTracking();
        loadLogs({ reason: 'init' });
        startAutoRefresh();

        const autoRefresh = document.getElementById('auto-refresh');
        if (autoRefresh) {
            autoRefresh.addEventListener('change', function () {
                if (this.checked) {
                    startAutoRefresh();
                } else {
                    stopAutoRefresh();
                }
            });
        }

        const groupedView = document.getElementById('grouped-view');
        if (groupedView) {
            groupedView.addEventListener('change', function () {
                lastModified = null;
                lastGrouped = null;
                lastDataSignature = null;
                groupCollapseState = {};
                openStackKeys.clear();
                pendingRender = null;
                followPaused = false;
                hasNewLogs = false;
                clearLogSelection();
                loadLogs({ showLoading: true, reason: 'group' });
            });
        }

        // 标签页隐藏时暂停自动刷新，可见时恢复（尊重用户 autoRefresh 开关）
        document.addEventListener('visibilitychange', function () {
            const checkbox = document.getElementById('auto-refresh');
            const userEnabled = checkbox ? checkbox.checked : true;
            if (document.hidden) {
                stopAutoRefresh();
            } else if (userEnabled) {
                startAutoRefresh();
            }
        });
    });

    function startAutoRefresh() {
        stopAutoRefresh();
        autoRefreshInterval = setInterval(function () {
            loadLogs({ reason: 'poll' });
        }, 5000);
    }

    function stopAutoRefresh() {
        if (autoRefreshInterval) {
            clearInterval(autoRefreshInterval);
            autoRefreshInterval = null;
        }
    }

    // ── 筛选控件 ──────────────────────────────────────────────────────────

    function initFilterControls() {
        const filters = document.getElementById('log-filters');
        const toggle = document.getElementById('log-filter-toggle');
        const search = document.getElementById('log-search');
        const level = document.getElementById('log-level');

        if (toggle && filters) {
            toggle.addEventListener('click', function () {
                setFilterExpanded(!filters.classList.contains('is-open'));
            });
        }
        if (search) {
            search.addEventListener('keydown', function (event) {
                if (event.key === 'Enter') {
                    event.preventDefault();
                    applyLogFilter();
                }
            });
            search.addEventListener('input', updateFilterCount);
        }
        if (level) {
            level.addEventListener('change', updateFilterCount);
        }
        updateFilterCount();
    }

    function setFilterExpanded(expanded) {
        const filters = document.getElementById('log-filters');
        const toggle = document.getElementById('log-filter-toggle');
        if (!filters || !toggle) {
            return;
        }
        filters.classList.toggle('is-open', expanded);
        toggle.setAttribute('aria-expanded', expanded ? 'true' : 'false');
    }

    function getActiveFilterCount() {
        let count = 0;
        const level = document.getElementById('log-level');
        const search = document.getElementById('log-search');
        if (level && level.value) {
            count += 1;
        }
        if (search && search.value.trim()) {
            count += 1;
        }
        return count;
    }

    function updateFilterCount() {
        const countEl = document.getElementById('log-filter-count');
        if (!countEl) {
            return;
        }
        const count = getActiveFilterCount();
        countEl.textContent = String(count);
        countEl.classList.toggle('is-hidden', count === 0);
    }

    function getFilterState() {
        const levelEl = document.getElementById('log-level');
        const searchEl = document.getElementById('log-search');
        const limitEl = document.getElementById('log-lines-limit');
        const groupedEl = document.getElementById('grouped-view');
        return {
            level: levelEl ? levelEl.value : '',
            search: searchEl ? searchEl.value.trim() : '',
            limit: limitEl ? limitEl.value : '100',
            grouped: groupedEl ? groupedEl.checked : true,
        };
    }

    function hasActiveFilters(filter) {
        return !!(filter && (filter.level || filter.search));
    }

    // ── 换行开关 ──────────────────────────────────────────────────────────

    function initWrapToggle() {
        applyWrapPreference();
        const btn = document.getElementById('log-wrap-toggle');
        if (!btn) {
            return;
        }
        btn.addEventListener('click', function () {
            logWrapEnabled = !logWrapEnabled;
            const scrollEl = getScrollContainer();
            const top = scrollEl ? scrollEl.scrollTop : 0;
            applyWrapPreference();
            const next = getScrollContainer();
            if (next) {
                next.scrollTop = followPaused ? top : next.scrollHeight;
            }
        });
    }

    function applyWrapPreference() {
        const container = document.getElementById('log-content');
        if (container) {
            container.classList.toggle('log-viewer--nowrap', !logWrapEnabled);
        }
        const btn = document.getElementById('log-wrap-toggle');
        if (btn) {
            btn.setAttribute('aria-pressed', logWrapEnabled ? 'true' : 'false');
            btn.title = logWrapEnabled
                ? '长行自动换行（点击切换为不换行）'
                : '长行不换行，可横向滚动（点击切换为自动换行）';
        }
    }

    // ── 跟随最新 / 回到最新 ────────────────────────────────────────────────

    function initFollowTracking() {
        const container = document.getElementById('log-content');
        if (container) {
            // scroll 不冒泡，但捕获阶段能拿到后代滚动容器（分组模式为 .log-groups-scroll）
            container.addEventListener('scroll', handleLogScroll, true);
        }
        document.addEventListener('selectionchange', handleSelectionChange);
    }

    function handleLogScroll(event) {
        if (currentLogState !== 'content') {
            return;
        }
        const scrollEl = getScrollContainer();
        if (!scrollEl || event.target !== scrollEl) {
            return;
        }
        if (isNearBottom(scrollEl)) {
            if (followPaused && !hasActiveSelection()) {
                followPaused = false;
                hasNewLogs = false;
            }
        } else if (!followPaused) {
            followPaused = true;
        }
        updateFollowButton();
    }

    function handleSelectionChange() {
        if (currentLogState !== 'content') {
            return;
        }
        if (hasActiveSelection()) {
            if (!followPaused) {
                followPaused = true;
                updateFollowButton();
            }
            return;
        }
        if (pendingRender) {
            flushPendingRender();
        }
        const scrollEl = getScrollContainer();
        if (followPaused && scrollEl && isNearBottom(scrollEl)) {
            followPaused = false;
            hasNewLogs = false;
            updateFollowButton();
        }
    }

    function flushPendingRender() {
        if (!pendingRender) {
            return;
        }
        const pending = pendingRender;
        pendingRender = null;
        // 仅因选中文字而暂停、且当时仍停留在末尾：补渲染后继续跟随最新；
        // 若用户此前已向上翻阅，则保持暂停与滚动位置。
        const scrollEl = getScrollContainer();
        const resumeFollow = followPaused && !!scrollEl && isNearBottom(scrollEl);
        if (resumeFollow) {
            followPaused = false;
        }
        renderLoadedData(pending.data, pending.filter, pending.grouped, pending.terms);
        if (resumeFollow) {
            followPaused = false;
            hasNewLogs = false;
            scrollToBottom();
        }
        updateFollowButton();
    }

    function hasActiveSelection() {
        const selection = window.getSelection ? window.getSelection() : null;
        if (!selection || selection.rangeCount === 0 || selection.isCollapsed) {
            return false;
        }
        const container = document.getElementById('log-content');
        if (!container) {
            return false;
        }
        const anchor = selection.anchorNode;
        const focus = selection.focusNode;
        return !!(
            (anchor && container.contains(anchor))
            || (focus && container.contains(focus))
        );
    }

    function clearLogSelection() {
        const selection = window.getSelection ? window.getSelection() : null;
        if (!selection || selection.rangeCount === 0 || selection.isCollapsed) {
            return;
        }
        const container = document.getElementById('log-content');
        if (!container) {
            return;
        }
        if (container.contains(selection.anchorNode) || container.contains(selection.focusNode)) {
            selection.removeAllRanges();
        }
    }

    function updateFollowButton() {
        const btn = document.getElementById('log-back-to-latest');
        if (!btn) {
            return;
        }
        const scrollEl = getScrollContainer();
        const awayFromBottom = scrollEl ? !isNearBottom(scrollEl) : false;
        const show = currentLogState === 'content' && (followPaused || awayFromBottom);
        btn.classList.toggle('is-hidden', !show);
        btn.setAttribute('aria-hidden', show ? 'false' : 'true');
        btn.classList.toggle('log-follow-btn--new', show && hasNewLogs);
    }

    function scrollToBottom() {
        const scrollEl = getScrollContainer();
        if (!scrollEl) {
            return;
        }
        scrollEl.scrollTop = scrollEl.scrollHeight;
        window.requestAnimationFrame(function () {
            if (followPaused || currentLogState !== 'content') {
                return;
            }
            const next = getScrollContainer();
            if (next) {
                next.scrollTop = next.scrollHeight;
            }
        });
    }

    window.returnToLatestLogs = function returnToLatestLogs() {
        clearLogSelection();
        if (pendingRender) {
            flushPendingRender();
        }
        followPaused = false;
        hasNewLogs = false;
        scrollToBottom();
        updateFollowButton();
    };

    // ── 数据加载 ──────────────────────────────────────────────────────────

    function applyUrlRunIdFocus() {
        const params = new URLSearchParams(window.location.search);
        const runId = (params.get('run_id') || '').trim();
        if (!runId) {
            return;
        }
        pendingFocusRunId = runId;
        const groupedCheckbox = document.getElementById('grouped-view');
        if (groupedCheckbox && !groupedCheckbox.checked) {
            groupedCheckbox.checked = true;
            lastGrouped = null;
        }
        const searchInput = document.getElementById('log-search');
        if (searchInput) {
            searchInput.value = '[run:' + runId + ']';
        }
        // 目标 run_id 的日志行可能不在默认的尾部 100 行内，自动切到「全部」
        // 确保能定位到该次同步的完整日志（日志文件有轮转上限，全量可控）
        const limitSelect = document.getElementById('log-lines-limit');
        if (limitSelect && limitSelect.value !== 'all') {
            limitSelect.value = 'all';
        }
        lastModified = null;
    }

    async function loadLogs(options) {
        const opts = Object.assign({ showLoading: false, reason: 'poll' }, options || {});
        const filter = getFilterState();
        const grouped = filter.grouped;
        const requestId = ++requestSeq;

        if (opts.showLoading) {
            renderLoadingState();
        }

        let data;
        try {
            const params = new URLSearchParams();
            if (filter.level) params.set('level', filter.level);
            if (filter.search) params.set('search', filter.search);
            if (filter.limit) params.set('limit', filter.limit);
            if (grouped) params.set('grouped', 'true');
            const controlsMatchApplied = filter.level === appliedFilter.level
                && filter.search === appliedFilter.search
                && filter.limit === appliedFilter.limit
                && grouped === appliedFilter.grouped;
            if (
                opts.reason === 'poll'
                && controlsMatchApplied
                && lastModified !== null
                && lastSize !== null
            ) {
                params.set('modified', String(lastModified));
                params.set('size', String(lastSize));
            }
            const response = await apiFetch('/api/logs?' + params.toString());
            if (requestId !== requestSeq) {
                return;
            }
            if (!response || response.status !== 'success' || !response.data) {
                throw new Error((response && response.message) || '日志接口返回异常');
            }
            data = response.data;
        } catch (error) {
            if (requestId !== requestSeq) {
                return;
            }
            console.error('加载日志失败:', error);
            lastModified = null;
            lastGrouped = null;
            renderErrorState(error && error.message ? error.message : '');
            return;
        }

        if (requestId !== requestSeq) {
            return;
        }
        if (data && data.not_modified) {
            updateFollowButton();
            return;
        }
        handleLoadedData(data, filter, grouped, opts);
    }

    function handleLoadedData(data, filter, grouped, opts) {
        const stats = data.stats || { size: 0, lines: 0, modified: null, errors: 0 };
        const isEmpty = grouped
            ? (data.groups || []).length === 0 && (data.orphans || []).length === 0
            : !(data.content && data.content.trim());
        const sameSignature = lastModified !== null
            && stats.modified === lastModified
            && lastSize !== null
            && stats.size === lastSize
            && lastGrouped === grouped;

        if (
            sameSignature
            && !opts.showLoading
            && currentLogState === (isEmpty ? 'empty' : 'content')
        ) {
            updateFollowButton();
            return;
        }

        const dataSig = buildDataSignature(data, grouped);
        const changed = lastDataSignature !== null && lastDataSignature !== dataSig;
        const terms = buildHighlightTerms(filter.search);
        lastModified = stats.modified;
        lastSize = stats.size != null ? stats.size : null;
        lastGrouped = grouped;
        lastDataSignature = dataSig;

        // 用户选中文字时先不重绘，避免连续刷新破坏选区；选区清除后再补渲染
        if (hasActiveSelection() && currentLogState === 'content') {
            pendingRender = { data: data, filter: filter, grouped: grouped, terms: terms };
            if (changed) {
                hasNewLogs = true;
            }
            updateFollowButton();
            return;
        }

        renderLoadedData(data, filter, grouped, terms);
        if (changed && followPaused) {
            hasNewLogs = true;
        }
        updateFollowButton();
    }

    function renderLoadedData(data, filter, grouped, terms) {
        const stats = data.stats || { size: 0, lines: 0, modified: null, errors: 0 };
        appliedFilter = filter;
        displayLogStats(stats);
        updateDebugHint(data.debug_mode);

        if (grouped) {
            const groups = data.groups || [];
            const orphans = data.orphans || [];
            if (groups.length === 0 && orphans.length === 0) {
                renderEmptyState(filter);
            } else {
                displayGroupedLogs(groups, orphans, data.debug_mode, terms);
                focusPendingGroupCard();
            }
        } else {
            const content = data.content || '';
            if (!content.trim()) {
                renderEmptyState(filter);
            } else {
                displayLogContent(content, terms);
            }
        }
        updateFollowButton();
    }

    function buildDataSignature(data, grouped) {
        const stats = data.stats || {};
        if (grouped) {
            const groups = data.groups || [];
            const last = groups.length ? groups[groups.length - 1] : null;
            return [
                'g', stats.modified, stats.size, stats.lines, groups.length,
                last ? last.line_count : 0, (data.orphans || []).length,
            ].join('|');
        }
        const content = data.content || '';
        return ['p', stats.modified, stats.size, stats.lines, content.length].join('|');
    }

    // ── 状态渲染（loading / empty / error） ───────────────────────────────

    function renderLoadingState() {
        const container = document.getElementById('log-content');
        if (!container) {
            return;
        }
        currentLogState = 'loading';
        container.classList.remove('log-viewer--grouped');
        container.dataset.logState = 'loading';
        container.setAttribute('aria-busy', 'true');
        container.innerHTML =
            '<div class="app-loading-state">' +
            '<div class="app-skeleton-stack" role="status" aria-live="polite">' +
            '<span class="visually-hidden">正在加载日志...</span>' +
            '<div class="app-skeleton app-skeleton--title"></div>' +
            '<div class="app-skeleton app-skeleton--line"></div>' +
            '<div class="app-skeleton app-skeleton--line app-skeleton--short"></div>' +
            '</div></div>';
        updateFollowButton();
    }

    function renderEmptyState(filter) {
        const container = document.getElementById('log-content');
        if (!container) {
            return;
        }
        currentLogState = 'empty';
        container.classList.remove('log-viewer--grouped');
        container.dataset.logState = 'empty';
        container.setAttribute('aria-busy', 'false');
        container.innerHTML = '';

        const filtered = hasActiveFilters(filter);
        const wrap = document.createElement('div');
        wrap.className = 'app-empty-state';

        const icon = document.createElement('i');
        icon.className = 'bi ' + (filtered ? 'bi-funnel' : 'bi-journal-text') + ' app-empty-state__icon';
        icon.setAttribute('aria-hidden', 'true');
        wrap.appendChild(icon);

        const title = document.createElement('p');
        title.className = 'app-empty-state__title';
        title.textContent = filtered ? '没有匹配的日志' : '暂无日志';
        wrap.appendChild(title);

        const desc = document.createElement('p');
        desc.className = 'app-empty-state__description';
        desc.textContent = filtered
            ? '没有符合当前筛选条件的日志，试试更换关键词或日志级别。'
            : '日志文件当前为空，或尚未产生新的日志内容。';
        wrap.appendChild(desc);

        if (filtered) {
            const actions = document.createElement('div');
            actions.className = 'app-empty-state__actions';
            const resetBtn = document.createElement('button');
            resetBtn.type = 'button';
            resetBtn.className = 'btn btn-outline-secondary btn-sm';
            resetBtn.innerHTML = '<i class="bi bi-arrow-counterclockwise me-1" aria-hidden="true"></i>重置筛选';
            resetBtn.addEventListener('click', function () {
                resetLogFilters();
            });
            actions.appendChild(resetBtn);
            wrap.appendChild(actions);
        }

        container.appendChild(wrap);
        updateFollowButton();
    }

    function renderErrorState(message) {
        const container = document.getElementById('log-content');
        if (!container) {
            return;
        }
        currentLogState = 'error';
        container.classList.remove('log-viewer--grouped');
        container.dataset.logState = 'error';
        container.setAttribute('aria-busy', 'false');
        container.innerHTML = '';

        const wrap = document.createElement('div');
        wrap.className = 'app-error-state';
        wrap.setAttribute('role', 'alert');

        const icon = document.createElement('i');
        icon.className = 'bi bi-exclamation-triangle app-error-state__icon';
        icon.setAttribute('aria-hidden', 'true');
        wrap.appendChild(icon);

        const title = document.createElement('p');
        title.className = 'app-error-state__title';
        title.textContent = '日志加载失败';
        wrap.appendChild(title);

        const desc = document.createElement('p');
        desc.className = 'app-error-state__description';
        const detail = (message || '').trim();
        desc.textContent = detail
            ? '无法获取日志内容（' + detail + '）。请确认服务运行正常后重试。'
            : '无法获取日志内容，请确认服务运行正常后重试。';
        wrap.appendChild(desc);

        const actions = document.createElement('div');
        actions.className = 'app-error-state__actions';
        const retryBtn = document.createElement('button');
        retryBtn.type = 'button';
        retryBtn.className = 'btn btn-primary app-error-state__retry';
        retryBtn.innerHTML = '<i class="bi bi-arrow-clockwise me-1" aria-hidden="true"></i>重试';
        retryBtn.addEventListener('click', function () {
            loadLogs({ showLoading: true, reason: 'retry' });
        });
        actions.appendChild(retryBtn);
        wrap.appendChild(actions);

        container.appendChild(wrap);
        updateFollowButton();
    }

    // ── 统计与调试提示 ────────────────────────────────────────────────────

    function displayLogStats(stats) {
        const sizeEl = document.getElementById('log-size');
        const linesEl = document.getElementById('log-lines');
        const modifiedEl = document.getElementById('log-modified');
        const errorsEl = document.getElementById('log-errors');
        const size = Number(stats.size || 0);
        const lines = Number(stats.lines || 0);
        const errors = Number(stats.errors || 0);

        if (sizeEl) {
            sizeEl.textContent = formatFileSize(size);
        }
        if (linesEl) {
            linesEl.title = '日志文件总行数（整文件统计，不受筛选影响）';
            animateLogStatNumber(linesEl, lines);
        }
        if (modifiedEl) {
            if (stats.modified) {
                const modDate = new Date(stats.modified);
                modifiedEl.textContent =
                    (modDate.getMonth() + 1) + '/' + modDate.getDate() + ' ' +
                    modDate.toTimeString().slice(0, 5);
            } else {
                modifiedEl.textContent = '-';
            }
        }
        if (errorsEl) {
            errorsEl.title = 'ERROR 级别日志条数（整文件统计，不受筛选影响）';
            animateLogStatNumber(errorsEl, errors);
            errorsEl.classList.toggle('text-danger', errors > 0);
        }
    }

    // 纯数字统计复用看板的数字补间动效（ui-utils.js），保留千分位格式与 reduced-motion 降级
    function animateLogStatNumber(el, value) {
        const formatted = value.toLocaleString();
        if (typeof window.animateStatNumber === 'function') {
            window.animateStatNumber(el, formatted, {
                format: function (current) {
                    return Math.round(current).toLocaleString();
                },
            });
        } else {
            el.textContent = formatted;
        }
    }

    function updateDebugHint(debugMode) {
        const hint = document.getElementById('debug-mode-hint');
        if (!hint) {
            return;
        }
        hint.classList.toggle('d-none', !debugMode);
    }

    // ── 纯文本视图 ────────────────────────────────────────────────────────

    function displayLogContent(content, terms) {
        const container = document.getElementById('log-content');
        if (!container) {
            return;
        }
        const prevTop = container.scrollTop;
        container.classList.remove('log-viewer--grouped');
        container.classList.toggle('log-viewer--nowrap', !logWrapEnabled);
        container.innerHTML = '';

        const lines = content.split(/\r?\n/);
        while (lines.length && lines[lines.length - 1] === '') {
            lines.pop();
        }
        const list = document.createElement('div');
        list.className = 'log-lines log-lines--plain';
        list.appendChild(renderLogLines(lines, { groupKey: 'plain', terms: terms }));
        container.appendChild(list);

        currentLogState = 'content';
        container.dataset.logState = 'content';
        container.setAttribute('aria-busy', 'false');

        if (followPaused) {
            container.scrollTop = prevTop;
        } else {
            scrollToBottom();
        }
    }

    // ── 日志行解析与渲染 ──────────────────────────────────────────────────

    function buildEntries(lines) {
        const entries = [];
        lines.forEach(function (rawLine) {
            const line = String(rawLine).replace(/\r$/, '');
            if (entries.length && !TIMESTAMP_RE.test(line)) {
                entries[entries.length - 1].continuations.push(line);
                return;
            }
            const parsed = parseLogLine(line);
            parsed.continuations = [];
            entries.push(parsed);
        });
        entries.forEach(function (entry) {
            entry.hasStack = !entry.fragment
                && entry.continuations.length > 0
                && looksLikeStackTrace(entry.continuations);
        });
        return entries;
    }

    function parseLogLine(line) {
        const tsMatch = line.match(TIMESTAMP_RE);
        if (!tsMatch) {
            return {
                raw: line,
                timestamp: '',
                level: '',
                tags: [],
                message: line,
                fragment: true,
                continuations: [],
                hasStack: false,
            };
        }
        let rest = line.slice(tsMatch[0].length);
        let level = '';
        const tags = [];
        let guard = 0;
        while (guard < 8) {
            guard += 1;
            if (!level) {
                const levelMatch = rest.match(LEVEL_RE);
                if (levelMatch) {
                    level = normalizeLevel(levelMatch[1]);
                    rest = rest.slice(levelMatch[0].length);
                    continue;
                }
            }
            const tagMatch = rest.match(TAG_RE);
            if (tagMatch) {
                tags.push({ type: tagMatch[1], value: tagMatch[2].trim() });
                rest = rest.slice(tagMatch[0].length);
                continue;
            }
            break;
        }
        return {
            raw: line,
            timestamp: tsMatch[1],
            level: level,
            tags: tags,
            message: rest,
            fragment: false,
            continuations: [],
            hasStack: false,
        };
    }

    function normalizeLevel(raw) {
        const level = String(raw || '').trim().toUpperCase();
        if (level === 'WARN' || level === 'WARNING') {
            return 'WARNING';
        }
        return level;
    }

    function looksLikeStackTrace(lines) {
        if (!lines || !lines.length) {
            return false;
        }
        return STACK_HINT_RE.test(lines.join('\n'));
    }

    function shortTimestamp(timestamp) {
        return timestamp.length >= 19 ? timestamp.slice(11, 19) : timestamp;
    }

    function renderLogLines(lines, options) {
        const opts = options || {};
        const groupKey = opts.groupKey || 'plain';
        const terms = opts.terms || [];
        const rowOptions = { hideContextTags: !!opts.hideContextTags };
        const fragment = document.createDocumentFragment();
        const entries = buildEntries(lines || []);
        const occurrence = new Map();

        entries.forEach(function (entry) {
            if (entry.fragment) {
                fragment.appendChild(buildLogRow(entry, terms, null, rowOptions));
                entry.continuations.forEach(function (cont) {
                    fragment.appendChild(buildFragmentRow(cont, terms));
                });
                return;
            }
            const occ = occurrence.get(entry.raw) || 0;
            occurrence.set(entry.raw, occ + 1);
            const stackKey = groupKey + '|' + entry.raw + '#' + occ;
            fragment.appendChild(buildLogRow(entry, terms, stackKey, rowOptions));
            if (entry.continuations.length && !entry.hasStack) {
                entry.continuations.forEach(function (cont) {
                    fragment.appendChild(buildFragmentRow(cont, terms));
                });
            }
        });
        return fragment;
    }

    function buildLogRow(entry, terms, stackKey, options) {
        const hideContextTags = !!(options && options.hideContextTags);
        const row = document.createElement('div');
        row.className = 'log-line';
        const levelClass = entry.level ? entry.level.toLowerCase() : '';
        if (levelClass) {
            row.classList.add('log-line--' + levelClass);
        }
        if (entry.fragment) {
            row.classList.add('log-line--fragment');
        }

        const timeEl = document.createElement('span');
        timeEl.className = 'log-line__time';
        if (entry.timestamp) {
            timeEl.title = entry.timestamp;
            const full = document.createElement('span');
            full.className = 'log-time-full';
            full.textContent = entry.timestamp;
            const short = document.createElement('span');
            short.className = 'log-time-short';
            short.textContent = shortTimestamp(entry.timestamp);
            timeEl.appendChild(full);
            timeEl.appendChild(short);
        }

        const levelEl = document.createElement('span');
        levelEl.className = 'log-line__level';
        if (entry.level) {
            const badge = document.createElement('span');
            badge.className = 'log-level-badge log-level-badge--' + levelClass;
            badge.textContent = entry.level;
            levelEl.appendChild(badge);
        }

        const messageEl = document.createElement('span');
        messageEl.className = 'log-line__message';
        let renderedTagCount = 0;
        entry.tags.forEach(function (tag) {
            if (hideContextTags && tag.type !== 'mod') {
                return;
            }
            const tagEl = document.createElement('span');
            if (tag.type === 'mod') {
                tagEl.className = 'log-tag log-tag--module';
                tagEl.title = '日志模块';
                appendHighlighted(tagEl, tag.value, terms);
            } else {
                tagEl.className = 'log-tag';
                appendHighlighted(tagEl, tag.type + ':' + tag.value, terms);
            }
            messageEl.appendChild(tagEl);
            messageEl.appendChild(document.createTextNode(' '));
            renderedTagCount += 1;
        });
        if (entry.message) {
            appendHighlighted(messageEl, entry.message, terms);
        } else if (renderedTagCount === 0 || entry.fragment) {
            messageEl.appendChild(document.createTextNode(' '));
        }
        if (stackKey && entry.hasStack) {
            messageEl.appendChild(buildStackDetails(entry.continuations, stackKey, terms));
        }

        row.appendChild(timeEl);
        row.appendChild(levelEl);
        row.appendChild(messageEl);
        return row;
    }

    function buildFragmentRow(line, terms) {
        const row = document.createElement('div');
        row.className = 'log-line log-line--fragment';

        const timeEl = document.createElement('span');
        timeEl.className = 'log-line__time';
        const levelEl = document.createElement('span');
        levelEl.className = 'log-line__level';
        const messageEl = document.createElement('span');
        messageEl.className = 'log-line__message';
        appendHighlighted(messageEl, line || ' ', terms);

        row.appendChild(timeEl);
        row.appendChild(levelEl);
        row.appendChild(messageEl);
        return row;
    }

    function buildStackDetails(lines, key, terms) {
        const details = document.createElement('details');
        details.className = 'log-stack';
        details.dataset.stackKey = key;
        if (openStackKeys.has(key)) {
            details.open = true;
        }
        details.addEventListener('toggle', function () {
            if (details.open) {
                openStackKeys.add(key);
            } else {
                openStackKeys.delete(key);
            }
        });

        const summary = document.createElement('summary');
        summary.className = 'log-stack__summary';
        summary.title = '点击展开或折叠异常堆栈';
        const chevron = document.createElement('i');
        chevron.className = 'bi bi-chevron-right log-stack__chevron';
        chevron.setAttribute('aria-hidden', 'true');
        const label = document.createElement('span');
        label.textContent = '异常堆栈';
        const count = document.createElement('span');
        count.className = 'log-stack__count';
        count.textContent = lines.length + ' 行';
        summary.appendChild(chevron);
        summary.appendChild(label);
        summary.appendChild(count);
        details.appendChild(summary);

        const body = document.createElement('div');
        body.className = 'log-stack__body';
        lines.forEach(function (line) {
            const lineEl = document.createElement('div');
            lineEl.className = 'log-stack__line';
            appendHighlighted(lineEl, line || ' ', terms);
            body.appendChild(lineEl);
        });
        details.appendChild(body);
        return details;
    }

    function buildHighlightTerms(search) {
        const term = (search || '').trim();
        if (!term) {
            return [];
        }
        const terms = [term];
        const tagMatch = term.match(/^\[(run|req|batch|mod):([^\]]+)\]$/);
        if (tagMatch) {
            const value = tagMatch[2].trim();
            const inner = tagMatch[1] === 'mod' ? value : tagMatch[1] + ':' + value;
            if (inner && inner !== term) {
                terms.push(inner);
            }
        }
        return terms;
    }

    function appendHighlighted(parent, text, terms) {
        const source = String(text == null ? '' : text);
        if (!source) {
            return;
        }
        if (!terms || !terms.length) {
            parent.appendChild(document.createTextNode(source));
            return;
        }
        const lowerSource = source.toLowerCase();
        const lowerTerms = terms
            .map(function (term) { return String(term || '').toLowerCase(); })
            .filter(Boolean);
        if (!lowerTerms.length) {
            parent.appendChild(document.createTextNode(source));
            return;
        }
        let cursor = 0;
        while (cursor < source.length) {
            let bestIndex = -1;
            let bestLength = 0;
            lowerTerms.forEach(function (term) {
                const idx = lowerSource.indexOf(term, cursor);
                if (idx !== -1 && (bestIndex === -1 || idx < bestIndex)) {
                    bestIndex = idx;
                    bestLength = term.length;
                }
            });
            if (bestIndex === -1) {
                break;
            }
            if (bestIndex > cursor) {
                parent.appendChild(document.createTextNode(source.slice(cursor, bestIndex)));
            }
            const mark = document.createElement('span');
            mark.className = 'log-match';
            mark.textContent = source.slice(bestIndex, bestIndex + bestLength);
            parent.appendChild(mark);
            cursor = bestIndex + bestLength;
        }
        if (cursor < source.length) {
            parent.appendChild(document.createTextNode(source.slice(cursor)));
        }
    }

    // ── 分组视图 ──────────────────────────────────────────────────────────

    function groupKey(group) {
        return group.run_id || ('group_' + formatGroupTitle(group));
    }

    function linesSignature(lines) {
        if (!lines || lines.length === 0) {
            return '0';
        }
        return String(lines.length) + ':' + lines[lines.length - 1];
    }

    function buildTermsKey(terms) {
        return (terms || []).join('\u0001');
    }

    function shouldStartCollapsed(group, index, total) {
        const key = groupKey(group);
        if (Object.prototype.hasOwnProperty.call(groupCollapseState, key)) {
            return groupCollapseState[key];
        }
        if (group.status === 'error') {
            return false;
        }
        return index < total - DEFAULT_EXPAND_RECENT;
    }

    function getScrollContainer() {
        const container = document.getElementById('log-content');
        if (!container) {
            return null;
        }
        return container.querySelector('.log-groups-scroll') || container;
    }

    function isNearBottom(el, threshold) {
        const limit = threshold || FOLLOW_BOTTOM_THRESHOLD;
        return el.scrollHeight - el.scrollTop - el.clientHeight < limit;
    }

    function displayGroupedLogs(groups, orphans, debugMode, terms) {
        const container = document.getElementById('log-content');
        if (!container) {
            return;
        }
        container.classList.add('log-viewer--grouped');
        container.classList.toggle('log-viewer--nowrap', !logWrapEnabled);

        const previousScrollEl = getScrollContainer();
        const previousTop = previousScrollEl
            ? previousScrollEl.scrollTop
            : container.scrollTop;

        let wrapper = container.querySelector('.log-groups');
        if (forceGroupRebuild || !wrapper) {
            forceGroupRebuild = false;
            wrapper = createLogGroupsShell();
            container.innerHTML = '';
            container.appendChild(wrapper);
        }

        syncGroupedLogs(wrapper, groups, orphans, debugMode, terms);

        currentLogState = 'content';
        container.dataset.logState = 'content';
        container.setAttribute('aria-busy', 'false');

        const scrollEl = getScrollContainer();
        if (scrollEl) {
            if (followPaused) {
                scrollEl.scrollTop = previousTop;
            } else {
                scrollEl.scrollTop = scrollEl.scrollHeight;
            }
        }
    }

    function createLogGroupsShell() {
        const wrapper = document.createElement('div');
        wrapper.className = 'log-groups';
        wrapper.innerHTML =
            '<div class="log-groups-scroll"></div>' +
            '<div class="log-orphans-footer" hidden></div>';
        return wrapper;
    }

    function syncGroupedLogs(wrapper, groups, orphans, debugMode, terms) {
        const listEl = wrapper.querySelector('.log-groups-scroll');
        const visibleGroups = groups.slice(-50);
        const existingCards = new Map();

        listEl.querySelectorAll('.log-group-card').forEach(function (card) {
            existingCards.set(card.dataset.runId, card);
        });

        const orderedCards = [];
        visibleGroups.forEach(function (group, index) {
            const key = groupKey(group);
            let card = existingCards.get(key);
            if (card) {
                updateGroupCard(card, group, debugMode, terms);
                existingCards.delete(key);
            } else {
                card = buildGroupCard(group, debugMode, index, visibleGroups.length, terms);
            }
            orderedCards.push(card);
        });

        existingCards.forEach(function (card) {
            const key = card.dataset.runId;
            if (key) {
                delete groupCollapseState[key];
            }
            card.remove();
        });

        let moreHint = listEl.querySelector('.log-groups-more-hint');
        if (groups.length > 50) {
            if (!moreHint) {
                moreHint = document.createElement('div');
                moreHint.className = 'log-groups-more-hint';
                listEl.appendChild(moreHint);
            }
            moreHint.textContent = '仅显示最新 50 组，共 ' + groups.length + ' 组';
        } else if (moreHint) {
            moreHint.remove();
        }

        orderedCards.forEach(function (card) {
            listEl.appendChild(card);
        });
        if (moreHint) {
            listEl.appendChild(moreHint);
        }

        syncOrphansFooter(wrapper, orphans, terms);
    }

    function syncOrphansFooter(wrapper, orphans, terms) {
        const footer = wrapper.querySelector('.log-orphans-footer');
        if (!footer) {
            return;
        }
        if (!orphans.length) {
            footer.hidden = true;
            footer.innerHTML = '';
            return;
        }

        footer.hidden = false;
        const detailsEl = footer.querySelector('details');
        const wasOpen = detailsEl ? detailsEl.open : false;
        footer.innerHTML = '';
        footer.appendChild(buildOrphansSection(orphans, terms));
        const details = footer.querySelector('details');
        if (details && wasOpen) {
            details.open = true;
        }
    }

    function statusLabel(status) {
        switch (status) {
            case 'success': return '成功';
            case 'error': return '失败';
            case 'ignored': return '忽略';
            default: return '未知';
        }
    }

    function statusBadgeClass(status) {
        switch (status) {
            case 'success': return 'bg-success';
            case 'error': return 'bg-danger';
            case 'ignored': return 'bg-secondary';
            default: return 'bg-warning';
        }
    }

    function formatGroupTitle(group) {
        const name = (group.title || '').trim();
        const se = (group.season && group.episode)
            ? 'S' + String(group.season).padStart(2, '0') + 'E' + String(group.episode).padStart(2, '0')
            : '';
        if (name && se) {
            return name + ' ' + se;
        }
        if (name) {
            return name;
        }
        if (se) {
            return se;
        }
        return '未识别同步';
    }

    function formatDuration(durationMs) {
        if (durationMs == null || durationMs === undefined) {
            return '';
        }
        if (durationMs < 1000) {
            return durationMs + 'ms';
        }
        const sec = durationMs / 1000;
        if (sec < 60) {
            return (Number.isInteger(sec) ? String(sec) : sec.toFixed(1)) + 's';
        }
        return Math.round(sec) + 's';
    }

    function stripRunTagFromLine(line) {
        return line.replace(/ \[(?:run|req|batch):[^\]]+\]/g, '');
    }

    function renderGroupBadges(group) {
        let html = '';
        if (group.source) {
            html += '<span class="badge rounded-pill bg-info">' + escapeHtml(group.source) + '</span>';
        }
        if (group.run_id) {
            html += '<span class="badge rounded-pill log-group-id-badge" title="run_id（单次同步）：' + escapeHtml(group.run_id) + '"><i class="bi bi-signpost-2"></i> ' + escapeHtml(group.run_id) + '</span>';
        }
        if (group.req_id) {
            html += '<span class="badge rounded-pill log-group-id-badge" title="请求 ID（X-Request-ID）：' + escapeHtml(group.req_id) + '"><i class="bi bi-link-45deg"></i> ' + escapeHtml(group.req_id) + '</span>';
        }
        if (group.batch_id) {
            html += '<span class="badge rounded-pill log-group-id-badge" title="批次 ID（批量补发一轮）：' + escapeHtml(group.batch_id) + '"><i class="bi bi-collection"></i> ' + escapeHtml(group.batch_id) + '</span>';
        }
        html += '<span class="badge rounded-pill ' + statusBadgeClass(group.status) + '">' +
            statusLabel(group.status) + '</span>';
        if (group.ambiguous) {
            html += '<span class="badge rounded-pill bg-warning" title="并发交叉或历史日志，分组可能不完整">可能不完整</span>';
        }
        return html;
    }

    function renderGroupActions(group) {
        const durationText = formatDuration(group.duration_ms);
        const lineCount = group.line_count != null
            ? group.line_count
            : (group.lines || []).length;
        return (durationText
            ? '<span class="log-group-meta"><i class="bi bi-hourglass-split"></i>' + escapeHtml(durationText) + '</span>'
            : '') +
            '<span class="log-group-meta"><i class="bi bi-list-ul"></i>' + lineCount + ' 行</span>' +
            '<button type="button" class="log-group-btn log-group-copy" title="复制本组日志">' +
            '<i class="bi bi-clipboard"></i><span class="log-group-copy-label">复制</span></button>' +
            '<button type="button" class="log-group-btn log-group-toggle" title="折叠/展开" aria-expanded="true">' +
            '<i class="bi bi-chevron-down"></i></button>';
    }

    function fillGroupBody(body, lines, key, terms) {
        if (!body) {
            return;
        }
        const prevTop = body.scrollTop;
        const stick = isNearBottom(body);
        body.innerHTML = '';
        body.appendChild(renderLogLines(lines || [], {
            groupKey: key,
            terms: terms,
            hideContextTags: true,
        }));
        body.scrollTop = stick ? body.scrollHeight : prevTop;
    }

    function syncDebugHint(card, group, debugMode) {
        let hint = card.querySelector('.log-group-debug-hint');
        const show = debugMode && group.level_counts && group.level_counts.DEBUG > 0;
        if (!show) {
            if (hint) {
                hint.remove();
            }
            return;
        }
        if (!hint) {
            hint = document.createElement('div');
            hint.className = 'log-group-debug-hint';
            const body = card.querySelector('.log-group-body');
            card.insertBefore(hint, body);
        }
        hint.innerHTML = '<i class="bi bi-bug"></i> 含 ' + group.level_counts.DEBUG + ' 条 DEBUG';
    }

    function bindGroupCardEvents(card) {
        if (card.dataset.eventsBound === '1') {
            return;
        }
        card.dataset.eventsBound = '1';

        card.addEventListener('click', function (e) {
            const copyBtn = e.target.closest('.log-group-copy');
            if (copyBtn) {
                e.stopPropagation();
                if (card._logGroup) {
                    copyGroupLines(card._logGroup, copyBtn);
                }
                return;
            }

            const toggleBtn = e.target.closest('.log-group-toggle');
            const header = e.target.closest('.log-group-header');
            if (!toggleBtn && !header) {
                return;
            }

            e.stopPropagation();
            toggleGroupBody(
                card,
                card.querySelector('.log-group-body'),
                card.querySelector('.log-group-toggle'),
            );
        });

        card.addEventListener('keydown', function (e) {
            if (e.key !== 'Enter' && e.key !== ' ') {
                return;
            }
            const header = e.target.closest('.log-group-header');
            if (!header || e.target.closest('button')) {
                return;
            }
            e.preventDefault();
            e.stopPropagation();
            toggleGroupBody(
                card,
                card.querySelector('.log-group-body'),
                card.querySelector('.log-group-toggle'),
            );
        });
    }

    function applyCardCollapsed(card, body, toggleBtn, collapsed) {
        if (!body) {
            return;
        }
        body.classList.toggle('collapsed', collapsed);
        card.classList.toggle('is-collapsed', collapsed);
        if (toggleBtn) {
            toggleBtn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
        }
    }

    function buildGroupCard(group, debugMode, index, total, terms) {
        const card = document.createElement('div');
        card.className = 'log-group-card';
        card.dataset.runId = groupKey(group);
        card.dataset.status = group.status || 'unknown';
        card.dataset.linesSig = linesSignature(group.lines);
        card.dataset.termsKey = buildTermsKey(terms);

        const title = formatGroupTitle(group);

        const header = document.createElement('div');
        header.className = 'log-group-header';
        header.setAttribute('role', 'button');
        header.tabIndex = 0;

        const main = document.createElement('div');
        main.className = 'log-group-header-main';
        main.innerHTML =
            '<span class="log-group-status-dot" aria-hidden="true"></span>' +
            '<div class="log-group-title-row">' +
            '<div class="log-group-title">' + escapeHtml(title) + '</div>' +
            '<div class="log-group-badges">' + renderGroupBadges(group) + '</div>' +
            '</div>';

        const actions = document.createElement('div');
        actions.className = 'log-group-header-actions';
        actions.innerHTML = renderGroupActions(group);

        header.appendChild(main);
        header.appendChild(actions);

        const body = document.createElement('div');
        body.className = 'log-group-body';
        fillGroupBody(body, group.lines, card.dataset.runId, terms);

        card.appendChild(header);
        syncDebugHint(card, group, debugMode);
        card.appendChild(body);

        bindGroupCardEvents(card);
        card._logGroup = group;

        const collapsed = shouldStartCollapsed(group, index, total);
        applyCardCollapsed(card, body, header.querySelector('.log-group-toggle'), collapsed);
        if (collapsed) {
            groupCollapseState[card.dataset.runId] = true;
        }

        return card;
    }

    function updateGroupCard(card, group, debugMode, terms) {
        const key = groupKey(group);
        card.dataset.runId = key;
        card.dataset.status = group.status || 'unknown';

        const title = formatGroupTitle(group);
        const titleEl = card.querySelector('.log-group-title');
        if (titleEl) {
            titleEl.textContent = title;
        }
        const badgesEl = card.querySelector('.log-group-badges');
        if (badgesEl) {
            badgesEl.innerHTML = renderGroupBadges(group);
        }
        const body = card.querySelector('.log-group-body');
        const collapsed = body ? body.classList.contains('collapsed') : false;
        const actionsEl = card.querySelector('.log-group-header-actions');
        if (actionsEl) {
            actionsEl.innerHTML = renderGroupActions(group);
            const toggleBtn = actionsEl.querySelector('.log-group-toggle');
            if (toggleBtn) {
                toggleBtn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
            }
        }

        const termsKey = buildTermsKey(terms);
        const sig = linesSignature(group.lines);
        if (card.dataset.linesSig !== sig || card.dataset.termsKey !== termsKey) {
            card.dataset.linesSig = sig;
            card.dataset.termsKey = termsKey;
            fillGroupBody(body, group.lines, key, terms);
        }

        syncDebugHint(card, group, debugMode);
        bindGroupCardEvents(card);
        card._logGroup = group;
    }

    function toggleGroupBody(card, body, toggleBtn) {
        if (!body) {
            return;
        }
        const collapsed = !body.classList.contains('collapsed');
        applyCardCollapsed(card, body, toggleBtn, collapsed);
        const key = card.dataset.runId;
        if (key) {
            groupCollapseState[key] = collapsed;
        }
    }

    function buildOrphansSection(orphans, terms) {
        const section = document.createElement('details');
        section.className = 'log-orphans-section';
        const summary = document.createElement('summary');
        summary.innerHTML =
            '<i class="bi bi-gear-wide-connected me-1"></i>其他系统日志 (' + orphans.length + ')' +
            '<span class="log-orphans-hint">登录、启动等，与同步无关</span>';
        section.appendChild(summary);

        const body = document.createElement('div');
        body.className = 'log-orphans-body';
        body.appendChild(renderLogLines(orphans, { groupKey: 'orphans', terms: terms }));
        section.appendChild(body);
        return section;
    }

    function copyGroupLines(group, btn) {
        const text = (group.lines || []).map(stripRunTagFromLine).join('\n');
        navigator.clipboard.writeText(text).then(function () {
            flashCopyButton(btn);
        }).catch(function () {
            showAlert('复制失败', 'danger');
        });
    }

    function flashCopyButton(btn) {
        if (!btn || btn.classList.contains('log-group-copy--done')) {
            return;
        }
        const icon = btn.querySelector('.bi');
        const label = btn.querySelector('.log-group-copy-label');
        const origIconClass = icon ? icon.className : '';
        if (icon) {
            icon.className = 'bi bi-check2';
        }
        if (label) {
            label.textContent = '已复制';
        }
        btn.classList.add('log-group-copy--done');
        window.setTimeout(function () {
            if (icon) {
                icon.className = origIconClass;
            }
            if (label) {
                label.textContent = '复制';
            }
            btn.classList.remove('log-group-copy--done');
        }, COPY_FEEDBACK_MS);
    }

    /**
     * 定位并高亮指定 run_id 的分组卡片：展开 + 滚动到视区 + 临时高亮。
     * 在分组渲染完成后调用，定位成功后清空 pendingFocusRunId（仅首次定位）。
     */
    function focusPendingGroupCard() {
        if (!pendingFocusRunId) {
            return;
        }
        const runId = pendingFocusRunId;
        const container = document.getElementById('log-content');
        const card = container
            ? container.querySelector('.log-group-card[data-run-id="' + CSS.escape(runId) + '"]')
            : null;
        if (!card) {
            return;
        }
        pendingFocusRunId = null;

        const body = card.querySelector('.log-group-body');
        if (body && body.classList.contains('collapsed')) {
            body.classList.remove('collapsed');
            card.classList.remove('is-collapsed');
            const toggleBtn = card.querySelector('.log-group-toggle');
            if (toggleBtn) {
                toggleBtn.setAttribute('aria-expanded', 'true');
            }
            groupCollapseState[runId] = false;
        }

        const scrollEl = getScrollContainer();
        if (scrollEl) {
            const cardRect = card.getBoundingClientRect();
            const scrollRect = scrollEl.getBoundingClientRect();
            scrollEl.scrollTop += cardRect.top - scrollRect.top - 12;
        } else {
            card.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }

        // 定位到具体分组后暂停跟随，由「回到最新」恢复
        followPaused = true;
        hasNewLogs = false;
        updateFollowButton();

        card.classList.add('log-group-card--focus');
        setTimeout(function () {
            card.classList.remove('log-group-card--focus');
        }, FOCUS_HIGHLIGHT_MS);
    }

    // ── 对外操作 ──────────────────────────────────────────────────────────

    window.applyLogFilter = function applyLogFilter() {
        lastModified = null;
        lastGrouped = null;
        lastDataSignature = null;
        groupCollapseState = {};
        openStackKeys.clear();
        pendingRender = null;
        forceGroupRebuild = true;
        followPaused = false;
        hasNewLogs = false;
        clearLogSelection();
        setFilterExpanded(false);
        updateFilterCount();
        loadLogs({ showLoading: true, reason: 'filter' });
    };

    window.resetLogFilters = function resetLogFilters() {
        const levelEl = document.getElementById('log-level');
        const searchEl = document.getElementById('log-search');
        const limitEl = document.getElementById('log-lines-limit');
        if (levelEl) {
            levelEl.value = '';
        }
        if (searchEl) {
            searchEl.value = '';
        }
        if (limitEl) {
            limitEl.value = '100';
        }
        updateFilterCount();
        applyLogFilter();
    };

    window.refreshLogs = function refreshLogs() {
        const showLoading = currentLogState !== 'content';
        loadLogs({ showLoading: showLoading, reason: 'manual' });
    };

    window.loadLogs = loadLogs;

    var escapeHtml = window.escapeHtml;
    var showAlert = window.showAlert;
    var formatFileSize = window.formatFileSize;

    window.clearLogs = function clearLogs() {
        if (clearLogsModal) {
            clearLogsModal.show();
        }
    };

    window.confirmClearLogs = async function confirmClearLogs() {
        const checkbox = document.getElementById('backup-before-clear');
        const createBackup = checkbox ? checkbox.checked : false;

        try {
            const data = await apiFetch('/api/logs/clear', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ backup: createBackup }),
            });

            if (data.status === 'success') {
                if (clearLogsModal) {
                    clearLogsModal.hide();
                }
                const backupPath = data.backup_path || '';
                showAlert(
                    backupPath ? '日志已清空，备份已保存：' + backupPath : '日志已清空',
                    'success'
                );
                lastModified = null;
                lastGrouped = null;
                lastDataSignature = null;
                groupCollapseState = {};
                openStackKeys.clear();
                pendingRender = null;
                forceGroupRebuild = true;
                followPaused = false;
                hasNewLogs = false;
                clearLogSelection();
                loadLogs({ reason: 'clear' });
            } else {
                showAlert('清空日志失败: ' + (data.message || ''), 'danger');
            }
        } catch (error) {
            console.error('清空日志失败:', error);
            showAlert('清空日志失败', 'danger');
        }
    };
})();
