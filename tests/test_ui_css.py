"""UI 布局 CSS 回归：主题切换控件与页面操作按钮的窄屏表现。"""

import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _css(name: str) -> str:
    return (_REPO_ROOT / "static/css" / name).read_text(encoding="utf-8")


def _block(css: str, selector: str) -> str:
    """提取选择器对应的声明块内容。"""
    return css.split(f"{selector} {{", 1)[1].split("}", 1)[0]


def _last_media_block(css: str, query: str) -> str:
    """提取最后一个同名媒体查询的整块内容（按大括号配对）。"""
    head = f"@media {query} {{"
    start = css.rindex(head) + len(head)
    depth = 1
    idx = start
    while depth and idx < len(css):
        if css[idx] == "{":
            depth += 1
        elif css[idx] == "}":
            depth -= 1
        idx += 1
    return css[start : idx - 1]


class TestThemeToggleAlignment:
    """主题切换胶囊：圆点与图标的居中、配色约束。"""

    def test_active_icons_follow_theme_color(self):
        """亮起的图标使用主题色：亮色下是太阳，暗色下是月亮。"""
        css = _css("dashboard.css")
        sun = _block(css, ".theme-toggle-capsule__icon--sun")
        assert "color: var(--app-primary)" in sun
        moon = _block(
            css,
            ".btn-toolbar:has(.header-theme-switcher) .theme-toggle-capsule--dark "
            ".theme-toggle-capsule__icon--moon",
        )
        assert "color: var(--app-primary)" in moon

    def test_thumb_vertically_centered(self):
        """圆点须垂直居中：轨道有 1px 边框，用固定 top 会让圆点偏低 1px。"""
        block = _block(
            _css("dashboard.css"),
            ".btn-toolbar:has(.header-theme-switcher) .theme-toggle-capsule__thumb",
        )
        assert "top: 50%" in block
        assert "translateY(-50%)" in block

    def test_thumb_travel_excludes_track_border(self):
        """圆点行程须扣掉轨道左右各 1px 边框，否则暗色态圆点与月亮图标错位。"""
        css = _css("dashboard.css")
        travel = css.split("--theme-toggle-travel:", 1)[1].split(";", 1)[0]
        assert "2px" in travel
        block = _block(
            css,
            ".btn-toolbar:has(.header-theme-switcher) .theme-toggle-capsule--dark"
            " .theme-toggle-capsule__thumb",
        )
        assert "translate(var(--theme-toggle-travel), -50%)" in block

    def test_toggle_icons_centered_on_thumb(self):
        """日/月图标按自身中心对齐圆点中心，而非按图标边缘定位。"""
        css = _css("dashboard.css")
        sun = _block(
            css,
            ".btn-toolbar:has(.header-theme-switcher) .theme-toggle-capsule__icon--sun",
        )
        moon = _block(
            css,
            ".btn-toolbar:has(.header-theme-switcher) .theme-toggle-capsule__icon--moon",
        )
        assert "translate(-50%, -50%)" in sun
        assert "translate(50%, -50%)" in moon


class TestActionCapsule:
    """操作按钮胶囊：窄屏内部分段不换行、整体收窄。"""

    # dashboard.html 唯一一处胶囊在「我在追的放送」卡片头部，该卡片已暂时隐藏
    TEMPLATES = {
        "config.html": 2,
        "mappings.html": 4,
        "bangumi_archive.html": 1,
        "bangumi_replay.html": 1,
        "logs.html": 1,
    }

    @staticmethod
    def _template(name: str) -> str:
        return (_REPO_ROOT / "templates" / name).read_text(encoding="utf-8")

    @staticmethod
    def _page_source(name: str) -> str:
        """页面模板 + 同页外链脚本（表格行动作胶囊在 static/js/mappings.js 里生成）。"""
        source = (_REPO_ROOT / "templates" / name).read_text(encoding="utf-8")
        js = _REPO_ROOT / "static/js" / name.replace(".html", ".js")
        if js.exists():
            source += "\n" + js.read_text(encoding="utf-8")
        return source

    def test_capsules_marked_in_templates(self):
        """各操作胶囊在模板中带统一类名（含 btn-group-sm 与修饰类）。"""
        for name, count in self.TEMPLATES.items():
            found = re.findall(
                r'class="btn-group[^"]*app-action-capsule', self._page_source(name)
            )
            assert len(found) == count, name

    def test_archive_specific_class_removed(self):
        """归档页使用共享胶囊类，无专用类名。"""
        for name in self.TEMPLATES:
            assert "archive-page-actions" not in self._template(name), name

    def test_row_action_capsules_marked(self):
        """映射列表的行内操作按钮同样使用胶囊类，保持单行。"""
        mappings = self._page_source("mappings.html")
        assert mappings.count("btn-group btn-group-sm app-action-capsule") == 2

    def test_fill_and_inline_modifiers_marked(self):
        """卡片内胶囊标记 --fill，两键标题胶囊标记 --inline。"""
        assert self._template("config.html").count("app-action-capsule--fill") == 2
        mappings = self._template("mappings.html")
        assert mappings.count("app-action-capsule--fill") == 1
        assert mappings.count("app-action-capsule--inline") == 1
        assert self._template("logs.html").count("app-action-capsule--inline") == 1

    def test_capsule_never_wraps(self):
        """胶囊内部分段不换行，避免按钮被拆行。"""
        block = _block(_css("pages.css"), ".btn-group.app-action-capsule")
        assert "flex-wrap: nowrap" in block

    def test_narrow_screen_capsule_shrinks_to_content(self):
        """窄屏下胶囊按内容收缩，覆盖标题区与配置表单的撑满/列向规则。"""
        media = _last_media_block(_css("pages.css"), "(max-width: 767.98px)")
        rule = media.split(".btn-group.app-action-capsule {", 1)[1].split("}", 1)[0]
        assert "width: auto" in rule
        assert "flex-direction: row" in rule
        assert "flex-wrap: nowrap" in rule
        assert "--app-capsule-padding-x: 0.625rem" in rule
        assert "--app-capsule-font-size: 0.875rem" in rule

    def test_narrow_screen_buttons_keep_natural_width(self):
        """窄屏按钮不参与拉伸、文字不换行，内边距与字号按变量收紧。"""
        block = _block(_css("pages.css"), ".btn-group.app-action-capsule .btn")
        assert "flex: 0 0 auto" in block
        assert "padding: 0.3125rem var(--app-capsule-padding-x)" in block
        assert "font-size: var(--app-capsule-font-size)" in block
        assert "white-space: nowrap" in block
        assert "margin-bottom: 0" in block

    def test_config_form_capsule_keeps_row_and_end_radius(self):
        """配置表单的窄屏规则把表单内按钮组设为列向并给每个按钮单独加圆角；
        胶囊保持整行与首尾圆角，维持莲藕外形。"""
        media = _last_media_block(_css("pages.css"), "(max-width: 767.98px)")
        assert ".config-form .btn-group.app-action-capsule .btn {" in media
        assert "border-radius: 0 !important" in media
        assert "border-top-left-radius: var(--app-radius-btn) !important" in media
        assert "border-bottom-right-radius: var(--app-radius-btn) !important" in media

    def test_extreme_narrow_resets_compact_metrics(self):
        """窄屏与最窄视口各有收紧档，均只作用于按内容收缩的胶囊。"""
        css = _css("pages.css")
        for query, padding, font in (("(max-width: 575.98px)", "0.5rem", "0.8125rem"),):
            media = _last_media_block(css, query)
            assert f"--app-capsule-padding-x: {padding}" in media, query
            assert f"--app-capsule-font-size: {font}" in media, query
            assert ":not(.app-action-capsule--fill)" in media, query

    def test_generic_mobile_btn_group_wrap_is_overridden(self):
        """通用移动端 .btn-group 的 wrap 规则须被胶囊规则覆盖（胶囊规则在其后）。"""
        css = _css("pages.css")
        assert css.rindex(".btn-group.app-action-capsule {") > css.index(".btn-group {")

    def test_fill_capsules_track_container_width(self):
        """卡片内胶囊占满容器宽度并限宽，分段等比分配。"""
        media = _last_media_block(_css("pages.css"), "(max-width: 767.98px)")
        assert ".btn-group.app-action-capsule--fill {" in media
        fill = media.split(".btn-group.app-action-capsule--fill {", 1)[1].split("}", 1)[
            0
        ]
        assert "width: 100%" in fill
        assert "max-width: 24rem" in fill
        segment = media.split(".btn-group.app-action-capsule--fill .btn {", 1)[1].split(
            "}", 1
        )[0]
        assert "flex: 1 1 0" in segment

    def test_inline_capsules_sit_beside_title(self):
        """两键胶囊在窄屏与标题同排靠右，标题超出时省略。"""
        media = _last_media_block(_css("pages.css"), "(max-width: 767.98px)")
        assert (
            ".app-main>.d-flex:first-child:has(.app-action-capsule--inline) {" in media
        )
        header = media.split(
            ".app-main>.d-flex:first-child:has(.app-action-capsule--inline) {", 1
        )[1].split("}", 1)[0]
        assert "flex-direction: row" in header
        assert "justify-content: space-between" in header
        title = media.split(".app-action-capsule--inline) .app-page-title {", 1)[
            1
        ].split("}", 1)[0]
        assert "text-overflow: ellipsis" in title

    def test_inline_capsules_drop_below_on_tiny_screens(self):
        """最窄视口下两键胶囊位于标题下方，卡片内胶囊同步收紧。"""
        media = _last_media_block(_css("pages.css"), "(max-width: 575.98px)")
        assert "flex-direction: column" in media
        assert ".btn-group.app-action-capsule--fill {" in media
        assert "--app-capsule-padding-x: 0.375rem" in media

    def test_config_actions_card_spaces_wrapped_capsules(self):
        """配置操作卡片的两个胶囊由 flex 容器承载，换行时保留间距。"""
        assert (
            "card-body d-flex flex-wrap align-items-center justify-content-center gap-3 py-4"
            in self._template("config.html")
        )


class TestArchiveUploadRow:
    """Archive 上传行：文件选择与导入按钮保持单行。"""

    @staticmethod
    def _template(name: str) -> str:
        return (_REPO_ROOT / "templates" / name).read_text(encoding="utf-8")

    def test_archive_upload_row_marked(self):
        """Archive 上传行带专用类名，与按钮胶囊区分。"""
        assert 'class="input-group archive-upload-row mb-3"' in self._template(
            "bangumi_archive.html"
        )

    def test_archive_upload_row_stays_one_line(self):
        """上传行的文件选择与导入按钮保持单行，文件框可收缩。"""
        css = _css("pages.css")
        block = _block(css, ".input-group.archive-upload-row")
        assert "flex-wrap: nowrap" in block
        control = _block(css, ".input-group.archive-upload-row .form-control")
        assert "min-width: 0" in control


class TestProgressBarAnimation:
    """进度条：条纹可见、可停、结束态用状态色。"""

    def test_fill_uses_solid_color_so_state_class_wins(self):
        """底色必须是 background-color：渐变简写会盖掉 bg-success 等状态色。"""
        block = _block(_css("components.css"), ".progress-bar")
        assert "background-color: var(--app-primary)" in block
        assert "background: var(--app-gradient-primary)" not in block

    def test_stripes_stack_on_top_of_fill(self):
        """条纹只覆盖 background-image，才能叠在底色之上。"""
        block = _block(_css("components.css"), ".progress-bar-striped")
        assert "background-image: linear-gradient(" in block
        assert "background-size: 0.9rem 0.9rem" in block

    def test_animation_uses_project_keyframes(self):
        """动画指向本仓库的 keyframes，慢一点更稳，避免高频重绘看着抖。"""
        css = _css("components.css")
        assert "animation: app-progress-stripes 1.1s linear infinite" in _block(
            css, ".progress-bar-animated"
        )
        keyframes = css.split("@keyframes app-progress-stripes {", 1)[1]
        assert "background-position: 0.9rem 0" in keyframes

    def test_reduced_motion_stops_animation(self):
        """系统开启减少动效时不再流动。"""
        block = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        assert ".progress-bar-animated" in block
        assert "animation: none" in block

    def test_archive_progress_bar_animation_is_stage_driven(self):
        """导入进度条由阶段决定是否显示条纹，完成后停在纯色。"""
        html = (_REPO_ROOT / "templates/bangumi_archive.html").read_text(
            encoding="utf-8"
        )
        js = (_REPO_ROOT / "static/js/bangumi_archive.js").read_text(encoding="utf-8")
        assert 'class="progress-bar"' in html
        assert "progress-bar-animated progress-bar-striped" not in html
        assert "bar.classList.toggle('progress-bar-animated', busy)" in js
        assert "['idle', 'done', 'error', 'skipped'].includes(stage)" in js

    def test_upgrade_progress_bar_stops_at_completion(self):
        """一键升级进度条在完成后摘下动画，避免 100% 还在流动。"""
        js = (_REPO_ROOT / "static/js/upgrade.js").read_text(encoding="utf-8")
        assert "function setBarRunning(running)" in js
        assert js.count("setBarRunning(false)") == 2


class TestDashboardRealtime:
    """首页实时更新：SSE 接线、增量插入与变化动效。"""

    def test_dashboard_opens_stats_stream(self):
        """仪表板通过一条 SSE 连接接收统计/热力图/最近记录。"""
        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        assert "new EventSource('/api/stats/stream')" in js
        assert "source.addEventListener('dashboard'" in js
        # 首屏静态数据落地后才连流，避免两路同时渲染
        assert "dashboardLoaded = true" in js
        assert "connectDashboardStream()" in js

    def test_new_records_slide_in_with_queue_motion(self):
        """新记录从顶部滑入，旧条目整体下移，末尾的滑出。"""
        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        assert "function prependTimelineRecords(records)" in js
        assert "track.insertBefore(scratch.firstElementChild, firstItem)" in js
        # 队列动效：插入前记录旧位置，插入后按位移补间；末尾条目脱离文档流滑出
        assert "const beforeTops = new Map()" in js
        assert "const delta = before - item.getBoundingClientRect().top" in js
        assert "const overflow = items.slice(DASHBOARD_TIMELINE_LIMIT)" in js
        assert "item.style.position = 'absolute'" in js
        assert "anim.onfinish = function () {" in js

    def test_stat_values_animate_on_change(self):
        """数字变化才触发动画，值没变不动。"""
        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        assert "function setStatValue(id, value)" in js
        assert "el.classList.add('stats-value--updated')" in js
        # 首屏数字从 0 累加，更新时从当前值补间
        assert "function animateStatNumber(el, value)" in js
        assert "el._statRaf = requestAnimationFrame(tick)" in js
        assert (
            "animateStatNumber(\n            document.getElementById('total-syncs'),"
            in js
        )

        css = _css("dashboard.css")
        assert "animation: stats-value-bump" in _block(css, ".stats-value--updated")
        assert "@keyframes stats-value-bump {" in css
        assert "animation: tl-item-highlight" in _block(css, ".tl-item--new::after")

    def test_realtime_has_no_status_dot(self):
        """实时连接不再挂绿点，改由排队动效表达。"""
        html = (_REPO_ROOT / "templates/dashboard.html").read_text(encoding="utf-8")
        assert "dashboardLiveDot" not in html
        assert "dashboard-live-dot" not in html

        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        assert "dashboardLiveDot" not in js
        assert "dashboard-live-dot" not in _css("dashboard.css")

    def test_realtime_animations_respect_reduced_motion(self):
        """系统要求减少动效时不再跳动与高亮。"""
        block = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        for selector in (
            ".stats-value--updated",
            ".tl-item--new::after",
            ".dashboard-edit-hint",
        ):
            assert selector in block

        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        assert "function chartAnimationDuration()" in js
        assert "animation: { duration: chartAnimationDuration() }" in js
        assert "animation: { duration: 200 }" not in js


class TestDashboardEditMode:
    """首页卡片的拖动 / 拉伸只在「自定义」编辑态可用。"""

    def test_handles_hidden_until_editing(self):
        css = _css("dashboard.css")
        chrome = _block(css, ".dashboard-card__chrome")
        resize = _block(css, ".dashboard-card__resize")
        assert "opacity: 0" in chrome and "pointer-events: none" in chrome
        assert "opacity: 0" in resize and "pointer-events: none" in resize
        # 只有编辑态（body.is-dashboard-editing）才亮出把手
        assert "body.is-dashboard-editing .dashboard-card__chrome" in css
        assert "body.is-dashboard-editing .dashboard-card__resize" in css
        assert ".dashboard-grid__item:hover .dashboard-card__chrome" not in css

    def test_header_is_grab_handle_only_in_edit_mode(self):
        css = _css("dashboard.css")
        header = _block(css, ".dashboard-grid__item .card-header")
        assert "cursor: grab" not in header
        assert "body.is-dashboard-editing .dashboard-grid__item .card-header" in css

    def test_pointer_drag_requires_edit_mode(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        assert "var editing = false" in js
        assert "if (!editing || event.button !== 0 || isMobile()) return" in js
        assert "function setEditing(next)" in js
        assert "classList.toggle('is-dashboard-editing', editing)" in js
        assert "dashboardManageCardsBtn" in js

    def test_customize_button_toggles_edit_mode(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        html = (_REPO_ROOT / "templates/dashboard.html").read_text(encoding="utf-8")
        # 顶栏「自定义」进入编辑态，编辑态里才出现「管理卡片」按钮（点开弹窗）
        assert 'id="dashboardCustomizeBtn"' in html
        assert 'id="dashboardManageCardsBtn"' in html
        assert "setEditing(!editing)" in js
        assert "manage.addEventListener('click', openModal)" in js
        assert "event.key !== 'Escape'" in js

    def test_active_chip_paints_track_not_outer_button(self):
        """编辑态高亮画在胶囊 __track 上，外层 button 保持透明。"""
        css = _css("dashboard.css")
        assert ".inbox-header-chip.is-active .inbox-header-chip__track" in css
        active_outer = _block(css, ".inbox-header-chip")
        assert "background: transparent" in active_outer
        track = _block(css, ".inbox-header-chip.is-active .inbox-header-chip__track")
        assert "background: rgba(var(--app-primary-rgb), 0.12)" in track
        assert "border-color: rgba(var(--app-primary-rgb), 0.55)" in track

    def test_edit_hint_bar_is_in_template_and_shown_while_editing(self):
        html = (_REPO_ROOT / "templates/dashboard.html").read_text(encoding="utf-8")
        assert 'class="dashboard-edit-hint"' in html
        assert "dashboard-edit-hint__desktop" in html
        assert "dashboard-edit-hint__mobile" in html
        assert "拖动换位" in html
        assert "只改这一张的大小" in html
        css = _css("dashboard.css")
        assert "display: none" in _block(css, ".dashboard-edit-hint")
        shown = _block(css, "body.is-dashboard-editing .dashboard-edit-hint")
        assert "display: block" in shown
        assert "animation: app-fade-in" in shown
        assert "@keyframes app-fade-in {" in _css("app-anim.css")
        reduced = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        assert ".dashboard-edit-hint" in reduced

    def test_mobile_toolbar_reserves_manage_chip_slot(self):
        css = _css("dashboard.css")
        assert "chipManage" in css
        assert "#dashboardManageCardsBtn" in css
        assert "grid-area: chipManage" in css
        assert (
            "body.is-dashboard-editing main.app-main>.d-flex:has(.header-theme-switcher)"
            in css
        )

    def test_mobile_grid_is_two_column_stats(self):
        css = _css("dashboard.css")
        tablet = _last_media_block(css, "(max-width: 991.98px)")
        assert "grid-template-columns: 1fr 1fr" in tablet
        assert '[data-card-group="activity"]' in tablet
        assert '[data-card-group="llm"]' in tablet
        assert "dashboard-card__chrome" in tablet
        assert "display: none" in tablet
        assert "dashboard-edit-hint__mobile" in tablet

    def test_mobile_breakpoint_matches_css(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        assert "var MOBILE_MAX_WIDTH = 991" in js
        assert "window.innerWidth <= MOBILE_MAX_WIDTH" in js


class TestDashboardContentFit:
    """内容高度随数据变化的卡片按内容长高，避免默认高度截断内容。"""

    def test_fit_height_cards_grow_to_content(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        assert "function fitCardHeight(el, item)" in js
        assert "function fitHeights()" in js
        assert "if (natural <= item.h) return false" in js
        assert (
            "document.addEventListener('dashboard:content-changed', scheduleFit)" in js
        )

    def test_activity_columns_align_even_when_fit_did_not_grow(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        fit_fn = js[
            js.index("function fitHeights()") : js.index("function scheduleFit(")
        ]
        assert "if (changed) compact(gap)" in fit_fn
        assert "if (alignActivityColumns(gap)) changed = true" in fit_fn
        assert "if (!changed) return" not in fit_fn
        init_fn = js[js.index("function init()") :]
        assert "alignActivityColumns(gap)" in init_fn
        assert "leftBottom > rightBottom" in js

    def test_grid_cards_fill_cell_height(self):
        css = _css("dashboard.css")
        card = _block(css, ".dashboard-grid__item > .dashboard-card__body > .card")
        assert "height: 100%" in card
        body = _block(css, ".dashboard-card__body")
        assert "height: 100%" in body

    def test_dashboard_notifies_content_changes(self):
        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        assert "function notifyContentChanged()" in js
        assert "new CustomEvent('dashboard:content-changed')" in js
        # 函数定义 + 首屏落地 + 实时推送 + 热力图空数据 + 热力图 DOM 写入
        assert js.count("notifyContentChanged()") == 5
        render_fn = js[
            js.index("function renderHeatmap") : js.index(
                "function updateHeatmapLegend"
            )
        ]
        assert render_fn.count("notifyContentChanged()") == 2

    def test_heatmap_overflow_does_not_clip_last_column(self):
        css = _css("dashboard.css")
        container = _block(css, ".heatmap-container")
        assert "overflow-x: auto" in container
        assert "overflow: hidden" not in container

    def test_legacy_stats_height_migrates_without_storage_bump(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        assert "var STORAGE_VERSION = 2" in js
        assert "var FALLBACK_HEIGHT = 128" in js
        assert "var LEGACY_DEFAULT_HEIGHT = 106" in js
        assert "h === LEGACY_DEFAULT_HEIGHT" in js
        assert "registeredH === FALLBACK_HEIGHT" in js
        assert "var HEIGHT_STEP = 8" in js
        assert "'sync-timeline': [780, 736]" in js
        assert "'sync-daily-trend': [556, 432]" in js
        assert "'sync-heatmap': [280]" in js

    def test_drag_reflows_others_without_compacting_pinned_card(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        assert "function previewDrag()" in js
        assert "function alignActivityColumns(gap)" in js
        assert "function columnCluster(id, layout, gap)" in js
        assert "function layoutDragMove(target, gap)" in js
        assert "function packClusters(order, gap, columns)" in js
        assert "function insertIndexFromPointer(" in js
        assert "x > 0 && x + width > columns" in js
        assert "layoutDragMove(dragState.target, gap)" in js
        css = _css("dashboard.css")
        assert ".dashboard-grid.is-interacting .dashboard-grid__item {" not in css
        assert ".dashboard-grid__item.is-resizing {" in css

    def test_resize_does_not_move_others_until_drop(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        preview = js[
            js.index("function previewDrag()") : js.index("function onPointerUp(")
        ]
        assert "reflowAround" not in preview
        assert "pushDown(" not in preview
        assert "layoutDragMove(dragState.target, gap)" in preview
        drop = js[
            js.index("function onPointerUp()") : js.index("function onPointerDown(")
        ]
        assert "current.mode === 'resize'" in drop
        assert "pushDown(current.id, metrics().gap)" in drop
        css = _css("dashboard.css")
        assert ".dashboard-grid:has(.is-resizing) .dashboard-grid__item" in css

    def test_resize_snaps_to_column_and_height_step(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        move = js[
            js.index("function onPointerMove(") : js.index("function previewDrag(")
        ]
        assert "Math.round((origin.w * m.stride + dx) / m.stride)" in move
        assert "Math.round((origin.h + dy) / HEIGHT_STEP) * HEIGHT_STEP" in move
        assert "function pointerOnGrid(event)" in js
        assert "function slotContains(" in js
        assert "slotContains(currentSlot, pointerCol, pointerY)" in js

    def test_drag_reorders_cards_like_editing_home_screen(self):
        """指针拖动：按可见卡片顺序流式重排（交换 / 自动补位），邻居要过渡。"""
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        assert "function sortedPreview()" in js
        assert "function dragClusters(base, gap)" in js
        assert "function packOrder(clusters, gap, columns)" in js
        assert "function applySortedDrag(index, gap)" in js
        assert "function previewSortedDrag(m, gap)" in js
        assert "function dropWithFlip(current)" in js
        assert "var SLOT_HYSTERESIS = 12" in js
        assert "var DROP_DURATION = 220" in js
        assert "previewSortedDrag(mm, mm.gap)" in js
        # 拖动中：只有被拖卡（is-dragging）关过渡，邻居走 CSS transition 滑到新槽位
        css = _css("dashboard.css")
        assert ".dashboard-grid.is-interacting .dashboard-grid__item," not in css
        assert (
            ".dashboard-grid__item.is-dragging,\n.dashboard-grid__item.is-resizing {"
            in css
        )
        assert "transition: none" in _block(
            css, ".dashboard-grid__item.is-dragging,\n.dashboard-grid__item.is-resizing"
        )

    def test_drop_flips_dragged_card_and_persists(self):
        """松手：被拖卡 FLIP 滑落到渠位（不瞬跳），并落盘。"""
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        drop = js[
            js.index("function dropWithFlip(current)") : js.index(
                "function onPointerDown("
            )
        ]
        assert "is-dragging" in drop
        assert "prefersReducedMotion" in drop
        assert "persist()" in drop
        assert "DROP_DURATION" in drop
        up = js[
            js.index("function onPointerUp()") : js.index("function onPointerDown(")
        ]
        assert "assignLayout(current.displayLayout)" in up
        assert "dropWithFlip(current)" in up


class TestRecordDetailCopy:
    """同步记录详情：步骤状态文案、说明去重与封面。"""

    def test_step_badges_follow_pipeline_stage(self):
        """同一个 hit 在不同阶段说不同的话，不再一律叫「命中」。"""
        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        assert "STEP_STAGE_STATUS_LABELS" in js
        assert "getStepStatusMeta(status, step.stage)" in js
        # 徽标上不再出现「命中 / 未命中」这种内部术语
        assert "hit: '命中'" not in js
        assert "miss: '未命中'" not in js

    def test_step_reason_is_normalized_and_deduped(self):
        """说明文字展示前翻译，与总览卡重复的不再重复显示。"""
        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        assert "RECORD_TEXT_REWRITES" in js
        assert "normalizeRecordText(step.reason)" in js
        assert "reasonText !== options.heroMessage" in js

    def test_links_inside_steps_are_deduped(self):
        """同一条目/单集在多个步骤里只挂一次链接。"""
        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        assert "seen.subjects.has" in js
        assert "seen.episodes.has" in js

    def test_detail_uses_embedded_trace_without_second_request(self):
        """详情接口已返回 match_trace，弹窗直接解析，避免重复请求。"""
        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        assert "function loadMatchTraceContent(record)" in js
        assert "const trace = parseRecordMatchTrace(record);" in js
        assert "loadMatchTraceContent(record);" in js
        assert "/api/match-records/" not in js

    def test_poster_shown_in_modal_header(self):
        """详情弹窗头部左侧显示条目封面。"""
        html = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        assert 'id="record-detail-modal-poster"' in html

        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        assert "function setRecordPoster(subjectId)" in js
        assert "/poster" in js

        css = _css("records-detail.css")
        assert "align-self: stretch" in _block(css, ".record-detail-modal__poster")


class TestRecordDetailHeaderLayout:
    """详情弹窗头部：海报 + 标题 + 元信息 + 胶囊，状态不重复表达。"""

    def test_status_icon_removed_from_header(self):
        """同步结果由下方总览卡表达，头部不再放重复的状态图标。"""
        html = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        assert "record-detail-modal__status" not in html
        assert "record-detail-modal__status" not in _css("records-detail.css")

    def test_match_method_is_single_capsule(self):
        """匹配方式只套一层胶囊：不再把 Bootstrap badge 塞进 chip 里。"""
        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        assert "window.getMatchMethodMeta" in js
        assert "record-detail-modal__chip--match-method" not in js
        assert "renderMatchMethodBadge(" not in js

        css = _css("records-detail.css")
        for tone in ("primary", "success", "warning", "info", "danger"):
            assert f".record-detail-modal__chip--match-{tone}" in css

    def test_poster_sits_left_of_title(self):
        """头部位图是条目封面，高度跟着右侧文字块走（窄屏也不会矮一截）。"""
        html = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        poster_at = html.index('id="record-detail-modal-poster"')
        head_at = html.index('class="record-detail-modal__head"')
        assert poster_at < head_at

        css = _css("records-detail.css")
        block = _block(css, ".record-detail-modal__poster")
        assert "align-self: stretch" in block
        assert "flex: 0 0 auto" in block
        assert "aspect-ratio" not in block
        assert "object-fit: cover" in _block(css, ".record-detail-modal__poster img")

    def test_header_chips_skip_facts_repeated_below(self):
        """条目 / 单集 / 置信度在流水线各步骤里都有，头部不再重复。"""
        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        chips_fn = js[
            js.index("function renderPipelineSummaryChips") : js.index(
                "function setRecordSummaryHtml"
            )
        ]
        assert "bgm.tv/subject/" not in chips_fn
        assert "bgm.tv/ep/" not in chips_fn
        assert "chip--score" not in chips_fn
        assert "record-detail-modal__chip--score" not in js
        assert "record-detail-step__score" not in js

    def test_meta_and_chips_share_one_block(self):
        """时间、来源、日志链接和胶囊同处一个 meta 块，避免多行各说各的。"""
        html = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        head_at = html.index('class="record-detail-modal__head"')
        meta_at = html.index('class="record-detail-modal__meta"')
        summary_at = html.index('id="record-detail-modal-summary"')
        assert head_at < meta_at < summary_at

        css = _css("records-detail.css")
        block = _block(css, ".record-detail-modal__meta")
        assert "flex-direction: column" in block
        assert "record-detail-meta-dot" not in css
        assert "record-detail-meta-dot" not in (
            _REPO_ROOT / "static/js/records-detail.js"
        ).read_text(encoding="utf-8")

    def test_pipeline_enters_with_staggered_transform_animation(self):
        """流水线入场只动 transform / opacity，并按步骤错峰。"""
        css = _css("records-detail.css")
        assert (
            ".record-detail-step:not(.record-detail-step--flash) {\n    animation: record-step-in"
            in css
        )
        assert "animation-delay: calc(min(var(--step-i, 0), 8) * 45ms)" in css

        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        assert 'style="--step-i:${stepIndex}"' in js
        assert "const stepIndex = Math.min(Math.max(idx - 1, 0), 8);" in js

        for keyframe in ("record-step-in", "record-step-line-grow", "record-hero-in"):
            assert f"@keyframes {keyframe}" in css

        reduced = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        assert ".record-detail-step__line," in reduced
        assert (
            ".record-detail-step__card[open] .record-detail-step__content {" in reduced
        )


class TestPageScriptLoading:
    """公共脚本延迟执行，页面专用脚本只在实际使用页加载。"""

    @staticmethod
    def _template(name: str) -> str:
        return (_REPO_ROOT / "templates" / name).read_text(encoding="utf-8")

    @staticmethod
    def _scripts(html: str) -> list[tuple[str, str]]:
        return re.findall(r"(<script\b[^>]*\bsrc=\"([^\"]+)\"[^>]*>)", html)

    def test_common_scripts_are_deferred_and_dashboard_only_scripts_are_scoped(self):
        base = self._template("base.html")
        dashboard_marker = "{% if request.url.path.endswith('/dashboard') %}"
        dashboard_block = base.split(dashboard_marker, 1)[1].split("{% endif %}", 1)[0]
        for name in (
            "chart.js",
            "table-utils.js",
            "records-detail.js",
            "sync-retry.js",
        ):
            assert f"/static/js/{name}" in dashboard_block
            tag = next(
                tag for tag, src in self._scripts(dashboard_block) if name in src
            )
            assert "defer" in tag
        # records-detail.js 在候选表里调 renderMatchCandidatesTable（table-utils.js），
        # deferred 脚本按文档顺序执行，table-utils.js 必须排在它前面
        dashboard_scripts = [src for _, src in self._scripts(dashboard_block)]
        table_pos = next(
            i for i, src in enumerate(dashboard_scripts) if "table-utils.js" in src
        )
        detail_pos = next(
            i for i, src in enumerate(dashboard_scripts) if "records-detail.js" in src
        )
        assert table_pos < detail_pos

        before_dashboard, remainder = base.split(dashboard_marker, 1)
        common = before_dashboard + remainder.split("{% endif %}", 1)[1]
        for name in ("mapping-modal.js", "agent_runs.js"):
            assert f"/static/js/{name}" not in common
        for tag, src in self._scripts(common):
            assert "defer" in tag, src

    def test_version_release_and_upgrade_scripts_only_on_dashboard(self):
        """版本/升级脚本只在仪表板加载，其余页面不再下载与请求发行信息。"""
        base = self._template("base.html")
        dashboard_marker = "{% if request.url.path.endswith('/dashboard') %}"
        # 标记字面量唯一，且到第一个 {% endif %} 之间不再嵌套 endif
        assert base.count(dashboard_marker) == 1
        dashboard_block = base.split(dashboard_marker, 1)[1].split("{% endif %}", 1)[0]
        for name in ("version-release.js", "upgrade.js"):
            tag = next(
                tag for tag, src in self._scripts(dashboard_block) if name in src
            )
            assert "defer" in tag
        before_dashboard, remainder = base.split(dashboard_marker, 1)
        common = before_dashboard + remainder.split("{% endif %}", 1)[1]
        for name in ("version-release.js", "upgrade.js"):
            assert f"/static/js/{name}" not in common

    def test_release_notes_modal_dom_is_dashboard_only(self):
        """#releaseNotesModal 整块 DOM 只在仪表板分支渲染。"""
        base = self._template("base.html")
        marker = 'id="releaseNotesModal"'
        assert base.count(marker) == 1
        modal_at = base.index(marker)
        before_modal = base[:modal_at]
        wrapper_open = before_modal.rindex("{% if _is_dashboard %}")
        wrapper_close = base.index("{% endif %}", modal_at)
        assert base.count("{% if _is_dashboard %}") == 1
        assert base.count("{% set _is_dashboard = ") == 1
        assert base.index(marker, wrapper_open, wrapper_close) == modal_at

    def test_page_specific_scripts_follow_template_dependencies(self):
        expected = {
            "records.html": (
                "table-utils.js",
                "blocked-keywords.js",
                "records-detail.js",
                "sync-retry.js",
                "records.js",
            ),
            "config.html": ("blocked-keywords.js",),
            "mappings.html": ("table-utils.js", "mapping-modal.js", "mappings.js"),
            "pending_candidates.html": (
                "table-utils.js",
                "mapping-modal.js",
                "agent-run-steps.js",
                "pending_candidates.js",
            ),
            "bangumi_replay.html": ("table-utils.js", "bangumi_replay.js"),
            "bangumi_archive.html": ("bangumi_archive.js",),
            "debug.html": ("debug.js",),
            "agent_runs.html": (
                "table-utils.js",
                "agent-run-steps.js",
                "agent_runs.js",
            ),
            "trakt/config.html": ("table-utils.js",),
        }
        for template, names in expected.items():
            scripts = self._scripts(self._template(template))
            for name in names:
                assert sum(name in src for _, src in scripts) == 1, (template, name)

    def test_config_page_loads_external_modules_in_order(self):
        """config.html 的内联脚本外链到 static/js/config/*.js，按附录 A 顺序 defer 加载。"""
        html = self._template("config.html")
        scripts = self._scripts(html)
        srcs = [src for _, src in scripts]
        cfg_modules = [
            "common.js",
            "oauth.js",
            "accounts.js",
            "proxy.js",
            "webhook.js",
            "llm.js",
            "summary.js",
            "notification.js",
        ]
        # 8 个模块都出现且只出现 1 次，全部 defer
        for name in cfg_modules:
            hits = [src for src in srcs if f"/static/js/config/{name}" in src]
            assert len(hits) == 1, name
            tag = next(
                tag for tag, src in scripts if f"/static/js/config/{name}" in src
            )
            assert "defer" in tag, name
        # 加载顺序：config-form → cron-desc → cron-preview → 8 模块
        order = [
            next(i for i, src in enumerate(srcs) if needle in src)
            for needle in (
                "/static/js/config-form.js",
                "/static/js/cron-desc.js",
                "/static/js/cron-preview.js",
            )
            + tuple(f"/static/js/config/{name}" for name in cfg_modules)
        ]
        assert order == sorted(order), order
        # 配置页不再有内联脚本块（源码全部外链）
        assert "<script>" not in html.replace("<script defer", "")

    def test_remaining_pages_inline_scripts_are_externalized(self):
        """commit 15 外链化后，其余页面不再有内联 <script> 块，新脚本全部 defer。"""
        pages = {
            "debug.html": "debug.js",
            "mappings.html": "mappings.js",
            "pending_candidates.html": "pending_candidates.js",
            "bangumi_archive.html": "bangumi_archive.js",
            "bangumi_replay.html": "bangumi_replay.js",
            "records.html": "records.js",
            "agent_runs.html": "agent_runs.js",
        }
        for template, script in pages.items():
            html = self._template(template)
            assert "<script>" not in html, template
            scripts = self._scripts(html)
            hits = [tag for tag, src in scripts if f"/static/js/{script}" in src]
            assert len(hits) == 1, (template, script)
            assert "defer" in hits[0], (template, script)

    def test_bangumi_replay_detail_modal_id_is_unique(self):
        """replay 页的详情弹窗改名为 #replayDetailModal，不再与 base 的 #recordDetailModal 撞 id。"""
        replay = self._template("bangumi_replay.html")
        assert replay.count('id="replayDetailModal"') == 1
        assert 'id="recordDetailModal"' not in replay
        assert 'id="replay-detail-content"' in replay
        assert 'id="record-detail-content"' not in replay
        assert 'aria-labelledby="replayDetailModalLabel"' in replay
        assert 'id="replayDetailModalLabel"' in replay
        assert "showRecordDetail" not in replay
        js = (_REPO_ROOT / "static/js/bangumi_replay.js").read_text(encoding="utf-8")
        assert "async function showReplayDetail(recordId)" in js
        assert "showModal('replayDetailModal')" in js
        assert "function showRecordDetail" not in js
        # base.html 仍只定义一份 #recordDetailModal
        assert self._template("base.html").count('id="recordDetailModal"') == 1

    def test_duplicate_helpers_are_converged(self):
        """showAlert / copyToClipboard / showLoading / clearFilters / escapeHtml / formatDate 只保留一份实现。"""
        templates = "\n".join(
            p.read_text(encoding="utf-8")
            for p in (_REPO_ROOT / "templates").rglob("*.html")
        )
        for name in (
            "function showAlert",
            "function copyToClipboard",
            "function showLoading",
            "function clearFilters",
            "function showRecordDetail",
            "function showReplayDetail",
        ):
            assert name not in templates, name

        ui_utils = (_REPO_ROOT / "static/js/ui-utils.js").read_text(encoding="utf-8")
        assert "function showLoading(show, wrapId)" in ui_utils
        assert "function clearFilters(fields, onReset)" in ui_utils
        assert "window.showLoading = showLoading;" in ui_utils
        assert "window.clearFilters = clearFilters;" in ui_utils

        toast = (_REPO_ROOT / "static/js/toast-ui.js").read_text(encoding="utf-8")
        assert toast.count("function showAlert(") == 1
        assert toast.count("function copyToClipboard(") == 1

        for name in ("cron-desc.js", "dashboard-cards.js"):
            js = (_REPO_ROOT / "static/js" / name).read_text(encoding="utf-8")
            assert "window.escapeHtml" in js, name
        cron_desc = (_REPO_ROOT / "static/js/cron-desc.js").read_text(encoding="utf-8")
        assert "window.formatShortDateTime" in cron_desc
        fmt = (_REPO_ROOT / "static/js/format.js").read_text(encoding="utf-8")
        assert "function formatShortDateTime(d)" in fmt
        assert "window.formatShortDateTime = formatShortDateTime;" in fmt

    def test_login_drops_unused_detail_and_table_scripts(self):
        scripts = self._scripts(self._template("login.html"))
        names = [src.rsplit("/", 1)[-1].split("'", 1)[0] for _, src in scripts]
        assert names == [
            "bootstrap.bundle.min.js",
            "api-utils.js",
            "toast-ui.js",
            "ui-utils.js",
            "auth.js",
            "theme.js",
        ]
        assert all("defer" in tag for tag, _ in scripts)


class TestLoginPageDesignContract:
    """登录页：复用全站设计 token，动效可被 reduced-motion 完全关闭。"""

    def test_login_card_uses_shared_design_tokens(self):
        """卡片圆角与阴影来自主题变量，不再在页面里写死像素值。"""
        block = _block(_css("pages.css"), ".login-card")
        assert "var(--app-radius-card)" in block
        assert "var(--app-shadow-elevated)" in block
        assert "24px" not in block

    def test_login_page_animation_disabled_for_reduced_motion(self):
        """入场、告警展开与按钮状态切换在减少动效时全部停止。"""
        reduced = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        assert ".login-page__glow {" in reduced
        assert ".login-card," in reduced
        assert ".login-submit__layer," in reduced
        assert ".login-alert-slot," in reduced
        assert ".login-password-toggle__icon," in reduced

    def test_login_mobile_glow_animation_is_off(self):
        """窄屏下光晕静止，避免低端机持续重绘（与顶栏同一 991.98 断点）。"""
        mobile = _last_media_block(_css("effects.css"), "(max-width: 991.98px)")
        assert ".login-page__glow {" in mobile

    def test_login_password_toggle_is_stacked_crossfade(self):
        """显隐图标用两枚绝对定位图标交叉淡出，而非换 class 闪切。"""
        css = _css("pages.css")
        block = _block(css, ".login-password-toggle__icon")
        assert "position: absolute" in block
        assert "transition: opacity" in block
        assert (
            ".login-password-toggle.is-revealed .login-password-toggle__icon--hide"
            in css
        )

    def test_login_success_exit_has_three_stage_choreography(self):
        """登录成功：成功态停留 → 表单收拢虚化 → 铺底淡入与卡片上浮离场 → 主页错峰入场。"""
        js = (_REPO_ROOT / "static/js/auth.js").read_text(encoding="utf-8")
        for token in (
            "LOGIN_SUCCESS_HOLD_MS",
            "LOGIN_EXIT_PREP_MS",
            "LOGIN_EXIT_FADE_MS",
            "login-body--exit-prep",
            "login-body--leaving",
            "markLoginArrivalHandoff",
        ):
            assert token in js, token
        css = _css("pages.css")
        for selector in (
            ".login-body--exit-prep .login-head,",
            ".login-body--exit-prep .login-field,",
            '.login-body--exit-prep .login-submit[data-state="success"],',
            ".login-body--leaving .login-page::after {",
            ".login-body--leaving .login-page__inner {",
            "animation-name: app-login-rise;",
        ):
            assert selector in css, selector
        effects = _css("effects.css")
        assert "@keyframes login-exit-scrim {" in effects
        assert "@keyframes app-login-rise {" in effects
        # 入场动画不能 forwards/both 占住 opacity/transform，否则离场过渡无法接管
        for selector in (".login-card", ".login-field:nth-of-type(1)", ".login-submit"):
            block = _block(css, selector)
            assert "backwards" in block and "both" not in block, selector

    def test_login_submit_follows_theme_primary_tint(self):
        """登录按钮只用主题 token 推导的浅主题色底 + 主题文字色，不写死新颜色。"""
        css = _css("pages.css")
        block = _block(css, ".login-submit")
        assert (
            "background: color-mix(in srgb, var(--app-primary) 32%, var(--app-bg-card)) !important"
            in block
        )
        assert "color: var(--app-text) !important" in block
        assert (
            "border: 1px solid rgba(var(--app-primary-rgb), 0.55) !important" in block
        )
        assert "#" not in block
        assert (
            "background: color-mix(in srgb, var(--app-primary) 50%, var(--app-bg-card)) !important"
            in css
        )
        success = _block(css, '.login-submit[data-state="success"]')
        assert "var(--app-green" not in success

    def test_login_brand_follows_theme_color(self):
        """登录页品牌图形用 alpha 蒙版 + 当前主题色重着色，切主题色一起联动。"""
        html = (_REPO_ROOT / "templates/login.html").read_text(encoding="utf-8")
        assert 'class="login-brand__mark"' in html
        assert 'class="login-brand__wordmark"' in html
        assert "logo-wordmark.png" not in html
        css = _css("pages.css")
        brand = _block(css, ".login-brand__mark,\n.login-brand__wordmark")
        assert "background-color: var(--app-primary-ink)" in brand
        assert 'mask-image: url("../apple-touch-icon.png")' in css
        assert 'mask-image: url("../logo-wordmark.png")' in css
        assert '[data-theme="dark"] .login-brand__mark' not in css
        assert '[data-theme="dark"] .login-brand__wordmark' not in css

    def test_login_head_is_centered(self):
        """登录卡片头部居中，品牌/标题/副标题与表单对齐关系协调。"""
        css = _css("pages.css")
        head = _block(css, ".login-head")
        assert "align-items: center" in head
        assert "text-align: center" in head
        brand = _block(css, ".login-brand")
        assert "justify-content: center" in brand

    def test_login_submit_state_motion_is_lively(self):
        """登录按钮：加载中流光+呼吸光晕+旋转 spinner，成功态轻弹+涟漪+流光+对勾弹入。"""
        css = _css("pages.css")
        for token in (
            '.login-submit[data-state="loading"]::before',
            '.login-submit[data-state="loading"]::after',
            '.login-submit[data-state="loading"] .spinner-border',
            '.login-submit[data-state="success"]::before',
            '.login-submit[data-state="success"]::after',
            '.login-submit[data-state="success"] .login-submit__success .bi',
            "animation: login-submit-pop",
        ):
            assert token in css, token
        effects = _css("effects.css")
        for keyframe in (
            "@keyframes login-btn-sheen {",
            "@keyframes login-btn-breathe {",
            "@keyframes login-btn-sheen-once {",
            "@keyframes login-btn-ring {",
            "@keyframes login-submit-pop {",
            "@keyframes login-check-pop {",
        ):
            assert keyframe in effects, keyframe
        assert ".login-submit::before," in _css("motion.css")

    def test_login_alert_slot_collapses_when_empty(self):
        """空告警槽不占位，避免标题与表单之间出现大段空白；有内容时才撑开间距。"""
        css = _css("pages.css")
        block = _block(css, ".login-alert-slot")
        assert "min-height: 0" in block
        assert ".login-alert-slot:not(:empty)" in css


class TestSidebarNavSlider:
    """侧栏导航：滑块跨页从上一项滑到当前项，折叠/展开时逐帧贴合。"""

    def test_slider_flies_from_previous_item_across_pages(self):
        """点击侧栏导航时记住出发条目，新页面据此起飞，不拦原生跳转。"""
        js = (_REPO_ROOT / "static/js/sidebar.js").read_text(encoding="utf-8")
        assert "function placeSlider(link)" in js
        assert "navSlider.style.transform =" not in js
        assert "el.style.transform =" in js
        assert "link.getBoundingClientRect()" in js
        assert "initNavSlider()" in js
        # 出发条目记在 sessionStorage，新页面首屏脚本读走后交给 sidebar.js
        assert "sessionStorage" in js
        assert "app-nav-slider-from" in js
        assert "function rememberOrigin(event)" in js
        assert "js-nav-arriving" in js
        assert "data-nav-from" in js
        assert "is-nav-origin" in js
        # 点击记录挂在 init() 里、委托给侧栏，不截断跳转
        head, tail = js.split("function init()", 1)
        assert "addEventListener('click', rememberOrigin)" in tail
        assert "preventDefault" not in js
        assert (
            "addEventListener('click'"
            not in js.split("function initNavSlider", 1)[1].split("function init()", 1)[
                0
            ]
        )
        # 记录的必须是「当前选中项」的索引（出发位置），不是被点的那一项：
        # 记成被点项的话，新页面的出发索引正好等于新 active，永远飞不起来
        assert "var index = Array.prototype.indexOf.call(links, current);" in js
        assert "Array.prototype.indexOf.call(links, link)" not in js
        # Chromium 自动填充也会派发 click，不能把它当成用户要去的导航
        assert "sourceCapabilities.autofill" in js
        # 折叠/展开各层回调与 resize 变化时仍需重新贴合
        assert "new ResizeObserver" in js
        assert "startSidebarFollow()" in js

    def test_head_script_sets_slider_state_before_css(self):
        """<head> 首屏脚本早于样式表就挂上 js-nav-slider，并按出发索引挂 arriving。"""
        base = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        head = base.split("</head>", 1)[0]
        inline = head.split("<!-- 防闪烁：在渲染前设置主题 -->", 1)[1]
        css_link = head.index("theme-base.css")
        for needle in (
            "js-nav-slider",
            "app-nav-slider-from",
            "js-nav-arriving",
            "data-nav-from",
            "prefers-reduced-motion: reduce",
        ):
            assert needle in inline
        assert inline.index("js-nav-slider") < css_link
        assert "removeItem('app-nav-slider-from')" in inline

    def test_slider_transition_only_while_arriving(self):
        """滑块基态无过渡，只有跨页到达那一下（html.js-nav-arriving）才开 transition。"""
        css = _css("theme-base.css")
        assert ".sidebar-nav__slider {" in css
        block = _block(css, ".sidebar-nav__slider")
        assert "transition: none" in block
        assert "transition: transform" not in block
        assert "html.js-nav-arriving .sidebar-nav__slider {" in css
        arriving = _block(css, "html.js-nav-arriving .sidebar-nav__slider")
        assert "transition: transform" in arriving
        assert "var(--app-ease-smooth)" in arriving
        assert "is-nav-origin" in css
        origin = _block(
            css, "html.js-nav-arriving .sidebar-nav .nav-link.is-nav-origin"
        )
        assert "color: var(--app-text)" in origin
        # JS 接管后选中项自身不再画渐变，脚本失败时仍保留旧样式
        assert "html.js-nav-slider .sidebar-nav .nav-link.active {" in css
        assert "background: transparent" in _block(
            css, "html.js-nav-slider .sidebar-nav .nav-link.active"
        )

    def test_sidebar_toggle_is_always_visible(self):
        """收起按钮展开态就常驻可见可点，不再等 hover/focus 才露面。"""
        css = _css("theme-base.css")
        toggle = _block(css, ".sidebar-brand__toggle")
        assert "opacity: 0;" not in toggle
        assert re.search(r"opacity: 0\.\d+;", toggle)
        assert "pointer-events: none" not in toggle
        assert "pointer-events: auto" in toggle
        assert "transform: translateY(-50%);" in toggle
        # 压在主区与顶栏之上，不被盖住点不到
        assert "z-index" in toggle
        assert "z-index: 2;" in toggle
        # 不再有「hover 才显示」的规则
        assert ".sidebar-brand:hover .sidebar-brand__toggle" not in css
        assert ".sidebar-brand:focus-within .sidebar-brand__toggle" not in css
        collapsed = css.split(
            'html[data-sidebar="collapsed"] .sidebar-brand__toggle {', 1
        )[1].split("}", 1)[0]
        assert "opacity: 0" not in collapsed.replace("opacity: 0.", "")
        # 折叠态只剩一条 hover/focus 提亮规则，不再重复抄两遍
        assert (
            css.count(
                'html[data-sidebar="collapsed"] .sidebar-brand__toggle:focus-visible'
            )
            == 1
        )

    def test_nav_link_color_has_no_transition(self):
        """导航文字不淡入淡出：active/hover 立刻是最终色，hover 只给背景反馈。

        选中态改成 T3 风「浅主题色 pill + 深字」：按钮那套 --app-on-primary
        （主色实底上的深前景）不再用在侧栏，选中项文字走 --app-text。
        """
        css = _css("theme-base.css")
        link = _block(css, ".sidebar .nav-link")
        assert "transition: background-color" in link
        assert " color" not in link.split("transition:", 1)[1]
        assert "transition: color" not in link
        hover = _block(css, ".sidebar .nav-link:hover")
        assert "color:" not in re.sub(r"background-color:", "", hover)
        assert "margin-left" not in hover
        assert "transform" not in hover
        active = _block(css, ".sidebar .nav-link.active,\n.sidebar .nav-link.active i")
        assert "var(--app-text)" in active
        assert "var(--app-on-primary)" not in active

    def test_active_pill_uses_flat_theme_tint(self):
        """侧栏选中 pill：实色浅主题色，无渐变、无彩色投影；选中项文字为深字。"""
        css = _css("theme-base.css")
        # 文件前部先有暗色覆盖块，亮色主规则用带前导换行的形式定位（_block 会命中第一个）
        assert "\n.sidebar .nav-link.active {" in css
        active = _block(css, "\n.sidebar .nav-link.active")
        assert "background: var(--app-nav-active-bg)" in active
        assert "--app-gradient-primary" not in active
        assert "box-shadow: none" in active
        assert "var(--app-on-primary)" not in active
        slider = _block(css, ".sidebar-nav__slider")
        assert "background: var(--app-nav-active-bg)" in slider
        assert "--app-gradient-primary" not in slider
        assert "box-shadow: none" in slider
        # 暗色下不再给选中项压饱和度/亮度
        assert (
            "filter: saturate(0.96) brightness(0.97)"
            not in css.split(
                '[data-theme="dark"][data-color] .sidebar .nav-link.active {', 1
            )[1].split("}", 1)[0]
        )
        # 暗色选中态覆盖只保留 filter: none，不再叠另一个色块
        dark_active = css.split('[data-theme="dark"] .sidebar .nav-link.active {', 1)[
            1
        ].split("}", 1)[0]
        assert "background" not in dark_active

    def test_active_pill_is_a_theme_tint_of_the_sidebar(self):
        """pill 底色 = 主题色混入侧栏浅面（两套模式同一个公式）。"""
        css = _css("theme-base.css")
        root = _block(css, ":root")
        assert (
            "--app-nav-active-bg: color-mix(in srgb, var(--app-primary) 28%, "
            "var(--app-bg-sidebar-start));" in root
        )
        # 侧栏本身是纯色浅面（不是 transparent），否则 pill 没有承托的底色
        sidebar = _block(css, ".sidebar")
        assert "background: var(--app-bg-sidebar-start)" in sidebar

    def test_sidebar_entries_do_not_slide_during_fade(self):
        """有滑块时侧栏菜单只淡入不上浮，否则选中项入场时比滑块低 12px、结束后回原位。"""
        anim = _css("app-anim.css")
        assert (
            "html.js-nav-slider .sidebar .nav.flex-column>.nav-item>.nav-link" in anim
        )
        assert "animation-name: app-fade-in" in _block(
            anim, "html.js-nav-slider .sidebar .nav.flex-column>.nav-item>.nav-link"
        )

    def test_sidebar_word_width_is_instant_outside_collapse(self):
        """菜单文字宽度只在折叠/展开期间过渡；选中项的文字宽度始终即时，
        否则滑块每帧追不上一枚还在缓动的宽度。"""
        css = _css("theme-base.css")
        base = _block(css, ".sidebar .nav-link__text")
        assert "transition" not in base
        assert "max-width: 12rem" in base
        anim = _block(css, "html.is-sidebar-anim .sidebar .nav-link__text")
        assert "transition: max-width 0.3s" in anim
        assert "transition: none" in _block(
            css,
            "html.is-sidebar-anim .sidebar .nav-link.active .nav-link__text",
        )
        js = (_REPO_ROOT / "static/js/sidebar.js").read_text(encoding="utf-8")
        assert "is-sidebar-anim" in js

    def test_stats_bump_does_not_flash_theme_color(self):
        """数字弹跳只改缩放，不改颜色；等宽数字避免滚动时抖动。"""
        css = _css("dashboard.css")
        frames = css.split("@keyframes stats-value-bump {", 1)[1].split("\n@", 1)[0]
        assert "color:" not in frames
        assert "scale(1.035)" in frames

        base = _css("theme-base.css")
        assert "font-variant-numeric: tabular-nums" in _block(base, ".stats-value")


class TestAppSelectAndFlatControls:
    """全站控件：胶囊圆角、扁平主按钮、自定义下拉。"""

    def test_button_radius_uses_pill(self):
        css = _css("theme-base.css")
        root = _block(css, ":root")
        assert "--app-radius-btn: var(--app-radius-pill)" in root

    def test_primary_button_is_flat_solid(self):
        block = _block(_css("theme-base.css"), ".btn-primary")
        assert "background: var(--app-primary)" in block
        assert "var(--app-gradient-primary)" not in block
        # 主色背景上的前景用 on-primary（白字在 14 组里 13 组不足 AA）
        assert "--bs-btn-color: var(--app-on-primary)" in block
        assert "color: var(--app-on-primary)" in _block(
            _css("components.css"), ".btn-primary"
        )

    def test_app_select_script_is_wired(self):
        base = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        js = (_REPO_ROOT / "static/js/app-select.js").read_text(encoding="utf-8")
        assert "/static/js/app-select.js" in base
        assert "data-bs-display" in js
        assert "dropdown-menu__panel" in js
        assert "select.form-select" in js
        # 页面脚本常直接写 select.value = ''，不会触发 change，必须拦截 setter 才能同步按钮文案
        assert "interceptProgrammaticValue" in js
        assert 'HTMLSelectElement.prototype, "value"' in js


class TestStaggerVariables:
    """入场错峰由 --app-stagger-i 变量驱动，不再手写 nth-child 延迟表。"""

    def test_dashboard_stagger_uses_variable_not_nth_child(self):
        css = _css("dashboard.css")
        assert "main.app-main>*:nth-child(" not in css
        assert ".sidebar .nav.flex-column>.nav-item:nth-child(" not in css
        assert ".tl-item:nth-child(" not in css
        assert "var(--app-stagger-i, 0)" in css
        assert "var(--app-stagger-step, 40ms)" in css

    def test_sidebar_script_writes_stagger_index(self):
        js = (_REPO_ROOT / "static/js/sidebar.js").read_text(encoding="utf-8")
        assert "function markStagger()" in js
        assert "setProperty('--app-stagger-i'" in js
        assert "main.app-main" in js

    def test_timeline_js_writes_stagger_index(self):
        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        assert "style=\"--app-stagger-i:' + Math.min(index, 8)" in js
        assert "animation-delay:' + index * 0.06" not in js

    def test_table_row_enter_sets_stagger_variable(self):
        js = (_REPO_ROOT / "static/js/table-utils.js").read_text(encoding="utf-8")
        assert "setProperty('--app-stagger-i'" in js
        assert "Math.min(index * 0.04" not in js
        css = _css("records-list.css")
        block = _block(css, ".records-table-wrap tbody tr.records-table-row--enter")
        assert "var(--app-stagger-i, 0)" in block


class TestPageCssScoping:
    """按页裁剪 CSS：共享样式常驻，仪表板 / 详情弹窗样式只在实际使用页加载。"""

    BASE_COMMON = {
        "tokens.css",
        "bootstrap.min.css",
        "bootstrap-icons.css",
        "theme-base.css",
        "states.css",
        "components.css",
        "pages.css",
        "app-anim.css",
        "effects.css",
        "records-list.css",
        "motion.css",
        "confirm-dialog.css",
    }
    AUTH_PAGES = ("login.html", "trakt/auth_error.html", "trakt/auth_success.html")
    AUTH_CSS = {
        "tokens.css",
        "bootstrap.min.css",
        "bootstrap-icons.css",
        "theme-base.css",
        "components.css",
        "pages.css",
        "effects.css",
        "motion.css",
    }

    @staticmethod
    def _template(name: str) -> str:
        return (_REPO_ROOT / "templates" / name).read_text(encoding="utf-8")

    @staticmethod
    def _css_links(html: str) -> list[str]:
        """按出现顺序取 <link rel="stylesheet"> 引用的 CSS 文件名。"""
        links = re.findall(r"<link\b[^>]*\brel=\"stylesheet\"[^>]*>", html)
        hrefs = re.findall(r'href="([^"]+)"', " ".join(links))
        return [re.search(r"([\w.-]+\.css)", href).group(1) for href in hrefs]

    def test_base_common_css_is_fixed(self):
        """base.html 常驻 12 个文件，且不再无条件引仪表板 / 详情弹窗样式。"""
        base = self._template("base.html")
        assert set(self._css_links(base)) == self.BASE_COMMON
        for name in ("dashboard.css", "version-banner.css", "records-detail.css"):
            assert f"/static/css/{name}" not in base

    def test_base_exposes_page_css_block(self):
        base = self._template("base.html")
        assert base.count("{% block page_css %}{% endblock %}") == 1

    def test_dashboard_page_adds_dashboard_only_css(self):
        """仪表板追加 dashboard / version-banner / records-detail。"""
        html = self._template("dashboard.html")
        block = html.split("{% block page_css %}", 1)[1].split("{% endblock %}", 1)[0]
        assert set(self._css_links(block)) == {
            "dashboard.css",
            "version-banner.css",
            "records-detail.css",
        }

    def test_records_page_adds_only_detail_modal_css(self):
        html = self._template("records.html")
        block = html.split("{% block page_css %}", 1)[1].split("{% endblock %}", 1)[0]
        assert set(self._css_links(block)) == {"records-detail.css"}

    def test_other_base_pages_page_css_references_existing_files(self):
        """其余继承 base 的页面可按需填 page_css，但只能引用仓库里真实存在的样式文件。"""
        for path in sorted((_REPO_ROOT / "templates").rglob("*.html")):
            name = path.relative_to(_REPO_ROOT / "templates").as_posix()
            if name in ("base.html", "dashboard.html", "records.html", "login.html"):
                continue
            html = path.read_text(encoding="utf-8")
            if '{% extends "base.html" %}' not in html and not html.startswith(
                '\ufeff{% extends "base.html" %}'
            ):
                continue
            if "block page_css" not in html:
                continue
            block = html.split("{% block page_css %}", 1)[1].split("{% endblock %}", 1)[
                0
            ]
            for css in self._css_links(block):
                assert (_REPO_ROOT / "static/css" / css).is_file(), (name, css)

    def test_auth_pages_drop_dashboard_and_detail_css(self):
        """登录页与 trakt 授权页不引 dashboard.css / records-detail.css，也不引 app-anim。"""
        for name in self.AUTH_PAGES:
            html = self._template(name)
            assert set(self._css_links(html)) == self.AUTH_CSS, name
            assert "app-anim.css" not in html, name
            assert "records-list.css" not in html, name

    def test_shared_keyframes_live_in_app_anim(self):
        """跨文件引用的入场 keyframes 只在 app-anim.css 定义。"""
        anim = _css("app-anim.css")
        for keyframe in ("app-fade-up", "app-fade-in", "app-scale-in-soft"):
            assert f"@keyframes {keyframe} {{" in anim
            assert f"@keyframes {keyframe} {{" not in _css("dashboard.css")
        # 错峰仍然由变量驱动，不回退 nth-child
        assert "main.app-main>*:nth-child(" not in anim
        assert "var(--app-stagger-i, 0)" in anim
        assert "var(--app-stagger-step, 40ms)" in anim

    def test_records_list_css_keeps_functional_is_hidden(self):
        """records-list.css 常驻：.is-hidden 是加载态 / 空态显隐的功能性依赖。"""
        assert ".is-hidden {\n    display: none !important;\n}" in _css(
            "records-list.css"
        )
        detail = _css("records-detail.css")
        assert ".is-hidden {" not in detail
        assert "@keyframes app-records-row-in" not in detail


class TestStatsCardCentering:
    """统计卡任意宽高都居中：内容组居中 + 按卡片宽度（容器查询）分档缩放。"""

    def test_card_body_centers_content_and_fills_height(self):
        css = _css("components.css")
        body = _block(css, ".stats-card > .card-body")
        assert "display: flex" in body
        assert "align-items: center" in body
        assert "justify-content: center" in body
        assert "height: 100%" in body
        assert "min-width: 0" in body
        assert "padding: var(--stats-pad) !important" in body

    def test_content_group_is_centered_and_shrinkable(self):
        css = _css("components.css")
        group = _block(css, ".stats-card > .card-body > .d-flex")
        assert "display: flex" in group
        assert "align-items: center" in group
        assert "justify-content: center" in group
        assert "min-width: 0" in group
        assert "gap: var(--stats-gap)" in group

    def test_card_is_size_container_for_inline_queries(self):
        css = _css("components.css")
        card = _block(css, ".stats-card")
        assert "container-type: inline-size" in card

    def test_icon_and_fonts_read_size_variables(self):
        css = _css("components.css")
        icon = _block(
            css, ".stats-card .stats-icon,\n.stats-card .stats-icon.bg-primary-soft"
        )
        assert "width: var(--stats-icon-size)" in icon
        assert "height: var(--stats-icon-size)" in icon
        assert "font-size: var(--stats-icon-font)" in icon
        assert "flex: 0 0 auto" in icon
        assert "font-size: var(--stats-value-font)" in _block(
            css, ".stats-card .stats-value"
        )
        # 紧凑数字仍保留 break-all，长 token 数不撑破卡片
        compact = _block(css, ".stats-card .stats-value--compact")
        assert "font-size: var(--stats-value-compact-font)" in compact
        assert "word-break: break-all" in compact

    def test_container_queries_target_descendants_not_the_container(self):
        """容器查询不能改容器自身；分档变量必须落在 .stats-card > .card-body 上。"""
        css = _css("components.css")
        assert "@container (max-width: 209.98px) {" in css
        assert "@container (max-width: 159.98px) {" in css
        assert "@container (min-width: 360px) {" in css
        assert "@container (min-width: 560px) {" in css
        for query in (
            "@container (max-width: 209.98px) {",
            "@container (min-width: 360px) {",
            "@container (min-width: 560px) {",
        ):
            block = css.split(query, 1)[1].split("\n}\n", 1)[0]
            assert ".stats-card > .card-body {" in block, query
            assert ".stats-card {" not in block, query
            assert "--stats-icon-size" in block, query
            assert "--stats-value-font" in block, query
        narrow = css.split("@container (max-width: 159.98px) {", 1)[1].split(
            "\n}\n", 1
        )[0]
        assert "flex-direction: column" in narrow
        assert "text-align: center" in narrow

    def test_stats_card_keeps_tabular_nums(self):
        base = _css("theme-base.css")
        assert "font-variant-numeric: tabular-nums" in _block(base, ".stats-value")

    def test_reduced_motion_still_disables_stats_transitions(self):
        reduced = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        assert ".stats-card" in reduced
        assert ".stats-icon" in reduced
        assert "transform: none !important" in reduced
