/**
 * 配置页公共脚本：配置 schema、全局状态、表单填充与保存、备份恢复与清理、本页目录。
 * 依赖 base.html 已加载的 api-utils / toast-ui / ui-utils 与先加载的 config-form.js。
 */

// ========== 配置 Schema（从 /api/config/schema 动态加载） ==========
// 替代原散落的 CONFIG_DEFAULTS / DEFAULT_TRUE_FIELDS / STRING_TRUE_FIELDS 硬编码字典，
// 由后端 SectionMeta + FieldMeta 注册表作为单一真相源驱动。
let CONFIG_SCHEMA = {
  config_defaults: {},
  default_true_fields: [],
  loose_true_fields: [],
  sections: [],
}
// 当前已加载的配置（loadConfig / populateForm 共享）
let currentConfig = {}
// 恢复配置弹窗实例与当前选中的备份文件
let restoreConfigModal = null
let selectedBackupFile = null

async function loadConfigSchema() {
  try {
    const data = await apiFetch('/api/config/schema', { method: 'GET' })
    if (data.status === 'success' && data.data) {
      CONFIG_SCHEMA = data.data
    } else {
      console.error('加载配置 schema 失败:', data.message || '未知错误')
    }
  } catch (e) {
    console.error('加载配置 schema 失败:', e)
  }
}

/**
 * 应用默认值：返回新对象，将缺失或空字符串字段替换为 schema 中的默认值。
 * 不修改输入，保留 0/false 等显式 falsy 值。
 */
function applyConfigDefaults(config) {
  const result = { ...config }
  for (const [section, defaults] of Object.entries(
    CONFIG_SCHEMA.config_defaults || {},
  )) {
    result[section] = { ...(result[section] || {}) }
    for (const [key, defaultVal] of Object.entries(defaults)) {
      const cur = result[section][key]
      if (cur === undefined || cur === null || cur === '') {
        result[section][key] = defaultVal
      }
    }
  }
  return result
}

function isLooseTrue(v) {
  return (
    v === true ||
    v === 'true' ||
    (typeof v === 'string' && v.toLowerCase() === 'true')
  )
}

function scrollConfigSection(targetId) {
  const el = document.getElementById(targetId)
  if (!el) {
    return
  }
  const smooth = !window.prefersReducedMotion()
  const behavior = smooth ? 'smooth' : 'auto'
  const offset = parseFloat(getComputedStyle(el).scrollMarginTop) || 16
  const shell = document.querySelector('.app-shell')
  const useShellScroller =
    shell &&
    window.matchMedia('(min-width: 768px)').matches &&
    shell.scrollHeight > shell.clientHeight

  if (useShellScroller) {
    const top =
      shell.scrollTop +
      el.getBoundingClientRect().top -
      shell.getBoundingClientRect().top -
      offset
    shell.scrollTo({ top: Math.max(0, top), behavior: behavior })
  } else {
    const top = window.scrollY + el.getBoundingClientRect().top - offset
    window.scrollTo({ top: Math.max(0, top), behavior: behavior })
  }

  if (history.replaceState) {
    history.replaceState(null, '', '#' + targetId)
  } else {
    location.hash = targetId
  }
}

/** 生成本页目录，展示所有配置区块（账号列表化后无需单/多用户切换） */
function refreshConfigPageToc() {
  const wrap = document.getElementById('config-page-toc-links')
  if (!wrap) {
    return
  }
  wrap.replaceChildren()
  const form = document.getElementById('config-form')
  if (!form) {
    return
  }
  const cards = form.querySelectorAll('[id^="config-section-"]')
  cards.forEach(function (target) {
    const titleEl = target.querySelector('.card-header-title')
    const label =
      target.dataset.tocLabel ||
      (titleEl ? titleEl.textContent.trim() : target.id)
    const a = document.createElement('a')
    a.className = 'config-page-toc__link'
    a.href = '#' + target.id
    a.textContent = label
    a.addEventListener('click', function (event) {
      event.preventDefault()
      scrollConfigSection(target.id)
    })
    wrap.appendChild(a)
  })
}

async function loadConfig(showToast = true) {
  try {
    const data = await apiFetch('/api/config', {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
      },
    })

    if (data.status === 'success') {
      currentConfig = data.data
      populateForm(currentConfig)
      // 加载通知规则
      loadNotificationRules()
      // 加载 LLM 和追番总结配置
      loadLLMConfig()
      // 加载「匹配增强（LLM）」开关的条件渲染（复用已加载的 /api/config 数据）
      loadLLMMatchAssist(currentConfig)
      loadSummaryJobs()
      if (showToast) {
        showAlert('配置重新加载成功', 'success')
      }
    } else {
      showAlert('加载配置失败: ' + (data.message || '未知错误'), 'danger')
    }
  } catch (error) {
    console.error('加载配置失败:', error)
    showAlert('加载配置失败: ' + error.message, 'danger')
  }
}

function populateForm(config) {
  // 1. 合并默认值（数值/字符串字段），不修改原 config
  const merged = applyConfigDefaults(config || {})

  // 2. 自动填充所有带 name="section.key" 的字段（文本/数值/普通 checkbox）
  ConfigForm.populate(merged)

  // 3. 处理"默认 true"语义的 checkbox：仅当显式 false 时取消勾选
  //    ConfigForm.populate 用 Boolean(value)，undefined 会得到 false，
  //    但这些字段原语义是"未设置即视为 true"
  ;(CONFIG_SCHEMA.default_true_fields || []).forEach((path) => {
    const [section, key] = path.split('.')
    const v = config[section] && config[section][key]
    const el = document.querySelector(`#config-form [name="${path}"]`)
    if (el) el.checked = v !== false
  })

  // 4. 处理字符串 'true' 兼容字段（INI 中布尔值可能存为字符串）
  ;(CONFIG_SCHEMA.loose_true_fields || []).forEach((path) => {
    const [section, key] = path.split('.')
    const v = config[section] && config[section][key]
    const el = document.querySelector(`#config-form [name="${path}"]`)
    if (el) el.checked = isLooseTrue(v)
  })

  // 5. 特殊字段（无 name 属性或需特殊处理）
  // Webhook key: 只读显示字段，由后端生成（无 name 属性，需手动填）
  document.getElementById('webhook-key').value =
    (config.auth && config.auth.webhook_key) || ''
  // 密码字段：留空表示不修改
  document.getElementById('auth-password').value = ''

  // 6. UI 状态切换
  if (config.auth) {
    toggleWebhookKeySection()
  }

  // 7. 加载 Bangumi 账号列表（DB 为唯一真相源，独立于 INI 配置）
  loadBangumiAccounts()

  // 8. 刷新 cron 预览（populate 后 input.value 已更新）
  if (window.refreshAllCronPreviews) {
    window.refreshAllCronPreviews()
  }

  // 9. 初始化屏蔽关键词 chip 列表（数据来自 /api/blocked-keywords，非 INI）
  if (window.BlockedKeywords) {
    BlockedKeywords.initChips('blocked-keywords-chips')
  }
}

async function saveConfig() {
  try {
    // 1. 自动收集所有带 name="section.key" 的字段
    //    - 跳过空值的敏感字段（auth.password, llm.api_key 由后续特殊处理）
    let configData = ConfigForm.serialize({
      skipEmpty: ['auth.password', 'llm.api_key'],
    })

    // 2. 字符串字段去除首尾空白（保留原 saveConfig 的 trim 行为）
    //    先 trim 再 applyConfigDefaults，使 trim 后的空字段能被默认值回填
    const TRIM_FIELDS = [
      'web.base_path',
      'dev.bgm_api_proxy',
      'dev.bgm_next_proxy',
      'dev.bgm_image_proxy',
      'dev.log_file',
      'feiniu.db_path',
      'feiniu.user_filter',
      'feiniu.sync_interval',
      'fongmi.devices',
      'fongmi.subnet',
      'fongmi.sync_interval',
      'bangumi_archive.update_cron',
      'bangumi_archive.data_dir',
      'bangumi_archive.http_proxy',
      'bangumi_replay.replay_cron',
      'notify_airing_today.cron',
    ]
    TRIM_FIELDS.forEach((path) => {
      const [section, key] = path.split('.')
      if (
        configData[section] &&
        typeof configData[section][key] === 'string'
      ) {
        configData[section][key] = configData[section][key].trim()
      }
    })

    // 3. 应用默认值（trim 后的空字段会被默认值回填，匹配原 `value.trim() || default` 语义）
    configData = applyConfigDefaults(configData)

    // 4. 特殊字段处理
    // LLM API key: 掩码值（***xxxx）视为未修改，发送 null 使后端跳过写入
    configData.llm.api_key = getLLMApiKeyValue()

    // Auth password: 仅当非空时添加（已通过 skipEmpty 跳过空值，需手动补回）
    const authPassword = document.getElementById('auth-password').value
    if (authPassword.trim() !== '') {
      configData.auth.password = authPassword
    }

    // 5. 先保存 Bangumi 账号（存 DB）；账号校验或写入失败即中止，不动 INI
    let accountResult = null
    try {
      accountResult = await saveBangumiAccounts(collectBangumiAccounts())
    } catch (accountError) {
      showAlert(accountError.message || '账号保存失败', 'danger')
      return
    }

    const result = await apiFetch('/api/config', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(configData),
    })

    if (result.status === 'success') {
      if (accountResult && accountResult.changed) {
        // 新增账号此刻才拿到段名，重新渲染让卡片转为已保存状态
        await loadBangumiAccounts()
      }
      showAlert(
        accountResult && accountResult.changed
          ? '账号与配置已保存'
          : '配置保存成功',
        'success',
      )

      // 如果修改了密码，提示需要重新登录
      if (authPassword.trim() !== '') {
        setTimeout(() => {
          if (
            confirm(
              '您已修改了登录密码，需要重新登录。是否现在跳转到登录页面？',
            )
          ) {
            // 先登出，然后跳转到登录页面
            apiFetch('/api/logout', {
              method: 'POST',
              returnResponse: true,
            }).then(() => {
              window.location.href = appUrl('/login')
            })
          }
        }, 1000)
      }
    } else {
      showAlert('配置保存失败: ' + result.message, 'danger')
    }
  } catch (error) {
    console.error('保存配置失败:', error)
    showAlert('保存配置失败', 'danger')
  }
}

// 备份配置

async function backupConfig() {
  try {
    const data = await apiFetch('/api/config/backup', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
    })

    if (data.status === 'success') {
      showAlert('配置备份成功，已保存到服务器', 'success')
      // 刷新备份文件列表
      await loadBackupFiles()
    } else {
      showAlert('备份配置失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('备份配置失败:', error)
    showAlert('备份配置失败', 'danger')
  }
}

// 显示恢复配置模态框

async function showRestoreModal() {

  // 确保模态框已初始化
  if (!restoreConfigModal) {
    const modalElement = document.getElementById('restoreConfigModal')
    if (modalElement) {
      try {
        restoreConfigModal = getModal('restoreConfigModal')
      } catch (error) {
        console.error('模态框初始化失败:', error)
        showAlert('恢复配置功能初始化失败', 'danger')
        return
      }
    } else {
      console.error('找不到模态框元素')
      showAlert('恢复配置功能暂不可用', 'warning')
      return
    }
  }

  try {
    restoreConfigModal.show()
    await loadBackupFiles()
  } catch (error) {
    console.error('显示模态框失败:', error)
    showAlert('无法显示恢复配置对话框', 'danger')
  }
}

// 加载备份文件列表

async function loadBackupFiles() {
  try {
    const data = await apiFetch('/api/config/backups')

    const backupFilesList = document.getElementById('backup-files-list')
    backupFilesList.innerHTML = ''

    if (data.status === 'success' && data.data.backups.length > 0) {
      data.data.backups.forEach((backup) => {
        const item = document.createElement('div')
        item.className = 'list-group-item list-group-item-action'
        item.innerHTML = `
                  <div class="d-flex align-items-center">
                      <div class="flex-grow-1 me-3" onclick="selectBackupFile('${backup.filename}')" style="cursor: pointer;">
                          <h6 class="mb-1">${backup.filename}</h6>
                          <div class="d-flex justify-content-between align-items-center">
                              <small class="text-muted">${backup.created}</small>
                              <small class="text-muted">大小: ${(backup.size / 1024).toFixed(2)} KB</small>
                          </div>
                      </div>
                      <div class="flex-shrink-0">
                          <button class="btn btn-outline-danger btn-sm" onclick="deleteBackupFile('${backup.filename}', event)" title="删除备份">
                              <i class="bi bi-trash"></i>
                          </button>
                      </div>
                  </div>
              `
        backupFilesList.appendChild(item)
      })
    } else {
      backupFilesList.innerHTML = `
              <div class="text-center p-3">
                  <i class="bi bi-inbox app-empty-state__icon app-empty-state--sm"></i>
                  <p class="mt-2 mb-0 text-muted">暂无备份文件</p>
                  <small class="text-muted">点击"备份配置"创建第一个备份</small>
              </div>
          `
    }
  } catch (error) {
    console.error('加载备份文件失败:', error)
    document.getElementById('backup-files-list').innerHTML = `
          <div class="text-center p-3">
              <i class="bi bi-exclamation-triangle app-empty-state__icon app-empty-state--sm text-warning"></i>
              <p class="mt-2 mb-0 text-muted">加载备份文件失败</p>
          </div>
      `
  }
}

// 选择备份文件

async function selectBackupFile(filename) {
  // 更新选中状态
  document
    .querySelectorAll('#backup-files-list .list-group-item')
    .forEach((item) => {
      item.classList.remove('active')
    })
  event.target.closest('.list-group-item').classList.add('active')

  // 找到对应的backup对象
  const data = await apiFetch('/api/config/backups')
  const backup = data.data.backups.find((b) => b.filename === filename)

  selectedBackupFile = backup
  document.getElementById('restore-confirm-btn').disabled = false

  // 预览配置内容
  try {
    const data = await apiFetch(`/api/config/backup/${filename}`)

    if (data.status === 'success') {
      const preview = document.getElementById('config-preview')
      preview.innerHTML = `<pre class="mb-0">${data.data.content}</pre>`
    } else {
      document.getElementById('config-preview').innerHTML = `
              <div class="alert alert-danger mb-0">
                  <i class="bi bi-exclamation-triangle me-2"></i>
                  无法预览配置文件: ${data.message}
              </div>
          `
    }
  } catch (error) {
    console.error('预览配置失败:', error)
    document.getElementById('config-preview').innerHTML = `
          <div class="alert alert-danger mb-0">
              <i class="bi bi-exclamation-triangle me-2"></i>
              预览配置失败
          </div>
      `
  }
}

// 删除单个备份文件

async function deleteBackupFile(filename, event) {
  event.stopPropagation() // 阻止事件冒泡

  if (!confirm('确定要删除这个备份文件吗？此操作不可逆。')) {
    return
  }

  try {
    const data = await apiFetch(`/api/config/backup/${filename}`, {
      method: 'DELETE',
    })

    if (data.status === 'success') {
      showAlert('备份文件删除成功', 'success')
      // 刷新备份文件列表
      await loadBackupFiles()

      // 如果删除的是当前选中的文件，清空预览
      if (selectedBackupFile && selectedBackupFile.filename === filename) {
        selectedBackupFile = null
        document.getElementById('restore-confirm-btn').disabled = true
        document.getElementById('config-preview').innerHTML = `
                  <p class="text-muted mb-0">选择左侧的备份文件以预览配置内容</p>
              `
      }
    } else {
      showAlert('删除备份文件失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('删除备份文件失败:', error)
    showAlert('删除备份文件失败', 'danger')
  }
}

// 确认恢复配置

async function confirmRestore() {
  if (!selectedBackupFile) {
    showAlert('请选择要恢复的备份文件', 'warning')
    return
  }

  try {
    const data = await apiFetch(
      `/api/config/restore/${selectedBackupFile.filename}`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
      },
    )

    if (data.status === 'success') {
      if (restoreConfigModal) {
        restoreConfigModal.hide()
      }
      showAlert('配置已恢复，正在重新加载...', 'success')

      // 延迟重新加载配置
      setTimeout(() => {
        loadConfig(true)
        // 恢复成功后提醒用户保存配置
        setTimeout(() => {
          showAlert(
            '配置已恢复成功！请记得点击"保存配置"按钮保存当前设置，避免丢失恢复的配置。',
            'warning',
            8000,
          )
        }, 1500)
      }, 1000)
    } else {
      showAlert('恢复配置失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('恢复配置失败:', error)
    showAlert('恢复配置失败', 'danger')
  }
}

// 显示清理备份模态框

function showCleanupModal() {
  showModal('cleanupBackupModal')
}

// 确认清理备份

async function confirmCleanup() {
  const strategy = document.querySelector(
    'input[name="cleanupStrategy"]:checked',
  ).value
  let params = { strategy: strategy }

  if (strategy === 'recent') {
    params.keep_count = parseInt(document.getElementById('keepCount').value)
  } else if (strategy === 'date') {
    params.keep_days = parseInt(document.getElementById('keepDays').value)
  }

  try {
    const data = await apiFetch('/api/config/backups/cleanup', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(params),
    })

    if (data.status === 'success') {
      showAlert(data.message, 'success')
      // 关闭模态框
      hideModal('cleanupBackupModal')
      // 刷新备份文件列表
      await loadBackupFiles()
    } else {
      showAlert('清理备份失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('清理备份失败:', error)
    showAlert('清理备份失败', 'danger')
  }
}
// ========== 页面初始化入口 ==========

document.addEventListener('DOMContentLoaded', function () {
  refreshConfigPageToc()
  // 展示当前访问地址，供「MCP 服务公共 URL」一键填入
  initMcpDetectedOrigin()
  // 初始化工具提示
  var tooltipTriggerList = [].slice.call(
    document.querySelectorAll('[data-bs-toggle="tooltip"]'),
  )
  var tooltipList = tooltipTriggerList.map(function (tooltipTriggerEl) {
    return new bootstrap.Tooltip(tooltipTriggerEl)
  })

  // 初始化令牌显示/隐藏功能（多账户迁移后该元素可能已不存在，需 null 保护避免中断后续绑定）
  document
    .getElementById('toggle-token-visibility')
    ?.addEventListener('click', function () {
      const tokenInput = document.getElementById('bangumi-access-token')
      const icon = document.getElementById('token-visibility-icon')

      if (tokenInput.type === 'password') {
        tokenInput.type = 'text'
        icon.className = 'bi bi-eye-slash'
      } else {
        tokenInput.type = 'password'
        icon.className = 'bi bi-eye'
      }
    })

  // 初始化认证密码显示/隐藏功能
  document
    .getElementById('toggle-auth-password-visibility')
    ?.addEventListener('click', function () {
      const passwordInput = document.getElementById('auth-password')
      const icon = document.getElementById('auth-password-visibility-icon')

      if (passwordInput.type === 'password') {
        passwordInput.type = 'text'
        icon.className = 'bi bi-eye-slash'
      } else {
        passwordInput.type = 'password'
        icon.className = 'bi bi-eye'
      }
    })

  // 初始化模态框
  const modalElement = document.getElementById('restoreConfigModal')
  if (modalElement) {
    try {
      restoreConfigModal = getModal('restoreConfigModal')
    } catch (error) {
      console.error('模态框初始化失败:', error)
    }
  } else {
    console.error('找不到恢复配置模态框元素')
  }
  // Bangumi OAuth 授权交互（授权入口在「Bangumi 账号配置」卡片头部）
  document
    .getElementById('bangumi-oauth-connect')
    ?.addEventListener('click', startBangumiOAuth)
  // 监听 OAuth 弹窗的 postMessage 通知（close 页面发出）
  window.addEventListener('message', handleBangumiOAuthMessage)

  // 先加载配置 schema（驱动默认值/布尔语义），再加载配置数据
  loadConfigSchema().then(() => loadConfig(false))
})
