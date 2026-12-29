"""前端契约测试：token 齐全 / WCAG 对比度 / 宏存在 / a11y 静态扫描 / 脚本加载。

这些断言锁的是「改坏就该红」的契约点：
- tokens.css / theme-base.css 里的 token 名不能再被删掉（有引用方）；
- 14 组主题色（7 主题 × 明暗）的 on-primary、主按钮白字（on-solid）与 primary-ink 对比度必须 ≥ 4.5:1；
- _macros/ui.html 的 8 个宏一个都不能少；
- 模板里不再出现裸 outline、modal 根节点全部带 aria-labelledby 且指向同文件内存在的 id；
- app-select 保留 listbox / option 语义，页面脚本继续 defer 与按页加载。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]


def _tokens_css() -> str:
    return (_REPO / "static/css/tokens.css").read_text(encoding="utf-8")


def _theme_css() -> str:
    return (_REPO / "static/css/theme-base.css").read_text(encoding="utf-8")


def _templates() -> Path:
    return _REPO / "templates"


def _config() -> Path:
    return _REPO / "config"


class TestTokenCompleteness:
    def test_spacing_tokens(self):
        for name in (
            "space-0",
            "space-1",
            "space-2",
            "space-3",
            "space-4",
            "space-5",
            "space-6",
            "space-8",
            "space-10",
            "space-12",
        ):
            assert f"--app-{name}:" in _tokens_css(), name

    def test_type_tokens(self):
        for name in (
            "fs-xs",
            "fs-sm",
            "fs-base",
            "fs-md",
            "fs-lg",
            "fs-xl",
            "fs-2xl",
            "lh-tight",
            "lh-snug",
            "lh-base",
            "lh-relaxed",
            "fw-regular",
            "fw-medium",
            "fw-semibold",
        ):
            assert f"--app-{name}:" in _tokens_css(), name

    def test_radius_and_shadow_and_zindex(self):
        for name in (
            "radius-xs",
            "radius-sm",
            "radius-md",
            "shadow-xs",
            "shadow-sm",
            "shadow-md",
            "shadow-lg",
            "shadow-xl",
            "z-base",
            "z-raised",
            "z-sticky",
            "z-sidebar",
            "z-backdrop",
            "z-modal",
            "z-toast",
            "z-tooltip",
        ):
            assert f"--app-{name}:" in _tokens_css(), name

    def test_motion_tokens(self):
        tokens = _tokens_css()
        for name in (
            "ease-out",
            "ease-in",
            "ease-in-out",
            "ease-spring",
            "duration-instant",
            "duration-slow",
            "duration-page",
            "stagger-step",
            "stagger-max",
        ):
            assert f"--app-{name}:" in tokens, name
        # 三档时长 / 一条曲线分流在 theme-base.css，两边合起来才算齐全
        theme = _theme_css()
        for name in ("duration:", "duration-fast:", "duration-enter:", "ease-smooth:"):
            assert f"--app-{name}" in theme, name

    def test_color_semantics(self):
        theme = _theme_css()
        for name in (
            "primary-ink",
            "primary-icon",
            "on-primary",
            "state-hover",
            "state-focus",
            "state-pressed",
            "state-selected",
            "focus-ring",
            "border-focus",
        ):
            assert f"--app-{name}:" in theme, name
        assert "--app-primary-icon:" in _tokens_css()


class TestWcagContrast:
    def test_on_primary_reaches_aa(self):
        """14 组（7 主题 × 明暗）on-primary 对 primary 与 hover 均 ≥ 4.5:1。"""
        sys.path.insert(0, str(_REPO))
        from tools.wcag_contrast import AA, check, collect_groups, contrast

        assert len(collect_groups()) == 14
        assert check() == [], check()
        for g in collect_groups():
            for key in ("--app-primary", "--app-primary-hover", "--app-on-primary"):
                assert key in g, (g["theme"], g["mode"], key)
            primary = g["--app-primary"]
            hover = g.get("--app-primary-hover", primary)
            on_primary = g["--app-on-primary"]
            assert contrast(on_primary, primary) >= AA, (
                g["theme"],
                g["mode"],
                "primary",
            )
            assert contrast(on_primary, hover) >= AA, (g["theme"], g["mode"], "hover")

    def test_primary_ink_reaches_aa_on_card(self):
        """14 组 primary-ink 对 --app-bg-card 与 --app-bg（画布）均 ≥ 4.5:1。"""
        sys.path.insert(0, str(_REPO))
        from tools.wcag_contrast import AA, _canvas, collect_groups, contrast

        for g in collect_groups():
            ink = g["--app-primary-ink"]
            card = g["--app-bg-card"]
            canvas = _canvas(g)
            assert contrast(ink, card) >= AA, (g["theme"], g["mode"], "card", card)
            assert contrast(ink, canvas) >= AA, (
                g["theme"],
                g["mode"],
                "canvas",
                canvas,
            )

    def test_primary_button_text_reaches_aa_across_all_themes_and_states(self):
        """浅主题色实底（--app-primary）+ --app-on-primary 深字，14 组主题 × 常态/悬停 均 ≥ 4.5:1。

        该组 token 仍用于浅主题色实底的前景（头像、徽标、详情主操作等）；
        主按钮 .btn-primary 另走下方白字深面方案。
        """
        sys.path.insert(0, str(_REPO))
        from tools.wcag_contrast import AA, collect_groups, contrast

        for g in collect_groups():
            primary = g["--app-primary"]
            hover = g.get("--app-primary-hover", primary)
            on_primary = g["--app-on-primary"]
            # 常态：on-primary 对 primary 底
            assert contrast(on_primary, primary) >= AA, (
                g["theme"],
                g["mode"],
                "normal",
                round(contrast(on_primary, primary), 3),
            )
            # 悬停：on-primary 对 primary-hover 底
            assert contrast(on_primary, hover) >= AA, (
                g["theme"],
                g["mode"],
                "hover",
                round(contrast(on_primary, hover), 3),
            )
            # 禁用：WCAG 2.1 1.4.3 豁免非活动控件，opacity 表达禁用态，无需强校验

    def test_primary_button_white_text_reaches_aa_across_all_themes_and_states(self):
        """主按钮逐主题实色亮面 + 白字，14 组主题 × 常态/悬停/按下均 ≥ 4.5:1。"""
        sys.path.insert(0, str(_REPO))
        from tools.wcag_contrast import (
            AA,
            ON_SOLID,
            _hex,
            _resolve,
            _solid_states,
            collect_groups,
            contrast,
        )

        for g in collect_groups():
            solid, solid_hover, solid_active = _solid_states(g)
            on_solid = _resolve(g.get("--app-on-solid", ON_SOLID), g)
            assert _hex(g.get("--app-primary-solid", "")) is not None, (
                g["theme"],
                g["mode"],
                "solid 需为逐主题显式 hex",
            )
            for state, bg in (
                ("normal", solid),
                ("hover", solid_hover),
                ("active", solid_active),
            ):
                ratio = contrast(on_solid, bg)
                assert ratio >= AA, (g["theme"], g["mode"], state, round(ratio, 3))

    def test_primary_icon_reaches_graphic_threshold(self):
        """14 组 primary-icon（纯图形/图标，不承担正文）对卡片底与画布均 ≥ 3:1。"""
        sys.path.insert(0, str(_REPO))
        from tools.wcag_contrast import _canvas, collect_groups, contrast

        for g in collect_groups():
            icon = g["--app-primary-icon"]
            card = g["--app-bg-card"]
            canvas = _canvas(g)
            assert contrast(icon, card) >= 3.0, (g["theme"], g["mode"], "card", card)
            assert contrast(icon, canvas) >= 3.0, (
                g["theme"],
                g["mode"],
                "canvas",
                canvas,
            )

    def test_text_levels_reach_aa(self):
        """亮/暗两级文字（text / dim / muted）对所在画布与卡片底均 ≥ 4.5:1。"""
        sys.path.insert(0, str(_REPO))
        from tools.wcag_contrast import AA, _canvas, collect_groups, contrast

        for g in collect_groups():
            card = g["--app-bg-card"]
            canvas = _canvas(g)
            for key in ("--app-text", "--app-text-dim", "--app-text-muted"):
                assert contrast(g[key], card) >= AA, (
                    g["theme"],
                    g["mode"],
                    key,
                    "card",
                )
                assert contrast(g[key], canvas) >= AA, (
                    g["theme"],
                    g["mode"],
                    key,
                    "canvas",
                )

    def test_sidebar_and_active_pill_reach_aa(self):
        """侧栏选中态是浅 pill + 深字：选中文字对 pill 底、侧栏普通文字对侧栏底均 ≥ 4.5:1。

        7 套主题 × 明暗共 14 组。pill 底色 = `--app-nav-active-bg`
        （color-mix(in srgb, var(--app-primary) 24%, var(--app-bg-sidebar-start))），
        侧栏底 = `--app-bg-sidebar-start`；两者由 tools/wcag_contrast.py 解成 hex 后算对比度。
        后续改 pill 比例或侧栏底色时，这两条会先红。
        """
        sys.path.insert(0, str(_REPO))
        from tools.wcag_contrast import (
            AA,
            _active_pill,
            _sidebar,
            collect_groups,
            contrast,
        )

        for g in collect_groups():
            text = g["--app-text"]
            muted = g["--app-text-muted"]
            sidebar = _sidebar(g)
            pill = _active_pill(g)
            assert contrast(text, pill) >= AA, (
                g["theme"],
                g["mode"],
                "active pill",
                pill,
                round(contrast(text, pill), 3),
            )
            assert contrast(text, sidebar) >= AA, (
                g["theme"],
                g["mode"],
                "sidebar text",
                sidebar,
                round(contrast(text, sidebar), 3),
            )
            assert contrast(muted, sidebar) >= AA, (
                g["theme"],
                g["mode"],
                "sidebar muted",
                sidebar,
                round(contrast(muted, sidebar), 3),
            )


class TestMacrosExist:
    def test_all_macros_defined(self):
        """_macros/ui.html 的 8 个宏齐全（card_header 等 7 个 + stats_card）。"""
        ui = (_REPO / "templates/_macros/ui.html").read_text(encoding="utf-8")
        for m in (
            "card_header",
            "stats_card",
            "filter_card",
            "pagination",
            "loading_state",
            "empty_state",
            "icon",
            "modal",
        ):
            assert f"macro {m}(" in ui, m

    def test_macros_have_expected_parameters(self):
        """commit 9 / 11 落地的槽位参数不能被删掉（调用方都在用）。"""
        ui = (_REPO / "templates/_macros/ui.html").read_text(encoding="utf-8")
        assert 'actions=""' in ui
        assert 'head_extra=""' in ui
        assert 'head_wrapper_class=""' in ui
        assert 'extra_head=""' in ui
        # 宏本身带 ARIA，不必每个调用点手写
        assert 'aria-labelledby="{{ title_id }}"' in ui
        assert 'aria-modal="true"' in ui


class TestA11yStaticScan:
    def test_no_bare_outline_none(self):
        """组件样式表里不再用 outline: none 抹掉焦点轮廓。

        states.css 里 main:focus 保留一处（skip-link 聚焦主内容时不画框）；
        Bootstrap 自带样式不算手写样式表。
        """
        for css in (
            "components.css",
            "pages.css",
            "dashboard.css",
            "records-detail.css",
            "effects.css",
            "theme-base.css",
            "states.css",
        ):
            text = (_REPO / "static/css" / css).read_text(encoding="utf-8")
            if css == "states.css":
                hits = [
                    line.strip()
                    for line in text.splitlines()
                    if "outline: none" in line
                ]
                # 只允许出现在 main:focus 规则块里
                assert len(hits) <= 1, hits
                if hits:
                    block = text.split("main:focus,", 1)[1].split("}", 1)[0]
                    assert "outline: none" in block
            else:
                assert "outline: none" not in text, css

    def test_all_modals_have_aria_labelledby(self):
        """所有 Bootstrap 模态框根节点都要有 aria-labelledby，且指向的 id 在同一文件内存在。

        只认根节点：class 里含独立的 `modal` 且不含 `modal-dialog` / `modal-content` /
        `modal-header` / `modal-body` / `modal-footer` / `modal-title` 等子元素类。
        """
        sub = re.compile(
            r"\bmodal-(?:dialog|content|header|body|footer|title|backdrop)\b"
        )
        roots = 0
        for path in sorted(_templates().rglob("*.html")):
            html = path.read_text(encoding="utf-8")
            for tag in re.findall(r"<div\b[^>]*>", html, flags=re.S):
                cls = re.search(r'class="([^"]*)"', tag, flags=re.S)
                if not cls:
                    continue
                classes = cls.group(1).split()
                if "modal" not in classes or sub.search(cls.group(1)):
                    continue
                roots += 1
                m = re.search(r'aria-labelledby="([^"]+)"', tag, flags=re.S)
                assert m, f"{path.name}: modal 根节点缺 aria-labelledby -> {tag[:120]}"
                label_id = m.group(1)
                id_ref = "{{ title_id }}" if "{{" in label_id else label_id
                if id_ref == "{{ title_id }}":
                    continue
                assert f'id="{id_ref}"' in html, (
                    f"{path.name}: aria-labelledby 指向不存在的 id {id_ref}"
                )
                assert 'aria-modal="true"' in tag, (
                    f"{path.name}: modal 根节点缺 aria-modal -> {tag[:120]}"
                )
        # 22 处模态框根节点：21 份页面 / 局部模板里的手写根节点（含制作地区人工纠正弹窗 _region_overrides_modal.html）+ 1 份 _macros/ui.html 的 modal 骨架。
        # 旧的备份 / 恢复 / 清理弹窗移除后由还原点导出导入弹窗接替；新增弹窗忘写 aria-labelledby 时上面的断言先拦，这里兜底防误删。
        assert roots == 22, roots

    def test_skip_link_and_main_ids(self):
        """base.html 与 login.html 都有 skip-link 与 main#mainContent tabindex=-1。"""
        for name in ("base.html", "login.html"):
            html = (_templates() / name).read_text(encoding="utf-8")
            assert 'href="#mainContent"' in html, name
            assert 'id="mainContent"' in html, name
            assert 'tabindex="-1"' in html, name
            assert html.count('id="mainContent"') == 1, name

    def test_decorative_icons_are_aria_hidden(self):
        """模板里 <i class="bi ..."> 装饰图标都标了 aria-hidden（或所在的纯图标按钮有 aria-label）。"""
        missing = []
        # title="..." 里的 ">" 会提前结束按 "<i ...>" 粗切的匹配，先挪走再判
        title_attr = re.compile(r'title="[^"]*"')
        for path in sorted(_templates().rglob("*.html")):
            if path.name == "ui.html":
                continue
            html = title_attr.sub('title=""', path.read_text(encoding="utf-8"))
            for tag in re.findall(r"<i\b[^>]*>", html, flags=re.S):
                if 'class="bi' not in tag:
                    continue
                if "aria-hidden" in tag:
                    continue
                missing.append((path.name, tag[:80]))
        assert not missing, missing[:5]

    def test_app_select_has_listbox_role(self):
        js = (_REPO / "static/js/app-select.js").read_text(encoding="utf-8")
        assert 'role="listbox"' in js or '"listbox"' in js
        assert 'role="option"' in js
        assert "aria-activedescendant" in js
        assert 'role="combobox"' in js or '"combobox"' in js
        for key in ("ArrowDown", "ArrowUp", "Home", "End", "Enter", "Escape"):
            assert f'"{key}"' in js, key

    def test_dashboard_cards_have_keyboard_handling(self):
        """仪表板编辑态卡片有键盘等价操作与 aria-live 播报。"""
        js = (_REPO / "static/js/dashboard-cards.js").read_text(encoding="utf-8")
        assert "onCardKeydown" in js
        assert "onGripKeydown" in js
        assert "onResizeKeydown" in js
        assert "aria-live" in js
        assert "HEIGHT_STEP" in js
        for key in (
            "ArrowLeft",
            "ArrowRight",
            "ArrowUp",
            "ArrowDown",
            "Home",
            "End",
            "Enter",
            "Escape",
        ):
            assert f"'{key}'" in js, key

    def test_focus_visible_styles_exist(self):
        css = (_REPO / "static/css/states.css").read_text(encoding="utf-8")
        assert ":focus-visible" in css
        assert "var(--app-border-focus" in css


class TestStaticScriptLoading:
    """页面脚本继续 defer 化并只在实际使用页加载（与 TestPageScriptLoading 口径一致）。"""

    @staticmethod
    def _template(name: str) -> str:
        return (_templates() / name).read_text(encoding="utf-8")

    @staticmethod
    def _srcs(html: str) -> list[str]:
        return re.findall(r'<script\b[^>]*\bsrc="([^"]+)"', html)

    def test_base_common_scripts_are_all_deferred(self):
        base = self._template("base.html")
        marker = "{% if request.url.path.endswith('/dashboard') %}"
        assert base.count(marker) == 1
        dashboard_block = base.split(marker, 1)[1].split("{% endif %}", 1)[0]
        before, remainder = base.split(marker, 1)
        common = before + remainder.split("{% endif %}", 1)[1]
        for tag in re.findall(r"<script\b[^>]*\bsrc=\"[^\"]+\"[^>]*>", common):
            assert "defer" in tag, tag
        for name in (
            "version-release.js",
            "upgrade.js",
            "chart.js",
            "table-utils.js",
            "records-detail.js",
        ):
            assert f"/static/js/{name}" not in common, name
            assert f"/static/js/{name}" in dashboard_block, name

    def test_page_scripts_are_deferred_and_external(self):
        for path in sorted(_templates().rglob("*.html")):
            if path.name in ("base.html", "ui.html"):
                continue
            html = path.read_text(encoding="utf-8")
            for tag in re.findall(r"<script\b[^>]*\bsrc=\"[^\"]+\"[^>]*>", html):
                assert "defer" in tag, (path.name, tag)
            # 内联 <script> 只允许这几类：theme 防闪烁、dashboard 初始化数据、
            # trakt 授权页给父窗口的 postMessage（独立小页面，没有别的脚本）
            inline = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
            if path.name == "dashboard.html":
                assert inline, "dashboard 应保留初始化数据内联脚本"
            for block in inline:
                assert len(block.strip().splitlines()) <= 300, path.name
                allowed = (
                    "__DASHBOARD_DATA__" in block
                    or "localStorage.getItem('app-theme')" in block
                    or "__APP_BASE_PATH__" in block
                    or "postMessage" in block
                )
                assert allowed, (path.name, block[:80])

    def test_config_page_loads_config_modules_in_order(self):
        html = self._template("config.html")
        srcs = self._srcs(html)
        modules = [
            "common.js",
            "oauth.js",
            "accounts.js",
            "webhook.js",
            "llm.js",
            "summary.js",
            "notification.js",
        ]
        order = [
            next(i for i, src in enumerate(srcs) if f"/static/js/config/{name}" in src)
            for name in modules
        ]
        assert order == sorted(order), order
        for name in modules:
            assert sum(f"/static/js/config/{name}" in src for src in srcs) == 1, name

    def test_login_page_does_not_load_heavy_scripts(self):
        html = self._template("login.html")
        srcs = " ".join(self._srcs(html))
        for name in (
            "chart.js",
            "records-detail.js",
            "dashboard-cards.js",
            "app-select.js",
        ):
            assert name not in srcs, name
