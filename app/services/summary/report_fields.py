"""追番总结自然周期计算、结构化统计字段、海报封面解析与 LLM 降级文案。"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

from app.core.config import config_manager
from app.core.logging import logger
from app.utils.bgm_image_url import extract_poster_url, rewrite_bgm_image_url
from app.utils.bgm_poster_service import get_shared_bangumi_api

from .models import SummaryRecord

WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
VALID_REPORT_PERIODS = frozenset({"", "previous_week", "previous_month"})


def resolve_calendar_bounds(
    report_period: str, now: datetime | None = None
) -> tuple[str, str] | None:
    """按自然周期解析闭区间 ``(date_from, date_to)``（格式 ``YYYY-MM-DD``）。

    - ``previous_week``：上个完整自然周（上周一 ~ 上周日）
    - ``previous_month``：上个完整自然月（上月 1 日 ~ 上月最后一日）
    - 其他值（含空串）：返回 ``None``，沿用 ``lookback_days`` / 增量记忆窗口。
    """
    period = str(report_period or "").strip().lower()
    if period not in ("previous_week", "previous_month"):
        return None
    today = (now or datetime.now()).date()
    if period == "previous_month":
        end = today.replace(day=1) - timedelta(days=1)
        start = end.replace(day=1)
        return start.isoformat(), end.isoformat()
    this_monday = today - timedelta(days=today.weekday())
    end = this_monday - timedelta(days=1)
    start = end - timedelta(days=6)
    return start.isoformat(), end.isoformat()


def _resolve_cover_url(subject_id: str) -> str:
    """解析单个 Bangumi 条目的封面 URL（失败返回空串，不抛异常）。"""
    if not str(subject_id).isdigit() or int(subject_id) <= 0:
        return ""
    try:
        subject = get_shared_bangumi_api().get_subject(
            int(subject_id), use_archive=False
        )
        if not subject:
            return ""
        raw_url = extract_poster_url(
            subject,
            prefer_sizes=("medium", "large", "common", "small", "grid"),
        )
        if not raw_url:
            return ""
        image_proxy = str(
            config_manager.get("dev", "bgm_image_proxy", fallback="") or ""
        ).strip()
        return rewrite_bgm_image_url(raw_url, image_proxy)
    except Exception as e:
        logger.debug(f"解析追番报告封面失败 subject_id={subject_id}: {e}")
        return ""


def _group_successful_records(
    records: list[SummaryRecord],
) -> tuple[
    list[SummaryRecord],
    dict[str, dict[str, Any]],
    Counter[str],
    set[tuple],
    Counter[str],
]:
    """按作品聚合成功同步记录，返回基础统计结构。"""
    successful = [r for r in records if r.status == "success"]
    groups: dict[str, dict[str, Any]] = {}
    days: Counter[str] = Counter()
    unique_units: set[tuple] = set()
    sources: Counter[str] = Counter()

    for r in successful:
        sid = str(getattr(r, "subject_id", "") or "").strip()
        title = r.bgm_title or r.title
        key = sid if sid.isdigit() else title
        ep_id = str(getattr(r, "episode_id", "") or "").strip()
        unit_ep = ep_id or f"{r.season}:{r.episode}"
        unit = (str(r.user_name), key, unit_ep)
        unique_units.add(unit)

        day_key = str(r.timestamp)[:10]
        if len(day_key) == 10:
            days[day_key] += 1
        if r.source:
            sources[r.source] += 1

        group = groups.setdefault(
            key,
            {
                "sid": sid if sid.isdigit() else "",
                "title": title,
                "units": set(),
                "count": 0,
                "latest": str(r.timestamp),
                "season": r.season,
                "episode": r.episode,
                "media_type": r.media_type,
            },
        )
        group["units"].add(unit)
        group["count"] += 1
        if str(r.timestamp) >= group["latest"]:
            group["latest"] = str(r.timestamp)
            group["season"] = r.season
            group["episode"] = r.episode
            group["media_type"] = r.media_type

    return successful, groups, days, unique_units, sources


def build_local_fallback_summary(
    records: list[SummaryRecord],
    date_from: str,
    date_to: str,
    job_name: str = "",
) -> str:
    """LLM 不可用时，基于本地同步记录生成确定性中文追番回顾文案。"""
    successful, groups, days, unique_units, _sources = _group_successful_records(
        records
    )
    header = f"AI 文字摘要暂时不可用，已自动切换为本地同步记录汇总（{date_from} ~ {date_to}）："
    if not successful:
        if records:
            return (
                f"{header}\n"
                f"本周期共有 {len(records)} 条同步记录，但暂无成功标记的观看进度。"
            )
        return f"{header}\n这段时间还没有追番同步记录。"

    ranked = sorted(
        groups.values(),
        key=lambda g: (-len(g["units"]), -g["count"], g["title"]),
    )
    lines = [
        header,
        f"共观看 {len(groups)} 部作品、去重 {len(unique_units)} 集（成功同步 {len(successful)} 条，活跃 {len(days)} 天）。",
    ]
    for idx, g in enumerate(ranked[:8], start=1):
        if g["media_type"] == "movie":
            progress = "剧场版"
        else:
            progress = f"至 S{g['season']}E{g['episode']}"
        lines.append(f"{idx}. 《{g['title']}》：{len(g['units'])} 集（{progress}）")
    if len(ranked) > 8:
        lines.append(f"另有其余 {len(ranked) - 8} 部作品未一一列出。")
    return "\n".join(lines)


def build_report_fields(
    records: list[SummaryRecord],
    date_from: str,
    date_to: str,
    job_name: str = "",
    *,
    resolve_covers: bool = True,
) -> dict[str, Any]:
    """根据本次总结使用的同步记录构建邮件模板可用的统计与海报墙字段。"""
    successful, groups, days, unique_units, sources = _group_successful_records(records)
    ranked = sorted(
        groups.values(),
        key=lambda g: (-len(g["units"]), -g["count"], g["title"]),
    )

    try:
        start = datetime.strptime(date_from[:10], "%Y-%m-%d").date()
        end = datetime.strptime(date_to[:10], "%Y-%m-%d").date()
    except ValueError:
        end = datetime.now().date()
        start = end
    if end < start:
        start, end = end, start

    posters: list[tuple[dict[str, Any], str]] = []
    if resolve_covers and ranked:
        candidates = [g for g in ranked if g["sid"]][:12]
        if candidates:
            max_workers = min(4, len(candidates))
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                urls = list(
                    pool.map(lambda g: _resolve_cover_url(g["sid"]), candidates)
                )
            for group, url in zip(candidates, urls, strict=True):
                if url:
                    posters.append((group, url))
                if len(posters) >= 6:
                    break

    period_days = (end - start).days + 1
    maximum_day = max(days.values(), default=1) or 1

    output: dict[str, Any] = {
        "report_works": len(groups),
        "report_unique": len(unique_units),
        "report_success": len(successful),
        "report_failed": max(0, len(records) - len(successful)),
        "report_active": len(days),
        "report_poster_count": len(posters),
        "report_other_works": max(0, len(groups) - len(posters)),
        "report_sources": " · ".join(
            f"{source} {count}条" for source, count in sources.most_common()
        )
        or "暂无成功来源",
        "report_period_days": period_days,
        "report_no_posters_display": "none" if posters else "block",
        "report_peak": max(days, key=days.get) if days else "暂无",
        "report_peak_count": max(days.values(), default=0),
        "report_first_title": "暂无成功记录",
        "report_first_time": "",
        "report_last_title": "暂无成功记录",
        "report_last_time": "",
    }

    if successful:
        first = min(successful, key=lambda r: str(r.timestamp))
        last = max(successful, key=lambda r: str(r.timestamp))
        output.update(
            report_first_title=first.bgm_title or first.title,
            report_first_time=str(first.timestamp),
            report_last_title=last.bgm_title or last.title,
            report_last_time=str(last.timestamp),
        )

    for index in range(1, 7):
        if index <= len(posters):
            group, url = posters[index - 1]
        else:
            group, url = {"title": "", "sid": "", "units": set()}, ""
        output.update(
            {
                f"poster_{index}_display": "table-cell" if url else "none",
                f"poster_{index}_url": url,
                f"poster_{index}_title": group["title"],
                f"poster_{index}_link": (
                    f"https://bgm.tv/subject/{group['sid']}" if url else ""
                ),
                f"poster_{index}_count": len(group["units"]),
            }
        )

    for index in range(1, 4):
        group = ranked[index - 1] if index <= len(ranked) else None
        output.update(
            {
                f"rank_{index}_display": "table-row" if group else "none",
                f"rank_{index}_title": group["title"] if group else "",
                f"rank_{index}_count": len(group["units"]) if group else 0,
                f"rank_{index}_sync": group["count"] if group else 0,
                f"rank_{index}_progress": (
                    "剧场版"
                    if group and group["media_type"] == "movie"
                    else (f"S{group['season']}E{group['episode']}" if group else "")
                ),
            }
        )

    for index in range(1, 32):
        day = start + timedelta(days=index - 1)
        visible = day <= end
        value = days.get(day.strftime("%Y-%m-%d"), 0) if visible else 0
        output.update(
            {
                f"day_{index}_display": "table-cell" if visible else "none",
                f"day_{index}_height": max(3, round(80 * value / maximum_day)),
                f"day_{index}_count": value,
                f"day_{index}_label": WEEKDAY_LABELS[day.weekday()],
                f"day_{index}_date": day.strftime("%m-%d"),
            }
        )

    return output
