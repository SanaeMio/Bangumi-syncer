/**
 * /pending-candidates 候选确认页（04）：候选列表（筛选 / 分页 / 刷新）、候选详情对照阅读、
 * 写入映射 / 应用推荐并补发 / 忽略 / 永久删除与「手动指定 Bangumi ID」。
 *
 * - 候选详情：顶端固定来源、季集、年份；候选按现有顺序展示标题、年份、条目 ID 与推荐依据；
 *   AI 推荐只做轻底标记，不自动替用户选中；AI 评估过程默认折叠。
 * - 确认框：写明来源 / 目标 / 副作用（appConfirm，见 confirm-dialog.js）。
 * - 成功：局部移除行并把焦点交给下一项（当前页清空时回到上一页/空态）；
 *   失败：保留当前选择与弹窗，错误写进详情内联区（或页面状态区），不只靠 Toast。
 */
let currentPage = 1;
const pageLimit = APP_TABLE_PAGE_SIZE;
const PENDING_DEFAULT_STATUS = 'pending';
const PENDING_STATUS_VALUES = { pending: true, confirmed: true, rejected: true };
const PENDING_STATUS_LABELS = {
    pending: '待确认',
    confirmed: '已确认',
    rejected: '已忽略',
};
var _pendingCommitted = { status: PENDING_DEFAULT_STATUS };
// 当前正在查看的候选记录，供「手动指定 ID」流程预填映射弹窗使用
let _currentCandidateRecord = null;

document.addEventListener('DOMContentLoaded', function () {
    bindAppTableMobileRowClick('#pending-candidates-table', showCandidateDetail);
    bindPendingFilterEvents();
    _pendingFilter.setCommitted(getPendingDraftFromControls());
    updatePendingFilterUI();
    loadPendingCandidates();
});

function isPendingMobile() {
    return AppFilter.isMobile();
}

function _normalizePendingStatus(value) {
    var status = String(value == null ? '' : value);
    return PENDING_STATUS_VALUES[status] ? status : '';
}

var _pendingFilter = AppFilter.create({
    cardId: 'candidates-filter-card',
    triggerId: 'candidates-sheet-open',
    countId: 'candidates-sheet-count',
    chipsId: 'candidates-active-filters',
    backdropId: 'candidates-filter-backdrop',
    regionLabel: '筛选条件',
    firstFocusId: 'filter-status',
    initialState: { status: PENDING_DEFAULT_STATUS },
    fields: [
        { key: 'status', id: 'filter-status', normalize: _normalizePendingStatus },
    ],
    chips: function (state) {
        if (!state.status) return [];
        return [{
            key: 'status',
            label: '状态：' + AppFilter.optionLabel('filter-status', state.status, PENDING_STATUS_LABELS),
        }];
    },
    afterUpdate: function (state) {
        _pendingCommitted = Object.assign({}, state);
    },
    onCommit: function () {
        loadPendingCandidates(1);
    },
    onClearAll: function () {
        var empty = { status: '' };
        _pendingFilter.writeDraft(empty);
        _pendingFilter.setCommitted(empty);
        _pendingFilter.updateUI();
        if (isPendingMobile() && _pendingFilter.isOpen()) {
            _pendingFilter.closeSheet({ restoreFocus: true });
        }
        loadPendingCandidates(1);
    },
});

function getPendingDraftFromControls() {
    return _pendingFilter.getDraft();
}

function writePendingDraftToControls(state) {
    _pendingFilter.writeDraft(state);
}

function updatePendingSheetCounts(state) {
    _pendingFilter.updateSheetCounts(state);
}

function updatePendingFilterUI() {
    _pendingFilter.updateUI();
}

function commitPendingDraft() {
    return _pendingFilter.commitDraft();
}

function onPendingFilterControlChange() {
    _pendingFilter.onControlChange();
}

function applyPendingFilters() {
    return _pendingFilter.apply();
}

function cancelPendingFilterSheet() {
    _pendingFilter.cancelSheet();
}

function bindPendingFilterEvents() {
    _pendingFilter.bind();
}

// ---------------------------------------------------------------
// 小工具
// ---------------------------------------------------------------

function _pad2(n) {
    return String(n === null || n === undefined ? '' : n).padStart(2, '0');
}

/** 候选年份：只取 air_date 里的 4 位年份；没有则返回空串 */
function _candidateYear(cand) {
    if (!cand || !cand.air_date) return '';
    const m = String(cand.air_date).match(/(\d{4})/);
    return m ? m[1] : '';
}

/** 确认框里的「来源 / 季集」标签，避免只对用户说 subject id */
function _candidateLabel(record) {
    if (!record) return '该候选';
    const title = record.request_title || record.request_ori_title || '未命名作品';
    const source = record.source || '未知来源';
    const se = `S${_pad2(record.request_season)}E${_pad2(record.request_episode)}`;
    return `「${title}」（来源：${source}，${se}）`;
}

/** 列表行内操作（忽略/删除）时，_currentCandidateRecord 可能是打开过的其它记录，按行找回作品名 */
function _candidateLabelById(candidateId) {
    const id = Number(candidateId);
    if (_currentCandidateRecord && Number(_currentCandidateRecord.id) === id) {
        return _candidateLabel(_currentCandidateRecord);
    }
    const titleEl = document.querySelector(
        `#pending-candidates-table tr[data-record-id="${id}"] .pc-row-title`
    );
    const title = titleEl && titleEl.textContent ? titleEl.textContent.trim() : '';
    return title ? `「${title}」` : '该候选';
}

/** 页面级状态区：加载失败 / 操作失败时给出下一步，不只靠 Toast */
function _setPendingPageStatus(kind, message, opts) {
    const el = document.getElementById('pending-candidates-status');
    if (!el) return;
    if (!kind) {
        el.hidden = true;
        el.innerHTML = '';
        return;
    }
    opts = opts || {};
    const icon =
        kind === 'error'
            ? 'bi-exclamation-triangle'
            : kind === 'warning'
              ? 'bi-exclamation-circle'
              : kind === 'success'
                ? 'bi-check-circle'
                : 'bi-info-circle';
    const retry = opts.retry
        ? `<button type="button" class="btn btn-sm btn-outline-danger" onclick="${opts.retry}">${escapeHtml(opts.retryLabel || '重试')}</button>`
        : '';
    el.className = `pc-status is-${kind}`;
    el.innerHTML = `<i class="bi ${icon}" aria-hidden="true"></i><div class="pc-status-body"><span>${escapeHtml(message)}</span>${retry}</div>`;
    el.hidden = false;
}

function _clearDetailError() {
    const el = document.getElementById('candidate-detail-error');
    if (!el) return;
    el.hidden = true;
    el.innerHTML = '';
}

/**
 * 操作失败：保留当前选择与弹窗（详情打开时写详情内联区，否则写页面状态区）。
 * 返回最终展示的错误文案。
 */
function _reportActionFailure(prefix, detail, preferDetailModal) {
    const reason = detail || '网络或服务异常';
    const text = `${prefix}：${reason}。当前选择已保留，可重试。`;
    const modal = document.getElementById('candidateDetailModal');
    const detailErr = document.getElementById('candidate-detail-error');
    if (preferDetailModal && modal && modal.classList.contains('show') && detailErr) {
        detailErr.innerHTML = `<i class="bi bi-exclamation-triangle" aria-hidden="true"></i><span>${escapeHtml(text)}</span>`;
        detailErr.hidden = false;
    } else {
        _setPendingPageStatus('error', text);
    }
    return text;
}

/**
 * 处理成功后局部移除对应行，并把焦点交给下一项：
 * 优先下一行的「查看候选」，其次上一行；当前页清空时回到上一页并重新加载，
 * 焦点落到新一页首行或表格本身（空态时）。
 */
async function _afterCandidateRemoved(recordId) {
    const tbody = document.querySelector('#pending-candidates-table tbody');
    if (!tbody) return;
    const row = tbody.querySelector(`tr[data-record-id="${recordId}"]`);
    if (row) {
        const nextRow = row.nextElementSibling || row.previousElementSibling;
        row.remove();
        const remaining = tbody.querySelectorAll('tr[data-record-id]');
        if (remaining.length > 0) {
            const target =
                (nextRow && nextRow.querySelector('button[title="查看候选"]')) ||
                tbody.querySelector('tr[data-record-id] button[title="查看候选"]') ||
                (nextRow && nextRow.querySelector('button'));
            if (target) {
                target.focus();
                return;
            }
        }
    }
    // 当前页已无记录（或本页没有该行）：回上一页/重载，保持分页与总数准确
    if (row && currentPage > 1) currentPage -= 1;
    await loadPendingCandidates(currentPage);
    const nextBtn = document.querySelector(
        '#pending-candidates-table tbody tr[data-record-id] button[title="查看候选"]'
    );
    const target = nextBtn || document.getElementById('pending-candidates-table');
    if (target && typeof target.focus === 'function') target.focus();
}

// ---------------------------------------------------------------
// 列表加载与渲染
// ---------------------------------------------------------------

async function loadPendingCandidates(page) {
    if (typeof page === 'number' && page > 0) {
        currentPage = page;
    }

    showLoading(true, 'pending-candidates-table-wrap');

    const params = new URLSearchParams({
        page: currentPage,
        limit: pageLimit
    });

    const status = _pendingCommitted && _pendingCommitted.status
        ? _pendingCommitted.status
        : '';
    if (status) params.append('status', status);

    const retryCall = `loadPendingCandidates(${currentPage})`;

    try {
        const data = await apiFetch('/api/pending-candidates?' + params);

        if (data.status === 'success') {
            _setPendingPageStatus(null);
            displayPendingCandidates(data.data.records, data.data.total);
            renderAppPagination({
                total: data.data.total,
                currentPage: currentPage,
                limit: pageLimit,
                onPageChange: loadPendingCandidates,
            });
        } else {
            const reason = data.detail || data.message || '服务端未返回成功状态';
            _setPendingPageStatus(
                'error',
                `加载候选列表失败：${reason}。列表可能不是最新数据。`,
                { retry: retryCall, retryLabel: '重新加载' }
            );
        }
    } catch (error) {
        console.error('加载候选列表失败:', error);
        const reason = error && error.message ? error.message : '网络或服务异常';
        _setPendingPageStatus(
            'error',
            `加载候选列表失败：${reason}。列表可能不是最新数据。`,
            { retry: retryCall, retryLabel: '重新加载' }
        );
    } finally {
        showLoading(false, 'pending-candidates-table-wrap');
    }
}

function displayPendingCandidates(records, total) {
    const tbody = document.querySelector('#pending-candidates-table tbody');
    if (!tbody) return;

    tbody.innerHTML = '';

    if (records.length === 0) {
        const emptyRow = document.createElement('tr');
        applyAppTableRowEnter(emptyRow, 0);
        emptyRow.innerHTML = `<td colspan="7">${createAppEmptyStateHtml(
            '暂无待确认候选',
            '匹配失败且存在候选时会自动沉淀到此页面。可切换「状态」筛选查看已确认 / 已忽略记录。'
        )}</td>`;
        tbody.appendChild(emptyRow);
        replayAppTableAnimation('pending-candidates-table-wrap');
        return;
    }

    records.forEach((record, index) => {
        const row = document.createElement('tr');
        row.dataset.recordId = String(record.id);
        const statusBadge = renderCandidateStatusBadge(record.status);
        const candidatesCount = parseCandidatesCount(record.candidates_json);
        const aiBadge = renderAgentRunBadge(record.agent_run_status, record.llm_subject_id);

        applyAppTableRowEnter(row, index);

        const requestTitle = escapeHtml(record.request_title || '');
        const timeText = escapeHtml(formatDate(record.created_at));
        const sourceBadge = renderSourceBadge(record.source);
        row.innerHTML = `
            <td class="col-hide-sm"><small>${timeText}</small></td>
            <td class="records-table-col-title" title="${requestTitle}">
                <span class="pc-row-title">${requestTitle}</span>
                <span class="pc-row-meta">${sourceBadge}<span>${timeText}</span><span>${candidatesCount} 个候选</span></span>
            </td>
            <td>S${_pad2(record.request_season)}E${_pad2(record.request_episode)}</td>
            <td class="col-hide-sm">${sourceBadge}</td>
            <td class="col-hide-sm col-hide-md"><span class="badge rounded-pill bg-info">${candidatesCount}</span></td>
            <td>${statusBadge}${aiBadge}</td>
            <td class="col-hide-sm text-nowrap records-table-actions">
                <button type="button" class="btn btn-action btn-outline-primary" onclick="showCandidateDetail(${Number(record.id)})" title="查看候选" aria-label="查看候选：${requestTitle}">
                    <i class="bi bi-list-ul" aria-hidden="true"></i>
                </button>
                ${
                    record.status === 'pending'
                        ? `
                    <button type="button" class="btn btn-action btn-outline-danger" onclick="rejectCandidate(${Number(record.id)})" title="忽略" aria-label="忽略候选：${requestTitle}">
                        <i class="bi bi-x-lg" aria-hidden="true"></i>
                    </button>
                `
                        : `
                    <button type="button" class="btn btn-action btn-outline-danger" onclick="deleteCandidate(${Number(record.id)})" title="删除" aria-label="永久删除候选：${requestTitle}">
                        <i class="bi bi-trash" aria-hidden="true"></i>
                    </button>
                `
                }
            </td>
        `;
        tbody.appendChild(row);
    });
    replayAppTableAnimation('pending-candidates-table-wrap');
}

function parseCandidatesCount(jsonStr) {
    try {
        const arr = JSON.parse(jsonStr || '[]');
        return Array.isArray(arr) ? arr.length : 0;
    } catch (e) {
        return 0;
    }
}

function clearPendingFilters() {
    // 重置回页面默认「待确认」；手机端仍需点「应用筛选」才提交，取消不改变结果
    clearFilters([{ id: 'filter-status', value: PENDING_DEFAULT_STATUS }]);
    writePendingDraftToControls({ status: PENDING_DEFAULT_STATUS });
    updatePendingSheetCounts({ status: PENDING_DEFAULT_STATUS });
    if (isPendingMobile()) return;
    commitPendingDraft();
}

// ---------------------------------------------------------------
// 候选详情（对照阅读）
// ---------------------------------------------------------------

function _renderCandidateDetail(record, candidates) {
    const recordId = Number(record.id);
    const title = escapeHtml(record.request_title || '');
    const sourceBadge = renderSourceBadge(record.source);
    const statusBadge = renderCandidateStatusBadge(record.status);
    const seasonEp = `S${_pad2(record.request_season)}E${_pad2(record.request_episode)}`;
    const topCandidate = candidates[0] || null;
    const year = _candidateYear(topCandidate) || '—';
    const isPending = record.status === 'pending';
    const confirmedId = record.confirmed_subject_id;
    const confirmedHtml = confirmedId
        ? `<a href="https://bgm.tv/subject/${escapeHtml(String(confirmedId))}" target="_blank" rel="noopener">subject/${escapeHtml(String(confirmedId))}</a>`
        : '—';

    let html = '';

    // 顶端固定对照条：来源名称、季集、年份（滚动候选时保持可见）
    html += `
        <header class="pc-detail-head">
            <div class="pc-detail-head-main">
                ${sourceBadge}
                <strong class="pc-detail-title" title="${title}">${title}</strong>
            </div>
            <div class="pc-detail-head-meta">
                <span class="pc-meta"><span class="pc-meta-label">季集</span><span class="pc-meta-value">${seasonEp}</span></span>
                <span class="pc-meta"><span class="pc-meta-label">年份</span><span class="pc-meta-value">${escapeHtml(year)}</span></span>
                <span class="pc-meta">${statusBadge}</span>
            </div>
        </header>
        <div class="pc-detail-facts">
            <div><span class="pc-fact-label">原始标题</span><span>${escapeHtml(record.request_ori_title || '—')}</span></div>
            <div><span class="pc-fact-label">记录编号</span><span class="pc-mono">#${escapeHtml(String(record.id))}</span></div>
            <div><span class="pc-fact-label">候选数</span><span>${candidates.length}</span></div>
            <div><span class="pc-fact-label">确认条目</span><span>${confirmedHtml}</span></div>
        </div>
    `;

    // AI 推荐：轻底提示；不自动选中任何候选，必须由用户显式点击后才写入并补发
    if (record.llm_subject_id) {
        const llmId = String(record.llm_subject_id);
        const recCand = candidates.find((c) => String(c.subject_id) === llmId);
        const recName = recCand ? recCand.name_cn || recCand.name || '' : '';
        const reason = record.llm_reason ? escapeHtml(record.llm_reason) : '';
        html += `
            <section class="pc-recommend" aria-label="AI 推荐">
                <div class="pc-recommend-head">
                    <span class="badge rounded-pill pc-recommend-badge"><i class="bi bi-stars me-1" aria-hidden="true"></i>AI 推荐</span>
                    <a class="pc-recommend-subject" href="https://bgm.tv/subject/${escapeHtml(llmId)}" target="_blank" rel="noopener">${recName ? `${escapeHtml(recName)} ` : ''}subject/${escapeHtml(llmId)}</a>
                </div>
                ${reason ? `<p class="pc-recommend-reason">${reason}</p>` : ''}
                <p class="pc-recommend-hint">推荐仅作轻底提示，不会自动替你选中；需点击下方按钮确认后才会写入映射并补发。</p>
                ${
                    isPending
                        ? `<button type="button" class="btn btn-sm btn-primary" data-candidate-id="${escapeHtml(String(record.id))}" data-llm-subject-id="${escapeHtml(llmId)}" onclick="_applyLlmSuggestion(this.dataset.candidateId, this.dataset.llmSubjectId)">
                                <i class="bi bi-stars me-1" aria-hidden="true"></i>应用推荐并补发
                            </button>`
                        : `<div class="text-muted small">该候选已处理，AI 推荐不可再应用。</div>`
                }
            </section>
        `;
    }

    // 候选对照列表：按现有顺序展示标题、年份、条目 ID 与已有推荐依据
    if (candidates.length > 0) {
        let items = '';
        candidates.forEach((cand, idx) => {
            const sidStr = String(cand.subject_id);
            const sid = escapeHtml(sidStr);
            const name = escapeHtml(cand.name_cn || cand.name || sidStr);
            const yr = _candidateYear(cand);
            const isRecommended =
                record.llm_subject_id != null && String(record.llm_subject_id) === sidStr;

            const evidence = [];
            if (cand.score !== null && cand.score !== undefined) {
                evidence.push(
                    `<span class="pc-evidence-item"><span class="pc-evidence-label">置信度</span> ${escapeHtml(formatMatchScore(cand.score))} ${confidenceBadge(cand.score)}</span>`
                );
            }
            if (cand.source) {
                evidence.push(
                    `<span class="pc-evidence-item"><span class="pc-evidence-label">匹配来源</span> ${escapeHtml(String(cand.source))}</span>`
                );
            }
            if (cand.platform) {
                evidence.push(
                    `<span class="pc-evidence-item"><span class="pc-evidence-label">平台</span> ${escapeHtml(String(cand.platform))}</span>`
                );
            }
            if (cand.air_date) {
                evidence.push(
                    `<span class="pc-evidence-item"><span class="pc-evidence-label">首播</span> ${escapeHtml(String(cand.air_date))}</span>`
                );
            }
            if (Array.isArray(cand.infobox_aliases) && cand.infobox_aliases.length > 0) {
                evidence.push(
                    `<span class="pc-evidence-item"><span class="pc-evidence-label">别名</span> ${cand.infobox_aliases.map((a) => escapeHtml(String(a))).join(' / ')}</span>`
                );
            }

            const safeSubjectForJs = sidStr.replace(/[^0-9]/g, '');
            items += `
                <li class="pc-candidate${isRecommended ? ' is-recommended' : ''}" data-subject-id="${sid}">
                    <div class="pc-candidate-main">
                        <div class="pc-candidate-heading">
                            <span class="pc-candidate-index" aria-hidden="true">${idx + 1}</span>
                            <a class="pc-candidate-name" href="https://bgm.tv/subject/${sid}" target="_blank" rel="noopener">${name}</a>
                            <span class="pc-candidate-year">${yr ? `${escapeHtml(yr)} 年` : '年份未知'}</span>
                            ${isRecommended ? '<span class="badge rounded-pill pc-badge-recommend"><i class="bi bi-stars me-1" aria-hidden="true"></i>AI 推荐</span>' : ''}
                        </div>
                        <div class="pc-candidate-id"><span class="pc-evidence-label">条目 ID</span> <span class="pc-mono">${sid}</span></div>
                        <div class="pc-candidate-basis">${evidence.join('') || '<span class="pc-evidence-item">暂无更多推荐依据</span>'}</div>
                    </div>
                    <div class="pc-candidate-action">
                        ${
                            isPending
                                ? `<button type="button" class="btn btn-sm btn-success" onclick="confirmCandidate(${recordId}, '${safeSubjectForJs}')" title="写入映射：${name}" aria-label="写入映射：${name}">
                                        <i class="bi bi-check2 me-1" aria-hidden="true"></i>写入映射
                                    </button>`
                                : ''
                        }
                    </div>
                </li>
            `;
        });

        html += `
            <section aria-labelledby="pc-candidates-heading">
                <div class="pc-section-head">
                    <h5 class="pc-section-title" id="pc-candidates-heading">候选条目</h5>
                    <span class="pc-section-hint">按推荐分排序，共 ${candidates.length} 个；请对照上方来源与季集，核对标题、年份与条目 ID 后写入映射。</span>
                </div>
                <ol class="pc-candidate-list">${items}</ol>
                ${isPending ? '' : '<p class="pc-section-hint mt-2 mb-0">该候选已处理，仅可查看，不可再写入映射。</p>'}
            </section>
        `;
    } else {
        html += `
            <div class="pc-notice pc-notice--warning" role="status">
                <i class="bi bi-exclamation-triangle" aria-hidden="true"></i>
                <div><strong>此记录没有候选数据。</strong>可点击下方「打开映射弹窗」手动指定 Bangumi 条目 ID；若确认是错误请求，可关闭详情后在列表中忽略此候选。</div>
            </div>
        `;
    }

    // AI 评估过程：默认折叠，展开时才加载步骤
    if (record.agent_run_id) {
        const rid = escapeHtml(String(record.agent_run_id));
        html += `
            <div class="accordion pc-agent-run" id="agentRunAccordion-${recordId}">
                <div class="accordion-item">
                    <h2 class="accordion-header" id="agentRunHeading-${recordId}">
                        <button class="accordion-button collapsed" type="button" data-bs-toggle="collapse" data-bs-target="#agentRunBody-${recordId}" aria-expanded="false" aria-controls="agentRunBody-${recordId}" data-run-id="${rid}" onclick="_loadAgentRunSteps(this.dataset.runId, 'agentRunSteps-${recordId}')">
                            <i class="bi bi-activity me-2" aria-hidden="true"></i>AI 评估过程<span class="pc-section-hint ms-2">默认折叠 · 展开后加载</span>
                        </button>
                    </h2>
                    <div id="agentRunBody-${recordId}" class="accordion-collapse collapse" aria-labelledby="agentRunHeading-${recordId}">
                        <div class="accordion-body" id="agentRunSteps-${recordId}">
                            <span class="text-muted">展开后加载 AI 评估步骤…</span>
                        </div>
                    </div>
                </div>
            </div>
        `;
    }

    // 手动指定 Bangumi 条目 ID：复用映射管理弹窗（MappingModal）
    if (isPending) {
        html += `
            <div class="pc-manual">
                <div class="pc-manual-head"><i class="bi bi-pencil-square" aria-hidden="true"></i>手动指定 Bangumi 条目 ID</div>
                <p class="pc-manual-text">候选列表中没有合适的条目时，可打开映射弹窗直接指定 Bangumi ID。保存后会写入自定义映射并确认该候选。可访问 <a href="https://bgm.tv/" target="_blank" rel="noopener">bgm.tv</a> 搜索条目，URL 形如 <code>bgm.tv/subject/12345</code> 中的数字即 ID。</p>
                <button type="button" class="btn btn-outline-primary btn-sm" onclick="openManualMappingModal(${recordId})">
                    <i class="bi bi-pencil-square me-1" aria-hidden="true"></i>打开映射弹窗
                </button>
            </div>
        `;
    }

    return html;
}

async function showCandidateDetail(candidateId) {
    const id = Number(candidateId);
    _clearDetailError();
    _setPendingPageStatus(null);
    try {
        const data = await apiFetch(`/api/pending-candidates/${id}`);

        if (data.status !== 'success') {
            const reason = data.detail || data.message || '服务端未返回成功状态';
            _setPendingPageStatus(
                'error',
                `获取候选详情失败：${reason}。列表不受影响，可稍后重试。`,
                { retry: `showCandidateDetail(${id})`, retryLabel: '重试' }
            );
            return;
        }

        const record = data.data.record;
        // 缓存当前候选记录，供「手动指定 ID」流程预填映射弹窗使用
        _currentCandidateRecord = record;
        const candidates = sortCandidatesByScore(data.data.candidates || []);
        const content = document.getElementById('candidate-detail-content');
        content.innerHTML = _renderCandidateDetail(record, candidates);
        _clearDetailError();
        showModal('candidateDetailModal');
    } catch (error) {
        console.error('获取候选详情失败:', error);
        const reason = error && error.message ? error.message : '网络或服务异常';
        _setPendingPageStatus(
            'error',
            `获取候选详情失败：${reason}。列表不受影响，可稍后重试。`,
            { retry: `showCandidateDetail(${id})`, retryLabel: '重试' }
        );
    }
}

// ---------------------------------------------------------------
// 写入映射 / 应用推荐并补发
// ---------------------------------------------------------------

async function confirmCandidate(candidateId, subjectId) {
    const confirmed = await window.appConfirm({
        title: '写入映射',
        message: `将 ${_candidateLabelById(candidateId)} 确认为 Bangumi 条目 subject/${subjectId}：写入自定义映射（后续相同标题的同步将直接命中）；若已开启自动补发，同时提交补发。`,
        confirmText: '写入映射',
        cancelText: '取消'
    });
    if (!confirmed) {
        return;
    }
    await _confirmCandidateCore(candidateId, subjectId);
}

/**
 * 确认候选的核心逻辑（不做二次确认，由调用方决定是否需要 confirm）。
 * 供 confirmCandidate 与「手动指定 ID」流程的 onSaved 回调复用。
 *
 * @param {number} candidateId 候选记录 id
 * @param {string} subjectId 确认的 Bangumi subject id
 * @param {object} [options] 额外选项
 * @param {boolean} [options.llmSuggestion] 为 true 时按 AI 推荐提交（body 携带 llm_subject_id）
 */
async function _confirmCandidateCore(candidateId, subjectId, options = {}) {
    const id = Number(candidateId);
    try {
        const body = options.llmSuggestion
            ? { llm_subject_id: String(subjectId) }
            : { subject_id: String(subjectId) };
        const data = await apiFetch(`/api/pending-candidates/${id}/confirm`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
        if (data.status === 'success') {
            // message 中可能包含「补发结果」，含「失败/异常/忽略」时用 warning 色提示
            const msg = data.message || '已确认';
            const hasReplayIssue = /补发失败|补发异常|补发被忽略/.test(msg);
            showAlert(msg, hasReplayIssue ? 'warning' : 'success');
            hideModal('candidateDetailModal');
            _clearDetailError();
            _setPendingPageStatus(null);
            await _afterCandidateRemoved(id);
        } else {
            _reportActionFailure('写入映射失败', data.detail || data.message, true);
        }
    } catch (error) {
        console.error('确认失败:', error);
        _reportActionFailure(
            '写入映射失败',
            error && error.message ? error.message : '网络或服务异常',
            true
        );
    }
}

/**
 * 应用 AI 推荐建议（bypass 手动流程）：
 * 复用 _confirmCandidateCore 成功流，body 携带 llm_subject_id。
 */
async function _applyLlmSuggestion(candidateId, llmSubjectId) {
    const confirmed = await window.appConfirm({
        title: '应用推荐并补发',
        message: `将 ${_candidateLabelById(candidateId)} 按 AI 推荐确认为 Bangumi 条目 subject/${llmSubjectId}：写入自定义映射，并提交补发；补发结果会在完成后提示。`,
        confirmText: '应用推荐并补发',
        cancelText: '取消'
    });
    if (!confirmed) {
        return;
    }
    await _confirmCandidateCore(Number(candidateId), llmSubjectId, { llmSuggestion: true });
}

/**
 * 打开公共映射弹窗（MappingModal）为当前候选手动指定 Bangumi ID。
 * 保存成功后通过 onSaved 回调触发候选确认与补发。
 * 由于 POST /api/mappings 是覆盖性写入，这里必须先 fetch 现有快照，
 * 否则会清空所有已有映射。
 */
async function openManualMappingModal(candidateId) {
    if (!_currentCandidateRecord || _currentCandidateRecord.id !== candidateId) {
        _setPendingPageStatus('error', '候选记录已失效，请重新打开候选详情后再试。');
        return;
    }
    const title = _currentCandidateRecord.request_title || '';
    const season = _currentCandidateRecord.request_season;

    // 拉取现有映射/规则快照，避免覆盖写入丢失数据
    let currentMappings = {};
    let currentRules = [];
    try {
        const data = await apiFetch('/api/mappings');
        if (data.status === 'success') {
            currentMappings = data.data.mappings || {};
            currentRules = data.data.rules || [];
        } else {
            const reason = data.detail || data.message || '服务端未返回成功状态';
            _reportActionFailure('加载现有映射失败，未写入任何映射', reason, true);
            return;
        }
    } catch (error) {
        console.error('加载现有映射失败:', error);
        _reportActionFailure(
            '加载现有映射失败，未写入任何映射',
            error && error.message ? error.message : '网络或服务异常',
            true
        );
        return;
    }

    // 关闭候选详情模态框，避免与映射弹窗叠加导致 Bootstrap 多 modal 焦点/遮罩冲突
    hideModal('candidateDetailModal');

    MappingModal.showAdd({
        title: title,
        season: season,
        currentMappings: currentMappings,
        currentRules: currentRules,
        onSaved: async (subjectId) => {
            // 用户已在映射弹窗中完成保存动作，跳过二次确认
            await _confirmCandidateCore(candidateId, subjectId);
        }
    });
}

// ---------------------------------------------------------------
// 忽略（保留记录，仅移出待确认）与永久删除（不可恢复）
// ---------------------------------------------------------------

async function rejectCandidate(candidateId) {
    const id = Number(candidateId);
    const confirmed = await window.appConfirm({
        title: '忽略候选',
        message: `确定忽略 ${_candidateLabelById(candidateId)}？忽略后不会再出现在「待确认」列表，也不会写入映射；记录仍会保留，可在「已忽略」筛选中查看。`,
        confirmText: '忽略候选',
        cancelText: '取消'
    });
    if (!confirmed) {
        return;
    }
    try {
        const data = await apiFetch(`/api/pending-candidates/${id}/reject`, {
            method: 'POST'
        });
        if (data.status === 'success') {
            showAlert(data.message || '已忽略', 'success');
            _setPendingPageStatus(null);
            await _afterCandidateRemoved(id);
        } else {
            _reportActionFailure('忽略候选失败', data.detail || data.message, false);
        }
    } catch (error) {
        console.error('忽略失败:', error);
        _reportActionFailure(
            '忽略候选失败',
            error && error.message ? error.message : '网络或服务异常',
            false
        );
    }
}

async function deleteCandidate(candidateId) {
    const id = Number(candidateId);
    const confirmed = await window.appConfirm({
        title: '删除候选记录',
        message: `确定永久删除 ${_candidateLabelById(candidateId)}？此操作不可撤销，删除后候选记录与 AI 推荐数据无法恢复。`,
        confirmText: '永久删除',
        cancelText: '取消',
        danger: true
    });
    if (!confirmed) {
        return;
    }
    try {
        const data = await apiFetch(`/api/pending-candidates/${id}`, {
            method: 'DELETE'
        });
        if (data.status === 'success') {
            showAlert(data.message || '已删除', 'success');
            _setPendingPageStatus(null);
            await _afterCandidateRemoved(id);
        } else {
            _reportActionFailure('删除候选记录失败', data.detail || data.message, false);
        }
    } catch (error) {
        console.error('删除失败:', error);
        _reportActionFailure(
            '删除候选记录失败',
            error && error.message ? error.message : '网络或服务异常',
            false
        );
    }
}
