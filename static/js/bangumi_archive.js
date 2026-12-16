/**
 * /bangumi-archive 离线查询层页面：状态卡片渲染、手动触发更新 / 强制更新、
 * 本地 zip 上传导入与 SSE 进度流（history 重放 + 实时 progress）。
 */
let archiveEventSource = null;
let archiveCurrentTaskId = null;
let archiveStatusPollTimer = null;

// 阶段中文映射
const STAGE_LABELS = {
    idle: '空闲',
    checking: '检查磁盘空间',
    fetching_latest: '拉取 latest.json',
    skipped: '跳过（dump 未更新）',
    downloading: '下载中',
    download_retry: '下载重试',
    download_switch: '切换镜像源',
    verifying: 'SHA256 校验',
    extracting: '解压中',
    importing: '导入中',
    import_table: '导入表中',
    indexing: '建立索引',
    vacuuming: 'VACUUM 压缩',
    switching: '切换 active 指针',
    cleaning: '清空旧库',
    done: '完成',
    error: '失败',
    upload_received: '已接收上传文件'
};

function _fmtSize(bytes) {
    if (!bytes || bytes <= 0) return '-';
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    if (bytes < 1024 * 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
    return (bytes / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
}

function _fmtDuration(sec) {
    if (sec == null) return '-';
    if (sec < 60) return sec.toFixed(1) + ' 秒';
    const m = Math.floor(sec / 60);
    const s = Math.round(sec % 60);
    return m + ' 分 ' + s + ' 秒';
}

function _fmtIso(iso) {
    if (!iso) return '-';
    try {
        const d = new Date(iso);
        if (isNaN(d.getTime())) return iso;
        return d.toLocaleString('zh-CN');
    } catch (e) {
        return iso;
    }
}

function _stageLabel(stage) {
    return STAGE_LABELS[stage] || stage || '-';
}

async function loadArchiveStatus() {
    try {
        const s = await apiFetch('/api/bangumi_archive/status');
        _renderStatus(s);
        // 若有进行中任务，自动连接 SSE
        if (s.import_in_progress && s.current_task_id) {
            _connectProgressSSE(s.current_task_id);
        } else if (s.current_progress) {
            // 任务已结束但缓存还在，渲染最终进度
            _renderProgress(s.current_progress);
        }
    } catch (e) {
        console.error('加载 Archive 状态失败:', e);
        showAlert('加载状态失败: ' + e.message, 'danger');
    }
}

function _renderStatus(s) {
    document.getElementById('archive-enabled').textContent = s.enabled ? '已启用' : '未启用';
    document.getElementById('archive-enabled').className =
        'h4 mb-0 fw-bold stats-value ' + (s.enabled ? 'text-success' : 'text-muted');
    document.getElementById('archive-active').textContent = s.active || '-';
    document.getElementById('archive-db-size').textContent = _fmtSize(s.db_size_bytes);
    document.getElementById('archive-dump-date').textContent = s.dump_date || '-';

    document.getElementById('archive-last-import').textContent = _fmtIso(s.last_import_at);
    document.getElementById('archive-import-duration').textContent = _fmtDuration(s.last_import_duration_sec);
    document.getElementById('archive-next-run').textContent = _fmtIso(s.next_run_at);
    document.getElementById('archive-cron').textContent = s.update_cron || '-';

    const tbody = document.getElementById('archive-row-counts');
    const counts = s.row_counts || {};
    const keys = Object.keys(counts);
    if (keys.length === 0) {
        tbody.innerHTML = '<tr><td colspan="2" class="text-center text-muted">暂无数据</td></tr>';
    } else {
        tbody.innerHTML = keys.map(k =>
            `<tr><td><code>${k}</code></td><td class="text-end">${counts[k].toLocaleString()}</td></tr>`
        ).join('');
    }

    document.getElementById('archive-data-dir').textContent = s.data_dir || '-';
    document.getElementById('archive-active-path').textContent = s.active_db_path || '-';
    document.getElementById('archive-dump-filename').textContent = s.dump_filename || '-';
    document.getElementById('archive-dump-size').textContent = _fmtSize(s.dump_size_bytes);

    const errCard = document.getElementById('archive-error-card');
    if (s.last_error) {
        errCard.classList.remove('d-none');
        document.getElementById('archive-error-time').textContent = _fmtIso(s.last_error_at);
        document.getElementById('archive-error-message').textContent = s.last_error;
    } else {
        errCard.classList.add('d-none');
    }

    const triggerBtn = document.getElementById('archiveTriggerBtn');
    const forceBtn = document.getElementById('archiveForceBtn');
    if (s.import_in_progress) {
        triggerBtn.disabled = true;
        forceBtn.disabled = true;
        triggerBtn.innerHTML = '<i class="bi bi-hourglass-split me-1"></i>导入中…';
    } else {
        triggerBtn.disabled = false;
        forceBtn.disabled = false;
        triggerBtn.innerHTML = '<i class="bi bi-cloud-download me-1"></i>手动触发更新';
    }
}

function _renderProgress(p) {
    if (!p) return;
    const percent = p.percent || 0;
    const stage = p.stage || 'idle';
    document.getElementById('archive-progress-stage').textContent = _stageLabel(stage);
    document.getElementById('archive-progress-percent').textContent = percent + '%';
    const bar = document.getElementById('archive-progress-bar');
    bar.style.width = percent + '%';
    bar.setAttribute('aria-valuenow', String(percent));
    document.getElementById('archive-progress-message').textContent = p.message || '';

    // 条纹动画只在推进时出现；结束/失败/空闲后摘掉，避免看着像永远在转
    const busy = !['idle', 'done', 'error', 'skipped'].includes(stage);
    bar.classList.toggle('progress-bar-striped', busy);
    bar.classList.toggle('progress-bar-animated', busy);

    // 进度条颜色
    bar.classList.remove('bg-success', 'bg-danger', 'bg-warning');
    if (stage === 'done') {
        bar.classList.add('bg-success');
    } else if (stage === 'error') {
        bar.classList.add('bg-danger');
    } else if (stage === 'skipped') {
        bar.classList.add('bg-warning');
    }
}

function _appendProgressLog(msg) {
    const logEl = document.getElementById('archive-progress-log');
    // 首次清空"等待任务"提示
    if (logEl.children.length === 1 && logEl.children[0].textContent.includes('等待任务')) {
        logEl.innerHTML = '';
    }
    const time = new Date().toLocaleTimeString('zh-CN');
    const line = document.createElement('div');
    line.textContent = '[' + time + '] ' + msg;
    logEl.appendChild(line);
    logEl.scrollTop = logEl.scrollHeight;
}

function _connectProgressSSE(taskId) {
    // 关闭已有连接
    if (archiveEventSource) {
        archiveEventSource.close();
        archiveEventSource = null;
    }
    archiveCurrentTaskId = taskId;

    const url = appUrl('/api/bangumi_archive/progress?task_id=') + encodeURIComponent(taskId);
    const es = new EventSource(url);
    archiveEventSource = es;

    // 历史日志（刷新恢复）
    es.addEventListener('history', function (e) {
        try {
            const data = JSON.parse(e.data);
            if (data.events && data.events.length > 0) {
                // 清空日志区，重放历史
                document.getElementById('archive-progress-log').innerHTML = '';
                data.events.forEach(ev => {
                    const time = new Date(ev.timestamp * 1000).toLocaleTimeString('zh-CN');
                    const line = document.createElement('div');
                    line.textContent = '[' + time + '] ' + _stageLabel(ev.stage) + ' - ' + ev.message;
                    document.getElementById('archive-progress-log').appendChild(line);
                });
                const logEl = document.getElementById('archive-progress-log');
                logEl.scrollTop = logEl.scrollHeight;
                // 逐步渲染进度条（动画重放，避免直接跳到最终值）
                // 仅对非终态事件或历史最后一条做动画，终态最后一条直接渲染
                const events = data.events;
                let idx = 0;
                function _replayStep() {
                    if (idx >= events.length) return;
                    const ev = events[idx];
                    _renderProgress(ev);
                    idx++;
                    if (idx < events.length) {
                        // 还有后续事件，短延迟后继续（让用户看到进度条变化）
                        setTimeout(_replayStep, 80);
                    }
                }
                _replayStep();
            }
        } catch (err) {
            console.error('解析 history 事件失败:', err);
        }
    });

    // 实时进度
    es.addEventListener('progress', function (e) {
        try {
            const p = JSON.parse(e.data);
            _renderProgress(p);
            _appendProgressLog(_stageLabel(p.stage) + ' - ' + p.message);
        } catch (err) {
            console.error('解析 progress 事件失败:', err);
        }
    });

    es.onerror = function () {
        es.close();
        archiveEventSource = null;
    };

    // 任务完成时关闭连接并刷新状态
    es.addEventListener('progress', function (e) {
        try {
            const p = JSON.parse(e.data);
            if (p.stage === 'done' || p.stage === 'error' || p.stage === 'skipped') {
                setTimeout(() => {
                    es.close();
                    archiveEventSource = null;
                    loadArchiveStatus();
                }, 500);
            }
        } catch (err) {}
    });
}

async function triggerArchiveUpdate(force) {
    if (archiveEventSource) {
        archiveEventSource.close();
        archiveEventSource = null;
    }
    // 清空日志区
    document.getElementById('archive-progress-log').innerHTML = '';
    try {
        const path = '/api/bangumi_archive/trigger' + (force ? '?force=true' : '');
        const data = await apiFetch(path, { method: 'POST' });
        if (data.status === 'started' && data.task_id) {
            showAlert('更新任务已启动', 'success');
            _connectProgressSSE(data.task_id);
        } else if (data.status === 'error') {
            showAlert('触发失败: ' + (data.detail || '未知错误'), 'danger');
        } else {
            showAlert('触发响应异常: ' + JSON.stringify(data), 'warning');
        }
    } catch (e) {
        console.error('触发更新失败:', e);
        showAlert('触发失败: ' + e.message, 'danger');
    }
}

async function uploadLocalZip() {
    const input = document.getElementById('archive-upload-input');
    const statusEl = document.getElementById('archive-upload-status');
    const btn = document.getElementById('archive-upload-btn');
    if (!input.files || input.files.length === 0) {
        showAlert('请选择 zip 文件', 'warning');
        return;
    }
    const file = input.files[0];
    if (!file.name.toLowerCase().endsWith('.zip')) {
        showAlert('仅支持 .zip 文件', 'warning');
        return;
    }

    const formData = new FormData();
    formData.append('file', file);

    btn.disabled = true;
    btn.innerHTML = '<i class="bi bi-hourglass-split me-1"></i>上传中…';
    statusEl.textContent = `正在上传 ${file.name}（${_fmtSize(file.size)}）…`;

    try {
        const data = await apiFetch('/api/bangumi_archive/import_local', {
            method: 'POST',
            body: formData
        });
        if (data.status === 'started' && data.task_id) {
            showAlert('上传成功，开始导入: ' + (data.detail || ''), 'success');
            statusEl.textContent = '已开始导入，进度见上方';
            _connectProgressSSE(data.task_id);
            // 清空 input 以便下次上传
            input.value = '';
        } else if (data.status === 'error') {
            showAlert('上传失败: ' + (data.detail || '未知错误'), 'danger');
            statusEl.textContent = '上传失败: ' + (data.detail || '未知错误');
        } else {
            showAlert('上传响应异常: ' + JSON.stringify(data), 'warning');
            statusEl.textContent = '上传响应异常';
        }
    } catch (e) {
        console.error('上传失败:', e);
        showAlert('上传失败: ' + e.message, 'danger');
        statusEl.textContent = '上传失败: ' + e.message;
    } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-upload me-1"></i>上传并导入';
    }
}

// 初始加载
document.addEventListener('DOMContentLoaded', function () {
    loadArchiveStatus();
});
