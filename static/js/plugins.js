(function () {
    'use strict';

    var cats = {
        data_source: '数据源',
        matcher: '匹配增强',
        notifier: '通知渠道',
        dashboard: '看板视图',
        utility: '实用工具',
        mcp: 'AI 扩展'
    };
    var catOrder = ['data_source', 'matcher', 'notifier', 'dashboard', 'utility', 'mcp'];
    var currentCat = '';
    var items = [];
    var marketItems = [];
    var marketError = '';
    var marketTopic = 'bangumi-syncer-plugin';
    var marketLoaded = false;
    var permissionLabels = {};
    var boardPainted = false;
    var toggling = {};
    var boardStoreKey = 'bgs.pluginBoard';
    var paneTimer = 0;
    var catThumbReady = false;
    var catThumbTimer = 0;

    function toast(msg, type) {
        if (typeof window.showToast === 'function') window.showToast(msg, type || 'info');
    }

    function applyNav(nav) {
        if (nav && window.SidebarNav && typeof window.SidebarNav.syncItems === 'function') {
            window.SidebarNav.syncItems(nav);
        }
    }

    function escapeHtml(value) {
        return String(value).replace(/[&<>"']/g, function (ch) {
            return ({
                '&': '&amp;',
                '<': '&lt;',
                '>': '&gt;',
                '"': '&quot;',
                "'": '&#39;'
            })[ch];
        });
    }

    function hrefFor(path) {
        if (!path) return '';
        if (path.charAt(0) !== '/') return path;
        return typeof window.appUrl === 'function' ? window.appUrl(path) : path;
    }

    function authorsOf(item) {
        if (Array.isArray(item.authors) && item.authors.length) return item.authors;
        if (typeof item.author === 'string' && item.author) return [item.author];
        return [];
    }

    function authorLine(item) {
        var names = authorsOf(item);
        if (item.author_label) return item.author_label;
        if (!names.length) return '';
        if (names.length <= 2) return names.join('、');
        return names.slice(0, 2).join('、') + ' 等' + (names.length - 2) + '人';
    }

    function logoSrc() {
        return typeof window.appUrl === 'function'
            ? window.appUrl('/static/apple-touch-icon.png')
            : '/static/apple-touch-icon.png';
    }

    function iconHtml(item) {
        var url = item.icon_url || '';
        var custom = url && url.charAt(0) === '/' && url.charAt(1) !== '/';
        var src = custom
            ? (typeof window.appUrl === 'function' ? window.appUrl(url) : url)
            : logoSrc();
        return '<div class="plugin-icon"><img class="plugin-icon__img' +
            (custom ? '' : ' is-logo') + '" alt="" src="' + escapeHtml(src) + '"></div>';
    }

    function originHtml(item) {
        var builtin = item.origin === 'builtin';
        return '<span class="plugin-origin' + (builtin ? ' is-builtin' : '') + '">' +
            escapeHtml(item.origin_label || (builtin ? '内置' : '社区')) + '</span>';
    }

    function searchQuery() {
        var el = document.getElementById('pluginSearch');
        return el ? (el.value || '').trim().toLowerCase() : '';
    }

    function rememberBoard() {
        try {
            sessionStorage.setItem(boardStoreKey, JSON.stringify({
                q: document.getElementById('pluginSearch')
                    ? (document.getElementById('pluginSearch').value || '')
                    : '',
                cat: currentCat,
                y: window.scrollY || 0,
                restore: 1
            }));
        } catch (e) { /* ignore */ }
    }

    function applyPluginQuery() {
        try {
            var params = new URLSearchParams(window.location.search || '');
            var cat = params.get('cat') || '';
            if (cat) currentCat = cat;
        } catch (e) { /* ignore */ }
    }

    function maybeOpenMarketTab() {
        try {
            var params = new URLSearchParams(window.location.search || '');
            if (params.get('tab') !== 'market') return;
            var btn = document.querySelector('.plugins-switch__btn[data-tab="market"]');
            if (btn) btn.click();
        } catch (e) { /* ignore */ }
    }

    function consumeBoard() {
        try {
            var raw = sessionStorage.getItem(boardStoreKey);
            if (!raw) return null;
            var st = JSON.parse(raw);
            if (!st || !st.restore) return null;
            st.restore = 0;
            sessionStorage.setItem(boardStoreKey, JSON.stringify(st));
            return st;
        } catch (e) {
            return null;
        }
    }

    function configHref(item) {
        return item.config_url || '';
    }

    function cardMeta(item) {
        var byline = authorLine(item);
        var allAuthors = authorsOf(item).join('、');
        return (
            iconHtml(item) +
            '<div class="plugin-card__who">' +
            '<div class="plugin-card__name">' + escapeHtml(item.name || item.id || '') + '</div>' +
            '<div class="plugin-card__by">' + originHtml(item) +
            (item.version
                ? '<span class="plugin-card__dot" aria-hidden="true">·</span>' +
                    '<span>v' + escapeHtml(item.version) + '</span>'
                : '') +
            (item.stars != null
                ? '<span class="plugin-card__dot" aria-hidden="true">·</span>' +
                    '<span>★ ' + escapeHtml(String(item.stars)) + '</span>'
                : '') +
            (byline
                ? '<span class="plugin-card__dot" aria-hidden="true">·</span>' +
                    '<span class="plugin-card__byline" title="' + escapeHtml(allAuthors) + '">' +
                    escapeHtml(byline) + '</span>'
                : '') +
            '</div></div>'
        );
    }

    function cardHtml(item, index) {
        var enabled = !!item.enabled;
        var cfg = configHref(item);
        var name = item.name || item.id || '';
        return (
            '<article class="card shadow-sm plugin-card' + (enabled ? '' : ' is-off') +
            '" data-id="' + escapeHtml(item.id) +
            '" tabindex="0" style="--i:' + index +
            '" title="查看详情" aria-label="查看「' + escapeHtml(name) + '」详情">' +
            '<div class="card-body plugin-card__body">' +
            '<div class="plugin-card__top">' +
            cardMeta(item) +
            '<div class="plugin-card__acts">' +
            '<div class="form-check form-switch plugin-switch m-0">' +
            '<input class="form-check-input" type="checkbox" role="switch" data-act="toggle"' +
            (enabled ? ' checked' : '') +
            ' aria-checked="' + (enabled ? 'true' : 'false') +
            '" aria-label="' + (enabled ? '停用' : '启用') + ' ' +
            escapeHtml(name) + '"></div></div></div>' +
            '<p class="plugin-card__sum">' + escapeHtml(item.description || '') + '</p>' +
            (cfg
                ? '<div class="plugin-card__foot">' +
                    '<a class="btn btn-sm btn-outline-secondary plugin-card__cfg" href="' +
                    escapeHtml(hrefFor(cfg)) + '" data-act="config">配置</a></div>'
                : '') +
            '</div></article>'
        );
    }

    function marketCardHtml(item, index) {
        var source = item.homepage || item.source_spec || '';
        return (
            '<article class="card shadow-sm plugin-card" data-source="' +
            escapeHtml(item.source_spec || source) +
            '" tabindex="0" style="--i:' + index + '">' +
            '<div class="card-body plugin-card__body">' +
            '<div class="plugin-card__top">' + cardMeta(item) + '</div>' +
            '<p class="plugin-card__sum">' + escapeHtml(item.description || '暂无简介') + '</p>' +
            '<div class="plugin-card__foot">' +
            '<button type="button" class="btn btn-sm btn-primary" data-act="install">安装</button>' +
            '</div></div></article>'
        );
    }

    function filteredItems() {
        var q = searchQuery();
        return items.filter(function (item) {
            if (currentCat && item.category !== currentCat) return false;
            if (!q) return true;
            var hay = (item.name + item.description + item.id + authorsOf(item).join(' '))
                .toLowerCase();
            return hay.indexOf(q) >= 0;
        });
    }

    function sortCards(rows) {
        return rows.slice().sort(function (a, b) {
            if (!!a.enabled !== !!b.enabled) return a.enabled ? -1 : 1;
            return String(a.name || '').localeCompare(String(b.name || ''), 'zh');
        });
    }

    function motionOk() {
        return !(window.matchMedia &&
            window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    }

    function swapPanes(fromEl, toEl) {
        if (!toEl || fromEl === toEl) return;
        if (paneTimer) {
            window.clearTimeout(paneTimer);
            paneTimer = 0;
        }
        if (fromEl) fromEl.classList.remove('is-enter', 'is-leave');
        toEl.classList.remove('is-enter', 'is-leave');
        var stage = document.getElementById('pluginsStage');
        if (!fromEl || !motionOk()) {
            if (fromEl) fromEl.classList.add('d-none');
            toEl.classList.remove('d-none');
            if (stage) {
                stage.style.height = '';
                stage.classList.remove('is-swap');
            }
            return;
        }
        var fromH = fromEl.getBoundingClientRect().height;
        if (stage) {
            stage.style.height = fromH + 'px';
            stage.classList.add('is-swap');
        }
        toEl.classList.remove('d-none');
        toEl.classList.add('is-enter');
        var toH = toEl.getBoundingClientRect().height;
        fromEl.classList.add('is-leave');
        requestAnimationFrame(function () {
            requestAnimationFrame(function () {
                if (stage) stage.style.height = toH + 'px';
            });
        });
        paneTimer = window.setTimeout(function () {
            fromEl.classList.add('d-none');
            fromEl.classList.remove('is-leave');
            toEl.classList.remove('is-enter');
            if (stage) {
                stage.style.height = '';
                stage.classList.remove('is-swap');
            }
            paneTimer = 0;
        }, 340);
    }

    function cardRects(root) {
        var map = {};
        if (!root) return map;
        root.querySelectorAll('.plugin-card[data-id]').forEach(function (el) {
            map[el.getAttribute('data-id')] = el.getBoundingClientRect();
        });
        return map;
    }

    function playCardFlip(root, before) {
        if (!root || !before || !motionOk()) return;
        root.querySelectorAll('.plugin-card[data-id]').forEach(function (el) {
            var prev = before[el.getAttribute('data-id')];
            if (!prev) return;
            var now = el.getBoundingClientRect();
            var dx = prev.left - now.left;
            var dy = prev.top - now.top;
            if (!dx && !dy) return;
            el.style.transition = 'none';
            el.style.transform = 'translate(' + dx + 'px, ' + dy + 'px)';
            requestAnimationFrame(function () {
                requestAnimationFrame(function () {
                    el.style.transition = 'transform 0.32s var(--plugin-ease, cubic-bezier(0.22, 1, 0.36, 1))';
                    el.style.transform = '';
                });
            });
            el.addEventListener('transitionend', function onEnd(ev) {
                if (ev.propertyName && ev.propertyName !== 'transform') return;
                el.style.transition = '';
                el.style.transform = '';
                el.removeEventListener('transitionend', onEnd);
            });
        });
    }

    function renderInstalled() {
        var board = document.getElementById('pluginInstalled');
        if (!board) return;
        var before = boardPainted ? cardRects(board) : null;
        var filtered = filteredItems();
        var byCat = {};
        filtered.forEach(function (item) {
            var key = item.category || 'utility';
            (byCat[key] = byCat[key] || []).push(item);
        });
        var html = [];
        var order = catOrder.filter(function (key) { return byCat[key] && byCat[key].length; });
        Object.keys(byCat).forEach(function (key) {
            if (order.indexOf(key) < 0) order.push(key);
        });
        var index = 0;
        order.forEach(function (key) {
            var rows = sortCards(byCat[key]);
            html.push(
                '<section class="plugins-section" data-section="' + escapeHtml(key) + '">' +
                '<div class="plugins-section__head">' +
                '<h2 class="plugins-section__title">' + escapeHtml(cats[key] || key) + '</h2>' +
                '<span class="plugins-section__count">' + rows.length + '</span></div>' +
                '<div class="plugins-grid">' +
                rows.map(function (item) { return cardHtml(item, index++); }).join('') +
                '</div></section>'
            );
        });
        board.innerHTML = html.join('') ||
            '<div class="plugins-hint"><h2>没有符合条件的插件</h2>' +
            '<p>试试清空搜索或换一个分类。</p>' +
            (searchQuery() || currentCat
                ? '<div class="plugins-hint__acts">' +
                    '<button type="button" class="btn btn-sm btn-outline-secondary" data-act="clear-filter">清除筛选</button>' +
                    '</div>'
                : '') +
            '</div>';
        if (boardPainted) {
            board.classList.add('is-ready');
            playCardFlip(board, before);
            board.querySelectorAll('.plugin-card[data-id]').forEach(function (el) {
                if (before && !before[el.getAttribute('data-id')]) {
                    el.classList.add('is-fresh');
                    el.addEventListener('animationend', function onEnd() {
                        el.classList.remove('is-fresh');
                        el.removeEventListener('animationend', onEnd);
                    });
                }
            });
        } else if (motionOk()) {
            window.setTimeout(function () { board.classList.add('is-ready'); }, 520);
        } else {
            board.classList.add('is-ready');
        }
        boardPainted = true;
    }

    function renderMarket() {
        var list = document.getElementById('pluginMarketList');
        var empty = document.getElementById('pluginMarketEmpty');
        if (!list || !empty) return;
        var q = searchQuery();
        var rows = marketItems.filter(function (item) {
            if (!q) return true;
            var hay = ((item.name || '') + (item.description || '') + (item.id || '')).toLowerCase();
            return hay.indexOf(q) >= 0;
        });
        if (rows.length) {
            empty.classList.add('d-none');
            list.innerHTML = '<div class="plugins-grid">' +
                rows.map(function (item, i) { return marketCardHtml(item, i); }).join('') +
                '</div>';
            return;
        }
        list.innerHTML = '';
        empty.classList.remove('d-none');
        if (!marketLoaded) {
            empty.innerHTML = '<h2>正在查找社区插件…</h2><p>按 GitHub 主题检索公开仓库。</p>';
            return;
        }
        if (q && marketItems.length) {
            empty.innerHTML = '<h2>没有符合条件的社区插件</h2><p>试试换个关键词，或点「手动安装」粘贴仓库地址。</p>' +
                '<div class="plugins-hint__acts">' +
                '<button type="button" class="btn btn-sm btn-outline-secondary" data-act="clear-filter">清除筛选</button>' +
                '</div>';
            return;
        }
        if (marketError && !marketItems.length) {
            empty.innerHTML = '<h2>暂时没能自动发现社区插件</h2><p>' +
                escapeHtml(marketError) +
                '。可以点「手动安装」粘贴仓库地址，或在「高级」里填写 GitHub 令牌后再试。</p>';
            return;
        }
        empty.innerHTML = '<h2>还没有公开的社区插件</h2><p>带 GitHub 主题 <code>' +
            escapeHtml(marketTopic) +
            '</code> 的仓库会出现在这里。也可以给自己的仓库加上这个主题，或点「手动安装」。</p>';
    }

    function renderCats() {
        var wrap = document.getElementById('pluginCats');
        if (!wrap) return;
        var present = {};
        items.forEach(function (item) { present[item.category] = true; });
        if (currentCat && !present[currentCat]) currentCat = '';
        var keys = [''].concat(catOrder.filter(function (key) { return present[key]; }));
        var existing = wrap.querySelectorAll('.plugin-chip');
        var same = existing.length === keys.length;
        if (same) {
            existing.forEach(function (el, i) {
                if (el.getAttribute('data-cat') !== keys[i]) same = false;
            });
        }
        if (!same) {
            catThumbReady = false;
            wrap.innerHTML = '<div class="plugins-cats__track">' +
                '<span class="plugins-cats__thumb" aria-hidden="true"></span>' +
                keys.map(function (key) {
                    var label = key ? cats[key] : '全部';
                    return '<button type="button" class="plugin-chip' +
                        (currentCat === key ? ' is-on' : '') +
                        '" data-cat="' + key + '">' + label + '</button>';
                }).join('') +
                '</div>';
        } else {
            existing.forEach(function (el, i) {
                el.classList.toggle('is-on', currentCat === keys[i]);
            });
        }
        requestAnimationFrame(function () {
            requestAnimationFrame(syncCatThumb);
        });
    }

    function syncCatThumb() {
        var wrap = document.getElementById('pluginCats');
        if (!wrap) return;
        var thumb = wrap.querySelector('.plugins-cats__thumb');
        var on = wrap.querySelector('.plugin-chip.is-on');
        wrap.classList.toggle('is-overflow', wrap.scrollWidth > wrap.clientWidth + 1);
        if (!thumb || !on) return;
        var apply = function () {
            thumb.style.width = on.offsetWidth + 'px';
            thumb.style.transform = 'translateX(' + on.offsetLeft + 'px)';
        };
        if (!catThumbReady || !motionOk()) {
            thumb.style.transition = 'none';
            apply();
            void thumb.offsetWidth;
            thumb.style.transition = '';
            catThumbReady = true;
            return;
        }
        apply();
    }

    async function load() {
        var data = await apiFetch('/api/plugins');
        items = data.items || [];
        permissionLabels = data.permission_labels || {};
        if (Array.isArray(data.category_order) && data.category_order.length) {
            catOrder = data.category_order;
        }
        var restored = consumeBoard();
        if (restored) {
            currentCat = restored.cat || '';
            var search = document.getElementById('pluginSearch');
            if (search && restored.q) search.value = restored.q;
        }
        applyPluginQuery();
        renderCats();
        renderInstalled();
        maybeOpenMarketTab();
        if (restored && restored.y) {
            window.requestAnimationFrame(function () {
                window.scrollTo(0, restored.y);
            });
        }
    }

    async function loadMarket() {
        if (marketLoaded) {
            renderMarket();
            return;
        }
        renderMarket();
        try {
            var data = await apiFetch('/api/plugins/marketplace');
            marketItems = data.items || [];
            marketTopic = data.topic || marketTopic;
            marketError = data.error || '';
        } catch (err) {
            marketItems = [];
            marketError = err.message || '拉取目录失败';
        }
        marketLoaded = true;
        renderMarket();
    }

    async function toggle(id, enabled, withDeps) {
        var data = await apiFetch('/api/plugins/' + encodeURIComponent(id) + '/enable', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled: enabled, with_deps: !!withDeps })
        });
        applyNav(data.nav);
        var named = items.find(function (row) { return row.id === id; });
        var label = (named && named.name) || id;
        toast((enabled ? '已启用 ' : '已停用 ') + label);
        await load();
    }

    async function onToggle(id, checkbox) {
        var item = items.find(function (row) { return row.id === id; });
        if (!item || toggling[id]) return;
        var next = checkbox ? !!checkbox.checked : !item.enabled;
        var card = checkbox && checkbox.closest ? checkbox.closest('.plugin-card') : null;
        if (next && item.depends_on && item.depends_on.length) {
            if (!window.confirm('需要同时启用：' + item.depends_on.join('、') + '，继续吗？')) {
                if (checkbox) {
                    checkbox.checked = false;
                    checkbox.setAttribute('aria-checked', 'false');
                }
                return;
            }
        }
        if (checkbox) checkbox.setAttribute('aria-checked', next ? 'true' : 'false');
        if (card) card.classList.add('is-pending');
        toggling[id] = true;
        try {
            await toggle(id, next, !!(next && item.depends_on && item.depends_on.length));
        } catch (err) {
            if (checkbox) {
                checkbox.checked = !next;
                checkbox.setAttribute('aria-checked', next ? 'false' : 'true');
            }
            if (card) card.classList.remove('is-pending');
            toast(err.message, 'error');
        } finally {
            delete toggling[id];
        }
    }

    function fieldInput(fieldMeta, value) {
        var name = escapeHtml(fieldMeta.name || '');
        var type = fieldMeta.type || 'string';
        if (type === 'boolean') {
            return '<div class="form-check form-switch mb-0">' +
                '<input type="checkbox" class="form-check-input" role="switch" data-cfg="' +
                name + '"' + (value ? ' checked' : '') + '></div>';
        }
        if (type === 'object_list') {
            return '<p class="form-text mt-0 mb-2">这项列表由插件自己的配置页维护。</p>';
        }
        if (type === 'textarea' || type === 'json') {
            var text = value;
            if (text && typeof text === 'object') {
                try { text = JSON.stringify(text, null, 2); } catch (e) { text = ''; }
            }
            return '<textarea class="form-control" data-cfg="' + name + '" rows="5">' +
                escapeHtml(text == null ? '' : text) + '</textarea>';
        }
        if (type === 'secret') {
            return '<input class="form-control" type="password" autocomplete="new-password" data-cfg="' +
                name + '" value="" placeholder="已保存则留空">';
        }
        if (type === 'select' && Array.isArray(fieldMeta.options) && fieldMeta.options.length) {
            return '<select class="form-select" data-cfg="' + name + '">' +
                fieldMeta.options.map(function (opt) {
                    var val = opt.value == null ? opt : opt.value;
                    var label = opt.label == null ? val : opt.label;
                    var selected = String(val) === String(value) ? ' selected' : '';
                    return '<option value="' + escapeHtml(val) + '"' + selected + '>' +
                        escapeHtml(label) + '</option>';
                }).join('') + '</select>';
        }
        var readonly = type === 'readonly' || fieldMeta.readonly;
        var inputType = 'text';
        if (type === 'integer' || type === 'number') inputType = 'number';
        else if (type === 'url') inputType = 'url';
        else if (type === 'secret') inputType = 'password';
        var extra = '';
        if (type === 'cron') extra += ' placeholder="分 时 日 月 周"';
        if (type === 'integer') extra += ' step="1"';
        var input = '<input class="form-control" type="' + inputType + '" data-cfg="' + name +
            '" value="' + escapeHtml(value == null ? '' : value) + '"' +
            (readonly ? ' readonly' : '') + extra + '>';
        if (readonly && fieldMeta.copyable) {
            return '<div class="plugins-copy">' + input +
                '<button type="button" class="btn btn-outline-secondary" data-copy>复制</button></div>';
        }
        return input;
    }

    function collectConfig(box, existing) {
        var config = {};
        if (existing && typeof existing === 'object') {
            Object.keys(existing).forEach(function (key) {
                config[key] = existing[key];
            });
        }
        box.querySelectorAll('[data-cfg]').forEach(function (el) {
            var key = el.getAttribute('data-cfg');
            if (el.type === 'checkbox') {
                config[key] = el.checked;
                return;
            }
            config[key] = el.value;
        });
        return config;
    }

    function sheetModal() {
        return window.bootstrap.Modal.getOrCreateInstance(
            document.getElementById('pluginSheetModal')
        );
    }

    function hideBsModal(el) {
        if (!el || !window.bootstrap) return;
        var inst = window.bootstrap.Modal.getOrCreateInstance(el);
        inst.hide();
        // 入场动画期间 hide() 会被忽略，等 shown 后再关
        if (el.classList.contains('show')) {
            el.addEventListener('shown.bs.modal', function () {
                inst.hide();
            }, { once: true });
        }
    }

    function hideSheet() {
        hideBsModal(document.getElementById('pluginSheetModal'));
    }

    function statCell(label, value) {
        return '<div class="plugin-sheet__stat"><span>' + escapeHtml(label) +
            '</span><b title="' + escapeHtml(value) + '">' + escapeHtml(value || '—') +
            '</b></div>';
    }

    function sheetStats(cells) {
        return '<div class="plugin-sheet__stats">' + cells.join('') + '</div>';
    }

    function sheetHead(item) {
        var byline = authorLine(item);
        return (
            '<div class="plugin-sheet__brand">' + iconHtml(item) +
            '<div><h5 class="modal-title plugin-sheet__title" id="pluginSheetTitle">' +
            escapeHtml(item.name || item.id || '插件') + originHtml(item) +
            '</h5><div class="plugin-sheet__by">' +
            (byline ? '<span>' + escapeHtml(byline) + '</span>' : '') +
            '</div></div></div>' +
            '<button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="关闭"></button>'
        );
    }

    function bindCopy(root) {
        if (!root) return;
        root.addEventListener('click', function (ev) {
            var copyBtn = ev.target.closest('[data-copy]');
            if (!copyBtn) return;
            var input = copyBtn.parentElement.querySelector('[data-cfg]');
            if (!input) return;
            var text = input.value || '';
            var done = function () {
                copyBtn.textContent = '已复制';
                toast('已复制');
                window.setTimeout(function () { copyBtn.textContent = '复制'; }, 1200);
            };
            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(text).then(done).catch(function () {
                    input.select();
                    if (document.execCommand('copy')) done();
                });
                return;
            }
            input.select();
            if (document.execCommand('copy')) done();
        });
    }

    function fieldBlock(plugin, fieldMeta) {
        var val = (plugin.config || {})[fieldMeta.name];
        if (val == null) val = fieldMeta.default;
        var label = escapeHtml(fieldMeta.label || fieldMeta.name || '');
        var hint = fieldMeta.description
            ? '<div class="form-text">' + escapeHtml(fieldMeta.description) + '</div>'
            : '';
        return '<div class="mb-3"><label class="form-label">' + label + '</label>' +
            fieldInput(fieldMeta, val) + hint + '</div>';
    }

    function renderConfigFields(plugin, fields) {
        if (!fields.length) {
            return '<p class="text-muted mb-0">这个插件没有需要配置的选项。</p>';
        }
        var managed = fields.filter(function (fieldMeta) {
            return fieldMeta.type === 'object_list';
        });
        var editable = fields.filter(function (fieldMeta) {
            return fieldMeta.type !== 'object_list';
        });
        if (!editable.length && managed.length) {
            return '<p class="text-muted mb-0">这项列表由插件自己的配置页维护。</p>';
        }
        var basic = editable.filter(function (fieldMeta) { return !fieldMeta.advanced; });
        var advanced = editable.filter(function (fieldMeta) { return fieldMeta.advanced; });
        var html = '<form id="pluginConfigForm">';
        basic.forEach(function (fieldMeta) { html += fieldBlock(plugin, fieldMeta); });
        if (advanced.length) {
            html += '<button type="button" class="btn btn-link btn-sm px-0 mb-2" data-act="show-advanced">' +
                '显示高级选项</button>';
            html += '<div id="pluginAdvancedFields" class="d-none">';
            advanced.forEach(function (fieldMeta) { html += fieldBlock(plugin, fieldMeta); });
            html += '</div>';
        }
        if (managed.length) {
            html += '<p class="form-text">部分列表项由插件自己的配置页维护。</p>';
        }
        return html + '</form>';
    }

    function chipLink(href, label) {
        if (!href) return '';
        var url = href.charAt(0) === '/' ? hrefFor(href) : href;
        return '<a class="plugin-sheet__chip" href="' + escapeHtml(url) +
            '" target="_blank" rel="noopener">' + escapeHtml(label) + '</a>';
    }

    function docsSkeleton() {
        return (
            '<div class="plugin-sheet__docs">' +
            '<div class="plugin-sheet__tabs" role="tablist" data-on="readme">' +
            '<span class="plugin-sheet__thumb" aria-hidden="true"></span>' +
            '<button type="button" class="plugin-sheet__tab is-on" data-docs-tab="readme">说明</button>' +
            '<button type="button" class="plugin-sheet__tab" data-docs-tab="changelog">更新日志</button>' +
            '</div>' +
            '<div class="plugin-sheet__md markdown-body" id="pluginSheetDocs">正在加载说明…</div></div>'
        );
    }

    function renderDocsPane(pane, payload, kind) {
        if (!pane) return;
        if (kind === 'changelog') {
            if (payload.changelog_html) {
                pane.innerHTML = payload.changelog_html;
                return;
            }
            var hint = escapeHtml(payload.changelog_hint || '暂无更新日志。');
            var link = payload.changelog_link || {};
            var extra = link.href
                ? ' <a href="' + escapeHtml(link.href) +
                    '" target="_blank" rel="noopener">' +
                    escapeHtml(link.label || '查看') + '</a>'
                : '';
            pane.innerHTML = '<p class="plugin-sheet__note">' + hint + extra + '</p>';
            return;
        }
        if (payload.readme_html) {
            pane.innerHTML = payload.readme_html;
            return;
        }
        pane.innerHTML = '<p class="plugin-sheet__note">' +
            escapeHtml(payload.readme_hint || '没有单独的说明。') + '</p>';
    }

    function bindDocsTabs(payload) {
        var tabs = document.querySelectorAll('#pluginSheetModal [data-docs-tab]');
        var pane = document.getElementById('pluginSheetDocs');
        function show(kind) {
            tabs.forEach(function (el) {
                el.classList.toggle('is-on', el.getAttribute('data-docs-tab') === kind);
            });
            var tablist = document.querySelector('#pluginSheetModal .plugin-sheet__tabs');
            if (tablist) tablist.setAttribute('data-on', kind);
            renderDocsPane(pane, payload, kind);
            if (pane && motionOk()) {
                pane.classList.remove('is-swap');
                void pane.offsetWidth;
                pane.classList.add('is-swap');
            }
        }
        tabs.forEach(function (el) {
            el.addEventListener('click', function () {
                show(el.getAttribute('data-docs-tab'));
            });
        });
        show('readme');
    }

    async function fillDocs(query) {
        var pane = document.getElementById('pluginSheetDocs');
        try {
            var url = query.id
                ? '/api/plugins/' + encodeURIComponent(query.id) + '/docs'
                : '/api/plugins/marketplace/docs?source=' +
                    encodeURIComponent(query.source || '');
            bindDocsTabs(await apiFetch(url));
        } catch (err) {
            if (pane) {
                pane.innerHTML = '<p class="plugin-sheet__note">' +
                    escapeHtml(err.message || '说明加载失败') + '</p>';
            }
        }
    }

    async function openPluginDetail(id) {
        var listed = items.find(function (row) { return row.id === id; }) || { id: id };
        var data = {};
        try {
            data = await apiFetch('/api/plugins/' + encodeURIComponent(id));
        } catch (err) {
            data = { plugin: listed, schema: { fields: [] } };
        }
        var plugin = Object.assign({}, listed, data.plugin || {});
        document.getElementById('pluginSheetHead').innerHTML = sheetHead(plugin);
        var chips = '';
        if (plugin.homepage) chips += chipLink(plugin.homepage, '主页');
        (plugin.permissions || []).forEach(function (perm) {
            chips += '<span class="plugin-sheet__chip">' +
                escapeHtml(permissionLabels[perm] || perm) + '</span>';
        });
        document.getElementById('pluginSheetBody').innerHTML =
            '<p class="plugin-sheet__lead">' + escapeHtml(plugin.description || '') + '</p>' +
            sheetStats([
                statCell('版本', plugin.version ? 'v' + plugin.version : ''),
                statCell('分类', cats[plugin.category] || plugin.category_label || plugin.category || ''),
                statCell('来源', plugin.origin_label || (plugin.origin === 'builtin' ? '内置' : '社区')),
                statCell('作者', authorsOf(plugin).join('、') || '—')
            ]) +
            (chips ? '<div class="plugin-sheet__chips">' + chips + '</div>' : '') +
            docsSkeleton();
        var foot = [];
        if (plugin.origin === 'community') {
            foot.push('<button type="button" class="btn btn-outline-danger me-auto" id="pluginConfigUninstall">卸载</button>');
        }
        var cfg = configHref(plugin);
        if (cfg) {
            foot.push('<a class="btn btn-primary" href="' + escapeHtml(hrefFor(cfg)) +
                '" data-act="config">配置</a>');
        }
        foot.push('<button type="button" class="btn btn-outline-secondary" data-bs-dismiss="modal">关闭</button>');
        document.getElementById('pluginSheetFoot').innerHTML = foot.join('');
        bindUninstall(id);
        sheetModal().show();
        fillDocs({ id: id });
    }

    function openMarketSheet(item) {
        var source = item.source_spec || item.homepage || '';
        document.getElementById('pluginSheetHead').innerHTML = sheetHead(
            Object.assign({ origin: 'community', origin_label: '社区' }, item)
        );
        document.getElementById('pluginSheetBody').innerHTML =
            '<p class="plugin-sheet__lead">' +
            escapeHtml(item.description || '暂无简介') + '</p>' +
            sheetStats([
                statCell('来源', '社区'),
                statCell('星标', item.stars != null ? String(item.stars) : '—'),
                statCell('仓库', source.replace(/^https?:\/\//, '') || '—'),
                statCell('主题', marketTopic)
            ]) + docsSkeleton();
        document.getElementById('pluginSheetFoot').innerHTML =
            (source
                ? '<button type="button" class="btn btn-primary" data-act="install-sheet">安装</button>'
                : '') +
            '<button type="button" class="btn btn-outline-secondary" data-bs-dismiss="modal">关闭</button>';
        var installBtn = document.querySelector('#pluginSheetFoot [data-act="install-sheet"]');
        if (installBtn && source) {
            installBtn.addEventListener('click', function () {
                installFromSource(source).then(hideSheet).catch(function (err) {
                    toast(err.message, 'error');
                });
            });
        }
        sheetModal().show();
        if (source) fillDocs({ source: source });
    }

    function bindUninstall(id) {
        var btn = document.getElementById('pluginConfigUninstall');
        if (!btn) return;
        btn.addEventListener('click', async function () {
            if (!window.confirm('确定卸载这个插件？配置会保留，方便再装。')) return;
            await apiFetch('/api/plugins/' + encodeURIComponent(id) + '?keep_data=true', {
                method: 'DELETE'
            });
            toast('已卸载');
            hideSheet();
            await load();
        });
    }

    function permListHtml(challenge) {
        var perms = challenge.permissions || [];
        var high = {};
        (challenge.high_risk || []).forEach(function (p) { high[p] = true; });
        if (!perms.length) return '<p class="text-muted mb-0">该插件未申请额外权限。</p>';
        return '<ul class="mb-0">' + perms.map(function (p) {
            var label = permissionLabels[p] || (challenge.permission_labels || {})[p] || p;
            var mark = high[p] ? ' <span class="plugin-badge">高风险</span>' : '';
            return '<li>' + escapeHtml(label) + mark + '</li>';
        }).join('') + '</ul>';
    }

    function showPermModal(challenge) {
        return new Promise(function (resolve) {
            var body = document.getElementById('pluginPermBody');
            var title = document.getElementById('pluginPermTitle');
            title.textContent = '确认安装「' + (challenge.name || challenge.id || '插件') + '」';
            body.innerHTML =
                '<p class="mb-2">安装前请确认它申请的权限。社区插件与主程序运行在同一进程，请只安装你信任的来源。</p>' +
                permListHtml(challenge);
            var modalEl = document.getElementById('pluginPermModal');
            var modal = window.bootstrap.Modal.getOrCreateInstance(modalEl);
            var ok = document.getElementById('pluginPermOk');
            function cleanup(result) {
                ok.removeEventListener('click', onOk);
                modalEl.removeEventListener('hidden.bs.modal', onHide);
                resolve(result);
            }
            function onOk() {
                cleanup(true);
                modal.hide();
            }
            function onHide() {
                cleanup(false);
            }
            ok.addEventListener('click', onOk);
            modalEl.addEventListener('hidden.bs.modal', onHide, { once: true });
            modal.show();
        });
    }

    async function readJson(resp) {
        try { return await resp.json(); } catch (e) { return {}; }
    }

    async function installFromSource(source) {
        var resp = await apiFetch('/api/plugins/install', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ source: source, confirm_permissions: false }),
            returnResponse: true
        });
        var data = await readJson(resp);
        var challenge = data.detail && data.detail.need_confirm ? data.detail : data;
        if (resp.status === 409 && challenge && challenge.need_confirm) {
            if (!(await showPermModal(challenge))) return;
            resp = await apiFetch('/api/plugins/install', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    source: source,
                    confirm_permissions: true,
                    accepted_permissions: challenge.permissions || []
                }),
                returnResponse: true
            });
            data = await readJson(resp);
        }
        if (!resp.ok) {
            throw new Error(apiErrorMessage(data, '安装失败'));
        }
        applyNav(data.nav);
        toast('安装成功');
        hideInstallModal();
        hideSheet();
        await load();
    }

    function hideInstallModal() {
        hideBsModal(document.getElementById('pluginInstallModal'));
    }

    async function installZip(file, challenge) {
        var fd = new FormData();
        fd.append('file', file);
        if (challenge) {
            fd.append('confirm_permissions', 'true');
            fd.append('accepted_permissions', (challenge.permissions || []).join(','));
        }
        var resp = await apiFetch('/api/plugins/install-zip', {
            method: 'POST',
            body: fd,
            returnResponse: true
        });
        var data = await readJson(resp);
        var next = data.detail && data.detail.need_confirm ? data.detail : data;
        if (resp.status === 409 && next && next.need_confirm) {
            if (!(await showPermModal(next))) return;
            return installZip(file, next);
        }
        if (!resp.ok) {
            throw new Error(apiErrorMessage(data, '安装失败'));
        }
        applyNav(data.nav);
        toast('安装成功');
        hideInstallModal();
        hideSheet();
        await load();
    }

    function isMarket() {
        var on = document.querySelector('.plugins-switch__btn.is-on');
        return on && on.getAttribute('data-tab') === 'market';
    }

    function openCard(card) {
        var id = card.getAttribute('data-id');
        if (id) {
            openPluginDetail(id).catch(function (err) {
                toast(err.message, 'error');
            });
            return;
        }
        var source = card.getAttribute('data-source');
        if (!source) return;
        var listed = marketItems.find(function (row) {
            return (row.source_spec || row.homepage) === source;
        }) || { source_spec: source, homepage: source, name: source };
        openMarketSheet(listed);
    }

    function setMarketTools(market) {
        var page = document.getElementById('pluginsPage');
        if (page) page.classList.toggle('is-market', market);
        var head = document.getElementById('pluginsHead');
        if (head) head.classList.toggle('is-market', market);
        var sw = document.querySelector('.plugins-switch');
        if (sw) sw.setAttribute('data-on', market ? 'market' : 'installed');
        var extra = document.querySelector('.plugins-head__extra');
        if (extra) extra.setAttribute('aria-hidden', market ? 'false' : 'true');
        var manual = document.getElementById('pluginManualInstallBtn');
        if (manual) {
            manual.classList.toggle('btn-primary', market);
            manual.classList.toggle('btn-outline-secondary', !market);
            manual.tabIndex = market ? 0 : -1;
        }
        var advanced = document.getElementById('pluginSettingsBtn');
        if (advanced) advanced.tabIndex = market ? 0 : -1;
        var search = document.getElementById('pluginSearch');
        if (search) {
            search.placeholder = market ? '搜索社区插件' : '搜索插件';
        }
        if (catThumbTimer) {
            window.clearTimeout(catThumbTimer);
            catThumbTimer = 0;
        }
        if (!market) {
            requestAnimationFrame(function () {
                requestAnimationFrame(syncCatThumb);
            });
            catThumbTimer = window.setTimeout(function () {
                syncCatThumb();
                catThumbTimer = 0;
            }, 320);
        }
    }

    function bind() {
        var page = document.getElementById('pluginsPage');
        if (!page) return;
        var root = page.closest('main') || page;
        window.addEventListener('resize', function () {
            if (!isMarket()) syncCatThumb();
        });
        root.addEventListener('change', function (ev) {
            var btn = ev.target.closest('[data-act="toggle"]');
            if (!btn) return;
            var toggleCard = btn.closest('[data-id]');
            if (toggleCard) onToggle(toggleCard.getAttribute('data-id'), btn);
        });
        root.addEventListener('click', function (ev) {
            var tab = ev.target.closest('[data-tab]');
            if (tab) {
                document.querySelectorAll('.plugins-switch__btn').forEach(function (el) {
                    var on = el === tab;
                    el.classList.toggle('is-on', on);
                    el.setAttribute('aria-selected', on ? 'true' : 'false');
                });
                var market = tab.getAttribute('data-tab') === 'market';
                var installed = document.getElementById('pluginInstalled');
                var marketEl = document.getElementById('pluginMarket');
                swapPanes(market ? installed : marketEl, market ? marketEl : installed);
                setMarketTools(market);
                if (market) loadMarket();
                return;
            }
            var chip = ev.target.closest('[data-cat]');
            if (chip) {
                currentCat = chip.getAttribute('data-cat') || '';
                renderCats();
                renderInstalled();
                return;
            }
            var installBtn = ev.target.closest('[data-act="install"]');
            if (installBtn) {
                var sourceCard = installBtn.closest('[data-source]');
                var source = sourceCard && sourceCard.getAttribute('data-source');
                if (source) {
                    installFromSource(source).catch(function (err) {
                        toast(err.message, 'error');
                    });
                }
                return;
            }
            if (ev.target.closest('[data-act="manual-install"]')) {
                window.bootstrap.Modal.getOrCreateInstance(
                    document.getElementById('pluginInstallModal')
                ).show();
                return;
            }
            if (ev.target.closest('[data-act="open-settings"]')) {
                openSettings().catch(function (err) { toast(err.message, 'error'); });
                return;
            }
            if (ev.target.closest('[data-act="clear-filter"]')) {
                currentCat = '';
                var search = document.getElementById('pluginSearch');
                if (search) search.value = '';
                renderCats();
                if (isMarket()) renderMarket();
                else renderInstalled();
                return;
            }
            if (ev.target.closest('[data-act="config"]')) rememberBoard();
            if (ev.target.closest('[data-act="toggle"]')) return;
            if (ev.target.closest('a, button, input, select, textarea, label, .form-check')) {
                return;
            }
            var card = ev.target.closest('.plugin-card');
            if (card) openCard(card);
        });
        root.addEventListener('keydown', function (ev) {
            if (ev.key !== 'Enter' && ev.key !== ' ') return;
            if (ev.target.closest('[data-act], a, button, input')) return;
            var card = ev.target.closest('.plugin-card');
            if (!card) return;
            ev.preventDefault();
            openCard(card);
        });
        document.getElementById('pluginSearch').addEventListener('input', function () {
            if (isMarket()) renderMarket();
            else renderInstalled();
        });
        async function runInstall() {
            var source = document.getElementById('pluginSource').value.trim();
            if (!source) return;
            try {
                await installFromSource(source);
            } catch (err) {
                toast(err.message, 'error');
            }
        }
        document.getElementById('pluginInstallSrc').addEventListener('click', runInstall);
        document.getElementById('pluginSource').addEventListener('keydown', function (ev) {
            if (ev.key === 'Enter') {
                ev.preventDefault();
                runInstall();
            }
        });
        document.getElementById('pluginZip').addEventListener('change', async function (ev) {
            var file = ev.target.files && ev.target.files[0];
            if (!file) return;
            try {
                await installZip(file);
            } catch (err) {
                toast(err.message, 'error');
            }
            ev.target.value = '';
        });
        document.getElementById('pluginManualInstallBtn').addEventListener('click', function () {
            window.bootstrap.Modal.getOrCreateInstance(
                document.getElementById('pluginInstallModal')
            ).show();
        });
        document.getElementById('pluginSettingsBtn').addEventListener('click', openSettings);
        document.getElementById('pluginSettingsSave').addEventListener('click', saveSettings);
        document.getElementById('pluginSettingsCancel').addEventListener('click', function () {
            hideBsModal(document.getElementById('pluginSettingsModal'));
        });
        document.addEventListener('click', function (ev) {
            if (ev.target.closest('#pluginSheetFoot [data-act="config"]')) rememberBoard();
        });
        load().catch(function (err) { toast(err.message, 'error'); });
    }

    function bindPluginConfigPage() {
        var root = document.getElementById('pluginConfigPage');
        if (!root) return;
        var id = root.getAttribute('data-plugin-id');
        var channelKind = root.getAttribute('data-channel-kind');
        var wrap = document.getElementById('pluginConfigFields');
        var lastConfig = {};
        var enableNow = document.getElementById('btnPluginEnableNow');
        if (enableNow) {
            enableNow.addEventListener('click', async function () {
                enableNow.disabled = true;
                try {
                    var data = await apiFetch('/api/plugins/' + encodeURIComponent(id) + '/enable', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ enabled: true })
                    });
                    applyNav(data.nav);
                    toast('已启用');
                    var banner = document.getElementById('pluginDisabledBanner');
                    if (banner) banner.remove();
                    root.setAttribute('data-plugin-enabled', '1');
                } catch (err) {
                    toast(err.message, 'error');
                    enableNow.disabled = false;
                }
            });
        }
        if (channelKind) return;
        bindCopy(wrap);
        wrap.addEventListener('submit', function (ev) {
            ev.preventDefault();
            document.getElementById('btnPluginConfigSave').click();
        });
        wrap.addEventListener('click', function (ev) {
            var adv = ev.target.closest('[data-act="show-advanced"]');
            if (!adv) return;
            var box = document.getElementById('pluginAdvancedFields');
            if (!box) return;
            box.classList.toggle('d-none');
            adv.textContent = box.classList.contains('d-none') ? '显示高级选项' : '隐藏高级选项';
        });

        function setFooter(show) {
            var foot = document.getElementById('pluginConfigFooter');
            if (foot) foot.classList.toggle('d-none', !show);
        }

        async function render() {
            var data = await apiFetch('/api/plugins/' + encodeURIComponent(id));
            var plugin = data.plugin || {};
            lastConfig = plugin.config || {};
            var fields = ((data.schema && data.schema.fields) || []).filter(function (fieldMeta) {
                return fieldMeta.type !== 'divider' && fieldMeta.type !== 'callout';
            });
            wrap.innerHTML = renderConfigFields(plugin, fields);
            setFooter(!!document.getElementById('pluginConfigForm'));
        }

        document.getElementById('btnPluginConfigSave').addEventListener('click', async function () {
            var form = document.getElementById('pluginConfigForm');
            var btn = document.getElementById('btnPluginConfigSave');
            if (!form || !btn || btn.disabled) return;
            var label = btn.textContent;
            btn.disabled = true;
            btn.textContent = '保存中…';
            try {
                var payload = collectConfig(form, lastConfig);
                await apiFetch('/api/plugins/' + encodeURIComponent(id) + '/config', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ config: payload })
                });
                lastConfig = payload;
                toast('已保存');
            } catch (err) {
                toast(err.message, 'error');
            } finally {
                btn.disabled = false;
                btn.textContent = label;
            }
        });
        var reset = document.getElementById('btnPluginConfigReset');
        if (reset) {
            reset.addEventListener('click', function () {
                render().catch(function (err) { toast(err.message, 'error'); });
            });
        }
        render().catch(function (err) {
            wrap.innerHTML = '<p class="text-muted mb-0">' +
                escapeHtml(err.message || '加载失败') + '</p>';
            setFooter(false);
        });
    }

    async function openSettings() {
        var data = await apiFetch('/api/plugins/settings');
        document.getElementById('pluginSettingsBody').innerHTML =
            field('enabled', '加载社区插件', data.enabled, 'checkbox') +
            field('github_topic', 'GitHub 主题', data.github_topic) +
            field('registry_urls', '索引地址', data.registry_urls) +
            field('github_token', 'GitHub 令牌', data.github_token === '***' ? '' : (data.github_token || ''), 'password') +
            field('marketplace_cache_ttl', '目录缓存（秒）', data.marketplace_cache_ttl) +
            field('allow_pip_install', '允许安装依赖', data.allow_pip_install, 'checkbox') +
            field('dev_mode', '开发者模式', data.dev_mode, 'checkbox');
        var modal = window.bootstrap.Modal.getOrCreateInstance(
            document.getElementById('pluginSettingsModal')
        );
        modal.show();
    }

    function field(name, label, value, type) {
        if (type === 'checkbox') {
            return '<label class="form-check mb-2"><input class="form-check-input" type="checkbox" data-set="' +
                escapeHtml(name) + '"' + (value ? ' checked' : '') + '> ' + escapeHtml(label) + '</label>';
        }
        var inputType = type === 'password' ? 'password' : 'text';
        return '<label class="form-label">' + escapeHtml(label) +
            '</label><input class="form-control mb-2" type="' + inputType + '" data-set="' +
            escapeHtml(name) + '" value="' + escapeHtml(value == null ? '' : value) + '">';
    }

    async function saveSettings() {
        var body = {};
        document.querySelectorAll('#pluginSettingsBody [data-set]').forEach(function (el) {
            body[el.getAttribute('data-set')] = el.type === 'checkbox' ? el.checked : el.value;
        });
        await apiFetch('/api/plugins/settings', {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
        toast('已保存');
        hideBsModal(document.getElementById('pluginSettingsModal'));
    }

    if (document.getElementById('pluginsPage')) bind();
    if (document.getElementById('pluginConfigPage')) bindPluginConfigPage();
})();
