/** Bangumi 账号列表管理（DB 为唯一真相源）：增删改、设首选与启用/停用。 */

// ========== Bangumi 账号列表管理（DB 为唯一真相源） ==========
let bangumiAccountCounter = 0

async function loadBangumiAccounts() {
  const container = document.getElementById('bangumi-accounts-container')
  if (!container) return
  container.innerHTML = ''
  bangumiAccountCounter = 0
  try {
    const res = await apiFetch('/api/bangumi/accounts')
    if (res && res.data) {
      res.data.forEach((acc) => {
        addBangumiAccountRow(acc)
      })
      // 标记首选账号
      if (res.primary) {
        updatePrimaryBadge(res.primary)
      }
    }
  } catch (e) {
    console.error('加载 Bangumi 账号列表失败:', e)
  }
}

function addBangumiAccountRow(accountData = null) {
  const container = document.getElementById('bangumi-accounts-container')
  const id = bangumiAccountCounter++
  const isNew = accountData === null
  const acc = accountData || {}
  const sectionName = acc.section_name || ''
  const isPrimary = acc.is_primary || false
  const authMethod = acc.auth_method || 'manual'
  const isEnabled = acc.enabled !== false

  const accountDiv = document.createElement('div')
  accountDiv.className = 'border rounded p-3 mb-3'
  accountDiv.dataset.sectionName = sectionName
  accountDiv.dataset.isNew = isNew ? '1' : '0'
  accountDiv.dataset.authMethod = authMethod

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

  accountDiv.innerHTML = `
      <div class="d-flex flex-wrap align-items-center justify-content-between gap-2 mb-3">
          <div class="account-title-row d-flex flex-wrap align-items-center gap-2">
              <h6 class="mb-0">Bangumi 账号 ${id + 1}</h6>
              ${primaryBadge}
              ${disabledBadge}
              ${metaBadgesHtml}
          </div>
          <div class="d-flex flex-wrap align-items-center gap-2 ms-auto">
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
                  <input class="form-check-input me-2 bangumi-account-private" type="checkbox" id="bangumi-account-private-${id}" ${acc.private ? 'checked' : ''} onchange="this.nextElementSibling.textContent = this.checked ? '开启' : '关闭'">
                  <label class="form-check-label small text-nowrap js-private-state" for="bangumi-account-private-${id}">${acc.private ? '开启' : '关闭'}</label>
              </div>
          </div>
      </div>
  `

  accountDiv.id = `bangumi-account-${id}`
  container.appendChild(accountDiv)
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
    })
  })
  return accounts
}

// 批量提交账号；无账号时不发请求

async function saveBangumiAccounts(accounts) {
  if (!accounts.length) return null
  const res = await apiFetch('/api/bangumi/accounts/bulk', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ accounts: accounts }),
  })
  if (res.status !== 'success') {
    throw new Error(res.detail || '账号保存失败')
  }
  return res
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

  if (
    !confirm(
      '确定删除此 Bangumi 账号？将同时断开该账号的 OAuth 连接，此操作不可撤销。',
    )
  )
    return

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
