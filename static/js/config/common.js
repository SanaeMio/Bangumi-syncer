/**
 * 配置页公共脚本：配置 schema、全局状态、表单填充与保存、备份恢复与清理。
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
      loadLLMConfig().then(function () {
        // 程序化回填完成后刷新一次基线，避免把默认回填写成“用户修改”
        document.dispatchEvent(new CustomEvent('config:baseline-refresh'))
      })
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

  // 10. 同步全局制作地区按钮组状态（不派发 input/change 事件，避免污染脏检查基线）
  syncRegionPickerFromInput(document.getElementById('sync-allowed-regions'))

  // 通知页面层：表单已完成填充（用于记录未保存基线）
  if (typeof window.markRestartRequiredFields === 'function') {
    window.markRestartRequiredFields()
  }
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

  const form = document.getElementById('config-form')
  if (form && form.parentNode) {
    form.parentNode.insertBefore(box, form)
  } else {
    document.querySelector('.config-main-col')?.prepend(box)
  }
  document.dispatchEvent(new CustomEvent('config:save-status-changed'))
  return box
}

function handleConfigSaveStatusAction(action, options = {}) {
  switch (action) {
    case 'retry-config':
      return retryConfigOnly(options)
    case 'recheck-config':
      return recheckConfigSaveState(options)
    case 'recheck-accounts':
      return recheckAccountSaveState(options)
    case 'reload-accounts':
      return reloadBangumiAccountsAfterSave()
    case 'save-all':
      clearConfigSaveStatus()
      return saveConfig(options)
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

async function handleConfigSaved(attempt, options = {}) {
  const silentSuccess = !!(options && options.silentSuccess)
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

  if (!silentSuccess) {
    showAlert(
      accountChanged ? '账号与配置已保存' : '配置保存成功',
      'success',
    )
  }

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
async function saveConfigStage(attempt, options = {}) {
  setConfigSaveStage('config')
  const result = await postConfigPayload(attempt.configData)
  if (result.outcome === 'success') {
    await handleConfigSaved(attempt, options)
    return true
  }
  if (result.outcome === 'failed') {
    showConfigNotSaved(attempt, result.message)
    return false
  }
  const checked = await checkConfigSaveApplied(attempt.configData)
  if (checked.state === 'applied') {
    await handleConfigSaved(attempt, options)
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
async function saveConfigFlow(options = {}) {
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
  await saveConfigStage(attempt, options)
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

async function saveConfig(options = {}) {
  if (configSaveState.inFlight) {
    // 连点/重复触发：忽略，不发起第二次写入
    return false
  }
  setConfigSaveBusy(true)
  try {
    await saveConfigFlow(options)
  } catch (error) {
    console.error('保存配置失败:', error)
    showAlert('保存配置失败', 'danger')
  } finally {
    setConfigSaveBusy(false)
  }
  return false
}

// 仅重试配置：只提交配置，不重复提交账号；若失败后账号又被修改，则重新校验并按新差异保存
async function retryConfigOnly(options = {}) {
  if (configSaveState.inFlight) return false
  const attempt = configSaveState.lastAttempt
  if (!attempt) return saveConfig(options)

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
      await saveConfigStage(attempt, options)
    }
  } catch (error) {
    console.error('重试配置失败:', error)
    showAlert('配置保存失败', 'danger')
  } finally {
    setConfigSaveBusy(false)
  }
  if (rerunFull) return saveConfig(options)
  return false
}

// 结果未确认后手动查回配置状态
async function recheckConfigSaveState(options = {}) {
  if (configSaveState.inFlight) return
  const attempt = configSaveState.lastAttempt
  if (!attempt) {
    await saveConfig(options)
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
    await handleConfigSaved(attempt, options)
  } else if (checked.state === 'not_applied') {
    showConfigNotSaved(attempt, '重新检查后确认尚未保存')
  } else {
    showConfigSaveUnknown(attempt, '重新检查配置状态失败')
  }
}

// 账号结果未确认后手动查回账号状态；确认已保存后继续仅重试配置
async function recheckAccountSaveState(options = {}) {
  if (configSaveState.inFlight) return
  const attempt = configSaveState.lastAttempt
  if (!attempt || !attempt.accounts || !attempt.accounts.length) {
    await saveConfig(options)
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
  if (!(options && options.silentSuccess)) {
    showAlert('账号已保存，继续保存配置', 'success')
  }
  await retryConfigOnly(options)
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

// ========== 页面初始化入口 ==========

document.addEventListener('DOMContentLoaded', function () {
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

  // Bangumi OAuth 授权交互（授权入口在「账号配置」卡片头部）
  document
    .getElementById('bangumi-oauth-connect')
    ?.addEventListener('click', startBangumiOAuth)
  // 监听 OAuth 弹窗的 postMessage 通知（close 页面发出）
  window.addEventListener('message', handleBangumiOAuthMessage)

  // 先加载配置 schema（驱动默认值/布尔语义），再加载配置数据
  loadConfigSchema().then(() => loadConfig(false))
})

// ========== 制作地区选择按钮组（全局 + 账号独立偏好共用） ==========

const REGION_OPTIONS = [
  { code: 'jp', label: '日本' },
  { code: 'cn', label: '中国/华语' },
  { code: 'western', label: '欧美' },
  { code: 'kr', label: '韩国' },
  { code: 'other', label: '其他' },
]
const REGION_OPTION_CODES = REGION_OPTIONS.map((item) => item.code)
const REGION_LABEL_MAP = REGION_OPTIONS.reduce((acc, item) => {
  acc[item.code] = item.label
  return acc
}, {})

function parseAllowedRegionsList(raw) {
  if (!raw) return []
  const tokens = Array.isArray(raw)
    ? raw
    : String(raw).replace(/，/g, ',').split(',')
  const selected = new Set()
  tokens.forEach((token) => {
    const code = String(token || '').trim().toLowerCase()
    if (REGION_LABEL_MAP[code]) selected.add(code)
  })
  if (selected.size === 0 || selected.size === REGION_OPTION_CODES.length) {
    return []
  }
  return REGION_OPTION_CODES.filter((code) => selected.has(code))
}

function formatAllowedRegionsSummary(raw, compact = false) {
  const list = parseAllowedRegionsList(raw)
  if (!list.length) {
    return compact ? '全部地区' : '全部地区（不过滤）'
  }
  const labels = list.map((code) => REGION_LABEL_MAP[code] || code).join('、')
  return compact ? '仅' + labels : '仅允许：' + labels
}

function syncRegionPickerFromInput(inputEl) {
  if (!inputEl || !inputEl.id) return
  const list = parseAllowedRegionsList(inputEl.value)
  const normalized = list.join(',')
  if (inputEl.value !== normalized) {
    inputEl.value = normalized
  }
  const selected = new Set(list)
  const isAll = selected.size === 0
  document
    .querySelectorAll(`[data-region-picker="${CSS.escape(inputEl.id)}"]`)
    .forEach((group) => {
      group.querySelectorAll('[data-region]').forEach((btn) => {
        const code = String(btn.dataset.region || '')
        const active = code === '' ? isAll : selected.has(code)
        btn.classList.toggle('btn-primary', active)
        btn.classList.toggle('btn-outline-secondary', !active)
        btn.setAttribute('aria-pressed', active ? 'true' : 'false')
      })
      const summaryId = group.dataset.regionSummary
      if (summaryId) {
        const summaryEl = document.getElementById(summaryId)
        if (summaryEl) {
          summaryEl.textContent = formatAllowedRegionsSummary(normalized, false)
        }
      }
    })
}

if (!window._regionPickerDelegated) {
  window._regionPickerDelegated = true
  document.addEventListener('click', function (event) {
    const btn = event.target?.closest?.('[data-region-picker] [data-region]')
    if (!btn) return
    const group = btn.closest('[data-region-picker]')
    const inputId = group && group.dataset.regionPicker
    const inputEl = inputId ? document.getElementById(inputId) : null
    if (!inputEl) return
    const clickedCode = String(btn.dataset.region || '').trim().toLowerCase()
    if (clickedCode === '') {
      inputEl.value = ''
    } else {
      const current = new Set(parseAllowedRegionsList(inputEl.value))
      if (current.has(clickedCode)) {
        current.delete(clickedCode)
      } else {
        current.add(clickedCode)
      }
      inputEl.value = parseAllowedRegionsList(Array.from(current)).join(',')
    }
    syncRegionPickerFromInput(inputEl)
    inputEl.dispatchEvent(new Event('input', { bubbles: true }))
    inputEl.dispatchEvent(new Event('change', { bubbles: true }))
  })
}

// ========== 制作地区人工纠正管理弹窗（懒加载） ==========

function updateRegionOverridesCountBadge(count) {
  const badge = document.getElementById('region-overrides-count-badge')
  const footerCount = document.getElementById('region-overrides-footer-count')
  const clearBtn = document.getElementById('region-overrides-clear-btn')
  const safeCount = Math.max(0, Number(count) || 0)
  if (badge) {
    badge.textContent = String(safeCount)
    badge.classList.toggle('d-none', safeCount === 0)
  }
  if (footerCount) {
    footerCount.textContent = `共 ${safeCount} 条`
  }
  if (clearBtn) {
    clearBtn.disabled = safeCount === 0
  }
}

function showRegionOverridesError(message) {
  const el = document.getElementById('region-overrides-error')
  if (!el) return
  if (!message) {
    el.textContent = ''
    el.classList.add('d-none')
  } else {
    el.textContent = message
    el.classList.remove('d-none')
  }
}

function formatRegionOverrideTime(raw) {
  if (raw === null || raw === undefined) return '-'
  const text = String(raw).trim()
  if (!text) return '-'
  let date
  if (typeof raw === 'number' && Number.isFinite(raw)) {
    date = new Date(raw < 1e12 ? raw * 1000 : raw)
  } else if (/^\d+$/.test(text)) {
    const num = Number(text)
    date = new Date(num < 1e12 ? num * 1000 : num)
  } else {
    date = new Date(text)
  }
  if (Number.isNaN(date.getTime())) return text
  return date.toLocaleString()
}

function renderRegionOverridesRows(items) {
  const tbody = document.getElementById('region-overrides-tbody')
  const emptyEl = document.getElementById('region-overrides-empty')
  const tableWrap = document.getElementById('region-overrides-table-wrap')
  const list = Array.isArray(items) ? items : []
  updateRegionOverridesCountBadge(list.length)
  if (!tbody || !emptyEl || !tableWrap) return
  if (!list.length) {
    tbody.innerHTML = ''
    tableWrap.classList.add('d-none')
    emptyEl.classList.remove('d-none')
    return
  }
  emptyEl.classList.add('d-none')
  tableWrap.classList.remove('d-none')
  tbody.innerHTML = list
    .map((item) => {
      const sid = String(item.subject_id || '')
      const title = String(item.bgm_title || '')
      const region = String(item.region || '')
      const updated = formatRegionOverrideTime(item.updated_at)
      const optionsHtml = REGION_OPTIONS.map((opt) => {
        const selected = opt.code === region ? ' selected' : ''
        return `<option value="${opt.code}"${selected}>${opt.label}</option>`
      }).join('')
      return `
        <tr data-subject-id="${escapeHtml(sid)}" data-bgm-title="${escapeHtml(title)}">
          <td>
            <div class="d-flex flex-column">
              <a href="https://bgm.tv/subject/${encodeURIComponent(sid)}" target="_blank" rel="noopener noreferrer" class="fw-semibold text-decoration-none">#${escapeHtml(sid)}</a>
              ${title ? `<span class="small text-muted">${escapeHtml(title)}</span>` : ''}
            </div>
          </td>
          <td>
            <select class="form-select form-select-sm js-override-region-select" aria-label="修改条目 ${escapeHtml(sid)} 的制作地区">
              ${optionsHtml}
            </select>
          </td>
          <td class="small text-muted">${escapeHtml(updated)}</td>
          <td class="text-end">
            <button type="button" class="btn btn-sm btn-outline-secondary js-override-delete-btn">恢复自动识别</button>
          </td>
        </tr>`
    })
    .join('')
}

async function loadRegionOverrides() {
  const loadingEl = document.getElementById('region-overrides-loading')
  const emptyEl = document.getElementById('region-overrides-empty')
  const tableWrap = document.getElementById('region-overrides-table-wrap')
  showRegionOverridesError('')
  if (loadingEl) loadingEl.classList.remove('d-none')
  if (emptyEl) emptyEl.classList.add('d-none')
  if (tableWrap) tableWrap.classList.add('d-none')
  try {
    const res = await apiFetch('/api/region-overrides')
    renderRegionOverridesRows((res && res.data) || [])
  } catch (e) {
    showRegionOverridesError('加载失败：' + (e.message || '未知错误'))
    updateRegionOverridesCountBadge(0)
  } finally {
    if (loadingEl) loadingEl.classList.add('d-none')
  }
}

function openRegionOverridesModal() {
  const modalEl = document.getElementById('regionOverridesModal')
  if (!modalEl) return
  if (window.bootstrap && window.bootstrap.Modal) {
    window.bootstrap.Modal.getOrCreateInstance(modalEl).show()
  }
  loadRegionOverrides()
}

async function saveRegionOverrideFromModal() {
  const sidInput = document.getElementById('region-override-subject-id')
  const regionSelect = document.getElementById('region-override-region')
  const titleInput = document.getElementById('region-override-title')
  const addBtn = document.getElementById('region-override-add-btn')
  const sid = String(sidInput?.value || '').trim()
  if (!/^\d+$/.test(sid)) {
    showRegionOverridesError('请输入有效的 Bangumi 条目 ID（纯数字）')
    return
  }
  showRegionOverridesError('')
  if (addBtn) addBtn.disabled = true
  try {
    const res = await apiFetch('/api/region-overrides/' + encodeURIComponent(sid), {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        region: regionSelect?.value || 'jp',
        bgm_title: String(titleInput?.value || '').trim(),
      }),
    })
    if (sidInput) sidInput.value = ''
    if (titleInput) titleInput.value = ''
    if (typeof showAlert === 'function') {
      showAlert((res && res.message) || '已保存制作地区纠正', 'success')
    }
    await loadRegionOverrides()
  } catch (e) {
    showRegionOverridesError('保存失败：' + (e.message || '未知错误'))
  } finally {
    if (addBtn) addBtn.disabled = false
  }
}

async function updateRegionOverrideRow(selectEl) {
  const row = selectEl && selectEl.closest('tr[data-subject-id]')
  if (!row) return
  const sid = row.dataset.subjectId || ''
  const title = row.dataset.bgmTitle || ''
  if (!sid) return
  selectEl.disabled = true
  showRegionOverridesError('')
  try {
    const res = await apiFetch('/api/region-overrides/' + encodeURIComponent(sid), {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ region: selectEl.value, bgm_title: title }),
    })
    if (typeof showAlert === 'function') {
      showAlert((res && res.message) || '已更新制作地区纠正', 'success')
    }
    await loadRegionOverrides()
  } catch (e) {
    showRegionOverridesError('更新失败：' + (e.message || '未知错误'))
  } finally {
    selectEl.disabled = false
  }
}

async function deleteRegionOverrideRow(btnEl) {
  const row = btnEl && btnEl.closest('tr[data-subject-id]')
  if (!row) return
  const sid = row.dataset.subjectId || ''
  if (!sid) return
  btnEl.disabled = true
  showRegionOverridesError('')
  try {
    const res = await apiFetch('/api/region-overrides/' + encodeURIComponent(sid), {
      method: 'DELETE',
    })
    if (typeof showAlert === 'function') {
      showAlert((res && res.message) || '已恢复自动识别', 'success')
    }
    await loadRegionOverrides()
  } catch (e) {
    showRegionOverridesError('操作失败：' + (e.message || '未知错误'))
  } finally {
    btnEl.disabled = false
  }
}

async function clearAllRegionOverrides() {
  const confirmed = await appConfirmDialog({
    title: '清空制作地区人工纠正',
    message: '确定要清空全部已纠正条目吗？清空后所有条目将恢复自动识别。',
    confirmText: '清空全部',
    cancelText: '取消',
    danger: true,
  })
  if (!confirmed) return
  showRegionOverridesError('')
  try {
    const res = await apiFetch('/api/region-overrides', { method: 'DELETE' })
    if (typeof showAlert === 'function') {
      showAlert((res && res.message) || '已清空全部纠正记录', 'success')
    }
    await loadRegionOverrides()
  } catch (e) {
    showRegionOverridesError('清空失败：' + (e.message || '未知错误'))
  }
}

if (!window._regionOverridesModalDelegated) {
  window._regionOverridesModalDelegated = true
  document.addEventListener('change', function (event) {
    const sel = event.target?.closest?.('#region-overrides-tbody .js-override-region-select')
    if (sel) updateRegionOverrideRow(sel)
  })
  document.addEventListener('click', function (event) {
    const btn = event.target?.closest?.('#region-overrides-tbody .js-override-delete-btn')
    if (btn) deleteRegionOverrideRow(btn)
  })
}

