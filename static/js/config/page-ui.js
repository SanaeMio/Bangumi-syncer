/* 配置页交互增强（06）：目录搜索/定位/高亮、分区折叠、未保存修改与底部保存栏。
 *
 * 行为边界：
 * - 保存流程、账号分步提交、失败重试与 `#config-save-status` 常驻提示仍归
 *   `config/common.js` 与 `config/accounts.js`；本文件只监听它们派发的事件
 *   （config:populated / config:saved / config:save-stage / config:accounts-loaded /
 *   config:save-status-changed）与既有 DOM 锚点，不重写保存逻辑，也不额外发请求。
 * - 不把任何凭据/表单值写入 URL、localStorage 或日志；仅做内存快照对比。
 */
(function () {
  'use strict'

  const SECTION_SELECTOR = '[id^="config-section-"]'
  const FIELD_SELECTOR = 'input[name], select[name], textarea[name]'
  const ACCOUNT_CARD_SELECTOR = '#bangumi-accounts-container > [id^="bangumi-account-"]'
  const LOCATE_FLASH_MS = 1700

  const state = {
    dirty: false,
    stage: '',
    validationArmed: false,
    touched: new WeakSet(),
    activeSectionId: '',
    refreshTimer: 0,
    scrollRaf: 0,
  }

  let fieldBaseline = null // { map: Map<Element, string>, snapshot: string }
  let accountsBaseline = ''
  let accountsBaselineReady = false
  let lastAccountSummarySig = ''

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

  function cleanLabel(text) {
    return String(text || '')
      .replace(/\s+/g, ' ')
      .trim()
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
    return Array.from(form.querySelectorAll(FIELD_SELECTOR)).filter(
      (el) => !el.closest('.config-mobile-toc, .config-toc-filter'),
    )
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
    captureFieldBaseline()
    accountsBaseline = accountsSnapshot()
    accountsBaselineReady = true
    state.validationArmed = false
    state.touched = new WeakSet()
    recomputeDirty()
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
    updateTocState()
    syncDock()
  }

  function scheduleRefresh() {
    if (state.refreshTimer) return
    state.refreshTimer = window.setTimeout(function () {
      state.refreshTimer = 0
      recomputeDirty()
    }, 100)
  }

  // ---------- 目录：构建 / 标记 / 搜索 / 定位 ----------
  function sectionTitle(section) {
    if (!section) return ''
    const titleEl = section.querySelector('.card-header-title')
    const text = titleEl ? cleanLabel(titleEl.textContent) : ''
    return text || section.dataset.tocLabel || section.id
  }

  function sections() {
    const form = getForm()
    return form ? Array.from(form.querySelectorAll(SECTION_SELECTOR)) : []
  }

  function wrapTocLinks() {
    const wrap = document.getElementById('config-page-toc-links')
    if (!wrap) return
    wrap.querySelectorAll('.config-page-toc__link').forEach((link) => {
      if (link.dataset.tocReady === '1') return
      link.dataset.tocReady = '1'
      const targetId = (link.getAttribute('href') || '').replace(/^#/, '')
      if (!targetId) return
      const label = cleanLabel(link.textContent)
      link.dataset.tocTarget = targetId
      link.dataset.tocLabel = label
      link.textContent = ''
      link.classList.add('config-toc-link')
      const labelEl = document.createElement('span')
      labelEl.className = 'config-page-toc__label'
      labelEl.textContent = label
      const markers = document.createElement('span')
      markers.className = 'config-page-toc__markers'
      markers.setAttribute('aria-hidden', 'true')
      markers.innerHTML =
        '<span class="config-toc-mark config-toc-mark--dirty" title="有未保存修改"><i class="bi bi-pencil-square"></i></span>' +
        '<span class="config-toc-mark config-toc-mark--error" title="有校验错误"><i class="bi bi-exclamation-triangle-fill"></i></span>'
      link.append(labelEl, markers)
    })
  }

  function buildMobileLinks() {
    const src = document.getElementById('config-page-toc-links')
    const dst = document.getElementById('config-mobile-toc-links')
    if (!src || !dst) return
    dst.replaceChildren()
    src.querySelectorAll('.config-page-toc__link').forEach((link) => {
      const targetId = link.dataset.tocTarget
      if (!targetId) return
      const btn = document.createElement('button')
      btn.type = 'button'
      btn.className = 'config-mobile-toc__link'
      btn.dataset.tocTarget = targetId
      const labelEl = document.createElement('span')
      labelEl.className = 'config-page-toc__label'
      labelEl.textContent = link.dataset.tocLabel || ''
      const markers = document.createElement('span')
      markers.className = 'config-page-toc__markers'
      markers.setAttribute('aria-hidden', 'true')
      markers.innerHTML =
        '<span class="config-toc-mark config-toc-mark--dirty" title="有未保存修改"><i class="bi bi-pencil-square"></i></span>' +
        '<span class="config-toc-mark config-toc-mark--error" title="有校验错误"><i class="bi bi-exclamation-triangle-fill"></i></span>'
      btn.append(labelEl, markers)
      btn.addEventListener('click', function () {
        closeMobileToc()
        expandSectionById(targetId)
        scrollToPosition(document.getElementById(targetId), getStickyOffset())
      })
      dst.appendChild(btn)
    })
  }

  function allTocTargets() {
    return Array.from(
      document.querySelectorAll(
        '#config-page-toc-links .config-page-toc__link, #config-mobile-toc-links .config-mobile-toc__link',
      ),
    )
  }

  function findFieldLabel(el) {
    const form = getForm()
    if (!form) return ''
    if (el.id) {
      let escaped
      if (window.CSS && typeof window.CSS.escape === 'function') {
        escaped = window.CSS.escape(el.id)
      } else {
        escaped = el.id.replace(/["\\]/g, '\\$&')
      }
      const direct = form.querySelector('label[for="' + escaped + '"]')
      if (direct) {
        const text = cleanLabel(direct.textContent)
        if (text) return text
      }
    }
    let node = el.parentElement
    let depth = 0
    while (node && node !== form && depth < 6) {
      if (node.matches && node.matches(SECTION_SELECTOR)) break
      const label = node.querySelector('label, .form-label')
      if (label) {
        const text = cleanLabel(label.textContent)
        if (text) return text
      }
      node = node.parentElement
      depth += 1
    }
    return cleanLabel(
      el.getAttribute('aria-label') ||
        el.getAttribute('placeholder') ||
        el.title ||
        '',
    )
  }

  function searchEntries() {
    const out = []
    namedFields().forEach((el) => {
      const type = (el.type || '').toLowerCase()
      if (type === 'hidden' || type === 'submit' || type === 'button' || type === 'file') {
        return
      }
      const key = el.name || ''
      if (!key) return
      const section = el.closest(SECTION_SELECTOR)
      out.push({
        el: el,
        label: findFieldLabel(el) || key,
        key: key,
        sectionId: section ? section.id : '',
        sectionTitle: section ? sectionTitle(section) : '',
      })
    })
    return out
  }

  function buildSearchResults(query) {
    const raw = query.trim().toLowerCase()
    if (!raw) return []
    const tokens = raw.split(/\s+/).filter(Boolean)
    const results = []

    sections().forEach((section) => {
      const title = sectionTitle(section)
      const lower = title.toLowerCase()
      if (tokens.every((t) => lower.includes(t))) {
        results.push({ type: 'section', id: section.id, title: title, score: 4 })
      }
    })

    searchEntries().forEach((entry) => {
      const label = entry.label.toLowerCase()
      const key = entry.key.toLowerCase()
      const hay = label + ' ' + key + ' ' + entry.sectionTitle.toLowerCase()
      if (!tokens.every((t) => hay.includes(t))) return
      let score = 4
      if (key === raw) score = 0
      else if (key.includes(raw)) score = 1
      else if (label.startsWith(raw)) score = 2
      else if (label.includes(raw)) score = 3
      results.push({
        type: 'field',
        entry: entry,
        label: entry.label,
        key: entry.key,
        sectionTitle: entry.sectionTitle,
        score: score,
      })
    })

    results.sort((a, b) => a.score - b.score)
    return results.slice(0, 40)
  }

  function buildResultButton(item) {
    const btn = document.createElement('button')
    btn.type = 'button'
    btn.className = 'config-toc-result'
    const label = document.createElement('span')
    label.className = 'config-toc-result__label'
    const meta = document.createElement('span')
    meta.className = 'config-toc-result__meta'
    if (item.type === 'section') {
      label.textContent = item.title
      meta.textContent = '跳转到分区'
    } else {
      label.textContent = item.label
      const code = document.createElement('code')
      code.textContent = item.key
      meta.appendChild(code)
      if (item.sectionTitle) {
        const tail = document.createElement('span')
        tail.textContent = '· ' + item.sectionTitle
        meta.appendChild(tail)
      }
    }
    btn.append(label, meta)
    btn.addEventListener('click', function () {
      if (item.type === 'section') {
        expandSectionById(item.id)
        scrollToPosition(document.getElementById(item.id), getStickyOffset())
        if (history.replaceState) history.replaceState(null, '', '#' + item.id)
      } else {
        locateFieldEntry(item.entry)
      }
    })
    return btn
  }

  function bindTocSearch(opts) {
    const input = document.getElementById(opts.inputId)
    const resultsEl = document.getElementById(opts.resultsId)
    const emptyEl = document.getElementById(opts.emptyId)
    const linksEl = document.getElementById(opts.linksId)
    if (!input || !resultsEl) return

    function clearQuery() {
      input.value = ''
      render()
    }

    function render() {
      const query = input.value.trim()
      const hasQuery = query.length > 0
      resultsEl.replaceChildren()
      resultsEl.hidden = !hasQuery
      if (emptyEl) emptyEl.hidden = true
      if (linksEl) linksEl.hidden = hasQuery
      if (!hasQuery) return
      const items = buildSearchResults(query)
      if (!items.length) {
        if (emptyEl) emptyEl.hidden = false
        return
      }
      const frag = document.createDocumentFragment()
      items.forEach((item) => frag.appendChild(buildResultButton(item)))
      resultsEl.appendChild(frag)
    }

    input.addEventListener('input', render)
    input.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {
        if (input.value) {
          event.stopPropagation()
          clearQuery()
          if (opts.onEscape) opts.onEscape()
        }
      } else if (event.key === 'Enter') {
        event.preventDefault()
        const first = resultsEl.querySelector('.config-toc-result')
        if (first) first.click()
      }
    })
    input._configTocClear = clearQuery
    input._configTocRender = render
  }

  function clearAllSearches() {
    ;['config-toc-search', 'config-mobile-toc-search'].forEach((id) => {
      const input = document.getElementById(id)
      if (input && input._configTocClear) input._configTocClear()
    })
  }

  function expandCardIfCollapsed(card) {
    if (!card || !card.classList.contains('bangumi-account-card--collapsed')) return
    card.classList.remove('bangumi-account-card--collapsed')
    const toggle = card.querySelector('.bangumi-account-collapse-btn')
    if (toggle) setAccountToggleState(toggle, true)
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

  function locateFieldEntry(entry) {
    const el = entry.el
    if (!el || !document.contains(el)) return
    expandAncestors(el)
    const section = el.closest(SECTION_SELECTOR)
    if (section) expandSectionById(section.id)
    const target =
      el.closest(
        '.bangumi-account-field, .form-group, .mb-3, .mb-2, .col-12, .col-md-6, .col-md-4, .col-md-3, .col-md-8',
      ) || el
    scrollToPosition(target, getStickyOffset() + 4)
    flashElement(target)
    if (entry.sectionId && history.replaceState) {
      history.replaceState(null, '', '#' + entry.sectionId)
    }
    if (window.matchMedia('(max-width: 991.98px)').matches) closeMobileToc()
    clearAllSearches()
  }

  function flashElement(el) {
    if (!el || prefersReducedMotion()) return
    el.classList.remove('config-locate-flash')
    // 强制重排以便重复命中同一字段时动画可重播
    void el.offsetWidth
    el.classList.add('config-locate-flash')
    window.setTimeout(function () {
      el.classList.remove('config-locate-flash')
    }, LOCATE_FLASH_MS)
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

  // ---------- 目录状态（当前分组 / 修改 / 校验错误 / 分区折叠） ----------
  function sectionDirtySet() {
    const set = new Set()
    if (fieldBaseline) {
      namedFields().forEach((el) => {
        const section = el.closest(SECTION_SELECTOR)
        if (!section) return
        const base = fieldBaseline.map.get(el)
        if (base === undefined || base !== fieldValue(el)) {
          set.add(section.id)
        }
      })
    }
    if (isAccountsDirty()) set.add('config-section-bgm')
    return set
  }

  function syncTocLinkState(target, flags) {
    if (!target) return
    target.classList.toggle('has-dirty', flags.dirty)
    target.classList.toggle('has-error', flags.error)
    target.classList.toggle('is-current', flags.current)
    if (flags.current) {
      target.setAttribute('aria-current', 'true')
    } else {
      target.removeAttribute('aria-current')
    }
    const label = target.dataset.tocLabel || ''
    const notes = []
    if (flags.dirty) notes.push('有未保存修改')
    if (flags.error) notes.push('有校验错误')
    if (flags.current) notes.push('当前分组')
    if (label && notes.length) {
      target.setAttribute('aria-label', label + '，' + notes.join('，'))
      target.title = notes.join('，')
    } else if (label) {
      target.removeAttribute('aria-label')
      target.removeAttribute('title')
    }
  }

  function updateTocState() {
    const errorSections = markValidation()
    const dirtySections = sectionDirtySet()
    allTocTargets().forEach((target) => {
      const id = target.dataset.tocTarget
      if (!id) return
      if (target.dataset.tocLabel === undefined) {
        target.dataset.tocLabel = cleanLabel(
          target.querySelector('.config-page-toc__label')?.textContent || '',
        )
      }
      syncTocLinkState(target, {
        dirty: dirtySections.has(id),
        error: errorSections.has(id),
        current: id === state.activeSectionId,
      })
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

  // ---------- 位置与滚动 ----------
  function isVisible(el) {
    if (!el) return false
    if (el.hidden) return false
    const style = getComputedStyle(el)
    return style.display !== 'none' && style.visibility !== 'hidden'
  }

  function navbarHeight() {
    const navbar = document.querySelector('.navbar.fixed-top')
    if (!isVisible(navbar)) return 0
    return navbar.getBoundingClientRect().height || 0
  }

  function stickyBarHeight() {
    const bar = document.getElementById('config-mobile-bar')
    if (!isVisible(bar)) return 0
    return bar.getBoundingClientRect().height || 0
  }

  function getStickyOffset() {
    return navbarHeight() + stickyBarHeight() + 16
  }

  function measureChrome() {
    const page = getPage()
    if (!page) return
    page.style.setProperty('--config-mobile-navbar-h', navbarHeight() + 'px')
    page.style.setProperty('--config-mobile-bar-h', stickyBarHeight() + 'px')
    updateDockHeight()
  }

  // 桌面端（>=992px）由 .app-shell 作为滚动容器（theme-base.css），与 common.js 的滚动定位保持一致
  function getShellScroller() {
    const shell = document.querySelector('.app-shell')
    if (!shell) return null
    if (!window.matchMedia('(min-width: 768px)').matches) return null
    return shell.scrollHeight > shell.clientHeight + 1 ? shell : null
  }

  function scrollToPosition(el, offset) {
    if (!el) return
    const gap = offset == null ? 16 : offset
    const behavior = prefersReducedMotion() ? 'auto' : 'smooth'
    const shell = getShellScroller()
    if (shell) {
      const top =
        shell.scrollTop +
        el.getBoundingClientRect().top -
        shell.getBoundingClientRect().top -
        gap
      shell.scrollTo({ top: Math.max(0, top), behavior: behavior })
    } else {
      const top = window.scrollY + el.getBoundingClientRect().top - gap
      window.scrollTo({ top: Math.max(0, top), behavior: behavior })
    }
  }

  function updateActiveSection() {
    const list = sections()
    if (!list.length) return
    const shell = getShellScroller()
    const baseTop = shell ? shell.getBoundingClientRect().top : 0
    const probe = baseTop + getStickyOffset() + 24
    let current = list[0]
    for (let i = 0; i < list.length; i += 1) {
      if (list[i].getBoundingClientRect().top <= probe) {
        current = list[i]
      } else {
        break
      }
    }
    if (current.id !== state.activeSectionId) {
      state.activeSectionId = current.id
      const currentEl = document.getElementById('config-current-section')
      if (currentEl) currentEl.textContent = sectionTitle(current)
    }
    updateTocState()
  }

  function scheduleScrollSpy() {
    if (state.scrollRaf) return
    state.scrollRaf = window.requestAnimationFrame(function () {
      state.scrollRaf = 0
      updateActiveSection()
    })
  }

  // ---------- 手机目录面板 ----------
  function openMobileToc() {
    const panel = document.getElementById('config-mobile-toc')
    const btn = document.getElementById('config-mobile-toc-btn')
    if (!panel) return
    panel.hidden = false
    document.body.classList.add('config-mobile-toc-open')
    if (btn) btn.setAttribute('aria-expanded', 'true')
    const search = document.getElementById('config-mobile-toc-search')
    if (search) {
      window.setTimeout(function () {
        search.focus({ preventScroll: true })
      }, 30)
    }
  }

  function closeMobileToc() {
    const panel = document.getElementById('config-mobile-toc')
    const btn = document.getElementById('config-mobile-toc-btn')
    if (!panel || panel.hidden) return
    panel.hidden = true
    document.body.classList.remove('config-mobile-toc-open')
    if (btn) {
      btn.setAttribute('aria-expanded', 'false')
      btn.focus({ preventScroll: true })
    }
    clearAllSearches()
  }

  function setupMobileToc() {
    const btn = document.getElementById('config-mobile-toc-btn')
    const panel = document.getElementById('config-mobile-toc')
    if (!btn || !panel) return
    btn.addEventListener('click', function () {
      if (panel.hidden) openMobileToc()
      else closeMobileToc()
    })
    panel.addEventListener('click', function (event) {
      if (
        event.target === panel ||
        (event.target.closest &&
          event.target.closest('[data-config-mobile-toc-close]'))
      ) {
        closeMobileToc()
      }
    })
  }

  // ---------- 账号卡：折叠摘要（别名 · 状态） ----------
  function accountSummaryText(card) {
    const username = (
      card.querySelector('.bangumi-account-username')?.value || ''
    ).trim()
    const media = (
      card.querySelector('.bangumi-account-media-username')?.value || ''
    ).trim()
    let name = username || media
    if (!name) name = '未填写用户名'
    // 「首选中 / 已停用」徽标始终显示在标题行，这里只补未保存状态
    if (card.dataset.isNew === '1') name += ' · 未保存'
    return name
  }

  function updateAccountSummary(card) {
    if (!card) return
    let summary = card.querySelector('.bangumi-account-alias')
    if (!summary) return
    const text = accountSummaryText(card)
    if (summary.textContent !== text) summary.textContent = text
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
          if (titleRow) {
            const alias = document.createElement('span')
            alias.className = 'bangumi-account-alias'
            const heading = titleRow.querySelector('h6')
            if (heading && heading.parentNode === titleRow) {
              heading.insertAdjacentElement('afterend', alias)
            } else {
              titleRow.appendChild(alias)
            }
            if (fields) {
              const toggle = document.createElement('button')
              toggle.type = 'button'
              toggle.className = 'btn btn-link btn-sm bangumi-account-collapse-btn'
              setAccountToggleState(toggle, true)
              toggle.addEventListener('click', function () {
                const collapsed = card.classList.toggle(
                  'bangumi-account-card--collapsed',
                )
                setAccountToggleState(toggle, !collapsed)
              })
              titleRow.appendChild(toggle)
            }
          }
        }
        updateAccountSummary(card)
      })
  }

  // ---------- 底部保存栏 ----------
  function updateDockHeight() {
    const page = getPage()
    const dock = document.getElementById('config-save-dock')
    if (!page || !dock) return
    if (dock.hidden) {
      page.style.removeProperty('--config-dock-h')
      page.classList.remove('config-page--dock-open')
      return
    }
    page.style.setProperty('--config-dock-h', dock.offsetHeight + 'px')
  }

  function syncDock() {
    const dock = document.getElementById('config-save-dock')
    const page = getPage()
    if (!dock || !page) return
    const saving = isSaveInFlight() || !!state.stage
    const status = document.getElementById('config-save-status')
    const hasStatus = !!status
    const show = state.dirty || saving || hasStatus

    if (!show) {
      dock.hidden = true
      dock.removeAttribute('data-dock-state')
      page.classList.remove('config-page--dock-open')
      page.style.removeProperty('--config-dock-h')
      return
    }

    const textEl = document.getElementById('config-save-dock-text')
    const subEl = document.getElementById('config-save-dock-sub')
    const saveBtn = document.getElementById('config-save-dock-save')
    const saveLabel = document.getElementById('config-save-dock-save-label')
    let mode = 'dirty'
    let text = '有未保存修改'
    let sub = '离开或刷新页面前请先保存'
    let label = '保存配置'

    if (saving) {
      mode = 'saving'
      if (state.stage === 'accounts') {
        text = '正在保存账号…'
        sub = '账号保存完成后继续提交配置'
      } else if (state.stage === 'config') {
        text = '正在保存配置…'
        sub = '正在写入配置文件，请稍候'
      } else {
        text = '正在保存…'
        sub = '请稍候，正在与服务器确认结果'
      }
      label = '保存中…'
    } else if (hasStatus) {
      mode = 'error'
      const titleEl = status.querySelector('.fw-semibold')
      text = cleanLabel(titleEl ? titleEl.textContent : '') || '保存未完成'
      sub = '请按上方提示处理后重试'
    }

    dock.hidden = false
    dock.dataset.dockState = mode
    page.classList.add('config-page--dock-open')
    if (textEl) textEl.textContent = text
    if (subEl) subEl.textContent = sub
    if (saveLabel) saveLabel.textContent = label
    if (saveBtn) saveBtn.disabled = saving
    updateDockHeight()
  }

  // ---------- 事件绑定 ----------
  function onFormMutated(event) {
    const target = event.target
    if (target && target.nodeType === 1) {
      if (target.matches && target.matches('input, select, textarea')) {
        state.touched.add(target)
        if (target.closest && target.closest('#bangumi-accounts-container')) {
          const card = target.closest('#bangumi-accounts-container > [id^="bangumi-account-"]')
          if (card) updateAccountSummary(card)
        }
      }
    }
    scheduleRefresh()
  }

  function bindEvents() {
    document.addEventListener('config:populated', resetAfterPopulate)
    document.addEventListener('config:saved', resetAfterSaved)
    document.addEventListener('config:accounts-loaded', function () {
      decorateAccountCards()
      accountsBaseline = accountsSnapshot()
      accountsBaselineReady = true
      recomputeDirty()
    })
    document.addEventListener('config:save-stage', function (event) {
      state.stage = (event.detail && event.detail.stage) || ''
      if (state.stage) state.validationArmed = true
      syncDock()
      updateTocState()
    })
    document.addEventListener('config:save-status-changed', function () {
      if (document.getElementById('config-save-status')) {
        state.validationArmed = true
      }
      syncDock()
      updateTocState()
    })

    const form = getForm()
    if (form) {
      form.addEventListener('input', onFormMutated)
      form.addEventListener('change', onFormMutated)
      // 任何「保存配置」入口被点击都视为一次校验触发（不改动保存逻辑本身）
      form.addEventListener(
        'click',
        function (event) {
          const btn = event.target.closest && event.target.closest('button[onclick="saveConfig()"]')
          if (btn) state.validationArmed = true
        },
        true,
      )
    }
    document.addEventListener(
      'click',
      function (event) {
        const btn = event.target.closest && event.target.closest('button[onclick="saveConfig()"]')
        if (!btn) return
        state.validationArmed = true
        scheduleRefresh()
      },
      true,
    )

    const accounts = document.getElementById('bangumi-accounts-container')
    if (accounts) {
      accounts.addEventListener('input', function (event) {
        const card = event.target.closest && event.target.closest('[id^="bangumi-account-"]')
        if (card) updateAccountSummary(card)
      })
      accounts.addEventListener('change', function (event) {
        const card = event.target.closest && event.target.closest('[id^="bangumi-account-"]')
        if (card) updateAccountSummary(card)
      })
      if (window.MutationObserver) {
        const accountObserver = new MutationObserver(function () {
          decorateAccountCards()
          scheduleRefresh()
        })
        accountObserver.observe(accounts, { childList: true })
      }
    }

    const statusSlot = document.getElementById('config-save-dock-status')
    if (statusSlot && window.MutationObserver) {
      const dockObserver = new MutationObserver(function () {
        syncDock()
      })
      dockObserver.observe(statusSlot, { childList: true })
    }

    const tocWrap = document.getElementById('config-page-toc-links')
    if (tocWrap) {
      // 捕获阶段先展开分区内的折叠区，再交由 common.js 的 scrollConfigSection 滚动
      tocWrap.addEventListener(
        'click',
        function (event) {
          const link = event.target.closest && event.target.closest('.config-page-toc__link')
          if (!link) return
          expandSectionById(link.dataset.tocTarget)
        },
        true,
      )
    }

    const shell = document.querySelector('.app-shell')
    if (shell) {
      shell.addEventListener('scroll', scheduleScrollSpy, { passive: true })
    }
    window.addEventListener('scroll', scheduleScrollSpy, { passive: true })
    window.addEventListener('resize', function () {
      measureChrome()
      scheduleScrollSpy()
    })
    window.addEventListener('beforeunload', function (event) {
      state.dirty = computeDirty()
      if (!state.dirty && !isSaveInFlight()) return
      event.preventDefault()
      event.returnValue = ''
    })
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') closeMobileToc()
    })
  }

  // ---------- 初始化 ----------
  function init() {
    const page = getPage()
    if (!page) return
    measureChrome()
    wrapTocLinks()
    buildMobileLinks()
    bindTocSearch({
      inputId: 'config-toc-search',
      resultsId: 'config-toc-results',
      emptyId: 'config-toc-empty',
      linksId: 'config-page-toc-links',
    })
    bindTocSearch({
      inputId: 'config-mobile-toc-search',
      resultsId: 'config-mobile-toc-results',
      emptyId: 'config-mobile-toc-empty',
      linksId: 'config-mobile-toc-links',
    })
    setupCollapseToggles()
    setupMobileToc()
    decorateAccountCards()
    bindEvents()
    recomputeDirty()
    updateActiveSection()

    if (location.hash && location.hash.length > 1) {
      const id = decodeURIComponent(location.hash.slice(1))
      if (id.indexOf('config-section-') === 0) expandSectionById(id)
    }

    // 暴露最小调试入口（只读刷新，不改变保存契约）
    window.ConfigPageUI = {
      refresh: recomputeDirty,
      syncDock: syncDock,
      locateSection: expandSectionById,
    }
  }

  if (document.readyState === 'complete') {
    init()
  } else {
    // common.js 在 DOMContentLoaded 里生成目录链接，本监听器注册更晚，保证在其后执行
    document.addEventListener('DOMContentLoaded', init)
  }
})()
