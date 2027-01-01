"""Emby Webhook 数据提取"""

from __future__ import annotations

from typing import Any

from app.core.logging import logger
from app.models.sync import CustomItem
from app.utils.media_type_detector import normalize_source_media_type


def extract_emby_data(emby_data: dict[str, Any]) -> CustomItem:
    """从Emby数据中提取CustomItem所需的字段"""

    item = emby_data["Item"]
    itype = (item.get("Type") or "episode").lower()

    # 驱动原始 payload（保留与解析相关的字段，过滤过长的 ProviderIds 等）
    raw_payload = {
        "event": emby_data.get("Event"),
        "user": emby_data.get("User", {}).get("Name"),
        "item": {
            "type": item.get("Type"),
            "name": item.get("Name"),
            "seriesName": item.get("SeriesName"),
            "originalTitle": item.get("OriginalTitle"),
            "parentIndexNumber": item.get("ParentIndexNumber"),
            "indexNumber": item.get("IndexNumber"),
            "premiereDate": item.get("PremiereDate"),
            "productionYear": item.get("ProductionYear"),
        },
    }

    if itype == "movie":
        release_date = ""
        if item.get("PremiereDate"):
            release_date = item["PremiereDate"][:10]
        else:
            logger.debug("未找到PremiereDate字段，将尝试从bangumi-data获取日期信息")
        title = (item.get("Name") or "").strip()
        ori = item.get("OriginalTitle")
        ori_str = ori if ori and str(ori).strip() else ""
        # Emby 明确声明 Movie —— 直接采信（不再用标题关键词覆盖源的声明）
        detected = normalize_source_media_type(itype) or "movie"
        return CustomItem(
            media_type=detected,
            title=title,
            ori_title=ori_str if ori_str else None,
            season=1,
            episode=1,
            release_date=release_date,
            user_name=emby_data["User"]["Name"],
            source="emby",
            raw_payload=raw_payload,
        )

    release_date = ""
    if item.get("PremiereDate"):
        release_date = item["PremiereDate"][:10]
    else:
        logger.debug("未找到PremiereDate字段，将尝试从bangumi-data获取日期信息")

    # 从 OriginalTitle 提取原始标题，缺失时按无原始标题处理
    ori = item.get("OriginalTitle")
    ori_str = str(ori).strip() if ori else ""
    title = item.get("SeriesName") or ""

    # Emby 明确声明 Episode —— 直接采信
    detected = normalize_source_media_type(itype) or "episode"

    return CustomItem(
        media_type=detected,
        title=title,
        ori_title=ori_str if ori_str else None,
        season=item["ParentIndexNumber"],
        episode=item["IndexNumber"],
        release_date=release_date,
        user_name=emby_data["User"]["Name"],
        source="emby",
        raw_payload=raw_payload,
    )
