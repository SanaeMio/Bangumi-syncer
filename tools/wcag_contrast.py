"""主题色对比度校验：7 主题 × 明暗 共 14 组，校验 on-primary / primary-ink 达标。

用法：python tools/wcag_contrast.py
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_THEME_CSS = _REPO / "static/css/theme-base.css"

# 判定标准：AA 正文/图标文字 4.5:1（装饰性图形可放宽到 3:1，本脚本只管文字）
AA = 4.5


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
    m = re.fullmatch(r"#([0-9a-fA-F]{6})", value.strip())
    return m.group(0).lower() if m else None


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
        for key in ("--app-bg", "--app-bg-card"):
            if key not in g:
                for source in (dark if g["mode"] == "dark" else {}, root):
                    if key in source:
                        g[key] = source[key]
                        break
                g.setdefault(key, "#ffffff")
    return groups


def _canvas(group: dict[str, str]) -> str:
    """--app-bg 可能是 color-mix(in srgb, #ffffff 95%, var(--app-primary))。"""
    raw = group.get("--app-bg", "")
    m = re.fullmatch(
        r"color-mix\(in srgb,\s*(#[0-9a-fA-F]{6})\s+(\d+(?:\.\d+)?)%,\s*var\(--app-primary\)\)",
        raw.strip(),
    )
    if m:
        return mix_srgb(m.group(1), group["--app-primary"], float(m.group(2)) / 100)
    return _hex(raw) or "#ffffff"


def check() -> list[tuple[str, str, str, float]]:
    """返回不达标的 (theme, mode, role, ratio)；空列表 = 全部达标。"""
    failures: list[tuple[str, str, str, float]] = []
    for g in collect_groups():
        primary = _hex(g.get("--app-primary", ""))
        hover = _hex(g.get("--app-primary-hover", "")) or primary
        on_primary = _hex(g.get("--app-on-primary", ""))
        ink = _hex(g.get("--app-primary-ink", ""))
        if not (primary and on_primary and ink):
            failures.append((g["theme"], g["mode"], "missing-token", 0.0))
            continue
        for role, fg, bg in (
            ("on-primary vs primary", on_primary, primary),
            ("on-primary vs hover", on_primary, hover),
            ("ink vs bg-card", ink, _hex(g.get("--app-bg-card", "")) or "#ffffff"),
            ("ink vs bg", ink, _canvas(g)),
        ):
            ratio = contrast(fg, bg)
            if ratio < AA:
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
        print(
            f"{g['theme']}/{g['mode']}: on-primary vs primary {contrast(on_primary, primary):.3f} / "
            f"vs hover {contrast(on_primary, hover):.3f}; ink vs card "
            f"{contrast(ink, _hex(g.get('--app-bg-card', '')) or '#ffffff'):.3f} / "
            f"vs bg {contrast(ink, _canvas(g)):.3f}"
        )
    bad = check()
    print(
        "全部达标" if not bad else "\n".join(f"{t}/{m} {r}: {v}" for t, m, r, v in bad)
    )
