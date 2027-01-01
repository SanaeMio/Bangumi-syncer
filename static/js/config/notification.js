/** 通知渠道（插件配置页）与通知规则：Webhook / 邮件 / 企业微信 / 钉钉的内联编辑、规则 CRUD、通知类型复选框。 */

// ========== 邮件配置管理 ==========

// 切换邮件配置启用状态

async function toggleEmailEnabled(emailId, enabled) {
  try {
    const data = await apiFetch(`/api/notification/emails/${emailId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: enabled }),
    })

    if (data.status === 'success') {
      showAlert(enabled ? '邮件配置已启用' : '邮件配置已禁用', 'success')
      await loadEmailListInChannelModal()
    } else {
      showAlert('操作失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('切换邮件配置状态失败:', error)
    showAlert('操作失败', 'danger')
  }
}

// 测试邮件配置

async function testEmail(emailId) {
  const button = event.target.closest('button')
  await setButtonLoading(button, '测试中...', async () => {
    try {
      const data = await apiFetch(
        `/api/notification/emails/${emailId}/test`,
        {
          method: 'POST',
        },
      )

      if (data.status === 'success') {
        const emailResult = data.data.email.emails[0]
        if (emailResult.success) {
          showAlert('邮件测试成功', 'success')
        } else {
          showAlert('邮件测试失败: ' + emailResult.message, 'warning')
        }
      } else {
        showAlert('测试失败: ' + data.message, 'danger')
      }
    } catch (error) {
      console.error('测试邮件失败:', error)
      showAlert('测试邮件失败', 'danger')
    }
  })
}

// ========== 通知规则管理 ==========

async function loadNotificationRules() {
  try {
    const data = await apiFetch('/api/notification/rules')
    if (data.status === 'success') {
      renderNotificationRules(data.data)
    } else {
      console.error('加载通知规则失败:', data.message)
    }
  } catch (error) {
    console.error('加载通知规则失败:', error)
  }
}

function renderNotificationRules(rules) {
  const container = document.getElementById('notification-rules-list')
  const empty = document.getElementById('notification-rules-empty')

  if (!rules || rules.length === 0) {
    container.innerHTML = ''
    empty.style.display = 'block'
    return
  }
  empty.style.display = 'none'

  let html = ''
  rules.forEach((rule) => {
    const typesDisplay =
      rule.types === 'all' || !rule.types
        ? '<span class="badge bg-secondary">全部事件</span>'
        : rule.types
            .split(',')
            .map((t) => `<span class="badge bg-info">${t.trim()}</span>`)
            .join(' ')

    const channelIcons = {
      webhook: 'bi-link-45deg',
      email: 'bi-envelope',
      wecom: 'bi-wechat',
      dingtalk: 'bi-chat-dots',
    }
    const channelsDisplay = rule.channels
      ? rule.channels
          .split(',')
          .map((c) => {
            const parts = c.trim().split('-')
            const type = parts[1] || 'unknown'
            const icon = channelIcons[type] || 'bi-bell'
            return `<span class="badge bg-primary"><i class="bi ${icon} me-1"></i>${type} #${parts[2] || '?'}</span>`
          })
          .join(' ')
      : '<span class="badge bg-warning text-dark">未配置渠道</span>'

    const statusBadge = rule.enabled
      ? '<span class="badge bg-success-subtle text-success border border-success-subtle ms-2">启用</span>'
      : '<span class="badge bg-secondary-subtle text-secondary border border-secondary-subtle ms-2">禁用</span>'

    html += `
          <div class="col-12">
              <div class="card border ${rule.enabled ? 'border-primary' : 'border-secondary'}">
                  <div class="card-body py-3">
                      <div class="d-flex justify-content-between align-items-center mb-2">
                          <div class="d-flex align-items-center">
                              <i class="bi ${rule.enabled ? 'bi-bell-fill text-primary' : 'bi-bell-slash text-muted'} me-2"></i>
                              <h6 class="card-title mb-0">${escapeHtml(rule.name)}</h6>
                              ${statusBadge}
                          </div>
                          <div class="form-check form-switch mb-0">
                              <input class="form-check-input" type="checkbox"
                                     id="rule-enabled-${rule.id}"
                                     ${rule.enabled ? 'checked' : ''}
                                     onchange="toggleRuleEnabled(${rule.id}, this.checked)">
                              <label class="form-check-label" for="rule-enabled-${rule.id}"></label>
                          </div>
                      </div>
                      <div class="d-flex flex-wrap gap-2 mb-2">
                          <span class="text-muted small"><i class="bi bi-lightning me-1"></i>事件</span>
                          ${typesDisplay}
                      </div>
                      <div class="d-flex flex-wrap gap-2 mb-3">
                          <span class="text-muted small"><i class="bi bi-sliders me-1"></i>渠道</span>
                          ${channelsDisplay}
                      </div>
                      <div class="d-flex gap-2">
                          <button type="button" class="btn btn-sm btn-outline-primary" onclick="showNotificationRuleModal(${rule.id})">
                              <i class="bi bi-pencil me-1"></i>编辑
                          </button>
                          <button type="button" class="btn btn-sm btn-outline-danger" onclick="showDeleteRuleModal(${rule.id})">
                              <i class="bi bi-trash me-1"></i>删除
                          </button>
                      </div>
                  </div>
              </div>
          </div>
      `
  })
  container.innerHTML = html
}

async function showNotificationRuleModal(ruleId) {
  // 加载通知类型
  await loadNotificationTypes(
    'notification-rule-types-container',
    'rule-type-',
  )
  // 加载渠道列表
  await loadNotificationChannelsForRule()

  if (ruleId) {
    try {
      const data = await apiFetch('/api/notification/rules')
      if (data.status === 'success') {
        const rule = data.data.find((r) => r.id === ruleId)
        if (rule) {
          document.getElementById('notification-rule-modal-title').textContent =
            '编辑通知规则'
          document.getElementById('notification-rule-id').value = rule.id
          document.getElementById('notification-rule-enabled').checked =
            rule.enabled
          document.getElementById('notification-rule-name').value = rule.name
          setNotificationTypeCheckboxes('rule-type-', rule.types)
          setRuleChannelsCheckboxes(rule.channels)
          showModal('notificationRuleModal')
          return
        }
      }
    } catch (error) {
      console.error('加载规则失败:', error)
    }
  } else {
    document.getElementById('notification-rule-modal-title').textContent =
      '新建通知规则'
    document.getElementById('notification-rule-id').value = ''
    document.getElementById('notification-rule-enabled').checked = true
    document.getElementById('notification-rule-name').value = ''
    clearNotificationTypeCheckboxes('rule-type-')
    clearRuleChannelsCheckboxes()
    showModal('notificationRuleModal')
  }
}

async function loadNotificationChannelsForRule() {
  const container = document.getElementById(
    'notification-rule-channels-container',
  )
  if (!container) return
  // 已填充则保留（避免重复加载导致选中状态丢失）
  if (container.children.length > 0) return

  try {
    const data = await apiFetch('/api/notification/channels')
    const channels = data.data || []
    const frag = document.createDocumentFragment()

    if (channels.length === 0) {
      container.innerHTML =
        '<p class="notification-rule-empty">暂无可用渠道，请先到插件中心对应插件里添加。</p>'
      return
    }

    // 按渠道类型分组，便于直观选择
    const typeLabelMap = {
      webhook: 'Webhook',
      email: '邮件',
      wecom: '企业微信',
      dingtalk: '钉钉',
      in_app: '站内信',
    }
    const groups = {}
    channels.forEach(function (ch) {
      const t = ch.type || 'other'
      if (!groups[t]) groups[t] = []
      groups[t].push(ch)
    })

    Object.keys(groups).forEach(function (type) {
      const header = document.createElement('div')
      header.className = 'notification-rule-group-title'
      const name = document.createElement('span')
      name.className = 'notification-rule-group-title__name'
      name.textContent = typeLabelMap[type] || type
      const count = document.createElement('span')
      count.className = 'notification-rule-group-title__count'
      count.textContent = String(groups[type].length)
      header.appendChild(name)
      header.appendChild(count)
      frag.appendChild(header)

      groups[type].forEach(function (ch) {
        const div = document.createElement('div')
        div.className =
          'form-check notification-rule-option rule-channel-item'
        const input = document.createElement('input')
        input.className =
          'form-check-input rule-channel-checkbox notification-rule-option__check'
        input.type = 'checkbox'
        input.id = 'rule-channel-' + ch.identifier
        input.value = ch.identifier
        const label = document.createElement('label')
        label.className =
          'form-check-label notification-rule-option__label flex-grow-1'
        label.htmlFor = 'rule-channel-' + ch.identifier
        label.innerHTML =
          '<span class="notification-rule-option__name">' +
          escapeHtml(ch.label) +
          '</span>'
        div.appendChild(input)
        div.appendChild(label)
        frag.appendChild(div)
      })
    })
    container.appendChild(frag)
  } catch (e) {
    console.error('加载通知渠道失败:', e)
  }
}

function setRuleChannelsCheckboxes(channelsStr) {
  document.querySelectorAll('.rule-channel-checkbox').forEach((cb) => {
    cb.checked = false
  })
  if (!channelsStr) return
  const ids = channelsStr
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
  ids.forEach((id) => {
    const cb = document.getElementById('rule-channel-' + id)
    if (cb) cb.checked = true
  })
}

function clearRuleChannelsCheckboxes() {
  document.querySelectorAll('.rule-channel-checkbox').forEach((cb) => {
    cb.checked = false
  })
}

function getRuleChannelsCheckboxes() {
  return Array.from(
    document.querySelectorAll('.rule-channel-checkbox:checked'),
  )
    .map((cb) => cb.value)
    .join(',')
}

async function saveNotificationRule() {
  const ruleId = document.getElementById('notification-rule-id').value
  const ruleData = {
    name: document.getElementById('notification-rule-name').value.trim(),
    enabled: document.getElementById('notification-rule-enabled').checked,
    types: getNotificationTypeCheckboxes('rule-type-'),
    channels: getRuleChannelsCheckboxes(),
  }

  if (!ruleData.name) {
    showAlert('请填写规则名称', 'warning')
    return
  }

  // 渠道必填验证
  if (!ruleData.channels) {
    showAlert('请至少选择一个通知渠道', 'warning')
    const channelsContainer = document.getElementById(
      'notification-rule-channels-container',
    )
    channelsContainer.classList.add('border-danger')
    channelsContainer.scrollIntoView({ behavior: 'smooth', block: 'center' })
    setTimeout(() => {
      channelsContainer.classList.remove('border-danger')
    }, 3000)
    return
  }

  try {
    let data
    if (ruleId) {
      data = await apiFetch(`/api/notification/rules/${ruleId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(ruleData),
      })
    } else {
      data = await apiFetch('/api/notification/rules', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(ruleData),
      })
    }

    if (data.status === 'success') {
      showAlert(ruleId ? '通知规则更新成功' : '通知规则创建成功', 'success')
      hideModal('notificationRuleModal')
      await loadNotificationRules()
    } else {
      showAlert('保存失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('保存通知规则失败:', error)
    showAlert('保存通知规则失败', 'danger')
  }
}

async function toggleRuleEnabled(ruleId, enabled) {
  try {
    const data = await apiFetch(`/api/notification/rules/${ruleId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: enabled }),
    })

    if (data.status === 'success') {
      showAlert(enabled ? '规则已启用' : '规则已禁用', 'success')
      await loadNotificationRules()
    } else {
      showAlert('操作失败: ' + data.message, 'danger')
      document.getElementById(`rule-enabled-${ruleId}`).checked = !enabled
    }
  } catch (error) {
    console.error('切换规则状态失败:', error)
    showAlert('操作失败', 'danger')
    document.getElementById(`rule-enabled-${ruleId}`).checked = !enabled
  }
}

function showDeleteRuleModal(ruleId) {
  document.getElementById('delete-rule-id').value = ruleId
  showModal('deleteRuleModal')
}

async function deleteNotificationRule() {
  const ruleId = document.getElementById('delete-rule-id').value
  try {
    const data = await apiFetch(`/api/notification/rules/${ruleId}`, {
      method: 'DELETE',
    })
    if (data.status === 'success') {
      showAlert('通知规则删除成功', 'success')
      hideModal('deleteRuleModal')
      await loadNotificationRules()
    } else {
      showAlert('删除失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('删除通知规则失败:', error)
    showAlert('删除通知规则失败', 'danger')
  }
}

// ========== 渠道配置（插件页；旧弹窗入口已改跳转） ==========

function bindChannelConfigTabSlide() {
  const modal = document.getElementById('channelConfigModal')
  if (!modal || modal.dataset.tabsBound === '1') return
  const tablist = modal.querySelector('#channelConfigTabs')
  const container = modal.querySelector('#channelConfigTabContent')
  if (!tablist || !container) return
  modal.dataset.tabsBound = '1'

  const tabs = Array.from(tablist.querySelectorAll('[data-bs-toggle="tab"]'))
  const panes = Array.from(container.querySelectorAll('.tab-pane'))
  const body = modal.querySelector('.modal-body')
  let cleanupTimer = null
  let activeSlide = null

  function syncTabAria(activeTab) {
    tabs.forEach((tab) => {
      const selected = tab === activeTab
      tab.setAttribute('aria-selected', selected ? 'true' : 'false')
      tab.tabIndex = selected ? 0 : -1
    })
  }

  function finishSlide() {
    if (cleanupTimer) {
      window.clearTimeout(cleanupTimer)
      cleanupTimer = null
    }
    container.classList.remove(
      'is-tab-switching',
      'is-sliding-left',
      'is-sliding-right',
    )
    container.style.height = ''
    container
      .querySelectorAll('.channel-pane-leaving, .channel-pane-entering')
      .forEach((pane) => {
        pane.classList.remove('channel-pane-leaving', 'channel-pane-entering')
      })
    activeSlide = null
  }

  function onShowTab(event) {
    const tab = event.target
    if (!tab) return
    syncTabAria(tab)
    const selector = tab.getAttribute('data-bs-target')
    if (!selector) return
    const nextPane = container.querySelector(selector)
    if (!nextPane) return
    const prevPane = container.querySelector('.tab-pane.active')
    if (!prevPane || prevPane === nextPane) return
    finishSlide()
    if (body) body.scrollTop = 0
    if (prefersReducedMotion()) return

    const fromIndex = panes.indexOf(prevPane)
    const toIndex = panes.indexOf(nextPane)
    if (fromIndex < 0 || toIndex < 0) return
    const direction = toIndex > fromIndex ? 'left' : 'right'
    container.style.height = container.getBoundingClientRect().height + 'px'
    container.classList.add(
      'is-tab-switching',
      direction === 'left' ? 'is-sliding-left' : 'is-sliding-right',
    )
    prevPane.classList.add('channel-pane-leaving')
    nextPane.classList.add('channel-pane-entering')
    activeSlide = nextPane
    const done = () => {
      if (activeSlide === nextPane) finishSlide()
    }
    nextPane.addEventListener('animationend', done, { once: true })
    // 兜底：后台标签页等 animationend 未触发时也恢复面板高度与临时类
    cleanupTimer = window.setTimeout(done, 300)
  }

  tabs.forEach((tab) => {
    tab.addEventListener('show.bs.tab', onShowTab)
  })

  const initialTab =
    tabs.find((tab) => tab.classList.contains('active')) || tabs[0]
  if (initialTab) syncTabAria(initialTab)

  tablist.addEventListener('keydown', (event) => {
    const key = event.key
    if (
      key !== 'ArrowLeft' &&
      key !== 'ArrowRight' &&
      key !== 'Home' &&
      key !== 'End'
    ) {
      return
    }
    const currentIndex = tabs.indexOf(document.activeElement)
    if (currentIndex < 0) return
    event.preventDefault()
    let nextIndex = currentIndex
    if (key === 'ArrowLeft') {
      nextIndex = (currentIndex - 1 + tabs.length) % tabs.length
    } else if (key === 'ArrowRight') {
      nextIndex = (currentIndex + 1) % tabs.length
    } else if (key === 'Home') {
      nextIndex = 0
    } else if (key === 'End') {
      nextIndex = tabs.length - 1
    }
    const nextTab = tabs[nextIndex]
    if (nextTab) {
      nextTab.focus()
      nextTab.click()
    }
  })

  modal.addEventListener('hidden.bs.modal', finishSlide)
}

function showChannelConfigModal() {
  var path = typeof window.appUrl === 'function' ? window.appUrl('/plugins') : '/plugins'
  window.location.href = path + '?cat=notifier'
}

async function loadChannelConfigList() {
  await loadWebhookListInChannelModal()
  await loadEmailListInChannelModal()
  await loadWeComListInChannelModal()
  await loadDingTalkListInChannelModal()
}

async function loadWebhookListInChannelModal() {
  const container = document.getElementById('channel-webhook-list')
  if (!container) return
  try {
    const data = await apiFetch('/api/notification/webhooks')
    if (data.status === 'success') {
      renderWebhookListInChannelModal(data.data, container)
    } else {
      container.innerHTML = '<p class="text-muted">加载失败</p>'
    }
  } catch (error) {
    container.innerHTML = '<p class="text-muted">加载失败</p>'
  }
}

// ========== 通用通知类型复选框处理函数 ==========

/**
 * 清空所有通知类型复选框
 * @param {string} prefix - 复选框ID前缀，如 'webhook-type-' 或 'email-type-'
 */
function clearNotificationTypeCheckboxes(prefix) {
  const checkboxes = document.querySelectorAll(`[id^="${prefix}"]`)
  checkboxes.forEach((cb) => {
    cb.checked = false
  })
}

/**
 * 设置通知类型复选框的选中状态
 * @param {string} prefix - 复选框ID前缀，如 'webhook-type-' 或 'email-type-'
 * @param {string} types - 类型字符串，如 'all' 或 'mark_failed,mark_success'
 */
function setNotificationTypeCheckboxes(prefix, types) {
  const checkboxes = document.querySelectorAll(`[id^="${prefix}"]`)
  checkboxes.forEach((cb) => {
    if (types === 'all') {
      cb.checked = false
    } else {
      cb.checked = types.split(',').includes(cb.value)
    }
  })
}

/**
 * 获取选中的通知类型字符串
 * @param {string} prefix - 复选框ID前缀，如 'webhook-type-' 或 'email-type-'
 * @returns {string} 选中的类型字符串，如 'mark_failed,mark_success' 或 'all'
 */
function getNotificationTypeCheckboxes(prefix) {
  return (
    Array.from(document.querySelectorAll(`[id^="${prefix}"]:checked`))
      .map((cb) => cb.value)
      .join(',') || 'all'
  )
}

/**
 * 从 /api/notification/types 动态加载通知类型复选框
 * 替代原先硬编码在 HTML 中的 13 种类型，新增类型只需在 NotificationTypeRegistry 登记
 * @param {string} containerId - 容器元素 ID，如 'webhook-types-container'
 * @param {string} prefix - 复选框 ID 前缀，如 'webhook-type-' 或 'email-type-'
 */
async function loadNotificationTypes(containerId, prefix) {
  const container = document.getElementById(containerId)
  if (!container) return
  try {
    const json = await apiFetch('/api/notification/types')
    const types = json.data || []
    // 分类定义从后端动态加载，避免前后端重复维护
    const categoryList = json.categories || []
    const categoryOrder = categoryList.map(function (c) { return c.id })
    const categoryNames = {}
    categoryList.forEach(function (c) { categoryNames[c.id] = c.name })
    // 按 category 分组
    const groups = {}
    types.forEach(function (t) {
      const cat = t.category || 'system'
      if (!groups[cat]) groups[cat] = []
      groups[cat].push(t)
    })
    const frag = document.createDocumentFragment()
    categoryOrder.forEach(function (cat) {
      if (!groups[cat]) return
      // 分类标题
      const header = document.createElement('div')
      header.className = 'notification-rule-group-title'
      header.textContent = categoryNames[cat] || cat
      frag.appendChild(header)
      // 该分类下的事件
      groups[cat].forEach(function (t) {
        const div = document.createElement('div')
        div.className = 'form-check notification-rule-option rule-channel-item'
        const input = document.createElement('input')
        input.className = 'form-check-input notification-rule-option__check'
        input.type = 'checkbox'
        input.id = prefix + t.id
        input.value = t.id
        const label = document.createElement('label')
        label.className =
          'form-check-label notification-rule-option__label flex-grow-1'
        label.htmlFor = prefix + t.id
        label.innerHTML =
          '<span class="notification-rule-option__name">' +
          escapeHtml(t.display_name) +
          '</span>' +
          ' <span class="notification-rule-option__desc">' +
          escapeHtml(t.description) +
          '</span>'
        div.appendChild(input)
        div.appendChild(label)
        frag.appendChild(div)
      })
    })
    // 清空旧内容后重新填充，确保动态类型（如 summary 任务）变化后能刷新
    container.innerHTML = ''
    container.appendChild(frag)
  } catch (e) {
    console.error('加载通知类型失败:', e)
  }
}

function renderWebhookListInChannelModal(webhooks, container) {
  if (!webhooks || webhooks.length === 0) {
    container.innerHTML = `
          <div class="app-empty-state app-empty-state--sm channel-pane__empty">
              <i class="bi bi-inbox app-empty-state__icon" aria-hidden="true"></i>
              <p>暂无 Webhook 配置</p>
          </div>
      `
    return
  }
  let html = '<div class="row g-3">'
  webhooks.forEach((wh) => {
    html += `
          <div class="col-md-6">
              <div class="card channel-item ${wh.enabled ? 'channel-item--enabled' : ''}">
                  <div class="card-body channel-item__body">
                      <div class="channel-item__head">
                          <span class="channel-item__title"><span class="channel-item__dot" aria-hidden="true"></span>Webhook #${wh.id}</span>
                          <div class="form-check form-switch channel-item__switch">
                              <input class="form-check-input" type="checkbox" ${wh.enabled ? 'checked' : ''}
                                     aria-label="启用 Webhook 配置 #${wh.id}"
                                     onchange="toggleWebhookEnabled(${wh.id}, this.checked)">
                          </div>
                      </div>
                      <p class="channel-item__meta text-truncate" title="${escapeHtml(wh.url)}">${escapeHtml(wh.url)}</p>
                      <div class="channel-item__actions">
                          <button type="button" class="btn btn-xs btn-outline-primary" title="编辑 Webhook" aria-label="编辑 Webhook" onclick="showEditWebhookEditor(${wh.id})"><i class="bi bi-pencil" aria-hidden="true"></i></button>
                          <button type="button" class="btn btn-xs btn-outline-primary" title="测试 Webhook" aria-label="测试 Webhook" onclick="testWebhook(${wh.id})"><i class="bi bi-play-circle" aria-hidden="true"></i></button>
                          <button type="button" class="btn btn-xs btn-outline-danger" title="删除 Webhook" aria-label="删除 Webhook" onclick="deleteWebhookInline(${wh.id})"><i class="bi bi-trash" aria-hidden="true"></i></button>
                      </div>
                  </div>
              </div>
          </div>
      `
  })
  html += '</div>'
  container.innerHTML = html
}

async function loadEmailListInChannelModal() {
  const container = document.getElementById('channel-email-list')
  if (!container) return
  try {
    const data = await apiFetch('/api/notification/emails')
    if (data.status === 'success') {
      renderEmailListInChannelModal(data.data, container)
    } else {
      container.innerHTML = '<p class="text-muted">加载失败</p>'
    }
  } catch (error) {
    container.innerHTML = '<p class="text-muted">加载失败</p>'
  }
}

function renderEmailListInChannelModal(emails, container) {
  if (!emails || emails.length === 0) {
    container.innerHTML = `
          <div class="app-empty-state app-empty-state--sm channel-pane__empty">
              <i class="bi bi-inbox app-empty-state__icon" aria-hidden="true"></i>
              <p>暂无邮件配置</p>
          </div>
      `
    return
  }
  let html = '<div class="row g-3">'
  emails.forEach((em) => {
    html += `
          <div class="col-md-6">
              <div class="card channel-item ${em.enabled ? 'channel-item--enabled' : ''}">
                  <div class="card-body channel-item__body">
                      <div class="channel-item__head">
                          <span class="channel-item__title"><span class="channel-item__dot" aria-hidden="true"></span>邮件 #${em.id}</span>
                          <div class="form-check form-switch channel-item__switch">
                              <input class="form-check-input" type="checkbox" ${em.enabled ? 'checked' : ''}
                                     aria-label="启用邮件配置 #${em.id}"
                                     onchange="toggleEmailEnabled(${em.id}, this.checked)">
                          </div>
                      </div>
                      <p class="channel-item__meta">${escapeHtml(em.email_to)}</p>
                      <p class="channel-item__meta channel-item__meta--sub">${escapeHtml(em.smtp_server)}:${em.smtp_port}</p>
                      <div class="channel-item__actions">
                          <button type="button" class="btn btn-xs btn-outline-primary" title="编辑邮箱" aria-label="编辑邮箱" onclick="showEditEmailEditor(${em.id})"><i class="bi bi-pencil" aria-hidden="true"></i></button>
                          <button type="button" class="btn btn-xs btn-outline-primary" title="测试邮箱" aria-label="测试邮箱" onclick="testEmail(${em.id})"><i class="bi bi-play-circle" aria-hidden="true"></i></button>
                          <button type="button" class="btn btn-xs btn-outline-danger" title="删除邮箱" aria-label="删除邮箱" onclick="deleteEmailInline(${em.id})"><i class="bi bi-trash" aria-hidden="true"></i></button>
                      </div>
                  </div>
              </div>
          </div>
      `
  })
  html += '</div>'
  container.innerHTML = html
}

// ========== 企业微信配置管理 ==========

async function loadWeComConfigs() {
  try {
    const data = await apiFetch('/api/notification/wecoms')
    if (data.status === 'success') {
      renderWeComConfigs(data.data)
    } else {
      console.error('加载企业微信配置失败:', data.message)
    }
  } catch (error) {
    console.error('加载企业微信配置失败:', error)
  }
}

function renderWeComConfigs(wecoms) {
  const container = document.getElementById('channel-wecom-list')
  if (!container) return
  if (!wecoms || wecoms.length === 0) {
    container.innerHTML = `
          <div class="app-empty-state app-empty-state--sm channel-pane__empty">
              <i class="bi bi-inbox app-empty-state__icon" aria-hidden="true"></i>
              <p>暂无企业微信配置</p>
          </div>
      `
    return
  }
  let html = '<div class="row g-3">'
  wecoms.forEach((wc) => {
    html += `
          <div class="col-md-6">
              <div class="card channel-item ${wc.enabled ? 'channel-item--enabled' : ''}">
                  <div class="card-body channel-item__body">
                      <div class="channel-item__head">
                          <span class="channel-item__title"><span class="channel-item__dot" aria-hidden="true"></span>企业微信 #${wc.id}</span>
                          <div class="form-check form-switch channel-item__switch">
                              <input class="form-check-input" type="checkbox" ${wc.enabled ? 'checked' : ''}
                                     aria-label="启用企业微信配置 #${wc.id}"
                                     onchange="toggleWeComEnabled(${wc.id}, this.checked)">
                          </div>
                      </div>
                      <p class="channel-item__meta text-truncate" title="${escapeHtml(wc.key)}">Key: ${escapeHtml(wc.key)}</p>
                      <div class="channel-item__actions">
                          <button type="button" class="btn btn-xs btn-outline-primary" title="编辑企业微信" aria-label="编辑企业微信" onclick="showEditWeComEditor(${wc.id})"><i class="bi bi-pencil" aria-hidden="true"></i></button>
                          <button type="button" class="btn btn-xs btn-outline-primary" title="测试企业微信" aria-label="测试企业微信" onclick="testWeCom(${wc.id})"><i class="bi bi-play-circle" aria-hidden="true"></i></button>
                          <button type="button" class="btn btn-xs btn-outline-danger" title="删除企业微信" aria-label="删除企业微信" onclick="deleteWeComInline(${wc.id})"><i class="bi bi-trash" aria-hidden="true"></i></button>
                      </div>
                  </div>
              </div>
          </div>
      `
  })
  html += '</div>'
  container.innerHTML = html
}

async function toggleWeComEnabled(wecomId, enabled) {
  try {
    const data = await apiFetch(`/api/notification/wecoms/${wecomId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    })
    if (data.status === 'success') {
      showAlert(enabled ? '已启用' : '已禁用', 'success')
      loadWeComConfigs()
    } else {
      showAlert('操作失败: ' + data.message, 'danger')
    }
  } catch (error) {
    showAlert('操作失败', 'danger')
  }
}

async function testWeCom(wecomId) {
  const button = event.target.closest('button')
  await setButtonLoading(button, '测试中...', async () => {
    try {
      const data = await apiFetch(
        `/api/notification/wecoms/${wecomId}/test`,
        { method: 'POST' },
      )
      if (data.status === 'success') {
        showAlert('测试成功', 'success')
      } else {
        showAlert('测试失败: ' + data.message, 'warning')
      }
    } catch (error) {
      showAlert('测试失败', 'danger')
    }
  })
}

async function loadWeComListInChannelModal() {
  await loadWeComConfigs()
}

// ========== 钉钉配置管理 ==========

async function loadDingTalkConfigs() {
  try {
    const data = await apiFetch('/api/notification/dingtalks')
    if (data.status === 'success') {
      renderDingTalkConfigs(data.data)
    } else {
      console.error('加载钉钉配置失败:', data.message)
    }
  } catch (error) {
    console.error('加载钉钉配置失败:', error)
  }
}

function renderDingTalkConfigs(dingtalks) {
  const container = document.getElementById('channel-dingtalk-list')
  if (!container) return
  if (!dingtalks || dingtalks.length === 0) {
    container.innerHTML = `
          <div class="app-empty-state app-empty-state--sm channel-pane__empty">
              <i class="bi bi-inbox app-empty-state__icon" aria-hidden="true"></i>
              <p>暂无钉钉配置</p>
          </div>
      `
    return
  }
  let html = '<div class="row g-3">'
  dingtalks.forEach((dt) => {
    html += `
          <div class="col-md-6">
              <div class="card channel-item ${dt.enabled ? 'channel-item--enabled' : ''}">
                  <div class="card-body channel-item__body">
                      <div class="channel-item__head">
                          <span class="channel-item__title"><span class="channel-item__dot" aria-hidden="true"></span>钉钉 #${dt.id}</span>
                          <div class="form-check form-switch channel-item__switch">
                              <input class="form-check-input" type="checkbox" ${dt.enabled ? 'checked' : ''}
                                     aria-label="启用钉钉配置 #${dt.id}"
                                     onchange="toggleDingTalkEnabled(${dt.id}, this.checked)">
                          </div>
                      </div>
                      <p class="channel-item__meta text-truncate" title="${escapeHtml(dt.access_token)}">Token: ${escapeHtml(dt.access_token)}</p>
                      <div class="channel-item__actions">
                          <button type="button" class="btn btn-xs btn-outline-primary" title="编辑钉钉" aria-label="编辑钉钉" onclick="showEditDingTalkEditor(${dt.id})"><i class="bi bi-pencil" aria-hidden="true"></i></button>
                          <button type="button" class="btn btn-xs btn-outline-primary" title="测试钉钉" aria-label="测试钉钉" onclick="testDingTalk(${dt.id})"><i class="bi bi-play-circle" aria-hidden="true"></i></button>
                          <button type="button" class="btn btn-xs btn-outline-danger" title="删除钉钉" aria-label="删除钉钉" onclick="deleteDingTalkInline(${dt.id})"><i class="bi bi-trash" aria-hidden="true"></i></button>
                      </div>
                  </div>
              </div>
          </div>
      `
  })
  html += '</div>'
  container.innerHTML = html
}

async function toggleDingTalkEnabled(dingtalkId, enabled) {
  try {
    const data = await apiFetch(`/api/notification/dingtalks/${dingtalkId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    })
    if (data.status === 'success') {
      showAlert(enabled ? '已启用' : '已禁用', 'success')
      loadDingTalkConfigs()
    } else {
      showAlert('操作失败: ' + data.message, 'danger')
    }
  } catch (error) {
    showAlert('操作失败', 'danger')
  }
}

async function testDingTalk(dingtalkId) {
  const button = event.target.closest('button')
  await setButtonLoading(button, '测试中...', async () => {
    try {
      const data = await apiFetch(
        `/api/notification/dingtalks/${dingtalkId}/test`,
        { method: 'POST' },
      )
      if (data.status === 'success') {
        showAlert('测试成功', 'success')
      } else {
        showAlert('测试失败: ' + data.message, 'warning')
      }
    } catch (error) {
      showAlert('测试失败', 'danger')
    }
  })
}

async function loadDingTalkListInChannelModal() {
  await loadDingTalkConfigs()
}

async function loadDefaultTemplate(channel, textareaId) {
  try {
    const data = await apiFetch(`/api/notification/templates/${channel}`)
    if (data.status === 'success' && data.data.content) {
      document.getElementById(textareaId).value = data.data.content
    }
  } catch (e) {
    /* 静默失败，留空即可 */
  }
}

// 把内置默认模板填入编辑框，作为用户自定义的起点。
// 注意：默认保持留空 —— 留空时后端会使用内置模板，并自动带上该通知
// 类型的专属字段（如追番总结的全文）。一旦把通用模板存进配置，它会
// 覆盖类型专属内容，因此这里改为显式按钮触发，而非自动填充。

async function fillDefaultTemplate(btn, channel, textareaId) {
  await loadDefaultTemplate(channel, textareaId)
  if (btn) {
    const original = btn.textContent
    btn.textContent = '已填充'
    setTimeout(() => {
      btn.textContent = original
    }, 1500)
  }
}

// ========== 邮件模板列表 ==========

async function loadEmailTemplateList() {
  try {
    const data = await apiFetch('/api/notification/templates/email/list')
    if (data.status === 'success') {
      const select = document.getElementById('inline-email-template-select')
      select.innerHTML = ''
      // 添加"默认模板"选项
      const hasDefault = data.data.some((t) => t.name === 'default')
      if (!hasDefault) {
        data.data.unshift({ name: 'default', source: 'default' })
      }
      data.data.forEach((t) => {
        const opt = document.createElement('option')
        opt.value = t.name
        const label = t.name === 'default' ? '默认模板' : t.name
        opt.textContent = t.source === 'custom' ? `${label}（自定义）` : label
        select.appendChild(opt)
      })
    }
  } catch (e) {
    /* 静默失败 */
  }
}

async function onEmailTemplateSelectChange() {
  const select = document.getElementById('inline-email-template-select')
  const previewWrap = document.getElementById(
    'inline-email-template-preview-wrap',
  )
  const iframe = document.getElementById('inline-email-template-preview')
  const name = select.value
  if (!name) {
    previewWrap.style.display = 'none'
    return
  }
  try {
    const data = await apiFetch(
      `/api/notification/templates/email?name=${encodeURIComponent(name)}`,
    )
    if (data.status === 'success' && data.data.content) {
      const doc = iframe.contentDocument || iframe.contentWindow.document
      doc.open()
      doc.write(data.data.content)
      doc.close()
      previewWrap.style.display = ''
    } else {
      previewWrap.style.display = 'none'
    }
  } catch (e) {
    previewWrap.style.display = 'none'
  }
}

// ========== Webhook 内联编辑 ==========

function showAddWebhookEditor() {
  document.getElementById('inline-webhook-title').textContent =
    '添加 Webhook 配置'
  document.getElementById('inline-webhook-id').value = ''
  document.getElementById('inline-webhook-enabled').checked = true
  document.getElementById('inline-webhook-url').value = ''
  document.getElementById('inline-webhook-method').value = 'POST'
  document.getElementById('inline-webhook-headers').value = ''
  // 留空 = 使用内置模板（自带该通知类型的专属字段），不再自动填充
  document.getElementById('inline-webhook-template').value = ''
  document.getElementById('channel-webhook-editor').style.display = ''
}

async function showEditWebhookEditor(webhookId) {
  try {
    const data = await apiFetch('/api/notification/webhooks')

    if (data.status === 'success') {
      const webhook = data.data.find((w) => w.id === webhookId)
      if (webhook) {
        document.getElementById('inline-webhook-title').textContent =
          '编辑 Webhook 配置'
        document.getElementById('inline-webhook-id').value = webhook.id
        document.getElementById('inline-webhook-enabled').checked =
          webhook.enabled
        document.getElementById('inline-webhook-url').value = webhook.url
        document.getElementById('inline-webhook-method').value =
          webhook.method
        document.getElementById('inline-webhook-headers').value =
          webhook.headers
        document.getElementById('inline-webhook-template').value =
          webhook.template
        document.getElementById('channel-webhook-editor').style.display = ''
      }
    }
  } catch (error) {
    console.error('加载 Webhook 配置失败:', error)
    showAlert('加载 Webhook 配置失败', 'danger')
  }
}

function hideWebhookEditor() {
  document.getElementById('channel-webhook-editor').style.display = 'none'
}

async function saveWebhookInline() {
  const webhookId = document.getElementById('inline-webhook-id').value

  const webhookData = {
    enabled: document.getElementById('inline-webhook-enabled').checked,
    url: document.getElementById('inline-webhook-url').value,
    method: document.getElementById('inline-webhook-method').value,
    headers: document.getElementById('inline-webhook-headers').value,
    template: document.getElementById('inline-webhook-template').value,
  }

  // 验证必填字段
  if (!webhookData.url) {
    showAlert('Webhook URL 为必填项', 'warning')
    return
  }

  try {
    let data
    if (webhookId) {
      // 更新
      data = await apiFetch(`/api/notification/webhooks/${webhookId}`, {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(webhookData),
      })
    } else {
      // 创建
      data = await apiFetch('/api/notification/webhooks', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(webhookData),
      })
    }

    if (data.status === 'success') {
      showAlert(
        webhookId ? 'Webhook 配置更新成功' : 'Webhook 配置创建成功',
        'success',
      )
      hideWebhookEditor()
      await loadWebhookListInChannelModal()
    } else {
      showAlert('保存失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('保存 Webhook 配置失败:', error)
    showAlert('保存 Webhook 配置失败', 'danger')
  }
}

async function deleteWebhookInline(webhookId) {
  const ok = await appConfirmDialog({
    title: '删除 Webhook 配置',
    message: '确定要删除这个 Webhook 配置吗？此操作不可逆。',
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  try {
    const data = await apiFetch(`/api/notification/webhooks/${webhookId}`, {
      method: 'DELETE',
    })

    if (data.status === 'success') {
      showAlert('Webhook 配置删除成功', 'success')
      await loadWebhookListInChannelModal()
    } else {
      showAlert('删除失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('删除 Webhook 配置失败:', error)
    showAlert('删除 Webhook 配置失败', 'danger')
  }
}

// ========== 邮件内联编辑 ==========

function showAddEmailEditor() {
  document.getElementById('inline-email-title').textContent = '添加邮件配置'
  document.getElementById('inline-email-id').value = ''
  document.getElementById('inline-email-enabled').checked = true
  document.getElementById('inline-email-smtp-server').value = ''
  document.getElementById('inline-email-smtp-port').value = '465'
  document.getElementById('inline-email-smtp-username').value = ''
  document.getElementById('inline-email-smtp-password').value = ''
  document.getElementById('inline-email-smtp-password').placeholder =
    '授权码或密码'
  document.getElementById('inline-email-from').value = ''
  document.getElementById('inline-email-to').value = ''
  document.getElementById('inline-email-smtp-use-tls').checked = true
  document.getElementById('inline-email-subject').value =
    '[Bangumi-Syncer] {error_type} - {title} S{season}E{episode}'

  // 新建时密码为必填
  document.getElementById('inline-email-password-required').style.display =
    'inline'
  document.getElementById('channel-email-editor').style.display = ''
  // 加载模板列表并默认选中 default
  loadEmailTemplateList().then(() => {
    document.getElementById('inline-email-template-select').value = 'default'
    onEmailTemplateSelectChange()
  })
}

async function showEditEmailEditor(emailId) {
  try {
    const data = await apiFetch('/api/notification/emails')

    if (data.status === 'success') {
      const email = data.data.find((e) => e.id == emailId)
      if (email) {
        document.getElementById('inline-email-title').textContent =
          '编辑邮件配置'
        document.getElementById('inline-email-id').value = email.id
        document.getElementById('inline-email-enabled').checked =
          email.enabled
        document.getElementById('inline-email-smtp-server').value =
          email.smtp_server
        document.getElementById('inline-email-smtp-port').value =
          email.smtp_port
        document.getElementById('inline-email-smtp-username').value =
          email.smtp_username
        // 保留密码掩码，用户可以选择修改或保持不变
        document.getElementById('inline-email-smtp-password').value =
          email.smtp_password || ''
        // 编辑时提示用户可以不修改密码
        document.getElementById('inline-email-smtp-password').placeholder =
          '留空则保持原密码不变'
        // 编辑时密码不是必填
        document.getElementById(
          'inline-email-password-required',
        ).style.display = 'none'
        document.getElementById('inline-email-from').value = email.email_from
        document.getElementById('inline-email-to').value = email.email_to
        document.getElementById('inline-email-smtp-use-tls').checked =
          email.smtp_use_tls
        document.getElementById('inline-email-subject').value =
          email.email_subject
        // 加载模板列表并选中当前模板
        loadEmailTemplateList().then(() => {
          const select = document.getElementById(
            'inline-email-template-select',
          )
          select.value = email.template || 'default'
          onEmailTemplateSelectChange()
        })
        document.getElementById('channel-email-editor').style.display = ''
      }
    }
  } catch (error) {
    console.error('加载邮件配置失败:', error)
    showAlert('加载邮件配置失败', 'danger')
  }
}

function hideEmailEditor() {
  document.getElementById('channel-email-editor').style.display = 'none'
}

async function saveEmailInline() {
  const emailId = document.getElementById('inline-email-id').value
  const passwordValue = document.getElementById(
    'inline-email-smtp-password',
  ).value

  const emailData = {
    enabled: document.getElementById('inline-email-enabled').checked,
    smtp_server: document.getElementById('inline-email-smtp-server').value,
    smtp_port: parseInt(
      document.getElementById('inline-email-smtp-port').value,
    ),
    smtp_username: document.getElementById('inline-email-smtp-username')
      .value,
    email_from: document.getElementById('inline-email-from').value,
    email_to: document.getElementById('inline-email-to').value,
    smtp_use_tls: document.getElementById('inline-email-smtp-use-tls')
      .checked,
    email_subject: document.getElementById('inline-email-subject').value,
    template: document.getElementById('inline-email-template-select').value,
  }

  // 只有当密码不是掩码且不为空时才添加到请求数据中
  if (passwordValue && passwordValue !== '******') {
    emailData.smtp_password = passwordValue
  }

  // 验证必填字段
  if (
    !emailData.smtp_server ||
    !emailData.smtp_username ||
    !emailData.email_to
  ) {
    showAlert('请填写所有必填字段', 'warning')
    return
  }

  // 新建时必须填写密码
  if (!emailId && !emailData.smtp_password) {
    showAlert('请填写 SMTP 密码/授权码', 'warning')
    return
  }

  try {
    let data
    if (emailId) {
      data = await apiFetch(`/api/notification/emails/${emailId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(emailData),
      })
    } else {
      data = await apiFetch('/api/notification/emails', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(emailData),
      })
    }

    if (data.status === 'success') {
      showAlert(emailId ? '邮件配置更新成功' : '邮件配置创建成功', 'success')
      hideEmailEditor()
      await loadEmailListInChannelModal()
    } else {
      showAlert('保存失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('保存邮件配置失败:', error)
    showAlert('保存邮件配置失败', 'danger')
  }
}

async function deleteEmailInline(emailId) {
  const ok = await appConfirmDialog({
    title: '删除邮件配置',
    message: '确定要删除这个邮件配置吗？此操作不可逆。',
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  try {
    const data = await apiFetch(`/api/notification/emails/${emailId}`, {
      method: 'DELETE',
    })

    if (data.status === 'success') {
      showAlert('邮件配置删除成功', 'success')
      await loadEmailListInChannelModal()
    } else {
      showAlert('删除失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('删除邮件配置失败:', error)
    showAlert('删除邮件配置失败', 'danger')
  }
}

// ========== 企业微信内联编辑 ==========

function showAddWeComEditor() {
  document.getElementById('inline-wecom-title').textContent =
    '添加企业微信配置'
  document.getElementById('inline-wecom-id').value = ''
  document.getElementById('inline-wecom-enabled').checked = true
  document.getElementById('inline-wecom-key').value = ''
  document.getElementById('inline-wecom-msg-type').value = 'text'
  document.getElementById('inline-wecom-template').value = ''
  document.getElementById('channel-wecom-editor').style.display = ''
}

async function showEditWeComEditor(wecomId) {
  try {
    const data = await apiFetch('/api/notification/wecoms')
    if (data.status === 'success') {
      const wc = data.data.find((w) => w.id == wecomId)
      if (wc) {
        document.getElementById('inline-wecom-title').textContent =
          '编辑企业微信配置'
        document.getElementById('inline-wecom-id').value = wc.id
        document.getElementById('inline-wecom-enabled').checked = wc.enabled
        document.getElementById('inline-wecom-key').value = wc.key
        document.getElementById('inline-wecom-msg-type').value = wc.msg_type
        document.getElementById('inline-wecom-template').value =
          wc.template || ''
        document.getElementById('channel-wecom-editor').style.display = ''
      }
    }
  } catch (error) {
    console.error('加载企业微信配置失败:', error)
    showAlert('加载失败', 'danger')
  }
}

function hideWeComEditor() {
  document.getElementById('channel-wecom-editor').style.display = 'none'
}

async function saveWeComInline() {
  const wecomId = document.getElementById('inline-wecom-id').value
  const wecomData = {
    enabled: document.getElementById('inline-wecom-enabled').checked,
    key: document.getElementById('inline-wecom-key').value.trim(),
    msg_type: document.getElementById('inline-wecom-msg-type').value,
    template: document.getElementById('inline-wecom-template').value,
  }
  if (!wecomData.key) {
    showAlert('请填写 Webhook Key', 'warning')
    return
  }
  try {
    let data
    if (wecomId) {
      data = await apiFetch(`/api/notification/wecoms/${wecomId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(wecomData),
      })
    } else {
      data = await apiFetch('/api/notification/wecoms', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(wecomData),
      })
    }
    if (data.status === 'success') {
      showAlert(wecomId ? '更新成功' : '创建成功', 'success')
      hideWeComEditor()
      await loadWeComConfigs()
    } else {
      showAlert('保存失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('保存企业微信配置失败:', error)
    showAlert('保存失败', 'danger')
  }
}

async function deleteWeComInline(wecomId) {
  const ok = await appConfirmDialog({
    title: '删除企业微信配置',
    message: '确定要删除这个企业微信配置吗？此操作不可逆。',
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  try {
    const data = await apiFetch(`/api/notification/wecoms/${wecomId}`, {
      method: 'DELETE',
    })
    if (data.status === 'success') {
      showAlert('删除成功', 'success')
      await loadWeComConfigs()
    } else {
      showAlert('删除失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('删除企业微信配置失败:', error)
    showAlert('删除失败', 'danger')
  }
}

// ========== 钉钉内联编辑 ==========

function showAddDingTalkEditor() {
  document.getElementById('inline-dingtalk-title').textContent =
    '添加钉钉配置'
  document.getElementById('inline-dingtalk-id').value = ''
  document.getElementById('inline-dingtalk-enabled').checked = true
  document.getElementById('inline-dingtalk-access-token').value = ''
  document.getElementById('inline-dingtalk-secret').value = ''
  document.getElementById('inline-dingtalk-msg-type').value = 'text'
  document.getElementById('inline-dingtalk-template').value = ''
  document.getElementById('channel-dingtalk-editor').style.display = ''
}

async function showEditDingTalkEditor(dingtalkId) {
  try {
    const data = await apiFetch('/api/notification/dingtalks')
    if (data.status === 'success') {
      const dt = data.data.find((d) => d.id == dingtalkId)
      if (dt) {
        document.getElementById('inline-dingtalk-title').textContent =
          '编辑钉钉配置'
        document.getElementById('inline-dingtalk-id').value = dt.id
        document.getElementById('inline-dingtalk-enabled').checked =
          dt.enabled
        document.getElementById('inline-dingtalk-access-token').value =
          dt.access_token
        document.getElementById('inline-dingtalk-secret').value =
          dt.secret || ''
        document.getElementById('inline-dingtalk-msg-type').value =
          dt.msg_type
        document.getElementById('inline-dingtalk-template').value =
          dt.template || ''
        document.getElementById('channel-dingtalk-editor').style.display = ''
      }
    }
  } catch (error) {
    console.error('加载钉钉配置失败:', error)
    showAlert('加载失败', 'danger')
  }
}

function hideDingTalkEditor() {
  document.getElementById('channel-dingtalk-editor').style.display = 'none'
}

async function saveDingTalkInline() {
  const dingtalkId = document.getElementById('inline-dingtalk-id').value
  const secretValue = document.getElementById('inline-dingtalk-secret').value
  const dingtalkData = {
    enabled: document.getElementById('inline-dingtalk-enabled').checked,
    access_token: document
      .getElementById('inline-dingtalk-access-token')
      .value.trim(),
    msg_type: document.getElementById('inline-dingtalk-msg-type').value,
    template: document.getElementById('inline-dingtalk-template').value,
  }
  if (secretValue && secretValue !== '******') {
    dingtalkData.secret = secretValue
  }
  if (!dingtalkData.access_token) {
    showAlert('请填写 Access Token', 'warning')
    return
  }
  try {
    let data
    if (dingtalkId) {
      data = await apiFetch(`/api/notification/dingtalks/${dingtalkId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(dingtalkData),
      })
    } else {
      data = await apiFetch('/api/notification/dingtalks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(dingtalkData),
      })
    }
    if (data.status === 'success') {
      showAlert(dingtalkId ? '更新成功' : '创建成功', 'success')
      hideDingTalkEditor()
      await loadDingTalkConfigs()
    } else {
      showAlert('保存失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('保存钉钉配置失败:', error)
    showAlert('保存失败', 'danger')
  }
}

async function deleteDingTalkInline(dingtalkId) {
  const ok = await appConfirmDialog({
    title: '删除钉钉配置',
    message: '确定要删除这个钉钉配置吗？此操作不可逆。',
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  try {
    const data = await apiFetch(`/api/notification/dingtalks/${dingtalkId}`, {
      method: 'DELETE',
    })
    if (data.status === 'success') {
      showAlert('删除成功', 'success')
      await loadDingTalkConfigs()
    } else {
      showAlert('删除失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('删除钉钉配置失败:', error)
    showAlert('删除失败', 'danger')
  }
}

function initPluginChannelBoard() {
  const root = document.getElementById('pluginConfigPage')
  if (!root) return
  const kind = root.getAttribute('data-channel-kind')
  const loaders = {
    webhook: loadWebhookListInChannelModal,
    email: loadEmailListInChannelModal,
    wecom: loadWeComListInChannelModal,
    dingtalk: loadDingTalkListInChannelModal,
  }
  const fn = loaders[kind]
  if (typeof fn === 'function') fn()
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', function () {
    bindChannelConfigTabSlide()
    initPluginChannelBoard()
  })
} else {
  bindChannelConfigTabSlide()
  initPluginChannelBoard()
}
