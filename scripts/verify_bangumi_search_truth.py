"""用真实 Bangumi 搜索 API 交叉验证标题与日期

从生产 archive 按维度抽样条目，用条目的 name / date 构造搜索请求
（关键词 + air_date ±2 天窗口 + 条目类型），调用真实 `/v0/search/subjects`，
检查能否命中该条目本身；并对照「英文标题 + year 兜底日期」的窗口结果，
确认日期过粗时召回的是无关候选。

与本地 SQL 查询的区别：走真实搜索接口的关键词匹配与排序，反映同步流程
实际依赖的召回行为。

用法：
    uv run python scripts/verify_bangumi_search_truth.py

依赖约 300MB 的 Archive 归档库（`data/archive/*.db`，不在仓库中），
并需要可用的 Bangumi API（取 `config.ini` 的 dev.bgm_api_proxy）。
"""

from __future__ import annotations

import argparse
import datetime
import glob
import sqlite3
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PER_GROUP = 10
REQUEST_INTERVAL = 0.5


def _api_base(override: str | None) -> str:
    """返回 Bangumi API 根地址：命令行优先，其次配置里的代理，最后官方域名。"""
    if override:
        return override.rstrip("/")
    from app.core.config import config_manager

    proxy = (config_manager.get("dev", "bgm_api_proxy", fallback="") or "").rstrip("/")
    return f"{proxy}/v0" if proxy else "https://api.bgm.tv/v0"


def _find_archive() -> str | None:
    archives = sorted(glob.glob(str(ROOT / "data/archive/*.db")))
    return archives[0] if archives else None


def _samples(conn: sqlite3.Connection) -> list[dict]:
    """按 电影/剧集 × 真人/动画 × 日文/英文原名 取样本。"""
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


def _search(
    client: httpx.Client,
    base: str,
    keyword: str,
    subject_type: int,
    date: str,
    days: int,
) -> list[dict]:
    """按 ±days 天窗口调用真实搜索接口。"""
    try:
        air = datetime.date.fromisoformat(date[:10])
    except ValueError:
        return []
    body = {
        "keyword": keyword,
        "filter": {
            "type": [subject_type],
            "air_date": [
                f">={(air - datetime.timedelta(days=days)).isoformat()}",
                f"<={(air + datetime.timedelta(days=days)).isoformat()}",
            ],
        },
    }
    resp = client.post(f"{base}/search/subjects", json=body)
    if resp.status_code != 200:
        return []
    return resp.json().get("data") or []


def _hit_with_variants(
    client: httpx.Client, base: str, sample: dict, days: int, max_variants: int
) -> tuple[bool, list[str]]:
    """按真实流程的搜索变体依次尝试，命中即返回。

    变体序列与 VariantFallbackSearchStep 同源（build_search_variants），
    使验证覆盖「整串搜不到时换主段/去装饰」的兜底路径。
    """
    from app.plugins.builtin.bangumi_archive.archive._title_normalize import (
        build_search_variants,
    )

    variants = build_search_variants(sample["name"], sample["name_cn"])
    queries = [v.query for v in variants][:max_variants]
    tried: list[str] = []
    for query in queries:
        tried.append(query)
        hits = _search(client, base, query, sample["type"], sample["date"], days)
        time.sleep(REQUEST_INTERVAL)
        if sample["id"] in [row.get("id") for row in hits]:
            return True, tried
    return False, tried


def main() -> int:
    parser = argparse.ArgumentParser(description="真实 Bangumi 搜索交叉验证")
    parser.add_argument(
        "--api-base",
        default=None,
        help="Bangumi API 根地址（如 https://example.com/bgm/v0），缺省读配置",
    )
    args = parser.parse_args()

    archive = _find_archive()
    if archive is None:
        print("未找到 Archive 归档库：data/archive/*.db")
        print("     需本地导入 bangumi archive 数据后重跑")
        return 0
    base = _api_base(args.api_base)
    print(f"Bangumi API: {base}")
    conn = sqlite3.connect(f"file:{archive}?mode=ro", uri=True)
    samples = _samples(conn)
    print(f"样本数: {len(samples)}（每组 {PER_GROUP}）× 6 组\n")

    hit_ok = 0
    fallback_ok = 0
    failures: list[dict] = []
    with httpx.Client(
        timeout=30, headers={"User-Agent": "Bangumi-syncer/verification"}
    ) as client:
        for idx, sample in enumerate(samples, 1):
            ok, tried = _hit_with_variants(client, base, sample, 2, 6)
            hit_ok += ok
            # 对照：英文标题 + year 兜底日期（1 月 1 日）+ 200 天宽窗
            year = sample["date"][:4]
            fb = _search(
                client, base, sample["name"], sample["type"], f"{year}-01-01", 200
            )
            time.sleep(REQUEST_INTERVAL)
            fallback_ok += sample["id"] in [row.get("id") for row in fb]
            if not ok:
                failures.append({**sample, "tried": tried})
            if idx % 10 == 0:
                print(f"  已完成 {idx}/{len(samples)}")

    print(f"\n真实搜索命中（原名 + ±2 天）: {hit_ok}/{len(samples)}")
    print(f"真实搜索命中（英文名 + year 兜底宽窗）: {fallback_ok}/{len(samples)}")
    if failures:
        print(f"\n未命中（{len(failures)} 条，前 10）:")
        for fail in failures[:10]:
            print(
                f"  {fail['group']} subject/{fail['id']} {fail['name']!r} "
                f"date={fail['date']} 变体={fail['tried'][:3]}"
            )
    else:
        print("\n全部样本均可按原名 + 真实上映日命中。")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
