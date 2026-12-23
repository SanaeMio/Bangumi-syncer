/**
 * /bangumi-archive 离线查询层页面：状态渲染、任务互斥锁定、手动/强制更新、
 * 本地 zip 上传导入（区分上传与服务端导入）与 SSE 进度流（history 重放 + 实时 progress）。
 *
 * 读取失败不误报任务失败：状态/进度读取中断时只标记「暂时无法获取」，并从服务器状态重试恢复。
 */
let archiveEventSource = null;
let archiveCurrentTaskId = null;
let archiveTaskBusy = false;
let archiveTriggerPending = false;
let archiveUploading = false;
let archiveSseClosedByUs = false;
let archiveTerminalSeen = false;
let archiveRetryCount = 0;
let archiveProgressRetryTimer = null;
let archiveLastStatus = null;
let archiveStatusPollTimer = null;

// 阶段中文映射（uploading / starting 为前端本地阶段，仅用于提示）
const STAGE_LABELS = {
    idle: '空闲',
    starting: '启动任务',
    checking: '检查磁盘空间',
    fetching_latest: '拉取 latest.json',
    skipped: '跳过（dump 未更新）',
    downloading: '下载中',
    download_retry: '下载重试',
    download_switch: '切换镜像源',
    uploading: '上传文件',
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

function _escHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
        return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch];
    });
}

function _fmtSize(bytes) {
    if (!bytes || bytes <= 0) return '-';
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    if (bytes < 1024 * 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
    return (bytes / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
}

// 本地文件大小：0 字节也如实显示（区别于「未知大小」的 '-'）
function _fmtFileSize(bytes) {
    if (bytes == null || isNaN(bytes)) return '-';
    return bytes < 1024 ? bytes + ' B' : _fmtSize(bytes);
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

function _isTerminalStage(stage) {
    return stage === 'done' || stage === 'error' || stage === 'skipped';
}

function _toMillis(ts) {
    if (ts == null) return Date.now();
    return ts > 1e12 ? ts : ts * 1000;
}

function _announce(message) {
    const live = document.getElementById('archive-live');
    if (!live) return;
    live.textContent = '';
    requestAnimationFrame(function () {
        live.textContent = message;
    });
}

// ---------------------------------------------------------------------------
// 状态读取
// ---------------------------------------------------------------------------

async function loadArchiveStatus() {
    const pollTimer = archiveStatusPollTimer;
    archiveStatusPollTimer = null;
    if (pollTimer) clearTimeout(pollTimer);

    try {
        const s = await apiFetch('/api/bangumi_archive/status');
        archiveLastStatus = s;
        _hideStatusError();
        archiveTaskBusy = Boolean(s.import_in_progress);
        _renderStatus(s);
        _applyTaskLock();

        if (s.import_in_progress && s.current_task_id) {
            // 刷新恢复 / 断线重连：只在没有连接同一任务时重建 SSE
            if (archiveEventSource && archiveCurrentTaskId === s.current_task_id) {
                return;
            }
            _connectProgressSSE(s.current_task_id);
        } else {
            _closeProgressSSE();
            archiveCurrentTaskId = null;
            archiveTaskBusy = false;
            _setProgressStale(false);
            _applyTaskLock();
            if (s.current_progress) {
                // 任务已结束但缓存还在：渲染最终进度，不重放日志
                _renderProgress(s.current_progress);
            } else {
                _renderIdleProgress();
            }
        }
    } catch (e) {
        console.error('加载 Archive 状态失败:', e);
        _showStatusError(e && e.message ? e.message : '网络异常');
        _scheduleStatusRetry();
    }
}

function _showStatusError(detail) {
    const box = document.getElementById('archive-status-error');
    const msgEl = document.getElementById('archive-status-error-msg');
    if (msgEl) msgEl.textContent = detail || '网络异常';
    if (box) box.classList.remove('d-none');

    // 同步当前任务卡的提示：读取失败 ≠ 任务失败
    const progressMsg = document.getElementById('archive-progress-message');
    if (archiveEventSource) {
        _setProgressStale(true);
        if (progressMsg) progressMsg.textContent = '暂时无法获取进度，正在重试连接…';
    } else if (!archiveLastStatus && progressMsg) {
        progressMsg.textContent = '暂时无法获取任务状态，正在重试…';
        _setProgressMessageVisible(true);
    }
}

function _setProgressMessageVisible(visible) {
    const row = document.getElementById('archive-progress-message-row');
    if (row) row.classList.toggle('d-none', !visible);
}

function _hideStatusError() {
    const box = document.getElementById('archive-status-error');
    if (box) box.classList.add('d-none');
    if (archiveStatusPollTimer) {
        clearTimeout(archiveStatusPollTimer);
        archiveStatusPollTimer = null;
    }
}

function _scheduleStatusRetry() {
    if (archiveStatusPollTimer) return;
    archiveStatusPollTimer = setTimeout(function () {
        archiveStatusPollTimer = null;
        loadArchiveStatus();
    }, 5000);
}

function _renderStatus(s) {
    const enabledEl = document.getElementById('archive-enabled');
    enabledEl.textContent = s.enabled ? '已启用' : '未启用';
    enabledEl.className = 'h4 mb-0 fw-bold stats-value ' + (s.enabled ? 'text-success' : 'text-muted');
    document.getElementById('archive-active').textContent = s.active || '-';
    document.getElementById('archive-db-size').textContent = _fmtSize(s.db_size_bytes);
    document.getElementById('archive-dump-date').textContent = s.dump_date || '-';

    const disabledHint = document.getElementById('archive-disabled-hint');
    if (disabledHint) disabledHint.classList.toggle('d-none', Boolean(s.enabled));

    document.getElementById('archive-last-import').textContent = _fmtIso(s.last_import_at);
    document.getElementById('archive-import-duration').textContent = _fmtDuration(s.last_import_duration_sec);
    document.getElementById('archive-next-run').textContent = _fmtIso(s.next_run_at);
    document.getElementById('archive-cron').textContent = s.update_cron || '-';

    // 各表行数：紧凑键值行（表名以中文展示，原始表名保留在 title）
    const TABLE_LABELS = {
        subject: '条目',
        episode: '剧集',
        subject_relation: '条目关联',
    };
    const rowsEl = document.getElementById('archive-row-counts');
    const totalEl = document.getElementById('archive-row-counts-total');
    const counts = s.row_counts || {};
    const keys = Object.keys(counts);
    if (keys.length === 0) {
        rowsEl.innerHTML = '<div class="archive-rows__empty small text-muted">暂无表行数数据，完成一次导入后这里会显示各表行数。</div>';
        if (totalEl) totalEl.textContent = '';
    } else {
        rowsEl.innerHTML = keys.map(function (k) {
            const n = Number(counts[k]);
            const value = isFinite(n) ? n.toLocaleString() : _escHtml(counts[k]);
            const label = TABLE_LABELS[k] || k;
            return (
                '<div class="archive-row" role="listitem">' +
                '<span class="archive-row__key" title="' + _escHtml(k) + '">' + _escHtml(label) + '</span>' +
                '<span class="archive-row__val">' + value + '</span>' +
                '</div>'
            );
        }).join('');
        if (totalEl) totalEl.textContent = '共 ' + keys.length + ' 张表';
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
}

// ---------------------------------------------------------------------------
// 任务互斥：运行期禁用触发/强制/上传，并显示原因
// ---------------------------------------------------------------------------

function _applyTaskLock() {
    const busy = Boolean(archiveTaskBusy);
    const locked = busy || archiveTriggerPending;
    const triggerBtn = document.getElementById('archiveTriggerBtn');
    const forceBtn = document.getElementById('archiveForceBtn');
    const uploadBtn = document.getElementById('archive-upload-btn');
    const input = document.getElementById('archive-upload-input');
    const note = document.getElementById('archive-mutex-note');

    if (triggerBtn) {
        triggerBtn.disabled = locked;
        triggerBtn.innerHTML = busy
            ? '<i class="bi bi-hourglass-split me-1" aria-hidden="true"></i>导入中…'
            : '<i class="bi bi-cloud-download me-1" aria-hidden="true"></i>手动触发更新';
        if (busy) triggerBtn.title = '导入任务进行中，完成后再试';
        else triggerBtn.removeAttribute('title');
    }
    if (forceBtn) {
        forceBtn.disabled = locked;
        if (busy) forceBtn.title = '导入任务进行中，完成后再试';
        else forceBtn.title = '忽略 dump_date 一致性检查强制更新';
    }
    if (uploadBtn) {
        uploadBtn.disabled = locked || archiveUploading;
        if (busy) uploadBtn.title = '导入任务进行中，完成后再试';
        else if (!archiveUploading) uploadBtn.removeAttribute('title');
    }
    if (input) input.disabled = locked || archiveUploading;
    if (note) note.classList.toggle('d-none', !busy);
}

// ---------------------------------------------------------------------------
// 进度渲染
// ---------------------------------------------------------------------------

function _renderIdleProgress() {
    _renderProgress({
        stage: 'idle',
        message: '当前没有进行中的导入任务。可手动触发更新，或上传本地 zip 导入。'
    });
}

function _renderProgress(p) {
    if (!p || typeof p !== 'object') return;
    const stage = p.stage || 'idle';
    const hasPercent = typeof p.percent === 'number' && isFinite(p.percent);
    const percent = hasPercent ? Math.max(0, Math.min(100, Math.round(p.percent))) : null;
    const percentEl = document.getElementById('archive-progress-percent');
    const bar = document.getElementById('archive-progress-bar');

    document.getElementById('archive-progress-stage').textContent = _stageLabel(stage);

    // 只有真实上报的百分比才显示数字；没有就隐藏，不把 0% 冒充进度
    if (hasPercent) {
        percentEl.textContent = percent + '%';
        percentEl.hidden = false;
        bar.style.width = percent + '%';
        bar.setAttribute('aria-valuenow', String(percent));
    } else if (!['idle', 'done', 'error', 'skipped'].includes(stage)) {
        percentEl.hidden = true;
        percentEl.textContent = '';
    } else {
        percentEl.hidden = true;
        percentEl.textContent = '';
        bar.style.width = '0%';
        bar.setAttribute('aria-valuenow', '0');
    }

    const message = p.message || _stageLabel(stage);
    document.getElementById('archive-progress-message').textContent = message;

    // 提示行只在进度读取异常（可重试）时显示；正常空闲/运行都隐藏上方提示行
    const stale = Boolean(bar.parentElement && bar.parentElement.classList.contains('is-stale'));
    _setProgressMessageVisible(stale);

    // 条纹动画只在推进时出现；结束/失败/空闲后摘掉，避免看着像永远在转
    const busy = !['idle', 'done', 'error', 'skipped'].includes(stage);
    // 日志行：空闲时一律隐藏；运行中显示；结束态仅在本次会话已产生日志时保留
    const logEl = document.getElementById('archive-progress-log');
    if (logEl) {
        if (stage === 'idle') {
            logEl.classList.add('d-none');
        } else if (busy) {
            logEl.classList.remove('d-none');
        } else {
            _syncProgressLogVisibility();
        }
    }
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
    bar.setAttribute('aria-valuetext', message);
}

function _setProgressStale(stale) {
    const bar = document.getElementById('archive-progress-bar');
    if (bar && bar.parentElement) {
        bar.parentElement.classList.toggle('is-stale', Boolean(stale));
    }
    const retryBtn = document.getElementById('archive-progress-retry');
    if (retryBtn) retryBtn.classList.toggle('d-none', !stale);
    _setProgressMessageVisible(Boolean(stale));
    if (!stale) {
        archiveRetryCount = 0;
        if (archiveProgressRetryTimer) {
            clearTimeout(archiveProgressRetryTimer);
            archiveProgressRetryTimer = null;
        }
    }
}

function _logHasContent() {
    const logEl = document.getElementById('archive-progress-log');
    if (!logEl) return false;
    if (logEl.children.length === 0) return false;
    // 模板占位「[等待任务]」不算有效日志
    if (logEl.children.length === 1 && logEl.children[0].textContent.includes('等待任务')) {
        return false;
    }
    return true;
}

function _syncProgressLogVisibility() {
    const logEl = document.getElementById('archive-progress-log');
    if (!logEl) return;
    logEl.classList.toggle('d-none', !_logHasContent());
}

function _clearProgressLog() {
    const logEl = document.getElementById('archive-progress-log');
    if (!logEl) return;
    logEl.innerHTML = '';
    logEl.classList.add('d-none');
}

function _appendProgressLog(msg, timestamp) {
    const logEl = document.getElementById('archive-progress-log');
    if (!logEl) return;
    // 首次清空"等待任务"提示
    if (logEl.children.length === 1 && logEl.children[0].textContent.includes('等待任务')) {
        logEl.innerHTML = '';
    }
    const time = new Date(_toMillis(timestamp)).toLocaleTimeString('zh-CN');
    const line = document.createElement('div');
    line.textContent = '[' + time + '] ' + msg;
    logEl.appendChild(line);
    logEl.classList.remove('d-none');
    logEl.scrollTop = logEl.scrollHeight;
}

function _renderHistoryLog(events) {
    const logEl = document.getElementById('archive-progress-log');
    if (!logEl) return;
    logEl.innerHTML = '';
    events.forEach(function (ev) {
        const time = new Date(_toMillis(ev.timestamp)).toLocaleTimeString('zh-CN');
        const line = document.createElement('div');
        line.textContent = '[' + time + '] ' + _stageLabel(ev.stage) + ' - ' + (ev.message || '');
        logEl.appendChild(line);
    });
    _syncProgressLogVisibility();
    logEl.scrollTop = logEl.scrollHeight;
}

// ---------------------------------------------------------------------------
// SSE 进度流
// ---------------------------------------------------------------------------

function _closeProgressSSE() {
    archiveSseClosedByUs = true;
    if (archiveProgressRetryTimer) {
        clearTimeout(archiveProgressRetryTimer);
        archiveProgressRetryTimer = null;
    }
    if (archiveEventSource) {
        archiveEventSource.close();
        archiveEventSource = null;
    }
}

function _scheduleProgressRetry(taskId) {
    archiveRetryCount += 1;
    if (archiveRetryCount > 6) {
        const msgEl = document.getElementById('archive-progress-message');
        if (msgEl) msgEl.textContent = '暂时无法获取进度，请检查网络后点击「重新读取进度」';
        return;
    }
    if (archiveProgressRetryTimer) clearTimeout(archiveProgressRetryTimer);
    const delay = Math.min(3000 * archiveRetryCount, 10000);
    archiveProgressRetryTimer = setTimeout(function () {
        archiveProgressRetryTimer = null;
        if (archiveTaskBusy && archiveCurrentTaskId === taskId && !archiveEventSource) {
            loadArchiveStatus();
        }
    }, delay);
}

function _connectProgressSSE(taskId) {
    _closeProgressSSE();
    archiveCurrentTaskId = taskId;
    archiveTaskBusy = true;
    archiveSseClosedByUs = false;
    archiveTerminalSeen = false;
    _setProgressStale(false);
    _applyTaskLock();

    const url = appUrl('/api/bangumi_archive/progress?task_id=') + encodeURIComponent(taskId);
    const es = new EventSource(url);
    archiveEventSource = es;

    es.onopen = function () {
        if (archiveEventSource !== es) return;
        archiveRetryCount = 0;
        _setProgressStale(false);
    };

    // 历史日志（刷新恢复）
    es.addEventListener('history', function (e) {
        if (archiveEventSource !== es) return;
        archiveRetryCount = 0;
        _setProgressStale(false);
        try {
            const data = JSON.parse(e.data);
            const events = Array.isArray(data.events) ? data.events : [];
            if (events.length === 0) return;
            _renderHistoryLog(events);
            // 逐步渲染进度条（动画重放，避免直接跳到最终值）
            let idx = 0;
            function _replayStep() {
                if (archiveEventSource !== es) return;
                if (idx >= events.length) return;
                const ev = events[idx];
                _renderProgress(ev);
                idx++;
                if (idx < events.length) {
                    setTimeout(_replayStep, 80);
                }
            }
            _replayStep();
        } catch (err) {
            console.error('解析 history 事件失败:', err);
            const msgEl = document.getElementById('archive-progress-message');
            if (msgEl) msgEl.textContent = '历史进度数据格式异常，已跳过历史日志，等待最新进度…';
        }
    });

    // 实时进度：渲染 + 日志 + 终态收尾
    es.addEventListener('progress', function (e) {
        if (archiveEventSource !== es) return;
        let p;
        try {
            p = JSON.parse(e.data);
        } catch (err) {
            console.error('解析 progress 事件失败:', err);
            const msgEl = document.getElementById('archive-progress-message');
            if (msgEl) msgEl.textContent = '进度数据格式异常，已忽略本次更新，等待下一条进度…';
            return;
        }
        if (!p || typeof p !== 'object') {
            const msgEl = document.getElementById('archive-progress-message');
            if (msgEl) msgEl.textContent = '进度数据格式异常，已忽略本次更新，等待下一条进度…';
            return;
        }
        archiveRetryCount = 0;
        _setProgressStale(false);
        _renderProgress(p);
        _appendProgressLog(_stageLabel(p.stage) + ' - ' + (p.message || ''));

        if (_isTerminalStage(p.stage)) {
            archiveTerminalSeen = true;
            archiveSseClosedByUs = true;
            setTimeout(function () {
                if (archiveEventSource === es) {
                    es.close();
                    archiveEventSource = null;
                }
                loadArchiveStatus();
            }, 500);
        }
    });

    // 读取中断：不判定任务失败，只标记「暂时无法获取进度」并重试
    es.onerror = function () {
        if (archiveEventSource !== es) return;
        if (archiveSseClosedByUs || archiveTerminalSeen) return;
        es.close();
        archiveEventSource = null;
        _setProgressStale(true);
        const msgEl = document.getElementById('archive-progress-message');
        if (msgEl) msgEl.textContent = '暂时无法获取进度，正在重新连接…';
        _scheduleProgressRetry(taskId);
    };
}

// ---------------------------------------------------------------------------
// 操作提示（内联，不只靠 Toast）
// ---------------------------------------------------------------------------

function _setActionStatus(message, tone) {
    const el = document.getElementById('archive-action-status');
    if (!el) return;
    if (!message) {
        el.textContent = '';
        el.className = 'small d-none archive-action-status';
        return;
    }
    el.className = 'small archive-action-status ' + (tone === 'muted' ? 'text-muted' : 'is-' + (tone || 'muted'));
    el.textContent = message;
}

function _setUploadStatus(message, tone) {
    const el = document.getElementById('archive-upload-status');
    if (!el) return;
    const toneClass = tone === 'success'
        ? 'text-success'
        : tone === 'error'
            ? 'text-danger'
            : tone === 'warning'
                ? 'text-warning'
                : 'text-muted';
    el.className = 'small archive-upload-status ' + toneClass;
    el.textContent = message || '';
}

// ---------------------------------------------------------------------------
// 手动触发 / 强制更新
// ---------------------------------------------------------------------------

async function triggerArchiveUpdate(force) {
    if (archiveTaskBusy) {
        _setActionStatus('导入任务进行中，完成前无法再次触发更新。', 'warning');
        showAlert('导入任务进行中，请等待完成后再试', 'warning');
        return;
    }
    if (archiveUploading) {
        _setActionStatus('文件正在上传，完成前无法触发更新。', 'warning');
        showAlert('文件正在上传，请稍候', 'warning');
        return;
    }
    if (archiveTriggerPending) return;

    _closeProgressSSE();
    archiveTriggerPending = true;
    _applyTaskLock();
    _clearProgressLog();
    _setProgressStale(false);
    _setUploadStatus('', 'muted');
    _setActionStatus(force ? '正在请求服务器执行强制更新…' : '正在请求服务器执行更新…', 'muted');
    _renderProgress({
        stage: 'starting',
        message: force
            ? '正在请求服务器启动强制更新任务（忽略 dump 日期检查）…'
            : '正在请求服务器启动更新任务…'
    });

    try {
        const path = '/api/bangumi_archive/trigger' + (force ? '?force=true' : '');
        const data = await apiFetch(path, { method: 'POST' });
        if (data.status === 'started' && data.task_id) {
            showAlert('更新任务已启动', 'success');
            _setActionStatus('更新任务已启动，进度见上方「当前任务」。', 'success');
            archiveTriggerPending = false;
            archiveTaskBusy = true;
            _applyTaskLock();
            _connectProgressSSE(data.task_id);
        } else if (data.status === 'error') {
            const detail = data.detail || '未知错误';
            showAlert('触发失败: ' + detail, 'danger');
            _setActionStatus('触发失败: ' + detail, 'error');
            archiveTriggerPending = false;
            _applyTaskLock();
            _renderIdleProgress();
        } else {
            showAlert('触发响应异常: ' + JSON.stringify(data), 'warning');
            _setActionStatus('触发响应异常，请刷新状态确认任务是否已启动。', 'warning');
            archiveTriggerPending = false;
            _applyTaskLock();
            loadArchiveStatus();
        }
    } catch (e) {
        console.error('触发更新失败:', e);
        const detail = e && e.message ? e.message : '网络异常';
        showAlert('触发失败: ' + detail, 'danger');
        _setActionStatus('触发失败: ' + detail, 'error');
        archiveTriggerPending = false;
        _applyTaskLock();
        _renderIdleProgress();
    }
}

// ---------------------------------------------------------------------------
// 本地 zip 上传（上传阶段与「服务端导入」分开提示；仅服务端上报百分比）
// ---------------------------------------------------------------------------

function _renderSelectedFile() {
    const input = document.getElementById('archive-upload-input');
    const meta = document.getElementById('archive-upload-file-meta');
    if (!input || !meta) return;
    const file = input.files && input.files[0];
    const pickerName = document.getElementById('archive-upload-file-name');
    if (pickerName) {
        pickerName.textContent = file ? file.name : '未选择任何文件';
        pickerName.title = file ? file.name : '';
        pickerName.classList.toggle('is-selected', Boolean(file));
    }
    meta.innerHTML = '';
    if (!file) {
        meta.classList.add('d-none');
        return;
    }
    const name = document.createElement('span');
    name.className = 'archive-upload-file__name';
    name.textContent = file.name;
    const size = document.createElement('span');
    size.className = 'archive-upload-file__size';
    size.textContent = _fmtFileSize(file.size);
    const hint = document.createElement('span');
    hint.className = 'archive-upload-file__size';
    hint.textContent = '已选择文件，点击右侧「上传并导入」开始上传到服务器。';
    meta.appendChild(name);
    meta.appendChild(size);
    meta.appendChild(hint);
    meta.classList.remove('d-none');
}

async function uploadLocalZip() {
    if (archiveTaskBusy || archiveTriggerPending) {
        _setUploadStatus('导入任务进行中，完成前无法上传文件。', 'error');
        showAlert('导入任务进行中，完成前无法上传文件', 'warning');
        return;
    }
    if (archiveUploading) return;

    const input = document.getElementById('archive-upload-input');
    const btn = document.getElementById('archive-upload-btn');
    if (!input.files || input.files.length === 0) {
        _setUploadStatus('请先选择一个 .zip 文件，再点击「上传并导入」。', 'error');
        showAlert('请选择 zip 文件', 'warning');
        return;
    }
    const file = input.files[0];
    if (!file.name.toLowerCase().endsWith('.zip')) {
        _setUploadStatus('仅支持 .zip 文件，请重新选择。', 'error');
        showAlert('仅支持 .zip 文件', 'warning');
        return;
    }
    if (file.size > 1024 * 1024 * 1024) {
        _setUploadStatus('文件超过 1GB 上限，请改用「手动触发更新」或下载后手动放置到数据目录。', 'error');
        showAlert('文件超过 1GB 限制', 'warning');
        return;
    }

    _closeProgressSSE();
    archiveUploading = true;
    _clearProgressLog();
    _setActionStatus('', 'muted');
    btn.disabled = true;
    btn.innerHTML = '<i class="bi bi-hourglass-split me-1" aria-hidden="true"></i>上传中…';
    _setUploadStatus(
        '正在上传「' + file.name + '」（' + _fmtFileSize(file.size) + '）到服务器，上传完成后由服务端解压导入…',
        'muted'
    );
    // 上传阶段由浏览器发起，没有可信进度百分比：只显示阶段与文字说明
    _renderProgress({
        stage: 'uploading',
        message: '正在上传「' + file.name + '」（' + _fmtFileSize(file.size) + '）…上传完成后由服务端解压导入。'
    });
    _applyTaskLock();

    try {
        const formData = new FormData();
        formData.append('file', file);
        const data = await apiFetch('/api/bangumi_archive/import_local', {
            method: 'POST',
            body: formData
        });
        if (data.status === 'started' && data.task_id) {
            showAlert('上传成功，开始导入: ' + (data.detail || ''), 'success');
            _setUploadStatus('已上传到服务器，服务端已开始导入，进度见上方「当前任务」。', 'success');
            _setActionStatus('本地 zip 已上传，服务端开始导入。', 'success');
            // 清空 input 以便下次上传
            input.value = '';
            _renderSelectedFile();
            archiveTaskBusy = true;
            _connectProgressSSE(data.task_id);
        } else if (data.status === 'error') {
            const detail = data.detail || '未知错误';
            showAlert('上传失败: ' + detail, 'danger');
            _setUploadStatus('上传失败: ' + detail, 'error');
            _setActionStatus('上传失败: ' + detail, 'error');
            _renderIdleProgress();
        } else {
            showAlert('上传响应异常: ' + JSON.stringify(data), 'warning');
            _setUploadStatus('上传响应异常，请刷新状态确认任务是否已启动。', 'warning');
            _renderIdleProgress();
            loadArchiveStatus();
        }
    } catch (e) {
        console.error('上传失败:', e);
        const detail = e && e.message ? e.message : '网络异常';
        showAlert('上传失败: ' + detail, 'danger');
        _setUploadStatus('上传失败: ' + detail, 'error');
        _setActionStatus('上传失败: ' + detail, 'error');
        _renderIdleProgress();
    } finally {
        archiveUploading = false;
        btn.innerHTML = '<i class="bi bi-upload me-1" aria-hidden="true"></i>上传并导入';
        _applyTaskLock();
    }
}

// ---------------------------------------------------------------------------
// 路径复制
// ---------------------------------------------------------------------------

async function _copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
        try {
            await navigator.clipboard.writeText(text);
            return true;
        } catch (e) {
            // 回退到 execCommand
        }
    }
    try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.top = '-1000px';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand('copy');
        document.body.removeChild(ta);
        return ok;
    } catch (e) {
        return false;
    }
}

async function _onCopyPath(event) {
    const btn = event.currentTarget;
    const target = document.getElementById(btn.getAttribute('data-copy-target'));
    const text = target ? (target.textContent || '').trim() : '';
    if (!text || text === '-') {
        _announce('没有可复制的路径');
        showAlert('没有可复制的路径', 'warning');
        return;
    }
    const ok = await _copyText(text);
    if (!ok) {
        _announce('复制失败，请手动选择路径文本复制');
        showAlert('复制失败，请手动选择路径复制', 'warning');
        return;
    }
    btn.classList.add('is-copied');
    btn.innerHTML = '<i class="bi bi-check-lg" aria-hidden="true"></i>';
    _announce('已复制路径');
    clearTimeout(btn._copiedTimer);
    btn._copiedTimer = setTimeout(function () {
        btn.classList.remove('is-copied');
        btn.innerHTML = '<i class="bi bi-clipboard" aria-hidden="true"></i>';
    }, 1500);
}

function _bindArchiveEvents() {
    const input = document.getElementById('archive-upload-input');
    if (input) input.addEventListener('change', _renderSelectedFile);
    document.querySelectorAll('.archive-copy-btn').forEach(function (btn) {
        btn.addEventListener('click', _onCopyPath);
    });
}

// 初始加载：从服务器状态恢复（含进行中任务的 SSE 重连与历史日志）
document.addEventListener('DOMContentLoaded', function () {
    _bindArchiveEvents();
    _renderSelectedFile();
    loadArchiveStatus();
});
