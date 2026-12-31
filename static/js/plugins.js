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
    var permissionLabels = {};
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

    function authorsOf(item) {
        if (Array.isArray(item.authors) && item.authors.length) return item.authors;
        if (typeof item.author === 'string' && item.author) return [item.author];
        return [];
    }

    function authorChipsHtml(names, opts) {
        opts = opts || {};
        if (!names.length) return '';
        var limit = opts.limit;
        var shown = (limit && names.length > limit) ? names.slice(0, limit) : names;
        var rest = (limit && names.length > limit) ? names.slice(limit) : [];
        var chips = shown.map(function (name) {
            return '<span class="plugin-author">' + escapeHtml(name) + '</span>';
        });
        if (rest.length) {
            chips.push(
                '<span class="plugin-author plugin-author--more" title="' +
                escapeHtml(rest.join('、')) + '">等' + rest.length + '人</span>'
            );
        }
        var label = opts.labeled
            ? '<span class="plugin-authors__label">作者</span>'
            : '';
        return '<div class="plugin-authors">' + label + chips.join('') + '</div>';
    }

    function iconHtml(item) {
        var url = item.icon_url || '';
        if (url && url.charAt(0) === '/' && url.charAt(1) !== '/') {
            var src = typeof window.appUrl === 'function' ? window.appUrl(url) : url;
            return '<div class="plugin-icon"><img class="plugin-icon__img" alt="" src="' +
                escapeHtml(src) + '"></div>';
        }
        var letter = escapeHtml((item.name || item.id || '?').charAt(0));
        return '<div class="plugin-icon"><span class="plugin-icon__fallback">' + letter + '</span></div>';
    }

    function cardHtml(item, index) {
        var enabled = !!item.enabled;
        var badge = enabled
            ? '<span class="plugin-badge">已启用</span>'
            : '<span class="plugin-badge is-off">已关闭</span>';
        var delay = Math.min(index, 12) * 0.04;
        return (
            '<article class="plugin-card" data-id="' + escapeHtml(item.id) +
            '" style="animation-delay:' + delay + 's">' +
            '<div class="plugin-card__top">' +
            iconHtml(item) +
            '<div class="flex-grow-1">' +
            '<div class="d-flex align-items-start gap-2">' +
            '<div class="plugin-card__name">' + escapeHtml(item.name) + '</div>' + badge +
            '</div>' +
            '<div class="plugin-card__meta">' + escapeHtml(cats[item.category] || item.category) +
            ' · v' + escapeHtml(item.version) + '</div>' +
            '</div></div>' +
            authorChipsHtml(authorsOf(item), { limit: 2 }) +
            '<div class="plugin-card__desc">' + escapeHtml(item.description || '') + '</div>' +
            '<div class="plugin-card__actions">' +
            '<button type="button" class="btn btn-sm ' +
            (enabled ? 'btn-outline-secondary' : 'btn-primary') +
            '" data-act="toggle">' + (enabled ? '停用' : '启用') + '</button>' +
            '<a class="btn btn-sm btn-outline-secondary" href="' + appUrl('/plugins/' + item.id) +
            '">详情</a></div></article>'
        );
    }

    function filteredItems() {
        var q = (document.getElementById('pluginSearch').value || '').trim().toLowerCase();
        return items.filter(function (item) {
            if (currentCat && item.category !== currentCat) return false;
            if (!q) return true;
            var hay = (item.name + item.description + item.id + authorsOf(item).join(' '))
                .toLowerCase();
            return hay.indexOf(q) >= 0;
        });
    }

    function renderInstalled() {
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
            var rows = byCat[key];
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
        document.getElementById('pluginInstalled').innerHTML = html.join('') ||
            '<div class="text-muted">没有符合条件的插件</div>';
    }

    function renderCats() {
        var wrap = document.getElementById('pluginCats');
        var present = {};
        items.forEach(function (item) { present[item.category] = true; });
        if (currentCat && !present[currentCat]) currentCat = '';
        var keys = [''].concat(catOrder.filter(function (key) { return present[key]; }));
        wrap.innerHTML = keys.map(function (key) {
            var label = key ? cats[key] : '全部';
            return '<button type="button" class="plugin-chip' + (currentCat === key ? ' is-on' : '') +
                '" data-cat="' + key + '">' + label + '</button>';
        }).join('');
    }

    async function load() {
        var data = await apiFetch('/api/plugins');
        items = data.items || [];
        permissionLabels = data.permission_labels || {};
        if (Array.isArray(data.category_order) && data.category_order.length) {
            catOrder = data.category_order;
        }
        renderCats();
        renderInstalled();
    }

    async function toggle(id, enabled, withDeps) {
        var data = await apiFetch('/api/plugins/' + encodeURIComponent(id) + '/enable', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled: enabled, with_deps: !!withDeps })
        });
        applyNav(data.nav);
        toast(enabled ? '已启用' : '已停用');
        await load();
    }

    async function onToggle(id) {
        var item = items.find(function (row) { return row.id === id; });
        if (!item) return;
        if (!item.enabled && item.depends_on && item.depends_on.length) {
            if (window.confirm('需要同时启用：' + item.depends_on.join('、') + '，继续吗？')) {
                await toggle(id, true, true);
            }
            return;
        }
        await toggle(id, !item.enabled, false);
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
        await load();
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
        await load();
    }

    function bind() {
        var page = document.getElementById('pluginsPage');
        if (!page) return;
        page.addEventListener('click', function (ev) {
            var tab = ev.target.closest('[data-tab]');
            if (tab) {
                document.querySelectorAll('.plugins-tabs .nav-link').forEach(function (el) {
                    el.classList.toggle('active', el === tab);
                });
                var market = tab.getAttribute('data-tab') === 'market';
                document.getElementById('pluginInstalled').classList.toggle('d-none', market);
                document.getElementById('pluginMarket').classList.toggle('d-none', !market);
                var toolbar = document.querySelector('.plugins-toolbar');
                if (toolbar) toolbar.classList.toggle('is-market', market);
                return;
            }
            var chip = ev.target.closest('[data-cat]');
            if (chip) {
                currentCat = chip.getAttribute('data-cat') || '';
                renderCats();
                renderInstalled();
                return;
            }
            var btn = ev.target.closest('[data-act="toggle"]');
            if (btn) {
                var card = btn.closest('[data-id]');
                onToggle(card.getAttribute('data-id'));
            }
        });
        document.getElementById('pluginSearch').addEventListener('input', renderInstalled);
        document.getElementById('pluginInstallSrc').addEventListener('click', async function () {
            var source = document.getElementById('pluginSource').value.trim();
            if (!source) return;
            try {
                await installFromSource(source);
            } catch (err) {
                toast(err.message, 'error');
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
        document.getElementById('pluginSettingsBtn').addEventListener('click', openSettings);
        document.getElementById('pluginSettingsSave').addEventListener('click', saveSettings);
        load().catch(function (err) { toast(err.message, 'error'); });
    }

    async function openSettings() {
        var data = await apiFetch('/api/plugins/settings');
        document.getElementById('pluginSettingsBody').innerHTML =
            field('enabled', '加载社区插件', data.enabled, 'checkbox') +
            field('github_topic', 'GitHub 主题', data.github_topic) +
            field('registry_urls', '索引地址', data.registry_urls) +
            field('github_token', 'GitHub 令牌', '') +
            field('marketplace_cache_ttl', '缓存秒数', data.marketplace_cache_ttl) +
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
        return '<label class="form-label">' + escapeHtml(label) +
            '</label><input class="form-control mb-2" data-set="' +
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
        window.bootstrap.Modal.getOrCreateInstance(
            document.getElementById('pluginSettingsModal')
        ).hide();
    }

    async function bindDetail() {
        var root = document.getElementById('pluginDetail');
        if (!root) return;
        var id = root.getAttribute('data-plugin-id');
        var data = await apiFetch('/api/plugins/' + encodeURIComponent(id));
        var plugin = data.plugin || {};
        var fields = (data.schema && data.schema.fields) || [];
        var perms = (plugin.permissions || []).map(function (p) {
            return permissionLabels[p] || p;
        }).join('、');
        root.innerHTML =
            '<div class="card mb-3"><div class="card-body">' +
            '<div class="plugins-detail__hero mb-3">' + iconHtml(plugin) +
            '<div><h2 class="h5 mb-1">' + escapeHtml(plugin.name || id) + '</h2>' +
            '<div class="plugin-card__meta">' + escapeHtml(cats[plugin.category] || plugin.category || '') +
            ' · v' + escapeHtml(plugin.version || '') + '</div></div></div>' +
            '<p>' + escapeHtml(plugin.description || '') + '</p>' +
            authorChipsHtml(authorsOf(plugin), { labeled: true }) +
            '<p class="text-muted small mt-2 mb-3">权限：' + escapeHtml(perms || '无') + '</p>' +
            '<button type="button" class="btn btn-sm btn-primary" id="detailToggle">' +
            (plugin.enabled ? '停用' : '启用') + '</button></div></div>' +
            '<div class="card"><form class="card-body" id="pluginFields"></form></div>';
        var box = document.getElementById('pluginFields');
        fields.forEach(function (fieldMeta) {
            if (fieldMeta.type === 'divider' || fieldMeta.type === 'callout') return;
            var val = (plugin.config || {})[fieldMeta.name];
            if (val == null) val = fieldMeta.default;
            var name = escapeHtml(fieldMeta.name || '');
            var label = escapeHtml(fieldMeta.label || fieldMeta.name || '');
            var input = '<input class="form-control" data-cfg="' + name + '" value="' +
                escapeHtml(val == null ? '' : val) + '">';
            if (fieldMeta.type === 'boolean') {
                input = '<input type="checkbox" class="form-check-input" data-cfg="' + name + '"' +
                    (val ? ' checked' : '') + '>';
            }
            if (fieldMeta.type === 'textarea') {
                input = '<textarea class="form-control" data-cfg="' + name + '">' +
                    escapeHtml(val == null ? '' : val) + '</textarea>';
            }
            if (fieldMeta.type === 'secret') {
                input = '<input class="form-control" type="password" autocomplete="new-password" data-cfg="' +
                    name + '" value="" placeholder="已保存则留空">';
            }
            box.insertAdjacentHTML('beforeend', '<div class="mb-3"><label class="form-label">' +
                label + '</label>' + input + '</div>');
        });
        box.insertAdjacentHTML('beforeend',
            '<button type="button" class="btn btn-primary" id="savePluginCfg">保存配置</button>');
        document.getElementById('detailToggle').addEventListener('click', function () {
            toggle(id, !plugin.enabled, true).then(function () { location.reload(); });
        });
        box.addEventListener('submit', function (ev) {
            ev.preventDefault();
            document.getElementById('savePluginCfg').click();
        });
        document.getElementById('savePluginCfg').addEventListener('click', async function () {
            var config = {};
            box.querySelectorAll('[data-cfg]').forEach(function (el) {
                config[el.getAttribute('data-cfg')] = el.type === 'checkbox' ? el.checked : el.value;
            });
            await apiFetch('/api/plugins/' + encodeURIComponent(id) + '/config', {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ config: config })
            });
            toast('已保存');
        });
    }

    if (document.getElementById('pluginsPage')) bind();
    if (document.getElementById('pluginDetail')) {
        apiFetch('/api/plugins').then(function (data) {
            permissionLabels = data.permission_labels || {};
            return bindDetail();
        }).catch(function (err) { toast(err.message, 'error'); });
    }
})();
