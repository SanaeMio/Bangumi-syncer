"""静态资源自托管扫描：页面与样式不引外部 CDN 的字体 / 脚本 / 图标。

仓库里的第三方库（bootstrap、bootstrap-icons、chart.js）都是本地文件，
不依赖任何外部域名；模板里的文档链接（<a href="https://...">）是用户可点的
跳转，不是资源加载，不在扫描范围内。
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_TEMPLATES = _REPO / "templates"
_STATIC = _REPO / "static"

# 第三方 vendor 文件：压缩产物，引用的是库内部字符串，不在扫描范围
_VENDOR = {
    "static/css/bootstrap.min.css",
    "static/css/bootstrap-icons.css",
    "static/js/bootstrap.bundle.min.js",
    "static/js/chart.js",
}

# 资源加载写法：只有 <link href> / <img src> / <script src> 三类标签与 CSS 的 url()/@import
_RESOURCE_PATTERNS = (
    re.compile(r"<link\b[^>]*\bhref=\"\s*(?:https?:)?//", re.I | re.S),
    re.compile(r"<img\b[^>]*\bsrc=\"\s*(?:https?:)?//", re.I | re.S),
    re.compile(r"<script\b[^>]*\bsrc=\"\s*(?:https?:)?//", re.I | re.S),
    re.compile(r"@import\s+(?:url\()?\s*[\"']?\s*(?:https?:)?//", re.I),
    re.compile(r"url\(\s*[\"']?\s*(?:https?:)?//", re.I),
)

# 扫描范围：模板、手写 CSS、手写 JS（含 config / trakt 子目录）
_SCAN_GLOBS = (
    (_TEMPLATES, "**/*.html"),
    (_STATIC / "css", "*.css"),
    (_STATIC / "js", "*.js"),
    (_STATIC / "js" / "config", "*.js"),
    (_STATIC / "js" / "trakt", "*.js"),
)

# 图标字体 / 脚本 CDN 域名关键字（在模板与手写静态文件里 0 命中）
_CDN_DOMAINS = (
    "cdn.",
    "fonts.googleapis",
    "unpkg",
    "jsdelivr",
    "bootcdn",
    "staticfile",
)

# 显式白名单：templates/config/_bangumi_data.html 第 69 行的数据源地址 placeholder
# 是给用户填「bangumi-data 数据源 URL」的示例提示，不是页面加载的静态资源。
_ALLOWED_UNPKG_PLACEHOLDER = "https://unpkg.com/bangumi-data@0.3/dist/data.json"


def _iter_scan_files():
    for root, pattern in _SCAN_GLOBS:
        for path in sorted(root.glob(pattern)):
            rel = path.relative_to(_REPO).as_posix()
            if rel in _VENDOR:
                continue
            yield rel, path


def _text(rel: str, path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if rel == "templates/config/_bangumi_data.html":
        text = text.replace(_ALLOWED_UNPKG_PLACEHOLDER, "")
    return text


def test_no_external_static_asset_references():
    """模板与手写样式 / 脚本里不出现「加载外部资源」的写法。

    允许相对路径 /static/...、data: URI、XML 命名空间字符串（http://www.w3.org/2000/svg）、
    纯文本里的帮助链接与 <a href> 跳转。
    """
    offenders = []
    for rel, path in _iter_scan_files():
        text = _text(rel, path)
        for pattern in _RESOURCE_PATTERNS:
            for m in pattern.finditer(text):
                snippet = text[m.start() : m.start() + 120].replace("\n", " ")
                offenders.append((rel, pattern.pattern, snippet))
    assert not offenders, offenders[:10]


def test_no_icon_font_or_script_cdn_domains():
    """图标字体 / JS CDN 域名在模板与手写静态文件里 0 命中（白名单例外除外）。"""
    offenders = []
    for rel, path in _iter_scan_files():
        text = _text(rel, path)
        lower = text.lower()
        for domain in _CDN_DOMAINS:
            idx = lower.find(domain)
            if idx != -1:
                snippet = text[max(0, idx - 40) : idx + 80].replace("\n", " ")
                offenders.append((rel, domain, snippet))
    assert not offenders, offenders[:10]


def test_vendor_files_are_local():
    """vendor 清单里的文件都在仓库本地，路径写错时早点发现。"""
    for rel in _VENDOR:
        assert (_REPO / rel).is_file(), rel


def test_allowed_unpkg_placeholder_is_only_reference():
    """白名单只该出现一次：数据源地址输入框的 placeholder 提示。"""
    path = _REPO / "templates/config/_bangumi_data.html"
    text = path.read_text(encoding="utf-8")
    assert text.count(_ALLOWED_UNPKG_PLACEHOLDER) == 1
    assert f'placeholder="{_ALLOWED_UNPKG_PLACEHOLDER}"' in text


# 自托管字体全部为 SIL OFL 1.1 开源，放在 static/fonts/ 下并由 theme-base.css 顶部声明：
# - maple-mono：官方 v7.9 拉丁/符号子集，仅 400 / 600，用于 --app-font-mono；
# - noto-sans-sc：中日子集可变字重 wght 100–900，用于 --app-font-sans；
# - resource-han-rounded：Heavy 圆体固定标题文案子集，用于 --app-font-display。
_MAPLE_DIR = _STATIC / "fonts" / "maple-mono"
_MAPLE_WEIGHTS = {
    400: "MapleMono-Regular.woff2",
    600: "MapleMono-SemiBold.woff2",
}


def _font_faces() -> list[dict[str, str]]:
    """解析 theme-base.css 里的 @font-face 声明块，返回属性字典列表。"""
    css = (_STATIC / "css" / "theme-base.css").read_text(encoding="utf-8")
    faces = []
    idx = 0
    while True:
        start = css.find("@font-face", idx)
        if start == -1:
            break
        body = css[start:].split("{", 1)[1].split("}", 1)[0]
        props = {}
        for decl in body.split(";"):
            if ":" in decl:
                key, value = decl.split(":", 1)
                props[key.strip()] = value.strip()
        faces.append(props)
        idx = start + len("@font-face")
    return faces


def _face_for(family: str) -> dict[str, str]:
    faces = [f for f in _font_faces() if f.get("font-family") == f'"{family}"']
    assert len(faces) == 1, (family, faces)
    return faces[0]


def test_maple_mono_font_faces_are_self_hosted_woff2():
    """Maple Mono 等宽字体只保留 400 / 600 两个字重，相对路径指向拉丁子集文件存在。"""
    faces = [f for f in _font_faces() if f.get("font-family") == '"Maple Mono"']
    assert len(faces) == len(_MAPLE_WEIGHTS)
    seen_weights = set()
    for face in faces:
        weight = int(face["font-weight"])
        seen_weights.add(weight)
        assert face["font-style"] == "normal"
        assert face["font-display"] == "swap"
        src = face["src"]
        assert src.startswith('url("../fonts/maple-mono/')
        assert src.endswith('.woff2") format("woff2")')
        assert "http" not in src and "//" not in src.replace("../", "")
        filename = src.split('"')[1].rsplit("/", 1)[-1]
        assert filename == _MAPLE_WEIGHTS[weight]
        path = _MAPLE_DIR / filename
        assert path.is_file(), path
        # woff2 魔数 wOF2，防止塞进别的格式/空文件
        assert path.read_bytes()[:4] == b"wOF2", filename
        assert path.stat().st_size > 10 * 1024
    assert seen_weights == set(_MAPLE_WEIGHTS)


def test_noto_sans_sc_variable_is_self_hosted():
    """界面中文字体：Noto Sans SC Variable，wght 100–900，文件存在且带 OFL 许可。"""
    face = _face_for("Noto Sans SC Variable")
    assert face["font-weight"] == "100 900"
    assert face["font-style"] == "normal"
    assert face["font-display"] == "swap"
    assert face["src"].startswith('url("../fonts/noto-sans-sc/')
    assert face["src"].endswith('.woff2") format("woff2-variations")')
    filename = face["src"].split('"')[1].rsplit("/", 1)[-1]
    path = _STATIC / "fonts" / "noto-sans-sc" / filename
    assert path.is_file(), path
    assert path.read_bytes()[:4] == b"wOF2"
    assert path.stat().st_size > 1024 * 1024
    license_text = (_STATIC / "fonts" / "noto-sans-sc" / "OFL.txt").read_text(
        encoding="utf-8"
    )
    assert "SIL OPEN FONT LICENSE Version 1.1" in license_text


def test_resource_han_rounded_display_faces_are_self_hosted():
    """标题圆体：Resource Han Rounded 500 / 700 / 900 三档子集，文件存在且带 OFL 许可。"""
    faces = [
        f for f in _font_faces() if f.get("font-family") == '"Resource Han Rounded"'
    ]
    expected = {
        500: "ResourceHanRounded-Medium.woff2",
        700: "ResourceHanRounded-Bold.woff2",
        900: "ResourceHanRounded-Heavy.woff2",
    }
    assert len(faces) == len(expected)
    seen = {}
    for face in faces:
        weight = int(face["font-weight"])
        seen[weight] = face
        assert face["font-style"] == "normal"
        assert face["font-display"] == "swap"
        assert face["src"].startswith('url("../fonts/resource-han-rounded/')
        assert face["src"].endswith('.woff2") format("woff2")')
        filename = face["src"].split('"')[1].rsplit("/", 1)[-1]
        assert filename == expected[weight]
        path = _STATIC / "fonts" / "resource-han-rounded" / filename
        assert path.is_file(), path
        assert path.read_bytes()[:4] == b"wOF2"
        assert path.stat().st_size > 10 * 1024
    assert set(seen) == set(expected)
    license_text = (_STATIC / "fonts" / "resource-han-rounded" / "OFL.txt").read_text(
        encoding="utf-8"
    )
    assert "SIL OPEN FONT LICENSE Version 1.1" in license_text
    assert "Cyano Hao" in license_text


def test_maple_mono_license_shipped():
    """OFL 1.1 许可证随字体一起放在目录里。"""
    license_text = (_MAPLE_DIR / "OFL.txt").read_text(encoding="utf-8")
    assert "SIL OPEN FONT LICENSE Version 1.1" in license_text
    assert "Maple Mono Project Authors" in license_text


def test_app_font_tokens():
    """界面走 Noto Sans SC、标题走 Resource Han Rounded、等宽首选 Maple Mono。"""
    tokens = (_STATIC / "css" / "tokens.css").read_text(encoding="utf-8")
    sans = tokens.split("--app-font-sans:", 1)[1].split(";", 1)[0]
    assert sans.lstrip().startswith("ui-sans-serif")
    assert '"Noto Sans SC Variable"' in sans
    assert "sans-serif" in sans
    display = tokens.split("--app-font-display:", 1)[1].split(";", 1)[0]
    assert display.lstrip().startswith('"Resource Han Rounded"')
    mono = tokens.split("--app-font-mono:", 1)[1].split(";", 1)[0]
    assert mono.lstrip().startswith('"Maple Mono"')
    assert "monospace" in mono
    theme = (_STATIC / "css" / "theme-base.css").read_text(encoding="utf-8")
    assert "--bs-body-font-family: var(--app-font-sans);" in theme
    assert "--bs-font-monospace: var(--app-font-mono);" in theme


def test_global_body_font_uses_app_font_sans():
    """正文用 --app-font-sans，标题/导航/按钮/统计数字用 --app-font-display。"""
    theme = (_STATIC / "css" / "theme-base.css").read_text(encoding="utf-8")
    marker = (
        "body,\n.navbar,\n.sidebar,\n.form-control,\n.form-select {\n    font-family:"
    )
    assert marker in theme
    block = theme.split(marker, 1)[1].split(";", 1)[0]
    assert block.strip() == "var(--app-font-sans)"

    display_start = theme.index("h1,\nh2,\nh3,\nh4,\nh5,\nh6,")
    display_block = theme[display_start : theme.index("}", display_start)]
    for selector in (
        "h1,",
        "h6,",
        ".modal-title,",
        ".card-header-title,",
        ".card-title,",
        ".sidebar .nav-link,",
        ".app-mobile-navbar .nav-link,",
        ".btn,",
        ".badge,",
        ".stats-label,",
        "th",
    ):
        assert selector in display_block, selector
    stats_block = theme.split(".stats-value {", 1)[1].split("}", 1)[0]
    assert "font-family: var(--app-font-display);" in stats_block

    css_dir = _STATIC / "css"
    for name, selector in (
        ("theme-base.css", ".app-page-title"),
        ("pages.css", ".login-title"),
        ("effects.css", ".auth-result-title"),
    ):
        css = (css_dir / name).read_text(encoding="utf-8")
        body = css.split(selector + " {", 1)[1].split("}", 1)[0]
        assert "font-family: var(--app-font-display);" in body, (name, selector)
