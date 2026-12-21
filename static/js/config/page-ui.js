/* 配置页交互增强：高级设置显隐、账号卡片折叠与修改后自动保存。
 *
 * 行为边界：
 * - 保存流程仍复用 `config/common.js` 的 `saveConfig()` / `retryConfigOnly()` 与既有
 *   `/api/config`、`/api/bangumi/accounts/bulk` 接口；本文件只在用户实际修改表单后
 *   做防抖触发，并通过事件与常驻提示展示「正在保存 / 已保存 / 保存失败」。
 * - 初始加载 / 恢复配置后的程序化填充不会触发自动保存；隐藏的高级字段保留在
 *   DOM 与表单中，序列化时照常提交。
 * - 不把任何凭据/表单值写入 URL、localStorage 或日志；localStorage 仅存高级模式偏好。
 */
(function () {
  'use strict'

  const SECTION_SELECTOR = '[id^="config-section-"]'
  const ADVANCED_STORAGE_KEY = 'app-config-show-advanced'
  const FIELD_SELECTOR = 'input[name], select[name], textarea[name]'
  const ACCOUNT_CARD_SELECTOR =
    '#bangumi-accounts-container > [id^="bangumi-account-"]'
  const AUTO_SAVE_DELAY_MS = 650
  const SAVED_STATUS_MS = 2200
  const ADVANCED_REVEAL_MS = 280
  const ACCOUNT_COLLAPSE_MS = 260

  const state = {
    dirty: false,
    stage: '',
    validationArmed: false,
    touched: new WeakSet(),
    refreshTimer: 0,
    userInteracted: false,
    accountsLoading: false,
    autoSaveTimer: 0,
    autoSaveForce: false,
    autoSaveRunning: false,
    autoSavePaused: false,
    editedDuringSave: false,
    savedHideTimer: 0,
    revealTimer: 0,
  }

  let fieldBaseline = null // { map: Map<Element, string>, snapshot: string }
  let accountsBaseline = ''
  let accountsBaselineReady = false

  // ---------- 小工具 ----------
  function getForm() {
    return document.getElementById('config-form')
  }

  function getPage() {
    return document.querySelector('.config-page')
  }

  function prefersReducedMotion() {
    try {
      if (typeof window.prefersReducedMotion === 'function') {
        return window.prefersReducedMotion()
      }
      return window.matchMedia('(prefers-reduced-motion: reduce)').matches
    } catch (e) {
      return false
    }
  }

  function isSaveInFlight() {
    try {
      return typeof configSaveState !== 'undefined' && !!configSaveState.inFlight
    } catch (e) {
      return false
    }
  }

  function fieldValue(el) {
    if (el.type === 'checkbox' || el.type === 'radio') {
      return el.checked ? '1' : '0'
    }
    if (el.tagName === 'SELECT' && el.multiple) {
      return Array.from(el.selectedOptions || [])
        .map((opt) => opt.value)
        .join('\u0001')
    }
    return el.value == null ? '' : String(el.value)
  }

  function namedFields() {
    const form = getForm()
    if (!form) return []
    return Array.from(form.querySelectorAll(FIELD_SELECTOR))
  }

  // ---------- 基线快照与未保存判断 ----------
  function fieldsSnapshot() {
    return namedFields()
      .map((el) => el.name + '=' + fieldValue(el))
      .join('\n')
  }

  function captureFieldBaseline() {
    const map = new Map()
    namedFields().forEach((el) => {
      map.set(el, fieldValue(el))
    })
    fieldBaseline = { map: map, snapshot: fieldsSnapshot() }
  }

  function accountsSnapshot() {
    return Array.from(document.querySelectorAll(ACCOUNT_CARD_SELECTOR))
      .map((card) => {
        const values = Array.from(card.querySelectorAll('input, select, textarea'))
          .map((el) => fieldValue(el))
          .join('\u0001')
        return (card.dataset.sectionName || 'new') + '\u0002' + values
      })
      .join('\u0003')
  }

  function isFieldsDirty() {
    return !!fieldBaseline && fieldsSnapshot() !== fieldBaseline.snapshot
  }

  function isAccountsDirty() {
    return accountsBaselineReady && accountsSnapshot() !== accountsBaseline
  }

  function computeDirty() {
    return isFieldsDirty() || isAccountsDirty()
  }

  function resetAfterPopulate() {
    cancelAutoSaveTimer()
    clearTimeout(state.savedHideTimer)
    state.savedHideTimer = 0
    state.userInteracted = false
    state.autoSaveForce = false
    state.autoSaveRunning = false
    state.autoSavePaused = false
    state.editedDuringSave = false
    state.stage = ''
    fieldBaseline = null
    captureFieldBaseline()
    accountsBaseline = accountsSnapshot()
    accountsBaselineReady = true
    state.validationArmed = false
    state.touched = new WeakSet()
    recomputeDirty()
    setAutoSaveStatus('idle')
  }

  function resetAfterSaved() {
    captureFieldBaseline()
    accountsBaseline = accountsSnapshot()
    accountsBaselineReady = true
    state.validationArmed = false
    state.touched = new WeakSet()
    recomputeDirty()
  }

  function recomputeDirty() {
    state.dirty = computeDirty()
    markValidation()
  }

  function scheduleRefresh() {
    if (state.refreshTimer) return
    state.refreshTimer = window.setTimeout(function () {
      state.refreshTimer = 0
      recomputeDirty()
    }, 100)
  }

  // ---------- 高级模式偏好 ----------
  function readAdvancedPreference() {
    try {
      return window.localStorage.getItem(ADVANCED_STORAGE_KEY) === '1'
    } catch (e) {
      return false
    }
  }

  function writeAdvancedPreference(show) {
    try {
      window.localStorage.setItem(ADVANCED_STORAGE_KEY, show ? '1' : '0')
    } catch (e) {
      // 隐私模式等写入失败时只影响持久化，当前页面仍即时生效
    }
  }

  function expandCardIfCollapsed(card) {
    if (!card || !card.classList.contains('bangumi-account-card--collapsed')) return
    const toggle = card.querySelector('.bangumi-account-collapse-btn')
    setAccountCollapsed(card, toggle, false, false)
  }

  function expandAncestors(el) {
    let node = el
    while (node && node !== document.body) {
      if (node.dataset && node.dataset.configCollapse !== undefined) {
        revealCollapse(node)
      }
      if (node.classList && node.classList.contains('bangumi-account-card')) {
        expandCardIfCollapsed(node)
      }
      node = node.parentElement
    }
  }

  function expandSectionById(id) {
    const section = document.getElementById(id)
    if (!section) return null
    section.querySelectorAll('[data-config-collapse]').forEach(revealCollapse)
    return section
  }

  // ---------- 校验错误标记 ----------
  function setInvalidMark(el, invalid) {
    if (!el) return
    if (invalid) {
      if (el.dataset.configInvalid !== '1') {
        el.dataset.configInvalid = '1'
        el.classList.add('config-field-invalid')
        el.setAttribute('aria-invalid', 'true')
      }
    } else if (el.dataset.configInvalid === '1') {
      delete el.dataset.configInvalid
      el.classList.remove('config-field-invalid')
      el.removeAttribute('aria-invalid')
    }
  }

  function markValidation() {
    const form = getForm()
    const errorSections = new Set()
    if (!form) return errorSections

    form.querySelectorAll('input, select, textarea').forEach((el) => {
      const type = (el.type || '').toLowerCase()
      if (type === 'hidden' || type === 'submit' || type === 'button' || type === 'file') {
        return
      }
      const active = state.validationArmed || state.touched.has(el)
      let invalid = false
      if (active) {
        if (el.willValidate && typeof el.checkValidity === 'function') {
          try {
            invalid = !el.checkValidity()
          } catch (e) {
            invalid = false
          }
        }
        if (el.classList.contains('is-invalid')) invalid = true
      }
      setInvalidMark(el, invalid)
      if (invalid) {
        const section = el.closest(SECTION_SELECTOR)
        if (section) errorSections.add(section.id)
      }
    })

    // 账号行的自定义规则：用户名必填；新增行必须填访问令牌
    document.querySelectorAll(ACCOUNT_CARD_SELECTOR).forEach((card) => {
      const isNew = card.dataset.isNew === '1'
      const username = card.querySelector('.bangumi-account-username')
      const token = card.querySelector('.bangumi-account-token')
      if (username) {
        const bad =
          (state.validationArmed || state.touched.has(username)) &&
          !username.value.trim()
        setInvalidMark(username, bad)
        if (bad) errorSections.add('config-section-bgm')
      }
      if (token && isNew) {
        const bad =
          (state.validationArmed || state.touched.has(token)) &&
          !token.value.trim()
        setInvalidMark(token, bad)
        if (bad) errorSections.add('config-section-bgm')
      }
    })

    return errorSections
  }

  // ---------- 常用 / 高级配置显隐（带展开 / 收起过渡） ----------
  function clearRevealTimer() {
    if (state.revealTimer) {
      clearTimeout(state.revealTimer)
      state.revealTimer = 0
    }
  }

  function applyAdvancedMode(show, options) {
    const page = getPage()
    if (!page) return
    const animate = !!(options && options.animate)
    const targetBasic = !show
    const modeChanged = page.classList.contains('config-page--basic') !== targetBasic
    const reducedMotion = prefersReducedMotion()

    if (!animate || reducedMotion) {
      // 首次渲染 / 偏好恢复 / 减少动效：关闭过渡后直接切换，不播放动画
      clearRevealTimer()
      page.classList.remove('config-reveal--animating')
      page.classList.add('config-advanced-no-anim')
      page.classList.toggle('config-page--basic', targetBasic)
      page.classList.toggle('config-page--advanced', !!show)
      // 强制一次样式计算，确保移除 no-anim 后不会补播过渡
      void page.offsetHeight
      page.classList.remove('config-advanced-no-anim')
    } else if (modeChanged) {
      // 连续快速切换：清除旧计时器，保持 animating 类，让 CSS 过渡从当前插值位置反向
      clearRevealTimer()
      page.classList.add('config-reveal--animating')
      page.classList.toggle('config-page--basic', targetBasic)
      page.classList.toggle('config-page--advanced', !!show)
      state.revealTimer = window.setTimeout(function () {
        state.revealTimer = 0
        page.classList.remove('config-reveal--animating')
      }, ADVANCED_REVEAL_MS + 40)
    }

    const toggle = document.querySelector('[data-config-advanced-toggle]')
    if (toggle) toggle.checked = !!show
  }

  function setupAdvancedToggle() {
    const page = getPage()
    if (!page) return
    // 初始渲染不播放展开/收起动画
    applyAdvancedMode(readAdvancedPreference(), { animate: false })
    const toggle = document.querySelector('[data-config-advanced-toggle]')
    if (!toggle) return
    toggle.addEventListener('change', function () {
      writeAdvancedPreference(toggle.checked)
      applyAdvancedMode(toggle.checked, { animate: true })
    })
  }

  // ---------- 折叠：高级参数按场景折叠 ----------
  function findCollapseToggle(panel) {
    if (!panel || !panel.id) return null
    return document.querySelector(
      '[data-config-collapse-toggle="' + panel.id + '"]',
    )
  }

  function applyCollapseState(panel, expanded) {
    const toggle = findCollapseToggle(panel)
    if (!panel) return
    panel.hidden = !expanded
    if (!toggle) return
    toggle.setAttribute('aria-expanded', String(expanded))
    const label = toggle.querySelector('.config-collapse-toggle__label')
    if (label) {
      label.textContent = expanded
        ? toggle.dataset.expandedLabel || '收起'
        : toggle.dataset.collapsedLabel || '展开'
    }
  }

  function revealCollapse(panel) {
    if (!panel || !panel.hidden) return
    applyCollapseState(panel, true)
  }

  function setupCollapseToggles() {
    document.querySelectorAll('[data-config-collapse-toggle]').forEach((toggle) => {
      const panel = document.getElementById(toggle.dataset.configCollapseToggle)
      if (!panel) return
      applyCollapseState(panel, !panel.hidden)
      toggle.addEventListener('click', function () {
        applyCollapseState(panel, panel.hidden)
      })
    })
  }

  // ---------- 自动保存 ----------
  function getAutoSaveStatusEl() {
    return document.getElementById('config-autosave-status')
  }

  function setAutoSaveStatus(status, text) {
    const el = getAutoSaveStatusEl()
    if (!el) return
    if (state.savedHideTimer) {
      clearTimeout(state.savedHideTimer)
      state.savedHideTimer = 0
    }
    el.dataset.state = status || 'idle'
    const textEl = el.querySelector('.config-autosave-status__text')
    if (textEl) textEl.textContent = text || ''
    const retry = el.querySelector('.config-autosave-status__retry')
    if (retry) retry.hidden = status !== 'error'
    if (status === 'saved') {
      state.savedHideTimer = window.setTimeout(function () {
        state.savedHideTimer = 0
        const current = getAutoSaveStatusEl()
        if (current && current.dataset.state === 'saved') {
          current.dataset.state = 'idle'
        }
      }, SAVED_STATUS_MS)
    }
  }

  function cancelAutoSaveTimer() {
    if (state.autoSaveTimer) {
      clearTimeout(state.autoSaveTimer)
      state.autoSaveTimer = 0
    }
  }

  function canAutoSaveNow() {
    if (state.accountsLoading) {
      return { ok: false, reason: '正在加载账号信息…', retryAfterLoad: true }
    }
    try {
      if (typeof collectBangumiAccounts === 'function') {
        collectBangumiAccounts()
      }
    } catch (error) {
      return {
        ok: false,
        reason: (error && error.message) || '请先补全账号信息',
      }
    }
    return { ok: true }
  }

  function scheduleAutoSave(force) {
    if (state.autoSavePaused) return
    if (!state.userInteracted && !force) return
    if (force) state.autoSaveForce = true
    cancelAutoSaveTimer()
    if (force) {
      setAutoSaveStatus('pending', '即将自动保存…')
    } else if (computeDirty()) {
      setAutoSaveStatus('pending', '即将自动保存…')
    }
    state.autoSaveTimer = window.setTimeout(function () {
      state.autoSaveTimer = 0
      runAutoSave()
    }, AUTO_SAVE_DELAY_MS)
  }

  async function runAutoSave() {
    if (state.autoSavePaused) return false
    const force = state.autoSaveForce
    state.autoSaveForce = false
    if (!force && !computeDirty()) {
      if (!isSaveInFlight() && !state.autoSaveRunning) {
        const el = getAutoSaveStatusEl()
        if (el && el.dataset.state === 'pending') setAutoSaveStatus('idle')
      }
      return true
    }
    const check = canAutoSaveNow()
    if (!check.ok) {
      setAutoSaveStatus('blocked', check.reason || '请先补全账号信息')
      return false
    }
    if (isSaveInFlight()) {
      // 保存进行中：完成后由 config:saved 继续检查脏状态
      state.autoSaveForce = state.autoSaveForce || force
      return false
    }
    setAutoSaveStatus('saving', '正在保存…')
    state.autoSaveRunning = true
    state.stage = ''
    try {
      if (typeof window.saveConfig === 'function') {
        await window.saveConfig({ silentSuccess: true })
      }
    } catch (error) {
      console.error('自动保存失败:', error)
    }
    state.autoSaveRunning = false

    const errorBox = document.getElementById('config-save-status')
    if (errorBox) {
      setAutoSaveStatus('error', '保存失败，可重试')
      return false
    }
    if (state.editedDuringSave) {
      state.autoSaveForce = true
      scheduleAutoSave(true)
      return false
    }
    if (computeDirty()) {
      scheduleAutoSave()
      return false
    }
    setAutoSaveStatus('saved', '已保存')
    return true
  }

  function handleUserEdit() {
    state.userInteracted = true
    if (isSaveInFlight() || state.autoSaveRunning) {
      state.editedDuringSave = true
    }
    scheduleRefresh()
    scheduleAutoSave()
  }

  async function flushAutoSave() {
    cancelAutoSaveTimer()
    if (!computeDirty() && !state.autoSaveForce) {
      if (!isSaveInFlight()) return true
    }
    if (isSaveInFlight()) {
      // 等待当前保存结束（轮询状态，最多 20 秒）
      const started = Date.now()
      while (isSaveInFlight() && Date.now() - started < 20000) {
        await new Promise((resolve) => window.setTimeout(resolve, 100))
      }
    }
    if (!computeDirty() && !state.autoSaveForce) {
      return !document.getElementById('config-save-status')
    }
    const ok = await runAutoSave()
    return ok && !document.getElementById('config-save-status')
  }

  function pauseAutoSave() {
    state.autoSavePaused = true
    cancelAutoSaveTimer()
    state.autoSaveForce = false
    state.editedDuringSave = false
  }

  function resumeAutoSave() {
    state.autoSavePaused = false
    if (computeDirty()) {
      state.autoSaveForce = true
      scheduleAutoSave(true)
    }
  }

  function retryAutoSave() {
    const primary = document.querySelector(
      '#config-save-status button[data-config-save-action]',
    )
    if (primary) {
      const action = primary.dataset.configSaveAction || ''
      if (
        (action === 'retry-config' ||
          action === 'recheck-config' ||
          action === 'save-all') &&
        typeof window.handleConfigSaveStatusAction === 'function'
      ) {
        window.handleConfigSaveStatusAction(action, { silentSuccess: true })
        return
      }
      primary.click()
      return
    }
    state.autoSaveForce = true
    runAutoSave()
  }

  // ---------- 账号卡：折叠摘要（用户名头像 · 媒体 / 保存状态） ----------
  function accountSummaryText(card) {
    const username = (
      card.querySelector('.bangumi-account-username')?.value || ''
    ).trim()
    const media = (
      card.querySelector('.bangumi-account-media-username')?.value || ''
    ).trim()
    const parts = []
    if (media) parts.push('媒体库用户名：' + media)
    if (card.dataset.isNew === '1') parts.push('未保存')
    if (!username && !media && card.dataset.isNew !== '1') {
      parts.push('未填写用户名')
    }
    return parts.join(' · ')
  }

  function updateAccountIdentity(card) {
    if (!card) return
    const usernameInput = card.querySelector('.bangumi-account-username')
    const username = (usernameInput?.value || '').trim()
    const profileSource = (card.dataset.profileUsername || '').trim()
    const profileMatches =
      !!username && profileSource.toLowerCase() === username.toLowerCase()
    const nickname = profileMatches
      ? (card.dataset.nickname || '').trim()
      : ''
    const avatarUrl = profileMatches ? (card.dataset.avatar || '').trim() : ''

    const nameEl = card.querySelector('.bangumi-account-name')
    if (nameEl && typeof bangumiAccountNameHtml === 'function') {
      const renderedKey = username + '\u0001' + nickname
      if (nameEl.dataset.renderedIdentity !== renderedKey) {
        nameEl.innerHTML = bangumiAccountNameHtml(username, nickname)
        nameEl.dataset.renderedIdentity = renderedKey
      }
    }

    const avatarEl = card.querySelector('.bangumi-account-avatar')
    if (!avatarEl || typeof bangumiAccountAvatarHtml !== 'function') return
    const avatarKey = username + '\u0001' + avatarUrl
    if (avatarEl.dataset.renderedAvatar !== avatarKey) {
      avatarEl.outerHTML = bangumiAccountAvatarHtml(username, avatarUrl, nickname)
      const nextAvatar = card.querySelector('.bangumi-account-avatar')
      if (nextAvatar) nextAvatar.dataset.renderedAvatar = avatarKey
      return
    }

    const url =
      typeof bangumiUserProfileUrl === 'function'
        ? bangumiUserProfileUrl(username)
        : ''
    const displayName =
      typeof bangumiAccountDisplayName === 'function'
        ? bangumiAccountDisplayName(username, nickname)
        : nickname || username
    const linkLabel =
      typeof bangumiAccountProfileLabel === 'function'
        ? bangumiAccountProfileLabel(username, nickname)
        : displayName
    if (avatarEl.tagName === 'A') {
      if (url) {
        avatarEl.setAttribute('href', url)
        avatarEl.setAttribute('title', `打开 Bangumi 用户主页：@${username}`)
      }
      if (linkLabel) {
        avatarEl.setAttribute(
          'aria-label',
          `打开 ${linkLabel} 的 Bangumi 用户主页`,
        )
      }
    }
    const img = avatarEl.querySelector('.bangumi-account-avatar__img')
    if (img) {
      img.setAttribute('alt', `${displayName || 'Bangumi 用户'} 的 Bangumi 头像`)
    }
    const initialEl = avatarEl.querySelector('.bangumi-account-avatar__initial')
    if (initialEl && typeof bangumiAccountInitial === 'function') {
      const initial = bangumiAccountInitial(displayName)
      if (initial) {
        initialEl.textContent = initial
        initialEl.classList.remove('bi', 'bi-person-fill')
      } else {
        initialEl.textContent = ''
        initialEl.className = 'bi bi-person-fill bangumi-account-avatar__initial'
      }
    }
  }

  function updateAccountSummary(card) {
    if (!card) return
    const summary = card.querySelector('.bangumi-account-alias')
    if (summary) {
      const text = accountSummaryText(card)
      if (summary.textContent !== text) summary.textContent = text
    }
    updateAccountIdentity(card)
  }

  function setAccountCollapsed(card, toggle, collapsed, animate) {
    if (!card) return
    const reduceMotion = prefersReducedMotion()
    if (!animate || reduceMotion) {
      if (card._accountCollapseTimer) {
        clearTimeout(card._accountCollapseTimer)
        card._accountCollapseTimer = 0
      }
      card.classList.remove('bangumi-account-card--animating')
    } else {
      if (card._accountCollapseTimer) clearTimeout(card._accountCollapseTimer)
      card.classList.add('bangumi-account-card--animating')
      card._accountCollapseTimer = window.setTimeout(function () {
        card._accountCollapseTimer = 0
        card.classList.remove('bangumi-account-card--animating')
      }, ACCOUNT_COLLAPSE_MS + 40)
    }
    card.classList.toggle('bangumi-account-card--collapsed', collapsed)
    if (toggle) setAccountToggleState(toggle, !collapsed)
  }

  function setAccountToggleState(toggle, expanded) {
    if (!toggle) return
    toggle.setAttribute('aria-expanded', String(expanded))
    toggle.setAttribute('aria-label', expanded ? '收起账号卡片' : '展开账号卡片')
    toggle.title = expanded ? '收起账号卡片' : '展开账号卡片'
    toggle.innerHTML =
      '<i class="bi ' +
      (expanded ? 'bi-chevron-up' : 'bi-chevron-down') +
      '" aria-hidden="true"></i><span>' +
      (expanded ? '收起' : '展开') +
      '</span>'
  }

  function decorateAccountCards() {
    const container = document.getElementById('bangumi-accounts-container')
    if (!container) return
    container
      .querySelectorAll(':scope > [id^="bangumi-account-"]')
      .forEach((card) => {
        if (card.dataset.configDecorated !== '1') {
          card.dataset.configDecorated = '1'
          card.classList.add('bangumi-account-card')
          const titleRow = card.querySelector('.account-title-row')
          const fields = card.querySelector('.bangumi-account-fields')
          let alias = card.querySelector('.bangumi-account-alias')
          if (!alias && titleRow) {
            alias = document.createElement('span')
            alias.className = 'bangumi-account-alias'
            const heading = titleRow.querySelector('h6')
            if (heading && heading.parentNode === titleRow) {
              heading.insertAdjacentElement('afterend', alias)
            } else {
              titleRow.appendChild(alias)
            }
          }
          if (fields) {
            // 已保存账号默认折叠，进入页面只展示身份摘要；手动新增卡片保持展开便于填写
            const collapsed = card.dataset.isNew !== '1'
            card.classList.toggle('bangumi-account-card--collapsed', collapsed)
            const toggle = document.createElement('button')
            toggle.type = 'button'
            toggle.className = 'btn btn-link btn-sm bangumi-account-collapse-btn'
            setAccountToggleState(toggle, !collapsed)
            toggle.addEventListener('click', function () {
              const nextCollapsed = !card.classList.contains(
                'bangumi-account-card--collapsed',
              )
              setAccountCollapsed(card, toggle, nextCollapsed, true)
            })
            const host = card.querySelector('.bangumi-account-controls') || titleRow
            if (host) host.appendChild(toggle)
          }
        }
        updateAccountSummary(card)
      })
  }

  // ---------- 事件绑定 ----------
  function onFormMutated(event) {
    const target = event.target
    // 刷新账号列表时会移除并重建卡片，浏览器可能在旧输入框失焦时派发 change/input
    if (state.accountsLoading) return
    if (target && target.nodeType === 1 && target.isConnected === false) return
    if (target && target.nodeType === 1) {
      if (target.matches && target.matches('input, select, textarea')) {
        state.touched.add(target)
        if (target.closest && target.closest('#bangumi-accounts-container')) {
          const card = target.closest(ACCOUNT_CARD_SELECTOR)
          if (card) {
            updateAccountSummary(card)
            if (
              event.type === 'input' &&
              target.matches('.bangumi-account-username') &&
              typeof scheduleBangumiAccountProfileFetch === 'function'
            ) {
              scheduleBangumiAccountProfileFetch(card, { debounce: true })
            }
          }
        }
      }
    }
    handleUserEdit()
  }

  function bindEvents() {
    document.addEventListener('config:populated', resetAfterPopulate)
    document.addEventListener('config:baseline-refresh', function () {
      if (state.userInteracted || isSaveInFlight() || state.autoSaveRunning) return
      captureFieldBaseline()
      if (accountsBaselineReady) accountsBaseline = accountsSnapshot()
      recomputeDirty()
    })
    document.addEventListener('config:accounts-loading', function () {
      state.accountsLoading = true
      cancelAutoSaveTimer()
    })
    document.addEventListener('config:accounts-loaded', function () {
      state.accountsLoading = false
      decorateAccountCards()
      accountsBaseline = accountsSnapshot()
      accountsBaselineReady = true
      recomputeDirty()
      if (state.dirty && state.userInteracted && !state.autoSavePaused) {
        scheduleAutoSave()
      }
    })
    document.addEventListener('config:account-profile-updated', function (event) {
      const card = event.detail && event.detail.card
      if (card) updateAccountSummary(card)
    })
    document.addEventListener('config:saved', function () {
      const hadEdits =
        state.editedDuringSave || !!state.autoSaveForce
      state.editedDuringSave = false
      resetAfterSaved()
      if (hadEdits) {
        state.autoSaveForce = true
        state.userInteracted = true
        scheduleAutoSave(true)
      } else if (!state.autoSaveRunning) {
        setAutoSaveStatus('saved', '已保存')
      }
    })
    document.addEventListener('config:save-stage', function (event) {
      state.stage = (event.detail && event.detail.stage) || ''
      if (state.stage) {
        state.validationArmed = true
        markValidation()
        if (state.stage === 'accounts') {
          setAutoSaveStatus('saving', '正在保存账号…')
        } else if (state.stage === 'config') {
          setAutoSaveStatus('saving', '正在保存配置…')
        }
      }
    })
    document.addEventListener('config:save-status-changed', function () {
      if (document.getElementById('config-save-status')) {
        state.validationArmed = true
        if (!isSaveInFlight() && !state.autoSaveRunning) {
          setAutoSaveStatus('error', '保存失败，可重试')
        }
      }
      markValidation()
    })

    const form = getForm()
    if (form) {
      form.addEventListener('input', onFormMutated)
      form.addEventListener('change', onFormMutated)
      form.addEventListener(
        'click',
        function (event) {
          state.userInteracted = true
          const retryBtn =
            event.target.closest &&
            event.target.closest('.config-autosave-status__retry')
          if (retryBtn) retryAutoSave()
        },
        true,
      )
    }
    const retryBtn = document.querySelector('.config-autosave-status__retry')
    if (retryBtn) {
      retryBtn.addEventListener('click', retryAutoSave)
    }

    const accounts = document.getElementById('bangumi-accounts-container')
    if (accounts) {
      accounts.addEventListener('input', function (event) {
        const card = event.target.closest && event.target.closest(ACCOUNT_CARD_SELECTOR)
        if (card) updateAccountSummary(card)
      })
      accounts.addEventListener('change', function (event) {
        const card = event.target.closest && event.target.closest(ACCOUNT_CARD_SELECTOR)
        if (card) updateAccountSummary(card)
      })
      if (window.MutationObserver) {
        const accountObserver = new MutationObserver(function () {
          decorateAccountCards()
          if (state.accountsLoading) return
          if (state.userInteracted) {
            // 仅当账号 DOM 相对已保存基线确实变化时才触发自动保存，
            // 避免程序化刷新账号列表后重复提交一次相同的账号
            if (accountsBaselineReady && accountsSnapshot() !== accountsBaseline) {
              if (isSaveInFlight() || state.autoSaveRunning) {
                state.editedDuringSave = true
              }
              scheduleAutoSave()
            }
          }
          scheduleRefresh()
        })
        accountObserver.observe(accounts, { childList: true })
      }
    }

    window.addEventListener('beforeunload', function (event) {
      state.dirty = computeDirty()
      if (!state.dirty && !isSaveInFlight() && !state.autoSaveTimer) return
      event.preventDefault()
      event.returnValue = ''
    })
  }

  // ---------- 初始化 ----------
  function init() {
    const page = getPage()
    if (!page) return
    setupCollapseToggles()
    setupAdvancedToggle()
    decorateAccountCards()
    bindEvents()
    recomputeDirty()

    if (location.hash && location.hash.length > 1) {
      const id = decodeURIComponent(location.hash.slice(1))
      if (id.indexOf('config-section-') === 0) expandSectionById(id)
    }

    // 暴露最小调试入口（只读刷新 / 自动保存协作）
    window.ConfigPageUI = {
      refresh: recomputeDirty,
      locateSection: expandSectionById,
      flushAutoSave: flushAutoSave,
      pauseAutoSave: pauseAutoSave,
      resumeAutoSave: resumeAutoSave,
      retryAutoSave: retryAutoSave,
    }
  }

  if (document.readyState === 'complete') {
    init()
  } else {
    // common.js 在 DOMContentLoaded 中初始化页面，本监听器注册更晚，保证在其后执行
    document.addEventListener('DOMContentLoaded', init)
  }
})()
