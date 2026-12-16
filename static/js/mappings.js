/**
 * /mappings 映射管理页：映射与正则规则列表、导入 / 导出 / 清空、
 * 正则匹配测试，以及删除确认弹窗。增改走 mapping-modal.js 的 MappingModal。
 */
let currentMappings = {};
let currentRules = [];
let deleteModal;
let importModal;

document.addEventListener('DOMContentLoaded', function() {
    deleteModal = getModal('deleteModal');
    importModal = getModal('importModal');

    loadMappings();

    // 支持通过 URL 参数预填映射表单（从匹配记录跳转）
    const params = new URLSearchParams(window.location.search);
    const preTitle = params.get('title');
    const preSeason = params.get('season');
    if (preTitle) {
        MappingModal.showAdd({
            title: preTitle,
            season: preSeason,
            currentMappings: currentMappings,
            currentRules: currentRules,
            onSaved: () => {
                loadMappings();
            }
        });
        // 同时填入正则测试的标题框
        const testInput = document.getElementById('test-title-input');
        if (testInput) testInput.value = preTitle;
    }

    // 常见规则示例点击填入测试框
    document.querySelectorAll('#test-result + .mt-3 details tbody tr').forEach(function(tr) {
        tr.style.cursor = 'pointer';
        tr.addEventListener('click', function() {
            const codeEl = tr.querySelector('td:first-child code');
            const titleEl = tr.querySelector('td:nth-child(2)');
            if (codeEl) document.getElementById('test-regex-input').value = codeEl.textContent;
            if (titleEl) {
                const firstTitle = titleEl.textContent.split('、')[0].trim();
                document.getElementById('test-title-input').value = firstTitle;
            }
        });
    });
});

async function loadMappings() {
    showLoading(true, 'mappings-table-wrap');

    try {
        const data = await apiFetch('/api/mappings');

        if (data.status === 'success') {
            currentMappings = data.data.mappings || {};
            currentRules = data.data.rules || [];
            displayMappings();
        } else {
            showAlert('加载映射失败', 'danger');
        }
    } catch (error) {
        console.error('加载映射失败:', error);
        showAlert('加载映射失败', 'danger');
    } finally {
        showLoading(false, 'mappings-table-wrap');
    }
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

    // 精确映射
    Object.entries(currentMappings).forEach(([title, value]) => {
        let id = '';
        let season = '';
        let segBadge = '';
        if (typeof value === 'object' && value !== null) {
            id = value.subject_id || '';
            season = value.season || '';
            // 集数分段（segments）不由本页编辑，仅作提示，避免用户以为
            // 这只是条普通映射而误删或不解其行为
            const segCount = Array.isArray(value.segments) ? value.segments.length : 0;
            if (segCount > 0) {
                segBadge = `<span class="badge bg-warning text-dark ms-1" title="该条目配置了集数分段映射，需通过导入/导出或直接编辑配置文件维护">集数×${segCount}</span>`;
            }
        } else {
            id = value;
        }
        const seasonText = season ? `<span class="badge bg-info">S${season}</span>` : '<span class="text-muted">-</span>';
        const escapedTitle = title.replace(/'/g, "\\'");
        const row = document.createElement('tr');
        row.innerHTML = `
            <td><span class="badge bg-primary">精确</span></td>
            <td>${title}${segBadge}</td>
            <td>${id}</td>
            <td>${seasonText}</td>
            <td>
                <a href="https://bgm.tv/subject/${id}" target="_blank" class="btn btn-sm btn-outline-primary">
                    <i class="bi bi-box-arrow-up-right me-1"></i>查看
                </a>
            </td>
            <td>
                <div class="btn-group btn-group-sm app-action-capsule" role="group">
                    <button type="button" class="btn btn-outline-secondary" title="编辑映射" aria-label="编辑映射 ${title}" onclick="editMapping('exact', '${escapedTitle}')">
                        <i class="bi bi-pencil" aria-hidden="true"></i>
                    </button>
                    <button type="button" class="btn btn-outline-danger" title="删除映射" aria-label="删除映射 ${title}" onclick="deleteMapping('exact', '${escapedTitle}')">
                        <i class="bi bi-trash" aria-hidden="true"></i>
                    </button>
                </div>
            </td>
        `;
        tbody.appendChild(row);
    });

    // 正则规则
    currentRules.forEach((rule, idx) => {
        const pattern = rule.pattern || '';
        const sid = rule.subject_id || '';
        const desc = rule.description || '';
        const row = document.createElement('tr');
        row.innerHTML = `
            <td><span class="badge bg-info">正则</span></td>
            <td><code class="text-info">${pattern}</code></td>
            <td>${sid}</td>
            <td>${desc || '<span class="text-muted">-</span>'}</td>
            <td>
                <a href="https://bgm.tv/subject/${sid}" target="_blank" class="btn btn-sm btn-outline-primary">
                    <i class="bi bi-box-arrow-up-right me-1"></i>查看
                </a>
            </td>
            <td>
                <div class="btn-group btn-group-sm app-action-capsule" role="group">
                    <button type="button" class="btn btn-outline-secondary" title="编辑映射" aria-label="编辑映射 ${pattern}" onclick="editMapping('regex', ${idx})">
                        <i class="bi bi-pencil" aria-hidden="true"></i>
                    </button>
                    <button type="button" class="btn btn-outline-danger" title="删除映射" aria-label="删除映射 ${pattern}" onclick="deleteMapping('regex', ${idx})">
                        <i class="bi bi-trash" aria-hidden="true"></i>
                    </button>
                </div>
            </td>
        `;
        tbody.appendChild(row);
    });
}

// ===== 类型切换 =====

function setMappingType(type) {
    const exactFields = document.getElementById('exact-fields');
    const regexFields = document.getElementById('regex-fields');
    if (type === 'regex') {
        exactFields.classList.add('is-hidden');
        regexFields.classList.remove('is-hidden');
    } else {
        exactFields.classList.remove('is-hidden');
        regexFields.classList.add('is-hidden');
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

function deleteMapping(type, key) {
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
    const type = deleteModal._deleteType;
    const key = deleteModal._deleteKey;

    if (type === 'exact') {
        const title = key;
        try {
            const result = await apiFetch(`/api/mappings/${encodeURIComponent(title)}`, {
                method: 'DELETE'
            });

            if (result.status === 'success') {
                showAlert('映射删除成功', 'success');
                deleteModal.hide();
                loadMappings();
            } else {
                showAlert('删除映射失败: ' + result.message, 'danger');
            }
        } catch (error) {
            console.error('删除映射失败:', error);
            showAlert('删除映射失败', 'danger');
        }
    } else {
        const idx = key;
        let newRules = [...currentRules];
        newRules.splice(idx, 1);

        try {
            const result = await apiFetch('/api/mappings', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mappings: currentMappings, rules: newRules })
            });
            if (result.status === 'success') {
                showAlert('规则删除成功', 'success');
                deleteModal.hide();
                loadMappings();
            } else {
                showAlert('删除规则失败: ' + result.message, 'danger');
            }
        } catch (error) {
            console.error('删除规则失败:', error);
            showAlert('删除规则失败', 'danger');
        }
    }
}

// ===== 导入/导出/清空 =====

function showImportModal() {
    document.getElementById('import-text').value = '';
    document.getElementById('import-file').value = '';
    document.getElementById('merge-mappings').checked = true;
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
            };
            reader.onerror = function() {
                showAlert('文件读取失败', 'danger');
            };
            reader.readAsText(file);
        });
    }
});

async function importMappings() {
    const importText = document.getElementById('import-text').value.trim();
    const mergeMappings = document.getElementById('merge-mappings').checked;

    if (!importText) {
        showAlert('请输入映射数据', 'warning');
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
            showAlert(msg, 'success');
            importModal.hide();
            loadMappings();
        } else {
            showAlert('导入映射失败: ' + result.message, 'danger');
        }
    } catch (error) {
        console.error('导入映射失败:', error);
        showAlert('导入失败: ' + error.message, 'danger');
    }
}

function exportMappings() {
    if (Object.keys(currentMappings).length === 0 && currentRules.length === 0) {
        showAlert('没有可导出的映射', 'warning');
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
    if (Object.keys(currentMappings).length === 0 && currentRules.length === 0) {
        showAlert('没有可清空的映射', 'warning');
        return;
    }

    if (!confirm('确定要清空所有映射和正则规则吗？此操作不可撤销！')) {
        return;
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
            showAlert('所有映射已清空', 'success');
            loadMappings();
        } else {
            showAlert('清空映射失败: ' + result.message, 'danger');
        }
    } catch (error) {
        console.error('清空映射失败:', error);
        showAlert('清空映射失败', 'danger');
    }
}

// ===== 正则匹配测试 =====

function testMatch() {
    const pattern = document.getElementById('test-regex-input').value.trim();
    const title = document.getElementById('test-title-input').value.trim();
    const resultDiv = document.getElementById('test-result');

    if (!pattern || !title) {
        resultDiv.classList.add('is-hidden');
        return;
    }

    resultDiv.classList.remove('is-hidden');
    try {
        const re = new RegExp(pattern);
        const matched = re.test(title);
        if (matched) {
            resultDiv.innerHTML = `
                <div class="alert alert-success mb-0 d-flex align-items-center">
                    <i class="bi bi-check-circle-fill me-2"></i>
                    <div class="flex-grow-1">
                        <strong>匹配成功</strong> — 正则 <code>${pattern}</code> 命中标题 "${title}"
                    </div>
                </div>
            `;
        } else {
            resultDiv.innerHTML = `
                <div class="alert alert-warning mb-0 d-flex align-items-center">
                    <i class="bi bi-x-circle-fill me-2"></i>
                    <div class="flex-grow-1">
                        <strong>未匹配</strong> — 正则 <code>${pattern}</code> 未命中标题 "${title}"
                    </div>
                </div>
            `;
        }
    } catch (e) {
        resultDiv.innerHTML = `
            <div class="alert alert-danger mb-0">
                <i class="bi bi-exclamation-triangle-fill me-2"></i>
                <strong>正则语法错误</strong> — <code>${pattern}</code>: ${e.message}
            </div>
        `;
    }
}
