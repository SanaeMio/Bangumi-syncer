/**
 * /pending-candidates 候选确认页：候选列表（筛选 / 分页 / 刷新）、候选详情弹窗、
 * 确认 / 忽略 / 删除与「手动指定 Bangumi ID」（复用 mapping-modal.js 的 MappingModal）。
 * AI 评估过程复用 agent-run-steps.js；加载态走 ui-utils.js 的 showLoading。
 */
let currentPage = 1;
const pageLimit = APP_TABLE_PAGE_SIZE;
// 当前正在查看的候选记录，供「手动指定 ID」流程预填映射弹窗使用
let _currentCandidateRecord = null;

document.addEventListener('DOMContentLoaded', function() {
    bindAppTableMobileRowClick('#pending-candidates-table', showCandidateDetail);
    loadPendingCandidates();
});

async function loadPendingCandidates(page) {
    if (page) {
        currentPage = page;
    }

    showLoading(true, 'pending-candidates-table-wrap');

    const params = new URLSearchParams({
        page: currentPage,
        limit: pageLimit
    });

    const status = document.getElementById('filter-status').value;
    if (status) params.append('status', status);

    try {
        const data = await apiFetch('/api/pending-candidates?' + params);

        if (data.status === 'success') {
            displayPendingCandidates(data.data.records, data.data.total);
            renderAppPagination({
                total: data.data.total,
                currentPage: currentPage,
                limit: pageLimit,
                onPageChange: loadPendingCandidates,
            });
        } else {
            showAlert('加载候选列表失败', 'danger');
        }
    } catch (error) {
        console.error('加载候选列表失败:', error);
        showAlert('加载候选列表失败', 'danger');
    } finally {
        showLoading(false, 'pending-candidates-table-wrap');
    }
}

function displayPendingCandidates(records, total) {
    const tbody = document.querySelector('#pending-candidates-table tbody');

    tbody.innerHTML = '';

    if (records.length === 0) {
        const emptyRow = document.createElement('tr');
        applyAppTableRowEnter(emptyRow, 0);
        emptyRow.innerHTML = `<td colspan="7">${createAppEmptyStateHtml('暂无待确认候选', '匹配失败且存在候选时将自动沉淀到此页面')}</td>`;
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

        const requestTitle = escapeHtml(record.request_title);
        row.innerHTML = `
            <td class="col-hide-sm"><small>${formatDate(record.created_at)}</small></td>
            <td class="records-table-col-title" title="${requestTitle}">${requestTitle}</td>
            <td>S${String(record.request_season).padStart(2, '0')}E${String(record.request_episode).padStart(2, '0')}</td>
            <td class="col-hide-sm">${renderSourceBadge(record.source)}</td>
            <td class="col-hide-sm col-hide-md"><span class="badge rounded-pill bg-info">${candidatesCount}</span></td>
            <td>${statusBadge}${aiBadge}</td>
            <td class="col-hide-sm text-nowrap records-table-actions">
                <button type="button" class="btn btn-action btn-outline-primary" onclick="showCandidateDetail(${record.id})" title="查看候选">
                    <i class="bi bi-list-ul"></i>
                </button>
                ${record.status === 'pending' ? `
                    <button type="button" class="btn btn-action btn-outline-danger" onclick="rejectCandidate(${record.id})" title="忽略">
                        <i class="bi bi-x-lg"></i>
                    </button>
                ` : `
                    <button type="button" class="btn btn-action btn-outline-danger" onclick="deleteCandidate(${record.id})" title="删除">
                        <i class="bi bi-trash"></i>
                    </button>
                `}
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
    clearFilters([{ id: 'filter-status', value: 'pending' }], function () {
        loadPendingCandidates(1);
    });
}

async function showCandidateDetail(candidateId) {
    try {
        const data = await apiFetch(`/api/pending-candidates/${candidateId}`);

        if (data.status !== 'success') {
            showAlert('获取候选详情失败', 'danger');
            return;
        }

        const record = data.data.record;
        // 缓存当前候选记录，供「手动指定 ID」流程预填映射弹窗使用
        _currentCandidateRecord = record;
        const candidates = sortCandidatesByScore(data.data.candidates || []);
        const content = document.getElementById('candidate-detail-content');

        let html = '';

        // 基本信息
        html += `
            <div class="card mb-3">
                <div class="card-header py-2">
                    <strong>请求信息</strong>
                </div>
                <div class="card-body">
                    <div class="row g-2">
                        <div class="col-md-6"><small><strong>标题：</strong>${escapeHtml(record.request_title)}</small></div>
                        <div class="col-md-6"><small><strong>原始标题：</strong>${escapeHtml(record.request_ori_title || '-')}</small></div>
                        <div class="col-md-6"><small><strong>季度/集数：</strong>S${String(record.request_season).padStart(2, '0')}E${String(record.request_episode).padStart(2, '0')}</small></div>
                        <div class="col-md-6"><small><strong>来源：</strong>${escapeHtml(record.source || '-')}</small></div>
                        <div class="col-md-6"><small><strong>状态：</strong>${renderCandidateStatusBadge(record.status)}</small></div>
                        <div class="col-md-6"><small><strong>确认条目：</strong>${record.confirmed_subject_id ? `<a href="https://bgm.tv/subject/${record.confirmed_subject_id}" target="_blank">${record.confirmed_subject_id}</a>` : '-'}</small></div>
                    </div>
                </div>
            </div>
        `;

        // AI 推荐区块：当 llm_subject_id 有值时展示（含推荐条目 + 理由 + 应用建议按钮）
        if (record.llm_subject_id) {
            const sid = escapeHtml(String(record.llm_subject_id));
            const reason = escapeHtml(record.llm_reason || '');
            html += `
                <div class="card mb-3 border-primary">
                    <div class="card-header py-2">
                        <strong><i class="bi bi-stars me-1 text-primary"></i>AI 推荐</strong>
                    </div>
                    <div class="card-body">
                        <div class="mb-2">
                            <a href="https://bgm.tv/subject/${sid}" target="_blank" rel="noopener">subject/${sid}</a>
                        </div>
                        ${reason ? `<div class="mb-2 text-muted"><small>${reason}</small></div>` : ''}
                        ${
                            record.status === 'pending'
                                ? `<button type="button" class="btn btn-sm btn-primary" data-candidate-id="${record.id}" data-llm-subject-id="${sid}" onclick="_applyLlmSuggestion(this.dataset.candidateId, this.dataset.llmSubjectId)">
                                        <i class="bi bi-check2-circle me-1"></i>应用建议
                                    </button>`
                                : `<div class="text-muted small">该候选已处理，建议不可再应用</div>`
                        }
                    </div>
                </div>
            `;
        }

        // AI 评估过程折叠区：关联 agent run 存在时展示（GET /api/agent/runs/{run_id}/steps）
        if (record.agent_run_id) {
            const rid = escapeHtml(String(record.agent_run_id));
            html += `
                <div class="accordion mt-3" id="agentRunAccordion-${record.id}">
                    <div class="accordion-item">
                        <h2 class="accordion-header" id="agentRunHeading-${record.id}">
                            <button class="accordion-button collapsed" type="button" data-bs-toggle="collapse" data-bs-target="#agentRunBody-${record.id}" aria-expanded="false" aria-controls="agentRunBody-${record.id}" data-run-id="${rid}" onclick="_loadAgentRunSteps(this.dataset.runId, 'agentRunSteps-${record.id}')">
                                <i class="bi bi-activity me-2"></i> AI 评估过程
                            </button>
                        </h2>
                        <div id="agentRunBody-${record.id}" class="accordion-collapse collapse" aria-labelledby="agentRunHeading-${record.id}">
                            <div class="accordion-body" id="agentRunSteps-${record.id}">
                                <span class="text-muted">点击展开以加载评估过程…</span>
                            </div>
                        </div>
                    </div>
                </div>
            `;
        }


        // 候选列表
        if (candidates.length > 0) {
            html += '<div class="card"><div class="card-header py-2"><strong>候选条目（点击「确认」写入映射）</strong></div><div class="card-body">';

            candidates.forEach((cand, idx) => {
                const scoreText = cand.score ? ` 置信度 ${formatMatchScore(cand.score)} ${confidenceBadge(cand.score)}` : '';
                const platformText = cand.platform ? ` [${cand.platform}]` : '';
                const airDateText = cand.air_date ? ` 首播 ${cand.air_date}` : '';
                const sourceText = cand.source ? ` 来源 ${escapeHtml(cand.source)}` : '';
                const name = cand.name_cn || cand.name || cand.subject_id;

                html += `
                    <div class="d-flex justify-content-between align-items-center mb-2 p-2 border rounded">
                        <div>
                            <small>
                                <strong>${idx + 1}.</strong>
                                <a href="https://bgm.tv/subject/${cand.subject_id}" target="_blank">${escapeHtml(name)}</a>
                                <span class="text-muted">${platformText}${airDateText}${sourceText}${scoreText}</span>
                                <br><span class="text-muted">ID: ${cand.subject_id}</span>
                            </small>
                        </div>
                        <div>
                            ${record.status === 'pending' ? `
                                <button type="button" class="btn btn-sm btn-success" onclick="confirmCandidate(${record.id}, '${cand.subject_id}')">
                                    <i class="bi bi-check-lg me-1"></i>确认
                                </button>
                            ` : ''}
                        </div>
                    </div>
                `;
            });

            html += '</div></div>';
        } else {
            html += `
                <div class="alert alert-warning mb-0">
                    <i class="bi bi-exclamation-triangle me-2"></i>
                    此记录无候选数据。
                </div>
            `;
        }

        // 手动指定 Bangumi 条目 ID：复用映射管理弹窗（MappingModal）
        if (record.status === 'pending') {
            html += `
                <div class="card mt-3">
                    <div class="card-header py-2">
                        <strong><i class="bi bi-pencil-square me-1"></i>手动指定 Bangumi 条目 ID</strong>
                    </div>
                    <div class="card-body">
                        <small class="text-muted d-block mb-2">候选列表中没有合适的条目时，可打开映射弹窗直接指定 Bangumi ID。保存后会写入自定义映射并确认该候选。可访问 <a href="https://bgm.tv/" target="_blank">bgm.tv</a> 搜索条目，URL 形如 <code>bgm.tv/subject/12345</code> 中的数字即 ID。</small>
                        <button type="button" class="btn btn-success btn-sm" onclick="openManualMappingModal(${record.id})">
                            <i class="bi bi-pencil-square me-1"></i>打开映射弹窗
                        </button>
                    </div>
                </div>
            `;
        }

        content.innerHTML = html;
        showModal('candidateDetailModal');

    } catch (error) {
        console.error('获取候选详情失败:', error);
        showAlert('获取候选详情失败', 'danger');
    }
}

async function confirmCandidate(candidateId, subjectId) {
    if (!confirm(`确认为 subject/${subjectId} 并写入自定义映射？`)) {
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
    try {
        const body = options.llmSuggestion
            ? { llm_subject_id: String(subjectId) }
            : { subject_id: String(subjectId) };
        const data = await apiFetch(`/api/pending-candidates/${candidateId}/confirm`, {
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
            loadPendingCandidates();
        } else {
            showAlert(data.detail || '确认失败', 'danger');
        }
    } catch (error) {
        console.error('确认失败:', error);
        showAlert('确认失败', 'danger');
    }
}

/**
 * 应用 AI 推荐建议（bypass 手动流程）：
 * 复用 _confirmCandidateCore 成功流，body 携带 llm_subject_id。
 */
async function _applyLlmSuggestion(candidateId, llmSubjectId) {
    if (!confirm('应用 AI 推荐并写入自定义映射？确认后将自动补发。')) {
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
        showAlert('候选记录已失效，请重新打开候选详情', 'warning');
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
            showAlert('加载现有映射失败，无法安全保存', 'danger');
            return;
        }
    } catch (error) {
        console.error('加载现有映射失败:', error);
        showAlert('加载现有映射失败', 'danger');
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

async function rejectCandidate(candidateId) {
    if (!confirm('确定忽略此候选？忽略后不会再出现在待确认列表中。')) {
        return;
    }
    try {
        const data = await apiFetch(`/api/pending-candidates/${candidateId}/reject`, {
            method: 'POST'
        });
        if (data.status === 'success') {
            showAlert(data.message || '已忽略', 'success');
            loadPendingCandidates();
        } else {
            showAlert(data.detail || '操作失败', 'danger');
        }
    } catch (error) {
        console.error('忽略失败:', error);
        showAlert('忽略失败', 'danger');
    }
}

async function deleteCandidate(candidateId) {
    if (!confirm('确定删除此候选记录？此操作不可撤销。')) {
        return;
    }
    try {
        const data = await apiFetch(`/api/pending-candidates/${candidateId}`, {
            method: 'DELETE'
        });
        if (data.status === 'success') {
            showAlert(data.message || '已删除', 'success');
            loadPendingCandidates();
        } else {
            showAlert(data.detail || '删除失败', 'danger');
        }
    } catch (error) {
        console.error('删除失败:', error);
        showAlert('删除失败', 'danger');
    }
}

