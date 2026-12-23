/**
 * 即时筛选（桌面改控件即拉取 / 手机底部面板点「应用筛选」才提交）。
 *
 * 页面传入字段、计数规则、chip 文案与提交回调；本模块负责草稿读写、
 * 计数徽章、chip 渲染、底部面板开合与焦点陷阱。
 */
(function (root) {
    var MOBILE_QUERY = '(max-width: 991.98px)';
    var OPEN_CLASS = 'app-filters-open';
    var LOCK_CLASS = 'app-sheet-lock';

    function isMobile() {
        return !!(root.matchMedia && root.matchMedia(MOBILE_QUERY).matches);
    }

    function optionLabel(selectId, value, fallbackLabels) {
        if (!value) return '';
        var select = document.getElementById(selectId);
        if (select && select.options) {
            for (var i = 0; i < select.options.length; i++) {
                if (select.options[i].value === value) {
                    return String(select.options[i].textContent || '').trim();
                }
            }
        }
        if (fallbackLabels && fallbackLabels[value]) return fallbackLabels[value];
        return String(value);
    }

    function sameState(a, b, keys) {
        var left = a || {};
        var right = b || {};
        return keys.every(function (key) {
            return (left[key] || '') === (right[key] || '');
        });
    }

    function fieldValue(field, state) {
        var raw = state && state[field.key] != null ? state[field.key] : (field.empty || '');
        return field.normalize ? field.normalize(raw) : raw;
    }

    function readControls(fields) {
        var out = {};
        fields.forEach(function (field) {
            var el = document.getElementById(field.id);
            var raw = el ? el.value : (field.empty || '');
            if (field.trim) raw = String(raw == null ? '' : raw).trim();
            out[field.key] = field.normalize ? field.normalize(raw) : (raw || '');
        });
        return out;
    }

    function writeControls(fields, state) {
        fields.forEach(function (field) {
            var el = document.getElementById(field.id);
            if (!el) return;
            el.value = fieldValue(field, state);
        });
    }

    function countActive(fields, state) {
        var safe = state || {};
        var count = 0;
        fields.forEach(function (field) {
            if (field.isActive) {
                if (field.isActive(safe[field.key], safe)) count += 1;
            } else if (safe[field.key]) {
                count += 1;
            }
        });
        return count;
    }

    function updateSheetCounts(options, count) {
        var sheetCount = document.getElementById(options.countId);
        if (sheetCount) {
            sheetCount.textContent = String(count);
            sheetCount.classList.toggle('is-hidden', count === 0);
        }
        var trigger = document.getElementById(options.triggerId);
        if (trigger) {
            trigger.setAttribute(
                'aria-label',
                count ? ('打开筛选面板，当前 ' + count + ' 个条件已生效') : '打开筛选面板'
            );
        }
    }

    function renderChips(options, chips) {
        var box = document.getElementById(options.chipsId);
        if (!box) return;
        if (!chips || !chips.length) {
            box.innerHTML = '';
            box.classList.add('is-hidden');
            return;
        }
        var html = chips.map(function (chip) {
            var label = escapeHtml(chip.label);
            return '<button type="button" class="app-active-chip" data-filter-key="' + chip.key + '" ' +
                'aria-label="移除已生效条件：' + label + '" title="移除该条件">' +
                '<span class="app-active-chip__label">' + label + '</span>' +
                '<i class="bi bi-x-lg" aria-hidden="true"></i></button>';
        }).join('');
        if (chips.length > 1) {
            html += '<button type="button" class="app-active-clear" data-filter-key="all">清除全部</button>';
        }
        box.innerHTML = html;
        box.classList.remove('is-hidden');
    }

    function sheetFocusable(card) {
        var nodes = card.querySelectorAll(
            'a[href], button:not([disabled]):not([tabindex="-1"]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        );
        var out = [];
        for (var i = 0; i < nodes.length; i++) {
            if (nodes[i].offsetParent !== null) out.push(nodes[i]);
        }
        return out;
    }

    function emptyFrom(fields) {
        var state = {};
        fields.forEach(function (field) {
            state[field.key] = field.empty || '';
        });
        return state;
    }

    function create(options) {
        var fields = options.fields || [];
        var keys = fields.map(function (field) { return field.key; });
        var committed = options.initialState ? Object.assign({}, options.initialState) : emptyFrom(fields);
        var prevFocus = null;
        var onSheetKeydown = null;

        function getDraft() {
            return readControls(fields);
        }

        function writeDraft(state) {
            writeControls(fields, state);
            if (options.afterWrite) options.afterWrite(state);
        }

        function syncSheetCounts(state) {
            updateSheetCounts(options, countActive(fields, state));
        }

        function updateUI() {
            syncSheetCounts(committed);
            renderChips(options, options.chips ? options.chips(committed) : []);
            if (options.afterUpdate) options.afterUpdate(committed);
        }

        function commitDraft() {
            var draft = getDraft();
            var changed = !sameState(draft, committed, keys);
            committed = draft;
            updateUI();
            if (!changed) return false;
            if (options.onCommit) options.onCommit(committed);
            return true;
        }

        function onControlChange() {
            var draft = getDraft();
            writeDraft(draft);
            if (isMobile()) {
                syncSheetCounts(draft);
                return;
            }
            commitDraft();
        }

        function apply() {
            var wasMobile = isMobile();
            var changed = commitDraft();
            if (wasMobile) closeSheet({ restoreFocus: true });
            return changed;
        }

        function isOpen() {
            return document.body.classList.contains(OPEN_CLASS);
        }

        function closeSheet(opts) {
            var settings = opts || {};
            if (!isOpen()) return;
            document.body.classList.remove(OPEN_CLASS, LOCK_CLASS);
            var card = document.getElementById(options.cardId);
            var trigger = document.getElementById(options.triggerId);
            if (trigger) trigger.setAttribute('aria-expanded', 'false');
            if (card) {
                card.setAttribute('role', 'region');
                card.removeAttribute('aria-modal');
                card.setAttribute('aria-label', options.regionLabel || '筛选条件');
            }
            if (onSheetKeydown) {
                document.removeEventListener('keydown', onSheetKeydown, true);
            }
            var prev = prevFocus;
            prevFocus = null;
            if (settings.restoreFocus === false) return;
            var target = prev && document.contains(prev) ? prev : trigger;
            if (target) {
                setTimeout(function () {
                    if (!isOpen()) target.focus({ preventScroll: true });
                }, 0);
            }
        }

        function cancelSheet() {
            if (!isOpen()) return;
            writeDraft(committed);
            syncSheetCounts(committed);
            closeSheet({ restoreFocus: true });
        }

        onSheetKeydown = function (event) {
            if (!isOpen()) return;
            if (event.key === 'Escape') {
                event.preventDefault();
                event.stopPropagation();
                cancelSheet();
                return;
            }
            if (event.key !== 'Tab') return;
            var card = document.getElementById(options.cardId);
            if (!card) return;
            var focusables = sheetFocusable(card);
            if (!focusables.length) return;
            var first = focusables[0];
            var last = focusables[focusables.length - 1];
            if (event.shiftKey) {
                if (document.activeElement === first || !card.contains(document.activeElement)) {
                    event.preventDefault();
                    last.focus();
                }
            } else if (document.activeElement === last) {
                event.preventDefault();
                first.focus();
            }
        };

        function openSheet() {
            if (!isMobile() || isOpen()) return;
            var card = document.getElementById(options.cardId);
            var trigger = document.getElementById(options.triggerId);
            if (!card) return;
            prevFocus = document.activeElement instanceof HTMLElement ? document.activeElement : trigger;
            writeDraft(committed);
            syncSheetCounts(committed);
            document.body.classList.add(OPEN_CLASS, LOCK_CLASS);
            if (trigger) trigger.setAttribute('aria-expanded', 'true');
            card.setAttribute('role', 'dialog');
            card.setAttribute('aria-modal', 'true');
            card.setAttribute('aria-label', options.regionLabel || '筛选条件');
            document.addEventListener('keydown', onSheetKeydown, true);
            var firstFocus = options.firstFocusId ? document.getElementById(options.firstFocusId) : null;
            setTimeout(function () {
                if (isOpen()) (firstFocus || card).focus({ preventScroll: true });
            }, 80);
        }

        function onBreakpointChange(event) {
            if (event.matches) return;
            if (!isOpen()) return;
            writeDraft(committed);
            syncSheetCounts(committed);
            closeSheet({ restoreFocus: false });
        }

        function onChipClick(event) {
            var button = event.target && event.target.closest
                ? event.target.closest('[data-filter-key]')
                : null;
            if (!button) return;
            var key = button.dataset.filterKey;
            if (key === 'all') {
                if (options.onClearAll) options.onClearAll();
                return;
            }
            if (options.onChipRemove) {
                options.onChipRemove(key, committed);
                return;
            }
            var field = null;
            for (var i = 0; i < fields.length; i++) {
                if (fields[i].key === key) {
                    field = fields[i];
                    break;
                }
            }
            if (!field) return;
            var next = Object.assign({}, committed);
            next[key] = field.empty || '';
            writeDraft(next);
            committed = next;
            updateUI();
            if (options.onCommit) options.onCommit(committed);
        }

        function bind() {
            fields.forEach(function (field) {
                if (field.bindChange === false) return;
                var el = document.getElementById(field.id);
                if (el) el.addEventListener('change', onControlChange);
            });
            var chipsBox = document.getElementById(options.chipsId);
            if (chipsBox) chipsBox.addEventListener('click', onChipClick);
            var trigger = document.getElementById(options.triggerId);
            if (trigger) {
                trigger.addEventListener('click', function () { openSheet(); });
            }
            var backdrop = document.getElementById(options.backdropId);
            if (backdrop) {
                backdrop.addEventListener('click', function () { cancelSheet(); });
            }
            var card = document.getElementById(options.cardId);
            var closeBtn = card && card.querySelector('.app-live-filter__close');
            if (closeBtn) {
                closeBtn.addEventListener('click', function () { cancelSheet(); });
            }
            if (!root.matchMedia) return;
            var mq = root.matchMedia(MOBILE_QUERY);
            if (typeof mq.addEventListener === 'function') {
                mq.addEventListener('change', onBreakpointChange);
            } else if (typeof mq.addListener === 'function') {
                mq.addListener(onBreakpointChange);
            }
        }

        return {
            isMobile: isMobile,
            getDraft: getDraft,
            writeDraft: writeDraft,
            getCommitted: function () { return committed; },
            setCommitted: function (state) { committed = state; },
            emptyState: function () { return emptyFrom(fields); },
            same: function (a, b) { return sameState(a, b, keys); },
            updateUI: updateUI,
            updateSheetCounts: syncSheetCounts,
            commitDraft: commitDraft,
            onControlChange: onControlChange,
            apply: apply,
            openSheet: openSheet,
            closeSheet: closeSheet,
            cancelSheet: cancelSheet,
            isOpen: isOpen,
            bind: bind,
        };
    }

    root.AppFilter = {
        MOBILE_QUERY: MOBILE_QUERY,
        isMobile: isMobile,
        optionLabel: optionLabel,
        sameState: sameState,
        create: create,
    };
})(typeof window !== 'undefined' ? window : this);
