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

    function authorLine(item) {
        var names = authorsOf(item);
        if (item.author_label) return item.author_label;
        if (!names.length) return '';
        if (names.length <= 2) return names.join('、');
        return names.slice(0, 2).join('、') + ' 等' + (names.length - 2) + '人';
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

    function originHtml(item) {
        var builtin = item.origin === 'builtin';
        return '<span class="plugin-origin' + (builtin ? ' is-builtin' : '') + '">' +
            escapeHtml(item.origin_label || (builtin ? '内置' : '社区')) + '</span>';
    }

    function searchQuery() {
        return (document.getElementById('pluginSearch').value || '').trim().toLowerCase();
    }

    function cardHtml(item, index) {
        var enabled = !!item.enabled;
        var byline = authorLine(item);
        var allAuthors = authorsOf(item).join('、');
        return (
            '<article class="plugin-card" data-id="' + escapeHtml(item.id) +
            '" style="--i:' + index + '">' +
            '<div class="plugin-card__top">' +
            iconHtml(item) +
            '<div class="plugin-card__who">' +
            '<div class="plugin-card__name">' + escapeHtml(item.name) + '</div>' +
            '<div class="plugin-card__by">' + originHtml(item) +
            '<span class="plugin-card__dot" aria-hidden="true">·</span>' +
            '<span>v' + escapeHtml(item.version || '') + '</span>' +
            (byline
                ? '<span class="plugin-card__dot" aria-hidden="true">·</span>' +
                    '<span class="plugin-card__byline" title="' + escapeHtml(allAuthors) + '">' +
                    escapeHtml(byline) + '</span>'
                : '') +
            '</div></div></div>' +
            '<p class="plugin-card__sum">' + escapeHtml(item.description || '') + '</p>' +
            '<div class="plugin-card__meta">' +
            (enabled
                ? '<span class="plugin-badge">已启用</span>'
                : '<span class="plugin-badge is-off">已关闭</span>') +
            '<div class="plugin-card__acts">' +
            '<button type="button" class="btn btn-sm ' +
            (enabled ? 'btn-outline-secondary' : 'btn-primary') +
            '" data-act="toggle">' + (enabled ? '停用' : '启用') + '</button>' +
            '<button type="button" class="btn btn-sm btn-outline-secondary" data-act="config">配置</button>' +
            '</div></div></article>'
        );
    }

    function marketCardHtml(item, index) {
        var source = item.homepage || item.source_spec || '';
        return (
            '<article class="plugin-card" data-source="' + escapeHtml(item.source_spec || source) +
            '" style="--i:' + index + '">' +
            '<div class="plugin-card__top">' +
            '<div class="plugin-icon"><span class="plugin-icon__fallback">' +
            escapeHtml((item.name || '?').charAt(0)) + '</span></div>' +
            '<div class="plugin-card__who">' +
            '<div class="plugin-card__name">' + escapeHtml(item.name || item.id || '') + '</div>' +
            '<div class="plugin-card__by"><span class="plugin-origin">社区</span>' +
            (item.stars != null
                ? '<span class="plugin-card__dot" aria-hidden="true">·</span><span>★ ' +
                    escapeHtml(String(item.stars)) + '</span>'
                : '') +
            '</div></div>' +
            '<div class="plugin-card__acts">' +
            '<button type="button" class="btn btn-sm btn-primary" data-act="install">安装</button>' +
            '</div></div>' +
            '<p class="plugin-card__sum">' + escapeHtml(item.description || '暂无简介') + '</p>' +
            '</article>'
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
        document.getElementById('pluginInstalled').innerHTML = html.join('') ||
            '<div class="plugins-hint"><h2>没有符合条件的插件</h2><p>试试清空搜索或换一个分类。</p></div>';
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
        var toolbar = document.querySelector('.plugins-toolbar');
        if (toolbar) toolbar.classList.toggle('has-listings', rows.length > 0);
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
        if (marketError && !marketItems.length) {
            empty.innerHTML = '<h2>暂时没能自动发现社区插件</h2><p>' +
                escapeHtml(marketError) +
                '。你可以在上方粘贴仓库地址安装，或稍后在「系统」里填写 GitHub 令牌后再试。</p>';
            return;
        }
        empty.innerHTML = '<h2>还没有公开的社区插件</h2><p>带 GitHub 主题 <code>' +
            escapeHtml(marketTopic) +
            '</code> 的仓库会出现在这里。现在可以先把仓库地址贴到上方安装，或给自己的仓库加上这个主题。</p>';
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

    function fieldInput(fieldMeta, value) {
        var name = escapeHtml(fieldMeta.name || '');
        var type = fieldMeta.type || 'string';
        if (type === 'boolean') {
            return '<input type="checkbox" class="form-check-input" data-cfg="' + name + '"' +
                (value ? ' checked' : '') + '>';
        }
        if (type === 'textarea' || type === 'json' || type === 'object_list') {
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
        var input = '<input class="form-control" data-cfg="' + name + '" value="' +
            escapeHtml(value == null ? '' : value) + '"' + (readonly ? ' readonly' : '') + '>';
        if (readonly && fieldMeta.copyable) {
            return '<div class="plugins-copy">' + input +
                '<button type="button" class="btn btn-outline-secondary" data-copy>复制</button></div>';
        }
        return input;
    }

    function collectConfig(box) {
        var config = {};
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

    async function openPluginConfig(id) {
        var listed = items.find(function (row) { return row.id === id; }) || {};
        if (listed.page_url) {
            window.location.assign(appUrl(listed.page_url));
            return;
        }
        var data = await apiFetch('/api/plugins/' + encodeURIComponent(id));
        var plugin = data.plugin || {};
        if (plugin.page_url) {
            window.location.assign(appUrl(plugin.page_url));
            return;
        }
        var allFields = (data.schema && data.schema.fields) || [];
        var fields = allFields.filter(function (fieldMeta) {
            return fieldMeta.type !== 'divider' && fieldMeta.type !== 'callout';
        });
        var title = document.getElementById('pluginConfigTitle');
        var body = document.getElementById('pluginConfigBody');
        var footer = document.getElementById('pluginConfigFooter');
        title.textContent = (plugin.name || id) + ' 配置';
        if (!fields.length) {
            body.innerHTML = '<p class="mb-0 text-muted">这个插件没有需要配置的选项。</p>';
            footer.innerHTML =
                (plugin.origin === 'community'
                    ? '<button type="button" class="btn btn-outline-danger me-auto" id="pluginConfigUninstall">卸载</button>'
                    : '') +
                '<button type="button" class="btn btn-outline-secondary" data-bs-dismiss="modal">关闭</button>';
        } else {
            body.innerHTML = '<form id="pluginConfigForm"></form>';
            var form = document.getElementById('pluginConfigForm');
            fields.forEach(function (fieldMeta) {
                var val = (plugin.config || {})[fieldMeta.name];
                if (val == null) val = fieldMeta.default;
                var label = escapeHtml(fieldMeta.label || fieldMeta.name || '');
                var hint = fieldMeta.description
                    ? '<div class="form-text">' + escapeHtml(fieldMeta.description) + '</div>'
                    : '';
                form.insertAdjacentHTML(
                    'beforeend',
                    '<div class="mb-3"><label class="form-label">' + label + '</label>' +
                    fieldInput(fieldMeta, val) + hint + '</div>'
                );
            });
            form.addEventListener('submit', function (ev) {
                ev.preventDefault();
                var save = document.getElementById('pluginConfigSave');
                if (save) save.click();
            });
            form.addEventListener('click', function (ev) {
                var copyBtn = ev.target.closest('[data-copy]');
                if (!copyBtn) return;
                var input = copyBtn.parentElement.querySelector('[data-cfg]');
                if (!input || !navigator.clipboard) return;
                navigator.clipboard.writeText(input.value || '').then(function () {
                    toast('已复制');
                });
            });
            var editable = fields.some(function (fieldMeta) {
                return fieldMeta.type !== 'readonly' && !fieldMeta.readonly;
            });
            footer.innerHTML =
                (plugin.origin === 'community'
                    ? '<button type="button" class="btn btn-outline-danger me-auto" id="pluginConfigUninstall">卸载</button>'
                    : '') +
                (editable
                    ? '<button type="button" class="btn btn-primary" id="pluginConfigSave">保存</button>'
                    : '<button type="button" class="btn btn-outline-secondary" data-bs-dismiss="modal">关闭</button>');
            if (editable) {
                document.getElementById('pluginConfigSave').addEventListener('click', async function () {
                    var formEl = document.getElementById('pluginConfigForm');
                    await apiFetch('/api/plugins/' + encodeURIComponent(id) + '/config', {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ config: collectConfig(formEl) })
                    });
                    toast('已保存');
                    window.bootstrap.Modal.getOrCreateInstance(
                        document.getElementById('pluginConfigModal')
                    ).hide();
                    await load();
                });
            }
        }
        var uninstallBtn = document.getElementById('pluginConfigUninstall');
        if (uninstallBtn) {
            uninstallBtn.addEventListener('click', async function () {
                if (!window.confirm('确定卸载这个插件？配置会保留，方便再装。')) return;
                await apiFetch('/api/plugins/' + encodeURIComponent(id) + '?keep_data=true', {
                    method: 'DELETE'
                });
                toast('已卸载');
                window.bootstrap.Modal.getOrCreateInstance(
                    document.getElementById('pluginConfigModal')
                ).hide();
                await load();
            });
        }
        window.bootstrap.Modal.getOrCreateInstance(
            document.getElementById('pluginConfigModal')
        ).show();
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

    function isMarket() {
        var on = document.querySelector('.plugins-switch__btn.is-on');
        return on && on.getAttribute('data-tab') === 'market';
    }

    function bind() {
        var page = document.getElementById('pluginsPage');
        if (!page) return;
        page.addEventListener('click', function (ev) {
            var tab = ev.target.closest('[data-tab]');
            if (tab) {
                document.querySelectorAll('.plugins-switch__btn').forEach(function (el) {
                    var on = el === tab;
                    el.classList.toggle('is-on', on);
                    el.setAttribute('aria-selected', on ? 'true' : 'false');
                });
                var market = tab.getAttribute('data-tab') === 'market';
                document.getElementById('pluginInstalled').classList.toggle('d-none', market);
                document.getElementById('pluginMarket').classList.toggle('d-none', !market);
                var toolbar = document.querySelector('.plugins-toolbar');
                if (toolbar) toolbar.classList.toggle('is-market', market);
                var search = document.getElementById('pluginSearch');
                if (search) {
                    search.placeholder = market ? '搜索社区插件' : '搜索插件';
                }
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
            var cfg = ev.target.closest('[data-act="config"]');
            if (cfg) {
                var cfgCard = cfg.closest('[data-id]');
                openPluginConfig(cfgCard.getAttribute('data-id')).catch(function (err) {
                    toast(err.message, 'error');
                });
                return;
            }
            var btn = ev.target.closest('[data-act="toggle"]');
            if (btn) {
                var card = btn.closest('[data-id]');
                onToggle(card.getAttribute('data-id'));
            }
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

    if (document.getElementById('pluginsPage')) bind();
})();
