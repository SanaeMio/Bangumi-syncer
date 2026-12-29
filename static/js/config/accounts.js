/** Bangumi 账号列表管理（DB 为唯一真相源）：增删改、设首选与启用/停用。 */

// ========== Bangumi 账号列表管理（DB 为唯一真相源） ==========
const BANGUMI_USER_PROFILE_BASE = 'https://bgm.tv/user/'

function bangumiUserProfileUrl(username) {
  const name = String(username || '').trim()
  return name ? BANGUMI_USER_PROFILE_BASE + encodeURIComponent(name) : ''
}

function bangumiAccountDisplayName(username, nickname) {
  const name = String(username || '').trim()
  const nick = String(nickname || '').trim()
  return nick || name
}

function bangumiAccountInitial(name) {
  const value = String(name || '').trim()
  if (!value) return ''
  return Array.from(value)[0].toUpperCase()
}

function bangumiAccountProfileLabel(username, nickname) {
  const name = String(username || '').trim()
  const displayName = bangumiAccountDisplayName(name, nickname)
  if (!displayName) return ''
  return displayName !== name ? `${displayName}（@${name}）` : displayName
}

function bangumiAccountAvatarHtml(username, avatarUrl, nickname = '') {
  const name = String(username || '').trim()
  const displayName = bangumiAccountDisplayName(name, nickname)
  const url = bangumiUserProfileUrl(name)
  const avatar = String(avatarUrl || '').trim()
  const initial = bangumiAccountInitial(displayName)
  // 有真实头像时首字母/图标仅作为加载失败的回退，先隐藏避免叠在头像上
  const fallbackHidden = avatar ? ' hidden' : ''
  const fallback = initial
    ? `<span class="bangumi-account-avatar__initial" aria-hidden="true"${fallbackHidden}>${escapeHtml(initial)}</span>`
    : `<i class="bi bi-person-fill bangumi-account-avatar__initial" aria-hidden="true"${fallbackHidden}></i>`
  const altText = `${displayName || 'Bangumi 用户'} 的 Bangumi 头像`
  const image = avatar
    ? `<img class="bangumi-account-avatar__img" src="${escapeHtml(avatar)}" alt="${escapeHtml(altText)}" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.nextElementSibling.hidden=false;this.remove()">`
    : ''
  const innerHtml = image + fallback
  if (!url) return `<span class="bangumi-account-avatar">${innerHtml}</span>`
  const linkLabel = bangumiAccountProfileLabel(name, nickname)
  return `<a class="bangumi-account-avatar" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" title="打开 Bangumi 用户主页：@${escapeHtml(name)}" aria-label="打开 ${escapeHtml(linkLabel)} 的 Bangumi 用户主页">${innerHtml}</a>`
}

function bangumiAccountNameHtml(username, nickname = '') {
  const name = String(username || '').trim()
  if (!name) {
    return '<span class="bangumi-account-name-text bangumi-account-name-text--empty">未填写用户名</span>'
  }
  const displayName = bangumiAccountDisplayName(name, nickname)
  const url = bangumiUserProfileUrl(name)
  const linkLabel = bangumiAccountProfileLabel(name, nickname)
  return `<a class="bangumi-account-name-link" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" title="打开 Bangumi 用户主页：@${escapeHtml(name)}" aria-label="打开 ${escapeHtml(linkLabel)} 的 Bangumi 用户主页">${escapeHtml(displayName)}</a>`
}

const BANGUMI_ACCOUNT_PROFILE_DEBOUNCE_MS = 500
const bangumiAccountProfileRequests = new Map()

function fetchBangumiAccountProfile(username) {
  const name = String(username || '').trim()
  if (!name) return Promise.resolve(null)
  const key = name.toLowerCase()
  if (bangumiAccountProfileRequests.has(key)) {
    return bangumiAccountProfileRequests.get(key)
  }
  const request = apiFetch(
    '/api/bangumi/accounts/profile?username=' + encodeURIComponent(name),
  )
    .then((res) => {
      const data = res && res.data
      if (!data) return null
      return {
        nickname: String(data.nickname || '').trim(),
        avatar: String(data.avatar || '').trim(),
      }
    })
    .catch(() => null)
  bangumiAccountProfileRequests.set(key, request)
  return request
}

function maybeFetchBangumiAccountProfile(card) {
  if (!card || !card.isConnected) return
  const input = card.querySelector('.bangumi-account-username')
  const username = (input?.value || '').trim()
  if (!username) return
  const key = username.toLowerCase()
  const profileSource = (card.dataset.profileUsername || '').trim().toLowerCase()
  const nickname = (card.dataset.nickname || '').trim()
  const avatar = (card.dataset.avatar || '').trim()
  if (profileSource === key && nickname && avatar) return
  if ((card.dataset.profileFetchedFor || '').trim().toLowerCase() === key) return
  card.dataset.profileFetchedFor = username
  fetchBangumiAccountProfile(username).then((profile) => {
    if (!card.isConnected) return
    const current = (
      card.querySelector('.bangumi-account-username')?.value || ''
    ).trim()
    if (current.toLowerCase() !== key) return
    const sameSource = profileSource === key
    if (profile && (profile.nickname || profile.avatar)) {
      card.dataset.profileUsername = current
      if (profile.nickname) {
        card.dataset.nickname = profile.nickname
      } else if (!sameSource) {
        card.dataset.nickname = ''
      }
      if (profile.avatar) {
        card.dataset.avatar = profile.avatar
      } else if (!sameSource) {
        card.dataset.avatar = ''
      }
    }
    document.dispatchEvent(
      new CustomEvent('config:account-profile-updated', { detail: { card } }),
    )
  })
}

function scheduleBangumiAccountProfileFetch(card, options = {}) {
  if (!card) return
  if (card._profileFetchTimer) clearTimeout(card._profileFetchTimer)
  const debounce = !!(options && options.debounce)
  card._profileFetchTimer = window.setTimeout(
    function () {
      card._profileFetchTimer = 0
      maybeFetchBangumiAccountProfile(card)
    },
    debounce ? BANGUMI_ACCOUNT_PROFILE_DEBOUNCE_MS : 0,
  )
}

let bangumiAccountCounter = 0

const _ACCOUNT_FOCUS_SELECTORS = [
  '.bangumi-account-username',
  '.bangumi-account-media-username',
  '.bangumi-account-token',
  '.bangumi-account-private',
  '.bangumi-account-custom-prefs',
  '.bangumi-account-pref-movie-watching',
  '.bangumi-account-pref-movie-completed',
  '.bangumi-account-pref-anime-completed',
  '.bangumi-account-pref-real-action',
  '.bangumi-account-collapse-btn',
  '.password-toggle-btn',
]

function _captureAccountFocusState(container) {
  const active = document.activeElement
  if (!active || !container.contains(active)) return null
  const card = active.closest('.bangumi-account-card')
  if (!card || !container.contains(card)) return null
  const sectionName = card.dataset.sectionName || ''
  if (!sectionName) return null

  let selector = ''
  if (active.matches && active.matches('.region-picker__btn[data-region]')) {
    const region = String(active.dataset.region || '')
    const escaped =
      typeof CSS !== 'undefined' && typeof CSS.escape === 'function'
        ? CSS.escape(region)
        : region.replace(/"/g, '\\"')
    selector = `.region-picker__btn[data-region="${escaped}"]`
  } else {
    selector =
      _ACCOUNT_FOCUS_SELECTORS.find(
        (sel) => active.matches && active.matches(sel),
      ) || ''
  }
  if (!selector) return null

  let selectionStart = null
  let selectionEnd = null
  if (
    active.tagName === 'INPUT' &&
    ['text', 'password', 'search', 'url', 'tel'].includes(active.type) &&
    typeof active.selectionStart === 'number'
  ) {
    selectionStart = active.selectionStart
    selectionEnd = active.selectionEnd
  }
  return { sectionName, selector, selectionStart, selectionEnd }
}

function _restoreAccountFocusState(container, focusState) {
  if (!focusState || !focusState.sectionName || !focusState.selector) return
  const cards = container.querySelectorAll(
    ':scope > [id^="bangumi-account-"]',
  )
  let targetCard = null
  cards.forEach((card) => {
    if (card.dataset.sectionName === focusState.sectionName) {
      targetCard = card
    }
  })
  if (!targetCard) return
  if (
    targetCard.classList.contains('bangumi-account-card--collapsed') &&
    focusState.selector !== '.bangumi-account-collapse-btn'
  ) {
    return
  }
  const el = targetCard.querySelector(focusState.selector)
  if (!el || typeof el.focus !== 'function') return
  el.focus({ preventScroll: true })
  if (
    focusState.selectionStart !== null &&
    typeof el.setSelectionRange === 'function'
  ) {
    try {
      el.setSelectionRange(
        focusState.selectionStart,
        focusState.selectionEnd ?? focusState.selectionStart,
      )
    } catch (e) {
      // 忽略不支持选区的输入类型
    }
  }
}

async function loadBangumiAccounts() {
  const container = document.getElementById('bangumi-accounts-container')
  if (!container) return false
  try {
    // 先请求成功再清空，避免刷新失败时把已填写的账号表单清掉
    const res = await apiFetch('/api/bangumi/accounts')
    // 刷新前记录已展开卡片与当前焦点，避免自动保存重建 DOM 后卡片自动收起
    const expandedSections = new Set()
    container
      .querySelectorAll(
        ':scope > .bangumi-account-card:not(.bangumi-account-card--collapsed)',
      )
      .forEach((card) => {
        const sec = card.dataset.sectionName || ''
        if (sec) expandedSections.add(sec)
      })
    const focusState = _captureAccountFocusState(container)

    document.dispatchEvent(new CustomEvent('config:accounts-loading'))
    container.innerHTML = ''
    bangumiAccountCounter = 0
    if (res && res.data) {
      res.data.forEach((acc) => {
        addBangumiAccountRow(acc, {
          expanded: Boolean(acc && expandedSections.has(acc.section_name)),
        })
      })
      // 标记首选账号
      if (res.primary) {
        updatePrimaryBadge(res.primary)
      }
    }
    // 通知页面层：账号列表已刷新（用于重设未保存基线与卡片折叠摘要）
    document.dispatchEvent(new CustomEvent('config:accounts-loaded'))
    _restoreAccountFocusState(container, focusState)
    return true
  } catch (e) {
    console.error('加载 Bangumi 账号列表失败:', e)
    // 失败时也通知页面层结束 loading 状态，避免自动保存被一直阻塞
    document.dispatchEvent(new CustomEvent('config:accounts-loaded'))
    return false
  }
}

// 账号卡片（「保存配置」按页面顺序收集后与 bulk 响应逐一对应）
function getBangumiAccountCards() {
  return Array.from(
    document.querySelectorAll('#bangumi-accounts-container > [id^="bangumi-account-"]'),
  )
}

function sameBangumiStringList(a, b) {
  const left = (a || []).map((s) => String(s).trim()).sort()
  const right = (b || []).map((s) => String(s).trim()).sort()
  return left.length === right.length && left.every((v, i) => v === right[i])
}

function normalizeAccountSyncPrefsClient(raw) {
  if (!raw || typeof raw !== 'object') return {}
  const keys = [
    'movie_playback_start_mark_watching',
    'movie_mark_subject_completed',
    'anime_mark_subject_completed',
    'enable_real_action',
    'allowed_regions',
  ]
  const out = {}
  keys.forEach((key) => {
    if (!(key in raw) || raw[key] === null || raw[key] === undefined) return
    if (key === 'allowed_regions') {
      out[key] =
        typeof parseAllowedRegionsList === 'function'
          ? parseAllowedRegionsList(raw[key])
          : []
    } else {
      out[key] = Boolean(raw[key])
    }
  })
  return out
}

// 表单差异指纹：忽略服务端标识（section_name），供失败后判断用户是否又改过账号
function bangumiAccountFormFingerprint(accounts) {
  return JSON.stringify(
    (accounts || []).map((acc) => ({
      username: acc.username,
      token: acc.access_token,
      media: (acc.media_server_usernames || []).map((s) => String(s).trim()).sort(),
      private: !!acc.private,
      sync_preferences: normalizeAccountSyncPrefsClient(acc.sync_preferences),
    })),
  )
}

function bangumiAccountMatchesPayload(account, payload) {
  if (!account || account.username !== payload.username) return false
  if (Boolean(account.private) !== Boolean(payload.private)) return false
  if (!sameBangumiStringList(account.media_server_usernames, payload.media_server_usernames))
    return false
  if (
    JSON.stringify(normalizeAccountSyncPrefsClient(account.sync_preferences)) !==
    JSON.stringify(normalizeAccountSyncPrefsClient(payload.sync_preferences))
  ) {
    return false
  }
  // 已有账号留空令牌表示保留原令牌；此时服务端 has_token 为真
  if (payload.access_token && account.has_token === false) return false
  return true
}

// 把 bulk / 列表接口返回的账号标识同步回内存与表单（新账号获得服务端 section_name）
function applyBangumiAccountBulkResult(cards, result) {
  const saved = (result && result.data) || []
  cards.forEach((card, index) => {
    const item = saved[index]
    if (!item || !item.section_name) return
    card.dataset.sectionName = item.section_name
    card.dataset.isNew = '0'
  })
}

function applyBangumiAccountsFromServer(accounts, cards, payload) {
  const serverAccounts = accounts || []
  const used = new Set()
  let matched = 0
  cards.forEach((card) => {
    if (card.dataset.sectionName) used.add(card.dataset.sectionName)
  })
  cards.forEach((card) => {
    const existing = card.dataset.sectionName
    const section = serverAccounts.find((acc) => acc.section_name === existing)
    if (section) {
      card.dataset.isNew = '0'
      matched += 1
      return
    }
    // 仅在本地新增的卡片需要按内容认领服务端刚创建的账号
    if (existing) return
    const index = serverAccounts.findIndex(
      (acc) =>
        !used.has(acc.section_name) && bangumiAccountMatchesPayload(acc, payload),
    )
    if (index === -1) return
    const matchedAccount = serverAccounts[index]
    used.add(matchedAccount.section_name)
    card.dataset.sectionName = matchedAccount.section_name
    card.dataset.isNew = '0'
    matched += 1
  })
  return matched
}

function addBangumiAccountRow(accountData = null, options = {}) {
  const container = document.getElementById('bangumi-accounts-container')
  const id = bangumiAccountCounter++
  const isNew = accountData === null
  const preserveExpanded = Boolean(options && options.expanded)
  const shouldExpand = isNew || preserveExpanded
  const acc = accountData || {}
  const sectionName = acc.section_name || ''
  const isPrimary = acc.is_primary || false
  const authMethod = acc.auth_method || 'manual'
  const isEnabled = acc.enabled !== false
  const username = String(acc.username || '').trim()
  const nickname = String(acc.nickname || '').trim()
  const avatarUrl = String(acc.avatar || '').trim()
  const avatarHtml = bangumiAccountAvatarHtml(username, avatarUrl, nickname)
  const nameHtml = bangumiAccountNameHtml(username, nickname)

  const accountDiv = document.createElement('div')
  accountDiv.className = `border rounded p-3 mb-3 bangumi-account-card${shouldExpand ? '' : ' bangumi-account-card--collapsed'}`
  accountDiv.dataset.sectionName = sectionName
  accountDiv.dataset.isNew = isNew ? '1' : '0'
  accountDiv.dataset.preserveExpanded = preserveExpanded ? '1' : '0'
  accountDiv.dataset.authMethod = authMethod
  accountDiv.dataset.avatar = avatarUrl
  accountDiv.dataset.nickname = nickname
  accountDiv.dataset.profileUsername = username

  const primaryBadge = isPrimary
    ? '<span class="badge bg-success js-primary-badge">首选中</span>'
    : ''
  const disabledBadge =
    !isNew && !isEnabled
      ? '<span class="badge bg-secondary js-enabled-badge">已停用</span>'
      : ''
  // 账号元信息徽标：认证方式 / 令牌过期时间
  // 取不到的信息直接不显示，避免出现「-」「未知」这类占位
  const metaBadges = []
  if (!isNew) {
    metaBadges.push(
      authMethod === 'oauth'
        ? '<span class="badge bg-info">OAuth 授权</span>'
        : '<span class="badge bg-secondary">手动令牌</span>',
    )
    const expTs = Number(acc.expires_at || 0)
    if (authMethod === 'oauth' && expTs > 0) {
      const expDate = new Date(expTs * 1000).toLocaleDateString()
      metaBadges.push(
        expTs * 1000 <= Date.now()
          ? `<span class="badge bg-danger" title="令牌已过期，下次调用将自动刷新">令牌 ${expDate} 已过期</span>`
          : `<span class="badge bg-secondary" title="令牌过期时间">令牌 ${expDate} 到期</span>`,
      )
    }
  }
  const metaBadgesHtml = metaBadges.join('')

  // OAuth 账号提供「断开 OAuth」按钮（回退为手动模式，保留 access_token）
  const disconnectBtn =
    !isNew && authMethod === 'oauth'
      ? `<button type="button" class="btn btn-sm btn-outline-warning" onclick="disconnectBangumiAccountOAuth(this)">
           <i class="bi bi-link-45deg"></i> 断开 OAuth
         </button>`
      : ''

  // 停用账号仅退出任务同步，条目保留在列表中，可随时「启用」恢复
  const enabledToggleBtn = isNew
    ? ''
    : isEnabled
      ? `<button type="button" class="btn btn-sm btn-outline-secondary" onclick="setBangumiAccountEnabled(this, false)">
           <i class="bi bi-pause-circle"></i> 停用
         </button>`
      : `<button type="button" class="btn btn-sm btn-outline-success" onclick="setBangumiAccountEnabled(this, true)">
           <i class="bi bi-play-circle"></i> 启用
         </button>`

  const rawPrefs =
    acc.sync_preferences && typeof acc.sync_preferences === 'object'
      ? acc.sync_preferences
      : {}
  const hasCustomPrefs = Object.keys(rawPrefs).length > 0
  const globalMovieWatching = Boolean(
    document.getElementById('movie-playback-start-mark-watching')?.checked ?? true,
  )
  const globalMovieCompleted = Boolean(
    document.getElementById('movie-mark-subject-completed')?.checked ?? true,
  )
  const globalAnimeCompleted = Boolean(
    document.getElementById('anime-mark-subject-completed')?.checked ?? false,
  )
  const globalRealAction = Boolean(
    document.getElementById('enable-real-action')?.checked ?? false,
  )
  const globalRegionsVal = String(
    document.getElementById('sync-allowed-regions')?.value || '',
  )
  const prefMovieWatching =
    'movie_playback_start_mark_watching' in rawPrefs
      ? Boolean(rawPrefs.movie_playback_start_mark_watching)
      : globalMovieWatching
  const prefMovieCompleted =
    'movie_mark_subject_completed' in rawPrefs
      ? Boolean(rawPrefs.movie_mark_subject_completed)
      : globalMovieCompleted
  const prefAnimeCompleted =
    'anime_mark_subject_completed' in rawPrefs
      ? Boolean(rawPrefs.anime_mark_subject_completed)
      : globalAnimeCompleted
  const prefRealAction =
    'enable_real_action' in rawPrefs
      ? Boolean(rawPrefs.enable_real_action)
      : globalRealAction
  const prefRegionsVal =
    'allowed_regions' in rawPrefs
      ? (typeof parseAllowedRegionsList === 'function'
          ? parseAllowedRegionsList(rawPrefs.allowed_regions).join(',')
          : '')
      : globalRegionsVal
  const regionInputId = `bangumi-account-allowed-regions-${id}`
  const regionSummaryId = `bangumi-account-regions-summary-${id}`
  accountDiv.dataset.prefsSeeded = hasCustomPrefs ? '1' : '0'

  accountDiv.innerHTML = `
      <div class="d-flex flex-wrap align-items-center justify-content-between gap-2 bangumi-account-head">
          <div class="bangumi-account-identity d-flex align-items-center gap-2">
              ${avatarHtml}
              <div class="bangumi-account-heading">
                  <div class="account-title-row d-flex flex-wrap align-items-center gap-2">
                      <h6 class="mb-0 bangumi-account-name">${nameHtml}</h6>
                      ${primaryBadge}
                      ${disabledBadge}
                      ${metaBadgesHtml}
                  </div>
                  <div class="bangumi-account-subline">
                      <span class="bangumi-account-index">Bangumi 账号 ${id + 1}</span>
                      <span class="bangumi-account-alias"></span>
                  </div>
              </div>
          </div>
          <div class="d-flex flex-wrap align-items-center gap-2 ms-auto bangumi-account-controls">
              ${
                !isPrimary
                  ? `<button type="button" class="btn btn-sm btn-outline-success" onclick="setPrimaryBangumiAccount(this)">
                       <i class="bi bi-check-circle"></i> 设为首选
                     </button>`
                  : ''
              }
              ${enabledToggleBtn}
              ${disconnectBtn}
              <button type="button" class="btn btn-sm btn-outline-danger" onclick="deleteBangumiAccountRow(this)">
                  <i class="bi bi-trash"></i> 删除
              </button>
          </div>
      </div>
      <div class="bangumi-account-body">
          <div class="bangumi-account-body__inner">
              <div class="bangumi-account-fields">
                  <div class="bangumi-account-field">
                      <label class="form-label small">Bangumi 用户名</label>
                      <input type="text" class="form-control bangumi-account-username" value="${escapeHtml(acc.username || '')}" placeholder="Bangumi 用户名或 UID" autocomplete="off" data-1p-ignore data-lpignore="true" data-bwignore data-protonpass-ignore data-form-type="other">
                  </div>
                  <div class="bangumi-account-field">
                      <label class="form-label small" title="Plex/Emby/Jellyfin 登录名，须与媒体服务器一致。多个用户名对应本 Bangumi 账号时可用英文逗号分隔。">
                          媒体服务器用户名
                      </label>
                      <input type="text" class="form-control bangumi-account-media-username" value="${escapeHtml((acc.media_server_usernames || []).join(', '))}" placeholder="多个用英文逗号分隔" autocomplete="off" data-1p-ignore data-lpignore="true" data-bwignore data-protonpass-ignore data-form-type="other">
                  </div>
                  <div class="bangumi-account-field">
                      <label class="form-label small"${authMethod === 'oauth' ? ' title="OAuth 授权账号的访问令牌由系统自动管理"' : ''}>访问令牌</label>
                      <div class="position-relative">
                          <input type="password" class="form-control pe-5 bangumi-account-token" value="" placeholder="${authMethod === 'oauth' ? '已由 OAuth 授权' : '粘贴访问令牌'}" autocomplete="off" data-1p-ignore data-lpignore="true" data-bwignore data-protonpass-ignore data-form-type="other">
                          <button class="btn btn-link position-absolute top-50 end-0 translate-middle-y me-1 password-toggle-btn" type="button" aria-label="显示访问令牌" aria-pressed="false" title="显示访问令牌" onclick="toggleTokenVisibility(this)">
                              <i class="bi bi-eye text-muted" aria-hidden="true"></i>
                          </button>
                      </div>
                  </div>
                  <div class="bangumi-account-field bangumi-account-field--switch">
                      <label class="form-label small" for="bangumi-account-private-${id}">观看记录仅自己可见</label>
                      <div class="form-check form-switch d-flex align-items-center mb-0">
                          <input class="form-check-input me-2 bangumi-account-private" type="checkbox" id="bangumi-account-private-${id}" ${acc.private ? 'checked' : ''}>
                      </div>
                  </div>
              </div>
              <div class="account-prefs-box mt-3 pt-2">
                  <div class="form-check form-switch d-flex align-items-center gap-2 mb-0">
                      <input class="form-check-input bangumi-account-custom-prefs" type="checkbox" id="bangumi-account-custom-prefs-${id}" ${hasCustomPrefs ? 'checked' : ''}>
                      <label class="form-check-label small fw-semibold" for="bangumi-account-custom-prefs-${id}">为本账号独立配置同步偏好</label>
                      <span class="text-muted small">关闭时沿用全局「同步配置」</span>
                  </div>
                  <div class="account-prefs-panel rounded p-3 mt-2${hasCustomPrefs ? '' : ' d-none'}">
                      <div class="row g-2 mb-2">
                          <div class="col-12 col-md-6 col-xl-3">
                              <div class="form-check form-switch mb-0">
                                  <input class="form-check-input bangumi-account-pref-movie-watching" type="checkbox" id="bangumi-account-pref-mw-${id}" ${prefMovieWatching ? 'checked' : ''}>
                                  <label class="form-check-label small" for="bangumi-account-pref-mw-${id}">剧场版开始播放标在看</label>
                              </div>
                          </div>
                          <div class="col-12 col-md-6 col-xl-3">
                              <div class="form-check form-switch mb-0">
                                  <input class="form-check-input bangumi-account-pref-movie-completed" type="checkbox" id="bangumi-account-pref-mc-${id}" ${prefMovieCompleted ? 'checked' : ''}>
                                  <label class="form-check-label small" for="bangumi-account-pref-mc-${id}">剧场版同步后标看过</label>
                              </div>
                          </div>
                          <div class="col-12 col-md-6 col-xl-3">
                              <div class="form-check form-switch mb-0">
                                  <input class="form-check-input bangumi-account-pref-anime-completed" type="checkbox" id="bangumi-account-pref-ac-${id}" ${prefAnimeCompleted ? 'checked' : ''}>
                                  <label class="form-check-label small" for="bangumi-account-pref-ac-${id}">TV 系列看完标看过</label>
                              </div>
                          </div>
                          <div class="col-12 col-md-6 col-xl-3">
                              <div class="form-check form-switch mb-0">
                                  <input class="form-check-input bangumi-account-pref-real-action" type="checkbox" id="bangumi-account-pref-ra-${id}" ${prefRealAction ? 'checked' : ''}>
                                  <label class="form-check-label small" for="bangumi-account-pref-ra-${id}">启用三次元支持</label>
                              </div>
                          </div>
                      </div>
                      <input type="hidden" class="bangumi-account-allowed-regions" id="${regionInputId}" value="${escapeHtml(prefRegionsVal)}">
                      <div class="d-flex flex-wrap align-items-center gap-2 mb-1">
                          <span class="small fw-semibold">允许的制作地区</span>
                          <span class="small text-muted" id="${regionSummaryId}">全部地区（不过滤）</span>
                      </div>
                      <div class="region-picker d-flex flex-wrap gap-1" data-region-picker="${regionInputId}" data-region-summary="${regionSummaryId}" role="group" aria-label="账号允许同步的制作地区">
                          <button type="button" class="btn btn-sm btn-primary region-picker__btn" data-region="" aria-pressed="true">全部地区</button>
                          <button type="button" class="btn btn-sm btn-outline-secondary region-picker__btn" data-region="jp" aria-pressed="false">日本</button>
                          <button type="button" class="btn btn-sm btn-outline-secondary region-picker__btn" data-region="cn" aria-pressed="false">中国/华语</button>
                          <button type="button" class="btn btn-sm btn-outline-secondary region-picker__btn" data-region="western" aria-pressed="false">欧美</button>
                          <button type="button" class="btn btn-sm btn-outline-secondary region-picker__btn" data-region="kr" aria-pressed="false">韩国</button>
                          <button type="button" class="btn btn-sm btn-outline-secondary region-picker__btn" data-region="other" aria-pressed="false">其他</button>
                      </div>
                  </div>
              </div>
          </div>
      </div>
  `

  accountDiv.id = `bangumi-account-${id}`
  container.appendChild(accountDiv)
  if (typeof syncRegionPickerFromInput === 'function') {
    syncRegionPickerFromInput(accountDiv.querySelector('.bangumi-account-allowed-regions'))
  }
  scheduleBangumiAccountProfileFetch(accountDiv)
}

function seedBangumiAccountPrefsFromGlobal(card) {
  if (!card) return
  const mw = card.querySelector('.bangumi-account-pref-movie-watching')
  const mc = card.querySelector('.bangumi-account-pref-movie-completed')
  const ac = card.querySelector('.bangumi-account-pref-anime-completed')
  const ra = card.querySelector('.bangumi-account-pref-real-action')
  const reg = card.querySelector('.bangumi-account-allowed-regions')
  if (mw) mw.checked = Boolean(document.getElementById('movie-playback-start-mark-watching')?.checked ?? true)
  if (mc) mc.checked = Boolean(document.getElementById('movie-mark-subject-completed')?.checked ?? true)
  if (ac) ac.checked = Boolean(document.getElementById('anime-mark-subject-completed')?.checked ?? false)
  if (ra) ra.checked = Boolean(document.getElementById('enable-real-action')?.checked ?? false)
  if (reg) {
    reg.value = String(document.getElementById('sync-allowed-regions')?.value || '')
    if (typeof syncRegionPickerFromInput === 'function') {
      syncRegionPickerFromInput(reg)
    }
    reg.dispatchEvent(new Event('change', { bubbles: true }))
  }
  card.dataset.prefsSeeded = '1'
}

if (!window._bangumiAccountPrefsDelegated) {
  window._bangumiAccountPrefsDelegated = true
  document.addEventListener('change', function (event) {
    const toggle = event.target?.closest?.('.bangumi-account-custom-prefs')
    if (!toggle) return
    const card = toggle.closest('.bangumi-account-card')
    if (!card) return
    const panel = card.querySelector('.account-prefs-panel')
    if (panel) panel.classList.toggle('d-none', !toggle.checked)
    if (toggle.checked && card.dataset.prefsSeeded !== '1') {
      seedBangumiAccountPrefsFromGlobal(card)
    }
  })
}

function toggleTokenVisibility(btn) {
  const input = btn.parentElement.querySelector('input')
  const icon = btn.querySelector('i')
  const label = input.type === 'password' ? '隐藏访问令牌' : '显示访问令牌'
  if (input.type === 'password') {
    input.type = 'text'
    icon.className = 'bi bi-eye-slash text-muted'
  } else {
    input.type = 'password'
    icon.className = 'bi bi-eye text-muted'
  }
  btn.setAttribute('aria-label', label)
  btn.setAttribute('title', label)
  btn.setAttribute('aria-pressed', input.type === 'text' ? 'true' : 'false')
}

// 收集页面上全部账号条目，供「保存配置」统一提交
// 账号存 DB、常规配置存 INI，保存配置时先提交账号，再提交配置

function collectBangumiAccounts() {
  // 只取账号卡片本身：卡片内部的「仅自己可见」复选框 id 也以 bangumi-account- 开头
  const cards = document.querySelectorAll(
    '#bangumi-accounts-container > [id^="bangumi-account-"]',
  )
  const accounts = []
  cards.forEach((card, index) => {
    const username = card
      .querySelector('.bangumi-account-username')
      .value.trim()
    if (!username) {
      throw new Error(`Bangumi 账号 ${index + 1} 的用户名不能为空`)
    }
    const mediaUsername = card
      .querySelector('.bangumi-account-media-username')
      .value.trim()
    const token = card.querySelector('.bangumi-account-token').value.trim()
    const isNew = card.dataset.isNew === '1'
    // 新账号必须填令牌；已有账号留空表示保留原令牌（OAuth 账号本就由 OAuth 管理）
    if (isNew && !token) {
      throw new Error(`Bangumi 账号 ${index + 1} 需要填写访问令牌`)
    }
    // 令牌框是 type="password"，浏览器的密码管理器常把登录密码自动填进来，
    // 存进库里只会换来 401「令牌过期」，所以按令牌形态先挡一道
    if (token && !/^[A-Za-z0-9._~+/=-]{20,}$/.test(token)) {
      throw new Error(
        `Bangumi 账号 ${index + 1} 的访问令牌格式不对（可能被浏览器自动填成了密码），请粘贴 Bangumi 生成的令牌`,
      )
    }
    const customPrefsOn = Boolean(
      card.querySelector('.bangumi-account-custom-prefs')?.checked,
    )
    let syncPreferences = {}
    if (customPrefsOn) {
      const regionsVal =
        card.querySelector('.bangumi-account-allowed-regions')?.value || ''
      syncPreferences = {
        movie_playback_start_mark_watching: Boolean(
          card.querySelector('.bangumi-account-pref-movie-watching')?.checked,
        ),
        movie_mark_subject_completed: Boolean(
          card.querySelector('.bangumi-account-pref-movie-completed')?.checked,
        ),
        anime_mark_subject_completed: Boolean(
          card.querySelector('.bangumi-account-pref-anime-completed')?.checked,
        ),
        enable_real_action: Boolean(
          card.querySelector('.bangumi-account-pref-real-action')?.checked,
        ),
        allowed_regions:
          typeof parseAllowedRegionsList === 'function'
            ? parseAllowedRegionsList(regionsVal)
            : [],
      }
    }
    accounts.push({
      section_name: isNew ? null : card.dataset.sectionName || null,
      username: username,
      access_token: token,
      media_server_usernames: mediaUsername
        ? mediaUsername
            .split(',')
            .map((s) => s.trim())
            .filter(Boolean)
        : [],
      private: card.querySelector('.bangumi-account-private').checked,
      sync_preferences: syncPreferences,
    })
  })
  return accounts
}

// 批量提交账号；无账号时不发请求
// 抛出的 Error 带 outcome：'failed' 明确未保存；'unknown' 结果未知（超时/断网/5xx），应先查回状态

async function postBangumiAccountsBulk(accounts) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 15000)
  let response
  try {
    response = await apiFetch('/api/bangumi/accounts/bulk', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ accounts: accounts }),
      signal: controller.signal,
      returnResponse: true,
    })
  } catch (error) {
    const err = new Error(
      (error && error.message) || '账号保存失败（请求超时或网络异常）',
    )
    err.outcome = 'unknown'
    throw err
  } finally {
    clearTimeout(timer)
  }
  let data = null
  try {
    data = await response.json()
  } catch (e) {
    data = null
  }
  if (response.ok && data && data.status === 'success') return data
  const detail =
    (data && (data.detail || data.message)) ||
    (response.ok ? '账号保存失败' : `账号保存失败（HTTP ${response.status}）`)
  const err = new Error(detail)
  // 408/5xx 或 2xx 但响应体异常：服务端可能已落库，按结果未知处理
  err.outcome = response.status >= 500 || response.status === 408 || response.ok ? 'unknown' : 'failed'
  throw err
}

async function saveBangumiAccounts(accounts) {
  if (!accounts.length) return null
  return postBangumiAccountsBulk(accounts)
}

async function deleteBangumiAccountRow(btn) {
  const card = btn.closest('[id^="bangumi-account-"]')
  if (!card) return

  const sectionName = card.dataset.sectionName || ''
  const isNew = card.dataset.isNew === '1'

  // 新增未保存的卡片：仅从 DOM 移除
  if (isNew || !sectionName) {
    card.remove()
    return
  }

  const ok = await appConfirmDialog({
    title: '删除 Bangumi 账号',
    message: '确定删除此 Bangumi 账号？将同时断开该账号的 OAuth 连接，此操作不可撤销。',
    confirmText: '删除账号',
    danger: true,
  })
  if (!ok) return

  try {
    const res = await apiFetch(`/api/bangumi/accounts/${encodeURIComponent(sectionName)}`, {
      method: 'DELETE',
    })
    if (res.status === 'success') {
      showAlert('账号已删除', 'success')
      await loadBangumiAccounts()
    } else {
      showAlert(res.detail || '删除失败', 'danger')
    }
  } catch (e) {
    showAlert('删除账号失败: ' + e.message, 'danger')
  }
}

async function setPrimaryBangumiAccount(btn) {
  const card = btn.closest('[id^="bangumi-account-"]')
  if (!card) return
  const sectionName = card.dataset.sectionName || ''
  if (!sectionName) return
  try {
    const res = await apiFetch(
      `/api/bangumi/accounts/${encodeURIComponent(sectionName)}/primary`,
      { method: 'POST' },
    )
    if (res.status === 'success') {
      showAlert('已切换首选账号', 'success')
      await loadBangumiAccounts()
    } else {
      showAlert(res.detail || '切换失败', 'danger')
    }
  } catch (e) {
    showAlert('切换首选账号失败: ' + e.message, 'danger')
  }
}

async function setBangumiAccountEnabled(btn, enabled) {
  const card = btn.closest('[id^="bangumi-account-"]')
  if (!card) return
  const sectionName = card.dataset.sectionName || ''
  if (!sectionName) return
  try {
    const res = await apiFetch(
      `/api/bangumi/accounts/${encodeURIComponent(sectionName)}/enabled`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: enabled }),
      },
    )
    if (res.status === 'success') {
      showAlert(res.message || '账号状态已更新', 'success')
      await loadBangumiAccounts()
    } else {
      showAlert(res.detail || '设置账号状态失败', 'danger')
    }
  } catch (e) {
    showAlert('设置账号状态失败: ' + e.message, 'danger')
  }
}

function updatePrimaryBadge(primarySection) {
  document
    .querySelectorAll('#bangumi-accounts-container [id^="bangumi-account-"]')
    .forEach((card) => {
      const section = card.dataset.sectionName
      const titleRow = card.querySelector('.account-title-row')
      const titleEl = titleRow ? titleRow.querySelector('h6') : null
      if (!titleRow || !titleEl) return
      // 仅更新首选徽章，保留 OAuth / 已停用等其余徽章
      titleRow.querySelectorAll('.js-primary-badge').forEach((b) => b.remove())
      if (section === primarySection) {
        const badge = document.createElement('span')
        badge.className = 'badge bg-success js-primary-badge'
        badge.textContent = '首选中'
        titleEl.insertAdjacentElement('afterend', badge)
      }
    })
}
