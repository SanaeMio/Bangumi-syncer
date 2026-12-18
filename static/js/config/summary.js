/** AI 追番总结任务 CRUD、流式测试与通知类型加载（config 页）。 */

// ========== AI 追番总结 ==========

async function loadSummaryJobs() {
  try {
    const d = await apiFetch('/api/summary/jobs')
    if (d.status === 'success') {
      renderSummaryJobs(d.data)
    }
  } catch (e) {
    showAlert('加载总结任务失败: ' + e.message, 'danger')
  }
}

function renderSummaryJobs(jobs) {
  const list = document.getElementById('summary-jobs-list')
  const empty = document.getElementById('summary-jobs-empty')
  if (!jobs || jobs.length === 0) {
    list.innerHTML = ''
    empty.style.display = 'block'
    return
  }
  empty.style.display = 'none'
  list.innerHTML = jobs
    .map(
      (job) => `
      <div class="col-md-6">
          <div class="card border ${job.enabled ? 'border-primary' : 'border-secondary'}">
              <div class="card-body">
                  <div class="d-flex justify-content-between align-items-start mb-2">
                      <div class="d-flex align-items-center">
                          <i class="bi bi-journal-check ${job.enabled ? 'text-success' : 'text-muted'} me-2"></i>
                          <h6 class="card-title mb-0">${escapeHtml(job.name)}</h6>
                      </div>
                      <div class="form-check form-switch">
                          <input class="form-check-input" type="checkbox" ${job.enabled ? 'checked' : ''}
                                 onchange="toggleSummaryJob('${escapeHtml(job.name).replace(/'/g, "\\'")}', this.checked)">
                      </div>
                  </div>
                  <p class="card-text small text-muted mb-2">
                      <i class="bi bi-clock me-1"></i>${escapeHtml(job.cron)} | 回溯: ${job.lookback_days}天 | 上限: ${job.max_records}条${job.user_name ? ' | <i class="bi bi-person me-1"></i>' + escapeHtml(job.user_name) : ''}
                  </p>
                  <div class="d-flex gap-2">
                      <button type="button" class="btn btn-sm btn-outline-primary" onclick="editSummaryJob('${escapeHtml(job.name).replace(/'/g, "\\'")}')"><i class="bi bi-pencil me-1"></i>编辑</button>
                      <button type="button" class="btn btn-sm btn-outline-danger" onclick="confirmDeleteSummaryJob('${escapeHtml(job.name).replace(/'/g, "\\'")}')"><i class="bi bi-trash me-1"></i>删除</button>
                      <button type="button" class="btn btn-sm btn-outline-info" onclick="testSummaryJob('${escapeHtml(job.name).replace(/'/g, "\\'")}')"><i class="bi bi-play-fill me-1"></i>测试</button>
                      <button type="button" class="btn btn-sm btn-outline-warning" onclick="triggerSummaryJob('${escapeHtml(job.name).replace(/'/g, "\\'")}')"><i class="bi bi-lightning-charge me-1"></i>触发</button>
                  </div>
              </div>
          </div>
      </div>
  `,
    )
    .join('')
  window._summaryJobs = jobs
}

function showSummaryJobModal() {
  document.getElementById('summary-job-old-name').value = ''
  document.getElementById('summaryJobModalTitle').textContent =
    '新建追番总结任务'
  // 生成不重复的默认名称：找出已有 "追番总结 N" 中最大 N，+1
  var existingJobs = window._summaryJobs || []
  var maxN = 0
  existingJobs.forEach(function (j) {
    var m = j.name && j.name.match(/^追番总结\s*(\d+)$/)
    if (m) {
      var n = parseInt(m[1], 10)
      if (n > maxN) maxN = n
    }
  })
  document.getElementById('summary-job-name').value = '追番总结 ' + (maxN + 1)
  document.getElementById('summary-job-cron').value = '0 21 * * *'
  document.getElementById('summary-job-lookback').value = '1'
  document.getElementById('summary-job-user').value = ''
  document.getElementById('summary-job-max-records').value = '-1'
  document.getElementById('summary-job-memory-limit').value = '0'
  document.getElementById('summary-job-related-limit').value = '0'
  document.getElementById('summary-thinking-level').value = 'off'
  document.getElementById('summary-job-clear-memory-btn').disabled = true
  document.getElementById('summary-job-prompt').value =
    '你是一个轻松有趣的追番助手。用户会给你一段指定时间范围内的观影记录，请你用亲切自然的中文生成追番总结。\n\n' +
    '规则：\n' +
    '1. 如果记录为 0 条，告知用户"这段时间还没有追番记录哦~"\n' +
    '2. 按番剧分组，简要描述观看进度（如"《芙莉莲》追到 S1E10"）\n' +
    '3. 如果涉及多用户（记录中 user_name 不同），按用户分开描述\n' +
    '4. 加一两句轻松评论，语气像朋友聊天，不要太正式\n' +
    '5. 限制在 300 字以内'
  if (window.refreshAllCronPreviews) window.refreshAllCronPreviews()
  showModal('summaryJobModal')
}

async function clearSummaryMemory() {
  var name = document.getElementById('summary-job-name').value
  if (!name) return
  const ok = await appConfirmDialog({
    title: '清空任务记忆',
    message: `确定清空任务「${name}」的全部记忆吗？此操作不可恢复。`,
    confirmText: '清空记忆',
    danger: true,
  })
  if (!ok) {
    return
  }
  try {
    var d = await apiFetch(
      '/api/summary/jobs/' + encodeURIComponent(name) + '/clear-memory',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirm: true }),
      },
    )
    if (d.status === 'success') {
      showAlert('任务记忆已清空（' + d.deleted_records + ' 条）', 'success')
    } else {
      showAlert('清空失败: ' + (d.message || apiErrorMessage(d, '') || '未知错误'), 'danger')
    }
  } catch (e) {
    showAlert('清空失败: ' + e.message, 'danger')
  }
}

async function editSummaryJob(name) {
  try {
    const d = await apiFetch('/api/summary/jobs')
    var decoded = decodeURIComponent(name)
    const job = d.data.find((j) => j.name === decoded)
    if (!job) {
      showAlert('任务未找到', 'danger')
      return
    }
    document.getElementById('summary-job-old-name').value = job.name
    document.getElementById('summaryJobModalTitle').textContent =
      '编辑追番总结任务'
    document.getElementById('summary-job-name').value = job.name
    document.getElementById('summary-job-cron').value = job.cron
    document.getElementById('summary-job-lookback').value = job.lookback_days
    document.getElementById('summary-job-user').value = job.user_name || ''
    document.getElementById('summary-job-max-records').value = job.max_records
    document.getElementById('summary-job-memory-limit').value =
      job.memory_limit || 0
    document.getElementById('summary-job-related-limit').value =
      job.related_limit || 0
    document.getElementById('summary-thinking-level').value =
      job.thinking_level || 'off'
    document.getElementById('summary-job-clear-memory-btn').disabled = false
    document.getElementById('summary-job-prompt').value =
      job.system_prompt || ''
    if (window.refreshAllCronPreviews) window.refreshAllCronPreviews()
    showModal('summaryJobModal')
  } catch (e) {
    showAlert('加载失败: ' + e.message, 'danger')
  }
}

async function saveSummaryJob() {
  var oldName = document.getElementById('summary-job-old-name').value
  // 最大记录数：只允许 -1（不限制）或正整数；用正则严格校验，避免 parseInt 静默截断
  var mrRaw = document.getElementById('summary-job-max-records').value
  if (!/^-1$|^[1-9]\d*$/.test(mrRaw)) {
    showAlert('最大记录数只能填 -1（不限制）或正整数', 'danger')
    return
  }
  var mrVal = parseInt(mrRaw, 10)
  var data = {
    name: document.getElementById('summary-job-name').value,
    cron: document.getElementById('summary-job-cron').value,
    lookback_days:
      parseInt(document.getElementById('summary-job-lookback').value) || 1,
    user_name: document.getElementById('summary-job-user').value,
    max_records: mrVal,
    memory_limit: parseInt(
      document.getElementById('summary-job-memory-limit').value,
      10,
    ) || 0,
    related_limit: parseInt(
      document.getElementById('summary-job-related-limit').value,
      10,
    ) || 0,
    thinking_level: document.getElementById('summary-thinking-level').value,
    system_prompt: document.getElementById('summary-job-prompt').value,
  }
  // 前端校验：名称不能含逗号，不能与已有任务重名
  if (data.name.indexOf(',') !== -1) {
    showAlert('任务名称不能包含逗号（,）', 'danger')
    return
  }
  // 最大记录数校验：只允许 -1（不限制）或正整数
  if (
    data.max_records !== -1 &&
    (isNaN(data.max_records) || data.max_records <= 0)
  ) {
    showAlert('最大记录数只能填 -1（不限制）或正整数', 'danger')
    return
  }
  // 记忆条数校验：0-1000 整数（0=关闭记忆），用正则+Number 严格校验
  // 避免 parseInt 静默截断（"1.5"→1、"1e3"→1、"0x10"→16 无 radix 可绕过）
  var memRaw = document.getElementById('summary-job-memory-limit').value
  if (!/^\d+$/.test(memRaw)) {
    showAlert('记忆条数需为 0-1000 的整数（0=关闭记忆）', 'danger')
    return
  }
  var memVal = parseInt(memRaw, 10)
  if (memVal < 0 || memVal > 1000) {
    showAlert('记忆条数需为 0-1000 的整数（0=关闭记忆）', 'danger')
    return
  }
  // 同剧关联条数校验：0-1000 整数（0=关闭），用正则+Number 严格校验
  var relRaw = document.getElementById('summary-job-related-limit').value
  if (!/^\d+$/.test(relRaw)) {
    showAlert('同剧关联条数需为 0-1000 的整数（0=关闭）', 'danger')
    return
  }
  var relVal = parseInt(relRaw, 10)
  if (relVal < 0 || relVal > 1000) {
    showAlert('同剧关联条数需为 0-1000 的整数（0=关闭）', 'danger')
    return
  }
  var jobs = window._summaryJobs || []
  var dup = jobs.find(function (j) {
    return j.name === data.name && j.name !== oldName
  })
  if (dup) {
    showAlert('任务名称 "' + data.name + '" 已存在，请使用其他名称', 'danger')
    return
  }
  try {
    var path, method
    if (oldName) {
      path = '/api/summary/jobs/' + encodeURIComponent(oldName)
      method = 'PUT'
    } else {
      path = '/api/summary/jobs'
      method = 'POST'
    }
    var d = await apiFetch(path, {
      method: method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    })
    if (d.status === 'success') {
      hideModal('summaryJobModal')
      showAlert(oldName ? '任务已更新' : '任务已创建', 'success')
      loadSummaryJobs()
    } else {
      showAlert(
        '保存失败: ' + (d.message || apiErrorMessage(d, '') || '未知错误'),
        'danger',
      )
    }
  } catch (e) {
    showAlert('保存失败: ' + e.message, 'danger')
  }
}

function confirmDeleteSummaryJob(name) {
  document.getElementById('delete-summary-name').textContent = name
  var encoded = encodeURIComponent(name)
  const modal = getModal('deleteSummaryModal')
  document.getElementById('delete-summary-confirm').onclick = async () => {
    try {
      const d = await apiFetch('/api/summary/jobs/' + encoded, {
        method: 'DELETE',
      })
      if (d.status === 'success') {
        modal.hide()
        showAlert('任务已删除', 'success')
        loadSummaryJobs()
      } else {
        showAlert('删除失败: ' + (d.message || '未知错误'), 'danger')
      }
    } catch (e) {
      showAlert('删除失败: ' + e.message, 'danger')
    }
  }
  modal.show()
}

async function toggleSummaryJob(name, enabled) {
  try {
    await apiFetch('/api/summary/jobs/' + encodeURIComponent(name), {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    })
    loadSummaryJobs()
  } catch (e) {
    showAlert('操作失败: ' + e.message, 'danger')
  }
}

// ========== 追番总结测试/触发 ==========

async function testSummaryJob(name) {
  var btn = event && event.target ? event.target.closest('button') : null
  await setButtonLoading(btn, '测试中...', async () => {
    await streamSummaryTest(name)
  })
}

// 流式试生成：SSE 增量渲染摘要文本，done 后展示用量/延迟（T9）

function streamSummaryTest(name) {
  return new Promise((resolve) => {
    var url =
      '/api/summary/jobs/' + encodeURIComponent(name) + '/test/stream'
    var source = new EventSource(url)
    var text = ''
    var finished = false
    var finalize = () => {
      if (finished) return
      finished = true
      source.close()
      resolve()
    }

    document.getElementById('summary-test-modal-job').textContent = name
    document.getElementById('summary-test-modal-info').innerHTML =
      '流式生成中...'
    document.getElementById('summary-test-modal-text').textContent = ''
    showModal('summaryTestResultModal')

    source.onmessage = (ev) => {
      var data
      try {
        data = JSON.parse(ev.data)
      } catch (e) {
        return // 非 JSON 数据（如心跳）忽略
      }
      if (data.type === 'delta') {
        text += data.text || ''
        document.getElementById('summary-test-modal-text').textContent = text
      } else if (data.type === 'done') {
        document.getElementById('summary-test-modal-info').innerHTML =
          '模型: ' +
          escapeHtml(data.model || '') +
          ' | Token: P' +
          data.prompt_tokens +
          '/C' +
          data.completion_tokens +
          '/T' +
          data.total_tokens +
          ' | 延迟: ' +
          data.latency_ms +
          'ms | 记录数: ' +
          data.record_count
        if (!text) {
          document.getElementById('summary-test-modal-text').textContent =
            '（无输出）'
        }
        finalize()
      } else if (data.type === 'error') {
        document.getElementById('summary-test-modal-info').innerHTML = ''
        showAlert('测试失败: ' + (data.message || '未知错误'), 'danger')
        finalize()
      }
      // type === 'thinking' 暂不展示，忽略即可
    }

    source.onerror = () => {
      if (finished) return // done/error 后主动 close 触发的 onerror
      showAlert('测试连接中断', 'danger')
      finalize()
    }
  })
}

async function triggerSummaryJob(name) {
  var btn = event && event.target ? event.target.closest('button') : null
  await setButtonLoading(btn, '触发中...', async () => {
    try {
      var d = await apiFetch(
        '/api/summary/jobs/' + encodeURIComponent(name) + '/trigger',
        { method: 'POST' },
      )
      if (d.status === 'success') {
        showAlert('任务 "' + name + '" 已触发执行', 'success')
      } else if (d.status === 'skipped') {
        showAlert(d.message || '任务正在执行中，本次触发已跳过', 'warning')
      } else {
        showAlert('触发失败: ' + (d.message || '未知错误'), 'danger')
      }
    } catch (e) {
      showAlert('触发请求失败: ' + e.message, 'danger')
    }
  })
}

// ========== 动态通知类型 (AI 追番总结) ==========

async function loadSummaryNotificationTypes(containerId, selectedTypesStr) {
  try {
    const container = document.getElementById(containerId)
    if (!container) return
    container
      .querySelectorAll('.summary-type-option')
      .forEach((el) => el.remove())

    const d = await apiFetch('/api/summary/jobs')
    if (d.status !== 'success' || !d.data || d.data.length === 0) return

    const selectedTypes = selectedTypesStr ? selectedTypesStr.split(',') : []

    d.data.forEach((job) => {
      const div = document.createElement('div')
      div.className = 'form-check summary-type-option'
      div.innerHTML = `
              <input class="form-check-input" type="checkbox"
                     value="${job.notification_type}" id="${containerId.replace('s-container', '')}-${job.notification_type}"
                     ${selectedTypes.includes(job.notification_type) ? 'checked' : ''}>
              <label class="form-check-label" for="${containerId.replace('s-container', '')}-${job.notification_type}">
                  AI 追番 - ${escapeHtml(job.name)}
              </label>
          `
      container.appendChild(div)
    })
  } catch (e) {
    /* 如果 summary API 不可用，就不显示追番总结类型 */
  }
}
