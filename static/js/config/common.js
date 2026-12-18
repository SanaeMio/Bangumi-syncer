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

// 危险 / 不可逆操作的统一确认框：优先站内 appConfirm，确认框脚本不可用时退回原生 confirm
async function appConfirmDialog(options) {
  if (typeof window.appConfirm === 'function') {
    return await window.appConfirm(options)
  }
  var text = (options.title ? options.title + '\n\n' : '') + (options.message || '')
  return window.confirm(text)
}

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

  // 通知页面层：表单已完成填充（用于记录未保存基线/刷新目录状态）
  document.dispatchEvent(new CustomEvent('config:populated'))
}

// ========== 配置保存（账号 + 配置分步提交） ==========
// 账号存 DB、配置存 INI，两者不是事务；保存流程先提交账号，再提交配置。
// 所有保存入口共享同一把提交锁与同一份内存快照；失败后保留输入并可只重试配置。
const CONFIG_SAVE_TIMEOUT_MS = 15000
const CONFIG_TRIM_FIELDS = [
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
const configSaveState = {
  inFlight: false,
  // 分步提交阶段：'accounts'（正在保存账号）/ 'config'（正在保存配置）/ ''（空闲）
  stage: '',
  // 最近一次失败/未确认的保存尝试：{ configData, authPassword, accounts, fingerprint, accountState, cards }
  lastAttempt: null,
}

// 序列化配置表单（保留 section.key 字段名、隐藏字段与密码留空语义）
function collectConfigPayload() {
  // 1. 自动收集所有带 name="section.key" 的字段
  //    - 跳过空值的敏感字段（auth.password, llm.api_key 由后续特殊处理）
  let configData = ConfigForm.serialize({
    skipEmpty: ['auth.password', 'llm.api_key'],
  })

  // 2. 字符串字段去除首尾空白（保留原 saveConfig 的 trim 行为）
  //    先 trim 再 applyConfigDefaults，使 trim 后的空字段能被默认值回填
  CONFIG_TRIM_FIELDS.forEach((path) => {
    const [section, key] = path.split('.')
    if (configData[section] && typeof configData[section][key] === 'string') {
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
  return { configData, authPassword }
}

function configValuesMatch(expected, actual) {
  const normalize = (value) => {
    if (typeof value === 'boolean') return value ? 'true' : 'false'
    if (value === null || value === undefined) return ''
    return String(value).trim()
  }
  return normalize(expected) === normalize(actual)
}

// 配置 POST 结果未知时，用 GET /api/config 查回服务端状态（不重发写操作）
function configPayloadMatchesServer(payload, serverConfig) {
  if (!serverConfig || typeof serverConfig !== 'object') return false
  for (const [section, values] of Object.entries(payload || {})) {
    if (!values || typeof values !== 'object') continue
    for (const [key, expected] of Object.entries(values)) {
      if (section === 'auth' && key === 'password') continue
      if (section === 'llm' && key === 'api_key') continue
      const actual = serverConfig[section] ? serverConfig[section][key] : undefined
      if (!configValuesMatch(expected, actual)) return false
    }
  }
  return true
}

function setConfigSaveBusy(busy) {
  configSaveState.inFlight = busy
  if (!busy) configSaveState.stage = ''
  document
    .querySelectorAll('button[onclick="saveConfig()"]')
    .forEach((btn) => {
      btn.disabled = busy
    })
  const status = document.getElementById('config-save-status')
  if (status) {
    status
      .querySelectorAll('button[data-config-save-action]')
      .forEach((btn) => {
        btn.disabled = busy
      })
  }
  document.dispatchEvent(new CustomEvent('config:save-status-changed'))
}

function clearConfigSaveStatus() {
  const status = document.getElementById('config-save-status')
  if (status) status.remove()
  document.dispatchEvent(new CustomEvent('config:save-status-changed'))
}

// 分步保存阶段广播（仅供页面层状态条/底部保存栏展示，不改变提交顺序）
function setConfigSaveStage(stage) {
  configSaveState.stage = stage || ''
  document.dispatchEvent(
    new CustomEvent('config:save-stage', {
      detail: { stage: configSaveState.stage },
    }),
  )
}

// 常驻保存结果提示（与会自动消失的 toast 不同，直到保存成功或下一次保存才移除）
function showConfigSaveStatus({ title, message, actions = [], tone = 'danger' }) {
  clearConfigSaveStatus()
  const box = document.createElement('div')
  box.id = 'config-save-status'
  box.className = `alert alert-${tone} config-save-status`
  box.setAttribute('role', 'alert')
  box.setAttribute('aria-live', 'assertive')

  const heading = document.createElement('div')
  heading.className = 'fw-semibold mb-1'
  heading.textContent = title
  box.appendChild(heading)

  if (message) {
    const body = document.createElement('div')
    body.className = 'small mb-2'
    body.textContent = message
    box.appendChild(body)
  }

  if (actions.length) {
    const bar = document.createElement('div')
    bar.className = 'd-flex gap-2 flex-wrap'
    actions.forEach(({ action, label, primary = false }) => {
      const btn = document.createElement('button')
      btn.type = 'button'
      btn.className = `btn btn-sm ${
        primary ? `btn-${tone === 'danger' ? 'danger' : 'primary'}` : 'btn-outline-secondary'
      }`
      btn.dataset.configSaveAction = action
      btn.textContent = label
      btn.addEventListener('click', () => {
        handleConfigSaveStatusAction(action)
      })
      bar.appendChild(btn)
    })
    box.appendChild(bar)
  }

  const dockSlot = document.getElementById('config-save-dock-status')
  const form = document.getElementById('config-form')
  if (dockSlot) {
    dockSlot.appendChild(box)
  } else if (form && form.parentNode) {
    form.parentNode.insertBefore(box, form)
  } else {
    document.querySelector('.config-main-col')?.prepend(box)
  }
  document.dispatchEvent(new CustomEvent('config:save-status-changed'))
  return box
}

function handleConfigSaveStatusAction(action) {
  switch (action) {
    case 'retry-config':
      return retryConfigOnly()
    case 'recheck-config':
      return recheckConfigSaveState()
    case 'recheck-accounts':
      return recheckAccountSaveState()
    case 'reload-accounts':
      return reloadBangumiAccountsAfterSave()
    case 'save-all':
      clearConfigSaveStatus()
      return saveConfig()
    default:
      return undefined
  }
}

async function postConfigPayload(configData) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), CONFIG_SAVE_TIMEOUT_MS)
  let response
  try {
    response = await apiFetch('/api/config', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(configData),
      signal: controller.signal,
      returnResponse: true,
    })
  } catch (error) {
    return {
      outcome: 'unknown',
      message: (error && error.message) || '请求超时或网络异常',
    }
  } finally {
    clearTimeout(timer)
  }

  let data = null
  try {
    data = await response.json()
  } catch (e) {
    data = null
  }
  if (response.ok && data && data.status === 'success') {
    return { outcome: 'success', data }
  }
  const message =
    (data && (data.detail || data.message)) ||
    (response.ok ? '配置保存失败' : `配置保存失败（HTTP ${response.status}）`)
  // 4xx/5xx 是服务端明确返回的失败，直接按「未保存」处理；
  // 仅 408/429（限流/超时）或 2xx 但响应体异常时服务端可能已写入，按结果未知处理，先查回再判断
  const unknown =
    response.status === 408 || response.status === 429 || response.ok
  return { outcome: unknown ? 'unknown' : 'failed', message }
}

async function checkConfigSaveApplied(configData) {
  try {
    const res = await apiFetch('/api/config')
    if (!res || res.status !== 'success' || !res.data) return { state: 'unknown' }
    return {
      state: configPayloadMatchesServer(configData, res.data)
        ? 'applied'
        : 'not_applied',
      data: res.data,
    }
  } catch (error) {
    return { state: 'unknown' }
  }
}

function currentAccountFingerprint() {
  try {
    return bangumiAccountFormFingerprint(collectBangumiAccounts())
  } catch (e) {
    return null
  }
}

async function handleConfigSaved(attempt) {
  const accountChanged = !!(attempt.accountState && attempt.accountState.changed)
  clearConfigSaveStatus()
  configSaveState.lastAttempt = null

  if (accountChanged) {
    // 新增账号此刻才拿到段名；重新加载让卡片转为已保存状态。
    // 若保存期间用户又改了账号表单，则保留输入、不覆盖用户正在编辑的内容。
    if (currentAccountFingerprint() === attempt.fingerprint) {
      const refreshed = await loadBangumiAccounts()
      if (!refreshed) {
        showConfigSaveStatus({
          title: '已保存，列表刷新失败',
          message:
            '配置已保存，但 Bangumi 账号列表刷新失败。当前列表可能不是最新，请重新加载列表（不会重复保存）。',
          actions: [{ action: 'reload-accounts', label: '重新加载列表', primary: true }],
          tone: 'warning',
        })
      }
    } else {
      showAlert(
        '配置已保存；账号信息在保存期间被修改，列表未刷新以保留您的输入',
        'warning',
      )
    }
  }

  showAlert(
    accountChanged ? '账号与配置已保存' : '配置保存成功',
    'success',
  )

  // 如果修改了密码，提示需要重新登录
  if (attempt.authPassword && attempt.authPassword.trim() !== '') {
    setTimeout(async () => {
      const ok = await appConfirmDialog({
        title: '需要重新登录',
        message: '您已修改了登录密码，需要重新登录。是否现在跳转到登录页面？',
        confirmText: '前往登录',
      })
      if (ok) {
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

  // 通知页面层：保存成功，重置未保存基线并收起底部保存栏
  document.dispatchEvent(new CustomEvent('config:saved'))
}

function showConfigNotSaved(attempt, message) {
  const accountChanged = !!(attempt.accountState && attempt.accountState.changed)
  const accountFormChanged =
    currentAccountFingerprint() !== attempt.fingerprint
  const accountNote = accountChanged
    ? '账号已保存，其他配置未保存。'
    : '配置未保存。'
  const baseMessage = `服务端未保存配置：${message}。您的输入已保留。`

  if (accountFormChanged) {
    showConfigSaveStatus({
      title: accountChanged ? '账号已保存，其他配置未保存' : '配置未保存',
      message: `${baseMessage} 检测到账号信息已修改，请点击「重新校验并保存」按新差异保存。`,
      actions: [
        { action: 'save-all', label: '重新校验并保存', primary: true },
        { action: 'retry-config', label: '仅重试配置' },
      ],
      tone: 'danger',
    })
  } else if (accountChanged) {
    showConfigSaveStatus({
      title: '账号已保存，其他配置未保存',
      message: `${baseMessage} 可仅重试配置，不会重复新增账号。`,
      actions: [{ action: 'retry-config', label: '仅重试配置', primary: true }],
      tone: 'danger',
    })
  } else {
    showConfigSaveStatus({
      title: '配置未保存',
      message: baseMessage,
      actions: [{ action: 'retry-config', label: '仅重试配置', primary: true }],
      tone: 'danger',
    })
  }
  // 保留原有 toast 文案
  showAlert('配置保存失败: ' + message, 'danger')
}

function showConfigSaveUnknown(attempt, reason) {
  const accountChanged = !!(attempt.accountState && attempt.accountState.changed)
  showConfigSaveStatus({
    title: accountChanged
      ? '账号已保存，配置保存结果未确认'
      : '配置保存结果未确认',
    message: `${
      reason || '请求超时或网络异常'
    }，未能确认配置是否已保存。系统不会自动重发写入，请先重新检查当前配置状态。`,
    actions: [{ action: 'recheck-config', label: '重新检查配置', primary: true }],
    tone: 'warning',
  })
}

// 配置阶段：提交配置；结果未知时先查回状态，不自动重发写操作
async function saveConfigStage(attempt) {
  setConfigSaveStage('config')
  const result = await postConfigPayload(attempt.configData)
  if (result.outcome === 'success') {
    await handleConfigSaved(attempt)
    return true
  }
  if (result.outcome === 'failed') {
    showConfigNotSaved(attempt, result.message)
    return false
  }
  const checked = await checkConfigSaveApplied(attempt.configData)
  if (checked.state === 'applied') {
    await handleConfigSaved(attempt)
    return true
  }
  if (checked.state === 'not_applied') {
    showConfigNotSaved(attempt, '重新检查后确认尚未保存')
    return false
  }
  showConfigSaveUnknown(attempt, result.message)
  return false
}

// 一次完整的「账号 → 配置」保存；返回 true 表示需要重新执行保存流程
async function saveConfigFlow() {
  clearConfigSaveStatus()
  // 上次账号结果未知且用户直接再次保存：先查回服务端已创建的账号并同步标识，
  // 避免把服务端其实已保存的新账号再新增一遍。
  const previous = configSaveState.lastAttempt
  if (
    previous &&
    previous.accountState === null &&
    previous.accounts &&
    previous.accounts.length
  ) {
    await reconcileAccountsAfterUnknown(previous)
  }
  configSaveState.lastAttempt = null

  let configPayload
  let accounts
  try {
    configPayload = collectConfigPayload()
    accounts = collectBangumiAccounts()
  } catch (error) {
    // 账号校验失败即中止，不动 INI
    showAlert(error.message || '账号保存失败', 'danger')
    return false
  }

  const attempt = {
    configData: configPayload.configData,
    authPassword: configPayload.authPassword,
    accounts,
    fingerprint: bangumiAccountFormFingerprint(accounts),
    accountState: null,
    cards: [],
  }
  configSaveState.lastAttempt = attempt

  // 1. 先保存 Bangumi 账号（存 DB）；账号失败即中止
  if (accounts.length) {
    setConfigSaveStage('accounts')
    const cards = getBangumiAccountCards()
    const hadNewCards = cards.some((card) => card.dataset.isNew === '1')
    let accountResult
    try {
      accountResult = await saveBangumiAccounts(accounts)
    } catch (accountError) {
      if (accountError && accountError.outcome === 'unknown') {
        // 结果未知：先 GET 查回，绝不自动重发写入
        const matched = await reconcileAccountsAfterUnknown(attempt)
        if (matched) {
          attempt.accountState = { changed: hadNewCards }
          // 账号已在服务端，继续配置阶段
        } else {
          showConfigSaveStatus({
            title: '账号保存结果未确认',
            message:
              '请求超时或网络异常，未确认账号是否已保存，尚未继续保存配置。系统不会自动重发写入；请先检查账号列表，确认后再重试配置。',
            actions: [
              { action: 'recheck-accounts', label: '重新检查账号', primary: true },
              { action: 'save-all', label: '重新校验并保存' },
            ],
            tone: 'warning',
          })
          return false
        }
      } else {
        showAlert(
          (accountError && accountError.message) || '账号保存失败',
          'danger',
        )
        return false
      }
    }
    if (accountResult) {
      applyBangumiAccountBulkResult(cards, accountResult)
      attempt.cards = cards
      attempt.accountState = {
        changed: !!accountResult.changed || hadNewCards,
      }
    }
  } else {
    attempt.accountState = { changed: false }
  }

  // 2. 再提交配置
  await saveConfigStage(attempt)
  return false
}

// 账号 POST 结果未知时用列表查询查回；全部账号都能在服务端对应上才算已保存
async function reconcileAccountsAfterUnknown(attempt) {
  try {
    const res = await apiFetch('/api/bangumi/accounts')
    if (!res || res.status !== 'success' || !res.data) return false
    const cards = getBangumiAccountCards()
    const matched = applyBangumiAccountsFromServer(
      res.data,
      cards,
      attempt.accounts,
    )
    return matched === attempt.accounts.length
  } catch (error) {
    return false
  }
}

async function saveConfig() {
  if (configSaveState.inFlight) {
    // 连点/重复触发：忽略，不发起第二次写入
    return false
  }
  setConfigSaveBusy(true)
  try {
    await saveConfigFlow()
  } catch (error) {
    console.error('保存配置失败:', error)
    showAlert('保存配置失败', 'danger')
  } finally {
    setConfigSaveBusy(false)
  }
  return false
}

// 仅重试配置：只提交配置，不重复提交账号；若失败后账号又被修改，则重新校验并按新差异保存
async function retryConfigOnly() {
  if (configSaveState.inFlight) return false
  const attempt = configSaveState.lastAttempt
  if (!attempt) return saveConfig()

  setConfigSaveBusy(true)
  let rerunFull = false
  try {
    let currentAccounts
    try {
      currentAccounts = collectBangumiAccounts()
    } catch (error) {
      showAlert(error.message || '账号保存失败', 'danger')
      return false
    }
    const accountsChanged =
      bangumiAccountFormFingerprint(currentAccounts) !== attempt.fingerprint
    if (accountsChanged || !attempt.accountState) {
      // 账号在失败后又被改动（或尚未确认）：走完整保存，按新差异重新提交
      rerunFull = true
    } else {
      // 重新采集配置表单，提交用户失败后继续编辑的最新内容
      let configPayload
      try {
        configPayload = collectConfigPayload()
      } catch (error) {
        showAlert('配置读取失败，请检查表单后重试', 'danger')
        return false
      }
      attempt.configData = configPayload.configData
      attempt.authPassword = configPayload.authPassword
      clearConfigSaveStatus()
      await saveConfigStage(attempt)
    }
  } catch (error) {
    console.error('重试配置失败:', error)
    showAlert('配置保存失败', 'danger')
  } finally {
    setConfigSaveBusy(false)
  }
  if (rerunFull) return saveConfig()
  return false
}

// 结果未确认后手动查回配置状态
async function recheckConfigSaveState() {
  if (configSaveState.inFlight) return
  const attempt = configSaveState.lastAttempt
  if (!attempt) {
    await saveConfig()
    return
  }
  setConfigSaveBusy(true)
  let checked
  try {
    checked = await checkConfigSaveApplied(attempt.configData)
  } finally {
    setConfigSaveBusy(false)
  }
  if (checked.state === 'applied') {
    await handleConfigSaved(attempt)
  } else if (checked.state === 'not_applied') {
    showConfigNotSaved(attempt, '重新检查后确认尚未保存')
  } else {
    showConfigSaveUnknown(attempt, '重新检查配置状态失败')
  }
}

// 账号结果未确认后手动查回账号状态；确认已保存后继续仅重试配置
async function recheckAccountSaveState() {
  if (configSaveState.inFlight) return
  const attempt = configSaveState.lastAttempt
  if (!attempt || !attempt.accounts || !attempt.accounts.length) {
    await saveConfig()
    return
  }
  setConfigSaveBusy(true)
  let matched = false
  try {
    matched = await reconcileAccountsAfterUnknown(attempt)
  } finally {
    setConfigSaveBusy(false)
  }
  if (!matched) {
    showConfigSaveStatus({
      title: '账号保存结果未确认',
      message:
        '重新检查后仍未在服务端找到刚才提交的账号，尚未继续保存配置。可点击「重新校验并保存」重新提交账号与配置。',
      actions: [
        { action: 'recheck-accounts', label: '重新检查账号', primary: true },
        { action: 'save-all', label: '重新校验并保存' },
      ],
      tone: 'warning',
    })
    return
  }
  attempt.accountState = { changed: true }
  showAlert('账号已保存，继续保存配置', 'success')
  await retryConfigOnly()
}

async function reloadBangumiAccountsAfterSave() {
  if (configSaveState.inFlight) return
  setConfigSaveBusy(true)
  let refreshed = false
  try {
    refreshed = await loadBangumiAccounts()
  } finally {
    setConfigSaveBusy(false)
  }
  if (refreshed) {
    clearConfigSaveStatus()
    showAlert('账号列表已重新加载', 'success')
  } else {
    showConfigSaveStatus({
      title: '已保存，列表刷新失败',
      message: '列表仍未刷新成功，请稍后再试；配置已保存，不会重复保存。',
      actions: [{ action: 'reload-accounts', label: '重新加载列表', primary: true }],
      tone: 'warning',
    })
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

  const ok = await appConfirmDialog({
    title: '删除备份文件',
    message: `确定要删除备份文件「${filename}」吗？此操作不可逆。`,
    confirmText: '删除',
    danger: true,
  })
  if (!ok) {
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
  // 工具提示改为 ui-utils.js 的事件委托惰性初始化（首次 hover/focus 才建实例），
  // 配置页上百个问号图标不再在加载时全量构造。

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
