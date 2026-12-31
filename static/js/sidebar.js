// 侧边栏折叠 —— 宽屏下把左侧导航收成图标栏，状态记在 localStorage

(function () {
    'use strict';

    var STORAGE_KEY = 'app-sidebar';
    var COLLAPSED = 'collapsed';
    var EXPANDED = 'expanded';
    // 992–1199 之间没有用户选择时默认折叠（首屏脚本里同样的宽度默认）
    var WIDE_BREAKPOINT = 1200;
    var SIDEBAR_BREAKPOINT = 992;
    var ARCHIVE_NAV_KEY = 'app-nav-archive-on';

    function safeNavHref(href) {
        var text = String(href || '').trim();
        if (text.charAt(0) === '/' && text.charAt(1) !== '/') return text;
        return '#';
    }

    function storedChoice() {
        try {
            var value = localStorage.getItem(STORAGE_KEY);
            return value === COLLAPSED || value === EXPANDED ? value : null;
        } catch (e) {
            return null;
        }
    }

    // 用户没手动选过时，宽屏展开、中等宽度折叠；990 以下侧栏隐藏，抽屉与折叠无关
    function defaultCollapsed() {
        if (window.innerWidth < SIDEBAR_BREAKPOINT) return false;
        return window.innerWidth < WIDE_BREAKPOINT;
    }

    function isCollapsed() {
        return document.documentElement.getAttribute('data-sidebar') === COLLAPSED;
    }

    // 折叠后文字被隐藏，用原生 title 补回提示；展开时还原成模板原有的 title
    function syncNavTitles(collapsed) {
        var links = document.querySelectorAll('.sidebar .nav-link');
        links.forEach(function (link) {
            if (collapsed) {
                if (link.getAttribute('title') === null) {
                    var text = link.textContent.replace(/\s+/g, ' ').trim();
                    if (text) {
                        link.setAttribute('title', text);
                        // 折叠态的浮层标签由 data 属性驱动（见 theme-base.css）
                        link.dataset.sidebarLabel = text;
                        link.dataset.sidebarTitle = 'auto';
                    }
                }
            } else if (link.dataset.sidebarTitle === 'auto') {
                link.removeAttribute('title');
                delete link.dataset.sidebarTitle;
                delete link.dataset.sidebarLabel;
            }
        });
    }

    function syncUI(collapsed) {
        var btn = document.getElementById('sidebarCollapseBtn');
        if (btn) {
            btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
            var label = collapsed ? '展开侧栏' : '收起侧栏';
            btn.setAttribute('aria-label', label);
            btn.setAttribute('title', label);
        }
        syncNavTitles(collapsed);
    }

    function setCollapsed(collapsed, persist) {
        document.documentElement.setAttribute(
            'data-sidebar',
            collapsed ? COLLAPSED : EXPANDED
        );
        if (persist !== false) {
            try {
                localStorage.setItem(STORAGE_KEY, collapsed ? COLLAPSED : EXPANDED);
            } catch (e) {
                // 隐私模式下 localStorage 可能不可写，忽略即可
            }
        }
        syncUI(collapsed);
        // 侧栏宽度是过渡出来的：过渡期间滑块逐帧跟随（期间 ResizeObserver 先断开）
        startSidebarFollow();
    }

    // 窗口跨过 1200 / 992 时，如果用户还没有手动选过，就跟着宽度默认值走
    function applyWidthDefault() {
        if (storedChoice()) return;
        var collapsed = defaultCollapsed();
        if (collapsed !== isCollapsed()) setCollapsed(collapsed, false);
    }

    // ---------- 导航选中滑块 ----------
    // 侧栏是整页刷新（MPA），跨页之后要接续上一次的位置：点击时把出发条目索引记进
    // sessionStorage，新页面 <head> 首屏脚本读出来挂 html.js-nav-arriving 与
    // data-nav-from，这里负责先把滑块瞬时放到出发条目上，下一帧再滑到当前选中项。
    // 滑完（transitionend 或兜底超时）摘掉状态重新交给 ResizeObserver。
    // 折叠/展开期间侧栏宽度是过渡出来的，滑块每帧重新贴合选中项，
    // 且不能有 transition 生效（否则每帧都在补一段动画，越滑越歪）。

    var ORIGIN_KEY = 'app-nav-slider-from';
    // 飞行收尾：正常是 transform 过渡结束触发，也可能被折叠接管或兜底超时提前叫停
    var ARRIVAL_TAIL_MS = 480; // 兜底：transitionend 没来（标签页被挂起、滑块在屏幕外）也要收尾
    // 文字色收尾比滑块骑行晚一拍：transform 先到终点，给出发条目的深字留一点淡出时间，
    // 免得滑块刚起步文字就变哑色（文字色本身不做过渡，是瞬时切的）
    var ARRIVAL_TEXT_TAIL_MS = 150;

    var navSlider = null;
    var navObserver = null;
    var FOLLOW_TIMEOUT_MS = 380; // 侧栏宽度过渡 0.3s，留一点余量兜底
    var follow = { active: false, timeoutId: 0, nav: null, link: null };
    var flight = { active: false, nav: null, origin: null, timeoutId: 0, startedAt: 0 };

    function navList() {
        return document.querySelector('.sidebar .sidebar-nav');
    }

    function activeNavLink() {
        var nav = navList();
        return nav ? nav.querySelector('.nav-link.active') : null;
    }

    function ensureSlider(nav) {
        if (!navSlider || navSlider.parentNode !== nav) {
            navSlider = document.createElement('span');
            navSlider.className = 'sidebar-nav__slider';
            navSlider.setAttribute('aria-hidden', 'true');
            nav.appendChild(navSlider);
        }
        return navSlider;
    }

    // 直接按 link 当前矩形写 inline style（无参数时用当前选中项）
    function placeSlider(link) {
        if (link === undefined) link = activeNavLink();
        var nav = navList();
        if (!nav || !link) return;
        var el = ensureSlider(nav);
        // 先把待处理的样式/布局算完再量：侧栏宽度过渡期间每帧布局都会变，
        // 不先同步一次量到的会是上一帧的尺寸，滑块永远落后一帧
        void el.offsetWidth;
        var navRect = nav.getBoundingClientRect();
        var rect = link.getBoundingClientRect();
        el.style.width = rect.width + 'px';
        el.style.height = rect.height + 'px';
        el.style.transform =
            'translate3d(' + (rect.left - navRect.left) + 'px,' +
            (rect.top - navRect.top) + 'px,0)';
        el.classList.add('sidebar-nav__slider--visible');
    }

    // 侧栏宽度一变（折叠/展开、窗口缩放、字体加载）就贴一次
    function watchSliderTargets() {
        if (!window.ResizeObserver) return;
        if (!navObserver) {
            navObserver = new ResizeObserver(function () {
                if (follow.active) return;
                placeSlider(activeNavLink());
            });
        }
        navObserver.disconnect();
        var nav = navList();
        if (nav) navObserver.observe(nav);
        var active = activeNavLink();
        if (active) navObserver.observe(active);
    }

    // ---- 折叠/展开：逐帧跟随（rAF 循环），期间不走 ResizeObserver ----
    // 过渡结束（transitionend 或兜底超时）后最后对齐一次并重新接上 observer。
    function startSidebarFollow() {
        var nav = navList();
        var link = activeNavLink();
        if (!nav || !link) {
            return;
        }
        if (follow.active) {
            follow.link = link;
            return;
        }
        if (navObserver) navObserver.disconnect();
        // 飞行途中开始折叠：先结束飞行，逐帧跟随接管（飞行期的过渡类一并摘掉）
        if (flight.active) {
            window.clearTimeout(flight.timeoutId);
            if (flight.nav) flight.nav.removeEventListener('transitionend', onFlightTransitionEnd);
            flight.active = false;
            clearArrivalFlight();
            placeSlider(link);
        }
        follow.active = true;
        follow.nav = nav;
        follow.link = link;
        ensureSlider(nav);
        // 侧栏宽度过渡期间才让菜单文字跟着做 max-width 收放，其余时间文字宽度是即时的
        document.documentElement.classList.add('is-sidebar-anim');
        // 先同步贴一次再起 rAF：过渡的第一帧就已经在新位置，不会闪一下旧位置
        placeSlider(link);
        window.requestAnimationFrame(followTick);
        follow.timeoutId = window.setTimeout(stopFollow, FOLLOW_TIMEOUT_MS);
        nav.addEventListener('transitionend', onSidebarTransitionEnd);
    }

    function onSidebarTransitionEnd(event) {
        if (!follow.active) return;
        // 只关心侧栏宽度自己的过渡（flex-basis / width / max-width），子项颜色过渡不算
        if (event.target !== follow.nav) return;
        if (event.propertyName !== 'width' && event.propertyName !== 'flex-basis' && event.propertyName !== 'max-width') return;
        stopFollow();
    }

    function followTick() {
        if (!follow.active) return;
        var link = follow.link && follow.link.isConnected ? follow.link : activeNavLink();
        // 先排下一帧再写，保证渲染前的那一帧也用最新位置
        window.requestAnimationFrame(followTick);
        placeSlider(link);
    }

    function stopFollow() {
        if (!follow.active) return;
        follow.active = false;
        window.clearTimeout(follow.timeoutId);
        var nav = follow.nav;
        if (nav) nav.removeEventListener('transitionend', onSidebarTransitionEnd);
        var link = follow.link && follow.link.isConnected ? follow.link : activeNavLink();
        if (link) placeSlider(link);
        follow.nav = null;
        follow.link = null;
        // 文字过渡与侧栏宽度过渡一起结束；摘掉后下一帧的宽度变化都是即时的
        document.documentElement.classList.remove('is-sidebar-anim');
        watchSliderTargets();
    }

    // 错峰入场：给主区各内容块与侧栏菜单项写 --app-stagger-i（上限 8 档）。
    // 模板不逐处手写 style，统一在首屏脚本里补，CSS 只消费变量；
    // 侧栏导航项超过 10 项时仍按上限截断，避免尾部等太久。
    function markStagger() {
        var main = document.querySelector('main.app-main');
        if (main) {
            Array.prototype.forEach.call(main.children, function (child, index) {
                if (!child.style.getPropertyValue('--app-stagger-i')) {
                    child.style.setProperty('--app-stagger-i', String(Math.min(index, 8)));
                }
            });
        }
        var items = document.querySelectorAll('.sidebar .nav.flex-column > .nav-item');
        Array.prototype.forEach.call(items, function (item, index) {
            var link = item.querySelector('.nav-link');
            if (link && !link.style.getPropertyValue('--app-stagger-i')) {
                link.style.setProperty('--app-stagger-i', String(Math.min(index, 8)));
            }
        });
    }

    // ---- 跨页飞行 ----
    // 返回状态：'none'（无出发项）/ 'same'（就是当前项，不必飞）/ 'fly'（已开始滑）
    function startArrivalFlight() {
        // 注意别叫 root：本文件的根元素变量就叫 root，同名 var 会把它顶掉
        var docEl = document.documentElement;
        // 首屏脚本若在 JS 跑起来之前已经摘掉到达态（字体/解析卡顿导致 0.2s 过渡提前走完），
        // 就当这次没得飞，别把滑块再次瞬移过去
        if (!docEl.classList.contains('js-nav-arriving')) return 'none';
        var nav = navList();
        var active = activeNavLink();
        var items = nav ? nav.querySelectorAll('.nav-item .nav-link') : [];
        // 首屏脚本已把记录读走并清掉，这里从 data-nav-from 还原
        var index = parseInt(docEl.getAttribute('data-nav-from'), 10);
        var origin = isNaN(index) ? null : items[index] || null;
        if (!nav || !active || !origin) {
            clearArrivalFlight();
            return 'none';
        }
        if (origin === active) {
            clearArrivalFlight();
            return 'same';
        }
        // 折叠/展开已经在跑的话，逐帧跟随优先，不再叠一段飞行
        if (follow.active) {

            clearArrivalFlight();
            return 'none';
        }
        // 先把滑块无过渡地放到出发条目上：首屏脚本已挂 js-nav-arriving，但 js-nav-flying
        // 还没出现，CSS 会在这段时间关掉 transition；否则滑块会从 DOM 初始位置 (0,0) 滑到出发项，
        // 看起来就像每次都从顶部掉下来。出发条目的文字色在下一帧再切：首帧滑块还没描到
        // 出发条目时，它自己的选中文字色已经在扛，不能让它提前变哑色。
        var el = ensureSlider(nav);
        placeSlider(origin);
        // 先把显隐收回，等真正起飞时由 opacity 过渡在出发项上柔和淡入
        el.classList.remove('sidebar-nav__slider--visible');
        void el.offsetWidth;
        flight.active = true;
        flight.nav = nav;
        flight.origin = origin;
        flight.startedAt = window.performance && performance.now ? performance.now() : 0;
        flight.timeoutId = window.setTimeout(endArrivalFlight, ARRIVAL_TAIL_MS);
        window.requestAnimationFrame(function () {
            if (!flight.active) return;
            window.requestAnimationFrame(function () {
                if (!flight.active) return;
                // 飞行真正开跑：出发条目这一拍才切成选中文字色（滑块已经描在它上面）
                origin.classList.add('is-nav-origin');
                // 监听装在这里：之前那一次瞬移的 transitionend 已经过去了，剩下的事件都是飞行本身
                nav.addEventListener('transitionend', onFlightTransitionEnd);
                document.documentElement.classList.add('js-nav-flying');
                placeSlider(activeNavLink());
            });
        });
        return 'fly';
    }

    function onFlightTransitionEnd(event) {
        if (!flight.active) return;
        if (event.target !== navSlider || event.propertyName !== 'transform') return;
        // 滑块到位：先摘过渡类（此后滑块又回到瞬时贴合），文字色留一小段尾巴再收
        var elapsed = window.performance && performance.now ? performance.now() - flight.startedAt : ARRIVAL_TAIL_MS;
        flight.active = false;
        window.clearTimeout(flight.timeoutId);
        if (flight.nav) flight.nav.removeEventListener('transitionend', onFlightTransitionEnd);
        document.documentElement.classList.remove('js-nav-arriving');
        document.documentElement.classList.remove('js-nav-flying');
        document.documentElement.removeAttribute('data-nav-from');
        placeSlider(activeNavLink());
        watchSliderTargets();
        var origin = flight.origin;
        flight.origin = null;
        flight.nav = null;
        if (origin) {
            window.setTimeout(function () {
                origin.classList.remove('is-nav-origin');
            }, Math.max(0, ARRIVAL_TEXT_TAIL_MS - elapsed));
        }
    }

    function endArrivalFlight() {
        if (!flight.active) return;
        flight.active = false;
        window.clearTimeout(flight.timeoutId);
        if (flight.nav) flight.nav.removeEventListener('transitionend', onFlightTransitionEnd);
        clearArrivalFlight();
        // 过渡已摘掉，这里按当前矩形对齐一次：飞行途中侧栏若有宽度变化（窗口缩放）也一并校正
        placeSlider(activeNavLink());
        watchSliderTargets();
    }

    function clearArrivalFlight() {
        var docEl = document.documentElement;
        if (flight.origin) flight.origin.classList.remove('is-nav-origin');
        flight.origin = null;
        flight.nav = null;
        docEl.classList.remove('js-nav-arriving');
        docEl.classList.remove('js-nav-flying');
        docEl.removeAttribute('data-nav-from');
    }

    // 点击侧栏导航时记住出发条目（DOM 顺序索引），下一张页面据此起飞。
    // 不拦链接跳转：记录写好就交给浏览器正常导航。
    function rememberOrigin(event) {
        if (event.defaultPrevented || event.button !== 0) return;
        // Chromium 的自动填充也会派发 click：它点的是表单里的字段，不是用户要去的导航，
        // 记下来会让下一页把滑块从错的地方起飞
        if (event.sourceCapabilities && event.sourceCapabilities.autofill) return;
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        var link = event.target && event.target.closest ? event.target.closest('.sidebar .sidebar-nav .nav-link') : null;
        if (!link) return;
        var nav = navList();
        if (!nav) return;
        var links = nav.querySelectorAll('.nav-item .nav-link');
        var current = activeNavLink();
        var index = Array.prototype.indexOf.call(links, current);
        if (index < 0) return;
        // 点的是当前页就不记，免得刷新时自己滑自己
        if (link === current) return;
        try {
            sessionStorage.setItem(ORIGIN_KEY, String(index));
        } catch (e) {
            // 隐私模式下 sessionStorage 可能不可写，忽略即可
        }
    }

    function initNavSlider() {
        var nav = navList();
        if (!nav) return;

        // 先挂 js-nav-slider（首屏脚本已加，这里兜底）：侧栏菜单的入场动画是淡入（不带
        // translateY），量到的就是最终位置。跨页到达时先把滑块放到出发条目，再下一帧
        // 滑到当前选中项；其余情况同一同步任务里直接落位，没有任何过渡。
        document.documentElement.classList.add('js-nav-slider');
        if (startArrivalFlight() !== 'fly') {
            placeSlider(activeNavLink());
            watchSliderTargets();
        }
    }

    // 离线数据导航项显隐：整页渲染，配置启停后通过 sessionStorage 对比上一页状态，
    // 新出现时补一次入场动画（站内跳转默认 data-nav="quiet" 会静音侧栏动画）。
    function syncArchiveNavPresence() {
        var item = document.querySelector('.sidebar-nav .sidebar-nav__archive');
        var nowOn = Boolean(item);
        var prev = null;
        try {
            prev = sessionStorage.getItem(ARCHIVE_NAV_KEY);
            sessionStorage.setItem(ARCHIVE_NAV_KEY, nowOn ? '1' : '0');
        } catch (e) {
            // 隐私模式下 sessionStorage 可能不可写，忽略即可
        }
        if (item && prev === '0') {
            item.classList.add('is-nav-entering');
            window.setTimeout(function () {
                item.classList.remove('is-nav-entering');
            }, 400);
        }
    }

    function init() {
        var collapsed = isCollapsed();
        // 首屏脚本已按宽度写好默认值；这里兜底一次（脚本被缓存或异常时）
        if (!storedChoice() && defaultCollapsed() !== collapsed) {
            collapsed = defaultCollapsed();
            document.documentElement.setAttribute(
                'data-sidebar',
                collapsed ? COLLAPSED : EXPANDED
            );
        }
        syncUI(collapsed);
        markStagger();
        syncArchiveNavPresence();
        initNavSlider();
        // 侧栏导航是整页跳转，记录出发条目用点击委托，不拦默认行为
        var sidebar = document.querySelector('.sidebar');
        if (sidebar) {
            sidebar.addEventListener('click', rememberOrigin);
        }
        var btn = document.getElementById('sidebarCollapseBtn');
        if (btn) {
            btn.addEventListener('click', function () {
                setCollapsed(!isCollapsed());
            });
        }
        // 仅在宽屏（992 起侧栏可见）时支持折叠；窄屏折叠状态与抽屉无关
        window.addEventListener('resize', function () {
            if (window.innerWidth < SIDEBAR_BREAKPOINT) syncNavTitles(false);
            else syncNavTitles(isCollapsed());
            applyWidthDefault();
        });
    }

    function iconHtml(name) {
        var safe = String(name || 'grid').replace(/[^a-z0-9-]/g, '');
        return '<i class="anim-icon anim-icon--' + safe + ' me-2" aria-hidden="true"></i>';
    }

    function syncItems(items) {
        var nav = navList();
        if (!nav || !Array.isArray(items)) return;
        var existing = {};
        nav.querySelectorAll('[data-nav-id]').forEach(function (link) {
            existing[link.getAttribute('data-nav-id')] = true;
        });
        var incoming = {};
        items.forEach(function (item) {
            incoming[item.id] = item;
        });
        Object.keys(existing).forEach(function (id) {
            if (!incoming[id]) {
                var link = nav.querySelector('[data-nav-id="' + id + '"]');
                if (link && link.parentElement) link.parentElement.remove();
            }
        });
        items.forEach(function (item) {
            if (existing[item.id]) return;
            var li = document.createElement('li');
            li.className = (item.desktop_item_class || 'nav-item mb-1') +
                (item.extra_item_class ? ' ' + item.extra_item_class : '');
            li.classList.add('is-nav-entering');
            var a = document.createElement('a');
            a.className = 'nav-link';
            a.setAttribute('data-nav-id', item.id);
            a.href = safeNavHref(item.href);
            a.innerHTML = iconHtml(item.icon) + '<span class="nav-link__text">' +
                String(item.title || '').replace(/</g, '') + '</span>';
            li.appendChild(a);
            nav.appendChild(li);
            window.setTimeout(function () {
                li.classList.remove('is-nav-entering');
            }, 400);
        });
        if (typeof window.showToast === 'function') {
            window.showToast('侧栏已更新', 'info');
        }
        placeSlider(activeNavLink());
    }

    window.SidebarNav = {
        syncItems: syncItems
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
