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
        "config.html": 0,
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
        assert self._template("config.html").count("app-action-capsule") == 0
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

    def test_inline_capsules_stay_beside_title_on_tiny_screens(self):
        """最窄视口下两键胶囊仍与标题同排靠右，卡片内胶囊同步收紧。"""
        media = _last_media_block(_css("pages.css"), "(max-width: 575.98px)")
        header = media.split(
            ".app-main>.d-flex:first-child:has(.app-action-capsule--inline) {", 1
        )[1].split("}", 1)[0]
        assert "flex-direction: row" in header
        assert "justify-content: space-between" in header
        assert ".btn-group.app-action-capsule--fill {" in media
        assert "--app-capsule-padding-x: 0.375rem" in media

    def test_single_action_capsule_sits_beside_title_on_mobile(self):
        """单键胶囊（候选确认 / 运行观测 / 待同步队列等）窄屏与标题同排靠右。"""
        css = _css("pages.css")
        header = _block(css, ".app-main>.d-flex:first-child:has(.app-action-capsule)")
        assert "flex-direction: row" in header
        assert "justify-content: space-between" in header
        title = _block(
            css,
            ".app-main>.d-flex:first-child:has(.app-action-capsule) .app-page-title",
        )
        assert "min-width: 0" in title
        assert "margin-bottom: 0" in title
        toolbar = _block(
            css,
            ".app-main>.d-flex:first-child:has(.app-action-capsule) .btn-toolbar",
        )
        assert "width: auto" in toolbar
        assert "margin-left: auto" in toolbar
        assert "justify-content: flex-end" in toolbar

    def test_config_toolbar_actions_are_horizontal(self):
        """导出 / 导入还原点操作位于页头（与配置管理标题同行右侧），横向并排而非纵向堆叠。"""
        html = self._template("config.html")
        assert "配置操作" not in html
        assert 'id="config-section-actions"' not in html
        form_start = html.index('<form id="config-form"')
        toolbar = html[:form_start]
        assert 'class="card config-toolbar"' not in html
        assert 'class="config-toolbar"' in toolbar
        assert "showExportRestorePointModal()" in toolbar
        assert "showImportRestorePointModal()" in toolbar
        assert 'class="config-toolbar__actions"' in toolbar
        assert 'id="config-show-advanced"' in toolbar
        toolbar_block = html[html.index('class="config-toolbar"') : form_start]
        assert "d-grid" not in toolbar_block
        assert toolbar_block.count("btn-outline-primary") == 2
        page_actions_start = html.index("{% block page_actions %}")
        content_start = html.index("{% block content %}")
        assert page_actions_start < html.index('class="config-toolbar"') < content_start
        css = _css("config.css")
        actions = _block(css, ".config-toolbar__actions")
        assert "display: flex;" in actions
        assert "flex-wrap: wrap;" in actions
        assert "gap: 0.5rem;" in actions


class TestArchiveUploadRow:
    """Archive 上传行：文件选择与导入按钮保持单行。"""

    @staticmethod
    def _template(name: str) -> str:
        return (_REPO_ROOT / "templates" / name).read_text(encoding="utf-8")

    def test_archive_upload_row_marked(self):
        """Archive 上传行带专用类名，与按钮胶囊区分。"""
        assert 'class="input-group archive-upload-row"' in self._template(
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
        """数字变化通过逐帧数字补间展现；共用 rAF 调度，值没变不动。"""
        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        util = (_REPO_ROOT / "static/js/ui-utils.js").read_text(encoding="utf-8")
        # 共享实现位于 ui-utils.js；dashboard.js 不能声明同名函数覆盖全局实现
        assert "function setStatValue(" not in js
        assert "function animateStatNumber(" not in js
        assert "function finishStatAnimations(" not in js
        assert "function setStatValue(id, value, options)" in util
        assert "function animateStatNumber(el, value, options)" in util
        assert "window.setStatValue = setStatValue" in util
        assert "window.animateStatNumber = animateStatNumber" in util
        assert "const statAnimations = new Map()" in util
        assert "statAnimRaf = requestAnimationFrame(statAnimTick)" in util
        assert "function statAnimationDuration(from, to)" in util
        assert "Math.min(300, Math.log10(delta + 1) * 100)" in util
        assert "if (existing && existing.targetText === nextText) return" in util
        # 不再使用瞬间替换 + CSS 缩放闪烁
        assert "el.classList.add('stats-value--updated')" not in js
        # 首屏数字从 0 累加
        assert (
            "animateStatNumber(\n            document.getElementById('total-syncs'),"
            in js
        )
        # 实时更新同样从当前显示值补间到新值
        assert "setStatValue('total-syncs', payload.stats.total_syncs)" in js

        css = _css("dashboard.css")
        assert "stats-value--updated" not in css
        assert "stats-value-bump" not in css
        assert "animation: tl-item-sheen" in _block(css, ".tl-item--new::after")

    def test_modal_transition_is_soft_rise_and_faster_close(self):
        """模态框：遮罩先淡入，对话框轻托起展开；关闭回得更快，移动端同样分层。"""
        css = _css("components.css")
        fade = _block(css, ".modal.fade")
        assert "transition: opacity 280ms var(--app-ease-smooth)" in fade
        hidden = _block(css, ".modal.fade:not(.show)")
        assert "transition: opacity 200ms cubic-bezier(0.4, 0, 0.2, 1)" in hidden
        dialog = _block(css, ".modal.fade .modal-dialog")
        assert "translate3d(0, 14px, 0) scale(0.96)" in dialog
        assert "opacity: 0" in dialog
        assert "transition: transform 180ms cubic-bezier(0.4, 0, 0.2, 1)" in dialog
        shown = _block(css, ".modal.show .modal-dialog")
        assert "translate3d(0, 0, 0) scale(1)" in shown
        assert "opacity: 1" in shown
        assert "transition: transform 300ms cubic-bezier(0.16, 1, 0.3, 1)" in shown
        assert "opacity 220ms var(--app-ease-smooth)" in shown
        backdrop = _block(css, ".modal-backdrop")
        assert "transition: opacity 160ms cubic-bezier(0.22, 1, 0.36, 1)" in backdrop
        assert "translate3d(0, 18px, 0) scale(0.965)" in css
        assert "transition: transform 320ms cubic-bezier(0.16, 1, 0.3, 1)" in css
        reduced = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        for selector in (
            ".modal.fade,",
            ".modal.fade .modal-dialog,",
            ".modal-backdrop,",
        ):
            assert selector in reduced

    def test_timeline_entrance_cascades_from_top_to_bottom(self):
        """首屏时间线：竖线自上而下绘制，条目/节点/对勾/说明错峰衔接。"""
        css = _css("dashboard.css")
        assert "animation: tl-line-draw 0.64s var(--app-ease-smooth) backwards;" in css
        draw = css.split("@keyframes tl-line-draw {", 1)[1].split("\n}", 1)[0]
        assert "clip-path: inset(0 0 100% 0)" in draw
        assert "clip-path: inset(0 0 0 0)" in draw
        assert (
            "--tl-item-delay: calc(80ms + min(var(--app-stagger-i, 0), 8) * 70ms);"
            in css
        )
        assert "animation: tl-item-in 0.46s var(--app-ease-smooth) backwards;" in css
        assert "animation-delay: var(--tl-item-delay);" in css
        row = css.split("@keyframes tl-item-in {", 1)[1].split("\n}", 1)[0]
        assert "translate3d(-12px, 4px, 0)" in row
        assert "animation: tl-dot-in 0.5s var(--app-ease-smooth) backwards;" in css
        assert "calc(var(--tl-item-delay, 0ms) + 70ms)" in css
        check = _block(css, ".tl-item--clickable .tl-dot--success::before")
        assert "animation: tl-check-in" in check
        assert "calc(var(--tl-item-delay, 0ms) + 140ms)" in check
        assert "animation: tl-msg-in" in css
        assert "calc(var(--tl-item-delay, 0ms) + 170ms)" in css

    def test_new_timeline_item_enters_with_layered_motion(self):
        """实时新增条目：弹性落位 + 扫光 + 节点光环 + 封面与胶片图标轻弹。"""
        css = _css("dashboard.css")
        new_item = _block(css, ".tl-item--new")
        assert "overflow: hidden" not in new_item
        sheen = _block(css, ".tl-item--new::after")
        assert "linear-gradient(" in sheen
        assert "animation: tl-item-sheen" in sheen
        assert "@keyframes tl-item-sheen {" in css
        bloom = _block(css, ".tl-item.tl-item--new .tl-dot::after")
        assert "animation: tl-dot-bloom" in bloom
        bloom_kf = css.split("@keyframes tl-dot-bloom {", 1)[1].split("\n}", 1)[0]
        assert "scale(2.05)" in bloom_kf
        strip = _block(
            css, ".tl-item--new .timeline-poster--placeholder .ico-film-strip"
        )
        assert "animation: ico-film-strip-feed" in strip
        play = _block(css, ".tl-item--new .timeline-poster--placeholder .ico-film-play")
        assert "animation: ico-film-play-pop" in play
        assert "@keyframes tl-enter {" not in css
        assert "@keyframes tl-item-highlight {" not in css

        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        assert "const poster = node.querySelector('.timeline-poster')" in js
        assert "transform: 'translateY(-14px) scale(0.985)'" in js
        assert "transform: 'translateY(3px) scale(1.004)'" in js
        assert "duration: 560, easing: 'cubic-bezier(0.22, 1, 0.36, 1)'" in js
        assert "duration: 660," in js
        assert "cubic-bezier(0.34, 1.56, 0.64, 1)" in js
        assert "duration: 320, easing: 'cubic-bezier(0.22, 1, 0.36, 1)'" in js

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
            ".tl-dot::before",
            ".tl-item--new::after",
        ):
            assert selector in block

        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        util = (_REPO_ROOT / "static/js/ui-utils.js").read_text(encoding="utf-8")
        assert "function prefersReducedMotionForStats()" in util
        assert "prefersReducedMotionForStats() || document.hidden" in util
        assert "finishStatAnimations()" in js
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

    def test_card_close_button_in_edit_chrome(self):
        """编辑态每张卡右上角有拖动把手与关闭按钮，点击 × 隐藏卡片（可再管理卡片打开）。"""
        html = (_REPO_ROOT / "templates/dashboard.html").read_text(encoding="utf-8")
        assert "data-card-close" in html
        assert 'class="dashboard-card__close"' in html
        assert "bi-x-lg" in html
        assert "关闭此卡片" in html

        css = _css("dashboard.css")
        chrome = _block(css, ".dashboard-card__chrome")
        assert "display: flex" in chrome
        assert "gap: 0.35rem" in chrome
        assert ".dashboard-card__grip,\n.dashboard-card__close {" in css
        assert ".dashboard-card__close:hover" in css
        assert "body.is-dashboard-editing .dashboard-card__close:focus-visible" in css
        assert "padding-right: 4.25rem" in css

        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        assert "function closeCardFromButton(id)" in js
        assert "function onCardCloseClick(event)" in js
        assert "target.closest('[data-card-close]')" in js
        assert "event.target.closest('[data-card-close]')) return" in js
        assert "setVisible(id, false)" in js
        assert "已关闭 ' + title + '，可在「管理卡片」重新打开" in js
        assert "getGrid().addEventListener('click', onCardCloseClick)" in js
        assert "close.setAttribute('aria-label', cardTitle(el) + '：关闭卡片')" in js
        assert "close.setAttribute('tabindex', '0')" in js

    def test_closing_card_reflows_visible_cards_to_fill_gap(self):
        """关闭卡片后可见卡片按阅读顺序流式补位：
        - 读取当前可见布局的阅读顺序（先上后下、同行左到右，同列紧贴卡仍成簇），
          复用 packOrder（packClusters 行优先 + 向上补位）填掉横向 / 纵向空洞；
        - 隐藏卡仍留在 state.layout 但坐标归零，不参与 allClusters / 补位；
        - 只重排可见卡，尺寸预设与持久化照旧，apply() 仍走 CSS top/left 过渡。
        """
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        assert "function reflowVisibleCards(gap)" in js
        reflow = js[
            js.index("function reflowVisibleCards(gap)") : js.index(
                "function applySortedDrag("
            )
        ]
        assert "readingOrder(allClusters(state.layout, gap))" in reflow
        assert "assignLayout(packOrder(clusters, gap, metrics().columns))" in reflow
        pack_fn = js[
            js.index("function packOrder(") : js.index("function reflowVisibleCards(")
        ]
        assert "function packOrder(clusters, gap, columns)" in pack_fn
        assert "state.layout[id]" in pack_fn
        set_visible = js[
            js.index("function setVisible(id, visible)") : js.index(
                "function resetHiddenPositions()"
            )
        ]
        assert "reflowVisibleCards(metrics().gap)" in set_visible
        assert "state.layout[id].x = 0" in set_visible
        assert "state.layout[id].y = 0" in set_visible
        assert set_visible.index(
            "reflowVisibleCards(metrics().gap)"
        ) < set_visible.index("resetHiddenPositions()")
        css = _css("dashboard.css")
        item = _block(css, ".dashboard-grid__item")
        assert (
            "transition: top 0.24s var(--app-ease-smooth), left 0.24s var(--app-ease-smooth)"
            in item
        )

    def test_edit_hint_bar_is_removed(self):
        html = (_REPO_ROOT / "templates/dashboard.html").read_text(encoding="utf-8")
        assert "dashboard-edit-hint" not in html
        assert "拖动换位" not in html
        css = _css("dashboard.css")
        assert ".dashboard-edit-hint" not in css
        reduced = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        assert ".dashboard-edit-hint" not in reduced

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

    def test_fit_height_only_steps_between_height_presets(self):
        """内容长高只跳到该卡预设高度档位，不再产生任意像素高度，也不自动拉伸对齐列。"""
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        fit_fn = js[
            js.index("function fitCardHeight(el, item)") : js.index(
                "function scheduleFit("
            )
        ]
        assert "heightPresetsOf(el).forEach(function (height)" in fit_fn
        assert "if (target == null) return false" in fit_fn
        assert "if (changed) compact(gap)" in fit_fn
        assert "alignActivityColumns" not in fit_fn
        init_fn = js[js.index("function init()") :]
        assert "alignActivityColumns" not in init_fn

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

    def test_heatmap_cells_use_soft_tokens_without_outlines(self):
        css = _css("dashboard.css")
        container = _block(css, ".heatmap-container")
        cell = _block(css, ".heatmap-cell")
        legend_cell = _block(css, ".heatmap-legend__cell")
        assert "background-color: transparent" in container
        assert "outline" not in cell
        assert "outline" not in legend_cell
        level0 = css[
            css.index(".heatmap-cell--level-0") : css.index(".heatmap-cell--level-1")
        ]
        assert "var(--app-divider)" in level0
        assert "#1f2129" not in css

    def test_dashboard_size_row_constants(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        assert "var STORAGE_VERSION = 2" in js
        assert "var FALLBACK_HEIGHT = 120" in js
        assert "var GRID_ROW_HEIGHT = 48" in js
        assert "function rowsOfHeight(height)" in js
        assert "var HEIGHT_STEP = 8" in js
        # 新版本没有历史高度需要迁移，不再带旧版默认高度 / 旧尺寸表分支
        assert "LEGACY_" not in js

    def test_drag_reflows_others_without_compacting_pinned_card(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        assert "function previewDrag()" in js
        assert "function widthPresetsOf(el)" in js
        assert "function heightPresetsOf(el)" in js
        assert "function nearestPreset(presets, value, maxValue)" in js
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

    def test_resize_snaps_to_card_presets(self):
        js = (_REPO_ROOT / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        target_fn = js[
            js.index("function resizeTarget(") : js.index("function resizeFollow(")
        ]
        assert "function widthPresetsOf(el)" in js
        assert "function heightPresetsOf(el)" in js
        assert "var available = Math.max(1, m.columns - origin.x)" in target_fn
        assert (
            "var rawW = Math.round((origin.w * m.stride + dx) / m.stride)" in target_fn
        )
        assert "nearestPreset(widths, rawW, available)" in target_fn
        assert "nearestPreset(heights, origin.h + dy)" in target_fn
        assert "HEIGHT_STEP" not in target_fn
        # 读取偏好时宽高也要校验并归整到预设档位
        assert "nearestPreset(\n                widthPresetsOf(el)" in js
        assert "h = nearestPreset(heightPresetsOf(el), h)" in js
        # 键盘在宽 / 高预设档位之间切换
        assert "function stepPreset(presets, current, direction, maxValue)" in js
        assert "keyboardResizeCard(id, axis, direction)" in js
        keydown = js[
            js.index("function onResizeKeydown(") : js.index("function onCardKeydown(")
        ]
        assert "key === 'ArrowRight'" in keydown
        assert "key === 'ArrowLeft'" in keydown
        assert "rowsOfHeight(sized.h)" in keydown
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


class TestRecordDetailHeroSlimmed:
    """详情总览卡：去掉重复入口，只留必要操作与耗时统计。"""

    @staticmethod
    def _hero_fn() -> str:
        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        return js[
            js.index("function renderRecordHero") : js.index(
                "// ========== 各 Bangumi 账号同步结果"
            )
        ]

    def test_reason_copy_and_log_link_removed_from_hero_actions(self):
        """复制原因按钮与查看同步日志链接从 hero 操作组移除，函数一并清理。"""
        hero = self._hero_fn()
        assert "复制原因" not in hero
        assert "data-copy-text" not in hero
        assert "查看同步日志" not in hero
        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        assert "copyRecordDetailText" not in js
        # 重试与失败定位仍保留
        assert "重试同步" in hero
        assert "定位失败步骤" in hero

    def test_header_keeps_its_own_log_link(self):
        """日志跳转入口收在弹窗头部 meta 里，不受 hero 移除影响。"""
        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        chrome = js[
            js.index("function updateRecordDetailModalChrome") : js.index(
                "// 弹窗头部核心信息 chips"
            )
        ]
        assert "appUrl('/logs')" in chrome
        assert "同步日志" in chrome

    def test_pipeline_step_count_stat_removed(self):
        """hero 统计只保留总耗时，不再显示流水线步骤数。"""
        hero = self._hero_fn()
        assert "流水线步骤" not in hero
        assert "总耗时" in hero
        assert "record-detail-hero__stats" in hero
        # 无可展示统计时不输出空容器
        assert "const statsHtml = totalChip" in hero

    def test_empty_action_group_not_rendered(self):
        """没有可执行操作时不输出空 actions 容器。"""
        hero = self._hero_fn()
        assert "const actionsHtml = actions.length" in hero
        assert "record-detail-hero__actions" in hero


class TestSkippedStepPresentation:
    """跳过步骤：空心节点 + 跳过图标 + 虚线连接轨/卡片，弱化但保持可读。"""

    def test_skipped_step_uses_icon_node_instead_of_index(self):
        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        fn = js[
            js.index("function renderStepCard") : js.index("// bgm_search 子管线分组")
        ]
        assert "if (status === 'skipped')" in fn
        assert "record-detail-step__index--skipped" in fn
        assert "bi-skip-forward" in fn
        # 非跳过步骤仍渲染序号
        assert 'record-detail-step__index">${idx}' in fn

    def test_skipped_step_visuals_are_neutral_and_dashed(self):
        css = _css("records-detail.css")
        index = _block(css, ".record-detail-step__index--skipped")
        assert "border: 1px dashed" in index
        assert "var(--app-text-muted)" in index
        line = _block(css, ".record-detail-step--skipped .record-detail-step__line")
        assert "repeating-linear-gradient" in line
        card = _block(css, ".record-detail-step--skipped .record-detail-step__card")
        assert "border-style: dashed" in card
        assert "var(--app-gray-soft)" in card
        badge = _block(css, ".record-detail-step__badge--skipped")
        assert "1px dashed" in badge
        dot = _block(css, ".record-detail-step__dot--skipped")
        assert "transparent" in dot
        assert "1px dashed" in dot
        assert "var(--app-text-muted)" in _block(
            css, ".record-detail-step--skipped .record-detail-step__name"
        )

    def test_non_skipped_states_and_motion_fallback_unchanged(self):
        css = _css("records-detail.css")
        assert "var(--app-green-soft)" in _block(
            css, ".record-detail-step--hit .record-detail-step__index"
        )
        assert "var(--app-red-soft)" in _block(
            css, ".record-detail-step--error .record-detail-step__index"
        )
        # 移动端不覆盖跳过节点尺寸/隐藏，保持桌面与移动端一致
        mobile = _last_media_block(css, "(max-width: 575.98px)")
        assert "record-detail-step__index" not in mobile
        reduced = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        assert ".record-detail-step__index," in reduced
        assert ".record-detail-step__line," in reduced


class TestRecordDetailRawInfoRemoved:
    """详情底部「原始信息与字段」整块移除，相关脚本与样式一并清理。"""

    def test_raw_info_render_and_copy_logic_removed(self):
        js = (_REPO_ROOT / "static/js/records-detail.js").read_text(encoding="utf-8")
        for symbol in (
            "renderRecordRawInfo",
            "buildRecordRawFieldRows",
            "sanitizeRecordRawValue",
            "copyRecordRawInfo",
            "record-detail-raw-info",
            "record-detail-copy-btn",
            "原始信息与字段",
            "排查用 · 已脱敏",
        ):
            assert symbol not in js
        # 流水线渲染不再拼接原始信息块
        pipeline_fn = js[
            js.index("function renderPipelineHtml") : js.index(
                "// ========== 弹窗头部（保持轻量：身份事实 chips）"
            )
        ]
        assert "rawInfoHtml" not in pipeline_fn

    def test_raw_info_styles_removed_but_receive_payload_styles_kept(self):
        css = _css("records-detail.css")
        assert "record-detail-raw-info" not in css
        assert "record-detail-copy-btn" not in css
        # 步骤内的「驱动原始数据」沿用 raw-payload 样式，不属于移除范围
        assert ".record-detail-raw-payload {" in css
        assert ".record-detail-raw-payload-details > summary {" in css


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


class TestRecordsPagePolish:
    """同步记录页：筛选下拉统一、表格列拆分与移动端精简。"""

    def test_status_filter_uses_app_select_and_quick_row_removed(self):
        html = (_REPO_ROOT / "templates/records.html").read_text(encoding="utf-8")
        assert 'id="filter-status"' in html
        assert '<option value="">全部状态</option>' in html
        assert "records-quick-row" not in html
        assert "records-chip" not in html
        assert "records-inline-filter__caret" not in html
        assert "app-inline-filter__caret" not in html

    def test_source_filter_includes_trakt(self):
        html = (_REPO_ROOT / "templates/records.html").read_text(encoding="utf-8")
        source_select = html.split('id="filter-source"', 1)[1].split("</select>", 1)[0]
        assert '<option value="trakt">Trakt</option>' in source_select

    def test_filter_cards_use_single_caret_and_active_summary(self):
        css = _css("records-list.css")
        shared = _css("components.css")
        html = (_REPO_ROOT / "templates/records.html").read_text(encoding="utf-8")
        assert ".records-inline-filter__caret" not in css
        assert ".app-inline-filter__caret" not in shared
        assert ".app-inline-filter .app-select {" in shared
        assert "records-result-bar" not in html
        assert "双击行查看明细" not in html
        assert "records-dblclick-hint" not in css
        assert "app-active-summary" in html

    def test_table_drops_nested_card_and_exaggerated_motion(self):
        css = _css("records-list.css")
        wrap = _block(css, ".records-table-wrap")
        assert "border:" not in wrap
        assert "background:" not in wrap
        assert "app-records-row-in" not in css
        assert "box-shadow: inset 3px 0 0" not in css
        assert "#records-table .records-actions .btn-action:hover" in css
        assert "transform: translateY(-1px)" not in css

    def test_columns_separate_source_method_result_message(self):
        html = (_REPO_ROOT / "templates/records.html").read_text(encoding="utf-8")
        assert 'class="records-col-method"' in html
        assert "匹配方式" in html
        assert 'class="records-col-message"' in html
        assert "消息/说明" in html
        js = (_REPO_ROOT / "static/js/records.js").read_text(encoding="utf-8")
        source_cell = js.split('<td class="records-cell-source">', 1)[1].split(
            "</td>", 1
        )[0]
        assert "records-method" not in source_cell
        assert "methodBadge" not in source_cell
        result_cell = js.split('<td class="records-cell-result">', 1)[1].split(
            "</td>", 1
        )[0]
        assert "records-method" not in result_cell
        assert "methodBadge" not in result_cell
        method_cell = js.split('<td class="records-cell-method">', 1)[1].split(
            "</td>", 1
        )[0]
        assert "records-method" in method_cell
        assert "methodBadge" in method_cell
        assert "records-method--empty" in method_cell
        assert "renderSyncSubStatusBadge(record)" not in js
        assert "records-cell-message" in js
        assert js.count('colspan="7"') == 2

    def test_records_table_fills_card_without_body_padding(self):
        """列表卡正文不再留白，表格与分页直接铺满卡片宽度。"""
        css = _css("records-list.css")
        body = _block(css, ".records-list-card > .card-body")
        assert "padding: 0;" in body
        pagination = _block(css, ".records-list-card .app-pagination")
        assert "margin-top: 0;" in pagination
        assert "padding: var(--app-space-3) var(--app-space-5);" in pagination
        summary = _block(_css("components.css"), ".app-active-summary")
        assert "var(--app-space-5)" in summary
        error = _block(css, ".records-inline-error")
        assert "margin: var(--app-space-3) var(--app-space-5);" in error
        table = _block(css, "#records-table.records-table--v2")
        assert "min-width: 1160px;" in table
        wrap = _block(css, ".records-table-wrap")
        assert "overflow-x: auto;" in wrap

    def test_records_header_aligns_title_and_refresh_button(self):
        """页头标题与刷新按钮垂直居中、去掉错位外边距，左右边界同卡片。"""
        css = _css("records-list.css")
        header = _block(
            css, ".app-main > .d-flex:first-child:has(.records-refresh-group)"
        )
        assert "align-items: center;" in header
        assert "justify-content: space-between;" in header
        title = _block(
            css,
            ".app-main > .d-flex:first-child:has(.records-refresh-group)"
            " .app-page-title",
        )
        assert "margin: 0;" in title
        assert "line-height: 1.25;" in title
        toolbar = _block(
            css,
            ".app-main > .d-flex:first-child:has(.records-refresh-group) .btn-toolbar",
        )
        assert "align-items: center;" in toolbar
        assert "margin-bottom: 0 !important;" in toolbar
        button = _block(
            css,
            ".app-main > .d-flex:first-child:has(.records-refresh-group)"
            " .records-refresh-btn",
        )
        assert "display: inline-flex;" in button
        assert "align-items: center;" in button
        assert "justify-content: center;" in button

    def test_inline_filter_icon_and_text_centered(self):
        """筛选胶囊内的图标与文字垂直居中对齐，左右间距一致。"""
        css = _css("components.css")
        icon = _block(css, ".app-inline-filter__icon")
        assert "display: inline-flex;" in icon
        assert "align-items: center;" in icon
        assert "justify-content: center;" in icon
        assert "line-height: 1;" in icon
        assert "top: 50%;" in icon
        assert "translateY(-50%)" in icon
        select = _block(css, ".app-inline-filter .app-select")
        assert "align-items: center" not in select  # 继承共享 .app-select 的居中
        assert "padding: 0.25rem 0.65rem 0.25rem 1.85rem;" in select
        shared = _block(_css("components.css"), ".app-select")
        assert "align-items: center;" in shared
        assert "justify-content: space-between;" in shared
        shared_icon = _block(_css("components.css"), ".app-select i")
        assert "align-items: center;" in shared_icon
        assert "justify-content: center;" in shared_icon

    def test_mobile_cards_hide_action_buttons_and_secondary_columns(self):
        css = _css("records-list.css")
        mobile = _last_media_block(css, "(max-width: 991.98px)")
        assert "#records-table tbody .records-cell-actions" in mobile
        assert "#records-table tbody .records-cell-message" in mobile
        assert "#records-table tbody .records-cell-method" in mobile
        assert "#records-table .records-method" in mobile
        assert '"actions actions"' not in mobile
        assert '"source time"' in mobile
        card_body = mobile.split(".records-list-card > .card-body {", 1)[1].split(
            "}", 1
        )[0]
        assert "padding: 0;" in card_body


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
                "app-filter.js",
                "table-utils.js",
                "blocked-keywords.js",
                "records-detail.js",
                "sync-retry.js",
                "records.js",
            ),
            "config.html": ("blocked-keywords.js",),
            "mappings.html": ("table-utils.js", "mapping-modal.js", "mappings.js"),
            "pending_candidates.html": (
                "app-filter.js",
                "table-utils.js",
                "mapping-modal.js",
                "agent-run-steps.js",
                "pending_candidates.js",
            ),
            "bangumi_replay.html": (
                "app-filter.js",
                "table-utils.js",
                "bangumi_replay.js",
            ),
            "bangumi_archive.html": ("bangumi_archive.js",),
            "debug.html": ("debug.js",),
            "agent_runs.html": (
                "app-filter.js",
                "table-utils.js",
                "agent-run-steps.js",
                "agent_runs.js",
            ),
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
            "webhook.js",
            "llm.js",
            "summary.js",
            "notification.js",
        ]
        # 7 个模块都出现且只出现 1 次，全部 defer
        assert "/static/js/config/proxy.js" not in html
        for name in cfg_modules:
            hits = [src for src in srcs if f"/static/js/config/{name}" in src]
            assert len(hits) == 1, name
            tag = next(
                tag for tag, src in scripts if f"/static/js/config/{name}" in src
            )
            assert "defer" in tag, name
        # 加载顺序：config-form → cron-desc → cron-preview → 7 模块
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
        assert "js-nav-flying" in js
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
        assert "function syncItems(items)" in js
        assert "window.SidebarNav" in js
        assert "syncItems: syncItems" in js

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
        assert "0.36s" in arriving
        assert "var(--app-ease-smooth)" in arriving
        assert "opacity 0.24s ease-out" in arriving
        # 起飞前（js-nav-flying 未挂上）先无过渡落位到出发项，避免从 DOM 原点滑下来
        assert "html.js-nav-arriving:not(.js-nav-flying) .sidebar-nav__slider {" in css
        assert "transition: none" in _block(
            css, "html.js-nav-arriving:not(.js-nav-flying) .sidebar-nav__slider"
        )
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

    def test_mobile_nav_matches_sidebar_groups(self):
        """移动端折叠菜单按 PC 侧栏的分组与顺序排列，并保留用户菜单。"""
        base = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        mobile = base.split('id="mobileNav"', 1)[1].split("</nav>", 1)[0]
        assert "for group in nav_groups(request.url.path)" in mobile
        assert "group.label" in mobile
        sidebar = base.split('class="nav flex-column px-2 sidebar-nav"', 1)[1]
        assert "for group in nav_groups(request.url.path)" in sidebar
        from app.core.navigation_registry import GROUP_LABELS, registered_nav_items

        titles = [item.title for item in registered_nav_items()]
        assert "数据看板" in titles
        assert "插件中心" in titles
        assert "同步记录" in titles
        assert GROUP_LABELS["sync"] == "同步管理"
        assert GROUP_LABELS["debug"] == "调试管理"
        assert 'id="userDropdown"' in mobile
        assert "logout()" in mobile

    def test_section_labels_are_quiet_eyebrows_not_pills(self):
        """侧栏分组眉标：次级文字 + 主题色短竖条 + 渐隐线，不铺胶囊、不做成可点 pill。"""
        css = _css("theme-base.css")
        label = _block(css, ".nav-section-label")
        assert "color: var(--app-text-muted)" in label
        assert "letter-spacing: 0.12em" in label
        assert "font-size: var(--app-fs-xs)" in label
        assert "background: none" in label
        assert "pointer-events: none" in label
        assert "linear-gradient" not in label
        before = _block(css, ".nav-section-label::before")
        assert "width: 3px" in before
        assert "height: 0.7em" in before
        assert "var(--app-primary-icon)" in before
        after = _block(css, ".nav-section-label::after")
        assert "height: 1px" in after
        assert "linear-gradient" in after
        collapsed = _block(
            css, '[data-sidebar="collapsed"] .sidebar .nav-section-label'
        )
        assert "justify-content: center" in collapsed
        assert "font-size: 0" in collapsed
        assert "background: none" in collapsed
        assert "border-radius: 999px" not in collapsed
        assert '[data-sidebar="collapsed"] .nav-section-label {' not in css
        assert ".app-mobile-navbar .nav-section-label {" in css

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
            "--app-nav-active-bg: color-mix(in srgb, var(--app-primary) 36%, "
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

    def test_stats_numbers_keep_tabular_nums_without_scale_bump(self):
        """数字逐帧滚动只改 textContent，不再用缩放闪烁；等宽数字避免抖动。"""
        css = _css("dashboard.css")
        assert "stats-value-bump" not in css
        assert "scale(1.035)" not in css

        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        util = (_REPO_ROOT / "static/js/ui-utils.js").read_text(encoding="utf-8")
        assert "el.textContent = text" in util
        assert "formatStatFrame(" in util
        assert "window.animateStatNumber = animateStatNumber" in util
        assert "el.classList.add('stats-value--updated')" not in js

        base = _css("theme-base.css")
        assert "font-variant-numeric: tabular-nums" in _block(base, ".stats-value")


class TestAppSelectAndFlatControls:
    """全站控件：胶囊圆角、扁平主按钮、自定义下拉。"""

    def test_hide_modal_closes_nested_dropdowns(self):
        """关弹窗前先收起内部 Bootstrap Dropdown，避免 .show 卡死。"""
        util = (_REPO_ROOT / "static/js/ui-utils.js").read_text(encoding="utf-8")
        hide = util.split("function hideModal(modalId) {", 1)[1].split(
            "\nfunction ", 1
        )[0]
        assert '[data-bs-toggle="dropdown"]' in hide
        assert "bootstrap.Dropdown.getInstance(btn)" in hide
        assert "dropdown.hide()" in hide
        assert "modal.hide()" in hide
        # 打开过渡期间 hide() 会被 Bootstrap 忽略，需等 shown 事件再关
        assert "shown.bs.modal" in hide
        assert "modal._isTransitioning" in hide

    def test_button_radius_uses_pill(self):
        css = _css("theme-base.css")
        root = _block(css, ":root")
        assert "--app-radius-btn: var(--app-radius-pill)" in root

    def test_primary_button_is_solid_filled(self):
        """主按钮统一为逐主题鲜亮实色（--app-primary-solid）+ 白字，补齐各状态与暗色/减少动效。"""
        theme = _css("theme-base.css")
        root = _block(theme, ":root")
        assert "--app-primary-solid: #cc3f63;" in root
        assert (
            "--app-primary-solid-hover: "
            "color-mix(in srgb, var(--app-primary-solid) 88%, #000);" in root
        )
        assert "--app-on-solid: #ffffff;" in root
        # 旧版「主题色混 40% 黑」会把粉主题压成紫褐色，不再使用
        assert "var(--app-primary) 60%, #000" not in theme
        # 7 组亮色 + 7 组暗色主题块各自提供实色亮面
        assert theme.count("--app-primary-solid: #") == 15
        block = _block(theme, ".btn-primary")
        assert "background-color: var(--app-primary-solid) !important" in block
        assert "border: 1px solid var(--app-primary-solid-hover) !important" in block
        assert "--bs-btn-color: var(--app-on-solid);" in block
        assert "color: var(--bs-btn-color) !important;" in block
        assert "var(--app-gradient-primary)" not in block
        assert "--bs-btn-hover-color: var(--app-on-solid);" in block
        assert "--bs-btn-active-color: var(--app-on-solid);" in block
        assert "--bs-btn-disabled-color: var(--app-on-solid);" in block
        assert "--bs-btn-disabled-opacity: 1;" in block
        hover = _block(theme, ".btn-primary:hover:not(:disabled):not(.disabled)")
        assert "color: var(--bs-btn-hover-color) !important;" in hover
        assert "background-color: var(--app-primary-solid-hover) !important" in hover
        active = _block(theme, ".btn-primary:active:not(:disabled):not(.disabled)")
        assert "color: var(--bs-btn-active-color) !important;" in active
        assert (
            "background-color: color-mix(in srgb, var(--app-primary-solid-hover) "
            "90%, #000) !important" in active
        )
        focus = _block(theme, ".btn-primary:focus-visible")
        assert "box-shadow: var(--app-ring) !important;" in focus
        disabled = _block(theme, ".btn-primary:disabled,\n.btn-primary.disabled")
        # 禁用态用 opacity 表达，不再混色；opacity: 0.55 保留在 CSS 中
        assert "background-color: var(--app-primary-solid) !important" in disabled
        assert "color: var(--app-on-solid) !important" in disabled
        assert "opacity: 0.55 !important;" in disabled
        dark = _block(theme, '[data-theme="dark"] .btn-primary')
        assert "box-shadow:" in dark
        dark_focus = _block(theme, '[data-theme="dark"] .btn-primary:focus-visible')
        assert "box-shadow: var(--app-ring) !important;" in dark_focus
        components = _css("components.css")
        primary = _block(components, ".btn-primary")
        assert "background-color: var(--app-primary-solid) !important" in primary
        assert "color: var(--app-on-solid) !important" in primary
        hovering = _block(components, ".btn-primary:hover,\n.btn-primary:focus")
        assert "background-color: var(--app-primary-solid-hover) !important" in hovering
        assert "color: var(--app-on-solid) !important" in hovering
        # 图标随文字走 currentColor，保持白色
        assert ".btn-primary i.bi," in components
        assert "color: currentColor;" in components
        assert (
            "color-mix(in srgb, var(--app-primary-ink) 38%, var(--app-text))"
            not in primary
        )
        reduced = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        assert ".btn-primary:hover" in reduced
        assert ".btn," in reduced and "transition: none !important;" in reduced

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
        assert "min(var(--app-stagger-i, 0), 8) * 70ms" in css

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
        # 同步记录行不再播放整行入场位移/发光动画，悬停统一整行淡背景
        assert "app-records-row-in" not in css
        assert "records-table-row--enter" not in css
        hover = _block(css, "#records-table tbody tr:not(.records-empty-row):hover td")
        assert "background: color-mix(" in hover
        assert "box-shadow" not in hover


class TestPageCssScoping:
    """按页裁剪 CSS：共享样式常驻，仪表板 / 详情弹窗样式只在实际使用页加载。"""

    BASE_COMMON = {
        "tokens.css",
        "bootstrap.min.css",
        "bootstrap-icons.css",
        "theme-base.css",
        "states.css",
        "components.css",
        "toast.css",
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
        """base.html 常驻 13 个文件，且不再无条件引仪表板 / 详情弹窗样式。"""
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
    """统计卡任意宽高都铺满卡片：文字靠左、图标靠右，按卡片宽度（容器查询）分档缩放。"""

    def test_card_body_centers_content_and_fills_height(self):
        css = _css("components.css")
        body = _block(css, ".stats-card > .card-body")
        assert "display: flex" in body
        assert "align-items: center" in body
        assert "justify-content: center" in body
        assert "height: 100%" in body
        assert "min-width: 0" in body
        assert "padding: var(--stats-pad) !important" in body

    def test_content_group_fills_width_with_text_left_icon_right(self):
        css = _css("components.css")
        group = _block(css, ".stats-card > .card-body > .d-flex")
        assert "display: flex" in group
        assert "flex-direction: row-reverse" in group
        assert "align-items: center" in group
        assert "justify-content: space-between" in group
        assert "width: 100%" in group
        assert "min-width: 0" in group
        assert "gap: var(--stats-gap)" in group
        text = _block(
            css, ".stats-card > .card-body > .d-flex > :last-child:not(.stats-icon)"
        )
        assert "align-items: flex-start" in text
        assert "text-align: left" in text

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
        base_icon = _block(css, ".stats-icon,\n.stats-icon.bg-primary-soft")
        assert "border: 1px solid rgba(var(--app-primary-rgb), 0.16)" in base_icon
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


class TestDashboardThemePolish:
    """数据看板 / 侧栏主题一致性：标题命名、品牌蒙版、收件箱徽标、侧栏铺底。"""

    def test_dashboard_named_data_board(self):
        base = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        dashboard = (_REPO_ROOT / "templates/dashboard.html").read_text(
            encoding="utf-8"
        )
        assert "数据看板" in dashboard
        assert "仪表板" not in dashboard
        assert '<span class="nav-link__text">{{ item.title }}</span>' in base
        from app.core.navigation_registry import registered_nav_items

        assert any(item.title == "数据看板" for item in registered_nav_items())
        assert "返回数据看板" in base
        assert "仪表板" not in base

    def test_base_brand_spans_use_theme_mask(self):
        base = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        for cls in (
            "app-brand__mark",
            "app-brand__wordmark",
            "sidebar-brand__mark",
            "sidebar-brand__wordmark",
        ):
            assert f'<span class="{cls}"' in base, cls
        assert "/static/logo-wordmark.png" not in base
        assert base.count("/static/apple-touch-icon.png") == 1
        css = _css("theme-base.css")
        masks = _block(
            css,
            ".app-brand__mark,\n.app-brand__wordmark,\n.sidebar-brand__mark,\n.sidebar-brand__wordmark",
        )
        assert "background-color: var(--app-primary-ink)" in masks
        assert 'mask-image: url("../apple-touch-icon.png")' in css
        assert 'mask-image: url("../logo-wordmark.png")' in css
        assert '[data-theme="dark"] .sidebar .sidebar-brand__mark' not in css
        assert '[data-theme="dark"] .app-brand__mark' not in css

    def test_inbox_badge_follows_theme_primary(self):
        html = (_REPO_ROOT / "templates/dashboard.html").read_text(encoding="utf-8")
        assert 'class="inbox-header-chip__badge badge rounded-pill d-none"' in html
        assert (
            'class="inbox-header-chip__badge badge rounded-pill bg-danger' not in html
        )
        block = _block(_css("dashboard.css"), ".inbox-header-chip__badge")
        assert "background: var(--app-primary-solid) !important" in block
        assert "color: var(--app-on-solid) !important" in block

    def test_time_capsule_icon_is_dedicated_layered_svg(self):
        """时间胶囊使用专用分层图标（胶囊开合 + 星屑），管理卡片仍用九宫格 grid。"""
        macro = (
            _REPO_ROOT / "templates" / "_macros" / "animated_icons.html"
        ).read_text(encoding="utf-8")
        for token in (
            '"time-capsule"',
            "ico-capsule-top",
            "ico-capsule-bottom",
            "ico-capsule-seam",
            "ico-capsule-spark",
            '"grid-3x3-gap": "grid"',
        ):
            assert token in macro, token
        heatmap = (
            _REPO_ROOT / "templates" / "dashboard" / "cards" / "sync_heatmap.html"
        ).read_text(encoding="utf-8")
        assert 'card_header("time-capsule", "时间胶囊"' in heatmap
        dashboard_html = (_REPO_ROOT / "templates" / "dashboard.html").read_text(
            encoding="utf-8"
        )
        assert 'anim_icon("grid")' in dashboard_html
        css = _css("theme-base.css")
        assert (
            ":is(.card, .stats-card):is(:hover, :focus-within) "
            ".anim-icon--time-capsule .ico-capsule-top" in css
        )
        for keyframe in (
            "@keyframes ico-capsule-open-top {",
            "@keyframes ico-capsule-open-bottom {",
            "@keyframes ico-capsule-seam {",
            "@keyframes ico-capsule-spark {",
        ):
            assert keyframe in css, keyframe

    def test_inbox_tabs_slide_left_right_with_direction(self):
        """收件箱公告 ↔ 通知左右滑动：按 pane 先后决定方向，裁切溢出并降级减少动效。"""
        html = (_REPO_ROOT / "templates" / "dashboard.html").read_text(encoding="utf-8")
        for token in (
            'id="inboxPanel"',
            'id="inboxTabAnnouncements"',
            'id="inboxTabNotifications"',
            'id="inboxPaneAnnouncements"',
            'id="inboxPaneNotifications"',
            'class="tab-content inbox-panel__body"',
            'class="tab-pane fade show active"',
        ):
            assert token in html, token
        # 首屏默认公告 active 不挂任何动画临时类
        assert "inbox-pane-leaving" not in html
        assert "inbox-pane-entering" not in html

        css = _css("dashboard.css")
        body = _block(css, ".inbox-panel__body")
        assert "position: relative" in body
        assert "overflow-x: hidden" in body
        assert "overflow-y: auto" in body
        assert ".inbox-panel__body .tab-pane.fade {" in css
        assert "transition: none" in _block(css, ".inbox-panel__body .tab-pane.fade")
        for selector in (
            ".inbox-panel__body .tab-pane.inbox-pane-leaving,\n"
            ".inbox-panel__body .tab-pane.inbox-pane-entering",
            ".inbox-panel__body.is-sliding-left .tab-pane.inbox-pane-leaving",
            ".inbox-panel__body.is-sliding-left .tab-pane.inbox-pane-entering",
            ".inbox-panel__body.is-sliding-right .tab-pane.inbox-pane-leaving",
            ".inbox-panel__body.is-sliding-right .tab-pane.inbox-pane-entering",
        ):
            assert selector in css, selector
        for keyframe in (
            "@keyframes inbox-tab-out-left {",
            "@keyframes inbox-tab-in-left {",
            "@keyframes inbox-tab-out-right {",
            "@keyframes inbox-tab-in-right {",
        ):
            assert keyframe in css, keyframe
        out_left = css.split("@keyframes inbox-tab-out-left {", 1)[1].split("\n}", 1)[0]
        assert "translate3d(-100%, 0, 0)" in out_left
        in_left = css.split("@keyframes inbox-tab-in-left {", 1)[1].split("\n}", 1)[0]
        assert "translate3d(100%, 0, 0)" in in_left
        out_right = css.split("@keyframes inbox-tab-out-right {", 1)[1].split("\n}", 1)[
            0
        ]
        assert "translate3d(100%, 0, 0)" in out_right
        in_right = css.split("@keyframes inbox-tab-in-right {", 1)[1].split("\n}", 1)[0]
        assert "translate3d(-100%, 0, 0)" in in_right

        js = (_REPO_ROOT / "static/js/inbox.js").read_text(encoding="utf-8")
        assert "function bindInboxTabSlide()" in js
        assert "tab.addEventListener('show.bs.tab', onShowTab)" in js
        assert "var direction = toIndex > fromIndex ? 'left' : 'right'" in js
        assert "body.style.height = body.getBoundingClientRect().height + 'px'" in js
        assert "body.classList.add(\n                'is-tab-switching'," in js
        assert "prefers-reduced-motion: reduce" in js
        assert "nextPane.addEventListener('animationend', done, { once: true })" in js
        assert "bindInboxTabSlide();" in js

        reduced = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        assert ".inbox-panel__body .tab-pane," in reduced
        assert ".inbox-panel__body .tab-pane.inbox-pane-leaving," in reduced

    def test_sidebar_surface_tinted_and_fills_shell_height(self):
        css = _css("theme-base.css")
        root = _block(css, ":root")
        assert (
            "--app-bg-sidebar-start: color-mix(in srgb, #ffffff 86%, "
            "var(--app-primary));" in root
        )
        assert (
            "--app-nav-active-bg: color-mix(in srgb, var(--app-primary) 36%, "
            "var(--app-bg-sidebar-start));" in root
        )
        sidebar = _block(css, ".sidebar")
        assert "background: var(--app-bg-sidebar-start)" in sidebar
        full_height = _block(css, ".app-shell__layout>.sidebar")
        assert "position: static" in full_height
        assert "height: auto" in full_height
        sticky = _block(css, ".sidebar>.position-sticky")
        assert "position: sticky" in sticky
        assert "min-height: calc(100dvh - 1.25rem - 2px)" in sticky
        assert "margin-top: auto;" in _block(css, ".sidebar-user-block")
        icon = _block(css, ".sidebar .nav-link i.anim-icon")
        assert "width: 1.25rem" in icon
        assert "color: var(--app-primary-icon)" in icon
        assert "ico-accent" not in css
        assert ".sidebar-nav .nav-link:hover i," not in css
        assert "animation: nav-icon-dance" not in css

    def test_sidebar_user_block_follows_theme(self):
        css = _css("theme-base.css")
        user = _block(css, ".sidebar-user-text")
        assert "color: var(--app-text-dim)" in user
        icon = _block(css, ".sidebar-user-block i.sidebar-user-text")
        assert "color: var(--app-primary-icon)" in icon

    def test_layered_hover_icon_motion_rules_exist(self):
        """悬停图标改为多图层独立动画：每个 SVG 部件各有自己的关键帧与延迟。"""
        macro = (
            _REPO_ROOT / "templates" / "_macros" / "animated_icons.html"
        ).read_text(encoding="utf-8")
        ui_html = (_REPO_ROOT / "templates" / "_macros" / "ui.html").read_text(
            encoding="utf-8"
        )
        for name in (
            "home",
            "gear",
            "records",
            "mappings",
            "candidates",
            "activity",
            "bug",
            "logs",
            "archive",
            "replay",
            "trakt",
            "bell",
            "sliders",
            "grid",
            "refresh",
            "collapse",
            "sun",
            "moon",
            "film",
            "calendar",
            "funnel",
            "trend",
            "terminal",
            "check-circle",
            "warning",
            "list",
            "robot",
            "gauge",
            "upgrade",
            "logout",
            "time-capsule",
            "plugins",
        ):
            assert f'"{name}"' in macro, name
        assert "ico-part" in macro
        assert "ico-accent" not in macro
        # 共享 UI 宏自动走分层图标：卡片头与统计卡后续新增名称未映射时回退 Bootstrap 字体图标
        assert '{% from "_macros/animated_icons.html" import anim_icon %}' in ui_html
        assert "{{ anim_icon(icon, _icon_cls) }}" in ui_html
        assert "{{ anim_icon(icon) }}" in ui_html
        assert 'class="bi bi-{{ name }}' in macro
        for alias in (
            '"journal-text": "records"',
            '"diagram-3": "mappings"',
            '"list-check": "candidates"',
            '"arrow-repeat": "refresh"',
            '"database": "archive"',
            '"calendar-week": "calendar"',
            '"calendar-day": "calendar"',
            '"graph-up": "trend"',
            '"exclamation-triangle": "warning"',
            '"list-ol": "list"',
            '"speedometer2": "gauge"',
        ):
            assert alias in macro, alias

        base = (_REPO_ROOT / "templates/base.html").read_text(encoding="utf-8")
        for icon in (
            "anim_icon(item.icon",
            "anim_icon('collapse'",
            "anim_icon('sun'",
            "anim_icon('logout'",
        ):
            assert icon in base, icon
        assert 'class="bi bi-house-door' not in base
        assert 'class="bi bi-chevron-double-left' not in base
        assert 'class="bi bi-box-arrow-right' not in base
        assert 'class="bi bi-sun' not in base

        dashboard_html = (_REPO_ROOT / "templates/dashboard.html").read_text(
            encoding="utf-8"
        )
        for icon in (
            'anim_icon("sliders")',
            'anim_icon("grid")',
            'anim_icon("bell")',
            'anim_icon("refresh")',
        ):
            assert icon in dashboard_html, icon

        theme = _css("theme-base.css")
        for token in (
            ".anim-icon .ico-part {",
            ".anim-icon {",
            "color: var(--app-primary-icon);",
            "@keyframes ico-home-roof {",
            "@keyframes ico-gear-turn {",
            "@keyframes ico-fold-flap {",
            "@keyframes ico-map-left {",
            "@keyframes ico-check-draw {",
            "@keyframes ico-pulse-draw {",
            "@keyframes ico-bug-antenna {",
            "@keyframes ico-log-scroll {",
            "@keyframes ico-db-top {",
            "@keyframes ico-hand-swing {",
            "@keyframes ico-tv-antenna {",
            "@keyframes chevron-slide {",
            "@keyframes ico-cal-breathe {",
            "@keyframes ico-cal-pin {",
            "@keyframes ico-cal-dot-pop {",
            "@keyframes ico-funnel-squeeze {",
            "@keyframes ico-funnel-drop {",
            "@keyframes ico-trend-head {",
            "@keyframes ico-term-breathe {",
            "@keyframes ico-term-prompt {",
            "@keyframes ico-term-cursor {",
            "@keyframes ico-check-circle-ring {",
            "@keyframes ico-warn-tilt {",
            "@keyframes ico-warn-bang {",
            "@keyframes ico-warn-dot {",
            "@keyframes ico-ol-dot-pulse {",
            "@keyframes ico-ol-line-slide {",
            "@keyframes ico-robot-bob {",
            "@keyframes ico-robot-antenna {",
            "@keyframes ico-robot-blink {",
            "@keyframes ico-robot-mouth {",
            "@keyframes ico-gauge-breathe {",
            "@keyframes ico-gauge-ticks {",
            "@keyframes ico-gauge-needle {",
            "@keyframes ico-capsule-open-top {",
            "@keyframes ico-capsule-open-bottom {",
            "@keyframes ico-capsule-seam {",
            "@keyframes ico-capsule-spark {",
            "@keyframes ico-plugin-tl {",
            "@keyframes ico-plugin-br {",
            "@keyframes ico-plugin-tr {",
            "@keyframes ico-plugin-bl {",
        ):
            assert token in theme, token
        for removed in (
            "@keyframes nav-icon-dance {",
            "@keyframes brand-mark-pop {",
            "@keyframes sidebar-toggle-nudge {",
            "@keyframes card-icon-tilt {",
        ):
            assert removed not in theme, removed

        components = _css("components.css")
        assert "@keyframes stats-tile-breathe {" in components
        assert "@keyframes stats-glyph-float {" in components
        assert "@keyframes btn-icon-pop {" not in components

        dashboard = _css("dashboard.css")
        for token in (
            "@keyframes ico-bell-body {",
            "@keyframes ico-bell-clapper {",
            "@keyframes ico-bell-wave-left {",
            "@keyframes ico-slider-knob {",
            "@keyframes ico-grid-tile {",
            "@keyframes ico-refresh-spin {",
            "@keyframes ico-sun-rays {",
            "@keyframes ico-moon-star {",
            "@keyframes tl-dot-ripple {",
            "@keyframes ico-film-strip-feed {",
            "@keyframes ico-film-play-pop {",
        ):
            assert token in dashboard, token
        for removed in (
            "@keyframes inbox-bell-ring {",
            "@keyframes tl-dot-pop {",
            "@keyframes poster-icon-pop {",
            "@keyframes ico-refresh-top {",
            "@keyframes ico-refresh-bottom {",
        ):
            assert removed not in dashboard, removed

        reduced = _last_media_block(
            _css("motion.css"), "(prefers-reduced-motion: reduce)"
        )
        assert ".anim-icon .ico-part," in reduced
        assert ".tl-dot::after," in reduced
        assert ".stats-icon>i," in reduced
        assert ".anim-icon .ico-part {\n        animation: none !important;" in reduced

    def test_version_chip_status_icons_are_prerendered_svg(self):
        """版本胶囊的 5 个状态图标预渲染为分层 SVG，JS 只切状态类，不再覆写 i 的 Bootstrap 类。"""
        html = (_REPO_ROOT / "templates/dashboard.html").read_text(encoding="utf-8")
        for state in ("loading", "latest", "upgrade", "neutral", "error"):
            assert f"ver-status-icon ver-status-icon--{state}" in html, state
        for name in ("refresh", "check-circle", "upgrade", "robot", "warning"):
            assert f'anim_icon("{name}")' in html, name
        js = (_REPO_ROOT / "static/js/version-release.js").read_text(encoding="utf-8")
        assert "iconByState" not in js
        assert "i.className =" not in js
        css = _css("version-banner.css")
        block = _block(css, ".ver-status-icon")
        assert "display: none" in block
        assert (
            ".app-version-banner__header-chip-icon--loading .ver-status-icon--loading,"
            in css
        )
        assert ".app-version-banner__header-chip-icon .anim-icon {" in css
        latest = _block(css, ".app-version-banner__header-chip-icon--latest")
        assert "background: var(--app-primary-soft)" in latest
        assert "color: var(--app-primary-icon)" in latest
        assert "var(--app-primary-solid)" not in latest
        assert "var(--app-on-solid)" not in latest
        assert "#198754" not in latest
        assert "var(--bs-success)" not in latest
        assert "var(--app-green)" not in latest
        latest_icon = _block(
            css, ".app-version-banner__header-chip-icon--latest .anim-icon"
        )
        assert "width: 1.05em" in latest_icon
        hover_latest = _block(
            css,
            ".app-version-banner__header-chip-track:is(:hover, :focus-within) "
            ".app-version-banner__header-chip-icon--latest",
        )
        assert "color: var(--app-primary-ink)" in hover_latest
        assert (
            ".app-version-banner__header-chip-track:is(:hover, :focus-within) "
            ".anim-icon--check-circle .ico-check-circle-ring"
        ) in css
        assert (
            ".app-version-banner__header-chip-track:is(:hover, :focus-within) "
            ".anim-icon--check-circle .ico-check-circle-mark"
        ) in css
        assert "animation: ico-check-circle-ring" in css
        assert "animation: ico-check-draw" in css
        upgrade = _block(css, ".app-version-banner__header-chip-icon--upgrade")
        assert "background: #ffc107" in upgrade
        error = _block(css, ".app-version-banner__header-chip-icon--error")
        assert "background: #dc3545" in error

    def test_version_error_bubble_does_not_inflate_header(self):
        """检查失败原因不再作为独立红字撑高页头，改为悬停 / 聚焦胶囊时的浮层气泡。"""
        html = (_REPO_ROOT / "templates/dashboard.html").read_text(encoding="utf-8")
        error_line = next(
            line for line in html.splitlines() if "js-app-github-error" in line
        )
        assert "app-version-banner__github-error" in error_line
        assert "mt-1" not in error_line
        assert "text-md-end" not in error_line
        css = _css("version-banner.css")
        banner = _block(css, ".app-version-banner--header-chip")
        assert "position: relative" in banner
        bubble = _block(css, ".app-version-banner__github-error")
        assert "display: none" in bubble
        assert "position: absolute" in bubble
        assert "max-width: min(18rem, calc(100vw - 2rem))" in bubble
        reveal = (
            ".app-version-banner--header-chip:hover .js-app-github-error,\n"
            ".app-version-banner--header-chip:focus-within .js-app-github-error"
        )
        assert reveal in css
        assert '[data-theme="dark"] .app-version-banner__github-error {' in css
        js = (_REPO_ROOT / "static/js/version-release.js").read_text(encoding="utf-8")
        assert "setUpdatePillErrorHint(j.github_error);" in js
        btn_hint = js.split("function setUpdatePillErrorHint(detail) {", 1)[1].split(
            "\n    }", 1
        )[0]
        assert "setAttribute('title', detail)" in btn_hint
        assert "'aria-label'" in btn_hint
        assert "'检查更新与发行说明'" in btn_hint

    def test_sidebar_collapse_uses_panel_and_single_chevron(self):
        """收起按钮用「侧栏面板 + 单枚箭头」图标，不再出现重复箭头；底框/分隔线/箭头分层动画。"""
        macro = (
            _REPO_ROOT / "templates" / "_macros" / "animated_icons.html"
        ).read_text(encoding="utf-8")
        assert 'class="ico-part ico-collapse-frame"' in macro
        assert 'd="M9.4 4.4v15.2"' in macro
        assert 'd="M15.8 9.2 13 12l2.8 2.8"' in macro
        assert "ico-chevron--inner" not in macro
        assert "ico-collapse-bar" not in macro
        css = _css("theme-base.css")
        toggle = _block(css, ".sidebar-brand__toggle-icon")
        assert "width: 1.05rem" in toggle
        assert "font-size: 0.92rem" in toggle
        assert "@keyframes collapse-frame-pulse {" in css
        assert "@keyframes collapse-divider-pulse {" in css
        assert ".sidebar-brand__toggle:hover .ico-collapse-frame," in css
        js = (_REPO_ROOT / "static/js/sidebar.js").read_text(encoding="utf-8")
        assert "bi-chevron-double-left" not in js
        assert "bi-chevron-double-right" not in js
        assert 'html[data-sidebar="collapsed"] .sidebar-brand__toggle-icon {' in css
        assert "rotate(180deg)" in _block(
            css, 'html[data-sidebar="collapsed"] .sidebar-brand__toggle-icon'
        )

    def test_logout_icon_is_layered_svg_with_inherited_danger_color(self):
        """登出图标改为分层 SVG：门框 / 箭杆 / 箭头各自动画，颜色继承 text-danger。"""
        base = (_REPO_ROOT / "templates" / "base.html").read_text(encoding="utf-8")
        assert base.count("anim_icon('logout', 'me-2')") == 2
        macro = (
            _REPO_ROOT / "templates" / "_macros" / "animated_icons.html"
        ).read_text(encoding="utf-8")
        for token in (
            '"box-arrow-right": "logout"',
            "ico-logout-door",
            "ico-logout-arrow",
            "ico-logout-head",
        ):
            assert token in macro, token
        css = _css("theme-base.css")
        assert (
            ".sidebar-user-block .nav-link.text-danger .anim-icon,\n"
            ".dropdown-item .anim-icon--logout {\n"
            "    color: inherit;\n}"
        ) in css
        for keyframe in (
            "@keyframes ico-logout-door {",
            "@keyframes ico-logout-arrow {",
            "@keyframes ico-logout-head {",
        ):
            assert keyframe in css, keyframe

    def test_stats_refresh_arrows_loop_together(self):
        """统计卡刷新图标：上下两道弧线作为同一整体同步循环旋转。"""
        css = _css("dashboard.css")
        assert "animation: ico-refresh-spin 0.9s linear infinite;" in css
        assert ":is(.ico-arrow--top, .ico-arrow--bottom)" in css
        assert "ico-refresh-spin-cw" not in css
        assert "ico-refresh-spin-ccw" not in css
        spin = css.split("@keyframes ico-refresh-spin {", 1)[1].split("\n}", 1)[0]
        assert "rotate(360deg)" in spin
        components = _css("components.css")
        assert ".stats-icon>i:not(.anim-icon)" in components
        assert "stats-glyph-float" in components

    def test_timeline_coordinates_with_theme(self):
        css = _css("dashboard.css")
        track = _block(css, ".tl-track::before")
        assert "rgba(var(--app-primary-rgb), 0.28)" in track
        hover = _block(css, ".tl-item:hover")
        assert "border-color: rgba(var(--app-primary-rgb), 0.18)" in hover
        dot = _block(css, ".tl-dot")
        assert "--tl-dot-color: var(--app-primary);" in dot
        assert "background-color: var(--tl-dot-color)" in dot
        success = _block(css, ".tl-dot--success")
        assert "--tl-dot-color: var(--app-green)" in success
        assert "#22c55e" not in css
        ripple = _block(css, ".tl-dot::after")
        assert "border: 1px solid var(--tl-dot-color)" in ripple
        assert "inset: -2px" in ripple
        placeholder = _block(css, ".timeline-poster--placeholder")
        assert "color: var(--app-primary-icon)" in placeholder
        sheet = _block(
            css, ".tl-item:hover .timeline-poster--placeholder .ico-film-strip"
        )
        assert "animation: ico-film-strip-feed" in sheet
        source = _block(css, ".tl-source--custom,\n.tl-source--test")
        assert "rgba(var(--app-primary-rgb), 0.08)" in source
        trakt = _block(css, ".tl-source--trakt")
        assert "rgba(239, 68, 68, 0.12)" in trakt
        dark_trakt = _block(css, '[data-theme="dark"] .tl-source--trakt')
        assert "rgba(239, 68, 68, 0.18)" in dark_trakt
        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        assert "trakt: 'tl-source--trakt'" in js
        error = _block(css, ".tl-msg--error")
        assert "rgba(var(--app-red-rgb), 0.1)" in error

    def test_timeline_success_check_on_left_rail_and_quiet_note(self):
        """记录成功态：留在时间线轨道上、与封面中点对齐的主题色圆圈对勾；说明文案不重复图标。"""
        css = _css("dashboard.css")
        wrap = _block(css, ".tl-item--clickable .tl-dot-wrap")
        assert "top: calc(0.6rem + 38px)" in wrap
        assert "translateY(-50%)" in wrap
        assert "right:" not in wrap
        check = _block(css, ".tl-item--clickable .tl-dot--success")
        assert "--tl-dot-color: var(--app-primary-icon)" in check
        assert "border: 1.5px solid var(--tl-dot-color)" in check
        assert "border-radius: 50%" in check
        assert "background-color: var(--app-bg-card)" in check
        assert "box-shadow: none" in check
        glyph = _block(css, ".tl-item--clickable .tl-dot--success::before")
        assert "-webkit-mask: url(" in glyph
        assert "mask: url(" in glyph
        hover = _block(css, ".tl-item--clickable:hover .tl-dot--success")
        assert "--tl-dot-color: var(--app-primary-ink)" in hover
        msg = _block(css, ".tl-msg--success")
        assert "color: var(--app-text-dim)" in msg
        assert "background: transparent" in msg
        assert "padding: 0" in msg
        js = (_REPO_ROOT / "static/js/dashboard.js").read_text(encoding="utf-8")
        assert "return 'bi-check-circle-fill'" not in js
        assert '<i class="bi bi-check-circle-fill me-1"></i>' not in js
        assert "if (!iconClass) {" in js


class TestConfigPagePolish:
    """配置页：全宽表单、顶行工具栏、开关与按钮配色、说明悬浮与高级设置显隐。"""

    @staticmethod
    def _tpl(name: str) -> str:
        return (_REPO_ROOT / "templates" / name).read_text(encoding="utf-8")

    def test_wide_layout_fills_available_width(self):
        html = self._tpl("config.html")
        assert '<div class="col-12 config-main-col">' in html
        assert "config-sidebar" not in html
        css = _css("config.css")
        for forbidden in (
            "--config-toc-width",
            "--config-main-max",
            "max-width: var(--config-main-max)",
            ".config-sidebar",
            ".config-main-col",
        ):
            assert forbidden not in css, forbidden
        pages = _css("pages.css")
        assert ".config-sidebar" not in pages
        assert ".config-page-toc" not in pages
        assert ".config-main-col" not in pages

    def test_directory_toc_and_sidebar_removed(self):
        """目录 / 侧栏 / 跳转 / scrollspy 相关 UI 与脚本已彻底移除。"""
        html = self._tpl("config.html")
        for removed in (
            "config-sidebar",
            "config-page-toc",
            "config-page-toc-links",
            "config-mobile-toc",
            "config-mobile-toc-btn",
            "config-mobile-bar",
            "config-toc-actions",
            "config-toc-reveal",
            "本页跳转",
            "配置目录",
            "config-show-advanced-top",
            "config-show-advanced-mobile",
        ):
            assert removed not in html, removed

        for css_name in ("config.css", "pages.css", "motion.css"):
            text = _css(css_name)
            for removed in (
                ".config-sidebar",
                ".config-page-toc",
                ".config-toc-reveal",
                ".config-toc-actions",
                ".config-mobile-toc",
                ".config-mobile-bar",
                "--config-sidebar-top",
            ):
                assert removed not in text, (css_name, removed)

        ui = (_REPO_ROOT / "static/js/config/page-ui.js").read_text(encoding="utf-8")
        for removed in (
            "config-page-toc",
            "config-mobile-toc",
            "config-sidebar",
            "config-toc",
            "updateTocState",
            "updateSidebarCenter",
            "scheduleSidebarCenter",
            "setupLayoutObservers",
            "ResizeObserver",
            "scrollToPosition",
            "scheduleScrollSpy",
            "updateActiveSection",
            "wrapTocLinks",
            "buildMobileLinks",
            "is-current",
            "aria-current",
        ):
            assert removed not in ui, removed

        common = (_REPO_ROOT / "static/js/config/common.js").read_text(encoding="utf-8")
        for removed in (
            "refreshConfigPageToc",
            "scrollConfigSection",
            "config-page-toc",
        ):
            assert removed not in common, removed

    def test_switch_off_gray_on_theme_with_smooth_transition(self):
        """全部开关：关闭态淡灰（#e5e7eb 左右），开启态主题色，带平滑过渡。"""
        css = _css("components.css")
        switch = _block(css, ".form-switch .form-check-input")
        assert "background-color: var(--app-switch-off-bg);" in switch
        assert "box-shadow: inset 0 0 0 1px var(--app-border-strong);" in switch
        assert "background-position 0.26s var(--app-ease-smooth)" in switch
        assert "background-color 0.26s var(--app-ease-smooth)" in switch
        checked = _block(css, ".form-switch .form-check-input:checked")
        assert "background-color: var(--app-primary) !important;" in checked
        assert "background-position: calc(100% - 0.15rem) 50% !important;" in checked
        theme = _css("theme-base.css")
        assert "--app-switch-off-bg: #e5e7eb;" in theme
        assert "stroke-opacity='0.14'" in theme
        # 账号「仅自己可见」开关同样走 .form-switch 规则，不另设白底
        accounts = (_REPO_ROOT / "static/js/config/accounts.js").read_text(
            encoding="utf-8"
        )
        assert "form-check form-switch" in accounts
        assert "bangumi-account-private" in accounts

    def test_config_section_headings_not_oversized(self):
        sync = self._tpl("config/_sync.html")
        assert 'h3 class="m-0 fw-semibold">匹配增强（LLM）' not in sync
        assert 'h3 class="m-0 fw-semibold">Bangumi API 限速' not in sync
        assert "匹配增强（LLM）" in sync
        assert "Bangumi API 限速" in sync
        assert 'class="config-subsection__title"' in sync

    def test_config_subsection_titles_have_refined_accent_style(self):
        """小节标题：主题色短竖条 + 渐隐分隔线，嵌套子分组标题层级更轻。"""
        css = _css("config.css")
        title = _block(css, ".config-subsection__title")
        assert "--config-subsection-accent: var(--app-primary-icon);" in title
        assert "display: flex;" in title
        assert "align-items: center;" in title
        assert "gap: 0.5rem;" in title
        assert "font-size: var(--app-fs-sm);" in title
        assert "font-weight: 600;" in title
        assert "letter-spacing: 0.035em;" in title

        before = _block(css, ".config-subsection__title::before")
        assert 'content: "";' in before
        assert "flex: 0 0 auto;" in before
        assert "width: 3px;" in before
        assert "height: 0.95em;" in before
        assert "border-radius: var(--app-radius-pill);" in before
        assert "var(--config-subsection-accent)" in before
        assert "rgba(var(--app-primary-rgb), 0.1)" in before

        after = _block(css, ".config-subsection__title::after")
        assert 'content: "";' in after
        assert "flex: 1 1 auto;" in after
        assert "min-width: 1.25rem;" in after
        assert "height: 1px;" in after
        assert "linear-gradient(90deg, var(--app-divider), transparent)" in after

        icon = _block(css, ".config-subsection__title > .bi")
        assert "flex: 0 0 auto;" in icon
        assert "margin-right: 0 !important;" in icon

        nested = _block(css, ".config-sub-block .config-subsection__title")
        assert "margin-bottom: 0.55rem;" in nested
        assert "font-size: var(--app-fs-xs);" in nested
        assert "color: var(--app-text-muted);" in nested
        nested_before = _block(
            css, ".config-sub-block .config-subsection__title::before"
        )
        assert "width: 2px;" in nested_before
        assert "height: 0.85em;" in nested_before
        assert "box-shadow: none;" in nested_before

    def test_config_buttons_use_softer_theme_tints(self):
        css = _css("config.css")
        # 主按钮不再在配置页单独覆盖，统一复用全局浅染样式
        assert ".config-page .btn-primary" not in css
        assert ".config-page .config-card .btn-sm.btn-primary" not in css
        outline = _block(css, ".config-page .btn-outline-primary")
        assert (
            "color-mix(in srgb, var(--app-primary) 8%, var(--app-bg-card))" in outline
        )
        secondary = _block(css, ".config-page .btn-outline-secondary")
        assert "background: var(--app-bg-card) !important;" in secondary

    def test_info_alerts_moved_to_tooltips_or_removed(self):
        blocked = self._tpl("config/_blocked_keywords.html")
        assert "alert alert-info" not in blocked
        assert 'data-bs-toggle="tooltip"' in blocked
        assert "标题包含以下关键词" in blocked

        account = self._tpl("config/_bangumi_account.html")
        assert "账号通过 OAuth 授权或手动填写添加" not in account

        replay = self._tpl("config/_bangumi_replay.html")
        assert "alert alert-warning" not in replay
        assert "启用 Replay" not in replay
        assert "启用自动补发" in replay
        assert '<h5 class="m-0 fw-semibold card-header-title">自动补发</h5>' in replay
        assert "Bangumi Replay 自动补发" not in replay
        assert "待同步队列补发" not in replay

        airing = self._tpl("config/_airing_today.html")
        assert "alert alert-info" not in airing
        assert 'data-bs-toggle="tooltip"' in airing
        assert "依赖 Bangumi Archive" in airing

        matching = self._tpl("config/_matching.html")
        assert "alert alert-info" not in matching
        assert 'data-bs-toggle="tooltip"' in matching
        assert "默认关闭。" in matching
        assert "实测取舍" in matching
        # 精简说明文案：权重/集数辅助判断的可见长说明已移除
        assert "各来源权重：" not in matching
        assert "适合媒体库刮削规范" not in matching
        # 三个阈值输入框同排（col-md-4 ×3）
        assert matching.count('class="col-md-4"') == 3

        notify = self._tpl("config/_notify.html")
        assert "alert alert-info" not in notify
        assert 'data-bs-toggle="tooltip"' in notify
        assert "规则按顺序匹配" in notify
        assert "60秒冷却时间" in notify

        fongmi = self._tpl("config/_fongmi.html")
        assert "alert alert-info" not in fongmi
        assert 'data-bs-toggle="tooltip"' in fongmi
        assert "http://设备IP:9978/media" in fongmi
        assert "network_mode: host" in fongmi

        archive = self._tpl("config/_bangumi_archive.html")
        assert "alert alert-info" not in archive
        assert 'data-bs-toggle="tooltip"' in archive
        assert "大幅减少对bangumi的api请求" in archive
        # 磁盘占用警告保留并紧跟分组标题 / 位于表单字段之前
        assert "alert alert-warning" in archive
        assert "此功能占用的磁盘较大" in archive
        assert ">离线数据库</h5>" in archive
        assert "启用离线数据库" in archive
        assert archive.index("alert alert-warning") < archive.index(
            'id="bangumi-archive-enabled"'
        )

        oauth = self._tpl("config/_bangumi_oauth.html")
        assert "应用凭证已内置" in oauth
        assert 'data-bs-toggle="tooltip"' in oauth
        assert 'class="text-muted small mb-3"' not in oauth

    def test_private_state_text_and_advanced_collapse_removed(self):
        accounts = (_REPO_ROOT / "static/js/config/accounts.js").read_text(
            encoding="utf-8"
        )
        assert "js-private-state" not in accounts
        assert "this.checked ? '开启' : '关闭'" not in accounts

        adv = self._tpl("config/_advanced.html")
        assert "展开高级参数" not in adv
        assert "data-config-collapse-toggle" not in adv
        assert ">网络配置</h5>" in adv
        panel_attrs = adv.split('id="config-advanced-collapse"', 1)[1].split(">", 1)[0]
        assert "hidden" not in panel_attrs

        data = self._tpl("config/_bangumi_data.html")
        assert "使用Bangumi-data匹配" not in data
        assert "启用匹配" in data

    def test_advanced_toggle_defaults_to_basic_mode(self):
        html = self._tpl("config.html")
        assert 'class="config-page config-page--basic"' in html
        assert html.count("data-config-advanced-toggle") == 1
        assert html.count('id="config-show-advanced"') == 1
        assert "显示高级设置" in html
        assert "关闭时只显示常用配置" in html
        # 常用五项顺序：账号配置 → 同步配置 → 网络配置 → 安全配置 → 日志配置
        order = [
            html.index(f"config/{name}.html")
            for name in (
                "_bangumi_account",
                "_sync",
                "_advanced",
                "_auth",
                "_logs",
            )
        ]
        assert order == sorted(order)
        assert html.index("config/_blocked_keywords.html") > order[-1]

        css = _css("config.css")
        basic_block = css.split(
            ".config-page--basic .config-reveal--advanced-section,", 1
        )[1].split("}", 1)[0]
        assert ".config-page--basic .config-reveal--advanced-item {" in css
        assert "grid-template-rows: 0fr;" in basic_block
        assert "opacity: 0;" in basic_block
        assert "visibility: hidden;" in basic_block
        assert "display: none" not in basic_block
        assert "disabled" not in basic_block

        # 同步配置高级选项（置信度阈值 / 测试跳过 / LLM 匹配增强 / API 限速）
        sync = self._tpl("config/_sync.html")
        adv = sync.split('class="config-subsection config-advanced-option', 1)[1]
        for needle in (
            "sync.match_confidence_threshold",
            "sync.test_skip_permission_check",
            "sync.llm_match_assist",
            "sync.api_rate_limit",
            "需先配置 LLM",
        ):
            assert needle in adv, needle
        assert "auth.webhook_auth_enabled" not in sync
        assert "webhook-key-section" not in sync

        # 安全配置：默认只显示前 3 项，其余 4 项 + Webhook 认证位于高级分组
        auth = self._tpl("config/_auth.html")
        assert "Web认证配置" not in auth
        assert ">安全配置</h5>" in auth
        visible_row = auth.split("config-advanced-item", 1)[0]
        for needle in ("auth.enabled", "auth.username", "auth.password"):
            assert needle in visible_row, needle
        advanced_part = auth.split("config-advanced-item", 1)[1]
        for needle in (
            "auth.session_timeout",
            "auth.https_only",
            "auth.max_login_attempts",
            "auth.lockout_duration",
            "auth.webhook_auth_enabled",
            "webhook-key-section",
            "webhook-auth-enabled",
            "toggleWebhookKeySection()",
            "copyWebhookKey()",
            "refreshWebhookKey()",
        ):
            assert needle in advanced_part, needle
        for needle in (
            "auth.session_timeout",
            "auth.https_only",
            "auth.max_login_attempts",
            "auth.lockout_duration",
            "auth.webhook_auth_enabled",
        ):
            assert needle not in visible_row, needle
        assert "安全提醒" in auth
        assert "外网环境建议启用认证，修改密码后需重新登录" in auth

        # 网络配置：五组严格按 HTTP 代理 → 反向代理 → MCP → ECH → GitHub 镜像 排列
        network = self._tpl("config/_advanced.html")
        assert network.count("config-advanced-item") == 1
        for removed in (
            "智能配置",
            "showProxyHelper",
            "proxy-helper",
            "HTTP 代理与连接",
            "DNS 与 ECH",
        ):
            assert removed not in network, removed
        titles = ["HTTP 代理", "反向代理", "MCP", "ECH", "GitHub 镜像"]
        positions = [network.index(f">{title}</div>") for title in titles]
        assert positions == sorted(positions)

        http_group = network[positions[0] : positions[1]]
        assert "dev.script_proxy" in http_group
        assert "dev.ssl_verify" in http_group
        assert "col-md-8" in http_group or "col-xl-9" in http_group
        assert "col-md-4" in http_group or "col-xl-3" in http_group
        assert 'for="ssl-verify"' in http_group
        assert 'for="script-proxy"' in http_group

        mcp_section_start = network.index("<!-- MCP 服务公共 URL", positions[1])
        reverse_group = network[positions[1] : mcp_section_start]
        for needle in (
            "web.base_path",
            "dev.bgm_api_proxy",
            "dev.bgm_next_proxy",
            "dev.bgm_image_proxy",
        ):
            assert needle in reverse_group, needle
        assert "dev.mcp_base_url" not in reverse_group
        # 反代字段顺序：API → Next → 图片 → Web 对外路径前缀（位于图片反代右侧）
        for first, second in (
            ("dev.bgm_api_proxy", "dev.bgm_next_proxy"),
            ("dev.bgm_next_proxy", "dev.bgm_image_proxy"),
            ("dev.bgm_image_proxy", "web.base_path"),
        ):
            assert reverse_group.index(first) < reverse_group.index(second), (
                first,
                second,
            )
        assert reverse_group.count("config-reveal--advanced-item") == 1
        web_base_start = reverse_group.index("web.base_path")
        web_wrapper = reverse_group.rindex(
            "col-12 col-md-6 config-reveal config-reveal--advanced-item",
            0,
            web_base_start,
        )
        assert web_wrapper < web_base_start

        # MCP 服务公共 URL 独立为一个 MCP 分组，长说明收进问号 tooltip
        ech_section_start = network.rindex(
            '<div class="config-subsection mt-3">', 0, positions[4]
        )
        mcp_group = network[mcp_section_start:ech_section_start]
        assert "config-reveal config-reveal--advanced-item" in mcp_group
        assert "config-subsection__title" in mcp_group
        assert ">MCP</div>" in mcp_group
        assert "config-advanced-item config-network-mcp" in mcp_group
        assert "dev.mcp_base_url" in mcp_group
        assert "MCP 客户端将通过该地址访问" in mcp_group
        assert "config-network-advanced" not in network

        ech_group = network[positions[3] : positions[4]]
        for needle in (
            "dev.ech_mode",
            "dev.ech_doh_url",
            "dev.ech_doh_use_proxy",
            "dev.ech_hosts",
            "dev.ech_ech_config",
        ):
            assert needle in ech_group, needle

        # GitHub 镜像分组默认显示，不受「显示高级设置」开关控制
        github_group = network[positions[4] :]
        assert "dev.github_mirror" in github_group
        assert "dev.github_mirror_use_proxy" in github_group
        assert "镜像地址" in github_group
        assert "镜像走代理" in github_group
        assert "config-reveal" not in github_group
        assert 'id="github-mirror"' in github_group
        assert 'id="github-mirror-use-proxy"' in github_group

        # 日志配置独立成卡，且字段键保持不变
        logs = self._tpl("config/_logs.html")
        assert 'id="config-section-logs"' in logs
        for needle in (
            "dev.debug",
            "dev.log_level",
            "dev.log_file",
            "dev.sync_records_retention_days",
        ):
            assert needle in logs, needle
        for needle in (
            "dev.debug",
            "dev.log_level",
            "dev.log_file",
            "dev.sync_records_retention_days",
        ):
            assert needle not in network, needle

        advanced_cards = (
            "_blocked_keywords",
            "_bangumi_oauth",
            "_bangumi_data",
            "_llm",
            "_feiniu",
            "_fongmi",
            "_bangumi_archive",
            "_bangumi_replay",
            "_airing_today",
            "_matching",
        )
        for name in advanced_cards:
            card = self._tpl(f"config/{name}.html")
            assert "config-section--advanced" in card, name
            assert "config-reveal config-reveal--advanced-section" in card, name

        # 通知配置已移出高级分区，作为基础配置直接可见（位于日志配置之后）
        notify = self._tpl("config/_notify.html")
        assert 'id="config-section-notify"' in notify
        assert "config-section--advanced" not in notify
        assert "config-reveal--advanced-section" not in notify
        assert "config-reveal" not in notify
        assert html.index("config/_logs.html") < html.index("config/_notify.html")
        assert html.index("config/_notify.html") < html.index(
            "config/_blocked_keywords.html"
        )

    def test_advanced_toggle_keeps_hidden_fields_serializable(self):
        """隐藏只是 CSS 隐藏卡片，不 disable / 不改 name，保存仍收集全部配置项。"""
        ui = (_REPO_ROOT / "static/js/config/page-ui.js").read_text(encoding="utf-8")
        assert "ADVANCED_STORAGE_KEY" in ui
        assert "function applyAdvancedMode(show, options)" in ui
        assert "function setupAdvancedToggle()" in ui
        assert "const targetBasic = !show" in ui
        assert "classList.toggle('config-page--basic', targetBasic)" in ui
        assert "localStorage.getItem(ADVANCED_STORAGE_KEY) === '1'" in ui
        assert "document.querySelector('[data-config-advanced-toggle]')" in ui
        # 搜索框与搜索逻辑已移除
        assert "config-toc-search" not in ui
        assert "function searchEntries" not in ui
        assert "config-toc-search" not in self._tpl("config.html")
        assert "config-toc-search" not in _css("config.css")
        # 修改后自动保存：防抖、保存中/已保存/失败状态与重试入口
        assert "AUTO_SAVE_DELAY_MS" in ui
        assert "function scheduleAutoSave" in ui
        assert "function runAutoSave" in ui
        assert "function flushAutoSave" in ui
        # 右下角自动保存胶囊已移除，反馈统一走顶部 toast
        assert "config-autosave-status" not in self._tpl("config.html")
        assert "config-autosave-status" not in _css("config.css")
        assert "config-autosave-status" not in ui

        form = (_REPO_ROOT / "static/js/config-form.js").read_text(encoding="utf-8")
        assert "document.querySelectorAll('#config-form [name]')" in form
        assert ":visible" not in form
        assert "offsetParent" not in form
        assert "disabled" not in form

        # 隐藏的高级卡片里仍保留 name 字段（例如 LLM 配置与 Archive）
        llm = self._tpl("config/_llm.html")
        assert 'name="llm.api_base"' in llm
        archive = self._tpl("config/_bangumi_archive.html")
        assert 'name="bangumi_archive.enabled"' in archive

    def test_autosave_success_suppresses_duplicate_toast(self):
        """自动保存成功由页面层统一提示；通用保存层静默成功，避免重复 toast。"""
        common = (_REPO_ROOT / "static/js/config/common.js").read_text(encoding="utf-8")
        assert "async function saveConfig(options = {})" in common
        assert "async function saveConfigFlow(options = {})" in common
        assert "async function saveConfigStage(attempt, options = {})" in common
        assert "async function handleConfigSaved(attempt, options = {})" in common
        assert "const silentSuccess = !!(options && options.silentSuccess)" in common
        assert "if (!silentSuccess) {" in common
        assert "accountChanged ? '账号与配置已保存' : '配置保存成功'" in common
        # 失败提示 / 常驻错误状态保留
        assert "showAlert('配置保存失败: ' + message, 'danger')" in common
        assert "showConfigSaveStatus({" in common
        # 旧备份 / 恢复功能已彻底移除，配置页改为还原点导出导入
        for removed in (
            "backupConfig",
            "showRestoreModal",
            "loadBackupFiles",
            "confirmRestore",
            "confirmCleanup",
        ):
            assert removed not in common
        restore_point = (_REPO_ROOT / "static/js/config/restore-point.js").read_text(
            encoding="utf-8"
        )
        for text in (
            "/api/config/restore-point/summary",
            "/api/config/restore-point/export",
            "/api/config/restore-point/inspect",
            "/api/config/restore-point/import/",
        ):
            assert text in restore_point

        ui = (_REPO_ROOT / "static/js/config/page-ui.js").read_text(encoding="utf-8")
        assert "await window.saveConfig({ silentSuccess: true })" in ui
        assert (
            "window.handleConfigSaveStatusAction(action, { silentSuccess: true })" in ui
        )
        assert "window.showAlert('配置已自动保存', 'success', 1800)" in ui

        llm = (_REPO_ROOT / "static/js/config/llm.js").read_text(encoding="utf-8")
        assert "保存成功，连接测试通过" in llm
        accounts = (_REPO_ROOT / "static/js/config/accounts.js").read_text(
            encoding="utf-8"
        )
        assert "showAlert('账号已删除', 'success')" in accounts
        oauth = (_REPO_ROOT / "static/js/config/oauth.js").read_text(encoding="utf-8")
        assert "showAlert('Bangumi OAuth 授权已完成', 'success')" in oauth

    def test_advanced_reveal_uses_height_opacity_transition(self):
        """高级分区与高级字段组使用 grid 行高 + 透明度过渡，支持打断与减少动效。"""
        css = _css("config.css")
        reveal = _block(css, ".config-reveal")
        assert "display: grid" in reveal
        assert "grid-template-rows: 1fr" in reveal
        assert "grid-template-rows var(--config-reveal-duration)" in reveal
        assert "opacity var(--config-reveal-duration)" in reveal
        inner = _block(css, ".config-reveal__inner")
        assert "min-height: 0" in inner
        assert ".config-advanced-no-anim .config-reveal" in css
        assert (
            ".config-page--advanced.config-reveal--animating .config-reveal > .config-reveal__inner"
            in css
        )
        assert ".config-network-mcp" in css

        reduced = _last_media_block(
            _css("config.css"), "(prefers-reduced-motion: reduce)"
        )
        assert ".config-reveal," in reduced
        assert ".config-reveal *," in reduced
        assert "transition: none !important;" in reduced

        ui = (_REPO_ROOT / "static/js/config/page-ui.js").read_text(encoding="utf-8")
        assert "ADVANCED_REVEAL_MS" in ui
        assert "config-reveal--animating" in ui
        assert "config-advanced-no-anim" in ui
        assert "applyAdvancedMode(readAdvancedPreference(), { animate: false })" in ui
        assert "applyAdvancedMode(toggle.checked, { animate: true })" in ui
        assert "prefersReducedMotion()" in ui
        assert "function clearRevealTimer()" in ui

    def test_account_title_and_single_toolbar_toggle_markup(self):
        """配置卡标题改为账号配置；顶行工具栏仅保留一个高级开关与横向操作按钮。"""
        account = self._tpl("config/_bangumi_account.html")
        assert ">账号配置</h5>" in account
        assert "Bangumi 账号配置" not in account
        assert "Bangumi 账号配置" not in self._tpl("config/_bangumi_oauth.html")

        html = self._tpl("config.html")
        assert html.count('id="config-show-advanced"') == 1
        assert html.count('for="config-show-advanced"') == 1
        assert html.count("data-config-advanced-toggle") == 1
        assert html.count('aria-label="显示高级设置"') == 1
        assert 'id="config-show-advanced-top"' not in html
        assert 'id="config-show-advanced-mobile"' not in html
        assert "config-mobile-bar" not in html
        assert "config-mobile-toc" not in html
        assert "config-page-toc" not in html
        assert "config-sidebar" not in html

        form_start = html.index('<form id="config-form"')
        assert 'class="card config-toolbar"' not in html
        page_actions_start = html.index("{% block page_actions %}")
        content_start = html.index("{% block content %}")
        toolbar_pos = html.index('class="config-toolbar"')
        assert page_actions_start < toolbar_pos < content_start < form_start
        toolbar = html[toolbar_pos:form_start]
        assert 'id="config-show-advanced"' in toolbar
        assert 'for="config-show-advanced"' in toolbar
        assert 'data-bs-toggle="tooltip"' in toolbar
        assert "关闭时只显示常用配置" in toolbar
        assert 'class="config-toolbar__actions"' in toolbar
        assert toolbar.count("btn-outline-primary") == 2
        assert toolbar.count("rp-toolbar-btn") == 2
        assert "d-grid" not in toolbar
        # 原独立工具栏卡片已移除，页头工具栏不占 config-page 内容顶部空间
        page_content = html[content_start:form_start]
        assert "config-toolbar" not in page_content

        css = _css("config.css")
        toolbar_block = _block(css, ".config-toolbar")
        assert "display: flex;" in toolbar_block
        assert "justify-content: flex-end;" in toolbar_block
        assert "margin: 0 0 1rem;" not in toolbar_block
        title_rule = _block(
            css,
            "body:has(.config-page) main.app-main > .d-flex:first-child > "
            ".app-page-title",
        )
        assert "margin-bottom: 0;" in title_rule
        inner = _block(css, ".config-toolbar__inner")
        assert "display: flex;" in inner
        assert "flex-wrap: wrap;" in inner
        assert "align-items: center;" in inner
        assert "justify-content: flex-end;" in inner
        assert "gap: 0.65rem 1rem;" in inner
        actions = _block(css, ".config-toolbar__actions")
        assert "display: flex;" in actions
        assert "flex-wrap: wrap;" in actions
        assert "gap: 0.5rem;" in actions
        action_btn = _block(css, ".config-toolbar__actions .btn")
        assert "display: inline-flex;" in action_btn
        assert "align-items: center;" in action_btn
        assert "justify-content: center;" in action_btn
        assert "flex: 0 0 auto;" in action_btn
        assert "white-space: nowrap;" in action_btn
        assert (
            ".config-toolbar__inner {\n    justify-content: space-between;\n"
            "    gap: 0.35rem 0.45rem;" in css
        )
        assert (
            ".config-advanced-toggle .form-check.form-switch {\n"
            "    min-height: 2.75rem;\n"
            "    gap: 0.35rem;\n"
            "  }" in css
        )
        assert ".config-toolbar__actions {\n    width: auto;" in css
        assert ".config-toolbar__actions .btn {\n    flex: 0 0 auto;\n" in css
        assert ".config-toolbar__actions .btn {\n    flex: 1 1 0;" not in css
        assert ".config-toolbar__actions {\n    width: 100%;" not in css

    def test_logs_and_manual_ech_fields_are_advanced_options(self):
        """日志后两项与手动 ECH 配置归入高级设置，折叠不 disable 字段。"""
        logs = self._tpl("config/_logs.html")
        assert logs.count("col-12 col-md-6 col-xl-3") == 4
        assert logs.count("config-reveal config-reveal--advanced-item") == 2
        basic_logs = logs.split("config-reveal--advanced-item", 1)[0]
        for needle in ("dev.debug", "dev.log_level"):
            assert needle in basic_logs, needle
        for needle in ("dev.log_file", "dev.sync_records_retention_days"):
            assert needle not in basic_logs, needle
        advanced_logs = logs.split("config-reveal--advanced-item", 1)[1]
        for needle in ("dev.log_file", "dev.sync_records_retention_days"):
            assert needle in advanced_logs, needle
        assert "disabled" not in logs

        adv = self._tpl("config/_advanced.html")
        ech_group = adv[adv.index(">ECH<") :]
        manual_idx = ech_group.index("dev.ech_ech_config")
        assert "config-reveal config-reveal--advanced-item" in ech_group[:manual_idx]
        reveal_start = ech_group.index("config-reveal config-reveal--advanced-item")
        assert "config-reveal__inner" in ech_group[reveal_start:manual_idx]
        assert "disabled" not in ech_group[reveal_start:manual_idx]
        assert "dev.ech_ech_config" in ech_group
        assert "dev.ech_mode" in ech_group
        for needle in ("dev.ech_doh_url", "dev.ech_doh_use_proxy", "dev.ech_hosts"):
            assert needle in ech_group, needle

        css = _css("config.css")
        basic_col = _block(
            css, ".config-page--basic .row > .config-reveal--advanced-item"
        )
        assert "margin-top: 0;" in basic_col
        reveal = _block(css, ".config-reveal")
        assert "margin-top var(--config-reveal-duration)" in reveal

    def test_account_cards_profile_collapse_and_motion_contract(self):
        """账号卡默认折叠：真实昵称/头像链接、首字母降级、资料异步补齐与减少动效。"""
        accounts = (_REPO_ROOT / "static/js/config/accounts.js").read_text(
            encoding="utf-8"
        )
        assert "https://bgm.tv/user/" in accounts
        assert "encodeURIComponent(name)" in accounts
        assert "bangumiAccountAvatarHtml" in accounts
        assert "bangumiAccountNameHtml" in accounts
        assert "bangumiAccountDisplayName" in accounts
        assert "bangumiAccountProfileLabel" in accounts
        assert "bangumi-account-avatar__img" in accounts
        assert 'referrerpolicy="no-referrer"' in accounts
        assert "const fallbackHidden = avatar ? ' hidden' : ''" in accounts
        assert (
            'onerror="this.nextElementSibling.hidden=false;this.remove()"' in accounts
        )
        assert "alt=" in accounts and "的 Bangumi 头像" in accounts
        assert "bangumi-account-card--collapsed" in accounts
        assert "bangumi-account-subline" in accounts
        assert "bangumi-account-name-link" in accounts
        assert "bi-box-arrow-up-right" not in accounts
        assert "${escapeHtml(displayName)}</a>" in accounts
        # 资料异步查询：接口、编码、防抖、缓存与竞态保护
        assert "/api/bangumi/accounts/profile?username=" in accounts
        assert "encodeURIComponent(name)" in accounts
        assert "BANGUMI_ACCOUNT_PROFILE_DEBOUNCE_MS = 500" in accounts
        assert "scheduleBangumiAccountProfileFetch" in accounts
        assert "profileFetchedFor" in accounts
        assert "profileUsername" in accounts
        assert "current.toLowerCase() !== key" in accounts
        assert "config:account-profile-updated" in accounts

        ui = (_REPO_ROOT / "static/js/config/page-ui.js").read_text(encoding="utf-8")
        assert "card.dataset.isNew !== '1'" in ui
        assert "card.dataset.preserveExpanded !== '1'" in ui
        assert "expandedSections" in accounts
        assert "function setAccountCollapsed" in ui
        assert "bangumi-account-card--animating" in ui
        assert "updateAccountIdentity(card)" in ui
        assert "ACCOUNT_COLLAPSE_MS" in ui
        assert "媒体库用户名：" in ui
        assert "媒体：" not in ui.replace("媒体库用户名：", "")
        assert "config:account-profile-updated" in ui
        assert "profileSource.toLowerCase() === username.toLowerCase()" in ui
        assert "bangumiAccountNameHtml(username, nickname)" in ui

        css = _css("config.css")
        card = _block(css, ".config-page .bangumi-account-card")
        assert "border-radius: var(--app-radius-card-sm) !important;" in card
        assert "transition:" in card
        hover = _block(css, ".config-page .bangumi-account-card:hover")
        assert "transform: translateY(-1px);" in hover
        avatar = _block(css, ".config-page .bangumi-account-avatar")
        assert "border-radius: 50%;" in avatar
        avatar_initial_hidden = _block(
            css, ".config-page .bangumi-account-avatar__initial[hidden]"
        )
        assert "display: none;" in avatar_initial_hidden
        assert ".config-page .bangumi-account-name-link .bi" not in css
        body = _block(css, ".config-page .bangumi-account-body")
        assert "display: grid;" in body
        assert "grid-template-rows: 1fr;" in body
        collapsed_body = _block(
            css, ".config-page .bangumi-account-card--collapsed .bangumi-account-body"
        )
        assert "grid-template-rows: 0fr;" in collapsed_body
        assert "opacity: 0;" in collapsed_body
        assert "visibility: hidden;" in collapsed_body
        assert "display: none" not in collapsed_body
        reduced = _last_media_block(css, "(prefers-reduced-motion: reduce)")
        assert ".config-page .bangumi-account-card," in reduced
        assert ".config-page .bangumi-account-body {" in reduced
        assert "transform: none !important;" in reduced

    def test_config_help_tooltips_accessible_and_unified_small_buttons(self):
        """新说明类 tooltip 可键盘聚焦并支持长文案换行；卡片头/操作区小按钮样式统一。"""
        css = _css("config.css")
        trigger = _block(css, ".config-tooltip-trigger")
        assert "display: inline-flex;" in trigger
        assert "align-items: center;" in trigger
        focus = _block(css, ".config-tooltip-trigger:focus-visible")
        assert "outline: 2px solid var(--app-primary);" in focus
        tooltip = _block(css, ".config-help-tooltip .tooltip-inner")
        assert "max-width: min(27rem, calc(100vw - 2rem));" in tooltip
        assert "white-space: normal;" in tooltip
        assert "text-align: left;" in tooltip

        mcp = _block(css, ".config-network-mcp")
        assert "margin-top: 0;" in mcp
        assert "border-radius: var(--app-radius-card-sm);" in mcp

        btn = _block(
            css, ".config-page .config-card .btn-sm:not(.btn-link):not(.btn-light)"
        )
        assert "display: inline-flex;" in btn
        assert "gap: 0.32rem;" in btn
        assert "min-height: 2rem;" in btn
        assert "font-weight: 600;" in btn
        assert "border-radius: var(--app-radius-pill);" in btn
        btn_hover = _block(
            css,
            ".config-page .config-card .btn-sm:not(.btn-link):not(.btn-light):hover:not(:disabled)",
        )
        assert "transform: translateY(-1px);" in btn_hover
        assert ".config-page .config-card .btn-sm.btn-primary" not in css
        reduced = _last_media_block(css, "(prefers-reduced-motion: reduce)")
        assert ".config-page .config-card .btn-sm:hover," in reduced
        assert ".config-page .config-card .btn-sm," in reduced

        # 新增的说明类 tooltip 均为可聚焦问号组件（内层图标 aria-hidden），带容器/长文案样式与 title/aria-label
        tip_re = re.compile(
            r"<span\b"
            r"(?=[^>]*\bconfig-tooltip-trigger\b)"
            r'(?=[^>]*data-bs-toggle="tooltip")'
            r'(?=[^>]*data-bs-container="body")'
            r'(?=[^>]*data-bs-custom-class="config-help-tooltip")'
            r'(?=[^>]*\btabindex="0")'
            r'(?=[^>]*\brole="img")'
            r'[^>]*\btitle="([^"]*)"'
            r'[^>]*\baria-label="([^"]*)"[^>]*>'
            r'\s*<i\b[^>]*\bbi-question-circle\b[^>]*\baria-hidden="true"',
            re.S,
        )
        expectations = (
            ("config/_advanced.html", "MCP 客户端将通过该地址访问"),
            ("config/_advanced.html", "反代 / 局域网 / 域名部署请填此处"),
            ("config/_notify.html", "规则按顺序匹配"),
            ("config/_bangumi_oauth.html", "应用凭证已内置"),
            ("config/_bangumi_oauth.html", "BANGUMI_OAUTH_CLIENT_ID"),
            ("config/_fongmi.html", "http://设备IP:9978/media"),
            ("config/_fongmi.html", "network_mode: host"),
            ("config/_bangumi_archive.html", "大幅减少对bangumi的api请求"),
            ("config/_bangumi_archive.html", "3-8 分钟"),
        )
        for path, key in expectations:
            matches = tip_re.findall(self._tpl(path))
            assert any(key in title and key in aria for title, aria in matches), (
                path,
                key,
            )

    def test_form_control_height_token_and_alignment_rules(self):
        """输入框 / 原生 select / app-select / 输入组按钮共用高度，开关列同高居中。"""
        theme = _css("theme-base.css")
        assert "--app-field-h: 2.625rem;" in theme

        components = _css("components.css")
        form_select = _block(components, ".form-select")
        assert "min-height: var(--app-field-h);" in form_select
        assert "height: var(--app-field-h);" in form_select
        form_control = _block(components, ".form-control")
        assert "min-height: var(--app-field-h);" in form_control
        assert (
            "input.form-control,\nselect.form-control {\n"
            "    height: var(--app-field-h);\n}"
        ) in components
        app_select = _block(components, ".app-select")
        assert "min-height: var(--app-field-h);" in app_select
        assert "height: var(--app-field-h);" in app_select
        assert "padding: 0.5625rem 1.125rem;" in app_select
        assert "font-size: 0.9rem;" in app_select
        assert "line-height: 1.5;" in app_select
        app_select_icon = _block(components, ".app-select i")
        assert "align-items: center;" in app_select_icon
        assert "line-height: 1;" in app_select_icon

        config = _css("config.css")
        group_rule = config.split(".config-page .input-group > .btn:not(.btn-sm),", 1)[
            1
        ].split("}", 1)[0]
        assert "height: var(--app-field-h);" in group_rule
        assert "min-height: var(--app-field-h);" in group_rule
        assert "align-items: center;" in group_rule
        switch_rule = _block(
            config, ".config-page .config-form .form-check.form-switch"
        )
        assert "min-height: var(--app-field-h);" in switch_rule
        assert "align-items: center;" in switch_rule
        label_rule = _block(config, ".config-page .config-form .form-label")
        assert "display: block;" in label_rule

    def test_auth_safety_reminder_inline_tooltip_after_title(self):
        """安全提醒在安全配置标题旁直接简要展示，并保留可聚焦 tooltip 完整说明。"""
        auth = self._tpl("config/_auth.html")
        full = "安全提醒：在外网环境下强烈建议启用认证功能。修改密码后需要重新登录。"
        short = "外网环境建议启用认证，修改密码后需重新登录"
        assert "alert alert-warning" not in auth
        assert full in auth
        header = auth.split('<div class="card-body">', 1)[0]
        assert ">安全配置</h5>" in header
        assert "config-auth-safety-tip" in header
        assert "安全提醒" in header
        assert f">{short}</span>" in header
        for attr in (
            'data-bs-toggle="tooltip"',
            'data-bs-container="body"',
            'data-bs-custom-class="config-help-tooltip"',
            'tabindex="0"',
            'role="img"',
            f'title="{full}"',
            f'aria-label="{full}"',
        ):
            assert attr in header, attr
        assert (
            auth.index("安全配置")
            < auth.index("config-auth-safety-tip")
            < auth.index('<div class="card-body">')
        )

        css = _css("config.css")
        tip = _block(css, ".config-auth-safety-tip")
        assert "display: inline-flex;" in tip
        assert "align-items: center;" in tip
        assert "max-width: 100%;" in tip
        assert "font-size: var(--app-fs-xs);" in tip
        assert "white-space: normal;" in tip
        assert "overflow-wrap: anywhere;" in tip
        assert "border-radius: var(--app-radius-pill);" in tip
        assert "var(--app-orange-soft)" in tip
        assert ".config-auth-safety-tip:focus-visible" in css
        reduced = _last_media_block(css, "(prefers-reduced-motion: reduce)")
        assert ".config-auth-safety-tip," in reduced

    def test_channel_config_modal_layout_tabs_and_slide_contract(self):
        """渠道配置弹窗：宽屏不再退回 500px、分段标签、左右滑动切换与减少动效降级。"""
        html = self._tpl("config.html")
        modal = html.split('id="channelConfigModal"', 1)[1].split("{% endblock %}", 1)[
            0
        ]
        assert "modal fade channel-config-modal" in html
        for token in (
            'class="modal-dialog modal-xl modal-dialog-centered modal-dialog-scrollable"',
            'id="channelConfigTabs"',
            'class="nav nav-tabs channel-config-tabs"',
            'id="channelConfigTabContent"',
            'class="tab-content channel-config-panes"',
            'class="modal-header channel-config-modal__header"',
            'class="modal-body channel-config-modal__body"',
            'aria-controls="channel-webhook-pane"',
            'aria-labelledby="tab-webhook"',
            'tabindex="0"',
        ):
            assert token in html, token
        assert modal.count('role="tab"') == 4
        assert modal.count('role="tabpanel"') == 4
        assert modal.count('aria-selected="true"') == 1
        assert modal.count('aria-selected="false"') == 3
        assert "channel-pane-leaving" not in modal
        assert "channel-pane-entering" not in modal
        for needle in (
            'id="inline-webhook-url"',
            'id="inline-webhook-template"',
            'id="inline-email-smtp-password"',
            'id="inline-email-template-preview"',
            'id="inline-wecom-key"',
            'id="inline-dingtalk-access-token"',
            'onclick="showAddWebhookEditor()"',
            'onclick="saveWebhookInline()"',
            'onclick="showAddEmailEditor()"',
            'onclick="showAddWeComEditor()"',
            'onclick="showAddDingTalkEditor()"',
            'data-bs-dismiss="modal"',
        ):
            assert needle in modal, needle

        css = _css("config.css")
        dialog = _block(css, ".channel-config-modal .modal-dialog")
        assert "width: calc(100% - 2rem);" in dialog
        assert "max-width: 1040px;" in dialog
        tabs = _block(css, ".channel-config-modal .channel-config-tabs")
        assert "display: grid;" in tabs
        assert "grid-template-columns: repeat(4, minmax(0, 1fr));" in tabs
        panes = _block(css, ".channel-config-modal .channel-config-panes")
        assert "position: relative;" in panes
        fade_rule = _block(
            css, ".channel-config-modal .channel-config-panes .tab-pane.fade"
        )
        assert "transition: none;" in fade_rule
        for selector in (
            ".channel-config-modal .channel-config-panes .tab-pane.channel-pane-leaving,\n"
            ".channel-config-modal .channel-config-panes .tab-pane.channel-pane-entering",
            ".channel-config-modal .channel-config-panes.is-sliding-left .tab-pane.channel-pane-leaving",
            ".channel-config-modal .channel-config-panes.is-sliding-left .tab-pane.channel-pane-entering",
            ".channel-config-modal .channel-config-panes.is-sliding-right .tab-pane.channel-pane-leaving",
            ".channel-config-modal .channel-config-panes.is-sliding-right .tab-pane.channel-pane-entering",
        ):
            assert selector in css, selector
        for keyframe in (
            "@keyframes channel-pane-out-left {",
            "@keyframes channel-pane-in-left {",
            "@keyframes channel-pane-out-right {",
            "@keyframes channel-pane-in-right {",
        ):
            assert keyframe in css, keyframe
        out_left = css.split("@keyframes channel-pane-out-left {", 1)[1].split(
            "\n}", 1
        )[0]
        assert "translate3d(-100%, 0, 0)" in out_left
        in_left = css.split("@keyframes channel-pane-in-left {", 1)[1].split("\n}", 1)[
            0
        ]
        assert "translate3d(100%, 0, 0)" in in_left
        reduced = _last_media_block(css, "(prefers-reduced-motion: reduce)")
        assert ".channel-config-modal .channel-config-tabs .nav-link," in reduced
        assert (
            ".channel-config-modal .channel-config-panes .tab-pane.channel-pane-leaving,"
            in reduced
        )
        assert ".channel-config-modal .channel-editor {" in reduced

        js = (_REPO_ROOT / "static/js/config/notification.js").read_text(
            encoding="utf-8"
        )
        for needle in (
            "function bindChannelConfigTabSlide()",
            "show.bs.tab",
            "channel-pane-leaving",
            "channel-pane-entering",
            "is-sliding-left",
            "is-sliding-right",
            "prefersReducedMotion()",
            "aria-selected",
            "ArrowLeft",
            "ArrowRight",
            "channel-item--enabled",
            "channel-pane__empty",
            'aria-label="启用 Webhook 配置 #${wh.id}"',
        ):
            assert needle in js, needle
