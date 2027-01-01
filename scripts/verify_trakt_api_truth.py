"""用真实 Trakt API 与 Bangumi 数据交叉验证标题与日期

按 电影/剧集 × 真人/动画 × 原语言 收集代表性作品，真实请求 Trakt API 取得
标题（含 ja/zh 翻译）与日期（电影 released、剧集每季首集 first_aired），
再与 Bangumi 侧条目比对：

- 标题：Trakt 的原语言标题或中文译名能否在 Bangumi 定位到同一条目；
- 日期：Trakt 的 released / first_aired 与 Bangumi 条目放送日相差多少天。

日期计入三档：完全一致、相差 1 天（深夜番与时区）、相差 2 天以内
（同步流程的日期窗口为 ±2 天）。

用法：
    uv run python scripts/verify_trakt_api_truth.py --client-id <Trakt Client ID>
    uv run python scripts/verify_trakt_api_truth.py --client-id <ID> \
        --bgm-api-base https://example.com/bgm/v0

只读公开数据：Trakt 侧仅需 Client ID（trakt-api-key），不涉及账号数据。
"""

from __future__ import annotations

import argparse
import datetime
import json
import sqlite3
import sys
import time
from difflib import SequenceMatcher
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# (媒体, 名称, 年份)；年份用于排除 Trakt 搜索的错配结果
CATALOG: dict[str, list[tuple[str, str, int]]] = {
    "电影/动画": [
        ("movie", "Spirited Away", 2001),
        ("movie", "Your Name", 2016),
        ("movie", "A Silent Voice", 2016),
        ("movie", "Weathering with You", 2019),
        ("movie", "Suzume", 2022),
        ("movie", "Demon Slayer: Mugen Train", 2020),
        ("movie", "Jujutsu Kaisen 0", 2021),
        ("movie", "The Boy and the Heron", 2023),
        ("movie", "Ghost in the Shell", 1995),
        ("movie", "Perfect Blue", 1997),
        ("movie", "Wolf Children", 2012),
        ("movie", "Akira", 1988),
    ],
    "电影/真人/英语": [
        ("movie", "Inception", 2010),
        ("movie", "Interstellar", 2014),
        ("movie", "The Dark Knight", 2008),
        ("movie", "Oppenheimer", 2023),
        ("movie", "Dune", 2021),
        ("movie", "The Matrix", 1999),
        ("movie", "Gladiator", 2000),
        ("movie", "Titanic", 1997),
        ("movie", "The Godfather", 1972),
        ("movie", "Fight Club", 1999),
        ("movie", "Whiplash", 2014),
        ("movie", "Mad Max: Fury Road", 2015),
    ],
    "电影/真人/非英语": [
        ("movie", "Parasite", 2019),
        ("movie", "Seven Samurai", 1954),
        ("movie", "Amelie", 2001),
        ("movie", "Life Is Beautiful", 1997),
        ("movie", "Cinema Paradiso", 1988),
        ("movie", "The Intouchables", 2011),
        ("movie", "City of God", 2002),
        ("movie", "Pan's Labyrinth", 2006),
        ("movie", "Memories of Murder", 2003),
        ("movie", "The Handmaiden", 2016),
        ("movie", "Rashomon", 1950),
        ("movie", "Train to Busan", 2016),
    ],
    "剧集/动画": [
        ("show", "Re:ZERO", 2016),
        ("show", "Attack on Titan", 2013),
        ("show", "Frieren", 2023),
        ("show", "Demon Slayer", 2019),
        ("show", "Jujutsu Kaisen", 2020),
        ("show", "Steins;Gate", 2011),
        ("show", "Fullmetal Alchemist: Brotherhood", 2009),
        ("show", "Cowboy Bebop", 1998),
        ("show", "Vinland Saga", 2019),
        ("show", "Mob Psycho 100", 2016),
        ("show", "Chainsaw Man", 2022),
        ("show", "Spy x Family", 2022),
    ],
    "剧集/真人/英语": [
        ("show", "Breaking Bad", 2008),
        ("show", "The Wire", 2002),
        ("show", "The Sopranos", 1999),
        ("show", "Game of Thrones", 2011),
        ("show", "The Office", 2005),
        ("show", "Friends", 1994),
        ("show", "Stranger Things", 2016),
        ("show", "The Crown", 2016),
        ("show", "Succession", 2018),
        ("show", "Better Call Saul", 2015),
        ("show", "Lost", 2004),
        ("show", "Sherlock", 2010),
    ],
    "剧集/真人/非英语": [
        ("show", "Dark", 2017),
        ("show", "Money Heist", 2017),
        ("show", "Lupin", 2021),
        ("show", "Squid Game", 2021),
        ("show", "My Brilliant Friend", 2018),
        ("show", "3%", 2016),
        ("show", "Borgen", 2010),
        ("show", "Rita", 2012),
        ("show", "The Rain", 2018),
        ("show", "Cable Girls", 2017),
        ("show", "Elite", 2018),
        ("show", "Biohackers", 2020),
    ],
}

MULTI_SEASON = [
    ("show", "Stranger Things", 2016),
    ("show", "The Crown", 2016),
    ("show", "Better Call Saul", 2015),
    ("show", "Sherlock", 2010),
]


class Trakt:
    """最小化的 Trakt 公开数据客户端。"""

    def __init__(self, client_id: str) -> None:
        self.base = "https://api.trakt.tv"
        self._client = httpx.Client(
            headers={
                "trakt-api-version": "2",
                "trakt-api-key": client_id,
                "Content-Type": "application/json",
                "User-Agent": "Bangumi-syncer/verification",
            },
            timeout=30,
        )

    def get(self, path: str, params: dict | None = None) -> object:
        for attempt in range(3):
            try:
                resp = self._client.get(f"{self.base}{path}", params=params or {})
                if resp.status_code != 200:
                    return None
                return resp.json()
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(1.5)
        return None

    def close(self) -> None:
        self._client.close()


class Bangumi:
    """Bangumi 搜索（走配置的代理，缺省官方域名）。"""

    def __init__(self, api_base: str) -> None:
        self.base = api_base.rstrip("/")
        self._client = httpx.Client(
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Bangumi-syncer/verification",
            },
            timeout=30,
        )

    def search(self, keyword: str, subject_type: int) -> list[dict]:
        try:
            resp = self._client.post(
                f"{self.base}/search/subjects",
                json={"keyword": keyword, "filter": {"type": [subject_type]}},
            )
            if resp.status_code != 200:
                return []
            return resp.json().get("data") or []
        except Exception:
            return []

    def close(self) -> None:
        self._client.close()


def _pick(rows: list[dict], key: str, name: str, year: int) -> dict | None:
    """从搜索结果中选出标题与年份都匹配的一项。"""
    best: tuple[float, dict] | None = None
    for row in rows:
        item = row.get(key) or {}
        title = item.get("title") or ""
        score = SequenceMatcher(None, title.lower(), name.lower()).ratio()
        same_year = abs(int(item.get("year") or 0) - year) <= 1
        if score < 0.5 or not same_year:
            continue
        if best is None or score > best[0]:
            best = (score, item)
    return best[1] if best else None


def _trakt_find(trakt: Trakt, media: str, name: str, year: int) -> dict | None:
    kind = "movie" if media == "movie" else "show"
    rows = trakt.get(f"/search/{kind}", {"query": name, "limit": 8}) or []
    return _pick(rows, kind, name, year)


def _detail(trakt: Trakt, media: str, trakt_id: int) -> dict:
    path = f"/movies/{trakt_id}" if media == "movie" else f"/shows/{trakt_id}"
    return trakt.get(path, {"extended": "full"}) or {}


def _translations(trakt: Trakt, media: str, trakt_id: int) -> dict[str, str]:
    kind = "movies" if media == "movie" else "shows"
    rows = trakt.get(f"/{kind}/{trakt_id}/translations") or []
    titles: dict[str, str] = {}
    for row in rows:
        lang, title = row.get("language"), row.get("title")
        if lang and title and lang not in titles:
            titles[lang] = title
    return titles


def _is_anime(genres: list[str]) -> bool:
    return "anime" in {g.lower() for g in genres or []}


def _season_first_aired(trakt: Trakt, show_id: int, season: int) -> str | None:
    rows = (
        trakt.get(f"/shows/{show_id}/seasons/{season}/episodes", {"extended": "full"})
        or []
    )
    normal = sorted(
        (r for r in rows if (r.get("number") or 0) > 0), key=lambda r: r["number"]
    )
    if not normal:
        return None
    return (normal[0].get("first_aired") or "")[:10] or None


def _search_seasons(trakt: Trakt, show_id: int) -> list[int]:
    rows = trakt.get(f"/shows/{show_id}/seasons") or []
    return sorted({r.get("number") for r in rows if (r.get("number") or 0) > 0})


def _archive_dates(title: str) -> tuple[str, str]:
    """在 Archive 里按条目名查 (name, date)。"""
    archives = sorted((ROOT / "data/archive").glob("*.db"))
    if not archives:
        return "", ""
    conn = sqlite3.connect(f"file:{archives[0]}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "select name, date from subject where name = ? or name_cn = ? "
            "order by id limit 1",
            (title, title),
        ).fetchone()
    finally:
        conn.close()
    return (row[0], row[1]) if row else ("", "")


def _pick_bgm(hits: list[dict], expected_year: int) -> dict | None:
    """Bangumi 搜索结果按年份筛选，避免同名作品误配。"""
    for row in hits:
        date = (row.get("date") or "")[:4]
        if date.isdigit() and abs(int(date) - expected_year) <= 1:
            return row
    return None


def _day_diff(trakt_date: str, bgm_date: str) -> int | None:
    """两个 YYYY-MM-DD 相差的天数，任一为空返回 None。"""
    try:
        a = datetime.date.fromisoformat(trakt_date[:10])
        b = datetime.date.fromisoformat(bgm_date[:10])
    except (ValueError, TypeError):
        return None
    return abs((a - b).days)


def _iter_manual(trakt: Trakt):
    """按内置片单取样：Trakt 搜索定位后取详情与翻译。"""
    for group, entries in CATALOG.items():
        for media, name, year in entries:
            found = _trakt_find(trakt, media, name, year)
            if not found:
                print(f"  [跳过] {group} {name}：Trakt 未找到匹配")
                continue
            trakt_id = (found.get("ids") or {}).get("trakt")
            detail = _detail(trakt, media, int(trakt_id))
            translations = _translations(trakt, media, int(trakt_id))
            yield group, media, name, detail, translations


# (分组, 榜单路径, 附加过滤, 媒体键)；按国家/类型取近期热门，避免依赖人工选片
_HISTORY_YEARS = "2000-2015"

DYNAMIC_SPECS = [
    ("电影/动画", "movies", {"genres": "anime", "years": _HISTORY_YEARS}, "movie"),
    ("剧集/动画", "shows", {"genres": "anime", "years": _HISTORY_YEARS}, "show"),
    ("电影/真人/英语", "movies", {"countries": "us", "years": _HISTORY_YEARS}, "movie"),
    ("剧集/真人/英语", "shows", {"countries": "us", "years": _HISTORY_YEARS}, "show"),
    (
        "电影/真人/非英语",
        "movies",
        {"countries": "kr", "years": _HISTORY_YEARS},
        "movie",
    ),
    (
        "电影/真人/非英语",
        "movies",
        {"countries": "fr", "years": _HISTORY_YEARS},
        "movie",
    ),
    ("剧集/真人/非英语", "shows", {"countries": "kr", "years": _HISTORY_YEARS}, "show"),
    ("剧集/真人/非英语", "shows", {"countries": "es", "years": _HISTORY_YEARS}, "show"),
]


def _iter_dynamic(trakt: Trakt, per_group: int):
    """从 Trakt 历史榜按类型/国家取样：榜单条目自带完整详情，只需补翻译。"""
    for group, kind, extra, media in DYNAMIC_SPECS:
        rows = (
            trakt.get(
                f"/{kind}/watched",
                {"limit": per_group * 3, "extended": "full", **extra},
            )
            or []
        )
        # 取榜单后段，避开最热门的少数作品
        for row in rows[per_group : per_group * 2]:
            detail = row.get(media) or {}
            trakt_id = (detail.get("ids") or {}).get("trakt")
            if not trakt_id:
                continue
            translations = _translations(trakt, media, int(trakt_id))
            yield group, media, detail.get("title") or "", detail, translations


def main() -> int:
    parser = argparse.ArgumentParser(description="真实 Trakt × Bangumi 交叉验证")
    parser.add_argument("--client-id", required=True, help="Trakt Client ID")
    parser.add_argument(
        "--bgm-api-base",
        default="https://api.bgm.tv/v0",
        help="Bangumi API 根地址（可填配置里的代理 + /v0）",
    )
    parser.add_argument("--limit-per-group", type=int, default=10)
    parser.add_argument(
        "--source",
        choices=("manual", "popular"),
        default="manual",
        help="manual 用内置片单；popular 用 Trakt 周榜动态取样",
    )
    args = parser.parse_args()

    from app.plugins.builtin.bangumi_data.data import bangumi_data

    trakt = Trakt(args.client_id)
    bangumi = Bangumi(args.bgm_api_base)

    located_ok = 0
    total = 0
    exact = within1 = within2 = 0
    rows_out: list[dict] = []

    sampler = (
        _iter_manual(trakt)
        if args.source == "manual"
        else _iter_dynamic(trakt, args.limit_per_group)
    )
    group_counts: dict[str, int] = {}
    for group, media, name, detail, translations in sampler:
        # 每组取满即停；分类复核不通过的样本不占名额
        if group_counts.get(group, 0) >= args.limit_per_group:
            continue
        tmdb_id = (detail.get("ids") or {}).get("tmdb")
        genres = detail.get("genres") or []
        if group.endswith("动画") and not _is_anime(genres):
            print(f"  [跳过] {group} {name}：Trakt genres 非动画")
            continue
        if "/真人/" in group and _is_anime(genres):
            print(f"  [跳过] {group} {name}：Trakt genres 为动画")
            continue

        language = detail.get("language")
        original = translations.get(language) or detail.get("title") or ""
        zh = translations.get("zh") or ""
        trakt_date = (
            (detail.get("released") or "")[:10]
            if media == "movie"
            else (detail.get("first_aired") or "")[:10]
        )

        local_title = (
            bangumi_data.get_title_by_tmdb_id(f"movie/{tmdb_id}")
            if media == "movie"
            else bangumi_data.get_title_by_tmdb_id(f"tv/{tmdb_id}")
        )
        bgm_title = ""
        bgm_date = ""
        if local_title:
            bgm_title, bgm_date = _archive_dates(local_title)
        else:
            subject_type = 2 if _is_anime(genres) else 6
            expected_year = int(detail.get("year") or 0)
            if trakt_date[:4].isdigit():
                expected_year = int(trakt_date[:4])
            located = None
            for keyword in (original, zh):
                if not keyword:
                    continue
                hits = bangumi.search(keyword, subject_type)
                time.sleep(1.1)
                located = _pick_bgm(hits, expected_year)
                if located:
                    break
            if located:
                bgm_title = located.get("name") or ""
                bgm_date = (located.get("date") or "")[:10]

        group_counts[group] = group_counts.get(group, 0) + 1
        total += 1
        if bgm_title:
            located_ok += 1
        diff = _day_diff(trakt_date, bgm_date)
        if diff == 0:
            exact += 1
        if diff is not None and diff <= 1:
            within1 += 1
        if diff is not None and diff <= 2:
            within2 += 1
        rows_out.append(
            {
                "group": group,
                "name": name,
                "trakt_id": (detail.get("ids") or {}).get("trakt"),
                "language": language,
                "trakt_title": detail.get("title"),
                "original_title": original,
                "zh_title": zh,
                "trakt_date": trakt_date,
                "bgm_title": bgm_title,
                "bgm_date": bgm_date,
                "day_diff": diff,
            }
        )
        print(
            f"  [{group}] {name} lang={language} trakt={trakt_date} "
            f"bgm={bgm_title!r} bgm_date={bgm_date} 差={diff}天"
        )

    print(f"\n标题定位: {located_ok}/{total}")
    print(f"日期完全一致: {exact}/{total}")
    print(f"日期相差 ≤1 天: {within1}/{total}")
    print(f"日期相差 ≤2 天（同步窗口）: {within2}/{total}")

    print("\n多季剧集：Trakt 每季首集 first_aired 与 Bangumi 分季条目")
    for media, name, year in MULTI_SEASON:
        found = _trakt_find(trakt, media, name, year)
        if not found:
            continue
        trakt_id = int((found.get("ids") or {}).get("trakt"))
        tmdb_id = (found.get("ids") or {}).get("tmdb")
        for season in _search_seasons(trakt, trakt_id):
            first = _season_first_aired(trakt, trakt_id, season)
            local = bangumi_data.get_title_by_tmdb_id(f"tv/{tmdb_id}", season=season)
            bgm_name, bgm_date = ("", "")
            if local:
                bgm_name, bgm_date = _archive_dates(local)
            print(
                f"  {name} S{season}: trakt={first} bangumi={bgm_name!r} "
                f"({bgm_date}) 差={_day_diff(first or '', bgm_date)}天"
            )

    trakt.close()
    bangumi.close()
    out = ROOT / "trakt_api_truth_result.json"
    out.write_text(json.dumps(rows_out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细已写入 {out}")

    mismatched = [r for r in rows_out if r["day_diff"] is None or r["day_diff"] > 2]
    if mismatched:
        print(f"日期超出 ±2 天或无法比对 {len(mismatched)} 条（前 10）:")
        for item in mismatched[:10]:
            print(
                f"  {item['group']} {item['name']}: trakt={item['trakt_date']} "
                f"bgm={item['bgm_date']} ({item['bgm_title']!r})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
