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

    function cardHtml(item) {
        var badge = item.enabled ? '<span class="plugin-badge">已启用</span>' : '';
        if (!item.enabled && item.default_enabled === false) {
            badge = '<span class="plugin-badge">已关闭</span>';
        }
        return (
            '<article class="plugin-card" data-id="' + item.id + '">' +
            '<div class="d-flex justify-content-between gap-2">' +
            '<div class="plugin-card__name">' + escapeHtml(item.name) + '</div>' + badge +
            '</div>' +
            '<div class="plugin-card__meta">' + (cats[item.category] || item.category) +
            ' · v' + escapeHtml(item.version) + '</div>' +
            authorChipsHtml(authorsOf(item), { limit: 2 }) +
            '<div class="plugin-card__desc">' + escapeHtml(item.description || '') + '</div>' +
            '<div class="d-flex gap-2">' +
            '<button type="button" class="btn btn-sm ' +
            (item.enabled ? 'btn-outline-secondary' : 'btn-primary') +
            '" data-act="toggle">' + (item.enabled ? '停用' : '启用') + '</button>' +
            '<a class="btn btn-sm btn-outline-secondary" href="' + appUrl('/plugins/' + item.id) +
            '">详情</a></div></article>'
        );
    }

    function renderInstalled() {
        var q = (document.getElementById('pluginSearch').value || '').trim().toLowerCase();
        var html = items.filter(function (item) {
            if (currentCat && item.category !== currentCat) return false;
            if (!q) return true;
            var hay = (item.name + item.description + item.id + authorsOf(item).join(' '))
                .toLowerCase();
            return hay.indexOf(q) >= 0;
        }).map(cardHtml).join('');
        document.getElementById('pluginInstalled').innerHTML = html ||
            '<div class="text-muted">没有符合条件的插件</div>';
    }

    function renderCats() {
        var wrap = document.getElementById('pluginCats');
        var keys = ['', 'data_source', 'matcher', 'notifier', 'dashboard', 'utility', 'mcp'];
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
            await apiFetch('/api/plugins/install', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ source: source, confirm_permissions: true })
            });
            toast('安装成功');
            await load();
        });
        document.getElementById('pluginZip').addEventListener('change', async function (ev) {
            var file = ev.target.files && ev.target.files[0];
            if (!file) return;
            var fd = new FormData();
            fd.append('file', file);
            await apiFetch('/api/plugins/install-zip', { method: 'POST', body: fd });
            toast('安装成功');
            await load();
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
                name + '"' + (value ? ' checked' : '') + '> ' + label + '</label>';
        }
        return '<label class="form-label">' + label + '</label><input class="form-control mb-2" data-set="' +
            name + '" value="' + String(value == null ? '' : value).replace(/"/g, '&quot;') + '">';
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
            '<p>' + escapeHtml(plugin.description || '') + '</p>' +
            authorChipsHtml(authorsOf(plugin), { labeled: true }) +
            '<p class="text-muted small mt-2 mb-3">权限：' + escapeHtml(perms || '无') + '</p>' +
            '<button type="button" class="btn btn-sm btn-primary" id="detailToggle">' +
            (plugin.enabled ? '停用' : '启用') + '</button></div></div>' +
            '<div class="card"><div class="card-body" id="pluginFields"></div></div>';
        var box = document.getElementById('pluginFields');
        fields.forEach(function (fieldMeta) {
            if (fieldMeta.type === 'divider' || fieldMeta.type === 'callout') return;
            var val = (plugin.config || {})[fieldMeta.name];
            if (val == null) val = fieldMeta.default;
            var input = '<input class="form-control" data-cfg="' + fieldMeta.name + '" value="' +
                String(val == null ? '' : val).replace(/"/g, '&quot;') + '">';
            if (fieldMeta.type === 'boolean') {
                input = '<input type="checkbox" class="form-check-input" data-cfg="' + fieldMeta.name + '"' +
                    (val ? ' checked' : '') + '>';
            }
            if (fieldMeta.type === 'textarea') {
                input = '<textarea class="form-control" data-cfg="' + fieldMeta.name + '">' +
                    String(val == null ? '' : val) + '</textarea>';
            }
            box.insertAdjacentHTML('beforeend', '<div class="mb-3"><label class="form-label">' +
                (fieldMeta.label || fieldMeta.name) + '</label>' + input + '</div>');
        });
        box.insertAdjacentHTML('beforeend',
            '<button type="button" class="btn btn-primary" id="savePluginCfg">保存配置</button>');
        document.getElementById('detailToggle').addEventListener('click', function () {
            toggle(id, !plugin.enabled, true).then(function () { location.reload(); });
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
