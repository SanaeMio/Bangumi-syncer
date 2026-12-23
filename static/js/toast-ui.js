// 提示与剪贴板 —— 顶部横幅式 Toast 队列与复制到剪贴板工具

(function () {
    'use strict';

    const MAX_ACTIVE = 3;
    const ENTER_CLASS_MS = 400;
    const LEAVE_FALLBACK_MS = 240;

    const TYPE_CONFIG = {
        success: {
            icon: 'bi-check-circle-fill',
            defaultDuration: 3500,
        },
        danger: {
            icon: 'bi-exclamation-circle-fill',
            defaultDuration: 0,
        },
        warning: {
            icon: 'bi-exclamation-triangle-fill',
            defaultDuration: 5000,
        },
        info: {
            icon: 'bi-info-circle-fill',
            defaultDuration: 3500,
        },
    };

    const ToastStack = {
        queue: [],
        active: [],

        _container() {
            let stack = document.getElementById('app-toast-stack');
            if (!stack) {
                stack = document.createElement('div');
                stack.id = 'app-toast-stack';
                document.body.appendChild(stack);
            }
            return stack;
        },

        _show(item) {
            const config = TYPE_CONFIG[item.type] || TYPE_CONFIG.info;
            const el = document.createElement('div');
            el.className = 'app-toast app-toast--' + item.type + ' app-toast--entering';
            el.setAttribute('role', 'alert');
            el.setAttribute('aria-live', 'assertive');

            const icon = document.createElement('span');
            icon.className = 'app-toast__icon';
            const iconEl = document.createElement('i');
            iconEl.className = 'bi ' + config.icon;
            iconEl.setAttribute('aria-hidden', 'true');
            icon.appendChild(iconEl);

            const text = document.createElement('span');
            text.className = 'app-toast__text';
            text.textContent = item.message;

            el.appendChild(icon);
            el.appendChild(text);

            const showClose =
                item.duration === 0 ||
                item.type === 'danger' ||
                item.type === 'warning';
            if (showClose) {
                const closeBtn = document.createElement('button');
                closeBtn.type = 'button';
                closeBtn.className = 'app-toast__close';
                closeBtn.setAttribute('aria-label', '关闭');
                closeBtn.textContent = '×';
                closeBtn.addEventListener('click', function () {
                    ToastStack._dismiss(el);
                });
                el.appendChild(closeBtn);
            }

            this._container().appendChild(el);
            this.active.push(el);

            window.setTimeout(function () {
                el.classList.remove('app-toast--entering');
            }, ENTER_CLASS_MS);

            if (item.duration > 0) {
                el._toastTimer = window.setTimeout(function () {
                    ToastStack._dismiss(el);
                }, item.duration);
            }

            return el;
        },

        _dismiss(el) {
            if (!el || el._toastDismissed) return;
            el._toastDismissed = true;
            if (el._toastTimer) {
                window.clearTimeout(el._toastTimer);
                el._toastTimer = 0;
            }
            el.classList.remove('app-toast--entering');
            el.classList.add('app-toast--leaving');

            const finalize = function () {
                if (el._toastFinalized) return;
                el._toastFinalized = true;
                if (el.parentNode) el.parentNode.removeChild(el);
                const idx = ToastStack.active.indexOf(el);
                if (idx !== -1) ToastStack.active.splice(idx, 1);
                ToastStack._processQueue();
            };

            el.addEventListener('animationend', finalize, { once: true });
            window.setTimeout(finalize, LEAVE_FALLBACK_MS);
        },

        _processQueue() {
            while (this.queue.length > 0) {
                const live = this.active.filter((el) => !el._toastDismissed)
                if (live.length >= MAX_ACTIVE) {
                    // 常驻提示（无自动关闭计时器）不能永久占满队列，
                    // 队列满时让最早的一条常驻提示让位给新提示（如保存失败后的重试成功）
                    const persistent = live.find((el) => !el._toastTimer)
                    if (!persistent) break
                    this._dismiss(persistent)
                }
                const item = this.queue.shift();
                this._show(item);
            }
        },

        push(message, type, duration) {
            const normalizedType = Object.prototype.hasOwnProperty.call(
                TYPE_CONFIG,
                type
            )
                ? type
                : 'info';
            const config = TYPE_CONFIG[normalizedType];

            let resolvedDuration;
            if (duration === undefined || duration === null) {
                resolvedDuration = config.defaultDuration;
            } else if (!isNaN(Number(duration))) {
                resolvedDuration = Math.max(0, Number(duration));
            } else {
                resolvedDuration = config.defaultDuration;
            }

            this.queue.push({
                message: message === undefined || message === null ? '' : String(message),
                type: normalizedType,
                duration: resolvedDuration,
            });
            this._processQueue();
        },
    };

    // 显示提示消息
    function showAlert(message, type = 'info', duration) {
        ToastStack.push(message, type, duration);
    }

    function dismissToast(el) {
        ToastStack._dismiss(el);
    }

    // 复制到剪贴板
    async function copyToClipboard(text) {
        try {
            await navigator.clipboard.writeText(text);
            showAlert('已复制到剪贴板', 'success', 2000);
        } catch (err) {
            // 备用方法
            const textArea = document.createElement('textarea');
            textArea.value = text;
            document.body.appendChild(textArea);
            textArea.focus();
            textArea.select();
            try {
                document.execCommand('copy');
                showAlert('已复制到剪贴板', 'success', 2000);
            } catch (err) {
                showAlert('复制失败', 'danger');
            }
            document.body.removeChild(textArea);
        }
    }

    window.showAlert = showAlert;
    window.dismissToast = dismissToast;
    window.copyToClipboard = copyToClipboard;
})();
