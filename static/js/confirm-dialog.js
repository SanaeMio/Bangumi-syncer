// 统一确认框 —— 替代原生 confirm()，支持危险操作语义、焦点管理与 Promise 结果。
// 用法：
//   const ok = await appConfirm({ title: '忽略候选', message: '…', confirmText: '忽略', danger: false })
// 约定：危险操作初始聚焦「取消」；Esc / 关闭按钮 / 遮罩点击都按取消处理；关闭后焦点回到触发元素。
(function () {
    'use strict';

    var host = null;
    var instance = null;
    var active = null; // { resolve, trigger, settled }
    var lastTrigger = null;

    function ensureHost() {
        if (host) return host;
        host = document.createElement('div');
        host.className = 'modal fade';
        host.id = 'appConfirmModal';
        host.tabIndex = -1;
        host.setAttribute('role', 'dialog');
        host.setAttribute('aria-modal', 'true');
        host.setAttribute('aria-labelledby', 'appConfirmTitle');
        host.setAttribute('aria-describedby', 'appConfirmMessage');
        host.innerHTML =
            '<div class="modal-dialog modal-dialog-centered app-confirm-dialog">' +
                '<div class="modal-content">' +
                    '<div class="modal-header">' +
                        '<h4 class="modal-title" id="appConfirmTitle">确认操作</h4>' +
                        '<button type="button" class="btn-close" aria-label="关闭"></button>' +
                    '</div>' +
                    '<div class="modal-body">' +
                        '<p class="app-confirm-message mb-0" id="appConfirmMessage"></p>' +
                    '</div>' +
                    '<div class="modal-footer">' +
                        '<button type="button" class="btn btn-outline-secondary" id="appConfirmCancel">取消</button>' +
                        '<button type="button" class="btn btn-primary" id="appConfirmOk">确认</button>' +
                    '</div>' +
                '</div>' +
            '</div>';
        document.body.appendChild(host);
        // 遮罩点击也按取消处理：用普通 backdrop，由 hidden.bs.modal 统一 resolve(false)
        instance = bootstrap.Modal.getOrCreateInstance(host, { backdrop: true });

        host.addEventListener('click', function (e) {
            var target = e.target && e.target.closest ? e.target.closest('button') : null;
            if (!target) return;
            if (target.id === 'appConfirmOk') settle(true);
            else if (target.id === 'appConfirmCancel' || target.classList.contains('btn-close')) instance.hide();
        });
        host.addEventListener('shown.bs.modal', function () {
            var focusEl = host.querySelector('#appConfirmCancel');
            if (focusEl) focusEl.focus();
        });
        host.addEventListener('hidden.bs.modal', function () {
            if (active && !active.settled) {
                var cur = active;
                active = null;
                cur.settled = true;
                cur.resolve(false);
            }
            if (lastTrigger && document.contains(lastTrigger) && typeof lastTrigger.focus === 'function') {
                try { lastTrigger.focus({ preventScroll: true }); } catch (err) { /* 忽略 */ }
            }
        });
        return host;
    }

    function settle(result) {
        var cur = active;
        if (!cur || cur.settled) return;
        cur.settled = true;
        active = null;
        instance.hide();
        cur.resolve(result);
    }

    function appConfirm(options) {
        var opts = typeof options === 'string' ? { message: options } : (options || {});
        if (typeof bootstrap === 'undefined') {
            return Promise.resolve(window.confirm(opts.message || '确认操作？'));
        }
        // 新确认请求到来时，未决的旧请求按取消处理，避免遮罩叠加
        if (active && !active.settled) {
            var prev = active;
            active = null;
            prev.settled = true;
            prev.resolve(false);
        }
        var el = ensureHost();
        el.querySelector('#appConfirmTitle').textContent = opts.title || '确认操作';
        el.querySelector('#appConfirmMessage').textContent = opts.message || '';
        var ok = el.querySelector('#appConfirmOk');
        var cancel = el.querySelector('#appConfirmCancel');
        ok.textContent = opts.confirmText || '确认';
        cancel.textContent = opts.cancelText || '取消';
        ok.className = 'btn ' + (opts.danger ? 'btn-danger' : 'btn-primary');
        var trigger = opts.trigger || document.activeElement;
        lastTrigger = trigger;

        return new Promise(function (resolve) {
            active = { resolve: resolve, trigger: trigger, settled: false };
            instance.show();
        });
    }

    window.appConfirm = appConfirm;
})();
