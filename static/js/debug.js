/**
 * /debug 调试工具页：番剧匹配 / 同步测试、飞牛与 FongMi 调试、Bangumi 网络诊断、
 * 代理 / 主机连通性测试。
 *
 * showAlert / copyToClipboard 来自 toast-ui.js；escapeHtml 来自 ui-utils.js。
 * 本页历史上自带 duration=3000 的 showAlert，调用处显式传入 3000 保持原有提示时长。
 */
// ===== 番剧测试（匹配 / 同步共用表单） =====
const BANGUMI_TEST_MATCH_BTN_HTML = '<i class="bi bi-search me-2"></i>匹配测试';
const BANGUMI_TEST_SYNC_BTN_HTML = '<i class="bi bi-play-circle me-2"></i>同步测试';

function getBangumiTestFormData() {
    const title = document.getElementById('bangumi-test-title').value.trim();
    const oriTitle = document.getElementById('bangumi-test-ori-title').value.trim();
    const mediaType = (document.getElementById('bangumi-test-media-type') || { value: 'episode' }).value || 'episode';
    const season = parseInt(document.getElementById('bangumi-test-season').value, 10) || 1;
    const episode = parseInt(document.getElementById('bangumi-test-episode').value, 10) || 1;
    const releaseDate = document.getElementById('bangumi-test-release-date').value;
    const user = document.getElementById('bangumi-test-user').value.trim() || 'test_user';

    return { title, oriTitle, mediaType, season, episode, releaseDate, user };
}

function setBangumiTestBusy(busy, activeBtn, busyLabel) {
    const matchBtn = document.getElementById('test-match-btn');
    const syncBtn = document.getElementById('test-sync-btn');
    const progressDiv = document.getElementById('bangumi-test-progress');
    const resultDiv = document.getElementById('bangumi-test-result');
    const statusSpan = document.getElementById('bangumi-test-status');

    matchBtn.disabled = busy;
    syncBtn.disabled = busy;

    if (busy) {
        activeBtn.innerHTML = `<span class="spinner-border spinner-border-sm me-2" role="status"></span>${busyLabel}`;
        progressDiv.style.display = 'block';
        resultDiv.style.display = 'none';
    } else {
        matchBtn.innerHTML = BANGUMI_TEST_MATCH_BTN_HTML;
        syncBtn.innerHTML = BANGUMI_TEST_SYNC_BTN_HTML;
        progressDiv.style.display = 'none';
    }

    return { progressDiv, resultDiv, statusSpan };
}

async function testMatch() {
    const btn = document.getElementById('test-match-btn');
    const { title, oriTitle, mediaType, season, episode, releaseDate, user } = getBangumiTestFormData();

    if (!title) {
        showAlert('请填写标题', 'warning', 3000);
        return;
    }

    const { resultDiv, statusSpan } = setBangumiTestBusy(true, btn, '匹配中...');

    try {
        statusSpan.textContent = `正在匹配: ${title} S${season.toString().padStart(2, '0')}E${episode.toString().padStart(2, '0')}`;

        const response = await apiFetch('/api/test-match', {
            method: 'POST',
            returnResponse: true,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                title: title,
                ori_title: oriTitle || null,
                season: season,
                episode: episode,
                release_date: releaseDate,
                user_name: user,
                media_type: mediaType
            })
        });

        const result = await response.json();
        resultDiv.style.display = 'block';

        if (response.ok && result.status === 'success') {
            resultDiv.innerHTML = renderMatchTraceResult(result.data, title, season, episode);
        } else {
            const detail = result.detail || result.message || '请求失败';
            resultDiv.innerHTML = `
                <div class="alert alert-danger mb-0">
                    <i class="bi bi-x-circle me-2"></i><strong>匹配测试失败</strong><br>
                    <span class="small">${detail}</span>
                </div>`;
        }
    } catch (error) {
        console.error('匹配测试失败:', error);
        resultDiv.style.display = 'block';
        resultDiv.innerHTML = `
            <div class="alert alert-danger mb-0">
                <i class="bi bi-x-circle me-2"></i><strong>网络错误</strong><br>
                <span class="small">${error.message || String(error)}</span>
            </div>`;
    } finally {
        setBangumiTestBusy(false, btn, '');
    }
}

function renderMatchTraceResult(data, title, season, episode) {
    const trace = data.trace || {};
    const subjectId = data.subject_id;
    const steps = trace.steps || [];
    const method = trace.final_match_method || (subjectId ? 'unknown' : 'failed');

    const methodBadge = {
        'custom_mapping': '<span class="badge bg-primary">自定义映射</span>',
        'bangumi_data': '<span class="badge bg-success">bangumi-data</span>',
        'api_search': '<span class="badge bg-info">API 搜索</span>',
        'failed': '<span class="badge bg-danger">未命中</span>',
        'unknown': '<span class="badge bg-secondary">未知</span>'
    }[method] || `<span class="badge bg-secondary">${method}</span>`;

    const isSuccess = !!subjectId;
    const alertClass = isSuccess ? 'success' : 'warning';
    const alertIcon = isSuccess ? 'check-circle' : 'exclamation-triangle';

    let html = `
        <div class="alert alert-${alertClass}">
            <div class="d-flex align-items-start">
                <i class="bi bi-${alertIcon}-fill text-${alertClass} me-3 mt-1"></i>
                <div class="flex-grow-1">
                    <div class="d-flex align-items-center justify-content-between flex-wrap mb-2">
                        <h6 class="mb-0 text-${alertClass} fw-bold">
                            ${isSuccess ? '匹配命中' : '未匹配到条目'}
                        </h6>
                        <span class="text-muted small">
                            <i class="bi bi-film me-1"></i>${escapeHtml(title)} S${season.toString().padStart(2, '0')}E${episode.toString().padStart(2, '0')}
                        </span>
                    </div>
                    <div class="mb-2">
                        <span class="text-muted me-2">最终匹配方式：</span>${methodBadge}
                        ${subjectId ? `
                            <a href="https://bgm.tv/subject/${subjectId}" target="_blank" class="badge bg-primary text-decoration-none ms-1">
                                <i class="bi bi-link-45deg me-1"></i>Bangumi ID: ${subjectId}
                            </a>
                        ` : ''}
                        ${data.failure_detail ? `<div class="small text-muted mt-1">${escapeHtml(data.failure_detail)}</div>` : ''}
                    </div>
        `;

    if (steps.length > 0) {
        html += '<hr class="my-2"><div class="fw-semibold mb-2"><i class="bi bi-list-ul me-1"></i>匹配过程</div>';

        steps.forEach((step, idx) => {
            const statusIcon = {
                'hit': '<i class="bi bi-check-circle-fill text-success"></i>',
                'miss': '<i class="bi bi-x-circle-fill text-danger"></i>',
                'skipped': '<i class="bi bi-skip-forward text-muted"></i>',
                'error': '<i class="bi bi-exclamation-triangle-fill text-danger"></i>'
            }[step.status] || '<i class="bi bi-question-circle text-muted"></i>';

            const stageName = {
                'custom_mapping': '自定义映射',
                'bangumi_data': 'bangumi-data 本地匹配',
                'api_search': 'Bangumi API 搜索'
            }[step.stage] || step.stage;

            html += `
                <div class="mb-2 ps-2 border-start border-2 ${step.status === 'hit' ? 'border-success' : step.status === 'error' ? 'border-danger' : 'border-light'}">
                    <div class="d-flex align-items-center mb-1">
                        ${statusIcon}
                        <strong class="ms-2 me-2 small">${idx + 1}. ${stageName}</strong>
                        <span class="badge bg-secondary">${step.status}</span>
                        <small class="text-muted ms-2">${step.elapsed_ms}ms</small>
                    </div>
                    ${step.reason ? `<small class="text-muted d-block mb-1">${escapeHtml(step.reason)}</small>` : ''}
                    ${step.subject_id ? `<small class="d-block mb-1"><strong>命中 ID：</strong><a href="https://bgm.tv/subject/${step.subject_id}" target="_blank">${step.subject_id}</a></small>` : ''}
            `;

            if (step.candidates && step.candidates.length > 0) {
                html += '<small class="d-block mb-1"><strong>候选列表：</strong></small><ul class="small mb-1">';
                step.candidates.forEach(cand => {
                    const scoreText = cand.score ? ` (${(cand.score * 100).toFixed(1)}%)` : '';
                    const platformText = cand.platform ? ` [${cand.platform}]` : '';
                    html += `<li><a href="https://bgm.tv/subject/${cand.subject_id}" target="_blank">${escapeHtml(cand.name_cn || cand.name || cand.subject_id)}</a>${platformText}${scoreText}</li>`;
                });
                html += '</ul>';
            }

            html += '</div>';
        });
    }

    html += '</div></div></div>';
    return html;
}

// 番剧同步测试
// 各 Bangumi 账号的标记结果（与同步记录详情同一数据结构）
function renderDebugAccountResults(results, fallbackMessage) {
    const list = Array.isArray(results) ? results : [];
    if (list.length === 0) {
        return fallbackMessage
            ? `<div class="small text-muted">${escapeHtml(fallbackMessage)}</div>`
            : '';
    }
    const items = list.map((r) => {
        const name = r.username || r.section || '未命名账号';
        const ok = r.status === 'success';
        const detail = r.message || (ok ? '已同步' : '同步失败');
        return `<li class="small ${ok ? 'text-muted' : 'text-danger'} mb-1">`
            + `<i class="bi bi-${ok ? 'check-circle' : 'x-circle'} me-1"></i>`
            + `${escapeHtml(name)} 账号${escapeHtml(detail)}</li>`;
    }).join('');
    return `<ul class="list-unstyled mb-0 mt-1">${items}</ul>`;
}

async function testSync() {
    const btn = document.getElementById('test-sync-btn');
    const { title, oriTitle, mediaType, season, episode, releaseDate, user } = getBangumiTestFormData();

    if (!title) {
        showAlert('请填写标题', 'warning', 3000);
        return;
    }

    const { resultDiv, statusSpan } = setBangumiTestBusy(true, btn, '同步中...');

    try {
        statusSpan.textContent = `正在同步: ${title} S${season.toString().padStart(2, '0')}E${episode.toString().padStart(2, '0')}`;

        const startTime = Date.now();
        const response = await apiFetch('/api/test-sync?async_mode=false', {
            method: 'POST',
            returnResponse: true,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                title: title,
                ori_title: oriTitle || null,
                season: season,
                episode: episode,
                release_date: releaseDate,
                user_name: user,
                media_type: mediaType
            })
        });

        const result = await response.json();
        if (!response.ok) {
            result.message = result.detail || result.message || '请求失败';
            result.status = 'error';
        }
        const actualTime = ((Date.now() - startTime) / 1000).toFixed(2);

        resultDiv.style.display = 'block';

        const isSuccess = result.status === 'success';
        const isSkipped = isSuccess && result.message && (
            result.message.includes('不再重复标记') ||
            result.message.includes('无需变更')
        );

        if (isSuccess) {
            const isActualSync = !isSkipped;
            const statusText = isActualSync ? '同步成功' : '连接测试成功';
            const alertClass = isActualSync ? 'success' : 'info';
            const statusIcon = isActualSync ? 'check-circle-fill' : 'info-circle-fill';

            resultDiv.innerHTML = `
                <div class="alert alert-${alertClass} mb-0">
                    <div class="d-flex align-items-start">
                        <i class="bi bi-${statusIcon} text-${alertClass} me-3 mt-1"></i>
                        <div class="flex-grow-1">
                            <div class="d-flex align-items-center justify-content-between flex-wrap mb-2">
                                <h6 class="mb-0 text-${alertClass} fw-bold">${statusText}</h6>
                                <span class="text-muted small">
                                    <i class="bi bi-stopwatch me-1"></i>${result.elapsed_time || actualTime + '秒'}
                                </span>
                            </div>
                            <div class="mb-2">
                                <span class="text-muted me-2">
                                    <i class="bi bi-film me-1"></i>${escapeHtml(result.data?.bgm_title || result.test_info?.title || title)}
                                </span>
                                <span class="badge rounded-pill bg-secondary me-1">${result.test_info?.media_type === 'movie' ? '电影' : '剧集'}</span>
                                <span class="badge rounded-pill bg-secondary me-1">${result.test_info?.episode || 'S' + season.toString().padStart(2, '0') + 'E' + episode.toString().padStart(2, '0')}</span>
                                ${result.data && result.data.subject_id ? `
                                    <a href="https://bgm.tv/subject/${result.data.subject_id}" target="_blank" class="badge rounded-pill bg-primary text-decoration-none ms-1">
                                        <i class="bi bi-link-45deg me-1"></i>Bangumi ID: ${result.data.subject_id}
                                    </a>
                                ` : ''}
                                ${result.data && result.data.episode_id ? `
                                    <a href="https://bgm.tv/ep/${result.data.episode_id}" target="_blank" class="badge rounded-pill bg-info text-decoration-none ms-1">
                                        <i class="bi bi-link-45deg me-1"></i>EP ID: ${result.data.episode_id}
                                    </a>
                                ` : ''}
                            </div>
                            ${renderDebugAccountResults(result.data?.account_results, result.message)}
                            ${(!isActualSync && result.message) ? '<div class="small text-info mt-1"><i class="bi bi-info-circle me-1"></i>连接和认证正常，同步系统工作正常。</div>' : ''}
                        </div>
                    </div>
                </div>`;
        } else {
            resultDiv.innerHTML = `
                <div class="alert alert-danger mb-0">
                    <i class="bi bi-x-circle me-2"></i><strong>同步测试失败</strong><br>
                    <span class="small">${escapeHtml(result.message || '请求失败')}</span>
                </div>`;
        }
    } catch (error) {
        console.error('测试同步失败:', error);
        resultDiv.style.display = 'block';
        resultDiv.innerHTML = `
            <div class="alert alert-danger mb-0">
                <i class="bi bi-x-circle me-2"></i><strong>网络错误</strong><br>
                <span class="small">${escapeHtml(error.message || String(error))}</span>
            </div>`;
    } finally {
        setBangumiTestBusy(false, btn, '');
    }
}

// 飞牛：手动触发一次同步（与 POST /api/feiniu/sync/manual 一致）
async function triggerFeiniuManualSync() {
    const btn = document.getElementById('feiniu-manual-sync-btn');
    const out = document.getElementById('feiniu-sync-test-result');
    const user = document.getElementById('feiniu-debug-user').value.trim();
    let url = '/api/feiniu/sync/manual';
    if (user) {
        url += '?user=' + encodeURIComponent(user);
    }
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status"></span>同步中...';
    out.style.display = 'block';
    out.innerHTML = '<div class="alert alert-info mb-0"><i class="bi bi-hourglass-split me-2"></i>正在执行飞牛扫描与同步，请稍候…</div>';
    try {
        const response = await apiFetch(url, {
            method: 'POST',
            returnResponse: true,
            headers: { 'Accept': 'application/json' }
        });
        let data = {};
        try {
            data = await response.json();
        } catch (_) {
            data = {};
        }
        if (!response.ok) {
            const detail = data.detail != null
                ? (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail))
                : (data.message || '请求失败');
            out.innerHTML = `
                <div class="alert alert-danger mb-0">
                    <i class="bi bi-x-circle me-2"></i><strong>无法执行</strong>（HTTP ${response.status}）<br>
                    <span class="small">${detail}</span>
                </div>`;
            return;
        }
        const d = data.data || {};
        const counts = `已提交 ${d.synced_count ?? 0}，跳过 ${d.skipped_count ?? 0}，失败 ${d.error_count ?? 0}`;
        const ok = data.status === 'success';
        out.innerHTML = `
            <div class="alert alert-${ok ? 'success' : 'warning'} mb-0">
                <i class="bi bi-${ok ? 'check-circle' : 'exclamation-triangle'} me-2"></i>
                <strong>${ok ? '执行完成' : '执行结束（含失败项）'}</strong><br>
                <span class="small">${data.message || ''}</span><br>
                <span class="small text-muted">${counts}</span>
            </div>`;
    } catch (error) {
        console.error('飞牛手动同步请求失败:', error);
        out.innerHTML = `
            <div class="alert alert-danger mb-0">
                <i class="bi bi-x-circle me-2"></i><strong>网络错误</strong><br>
                <span class="small">${error.message || String(error)}</span>
            </div>`;
    } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-arrow-repeat me-1"></i>立即触发飞牛同步';
    }
}

// fongmi：搜寻设备并拉取当前 /media 状态（调试用，不过滤完成）
async function triggerFongmiDebugScan() {
    const btn = document.getElementById('fongmi-debug-scan-btn');
    const out = document.getElementById('fongmi-scan-result');
    const url = '/api/fongmi/debug/scan';
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status"></span>搜寻中...';
    out.style.display = 'block';
    out.innerHTML = '<div class="alert alert-info mb-0"><i class="bi bi-hourglass-split me-2"></i>正在搜寻设备并拉取状态，请稍候…</div>';
    try {
        const response = await apiFetch(url, {
            method: 'POST',
            returnResponse: true,
            headers: { 'Accept': 'application/json' }
        });
        let data = {};
        try {
            data = await response.json();
        } catch (_) {
            data = {};
        }
        if (!response.ok) {
            const detail = data.detail != null
                ? (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail))
                : (data.message || '请求失败');
            out.innerHTML = `
                <div class="alert alert-danger mb-0">
                    <i class="bi bi-x-circle me-2"></i><strong>无法执行</strong>（HTTP ${response.status}）<br>
                    <span class="small">${detail}</span>
                </div>`;
            return;
        }
        const d = data.data || {};
        const devices = d.devices || [];
        const foundCount = d.discovered_devices ?? 0;
        if (foundCount === 0) {
            out.innerHTML = `
                <div class="alert alert-warning mb-0">
                    <i class="bi bi-exclamation-triangle me-2"></i><strong>未发现设备</strong><br>
                    <span class="small">请检查配置中的设备 IP 或自动扫描网段是否正确，以及 fongmi APP 是否正在运行。</span>
                </div>`;
            return;
        }
        let rows = '';
        devices.forEach(function (dev, idx) {
            const m = dev.media;
            if (!m) {
                rows += `
                    <tr>
                        <td>${dev.device_name || dev.device_ip}</td>
                        <td>${dev.device_ip}:${dev.device_port}</td>
                        <td colspan="7" class="text-muted text-center">无播放信息</td>
                    </tr>`;
                return;
            }
            const progress = m.percent != null ? m.percent.toFixed(1) + '%' : '-';
            const title = m.title || '<span class="text-muted">无</span>';
            const safeIp = dev.device_ip.replace(/'/g, "\\'");
            const safeName = (dev.device_name || dev.device_ip || '').replace(/'/g, "\\'");
            rows += `
                <tr id="fongmi-row-${idx}">
                    <td>${dev.device_name || dev.device_ip}</td>
                    <td><small>${dev.device_ip}:${dev.device_port}</small></td>
                    <td>${title}</td>
                    <td class="text-center">S${m.parsed_season}E${m.parsed_episode}</td>
                    <td><small class="text-break">${m.url || ''}</small></td>
                    <td><small class="text-break">${m.artist || ''}</small></td>
                    <td class="text-center">${progress}</td>
                    <td class="text-center">${m.state ?? '-'}</td>
                    <td class="text-center">
                        <button class="btn btn-sm btn-outline-primary" onclick="fongmiDebugSync(${idx}, '${safeIp}', ${dev.device_port}, '${safeName}')">
                            <i class="bi bi-cloud-arrow-up me-1"></i>同步
                        </button>
                    </td>
                </tr>
                <tr id="fongmi-result-${idx}" style="display:none;">
                    <td colspan="9" class="bg-body-tertiary p-2"></td>
                </tr>`;
        });
        out.innerHTML = `
            <div class="alert alert-success mb-2">
                <i class="bi bi-check-circle me-2"></i>
                <strong>发现 ${foundCount} 台设备</strong>
            </div>
            <div class="table-responsive">
                <table class="table table-sm table-bordered align-middle mb-0">
                    <thead>
                        <tr>
                            <th>设备名</th>
                            <th>地址</th>
                            <th>标题</th>
                            <th class="text-center">解析集号</th>
                            <th>URL</th>
                            <th>Artist</th>
                            <th class="text-center">进度</th>
                            <th class="text-center">state</th>
                            <th class="text-center">操作</th>
                        </tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>`;
    } catch (error) {
        console.error('fongmi 调试扫描请求失败:', error);
        out.innerHTML = `
            <div class="alert alert-danger mb-0">
                <i class="bi bi-x-circle me-2"></i><strong>网络错误</strong><br>
                <span class="small">${error.message || String(error)}</span>
            </div>`;
    } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-search me-1"></i>搜寻设备并拉取状态';
    }
}

// fongmi：对指定设备执行单次 Bangumi 同步并展示前后对比
async function fongmiDebugSync(idx, deviceIp, devicePort, deviceName) {
    const btn = document.querySelector(`#fongmi-row-${idx} button`);
    const resultRow = document.getElementById(`fongmi-result-${idx}`);
    if (!btn || !resultRow) return;

    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>同步中';
    resultRow.style.display = 'table-row';
    resultRow.querySelector('td').innerHTML =
        '<div class="alert alert-info mb-0"><i class="bi bi-hourglass-split me-2"></i>正在拉取 /media 并同步到 Bangumi，请稍候…</div>';

    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 35000);
    try {
        const response = await apiFetch('/api/fongmi/debug/sync', {
            method: 'POST',
            returnResponse: true,
            headers: { 'Accept': 'application/json', 'Content-Type': 'application/json' },
            body: JSON.stringify({
                device_ip: deviceIp,
                device_port: devicePort,
                device_name: deviceName
            }),
            signal: controller.signal
        });
        let data = {};
        try { data = await response.json(); } catch (_) { data = {}; }
        if (!response.ok) {
            const detail = data.detail != null
                ? (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail))
                : (data.message || '请求失败');
            resultRow.querySelector('td').innerHTML =
                `<div class="alert alert-danger mb-0"><i class="bi bi-x-circle me-2"></i><strong>同步失败</strong>（HTTP ${response.status}）<br><span class="small">${detail}</span></div>`;
            return;
        }
        const d = data.data || {};
        const before = d.before || {};
        const after = d.after || {};
        const afterData = after.data || {};
        const status = after.status || 'unknown';
        const statusColor = status === 'success' ? 'success'
            : status === 'ignored' ? 'secondary'
            : 'danger';
        const statusIcon = status === 'success' ? 'check-circle'
            : status === 'ignored' ? 'dash-circle'
            : 'x-circle';

        // before
        const beforeHtml = `
            <div class="small">
                <div><span class="text-muted">设备：</span>${before.device_name || ''} (${before.device_ip || ''})</div>
                <div><span class="text-muted">标题：</span>${before.title || '-'}</div>
                <div><span class="text-muted">解析：</span>S${before.season ?? '?'}E${before.episode ?? '?'}</div>
                <div><span class="text-muted">URL：</span><span class="text-break">${before.url || '-'}</span></div>
                <div><span class="text-muted">Artist：</span><span class="text-break">${before.artist || '-'}</span></div>
            </div>`;

        // after
        let afterHtml = '';
        if (status === 'success' && afterData.subject_id) {
            const bgmTitle = afterData.bgm_title || before.title || '';
            const subjectUrl = `https://bgm.tv/subject/${afterData.subject_id}`;
            const epUrl = afterData.episode_id ? `https://bgm.tv/ep/${afterData.episode_id}` : '';
            afterHtml = `
                <div class="small">
                    <div><span class="text-muted">Bangumi 标题：</span>${bgmTitle}</div>
                    <div><span class="text-muted">条目：</span><a href="${subjectUrl}" target="_blank">${subjectUrl}</a></div>
                    ${epUrl ? `<div><span class="text-muted">章节：</span><a href="${epUrl}" target="_blank">${epUrl}</a></div>` : ''}
                    <div><span class="text-muted">结果：</span>${after.message || ''}</div>
                </div>`;
        } else {
            afterHtml = `
                <div class="small">
                    <div><span class="text-muted">结果：</span><span class="text-${statusColor}">${after.message || '-'}</span></div>
                </div>`;
        }

        resultRow.querySelector('td').innerHTML = `
            <div class="d-flex gap-3 flex-wrap">
                <div class="flex-grow-1">
                    <div class="fw-bold mb-1 text-muted"><i class="bi bi-arrow-bar-right me-1"></i>FongMi 解析（同步前）</div>
                    ${beforeHtml}
                </div>
                <div class="flex-grow-1">
                    <div class="fw-bold mb-1 text-muted"><i class="bi bi-arrow-bar-left me-1"></i>Bangumi 匹配（同步后）
                        <span class="badge bg-${statusColor} ms-1"><i class="bi bi-${statusIcon} me-1"></i>${status}</span>
                    </div>
                    ${afterHtml}
                </div>
            </div>`;
    } catch (error) {
        const isTimeout = error.name === 'AbortError';
        resultRow.querySelector('td').innerHTML =
            `<div class="alert alert-danger mb-0"><i class="bi bi-x-circle me-2"></i><strong>${isTimeout ? '请求超时' : '网络错误'}</strong><br><span class="small">${isTimeout ? '同步超过 35 秒未完成。' : (error.message || String(error))}</span></div>`;
    } finally {
        clearTimeout(timeoutId);
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-cloud-arrow-up me-1"></i>同步';
    }
}

// Bangumi网络诊断
async function diagnoseBangumiNetwork() {
    const button = document.getElementById('diagnose-bangumi-btn');
    const resultDiv = document.getElementById('bangumi-diagnosis-result');
    const urlInput = document.getElementById('bangumi-url');
    
    // 显示加载状态
    button.disabled = true;
    button.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status"></span>诊断中...';
    
    resultDiv.style.display = 'block';
    resultDiv.innerHTML = `
        <div class="alert alert-info">
            <div class="d-flex align-items-center">
                <div class="spinner-border spinner-border-sm me-3" role="status">
                    <span class="visually-hidden">诊断中...</span>
                </div>
                <div>
                    <h6 class="mb-1">正在诊断网络连接</h6>
                    <small class="text-muted">检测DNS解析和TCP连接...</small>
                </div>
            </div>
        </div>
    `;
    
    try {
        const result = await apiFetch('/api/network/diagnose', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ url: urlInput.value })
        });

        if (result.status === 'success') {
            displayBangumiDiagnosisResult(result.data);
        } else {
            showBangumiDiagnosisError(result.message);
        }
        
    } catch (error) {
        console.error('Bangumi网络诊断失败:', error);
        showBangumiDiagnosisError('网络错误，无法进行诊断');
    } finally {
        // 恢复按钮状态
        button.disabled = false;
        button.innerHTML = '<i class="bi bi-search me-1"></i>开始诊断';
    }
}

// 显示Bangumi诊断结果
function displayBangumiDiagnosisResult(data) {
    const resultDiv = document.getElementById('bangumi-diagnosis-result');
    
    let html = `
        <div class="alert alert-light border">
            <h6 class="mb-3">
                <i class="bi bi-list-check me-2 text-info"></i>
                网络诊断结果 - ${data.hostname}:${data.port}
            </h6>
            
            <!-- 环境信息 -->
            ${data.environment ? `
            <div class="mb-3">
                <h6 class="mb-2">
                    <i class="bi bi-pc-display me-2 text-info"></i>
                    运行环境
                </h6>
                <div class="ms-4">
                    <span class="badge ${data.environment.is_docker ? 'bg-primary' : 'bg-secondary'} me-2">
                        ${data.environment.is_docker ? 
                            `Docker容器 (${data.environment.network_mode}模式)` : 
                            '本机环境'
                        }
                    </span>
                    ${data.environment.is_docker ? 
                        '<small class="text-muted d-block mt-1">Docker环境下DNS解析可能经过容器网络转发</small>' : 
                        ''
                    }
                </div>
            </div>
            ` : ''}
            
            <!-- 代理配置信息 -->
            ${data.proxy_config ? `
            <div class="mb-3">
                <h6 class="mb-2">
                    <i class="bi bi-shield-check me-2 text-success"></i>
                    代理配置
                </h6>
                <div class="ms-4">
                    <code class="text-success">${data.proxy_config}</code>
                    ${data.proxy_config === '未配置代理' ? 
                        '<small class="text-muted d-block mt-1">将使用直接连接进行测试</small>' : 
                        '<small class="text-success d-block mt-1">HTTP连接测试将使用此代理</small>'
                    }
                    ${data.bgm_api_proxy ? `
                    <div class="mt-2 pt-2 border-top border-light">
                        <code class="text-info">已配置反代</code>
                        <small class="text-info d-block mt-1">将使用反代连接进行测试</small>
                    </div>
                    ` : ''}
                </div>
            </div>
            ` : ''}
            
            <!-- 系统DNS信息 -->
            <div class="mb-3">
                <h6 class="mb-2">
                    <i class="bi bi-hdd-network me-2 text-secondary"></i>
                    DNS配置
                </h6>
                <div class="ms-4">
                    ${data.dns_servers && data.dns_servers.length > 0 ? 
                        data.dns_servers.map(dns => {
                            // 特殊处理Docker相关的DNS信息
                            if (dns.includes('Docker') || dns.includes('容器') || dns.includes('127.0.0.11')) {
                                return `<div class="mb-1"><code class="text-primary">${dns}</code></div>`;
                            } else if (dns.includes('注意:')) {
                                return `<div class="mb-1"><small class="text-warning"><i class="bi bi-exclamation-triangle me-1"></i>${dns}</small></div>`;
                            } else {
                                return `<code class="me-2 mb-1 d-inline-block">${dns}</code>`;
                            }
                        }).join('') :
                        '<small class="text-muted">无法获取DNS服务器信息</small>'
                    }
                    <div class="mt-2">
                        <small class="text-muted">
                            <i class="bi bi-info-circle me-1"></i>
                            常用DNS服务器：
                            <code class="ms-1">8.8.8.8</code>
                            <code class="ms-1">114.114.114.114</code>
                            <code class="ms-1">1.1.1.1</code>
                        </small>
                    </div>
                </div>
            </div>
    `;
    
    data.diagnosis.forEach(test => {
        const statusIcon = test.status === 'success' ? 'bi-check-circle-fill text-success' : 
                          test.status === 'failed' ? 'bi-x-circle-fill text-danger' : 
                          'bi-exclamation-triangle-fill text-warning';
        
        html += `
            <div class="mb-3">
                <h6 class="mb-2">
                    <i class="bi ${statusIcon} me-2"></i>
                    ${test.test}
                </h6>
                <p class="mb-2 ms-4">${test.message}</p>
        `;
        
        if (test.suggestions) {
            html += `
                <div class="ms-4">
                    <small class="text-muted fw-semibold">💡 建议解决方案:</small>
                    <ul class="small text-muted mt-1 mb-0">
            `;
            test.suggestions.forEach(suggestion => {
                html += `<li>${suggestion}</li>`;
            });
            html += `</ul></div>`;
        }
        
        if (test.ips) {
            html += `
                <div class="ms-4">
                    <small class="text-muted">解析到的IP地址: <code>${test.ips.join(', ')}</code></small>
                </div>
            `;
        }
        
        // 显示代理和SSL信息
        if (test.proxy_used !== undefined) {
            html += `
                <div class="ms-4">
                    <small class="text-muted">
                        代理: <code>${test.proxy_used}</code>
                        ${test.ssl_verify !== undefined ? ` | SSL验证: <code>${test.ssl_verify ? '启用' : '禁用'}</code>` : ''}
                    </small>
                </div>
            `;
        }
        
        html += `</div>`;
    });
    
    // 添加总结性建议
    const dnsSuccess = data.diagnosis.some(t => t.test === 'DNS解析' && t.status === 'success');
    const tcpSuccess = data.diagnosis.some(t => (t.test === 'TCP连接' || t.test === 'TCP直连') && t.status === 'success');
    const httpSuccess = data.diagnosis.some(t => t.test === 'HTTP连接' && t.status === 'success');
    const isDockerEnv = data.environment && data.environment.is_docker;
    
    if (dnsSuccess && (tcpSuccess || httpSuccess)) {
        let statusDetails = [];
        if (tcpSuccess) statusDetails.push('TCP连接成功');
        if (httpSuccess) statusDetails.push('HTTP连接成功');
        
        html += `
            <div class="alert alert-success mb-0">
                <i class="bi bi-check-circle me-2"></i>
                <strong>网络连接正常！</strong> DNS解析和${statusDetails.join('、')}，Bangumi API可以正常访问。
                ${isDockerEnv ? '<br><small>Docker环境下网络正常，容器可以正常访问外部网络。</small>' : ''}
            </div>
        `;
    } else if (!dnsSuccess) {
        let suggestions = [];
        if (isDockerEnv) {
            suggestions = [
                "检查Docker容器的DNS配置",
                "尝试重启Docker容器",
                "检查Docker宿主机的DNS设置",
                "在docker run时使用 --dns=8.8.8.8 参数",
                "检查Docker网络模式是否正确"
            ];
        } else {
            suggestions = [
                "检查网络连接是否正常",
                "尝试更换DNS服务器 (8.8.8.8或114.114.114.114)",
                "检查是否需要配置代理"
            ];
        }
        
        html += `
            <div class="alert alert-danger mb-0">
                <i class="bi bi-exclamation-triangle me-2"></i>
                <strong>DNS解析失败</strong> - 这是导致连接问题的主要原因。
                <div class="mt-2">
                    <strong>${isDockerEnv ? 'Docker环境' : ''}解决建议：</strong>
                    <ul class="mb-0 mt-1">
                        ${suggestions.map(s => `<li>${s}</li>`).join('')}
                    </ul>
                </div>
            </div>
        `;
    } else if (dnsSuccess && !tcpSuccess && !httpSuccess) {
        html += `
            <div class="alert alert-warning mb-0">
                <i class="bi bi-shield-x me-2"></i>
                <strong>连接被阻止</strong> - DNS解析正常但无法建立TCP或HTTP连接，可能被防火墙或网络策略阻止。
                ${isDockerEnv ? '<br><small>Docker环境下请检查端口映射和网络策略。</small>' : ''}
            </div>
        `;
    } else if (dnsSuccess && !tcpSuccess && httpSuccess) {
        html += `
            <div class="alert alert-info mb-0">
                <i class="bi bi-info-circle me-2"></i>
                <strong>部分连接成功</strong> - TCP直连失败但HTTP连接成功，可能需要通过代理访问。
                ${isDockerEnv ? '<br><small>Docker环境下建议检查网络配置。</small>' : ''}
            </div>
        `;
    }
    
    html += `</div>`;
    resultDiv.innerHTML = html;
}

// 显示Bangumi诊断错误
function showBangumiDiagnosisError(message) {
    const resultDiv = document.getElementById('bangumi-diagnosis-result');
    resultDiv.innerHTML = `
        <div class="alert alert-danger">
            <h6 class="alert-heading">
                <i class="bi bi-exclamation-triangle me-2"></i>
                诊断失败
            </h6>
            <p class="mb-0">${message}</p>
        </div>
    `;
}

// 自动填充主机地址
function autoFillHostAddress() {
    const hostInput = document.getElementById('test-host');
    const portInput = document.getElementById('test-port');
    const currentPort = portInput.value || '7890';
    
    // 基于当前页面URL推测合适的主机地址
    const currentHost = window.location.hostname;
    
    let suggestedHost = '';
    
    if (currentHost === 'localhost' || currentHost === '127.0.0.1') {
        // 本地环境，建议测试网关
        suggestedHost = '192.168.1.1';
    } else if (currentHost.startsWith('192.168.')) {
        // 局域网环境，建议测试网关或其他常见IP
        const parts = currentHost.split('.');
        if (parts.length === 4) {
            // 使用相同网段的网关
            suggestedHost = `${parts[0]}.${parts[1]}.${parts[2]}.1`;
        } else {
            suggestedHost = '192.168.1.1';
        }
    } else {
        // 其他环境，使用常见的局域网地址
        suggestedHost = '192.168.1.1';
    }
    
    hostInput.value = suggestedHost;
    
    // 显示提示信息
    showAlert(`已自动填入 ${suggestedHost}:${currentPort}，这是基于当前网络环境的推测`, 'info', 3000);
}

// 主机连通性测试
async function testHostConnectivity() {
    const button = document.getElementById('test-host-btn');
    const resultDiv = document.getElementById('host-test-result');
    const host = document.getElementById('test-host').value.trim();
    const port = parseInt(document.getElementById('test-port').value);
    const timeout = parseInt(document.getElementById('test-timeout').value);
    
    if (!host) {
        showAlert('请输入主机地址', 'warning', 3000);
        return;
    }
    
    // 显示加载状态
    button.disabled = true;
    button.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status"></span>测试中...';
    
    resultDiv.style.display = 'block';
    resultDiv.innerHTML = `
        <div class="alert alert-info">
            <div class="d-flex align-items-center">
                <div class="spinner-border spinner-border-sm me-3" role="status">
                    <span class="visually-hidden">测试中...</span>
                </div>
                <div>
                    <h6 class="mb-1">正在测试连接</h6>
                    <small class="text-muted">检测到 ${host}:${port} 的连通性...</small>
                </div>
            </div>
        </div>
    `;
    
    try {
        const result = await apiFetch('/api/proxy/test-host', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ host, port, timeout })
        });

        if (result.status === 'success') {
            displayHostTestResult(result.data);
        } else {
            showHostTestError(result.message);
        }
        
    } catch (error) {
        console.error('主机连通性测试失败:', error);
        showHostTestError('网络错误，无法进行测试');
    } finally {
        // 恢复按钮状态
        button.disabled = false;
        button.innerHTML = '<i class="bi bi-play-circle me-1"></i>测试连接';
    }
}

// 显示主机测试结果
function displayHostTestResult(data) {
    const resultDiv = document.getElementById('host-test-result');
    
    let html = `
        <div class="alert alert-light border">
            <h6 class="mb-3">
                <i class="bi bi-hdd-network me-2 text-info"></i>
                连通性测试结果 - ${data.host}:${data.port}
            </h6>
    `;
    
    // TCP连接测试结果
    const tcpSuccess = data.tcp_reachable;
    const tcpIcon = tcpSuccess ? 'bi-check-circle-fill text-success' : 'bi-x-circle-fill text-danger';
    
    html += `
        <div class="mb-3">
            <h6 class="mb-2">
                <i class="bi ${tcpIcon} me-2"></i>
                TCP连接测试
            </h6>
            <p class="mb-2 ms-4">${tcpSuccess ? 'TCP连接成功' : 'TCP连接失败'}</p>
            <div class="ms-4">
                <small class="text-muted">耗时: ${data.tcp_time}ms</small>
            </div>
        </div>
    `;
    
    // Ping测试结果
    if (data.ping_reachable !== null) {
        const pingSuccess = data.ping_reachable;
        const pingIcon = pingSuccess ? 'bi-check-circle-fill text-success' : 'bi-x-circle-fill text-danger';
        
        html += `
            <div class="mb-3">
                <h6 class="mb-2">
                    <i class="bi ${pingIcon} me-2"></i>
                    Ping测试
                </h6>
                <p class="mb-2 ms-4">${pingSuccess ? 'Ping成功' : 'Ping失败或无权限'}</p>
                ${data.ping_time ? `
                    <div class="ms-4">
                        <small class="text-muted">平均延迟: ${data.ping_time}ms</small>
                    </div>
                ` : ''}
            </div>
        `;
    }
    
    // 详细信息
    if (data.details) {
        html += `
            <div class="mb-3">
                <h6 class="mb-2">
                    <i class="bi bi-info-circle me-2 text-info"></i>
                    详细信息
                </h6>
                <div class="ms-4">
                    <small class="text-muted">${data.details}</small>
                </div>
            </div>
        `;
    }
    
    // 总结性建议
    if (tcpSuccess) {
        html += `
            <div class="alert alert-success mb-0">
                <i class="bi bi-check-circle me-2"></i>
                <strong>连接成功！</strong> 目标主机和端口可以正常访问。
            </div>
        `;
    } else {
        html += `
            <div class="alert alert-danger mb-0">
                <i class="bi bi-exclamation-triangle me-2"></i>
                <strong>连接失败</strong> - 无法连接到目标主机，请检查主机地址、端口号和网络配置。
            </div>
        `;
    }
    
    html += `</div>`;
    resultDiv.innerHTML = html;
}

// 显示主机测试错误
function showHostTestError(message) {
    const resultDiv = document.getElementById('host-test-result');
    resultDiv.innerHTML = `
        <div class="alert alert-danger">
            <h6 class="alert-heading">
                <i class="bi bi-exclamation-triangle me-2"></i>
                测试异常
            </h6>
            <p class="mb-0">${message}</p>
        </div>
    `;
}


// 测试代理连通性
async function testProxy(address, event) {
    event.stopPropagation(); // 阻止冒泡
    
    const button = event.target.closest('button');
    const originalText = button.innerHTML;
    
    button.disabled = true;
    button.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status"></span>测试中';
    
    try {
        const result = await apiFetch('/api/proxy/test', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ proxy_url: address })
        });

        if (result.status === 'success') {
            showAlert(`代理测试成功！延迟: ${result.data.response_time_ms}ms`, 'success', 3000);
        } else {
            showAlert(`代理测试失败: ${result.message}`, 'danger', 5000);
        }
        
    } catch (error) {
        console.error('代理测试失败:', error);
        showAlert('代理测试异常', 'danger', 3000);
    } finally {
        button.disabled = false;
        button.innerHTML = originalText;
    }
}
