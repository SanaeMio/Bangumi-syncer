// 通用 UI 工具 —— HTML 转义、按钮加载态、模态框、防抖节流、表单验证、本地存储、确认对话框

/**
 * 系统是否开启「减少动效」。全站唯一判定入口，别处直接用 matchMedia 判断。
 * CSS 侧的降级规则统一在 static/css/motion.css 的一块媒体查询里。
 */
function prefersReducedMotion() {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function escapeHtml(text) {
    if (text == null) return '';
    return String(text)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

/**
 * 按钮加载态封装
 *
 * 用法：
 *   const restore = setButtonLoading(btn, '测试中...');
 *   try { ... } finally { restore(); }
 *
 * 或传入 async 函数自动恢复：
 *   await setButtonLoading(btn, '保存中...', async () => { ... });
 *
 * @param {HTMLButtonElement} button 按钮
 * @param {string} [loadingText] 加载态文案，默认仅 spinner
 * @param {Function} [asyncFn] 可选，执行完自动恢复
 * @returns {Function|Promise} restore 函数；若传入 asyncFn 则返回 Promise
 */
function setButtonLoading(button, loadingText, asyncFn) {
    if (!button) return typeof asyncFn === 'function' ? Promise.resolve() : function () {};
    const originalHtml = button.innerHTML;
    const originalDisabled = button.disabled;
    button.disabled = true;
    button.innerHTML = loadingText
        ? '<span class="spinner-border spinner-border-sm me-1" role="status" aria-hidden="true"></span>' + loadingText
        : '<span class="spinner-border spinner-border-sm" role="status" aria-hidden="true"></span>';

    const restore = function () {
        button.disabled = originalDisabled;
        button.innerHTML = originalHtml;
    };

    if (typeof asyncFn === 'function') {
        return Promise.resolve()
            .then(asyncFn)
            .finally(restore);
    }
    return restore;
}

/**
 * 模态框工具：缓存实例，避免重复 new bootstrap.Modal
 *
 * getModal('modalId') 返回缓存的 Modal 实例（不存在则创建）
 * showModal('modalId') 显示模态框
 * hideModal('modalId') 隐藏模态框
 */
const _modalCache = {};

function getModal(modalId) {
    if (!_modalCache[modalId]) {
        const el = document.getElementById(modalId);
        if (!el) return null;
        _modalCache[modalId] = bootstrap.Modal.getOrCreateInstance(el);
    }
    return _modalCache[modalId];
}

function showModal(modalId) {
    const modal = getModal(modalId);
    if (modal) modal.show();
    return modal;
}

function hideModal(modalId) {
    const el = document.getElementById(modalId);
    // 弹窗里的 app-select 是 Bootstrap Dropdown。先收起再 hide，
    // 否则 Dropdown 与 Modal 抢 body/scrollbar，`.show` 可能一直不掉。
    if (el && window.bootstrap && window.bootstrap.Dropdown) {
        el.querySelectorAll('[data-bs-toggle="dropdown"]').forEach(function (btn) {
            const dropdown = bootstrap.Dropdown.getInstance(btn);
            if (dropdown) dropdown.hide();
        });
    }
    const modal = getModal(modalId);
    if (!modal) return modal;
    // 打开过渡期间 Bootstrap 会忽略 hide()（_isTransitioning 为真）：
    // 保存接口返回很快时等 shown 事件后再关，避免弹窗卡在打开状态
    if (el && modal._isTransitioning && modal._isShown) {
        el.addEventListener(
            'shown.bs.modal',
            function () {
                modal.hide();
            },
            { once: true }
        );
        return modal;
    }
    modal.hide();
    return modal;
}

/**
 * 列表页加载态：把表格容器切到 loading 态，由 table-utils.js 的 setAppTableLoading 实现。
 * 各列表页的 showLoading 曾各自内联一份，只差表格容器 id；这里统一接收 wrapId。
 * @param {boolean} show 是否显示加载态
 * @param {string} wrapId 表格容器 id
 */
function showLoading(show, wrapId) {
    if (typeof setAppTableLoading === 'function') {
        setAppTableLoading(show, wrapId);
    }
}

/**
 * 重置筛选控件并触发一次重新加载。
 * @param {Array<string|{id: string, value: string}>} fields 要重置的控件 id，或 id + 重置值
 * @param {Function} [onReset] 重置完成后的回调（通常是加载第一页）
 */
function clearFilters(fields, onReset) {
    (fields || []).forEach(function (field) {
        var id = typeof field === 'string' ? field : field.id;
        var value = typeof field === 'string' ? '' : (field.value || '');
        var el = document.getElementById(id);
        if (el) el.value = value;
    });
    if (typeof onReset === 'function') onReset();
}

// 防抖函数
function debounce(func, wait, immediate) {
    let timeout;
    return function executedFunction(...args) {
        const later = () => {
            timeout = null;
            if (!immediate) func(...args);
        };
        const callNow = immediate && !timeout;
        clearTimeout(timeout);
        timeout = setTimeout(later, wait);
        if (callNow) func(...args);
    };
}

// 节流函数
function throttle(func, limit) {
    let inThrottle;
    return function() {
        const args = arguments;
        const context = this;
        if (!inThrottle) {
            func.apply(context, args);
            inThrottle = true;
            setTimeout(() => inThrottle = false, limit);
        }
    };
}

// 加载状态管理
class LoadingManager {
    constructor() {
        this.loadingCount = 0;
        this.loadingElement = null;
    }

    show(element = null) {
        this.loadingCount++;
        if (element) {
            this.loadingElement = element;
            element.style.display = 'block';
        }
        document.body.style.cursor = 'wait';
    }

    hide(element = null) {
        this.loadingCount = Math.max(0, this.loadingCount - 1);
        if (this.loadingCount === 0) {
            document.body.style.cursor = 'default';
            if (element) {
                element.style.display = 'none';
            } else if (this.loadingElement) {
                this.loadingElement.style.display = 'none';
                this.loadingElement = null;
            }
        }
    }
}

const loadingManager = new LoadingManager();

// 表单验证
class FormValidator {
    constructor(form) {
        this.form = form;
        this.errors = {};
    }

    addRule(fieldName, rule, message) {
        if (!this.rules) this.rules = {};
        if (!this.rules[fieldName]) this.rules[fieldName] = [];
        this.rules[fieldName].push({ rule, message });
        return this;
    }

    validate() {
        this.errors = {};
        const formData = new FormData(this.form);

        for (const [fieldName, rules] of Object.entries(this.rules || {})) {
            const value = formData.get(fieldName);

            for (const { rule, message } of rules) {
                if (!rule(value)) {
                    if (!this.errors[fieldName]) this.errors[fieldName] = [];
                    this.errors[fieldName].push(message);
                }
            }
        }

        this.displayErrors();
        return Object.keys(this.errors).length === 0;
    }

    displayErrors() {
        // 清除之前的错误（带 aria-invalid 的字段，不管是本校验器还是别处写的）
        this.form.querySelectorAll('.is-invalid, [aria-invalid]').forEach(el => {
            if (!el.hasAttribute('aria-invalid')) {
                el.classList.remove('is-invalid');
                return;
            }
            el.removeAttribute('aria-invalid');
            this._syncA11y(el, null, null);
        });
        // 上一轮由本校验器生成的反馈（带 data-form-feedback），移除并清掉 aria-describedby
        this.form.querySelectorAll('.invalid-feedback[data-form-feedback]').forEach(el => {
            if (el.id) {
                const owner = this.form.querySelector(`[aria-describedby~="${el.id}"]`);
                if (owner) {
                    const rest = (owner.getAttribute('aria-describedby') || '')
                        .split(/\s+/)
                        .filter(id => id && id !== el.id);
                    if (rest.length) owner.setAttribute('aria-describedby', rest.join(' '));
                    else owner.removeAttribute('aria-describedby');
                    this._syncA11y(owner, null, null);
                }
            }
            el.remove();
        });

        // 显示新错误
        for (const [fieldName, messages] of Object.entries(this.errors)) {
            const field = this.form.querySelector(`[name="${fieldName}"]`);
            if (field) {
                field.classList.add('is-invalid');
                field.setAttribute('aria-invalid', 'true');

                const feedback = document.createElement('div');
                feedback.className = 'invalid-feedback';
                feedback.setAttribute('data-form-feedback', '');
                feedback.setAttribute('role', 'alert');
                const feedbackId = `feedback-${fieldName}`;
                feedback.id = feedbackId;
                feedback.textContent = messages[0];
                field.setAttribute('aria-describedby', feedbackId);
                field.parentNode.appendChild(feedback);
                this._syncA11y(field, true, feedbackId);
            }
        }
    }

    // app-select 把原生 <select> 藏成 aria-hidden，读屏只认它的组合框按钮（select._appSelectAria
    // 是 app-select 挂的入口）。普通字段直接写在原元素上。
    _syncA11y(field, invalid, describedBy) {
        if (!field || typeof field._appSelectAria !== 'function') return;
        field._appSelectAria(invalid, describedBy);
    }
}

// 常用验证规则
const ValidationRules = {
    required: (value) => value && value.trim() !== '',
    email: (value) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value),
    url: (value) => {
        try {
            new URL(value);
            return true;
        } catch {
            return false;
        }
    },
    number: (value) => !isNaN(value) && isFinite(value),
    integer: (value) => Number.isInteger(Number(value)),
    positive: (value) => Number(value) > 0,
    minLength: (min) => (value) => value && value.length >= min,
    maxLength: (max) => (value) => !value || value.length <= max,
    pattern: (regex) => (value) => !value || regex.test(value)
};

// 本地存储管理
class StorageManager {
    static set(key, value) {
        try {
            localStorage.setItem(key, JSON.stringify(value));
        } catch (error) {
            console.error('Failed to save to localStorage:', error);
        }
    }

    static get(key, defaultValue = null) {
        try {
            const item = localStorage.getItem(key);
            return item ? JSON.parse(item) : defaultValue;
        } catch (error) {
            console.error('Failed to read from localStorage:', error);
            return defaultValue;
        }
    }

    static remove(key) {
        try {
            localStorage.removeItem(key);
        } catch (error) {
            console.error('Failed to remove from localStorage:', error);
        }
    }

    static clear() {
        try {
            localStorage.clear();
        } catch (error) {
            console.error('Failed to clear localStorage:', error);
        }
    }
}

// ── tooltip / popover：惰性初始化 ─────────────────────────────────────
// 不再在 DOMContentLoaded 时把整页 [data-bs-toggle="tooltip"] 全扫一遍：
// 配置页有上百个悬浮注释图标，用户未必会悬停，提前构造实例白花内存与启动时间。
// Bootstrap 5.3.0 的 tooltip/popover 默认不提供 data-api（需手动初始化），所以
// 这里挂一组事件委托：首次 hover/focus/click 时再 new bootstrap.Tooltip/Popover。
// `_setListeners()` 在构造时把 bootstrap 自己的监听挂到元素本身，默认 trigger 是
// "hover focus"：focus 走 focusin / focusout，hover 在 Bootstrap 的 EventHandler 里
// 把 mouseenter / mouseleave 映射成原生 mouseover / mouseout（先查 relatedTarget 再处理，
// 等价于只认真正进入 / 离开元素的那一次）。本委托挂在 document 的 capture 阶段，
// 先于元素自身的冒泡监听执行：首次 mouseover / mouseout / focusin / click 进来时 capture
// 先构造实例、把监听挂好，事件继续走到目标元素时新挂的监听就能收到同一次事件，
// 不需要再手工重派发；之后的交互直接走 bootstrap 监听，capture 里发现已有实例就返回。
// （click 也是 capture；构造后事件照样走到元素，click 触发器的 toggle 正常生效。）
var _LAZY_TIP_SELECTOR = '[data-bs-toggle="tooltip"], [data-bs-toggle="popover"]';

function _onLazyTipIntent(event) {
    var target = event.target instanceof Element ? event.target.closest(_LAZY_TIP_SELECTOR) : null;
    if (!target) return;
    if (bootstrap.Tooltip.getInstance(target) || bootstrap.Popover.getInstance(target)) return;
    var kind = target.getAttribute('data-bs-toggle');
    var Ctor = kind === 'popover' ? bootstrap.Popover : bootstrap.Tooltip;
    if (!Ctor) return;
    // 构造时 bootstrap 会把监听挂到 target 上；同一次事件继续传播到 target 时就会触发
    new Ctor(target);
}

// 只挂一次委托监听；capture 阶段先于 Bootstrap 在元素上挂的冒泡监听器。
if (!window.__lazyTipsBound) {
    window.__lazyTipsBound = true;
    document.addEventListener('mouseover', _onLazyTipIntent, true);
    document.addEventListener('mouseout', _onLazyTipIntent, true);
    document.addEventListener('focusin', _onLazyTipIntent, true);
    document.addEventListener('click', _onLazyTipIntent, true);
}

// ── modal 焦点还原 ───────────────────────────────────────────────────
// Bootstrap 5 的 Modal 打开时把焦点交给对话框里的第一个可聚焦元素，关闭后
// 只在未设置 focus 选项时尝试还原到 trigger；通过 `new bootstrap.Modal(el).show()`
// 或从 JS 主动打开的弹窗（行点击、确认框）没有 trigger，焦点会落回 body。
// 这里在每次 show 前记下触发焦点，hide 后再送回去；还原失败则退回 mainContent。
if (!window.__modalFocusBound) {
    window.__modalFocusBound = true;
    var _lastModalFocus = null;

    document.addEventListener('show.bs.modal', function (event) {
        var modal = event.target;
        if (!modal || modal._focusRestoreBound) return;
        modal._focusRestoreBound = true;
        var active = document.activeElement;
        _lastModalFocus = active && active !== document.body ? active : null;

        modal.addEventListener('hide.bs.modal', function () {
            var inner = document.activeElement;
            if (inner && modal.contains(inner) && inner.blur) inner.blur();
        });

        modal.addEventListener('hidden.bs.modal', function () {
            var target = _lastModalFocus;
            _lastModalFocus = null;
            if (target && target.isConnected && target.focus) {
                target.focus({ preventScroll: true });
            }
            var main = document.getElementById('mainContent');
            if (main && document.activeElement === document.body) {
                main.focus({ preventScroll: true });
            }
        });
    });
}

// 页面初始化
document.addEventListener('DOMContentLoaded', function() {
    // 自动关闭提示消息
    const alerts = document.querySelectorAll('.alert');
    alerts.forEach(alert => {
        if (alert.classList.contains('auto-dismiss')) {
            setTimeout(() => {
                alert.classList.remove('show');
                setTimeout(() => {
                    if (alert.parentNode) {
                        alert.parentNode.removeChild(alert);
                    }
                }, 150);
            }, 5000);
        }
    });
});

// ─────────────────────────────────────────────────────────────────────────
// 全局错误捕获：捕获未处理的同步异常与 Promise 拒绝，console.error 记录
// 避免线上 JS 异常静默失败，便于通过浏览器控制台或日志聚合定位
// ─────────────────────────────────────────────────────────────────────────
window.addEventListener('error', function (e) {
    // 忽略跨域脚本错误（无访问权限的 external script，仅能拿到 'Script error.')
    if (e.message && e.message !== 'Script error.') {
        console.error('[未捕获异常]', e.message, e.error || e.filename + ':' + e.lineno);
    }
});

window.addEventListener('unhandledrejection', function (e) {
    const reason = e.reason;
    const msg = reason && (reason.message || reason.toString()) || String(reason);
    console.error('[未处理的 Promise 拒绝]', msg, reason);
});

// 异步确认对话框：优先走站内确认框（appConfirm），无该实现时退回原生 confirm
async function confirmAction(message, callback) {
    const ok = typeof window.appConfirm === 'function'
        ? await window.appConfirm({
            title: '确认操作',
            message: message,
            confirmText: '确认',
            cancelText: '取消'
        })
        : window.confirm(message);
    if (!ok) {
        return false;
    }
    try {
        return await callback();
    } catch (error) {
        console.error('Callback error:', error);
        return false;
    }
}

// ── 统计数字滚动动效 ──────────────────────────────────────────────────
// 首屏从 0 累加，更新从当前显示值补间到新值（reduced-motion 直接落值）。
// 所有数字共用一条 requestAnimationFrame 调度队列，每帧只写 textContent，避免布局抖动。
const statAnimations = new Map();
let statAnimRaf = 0;

function prefersReducedMotionForStats() {
    try {
        if (typeof window.prefersReducedMotion === 'function') {
            return !!window.prefersReducedMotion();
        }
        return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    } catch (error) {
        return false;
    }
}

// 解析 "123" / "1,234" / "1.2K" / "83.3%" / "120ms" 等展示文本；非数字返回 null
function parseStatValue(text) {
    const raw = text == null ? '' : String(text).trim();
    if (!raw) return null;
    const matched = raw.match(/^(-?[\d,]+(?:\.\d+)?)(.*)$/);
    if (!matched) return null;
    const numericPart = matched[1].replace(/,/g, '');
    const num = parseFloat(numericPart);
    if (!isFinite(num)) return null;
    const suffix = matched[2] || '';
    const unit = suffix.charAt(0);
    const multiplier =
        unit === 'K' ? 1e3 : unit === 'M' ? 1e6 : unit === 'B' ? 1e9 : 1;
    const decimals = (numericPart.split('.')[1] || '').length;
    return {
        num: num,
        suffix: suffix,
        multiplier: multiplier,
        decimals: decimals,
        actual: num * multiplier,
    };
}

// 变化幅度越大给的时间越久，但控制在 700–1000ms，肉眼能看清又不拖慢加载
function statAnimationDuration(from, to) {
    const delta = Math.abs(to - from);
    if (delta <= 0) return 700;
    return Math.round(700 + Math.min(300, Math.log10(delta + 1) * 100));
}

function formatStatFrame(value, decimals, suffix) {
    if (decimals > 0) {
        const text = value.toFixed(decimals);
        return (text === '-' + (0).toFixed(decimals) ? (0).toFixed(decimals) : text) + suffix;
    }
    return String(Math.round(value) || 0) + suffix;
}

function cancelStatAnimation(el) {
    if (!el) return;
    statAnimations.delete(el);
    if (statAnimations.size === 0 && statAnimRaf) {
        cancelAnimationFrame(statAnimRaf);
        statAnimRaf = 0;
    }
}

function finishStatAnimations() {
    if (statAnimRaf) {
        cancelAnimationFrame(statAnimRaf);
        statAnimRaf = 0;
    }
    statAnimations.forEach(function (anim) {
        anim.el.textContent = anim.targetText;
    });
    statAnimations.clear();
}

function statAnimTick(now) {
    statAnimRaf = 0;
    if (document.hidden) {
        finishStatAnimations();
        return;
    }
    statAnimations.forEach(function (anim, el) {
        const progress = Math.min(1, (now - anim.startedAt) / anim.duration);
        if (progress >= 1) {
            el.textContent = anim.targetText;
            anim.currentActual = anim.targetActual;
            statAnimations.delete(el);
            return;
        }
        // easeOutCubic：起步就能看到数字变化，收尾平稳停在目标值
        const eased = 1 - Math.pow(1 - progress, 3);
        const actualValue =
            anim.fromActual + (anim.targetActual - anim.fromActual) * eased;
        anim.currentActual = actualValue;
        const text = anim.format
            ? anim.format(actualValue)
            : formatStatFrame(
                actualValue / anim.suffixMultiplier,
                anim.decimals,
                anim.suffix,
            );
        if (text !== anim.lastText) {
            anim.lastText = text;
            el.textContent = text;
        }
    });
    if (statAnimations.size > 0) {
        statAnimRaf = requestAnimationFrame(statAnimTick);
    }
}

function animateStatNumber(el, value, options) {
    if (!el) return;

    const opts = options || {};
    const formatter = typeof opts.format === 'function' ? opts.format : null;
    const nextText = value == null ? '' : String(value);
    const parsedTarget = parseStatValue(nextText);
    if (!parsedTarget) {
        cancelStatAnimation(el);
        el.textContent = nextText;
        return;
    }

    const existing = statAnimations.get(el);
    if (existing && existing.targetText === nextText) return;

    const parsedFrom = parseStatValue(el.textContent);
    const fromActual = existing
        ? existing.currentActual
        : parsedFrom
            ? parsedFrom.actual
            : 0;
    const targetActual = parsedTarget.actual;

    if (prefersReducedMotionForStats() || document.hidden || fromActual === targetActual) {
        cancelStatAnimation(el);
        el.textContent = nextText;
        return;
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
        format: formatter,
    };
    statAnimations.set(el, anim);
    if (!statAnimRaf) {
        statAnimRaf = requestAnimationFrame(statAnimTick);
    }
}

// 按元素 id 更新数字：从当前显示值平滑补间到新值；值没变不动
function setStatValue(id, value, options) {
    const el = document.getElementById(id);
    if (!el) return false;

    const next = value == null ? '' : String(value);
    const existing = statAnimations.get(el);
    if (existing) {
        if (existing.targetText === next) return false;
    } else if (el.textContent === next) {
        return false;
    }
    animateStatNumber(el, value, options);
    return true;
}

window.escapeHtml = escapeHtml;
window.prefersReducedMotion = prefersReducedMotion;
window.animateStatNumber = animateStatNumber;
window.setStatValue = setStatValue;
window.finishStatAnimations = finishStatAnimations;
window.setButtonLoading = setButtonLoading;
window.getModal = getModal;
window.showModal = showModal;
window.hideModal = hideModal;
window.showLoading = showLoading;
window.clearFilters = clearFilters;
window.confirmAction = confirmAction;
window.debounce = debounce;
window.throttle = throttle;
window.loadingManager = loadingManager;
window.FormValidator = FormValidator;
window.ValidationRules = ValidationRules;
window.StorageManager = StorageManager;
