"""制作地区识别与过滤模块（纯函数、零网络依赖）。

将动画（type=2）与三次元（type=6）条目归一化到 5 个标准地区桶：
- ``jp``：日本
- ``cn``：中国/华语（含中国大陆、中国香港、中国台湾）
- ``western``：欧美（北美、欧洲、澳新等）
- ``kr``：韩国
- ``other``：其他地区

识别顺序（由高到低，命中即返回）：
0. ``manual_override``：用户手工纠正（O(1) 最高优先级）
1. ``meta_tags`` + ``platform``：Bangumi 官方公共标签与三次元地区分类
2. ``infobox``：结构化国家/地区与语言字段（wiki 原串先做子串预检，跳过无用解析）
3. ``source_country`` / ``source_language``：源端权威 ISO 代码（如 Trakt）
4. ``name`` 强脚本 + ``bangumi_data_lang``：假名/谚文/泰文/西里尔等（不把拉丁文当欧美）
5. 用户 ``tags`` 前 20 项精确白名单 + ``infobox`` 制作/播出线索
6. 冷门纯汉字原名简体专属字兜底（非 CP932 且属 GB2312 → ``cn``）

无法识别时返回空集合（``source="unknown"``），过滤判定默认放行（Fail-Open），
避免误杀冷门英文名日本动画。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from app.plugins.builtin.bangumi_archive.archive._wiki_parser import parse_infobox

VALID_REGIONS: tuple[str, ...] = ("jp", "cn", "western", "kr", "other")
VALID_REGION_SET: frozenset[str] = frozenset(VALID_REGIONS)

REGION_LABELS: dict[str, str] = {
    "jp": "日本",
    "cn": "中国/华语",
    "western": "欧美",
    "kr": "韩国",
    "other": "其他",
}

# Layer 1 / Layer 2：Bangumi 官方 meta_tags 与 infobox 国家/地区名映射
_COUNTRY_NAME_TO_REGION: dict[str, str] = {
    # jp
    "日本": "jp",
    "日剧": "jp",
    "日漫": "jp",
    "日影": "jp",
    "日本动画": "jp",
    "日本电影": "jp",
    # cn
    "中国": "cn",
    "华语": "cn",
    "华语剧": "cn",
    "中国大陆": "cn",
    "大陆": "cn",
    "内地": "cn",
    "中国香港": "cn",
    "香港": "cn",
    "中国台湾": "cn",
    "台湾": "cn",
    "港剧": "cn",
    "台剧": "cn",
    "国产": "cn",
    "国漫": "cn",
    "国创": "cn",
    "国产动画": "cn",
    "中国动画": "cn",
    # western
    "欧美": "western",
    "欧美剧": "western",
    "欧美动画": "western",
    "美国": "western",
    "美剧": "western",
    "美漫": "western",
    "美国动画": "western",
    "英国": "western",
    "英剧": "western",
    "法国": "western",
    "法国动画": "western",
    "加拿大": "western",
    "德国": "western",
    "意大利": "western",
    "西班牙": "western",
    "捷克": "western",
    "波兰": "western",
    "瑞士": "western",
    "澳大利亚": "western",
    "新西兰": "western",
    "欧洲": "western",
    "比利时": "western",
    "荷兰": "western",
    "瑞典": "western",
    "挪威": "western",
    "丹麦": "western",
    "芬兰": "western",
    "爱尔兰": "western",
    "奥地利": "western",
    "葡萄牙": "western",
    # kr
    "韩国": "kr",
    "韩剧": "kr",
    "韩漫": "kr",
    "韩国动画": "kr",
    "韩国电影": "kr",
    # other
    "俄罗斯": "other",
    "苏联": "other",
    "马来西亚": "other",
    "泰国": "other",
    "泰剧": "other",
    "印度": "other",
    "新加坡": "other",
    "越南": "other",
    "菲律宾": "other",
    "印尼": "other",
    "印度尼西亚": "other",
    "南斯拉夫": "other",
    "巴西": "other",
    "墨西哥": "other",
    "阿根廷": "other",
}

_PLATFORM_TO_REGION: dict[str, str] = {
    "日剧": "jp",
    "欧美剧": "western",
    "华语剧": "cn",
}

# Layer 2：infobox 国家/地区与语言键
_INFOBOX_COUNTRY_KEYS: frozenset[str] = frozenset(
    {
        "国家/地区",
        "制片国家/地区",
        "国家",
        "地区",
        "首播国家",
        "首播地区",
        "产地",
    }
)
_INFOBOX_LANG_KEYS: frozenset[str] = frozenset({"语言", "对白语言"})
_INFOBOX_CLUE_KEYS: frozenset[str] = frozenset(
    {
        "官方网站",
        "动画制作",
        "製作",
        "制作",
        "出品",
        "出品方",
        "播放电视台",
        "播放平台",
        "网络播放",
        "制作进行",
        "放送开始",
        "上映年度",
    }
)
_INFOBOX_SPLIT_RE = re.compile(r"[/／、,，\s]+")
_INFOBOX_COUNTRY_PRECHECK = ("国家", "地区", "语言", "产地")
_INFOBOX_CLUE_PRECHECK = (
    "官方网站",
    "动画制作",
    "製作",
    "制作",
    "出品",
    "播放电视台",
    "播放平台",
    "网络播放",
    "放送开始",
    "上映年度",
)

_INFOBOX_LANG_TO_REGION: dict[str, str] = {
    "日语": "jp",
    "日文": "jp",
    "日本語": "jp",
    "中文": "cn",
    "汉语": "cn",
    "普通话": "cn",
    "国语": "cn",
    "粤语": "cn",
    "华语": "cn",
    "韩语": "kr",
    "朝鲜语": "kr",
    "英语": "western",
    "法语": "western",
    "德语": "western",
    "西班牙语": "western",
    "意大利语": "western",
    "俄语": "other",
    "泰语": "other",
}

# Layer 3：ISO 3166-1 alpha-2 / ISO 639-1
_WESTERN_COUNTRY_CODES: frozenset[str] = frozenset(
    {
        "us",
        "gb",
        "uk",
        "fr",
        "ca",
        "de",
        "it",
        "es",
        "au",
        "nz",
        "ie",
        "nl",
        "be",
        "ch",
        "at",
        "se",
        "no",
        "dk",
        "fi",
        "cz",
        "pl",
        "pt",
        "eu",
    }
)
_CN_COUNTRY_CODES: frozenset[str] = frozenset({"cn", "hk", "tw"})
_WESTERN_LANG_CODES: frozenset[str] = frozenset(
    {"en", "fr", "de", "es", "it", "pt", "nl", "sv", "da", "no", "fi", "pl", "cs"}
)
_ISO_2_RE = re.compile(r"^[a-z]{2}$")

# Layer 4：原名强脚本正则与 bangumi-data lang 映射
_KANA_RE = re.compile(r"[\u3041-\u3096\u30a1-\u30fa\u30fd-\u30fe\uff66-\uff9d]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
_THAI_RE = re.compile(r"[\u0e00-\u0e7f]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

_BD_LANG_TO_REGION: dict[str, str] = {
    "ja": "jp",
    "zh-hans": "cn",
    "zh-hant": "cn",
    "zh": "cn",
    "en": "western",
    "ko": "kr",
}

# Layer 5b：infobox 制作/播出线索
_JP_DOMAIN_RE = re.compile(r"\.jp(?:/|$|\?|#)", re.IGNORECASE)
_CN_DOMAIN_RE = re.compile(r"\.cn(?:/|$|\?|#)", re.IGNORECASE)
_PAREN_COUNTRY_RE = re.compile(r"[（(]([^（）()]{1,12})[)）]")

_JP_PRODUCTION_HINTS = (
    "製作委員会",
    "TOKYO MX",
    "AT-X",
    "BS11",
    "NHK",
    "MBS",
    "TBS",
    "ABC Animation",
    "ABCアニメーション",
    "朝日放送",
    "NBCUniversal",
    "NBCユニバーサル",
)
_CN_PRODUCTION_HINTS = (
    "哔哩哔哩",
    "bilibili",
    "腾讯视频",
    "优酷",
    "爱奇艺",
    "芒果TV",
    "央视",
    "CCTV",
    "上海美术电影制片厂",
    "玄机科技",
    "绘梦",
)
_WESTERN_PRODUCTION_HINTS = (
    "Adult Swim",
    "Cartoon Network",
    "HBO",
    "BBC",
    "Nickelodeon",
    "Comedy Central",
)
_KR_PRODUCTION_HINTS = ("KBS", "MBC", "SBS", "tvN", "JTBC", "OCN")


def _compile_hint_pattern(
    hint: str, *, case_insensitive: bool = False
) -> re.Pattern[str] | None:
    if hint.isascii() and len(hint) <= 4:
        flags = re.IGNORECASE if case_insensitive else 0
        return re.compile(rf"(?<![A-Za-z]){re.escape(hint)}(?![A-Za-z])", flags)
    return None


_HINT_REGEX_CACHE: dict[tuple[str, bool], re.Pattern[str] | None] = {
    (hint, False): _compile_hint_pattern(hint, case_insensitive=False)
    for hint in (
        *_JP_PRODUCTION_HINTS,
        *_WESTERN_PRODUCTION_HINTS,
        *_KR_PRODUCTION_HINTS,
    )
} | {
    (hint, True): _compile_hint_pattern(hint, case_insensitive=True)
    for hint in _CN_PRODUCTION_HINTS
}


def _matches_hint(
    text: str,
    hint: str,
    *,
    case_insensitive: bool = False,
    text_lower: str | None = None,
) -> bool:
    """匹配制作/播出线索；短 ASCII 缩写按字母边界匹配以避免子串误伤。"""
    pattern = _HINT_REGEX_CACHE.get((hint, case_insensitive))
    if pattern is not None:
        return bool(pattern.search(text))
    if case_insensitive:
        haystack = text_lower if text_lower is not None else text.lower()
        return hint.lower() in haystack
    return hint in text


@dataclass(frozen=True)
class RegionDetectionResult:
    """地区识别结果。"""

    regions: frozenset[str]
    source: str
    evidence: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        ordered = [r for r in VALID_REGIONS if r in self.regions]
        return {
            "regions": ordered,
            "region_labels": [REGION_LABELS[r] for r in ordered],
            "source": self.source,
            "evidence": list(self.evidence),
        }


@dataclass(frozen=True)
class RegionFilterDecision:
    """地区过滤判定结论。"""

    allowed: bool
    reason: str
    detected: RegionDetectionResult
    exempted: bool = False


def parse_allowed_regions(raw: Any) -> list[str]:
    """解析允许同步的地区列表。

    支持逗号分隔字符串（兼容中英文逗号）或 list/tuple/set/frozenset。
    过滤非法项、去重并按 ``VALID_REGIONS`` 顺序排序；
    空或全选 5 类时均归一化为 ``[]``（等价于不过滤）。
    """
    if raw is None:
        return []
    tokens: Iterable[Any]
    if isinstance(raw, str):
        normalized = raw.replace("，", ",").strip()
        if not normalized:
            return []
        tokens = normalized.split(",")
    elif isinstance(raw, (list, tuple, set, frozenset)):
        tokens = raw
    else:
        return []

    selected: set[str] = set()
    for token in tokens:
        code = str(token or "").strip().lower()
        if code in VALID_REGION_SET:
            selected.add(code)

    if not selected or len(selected) == len(VALID_REGIONS):
        return []
    return [r for r in VALID_REGIONS if r in selected]


def format_allowed_regions(regions: Iterable[str]) -> str:
    """将地区集合序列化为 INI 逗号串（空或全选返回空串）。"""
    parsed = parse_allowed_regions(list(regions) if regions is not None else [])
    return ",".join(parsed)


def format_region_names(regions: Iterable[str]) -> str:
    """按固定顺序把地区代码转为中文名称拼接。"""
    region_set = set(regions or ())
    names = [REGION_LABELS[r] for r in VALID_REGIONS if r in region_set]
    return "、".join(names)


def _country_code_to_region(code: str | None) -> str | None:
    c = (code or "").strip().lower()
    if not _ISO_2_RE.match(c):
        return None
    if c == "jp":
        return "jp"
    if c in _CN_COUNTRY_CODES:
        return "cn"
    if c == "kr":
        return "kr"
    if c in _WESTERN_COUNTRY_CODES:
        return "western"
    return "other"


def _language_code_to_region(code: str | None) -> str | None:
    c = (code or "").strip().lower()
    if not c:
        return None
    base = c.split("-", 1)[0]
    if not _ISO_2_RE.match(base):
        return None
    if base == "ja":
        return "jp"
    if base == "zh":
        return "cn"
    if base == "ko":
        return "kr"
    if base in _WESTERN_LANG_CODES:
        return "western"
    return "other"


def _bd_lang_to_region(lang: str | None) -> str | None:
    normalized = (lang or "").strip().lower()
    if not normalized:
        return None
    return _BD_LANG_TO_REGION.get(normalized) or _language_code_to_region(normalized)


def _extract_infobox_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for entry in value:
            if isinstance(entry, dict):
                text = entry.get("v")
                if isinstance(text, str) and text:
                    parts.append(text)
            elif isinstance(entry, str) and entry:
                parts.append(entry)
        return " ".join(parts)
    return ""


def _parse_subject_infobox(
    raw_infobox: Any,
    *,
    precheck_keywords: tuple[str, ...],
) -> list[dict[str, Any]]:
    """按需解析 subject.infobox；对 Archive wiki 原串先做关键字预检以跳过无效解析。"""
    if isinstance(raw_infobox, list):
        return [entry for entry in raw_infobox if isinstance(entry, dict)]
    if isinstance(raw_infobox, str) and raw_infobox:
        if any(k in raw_infobox for k in precheck_keywords):
            return parse_infobox(raw_infobox)
    return []


def project_subject_for_region(subject: dict[str, Any] | None) -> dict[str, Any]:
    """裁剪条目字典为仅包含地区识别与展示所需字段的轻量快照（适合放入匹配缓存）。"""
    if not isinstance(subject, dict):
        return {}
    projected: dict[str, Any] = {}
    for key in ("id", "type", "platform", "name", "name_cn"):
        if key in subject and subject[key] not in (None, ""):
            projected[key] = subject[key]
    meta_tags = subject.get("meta_tags")
    if isinstance(meta_tags, list) and meta_tags:
        projected["meta_tags"] = [str(t) for t in meta_tags if t]
    tags = subject.get("tags")
    if isinstance(tags, list) and tags:
        compact_tags: list[str] = []
        for t in tags[:20]:
            name = t.get("name") if isinstance(t, dict) else t
            if isinstance(name, str) and name.strip():
                compact_tags.append(name.strip())
        if compact_tags:
            projected["tags"] = compact_tags
    raw_infobox = subject.get("infobox")
    if isinstance(raw_infobox, list):
        keep_keys = _INFOBOX_COUNTRY_KEYS | _INFOBOX_LANG_KEYS | _INFOBOX_CLUE_KEYS
        kept = [
            entry
            for entry in raw_infobox
            if isinstance(entry, dict)
            and str(entry.get("key") or "").strip() in keep_keys
        ]
        if kept:
            projected["infobox"] = kept
    elif isinstance(raw_infobox, str) and raw_infobox:
        l1_resolved = (
            any(
                t.strip() in _COUNTRY_NAME_TO_REGION
                for t in projected.get("meta_tags", ())
            )
            or str(projected.get("platform") or "").strip() in _PLATFORM_TO_REGION
        )
        if not l1_resolved and any(
            k in raw_infobox for k in _INFOBOX_COUNTRY_PRECHECK + _INFOBOX_CLUE_PRECHECK
        ):
            keep_keys = _INFOBOX_COUNTRY_KEYS | _INFOBOX_LANG_KEYS | _INFOBOX_CLUE_KEYS
            kept = [
                entry
                for entry in parse_infobox(raw_infobox)
                if isinstance(entry, dict)
                and str(entry.get("key") or "").strip() in keep_keys
            ]
            if kept:
                projected["infobox"] = kept
    return projected


@lru_cache(maxsize=4096)
def _is_simplified_cn_only_char(ch: str) -> bool:
    """判断单个汉字是否「不存在于日文 CP932 且属于简体常用 GB2312」。"""
    try:
        ch.encode("cp932")
        return False
    except UnicodeEncodeError:
        pass
    try:
        ch.encode("gb2312")
        return True
    except UnicodeEncodeError:
        return False


def _detect_from_infobox_country(
    items: list[dict[str, Any]],
) -> RegionDetectionResult | None:
    country_regions: set[str] = set()
    country_evidence: list[str] = []
    lang_regions: set[str] = set()
    lang_evidence: list[str] = []

    for entry in items:
        key = str(entry.get("key") or "").strip()
        if not key:
            continue
        if key in _INFOBOX_COUNTRY_KEYS:
            val = _extract_infobox_text(entry.get("value"))
            for token in _INFOBOX_SPLIT_RE.split(val):
                token = token.strip()
                region = _COUNTRY_NAME_TO_REGION.get(token)
                if region:
                    country_regions.add(region)
                    country_evidence.append(f"{key}:{token}")
        elif key in _INFOBOX_LANG_KEYS and not country_regions:
            val = _extract_infobox_text(entry.get("value"))
            for token in _INFOBOX_SPLIT_RE.split(val):
                token = token.strip()
                region = _INFOBOX_LANG_TO_REGION.get(token)
                if region:
                    lang_regions.add(region)
                    lang_evidence.append(f"{key}:{token}")

    if country_regions:
        return RegionDetectionResult(
            regions=frozenset(country_regions),
            source="infobox_country",
            evidence=tuple(dict.fromkeys(country_evidence)),
        )
    if lang_regions:
        return RegionDetectionResult(
            regions=frozenset(lang_regions),
            source="infobox_language",
            evidence=tuple(dict.fromkeys(lang_evidence)),
        )
    return None


def _detect_from_infobox_clues(
    items: list[dict[str, Any]],
) -> RegionDetectionResult | None:
    regions: set[str] = set()
    evidence: list[str] = []

    for entry in items:
        key = str(entry.get("key") or "").strip()
        if key not in _INFOBOX_CLUE_KEYS:
            continue
        val = _extract_infobox_text(entry.get("value"))
        if not val:
            continue
        if key == "官方网站":
            if _JP_DOMAIN_RE.search(val):
                regions.add("jp")
                evidence.append("官方网站:.jp")
            elif _CN_DOMAIN_RE.search(val):
                regions.add("cn")
                evidence.append("官方网站:.cn")
        elif key in ("放送开始", "上映年度"):
            for m in _PAREN_COUNTRY_RE.finditer(val):
                token = m.group(1).strip()
                region = _COUNTRY_NAME_TO_REGION.get(token)
                if region:
                    regions.add(region)
                    evidence.append(f"{key}:{token}")
        else:
            if _KANA_RE.search(val) or any(
                _matches_hint(val, h) for h in _JP_PRODUCTION_HINTS
            ):
                regions.add("jp")
                evidence.append(f"{key}:jp_hint")
            if _HANGUL_RE.search(val) or any(
                _matches_hint(val, h) for h in _KR_PRODUCTION_HINTS
            ):
                regions.add("kr")
                evidence.append(f"{key}:kr_hint")
            val_lower = val.lower()
            if any(
                _matches_hint(val, h, case_insensitive=True, text_lower=val_lower)
                for h in _CN_PRODUCTION_HINTS
            ):
                regions.add("cn")
                evidence.append(f"{key}:cn_hint")
            if any(_matches_hint(val, h) for h in _WESTERN_PRODUCTION_HINTS):
                regions.add("western")
                evidence.append(f"{key}:western_hint")

    if regions:
        return RegionDetectionResult(
            regions=frozenset(regions),
            source="infobox_clues",
            evidence=tuple(dict.fromkeys(evidence)),
        )
    return None


def detect_subject_regions(
    subject: dict[str, Any] | None = None,
    *,
    manual_override: str | None = None,
    source_country: str | None = None,
    source_language: str | None = None,
    bangumi_data_lang: str | None = None,
) -> RegionDetectionResult:
    """按 7 层优先级识别条目的制作地区集合。"""
    # Layer 0：用户手动纠正（最高优先级）
    override = (manual_override or "").strip().lower()
    if override in VALID_REGION_SET:
        return RegionDetectionResult(
            regions=frozenset({override}),
            source="manual_override",
            evidence=(override,),
        )

    subj = subject if isinstance(subject, dict) else {}

    # Layer 1：Bangumi meta_tags + platform
    l1_regions: set[str] = set()
    l1_evidence: list[str] = []
    meta_tags = subj.get("meta_tags")
    if isinstance(meta_tags, list):
        for tag in meta_tags:
            tag_str = str(tag or "").strip()
            region = _COUNTRY_NAME_TO_REGION.get(tag_str)
            if region:
                l1_regions.add(region)
                l1_evidence.append(f"meta_tags:{tag_str}")
    platform = str(subj.get("platform") or "").strip()
    plat_region = _PLATFORM_TO_REGION.get(platform)
    if plat_region:
        l1_regions.add(plat_region)
        l1_evidence.append(f"platform:{platform}")
    if l1_regions:
        return RegionDetectionResult(
            regions=frozenset(l1_regions),
            source="meta_tags",
            evidence=tuple(dict.fromkeys(l1_evidence)),
        )

    # Layer 2：Bangumi infobox 结构化国家/地区与语言（带 wiki 原串预检短路）
    raw_infobox = subj.get("infobox")
    infobox_items: list[dict[str, Any]] | None = None
    if isinstance(raw_infobox, list):
        infobox_items = [e for e in raw_infobox if isinstance(e, dict)]
    elif isinstance(raw_infobox, str) and raw_infobox:
        if any(k in raw_infobox for k in _INFOBOX_COUNTRY_PRECHECK):
            infobox_items = parse_infobox(raw_infobox)
    if infobox_items:
        l2 = _detect_from_infobox_country(infobox_items)
        if l2 is not None:
            return l2

    # Layer 3：源端权威 ISO 国家/语言代码（如 Trakt）
    src_country_region = _country_code_to_region(source_country)
    if src_country_region:
        return RegionDetectionResult(
            regions=frozenset({src_country_region}),
            source="source_country",
            evidence=(f"country:{str(source_country).strip().lower()}",),
        )
    src_lang_region = _language_code_to_region(source_language)
    if src_lang_region:
        return RegionDetectionResult(
            regions=frozenset({src_lang_region}),
            source="source_language",
            evidence=(f"language:{str(source_language).strip().lower()}",),
        )

    # Layer 4：条目原名强脚本 + bangumi-data lang（不把纯拉丁字符当欧美）
    name = str(subj.get("name") or "").strip()
    if name:
        if _KANA_RE.search(name):
            return RegionDetectionResult(
                regions=frozenset({"jp"}),
                source="name_script",
                evidence=("kana",),
            )
        if _HANGUL_RE.search(name):
            return RegionDetectionResult(
                regions=frozenset({"kr"}),
                source="name_script",
                evidence=("hangul",),
            )
        if _THAI_RE.search(name):
            return RegionDetectionResult(
                regions=frozenset({"other"}),
                source="name_script",
                evidence=("thai",),
            )
        if _CYRILLIC_RE.search(name):
            return RegionDetectionResult(
                regions=frozenset({"other"}),
                source="name_script",
                evidence=("cyrillic",),
            )

    bd_region = _bd_lang_to_region(bangumi_data_lang)
    if bd_region:
        return RegionDetectionResult(
            regions=frozenset({bd_region}),
            source="bangumi_data_lang",
            evidence=(f"lang:{str(bangumi_data_lang).strip()}",),
        )

    # Layer 5a：用户 tags 前 20 项精确白名单（严禁子串匹配）
    tags = subj.get("tags")
    if isinstance(tags, list) and tags:
        tag_regions: set[str] = set()
        tag_evidence: list[str] = []
        for entry in tags[:20]:
            tag_name = entry.get("name") if isinstance(entry, dict) else entry
            if not isinstance(tag_name, str):
                continue
            cleaned = tag_name.strip()
            region = _COUNTRY_NAME_TO_REGION.get(cleaned)
            if region:
                tag_regions.add(region)
                tag_evidence.append(f"tags:{cleaned}")
        if tag_regions:
            return RegionDetectionResult(
                regions=frozenset(tag_regions),
                source="user_tags",
                evidence=tuple(dict.fromkeys(tag_evidence)),
            )

    # Layer 5b：infobox 制作/播出线索（复用已解析的 infobox_items，否则仅在命中线索词时解析）
    if infobox_items is None:
        infobox_items = _parse_subject_infobox(
            raw_infobox, precheck_keywords=_INFOBOX_CLUE_PRECHECK
        )
    if infobox_items:
        l5b = _detect_from_infobox_clues(infobox_items)
        if l5b is not None:
            return l5b

    # Layer 6：冷门纯汉字原名简体专属字兜底（CP932 不存在 且 GB2312 存在 → cn）
    if name:
        cjk_chars = _CJK_RE.findall(name)
        if cjk_chars:
            matched_chars = [ch for ch in cjk_chars if _is_simplified_cn_only_char(ch)]
            if matched_chars:
                uniq = "".join(dict.fromkeys(matched_chars))[:6]
                return RegionDetectionResult(
                    regions=frozenset({"cn"}),
                    source="name_simplified_hanzi",
                    evidence=(f"hanzi:{uniq}",),
                )

    return RegionDetectionResult(regions=frozenset(), source="unknown", evidence=())


def evaluate_region_filter(
    allowed_regions: Collection[str],
    detected: RegionDetectionResult,
    *,
    custom_mapping_exempt: bool = False,
) -> RegionFilterDecision:
    """判定条目是否允许通过制作地区过滤。"""
    allowed_list = parse_allowed_regions(list(allowed_regions))
    if not allowed_list:
        return RegionFilterDecision(allowed=True, reason="", detected=detected)
    if custom_mapping_exempt:
        return RegionFilterDecision(
            allowed=True,
            reason="命中自定义映射，豁免制作地区过滤",
            detected=detected,
            exempted=True,
        )
    if not detected.regions:
        return RegionFilterDecision(
            allowed=True,
            reason="无法识别制作地区，默认放行",
            detected=detected,
        )
    allowed_set = set(allowed_list)
    if detected.regions & allowed_set:
        return RegionFilterDecision(allowed=True, reason="", detected=detected)

    detected_labels = format_region_names(detected.regions)
    allowed_labels = format_region_names(allowed_list)
    return RegionFilterDecision(
        allowed=False,
        reason=f"制作地区（{detected_labels}）不在允许范围（{allowed_labels}）内，跳过同步",
        detected=detected,
    )
