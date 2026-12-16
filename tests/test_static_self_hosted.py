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
