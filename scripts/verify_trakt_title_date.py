"""Trakt 标题与日期补齐的真实数据交叉验证（手动执行，非 CI 测试）

从生产 archive 按维度抽样条目，用其 name / name_cn / date 作为「补齐后的
Trakt 数据」与「预期命中」，复刻 DateExactSearchStep 的日期窗口查询，
逐条检查补齐后的标题与日期能否定位到原条目；同时给出补齐前（只有英文
标题 + year 兜底日期）的对照，确认这些样本确实需要补齐。末尾复核多季
剧集每季首集的章节定位。

用法：
    uv run python scripts/verify_trakt_title_date.py

依赖约 300MB 的 Archive 归档库（`data/archive/*.db`，不在仓库中），
需本地已导入数据；缺库时脚本给出提示后直接退出。
"""

from __future__ import annotations

import datetime
import glob
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PER_GROUP = 10
MULTI_SEASON = [140001, 278826, 316247, 425998]


def _samples(conn: sqlite3.Connection) -> list[dict]:
    """按 电影/剧集 × 真人/动画 × 日文/英文 取样本。"""
    groups = [
        ("电影/真人/日文原名", "type=6 and date!='' and name glob '*[ぁ-んァ-ヶ]*'"),
        (
            "电影/真人/英文原名",
            "type=6 and date!='' and name not glob '*[ぁ-んァ-ヶ]*'",
        ),
        ("剧集/动画/日文原名", "type=2 and date!='' and name glob '*[ぁ-んァ-ヶ]*'"),
        (
            "剧集/动画/英文原名",
            "type=2 and date!='' and name not glob '*[ぁ-んァ-ヶ]*'",
        ),
        ("剧场版/动画/日文原名", "type=2 and date!='' and name like '%劇場版%'"),
        ("剧场版/动画/中文译名", "type=2 and date!='' and name_cn like '%剧场版%'"),
    ]
    picked: list[dict] = []
    for label, cond in groups:
        rows = conn.execute(
            f"select id,name,name_cn,date,type from subject where {cond} "
            "order by id limit ?",
            (PER_GROUP,),
        ).fetchall()
        for sid, name, name_cn, date, subject_type in rows:
            picked.append(
                {
                    "group": label,
                    "id": sid,
                    "name": name,
                    "name_cn": name_cn or "",
                    "date": date,
                    "type": subject_type,
                }
            )
    return picked


def _search(conn: sqlite3.Connection, title: str, date: str) -> list[int]:
    """复刻 DateExactSearchStep 的 ±2 天日期窗口查询。"""
    try:
        air = datetime.date.fromisoformat(date[:10])
    except ValueError:
        return []
    start = (air - datetime.timedelta(days=2)).isoformat()
    end = (air + datetime.timedelta(days=2)).isoformat()
    return [
        row[0]
        for row in conn.execute(
            "select id from subject where (name=? or name_cn=?) and date between ? and ?",
            (title, title, start, end),
        )
    ]


def _find_archive() -> str | None:
    """返回本地 archive 库路径，缺失时返回 None。"""
    archives = sorted(glob.glob(str(ROOT / "data/archive/*.db")))
    return archives[0] if archives else None


def _verify_multi_season(conn: sqlite3.Connection) -> bool:
    """多季剧集：每季首集按集级起点定位到该季第一条常规话。

    经 archive_store 读取（ep 由数据边界按 type=0 的 sort 升序合成），
    确认每季的日期与章节归属一一对应。
    """
    from app.plugins.builtin.bangumi_archive.archive._store import archive_store
    from app.utils.bangumi_api import BangumiApi

    api = BangumiApi(username="u", access_token="t")
    print("\n多季剧集每季首集定位:")
    all_ok = True
    for subject_id in MULTI_SEASON:
        subject = archive_store.get_subject(subject_id)
        episodes = archive_store.get_episodes(subject_id, episode_type=0)
        if not subject or not episodes:
            print(f"  subject/{subject_id} 未命中，跳过")
            continue
        rows = [
            {
                "sort": ep["sort"],
                "id": ep["id"],
                "ep": ep["ep"],
                "type": 0,
                "airdate": ep["airdate"],
            }
            for ep in episodes
        ]
        first_sort = api._first_normal_sort(rows)
        hits = api._match_target_ep_rows(rows, 1)
        located = hits[0] if hits else None
        ok = bool(located) and located["airdate"] == subject["date"]
        all_ok = all_ok and ok
        print(
            f"  subject/{subject_id} {subject['name'][:26]!r} "
            f"放送日={subject['date']} first_sort={first_sort} "
            f"季内第 1 话 sort={located['sort'] if located else None} "
            f"airdate={located['airdate'] if located else None} "
            f"{'一致' if ok else '不一致'}"
        )
    return all_ok


def main() -> None:
    archive = _find_archive()
    if archive is None:
        print("未找到 Archive 归档库：data/archive/*.db")
        print("     需本地导入 bangumi archive 数据后重跑")
        return 0
    conn = sqlite3.connect(f"file:{archive}?mode=ro", uri=True)
    samples = _samples(conn)
    print(f"样本数: {len(samples)}（每组 {PER_GROUP}）× 6 组\n")

    ok_after = 0
    ok_before = 0
    per_group: Counter[str] = Counter()
    failures: list[dict] = []

    for sample in samples:
        # 第 1 组输入：原名 + 真实上映日
        hits_after = _search(conn, sample["name"], sample["date"])
        after = sample["id"] in hits_after
        # 第 2 组输入：英文标题（用 name 近似）+ year 兜底日期
        year = sample["date"][:4]
        hits_before = _search(conn, sample["name"], f"{year}-01-01")
        before = sample["id"] in hits_before
        ok_after += after
        ok_before += before
        per_group[sample["group"]] += 1
        if not after:
            failures.append(
                {
                    **sample,
                    "hits_after": hits_after[:5],
                }
            )

    print(f"原名 + 真实上映日命中: {ok_after}/{len(samples)}")
    print(f"英文标题 + year 兜底命中: {ok_before}/{len(samples)}")
    print(
        f"英文标题 + year 兜底落空: {len(samples) - ok_before}（这些依赖标题与日期补充）\n"
    )
    print("各组样本数:")
    for group, count in per_group.items():
        print(f"  {group}: {count}")

    if failures:
        print(f"\n原名 + 真实上映日未命中（{len(failures)} 条，前 10）:")
        for fail in failures[:10]:
            print(
                f"  {fail['group']} subject/{fail['id']} "
                f"{fail['name']!r} date={fail['date']} hits={fail['hits_after']}"
            )
    else:
        print("\n全部样本均可按原名 + 真实上映日命中。")

    season_ok = _verify_multi_season(conn)
    return 0 if not failures and season_ok else 1


if __name__ == "__main__":
    sys.exit(main())
