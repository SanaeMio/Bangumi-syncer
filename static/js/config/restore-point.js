/**
 * 配置页还原点导出/导入交互。
 *
 * 导出：展示概览与浏览器偏好 -> 确认 -> 下载完整 zip。
 * 导入：上传并校验 -> 预览内容 -> 确认整体还原 -> 应用浏览器偏好与登录跳转。
 *
 * 依赖：base.html 的 api/escapeHtml/getModal/utils 与 ConfigPageUI。
 */
(function () {
  'use strict'

  const BROWSER_PREF_KEYS = [
    'app-theme',
    'app-color',
    'app-sidebar',
    'app-config-show-advanced',
    'app-dashboard-cards',
  ]
  const COLOR_LABELS = {
    sakura: '班娘粉',
    amber: 'LCL 橘',
    sakuragi: '樱木红',
    sanae: '早苗绿',
    hatsune: '初音绿',
    tianyi: '天依蓝',
    violet: '罗兰紫',
  }
  const VIEWS = ['export', 'import', 'preview', 'progress', 'success']

  const state = {
    modal: null,
    modalEl: null,
    view: 'export',
    busy: false,
    exportSummary: null,
    exportSuccessTimer: 0,
    importId: null,
    importPrefs: {},
    importFileName: '',
    uploadXhr: null,
    restoreTimers: [],
    successTimer: 0,
    successNext: null,
    eventsBound: false,
    autoSavePaused: false,
  }

  function $(id) {
    return document.getElementById(id)
  }

  function reduceMotion() {
    try {
      return (
        (typeof window.prefersReducedMotion === 'function' &&
          window.prefersReducedMotion()) ||
        window.matchMedia('(prefers-reduced-motion: reduce)').matches
      )
    } catch (e) {
      return false
    }
  }

  function escapeText(value) {
    if (typeof window.escapeHtml === 'function') {
      return window.escapeHtml(value == null ? '' : String(value))
    }
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;')
  }

  function announce(message) {
    const live = $('restore-point-live')
    if (live) live.textContent = message || ''
  }

  function basePath() {
    return (window.__APP_BASE_PATH__ || '').replace(/\/+$/, '')
  }

  function apiUrl(path) {
    if (typeof window.appUrl === 'function') return window.appUrl(path)
    return basePath() + (path.startsWith('/') ? path : '/' + path)
  }

  function errorMessage(payload, fallback) {
    if (typeof window.apiErrorMessage === 'function') {
      return window.apiErrorMessage(payload || {}, fallback)
    }
    return (
      (payload && (payload.detail || payload.message)) ||
      fallback
    )
  }

  function goLogin() {
    window.location.href = apiUrl('/login')
  }

  function formatBytes(bytes) {
    const n = Number(bytes)
    if (!isFinite(n) || n < 0) return '0 B'
    if (n < 1024) return Math.round(n) + ' B'
    const units = ['KB', 'MB', 'GB', 'TB']
    let value = n / 1024
    let idx = 0
    while (value >= 1024 && idx < units.length - 1) {
      value /= 1024
      idx += 1
    }
    return value.toFixed(value >= 100 ? 0 : value >= 10 ? 1 : 2) + ' ' + units[idx]
  }

  function formatNumber(value, format) {
    if (format === 'bytes') return formatBytes(value)
    const n = Number(value)
    if (!isFinite(n)) return String(value == null ? '—' : value)
    return Math.round(n).toLocaleString('zh-CN')
  }

  function animateNumber(el, target, format) {
    if (!el) return
    const finalText = formatNumber(target, format)
    if (reduceMotion() || !isFinite(Number(target))) {
      el.textContent = finalText
      return
    }
    const duration = 620
    const start = performance.now()
    function frame(now) {
      const progress = Math.min(1, (now - start) / duration)
      const eased = 1 - Math.pow(1 - progress, 3)
      const current = Number(target) * eased
      el.textContent = formatNumber(current, format)
      if (progress < 1) {
        window.requestAnimationFrame(frame)
      } else {
        el.textContent = finalText
      }
    }
    window.requestAnimationFrame(frame)
  }

  function setMetrics(container, summary, animate) {
    if (!container) return
    const data = summary && typeof summary === 'object' ? summary : {}
    container.querySelectorAll('[data-metric]').forEach((card, index) => {
      const key = card.dataset.metric
      const el = card.querySelector('[data-rp-number]')
      if (!el) return
      const value = data[key]
      const format = el.dataset.rpFormat || ''
      if (animate && !reduceMotion()) {
        window.setTimeout(() => animateNumber(el, value, format), index * 55)
      } else if (animate) {
        el.textContent = formatNumber(value, format)
      } else {
        el.textContent = formatNumber(value, format)
      }
    })
    container.setAttribute('aria-busy', 'false')
  }

  function setMetricSkeletons(container) {
    if (!container) return
    container.setAttribute('aria-busy', 'true')
    container.querySelectorAll('[data-metric]').forEach((card) => {
      const el = card.querySelector('[data-rp-number]')
      if (el) el.textContent = '—'
    })
  }

  function prefLabel(key, value) {
    if (key === 'app-theme') {
      if (value === 'dark') return '深色模式'
      if (value === 'light') return '浅色模式'
      return '跟随系统'
    }
    if (key === 'app-color') return '配色：' + (COLOR_LABELS[value] || value || '默认')
    if (key === 'app-sidebar') return value === 'collapsed' ? '侧栏折叠' : '侧栏展开'
    if (key === 'app-config-show-advanced') {
      return value === '1' ? '显示高级设置' : '隐藏高级设置'
    }
    if (key === 'app-dashboard-cards') return value ? '仪表盘自定义布局' : '仪表盘默认布局'
    return key
  }

  function collectBrowserPreferences() {
    const prefs = {}
    BROWSER_PREF_KEYS.forEach((key) => {
      try {
        const value = window.localStorage.getItem(key)
        if (value !== null) prefs[key] = String(value)
      } catch (e) {
        /* localStorage 不可用则忽略 */
      }
    })
    return prefs
  }

  function effectiveBrowserPrefs() {
    const prefs = collectBrowserPreferences()
    const out = []
    const theme = prefs['app-theme'] || ''
    out.push({ key: 'app-theme', value: theme })
    const color = prefs['app-color'] || 'sakura'
    out.push({ key: 'app-color', value: color })
    const sidebar = prefs['app-sidebar'] || ''
    out.push({ key: 'app-sidebar', value: sidebar })
    const advanced = prefs['app-config-show-advanced'] || ''
    out.push({ key: 'app-config-show-advanced', value: advanced })
    const cards = prefs['app-dashboard-cards'] || ''
    out.push({ key: 'app-dashboard-cards', value: cards })
    return out
  }

  function renderPrefChips(container, prefs, effective) {
    if (!container) return
    let items = []
    if (effective) {
      items = effective
    } else {
      const data = prefs && typeof prefs === 'object' ? prefs : {}
      items = BROWSER_PREF_KEYS.filter((key) =>
        Object.prototype.hasOwnProperty.call(data, key),
      ).map((key) => ({ key: key, value: data[key] }))
    }
    if (!items.length) {
      container.innerHTML =
        '<span class="rp-pref-chip rp-pref-chip--muted">未包含浏览器偏好，导入后保持目标默认</span>'
      return
    }
    container.innerHTML = items
      .map((item, index) => {
        const label =
          item.key === 'app-dashboard-cards' && !item.value
            ? '仪表盘默认布局'
            : prefLabel(item.key, item.value)
        return (
          '<span class="rp-pref-chip" style="--rp-i:' +
          index +
          '"><i class="bi bi-check2-circle" aria-hidden="true"></i>' +
          escapeText(label) +
          '</span>'
        )
      })
      .join('')
  }

  function applyBrowserPreferences(prefs) {
    const data = prefs && typeof prefs === 'object' ? prefs : {}
    const hasOwn = (key) => Object.prototype.hasOwnProperty.call(data, key)
    let oldTheme = ''
    let oldColor = 'sakura'
    try {
      oldTheme = window.localStorage.getItem('app-theme') || ''
      oldColor = window.localStorage.getItem('app-color') || 'sakura'
    } catch (e) {}
    const hasOwnColor = hasOwn('app-color')
    const nextTheme = hasOwn('app-theme') ? String(data['app-theme'] || '') : ''
    const nextColor = hasOwnColor ? String(data['app-color'] || 'sakura') : 'sakura'
    BROWSER_PREF_KEYS.forEach((key) => {
      try {
        if (hasOwn(key)) {
          window.localStorage.setItem(key, String(data[key]))
        } else {
          window.localStorage.removeItem(key)
        }
      } catch (e) {
        /* 隐私模式忽略 */
      }
    })
    const applyTheme = () => {
      if (!window.themeManager) return
      if (nextTheme === 'light' || nextTheme === 'dark') {
        window.themeManager.setTheme(nextTheme)
      } else if (typeof window.themeManager.followSystem === 'function') {
        window.themeManager.followSystem()
      }
      if (typeof window.themeManager.setColor === 'function') {
        window.themeManager.setColor(nextColor)
        if (!hasOwnColor) {
          try {
            window.localStorage.removeItem('app-color')
          } catch (e) {}
        }
      }
      try {
        const sidebar = window.localStorage.getItem('app-sidebar')
        if (sidebar === 'collapsed' || sidebar === 'expanded') {
          document.documentElement.setAttribute('data-sidebar', sidebar)
        }
      } catch (e) {}
    }
    const themeChanged = oldTheme !== nextTheme
    const colorChanged = oldColor !== nextColor
    if (
      reduceMotion() ||
      (!themeChanged && !colorChanged) ||
      typeof document.startViewTransition !== 'function'
    ) {
      applyTheme()
      return
    }
    try {
      const transition = document.startViewTransition(applyTheme)
      transition.ready
        .then(() => {
          const anim = document.documentElement.animate(
            {
              clipPath: [
                'circle(0px at 50% 45%)',
                'circle(150vmax at 50% 45%)',
              ],
            },
            {
              duration: 380,
              easing: 'cubic-bezier(0.4, 0, 0.2, 1)',
              fill: 'forwards',
              pseudoElement: '::view-transition-new(root)',
            },
          )
          anim.finished
            .then(() => anim.cancel())
            .catch(() => {})
        })
        .catch(() => {})
    } catch (e) {
      applyTheme()
    }
  }

  // ---------- 模态框与视图 ----------

  function ensureModal() {
    if (state.modal) return state.modal
    const el = $('restorePointModal')
    if (!el) return null
    state.modalEl = el
    try {
      state.modal = getModal('restorePointModal')
    } catch (e) {
      state.modal = null
    }
    bindStaticEvents()
    return state.modal
  }

  function setView(view) {
    state.view = view
    document.querySelectorAll('#restorePointModal [data-rp-view]').forEach((node) => {
      node.classList.toggle('is-active', node.dataset.rpView === view)
    })
    if (state.modalEl) {
      state.modalEl.setAttribute('data-rp-mode', view)
    }
    announce(
      view === 'export'
        ? '导出还原点'
        : view === 'import'
          ? '导入还原点'
          : view === 'preview'
            ? '还原点预览'
            : view === 'progress'
              ? '正在还原'
              : '还原完成',
    )
  }

  function setBusy(busy) {
    state.busy = !!busy
    if (state.modalEl) {
      state.modalEl.classList.toggle('is-busy', state.busy)
    }
    const closeBtn = $('rp-modal-close')
    if (closeBtn) closeBtn.disabled = state.busy
  }

  function pauseAutoSave() {
    if (
      window.ConfigPageUI &&
      typeof window.ConfigPageUI.pauseAutoSave === 'function'
    ) {
      window.ConfigPageUI.pauseAutoSave()
      state.autoSavePaused = true
    }
  }

  function resumeAutoSave() {
    if (
      state.autoSavePaused &&
      window.ConfigPageUI &&
      typeof window.ConfigPageUI.resumeAutoSave === 'function'
    ) {
      window.ConfigPageUI.resumeAutoSave()
    }
    state.autoSavePaused = false
  }

  function clearTimers() {
    state.restoreTimers.forEach((id) => window.clearTimeout(id))
    state.restoreTimers = []
    if (state.successTimer) {
      window.clearTimeout(state.successTimer)
      state.successTimer = 0
    }
    if (state.exportSuccessTimer) {
      window.clearTimeout(state.exportSuccessTimer)
      state.exportSuccessTimer = 0
    }
  }

  function bindStaticEvents() {
    if (state.eventsBound || !state.modalEl) return
    state.eventsBound = true
    const el = state.modalEl
    el.addEventListener('hide.bs.modal', (event) => {
      if (state.busy) {
        event.preventDefault()
        return
      }
      if (state.uploadXhr) {
        try {
          state.uploadXhr.abort()
        } catch (e) {}
        state.uploadXhr = null
      }
      discardPendingImport()
      clearTimers()
      resumeAutoSave()
    })
    el.addEventListener('hidden.bs.modal', () => {
      resetExportSuccess()
      setBusy(false)
    })

    $('rp-export-confirm')?.addEventListener('click', () => confirmExport())
    $('rp-export-retry')?.addEventListener('click', () => loadExportSummary())
    $('rp-preview-cancel')?.addEventListener('click', () => {
      discardPendingImport()
      showImportUpload()
    })
    $('rp-preview-retry')?.addEventListener('click', () => {
      discardPendingImport()
      showImportUpload()
    })
    $('rp-import-retry')?.addEventListener('click', () => showImportUpload())
    $('rp-import-confirm')?.addEventListener('click', () => confirmImport())
    $('rp-success-continue')?.addEventListener('click', () => runSuccessNext())

    const dropzone = $('rp-dropzone')
    const fileInput = $('rp-file-input')
    if (dropzone && fileInput) {
      dropzone.addEventListener('click', () => fileInput.click())
      dropzone.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          fileInput.click()
        }
      })
      ;['dragenter', 'dragover'].forEach((name) => {
        dropzone.addEventListener(name, (event) => {
          event.preventDefault()
          event.stopPropagation()
          dropzone.classList.add('is-dragover')
        })
      })
      ;['dragleave', 'drop'].forEach((name) => {
        dropzone.addEventListener(name, (event) => {
          event.preventDefault()
          event.stopPropagation()
          dropzone.classList.remove('is-dragover')
        })
      })
      dropzone.addEventListener('drop', (event) => {
        const files = event.dataTransfer && event.dataTransfer.files
        if (files && files.length) handleFile(files[0])
      })
      fileInput.addEventListener('change', () => {
        if (fileInput.files && fileInput.files.length) {
          handleFile(fileInput.files[0])
        }
        fileInput.value = ''
      })
    }
  }

  // ---------- 导出 ----------

  function resetExportSuccess() {
    const view = $('rp-export-view')
    if (view) view.classList.remove('is-success')
    const success = $('rp-export-success')
    if (success) success.classList.add('d-none')
  }

  async function openExportModal() {
    const modal = ensureModal()
    if (!modal) return
    clearTimers()
    resetExportSuccess()
    setBusy(false)
    setView('export')
    renderPrefChips($('rp-export-prefs'), null, effectiveBrowserPrefs())
    const badge = $('rp-export-state-badge')
    if (badge) badge.textContent = '准备中'
    const confirmBtn = $('rp-export-confirm')
    if (confirmBtn) confirmBtn.disabled = true
    hideError('rp-export-error')
    modal.show()
    // 先落盘待自动保存修改，避免导出的概览与配置不一致
    if (
      window.ConfigPageUI &&
      typeof window.ConfigPageUI.flushAutoSave === 'function'
    ) {
      try {
        const saved = await window.ConfigPageUI.flushAutoSave()
        if (!saved) {
          showError('rp-export-error', '当前修改尚未保存成功，请先处理保存提示后再导出')
          if (badge) badge.textContent = '待保存'
          return
        }
      } catch (e) {
        console.error('导出前自动保存失败:', e)
      }
    }
    await loadExportSummary()
  }

  async function loadExportSummary() {
    hideError('rp-export-error')
    const badge = $('rp-export-state-badge')
    const confirmBtn = $('rp-export-confirm')
    if (confirmBtn) confirmBtn.disabled = true
    if (badge) badge.textContent = '读取中'
    setMetricSkeletons($('rp-export-metrics'))
    try {
      const data = await apiFetch('/api/config/restore-point/summary')
      if (data.status !== 'success' || !data.data) {
        throw new Error(data.message || '读取概览失败')
      }
      state.exportSummary = data.data.summary || {}
      setMetrics($('rp-export-metrics'), state.exportSummary, true)
      const envNames = state.exportSummary.env_override_names || []
      const envEl = $('rp-env-warning')
      if (envEl) {
        if (envNames.length) {
          envEl.textContent =
            '当前部署存在环境变量覆盖：' +
            envNames.join('、') +
            '。导入还原点后环境变量仍会优先生效。'
          envEl.classList.remove('d-none')
        } else {
          envEl.classList.add('d-none')
        }
      }
      if (badge) badge.textContent = '可以导出'
      if (confirmBtn) confirmBtn.disabled = false
    } catch (error) {
      console.error('加载还原点概览失败:', error)
      if (badge) badge.textContent = '不可用'
      showError(
        'rp-export-error',
        (error && error.message) || '加载导出概览失败，请稍后重试',
      )
    }
  }

  function filenameFromHeaders(headers) {
    const direct = headers.get('x-restore-point-filename')
    if (direct) return direct
    const disposition = headers.get('content-disposition') || ''
    const utf8Match = disposition.match(/filename\*=UTF-8''([^;]+)/i)
    if (utf8Match) {
      try {
        return decodeURIComponent(utf8Match[1])
      } catch (e) {}
    }
    const match = disposition.match(/filename="?([^";]+)"?/i)
    return match ? match[1] : 'bangumi-syncer-restore-point.zip'
  }

  function triggerDownload(blob, filename) {
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    a.rel = 'noopener'
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 4000)
  }

  function setExportBusy(busy) {
    const btn = $('rp-export-confirm')
    if (btn) {
      btn.classList.toggle('is-loading', busy)
      btn.disabled = busy
    }
    const view = $('rp-export-view')
    if (view) view.classList.toggle('is-packaging', busy)
  }

  async function confirmExport() {
    if (state.busy) return
    hideError('rp-export-error')
    setBusy(true)
    setExportBusy(true)
    const badge = $('rp-export-state-badge')
    if (badge) badge.textContent = '正在封装'
    announce('正在封装还原点')
    try {
      const response = await fetch(apiUrl('/api/config/restore-point/export'), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          browser_preferences: collectBrowserPreferences(),
        }),
      })
      if (response.status === 401) {
        window.location.href =
          apiUrl('/login?next=' + encodeURIComponent(window.location.pathname))
        return
      }
      if (!response.ok) {
        let payload = null
        try {
          payload = await response.json()
        } catch (e) {}
        throw new Error(errorMessage(payload, '导出还原点失败'))
      }
      const blob = await response.blob()
      const filename = filenameFromHeaders(response.headers)
      triggerDownload(blob, filename)

      const view = $('rp-export-view')
      if (view) view.classList.add('is-success')
      const success = $('rp-export-success')
      if (success) success.classList.remove('d-none')
      const fileEl = $('rp-export-success-file')
      if (fileEl) {
        fileEl.textContent = filename + ' · ' + formatBytes(blob.size)
      }
      const badge = $('rp-export-state-badge')
      if (badge) badge.textContent = '已导出'
      announce('还原点已生成并开始下载')
    } catch (error) {
      console.error('导出还原点失败:', error)
      const badge = $('rp-export-state-badge')
      if (badge) badge.textContent = '导出失败'
      showError(
        'rp-export-error',
        (error && error.message) || '导出还原点失败，请稍后重试',
      )
      announce('导出还原点失败')
    } finally {
      setExportBusy(false)
      setBusy(false)
    }
  }

  // ---------- 导入 ----------

  function resetImportState() {
    state.importId = null
    state.importPrefs = {}
    state.importFileName = ''
    state.successNext = null
    clearTimers()
    ;['rp-import-error', 'rp-preview-error'].forEach(hideError)
    const warnings = $('rp-preview-warnings')
    if (warnings) {
      warnings.classList.add('d-none')
      warnings.innerHTML = ''
    }
    const successWarnings = $('rp-success-warnings')
    if (successWarnings) {
      successWarnings.classList.add('d-none')
      successWarnings.innerHTML = ''
    }
    const restart = $('rp-success-restart')
    if (restart) {
      restart.classList.add('d-none')
      restart.innerHTML = ''
    }
    const progress = $('rp-upload-progress')
    if (progress) progress.classList.add('d-none')
    const selected = $('rp-selected-file')
    if (selected) selected.classList.add('d-none')
    const dropzone = $('rp-dropzone')
    if (dropzone) dropzone.classList.remove('is-dragover', 'is-uploading')
    const confirmBtn = $('rp-import-confirm')
    if (confirmBtn) {
      confirmBtn.classList.remove('is-loading')
      confirmBtn.disabled = false
    }
    const previewFooter = $('rp-preview-footer')
    if (previewFooter) previewFooter.classList.remove('d-none')
  }

  function showImportUpload() {
    resetImportState()
    resumeAutoSave()
    setView('import')
    setBusy(false)
    announce('请选择还原点文件')
  }

  function openImportModal() {
    const modal = ensureModal()
    if (!modal) return
    showImportUpload()
    modal.show()
  }

  function showError(id, message) {
    const box = $(id)
    if (!box) return
    const text = box.querySelector('[data-rp-error-text]')
    if (text) text.textContent = message || '操作失败'
    box.classList.remove('d-none')
  }

  function hideError(id) {
    const box = $(id)
    if (box) box.classList.add('d-none')
  }

  function setUploadProgress(percent, stage, sub) {
    const box = $('rp-upload-progress')
    const bar = $('rp-upload-bar')
    const pct = $('rp-upload-percent')
    const stageEl = $('rp-upload-stage')
    const subEl = $('rp-upload-sub')
    if (box) box.classList.remove('d-none')
    if (bar) bar.style.width = Math.max(0, Math.min(100, percent)) + '%'
    if (pct) pct.textContent = Math.round(Math.max(0, Math.min(100, percent))) + '%'
    if (stage && stageEl) stageEl.textContent = stage
    if (sub && subEl) subEl.textContent = sub
  }

  function handleFile(file) {
    if (!file || state.busy) return
    if (!/\.zip$/i.test(file.name || '')) {
      showError('rp-import-error', '请选择由 Bangumi-Syncer 导出的 .zip 还原点文件')
      return
    }
    state.importFileName = file.name
    hideError('rp-import-error')
    const selected = $('rp-selected-file')
    const nameEl = $('rp-selected-file-name')
    const sizeEl = $('rp-selected-file-size')
    if (selected) selected.classList.remove('d-none')
    if (nameEl) nameEl.textContent = file.name
    if (sizeEl) sizeEl.textContent = formatBytes(file.size)
    const dropzone = $('rp-dropzone')
    if (dropzone) dropzone.classList.add('is-uploading')
    inspectFile(file)
  }

  function inspectFile(file) {
    setBusy(true)
    setUploadProgress(0, '正在上传还原点', '上传完成后将自动校验文件完整性')
    const xhr = new XMLHttpRequest()
    state.uploadXhr = xhr
    xhr.open('POST', apiUrl('/api/config/restore-point/inspect'), true)
    xhr.withCredentials = true
    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable) return
      const percent = (event.loaded / event.total) * 85
      setUploadProgress(percent, '正在上传还原点', '上传完成后将自动校验文件完整性')
    }
    xhr.upload.onload = () => {
      setUploadProgress(
        94,
        '正在校验并解析还原点',
        '校验压缩包完整性、配置格式与数据库一致性',
      )
      const box = $('rp-upload-progress')
      if (box) box.classList.add('is-indeterminate')
      announce('正在校验并解析还原点')
    }
    xhr.onerror = () => {
      state.uploadXhr = null
      const box = $('rp-upload-progress')
      if (box) {
        box.classList.remove('is-indeterminate')
        box.classList.add('d-none')
      }
      setBusy(false)
      showError('rp-import-error', '上传失败，请检查网络后重试')
      announce('上传还原点失败')
    }
    xhr.onload = () => {
      state.uploadXhr = null
      const box = $('rp-upload-progress')
      if (box) box.classList.remove('is-indeterminate')
      let payload = null
      try {
        payload = JSON.parse(xhr.responseText || '{}')
      } catch (e) {}
      if (xhr.status === 401) {
        window.location.href =
          apiUrl('/login?next=' + encodeURIComponent(window.location.pathname))
        return
      }
      if (xhr.status >= 200 && xhr.status < 300 && payload && payload.status === 'success') {
        setUploadProgress(100, '校验完成', '还原点已通过完整性校验')
        handleInspectSuccess(payload.data || {})
        return
      }
      setBusy(false)
      if (box) box.classList.add('d-none')
      const detail = errorMessage(
        payload,
        '还原点校验失败，请确认文件完整且由本程序导出',
      )
      showError('rp-import-error', detail)
      announce('还原点校验失败')
    }
    const form = new FormData()
    form.append('file', file)
    xhr.send(form)
  }

  function handleInspectSuccess(data) {
    state.importId = data.import_id || null
    state.importPrefs =
      data.browser_preferences && typeof data.browser_preferences === 'object'
        ? data.browser_preferences
        : {}
    setBusy(false)
    populatePreview(data)
    setView('preview')
    announce('还原点校验通过，请确认是否覆盖并还原')
    const confirmBtn = $('rp-import-confirm')
    if (confirmBtn) confirmBtn.focus({ preventScroll: true })
  }

  function populatePreview(data) {
    const source = data.source || {}
    const meta = $('rp-preview-meta')
    if (meta) {
      const parts = []
      if (source.app_version) parts.push('来源版本 ' + source.app_version)
      if (source.created_at) {
        const raw = String(source.created_at).trim()
        const m = raw.match(
          /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?$/,
        )
        if (m) {
          const offset = m[3] || ''
          let tzLabel = ''
          if (offset === '+08:00' || offset === '+0800') {
            tzLabel = '北京时间'
          } else if (offset === 'Z') {
            tzLabel = 'UTC'
          } else if (offset) {
            const normalized = offset.replace(/^([+-]\d{2}):?(\d{2})$/, '$1:$2')
            tzLabel = 'UTC' + normalized
          }
          parts.push(
            '导出于 ' + m[1] + ' ' + m[2] + (tzLabel ? ' ' + tzLabel : ''),
          )
        } else {
          parts.push('导出于 ' + raw)
        }
      }
      meta.textContent = parts.length ? parts.join(' · ') : '还原点内容预览'
    }
    setMetrics($('rp-preview-metrics'), data.summary || {}, true)
    renderPrefChips($('rp-preview-prefs'), state.importPrefs, false)
    const warnings = []
    ;(data.warnings || []).forEach((item) => {
      if (item) warnings.push(String(item))
    })
    const mcpKeys = (data.summary && data.summary.mcp_keys) || []
    if (mcpKeys.length) {
      warnings.push('还原点包含 MCP 密钥文件，导入后将覆盖当前 MCP 签名密钥')
    }
    const warningBox = $('rp-preview-warnings')
    if (warningBox) {
      if (warnings.length) {
        warningBox.innerHTML = warnings
          .map(
            (text) =>
              '<div class="rp-warning-item"><i class="bi bi-info-circle" aria-hidden="true"></i><span>' +
              escapeText(text) +
              '</span></div>',
          )
          .join('')
        warningBox.classList.remove('d-none')
      } else {
        warningBox.classList.add('d-none')
        warningBox.innerHTML = ''
      }
    }
  }

  function discardPendingImport() {
    const id = state.importId
    state.importId = null
    if (!id) return
    try {
      fetch(apiUrl('/api/config/restore-point/inspect/' + encodeURIComponent(id)), {
        method: 'DELETE',
        credentials: 'same-origin',
        keepalive: true,
      }).catch(() => {})
    } catch (e) {}
  }

  function stepElements() {
    return Array.from(document.querySelectorAll('#rp-restore-steps .rp-step'))
  }

  function setStepState(index, stateName) {
    const steps = stepElements()
    steps.forEach((step) => {
      const stepIndex = Number(step.dataset.step)
      step.classList.toggle('is-active', stateName === 'active' && stepIndex === index)
      step.classList.toggle('is-done', stepIndex < index || (stateName === 'done' && stepIndex <= index))
    })
  }

  function startRestoreTimeline() {
    clearTimers()
    const steps = stepElements()
    steps.forEach((step) => step.classList.remove('is-active', 'is-done'))
    if (!steps.length) return
    if (reduceMotion()) {
      steps.forEach((step) => step.classList.add('is-active'))
      return
    }
    const delays = [0, 650, 1450, 2300]
    delays.forEach((delay, index) => {
      const id = window.setTimeout(() => {
        setStepState(index, 'active')
      }, delay)
      state.restoreTimers.push(id)
    })
  }

  function finishRestoreTimeline() {
    clearTimers()
    stepElements().forEach((step) => {
      step.classList.remove('is-active')
      step.classList.add('is-done')
    })
  }

  async function confirmImport() {
    if (state.busy || !state.importId) return
    hideError('rp-preview-error')
    pauseAutoSave()
    setBusy(true)
    setView('progress')
    startRestoreTimeline()
    announce('正在整体还原，请勿关闭页面')
    const id = state.importId
    try {
      const response = await fetch(
        apiUrl('/api/config/restore-point/import/' + encodeURIComponent(id)),
        {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: '{}',
        },
      )
      if (response.status === 401) {
        window.location.href =
          apiUrl('/login?next=' + encodeURIComponent(window.location.pathname))
        return
      }
      let payload = null
      try {
        payload = await response.json()
      } catch (e) {}
      if (!response.ok || !payload || payload.status !== 'success') {
        throw new Error(
          errorMessage(payload, '导入还原点失败，已尝试回滚'),
        )
      }
      state.importId = null
      const data = payload.data || {}
      finishRestoreTimeline()
      const prefs = data.browser_preferences || state.importPrefs || {}
      state.importPrefs = {}
      const finish = () => {
        applyBrowserPreferences(prefs)
        showImportSuccess(data)
      }
      if (reduceMotion()) finish()
      else {
        const timer = window.setTimeout(finish, 420)
        state.restoreTimers.push(timer)
      }
    } catch (error) {
      console.error('导入还原点失败:', error)
      clearTimers()
      state.importId = null
      setBusy(false)
      resumeAutoSave()
      const previewFooter = $('rp-preview-footer')
      if (previewFooter) previewFooter.classList.add('d-none')
      setView('preview')
      showError(
        'rp-preview-error',
        (error && error.message) || '导入还原点失败，已回滚到导入前状态',
      )
      announce('导入还原点失败')
      setBusy(false)
    }
  }

  function showImportSuccess(data) {
    setBusy(false)
    setView('success')
    const needRelogin = !!data.need_relogin
    const successText = $('rp-success-text')
    if (successText) {
      successText.textContent = needRelogin
        ? '配置、数据与浏览器偏好已整体还原。登录凭据已随还原点更新，请使用还原点中的账号密码重新登录。'
        : '配置、数据与浏览器偏好已整体还原，正在重新加载配置页。'
    }
    const warnings = $('rp-success-warnings')
    const warningsList = (data.warnings || []).filter(Boolean)
    if (warnings && warningsList.length) {
      warnings.innerHTML = warningsList
        .map(
          (text) =>
            '<div class="rp-warning-item"><i class="bi bi-info-circle" aria-hidden="true"></i><span>' +
            escapeText(text) +
            '</span></div>',
        )
        .join('')
      warnings.classList.remove('d-none')
    }
    const restart = $('rp-success-restart')
    const restartFields = (data.restart_required_fields || []).filter(Boolean)
    if (restart && restartFields.length) {
      restart.innerHTML =
        '<div class="rp-restart-list__title"><i class="bi bi-arrow-repeat me-1" aria-hidden="true"></i>以下配置修改后需重启服务才完全生效</div>' +
        '<div class="rp-restart-list__items">' +
        restartFields
          .map((field) => '<span class="rp-restart-chip">' + escapeText(field) + '</span>')
          .join('') +
        '</div>'
      restart.classList.remove('d-none')
    }
    const btn = $('rp-success-continue')
    if (btn) {
      const label = btn.querySelector('.rp-btn-label')
      if (label) label.textContent = needRelogin ? '重新登录' : '重新加载配置页'
      btn.classList.remove('is-loading')
    }
    state.successNext = needRelogin
      ? () => goLogin()
      : () => window.location.reload()
    announce('还原完成')
    const delay = reduceMotion() ? 3200 : 2600
    state.successTimer = window.setTimeout(() => runSuccessNext(), delay)
  }

  function runSuccessNext() {
    if (state.successTimer) {
      window.clearTimeout(state.successTimer)
      state.successTimer = 0
    }
    const next = state.successNext
    state.successNext = null
    if (!next) return
    const btn = $('rp-success-continue')
    if (btn) btn.classList.add('is-loading')
    next()
  }

  // ---------- 公开入口 ----------

  function showExportRestorePointModal() {
    openExportModal()
  }

  function showImportRestorePointModal() {
    openImportModal()
  }

  function currentConfigSchema() {
    try {
      if (typeof CONFIG_SCHEMA !== 'undefined' && CONFIG_SCHEMA) return CONFIG_SCHEMA
    } catch (e) {}
    return window.CONFIG_SCHEMA || {}
  }

  function markRestartRequiredFields() {
    const schema = currentConfigSchema()
    const fields = schema.restart_required_fields || []
    fields.forEach((path) => {
      const input = document.querySelector('#config-form [name="' + path + '"]')
      if (!input) return
      const wrapper =
        input.closest('.col-12, .col-md-6, .col-md-3, .col-md-4, .col-md-8, .col-md-9, .col-xl-3, .col-xl-9') ||
        input.parentElement
      if (!wrapper || wrapper.querySelector('.rp-restart-badge')) return
      const badge = document.createElement('span')
      badge.className = 'rp-restart-badge'
      badge.textContent = '需重启'
      badge.title = '修改后需要重启服务才能完全生效'
      const label = wrapper.querySelector('label, .form-label')
      if (label && label !== wrapper) {
        label.appendChild(document.createTextNode(' '))
        label.appendChild(badge)
      } else {
        wrapper.appendChild(badge)
      }
    })
  }

  window.showExportRestorePointModal = showExportRestorePointModal
  window.showImportRestorePointModal = showImportRestorePointModal
  window.markRestartRequiredFields = markRestartRequiredFields

  document.addEventListener('DOMContentLoaded', () => {
    ensureModal()
    markRestartRequiredFields()
  })
})()
