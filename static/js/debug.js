/**
 * /debug 调试工具页交互：番剧匹配 / 同步测试、飞牛、FongMi、Bangumi 网络诊断、主机连通性。
 *
 * 约定：
 * - 每个工具独立持有「序号 + AbortController」：切换工具后迟到的响应只更新发起它的工具；
 *   同一工具再次发起时，上一次请求会被中止并忽略。
 * - 每个结果第一行是结论 + 耗时，细节收进下方可展开区域；超时 / 无结果 / 格式异常分别给出提示与下一步。
 * - 会写入的操作（同步测试、飞牛手动同步、FongMi 单设备同步）执行前用 window.appConfirm 确认目标。
 *
 * 依赖：window.apiFetch / window.apiErrorMessage（api-utils.js）、window.escapeHtml（ui-utils.js）、
 * window.showAlert（toast-ui.js）、window.appConfirm（confirm-dialog.js）。
 */
(function () {
    'use strict';

    var TONES = {
        success: 'is-success',
        warning: 'is-warning',
        danger: 'is-danger',
        info: 'is-info',
        neutral: ''
    };

    var TONE_ICONS = {
        success: 'bi-check-circle',
        warning: 'bi-exclamation-triangle',
        danger: 'bi-x-circle',
        info: 'bi-info-circle',
        neutral: 'bi-info-circle'
    };

    var MATCH_METHODS = {
        custom_mapping: { tone: 'is-info', label: '自定义映射' },
        bangumi_data: { tone: 'is-success', label: 'bangumi-data' },
        api_search: { tone: 'is-info', label: 'API 搜索' },
        failed: { tone: 'is-danger', label: '未命中' },
        unknown: { tone: '', label: '未知' }
    };

    var STAGE_NAMES = {
        custom_mapping: '自定义映射',
        bangumi_data: 'bangumi-data 本地匹配',
        api_search: 'Bangumi API 搜索'
    };

    var STEP_STATUS = {
        hit: { tone: 'is-success', icon: 'bi-check-circle-fill', label: '命中' },
        miss: { tone: 'is-danger', icon: 'bi-x-circle-fill', label: '未命中' },
        skipped: { tone: '', icon: 'bi-skip-forward', label: '跳过' },
        error: { tone: 'is-danger', icon: 'bi-exclamation-triangle-fill', label: '出错' }
    };

    var MOBILE_QUERY = '(max-width: 991.98px)';

    // 每个工具独立的状态：序号用于丢弃过期响应，busy 防止重复触发
    var toolSeq = {};
    var toolControllers = {};
    var toolBusy = {};
    var idleButtonHtml = new WeakMap();

    // ===== 基础工具 =====

    function debugEsc(value) {
        if (typeof window.escapeHtml === 'function') {
            return window.escapeHtml(value == null ? '' : String(value));
        }
        return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
        });
    }

    function pad2(value) {
        return String(value).padStart(2, '0');
    }

    function formatElapsed(ms) {
        if (!Number.isFinite(ms) || ms < 0) return '';
        if (ms < 1000) return Math.round(ms) + ' ms';
        if (ms < 60000) return (ms / 1000).toFixed(2) + ' 秒';
        var minutes = Math.floor(ms / 60000);
        var seconds = Math.round((ms % 60000) / 1000);
        return minutes + ' 分 ' + seconds + ' 秒';
    }

    function subjectUrl(subjectId) {
        return 'https://bgm.tv/subject/' + encodeURIComponent(String(subjectId));
    }

    function episodeUrl(episodeId) {
        return 'https://bgm.tv/ep/' + encodeURIComponent(String(episodeId));
    }

    function startTool(tool) {
        toolSeq[tool] = (toolSeq[tool] || 0) + 1;
        var previous = toolControllers[tool];
        if (previous) {
            try { previous.abort(); } catch (_) { /* 忽略 */ }
        }
        var controller = new AbortController();
        toolControllers[tool] = controller;
        return { seq: toolSeq[tool], controller: controller };
    }

    function isCurrent(tool, seq) {
        return toolSeq[tool] === seq;
    }

    function setButtonBusy(btn, busy, busyLabel) {
        if (!btn) return;
        if (busy) {
            if (!idleButtonHtml.has(btn)) idleButtonHtml.set(btn, btn.innerHTML);
            btn.disabled = true;
            btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>'
                + debugEsc(busyLabel || '处理中...');
        } else {
            btn.disabled = false;
            if (idleButtonHtml.has(btn)) btn.innerHTML = idleButtonHtml.get(btn);
        }
    }

    function showRunning(container, text) {
        if (!container) return;
        container.innerHTML = '<p class="debug-idle mb-0">'
            + '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>'
            + '<span>' + debugEsc(text) + '</span></p>';
    }

    /**
     * 带超时的 JSON 请求。超时会真正中止 fetch，并抛出 name=TimeoutError 的错误，
     * 与 HTTP 错误、格式错误分开处理。
     */
    async function requestJson(controller, url, options, timeoutMs) {
        var timer = null;
        var timedOut = false;
        try {
            timer = setTimeout(function () {
                timedOut = true;
                controller.abort();
            }, timeoutMs);
            var response = await window.apiFetch(url, Object.assign({
                credentials: 'same-origin',
                returnResponse: true
            }, options, { signal: controller.signal }));
            var raw = '';
            var data = null;
            var parseError = false;
            try {
                raw = await response.text();
            } catch (_) {
                raw = '';
                parseError = true;
            }
            if (raw.trim() !== '') {
                try {
                    data = JSON.parse(raw);
                } catch (_) {
                    parseError = true;
                }
            } else {
                parseError = true;
            }
            return { response: response, data: data, parseError: parseError, raw: raw };
        } catch (error) {
            if (timedOut) {
                var timeoutError = new Error('请求超时');
                timeoutError.name = 'TimeoutError';
                throw timeoutError;
            }
            throw error;
        } finally {
            if (timer) clearTimeout(timer);
        }
    }

    function extractErrorMessage(data, response) {
        if (data && data.detail != null) {
            if (typeof data.detail === 'string') return data.detail;
            try { return JSON.stringify(data.detail); } catch (_) { return String(data.detail); }
        }
        if (data && data.message) return String(data.message);
        if (typeof window.apiErrorMessage === 'function') {
            try {
                var text = window.apiErrorMessage(data, '');
                if (text) return text;
            } catch (_) { /* 忽略 */ }
        }
        return '';
    }

    function isTimeoutError(error) {
        if (!error) return false;
        if (error.name === 'TimeoutError' || error.name === 'AbortError') return true;
        return /timeout|timed out|超时/i.test(String(error.message || ''));
    }

    async function confirmWrite(options) {
        if (typeof window.appConfirm === 'function') {
            try {
                return await window.appConfirm(options);
            } catch (_) {
                return false;
            }
        }
        var text = (options.title ? options.title + '\n\n' : '') + (options.message || '');
        return window.confirm(text);
    }

    // ===== 结果渲染 =====

    function detailRow(key, value) {
        var text = (value == null || value === '') ? '—' : String(value);
        return '<div class="debug-detail-row">'
            + '<span class="debug-detail-row__key">' + debugEsc(key) + '</span>'
            + '<span class="debug-detail-row__value">' + debugEsc(text) + '</span>'
            + '</div>';
    }

    function detailRowRaw(key, valueHtml) {
        return '<div class="debug-detail-row">'
            + '<span class="debug-detail-row__key">' + debugEsc(key) + '</span>'
            + '<span class="debug-detail-row__value">' + valueHtml + '</span>'
            + '</div>';
    }

    function detailBlock(title, bodyHtml) {
        return '<div class="debug-detail-block">'
            + '<div class="debug-detail-title">' + debugEsc(title) + '</div>'
            + bodyHtml
            + '</div>';
    }

    function rawSnippetBlock(raw) {
        var snippet = String(raw || '').trim().slice(0, 300);
        if (!snippet) return '';
        return detailBlock('服务器响应片段（最多 300 字符）',
            '<pre class="debug-detail-pre">' + debugEsc(snippet) + '</pre>');
    }

    function renderParamsHtml(params) {
        if (!params || !params.length) return '';
        return detailBlock('请求参数', params.map(function (item) {
            return detailRow(item[0], item[1]);
        }).join(''));
    }

    function buildDebugResultHtml(options) {
        var opts = options || {};
        var tone = TONES[opts.tone] != null ? opts.tone : 'neutral';
        var icon = opts.icon || TONE_ICONS[tone] || 'bi-info-circle';
        var elapsedHtml = opts.elapsed
            ? '<span class="debug-result__elapsed"><i class="bi bi-stopwatch" aria-hidden="true"></i>'
                + debugEsc(opts.elapsed) + '</span>'
            : '';
        var subjectHtml = opts.subject
            ? '<div class="debug-result__subject">' + opts.subject + '</div>'
            : '';
        var summaryHtml = opts.summary
            ? '<div class="debug-result__summary">' + opts.summary + '</div>'
            : '';
        var noteHtml = opts.note
            ? '<div class="debug-result__note"><i class="bi bi-arrow-right-short" aria-hidden="true"></i>'
                + opts.note + '</div>'
            : '';
        var detailsHtml = '';
        if (opts.details) {
            detailsHtml = '<details class="debug-result__details"' + (opts.detailsOpen ? ' open' : '') + '>'
                + '<summary><i class="bi bi-chevron-right" aria-hidden="true"></i>'
                + debugEsc(opts.detailsLabel || '查看详情') + '</summary>'
                + '<div class="debug-result__details-body">' + opts.details + '</div>'
                + '</details>';
        }
        return '<div class="debug-result ' + (TONES[tone] || '') + '">'
            + '<div class="debug-result__head">'
            + '<span class="debug-result__badge"><i class="bi ' + icon + '" aria-hidden="true"></i>'
            + debugEsc(opts.title || '') + '</span>'
            + elapsedHtml
            + '</div>'
            + subjectHtml + summaryHtml + noteHtml + detailsHtml
            + '</div>';
    }

    function renderDebugResult(container, options) {
        if (!container) return;
        container.innerHTML = buildDebugResultHtml(options);
    }

    function renderHttpError(container, ctx) {
        var detail = extractErrorMessage(ctx.data, ctx.response)
            || (ctx.parseError ? '服务器返回了无法解析的响应内容。' : '请求失败，未得到有效结果。');
        var details = detailRow('HTTP 状态码', String(ctx.response.status));
        if (ctx.raw) details += rawSnippetBlock(ctx.raw);
        renderDebugResult(container, {
            tone: 'danger',
            icon: 'bi-x-circle',
            title: ctx.title || '请求失败',
            elapsed: ctx.elapsed,
            summary: debugEsc(detail) + ' <span class="debug-detail-muted">（HTTP ' + debugEsc(ctx.response.status) + '）</span>',
            note: '下一步：按提示修正输入或配置后重试；如果是服务端异常，请查看后端日志。',
            details: details,
            detailsLabel: '查看错误详情'
        });
    }

    function renderFormatError(container, ctx) {
        var details = detailRow('HTTP 状态码', String(ctx.response.status))
            + rawSnippetBlock(ctx.raw || '');
        renderDebugResult(container, {
            tone: 'danger',
            icon: 'bi-exclamation-triangle',
            title: ctx.title || '响应格式异常',
            elapsed: ctx.elapsed,
            summary: '服务器返回的内容不是有效的 JSON，本次没有拿到可展示的结果。',
            note: '下一步：确认页面与后端版本一致；若经过反向代理，请检查是否返回了网关错误页，然后重试。',
            details: details,
            detailsLabel: '查看原始响应'
        });
    }

    function renderException(container, ctx) {
        var action = ctx.action || '请求';
        var detailText = (ctx.error && ctx.error.message) || String(ctx.error || '未知错误');
        if (isTimeoutError(ctx.error)) {
            var seconds = Math.round((ctx.timeoutMs || 0) / 1000);
            renderDebugResult(container, {
                tone: 'warning',
                icon: 'bi-hourglass-split',
                title: '请求超时',
                elapsed: ctx.elapsed,
                summary: action + '在 ' + seconds + ' 秒内没有返回结果，本次没有拿到结论。',
                note: '下一步：稍后重试；若持续超时，检查后端是否卡在外部请求（Bangumi API、设备连接或反向代理）。',
                details: detailRow('错误信息', detailText),
                detailsLabel: '查看错误详情'
            });
            return;
        }
        renderDebugResult(container, {
            tone: 'danger',
            icon: 'bi-wifi-off',
            title: '网络错误',
            elapsed: ctx.elapsed,
            summary: action + '请求没有到达服务器，无法得到结果。',
            note: '下一步：检查服务是否仍在运行、网络是否可达，然后重试。',
            details: detailRow('错误信息', detailText),
            detailsLabel: '查看错误详情'
        });
    }

    function renderUnexpectedResult(container, ctx) {
        var message = ctx.message || '接口未返回有效结果。';
        renderDebugResult(container, {
            tone: ctx.tone || 'warning',
            icon: ctx.tone === 'danger' ? 'bi-x-circle' : 'bi-exclamation-triangle',
            title: ctx.title || '未返回有效结果',
            elapsed: ctx.elapsed,
            summary: debugEsc(message),
            note: ctx.note || '下一步：根据提示调整输入后重试；若提示涉及服务端，请查看后端日志。',
            details: ctx.details || ''
        });
    }

    // ===== 番剧测试（匹配 / 同步共用表单） =====

    function getBangumiTestFormData() {
        var mediaTypeEl = document.getElementById('bangumi-test-media-type');
        var releaseDateEl = document.getElementById('bangumi-test-release-date');
        return {
            title: document.getElementById('bangumi-test-title').value.trim(),
            oriTitle: document.getElementById('bangumi-test-ori-title').value.trim(),
            mediaType: (mediaTypeEl && mediaTypeEl.value) || 'episode',
            season: parseInt(document.getElementById('bangumi-test-season').value, 10) || 1,
            episode: parseInt(document.getElementById('bangumi-test-episode').value, 10) || 1,
            releaseDate: releaseDateEl ? releaseDateEl.value : '',
            user: document.getElementById('bangumi-test-user').value.trim() || 'test_user'
        };
    }

    function setBangumiTestBusy(busy, activeBtn, busyLabel) {
        var matchBtn = document.getElementById('test-match-btn');
        var syncBtn = document.getElementById('test-sync-btn');
        var progressDiv = document.getElementById('bangumi-test-progress');
        var statusSpan = document.getElementById('bangumi-test-status');

        [matchBtn, syncBtn].forEach(function (btn) {
            if (btn) btn.disabled = busy;
        });

        if (busy) {
            setButtonBusy(activeBtn, true, busyLabel);
            if (progressDiv) progressDiv.style.display = 'flex';
        } else {
            [matchBtn, syncBtn].forEach(function (btn) {
                setButtonBusy(btn, false);
            });
            if (progressDiv) progressDiv.style.display = 'none';
        }
        return { progressDiv: progressDiv, statusSpan: statusSpan };
    }

    function renderAccountResultsHtml(results) {
        var list = Array.isArray(results) ? results : [];
        if (!list.length) return '';
        return list.map(function (row) {
            var name = row.username || row.section || '未命名账号';
            var ok = row.status === 'success';
            var detail = row.message || (ok ? '已同步' : '同步失败');
            return '<div class="debug-account">'
                + '<span class="debug-account__name">' + debugEsc(name) + '</span>'
                + '<span class="debug-chip ' + (ok ? 'is-success' : 'is-danger') + '">' + (ok ? '成功' : '失败') + '</span>'
                + '<span class="debug-account__message' + (ok ? '' : ' is-danger') + '">' + debugEsc(detail) + '</span>'
                + '</div>';
        }).join('');
    }

    function renderTraceSteps(steps) {
        return '<ol class="debug-trace">' + steps.map(function (step, index) {
            var status = STEP_STATUS[step.status] || { tone: '', icon: 'bi-question-circle', label: String(step.status || '未知') };
            var stageName = STAGE_NAMES[step.stage] || step.stage || '匹配步骤';
            var html = '<li class="debug-trace__step ' + status.tone + '">'
                + '<div class="debug-trace__head">'
                + '<i class="bi ' + status.icon + '" aria-hidden="true"></i>'
                + '<span class="debug-trace__name">' + (index + 1) + '. ' + debugEsc(stageName) + '</span>'
                + '<span class="debug-chip ' + status.tone + '">' + debugEsc(status.label) + '</span>'
                + (step.elapsed_ms != null
                    ? '<span class="debug-trace__ms">' + debugEsc(step.elapsed_ms) + ' ms</span>'
                    : '')
                + '</div>';
            if (step.reason) {
                html += '<div class="debug-trace__reason">' + debugEsc(step.reason) + '</div>';
            }
            if (step.subject_id) {
                html += detailRowRaw('命中条目',
                    '<a href="' + subjectUrl(step.subject_id) + '" target="_blank" rel="noopener noreferrer">#'
                        + debugEsc(step.subject_id) + '</a>');
            }
            if (Array.isArray(step.candidates) && step.candidates.length) {
                html += '<ul class="debug-candidates">' + step.candidates.map(function (cand) {
                    var name = cand.name_cn || cand.name || '#' + cand.subject_id;
                    var extra = (cand.platform ? ' [' + cand.platform + ']' : '')
                        + (cand.score ? ' (' + (Number(cand.score) * 100).toFixed(1) + '%)' : '');
                    return '<li><a href="' + subjectUrl(cand.subject_id) + '" target="_blank" rel="noopener noreferrer">'
                        + debugEsc(name) + '</a>' + debugEsc(extra) + '</li>';
                }).join('') + '</ul>';
            }
            return html + '</li>';
        }).join('') + '</ol>';
    }

    function renderMatchTraceResult(data, ctx) {
        var trace = (data && data.trace) || {};
        var steps = Array.isArray(trace.steps) ? trace.steps : [];
        var subjectId = data ? data.subject_id : null;
        var method = trace.final_match_method || (subjectId ? 'unknown' : 'failed');
        var methodInfo = MATCH_METHODS[method] || { tone: '', label: String(method || '未知') };
        var isSuccess = !!subjectId;

        var summary = '最终匹配方式：<span class="debug-chip ' + methodInfo.tone + '">'
            + debugEsc(methodInfo.label) + '</span>';
        if (subjectId) {
            summary += ' <a href="' + subjectUrl(subjectId) + '" target="_blank" rel="noopener noreferrer">'
                + 'Bangumi 条目 #' + debugEsc(subjectId) + '</a>';
        }
        if (data && data.failure_detail) {
            summary += '<div class="debug-detail-muted mt-1">' + debugEsc(data.failure_detail) + '</div>';
        }

        var details = renderParamsHtml(ctx.params);
        if (steps.length) {
            details += detailBlock('匹配过程（' + steps.length + ' 步）', renderTraceSteps(steps));
        } else {
            details += detailBlock('匹配过程',
                '<div class="debug-detail-muted">本次没有记录到匹配步骤（可能直接命中或未进入搜索）。</div>');
        }

        return buildDebugResultHtml({
            tone: isSuccess ? 'success' : 'warning',
            icon: isSuccess ? 'bi-check-circle' : 'bi-exclamation-triangle',
            title: isSuccess ? '匹配命中' : '未匹配到条目',
            elapsed: ctx.elapsed,
            subject: '<i class="bi bi-film me-1" aria-hidden="true"></i>'
                + debugEsc(ctx.title) + ' S' + pad2(ctx.season) + 'E' + pad2(ctx.episode),
            summary: summary,
            note: isSuccess ? '' : '下一步：补充原标题 / 季集等参数后重试，或在配置里补充自定义映射。',
            details: details,
            detailsLabel: steps.length ? '查看匹配过程（' + steps.length + ' 步）' : '查看详情'
        });
    }

    async function testMatch() {
        var btn = document.getElementById('test-match-btn');
        var resultDiv = document.getElementById('bangumi-test-result');
        if (!btn || !resultDiv) return;
        if (toolBusy.bangumi) return;

        var form = getBangumiTestFormData();
        if (!form.title) {
            showAlert('请填写标题', 'warning', 3000);
            var titleInput = document.getElementById('bangumi-test-title');
            if (titleInput) titleInput.focus();
            return;
        }

        var startedAt = performance.now();
        var run = startTool('bangumi');
        toolBusy.bangumi = true;
        var busyUi = setBangumiTestBusy(true, btn, '匹配中...');
        resultDiv.style.display = 'none';
        if (busyUi.statusSpan) {
            busyUi.statusSpan.textContent = '正在匹配：' + form.title
                + ' S' + pad2(form.season) + 'E' + pad2(form.episode);
        }

        var params = [
            ['标题', form.title],
            ['原标题', form.oriTitle],
            ['媒体类型', form.mediaType === 'movie' ? '电影' : '剧集'],
            ['季 / 集', 'S' + pad2(form.season) + 'E' + pad2(form.episode)],
            ['发行日期', form.releaseDate],
            ['用户', form.user]
        ];

        try {
            var result = await requestJson(run.controller, '/api/test-match', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    title: form.title,
                    ori_title: form.oriTitle || null,
                    season: form.season,
                    episode: form.episode,
                    release_date: form.releaseDate,
                    user_name: form.user,
                    media_type: form.mediaType
                })
            }, 60000);
            if (!isCurrent('bangumi', run.seq)) return;

            var elapsed = formatElapsed(performance.now() - startedAt);
            resultDiv.style.display = '';
            if (!result.response.ok) {
                renderHttpError(resultDiv, {
                    title: '匹配测试失败',
                    response: result.response,
                    data: result.data,
                    parseError: result.parseError,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            if (result.parseError || !result.data) {
                renderFormatError(resultDiv, {
                    title: '匹配测试失败',
                    response: result.response,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            if (result.data.status !== 'success' || !result.data.data) {
                renderUnexpectedResult(resultDiv, {
                    title: '匹配测试失败',
                    tone: 'danger',
                    message: result.data.message || result.data.detail || '接口未返回有效的匹配结果。',
                    elapsed: elapsed
                });
                return;
            }
            resultDiv.innerHTML = renderMatchTraceResult(result.data.data, {
                title: form.title,
                season: form.season,
                episode: form.episode,
                elapsed: elapsed,
                params: params
            });
        } catch (error) {
            if (!isCurrent('bangumi', run.seq)) return;
            resultDiv.style.display = '';
            renderException(resultDiv, {
                action: '匹配测试',
                error: error,
                timeoutMs: 60000,
                elapsed: formatElapsed(performance.now() - startedAt)
            });
        } finally {
            if (isCurrent('bangumi', run.seq)) {
                toolBusy.bangumi = false;
                setBangumiTestBusy(false, btn, '');
            }
        }
    }

    function renderSyncTestResult(result, ctx) {
        var data = result.data || {};
        var info = result.test_info || {};
        var accountsHtml = renderAccountResultsHtml(data.account_results);
        var message = result.message || '';
        var isSkipped = !!message && (message.includes('不再重复标记') || message.includes('无需变更'));

        var displayTitle = data.bgm_title || info.title || ctx.title;
        var mediaLabel = (info.media_type || ctx.mediaType) === 'movie' ? '电影' : '剧集';
        var episodeLabel = info.episode || ('S' + pad2(ctx.season) + 'E' + pad2(ctx.episode));
        var chips = [
            '<span class="debug-chip">' + debugEsc(mediaLabel) + '</span>',
            '<span class="debug-chip">' + debugEsc(episodeLabel) + '</span>'
        ];
        if (data.subject_id) {
            chips.push('<a class="debug-chip is-info" href="' + subjectUrl(data.subject_id)
                + '" target="_blank" rel="noopener noreferrer"><i class="bi bi-link-45deg" aria-hidden="true"></i>'
                + 'Bangumi #' + debugEsc(data.subject_id) + '</a>');
        }
        if (data.episode_id) {
            chips.push('<a class="debug-chip is-info" href="' + episodeUrl(data.episode_id)
                + '" target="_blank" rel="noopener noreferrer"><i class="bi bi-link-45deg" aria-hidden="true"></i>'
                + 'EP #' + debugEsc(data.episode_id) + '</a>');
        }

        var summary = accountsHtml;
        if (!summary) {
            summary = message ? debugEsc(message) : '同步请求已成功执行。';
        }
        var note = '';
        if (accountsHtml && message) note = '同步结果：' + debugEsc(message);
        if (isSkipped) {
            note = (note ? note + ' ' : '')
                + '连接与认证正常，同步系统工作正常；本次没有写入新的同步记录。';
        }

        return buildDebugResultHtml({
            tone: isSkipped ? 'info' : 'success',
            icon: isSkipped ? 'bi-info-circle' : 'bi-check-circle',
            title: isSkipped ? '连接测试成功' : '同步成功',
            elapsed: ctx.elapsed,
            subject: '<i class="bi bi-film me-1" aria-hidden="true"></i>' + debugEsc(displayTitle)
                + ' <span class="debug-result__chips">' + chips.join('') + '</span>',
            summary: summary,
            note: note,
            details: renderParamsHtml(ctx.params),
            detailsLabel: '查看请求参数'
        });
    }

    async function testSync() {
        var btn = document.getElementById('test-sync-btn');
        var resultDiv = document.getElementById('bangumi-test-result');
        if (!btn || !resultDiv) return;
        if (toolBusy.bangumi) return;

        var form = getBangumiTestFormData();
        if (!form.title) {
            showAlert('请填写标题', 'warning', 3000);
            var titleInput = document.getElementById('bangumi-test-title');
            if (titleInput) titleInput.focus();
            return;
        }

        var seasonText = 'S' + pad2(form.season) + 'E' + pad2(form.episode);
        var mediaLabel = form.mediaType === 'movie' ? '电影' : '剧集';
        var confirmed = await confirmWrite({
            title: '确认同步到 Bangumi',
            message: '目标：「' + form.title + '」' + seasonText + '（' + mediaLabel + '），用户「' + form.user + '」。'
                + '会真正同步到 Bangumi、写入同步记录，并可能触发已配置的通知。',
            confirmText: '确认同步',
            cancelText: '取消'
        });
        if (!confirmed || toolBusy.bangumi) return;

        var startedAt = performance.now();
        var run = startTool('bangumi');
        toolBusy.bangumi = true;
        var busyUi = setBangumiTestBusy(true, btn, '同步中...');
        resultDiv.style.display = 'none';
        if (busyUi.statusSpan) {
            busyUi.statusSpan.textContent = '正在同步：' + form.title + ' ' + seasonText;
        }

        var params = [
            ['标题', form.title],
            ['原标题', form.oriTitle],
            ['媒体类型', mediaLabel],
            ['季 / 集', seasonText],
            ['发行日期', form.releaseDate],
            ['用户', form.user]
        ];

        try {
            var result = await requestJson(run.controller, '/api/test-sync?async_mode=false', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    title: form.title,
                    ori_title: form.oriTitle || null,
                    season: form.season,
                    episode: form.episode,
                    release_date: form.releaseDate,
                    user_name: form.user,
                    media_type: form.mediaType
                })
            }, 90000);
            if (!isCurrent('bangumi', run.seq)) return;

            var clientElapsed = formatElapsed(performance.now() - startedAt);
            resultDiv.style.display = '';
            if (!result.response.ok) {
                renderHttpError(resultDiv, {
                    title: '同步测试失败',
                    response: result.response,
                    data: result.data,
                    parseError: result.parseError,
                    raw: result.raw,
                    elapsed: clientElapsed
                });
                return;
            }
            if (result.parseError || !result.data) {
                renderFormatError(resultDiv, {
                    title: '同步测试失败',
                    response: result.response,
                    raw: result.raw,
                    elapsed: clientElapsed
                });
                return;
            }
            if (result.data.status !== 'success') {
                renderUnexpectedResult(resultDiv, {
                    title: '同步测试失败',
                    tone: 'danger',
                    message: result.data.message || result.data.detail || '同步没有成功，接口未给出原因。',
                    elapsed: clientElapsed
                });
                return;
            }
            resultDiv.innerHTML = renderSyncTestResult(result.data, {
                title: form.title,
                mediaType: form.mediaType,
                season: form.season,
                episode: form.episode,
                elapsed: result.data.elapsed_time || clientElapsed,
                params: params
            });
        } catch (error) {
            if (!isCurrent('bangumi', run.seq)) return;
            resultDiv.style.display = '';
            renderException(resultDiv, {
                action: '同步测试',
                error: error,
                timeoutMs: 90000,
                elapsed: formatElapsed(performance.now() - startedAt)
            });
        } finally {
            if (isCurrent('bangumi', run.seq)) {
                toolBusy.bangumi = false;
                setBangumiTestBusy(false, btn, '');
            }
        }
    }

    // ===== 飞牛：手动触发一次同步（会写入） =====

    async function triggerFeiniuManualSync() {
        var btn = document.getElementById('feiniu-manual-sync-btn');
        var out = document.getElementById('feiniu-sync-test-result');
        var userInput = document.getElementById('feiniu-debug-user');
        if (!btn || !out) return;
        if (toolBusy.feiniu) return;

        var user = userInput ? userInput.value.trim() : '';
        var target = user ? '飞牛用户「' + user + '」' : '配置中的飞牛用户（未指定，由后端决定）';
        var confirmed = await confirmWrite({
            title: '确认触发飞牛同步',
            message: '目标：' + target + '。将立即扫描其观看记录并同步到 Bangumi：会写入同步记录、更新 Bangumi 观看进度，并可能触发已配置的通知。',
            confirmText: '开始同步',
            cancelText: '取消'
        });
        if (!confirmed || toolBusy.feiniu) return;

        var url = '/api/feiniu/sync/manual';
        if (user) url += '?user=' + encodeURIComponent(user);

        var startedAt = performance.now();
        var run = startTool('feiniu');
        toolBusy.feiniu = true;
        setButtonBusy(btn, true, '同步中...');
        showRunning(out, '正在执行飞牛扫描与同步，请稍候…');

        try {
            var result = await requestJson(run.controller, url, {
                method: 'POST',
                headers: { Accept: 'application/json' }
            }, 180000);
            if (!isCurrent('feiniu', run.seq)) return;

            var elapsed = formatElapsed(performance.now() - startedAt);
            if (!result.response.ok) {
                renderHttpError(out, {
                    title: '飞牛同步失败',
                    response: result.response,
                    data: result.data,
                    parseError: result.parseError,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            if (result.parseError || !result.data) {
                renderFormatError(out, {
                    title: '飞牛同步失败',
                    response: result.response,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            var payload = result.data;
            var data = payload.data || {};
            var ok = payload.status ? payload.status === 'success' : !!payload.data;
            var synced = data.synced_count != null ? data.synced_count : 0;
            var skipped = data.skipped_count != null ? data.skipped_count : 0;
            var errors = data.error_count != null ? data.error_count : 0;
            var details = detailRow('目标用户', user || '配置中的飞牛用户')
                + detailRow('已提交', synced)
                + detailRow('跳过', skipped)
                + detailRow('失败', errors);
            if (payload.message) details += detailRow('接口说明', payload.message);

            renderDebugResult(out, {
                tone: ok ? 'success' : 'warning',
                icon: ok ? 'bi-check-circle' : 'bi-exclamation-triangle',
                title: ok ? '飞牛同步完成' : '飞牛同步结束（含失败项）',
                elapsed: elapsed,
                subject: '<i class="bi bi-person me-1" aria-hidden="true"></i>' + debugEsc(user || '配置中的飞牛用户')
                    + ' <span class="debug-result__chips">'
                    + '<span class="debug-chip is-success">已提交 ' + debugEsc(synced) + '</span>'
                    + '<span class="debug-chip">跳过 ' + debugEsc(skipped) + '</span>'
                    + '<span class="debug-chip ' + (errors > 0 ? 'is-danger' : '') + '">失败 ' + debugEsc(errors) + '</span>'
                    + '</span>',
                summary: payload.message ? debugEsc(payload.message) : (ok ? '本次扫描与同步已执行完成。' : '同步执行结束，但存在失败项或未全部成功。'),
                note: ok ? '' : '下一步：展开明细确认失败数量；必要时查看后端日志后重试。',
                details: details,
                detailsLabel: '查看同步明细（已提交 ' + synced + ' / 跳过 ' + skipped + ' / 失败 ' + errors + '）'
            });
        } catch (error) {
            if (!isCurrent('feiniu', run.seq)) return;
            renderException(out, {
                action: '飞牛同步',
                error: error,
                timeoutMs: 180000,
                elapsed: formatElapsed(performance.now() - startedAt)
            });
        } finally {
            if (isCurrent('feiniu', run.seq)) {
                toolBusy.feiniu = false;
                setButtonBusy(btn, false);
            }
        }
    }

    // ===== FongMi：搜寻设备并拉取当前 /media 状态（只读） =====

    function renderFongmiDevices(data, elapsed) {
        var devices = Array.isArray(data.devices) ? data.devices : [];
        var foundCount = data.discovered_devices != null ? data.discovered_devices : devices.length;
        var rows = devices.map(function (dev, idx) {
            var name = dev.device_name || dev.device_ip || '未命名设备';
            var ip = dev.device_ip || '';
            var port = dev.device_port != null ? String(dev.device_port) : '';
            var addr = '<small class="debug-table__mono">' + debugEsc(ip + (port ? ':' + port : '')) + '</small>';
            var m = dev.media;
            if (!m) {
                return '<tr id="fongmi-row-' + idx + '">'
                    + '<td>' + debugEsc(name) + '</td>'
                    + '<td>' + addr + '</td>'
                    + '<td colspan="7" class="debug-table__empty">无播放信息</td>'
                    + '</tr>';
            }
            var progress = typeof m.percent === 'number' ? m.percent.toFixed(1) + '%'
                : (m.percent != null && m.percent !== '' ? debugEsc(m.percent) + '%' : '-');
            var seasonEpisode = (m.parsed_season != null || m.parsed_episode != null)
                ? 'S' + debugEsc(m.parsed_season != null ? m.parsed_season : '?')
                    + 'E' + debugEsc(m.parsed_episode != null ? m.parsed_episode : '?')
                : '-';
            return '<tr id="fongmi-row-' + idx + '">'
                + '<td>' + debugEsc(name) + '</td>'
                + '<td>' + addr + '</td>'
                + '<td>' + (m.title ? debugEsc(m.title) : '<span class="debug-detail-muted">无</span>') + '</td>'
                + '<td class="text-center text-nowrap">' + seasonEpisode + '</td>'
                + '<td class="debug-table__url"><small class="debug-table__mono">' + debugEsc(m.url || '') + '</small></td>'
                + '<td><small>' + debugEsc(m.artist || '') + '</small></td>'
                + '<td class="text-center text-nowrap">' + progress + '</td>'
                + '<td class="text-center">' + debugEsc(m.state != null ? m.state : '-') + '</td>'
                + '<td class="text-center">'
                + '<button type="button" class="btn btn-sm btn-outline-primary text-nowrap"'
                + ' data-ip="' + debugEsc(ip) + '"'
                + ' data-port="' + debugEsc(port) + '"'
                + ' data-name="' + debugEsc(name) + '"'
                + ' onclick="fongmiDebugSync(' + idx + ', this.dataset.ip, this.dataset.port, this.dataset.name)">'
                + '<i class="bi bi-cloud-arrow-up me-1" aria-hidden="true"></i>同步'
                + '</button>'
                + '</td>'
                + '</tr>'
                + '<tr id="fongmi-result-' + idx + '" class="debug-device-result" style="display: none;">'
                + '<td colspan="9"></td>'
                + '</tr>';
        }).join('');

        var table = '<div class="table-responsive mt-2">'
            + '<table class="table table-sm table-bordered align-middle debug-table mb-0">'
            + '<thead><tr>'
            + '<th>设备名</th><th>地址</th><th>标题</th><th class="text-center">解析集号</th>'
            + '<th>URL</th><th>Artist</th><th class="text-center">进度</th>'
            + '<th class="text-center">state</th><th class="text-center">操作</th>'
            + '</tr></thead>'
            + '<tbody>' + rows + '</tbody>'
            + '</table>'
            + '</div>';

        return buildDebugResultHtml({
            tone: 'success',
            icon: 'bi-check-circle',
            title: '发现 ' + foundCount + ' 台设备',
            elapsed: elapsed,
            summary: '已拉取每台设备当前 /media 状态，未做任何同步。需要同步时点设备行的「同步」，执行前会确认目标。',
            details: '',
            detailsLabel: ''
        }) + table;
    }

    async function triggerFongmiDebugScan() {
        var btn = document.getElementById('fongmi-debug-scan-btn');
        var out = document.getElementById('fongmi-scan-result');
        if (!btn || !out) return;
        if (toolBusy.fongmiScan) return;

        var startedAt = performance.now();
        var run = startTool('fongmiScan');
        toolBusy.fongmiScan = true;
        setButtonBusy(btn, true, '搜寻中...');
        showRunning(out, '正在搜寻设备并拉取 /media 状态，请稍候…');

        try {
            var result = await requestJson(run.controller, '/api/fongmi/debug/scan', {
                method: 'POST',
                headers: { Accept: 'application/json' }
            }, 60000);
            if (!isCurrent('fongmiScan', run.seq)) return;

            var elapsed = formatElapsed(performance.now() - startedAt);
            if (!result.response.ok) {
                renderHttpError(out, {
                    title: '扫描失败',
                    response: result.response,
                    data: result.data,
                    parseError: result.parseError,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            if (result.parseError || !result.data) {
                renderFormatError(out, {
                    title: '扫描失败',
                    response: result.response,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            if (result.data.status !== 'success') {
                renderUnexpectedResult(out, {
                    title: '扫描失败',
                    tone: 'danger',
                    message: result.data.message || result.data.detail || '接口未返回有效的扫描结果。',
                    elapsed: elapsed
                });
                return;
            }
            var data = result.data.data || {};
            var devices = Array.isArray(data.devices) ? data.devices : [];
            var foundCount = data.discovered_devices != null ? data.discovered_devices : devices.length;
            if (!devices.length) {
                renderDebugResult(out, {
                    tone: 'warning',
                    icon: 'bi-exclamation-triangle',
                    title: '未发现设备',
                    elapsed: elapsed,
                    summary: foundCount === 0
                        ? '本次没有发现任何 fongmi 设备（discovered_devices = 0）。'
                        : '发现了 ' + foundCount + ' 台设备，但接口没有返回任何设备详情。',
                    note: '下一步：检查配置中的设备 IP 或自动扫描网段是否正确，并确认 fongmi APP 正在运行且与本站网络互通。',
                    details: detailRow('发现数量', foundCount) + detailRow('设备列表', devices.length),
                    detailsLabel: '查看数量明细'
                });
                return;
            }
            out.innerHTML = renderFongmiDevices(data, elapsed);
        } catch (error) {
            if (!isCurrent('fongmiScan', run.seq)) return;
            renderException(out, {
                action: 'FongMi 设备扫描',
                error: error,
                timeoutMs: 60000,
                elapsed: formatElapsed(performance.now() - startedAt)
            });
        } finally {
            if (isCurrent('fongmiScan', run.seq)) {
                toolBusy.fongmiScan = false;
                setButtonBusy(btn, false);
            }
        }
    }

    // ===== FongMi：对指定设备执行单次同步并展示前后对比（会写入） =====

    function renderFongmiSyncDetail(before, after) {
        var status = after.status || 'unknown';
        var statusInfo = status === 'success'
            ? { chip: 'is-success', label: 'success（已同步）' }
            : status === 'ignored'
                ? { chip: 'is-info', label: 'ignored（已忽略）' }
                : { chip: 'is-danger', label: status };
        var afterData = after.data || {};

        var beforeRows = detailRow('标题', before.title)
            + detailRow('解析', 'S' + (before.season != null ? before.season : '?')
                + 'E' + (before.episode != null ? before.episode : '?'))
            + detailRow('URL', before.url)
            + detailRow('Artist', before.artist);

        var afterRows = detailRowRaw('状态', '<span class="debug-chip ' + statusInfo.chip + '">'
            + debugEsc(statusInfo.label) + '</span>');
        if (status === 'success' && afterData.subject_id) {
            afterRows += detailRow('Bangumi 标题', afterData.bgm_title || before.title || '—');
            afterRows += detailRowRaw('条目', '<a href="' + subjectUrl(afterData.subject_id)
                + '" target="_blank" rel="noopener noreferrer">' + debugEsc(subjectUrl(afterData.subject_id)) + '</a>');
            if (afterData.episode_id) {
                afterRows += detailRowRaw('章节', '<a href="' + episodeUrl(afterData.episode_id)
                    + '" target="_blank" rel="noopener noreferrer">' + debugEsc(episodeUrl(afterData.episode_id)) + '</a>');
            }
        }
        afterRows += detailRow('结果', after.message || '—');

        return '<div class="debug-result__before-after">'
            + detailBlock('FongMi 解析（同步前）', beforeRows)
            + detailBlock('Bangumi 匹配（同步后）', afterRows)
            + '</div>';
    }

    async function fongmiDebugSync(idx, deviceIp, devicePort, deviceName) {
        var btn = document.querySelector('#fongmi-row-' + idx + ' button');
        var resultRow = document.getElementById('fongmi-result-' + idx);
        if (!btn || !resultRow) return;
        var cell = resultRow.querySelector('td');
        var tool = 'fongmiSync' + idx;
        if (toolBusy[tool]) return;

        var ip = String(deviceIp || '').trim();
        var port = parseInt(devicePort, 10);
        var name = String(deviceName || ip || '').trim();
        if (!ip || !Number.isFinite(port) || port <= 0) {
            resultRow.style.display = 'table-row';
            renderUnexpectedResult(cell, {
                title: '设备地址无效',
                tone: 'danger',
                message: '缺少可用的设备 IP 或端口，无法发起同步。',
                note: '下一步：重新扫描设备，确认 fongmi 返回了地址后再试。'
            });
            return;
        }

        var confirmed = await confirmWrite({
            title: '确认同步该设备到 Bangumi',
            message: '目标：设备「' + (name || ip) + '」（' + ip + ':' + port + '）。'
                + '将拉取该设备当前播放进度并同步到 Bangumi：会写入同步记录并更新观看进度；仅影响这一台设备。',
            confirmText: '同步此设备',
            cancelText: '取消'
        });
        if (!confirmed || toolBusy[tool]) return;

        var startedAt = performance.now();
        var run = startTool(tool);
        toolBusy[tool] = true;
        setButtonBusy(btn, true, '同步中');
        resultRow.style.display = 'table-row';
        cell.innerHTML = '<div class="debug-result is-info">'
            + '<div class="debug-result__head"><span class="debug-result__badge">'
            + '<span class="spinner-border spinner-border-sm" role="status" aria-hidden="true"></span>正在同步…'
            + '</span></div>'
            + '<div class="debug-result__summary">正在拉取 /media 并同步到 Bangumi，请稍候…</div>'
            + '</div>';

        try {
            var result = await requestJson(run.controller, '/api/fongmi/debug/sync', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
                body: JSON.stringify({
                    device_ip: ip,
                    device_port: port,
                    device_name: name
                })
            }, 35000);
            if (!isCurrent(tool, run.seq)) return;

            var elapsed = formatElapsed(performance.now() - startedAt);
            if (!result.response.ok) {
                renderHttpError(cell, {
                    title: '同步失败',
                    response: result.response,
                    data: result.data,
                    parseError: result.parseError,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            if (result.parseError || !result.data) {
                renderFormatError(cell, {
                    title: '同步失败',
                    response: result.response,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            if (result.data.status !== 'success') {
                renderUnexpectedResult(cell, {
                    title: '同步失败',
                    tone: 'danger',
                    message: result.data.message || result.data.detail || '接口未返回有效的同步结果。',
                    elapsed: elapsed
                });
                return;
            }
            var payload = result.data.data || {};
            var before = payload.before || {};
            var after = payload.after || {};
            var status = after.status || 'unknown';
            var isSuccess = status === 'success';
            var isIgnored = status === 'ignored';
            var summary = after.message
                ? debugEsc(after.message)
                : (isSuccess ? '同步成功。' : isIgnored ? '当前播放进度无需变更，已忽略。' : '接口返回了未预期的状态。');
            renderDebugResult(cell, {
                tone: isSuccess ? 'success' : (isIgnored ? 'info' : 'danger'),
                icon: isSuccess ? 'bi-check-circle' : (isIgnored ? 'bi-info-circle' : 'bi-x-circle'),
                title: isSuccess ? '同步成功' : (isIgnored ? '已忽略（无需同步）' : '同步失败'),
                elapsed: elapsed,
                subject: '<i class="bi bi-tv me-1" aria-hidden="true"></i>'
                    + debugEsc(before.device_name || name || ip)
                    + ' <span class="debug-result__chips"><span class="debug-chip">'
                    + debugEsc((before.device_ip || ip) + ':' + (before.device_port || port))
                    + '</span></span>',
                summary: summary,
                note: isIgnored
                    ? '该设备当前播放进度无需变更，本次没有写入新的同步记录。'
                    : (isSuccess ? '' : '下一步：展开同步前后对比确认差异；必要时查看后端日志后重试。'),
                details: renderFongmiSyncDetail(before, after),
                detailsLabel: '查看同步前后对比'
            });
        } catch (error) {
            if (!isCurrent(tool, run.seq)) return;
            renderException(cell, {
                action: 'FongMi 设备同步',
                error: error,
                timeoutMs: 35000,
                elapsed: formatElapsed(performance.now() - startedAt)
            });
        } finally {
            if (isCurrent(tool, run.seq)) {
                toolBusy[tool] = false;
                setButtonBusy(btn, false);
            }
        }
    }

    // ===== Bangumi 网络诊断（只读） =====

    function buildDiagnosisAdvice(data) {
        var isDocker = !!(data.environment && data.environment.is_docker);
        var dnsOk = false;
        var tcpOk = false;
        var httpOk = false;
        var tests = Array.isArray(data.diagnosis) ? data.diagnosis : [];
        tests.forEach(function (test) {
            if (test.status !== 'success') return;
            if (test.test === 'DNS解析') dnsOk = true;
            if (test.test === 'TCP连接' || test.test === 'TCP直连') tcpOk = true;
            if (test.test === 'HTTP连接') httpOk = true;
        });

        var advice = [];
        if (!dnsOk) {
            advice = isDocker
                ? ['检查 Docker 容器的 DNS 配置', '尝试重启 Docker 容器', '检查 Docker 宿主机的 DNS 设置',
                    '启动容器时追加 --dns=8.8.8.8 参数', '确认 Docker 网络模式是否正确']
                : ['检查本机网络连接是否正常', '尝试更换 DNS 服务器（8.8.8.8 或 114.114.114.114）', '检查是否需要配置代理'];
        } else if (!tcpOk && !httpOk) {
            advice = isDocker
                ? ['检查端口映射与网络策略', '确认容器网络模式（bridge / host）是否允许访问外网']
                : ['检查防火墙或安全软件是否拦截了出站连接', '检查代理设置是否正确'];
        } else if (dnsOk && !tcpOk && httpOk) {
            advice = isDocker
                ? ['检查容器网络的直连能力；当前可经由代理 / 反代访问']
                : ['当前 TCP 直连不可用，但可经由代理或反代访问；检查代理配置是否符合预期'];
        } else if (dnsOk && tcpOk && !httpOk) {
            advice = ['TCP 可连通但 HTTP 请求失败，可能是 TLS、反向代理或接口层问题', '展开每项探测的详情确认 HTTP 失败原因'];
        }
        return advice;
    }

    function renderDiagnosisDetail(data) {
        var blocks = [];

        if (data.environment) {
            var envText = data.environment.is_docker
                ? 'Docker 容器（' + (data.environment.network_mode || '未知') + ' 模式）'
                : '本机环境';
            var envHtml = detailRow('运行环境', envText);
            if (data.environment.is_docker) {
                envHtml += '<div class="debug-detail-muted mt-1">Docker 环境下 DNS 解析可能经过容器网络转发。</div>';
            }
            blocks.push(detailBlock('运行环境', envHtml));
        }

        if (data.proxy_config || data.bgm_api_proxy) {
            var proxyHtml = detailRow('代理配置', data.proxy_config || '未配置代理');
            if (data.proxy_config && data.proxy_config !== '未配置代理') {
                proxyHtml += detailRow('HTTP 测试', '将使用上述代理连接');
            } else {
                proxyHtml += detailRow('HTTP 测试', '直接连接');
            }
            if (data.bgm_api_proxy) {
                proxyHtml += detailRow('反向代理', '已配置反代，HTTP 连接测试将使用反代');
            }
            blocks.push(detailBlock('代理配置', proxyHtml));
        }

        var dnsServers = Array.isArray(data.dns_servers) ? data.dns_servers : [];
        var dnsHtml = dnsServers.length
            ? '<ul class="debug-detail-list">' + dnsServers.map(function (dns) {
                return '<li>' + debugEsc(dns) + '</li>';
            }).join('') + '</ul>'
            : '<div class="debug-detail-muted">无法获取 DNS 服务器信息。</div>';
        dnsHtml += '<div class="debug-detail-muted mt-1">常用 DNS：8.8.8.8 / 114.114.114.114 / 1.1.1.1</div>';
        blocks.push(detailBlock('DNS 配置', dnsHtml));

        var tests = Array.isArray(data.diagnosis) ? data.diagnosis : [];
        if (tests.length) {
            var testsHtml = tests.map(function (test) {
                var ok = test.status === 'success';
                var failed = test.status === 'failed';
                var chip = ok ? 'is-success' : (failed ? 'is-danger' : 'is-warning');
                var label = ok ? '通过' : (failed ? '失败' : '异常');
                var html = '<div class="debug-account">'
                    + '<span class="debug-account__name">' + debugEsc(test.test || '探测') + '</span>'
                    + '<span class="debug-chip ' + chip + '">' + label + '</span>'
                    + '</div>'
                    + '<div class="debug-account__message' + (ok ? '' : ' is-danger') + '">'
                    + debugEsc(test.message || '') + '</div>';
                if (Array.isArray(test.ips) && test.ips.length) {
                    html += detailRow('解析 IP', test.ips.join(', '));
                }
                if (test.proxy_used !== undefined) {
                    html += detailRow('代理', test.proxy_used
                        + (test.ssl_verify !== undefined ? '；SSL 验证：' + (test.ssl_verify ? '启用' : '禁用') : ''));
                }
                if (Array.isArray(test.suggestions) && test.suggestions.length) {
                    html += '<div class="debug-detail-title mt-1">建议</div>'
                        + '<ul class="debug-detail-list">' + test.suggestions.map(function (item) {
                            return '<li>' + debugEsc(item) + '</li>';
                        }).join('') + '</ul>';
                }
                return '<div class="debug-detail-block">' + html + '</div>';
            }).join('');
            blocks.push(detailBlock('逐项探测（' + tests.length + ' 项）', testsHtml));
        }

        var advice = buildDiagnosisAdvice(data);
        if (advice.length) {
            blocks.push(detailBlock('下一步建议',
                '<ul class="debug-detail-list">' + advice.map(function (item) {
                    return '<li>' + debugEsc(item) + '</li>';
                }).join('') + '</ul>'));
        }

        return blocks.join('');
    }

    function renderDiagnosisResult(container, data, elapsed, requestUrl) {
        var tests = Array.isArray(data.diagnosis) ? data.diagnosis : [];
        var isDocker = !!(data.environment && data.environment.is_docker);
        var hostLabel = data.hostname
            ? data.hostname + (data.port ? ':' + data.port : '')
            : (function () {
                try {
                    return new URL(requestUrl).host;
                } catch (_) {
                    return requestUrl || '目标地址';
                }
            })();

        if (!tests.length) {
            renderDebugResult(container, {
                tone: 'warning',
                icon: 'bi-exclamation-triangle',
                title: '未返回探测结果',
                elapsed: elapsed,
                subject: '<i class="bi bi-hdd-network me-1" aria-hidden="true"></i>' + debugEsc(hostLabel),
                summary: '接口报告成功，但没有返回任何 DNS / TCP / HTTP 探测项。',
                note: '下一步：查看后端日志后重试；若刚升级，请确认页面与后端版本一致。',
                details: detailRow('诊断地址', requestUrl) + detailRow('探测项数量', 0),
                detailsLabel: '查看详情'
            });
            return;
        }

        var dnsTest = null;
        var tcpTest = null;
        var httpTest = null;
        tests.forEach(function (test) {
            if (test.test === 'DNS解析' && !dnsTest) dnsTest = test;
            if ((test.test === 'TCP连接' || test.test === 'TCP直连') && !tcpTest) tcpTest = test;
            if (test.test === 'HTTP连接' && !httpTest) httpTest = test;
        });
        var dnsOk = !!(dnsTest && dnsTest.status === 'success');
        var tcpOk = !!(tcpTest && tcpTest.status === 'success');
        var httpOk = !!(httpTest && httpTest.status === 'success');
        var firstFailed = tests.find(function (test) { return test.status !== 'success'; });

        var tone = 'success';
        var title = '网络连接正常';
        var icon = 'bi-check-circle';
        var summary = '';
        var note = '';

        if (dnsOk && (tcpOk || httpOk)) {
            var passed = [];
            if (tcpOk) passed.push('TCP 直连');
            if (httpOk) passed.push('HTTP 连接');
            summary = 'DNS 解析' + (passed.length ? '、' + passed.join('、') : '') + '均已通过，Bangumi API 可以正常访问。';
            if (isDocker && tcpOk) summary += ' Docker 容器可以正常访问外部网络。';
            if (!httpOk) summary += ' 不过 HTTP 探测未通过，建议展开详情确认。';
        } else if (!dnsOk) {
            tone = 'danger';
            title = 'DNS 解析失败';
            icon = 'bi-x-circle';
            summary = '域名无法解析，这是连接失败的主要原因。';
            note = '下一步：先按下方建议排查 DNS；修复后重新诊断。';
        } else if (!tcpOk && !httpOk) {
            tone = 'warning';
            title = '连接被阻止';
            icon = 'bi-exclamation-triangle';
            summary = 'DNS 解析正常，但 TCP 与 HTTP 连接都无法建立，可能被防火墙或网络策略阻止。';
            note = '下一步：检查防火墙、端口与代理设置后重试。';
        } else if (!tcpOk && httpOk) {
            tone = 'info';
            title = '部分连接成功';
            icon = 'bi-info-circle';
            summary = 'TCP 直连失败，但 HTTP 连接成功，说明当前需要经由代理或反代访问。';
            note = '下一步：确认代理 / 反代配置是否符合预期。';
        } else {
            tone = 'info';
            title = '部分连接成功';
            icon = 'bi-info-circle';
            summary = 'TCP 可连通，但 HTTP 请求失败，可能是 TLS、反向代理或接口层问题。';
            note = '下一步：展开 HTTP 探测详情确认失败原因。';
        }

        if (firstFailed && firstFailed.message) {
            var failedNote = '失败项：' + (firstFailed.test || '探测') + ' — ' + firstFailed.message;
            note = note ? failedNote + ' ' + note : failedNote;
        }

        renderDebugResult(container, {
            tone: tone,
            icon: icon,
            title: title,
            elapsed: elapsed,
            subject: '<i class="bi bi-hdd-network me-1" aria-hidden="true"></i>' + debugEsc(hostLabel),
            summary: debugEsc(summary),
            note: note ? debugEsc(note) : '',
            details: renderDiagnosisDetail(data),
            detailsLabel: '查看诊断详情（' + tests.length + ' 项探测）'
        });
    }

    async function diagnoseBangumiNetwork() {
        var btn = document.getElementById('diagnose-bangumi-btn');
        var resultDiv = document.getElementById('bangumi-diagnosis-result');
        var urlInput = document.getElementById('bangumi-url');
        if (!btn || !resultDiv || !urlInput) return;
        if (toolBusy.diagnose) return;

        var url = urlInput.value.trim();
        if (!url) {
            showAlert('请填写要诊断的地址', 'warning', 3000);
            urlInput.focus();
            return;
        }

        var startedAt = performance.now();
        var run = startTool('diagnose');
        toolBusy.diagnose = true;
        setButtonBusy(btn, true, '诊断中...');
        showRunning(resultDiv, '正在诊断 DNS 解析、TCP 连接与 HTTP 连接…');

        try {
            var result = await requestJson(run.controller, '/api/network/diagnose', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ url: url })
            }, 60000);
            if (!isCurrent('diagnose', run.seq)) return;

            var elapsed = formatElapsed(performance.now() - startedAt);
            if (!result.response.ok) {
                renderHttpError(resultDiv, {
                    title: '诊断失败',
                    response: result.response,
                    data: result.data,
                    parseError: result.parseError,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            if (result.parseError || !result.data) {
                renderFormatError(resultDiv, {
                    title: '诊断失败',
                    response: result.response,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            if (result.data.status !== 'success' || !result.data.data) {
                renderUnexpectedResult(resultDiv, {
                    title: '诊断失败',
                    tone: 'danger',
                    message: result.data.message || result.data.detail || '接口未返回有效的诊断结果。',
                    elapsed: elapsed
                });
                return;
            }
            renderDiagnosisResult(resultDiv, result.data.data, elapsed, url);
        } catch (error) {
            if (!isCurrent('diagnose', run.seq)) return;
            renderException(resultDiv, {
                action: '网络诊断',
                error: error,
                timeoutMs: 60000,
                elapsed: formatElapsed(performance.now() - startedAt)
            });
        } finally {
            if (isCurrent('diagnose', run.seq)) {
                toolBusy.diagnose = false;
                setButtonBusy(btn, false);
            }
        }
    }

    // ===== 主机 / 端口连通性（只读） =====

    function autoFillHostAddress() {
        var hostInput = document.getElementById('test-host');
        if (!hostInput) return;
        var portInput = document.getElementById('test-port');
        var currentPort = (portInput && portInput.value) || '7890';
        var currentHost = window.location.hostname;
        var suggestedHost = '192.168.1.1';
        if (currentHost && currentHost.startsWith('192.168.')) {
            var parts = currentHost.split('.');
            if (parts.length === 4) suggestedHost = parts[0] + '.' + parts[1] + '.' + parts[2] + '.1';
        }
        hostInput.value = suggestedHost;
        hostInput.focus();
        showAlert('已自动填入 ' + suggestedHost + ':' + currentPort + '，这是基于当前网络环境的推测', 'info', 3000);
    }

    function renderHostResult(container, data, elapsed, fallbackHost, fallbackPort) {
        var tcpOk = !!data.tcp_reachable;
        var pingAvailable = data.ping_reachable !== null && data.ping_reachable !== undefined;
        var pingOk = !!data.ping_reachable;
        var hostLabel = (data.host || fallbackHost) + ':' + (data.port || fallbackPort);

        var details = detailRow('TCP 连接', (tcpOk ? '成功' : '失败')
            + (data.tcp_time != null ? '（' + data.tcp_time + ' ms）' : ''));
        if (pingAvailable) {
            details += detailRow('Ping', (pingOk ? '成功' : '失败或无权限')
                + (data.ping_time != null ? '（平均 ' + data.ping_time + ' ms）' : ''));
        }
        if (data.details) details += detailRow('详细信息', data.details);

        renderDebugResult(container, {
            tone: tcpOk ? 'success' : 'danger',
            icon: tcpOk ? 'bi-check-circle' : 'bi-x-circle',
            title: tcpOk ? '连接成功' : '连接失败',
            elapsed: elapsed,
            subject: '<i class="bi bi-hdd-network me-1" aria-hidden="true"></i>' + debugEsc(hostLabel),
            summary: tcpOk
                ? '目标主机和端口可以正常访问，只做了连通性探测，没有改动任何配置。'
                : '无法连接到目标主机的该端口。',
            note: tcpOk ? '' : '下一步：确认主机可达、端口已开放，并检查本机与目标之间的防火墙 / 安全软件。',
            details: details,
            detailsLabel: '查看连通性详情'
        });
    }

    async function testHostConnectivity() {
        var btn = document.getElementById('test-host-btn');
        var resultDiv = document.getElementById('host-test-result');
        var hostInput = document.getElementById('test-host');
        if (!btn || !resultDiv || !hostInput) return;
        if (toolBusy.host) return;

        var host = hostInput.value.trim();
        if (!host) {
            showAlert('请输入主机地址', 'warning', 3000);
            hostInput.focus();
            return;
        }
        var port = parseInt(document.getElementById('test-port').value, 10);
        if (!Number.isFinite(port) || port < 1 || port > 65535) {
            showAlert('端口需为 1–65535 之间的数字', 'warning', 3000);
            var portInput = document.getElementById('test-port');
            if (portInput) portInput.focus();
            return;
        }
        var timeoutValue = parseInt(document.getElementById('test-timeout').value, 10);
        var timeout = Number.isFinite(timeoutValue) && timeoutValue > 0 ? Math.min(timeoutValue, 30) : 5;
        var requestTimeoutMs = timeout * 1000 + 15000;

        var startedAt = performance.now();
        var run = startTool('host');
        toolBusy.host = true;
        setButtonBusy(btn, true, '测试中...');
        showRunning(resultDiv, '正在测试 ' + host + ':' + port + ' 的连通性…');

        try {
            var result = await requestJson(run.controller, '/api/proxy/test-host', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ host: host, port: port, timeout: timeout })
            }, requestTimeoutMs);
            if (!isCurrent('host', run.seq)) return;

            var elapsed = formatElapsed(performance.now() - startedAt);
            if (!result.response.ok) {
                renderHttpError(resultDiv, {
                    title: '测试失败',
                    response: result.response,
                    data: result.data,
                    parseError: result.parseError,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            if (result.parseError || !result.data) {
                renderFormatError(resultDiv, {
                    title: '测试失败',
                    response: result.response,
                    raw: result.raw,
                    elapsed: elapsed
                });
                return;
            }
            if (result.data.status !== 'success' || !result.data.data) {
                renderUnexpectedResult(resultDiv, {
                    title: '测试失败',
                    tone: 'danger',
                    message: result.data.message || result.data.detail || '接口未返回有效的连通性结果。',
                    elapsed: elapsed
                });
                return;
            }
            renderHostResult(resultDiv, result.data.data, elapsed, host, port);
        } catch (error) {
            if (!isCurrent('host', run.seq)) return;
            renderException(resultDiv, {
                action: '连通性测试',
                error: error,
                timeoutMs: requestTimeoutMs,
                elapsed: formatElapsed(performance.now() - startedAt)
            });
        } finally {
            if (isCurrent('host', run.seq)) {
                toolBusy.host = false;
                setButtonBusy(btn, false);
            }
        }
    }

    // ===== 页面结构：手机可折叠标题 + 桌面分区导航高亮 =====

    function setupSectionCollapse() {
        var sections = Array.prototype.slice.call(document.querySelectorAll('[data-debug-section]'));
        if (!sections.length || typeof window.matchMedia !== 'function') return;

        var media = window.matchMedia(MOBILE_QUERY);

        function setExpanded(section, expanded) {
            var toggle = section.querySelector('.debug-section__toggle');
            var body = section.querySelector('.debug-section__body');
            if (!toggle || !body) return;
            body.hidden = !expanded;
            toggle.setAttribute('aria-expanded', expanded ? 'true' : 'false');
            section.classList.toggle('is-collapsed', !expanded);
        }

        function applyMode() {
            var isMobile = media.matches;
            sections.forEach(function (section, index) {
                var toggle = section.querySelector('.debug-section__toggle');
                var body = section.querySelector('.debug-section__body');
                if (!toggle || !body) return;
                toggle.disabled = !isMobile;
                if (!isMobile) {
                    body.hidden = false;
                    toggle.setAttribute('aria-expanded', 'true');
                    section.classList.remove('is-collapsed');
                    return;
                }
                if (!section.dataset.collapseInit) {
                    section.dataset.collapseInit = '1';
                    setExpanded(section, index === 0);
                } else {
                    setExpanded(section, toggle.getAttribute('aria-expanded') !== 'false');
                }
            });
        }

        sections.forEach(function (section) {
            var toggle = section.querySelector('.debug-section__toggle');
            if (!toggle) return;
            toggle.addEventListener('click', function () {
                if (toggle.disabled) return;
                var expanded = toggle.getAttribute('aria-expanded') === 'true';
                setExpanded(section, !expanded);
            });
        });

        if (typeof media.addEventListener === 'function') {
            media.addEventListener('change', applyMode);
        } else if (typeof media.addListener === 'function') {
            media.addListener(applyMode);
        }
        applyMode();
    }

    function setupSectionNav() {
        var links = Array.prototype.slice.call(document.querySelectorAll('[data-debug-nav]'));
        if (!links.length) return;
        var items = links.map(function (link) {
            var target = link.getAttribute('href') || '';
            var section = target ? document.querySelector(target) : null;
            return section ? { link: link, section: section } : null;
        }).filter(Boolean);
        if (!items.length) return;

        var ticking = false;

        function updateActive() {
            ticking = false;
            var offset = 120;
            var active = items[0];
            items.forEach(function (item) {
                if (item.section.getBoundingClientRect().top <= offset) active = item;
            });
            var doc = document.documentElement;
            if (window.innerHeight + window.scrollY >= doc.scrollHeight - 2) {
                active = items[items.length - 1];
            }
            items.forEach(function (item) {
                var isActive = item === active;
                item.link.classList.toggle('is-active', isActive);
                if (isActive) item.link.setAttribute('aria-current', 'true');
                else item.link.removeAttribute('aria-current');
            });
        }

        function schedule() {
            if (ticking) return;
            ticking = true;
            window.requestAnimationFrame(updateActive);
        }

        window.addEventListener('scroll', schedule, { passive: true });
        window.addEventListener('resize', schedule);
        window.addEventListener('hashchange', schedule);
        updateActive();
    }

    function initDebugPage() {
        setupSectionCollapse();
        setupSectionNav();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initDebugPage);
    } else {
        initDebugPage();
    }

    // 供模板内联 onclick 调用（保持与旧版相同的全局函数名）
    window.testMatch = testMatch;
    window.testSync = testSync;
    window.triggerFeiniuManualSync = triggerFeiniuManualSync;
    window.triggerFongmiDebugScan = triggerFongmiDebugScan;
    window.fongmiDebugSync = fongmiDebugSync;
    window.diagnoseBangumiNetwork = diagnoseBangumiNetwork;
    window.testHostConnectivity = testHostConnectivity;
    window.autoFillHostAddress = autoFillHostAddress;
})();
