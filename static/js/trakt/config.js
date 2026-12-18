/**
 * Trakt 配置页面 JavaScript
 */

class TraktConfigPage {
    constructor() {
        this.currentPage = 1;
        this.pageSize = APP_TABLE_PAGE_SIZE;
        this.authWindow = null;
        this.authPollInterval = null;
        // 同一次授权只消费一次成功事件（message / 旧弹窗直调 / 轮询可能同时到达）
        this._authSuccessHandled = false;
        // 凭证模式 radio 是否有未保存的改动（避免保存其他配置时被服务器值弹回）
        this._authModeDirty = false;
        // 服务器端已保存的凭证模式（保存凭证模式失败时用于回滚）
        this._savedAuthType = 'oauth';
        // 最近一次加载到的连接状态与「等待授权中」状态（决定主操作按钮的文案与样式）
        this._isConnected = false;
        this._authBusy = false;

        // 存储实例到全局变量
        window.traktConfigPage = this;

        this.init();
        this.setupMessageListener();
    }

    /**
     * 初始化页面
     */
    init() {
        this.bindEvents();
        this.loadConfig();
        this.loadSyncStatus();
        this.loadSyncHistory();
    }

    /**
     * 设置消息监听器
     */
    setupMessageListener() {
        window.addEventListener('message', (event) => {
            // 只接受来自同源的消息
            if (event.origin !== window.location.origin) {
                return;
            }

            if (event.data && event.data.type === 'trakt_auth_success') {
                console.log('收到 Trakt 授权成功消息');
                this.handleAuthSuccessFromChildWindow();
            } else if (event.data && event.data.type === 'trakt_auth_error') {
                console.log('收到 Trakt 授权错误消息:', event.data.message);
                this.showAuthError(event.data.message || '授权失败');
            } else if (event.data && event.data.type === 'trakt_auth_retry') {
                console.log('收到重试授权消息');
                this.showAuthStep(1);
                setTimeout(() => {
                    this.startAuthProcess();
                }, 500);
            }
        });
    }

    /**
     * 绑定事件监听器
     */
    bindEvents() {
        // 授权按钮
        document.getElementById('auth-button').addEventListener('click', () => {
            this.showAuthModal();
        });

        // 断开连接按钮
        document.getElementById('disconnect-button').addEventListener('click', () => {
            this.disconnectTrakt();
        });

        // 保存同步配置表单
        document.getElementById('sync-config-form').addEventListener('submit', (e) => {
            e.preventDefault();
            this.saveConfig();
        });

        // 保存 API 配置表单
        document.getElementById('api-config-form').addEventListener('submit', (e) => {
            e.preventDefault();
            this.saveApiConfig();
        });

        // 保存凭证模式表单
        document.getElementById('auth-mode-form').addEventListener('submit', (e) => {
            e.preventDefault();
            this.saveAuthMode();
        });

        // 保存 Bearer 凭证表单
        document.getElementById('bearer-cred-form').addEventListener('submit', (e) => {
            e.preventDefault();
            this.saveBearerCred();
        });

        // 凭证模式切换时按需显示凭证相关卡片；记录未保存状态，避免
        // 之后保存同步配置等操作把 radio 弹回服务器端旧值
        document.querySelectorAll('input[name="auth_type"]').forEach((radio) => {
            radio.addEventListener('change', () => {
                this._authModeDirty = true;
                this.toggleCredentialCards();
            });
        });

        // 邮箱登录弹窗
        document.getElementById('email-login-send-btn').addEventListener('click', () => {
            this.sendEmailCode();
        });
        document.getElementById('email-login-submit-btn').addEventListener('click', () => {
            this.completeEmailLogin();
        });
        document.getElementById('email-login-resend-btn').addEventListener('click', () => {
            this.sendEmailCode();
        });
        const emailOtpInput = document.getElementById('email-login-otp');
        if (emailOtpInput) {
            emailOtpInput.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    this.completeEmailLogin();
                }
            });
        }
        // 弹窗关闭时重置为步骤 1
        const emailLoginModalEl = document.getElementById('email-login-modal');
        if (emailLoginModalEl) {
            emailLoginModalEl.addEventListener('hidden.bs.modal', () => {
                this.resetEmailLoginModal();
            });
        }

        // 手动同步按钮
        document.getElementById('manual-sync-button').addEventListener('click', () => {
            this.triggerManualSync(false);
        });

        // 全量同步按钮
        document.getElementById('full-sync-button').addEventListener('click', () => {
            this.triggerManualSync(true);
        });

        // 刷新历史按钮
        document.getElementById('refresh-history').addEventListener('click', () => {
            this.loadSyncHistory();
        });

        const syncHistoryDetailModalEl = document.getElementById('syncHistoryDetailModal');
        if (syncHistoryDetailModalEl) {
            this.syncHistoryDetailModal = new bootstrap.Modal(syncHistoryDetailModalEl);
        }
        bindAppTableMobileRowClick('#sync-history-table', (recordId) => {
            this.showSyncHistoryDetail(recordId);
        });

        // 授权模态框按钮
        document.getElementById('start-auth-button').addEventListener('click', () => {
            this.startAuthProcess();
        });

        document.getElementById('cancel-auth-button').addEventListener('click', () => {
            this.cancelAuthProcess();
        });

        document.getElementById('retry-auth-button').addEventListener('click', () => {
            this.showAuthStep(1);
            this.startAuthProcess();
        });

        // 启用 API 配置表单的保存按钮
        const apiSaveButton = document.querySelector('#api-config-form button[type="submit"]');
        if (apiSaveButton) {
            apiSaveButton.disabled = false;
        }

        // 回调地址：输入即同步下方可折行预览，一键复制当前值
        const redirectUriInput = document.getElementById('redirect-uri');
        if (redirectUriInput) {
            redirectUriInput.addEventListener('input', () => this.syncRedirectPreview());
        }
        const copyRedirectBtn = document.getElementById('copy-redirect-uri');
        if (copyRedirectBtn) {
            copyRedirectBtn.addEventListener('click', () => this.copyRedirectUri());
        }

        // 用户在授权进行中直接关闭弹窗（关闭按钮 / Esc / 遮罩）也视为取消：
        // 停掉轮询、关掉授权窗口并恢复按钮态，避免后台继续轮询 5 分钟
        const authModalEl = document.getElementById('authModal');
        if (authModalEl) {
            authModalEl.addEventListener('hidden.bs.modal', () => {
                this.cleanupAuthFlow();
            });
        }
    }

    /**
     * 显示通知（委托全局 showAlert，保持调用签名兼容）
     */
    showNotification(message, type = 'info') {
        if (typeof window.showAlert === 'function') {
            window.showAlert(message, type, 3000);
        }
    }

    /**
     * 显示加载状态
     */
    showLoading(elementId, message = '加载中...') {
        const element = document.getElementById(elementId);
        if (element) {
            element.innerHTML = `
                <div class="d-flex align-items-center">
                    <div class="loading-spinner me-2"></div>
                    <span>${message}</span>
                </div>
            `;
        }
    }

    /**
     * 显示错误状态
     */
    showError(elementId, message) {
        const element = document.getElementById(elementId);
        if (element) {
            element.innerHTML = `
                <div class="text-danger">
                    <i class="bi bi-exclamation-triangle me-2"></i>
                    ${message}
                </div>
            `;
        }
    }

    /**
     * 加载 Trakt 配置
     */
    async loadConfig() {
        try {
            this.showLoading('connection-status', '正在检查连接状态...');
            const config = await apiFetch('/api/trakt/config');
            this.updateConfigDisplay(config);
        } catch (error) {
            console.error('加载配置失败:', error);
            this.showError('connection-status', '加载配置失败');
            this.updateConfigDisplay(null);
        }
    }

    /**
     * 更新配置显示
     */
    updateConfigDisplay(config) {
        const syncSaveButton = document.querySelector('#sync-config-form button[type="submit"]');
        const apiSaveButton = document.querySelector('#api-config-form button[type="submit"]');
        const syncEnabled = document.getElementById('sync-enabled');
        const syncInterval = document.getElementById('sync-interval');

        // API 配置表单元素
        const clientId = document.getElementById('client-id');
        const clientSecret = document.getElementById('client-secret');
        const redirectUri = document.getElementById('redirect-uri');

        // API 配置表单应该始终可用
        apiSaveButton.disabled = false;

        if (!config) {
            // 没有配置
            this._authBusy = false;
            this._setConnectionState(false, '请先完成 Trakt 授权');
            syncSaveButton.disabled = true;
            // 无配置时仍允许填写 Bearer 凭证直接创建（不依赖 OAuth 授权）
            const authModeSaveButton = document.querySelector('#auth-mode-form button[type="submit"]');
            if (authModeSaveButton) {
                authModeSaveButton.disabled = false;
            }
            const bearerCredSaveButton = document.querySelector('#bearer-cred-form button[type="submit"]');
            if (bearerCredSaveButton) {
                bearerCredSaveButton.disabled = false;
            }
            const bearerStatusInfo = document.getElementById('bearer-status-info');
            if (bearerStatusInfo) {
                bearerStatusInfo.innerHTML = '<span class="text-muted"><i class="bi bi-dash-circle me-1"></i>未配置 Bearer 凭证</span>';
            }
            this.toggleCredentialCards();
            return;
        }

        // 更新连接状态：顶部状态卡 + 主操作按钮统一由 _setConnectionState 渲染
        if (config.is_connected) {
            this._setConnectionState(true, [
                ['用户', config.user_id ? String(config.user_id) : '—'],
                ['最后同步', config.last_sync_time ? this.formatDate(config.last_sync_time) : '从未同步'],
                ['令牌过期', config.token_expires_at ? this.formatDate(config.token_expires_at) : '未知']
            ]);
            syncSaveButton.disabled = false;
        } else {
            this._setConnectionState(false, 'Trakt 授权已过期或无效，请重新连接');
            syncSaveButton.disabled = false;
        }

        syncEnabled.checked = config.enabled;
        syncInterval.value = config.sync_interval || '0 */6 * * *';
        
        const syncFilterEnabled = document.getElementById('sync-filter-enabled');
        if (syncFilterEnabled) {
            syncFilterEnabled.checked = config.sync_filter_enabled !== false;
        }
        clientId.value = config.client_id || '';
        // 不回传 client_secret 明文，仅根据是否已配置调整 placeholder 提示
        clientSecret.value = '';
        clientSecret.placeholder = config.client_secret_configured
            ? '已配置，留空则不修改'
            : '新版 PKCE 应用留空即可；仅旧版应用填写';
        const clearSecretWrap = document.getElementById('clear-client-secret-wrap');
        const clearSecretCheckbox = document.getElementById('clear-client-secret');
        if (clearSecretWrap) {
            clearSecretWrap.classList.toggle('d-none', !config.client_secret_configured);
        }
        if (clearSecretCheckbox) {
            clearSecretCheckbox.checked = false;
        }
        redirectUri.value = config.redirect_uri || 'http://localhost:8000/api/trakt/auth/callback';
        this.syncRedirectPreview();

        // 凭证模式
        const authTypeOauth = document.getElementById('auth-type-oauth');
        const authTypeBearer = document.getElementById('auth-type-bearer');
        const authModeSaveButton = document.querySelector('#auth-mode-form button[type="submit"]');
        const refreshTokenInput = document.getElementById('bearer-refresh-token');
        const bearerStatusInfo = document.getElementById('bearer-status-info');

        if (authTypeOauth && authTypeBearer) {
            // 服务器端已保存的模式（用于保存失败时回滚）
            this._savedAuthType = config.auth_type === 'bearer' ? 'bearer' : 'oauth';
            // 有未保存的模式改动时不弹回 radio（避免保存其他配置时被覆盖）
            if (!this._authModeDirty) {
                authTypeOauth.checked = config.auth_type !== 'bearer';
                authTypeBearer.checked = config.auth_type === 'bearer';
            }
        }
        if (authModeSaveButton) {
            authModeSaveButton.disabled = false;
        }
        const bearerCredSaveButton = document.querySelector('#bearer-cred-form button[type="submit"]');
        if (bearerCredSaveButton) {
            bearerCredSaveButton.disabled = false;
        }
        this.toggleCredentialCards();
        // 不回显 token；已配置时留空表示不修改
        if (refreshTokenInput) {
            refreshTokenInput.value = '';
            refreshTokenInput.placeholder = config.token_configured
                ? '已配置，留空则不修改'
                : '粘贴 refresh_token（32 字符）';
        }
        if (bearerStatusInfo) {
            bearerStatusInfo.innerHTML = this.renderTokenStatus(config);
        }
    }

    /**
     * 渲染 Bearer 凭证状态信息（token 本身绝不回显）
     */
    renderTokenStatus(config) {
        if (!config || !config.token_configured) {
            return '<span class="text-muted"><i class="bi bi-dash-circle me-1"></i>未配置 Bearer 凭证</span>';
        }

        const status = config.token_status || 'not_configured';
        const expiresAt = config.token_expires_at;

        let icon = '<i class="bi bi-check-circle text-success me-1"></i>';
        let statusText = '有效';
        if (status === 'expired') {
            icon = '<i class="bi bi-exclamation-triangle-fill text-warning me-1"></i>';
            statusText = '已失效，请重新填写';
        }

        const parts = [`<span>${icon}${statusText}</span>`];
        if (expiresAt) {
            const remainDays = Math.ceil((expiresAt - Math.floor(Date.now() / 1000)) / 86400);
            parts.push(`<span class="ms-2 text-muted">剩余 ${remainDays > 0 ? remainDays : 0} 天</span>`);
        }
        return parts.join('');
    }

    /**
     * 保存凭证模式（oauth / bearer；切换需提供对应模式凭证，由后端校验）
     */
    async saveAuthMode() {
        const authType = document.querySelector('input[name="auth_type"]:checked');
        if (!authType) {
            this.showNotification('请选择凭证模式', 'warning');
            return;
        }

        try {
            const result = await apiFetch('/api/trakt/config', {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    auth_type: authType.value
                })
            });
            this._authModeDirty = false;
            this._savedAuthType = result.auth_type === 'bearer' ? 'bearer' : 'oauth';
            this.showNotification('凭证模式保存成功', 'success');
            this.updateConfigDisplay(result);
        } catch (error) {
            console.error('保存凭证模式失败:', error);
            // 模式切换被后端拒绝（如切 bearer 未提供凭证 / 切 oauth 未重新授权）：
            // 回滚 radio 到已保存模式并恢复对应卡片，避免界面与库不一致
            this._authModeDirty = false;
            const saved = this._savedAuthType;
            const oauthRadio = document.getElementById('auth-type-oauth');
            const bearerRadio = document.getElementById('auth-type-bearer');
            if (oauthRadio && bearerRadio) {
                oauthRadio.checked = saved !== 'bearer';
                bearerRadio.checked = saved === 'bearer';
            }
            this.toggleCredentialCards();
            this.showNotification(`保存凭证模式失败: ${error.message}`, 'danger');
        }
    }

    /**
     * 保存 Bearer 凭证（只需 refresh_token：后端用它验证并旋转刷新）
     */
    async saveBearerCred() {
        const refreshToken = document.getElementById('bearer-refresh-token');

        const refresh = (refreshToken && refreshToken.value.trim()) || '';
        if (!refresh) {
            this.showNotification('请填写 Refresh Token', 'warning');
            return;
        }

        try {
            const result = await apiFetch('/api/trakt/config', {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({ refresh_token: refresh })
            });
            this.showNotification('Bearer 凭证保存成功', 'success');
            this.updateConfigDisplay(result);
        } catch (error) {
            console.error('保存 Bearer 凭证失败:', error);
            this.showNotification(`保存 Bearer 凭证失败: ${error.message}`, 'danger');
        }
    }

    /**
     * 邮箱登录：发送验证码（弹窗步骤 1）
     * 冷却限流（429）时携带 retry_after 启动倒计时，失败时重新启用按钮。
     */
    async sendEmailCode() {
        const emailInput = document.getElementById('email-login-email');
        const email = (emailInput && emailInput.value.trim()) || '';
        if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
            this.showEmailLoginError('请输入有效的邮箱地址');
            return;
        }
        this.hideEmailLoginError();
        const sendBtn = document.getElementById('email-login-send-btn');
        const resendBtn = document.getElementById('email-login-resend-btn');
        if (sendBtn) {
            sendBtn.disabled = true;
        }
        if (resendBtn) {
            resendBtn.disabled = true;
        }
        try {
            // returnResponse：需要读取 429 的 retry_after 与错误 detail
            const response = await apiFetch('/api/trakt/email-login/start', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ email }),
                returnResponse: true,
            });
            let data = {};
            try {
                data = await response.json();
            } catch (_) { /* 非 JSON 错误体 */ }

            if (!response.ok) {
                // 429 冷却：detail 为 {message, retry_after}，启动倒计时而非卡死按钮
                const detail = data.detail;
                const isRateLimited = response.status === 429;
                const retryAfter =
                    detail && typeof detail === 'object' ? detail.retry_after : null;
                this.showEmailLoginError(
                    (detail && (typeof detail === 'object' ? detail.message : detail)) ||
                        `发送失败（${response.status}）`
                );
                this.enableEmailSendButtons();
                if (isRateLimited && retryAfter) {
                    this.startResendCountdown(Number(retryAfter));
                }
                return;
            }

            // 成功：进入步骤 2
            const sentTo = document.getElementById('email-login-sent-to');
            if (sentTo) {
                sentTo.textContent = email;
            }
            this.showEmailLoginStep(2);
            this.startResendCountdown((data && data.retry_after) || 60);
        } catch (error) {
            this.showEmailLoginError(error.message || '发送验证码失败');
            this.enableEmailSendButtons();
        }
    }

    /**
     * 邮箱登录：重新启用发送/重发按钮（非限流失败时）
     */
    enableEmailSendButtons() {
        const sendBtn = document.getElementById('email-login-send-btn');
        const resendBtn = document.getElementById('email-login-resend-btn');
        if (sendBtn) {
            sendBtn.disabled = false;
        }
        if (resendBtn) {
            resendBtn.disabled = false;
        }
    }

    /**
     * 邮箱登录：提交验证码，完成登录（弹窗步骤 2）
     */
    async completeEmailLogin() {
        const otpInput = document.getElementById('email-login-otp');
        const otp = (otpInput && otpInput.value.trim()) || '';
        if (!/^\d{6}$/.test(otp)) {
            this.showEmailLoginError('请输入 6 位数字验证码');
            return;
        }
        this.hideEmailLoginError();
        const submitBtn = document.getElementById('email-login-submit-btn');
        if (submitBtn) {
            submitBtn.disabled = true;
        }
        try {
            const result = await apiFetch('/api/trakt/email-login/complete', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ otp })
            });
            this.showNotification((result && result.message) || '登录成功，Bearer 凭证已保存', 'success');
            // 关闭弹窗并刷新页面状态（Bearer 模式 + active）
            const modalEl = document.getElementById('email-login-modal');
            if (modalEl) {
                const modal = bootstrap.Modal.getInstance(modalEl) || new bootstrap.Modal(modalEl);
                modal.hide();
            }
            this.loadConfig();
        } catch (error) {
            this.showEmailLoginError(error.message || '登录失败，请重试');
        } finally {
            if (submitBtn) {
                submitBtn.disabled = false;
            }
        }
    }

    /**
     * 邮箱登录：重发验证码冷却倒计时（重新发送按钮禁用期间显示剩余秒数）
     */
    startResendCountdown(seconds) {
        const resendBtn = document.getElementById('email-login-resend-btn');
        const sendBtn = document.getElementById('email-login-send-btn');
        let remain = Math.max(1, parseInt(seconds, 10) || 60);
        const tick = () => {
            if (resendBtn) {
                resendBtn.disabled = true;
                resendBtn.textContent = `重新发送（${remain}s）`;
            }
            remain -= 1;
            if (remain < 0) {
                if (resendBtn) {
                    resendBtn.disabled = false;
                    resendBtn.textContent = '重新发送';
                }
                if (sendBtn) {
                    sendBtn.disabled = false;
                }
                if (this._emailLoginCountdown) {
                    clearTimeout(this._emailLoginCountdown);
                    this._emailLoginCountdown = null;
                }
                return;
            }
            this._emailLoginCountdown = setTimeout(tick, 1000);
        };
        tick();
    }

    /**
     * 邮箱登录：切换弹窗步骤（1 输入邮箱 / 2 输入验证码）
     */
    showEmailLoginStep(step) {
        const step1 = document.getElementById('email-login-step-1');
        const step2 = document.getElementById('email-login-step-2');
        if (step1) {
            step1.classList.toggle('d-none', step !== 1);
        }
        if (step2) {
            step2.classList.toggle('d-none', step !== 2);
        }
        if (step === 2) {
            const otpInput = document.getElementById('email-login-otp');
            if (otpInput) {
                otpInput.focus();
            }
        }
    }

    /**
     * 邮箱登录：错误提示
     */
    showEmailLoginError(message) {
        const el = document.getElementById('email-login-error');
        if (el) {
            el.textContent = message;
            el.classList.remove('d-none');
        }
    }

    hideEmailLoginError() {
        const el = document.getElementById('email-login-error');
        if (el) {
            el.classList.add('d-none');
        }
    }

    /**
     * 邮箱登录：弹窗关闭时重置为步骤 1
     */
    resetEmailLoginModal() {
        if (this._emailLoginCountdown) {
            clearTimeout(this._emailLoginCountdown);
            this._emailLoginCountdown = null;
        }
        this.hideEmailLoginError();
        this.showEmailLoginStep(1);
        const resendBtn = document.getElementById('email-login-resend-btn');
        const sendBtn = document.getElementById('email-login-send-btn');
        if (resendBtn) {
            resendBtn.disabled = true;
            resendBtn.textContent = '重新发送';
        }
        if (sendBtn) {
            sendBtn.disabled = false;
        }
    }

    /**
     * 连接状态卡的唯一渲染入口：状态图标/文案、明细与「断开连接」按钮。
     * details 可以是字符串，或 [标签, 值] 数组（按 DOM 文本节点安全渲染）。
     */
    _setConnectionState(connected, details) {
        this._isConnected = !!connected;
        const connectionStatus = document.getElementById('connection-status');
        if (connectionStatus) {
            connectionStatus.innerHTML = connected
                ? `
                <i class="bi bi-check-circle-fill text-success me-2" aria-hidden="true"></i>
                <span class="status-connected">已连接 Trakt</span>
            `
                : `
                <i class="bi bi-x-circle-fill text-danger me-2" aria-hidden="true"></i>
                <span class="status-disconnected">未连接 Trakt</span>
            `;
        }
        const connectionDetails = document.getElementById('connection-details');
        if (connectionDetails) {
            connectionDetails.innerHTML = '';
            if (Array.isArray(details)) {
                details.forEach(([label, value]) => {
                    const item = document.createElement('span');
                    item.className = 'trakt-meta-item';
                    const labelEl = document.createElement('span');
                    labelEl.textContent = label + '：';
                    const valueEl = document.createElement('strong');
                    valueEl.textContent = value;
                    item.append(labelEl, valueEl);
                    connectionDetails.appendChild(item);
                });
            } else if (details) {
                const span = document.createElement('span');
                span.textContent = details;
                connectionDetails.appendChild(span);
            }
        }
        const disconnectButton = document.getElementById('disconnect-button');
        if (disconnectButton) {
            disconnectButton.disabled = !connected || this._authBusy;
        }
        this._renderAuthButton();
    }

    /**
     * 主操作按钮（#auth-button）的唯一渲染入口：
     * 文案/样式/禁用状态由「连接状态 + 等待授权中 + 当前凭证模式」共同决定，
     * 避免各处各写一份按钮状态互相覆盖。
     */
    _renderAuthButton() {
        const authButton = document.getElementById('auth-button');
        if (!authButton) {
            return;
        }
        const radio = document.querySelector('input[name="auth_type"]:checked');
        const selected = radio ? radio.value : this._savedAuthType;
        if (selected === 'bearer') {
            // Bearer 模式常驻隐藏（OAuth 授权与 bearer 无关，避免误导）
            authButton.classList.add('d-none');
            return;
        }
        authButton.classList.remove('d-none');
        const switchingToOauth = this._savedAuthType === 'bearer';
        if (this._authBusy) {
            authButton.textContent = '等待授权中...';
            authButton.disabled = true;
            return;
        }
        authButton.textContent = switchingToOauth
            ? '授权 Trakt（切换至 API 应用）'
            : this._isConnected
              ? '重新授权'
              : '连接 Trakt';
        authButton.disabled = false;
    }

    /**
     * 切换「等待授权中」状态：同步按钮文案、断开按钮与等待提示
     */
    _setAuthBusy(busy) {
        this._authBusy = !!busy;
        const hint = document.getElementById('auth-wait-hint');
        if (hint) {
            hint.textContent = busy ? '正在等待授权窗口完成…（每 5 秒自动检查一次）' : '';
        }
        const disconnectButton = document.getElementById('disconnect-button');
        if (disconnectButton) {
            disconnectButton.disabled = !this._isConnected || this._authBusy;
        }
        this._renderAuthButton();
    }

    /**
     * 控制「授权 Trakt」按钮可见性（兼容旧调用点，逻辑统一在 _renderAuthButton）
     */
    updateAuthButtonVisibility() {
        this._renderAuthButton();
    }

    /**
     * 同步回调地址的折行预览（长地址/带参数时输入框看不全）
     */
    syncRedirectPreview() {
        const input = document.getElementById('redirect-uri');
        const preview = document.getElementById('redirect-uri-preview');
        if (!input || !preview) {
            return;
        }
        preview.textContent = (input.value || '').trim();
    }

    /**
     * 复制回调地址到剪贴板，方便直接粘贴到 Trakt 应用设置
     */
    async copyRedirectUri() {
        const input = document.getElementById('redirect-uri');
        const value = input ? (input.value || '').trim() : '';
        if (!value) {
            this.showNotification('请先填写回调地址', 'warning');
            return;
        }
        try {
            if (navigator.clipboard && navigator.clipboard.writeText) {
                await navigator.clipboard.writeText(value);
            } else if (input) {
                input.select();
                document.execCommand('copy');
            }
            this.showNotification('回调地址已复制', 'success');
        } catch (error) {
            console.error('复制回调地址失败:', error);
            this.showNotification('复制失败，请手动选择输入框复制', 'warning');
        }
    }

    /**
     * 根据当前选中的凭证模式按需显示凭证相关卡片：
     * API 应用（oauth）→ 显示「API 配置」卡片；Bearer → 显示「Bearer 凭证」卡片。
     * 同时给出模式切换的操作指引（与已保存模式不一致时）。
     */
    toggleCredentialCards() {
        const authType = document.querySelector('input[name="auth_type"]:checked');
        const isBearer = authType && authType.value === 'bearer';
        const bearerCard = document.getElementById('bearer-cred-card');
        if (bearerCard) {
            bearerCard.classList.toggle('d-none', !isBearer);
        }
        const apiConfigCard = document.getElementById('api-config-card');
        if (apiConfigCard) {
            apiConfigCard.classList.toggle('d-none', isBearer);
        }
        const hint = document.getElementById('auth-mode-hint');
        if (hint) {
            const selected = authType ? authType.value : this._savedAuthType;
            if (selected !== this._savedAuthType) {
                hint.textContent =
                    selected === 'bearer'
                        ? '切换至 Bearer 模式需在下方卡片填写 Refresh Token（或使用「通过邮箱登录」）并保存，否则无法完成切换。'
                        : '切换至 API 应用模式需重新授权，请点击「授权 Trakt」完成授权。';
                hint.classList.remove('d-none');
            } else {
                hint.classList.add('d-none');
            }
        }
        this.updateAuthButtonVisibility();
    }


    /**
     * 加载同步状态
     */
    async loadSyncStatus() {
        try {
            this.showLoading('sync-status', '正在检查同步状态...');
            const status = await apiFetch('/api/trakt/sync/status');
            this.updateSyncStatusDisplay(status);
        } catch (error) {
            console.error('加载同步状态失败:', error);
            this.showError('sync-status', '加载同步状态失败');
        }
    }

    /**
     * 更新同步状态显示
     */
    updateSyncStatusDisplay(status) {
        const syncStatus = document.getElementById('sync-status');
        const syncDetails = document.getElementById('sync-details');
        const manualSyncButton = document.getElementById('manual-sync-button');
        const fullSyncButton = document.getElementById('full-sync-button');

        // 更新状态
        if (status.is_running) {
            syncStatus.innerHTML = `
                <i class="bi bi-arrow-repeat text-primary me-2"></i>
                <span class="status-pending">同步进行中</span>
            `;
            syncDetails.textContent = '正在同步数据到 Bangumi...';
            manualSyncButton.disabled = true;
            fullSyncButton.disabled = true;
        } else {
            syncStatus.innerHTML = `
                <i class="bi bi-check-circle-fill text-success me-2"></i>
                <span class="status-connected">同步已就绪</span>
            `;
            syncDetails.innerHTML = `
                最后同步: ${status.last_sync_time ? this.formatDate(status.last_sync_time) : '从未同步'} |
                下次同步: ${status.next_sync_time ? this.formatDate(status.next_sync_time) : '未知'} |
                成功率: ${status.total_count > 0 ? Math.round((status.success_count / status.total_count) * 100) : 0}%
            `;
            manualSyncButton.disabled = false;
            fullSyncButton.disabled = false;
        }
    }

    /**
     * 同步历史表格加载态
     */
    setSyncHistoryLoading(show) {
        setAppTableLoading(show, 'sync-history-table-wrap', 'sync-history-loading');
    }

    /**
     * 加载同步历史
     */
    async loadSyncHistory() {
        try {
            this.setSyncHistoryLoading(true);

            const result = await apiFetch(`/api/records?limit=${this.pageSize}&offset=${(this.currentPage - 1) * this.pageSize}&source=trakt`);
            const data = result.data;
            this.updateSyncHistoryDisplay(data);
        } catch (error) {
            console.error('加载同步历史失败:', error);
            this.showError('sync-history-body', '加载同步历史失败');
        } finally {
            this.setSyncHistoryLoading(false);
        }
    }

    /**
     * 更新同步历史显示
     */
    updateSyncHistoryDisplay(data) {
        const tbody = document.getElementById('sync-history-body');

        const total = data?.total || 0;
        const records = data?.records || [];

        const totalPages = total > 0 ? Math.ceil(total / this.pageSize) : 0;

        if (totalPages > 0 && this.currentPage > totalPages) {
            this.currentPage = totalPages;
            this.loadSyncHistory();
            return;
        }

        if (!records || records.length === 0) {
            if (this.currentPage > 1) {
                this.currentPage--;
                this.loadSyncHistory();
                return;
            }

            tbody.innerHTML = `
                <tr>
                    <td colspan="6">
                        ${createAppEmptyStateHtml('暂无同步记录')}
                    </td>
                </tr>
            `;
            animateAppTableBody(tbody, 'sync-history-table-wrap');
            renderAppPagination({
                total,
                currentPage: this.currentPage,
                limit: this.pageSize,
                onPageChange: (page) => {
                    this.currentPage = page;
                    this.loadSyncHistory();
                },
            });
            return;
        }

        let rows = '';
        records.forEach(record => {
            const mt = (record.media_type || 'episode').toLowerCase();
            const message = this.escapeHtml(record.message);

            const title = this.escapeHtml(record.title || record.ori_title || '—');
            rows += `
                <tr data-record-id="${record.id}">
                    <td class="col-hide-sm col-hide-md">${renderMediaTypeBadge(mt)}</td>
                    <td class="col-hide-sm">${formatDate(record.timestamp)}</td>
                    <td class="records-table-col-title" title="${title}">${title}</td>
                    <td>S${String(record.season).padStart(2, '0')}E${String(record.episode).padStart(2, '0')}</td>
                    <td>${renderSyncStatusBadge(record.status)}</td>
                    <td class="col-hide-sm col-hide-md text-truncate text-truncate-cell" title="${message}">${message}</td>
                </tr>
            `;
        });

        tbody.innerHTML = rows;
        animateAppTableBody(tbody, 'sync-history-table-wrap');

        renderAppPagination({
            total,
            currentPage: this.currentPage,
            limit: this.pageSize,
            onPageChange: (page) => {
                this.currentPage = page;
                this.loadSyncHistory();
            },
        });
    }

    /**
     * 显示同步历史详情（移动端点击行）
     */
    async showSyncHistoryDetail(recordId) {
        try {
            const result = await apiFetch(`/api/records/${recordId}`);
            if (result.status !== 'success' || !result.data) {
                throw new Error('记录不存在');
            }

            const record = result.data;
            const content = document.getElementById('sync-history-detail-content');
            if (!content) return;

            const message = this.escapeHtml(record.message || '—');
            content.innerHTML = `
                <div class="row">
                    <div class="col-md-6">
                        <strong>类型:</strong> ${renderMediaTypeBadge(record.media_type)}
                    </div>
                    <div class="col-md-6">
                        <strong>时间:</strong> ${formatDate(record.timestamp)}
                    </div>
                </div>
                <div class="row mt-2">
                    <div class="col-md-6">
                        <strong>标题:</strong> ${this.escapeHtml(record.bgm_title || record.title || '—')}
                    </div>
                    <div class="col-md-6">
                        <strong>季/集:</strong> S${String(record.season).padStart(2, '0')}E${String(record.episode).padStart(2, '0')}
                    </div>
                </div>
                <div class="row mt-2">
                    <div class="col-md-6">
                        <strong>状态:</strong> ${renderSyncStatusBadge(record.status)}
                    </div>
                    <div class="col-md-6">
                        <strong>来源:</strong> ${renderSourceBadge(record.source)}
                    </div>
                </div>
                <div class="row mt-2">
                    <div class="col-12">
                        <strong>消息:</strong>
                        <div class="mt-1 text-break">${message}</div>
                    </div>
                </div>
            `;

            if (this.syncHistoryDetailModal) {
                this.syncHistoryDetailModal.show();
            }
        } catch (error) {
            console.error('加载同步历史详情失败:', error);
            this.showNotification('加载同步历史详情失败', 'danger');
        }
    }

    /**
     * 保存配置
     */
    async saveConfig() {
        const form = document.getElementById('sync-config-form');
        const formData = new FormData(form);

        const config = {
            enabled: formData.get('enabled') === 'on',
            sync_interval: formData.get('sync_interval'),
            sync_filter_enabled: formData.get('sync_filter_enabled') === 'on'
        };

        try {
            const result = await apiFetch('/api/trakt/config', {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify(config)
            });

            this.showNotification('同步配置保存成功', 'success');
            this.updateConfigDisplay(result)
        } catch (error) {
            console.error('保存配置失败:', error);
            this.showNotification(`保存配置失败: ${error.message}`, 'danger');
        }
    }

    /**
     * 保存 API 配置
     */
    async saveApiConfig() {
        const form = document.getElementById('api-config-form');
        const formData = new FormData(form);

        const apiConfig = {
            client_id: formData.get('client_id') || '',
            client_secret: formData.get('client_secret') || '',
            clear_client_secret: formData.get('clear_client_secret') === 'on',
            redirect_uri: formData.get('redirect_uri') || 'http://localhost:8000/api/trakt/auth/callback'
        };

        try {
            await apiFetch('/api/trakt/config/api', {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify(apiConfig)
            });

            this.showNotification('API 配置保存成功', 'success');
            // 更新配置显示
            this.loadConfig();
        } catch (error) {
            console.error('保存 API 配置失败:', error);
            this.showNotification(`保存 API 配置失败: ${error.message}`, 'danger');
        }
    }

    /**
     * 触发手动同步
     */
    async triggerManualSync(fullSync = false) {
        try {
            // 获取用户ID（从配置中）
            const config = await apiFetch('/api/trakt/config');
            const user_id = config.user_id || 'default_user';

            const result = await apiFetch('/api/trakt/sync/manual', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    user_id: user_id,
                    full_sync: fullSync
                })
            });

            this.showNotification(`同步任务已提交: ${result.message}`, 'success');

            // 刷新状态
            setTimeout(() => {
                this.loadSyncStatus();
            }, 1000);

        } catch (error) {
            console.error('触发同步失败:', error);
            this.showNotification(`触发同步失败: ${error.message}`, 'danger');
        }
    }

    /**
     * 断开 Trakt 连接
     */
    async disconnectTrakt() {
        const confirmed = await window.appConfirm({
            title: '断开 Trakt 连接',
            message: '断开后需要重新授权才能继续同步，确定要断开吗？',
            confirmText: '断开连接',
            cancelText: '取消',
            danger: true
        });
        if (!confirmed) {
            return;
        }

        try {
            const result = await apiFetch('/api/trakt/disconnect', {
                method: 'DELETE'
            });

            this.showNotification(result.message, 'success');

            // 刷新配置
            setTimeout(() => {
                this.loadConfig();
            }, 1000);

        } catch (error) {
            console.error('断开连接失败:', error);
            this.showNotification(`断开连接失败: ${error.message}`, 'danger');
        }
    }

    /**
     * 显示授权模态框
     */
    showAuthModal() {
        const modal = new bootstrap.Modal(document.getElementById('authModal'));
        this.showAuthStep(1);
        modal.show();
    }

    /**
     * 显示授权步骤
     */
    showAuthStep(step) {
        // 隐藏所有步骤
        document.getElementById('auth-step-1').classList.add('d-none');
        document.getElementById('auth-step-2').classList.add('d-none');
        document.getElementById('auth-step-3').classList.add('d-none');
        document.getElementById('auth-step-error').classList.add('d-none');

        // 显示指定步骤
        document.getElementById(`auth-step-${step}`).classList.remove('d-none');
    }

    /**
     * 开始授权流程
     */
    async startAuthProcess() {
        this._authSuccessHandled = false;
        this._setAuthBusy(true);
        try {
            this.showAuthStep(2);

            // 获取用户ID（从配置中或使用默认）
            const config = await apiFetch('/api/trakt/config');
            const user_id = config.user_id || 'default_user';

            // 初始化授权
            const authData = await apiFetch('/api/trakt/auth/init', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    user_id: user_id
                })
            });

            // 打开授权窗口
            this.authWindow = window.open(
                authData.auth_url,
                'Trakt Auth',
                'width=600,height=700,scrollbars=yes'
            );

            if (!this.authWindow) {
                throw new Error('无法打开授权窗口，请允许本站弹出窗口后重试');
            }

            // 开始轮询授权状态
            this.startAuthPolling(authData.state);

        } catch (error) {
            console.error('启动授权失败:', error);
            this.showAuthError(error.message);
        }
    }

    /**
     * 开始轮询授权状态
     */
    startAuthPolling(_state) {
        // 新一轮授权开始，允许消费一次成功事件
        this._authSuccessHandled = false;
        // 清理现有轮询
        if (this.authPollInterval) {
            clearInterval(this.authPollInterval);
        }
        if (this.authTimeout) {
            clearTimeout(this.authTimeout);
            this.authTimeout = null;
        }

        let pollCount = 0;
        let closedChecks = 0; // 授权窗口连续被检测到已关闭的次数
        const maxPolls = 60; // 最多轮询5分钟（每5秒一次）

        this.authPollInterval = setInterval(async () => {
            pollCount++;

            try {
                // 先查后端状态：窗口关闭后授权结果可能晚一步落库，多等两轮再判失败
                const isAuthorized = await this.checkAuthStatus();
                if (isAuthorized) {
                    this.handleAuthSuccess();
                    return;
                }

                if (this.authWindow && this.authWindow.closed) {
                    closedChecks += 1;
                    const hint = document.getElementById('auth-wait-hint');
                    if (hint) {
                        hint.textContent = '授权窗口已关闭，正在确认授权结果…';
                    }
                    if (closedChecks >= 3) {
                        // 连续三次（约 15 秒）窗口已关且后端仍未连接：及时报错，不拖满 5 分钟
                        this.showAuthError(
                            '授权窗口已关闭，未检测到授权结果；如果刚在 Trakt 完成授权，请稍候刷新页面'
                        );
                        return;
                    }
                } else {
                    closedChecks = 0;
                }

                // 如果超过最大轮询次数，停止轮询
                if (pollCount >= maxPolls) {
                    this.showAuthError(
                        this.authWindow && this.authWindow.closed
                            ? '授权超时或窗口已关闭，请检查是否授权成功'
                            : '授权超时，请重试'
                    );
                }

            } catch (error) {
                console.error('轮询授权状态失败:', error);
                this.showAuthError(error.message);
            }
        }, 5000); // 每5秒轮询一次

        // 兜底超时：轮询请求卡住时也能结束等待
        this.authTimeout = setTimeout(() => {
            if (this.authPollInterval) {
                this.showAuthError('授权超时，请重试');
            }
        }, 300000); // 5分钟超时
    }

    /**
     * 收尾授权流程：停止轮询/超时计时、关掉授权窗口、复位按钮与等待提示。
     * 取消按钮、弹窗关闭（Esc/遮罩/×）与授权成功都会走到这里，可重复调用。
     */
    cleanupAuthFlow() {
        if (this.authPollInterval) {
            clearInterval(this.authPollInterval);
            this.authPollInterval = null;
        }
        if (this.authTimeout) {
            clearTimeout(this.authTimeout);
            this.authTimeout = null;
        }
        if (this.authWindow && !this.authWindow.closed) {
            this.authWindow.close();
        }
        this.authWindow = null;
        this._setAuthBusy(false);
    }

    /**
     * 取消授权流程
     */
    cancelAuthProcess() {
        this.cleanupAuthFlow();

        // 隐藏模态框（hidden.bs.modal 会再次调用 cleanupAuthFlow，幂等）
        const modal = bootstrap.Modal.getInstance(document.getElementById('authModal'));
        if (modal) {
            modal.hide();
        }
    }

    /**
     * 显示授权错误：停止等待并复位按钮，但保留弹窗展示原因
     */
    showAuthError(message) {
        this.cleanupAuthFlow();
        document.getElementById('auth-error-message').textContent = message;
        this.showAuthStep('error');
    }

    /**
     * 处理来自子窗口的授权成功消息
     */
    handleAuthSuccessFromChildWindow() {
        this.handleAuthSuccess();
    }

    /**
     * 处理授权成功
     */
    handleAuthSuccess() {
        // 同一次授权只消费一次：message、旧弹窗直接调用与轮询可能同时到达
        if (this._authSuccessHandled) {
            console.log('Trakt 授权成功事件已处理，忽略重复通知');
            return;
        }
        this._authSuccessHandled = true;

        // 停止轮询/超时计时与授权窗口，复位按钮态
        this.cleanupAuthFlow();

        // 更新UI
        this.showAuthStep(3);

        // 刷新配置
        setTimeout(() => {
            this.loadConfig();
        }, 1000);

        // 隐藏模态框
        setTimeout(() => {
            const modal = bootstrap.Modal.getInstance(document.getElementById('authModal'));
            if (modal) {
                modal.hide();
            }
        }, 2000);
    }

    /**
     * 检查授权状态
     */
    async checkAuthStatus() {
        try {
            const config = await apiFetch('/api/trakt/config');
            return config.is_connected === true;
        } catch (error) {
            console.error('检查授权状态失败:', error);
            return false;
        }
    }

    /**
     * 格式化日期时间
     */
    formatDate(timestamp) {
        if (!timestamp) return '未知';

        try {
            const date = new Date(timestamp * 1000);
            return date.toLocaleString('zh-CN');
        } catch (e) {
            return '无效时间';
        }
    }

    /**
     * HTML 转义
     */
    escapeHtml(text) {
        if (!text) return '';
        const div = document.createElement('div');
        div.textContent = text;
        return div.innerHTML;
    }
}

// 页面加载完成后初始化
document.addEventListener('DOMContentLoaded', () => {
    new TraktConfigPage();
});

// 全局函数，供旧版子窗口直接调用；走与 postMessage 相同的幂等入口
function handleTraktAuthSuccess() {
    const page = window.traktConfigPage;
    if (page && typeof page.handleAuthSuccessFromChildWindow === 'function') {
        page.handleAuthSuccessFromChildWindow();
    } else if (page && typeof page.loadConfig === 'function') {
        // 兼容只有 loadConfig 的旧页面实现
        page.loadConfig();
        const modal = bootstrap.Modal.getInstance(document.getElementById('authModal'));
        if (modal) {
            modal.hide();
        }
    }
}