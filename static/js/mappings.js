/**
 * /mappings 映射管理页：映射与正则规则列表、导入 / 导出 / 清空、
 * 正则匹配测试，以及删除确认弹窗。增改走 mapping-modal.js 的 MappingModal。
 *
 * 列表阅读线：来源名称 → Bangumi 条目（主行）+ 类型/季集修正/规则说明（次行）。
 * 清空全部走统一的 window.appConfirm（危险确认，初始焦点在取消）；行内删除确认
 * 走 #deleteModal，失败信息保留在弹窗内可重试。
 */
let currentMappings = {};
let currentRules = [];
let deleteModal;
let importModal;

// 由 URL 参数（记录详情 → /mappings?title=...&season=...）触发的预填流程：
// 等映射列表加载完成后再打开弹窗（需要现有映射/规则快照来合并保存）。
let _pendingPrefill = null;
let _prefillFlow = null;
let _deleting = false;
let _clearingAll = false;

document.addEventListener('DOMContentLoaded', function() {
    deleteModal = getModal('deleteModal');
    importModal = getModal('importModal');

    // 支持通过 URL 参数预填映射表单（从匹配记录跳转）
    const params = new URLSearchParams(window.location.search);
    const preTitle = params.get('title');
    const preSeason = params.get('season');
    if (preTitle) {
        _pendingPrefill = { title: preTitle, season: preSeason };
        // 同时填入正则测试的标题框
        const testInput = document.getElementById('test-title-input');
        if (testInput) testInput.value = preTitle;
    }

    // 预填弹窗关闭后的去向：从记录详情来的回到原记录位置；否则停留本页并清掉 URL 参数
    const mappingModalEl = document.getElementById('mappingModal');
    if (mappingModalEl) {
        mappingModalEl.addEventListener('hidden.bs.modal', function() {
            if (!_prefillFlow) return;
            const flow = _prefillFlow;
            _prefillFlow = null;
            let wentBack = false;
            if (flow.fromRecords && window.history.length > 1) {
                try {
                    window.history.back();
                    wentBack = true;
                } catch (e) {
                    wentBack = false;
                }
            }
            if (!wentBack) {
                _clearPrefillUrl();
                _focusAfterPrefillClose();
            }
        });
    }

    loadMappings();

    // 常见规则示例点击/键盘填入测试框
    document.querySelectorAll('#test-result + .mt-3 details tbody tr').forEach(function(tr) {
        tr.style.cursor = 'pointer';
        tr.tabIndex = 0;
        const fillFromExample = function() {
            const codeEl = tr.querySelector('td:first-child code');
            const titleEl = tr.querySelector('td:nth-child(2)');
            if (codeEl) document.getElementById('test-regex-input').value = codeEl.textContent;
            if (titleEl) {
                const firstTitle = titleEl.textContent.split('、')[0].trim();
                document.getElementById('test-title-input').value = firstTitle;
            }
        };
        tr.addEventListener('click', fillFromExample);
        tr.addEventListener('keydown', function(event) {
            if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                fillFromExample();
            }
        });
    });
});

/** 去掉 URL 里的 title/season 预填参数，避免刷新后重复打开弹窗 */
function _clearPrefillUrl() {
    try {
        const url = new URL(window.location.href);
        if (!url.searchParams.has('title') && !url.searchParams.has('season')) return;
        url.searchParams.delete('title');
        url.searchParams.delete('season');
        const next = url.pathname + (url.search || '') + (url.hash || '');
        window.history.replaceState(window.history.state, '', next);
    } catch (e) {
        // 非浏览器环境或历史 API 不可用时忽略
    }
}

/** 预填弹窗未跳回记录页时，把焦点交回「添加映射」触发按钮 */
function _focusAfterPrefillClose() {
    const target = document.getElementById('add-mapping-btn');
    if (target && typeof target.focus === 'function') {
        try {
            target.focus({ preventScroll: true });
        } catch (e) {
            target.focus();
        }
    }
}

/**
 * 打开由 URL 预填的映射弹窗。
 * 直接从记录详情跳转而来（referrer 为 /records*）时，关闭后回到原记录页位置；
 * 直接深链/刷新进入时关闭只清参数、留在列表。
 */
function openPrefillMapping(prefill) {
    let fromRecords = false;
    try {
        if (document.referrer) {
            const ref = new URL(document.referrer);
            fromRecords =
                ref.origin === window.location.origin && /(^|\/)records(\/|$)/.test(ref.pathname);
        }
    } catch (e) {
        fromRecords = false;
    }
    _prefillFlow = { fromRecords: fromRecords };
    MappingModal.showAdd({
        title: prefill.title,
        season: prefill.season,
        currentMappings: currentMappings,
        currentRules: currentRules,
        onSaved: () => {
            // 保存成功：留在列表看更新结果，不再回退/清参数
            _prefillFlow = null;
            _clearPrefillUrl();
            loadMappings();
        }
    });
}

/** 页面级状态：加载/清空/导出等的内联反馈，不只靠 Toast */
function _setMappingsStatus(kind, message, opts) {
    const el = document.getElementById('mappings-status');
    if (!el) return;
    if (!message) {
        el.hidden = true;
        el.innerHTML = '';
        el.className = 'mp-status';
        return;
    }
    opts = opts || {};
    const icons = {
        error: 'bi-exclamation-triangle-fill',
        warning: 'bi-exclamation-circle-fill',
        success: 'bi-check-circle-fill',
        info: 'bi-info-circle-fill'
    };
    const icon = icons[kind] || icons.info;
    let retryHtml = '';
    if (opts.retry && opts.retryLabel) {
        const variant = kind === 'error' ? 'btn-outline-danger' : 'btn-outline-primary';
        retryHtml =
            `<button type="button" class="btn btn-sm ${variant}" onclick="${opts.retry}">` +
            `${escapeHtml(opts.retryLabel)}</button>`;
    }
    el.hidden = false;
    el.className = `mp-status is-${kind || 'info'}`;
    el.innerHTML =
        `<i class="bi ${icon}" aria-hidden="true"></i>` +
        `<div class="mp-status-body"><span>${escapeHtml(message)}</span>${retryHtml}</div>`;
}

async function loadMappings() {
    showLoading(true, 'mappings-table-wrap');

    try {
        const data = await apiFetch('/api/mappings');

        if (data.status === 'success') {
            currentMappings = data.data.mappings || {};
            currentRules = data.data.rules || [];
            displayMappings();
            _setMappingsStatus(null);
            // 列表数据就绪后再打开 URL 预填弹窗，保证合并保存用的是最新快照
            if (_pendingPrefill) {
                const prefill = _pendingPrefill;
                _pendingPrefill = null;
                openPrefillMapping(prefill);
            }
            return true;
        }
        const msg = data.message || '服务端未返回成功状态';
        const hasShown = Object.keys(currentMappings).length > 0 || currentRules.length > 0;
        _setMappingsStatus(
            'error',
            `加载映射失败：${msg}。` +
                (hasShown ? '当前显示的是上次读取的内容，可能不是最新配置。' : '尚未读取到映射配置。'),
            { retryLabel: '重新加载', retry: 'retryMappingsLoad()' }
        );
        return false;
    } catch (error) {
        console.error('加载映射失败:', error);
        const hasShown = Object.keys(currentMappings).length > 0 || currentRules.length > 0;
        const detail = (error && error.message) || '网络异常，请稍后重试';
        _setMappingsStatus(
            'error',
            `加载映射失败：${detail}。` +
                (hasShown ? '当前显示的是上次读取的内容，可能不是最新配置。' : '尚未读取到映射配置。'),
            { retryLabel: '重新加载', retry: 'retryMappingsLoad()' }
        );
        return false;
    } finally {
        showLoading(false, 'mappings-table-wrap');
    }
}

/** 加载失败后的重试入口（保留预填请求：加载成功会继续打开映射弹窗） */
async function retryMappingsLoad() {
    await loadMappings();
}

/** 作为 onclick 的单引号 JS 字符串参数：先按 JS 字符串转义，再做 HTML 属性转义 */
function _escapeAttrJs(value) {
    const js = String(value).replace(/\\/g, '\\\\').replace(/'/g, "\\'");
    return escapeHtml(js);
}

/** 生成「目标」链接：Bangumi 条目 #id */
function _mappingTargetHtml(id) {
    if (!id) {
        return '<span class="mapping-target-missing">未填写 Bangumi 条目</span>';
    }
    const safeId = escapeHtml(String(id));
    return (
        `<a href="https://bgm.tv/subject/${encodeURIComponent(id)}" target="_blank" rel="noopener" ` +
        `class="mapping-target-link" aria-label="打开 Bangumi 条目 ${safeId}（新窗口）">` +
        `<span class="mapping-target-name">Bangumi 条目</span>` +
        `<span class="mapping-target-id">#${safeId}</span>` +
        `</a>`
    );
}

function displayMappings() {
    const tbody = document.querySelector('#mappings-table tbody');
    const emptyState = document.getElementById('empty-state');
    const table = document.getElementById('mappings-table');
    const countBadge = document.getElementById('mappings-count');

    tbody.innerHTML = '';

    const mappingCount = Object.keys(currentMappings).length;
    const totalCount = mappingCount + currentRules.length;
    if (countBadge) countBadge.textContent = totalCount;

    if (totalCount === 0) {
        table.classList.add('is-hidden');
        emptyState.classList.remove('is-hidden');
        return;
    }

    table.classList.remove('is-hidden');
    emptyState.classList.add('is-hidden');

    let rowIndex = 0;

    // 精确映射：来源名称 → Bangumi 条目；次行放类型/季集修正/分段提示
    Object.entries(currentMappings).forEach(([title, value]) => {
        let id = '';
        let season = '';
        let segments = [];
        if (typeof value === 'object' && value !== null) {
            id = value.subject_id || '';
            season = value.season || '';
            // 集数分段（segments）不由本页编辑，仅作提示，避免用户以为
            // 这只是条普通映射而误删或不解其行为
            segments = Array.isArray(value.segments) ? value.segments : [];
        } else {
            id = value;
        }
        const safeTitle = escapeHtml(title);
        const attrTitle = _escapeAttrJs(title);
        const seasonText = season
            ? `<span class="mapping-tag mapping-tag--season mapping-tag--season-scoped" title="仅在该季度匹配时命中">仅第 S${escapeHtml(String(season))} 季命中</span>`
            : '<span class="mapping-tag mapping-tag--season" title="所有季度共用">所有季度</span>';
        const segBadge =
            segments.length > 0
                ? `<span class="mapping-tag mapping-tag--segment" title="该条目配置了集数分段映射，需通过导入/导出或直接编辑配置文件维护">集数分段 ×${segments.length}</span>`
                : '';
        const row = document.createElement('tr');
        row.className = 'mapping-row';
        row.dataset.mappingKind = 'exact';
        row.style.setProperty('--mapping-i', String(Math.min(rowIndex++, 8)));
        row.innerHTML = `
            <td class="mapping-main-cell">
                <div class="mapping-pair">
                    <div class="mapping-end mapping-end--source">
                        <span class="mapping-role">来源</span>
                        <span class="mapping-source-name" title="${safeTitle}">${safeTitle}</span>
                    </div>
                    <span class="mapping-arrow" aria-hidden="true"><i class="bi bi-arrow-right"></i></span>
                    <div class="mapping-end mapping-end--target">
                        <span class="mapping-role">目标</span>
                        ${_mappingTargetHtml(id)}
                    </div>
                </div>
            </td>
            <td class="mapping-actions-cell">
                <div class="mapping-row-side">
                    <div class="mapping-meta">
                        <span class="mapping-tag mapping-tag--type">精确</span>
                        ${seasonText}
                        ${segBadge}
                    </div>
                    <div class="btn-group btn-group-sm app-action-capsule" role="group" aria-label="映射 ${safeTitle} 的操作">
                        <button type="button" class="btn btn-outline-secondary" title="编辑映射" aria-label="编辑映射 ${safeTitle}" onclick="editMapping('exact', '${attrTitle}')">
                            <i class="bi bi-pencil" aria-hidden="true"></i>
                        </button>
                        <button type="button" class="btn btn-outline-danger" title="删除映射" aria-label="删除映射 ${safeTitle}" onclick="deleteMapping('exact', '${attrTitle}')">
                            <i class="bi bi-trash" aria-hidden="true"></i>
                        </button>
                    </div>
                </div>
            </td>
        `;
        tbody.appendChild(row);
    });

    // 正则规则：来源是一个正则表达式 → Bangumi 条目；次行放说明与限定季度
    currentRules.forEach((rule, idx) => {
        const pattern = rule.pattern || '';
        const sid = rule.subject_id || '';
        const desc = rule.description || '';
        const ruleSeason = rule.season;
        const hasSeason = ruleSeason !== undefined && ruleSeason !== null && ruleSeason !== '';
        const safePattern = escapeHtml(pattern);
        const attrPattern = _escapeAttrJs(pattern);
        const seasonText = hasSeason
            ? `<span class="mapping-tag mapping-tag--season mapping-tag--season-scoped" title="仅在该季度匹配时生效">仅第 ${escapeHtml(String(ruleSeason))} 季生效</span>`
            : '<span class="mapping-tag mapping-tag--season" title="对所有季度生效">所有季度</span>';
        const descHtml = desc
            ? `<span class="mapping-meta-note"><span class="mapping-meta-label">说明</span>${escapeHtml(desc)}</span>`
            : '';
        const row = document.createElement('tr');
        row.className = 'mapping-row';
        row.dataset.mappingKind = 'regex';
        row.style.setProperty('--mapping-i', String(Math.min(rowIndex++, 8)));
        row.innerHTML = `
            <td class="mapping-main-cell">
                <div class="mapping-pair">
                    <div class="mapping-end mapping-end--source">
                        <span class="mapping-role">来源</span>
                        <span class="mapping-source-rule">
                            <code class="mapping-pattern" title="${safePattern}">${safePattern}</code>
                        </span>
                    </div>
                    <span class="mapping-arrow" aria-hidden="true"><i class="bi bi-arrow-right"></i></span>
                    <div class="mapping-end mapping-end--target">
                        <span class="mapping-role">目标</span>
                        ${_mappingTargetHtml(sid)}
                    </div>
                </div>
            </td>
            <td class="mapping-actions-cell">
                <div class="mapping-row-side">
                    <div class="mapping-meta">
                        <span class="mapping-tag mapping-tag--type mapping-tag--type-regex">正则规则</span>
                        ${seasonText}
                        ${descHtml}
                    </div>
                    <div class="btn-group btn-group-sm app-action-capsule" role="group" aria-label="正则规则 ${safePattern} 的操作">
                        <button type="button" class="btn btn-outline-secondary" title="编辑映射" aria-label="编辑映射 ${safePattern}" onclick="editMapping('regex', ${idx})">
                            <i class="bi bi-pencil" aria-hidden="true"></i>
                        </button>
                        <button type="button" class="btn btn-outline-danger" title="删除映射" aria-label="删除映射 ${safePattern}" onclick="deleteMapping('regex', ${idx})">
                            <i class="bi bi-trash" aria-hidden="true"></i>
                        </button>
                    </div>
                </div>
            </td>
        `;
        tbody.appendChild(row);
    });
}

// ===== 类型切换 =====

function setMappingType(type) {
    if (typeof MappingModal !== 'undefined' && MappingModal.setMappingType) {
        MappingModal.setMappingType(type);
        return;
    }
    const exactFields = document.getElementById('exact-fields');
    const regexFields = document.getElementById('regex-fields');
    if (type === 'regex') {
        exactFields?.classList.add('is-hidden');
        regexFields?.classList.remove('is-hidden');
    } else {
        exactFields?.classList.remove('is-hidden');
        regexFields?.classList.add('is-hidden');
    }
}

// ===== 添加/编辑 =====

function showAddMappingModal() {
    MappingModal.showAdd({
        currentMappings: currentMappings,
        currentRules: currentRules,
        onSaved: () => {
            loadMappings();
        }
    });
}

function editMapping(type, key) {
    MappingModal.showEdit({
        type: type,
        key: key,
        currentMappings: currentMappings,
        currentRules: currentRules,
        onSaved: () => {
            loadMappings();
        }
    });
}

// ===== 删除 =====

function _setDeleteError(message, kind) {
    const box = document.getElementById('delete-error');
    if (!box) return;
    if (!message) {
        box.className = 'alert alert-danger mt-3 mb-0 d-none';
        box.textContent = '';
        return;
    }
    box.className = `alert alert-${kind || 'danger'} mt-3 mb-0`;
    box.textContent = message;
}

function deleteMapping(type, key) {
    _setDeleteError('');
    if (type === 'exact') {
        const title = key;
        document.getElementById('delete-mapping-type').textContent = '精确映射';
        document.getElementById('delete-mapping-title').textContent = title;
        deleteModal._deleteType = 'exact';
        deleteModal._deleteKey = title;
    } else {
        const idx = key;
        const rule = currentRules[idx];
        if (!rule) return;
        document.getElementById('delete-mapping-type').textContent = '正则规则';
        document.getElementById('delete-mapping-title').textContent = rule.pattern || '';
        deleteModal._deleteType = 'regex';
        deleteModal._deleteKey = idx;
    }
    deleteModal.show();
}

async function confirmDelete() {
    if (_deleting) return;
    const type = deleteModal._deleteType;
    const key = deleteModal._deleteKey;
    const btn = document.getElementById('delete-confirm-btn');
    _setDeleteError('');
    _deleting = true;
    if (btn) {
        btn.disabled = true;
        btn.dataset.label = btn.textContent;
        btn.textContent = '删除中…';
    }

    let ok = false;
    let message = '';
    try {
        if (type === 'exact') {
            const result = await apiFetch(`/api/mappings/${encodeURIComponent(key)}`, {
                method: 'DELETE'
            });
            if (result.status === 'success') {
                ok = true;
                message = '映射删除成功';
            } else {
                message = '删除映射失败：' + (result.message || '服务端未返回成功状态');
            }
        } else {
            const idx = key;
            let newRules = [...currentRules];
            newRules.splice(idx, 1);
            const result = await apiFetch('/api/mappings', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mappings: currentMappings, rules: newRules })
            });
            if (result.status === 'success') {
                ok = true;
                message = '规则删除成功';
            } else {
                message = '删除规则失败：' + (result.message || '服务端未返回成功状态');
            }
        }
    } catch (error) {
        console.error('删除失败:', error);
        const prefix = type === 'exact' ? '删除映射失败：' : '删除规则失败：';
        message = prefix + ((error && error.message) || '网络异常，请稍后重试');
    } finally {
        _deleting = false;
        if (btn) {
            btn.disabled = false;
            btn.textContent = btn.dataset.label || '删除';
        }
    }

    if (ok) {
        deleteModal.hide();
        showAlert(message, 'success');
        loadMappings();
    } else {
        // 失败保留弹窗与待删除项，可直接重试
        _setDeleteError(message + '。可重试，或取消返回列表。');
    }
}

// ===== 导入/导出/清空 =====

function _setImportError(message, kind) {
    const box = document.getElementById('import-error');
    if (!box) return;
    if (!message) {
        box.className = 'alert alert-danger d-none';
        box.textContent = '';
        return;
    }
    box.className = `alert alert-${kind || 'danger'}`;
    box.textContent = message;
}

function showImportModal() {
    document.getElementById('import-text').value = '';
    document.getElementById('import-file').value = '';
    document.getElementById('merge-mappings').checked = true;
    _setImportError('');
    importModal.show();
}

// fongmi: 文件上传读取
document.addEventListener('DOMContentLoaded', function() {
    const fileInput = document.getElementById('import-file');
    if (fileInput) {
        fileInput.addEventListener('change', function(e) {
            const file = e.target.files[0];
            if (!file) return;
            const reader = new FileReader();
            reader.onload = function(ev) {
                document.getElementById('import-text').value = ev.target.result;
                _setImportError('');
            };
            reader.onerror = function() {
                _setImportError('文件读取失败，请确认文件可读后重试，或直接粘贴 JSON 内容。');
            };
            reader.readAsText(file);
        });
    }
});

async function importMappings() {
    const importText = document.getElementById('import-text').value.trim();
    const mergeMappings = document.getElementById('merge-mappings').checked;
    _setImportError('');

    if (!importText) {
        _setImportError('请输入或上传要导入的映射 JSON 数据。', 'warning');
        return;
    }

    try {
        const importData = JSON.parse(importText);

        if (typeof importData !== 'object' || importData === null || Array.isArray(importData)) {
            throw new Error('数据格式错误');
        }

        // 解析两种格式：简单映射或含 rules 的扩展格式
        let importMappings = {};
        let importRules = null;

        if (importData.mappings || importData.rules) {
            // 扩展格式：{"mappings": {...}, "rules": [...]}
            importMappings = importData.mappings || {};
            importRules = importData.rules || null;
        } else {
            // 简单格式：{"番剧名": "id"}
            importMappings = importData;
        }

        let newMappings = mergeMappings ? { ...currentMappings } : {};

        // 验证并添加映射
        for (const [title, value] of Object.entries(importMappings)) {
            if (typeof title !== 'string') {
                throw new Error(`映射键 "${title}" 必须是字符串`);
            }
            // 兼容简单格式和高级格式
            let sid;
            if (typeof value === 'object' && value !== null) {
                sid = value.subject_id;
            } else {
                sid = value;
            }
            if (typeof sid !== 'string' || !/^\d+$/.test(sid)) {
                throw new Error(`Bangumi ID "${sid}" 必须是数字`);
            }
            newMappings[title] = value;
        }

        // 处理正则规则
        let newRules = currentRules;
        let rulesCount = 0;
        if (importRules !== null) {
            if (!Array.isArray(importRules)) {
                throw new Error('rules 必须是数组');
            }
            newRules = mergeMappings ? [...currentRules] : [];
            for (const rule of importRules) {
                if (!rule.pattern || !rule.subject_id) {
                    throw new Error('正则规则必须包含 pattern 和 subject_id');
                }
                if (!/^\d+$/.test(rule.subject_id)) {
                    throw new Error(`规则 Bangumi ID "${rule.subject_id}" 必须是数字`);
                }
                newRules.push(rule);
                rulesCount++;
            }
        }

        const body = { mappings: newMappings };
        if (importRules !== null) {
            body.rules = newRules;
        }

        const result = await apiFetch('/api/mappings', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(body)
        });

        if (result.status === 'success') {
            let msg = `成功导入 ${Object.keys(importMappings).length} 个映射`;
            if (rulesCount > 0) {
                msg += `、${rulesCount} 条正则规则`;
            }
            _setImportError('');
            showAlert(msg, 'success');
            importModal.hide();
            loadMappings();
        } else {
            _setImportError(
                '导入映射失败：' +
                    (result.message || '服务端未返回成功状态') +
                    '。输入已保留，可按提示修正后重试。'
            );
        }
    } catch (error) {
        console.error('导入映射失败:', error);
        _setImportError('导入失败：' + ((error && error.message) || '无法解析输入') + '。输入已保留，修正后可重试。');
    }
}

function exportMappings() {
    if (Object.keys(currentMappings).length === 0 && currentRules.length === 0) {
        _setMappingsStatus('warning', '没有可导出的映射：先添加或导入映射后再导出。');
        return;
    }

    // 统一导出 mappings + rules 格式
    const exportData = { mappings: currentMappings, rules: currentRules };
    const dataStr = JSON.stringify(exportData, null, 2);
    const dataBlob = new Blob([dataStr], { type: 'application/json' });

    const link = document.createElement('a');
    link.href = URL.createObjectURL(dataBlob);
    link.download = `bangumi_mappings_${new Date().toISOString().split('T')[0]}.json`;
    link.click();

    showAlert('映射导出成功', 'success');
}

async function clearAllMappings() {
    if (_clearingAll) return;
    const mappingCount = Object.keys(currentMappings).length;
    const ruleCount = currentRules.length;
    if (mappingCount === 0 && ruleCount === 0) {
        _setMappingsStatus('warning', '没有可清空的映射或正则规则。');
        return;
    }

    // 全量危险操作统一走 appConfirm（初始焦点在取消，Esc/遮罩按取消处理）
    let confirmed = false;
    try {
        confirmed = await appConfirm({
            title: '清空所有映射',
            message:
                `将永久删除全部 ${mappingCount} 条精确映射与 ${ruleCount} 条正则规则，` +
                '此后自动同步不再命中任何自定义映射。此操作不可撤销。',
            confirmText: '清空所有',
            cancelText: '取消',
            danger: true
        });
    } catch (e) {
        confirmed = false;
    }
    if (!confirmed) return;

    _clearingAll = true;
    const btn = document.getElementById('clear-all-mappings-btn');
    const btnLabel = btn ? btn.textContent : '';
    if (btn) {
        btn.disabled = true;
        btn.textContent = '清空中…';
    }

    try {
        const result = await apiFetch('/api/mappings', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ mappings: {}, rules: [] })
        });

        if (result.status === 'success') {
            const reloaded = await loadMappings();
            if (reloaded) {
                _setMappingsStatus('success', '所有映射与正则规则已清空。');
            }
            showAlert('所有映射已清空', 'success');
        } else {
            _setMappingsStatus(
                'error',
                '清空映射失败：' +
                    (result.message || '服务端未返回成功状态') +
                    '。列表保持当前内容，可重试。',
                { retryLabel: '重试清空', retry: 'clearAllMappings()' }
            );
        }
    } catch (error) {
        console.error('清空映射失败:', error);
        _setMappingsStatus(
            'error',
            '清空映射失败：' +
                ((error && error.message) || '网络异常，请稍后重试') +
                '。列表保持当前内容，可重试。',
            { retryLabel: '重试清空', retry: 'clearAllMappings()' }
        );
    } finally {
        _clearingAll = false;
        if (btn) {
            btn.disabled = false;
            btn.textContent = btnLabel || '清空所有';
        }
    }
}

// ===== 正则匹配测试 =====

function testMatch() {
    const pattern = document.getElementById('test-regex-input').value.trim();
    const title = document.getElementById('test-title-input').value.trim();
    const resultDiv = document.getElementById('test-result');

    if (!pattern || !title) {
        resultDiv.classList.add('is-hidden');
        resultDiv.innerHTML = '';
        return;
    }

    const patternText = escapeHtml(pattern);
    const titleText = escapeHtml(title);

    resultDiv.classList.remove('is-hidden');
    try {
        const re = new RegExp(pattern);
        const matched = re.test(title);
        if (matched) {
            resultDiv.innerHTML = `
                <div class="alert alert-success mb-0 d-flex align-items-center">
                    <i class="bi bi-check-circle-fill me-2" aria-hidden="true"></i>
                    <div class="flex-grow-1">
                        <strong>匹配成功</strong> — 正则 <code>${patternText}</code> 命中标题 "${titleText}"
                    </div>
                </div>
            `;
        } else {
            resultDiv.innerHTML = `
                <div class="alert alert-warning mb-0 d-flex align-items-center">
                    <i class="bi bi-x-circle-fill me-2" aria-hidden="true"></i>
                    <div class="flex-grow-1">
                        <strong>未匹配</strong> — 正则 <code>${patternText}</code> 未命中标题 "${titleText}"
                    </div>
                </div>
            `;
        }
    } catch (e) {
        resultDiv.innerHTML = `
            <div class="alert alert-danger mb-0">
                <i class="bi bi-exclamation-triangle-fill me-2" aria-hidden="true"></i>
                <strong>正则语法错误</strong> — <code>${patternText}</code>: ${escapeHtml(e.message || '')}
            </div>
        `;
    }
}
