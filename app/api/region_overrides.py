"""条目制作地区人工纠正 API（Layer 0 覆写）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..core.database import database_manager
from ..core.logging import logger
from ..utils.region_detector import REGION_LABELS, VALID_REGION_SET, VALID_REGIONS
from .deps import get_current_user_flexible

router = APIRouter(prefix="/api/region-overrides", tags=["region-overrides"])


class RegionOverrideRequest(BaseModel):
    """新增或更新单条制作地区人工纠正。"""

    region: str = Field(description="目标地区代码：jp / cn / western / kr / other")
    bgm_title: str = Field(default="", description="条目参考标题（可选）")


def _invalidate_match_cache() -> None:
    """清理匹配缓存，确保纠正结果对后续同步立即生效。"""
    from ..services.sync_service import sync_service

    sync_service.invalidate_match_cache()


def _regions_metadata() -> list[dict[str, str]]:
    return [{"code": code, "label": REGION_LABELS[code]} for code in VALID_REGIONS]


def _validate_subject_id(subject_id: str) -> str:
    sid = str(subject_id or "").strip()
    if not sid or not sid.isascii() or not sid.isdigit() or int(sid) <= 0:
        raise HTTPException(status_code=400, detail="subject_id 必须为正整数")
    return str(int(sid))


def _validate_region(region: str) -> str:
    code = str(region or "").strip().lower()
    if code not in VALID_REGION_SET:
        raise HTTPException(
            status_code=400,
            detail=f"无效的地区代码：{region}（支持：{', '.join(VALID_REGIONS)}）",
        )
    return code


def _enrich_override(item: dict[str, Any]) -> dict[str, Any]:
    region = str(item.get("region") or "").strip().lower()
    return {
        "subject_id": str(item.get("subject_id") or ""),
        "region": region,
        "region_label": REGION_LABELS.get(region, region),
        "bgm_title": str(item.get("bgm_title") or ""),
        "updated_at": item.get("updated_at") or "",
    }


@router.get("")
def list_region_overrides(
    _current_user: dict = Depends(get_current_user_flexible),
) -> dict[str, Any]:
    """列出全部人工纠正记录与地区选项元数据。"""
    items = [
        _enrich_override(row)
        for row in database_manager.list_subject_region_overrides()
    ]
    return {
        "status": "success",
        "data": items,
        "regions": _regions_metadata(),
    }


@router.put("/{subject_id}")
def upsert_region_override(
    subject_id: str,
    request: RegionOverrideRequest,
    _current_user: dict = Depends(get_current_user_flexible),
) -> dict[str, Any]:
    """写入或更新指定条目的制作地区人工纠正。"""
    sid = _validate_subject_id(subject_id)
    region = _validate_region(request.region)
    bgm_title = (request.bgm_title or "").strip()

    try:
        saved = database_manager.set_subject_region_override(sid, region, bgm_title)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail="保存制作地区纠正失败") from exc

    _invalidate_match_cache()
    logger.info(
        f"保存制作地区人工纠正: subject_id={sid}, region={region} ({REGION_LABELS[region]})"
    )
    return {
        "status": "success",
        "message": f"已将条目 {sid} 纠正为{REGION_LABELS[region]}",
        "data": _enrich_override(saved),
    }


@router.delete("/{subject_id}")
def delete_region_override(
    subject_id: str,
    _current_user: dict = Depends(get_current_user_flexible),
) -> dict[str, Any]:
    """删除单条制作地区人工纠正，恢复自动识别。"""
    sid = _validate_subject_id(subject_id)
    deleted = database_manager.delete_subject_region_override(sid)
    if not deleted:
        raise HTTPException(status_code=404, detail="未找到该条目的纠正记录")

    _invalidate_match_cache()
    logger.info(f"删除制作地区人工纠正: subject_id={sid}")
    return {"status": "success", "message": f"条目 {sid} 已恢复自动识别"}


@router.delete("")
def clear_region_overrides(
    _current_user: dict = Depends(get_current_user_flexible),
) -> dict[str, Any]:
    """清空全部制作地区人工纠正记录。"""
    removed = database_manager.clear_subject_region_overrides()
    _invalidate_match_cache()
    logger.info(f"清空制作地区人工纠正: 共移除 {removed} 条")
    return {
        "status": "success",
        "message": f"已清空 {removed} 条纠正记录",
        "deleted": removed,
    }
