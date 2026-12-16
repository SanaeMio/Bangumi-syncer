/**
 * /bangumi-replay 待同步队列页：队列列表（筛选 / 分页 / 刷新）、调度器状态、
 * 手动补发、删除与任务详情弹窗。
 *
 * 任务详情弹窗是页面自带的 #replayDetailModal（原始 JSON），
 * 与 base.html 的 #recordDetailModal（records-detail.js 的同步记录详情）是两套东西，
 * 函数名 showReplayDetail 与 records 页的 showRecordDetail 刻意区分开。
 */
let currentPage = 1;
const pageLimit = APP_TABLE_PAGE_SIZE;

document.addEventListener('DOMContentLoaded', function() {
    bindAppTableMobileRowClick('#replay-queue-table', showReplayDetail);
    loadQueue();
    loadStatus();
});

async function loadQueue(page) {
    if (page) currentPage = page;
    showLoading(true, 'replay-queue-table-wrap');
    const params = new URLSearchParams({ page: currentPage, limit: pageLimit });
    const status = document.getElementById('filter-status').value;
    if (status) params.append('status', status);
    try {
        const data = await apiFetch('/api/bangumi_replay/queue?' + params);
        if (data.status === 'success') {
            displayQueue(data.data.records, data.data.total);
            renderAppPagination({
                total: data.data.total,
                currentPage: currentPage,
                limit: pageLimit,
                onPageChange: loadQueue,
            });
        } else {
            showAlert('加载队列失败', 'danger');
        }
    } catch (error) {
        console.error('加载队列失败:', error);
        showAlert('加载队列失败', 'danger');
    } finally {
        showLoading(false, 'replay-queue-table-wrap');
    }
}

function displayQueue(records, total) {
    const tbody = document.querySelector('#replay-queue-table tbody');
    tbody.innerHTML = '';
    if (!records || records.length === 0) {
        const emptyRow = document.createElement('tr');
        applyAppTableRowEnter(emptyRow, 0);
        emptyRow.innerHTML = `<td colspan="8">${createAppEmptyStateHtml('队列为空', 'API 不可达时已匹配的同步任务会自动入队')}</td>`;
        tbody.appendChild(emptyRow);
        replayAppTableAnimation('replay-queue-table-wrap');
        return;
    }
    records.forEach((record, index) => {
        const row = document.createElement('tr');
        row.dataset.recordId = String(record.id);
        applyAppTableRowEnter(row, index);
        const title = escapeHtml(record.title || '');
        const statusBadge = renderStatusBadge(record.status);
        const subjectId = record.subject_id || '-';
        const epId = record.episode_id || '-';
        const source = record.source || '-';
        const attempts = record.attempts || 0;
        const season = record.season != null ? String(record.season).padStart(2, '0') : '--';
        const episode = record.episode != null ? String(record.episode).padStart(2, '0') : '--';
        row.innerHTML = `
            <td class="col-hide-sm"><small>${formatDate(record.created_at)}</small></td>
            <td class="records-table-col-title" title="${title}">${title}</td>
            <td>S${season}E${episode}</td>
            <td class="col-hide-sm"><small>${escapeHtml(String(subjectId))} / ${escapeHtml(String(epId))}</small></td>
            <td class="col-hide-sm">${escapeHtml(source)}</td>
            <td class="col-hide-sm col-hide-md"><span class="badge rounded-pill bg-secondary">${attempts}</span></td>
            <td>${statusBadge}</td>
            <td class="col-hide-sm text-nowrap records-table-actions">
                <button type="button" class="btn btn-action btn-outline-primary" onclick="showReplayDetail(${record.id})" title="查看详情">
                    <i class="bi bi-list-ul"></i>
                </button>
                ${record.status === 'pending' ? `
                    <button type="button" class="btn btn-action btn-outline-success" onclick="replaySingle(${record.id})" title="手动补发">
                        <i class="bi bi-play-fill"></i>
                    </button>
                    <button type="button" class="btn btn-action btn-outline-danger" onclick="deleteRecord(${record.id})" title="删除">
                        <i class="bi bi-trash"></i>
                    </button>
                ` : `
                    <button type="button" class="btn btn-action btn-outline-danger" onclick="deleteRecord(${record.id})" title="删除">
                        <i class="bi bi-trash"></i>
                    </button>
                `}
            </td>
        `;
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
    return `<span class="badge rounded-pill ${info.cls}">${info.text}</span>`;
}

function clearReplayFilters() {
    clearFilters(['filter-status'], function () {
        loadQueue(1);
    });
}

async function showReplayDetail(recordId) {
    try {
        const data = await apiFetch(`/api/bangumi_replay/queue/${recordId}`);
        if (data.status !== 'success') {
            showAlert('获取详情失败', 'danger');
            return;
        }
        const record = data.data.record;
        document.getElementById('replay-detail-content').textContent = JSON.stringify(record, null, 2);
        showModal('replayDetailModal');
    } catch (error) {
        console.error('获取详情失败:', error);
        showAlert('获取详情失败', 'danger');
    }
}

async function replayBatch() {
    if (!confirm('确认手动触发批量补发？')) return;
    try {
        const data = await apiFetch('/api/bangumi_replay/replay?limit=20', {
            method: 'POST',
        });
        if (data.status === 'success') {
            const s = data.data || {};
            showAlert(`补发完成：总计 ${s.total || 0}，成功 ${s.success || 0}，失败 ${s.failed || 0}，仍不可达 ${s.still_unreachable || 0}`, 'success');
            loadQueue();
            loadStatus();
        } else {
            showAlert('补发失败', 'danger');
        }
    } catch (error) {
        console.error('补发失败:', error);
        showAlert('补发失败', 'danger');
    }
}

async function replaySingle(recordId) {
    try {
        const data = await apiFetch(`/api/bangumi_replay/replay/${recordId}`, {
            method: 'POST',
        });
        if (data.status === 'success') {
            const r = data.data || {};
            const msg = r.success ? `补发成功：${r.message || ''}` : `补发失败：${r.message || ''}`;
            showAlert(msg, r.success ? 'success' : 'warning');
            loadQueue();
            loadStatus();
        } else {
            showAlert('补发失败', 'danger');
        }
    } catch (error) {
        console.error('补发失败:', error);
        showAlert('补发失败', 'danger');
    }
}

async function deleteRecord(recordId) {
    if (!confirm('确认删除此任务？')) return;
    try {
        const data = await apiFetch(`/api/bangumi_replay/queue/${recordId}`, {
            method: 'DELETE',
        });
        if (data.status === 'success') {
            showAlert('已删除', 'success');
            loadQueue();
            loadStatus();
        } else {
            showAlert('删除失败', 'danger');
        }
    } catch (error) {
        console.error('删除失败:', error);
        showAlert('删除失败', 'danger');
    }
}

async function probeApi() {
    try {
        const data = await apiFetch('/api/bangumi_replay/probe', {
            method: 'POST',
        });
        if (data.status === 'success') {
            const r = data.data || {};
            showAlert(r.message || (r.reachable ? 'API 可达' : 'API 不可达'), r.reachable ? 'success' : 'warning');
        } else {
            showAlert('探测失败', 'danger');
        }
    } catch (error) {
        console.error('探测失败:', error);
        showAlert('探测失败', 'danger');
    }
}

async function loadStatus() {
    try {
        const data = await apiFetch('/api/bangumi_replay/status');
        const bar = document.getElementById('replay-status-bar');
        if (!data || data.enabled == null) {
            bar.innerHTML = '<span class="text-muted">无法获取状态</span>';
            return;
        }
        const stats = data.queue_stats || {};
        const runningBadge = data.running
            ? '<span class="badge bg-success">运行中</span>'
            : '<span class="badge bg-secondary">已停止</span>';
        const enabledBadge = data.enabled
            ? '<span class="badge bg-primary">已启用</span>'
            : '<span class="badge bg-secondary">未启用</span>';
        bar.innerHTML = `
            ${enabledBadge}
            ${runningBadge}
            <span class="text-muted small">Cron: <code>${escapeHtml(data.cron || '-')}</code></span>
            <span class="badge rounded-pill bg-warning" title="待补发">待补发 ${stats.pending || 0}</span>
            <span class="badge rounded-pill bg-success" title="已同步">已同步 ${stats.synced || 0}</span>
            <span class="badge rounded-pill bg-secondary" title="已放弃">已放弃 ${stats.abandoned || 0}</span>
        `;
    } catch (error) {
        console.error('加载状态失败:', error);
    }
}
