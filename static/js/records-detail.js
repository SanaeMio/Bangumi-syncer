// 同步记录详情弹窗 —— 总览 / 耗时瀑布 / 步骤时间线渲染与弹窗控制（records / dashboard 共用）

// ========== 耗时判定阈值 ==========
// 单步耗时超过 SLOW_STEP_MS 且占总耗时 SLOW_STEP_SHARE 以上，或超过 HOT_STEP_MS，
// 视为耗时偏高；超过 CRITICAL_STEP_MS 或占比 CRITICAL_STEP_SHARE 视为严重。
const RD_TIMING = {
    WARM_STEP_MS: 500,
    SLOW_STEP_MS: 1000,
    SLOW_STEP_SHARE: 0.3,
    HOT_STEP_MS: 2000,
    CRITICAL_STEP_MS: 3000,
    CRITICAL_STEP_SHARE: 0.6,
    SLOW_TOTAL_MS: 5000,
};

// 流水线阶段名映射（archive 短路命中时独立展示）
const PIPELINE_STAGE_NAMES = {
    receive: '接收请求',
    normalize: '标题归一化',
    custom_mapping: '自定义映射',
    bangumi_data: 'bangumi-data 本地匹配',
    archive: '本地归档匹配',
    api_search: 'Bangumi API 搜索',
    post_search: '搜索后处理',
    subject_filter: '条目过滤',
    cross_season: '跨季链查找',
    episode_resolve: '集数解析',
    sync_action: '同步动作',
    result: '同步结果',
    // bgm_search 子管线步骤（展示时归入「API 搜索内部流程」分组）
    api_search_reset: '搜索预处理',
    api_search_date_exact: '日期精确搜索',
    api_search_variant_fallback: '变体兜底搜索',
    api_search_finalize: '搜索结果确认',
    // 搜索后处理改选（季度/媒体类型/关联条目）——改变最终命中的条目，
    // 以 parent="api_search" 的子步骤形式记录
    reselect: '搜索后处理改选',
};

// bgm_search 子管线阶段：在连续出现时折叠为一个分组，避免与主步骤平铺混淆。
// 仅用于**旧记录**（无 step.parent 字段）——新记录改由 parent 字段判定。
const SUB_PIPELINE_STAGES = new Set([
    'api_search_reset',
    'api_search_date_exact',
    'api_search_variant_fallback',
    'api_search_finalize',
]);

// 是否为「子步骤」（应折叠进父步骤分组）。
// 新记录：step.parent 非空即子步骤（如 bgm_search 的 4 个子 step 与 reselect
//   都标 parent="api_search"）。
// 旧记录：无 parent 字段，回退按 stage 名集合判定，保持既有渲染不变。
function isSubPipelineStep(step) {
    if (!step) {
        return false;
    }
    if (step.parent) {
        return true;
    }
    return SUB_PIPELINE_STAGES.has(step.stage);
}

function getPipelineStageName(stage) {
    return PIPELINE_STAGE_NAMES[stage] || stage;
}

// step 显示名：ArchiveShortcutStep（stage=archive，request_params.source=archive_shortcut）
// 与 APISearchStep 的 archive 覆盖命中区分开，前者是快速预检、后者是归档匹配定选
function getStepDisplayName(step) {
    if (step && step.stage === 'archive'
        && step.request_params && step.request_params.source === 'archive_shortcut') {
        return '归档预检';
    }
    return getPipelineStageName(step ? step.stage : '');
}

// step 状态元信息：文案 + 图标
// 「命中」只在匹配类阶段成立。接收、归一、解析、提交这些过程步骤挂「命中」会让人
// 误以为它们也在做匹配，所以默认用中性动作词，再由 STEP_STAGE_STATUS_LABELS 细化。
const STEP_STATUS_META = {
    hit: { label: '完成', icon: 'bi-check-lg' },
    miss: { label: '无结果', icon: 'bi-dash-lg' },
    skipped: { label: '已跳过', icon: 'bi-skip-forward' },
    error: { label: '出错', icon: 'bi-x-lg' },
    low_confidence: { label: '待确认', icon: 'bi-exclamation-lg' },
};

// 各阶段自己的说法：匹配阶段说「匹配」，解析说「解析」，提交说「提交」。
const STEP_STAGE_STATUS_LABELS = {
    receive: { hit: '已接收' },
    normalize: { hit: '已归一' },
    custom_mapping: { hit: '已匹配', miss: '无自定义映射' },
    bangumi_data: { hit: '已匹配', miss: '未匹配' },
    archive: { hit: '已匹配', miss: '未匹配' },
    api_search: { hit: '已匹配', miss: '未匹配' },
    post_search: { hit: '已匹配', miss: '未匹配' },
    subject_filter: { hit: '已放行', skipped: '已过滤' },
    reselect: { hit: '已改选', miss: '未改选' },
    cross_season: { hit: '已匹配', miss: '未匹配' },
    episode_resolve: { hit: '已解析', miss: '未解析' },
    sync_action: { hit: '已提交', miss: '未提交' },
    result: { hit: '已完成' },
};

function getStepStatusMeta(status, stage) {
    const base = STEP_STATUS_META[status] || { label: status || '未知', icon: 'bi-question-lg' };
    const stageLabels = STEP_STAGE_STATUS_LABELS[stage];
    return {
        label: (stageLabels && stageLabels[status]) || base.label,
        icon: base.icon,
    };
}

// ========== 通用工具 ==========

// 后端把布尔字段和函数名直接拼进说明文字（`日期匹配=False`、
// `mark_episode_watched 返回 0`），展示前统一翻成中文。
// 放在前端做，是为了连库里已有的旧记录一起修好。
const RECORD_TEXT_REWRITES = [
    [
        /([A-Za-z_\u4e00-\u9fa5]{2,16})=(True|False)/g,
        function (match, key, value) {
            return key + '：' + (value === 'True' ? '是' : '否');
        },
    ],
    [/匹配命中：/g, '匹配到：'],
    [/已命中/g, '已匹配'],
    [/未命中/g, '未匹配'],
    [/无需跨季回退/g, '无需跨季查找'],
    [/mark_episode_watched 返回 (\d+)（/g, '标记剧集已看（'],
    [/标记剧集已看（(.*)）$/g, '标记剧集已看：$1'],
    [/已在看\/看过（无变更）/g, '已在看或看过，无需改动'],
    [/标题归一化:/g, '标题归一化：'],
    [/日期匹配：是/g, '日期对得上'],
    [/日期匹配：否/g, '日期未对上'],
    [/季度ID可信：是/g, '季度 ID 可信'],
    [/季度ID可信：否/g, '季度 ID 存疑'],
    [/\bsubject=(\d+)/g, '条目 $1'],
    [/\bepisode=(\d+)/g, '第 $1 集'],
    [/\bep_id=(\d+)/g, '单集 ID $1'],
    // 结果步骤的说明会拼上条目/单集链接，和顶部 chips 重复，展示时去掉
    [/\s*·\s*https?:\/\/\S+/g, ''],
];

function normalizeRecordText(value) {
    let text = String(value || '').trim();
    RECORD_TEXT_REWRITES.forEach(function (rule) {
        text = text.replace(rule[0], rule[1]);
    });
    return text;
}

function parseRecordMatchTrace(record) {
    const raw = record && record.match_trace;
    if (!raw) {
        return null;
    }
    if (typeof raw === 'object') {
        return raw;
    }
    try {
        return JSON.parse(raw);
    } catch (error) {
        return null;
    }
}

function isMatchFailure(record, trace) {
    // 优先根据 status 判断：成功类状态不算匹配失败
    // 修复重试成功后原 match_method 仍是 failed 导致详情页误判的问题
    if (record.status === 'success' || record.status === 'retried') {
        return false;
    }
    if (record.match_method === 'failed') {
        return true;
    }
    if (trace && trace.final_match_method === 'failed') {
        return true;
    }
    return false;
}

// 耗时格式化：<1000ms 显示毫秒，否则显示秒
function formatElapsedMs(ms) {
    const v = Math.max(0, Number(ms) || 0);
    if (v < 1000) {
        return `${Math.round(v)}ms`;
    }
    return `${(v / 1000).toFixed(2)}s`;
}

// 总耗时：优先 trace.total_elapsed_ms（含全流程），否则退化为各 step 求和
function getTraceTotalMs(trace) {
    if (!trace) {
        return 0;
    }
    if (typeof trace.total_elapsed_ms === 'number' && trace.total_elapsed_ms > 0) {
        return trace.total_elapsed_ms;
    }
    const steps = Array.isArray(trace.steps) ? trace.steps : [];
    return steps.reduce((acc, s) => acc + Math.max(0, Number(s.elapsed_ms) || 0), 0);
}

// 单步耗时热度分级：'' 正常 / warm 略慢 / hot 偏高 / critical 严重
function classifyStepHeat(elapsedMs, totalMs) {
    const elapsed = Math.max(0, Number(elapsedMs) || 0);
    if (elapsed <= 0) {
        return '';
    }
    const share = totalMs > 0 ? elapsed / totalMs : 0;
    if (elapsed >= RD_TIMING.CRITICAL_STEP_MS
        || (share >= RD_TIMING.CRITICAL_STEP_SHARE && elapsed >= RD_TIMING.SLOW_STEP_MS)) {
        return 'critical';
    }
    if (elapsed >= RD_TIMING.HOT_STEP_MS
        || (elapsed >= RD_TIMING.SLOW_STEP_MS && share >= RD_TIMING.SLOW_STEP_SHARE)) {
        return 'hot';
    }
    if (elapsed >= RD_TIMING.WARM_STEP_MS) {
        return 'warm';
    }
    return '';
}

// 整体节奏评级：流畅 / 正常 / 偏慢
function getOverallPace(totalMs) {
    if (totalMs >= RD_TIMING.SLOW_TOTAL_MS) {
        return { cls: 'slow', label: '整体偏慢' };
    }
    if (totalMs >= RD_TIMING.HOT_STEP_MS) {
        return { cls: 'ok', label: '正常' };
    }
    return { cls: 'fast', label: '流畅' };
}

function getMediaTypeLabel(mediaType) {
    const map = {
        episode: '剧集',
        movie: '电影/剧场版',
        ova: 'OVA/OAD',
        real_action: '三次元',
    };
    const mt = (mediaType || 'episode').toLowerCase();
    return map[mt] || mediaType || '—';
}

// ========== 总览卡（结果 + 耗时表现） ==========

function renderRecordHero(record, trace) {
    const status = record.status || '';
    const isSuccess = status === 'success' || status === 'retried';
    const heroCls = isSuccess ? 'success' : (status === 'error' ? 'error' : 'neutral');
    const statusTextMap = {
        success: '同步成功',
        retried: '重试成功',
        error: '同步失败',
        ignored: '已忽略',
        queued: '已排队',
    };
    const statusText = statusTextMap[status] || status || '未知状态';
    const statusIcon = isSuccess
        ? 'bi-check-circle-fill'
        : (status === 'error'
            ? 'bi-x-circle-fill'
            : (status === 'queued' ? 'bi-clock-history' : 'bi-dash-circle-fill'));

    const message = normalizeRecordText(record.message || trace?.final_message);
    const totalMs = getTraceTotalMs(trace);
    const pace = getOverallPace(totalMs);
    const steps = Array.isArray(trace?.steps) ? trace.steps : [];

    // 耗时最高的步骤（用于慢步骤提示）
    let slowest = null;
    steps.forEach((s, i) => {
        const elapsed = Math.max(0, Number(s.elapsed_ms) || 0);
        if (!slowest || elapsed > slowest.elapsed) {
            slowest = { idx: i + 1, name: getStepDisplayName(s), elapsed };
        }
    });

    let slowHtml = '';
    if (slowest && ['hot', 'critical'].includes(classifyStepHeat(slowest.elapsed, totalMs))) {
        const share = totalMs > 0 ? Math.round((slowest.elapsed / totalMs) * 100) : 0;
        slowHtml = `
            <div class="record-detail-hero__slow">
                <i class="bi bi-exclamation-triangle-fill"></i>
                <span class="record-detail-hero__slow-text">
                    「${escapeHtml(slowest.name)}」耗时 ${formatElapsedMs(slowest.elapsed)}，占总耗时 ${share}%
                </span>
                <button type="button" class="record-detail-hero__slow-jump" onclick="jumpToRecordStep(${slowest.idx})">
                    定位步骤
                </button>
            </div>`;
    }

    // 首屏可执行操作：重试、定位失败步骤、纠正地区（日志入口在弹窗头部）
    const actions = [];
    const canRetry = record.status !== 'success' && record.status !== 'retried';
    if (canRetry) {
        actions.push(
            `<button type="button" class="record-detail-hero__action record-detail-hero__action--primary" onclick="retrySync(${record.id})">` +
            '<i class="bi bi-arrow-clockwise" aria-hidden="true"></i>重试同步</button>'
        );
    }
    const failedStepIdx = steps.findIndex(function(step) {
        return step && step.status === 'error';
    });
    if (failedStepIdx !== -1) {
        actions.push(
            `<button type="button" class="record-detail-hero__action" onclick="jumpToRecordStep(${failedStepIdx + 1})">` +
            `<i class="bi bi-flag" aria-hidden="true"></i>定位失败步骤（第 ${failedStepIdx + 1} 步）</button>`
        );
    }
    const subjectIdStr = String(record.subject_id || '').trim();
    const canOverrideRegion = /^\d+$/.test(subjectIdStr);
    const filterStep = steps.find(function(step) {
        return step && step.stage === 'subject_filter';
    });
    const detectedFirst = (
        filterStep
        && filterStep.inputs
        && Array.isArray(filterStep.inputs.detected_regions)
        && filterStep.inputs.detected_regions.length > 0
    )
        ? String(filterStep.inputs.detected_regions[0] || '')
        : 'jp';
    if (canOverrideRegion) {
        actions.push(
            `<button type="button" class="record-detail-hero__action" onclick="toggleRecordRegionOverrideBar(this)">` +
            '<i class="bi bi-geo-alt" aria-hidden="true"></i>纠正地区</button>'
        );
    }
    const actionsHtml = actions.length
        ? `<div class="record-detail-hero__actions">${actions.join('')}</div>`
        : '';

    let regionOverrideBarHtml = '';
    if (canOverrideRegion) {
        const bgmTitleVal = String(record.bgm_title || record.title || '').trim();
        const regionOpts = [
            { code: 'jp', label: '日本' },
            { code: 'cn', label: '中国/华语' },
            { code: 'western', label: '欧美' },
            { code: 'kr', label: '韩国' },
            { code: 'other', label: '其他' },
        ].map(function(opt) {
            const selected = opt.code === detectedFirst ? ' selected' : '';
            return `<option value="${opt.code}"${selected}>${opt.label}</option>`;
        }).join('');
        const saveRetryBtn = status === 'ignored'
            ? `<button type="button" class="btn btn-sm btn-primary" onclick="submitRecordRegionOverride(this, true)">保存并重试同步</button>`
            : '';
        regionOverrideBarHtml = `
            <div class="record-region-override-bar d-none mt-2 pt-2 border-top d-flex flex-wrap align-items-center gap-2"
                 data-subject-id="${escapeHtml(subjectIdStr)}"
                 data-bgm-title="${escapeHtml(bgmTitleVal)}"
                 data-record-id="${escapeHtml(String(record.id || ''))}">
                <span class="small text-muted">条目 #${escapeHtml(subjectIdStr)} 制作地区：</span>
                <select class="form-select form-select-sm w-auto js-record-region-select" aria-label="选择正确制作地区">
                    ${regionOpts}
                </select>
                <button type="button" class="btn btn-sm btn-outline-primary" onclick="submitRecordRegionOverride(this, false)">仅保存</button>
                ${saveRetryBtn}
                <button type="button" class="btn btn-sm btn-outline-secondary" onclick="deleteRecordRegionOverride(this)">恢复自动识别</button>
                <span class="small text-muted js-record-region-msg"></span>
            </div>`;
    }

    let ambiguousHtml = '';
    if (trace?.is_ambiguous) {
        ambiguousHtml = `
            <div class="record-detail-hero__notice">
                <i class="bi bi-intersect"></i>
                <span>匹配结果存在歧义候选，建议核对最终命中的条目</span>
            </div>`;
    }

    const totalChip = totalMs > 0
        ? `<div class="record-detail-hero__stat">
                <span class="record-detail-hero__stat-label">总耗时</span>
                <span class="record-detail-hero__stat-value">${formatElapsedMs(totalMs)}</span>
                <span class="record-detail-hero__pace record-detail-hero__pace--${pace.cls}">${pace.label}</span>
            </div>`
        : '';
    const statsHtml = totalChip
        ? `<div class="record-detail-hero__stats">${totalChip}</div>`
        : '';

    return `
        <section class="record-detail-hero record-detail-hero--${heroCls}">
            <div class="record-detail-hero__top">
                <div class="record-detail-hero__main">
                    <span class="record-detail-hero__icon"><i class="bi ${statusIcon}"></i></span>
                    <div class="record-detail-hero__text">
                        <div class="record-detail-hero__status">${escapeHtml(statusText)}</div>
                        ${message ? `<div class="record-detail-hero__message">${escapeHtml(message)}</div>` : ''}
                    </div>
                </div>
                ${statsHtml}
            </div>
            ${actionsHtml}
            ${regionOverrideBarHtml}
            ${slowHtml}
            ${ambiguousHtml}
        </section>
    `;
}

function toggleRecordRegionOverrideBar(btn) {
    const hero = btn && btn.closest('.record-detail-hero');
    const bar = hero && hero.querySelector('.record-region-override-bar');
    if (bar) {
        bar.classList.toggle('d-none');
    }
}

async function submitRecordRegionOverride(btn, shouldRetry) {
    const bar = btn && btn.closest('.record-region-override-bar');
    if (!bar) return;
    const subjectId = bar.dataset.subjectId || '';
    const bgmTitle = bar.dataset.bgmTitle || '';
    const recordId = Number(bar.dataset.recordId || 0);
    const select = bar.querySelector('.js-record-region-select');
    const msgEl = bar.querySelector('.js-record-region-msg');
    if (!subjectId || !select) return;
    btn.disabled = true;
    if (msgEl) msgEl.textContent = '正在保存...';
    try {
        const res = await apiFetch('/api/region-overrides/' + encodeURIComponent(subjectId), {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ region: select.value, bgm_title: bgmTitle }),
        });
        const text = (res && res.message) || '已保存制作地区纠正';
        if (msgEl) msgEl.textContent = text;
        if (typeof showAlert === 'function') showAlert(text, 'success');
        if (shouldRetry && recordId > 0 && typeof retrySync === 'function') {
            await retrySync(recordId);
        }
    } catch (e) {
        const errText = '保存失败：' + (e.message || '未知错误');
        if (msgEl) msgEl.textContent = errText;
        if (typeof showAlert === 'function') showAlert(errText, 'danger');
    } finally {
        btn.disabled = false;
    }
}

async function deleteRecordRegionOverride(btn) {
    const bar = btn && btn.closest('.record-region-override-bar');
    if (!bar) return;
    const subjectId = bar.dataset.subjectId || '';
    const msgEl = bar.querySelector('.js-record-region-msg');
    if (!subjectId) return;
    btn.disabled = true;
    if (msgEl) msgEl.textContent = '正在恢复...';
    try {
        const res = await apiFetch('/api/region-overrides/' + encodeURIComponent(subjectId), {
            method: 'DELETE',
        });
        const text = (res && res.message) || '已恢复自动识别';
        if (msgEl) msgEl.textContent = text;
        if (typeof showAlert === 'function') showAlert(text, 'success');
    } catch (e) {
        const errText = '恢复失败：' + (e.message || '未知错误');
        if (msgEl) msgEl.textContent = errText;
        if (typeof showAlert === 'function') showAlert(errText, 'warning');
    } finally {
        btn.disabled = false;
    }
}

// ========== 各 Bangumi 账号同步结果 ==========

function parseAccountResults(record) {
    const raw = record && record.account_results;
    if (!raw) return [];
    if (Array.isArray(raw)) return raw;
    try {
        const parsed = JSON.parse(raw);
        return Array.isArray(parsed) ? parsed : [];
    } catch (e) {
        return [];
    }
}

// 多账号时按账号拆分输入/输出块，沿用既有的 io-title + kv 框架，不另起独立分区。
// 无 account_results（旧记录）回退到通用渲染；ioKind 为 'input'（同步动作）或 'output'（同步结果）。
function renderAccountIoBlocks(results, step, ioKind) {
    if (!Array.isArray(results) || results.length === 0) {
        return renderStepInputsOutputs(step);
    }
    const inputs = (step.inputs && typeof step.inputs === 'object') ? step.inputs : {};
    const isOutput = ioKind === 'output';
    const iconCls = isOutput ? 'bi-box-arrow-right' : 'bi-box-arrow-in-right';
    const ioText = isOutput ? '输出' : '输入';
    const hasId = (v) => v !== undefined && v !== null && v !== '';
    const subjectId = inputs.subject_id;
    const episodeId = inputs.episode_id;

    return results.map((r) => {
        const isSuccess = r.status === 'success';
        const isIgnored = r.status === 'ignored';
        const accountName = r.username || r.section;
        const accountLabel = accountName ? `${accountName} 账号` : '其他账号';
        const primaryChip = r.primary
            ? '<span class="record-detail-modal__chip record-detail-modal__chip--type">首选</span>'
            : '';
        const statusCls = isSuccess
            ? 'record-detail-modal__chip--status-success'
            : (isIgnored
                ? 'record-detail-modal__chip--sub'
                : 'record-detail-modal__chip--status-error');
        const statusText = isSuccess ? '已同步' : (isIgnored ? '已跳过' : '同步失败');
        const chips = `${primaryChip}<span class="record-detail-modal__chip record-detail-modal__chip--status ${statusCls}">${statusText}</span>`;

        const kv = {};
        if (hasId(subjectId)) kv.subject_id = subjectId;
        if (hasId(episodeId)) kv.episode_id = episodeId;
        if (typeof r.mark_status === 'number') kv.mark_status = r.mark_status;
        // 消息仅在同步结果（输出）中展示，对应上游「同步结果」步骤的输出；
        // 同步动作（输入）不展示消息，保持两个步骤内容有区分。
        if (isOutput && r.message) kv.message = r.message;

        let html = `<div class="record-detail-step__io-title"><i class="bi ${iconCls}"></i>${escapeHtml(accountLabel)}${escapeHtml(ioText)}${chips}</div>`;
        html += renderPayloadKv(kv, COMMON_PAYLOAD_LABELS);
        return html;
    }).join('');
}

// ========== 耗时瀑布（仅在有步骤耗时可见时展示） ==========

function renderTimingWaterfall(trace) {
    const steps = Array.isArray(trace?.steps) ? trace.steps : [];
    if (steps.length === 0) {
        return '';
    }
    const rows = steps.map((s, i) => ({
        idx: i + 1,
        stage: s.stage,
        stageName: getStepDisplayName(s),
        status: s.status || 'unknown',
        elapsed: Math.max(0, Number(s.elapsed_ms) || 0),
    }));
    const sum = rows.reduce((acc, r) => acc + r.elapsed, 0);
    if (sum <= 0) {
        return '';
    }
    const totalMs = Math.max(getTraceTotalMs(trace), sum, 1);

    // 全部步骤都很快（无 warm 及以上）时瀑布没有信息量，直接隐藏；
    // 总览卡已展示总耗时与节奏评级
    const hasVisibleHeat = rows.some((r) => classifyStepHeat(r.elapsed, totalMs) !== '');
    if (!hasVisibleHeat) {
        return '';
    }

    const segments = rows.map((r) => {
        const pct = (r.elapsed / totalMs) * 100;
        const heat = classifyStepHeat(r.elapsed, totalMs) || 'normal';
        const shareText = `${pct.toFixed(0)}%`;
        return `<button type="button"
                class="record-detail-waterfall__seg record-detail-waterfall__seg--${heat}"
                style="width:${pct.toFixed(2)}%"
                onclick="jumpToRecordStep(${r.idx})"
                title="${escapeHtml(r.stageName)} · ${formatElapsedMs(r.elapsed)} · ${shareText}"
                aria-label="跳转到「${escapeHtml(r.stageName)}」，耗时 ${formatElapsedMs(r.elapsed)}"></button>`;
    }).join('');

    // 慢步骤图例：仅列出偏慢/严重的步骤，点击跳转
    const slowChips = rows
        .filter((r) => ['hot', 'critical'].includes(classifyStepHeat(r.elapsed, totalMs)))
        .map((r) => {
            const share = Math.round((r.elapsed / totalMs) * 100);
            const heat = classifyStepHeat(r.elapsed, totalMs);
            return `<button type="button"
                    class="record-detail-waterfall__slow-chip record-detail-waterfall__slow-chip--${heat}"
                    onclick="jumpToRecordStep(${r.idx})">
                <i class="bi bi-exclamation-triangle-fill"></i>
                ${escapeHtml(r.stageName)} ${formatElapsedMs(r.elapsed)} · ${share}%
            </button>`;
        }).join('');

    return `
        <section class="record-detail-waterfall">
            <header class="record-detail-waterfall__head">
                <h6 class="record-detail-waterfall__title"><i class="bi bi-stopwatch"></i>耗时分布</h6>
                <span class="record-detail-waterfall__total">总耗时 <strong>${formatElapsedMs(totalMs)}</strong></span>
            </header>
            <div class="record-detail-waterfall__bar" role="list">${segments}</div>
            ${slowChips ? `<div class="record-detail-waterfall__slow-list">${slowChips}</div>` : ''}
        </section>
    `;
}

// 耗时表点击跳转到对应步骤：展开目标卡片与所在分组后滚动高亮
function jumpToRecordStep(idx) {
    const target = document.getElementById(`record-step-${idx}`);
    if (!target) return;
    const card = target.querySelector('.record-detail-step__card');
    if (card && card.tagName === 'DETAILS') {
        card.open = true;
    }
    let parent = target.parentElement;
    while (parent) {
        if (parent.tagName === 'DETAILS') {
            parent.open = true;
        }
        parent = parent.parentElement;
    }
    const reduceMotion = window.prefersReducedMotion();
    target.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'center' });
    target.classList.remove('record-detail-step--flash');
    if (reduceMotion) return;
    void target.offsetWidth;
    target.classList.add('record-detail-step--flash');
}

// ========== KV 网格（替代单行横表：字段多时更可读） ==========

// 值格式化：布尔→是/否，空值→—，数组/对象→可读文本，subject_type→分类名，score/top_ratio→百分比
function formatPayloadValueHtml(key, value) {
    if (value === null || value === undefined || value === '') {
        return { html: '—', empty: true, text: '' };
    }
    if (typeof value === 'boolean') {
        const text = value ? '是' : '否';
        return { html: text, text };
    }
    if (typeof value === 'number') {
        if (key === 'subject_type') {
            const typeText = value === 2 ? '动画 (2)' : (value === 6 ? '三次元 (6)' : String(value));
            return { html: escapeHtml(typeText), text: typeText };
        }
        if (key === 'score' || key === 'top_ratio') {
            const text = `${(value * 100).toFixed(1)}%`;
            return { html: text, text };
        }
        const rounded = Math.round(value * 10000) / 10000;
        const text = String(rounded);
        return { html: text, text };
    }
    if (Array.isArray(value)) {
        if (value.length === 0) {
            return { html: '—', empty: true, text: '' };
        }
        const hasObject = value.some((item) => item && typeof item === 'object' && !Array.isArray(item));
        const text = hasObject
            ? value.map((item) => {
                if (item && typeof item === 'object' && !Array.isArray(item)) {
                    const who = item.username || item.section || '';
                    return item.reason
                        ? (who ? `${who}：${item.reason}` : String(item.reason))
                        : JSON.stringify(item);
                }
                return String(item);
            }).join('；')
            : value.map((item) => String(item)).join('、');
        return { html: escapeHtml(text), text };
    }
    if (typeof value === 'object') {
        const text = JSON.stringify(value);
        return { html: escapeHtml(text), text };
    }
    const str = String(value);
    if (key.endsWith('_url')) {
        return { html: `<a href="${escapeHtml(str)}" target="_blank" rel="noopener">${escapeHtml(str)}</a>`, text: str };
    }
    return { html: escapeHtml(str), text: str };
}

function renderPayloadKv(payload, labels) {
    if (!payload || typeof payload !== 'object') {
        return '';
    }
    const keys = Object.keys(payload);
    if (keys.length === 0) {
        return '';
    }
    const labelMap = labels || {};
    const cells = keys.map((k) => {
        const label = labelMap[k] || k;
        const v = payload[k];
        const { html, empty, text } = formatPayloadValueHtml(k, v);
        const displayLen = text !== undefined ? text.length : String(v).length;
        const wideCls = !empty && displayLen > 26 ? ' record-detail-kv__item--wide' : '';
        const emptyCls = empty ? ' record-detail-kv__value--empty' : '';
        return `<div class="record-detail-kv__item${wideCls}">
            <span class="record-detail-kv__label">${escapeHtml(label)}</span>
            <span class="record-detail-kv__value${emptyCls}">${html}</span>
        </div>`;
    }).join('');
    return `<div class="record-detail-kv">${cells}</div>`;
}

// receive step 输入字段：sync 开始时的输入
function renderReceiveInputKv(step) {
    if (!step || step.stage !== 'receive' || !step.processed_payload) {
        return '';
    }
    let html = renderPayloadKv(step.processed_payload, {
        source: '来源',
        user_name: '用户',
        title: '标题',
        ori_title: '原始标题',
        season: '季',
        episode: '集',
        media_type: '媒体类型',
        release_date: '发布日期',
        sync_action: '同步动作',
    });
    if (step.raw_payload && typeof step.raw_payload === 'object' && Object.keys(step.raw_payload).length > 0) {
        html += '<details class="mt-2 record-detail-raw-payload-details">'
            + '<summary class="small text-muted">驱动原始数据</summary>'
            + `<pre class="record-detail-raw-payload mb-0 mt-1">${escapeHtml(JSON.stringify(step.raw_payload, null, 2))}</pre>`
            + '</details>';
    }
    return html;
}

// result step 结果字段：状态/集数/链接/消息
function renderResultKv(step) {
    if (!step || step.stage !== 'result' || !step.processed_payload) {
        return '';
    }
    return renderPayloadKv(step.processed_payload, {
        status: '状态',
        episode: '集数',
        subject_id: '条目 ID',
        episode_id: '剧集 ID',
        subject_url: '条目链接',
        episode_url: '剧集链接',
        bgm_title: '番剧标题',
        message: '消息',
    });
}

// 通用结构化输入/输出字段标签（steps.inputs / steps.outputs 由管线统一记录）
const COMMON_PAYLOAD_LABELS = {
    subject_id: '条目 ID',
    episode_id: '剧集 ID',
    is_season_id: '是否季度 ID',
    is_season_matched_id: '季度 ID 可信',
    season: '季',
    episode: '集',
    target_episode: '目标集',
    media_type: '媒体类型',
    release_date: '发布日期',
    title: '标题',
    ori_title: '原始标题',
    normalized_title: '归一化标题',
    search_title: '搜索标题',
    premiere_date: '首播日期',
    start_date: '开始日期',
    end_date: '结束日期',
    subject_types: '条目类型',
    is_movie: '剧场版',
    changed: '是否变更',
    match_path: '命中路径',
    match_path_label: '命中路径描述',
    match_method: '匹配方式',
    match_method_detail: '匹配方式细节',
    match_stage: '匹配阶段',
    tmdb_id: 'TMDB ID',
    tmdb_start_episode: 'TMDB 起始集',
    is_archive_hit: 'archive 命中',
    mark_status: '标记状态',
    queued: '已入队',
    status: '状态',
    message: '消息',
    error: '错误',
    score: '置信度',
    total_candidates: '候选数',
    matched_title: '匹配标题',
    date_matched: '日期匹配',
    stripped_title: '剥离后缀标题',
    stripped_ori: '剥离后缀原标题',
    variants: '搜索变体',
    top_ratio: '首条相似度',
    // reselect 子步骤（改选）的结构化字段
    reselect_type: '改选类型',
    before_subject_id: '改选前条目 ID',
    before_name: '改选前标题',
    after_subject_id: '改选后条目 ID',
    after_name: '改选后标题',
    matched_variant_method: '命中变体',
    subject_url: '条目链接',
    episode_url: '剧集链接',
    bgm_title: '番剧标题',
    // subject_filter 步骤的结构化字段
    subject_type: '条目分类',
    detected_regions: '识别地区代码',
    detected_region_labels: '识别地区',
    detection_source: '识别依据来源',
    detection_evidence: '识别证据',
    custom_mapping_exempt: '自定义映射豁免',
    eligible_count: '放行账号数',
    skipped_count: '跳过账号数',
    skipped_accounts: '跳过账号明细',
};

// 命中路径 → 中文描述（对齐后端 _PATH_DETAIL）
const CROSS_SEASON_PATH_TEXT = {
    chain: '前传/续集链',
    franchise_archive: '同 IP 闭包（本地归档）',
    franchise_online: '同 IP 改编一跳（在线）',
};

// 结构化输入/输出：上一步进去了什么、这一步出来了什么
function renderStepInputsOutputs(step) {
    const inputs = (step.inputs && typeof step.inputs === 'object' && Object.keys(step.inputs).length > 0)
        ? step.inputs
        : null;
    const outputs = (step.outputs && typeof step.outputs === 'object' && Object.keys(step.outputs).length > 0)
        ? step.outputs
        : null;
    if (!inputs && !outputs) {
        return '';
    }
    let html = '';
    if (inputs) {
        html += `<div class="record-detail-step__io-title"><i class="bi bi-box-arrow-in-right"></i>输入</div>`;
        html += renderPayloadKv(inputs, COMMON_PAYLOAD_LABELS);
    }
    if (outputs) {
        const out = { ...outputs };
        if (out.match_path) {
            out.match_path = CROSS_SEASON_PATH_TEXT[out.match_path] || out.match_path;
        }
        html += `<div class="record-detail-step__io-title"><i class="bi bi-box-arrow-right"></i>输出</div>`;
        html += renderPayloadKv(out, COMMON_PAYLOAD_LABELS);
    }
    return html;
}

// episode_resolve step：展示输入→输出的集数解析变更过程
function renderEpisodeResolveKv(step) {
    if (!step || step.stage !== 'episode_resolve' || !step.processed_payload) {
        return '';
    }
    return renderPayloadKv(step.processed_payload, {
        input_subject_id: '输入条目 ID',
        input_is_season_id: '是否季度 ID',
        request_season: '请求季',
        request_episode: '请求集',
        media_type: '媒体类型',
        release_date: '发布日期',
        output_subject_id: '输出条目 ID',
        output_episode_id: '输出剧集 ID',
        changed: '是否变更',
        subject_url: '条目链接',
        episode_url: '剧集链接',
        error: '错误',
    });
}

// cross_season step：展示跨季链/同 IP 改编查找的变更过程
function renderCrossSeasonKv(step) {
    if (!step || step.stage !== 'cross_season' || !step.processed_payload) {
        return '';
    }
    const pathText = CROSS_SEASON_PATH_TEXT[step.processed_payload.match_path] || '';
    const payload = { ...step.processed_payload };
    if (pathText) {
        payload.match_path = pathText;
    }
    return renderPayloadKv(payload, {
        input_subject_id: '输入条目 ID',
        output_subject_id: '输出条目 ID',
        output_episode_id: '输出剧集 ID',
        target_episode: '目标集',
        changed: '是否变更',
        match_path: '命中路径',
        subject_url: '条目链接',
        episode_url: '剧集链接',
        error: '错误',
    });
}

// step.error_detail 异常详情（status=error 时默认展开）
function renderStepErrorDetail(detail, defaultOpen) {
    if (!detail) return '';
    const type = escapeHtml(detail.type || '');
    const message = escapeHtml(detail.message || '');
    const traceback = detail.traceback || '';
    const openAttr = defaultOpen ? ' open' : '';
    let html = `<details class="record-detail-error-detail record-detail-subpanel record-detail-subpanel--error mt-1"${openAttr}>
        <summary class="record-detail-subpanel__summary record-detail-subpanel__summary--error"><i class="bi bi-bug-fill"></i>异常详情：${type}</summary>
        <div class="mt-1 small">
            <div class="text-danger"><strong>${type}</strong>: ${message}</div>`;
    if (traceback) {
        html += `<pre class="record-detail-traceback mt-1 mb-0">${escapeHtml(traceback)}</pre>`;
    }
    html += '</div></details>';
    return html;
}

// step.request_params 实际发送的搜索参数
function renderStepRequestParams(params) {
    if (!params) return '';
    const mediaTypeLabel = (t) => {
        const map = { episode: '剧集', movie: '剧场版', ova: 'OVA', oad: 'OAD', real_action: '三次元' };
        return map[t] || t || '-';
    };
    const subjectTypes = Array.isArray(params.subject_types)
        ? params.subject_types.join(', ')
        : (params.subject_types || '');
    const items = [
        { icon: 'bi-tag', label: '搜索标题', value: params.title, wide: true },
        { icon: 'bi-translate', label: '原始标题', value: params.ori_title, wide: true },
        { icon: 'bi-calendar3', label: '发布日期', value: params.premiere_date },
        { icon: 'bi-film', label: '媒体类型', value: params.media_type ? mediaTypeLabel(params.media_type) : '' },
        { icon: 'bi-collection-play', label: '季度', value: params.season },
        { icon: 'bi-filter-circle', label: 'subject_types', value: subjectTypes, mono: true },
    ].filter((it) => it.value !== null && it.value !== undefined && it.value !== '');
    if (items.length === 0) return '';
    const cells = items.map((it) => {
        const wideCls = it.wide ? ' record-detail-step__kv--wide' : '';
        const monoCls = it.mono ? ' record-detail-step__kv--mono' : '';
        return `
            <div class="record-detail-step__kv${wideCls}${monoCls}">
                <span class="record-detail-step__kv-label"><i class="bi ${it.icon}"></i>${escapeHtml(it.label)}</span>
                <span class="record-detail-step__kv-value">${escapeHtml(String(it.value))}</span>
            </div>`;
    }).join('');
    return `<details class="record-detail-request-params record-detail-subpanel mt-1">
        <summary class="record-detail-subpanel__summary"><i class="bi bi-arrow-up-right-square"></i>搜索参数</summary>
        <div class="record-detail-step__kv-grid">${cells}</div>
    </details>`;
}

// step.api_response_summary API 返回质量摘要
function renderStepApiResponseSummary(summary) {
    if (!summary) return '';
    const total = summary.total_candidates ?? 0;
    const archiveHit = summary.is_archive_hit;
    const firstId = summary.first_subject_id;
    const firstName = summary.first_name_cn || summary.first_name || '';
    const sourceBadge = archiveHit
        ? '<span class="record-detail-step__pill record-detail-step__pill--archive"><i class="bi bi-database-fill"></i>archive 短路</span>'
        : '<span class="record-detail-step__pill record-detail-step__pill--api"><i class="bi bi-cloud-fill"></i>API</span>';
    const totalBadge = `<span class="record-detail-step__pill record-detail-step__pill--count">候选 <strong>${total}</strong></span>`;
    const firstLink = firstId
        ? `<a href="https://bgm.tv/subject/${escapeHtml(String(firstId))}" target="_blank" rel="noopener" class="record-detail-step__pill record-detail-step__pill--link"><i class="bi bi-link-45deg"></i>${escapeHtml(firstName || String(firstId))}</a>`
        : '<span class="record-detail-step__pill record-detail-step__pill--muted">无候选</span>';
    return `<details class="record-detail-api-summary record-detail-subpanel mt-1">
        <summary class="record-detail-subpanel__summary"><i class="bi bi-graph-up"></i>API 返回摘要</summary>
        <div class="record-detail-step__pills">${totalBadge}${sourceBadge}${firstLink}</div>
    </details>`;
}

// ========== 步骤时间线 ==========

// 单步耗时 chip：热度着色，hot/critical 带警示图标
function renderStepTimeChip(elapsedMs, totalMs) {
    const elapsed = Math.max(0, Number(elapsedMs) || 0);
    const heat = classifyStepHeat(elapsed, totalMs);
    const share = totalMs > 0 ? Math.round((elapsed / totalMs) * 100) : 0;
    const heatCls = heat ? ` record-detail-step__time--${heat}` : '';
    const icon = ['hot', 'critical'].includes(heat)
        ? '<i class="bi bi-exclamation-triangle-fill"></i>'
        : '<i class="bi bi-stopwatch"></i>';
    const title = totalMs > 0 ? ` title="占总耗时 ${share}%"` : '';
    return `<span class="record-detail-step__time${heatCls}"${title}>${icon}${formatElapsedMs(elapsed)}</span>`;
}

// 慢步骤说明（hot/critical 时展示占比）
function renderStepSlowNote(elapsedMs, totalMs) {
    const elapsed = Math.max(0, Number(elapsedMs) || 0);
    const heat = classifyStepHeat(elapsed, totalMs);
    if (!['hot', 'critical'].includes(heat)) {
        return '';
    }
    const share = totalMs > 0 ? Math.round((elapsed / totalMs) * 100) : 0;
    const label = heat === 'critical' ? '耗时严重' : '耗时偏高';
    return `
        <div class="record-detail-step__slow-note record-detail-step__slow-note--${heat}">
            <i class="bi bi-speedometer2"></i>
            ${label}：本步 ${formatElapsedMs(elapsed)}，约占总耗时 ${share}%，通常是网络请求或 Bangumi API 响应耗时
        </div>`;
}

// 步骤详细内容（折叠区内）：异常 / 搜索参数 / API 摘要 / 候选 / 输入输出
function renderStepDetailContent(step, status, elapsed, totalMs, opts) {
    const hasStructuredIO = !!(step.inputs && Object.keys(step.inputs).length > 0)
        || !!(step.outputs && Object.keys(step.outputs).length > 0);

    let body = '';

    // 慢步骤提示
    body += renderStepSlowNote(elapsed, totalMs);

    // 异常详情（error 时默认展开）
    if (step.error_detail) {
        body += renderStepErrorDetail(step.error_detail, status === 'error');
    }

    // 搜索参数 / API 返回摘要
    if (step.request_params) {
        body += renderStepRequestParams(step.request_params);
    }
    if (step.api_response_summary) {
        body += renderStepApiResponseSummary(step.api_response_summary);
    }

    // receive step：渲染 sync 开始时的输入字段
    if (step.stage === 'receive') {
        body += renderReceiveInputKv(step);
    }

    // 候选列表（多行数据保留表格）
    if (step.candidates && step.candidates.length > 0) {
        body += renderMatchCandidatesTable(step.candidates);
    }

    // 结构化输入/输出；按账号拆分为多条 io 块沿用既有的 io-title + kv 框架，不另起独立分区；
    // 无 account_results（旧记录）回退到通用渲染。
    const accountResults = (opts && Array.isArray(opts.accountResults)) ? opts.accountResults : [];
    const useAccountIo = (step.stage === 'sync_action' || step.stage === 'result')
        && accountResults.length > 0;
    if (hasStructuredIO) {
        if (useAccountIo) {
            const ioKind = step.stage === 'result' ? 'output' : 'input';
            body += renderAccountIoBlocks(accountResults, step, ioKind);
        } else {
            body += renderStepInputsOutputs(step);
        }
    } else {
        if (step.stage === 'episode_resolve') {
            body += renderEpisodeResolveKv(step);
        }
        if (step.stage === 'cross_season') {
            body += renderCrossSeasonKv(step);
        }
        if (step.stage === 'result') {
            if (useAccountIo) {
                body += renderAccountIoBlocks(accountResults, step, 'output');
            } else {
                body += renderResultKv(step);
            }
        }
    }

    return body;
}

// 单个步骤卡片：摘要行（阶段 + 状态 + reason + 耗时）常显，详情折叠；
// error / low_confidence / 慢步骤默认展开
function renderStepCard(step, idx, totalMs, opts) {
    const options = opts || {};
    const nested = !!options.nested;
    const seen = options.seen;
    const status = step.status || 'unknown';
    const meta = getStepStatusMeta(status, step.stage);
    const stageName = getStepDisplayName(step);
    const elapsed = Math.max(0, Number(step.elapsed_ms) || 0);
    const heat = classifyStepHeat(elapsed, totalMs);

    const detailHtml = renderStepDetailContent(step, status, elapsed, totalMs, options);
    const expandable = !!detailHtml.trim();
    const autoOpen = expandable
        && (status === 'error' || status === 'low_confidence' || ['hot', 'critical'].includes(heat));

    // 摘要行右侧：subject 链接 / 置信度 / 候选数 / 耗时 / 折叠箭头
    // 同一条记录里相邻步骤常带着同一个 subject/ep（匹配 → 解析 → 提交 → 结果），
    // 只在首次出现时挂链接，后面步骤只留状态，避免四行重复。
    let headMeta = '';
    const subjectKey = step.subject_id ? String(step.subject_id) : '';
    const showSubject = !!subjectKey && !(seen && seen.subjects && seen.subjects.has(subjectKey));
    if (showSubject && seen && seen.subjects) {
        seen.subjects.add(subjectKey);
    }
    if (showSubject) {
        headMeta += `<a href="https://bgm.tv/subject/${escapeHtml(String(step.subject_id))}" target="_blank" rel="noopener" class="record-detail-step__subject" title="在 Bangumi 查看条目" onclick="event.stopPropagation()">`
            + `<i class="bi bi-collection"></i>subject/${escapeHtml(String(step.subject_id))}</a>`;
    }
    // ep 链接取自各 step 既有 JSON（outputs.episode_id 优先，回退 inputs.episode_id），
    // 不依赖单独字段，老记录同样可显示
    const stepEpId = (step.outputs && step.outputs.episode_id)
        || (step.inputs && step.inputs.episode_id)
        || null;
    const episodeKey = stepEpId ? String(stepEpId) : '';
    const showEpisode = !!episodeKey && !(seen && seen.episodes && seen.episodes.has(episodeKey));
    if (showEpisode && seen && seen.episodes) {
        seen.episodes.add(episodeKey);
    }
    if (showEpisode) {
        headMeta += `<a href="https://bgm.tv/ep/${escapeHtml(episodeKey)}" target="_blank" rel="noopener" class="record-detail-step__ep-link" title="在 Bangumi 查看剧集" onclick="event.stopPropagation()">`
            + `<i class="bi bi-play-circle"></i>ep/${escapeHtml(episodeKey)}</a>`;
    }
    if (step.candidates && step.candidates.length > 0) {
        headMeta += `<span class="record-detail-step__cand-count">候选 ${step.candidates.length}</span>`;
    }

    // 说明文字与总览卡 message 相同的（典型是「同步结果」步骤）不再重复一遍
    const reasonText = normalizeRecordText(step.reason);
    const reasonHtml = reasonText && reasonText !== options.heroMessage
        ? `<span class="record-detail-step__reason">${escapeHtml(reasonText)}</span>`
        : '';

    const headInner = `
            <span class="record-detail-step__head-line">
                <strong class="record-detail-step__name">${escapeHtml(stageName)}</strong>
                <span class="record-detail-step__badge record-detail-step__badge--${status}"><i class="bi ${meta.icon}"></i>${escapeHtml(meta.label)}</span>
                ${headMeta}
                <span class="record-detail-step__tail">
                    ${renderStepTimeChip(elapsed, totalMs)}
                    <i class="bi bi-chevron-down record-detail-step__chevron${expandable ? '' : ' record-detail-step__chevron--ghost'}" aria-hidden="true"></i>
                </span>
            </span>
            ${reasonHtml}`;

    const slowCls = ['hot', 'critical'].includes(heat) ? ` record-detail-step--slow-${heat}` : '';
    const nestedCls = nested ? ' record-detail-step--nested' : '';

    const stepIndex = Math.min(Math.max(idx - 1, 0), 8);
    let html = `<article class="record-detail-step record-detail-step--${status}${nestedCls}${slowCls}" id="record-step-${idx}" tabindex="-1" style="--step-i:${stepIndex}">`;
    if (!nested) {
        html += '<div class="record-detail-step__rail" aria-hidden="true">';
        if (status === 'skipped') {
            // 跳过步骤不占序号：换成空心节点 + 跳过图标，和常规步骤一眼区分
            html += '<span class="record-detail-step__index record-detail-step__index--skipped">'
                + '<i class="bi bi-skip-forward"></i></span>';
        } else {
            html += `<span class="record-detail-step__index">${idx}</span>`;
        }
        if (!options.isLast) {
            html += '<span class="record-detail-step__line"></span>';
        }
        html += '</div>';
    } else {
        html += `<span class="record-detail-step__dot record-detail-step__dot--${status}" aria-hidden="true"></span>`;
    }

    if (expandable) {
        html += `<details class="record-detail-step__card"${autoOpen ? ' open' : ''}>`;
        html += `<summary class="record-detail-step__head">${headInner}</summary>`;
        html += `<div class="record-detail-step__content">${detailHtml}</div>`;
        html += '</details>';
    } else {
        // 无附加信息：不可折叠的简洁卡片
        html += `<div class="record-detail-step__card record-detail-step__card--plain">`;
        html += `<header class="record-detail-step__head">${headInner}</header>`;
        html += '</div>';
    }
    html += '</article>';
    return html;
}

// bgm_search 子管线分组：连续的 api_search_* 子步骤折叠为一个分组展示
function renderSubPipelineGroup(subSteps, startIdx, totalMs, heroMessage) {
    const errorStep = subSteps.find((s) => s.status === 'error');
    const hitStep = subSteps.find((s) => s.status === 'hit');
    let outcomeCls = 'muted';
    let outcomeText = '未命中';
    if (errorStep) {
        outcomeCls = 'error';
        outcomeText = `${getPipelineStageName(errorStep.stage)}出错`;
    } else if (hitStep) {
        outcomeCls = 'hit';
        outcomeText = `${getPipelineStageName(hitStep.stage)}命中`;
    }

    const shouldOpen = subSteps.some((s) => s.status === 'error'
        || ['hot', 'critical'].includes(classifyStepHeat(s.elapsed_ms, totalMs)));

    const groupSeen = { subjects: new Set(), episodes: new Set() };
    const inner = subSteps
        .map((s, k) => renderStepCard(s, startIdx + k + 1, totalMs, { nested: true, seen: groupSeen, heroMessage }))
        .join('');

    return `
        <details class="record-detail-subgroup"${shouldOpen ? ' open' : ''}>
            <summary class="record-detail-subgroup__head">
                <i class="bi bi-diagram-2"></i>
                <span class="record-detail-subgroup__title">API 搜索内部流程</span>
                <span class="record-detail-subgroup__count">${subSteps.length} 步</span>
                <span class="record-detail-subgroup__outcome record-detail-subgroup__outcome--${outcomeCls}">${escapeHtml(outcomeText)}</span>
                <i class="bi bi-chevron-down record-detail-subgroup__chevron" aria-hidden="true"></i>
            </summary>
            <div class="record-detail-subgroup__steps">${inner}</div>
        </details>
    `;
}

// 匹配失败引导横幅
function renderMatchFailureBanner(record) {
    const mapTitle = encodeURIComponent(record.title || '');
    const mapSeason = record.season || 1;
    return `
        <div class="record-detail-banner record-detail-banner--warn">
            <i class="bi bi-exclamation-triangle-fill"></i>
            <span class="flex-grow-1">未匹配到 Bangumi 条目，可添加自定义映射解决</span>
            <a href="${appUrl('/mappings')}?title=${mapTitle}&season=${mapSeason}" class="record-detail-banner__action">
                前往映射 <i class="bi bi-arrow-up-right"></i>
            </a>
        </div>
    `;
}

// 流水线渲染：总览 + 耗时瀑布 + 步骤时间线（子管线步骤分组折叠）
function renderPipelineHtml(record, trace) {
    if (!trace) {
        let noTraceHtml = renderRecordHero(record, trace);
        if (isMatchFailure(record, trace)) {
            noTraceHtml += renderMatchFailureBanner(record);
        }
        noTraceHtml += `
            <p class="record-detail-empty-hint mb-0">
                无匹配追踪数据（可能为旧版记录），可在
                <a href="${appUrl('/debug')}">调试工具</a> 中测试匹配。
            </p>
        `;
        return noTraceHtml;
    }

    if (!trace.steps || trace.steps.length === 0) {
        let emptyStepsHtml = renderRecordHero(record, trace);
        if (isMatchFailure(record, trace)) {
            emptyStepsHtml += renderMatchFailureBanner(record);
        }
        emptyStepsHtml += '<p class="record-detail-empty-hint mb-0">匹配追踪为空，无步骤数据。</p>';
        return emptyStepsHtml;
    }

    const steps = trace.steps;
    const totalMs = getTraceTotalMs(trace);

    let html = renderRecordHero(record, trace);
    // 首屏先给结论、原因与可执行操作，再进入耗时瀑布与步骤时间线
    if (isMatchFailure(record, trace)) {
        html += renderMatchFailureBanner(record);
    }
    // 各账号结果按账号拆分输入/输出块，随同步动作/同步结果步骤在既有框架内展示，不单独成块
    const accountResults = parseAccountResults(record);
    html += renderTimingWaterfall(trace);

    // 顶层条目列表（含分组占位），用于计算连接线是否收尾
    const topLevel = [];
    let i = 0;
    while (i < steps.length) {
        if (isSubPipelineStep(steps[i])) {
            let j = i;
            while (j < steps.length && isSubPipelineStep(steps[j])) {
                j++;
            }
            topLevel.push({ type: 'group', from: i, to: j });
            i = j;
        } else {
            topLevel.push({ type: 'step', index: i });
            i++;
        }
    }

    html += '<div class="record-detail-steps">';
    const heroMessage = normalizeRecordText(record.message || (trace && trace.final_message));
    const seen = { subjects: new Set(), episodes: new Set() };
    topLevel.forEach((item, k) => {
        const isLast = k === topLevel.length - 1;
        if (item.type === 'group') {
            const subSteps = steps.slice(item.from, item.to);
            const groupHtml = renderSubPipelineGroup(subSteps, item.from, totalMs, heroMessage);
            if (isLast) {
                html += groupHtml;
            } else {
                html += `<div class="record-detail-steps__group-slot">${groupHtml}</div>`;
            }
        } else {
            html += renderStepCard(steps[item.index], item.index + 1, totalMs, { isLast, accountResults, seen, heroMessage });
        }
    });
    html += '</div>';

    return html;
}

// ========== 弹窗头部（保持轻量：身份事实 chips） ==========

function getRecordEpisodeLabel(record) {
    const isMovie = (record.media_type || 'episode').toLowerCase() === 'movie';
    if (isMovie) {
        return '剧场版';
    }
    return `S${String(record.season || 0).padStart(2, '0')}E${String(record.episode || 0).padStart(2, '0')}`;
}

// 头部封面：只在有 subject_id 时请求，取不到就整块收起，不留空框
const _recordPosterCache = {};

function setRecordPoster(subjectId) {
    const box = document.getElementById('record-detail-modal-poster');
    if (!box) {
        return;
    }
    const img = box.querySelector('img');
    const sid = subjectId ? String(subjectId) : '';
    box.dataset.subjectId = sid;
    if (!sid) {
        box.classList.add('d-none');
        return;
    }
    if (_recordPosterCache[sid]) {
        img.src = _recordPosterCache[sid];
        box.classList.remove('d-none');
        return;
    }
    box.classList.add('d-none');
    apiFetch(`/api/bgm/subjects/${encodeURIComponent(sid)}/poster`)
        .then(function (res) {
            // 期间可能已经切到别的记录，回来晚了就不覆盖
            if (!res || !res.url || box.dataset.subjectId !== sid) {
                return;
            }
            _recordPosterCache[sid] = res.url;
            img.src = res.url;
            box.classList.remove('d-none');
        })
        .catch(function () {});
}

function updateRecordDetailModalChrome(record) {
    const headerEl = document.getElementById('record-detail-modal-header');
    const titleEl = document.getElementById('record-detail-modal-title');
    const subtitleEl = document.getElementById('record-detail-modal-subtitle');
    const retryBtn = document.getElementById('record-detail-retry-btn');
    const helpLink = document.querySelector('.record-detail-modal__help');

    setRecordPoster(record.subject_id);
    const displayTitle = record.bgm_title || record.title || '同步记录';
    const epLabel = getRecordEpisodeLabel(record);
    const statusChrome = {
        success: 'record-detail-modal__header--success',
        error: 'record-detail-modal__header--error',
        ignored: 'record-detail-modal__header--warning',
        retried: 'record-detail-modal__header--success',
    };
    const statusClass = statusChrome[record.status] || '';

    if (titleEl) {
        titleEl.innerHTML = `${escapeHtml(displayTitle)}<span class="text-muted fw-normal"> · ${epLabel}</span>`;
    }

    if (subtitleEl) {
        const parts = [
            `<span>${escapeHtml(record.timestamp || '')}</span>`,
            renderSourceBadge(record.source),
        ];
        const runId = (record.run_id || '').trim();
        if (runId) {
            parts.push(
                `<a class="record-detail-modal__chip record-detail-modal__chip--link" ` +
                `href="${appUrl('/logs')}?run_id=${encodeURIComponent(runId)}">` +
                `<i class="bi bi-card-list"></i> 同步日志</a>`
            );
        }
        // 不用「·」分隔：窄屏换行时会剩下一个孤零零的点，靠间距区分就够了
        subtitleEl.innerHTML = parts.join('');
    }

    if (headerEl) {
        headerEl.classList.remove(
            'record-detail-modal__header--error',
            'record-detail-modal__header--success',
            'record-detail-modal__header--warning',
        );
        if (statusClass) {
            headerEl.classList.add(statusClass);
        }
    }

    if (retryBtn) {
        const showRetry = record.status !== 'success';
        retryBtn.classList.toggle('d-none', !showRetry);
        retryBtn.onclick = function() {
            retrySync(record.id);
        };
    }

    if (helpLink) {
        const showHelp = record.status !== 'success';
        helpLink.classList.toggle('d-none', !showHelp);
        helpLink.classList.toggle('d-inline-flex', showHelp);
    }
}

// 弹窗头部核心信息 chips（仅展示 modal-title 里没有的字段）
// 详情弹窗的胶囊只有一层：颜色区分召回方式，副信息用虚线胶囊
function renderToneChip(tone, innerHtml) {
    return (
        `<span class="record-detail-modal__chip record-detail-modal__chip--match ` +
        `record-detail-modal__chip--match-${tone || 'secondary'}">${innerHtml}</span>`
    );
}

function renderSubChip(text) {
    return `<span class="record-detail-modal__chip record-detail-modal__chip--sub">${escapeHtml(text)}</span>`;
}

function renderPipelineSummaryChips(record, trace) {
    const t = trace || {};
    const mediaType = t.request_media_type || record.media_type || 'episode';

    // 季集写在标题里；条目/单集/置信度在下面的流水线各步骤里都有，头部不再重复，
    // 这里只留「什么类型 + 怎么匹配上的」这两条标题里没有的事实
    const chips = [];

    // 媒体类型
    chips.push(`<span class="record-detail-modal__chip record-detail-modal__chip--type">${escapeHtml(getMediaTypeLabel(mediaType))}</span>`);

    // 匹配方式：粗粒度 final_match_method + 细粒度 final_match_method_detail
    // （召回方式）与 final_episode_path_detail（跨季路径，新字段）
    // 优先取 trace（更准确，重试成功后会回写），回退 record.match_method
    const matchMethod = t.final_match_method || record.match_method || '';
    // 旧记录可能把跨季路径混装在 final_match_method_detail 里，
    // 此时按前缀识别并归入「跨季路径」展示，避免重复/错位渲染。
    const rawDetail = t.final_match_method_detail || '';
    const legacyCross = typeof rawDetail === 'string' && rawDetail.indexOf('cross_season_') === 0;
    const matchMethodDetail = legacyCross ? '' : rawDetail;
    const episodePathDetail = t.final_episode_path_detail || (legacyCross ? rawDetail : '');
    if (matchMethod) {
        const [methodTone, methodLabel] = window.getMatchMethodMeta(matchMethod);
        chips.push(renderToneChip(methodTone, escapeHtml(methodLabel)));
        if (matchMethodDetail) {
            const [, detailLabel] = window.getMatchDetailMeta(matchMethodDetail);
            chips.push(renderSubChip(detailLabel));
        }
    }
    // 跨季路径独立成 chip（仅跨季回退命中时有值）
    if (episodePathDetail) {
        const [pathTone, pathLabel] = window.getEpisodePathMeta(episodePathDetail);
        chips.push(
            renderToneChip(pathTone, `<i class="bi bi-signpost-split"></i>${escapeHtml(pathLabel)}`)
        );
    }

    return `<div class="record-detail-modal__chips">${chips.join('')}</div>`;
}

function setRecordSummaryHtml(record, trace) {
    const head = document.getElementById('record-detail-modal-summary');
    if (head) {
        head.innerHTML = renderPipelineSummaryChips(record, trace);
    }
}

// ========== 弹窗加载流程 ==========

function renderRecordDetailLoading() {
    return `
        <div class="record-detail-loading" aria-busy="true">
            <span class="spinner-border spinner-border-sm" role="status" aria-hidden="true"></span>
            <span>正在加载匹配详情…</span>
        </div>
    `;
}

let _recordDetailModal = null;
let _recordDetailRequestSerial = 0;
let _recordDetailCurrentId = null;
// 'none' 未关联历史 | 'pushed' 从列表打开（写一次历史）| 'history' 由 popstate 打开 | 'deep' 深链打开
let _recordDetailHistoryMode = 'none';
let _recordDetailSuppressHistoryOnHide = false;

function getRecordDetailModal() {
    const modalEl = document.getElementById('recordDetailModal');
    if (!modalEl) {
        return null;
    }
    if (!_recordDetailModal) {
        _recordDetailModal = new bootstrap.Modal(modalEl);
    }
    return _recordDetailModal;
}

function isRecordDetailModalShown() {
    const modalEl = document.getElementById('recordDetailModal');
    return Boolean(modalEl && modalEl.classList.contains('show'));
}

function isRecordsListPath() {
    return /\/records\/?$/.test(window.location.pathname);
}

function recordDetailOpenUrl(recordId) {
    const url = new URL(window.location.href);
    url.searchParams.set('open', String(recordId));
    return url.pathname + `?${url.searchParams.toString()}` + url.hash;
}

function recordDetailCleanUrl() {
    const url = new URL(window.location.href);
    url.searchParams.delete('open');
    url.searchParams.delete('tab');
    const search = url.searchParams.toString();
    return url.pathname + (search ? `?${search}` : '') + url.hash;
}

function recordDetailStateWith(state, recordId) {
    const next = Object.assign({}, state && typeof state === 'object' ? state : {});
    next.recordDetail = recordId;
    return next;
}

function clearRecordDetailHistoryState() {
    const state = Object.assign({}, history.state && typeof history.state === 'object' ? history.state : {});
    delete state.recordDetail;
    history.replaceState(Object.keys(state).length ? state : null, '', recordDetailCleanUrl());
}

/**
 * 详情历史：
 * - 从列表打开：pushState 一次（带 open 参数），关闭时 history.back()；
 * - 详情已打开时切换记录：replaceState 替换当前条目，不重复写历史；
 * - 深链 ?open=：不 push，仅 replaceState 标记，关闭时清掉 open/tab 留在列表；
 * - popstate 打开（前进/后退）：不再写入历史，关闭时回到来源条目。
 */
function setRecordDetailHistory(recordId, opts) {
    const options = opts || {};
    const existing = _recordDetailCurrentId !== null;
    if (options.fromHistory) {
        return 'history';
    }
    if (existing && _recordDetailHistoryMode !== 'none') {
        history.replaceState(recordDetailStateWith(history.state, recordId), '', recordDetailOpenUrl(recordId));
        return _recordDetailHistoryMode;
    }
    if (options.fromDeepLink) {
        history.replaceState(recordDetailStateWith(history.state, recordId), '', recordDetailOpenUrl(recordId));
        return 'deep';
    }
    if (isRecordsListPath()) {
        const state = recordDetailStateWith(history.state, recordId);
        state.recordsList = true;
        state.scrollY = Math.round(window.scrollY || 0);
        history.pushState(state, '', recordDetailOpenUrl(recordId));
        return 'pushed';
    }
    return 'none';
}

function onRecordDetailPopState(event) {
    const state = (event && event.state) || {};
    if (state.recordDetail) {
        const rid = parseInt(state.recordDetail, 10);
        if (!isNaN(rid) && rid > 0) {
            const params = new URLSearchParams(window.location.search);
            showRecordDetail(rid, {
                fromHistory: true,
                scrollToMatch: params.get('tab') === 'match',
            });
        }
        return;
    }
    // 回到列表：关闭弹窗，但不再操作历史
    _recordDetailHistoryMode = 'none';
    _recordDetailCurrentId = null;
    _recordDetailRequestSerial++;
    if (isRecordDetailModalShown()) {
        _recordDetailSuppressHistoryOnHide = true;
        const modal = getRecordDetailModal();
        if (modal) modal.hide();
    }
}

function onRecordDetailHidden() {
    // 关闭后丢弃在途请求，避免弹窗关掉又被迟到的响应重新打开
    _recordDetailRequestSerial++;
    if (_recordDetailSuppressHistoryOnHide) {
        _recordDetailSuppressHistoryOnHide = false;
        _recordDetailCurrentId = null;
        _recordDetailHistoryMode = 'none';
        return;
    }
    const mode = _recordDetailHistoryMode;
    _recordDetailHistoryMode = 'none';
    _recordDetailCurrentId = null;
    if (mode === 'pushed' || mode === 'history') {
        if (history.state && history.state.recordDetail) {
            history.back();
        }
    } else if (mode === 'deep') {
        clearRecordDetailHistoryState();
    }
}

function initRecordDetailHistory() {
    const modalEl = document.getElementById('recordDetailModal');
    if (modalEl && !modalEl.dataset.recordDetailHistoryBound) {
        modalEl.dataset.recordDetailHistoryBound = '1';
        modalEl.addEventListener('hidden.bs.modal', onRecordDetailHidden);
    }
    window.addEventListener('popstate', onRecordDetailPopState);
}

function loadMatchTraceContent(record) {
    const pipelineContent = document.getElementById('record-pipeline-content');
    if (!pipelineContent) {
        return;
    }

    // 记录详情接口已经返回 match_trace；直接复用，避免再次请求同一行的 trace。
    const trace = parseRecordMatchTrace(record);
    setRecordSummaryHtml(record, trace);
    pipelineContent.innerHTML = renderPipelineHtml(record, trace);
}

function renderRecordDetailError(message, recordId) {
    return `
        <div class="record-detail-error-state" role="alert">
            <span class="record-detail-error-state__icon"><i class="bi bi-exclamation-triangle-fill" aria-hidden="true"></i></span>
            <div class="record-detail-error-state__title">加载记录 #${escapeHtml(recordId)} 的详情失败</div>
            <div class="record-detail-error-state__text">${escapeHtml(message || '网络或服务暂时不可用')}，请检查网络后重试，或关闭弹窗稍后再试。</div>
            <button type="button" class="btn btn-sm btn-outline-primary" onclick="retryRecordDetail(${Number(recordId)})">
                <i class="bi bi-arrow-clockwise me-1" aria-hidden="true"></i>重新加载详情
            </button>
        </div>
    `;
}

function updateRecordDetailErrorChrome(recordId) {
    const titleEl = document.getElementById('record-detail-modal-title');
    const subtitleEl = document.getElementById('record-detail-modal-subtitle');
    const summaryEl = document.getElementById('record-detail-modal-summary');
    const posterEl = document.getElementById('record-detail-modal-poster');
    const retryBtn = document.getElementById('record-detail-retry-btn');
    const helpLink = document.querySelector('.record-detail-modal__help');
    if (titleEl) titleEl.textContent = `同步记录 #${recordId}`;
    if (subtitleEl) subtitleEl.innerHTML = '';
    if (summaryEl) summaryEl.innerHTML = '';
    if (posterEl) posterEl.classList.add('d-none');
    if (retryBtn) retryBtn.classList.add('d-none');
    if (helpLink) {
        helpLink.classList.add('d-none');
        helpLink.classList.remove('d-inline-flex');
    }
}

function retryRecordDetail(recordId) {
    const rid = parseInt(recordId, 10);
    if (!rid || rid <= 0) return;
    // 同一记录重试：复用已有打开状态 / 历史条目，不重复写入
    showRecordDetail(rid);
}

async function showRecordDetail(recordId, options) {
    const rid = parseInt(recordId, 10) || 0;
    const requestSerial = ++_recordDetailRequestSerial;
    const opts = typeof options === 'string'
        ? { scrollToMatch: options === 'match' }
        : (options || {});

    const modal = getRecordDetailModal();
    if (!modal) {
        showAlert('详情弹窗不可用', 'danger');
        return;
    }

    const pipelineContent = document.getElementById('record-pipeline-content');
    if (!pipelineContent) {
        showAlert('详情弹窗不可用', 'danger');
        return;
    }

    // 切换记录时保留旧内容并标记忙碌，等新数据回来再替换
    if (_recordDetailCurrentId !== null) {
        pipelineContent.classList.add('record-detail-content--loading');
        pipelineContent.setAttribute('aria-busy', 'true');
    }

    try {
        const result = await apiFetch(`/api/records/${rid}`, { method: 'GET' });
        if (requestSerial !== _recordDetailRequestSerial) return;

        if (result.status !== 'success' || !result.data) {
            throw new Error('获取记录数据失败');
        }

        const record = result.data;
        _recordDetailHistoryMode = setRecordDetailHistory(rid, opts);
        _recordDetailCurrentId = rid;
        pipelineContent.classList.remove('record-detail-content--loading');
        pipelineContent.removeAttribute('aria-busy');

        const embeddedTrace = parseRecordMatchTrace(record);
        updateRecordDetailModalChrome(record);
        setRecordSummaryHtml(record, embeddedTrace);
        pipelineContent.innerHTML = renderRecordDetailLoading();
        modal.show();
        loadMatchTraceContent(record);

        if (opts.scrollToMatch) {
            const pipelineSection = document.getElementById('record-pipeline-content');
            if (pipelineSection) {
                const reduceMotion = window.prefersReducedMotion();
                pipelineSection.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' });
            }
        }
    } catch (error) {
        if (requestSerial !== _recordDetailRequestSerial) return;
        console.error('显示记录详情失败:', error);
        const message = error && error.message ? error.message : '网络或服务暂时不可用';
        _recordDetailHistoryMode = setRecordDetailHistory(rid, opts);
        _recordDetailCurrentId = rid;
        pipelineContent.classList.remove('record-detail-content--loading');
        pipelineContent.removeAttribute('aria-busy');
        updateRecordDetailErrorChrome(rid);
        pipelineContent.innerHTML = renderRecordDetailError(message, rid);
        modal.show();
    }
}

initRecordDetailHistory();

window.showRecordDetail = showRecordDetail;
window.jumpToRecordStep = jumpToRecordStep;
window.retryRecordDetail = retryRecordDetail;
