/** Webhook 开关、测试、密钥刷新与复制（config 页）。 */

// ========== Webhook 配置管理 ==========

// 切换 Webhook 启用状态

async function toggleWebhookEnabled(webhookId, enabled) {
  try {
    const data = await apiFetch(`/api/notification/webhooks/${webhookId}`, {
      method: 'PUT',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ enabled: enabled }),
    })

    if (data.status === 'success') {
      showAlert(enabled ? 'Webhook 已启用' : 'Webhook 已禁用', 'success')
      await loadWebhookListInChannelModal()
    } else {
      showAlert('操作失败: ' + data.message, 'danger')
      // 恢复开关状态
      const checkbox = document.getElementById(`webhook-enabled-${webhookId}`)
      checkbox.checked = !enabled
    }
  } catch (error) {
    console.error('切换 Webhook 启用状态失败:', error)
    showAlert('操作失败', 'danger')
    // 恢复开关状态
    const checkbox = document.getElementById(`webhook-enabled-${webhookId}`)
    checkbox.checked = !enabled
  }
}

// 测试 Webhook 配置

async function testWebhook(webhookId) {
  const button = event.target.closest('button')
  await setButtonLoading(button, '测试中...', async () => {
    try {
      const data = await apiFetch(
        `/api/notification/webhooks/${webhookId}/test`,
        {
          method: 'POST',
        },
      )

      if (data.status === 'success') {
        const webhookResult = data.data.webhook.webhooks[0]
        if (webhookResult.success) {
          showAlert('Webhook 测试成功', 'success')
        } else {
          showAlert('Webhook 测试失败: ' + webhookResult.message, 'warning')
        }
      } else {
        showAlert('测试失败: ' + data.message, 'danger')
      }
    } catch (error) {
      console.error('测试 Webhook 失败:', error)
      showAlert('测试 Webhook 失败', 'danger')
    }
  })
}

// 刷新 Webhook 密钥

async function refreshWebhookKey() {
  const ok = await appConfirmDialog({
    title: '刷新 Webhook 密钥',
    message:
      '确定要刷新 Webhook 密钥吗？刷新后需要更新媒体服务器的 webhook 配置：\n' +
      '- Plex: http://{ip}:8000/Plex/{新密钥}\n' +
      '- Emby: http://{ip}:8000/Emby/{新密钥}\n' +
      '- Jellyfin: http://{ip}:8000/Jellyfin/{新密钥}',
    confirmText: '刷新密钥',
    danger: true,
  })
  if (!ok) {
    return
  }

  try {
    const data = await apiFetch('/api/config/auth/refresh-webhook-key', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
    })

    if (data.status === 'success') {
      document.getElementById('webhook-key').value = data.data.webhook_key
      showAlert(
        'Webhook 密钥刷新成功！请更新媒体服务器的 webhook 配置',
        'success',
        8000,
      )
    } else {
      showAlert('刷新失败: ' + data.message, 'danger')
    }
  } catch (error) {
    console.error('刷新 Webhook 密钥失败:', error)
    showAlert('刷新 Webhook 密钥失败', 'danger')
  }
}

// 复制 Webhook 密钥

function copyWebhookKey() {
  const webhookKey = document.getElementById('webhook-key').value
  if (!webhookKey || webhookKey === '加载中...') {
    showAlert('Webhook 密钥未加载', 'warning')
    return
  }

  const textarea = document.createElement('textarea')
  textarea.value = webhookKey
  textarea.style.position = 'fixed'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)
  textarea.select()

  try {
    const successful = document.execCommand('copy')
    document.body.removeChild(textarea)

    if (successful) {
      showAlert('Webhook 密钥已复制到剪贴板', 'success')
    } else {
      showAlert('复制失败，请手动复制', 'danger')
    }
  } catch (err) {
    document.body.removeChild(textarea)
    console.error('复制失败:', err)
    showAlert('复制失败，请手动复制', 'danger')
  }
}

function toggleWebhookKeySection() {
  const enabled = document.getElementById('webhook-auth-enabled').checked
  const keySection = document.getElementById('webhook-key-section')

  if (enabled) {
    keySection.style.display = 'block'
    document.getElementById('webhook-auth-enabled-tip').style.display =
      'block'
    document.getElementById('webhook-auth-disabled-tip').style.display =
      'none'
    document.getElementById('webhook-auth-enabled-tip-emby').style.display =
      'block'
    document.getElementById('webhook-auth-disabled-tip-emby').style.display =
      'none'
    document.getElementById(
      'webhook-auth-enabled-tip-jellyfin',
    ).style.display = 'block'
    document.getElementById(
      'webhook-auth-disabled-tip-jellyfin',
    ).style.display = 'none'
  } else {
    keySection.style.display = 'none'
    document.getElementById('webhook-auth-enabled-tip').style.display = 'none'
    document.getElementById('webhook-auth-disabled-tip').style.display =
      'block'
    document.getElementById('webhook-auth-enabled-tip-emby').style.display =
      'none'
    document.getElementById('webhook-auth-disabled-tip-emby').style.display =
      'block'
    document.getElementById(
      'webhook-auth-enabled-tip-jellyfin',
    ).style.display = 'none'
    document.getElementById(
      'webhook-auth-disabled-tip-jellyfin',
    ).style.display = 'block'
  }
}
