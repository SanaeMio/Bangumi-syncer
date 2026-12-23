"""主题色对比度校验：7 主题 × 明暗 共 14 组，校验 on-primary / 主按钮白字 / primary-ink / 图标色达标。

判定标准：
- on-primary 对 --app-primary 与 --app-primary-hover ≥ 4.5:1（浅主题色实底上的前景，AA 正文）；
- --app-on-solid（白字）对 --app-primary-solid / --app-primary-solid-hover / 按下态背景 ≥ 4.5:1
  （主按钮 .btn-primary 逐主题定义的鲜亮实面色，悬停压暗 12%，按下再压暗 10%，AA 正文）；
- --app-primary-ink 对 --app-bg-card 与 --app-bg（画布）≥ 4.5:1（作正文/链接/标签文字）；
- --app-primary-icon 对 --app-bg-card 与 --app-bg ≥ 3.0:1（纯图形/图标，WCAG 1.4.11）；
- 亮色与暗色的三级文字（text / dim / muted）对所在画布与卡片底 ≥ 4.5:1。

用法：python tools/wcag_contrast.py
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_THEME_CSS = _REPO / "static/css/theme-base.css"

# 判定标准：AA 正文/图标文字 4.5:1；纯图形（图标）3:1
AA = 4.5
GRAPHIC = 3.0

# 主按钮按下态：theme-base.css 里 .btn-primary:active 用
# color-mix(in srgb, var(--app-primary-solid-hover) 90%, #000)。
SOLID_ACTIVE_MIX = 0.90
ON_SOLID = "#ffffff"


def _channel(c: float) -> float:
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _lum(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def mix_srgb(a: str, b: str, pct_a: float) -> str:
    """color-mix(in srgb, a pct_a%, b) 的等价计算（逐通道线性插值）。"""
    ha, hb = a.lstrip("#"), b.lstrip("#")
    out = []
    for i in (0, 2, 4):
        ca, cb = int(ha[i : i + 2], 16), int(hb[i : i + 2], 16)
        out.append(round(ca * pct_a + cb * (1 - pct_a)))
    return "#{:02x}{:02x}{:02x}".format(*out)


def _top_level_blocks(css: str) -> list[tuple[str, str]]:
    """按大括号配平切出每个顶层 (选择器原文, 块体)；忽略注释。"""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    blocks: list[tuple[str, str]] = []
    i = 0
    while True:
        open_at = css.find("{", i)
        if open_at < 0:
            break
        depth, j = 1, open_at + 1
        while j < len(css) and depth:
            depth += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
        blocks.append(
            (css[i:open_at].strip().strip(";}").strip(), css[open_at + 1 : j - 1])
        )
        i = j
    return blocks


def _blocks(css: str) -> dict[str, dict[str, str]]:
    """把 theme-base.css 解析成 {规范化选择器: {变量名: 值}}。"""
    result: dict[str, dict[str, str]] = {}

    def add(selector: str, body: str) -> None:
        for part in selector.split(","):
            color = re.search(r'\[data-color(?:=["\']?([\w-]+)["\']?)?\]', part)
            dark = re.search(r'\[data-theme=["\']?dark["\']?\]', part)
            key = ""
            if part.strip() == ":root":
                key = ":root"
            elif dark or color:
                if dark:
                    key += '[data-theme="dark"]'
                if color:
                    name = color.group(1)
                    key += f'[data-color="{name}"]' if name else "[data-color]"
            else:
                continue
            decls = dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", body))
            result.setdefault(key, {}).update({k: v.strip() for k, v in decls.items()})

    def walk(text: str) -> None:
        for selector, body in _top_level_blocks(text):
            if selector.startswith("@"):
                walk(body)
            else:
                add(selector, body)

    walk(css)
    return result


def _hex(value: str) -> str | None:
    raw = value.strip()
    m = re.fullmatch(r"#([0-9a-fA-F]{6})", raw)
    if m:
        return m.group(0).lower()
    m = re.fullmatch(r"#([0-9a-fA-F]{3})", raw)
    if m:
        return "#" + "".join(ch * 2 for ch in m.group(1).lower())
    return None


def collect_groups() -> list[dict[str, str]]:
    """返回 14 组：7 个 [data-color] 亮色 + 7 个 [data-theme="dark"][data-color] 暗色。"""
    css = _THEME_CSS.read_text(encoding="utf-8")
    blocks = _blocks(css)
    root = blocks.get(":root", {})
    dark = blocks.get('[data-theme="dark"]', {})
    groups: list[dict[str, str]] = []
    for selector, decls in blocks.items():
        name = re.fullmatch(r'\[data-color="([\w-]+)"\]', selector)
        if name:
            groups.append({"theme": name.group(1), "mode": "light", **decls})
        name = re.fullmatch(r'\[data-theme="dark"\]\[data-color="([\w-]+)"\]', selector)
        if name:
            groups.append({"theme": name.group(1), "mode": "dark", **decls})
    for g in groups:
        for key in (
            "--app-bg",
            "--app-bg-card",
            "--app-text",
            "--app-text-muted",
            "--app-text-dim",
            "--app-bg-sidebar-start",
            "--app-nav-active-bg",
            "--app-primary-solid",
            "--app-primary-solid-hover",
            "--app-on-solid",
        ):
            if key not in g:
                for source in (dark if g["mode"] == "dark" else {}, root):
                    if key in source:
                        g[key] = source[key]
                        break
                if key in ("--app-bg", "--app-bg-card"):
                    g.setdefault(key, "#ffffff")
    return groups


def _resolve(value: str, group: dict[str, str], depth: int = 0) -> str:
    """把 color-mix / var() / #rrggbb 解成可算对比度的 #rrggbb。"""
    raw = value.strip()
    if depth > 8:
        return "#ffffff"
    hex_only = _hex(raw)
    if hex_only:
        return hex_only
    var = re.fullmatch(r"var\((--[\w-]+)\)", raw)
    if var:
        token = group.get(var.group(1))
        if not token:
            return "#ffffff"
        return _resolve(token, group, depth + 1)
    mix = re.fullmatch(
        r"color-mix\(in srgb,\s*(.+?)\s+(\d+(?:\.\d+)?)%,\s*(.+)\)",
        raw,
        re.S,
    )
    if mix:
        first = _resolve(mix.group(1), group, depth + 1)
        second = _resolve(mix.group(3), group, depth + 1)
        return mix_srgb(first, second, float(mix.group(2)) / 100)
    return "#ffffff"


def _canvas(group: dict[str, str]) -> str:
    """--app-bg 可能是 color-mix(in srgb, #ffffff 93%, var(--app-primary))。"""
    return _resolve(group.get("--app-bg", ""), group)


def _sidebar(group: dict[str, str]) -> str:
    """侧栏底色（--app-bg-sidebar-start），亮暗均是白/主题混色或 hex。"""
    return _resolve(group.get("--app-bg-sidebar-start", ""), group)


def _active_pill(group: dict[str, str]) -> str:
    """侧栏选中 pill 底色（--app-nav-active-bg = 主题色混入侧栏浅面）。"""
    return _resolve(group.get("--app-nav-active-bg", ""), group)


def _solid_states(group: dict[str, str]) -> tuple[str, str, str]:
    """主按钮常态 / 悬停 / 按下背景：逐主题解析 --app-primary-solid 及其派生态。"""
    solid = _resolve(group.get("--app-primary-solid", ""), group)
    hover = _resolve(group.get("--app-primary-solid-hover", ""), group)
    active = mix_srgb(hover, "#000000", SOLID_ACTIVE_MIX)
    return solid, hover, active


def check() -> list[tuple[str, str, str, float]]:
    """返回不达标的 (theme, mode, role, ratio)；空列表 = 全部达标。"""
    failures: list[tuple[str, str, str, float]] = []
    for g in collect_groups():
        primary = _hex(g.get("--app-primary", ""))
        hover = _hex(g.get("--app-primary-hover", "")) or primary
        on_primary = _hex(g.get("--app-on-primary", ""))
        ink = _hex(g.get("--app-primary-ink", ""))
        icon = _hex(g.get("--app-primary-icon", ""))
        card = _hex(g.get("--app-bg-card", "")) or "#ffffff"
        canvas = _canvas(g)
        sidebar = _sidebar(g)
        pill = _active_pill(g)
        text = _hex(g.get("--app-text", ""))
        muted = _hex(g.get("--app-text-muted", ""))
        dim = _hex(g.get("--app-text-dim", ""))
        if not (primary and on_primary and ink and icon and text and muted and dim):
            failures.append((g["theme"], g["mode"], "missing-token", 0.0))
            continue
        on_solid = _resolve(g.get("--app-on-solid", ON_SOLID), g)
        solid, solid_hover, solid_active = _solid_states(g)
        for role, fg, bg, threshold in (
            ("on-primary vs primary", on_primary, primary, AA),
            ("on-primary vs hover", on_primary, hover, AA),
            ("on-solid vs primary-solid", on_solid, solid, AA),
            ("on-solid vs primary-solid-hover", on_solid, solid_hover, AA),
            ("on-solid vs primary-solid-active", on_solid, solid_active, AA),
            ("ink vs bg-card", ink, card, AA),
            ("ink vs bg", ink, canvas, AA),
            ("icon vs bg-card", icon, card, GRAPHIC),
            ("icon vs bg", icon, canvas, GRAPHIC),
            ("text vs bg-card", text, card, AA),
            ("text vs bg", text, canvas, AA),
            ("dim vs bg-card", dim, card, AA),
            ("dim vs bg", dim, canvas, AA),
            ("muted vs bg-card", muted, card, AA),
            ("muted vs bg", muted, canvas, AA),
            ("text vs sidebar", text, sidebar, AA),
            ("muted vs sidebar", muted, sidebar, AA),
            ("text vs active-pill", text, pill, AA),
        ):
            ratio = contrast(fg, bg)
            if ratio < threshold:
                failures.append((g["theme"], g["mode"], role, round(ratio, 3)))
    return failures


if __name__ == "__main__":
    groups = collect_groups()
    print(f"groups: {len(groups)}")
    for g in groups:
        primary = _hex(g.get("--app-primary", "")) or "#000000"
        hover = _hex(g.get("--app-primary-hover", "")) or primary
        on_primary = _hex(g.get("--app-on-primary", "")) or "#000000"
        ink = _hex(g.get("--app-primary-ink", "")) or "#000000"
        icon = _hex(g.get("--app-primary-icon", "")) or "#000000"
        text = _hex(g.get("--app-text", "")) or "#000000"
        muted = _hex(g.get("--app-text-muted", "")) or "#000000"
        dim = _hex(g.get("--app-text-dim", "")) or "#000000"
        card = _hex(g.get("--app-bg-card", "")) or "#ffffff"
        canvas = _canvas(g)
        sidebar = _sidebar(g)
        solid, solid_hover, solid_active = _solid_states(g)
        print(
            f"{g['theme']}/{g['mode']}: on-primary vs primary {contrast(on_primary, primary):.3f} / "
            f"vs hover {contrast(on_primary, hover):.3f}; on-solid vs solid "
            f"{contrast(ON_SOLID, solid):.3f} / vs hover {contrast(ON_SOLID, solid_hover):.3f} / "
            f"vs active {contrast(ON_SOLID, solid_active):.3f}; ink vs card "
            f"{contrast(ink, card):.3f} / vs bg {contrast(ink, canvas):.3f}; icon vs card "
            f"{contrast(icon, card):.3f} / vs bg {contrast(icon, canvas):.3f}; "
            f"text/dim/muted vs card {contrast(text, card):.2f}/{contrast(dim, card):.2f}/"
            f"{contrast(muted, card):.2f}; sidebar text/muted "
            f"{contrast(text, sidebar):.2f}/{contrast(muted, sidebar):.2f}; active pill "
            f"{_active_pill(g)} text {contrast(text, _active_pill(g)):.2f}"
        )
    bad = check()
    print(
        "全部达标" if not bad else "\n".join(f"{t}/{m} {r}: {v}" for t, m, r, v in bad)
    )
