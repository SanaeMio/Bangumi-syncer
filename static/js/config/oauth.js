/** Bangumi OAuth 授权流程与 MCP 公共 URL 检测（config 页）。 */

// ── MCP 服务公共 URL ───────────────────────────────────────
// 展示当前访问地址，并提供「一键填入」把 origin 写进输入框。
// 仅填表不保存、不覆盖已有值；保存仍走页面既有保存按钮。

function initMcpDetectedOrigin() {
  const el = document.getElementById('mcp-detected-origin')
  if (!el) {
    console.warn('未找到 MCP 访问地址提示元素 mcp-detected-origin，跳过回填')
    return
  }
  el.textContent = window.location.origin + (window.__APP_BASE_PATH__ || '')
}

function fillMcpBaseUrl() {
  const input = document.getElementById('mcp-base-url')
  if (!input) {
    console.warn('未找到 MCP 服务公共 URL 输入框 mcp-base-url，跳过一键填入')
    return
  }
  if (input.value.trim() !== '') {
    showAlert('MCP 服务公共 URL 已有值，如需替换请手动修改', 'warning')
    return
  }
  input.value = window.location.origin + (window.__APP_BASE_PATH__ || '')
  // 一键填入属于用户操作修改表单，通知页面层触发自动保存
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

// ── Bangumi OAuth ──────────────────────────────────────────
// OAuth 弹窗回调成功后通过 postMessage 通知父窗口（对齐
// jellyfin-plugin-bangumi 方案）；父窗口监听消息刷新账号列表

function handleBangumiOAuthMessage(event) {
  if (event.data !== 'BANGUMI-OAUTH-COMPLETE') return
  loadBangumiAccounts()
  showAlert('Bangumi OAuth 授权已完成', 'success')
}

async function startBangumiOAuth() {
  const btn = document.getElementById('bangumi-oauth-connect')
  const restore = setButtonLoading(btn, '授权中...')
  let res
  try {
    // 若表单中填入了 OAuth 凭证，先保存再发起授权，
    // 避免用户填完直接点授权但配置未持久化导致后端读到空 client_id
    await saveBangumiOAuthFieldsIfNeeded()
    // 动态 redirect_uri：浏览器当前访问地址 + 回调路径。
    // 对齐 jellyfin-plugin-bangumi 方案：浏览器能访问发起授权的地址，
    // 自然也能接收 302 重定向回来，无需公网固定回调。
    const redirectUri =
      window.location.origin + '/api/oauth/bangumi/callback'
    res = await apiFetch(
      '/api/oauth/bangumi/start?redirect_uri=' +
        encodeURIComponent(redirectUri),
    )
  } catch (e) {
    showAlert('发起授权失败：' + e.message, 'danger')
    restore()
    return
  }
  if (!res || !res.auth_url) {
    showAlert(res && res.detail ? res.detail : '发起授权失败', 'danger')
    restore()
    return
  }
  const popup = window.open(res.auth_url, 'bangumi_oauth', 'width=600,height=720')
  if (!popup) {
    showAlert('浏览器拦截了授权弹窗，请允许弹窗后重试', 'warning')
    restore()
    return
  }
  // 弹窗关闭后刷新账号列表（避免用户中途关闭却被提示成功）。
  // 正常授权完成的反馈由 postMessage 处理器完成，这里仅处理用户中途关闭的情况。
  const timer = setInterval(async () => {
    if (popup.closed) {
      clearInterval(timer)
      await loadBangumiAccounts()
      restore()
    }
  }, 1000)
}

// 保存 OAuth 凭证字段（仅当表单中有非空值时）。
// 用户填入 client_id/client_secret 后直接点授权按钮时，
// 先持久化这两个字段，避免后端读到空 client_id 报错。

async function saveBangumiOAuthFieldsIfNeeded() {
  const fields = {
    client_id: document.getElementById('bangumi-oauth-client-id')?.value || '',
    client_secret:
      document.getElementById('bangumi-oauth-client-secret')?.value || '',
  }
  // 两个字段全空：无需保存（可能使用内置凭证）
  if (!fields.client_id && !fields.client_secret) {
    return
  }
  const payload = { bangumi_oauth: {} }
  if (fields.client_id) payload.bangumi_oauth.client_id = fields.client_id
  if (fields.client_secret)
    payload.bangumi_oauth.client_secret = fields.client_secret
  await apiFetch('/api/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

// 断开指定账号的 OAuth 关联（按 section，回退为手动模式，保留 access_token）

async function disconnectBangumiAccountOAuth(btn) {
  const card = btn.closest('[id^="bangumi-account-"]')
  if (!card) return
  const sectionName = card.dataset.sectionName || ''
  if (!sectionName) return
  const ok = await appConfirmDialog({
    title: '断开 OAuth 连接',
    message: '确定断开此账号的 OAuth 连接？将回退为手动模式，保留已填写的访问令牌。',
    confirmText: '断开连接',
    danger: true,
  })
  if (!ok) return
  await setButtonLoading(btn, '断开中...', async () => {
    try {
      await apiFetch(
        '/api/oauth/bangumi/disconnect?section=' +
          encodeURIComponent(sectionName),
        { method: 'POST' },
      )
      showAlert('已断开该账号的 OAuth 连接', 'success')
      await loadBangumiAccounts()
    } catch (e) {
      showAlert('断开连接失败：' + e.message, 'danger')
    }
  })
}
