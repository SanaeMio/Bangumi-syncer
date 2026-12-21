// 仪表盘页：热力图 / 调度器状态卡 / 时间线封面 / 收件箱初始化
  // 全局图表实例
  let dailyChartInstance = null

  // 海报缓存（命名空间随 Bangumi API / 图片反代配置变化而失效）
  const posterCache = {}
  let posterTrackTotal = 0
  const posterPending = new Set()
  const posterFailed = new Set()

  function posterStorageKey(subjectId) {
    const ns =
      typeof window.__DASHBOARD_DATA__.poster_cache_ns === 'string'
        ? window.__DASHBOARD_DATA__.poster_cache_ns
        : ''
    return 'poster_' + ns + '_' + subjectId
  }

  function pruneStalePosterCache() {
    const ns =
      typeof window.__DASHBOARD_DATA__.poster_cache_ns === 'string'
        ? window.__DASHBOARD_DATA__.poster_cache_ns
        : ''
    if (!ns) return
    const currentPrefix = 'poster_' + ns + '_'
    try {
      for (let i = localStorage.length - 1; i >= 0; i--) {
        const key = localStorage.key(i)
        if (!key || !key.startsWith('poster_')) continue
        if (!key.startsWith(currentPrefix)) {
          localStorage.removeItem(key)
        }
      }
    } catch (e) {}
  }

  // 缓存数据用于 resize 重绘
  let cachedHeatmapData = null
  let cachedDailyStats = null
  let cachedLlmDaily = null
  let llmTokensChartInstance = null
  let llmQualityChartInstance = null

  // 图表上次渲染的签名：相同的输入不重复 update，只有画布更换/卸载才 destroy
  let dailyChartKey = ''
  let llmTokensChartKey = ''
  let llmQualityChartKey = ''

  // 时间线保留条数（与后端实时推送的 DASHBOARD_RECENT_LIMIT 对应）
  const DASHBOARD_TIMELINE_LIMIT = 6
  // 首屏静态加载是否已落地：落地前忽略 SSE 首帧，避免两路同时渲染
  let dashboardLoaded = false

  // 一次性读取（首屏/兜底）的请求序号：新快照落地后，旧响应直接丢弃
  let dashboardDataSeq = 0
  let dashboardFallbackInFlight = false

  // LLM 用量按需拉取：卡片可见才请求，成功后不再无条件重拉
  let llmStatsRequested = false
  let llmStatsInFlight = false
  let llmStatsSeq = 0
  let llmDetail = null

  // 视图更新调度：数据 / 尺寸 / 主题变化都先登记，每帧最多提交一次
  let viewRaf = 0
  let viewStatsDirty = false
  let viewChartsDirty = false
  let viewResizeDirty = false
  let viewThemeDirty = false

  function scheduleViewCommit() {
    if (document.hidden) return
    if (viewRaf) return
    viewRaf = requestAnimationFrame(commitViewUpdate)
  }

  function commitViewUpdate() {
    viewRaf = 0
    if (document.hidden) return
    commitHeatmapRender()
    if (viewStatsDirty) {
      viewStatsDirty = false
      if (cachedDailyStats) drawDailyChart(cachedDailyStats)
    }
    if (viewChartsDirty) {
      viewChartsDirty = false
      if (cachedLlmDaily) drawLlmTrendCharts(cachedLlmDaily)
    }
    if (viewResizeDirty) {
      viewResizeDirty = false
      resizeDashboardCharts()
    }
    if (viewThemeDirty) {
      viewThemeDirty = false
      updateHeatmapLegend()
    }
  }

  // 主题切换：不重建热力图（只更新图例），图表走 update('none') 而不是从零重播
  function refreshDashboardTheme() {
    viewThemeDirty = true
    if (cachedDailyStats) viewStatsDirty = true
    if (cachedLlmDaily) viewChartsDirty = true
    scheduleViewCommit()
  }

  // 尺寸变化：热力图按新宽度重排，图表只交给 Chart.resize()
  function refreshDashboardLayout() {
    if (cachedHeatmapData) renderHeatmap(cachedHeatmapData, false)
    viewResizeDirty = true
    scheduleViewCommit()
  }

  document.addEventListener('DOMContentLoaded', function () {
    pruneStalePosterCache()
    loadDashboardData().finally(function () {
      dashboardLoaded = true
      connectDashboardStream()
      // 首屏加载期间如果已经通过恢复后的流收到首包，此时再应用
      if (pendingStreamPayload && !document.hidden) {
        const pending = pendingStreamPayload
        pendingStreamPayload = null
        ++dashboardDataSeq
        applyDashboardPayload(pending)
      }
      // 首屏不无条件拉 LLM：等 layout 恢复后按卡片可见性决定
      window.setTimeout(function () {
        loadLlmStats()
      }, 0)
    })
    // 调度器状态卡（独立于仪表板数据，可并行加载；卡片隐藏时不发请求）
    initSchedulerStatus()

    // 主题变更：合并到下一帧统一提交，图表不从零重播
    if (window.themeManager) {
      themeManager.onChange(refreshDashboardTheme)
    }

    // 页面隐藏时暂停实时流与渲染；恢复时只开一条流，首包补齐
    document.addEventListener('visibilitychange', handleVisibilityChange)

    // 热力图 tooltip：事件委托（只绑定 2 个监听器）
    var hmContainer = document.getElementById('heatmap-container')
    var hmTip = null
    function getHmTip() {
      if (!hmTip) {
        hmTip = document.createElement('div')
        hmTip.id = 'hm-tip'
        hmTip.style.cssText =
          'position:fixed;z-index:9999;pointer-events:none;opacity:1;display:none'
        hmTip.className = 'app-tooltip'
        hmTip.innerHTML = '<div class="tooltip-inner"></div>'
        document.body.appendChild(hmTip)
      }
      return hmTip
    }
    hmContainer.addEventListener('mouseover', function (e) {
      var cell = e.target.closest('.heatmap-cell')
      if (!cell) return
      var tipText = cell.getAttribute('data-tip')
      if (!tipText) return
      var el = getHmTip()
      el.querySelector('.tooltip-inner').textContent = tipText
      el.style.display = 'block'
      var rect = cell.getBoundingClientRect()
      el.style.left = rect.left + rect.width / 2 + 'px'
      el.style.top = rect.top - 8 + 'px'
      el.style.transform = 'translate(-50%, -100%)'
    })
    hmContainer.addEventListener('mouseout', function (e) {
      if (!e.relatedTarget || !hmContainer.contains(e.relatedTarget)) {
        if (hmTip) hmTip.style.display = 'none'
      }
    })

    // 窗口 resize：防抖后按新尺寸重排热力图、图表走 resize()
    var resizeTimer
    window.addEventListener('resize', function () {
      clearTimeout(resizeTimer)
      resizeTimer = setTimeout(refreshDashboardLayout, 200)
    })

    // 卡片拖动 / 拉伸后容器尺寸变化，画布需要按新尺寸重排
    var layoutTimer
    document.addEventListener('dashboard:layout-changed', function () {
      clearTimeout(layoutTimer)
      layoutTimer = setTimeout(function () {
        refreshDashboardLayout()
        loadLlmStats()
      }, 120)
    })
  })

  // ========== 记录详情 ==========

  function getStatusColor(status) {
    switch (status) {
      case 'success':
        return 'success'
      case 'error':
        return 'danger'
      case 'ignored':
        return 'warning'
      case 'retried':
        return 'success'
      default:
        return 'secondary'
    }
  }

  function getStatusText(status) {
    switch (status) {
      case 'success':
        return '成功'
      case 'error':
        return '失败'
      case 'ignored':
        return '已忽略'
      case 'retried':
        return '已重试'
      default:
        return status
    }
  }

  // getSourceColor 已在 app.js 全局定义（window.getSourceColor），此处不再重复

  // 卡片内容（记录条数、热力图行数等）变化后通知布局层重新贴合高度
  function notifyContentChanged() {
    document.dispatchEvent(new CustomEvent('dashboard:content-changed'))
  }

  async function loadDashboardData() {
    const statsRequest = apiFetch('/api/stats')
      .then(function (statsData) {
        if (statsData.status === 'success') {
          const stats = statsData.data
          animateStatNumber(
            document.getElementById('total-syncs'),
            stats.total_syncs
          )
          animateStatNumber(
            document.getElementById('success-rate'),
            stats.success_rate + '%'
          )
          animateStatNumber(
            document.getElementById('today-syncs'),
            stats.today_syncs
          )
          animateStatNumber(
            document.getElementById('error-syncs'),
            stats.error_syncs
          )
          cachedDailyStats = stats.daily_stats
          viewStatsDirty = true
          scheduleViewCommit()
        }
      })
      .catch(function (error) {
        console.error('加载统计数据失败:', error)
        showAlert('加载数据失败', 'danger')
      })

    const recordsRequest = apiFetch('/api/records?limit=6&skip_count=true')
      .then(function (recordsData) {
        if (recordsData.status === 'success') {
          renderTimeline(recordsData.data.records)
        }
      })
      .catch(function (error) {
        console.error('加载同步记录失败:', error)
        showAlert('加载数据失败', 'danger')
      })

    const heatmapRequest = apiFetch('/api/stats/heatmap')
      .then(function (heatmapData) {
        if (heatmapData.status === 'success') {
          cachedHeatmapData = heatmapData.data
          renderHeatmap(cachedHeatmapData, true)
        }
      })
      .catch(function (error) {
        console.error('加载热力图失败:', error)
        showAlert('加载数据失败', 'danger')
      })

    // LLM 详情 tooltip
    ;(function () {
      var trigger = document.getElementById('llm-detail-trigger')
      var tooltip = document.getElementById('llm-detail-tooltip')
      var inner = document.getElementById('llm-detail-tooltip-inner')
      var hideTimer = null

      // LLM 卡片未启用时这三个节点都不存在，直接跳过事件绑定
      if (!trigger || !tooltip || !inner) return

      function buildDetailHTML(d) {
        var h = ''
        if (d.by_model && d.by_model.length) {
          h += '<div class="fw-bold mb-1">按模型</div>'
          h +=
            '<table class="w-100 small mb-2"><tr class="text-muted"><td>模型</td><td class="text-end">调用</td><td class="text-end">Token</td><td class="text-end">延迟</td></tr>'
          d.by_model.forEach(function (m) {
            h +=
              '<tr><td>' +
              escapeHtml(m.model) +
              '</td><td class="text-end">' +
              m.calls +
              '</td><td class="text-end">' +
              formatNumber(m.total_tokens) +
              '</td><td class="text-end">' +
              m.avg_latency_ms +
              'ms</td></tr>'
          })
          h += '</table>'
        }
        if (d.by_job && d.by_job.length) {
          h += '<div class="fw-bold mb-1">按任务</div>'
          h +=
            '<table class="w-100 small mb-2"><tr class="text-muted"><td>任务</td><td class="text-end">调用</td><td class="text-end">Token</td><td class="text-end">延迟</td></tr>'
          d.by_job.forEach(function (j) {
            h +=
              '<tr><td>' +
              escapeHtml(j.job_name) +
              '</td><td class="text-end">' +
              j.calls +
              '</td><td class="text-end">' +
              formatNumber(j.total_tokens) +
              '</td><td class="text-end">' +
              j.avg_latency_ms +
              'ms</td></tr>'
          })
          h += '</table>'
        }
        if (d.daily && d.daily.length) {
          h += '<div class="fw-bold mb-1">最近 ' + d.daily.length + ' 天</div>'
          h +=
            '<table class="w-100 small"><tr class="text-muted"><td>日期</td><td class="text-end">调用</td><td class="text-end">Token</td></tr>'
          d.daily.forEach(function (day) {
            h +=
              '<tr><td>' +
              day.date +
              '</td><td class="text-end">' +
              day.calls +
              '</td><td class="text-end">' +
              formatNumber(day.total_tokens) +
              '</td></tr>'
          })
          h += '</table>'
        }
        return h
      }

      trigger.addEventListener('mouseenter', function () {
        if (!llmDetail) return
        clearTimeout(hideTimer)
        inner.innerHTML = buildDetailHTML(llmDetail)
        tooltip.style.display = 'block'
        var rect = trigger.getBoundingClientRect()
        var left = rect.right + 8
        var top = rect.top
        if (left + 480 > window.innerWidth) left = rect.left - 488
        if (top + tooltip.offsetHeight > window.innerHeight)
          top = window.innerHeight - tooltip.offsetHeight - 8
        tooltip.style.left = left + 'px'
        tooltip.style.top = top + 'px'
      })

      trigger.addEventListener('mouseleave', function () {
        hideTimer = setTimeout(function () {
          tooltip.style.display = 'none'
        }, 200)
      })

      tooltip.addEventListener('mouseenter', function () {
        clearTimeout(hideTimer)
      })
      tooltip.addEventListener('mouseleave', function () {
        tooltip.style.display = 'none'
      })
    })()

    // 四个请求并行，等全部落地再启动实时流，避免首屏与推送两路同时渲染
    await Promise.all([statsRequest, recordsRequest, heatmapRequest])
    notifyContentChanged()
  }

  // LLM 用量只在卡片可见时按需拉取：首屏延迟到布局恢复后，避免无卡页面空请求；
  // 成功后不再无条件重拉，只有兜底刷新或打开卡片时才 force。
  function llmCardsVisible() {
    var cards = document.querySelectorAll('[data-dashboard-card^="llm-"]')
    for (var i = 0; i < cards.length; i++) {
      if (!cards[i].classList.contains('d-none')) return true
    }
    return false
  }

  function loadLlmStats(force) {
    if (!llmCardsVisible()) return
    if (!force && (llmStatsRequested || llmStatsInFlight)) return

    const seq = ++llmStatsSeq
    llmStatsInFlight = true
    apiFetch('/api/llm/stats?scope=detailed')
      .then(function (d) {
        if (seq !== llmStatsSeq) return
        llmStatsRequested = true
        if (d.total_calls > 0 || d.error_count > 0) {
          setStatValue('llm-total-calls', d.total_calls || 0)
          setStatValue('llm-total-tokens', formatNumber(d.total_tokens || 0))
          setStatValue('llm-avg-latency', (d.avg_latency_ms || 0) + 'ms')
          setStatValue('llm-error-count', d.error_count || 0)
          // 有数据时显示详情图标
          if (
            (d.by_model && d.by_model.length) ||
            (d.by_job && d.by_job.length) ||
            (d.daily && d.daily.length)
          ) {
            llmDetail = d
            var detailTrigger = document.getElementById('llm-detail-trigger')
            if (detailTrigger) detailTrigger.style.display = ''
          }
          if (d.daily && d.daily.length) {
            cachedLlmDaily = d.daily
            viewChartsDirty = true
            scheduleViewCommit()
          }
        }
      })
      .catch(function (e) {
        /* Silent - LLM not configured or not used */
      })
      .finally(function () {
        if (seq === llmStatsSeq) llmStatsInFlight = false
      })
  }

  // ========== 调度器状态卡 ==========

  // 调度器状态卡默认隐藏（首页自由网格），隐藏时不发请求
  let schedulerLoaded = false
  let schedulerLoading = false

  function schedulerCardVisible() {
    const el = document.querySelector('[data-dashboard-card="scheduler-status"]')
    return !el || !el.classList.contains('d-none')
  }

  /**
   * 卡片可见且还没加载过时才拉取，用户打开卡片后由事件补触发。
   */
  function maybeLoadSchedulerStatus() {
    if (schedulerLoaded || schedulerLoading) return
    if (!schedulerCardVisible()) return
    schedulerLoading = true
    loadSchedulerStatus().finally(function () {
      schedulerLoading = false
      schedulerLoaded = true
    })
  }

  /**
   * 绑定调度器状态卡的加载时机与刷新按钮。
   */
  function initSchedulerStatus() {
    maybeLoadSchedulerStatus()
    document.addEventListener('dashboard:cards-ready', maybeLoadSchedulerStatus)
    document.addEventListener('dashboard:layout-changed', maybeLoadSchedulerStatus)
    const refreshBtn = document.getElementById('scheduler-status-refresh')
    if (refreshBtn) {
      refreshBtn.addEventListener('click', function () {
        schedulerLoaded = false
        maybeLoadSchedulerStatus()
      })
    }
  }

  /**
   * 从 /api/scheduler/status 加载调度器状态并渲染到状态卡。
   */
  async function loadSchedulerStatus() {
    const body = document.getElementById('scheduler-status-body')
    if (!body) return
    try {
      const data = await apiFetch('/api/scheduler/status', { method: 'GET' })
      if (data.status === 'success' && Array.isArray(data.data)) {
        renderSchedulerStatus(data.data)
      } else {
        body.innerHTML = '<p class="text-muted small mb-0">加载失败</p>'
      }
    } catch (e) {
      console.error('加载调度器状态失败:', e)
      body.innerHTML = '<p class="text-muted small mb-0">加载失败</p>'
    }
  }

  /**
   * 渲染调度器状态列表到 #scheduler-status-body。
   * 复用最近同步卡的 .sync-timeline / .tl-track / .tl-item 样式（不含海报）。
   * @param {Array} schedulers - [{scheduler_id, display_name, jobs: [{job_id, name, next_run_time, trigger}]}, ...]
   */
  function renderSchedulerStatus(schedulers) {
    const body = document.getElementById('scheduler-status-body')
    const summary = document.getElementById('scheduler-status-summary')
    if (!schedulers || schedulers.length === 0) {
      body.innerHTML =
        '<div class="sync-timeline"><div class="app-empty-state"><i class="bi bi-inbox app-empty-state__icon"></i><div>无已注册调度器</div></div></div>'
      if (summary) summary.classList.add('d-none')
      return
    }

    // 统计：已调度任务数 / 总任务数
    var totalJobs = 0
    var scheduledJobs = 0
    var nextRunTs = null
    schedulers.forEach(function (s) {
      (s.jobs || []).forEach(function (j) {
        totalJobs++
        if (j.next_run_time) {
          scheduledJobs++
          if (nextRunTs === null || j.next_run_time < nextRunTs) {
            nextRunTs = j.next_run_time
          }
        }
      })
    })
    if (summary) {
      var label = scheduledJobs + '/' + totalJobs + ' 个任务'
      if (nextRunTs !== null) {
        label += ' · 最近 ' + formatRelativeNextRun(nextRunTs)
      }
      summary.textContent = label
      summary.classList.remove('d-none')
    }

    // 所有 jobs 混在一个 tl-track 内，scheduler 名作为 .tl-source 标签区分；
    // 空 scheduler 不渲染（无运行中任务时不占位）。
    var itemsHtml = ''
    var itemIndex = 0
    schedulers.forEach(function (s) {
      var schedulerName = s.display_name || s.scheduler_id
      var jobs = s.jobs || []
      jobs.forEach(function (j) {
        itemsHtml += renderSchedulerJobHtml(j, schedulerName, itemIndex++)
      })
    })
    if (!itemsHtml) {
      itemsHtml =
        '<div class="app-empty-state"><i class="bi bi-inbox app-empty-state__icon"></i><div>无运行中任务</div></div>'
    }

    body.innerHTML = '<div class="sync-timeline"><div class="tl-track">' + itemsHtml + '</div></div>'
  }

  /**
   * 渲染单个调度任务为 .tl-item（无海报）。
   * 结构与最近同步卡一致：dot + body(title + meta + msg)。
   */
  function renderSchedulerJobHtml(j, schedulerName, index) {
    var isScheduled = !!j.next_run_time
    var dotClass = isScheduled ? 'tl-dot--success' : 'tl-dot--idle'
    var name = escapeHtml(j.name || j.job_id || '-')

    // scheduler 名作为来源标签（复用 .tl-source 风格）
    var sourceHtml =
      '<span class="tl-source tl-source--custom">' +
      escapeHtml(schedulerName) +
      '</span>'

    // trigger 作为等宽标签（复用 .tl-episode-text 风格）
    var triggerHtml = j.trigger
      ? '<span class="tl-episode-text"><i class="bi bi-calendar3 me-1"></i>' +
        escapeHtml(formatTrigger(j.trigger)) +
        '</span>'
      : ''

    // cron 表达式人类可读描述（如"每 15 分钟"、"每月1日 08:00"）
    var cronDescHtml = ''
    if (j.trigger && window.CronDesc) {
      var desc = window.CronDesc.describe(j.trigger, '')
      if (desc) {
        cronDescHtml =
          '<span class="tl-cron-desc"><i class="bi bi-translate me-1"></i>' +
          escapeHtml(desc) +
          '</span>'
      }
    }

    // 下次运行时间（复用 .tl-time 风格）
    var timeHtml
    if (isScheduled) {
      timeHtml =
        '<span class="tl-time"><span class="tl-relative-time">' +
        formatRelativeNextRun(j.next_run_time) +
        '</span> · ' +
        formatNextRun(j.next_run_time) +
        '</span>'
    } else {
      timeHtml =
        '<span class="tl-time"><span class="tl-relative-time">未调度</span></span>'
    }

    // 未调度时显示提示消息（复用 .tl-msg--warn 风格）
    var msgHtml = isScheduled
      ? ''
      : '<div class="tl-msg tl-msg--warn"><i class="bi bi-info-circle-fill me-1"></i>未调度</div>'

    return (
      '<div class="tl-item" style="--app-stagger-i:' + Math.min(index, 8) + '">' +
      '<div class="tl-dot-wrap"><div class="tl-dot ' + dotClass + '" title="' + (isScheduled ? '已调度' : '未调度') + '"></div></div>' +
      '<div class="tl-body">' +
      '<div class="tl-title">' + name + '</div>' +
      '<div class="tl-meta">' +
      sourceHtml +
      triggerHtml +
      cronDescHtml +
      timeHtml +
      '</div>' +
      msgHtml +
      '</div>' +
      '</div>'
    )
  }

  /**
   * 格式化下次运行时间戳为简洁的中文日期时间。
   */
  function formatNextRun(ts) {
    if (!ts) return '未调度'
    var d = new Date(ts * 1000)
    if (isNaN(d.getTime())) return '未调度'
    return window.CronDesc.formatNext(d)
  }

  /**
   * 计算距下次运行的相对时间描述。
   */
  function formatRelativeNextRun(ts) {
    if (!ts) return '未调度'
    var d = new Date(ts * 1000)
    if (isNaN(d.getTime())) return '未调度'
    var diffMs = d.getTime() - Date.now()
    var past = diffMs < 0
    var sec = Math.floor(Math.abs(diffMs) / 1000)
    if (sec < 60) return past ? '刚刚' : '即将执行'
    var min = Math.floor(sec / 60)
    if (min < 60) return (past ? '已过期 ' : '') + min + ' 分钟' + (past ? '前' : '后')
    var hr = Math.floor(min / 60)
    if (hr < 24) return (past ? '已过期 ' : '') + hr + ' 小时' + (past ? '前' : '后')
    var day = Math.floor(hr / 24)
    return (past ? '已过期 ' : '') + day + ' 天' + (past ? '前' : '后')
  }

  // 将 trigger 字符串归一化为标准五段式 cron（用于 trigger 标签展示原始表达式）。
  // APScheduler 的 str(trigger) 形如 cron[month='*', day='*', day_of_week='*', hour='*', minute='*/3']，
  // 归一化为 */3 * * * *。非 cron[...] 格式原样返回。
  function formatTrigger(trigger) {
    if (!trigger) return ''
    if (!window.CronDesc) return trigger
    return window.CronDesc.normalize(trigger)
  }

  // ========== 时间线 ==========

  function formatRelativeTime(timestamp) {
    const now = Date.now()
    const diff = now - new Date(timestamp).getTime()
    const seconds = Math.floor(diff / 1000)
    if (seconds < 60) return '刚刚'
    const minutes = Math.floor(seconds / 60)
    if (minutes < 60) return minutes + '分钟前'
    const hours = Math.floor(minutes / 60)
    if (hours < 24) return hours + '小时前'
    const days = Math.floor(hours / 24)
    if (days < 7) return days + '天前'
    const weeks = Math.floor(days / 7)
    return weeks + '周前'
  }

  // 时间线条目的状态/来源样式映射（整表渲染与实时增量共用）
  const statusMap = {
    success: { text: '成功', class: 'success', icon: 'bi-check-circle-fill' },
    error: { text: '失败', class: 'error', icon: 'bi-x-circle-fill' },
    ignored: { text: '忽略', class: 'ignored', icon: 'bi-skip-circle-fill' },
    retried: { text: '已重试', class: 'retried', icon: 'bi-arrow-repeat' },
  }

  const sourceClassMap = {
    plex: 'tl-source--plex',
    emby: 'tl-source--emby',
    jellyfin: 'tl-source--jellyfin',
    custom: 'tl-source--custom',
    feiniu: 'tl-source--feiniu',
    fongmi: 'tl-source--fongmi',
    test: 'tl-source--test',
  }

  // 时间线状态：id → 已合并的记录。顺序以当前可见 DOM 为准；滑出 DOM 的旧记录
  // 仍保留在 state 里，供后续增量消息按 id 合并字段。
  const timelineState = new Map()
  let timelineOrder = []

  // 这些字段会直接反映到时间线条目上。增量消息只合并“明确给出”的字段；
  // 完整快照按字段存在性合并后，再按服务端顺序对齐 DOM。
  const TIMELINE_VISIBLE_FIELDS = [
    'status',
    'title',
    'bgm_title',
    'season',
    'episode',
    'media_type',
    'source',
    'message',
    'subject_id',
    'timestamp',
  ]

  function normalizeTimelineRecord(record) {
    const out = Object.assign({}, record)
    if (out.status == null) out.status = ''
    if (out.title == null) out.title = ''
    if (out.bgm_title == null) out.bgm_title = ''
    if (out.source == null) out.source = ''
    if (out.season == null) out.season = 0
    if (out.episode == null) out.episode = 0
    if (out.message == null) out.message = ''
    if (out.timestamp == null) out.timestamp = Date.now()
    return out
  }

  function mergeTimelineRecord(base, incoming) {
    const out = Object.assign({}, base)
    TIMELINE_VISIBLE_FIELDS.forEach(function (field) {
      if (Object.prototype.hasOwnProperty.call(incoming, field)) {
        out[field] = incoming[field]
      }
    })
    if (out.id == null) out.id = incoming.id
    return normalizeTimelineRecord(out)
  }

  function timelineFieldChanged(prev, next, field) {
    const a = prev[field] == null ? '' : String(prev[field])
    const b = next[field] == null ? '' : String(next[field])
    return a !== b
  }

  function timelineChangedFields(prev, next) {
    const changed = {}
    let any = false
    TIMELINE_VISIBLE_FIELDS.forEach(function (field) {
      if (timelineFieldChanged(prev, next, field)) {
        changed[field] = true
        any = true
      }
    })
    return any ? changed : null
  }

  function collectTimelineNodes(track) {
    const nodes = new Map()
    track.querySelectorAll('.tl-item').forEach(function (item) {
      nodes.set(item.getAttribute('data-record-id'), item)
    })
    return nodes
  }

  function timelineStatusMeta(record) {
    return (
      statusMap[record.status] || {
        text: record.status,
        class: 'error',
        icon: 'bi-question-circle',
      }
    )
  }

  function buildTimelinePosterHtml(record, index) {
    return record.subject_id
      ? '<div class="timeline-poster timeline-poster--loading"><img src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" data-sid="' + record.subject_id + '" data-idx="' + index + '" alt="" loading="lazy"></div>'
      : '<div class="timeline-poster timeline-poster--placeholder"><span class="anim-icon anim-icon--film" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" focusable="false"><rect class="ico-part ico-film-strip" x="3.2" y="5" width="17.6" height="14" rx="2.8"></rect><path class="ico-part ico-film-strip" d="M7.2 5v14M16.8 5v14"></path><path class="ico-part ico-film-play" d="M10.6 9.7 14.6 12l-4 2.3z" fill="currentColor" stroke="none"></path></svg></span></div>'
  }

  // 只改末尾文本节点，保留前面的图标 / 圆点等子元素；聚焦中的节点不会被替换
  function setTrailingText(el, text) {
    if (!el) return
    const value = String(text == null ? '' : text)
    const last = el.lastChild
    if (last && last.nodeType === Node.TEXT_NODE) {
      if (last.nodeValue !== value) last.nodeValue = value
      return
    }
    el.appendChild(document.createTextNode(value))
  }

  function timelineMessageKind(record) {
    if (!record.message) return ''
    if (record.status === 'error') return 'error'
    if (record.status === 'success' || record.status === 'retried') {
      return 'success'
    }
    if (record.status === 'ignored') return 'warn'
    return ''
  }

  function timelineMessageIcon(status) {
    if (status === 'error') return 'bi-exclamation-triangle-fill'
    if (status === 'ignored') return 'bi-info-circle-fill'
    return ''
  }

  function syncTimelineMessage(item, record) {
    const body = item.querySelector('.tl-body')
    if (!body) return
    let msgEl = item.querySelector('.tl-msg')
    const kind = timelineMessageKind(record)
    if (!kind) {
      if (msgEl) msgEl.remove()
      return
    }
    if (!msgEl) {
      msgEl = document.createElement('div')
      body.appendChild(msgEl)
    }
    const text = String(record.message)
    msgEl.className = 'tl-msg tl-msg--' + kind
    msgEl.title = text
    const iconClass = timelineMessageIcon(record.status)
    let icon = msgEl.querySelector('i')
    if (!iconClass) {
      if (icon) icon.remove()
    } else {
      if (!icon) {
        icon = document.createElement('i')
        msgEl.insertBefore(icon, msgEl.firstChild)
      }
      icon.className = 'bi ' + iconClass + ' me-1'
    }
    setTrailingText(msgEl, text)
  }

  function syncTimelineEpisode(item, record) {
    const ep = item.querySelector('.tl-episode-text')
    if (!ep) return
    if (record.media_type === 'movie') {
      if (ep.classList.contains('tl-episode-movie')) return
      ep.className = 'tl-episode-text tl-episode-movie'
      ep.innerHTML = '<i class="bi bi-film me-1"></i>剧场版'
      return
    }
    if (ep.classList.contains('tl-episode-movie')) {
      ep.className = 'tl-episode-text'
      ep.textContent = ''
    }
    const epText =
      'S' +
      String(record.season).padStart(2, '0') +
      'E' +
      String(record.episode).padStart(2, '0')
    setTrailingText(ep, epText)
  }

  // 状态变化只让该字段短暂变色，条目本身不动（不重播整行入场）
  function flashTimelineField(el) {
    if (!el || window.prefersReducedMotion() || document.hidden) return
    let rgb =
      getComputedStyle(document.documentElement)
        .getPropertyValue('--app-primary-rgb')
        .trim() || '240, 145, 153'
    el.animate(
      [
        { backgroundColor: 'rgba(' + rgb + ', 0.18)' },
        { backgroundColor: 'rgba(' + rgb + ', 0)' },
      ],
      { duration: 320, easing: 'ease-out' }
    )
  }

  function patchTimelineItem(item, record, changed, index) {
    const status = timelineStatusMeta(record)

    if (changed.status) {
      const dot = item.querySelector('.tl-dot')
      if (dot) dot.className = 'tl-dot tl-dot--' + status.class
      const statusEl = item.querySelector('.tl-status')
      if (statusEl) {
        statusEl.className = 'tl-status tl-status--' + status.class
        setTrailingText(statusEl, status.text)
        flashTimelineField(statusEl)
      }
    }

    if (changed.status || changed.message) syncTimelineMessage(item, record)

    if (changed.title || changed.bgm_title) {
      const titleEl = item.querySelector('.tl-title')
      if (titleEl) {
        setTrailingText(titleEl, record.bgm_title || record.title || '')
      }
    }

    if (changed.media_type || changed.season || changed.episode) {
      syncTimelineEpisode(item, record)
    }

    if (changed.source) {
      const sourceEl = item.querySelector('.tl-source')
      if (sourceEl) {
        const src = String(record.source || '').toLowerCase()
        const sourceClass = src.startsWith('retry-')
          ? 'tl-source--retry'
          : sourceClassMap[src] || 'tl-source--custom'
        sourceEl.className = 'tl-source ' + sourceClass
        setTrailingText(sourceEl, record.source || '')
      }
    }

    if (changed.timestamp) {
      const time = new Date(record.timestamp)
      const relativeEl = item.querySelector('.tl-relative-time')
      if (relativeEl) {
        relativeEl.textContent = formatRelativeTime(record.timestamp)
      }
      const timeEl = item.querySelector('.tl-time')
      if (timeEl) {
        setTrailingText(
          timeEl,
          ' · ' +
            time.toLocaleTimeString('zh-CN', {
              hour: '2-digit',
              minute: '2-digit',
            })
        )
      }
    }

    if (changed.subject_id) {
      const poster = item.querySelector('.timeline-poster')
      if (poster) poster.outerHTML = buildTimelinePosterHtml(record, index)
    }
  }

  // 完整快照按服务端顺序对齐 DOM；已有节点原位更新，缺项移除。
  // 返回是否真的动过 DOM，重复同一包时返回 false（不读几何、不写 DOM）。
  function reconcileTimeline(records, isSnapshot) {
    const container = document.getElementById('sync-timeline')
    if (!container) return false

    const incoming = (Array.isArray(records) ? records : []).filter(
      function (record) {
        return record && record.id != null
      }
    )

    const track = container.querySelector('.tl-track')
    if (!track) {
      if (incoming.length === 0) return false
      // 空状态（暂无记录）→ 整表渲染
      renderTimeline(incoming)
      return true
    }

    if (incoming.length === 0) {
      if (!isSnapshot) return false
      renderTimeline([])
      return true
    }

    const nodes = collectTimelineNodes(track)
    const currentOrder = []
    nodes.forEach(function (_node, id) {
      currentOrder.push(id)
    })

    const merged = new Map()
    const changedById = new Map()
    const newIds = []
    const incomingOrder = []
    let fieldChanged = false

    incoming.forEach(function (record) {
      const id = String(record.id)
      if (incomingOrder.indexOf(id) !== -1) return
      incomingOrder.push(id)

      const base = timelineState.get(id)
      const isDisplayed = nodes.has(id)
      let next
      if (base) {
        next = mergeTimelineRecord(base, record)
        const changed = timelineChangedFields(base, next)
        if (changed) {
          changedById.set(id, changed)
          fieldChanged = true
        }
      } else {
        next = normalizeTimelineRecord(record)
        if (isDisplayed) {
          // DOM 有但 state 丢失（极端情况）：按全字段补丁，保证显示与服务端一致
          const all = {}
          TIMELINE_VISIBLE_FIELDS.forEach(function (field) {
            all[field] = true
          })
          changedById.set(id, all)
          fieldChanged = true
        }
      }
      merged.set(id, next)
      if (!isDisplayed) newIds.push(id)
    })

    // 完整快照以服务端顺序为准；增量只把新记录排到最前，旧记录保持现有顺序
    const finalOrder = isSnapshot
      ? incomingOrder.slice()
      : newIds.concat(currentOrder)
    const removedIds = isSnapshot
      ? currentOrder.filter(function (id) {
          return !merged.has(id)
        })
      : []

    let orderChanged = finalOrder.length !== currentOrder.length
    if (!orderChanged) {
      for (let i = 0; i < finalOrder.length; i++) {
        if (finalOrder[i] !== currentOrder[i]) {
          orderChanged = true
          break
        }
      }
    }

    // 重复同一包：无新增、无字段变化、无顺序/成员变化 → 直接返回
    if (
      !fieldChanged &&
      newIds.length === 0 &&
      removedIds.length === 0 &&
      !orderChanged
    ) {
      return false
    }

    const reduceMotion = window.prefersReducedMotion()
    const structureChanged =
      newIds.length > 0 || removedIds.length > 0 || orderChanged
    const activeEl = document.activeElement
    const activeInTimeline = !!activeEl && track.contains(activeEl)

    // 只有新增/移除/顺序变化才做位移补间；纯字段更新不读几何、不动行位置
    const beforeTops = new Map()
    if (!reduceMotion && structureChanged) {
      track.querySelectorAll('.tl-item').forEach(function (item) {
        beforeTops.set(item, item.getBoundingClientRect().top)
      })
    }

    if (removedIds.length > 0) {
      removedIds.forEach(function (id) {
        const node = nodes.get(id)
        if (node) node.remove()
      })
    }

    const scratch = document.createElement('div')
    if (newIds.length > 0) {
      scratch.innerHTML = newIds
        .map(function (id, index) {
          return buildTimelineItemHtml(merged.get(id), index, 'tl-item--new')
        })
        .join('')
    }

    // 增量消息：只把明确新增的条目插到顶部；已有节点不重建
    if (newIds.length > 0) {
      const firstItem = track.firstElementChild
      while (scratch.firstElementChild) {
        track.insertBefore(scratch.firstElementChild, firstItem)
      }
    }

    // 完整快照：按服务端顺序对齐（appendChild 只移动节点，不重建）
    if (isSnapshot && orderChanged) {
      const orderedNodes = collectTimelineNodes(track)
      finalOrder.forEach(function (id) {
        const node = orderedNodes.get(id)
        if (node) track.appendChild(node)
      })
    }

    // 原位修正同 ID 条目的可见字段；保留原 DOM 节点，聚焦不丢
    if (fieldChanged) {
      const patchedNodes = collectTimelineNodes(track)
      finalOrder.forEach(function (id, index) {
        if (newIds.indexOf(id) !== -1) return
        const node = patchedNodes.get(id)
        const changed = changedById.get(id)
        if (node && changed) {
          patchTimelineItem(node, merged.get(id), changed, index)
        }
      })
    }

    // 行被移动（appendChild）时浏览器可能把焦点丢回 body；原位恢复聚焦的按钮
    if (
      activeInTimeline &&
      activeEl.isConnected &&
      document.activeElement !== activeEl
    ) {
      activeEl.focus({ preventScroll: true })
    }

    // 时间线只保留最近 6 条：多出来的先脱离文档流占住原位，再滑出淡出
    const items = Array.prototype.slice.call(
      track.querySelectorAll('.tl-item')
    )
    const overflow = items.slice(DASHBOARD_TIMELINE_LIMIT)
    const trackRect = overflow.length > 0 ? track.getBoundingClientRect() : null
    overflow.forEach(function (item) {
      if (reduceMotion) {
        item.remove()
        return
      }
      const rect = item.getBoundingClientRect()
      item.style.position = 'absolute'
      item.style.left = rect.left - trackRect.left + 'px'
      item.style.top = rect.top - trackRect.top + 'px'
      item.style.width = rect.width + 'px'
      item.style.margin = '0'
      item.style.pointerEvents = 'none'
      const anim = item.animate(
        [
          { opacity: 1, transform: 'translateY(0)' },
          { opacity: 0, transform: 'translateY(18px)' },
        ],
        { duration: 260, easing: 'cubic-bezier(0.4, 0, 1, 1)', fill: 'forwards' }
      )
      anim.onfinish = function () {
        item.remove()
      }
    })

    if (!reduceMotion && structureChanged) {
      // 旧条目：从原位置补间到新位置（新增在顶部时整体下移一格；仅动位移项）
      track.querySelectorAll('.tl-item').forEach(function (item) {
        if (overflow.indexOf(item) !== -1) return
        const before = beforeTops.get(item)
        if (before == null) return
        const delta = before - item.getBoundingClientRect().top
        if (Math.abs(delta) < 1) return
        item.animate(
          [
            { transform: 'translateY(' + delta + 'px)' },
            { transform: 'translateY(0)' },
          ],
          { duration: 320, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' }
        )
      })
    }

    if (newIds.length > 0) {
      const freshNodes = collectTimelineNodes(track)
      newIds.forEach(function (id) {
        const node = freshNodes.get(id)
        if (!node) return
        // 新行：从顶部轻轻落下并带一点回弹；封面与节点（CSS）稍后错峰弹入
        if (!reduceMotion && overflow.indexOf(node) === -1) {
          node.animate(
            [
              {
                opacity: 0,
                transform: 'translateY(-14px) scale(0.985)',
              },
              {
                opacity: 1,
                transform: 'translateY(3px) scale(1.004)',
                offset: 0.62,
              },
              { opacity: 1, transform: 'translateY(0) scale(1)' },
            ],
            { duration: 560, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' }
          )
          const poster = node.querySelector('.timeline-poster')
          if (poster) {
            poster.animate(
              [
                {
                  opacity: 0,
                  transform: 'translateY(-3px) scale(0.86)',
                },
                {
                  opacity: 1,
                  transform: 'translateY(0) scale(1.035)',
                  offset: 0.62,
                },
                { opacity: 1, transform: 'translateY(0) scale(1)' },
              ],
              {
                duration: 660,
                delay: 110,
                easing: 'cubic-bezier(0.34, 1.56, 0.64, 1)',
                fill: 'backwards',
              }
            )
          }
        }
        // 高亮 class 2 秒后摘掉，避免越攒越多
        window.setTimeout(function () {
          node.classList.remove('tl-item--new')
        }, 2000)
      })
    }

    merged.forEach(function (record, id) {
      timelineState.set(id, record)
    })
    removedIds.forEach(function (id) {
      timelineState.delete(id)
    })
    timelineOrder = finalOrder

    // 只为新增条目或 subject_id 变化的条目补海报
    const posterRecords = []
    finalOrder.forEach(function (id) {
      if (newIds.indexOf(id) !== -1) {
        posterRecords.push(merged.get(id))
        return
      }
      const changed = changedById.get(id)
      if (changed && changed.subject_id) posterRecords.push(merged.get(id))
    })
    if (posterRecords.length > 0) loadTimelinePosters(posterRecords)

    return true
  }

  function renderTimeline(records) {
    const container = document.getElementById('sync-timeline')
    if (!container) return

    const list = Array.isArray(records) ? records : []
    const previous = new Map(timelineState)
    timelineState.clear()
    timelineOrder = []

    if (list.length === 0) {
      container.innerHTML =
        '<div class="app-empty-state"><i class="bi bi-inbox app-empty-state__icon"></i><div>暂无同步记录</div></div>'
      return
    }

    const normalized = []
    list.forEach(function (record) {
      if (!record || record.id == null) return
      const id = String(record.id)
      if (timelineState.has(id)) return
      const base = previous.get(id)
      const rec = base
        ? mergeTimelineRecord(base, record)
        : normalizeTimelineRecord(record)
      timelineState.set(id, rec)
      timelineOrder.push(id)
      normalized.push(rec)
    })

    if (normalized.length === 0) {
      container.innerHTML =
        '<div class="app-empty-state"><i class="bi bi-inbox app-empty-state__icon"></i><div>暂无同步记录</div></div>'
      return
    }

    let html = '<div class="tl-track">'
    normalized.forEach(function (record, index) {
      html += buildTimelineItemHtml(record, index, '')
    })
    html += '</div>'

    container.innerHTML = html

    loadTimelinePosters(normalized)
  }

  // 单条时间线条目：整表渲染与实时增量插入共用同一套标记，避免两处走偏
  function buildTimelineItemHtml(record, index, extraClass) {
      const status = statusMap[record.status] || {
        text: record.status,
        class: 'error',
        icon: 'bi-question-circle',
      }
      const src = record.source.toLowerCase()
      const sourceClass = src.startsWith('retry-')
        ? 'tl-source--retry'
        : sourceClassMap[src] || 'tl-source--custom'

      const time = new Date(record.timestamp)
      const timeStr = time.toLocaleTimeString('zh-CN', {
        hour: '2-digit',
        minute: '2-digit',
      })
      const relativeTime = formatRelativeTime(record.timestamp)

      const titleText = escapeHtml(record.bgm_title || record.title)

      const isMovie = record.media_type === 'movie'
      let epHtml
      if (isMovie) {
        epHtml =
          '<span class="tl-episode-text tl-episode-movie"><i class="bi bi-film me-1"></i>剧场版</span>'
      } else {
        const epText =
          'S' +
          String(record.season).padStart(2, '0') +
          'E' +
          String(record.episode).padStart(2, '0')
        epHtml = '<span class="tl-episode-text">' + epText + '</span>'
      }

      const posterHtml = buildTimelinePosterHtml(record, index)

      // 消息
      let msgHtml = ''
      if (record.message) {
        if (record.status === 'error') {
          msgHtml =
            '<div class="tl-msg tl-msg--error" title="' + escapeHtml(record.message) + '"><i class="bi bi-exclamation-triangle-fill me-1"></i>' +
            escapeHtml(record.message) +
            '</div>'
        } else if (record.status === 'success' || record.status === 'retried') {
          msgHtml =
            '<div class="tl-msg tl-msg--success" title="' + escapeHtml(record.message) + '">' +
            escapeHtml(record.message) +
            '</div>'
        } else if (record.status === 'ignored') {
          msgHtml =
            '<div class="tl-msg tl-msg--warn" title="' + escapeHtml(record.message) + '"><i class="bi bi-info-circle-fill me-1"></i>' +
            escapeHtml(record.message) +
            '</div>'
        }
      }

      return (
        '<div class="tl-item tl-item--clickable' +
        (extraClass ? ' ' + extraClass : '') +
        '" style="--app-stagger-i:' + Math.min(index, 8) +
        '" data-record-id="' + record.id + '" onclick="showRecordDetail(' + record.id + ')">' +
        '<div class="tl-dot-wrap"><div class="tl-dot tl-dot--' + status.class + '"></div></div>' +
        posterHtml +
        '<div class="tl-body">' +
        '<div class="tl-title">' +
        titleText +
        '</div>' +
        '<div class="tl-meta">' +
        epHtml +
        '<span class="tl-status tl-status--' + status.class + '"><span class="tl-status-dot"></span>' +
        status.text +
        '</span>' +
        '<span class="tl-source ' + sourceClass + '">' +
        escapeHtml(record.source) +
        '</span>' +
        '<span class="tl-time"><span class="tl-relative-time">' +
        relativeTime +
        '</span> · ' +
        timeStr +
        '</span>' +
        '</div>' +
        msgHtml +
        '</div>' +
        '</div>'
    )
  }

  // 实时增量：只为新增记录与位移项做动画；同 ID 的字段变化原位修正，重复包不动 DOM
  function prependTimelineRecords(records) {
    return reconcileTimeline(records, false)
  }

  // 完整快照（SSE dashboard 包同时带 stats/heatmap/records）：按服务端顺序对齐，
  // 已有节点原位更新，缺项移除，只为新增与位移项做动画。
  function syncTimelineSnapshot(records) {
    return reconcileTimeline(records, true)
  }

  // 数字滚动：首屏从 0 累加，实时更新从当前显示值补间到新值（reduced-motion 直接落值）。
  // 所有数字共用一条 requestAnimationFrame 调度队列，每帧只写 textContent，避免布局抖动。
  const statAnimations = new Map()
  let statAnimRaf = 0

  function prefersReducedMotionForStats() {
    try {
      if (typeof window.prefersReducedMotion === 'function') {
        return !!window.prefersReducedMotion()
      }
      return window.matchMedia('(prefers-reduced-motion: reduce)').matches
    } catch (e) {
      return false
    }
  }

  // 解析 "123" / "1.2K" / "83.3%" / "120ms" 等展示文本；非数字返回 null
  function parseStatValue(text) {
    const raw = text == null ? '' : String(text).trim()
    if (!raw) return null
    const matched = raw.match(/^(-?\d+(?:\.\d+)?)(.*)$/)
    if (!matched) return null
    const num = parseFloat(matched[1])
    if (!isFinite(num)) return null
    const suffix = matched[2] || ''
    const unit = suffix.charAt(0)
    const multiplier =
      unit === 'K' ? 1e3 : unit === 'M' ? 1e6 : unit === 'B' ? 1e9 : 1
    const decimals = (matched[1].split('.')[1] || '').length
    return {
      num: num,
      suffix: suffix,
      multiplier: multiplier,
      decimals: decimals,
      actual: num * multiplier,
    }
  }

  // 变化幅度越大给的时间越久，但控制在 700–1000ms，肉眼能看清又不拖慢加载
  function statAnimationDuration(from, to) {
    const delta = Math.abs(to - from)
    if (delta <= 0) return 700
    return Math.round(700 + Math.min(300, Math.log10(delta + 1) * 100))
  }

  function formatStatFrame(value, decimals, suffix) {
    if (decimals > 0) {
      const text = value.toFixed(decimals)
      return (text === '-' + (0).toFixed(decimals) ? (0).toFixed(decimals) : text) + suffix
    }
    return String(Math.round(value) || 0) + suffix
  }

  function cancelStatAnimation(el) {
    if (!el) return
    statAnimations.delete(el)
    if (statAnimations.size === 0 && statAnimRaf) {
      cancelAnimationFrame(statAnimRaf)
      statAnimRaf = 0
    }
  }

  function finishStatAnimations() {
    if (statAnimRaf) {
      cancelAnimationFrame(statAnimRaf)
      statAnimRaf = 0
    }
    statAnimations.forEach(function (anim) {
      anim.el.textContent = anim.targetText
    })
    statAnimations.clear()
  }

  function statAnimTick(now) {
    statAnimRaf = 0
    if (document.hidden) {
      finishStatAnimations()
      return
    }
    statAnimations.forEach(function (anim, el) {
      const progress = Math.min(1, (now - anim.startedAt) / anim.duration)
      if (progress >= 1) {
        el.textContent = anim.targetText
        anim.currentActual = anim.targetActual
        statAnimations.delete(el)
        return
      }
      // easeOutCubic：起步就能看到数字变化，收尾平稳停在目标值
      const eased = 1 - Math.pow(1 - progress, 3)
      const actualValue =
        anim.fromActual + (anim.targetActual - anim.fromActual) * eased
      anim.currentActual = actualValue
      const text = formatStatFrame(
        actualValue / anim.suffixMultiplier,
        anim.decimals,
        anim.suffix,
      )
      if (text !== anim.lastText) {
        anim.lastText = text
        el.textContent = text
      }
    })
    if (statAnimations.size > 0) {
      statAnimRaf = requestAnimationFrame(statAnimTick)
    }
  }

  function animateStatNumber(el, value) {
    if (!el) return

    const nextText = value == null ? '' : String(value)
    const parsedTarget = parseStatValue(nextText)
    if (!parsedTarget) {
      cancelStatAnimation(el)
      el.textContent = nextText
      return
    }

    const existing = statAnimations.get(el)
    if (existing && existing.targetText === nextText) return

    const parsedFrom = parseStatValue(el.textContent)
    const fromActual = existing
      ? existing.currentActual
      : parsedFrom
        ? parsedFrom.actual
        : 0
    const targetActual = parsedTarget.actual

    if (prefersReducedMotionForStats() || document.hidden || fromActual === targetActual) {
      cancelStatAnimation(el)
      el.textContent = nextText
      return
    }

    const anim = {
      el: el,
      fromActual: fromActual,
      targetActual: targetActual,
      currentActual: fromActual,
      suffix: parsedTarget.suffix,
      suffixMultiplier: parsedTarget.multiplier,
      decimals: parsedTarget.decimals,
      targetText: nextText,
      startedAt: performance.now(),
      duration: statAnimationDuration(fromActual, targetActual),
      lastText: el.textContent,
    }
    statAnimations.set(el, anim)
    if (!statAnimRaf) {
      statAnimRaf = requestAnimationFrame(statAnimTick)
    }
  }

  // 实时/兜底数字更新：从当前显示值平滑补间到新值；值没变不动
  function setStatValue(id, value) {
    const el = document.getElementById(id)
    if (!el) return false

    const next = value == null ? '' : String(value)
    const existing = statAnimations.get(el)
    if (existing) {
      if (existing.targetText === next) return false
    } else if (el.textContent === next) {
      return false
    }
    animateStatNumber(el, value)
    return true
  }

  // 应用一帧实时数据：统计卡片、趋势、热力图、最近同步
  function applyDashboardPayload(payload) {
    if (!payload || typeof payload !== 'object') return
    if (document.hidden) return

    // SSE 的 dashboard 包始终带 stats/heatmap/records（完整快照）；
    // 只有 records 的包按增量合并，不改其他字段。
    const fullSnapshot = !!(payload.stats || payload.heatmap)
    let changed = false

    if (payload.stats) {
      if (setStatValue('total-syncs', payload.stats.total_syncs)) changed = true
      if (setStatValue('success-rate', payload.stats.success_rate + '%')) {
        changed = true
      }
      if (setStatValue('today-syncs', payload.stats.today_syncs)) changed = true
      if (setStatValue('error-syncs', payload.stats.error_syncs)) changed = true
      if (payload.stats.daily_stats) {
        cachedDailyStats = payload.stats.daily_stats
        viewStatsDirty = true
        scheduleViewCommit()
      }
    }

    if (payload.heatmap) {
      cachedHeatmapData = payload.heatmap
      renderHeatmap(cachedHeatmapData, true)
    }

    if (payload.records) {
      if (fullSnapshot) {
        if (syncTimelineSnapshot(payload.records)) changed = true
      } else if (prependTimelineRecords(payload.records)) {
        changed = true
      }
    }

    if (changed) notifyContentChanged()
  }

  // 首页实时推送：一条 SSE 连接，服务端只在数据变化时下发
  let dashboardStream = null
  let dashboardStreamFirstTimer = 0
  let pendingStreamPayload = null

  function closeDashboardStream() {
    if (dashboardStreamFirstTimer) {
      clearTimeout(dashboardStreamFirstTimer)
      dashboardStreamFirstTimer = 0
    }
    if (dashboardStream) {
      const source = dashboardStream
      dashboardStream = null
      source.close()
    }
  }

  // 首包失败（连接被关闭/长时间没有收到 dashboard 快照）时，用现有读取接口兜底。
  // 每个请求落地前检查序号：SSE 新快照已经应用的话，旧读取响应直接丢弃。
  function loadDashboardFallback() {
    if (dashboardFallbackInFlight || document.hidden) return
    dashboardFallbackInFlight = true
    const seq = ++dashboardDataSeq

    const statsRequest = apiFetch('/api/stats')
      .then(function (statsData) {
        if (seq !== dashboardDataSeq) return
        if (statsData.status !== 'success') return
        const stats = statsData.data
        setStatValue('total-syncs', stats.total_syncs)
        setStatValue('success-rate', stats.success_rate + '%')
        setStatValue('today-syncs', stats.today_syncs)
        setStatValue('error-syncs', stats.error_syncs)
        cachedDailyStats = stats.daily_stats
        viewStatsDirty = true
        scheduleViewCommit()
      })
      .catch(function (error) {
        console.error('兜底加载统计数据失败:', error)
      })

    const recordsRequest = apiFetch('/api/records?limit=6&skip_count=true')
      .then(function (recordsData) {
        if (seq !== dashboardDataSeq) return
        if (recordsData.status !== 'success') return
        syncTimelineSnapshot(recordsData.data.records)
      })
      .catch(function (error) {
        console.error('兜底加载同步记录失败:', error)
      })

    const heatmapRequest = apiFetch('/api/stats/heatmap')
      .then(function (heatmapData) {
        if (seq !== dashboardDataSeq) return
        if (heatmapData.status !== 'success') return
        cachedHeatmapData = heatmapData.data
        renderHeatmap(cachedHeatmapData, true)
      })
      .catch(function (error) {
        console.error('兜底加载热力图失败:', error)
      })

    Promise.all([statsRequest, recordsRequest, heatmapRequest]).finally(
      function () {
        dashboardFallbackInFlight = false
      },
    )

    loadLlmStats(true)
  }

  // 页面隐藏时关流、暂停渲染；恢复时只开一条流，首包快照补齐，首包失败再兜底
  function handleVisibilityChange() {
    if (document.hidden) {
      closeDashboardStream()
      pendingStreamPayload = null
      // 隐藏时不空转数字动画，直接落到最终值，恢复后等新快照刷新
      finishStatAnimations()
      return
    }
    if (!dashboardLoaded) return
    if (viewRaf) {
      cancelAnimationFrame(viewRaf)
      viewRaf = 0
    }
    connectDashboardStream()
    // 隐藏期间宽度可能变了：恢复时按当前宽度重排，再提交一帧
    refreshDashboardLayout()
  }

  function connectDashboardStream() {
    if (document.hidden) return
    if (!window.EventSource) return
    if (dashboardStream) return

    const source = new EventSource('/api/stats/stream')
    dashboardStream = source
    let gotPacket = false
    const sourceInstance = source

    source.addEventListener('dashboard', function (event) {
      if (sourceInstance !== dashboardStream) return
      let payload = null
      try {
        payload = JSON.parse(event.data)
      } catch (e) {
        return
      }
      gotPacket = true
      if (dashboardStreamFirstTimer) {
        clearTimeout(dashboardStreamFirstTimer)
        dashboardStreamFirstTimer = 0
      }
      // 首屏静态数据还没落地：先存着，等首屏完成后再应用
      if (!dashboardLoaded) {
        pendingStreamPayload = payload
        return
      }
      // 流上的快照比任何仍在途的一次性读取更新；作废旧响应
      ++dashboardDataSeq
      applyDashboardPayload(payload)
    })

    source.addEventListener('error', function () {
      if (sourceInstance !== dashboardStream) return
      if (sourceInstance.readyState === EventSource.CLOSED) {
        if (dashboardStreamFirstTimer) {
          clearTimeout(dashboardStreamFirstTimer)
          dashboardStreamFirstTimer = 0
        }
        dashboardStream = null
        if (!gotPacket) loadDashboardFallback()
      }
    })

    // 首包迟迟不来也兜底一次，避免页面停在旧数据上
    dashboardStreamFirstTimer = setTimeout(function () {
      dashboardStreamFirstTimer = 0
      if (sourceInstance === dashboardStream && !gotPacket) {
        loadDashboardFallback()
      }
    }, 6000)
  }

  window.addEventListener('beforeunload', function () {
    closeDashboardStream()
    destroyDashboardCharts()
  })

  function removePosterHint() {
    const hint = document.getElementById('timeline-poster-hint')
    if (hint) hint.remove()
  }

  function showPosterHintBanner() {
    const timeline = document.getElementById('sync-timeline')
    if (!timeline || document.getElementById('timeline-poster-hint')) return

    const hint = document.createElement('div')
    hint.id = 'timeline-poster-hint'
    hint.className =
      'timeline-poster-hint alert alert-warning py-2 px-3 mb-3 small'
    hint.innerHTML =
      '番剧封面无法加载。请前往 <a href="' + appUrl('/config') + '">配置管理</a> 设置 <strong>HTTP 代理</strong>，或配置 <strong>Bangumi API / 图片反代</strong>。详见 <a href="#" id="timeline-poster-hint-announcement">收件箱公告</a>。'
    timeline.parentNode.insertBefore(hint, timeline)

    const announcementLink = document.getElementById(
      'timeline-poster-hint-announcement',
    )
    if (announcementLink) {
      announcementLink.addEventListener('click', function (e) {
        e.preventDefault()
        if (window.BangumiInbox && window.BangumiInbox.openAnnouncementById) {
          window.BangumiInbox.openAnnouncementById('20260616-bgm-image-proxy')
        }
      })
    }
  }

  function maybeShowPosterHint() {
    if (posterPending.size > 0 || posterTrackTotal === 0) return
    if (posterFailed.size < posterTrackTotal) return
    showPosterHintBanner()
  }

  function markPosterFailed(subjectId) {
    document
      .querySelectorAll('.timeline-poster img[data-sid="' + subjectId + '"]')
      .forEach(function (img) {
        const poster = img.closest('.timeline-poster')
        if (!poster) return
        poster.classList.remove('timeline-poster--loading')
        poster.classList.add('timeline-poster--placeholder')
        poster.innerHTML =
          '<span class="anim-icon anim-icon--film" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" focusable="false"><rect class="ico-part ico-film-strip" x="3.2" y="5" width="17.6" height="14" rx="2.8"></rect><path class="ico-part ico-film-strip" d="M7.2 5v14M16.8 5v14"></path><path class="ico-part ico-film-play" d="M10.6 9.7 14.6 12l-4 2.3z" fill="currentColor" stroke="none"></path></svg></span>'
      })
  }

  function finishPoster(subjectId, success) {
    const key = String(subjectId)
    posterPending.delete(key)
    if (!success) {
      posterFailed.add(key)
      markPosterFailed(subjectId)
    }
    maybeShowPosterHint()
  }

  function loadTimelinePosters(records) {
    const subjectIds = []
    const seen = {}
    records.forEach(function (record) {
      if (!record.subject_id || seen[record.subject_id]) return
      seen[record.subject_id] = true
      subjectIds.push(record.subject_id)
    })
    if (subjectIds.length === 0) return

    posterTrackTotal = subjectIds.length
    posterPending.clear()
    posterFailed.clear()
    subjectIds.forEach(function (sid) {
      posterPending.add(String(sid))
    })
    removePosterHint()

    const needFetch = []
    subjectIds.forEach(function (sid) {
      if (posterCache[sid]) {
        applyPoster(sid, posterCache[sid])
        return
      }
      try {
        const cached = localStorage.getItem(posterStorageKey(sid))
        if (cached) {
          posterCache[sid] = cached
          applyPoster(sid, cached)
          return
        }
      } catch (e) {}
      needFetch.push(sid)
    })

    if (needFetch.length === 0) return

    const params = new URLSearchParams()
    needFetch.forEach(function (sid) {
      params.append('subject_ids', sid)
    })

    apiFetch('/api/bgm/subjects/posters?' + params.toString())
      .then(function (data) {
        if (data.status !== 'success') throw new Error('bad response')
        const posters = data.posters || {}
        needFetch.forEach(function (sid) {
          const url = posters[String(sid)]
          if (url) {
            posterCache[sid] = url
            try {
              localStorage.setItem(posterStorageKey(sid), url)
            } catch (e) {}
            applyPoster(sid, url)
          } else {
            finishPoster(sid, false)
          }
        })
      })
      .catch(function (error) {
        console.error('批量加载封面失败:', error)
        needFetch.forEach(function (sid) {
          finishPoster(sid, false)
        })
      })
  }

  // 修复：querySelectorAll 确保同一 subject_id 的所有记录都设置海报
  function applyPoster(subjectId, url) {
    document
      .querySelectorAll('.timeline-poster img[data-sid="' + subjectId + '"]')
      .forEach(function (img) {
        img.onload = function () {
          img.classList.add('loaded')
          const poster = img.closest('.timeline-poster')
          if (poster) poster.classList.remove('timeline-poster--loading')
          finishPoster(subjectId, true)
        }
        img.onerror = function () {
          finishPoster(subjectId, false)
        }
        img.src = url
      })
  }

  function formatNumber(num) {
    if (num == null) return '0'
    if (num >= 1000000) return (num / 1000000).toFixed(1) + 'M'
    if (num >= 1000) return (num / 1000).toFixed(1) + 'K'
    return String(num)
  }

  // ========== 热力图 ==========

  // 热力图只在数据/宽度真正变化时重写 DOM；结果先登记，延后到每帧一次的视图提交
  let heatmapRenderSig = ''
  let heatmapPendingHtml = null
  let heatmapPendingAnimate = false
  let heatmapLegendSig = ''

  function renderHeatmap(data, animate) {
    if (document.hidden) return
    const container = document.getElementById('heatmap-container')
    if (!container) return

    if (!data) {
      if (heatmapRenderSig !== 'empty') {
        heatmapRenderSig = 'empty'
        heatmapPendingHtml = null
        heatmapPendingAnimate = false
        container.innerHTML =
          '<div class="text-center text-muted py-3">无数据</div>'
        updateHeatmapLegend()
        notifyContentChanged()
      }
      return
    }

    const countMap = {}
    data.forEach(function (d) {
      countMap[d.date] = d.count
    })

    const today = new Date()
    const endDate = new Date(today)
    const startDate = new Date(today)
    startDate.setDate(startDate.getDate() - 364)

    const startDay = startDate.getDay()
    const gridStart = new Date(startDate)
    gridStart.setDate(gridStart.getDate() - startDay)

    // 生成所有格子数据
    const cells = []
    const d = new Date(gridStart)
    while (d <= endDate || d.getDay() !== 0) {
      const dateStr = d.toISOString().split('T')[0]
      const count = countMap[dateStr] || 0
      const level =
        count === 0 ? 0 : count <= 3 ? 1 : count <= 6 ? 2 : count <= 9 ? 3 : 4
      const isCurrentYear = d >= startDate && d <= endDate
      cells.push({
        date: dateStr,
        count: count,
        level: isCurrentYear ? level : 0,
        dim: !isCurrentYear,
      })
      d.setDate(d.getDate() + 1)
      if (cells.length > 400) break
    }

    // 计算自适应尺寸：根据容器宽度决定格子大小
    const containerWidth = container.offsetWidth - 16
    const totalCols = Math.ceil(cells.length / 7)
    const totalRows = 7
    const gap = 2

    let cellSize = Math.floor(
      (containerWidth - (totalCols - 1) * gap) / totalCols,
    )
    if (cellSize < 4) cellSize = 4
    if (cellSize > 14) cellSize = 14

    // 渲染网格（先构建 DOM，再批量设置动画延迟）
    let html =
      '<div class="heatmap-grid" style="grid-template-rows:repeat(' + totalRows + ',' + cellSize + 'px);grid-auto-columns:' + cellSize + 'px;gap:' + gap + 'px;">'

    cells.forEach(function (cell) {
      const opacity = cell.dim ? '0.3' : '1'
      html +=
        '<div class="heatmap-cell heatmap-cell--level-' + cell.level + '" style="opacity:' + opacity + ';width:' + cellSize + 'px;height:' + cellSize + 'px" data-tip="' + cell.date + ' · ' + cell.count + ' 次同步"></div>'
    })
    html += '</div>'

    // 签名包含格子尺寸与每个格子的值：数据没变、格子尺寸没变就不碰 DOM
    const signature =
      cellSize +
      '|' +
      cells
        .map(function (cell) {
          return cell.date + ':' + cell.count + ':' + cell.level + ':' + cell.dim
        })
        .join(',')
    if (signature === heatmapRenderSig) return

    heatmapRenderSig = signature
    heatmapPendingHtml = html
    heatmapPendingAnimate = !!animate
    scheduleViewCommit()
  }

  // 视图提交时真正写入热力图（每帧至多一次）
  function commitHeatmapRender() {
    if (!heatmapPendingHtml) return
    const container = document.getElementById('heatmap-container')
    const html = heatmapPendingHtml
    const animate = heatmapPendingAnimate
    heatmapPendingHtml = null
    heatmapPendingAnimate = false
    if (!container) return

    container.innerHTML = html
    var cellEls = container.querySelectorAll('.heatmap-cell')
    if (animate) {
      container.classList.add('heatmap-animate')
      for (var i = 0; i < cellEls.length; i++) {
        cellEls[i].style.animationDelay = Math.floor(i / 7) * 12 + 'ms'
      }
    } else {
      container.classList.remove('heatmap-animate')
    }
    updateHeatmapLegend()
    notifyContentChanged()
  }

  function updateHeatmapLegend() {
    const primary = themeManager ? themeManager.getPrimaryColor() : '#f09199'
    const rgb = hexToRgb(primary)
    if (!rgb) return
    const isDark =
      document.documentElement.getAttribute('data-theme') === 'dark'
    const legendSig = primary + '|' + isDark
    if (legendSig === heatmapLegendSig) return
    heatmapLegendSig = legendSig
    const opacities = isDark ? [0.12, 0.24, 0.38] : [0.25, 0.5, 0.75]
    const level4 = isDark
      ? 'rgba(' + rgb.r + ',' + rgb.g + ',' + rgb.b + ',0.54)'
      : primary

    const css =
      '.heatmap-legend__cell--l1{background-color:rgba(' +
      rgb.r +
      ',' +
      rgb.g +
      ',' +
      rgb.b +
      ',' +
      opacities[0] +
      ')}' +
      '.heatmap-legend__cell--l2{background-color:rgba(' +
      rgb.r +
      ',' +
      rgb.g +
      ',' +
      rgb.b +
      ',' +
      opacities[1] +
      ')}' +
      '.heatmap-legend__cell--l3{background-color:rgba(' +
      rgb.r +
      ',' +
      rgb.g +
      ',' +
      rgb.b +
      ',' +
      opacities[2] +
      ')}' +
      '.heatmap-legend__cell--l4{background-color:' +
      level4 +
      '}'

    const existing = document.getElementById('heatmap-dynamic-colors')
    if (existing) {
      existing.textContent = css
    } else {
      const style = document.createElement('style')
      style.id = 'heatmap-dynamic-colors'
      style.textContent = css
      document.head.appendChild(style)
    }
  }

  function hexToRgb(hex) {
    if (!hex) return null
    const result = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex)
    if (result) {
      return {
        r: parseInt(result[1], 16),
        g: parseInt(result[2], 16),
        b: parseInt(result[3], 16),
      }
    }
    const rgb = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i.exec(hex)
    if (rgb) {
      return { r: +rgb[1], g: +rgb[2], b: +rgb[3] }
    }
    return null
  }

  // ========== 图表 ==========

  function getChartColors() {
    const primary = themeManager ? themeManager.getPrimaryColor() : '#f09199'
    const rgb = hexToRgb(primary) || { r: 59, g: 130, b: 246 }
    return { primary, rgb }
  }

  function chartAnimationDuration() {
    return window.prefersReducedMotion() ? 0 : 240
  }

  // 尺寸变化只让 Chart.js 自己 resize；不重建实例，也不重播入场动画
  function resizeDashboardCharts() {
    ;[dailyChartInstance, llmTokensChartInstance, llmQualityChartInstance].forEach(
      function (chart) {
        if (chart && chart.canvas && chart.canvas.isConnected) chart.resize()
      },
    )
  }

  // 只在页面卸载时销毁实例；画布被替换时由各 draw 函数单独 destroy
  function destroyDashboardCharts() {
    ;[dailyChartInstance, llmTokensChartInstance, llmQualityChartInstance].forEach(
      function (chart) {
        if (chart) chart.destroy()
      },
    )
    dailyChartInstance = null
    llmTokensChartInstance = null
    llmQualityChartInstance = null
    dailyChartKey = ''
    llmTokensChartKey = ''
    llmQualityChartKey = ''
  }

  // 本地日期字符串 YYYY-MM-DD。不能直接用 toISOString()：
  // 它返回 UTC 日期，与图表标签的 toLocaleDateString()（本地）不一致，
  // 非 UTC 时区会整体错一天。
  function localDateStr(date) {
    var y = date.getFullYear()
    var m = String(date.getMonth() + 1).padStart(2, '0')
    var d = String(date.getDate()).padStart(2, '0')
    return y + '-' + m + '-' + d
  }

  function buildLast7Days(daily) {
    var dates = []
    var rows = []
    for (var i = 6; i >= 0; i--) {
      var date = new Date()
      date.setDate(date.getDate() - i)
      var dateStr = localDateStr(date)
      dates.push(new Date(date).toLocaleDateString())
      var found = daily.find(function (item) {
        return item.date === dateStr
      })
      rows.push(found || null)
    }
    return { dates: dates, rows: rows }
  }

  function drawLlmTrendCharts(daily) {
    if (!Array.isArray(daily)) return
    var series = buildLast7Days(daily)
    var colors = getChartColors()
    var isDark = document.documentElement.getAttribute('data-theme') === 'dark'
    var gridColor = isDark ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.1)'
    var textColor = isDark ? '#909296' : '#6c757d'

    var tokens = series.rows.map(function (r) {
      return r ? r.total_tokens || 0 : 0
    })
    var barColor =
      'rgba(' +
      colors.rgb.r +
      ',' +
      colors.rgb.g +
      ',' +
      colors.rgb.b +
      ',' +
      (isDark ? '0.55' : '0.7') +
      ')'

    // 复用已有实例：数据/主题变化只 update('none')；只有画布被换掉才销毁重建
    var tokensCanvas = document.getElementById('llmTokensChart')
    if (!tokensCanvas) {
      llmTokensChartKey = ''
    } else {
      if (
        llmTokensChartInstance &&
        llmTokensChartInstance.canvas !== tokensCanvas
      ) {
        llmTokensChartInstance.destroy()
        llmTokensChartInstance = null
        llmTokensChartKey = ''
      }
      var tokensKey =
        series.dates.join('|') +
        '#' +
        tokens.join(',') +
        '|' +
        barColor +
        '|' +
        gridColor +
        '|' +
        textColor
      if (!llmTokensChartInstance || llmTokensChartKey !== tokensKey) {
        if (!llmTokensChartInstance) {
          llmTokensChartInstance = new Chart(tokensCanvas.getContext('2d'), {
            type: 'bar',
            data: {
              labels: series.dates,
              datasets: [
                {
                  label: 'Tokens',
                  data: tokens,
                  backgroundColor: barColor,
                  borderRadius: 4,
                },
              ],
            },
            options: {
              responsive: true,
              maintainAspectRatio: false,
              animation: { duration: chartAnimationDuration() },
              plugins: { legend: { display: false } },
              scales: {
                y: {
                  beginAtZero: true,
                  grid: { color: gridColor },
                  ticks: { color: textColor },
                },
                x: { grid: { color: gridColor }, ticks: { color: textColor } },
              },
            },
          })
        } else {
          llmTokensChartInstance.data.labels = series.dates
          llmTokensChartInstance.data.datasets[0].data = tokens
          llmTokensChartInstance.data.datasets[0].backgroundColor = barColor
          llmTokensChartInstance.options.scales.y.grid.color = gridColor
          llmTokensChartInstance.options.scales.y.ticks.color = textColor
          llmTokensChartInstance.options.scales.x.grid.color = gridColor
          llmTokensChartInstance.options.scales.x.ticks.color = textColor
          llmTokensChartInstance.update('none')
        }
        llmTokensChartKey = tokensKey
      }
    }

    var errorRate = series.rows.map(function (r) {
      if (!r || !r.calls) return 0
      return Math.round(((r.error_count || 0) / r.calls) * 1000) / 10
    })
    var latency = series.rows.map(function (r) {
      return r ? r.avg_latency_ms || 0 : 0
    })

    var qualityCanvas = document.getElementById('llmQualityChart')
    if (!qualityCanvas) {
      llmQualityChartKey = ''
    } else {
      if (
        llmQualityChartInstance &&
        llmQualityChartInstance.canvas !== qualityCanvas
      ) {
        llmQualityChartInstance.destroy()
        llmQualityChartInstance = null
        llmQualityChartKey = ''
      }
      var qualityKey =
        series.dates.join('|') +
        '#' +
        errorRate.join(',') +
        '|' +
        latency.join(',') +
        '|' +
        colors.primary +
        '|' +
        gridColor +
        '|' +
        textColor
      if (!llmQualityChartInstance || llmQualityChartKey !== qualityKey) {
        if (!llmQualityChartInstance) {
          llmQualityChartInstance = new Chart(
            qualityCanvas.getContext('2d'),
            {
              type: 'line',
              data: {
                labels: series.dates,
                datasets: [
                  {
                    label: '错误率 %',
                    data: errorRate,
                    borderColor: 'rgb(255, 99, 132)',
                    backgroundColor: 'rgba(255, 99, 132, 0.15)',
                    tension: 0.4,
                    yAxisID: 'y',
                  },
                  {
                    label: '平均延迟 ms',
                    data: latency,
                    borderColor: colors.primary,
                    backgroundColor: 'rgba(0,0,0,0)',
                    tension: 0.4,
                    yAxisID: 'y1',
                  },
                ],
              },
              options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: { duration: chartAnimationDuration() },
                plugins: {
                  legend: {
                    display: true,
                    labels: { color: textColor, boxWidth: 12 },
                  },
                },
                scales: {
                  y: {
                    beginAtZero: true,
                    position: 'left',
                    grid: { color: gridColor },
                    ticks: {
                      color: textColor,
                      callback: function (value) {
                        return value + '%'
                      },
                    },
                  },
                  y1: {
                    beginAtZero: true,
                    position: 'right',
                    grid: { drawOnChartArea: false },
                    ticks: { color: textColor },
                  },
                  x: {
                    grid: { color: gridColor },
                    ticks: { color: textColor },
                  },
                },
              },
            },
          )
        } else {
          llmQualityChartInstance.data.labels = series.dates
          llmQualityChartInstance.data.datasets[0].data = errorRate
          llmQualityChartInstance.data.datasets[1].data = latency
          llmQualityChartInstance.data.datasets[1].borderColor = colors.primary
          llmQualityChartInstance.options.plugins.legend.labels.color =
            textColor
          llmQualityChartInstance.options.scales.y.grid.color = gridColor
          llmQualityChartInstance.options.scales.y.ticks.color = textColor
          llmQualityChartInstance.options.scales.y1.ticks.color = textColor
          llmQualityChartInstance.options.scales.x.grid.color = gridColor
          llmQualityChartInstance.options.scales.x.ticks.color = textColor
          llmQualityChartInstance.update('none')
        }
        llmQualityChartKey = qualityKey
      }
    }
  }

  function buildChartData(dailyStats) {
    const { primary, rgb } = getChartColors()
    const isDark =
      document.documentElement.getAttribute('data-theme') === 'dark'
    const dates = []
    const counts = []
    for (var i = 6; i >= 0; i--) {
      var date = new Date()
      date.setDate(date.getDate() - i)
      var dateStr = localDateStr(date)
      dates.push(new Date(date).toLocaleDateString())
      var found = dailyStats.find(function (item) {
        return item.date === dateStr
      })
      counts.push(found ? found.count : 0)
    }
    return {
      dates: dates,
      counts: counts,
      primary: primary,
      rgb: rgb,
      isDark: isDark,
      gridColor: isDark ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.1)',
      textColor: isDark ? '#909296' : '#6c757d',
      pointBorder: isDark ? '#24262f' : 'white',
    }
  }

  function drawDailyChart(dailyStats) {
    if (!Array.isArray(dailyStats)) return
    var canvas = document.getElementById('dailyChart')
    if (!canvas) {
      dailyChartKey = ''
      return
    }
    var c = buildChartData(dailyStats)
    var key =
      c.dates.join('|') +
      '#' +
      c.counts.join(',') +
      '|' +
      c.primary +
      '|' +
      c.isDark

    if (dailyChartInstance && dailyChartInstance.canvas !== canvas) {
      dailyChartInstance.destroy()
      dailyChartInstance = null
      dailyChartKey = ''
    }

    if (dailyChartInstance) {
      // 数据、主题都没变就不重复 update；尺寸变化交给 resizeDashboardCharts
      if (dailyChartKey === key) return
      dailyChartKey = key
      dailyChartInstance.data.labels = c.dates
      var dataset = dailyChartInstance.data.datasets[0]
      dataset.data = c.counts
      dataset.borderColor = c.primary
      dataset.backgroundColor =
        'rgba(' +
        c.rgb.r +
        ',' +
        c.rgb.g +
        ',' +
        c.rgb.b +
        ',' +
        (c.isDark ? '0.06' : '0.1') +
        ')'
      dataset.pointBackgroundColor = c.primary
      dataset.pointBorderColor = c.pointBorder
      dailyChartInstance.options.scales.y.grid.color = c.gridColor
      dailyChartInstance.options.scales.y.ticks.color = c.textColor
      dailyChartInstance.options.scales.x.grid.color = c.gridColor
      dailyChartInstance.options.scales.x.ticks.color = c.textColor
      dailyChartInstance.update('none')
      return
    }

    dailyChartKey = key
    dailyChartInstance = new Chart(canvas.getContext('2d'), {
      type: 'line',
      data: {
        labels: c.dates,
        datasets: [
          {
            label: '同步次数',
            data: c.counts,
            borderColor: c.primary,
            backgroundColor:
              'rgba(' +
              c.rgb.r +
              ',' +
              c.rgb.g +
              ',' +
              c.rgb.b +
              ',' +
              (c.isDark ? '0.06' : '0.1') +
              ')',
            tension: 0.4,
            fill: true,
            pointBackgroundColor: c.primary,
            pointBorderColor: c.pointBorder,
            pointBorderWidth: 2,
            pointRadius: 6,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: { duration: chartAnimationDuration() },
        plugins: { legend: { display: false } },
        scales: {
          y: {
            beginAtZero: true,
            grid: { color: c.gridColor },
            ticks: { color: c.textColor },
          },
          x: { grid: { color: c.gridColor }, ticks: { color: c.textColor } },
        },
      },
    })
  }
