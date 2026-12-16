/**
 * /records 同步记录页：列表（筛选 / 分页 / 刷新）、详情入口与一键拉黑。
 *
 * 详情弹窗由 records-detail.js 的 showRecordDetail 提供；
 * 拉黑关键词复用 blocked-keywords.js 的 BlockedKeywords 组件。
 * 加载态与筛选重置走 ui-utils.js 的 showLoading / clearFilters。
 */
let currentPage = 1;
let currentLimit = APP_TABLE_PAGE_SIZE;
let currentFilters = {};

document.addEventListener('DOMContentLoaded', function() {
    bindAppTableMobileRowClick('#records-table', function(recordId) {
        showRecordDetail(recordId);
    });
    loadRecords().then(function() {
        const params = new URLSearchParams(window.location.search);
        const openId = params.get('open');
        if (openId) {
            const rid = parseInt(openId, 10);
            if (!isNaN(rid) && rid > 0) {
                showRecordDetail(rid, {
                    scrollToMatch: params.get('tab') === 'match',
                });
            }
        }
    });
});

async function loadRecords(page = 1, limit = 10) {
    currentPage = page;
    currentLimit = limit;

    showLoading(true, 'records-table-wrap');

    try {
        const params = new URLSearchParams({
            limit: limit,
            offset: (page - 1) * limit,
            ...currentFilters
        });

        const data = await apiFetch(`/api/records?${params}`);

        if (data.status === 'success') {
            displayRecords(data.data.records);
            renderAppPagination({
                total: data.data.total,
                currentPage: page,
                limit,
                onPageChange: (p) => loadRecords(p, currentLimit),
            });
        } else {
            showAlert('加载记录失败', 'danger');
        }
    } catch (error) {
        console.error('加载记录失败:', error);
        showAlert('加载记录失败', 'danger');
    } finally {
        showLoading(false, 'records-table-wrap');
    }
}

function displayRecords(records) {
    const tbody = document.querySelector('#records-table tbody');
    tbody.innerHTML = '';

    if (records.length === 0) {
        const emptyRow = document.createElement('tr');
        applyAppTableRowEnter(emptyRow, 0);
        emptyRow.innerHTML = `<td colspan="11">${createAppEmptyStateHtml('暂无同步记录')}</td>`;
        tbody.appendChild(emptyRow);
        replayAppTableAnimation('records-table-wrap');
        return;
    }

    records.forEach(function(record, index) {
        const mt = (record.media_type || 'episode').toLowerCase();
        const typeLabel = mt === 'movie' ? '电影' : '剧集';
        const methodBadge = record.match_method
            ? renderMatchMethodBadge(record.match_method)
            : '<span class="text-muted">-</span>';
        const scoreText = record.match_score !== null && record.match_score !== undefined
            ? (record.match_score * 100).toFixed(1) + '%'
            : '-';
        const row = document.createElement('tr');
        row.dataset.recordId = String(record.id);
        applyAppTableRowEnter(row, index);
        const displayTitle = escapeHtml(record.bgm_title || record.title);
        row.innerHTML = `
            <td class="col-hide-sm col-hide-md"><span class="badge rounded-pill bg-dark bg-opacity-75">${typeLabel}</span></td>
            <td class="col-hide-sm">${formatDate(record.timestamp)}</td>
            <td class="col-hide-sm col-hide-md">${escapeHtml(record.user_name)}</td>
            <td class="records-table-col-title" title="${displayTitle}">${displayTitle}</td>
            <td>S${record.season.toString().padStart(2, '0')}E${record.episode.toString().padStart(2, '0')}</td>
            <td><span class="badge rounded-pill bg-${getSyncRecordStatusColor(record.status)}">${getSyncRecordStatusText(record.status)}</span>${renderSyncSubStatusBadge(record)}</td>
            <td class="col-hide-sm col-hide-md">${methodBadge}</td>
            <td class="col-hide-sm col-hide-md"><small>${scoreText}</small></td>
            <td class="col-hide-sm"><span class="badge rounded-pill tl-source--${getSourceTlClass(record.source)}">${escapeHtml(record.source)}</span></td>
            <td class="col-hide-sm col-hide-md text-truncate text-truncate-cell" title="${escapeHtml(record.message)}">${escapeHtml(record.message)}</td>
            <td class="col-hide-sm text-nowrap records-table-actions">
                <button class="btn btn-action btn-outline-primary" onclick="showRecordDetail(${record.id})" title="查看详情">
                    <i class="bi bi-eye"></i>
                </button>
                ${record.subject_id ? `<a href="https://bgm.tv/subject/${record.subject_id}" target="_blank" class="btn btn-action btn-outline-secondary" title="Bangumi番剧"><i class="bi bi-collection"></i></a>` : ''}
                ${record.episode_id ? `<a href="https://bgm.tv/ep/${record.episode_id}" target="_blank" class="btn btn-action btn-outline-secondary" title="Bangumi剧集"><i class="bi bi-play-circle"></i></a>` : ''}
                ${(record.status === 'error' || record.status === 'ignored') ? `<button class="btn btn-action btn-outline-info" onclick="viewCandidateByRecord(${record.id})" title="查看候选"><i class="bi bi-list-ul"></i></button>` : ''}
                ${(record.status === 'error' || record.status === 'ignored') ? `<button class="btn btn-action btn-outline-danger" data-blacklist-title="${escapeHtml(record.bgm_title || record.title || '')}" onclick="addRecordToBlacklistFromBtn(this)" title="加入屏蔽关键词"><i class="bi bi-shield-x"></i></button>` : ''}
                ${(record.status !== 'success' && record.status !== 'retried') ? `<button class="btn btn-action btn-outline-warning" onclick="retrySync(${record.id})" title="重试同步"><i class="bi bi-arrow-clockwise"></i></button>` : ''}
            </td>
        `;
        tbody.appendChild(row);
    });
    replayAppTableAnimation('records-table-wrap');
}

function applyFilters() {
    currentFilters = {};

    const status = document.getElementById('filter-status').value;
    const source = document.getElementById('filter-source').value;

    if (status) currentFilters.status = status;
    if (source) {
        if (source === 'retry') {
            currentFilters.source_prefix = 'retry-';
        } else {
            currentFilters.source = source;
        }
    }

    loadRecords(1);
}

function clearRecordFilters() {
    clearFilters(['filter-status', 'filter-source'], function () {
        currentFilters = {};
        loadRecords(1);
    });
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
