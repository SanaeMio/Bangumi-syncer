/** LLM 配置读取/保存测试与匹配增强开关条件渲染（config 页）。 */

// ========== LLM 配置 ==========

async function loadLLMConfig() {
  if (!document.getElementById('llm-api-base')) return
  try {
    const d = await apiFetch('/api/llm/conf')
    document.getElementById('llm-api-base').value = d.api_base || ''
    document.getElementById('llm-api-key').value = d.api_key || ''
    document.getElementById('llm-model').value = d.model || ''
    document.getElementById('llm-max-tokens').value = d.max_tokens || 2000
    document.getElementById('llm-temperature').value = d.temperature || 0.7
    document.getElementById('llm-timeout').value = d.timeout || 60
    document.getElementById('llm-provider').value =
      d.provider || 'openai_compat'
  } catch (e) {
    /* silent */
  }
}

// ========== 匹配增强（LLM）开关条件渲染 ==========
// 数据源：已加载的 GET /api/config 数据（config.llm.api_key 是否非空 = LLM 是否已配置，
// config.sync.llm_match_assist = 当前开关值）。未配置 LLM 时隐藏开关并展示提示。

function loadLLMMatchAssist(config) {
  const switchEl = document.getElementById('llm-match-assist-switch')
  const tipEl = document.getElementById('llm-match-assist-tip')
  const cb = document.getElementById('llm-match-assist')
  if (!switchEl || !tipEl || !cb) return
  try {
    const data = config || {}
    // get_section 已把 "true"/"false" 归一为布尔；空 api_key 视为未配置
    const available = !!(((data.llm || {}).api_key || '') + '').trim()
    if (available) {
      // LLM 已配置：显示开关并按当前值勾选
      cb.checked = !!((data.sync || {}).llm_match_assist)
      switchEl.classList.remove('d-none')
      tipEl.classList.add('d-none')
    } else {
      // LLM 未配置：隐藏开关，展示「需先配置 LLM」提示
      cb.checked = false
      switchEl.classList.add('d-none')
      tipEl.classList.remove('d-none')
    }
  } catch (e) {
    // 数据异常时按"未配置"降级，避免误展示可点击开关
    console.error('渲染匹配增强开关状态失败:', e)
    cb.checked = false
    switchEl.classList.add('d-none')
    tipEl.classList.remove('d-none')
  }
}

function getLLMApiKeyValue() {
  var v = document.getElementById('llm-api-key').value
  // 掩码值（***xxxx）视为未修改，返回 null 使后端跳过写入
  if (v && /^\*\*\*/.test(v)) return null
  return v
}

async function saveLLMAndTest() {
  const btn = event.target
  const restore = setButtonLoading(btn, '保存中...')
  try {
    // 第一步：保存LLM配置
    const saveD = await apiFetch('/api/llm/conf', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        api_base: document.getElementById('llm-api-base').value,
        api_key: getLLMApiKeyValue(),
        model: document.getElementById('llm-model').value,
        max_tokens:
          parseInt(document.getElementById('llm-max-tokens').value) || 2000,
        temperature:
          parseFloat(document.getElementById('llm-temperature').value) || 0.7,
        timeout: parseInt(document.getElementById('llm-timeout').value) || 60,
        provider: document.getElementById('llm-provider').value,
      }),
    })
    if (saveD.status !== 'success')
      throw new Error(saveD.message || '保存失败')

    // 第二步：测试连接
    btn.innerHTML =
      '<span class="spinner-border spinner-border-sm me-1"></span>测试中...'
    const testD = await apiFetch('/api/llm/test', { method: 'POST' })
    if (testD.success) {
      showAlert(
        '保存成功，连接测试通过: ' +
          testD.message +
          ' (' +
          testD.latency_ms +
          'ms)',
        'success',
      )
    } else {
      showAlert('已保存，但连接测试失败: ' + testD.message, 'warning')
    }
  } catch (e) {
    showAlert('操作失败: ' + e.message, 'danger')
  } finally {
    restore()
  }
}
