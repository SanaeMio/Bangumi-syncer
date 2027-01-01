"""Bangumi Replay WebUI API

待同步队列的查看、手动补发、删除等管理接口。

提供：
- GET  /api/bangumi_replay/status          调度器状态 + 队列统计
- GET  /api/bangumi_replay/queue           待同步任务列表（分页）
- GET  /api/bangumi_replay/queue/{id}      单条任务详情
- POST /api/bangumi_replay/replay          手动触发补发（批量）
- POST /api/bangumi_replay/replay/{id}     手动补发单条
- DELETE /api/bangumi_replay/queue/{id}    删除单条任务
- POST /api/bangumi_replay/probe           手动探测 API 可达性
"""

# ruff: noqa: UP045 — Pydantic v2 在 Python 3.9 下解析模型字段的 ``str | None`` 会失败，此处保留 Optional

from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import get_current_user_flexible
from app.core.database import database_manager
from app.core.logging import logger

router = APIRouter(prefix="/api/bangumi_replay", tags=["bangumi-replay"])

_SENTINEL_NO_ACCESS = "__no_access__"


def _resolve_user_filter(current_user: dict) -> Optional[str]:
    """多用户模式返回当前用户对应的媒体服务器用户名，单用户/管理员返回 None。

    DB 列表化后无 sync.mode：按 DB 账号数量推导，>1 即多用户。

    命名空间说明：``current_user["username"]`` 是应用登录名（认证禁用时为
    "admin"），而 ``pending_sync_queue.user_name`` 存的是媒体服务器用户名
    （Plex/Emby/Jellyfin 推送）。两者不同命名空间，不能直接等同。

    隔离策略（对齐 airing_calendar，最小权限）：
    - 认证禁用（自托管常见）：返回 None，管理员可见全部任务。
    - 单用户模式：返回 None。
    - 多用户模式：
      - 当前应用登录名绑定到某账号（媒体用户）：返回该值，只看自己的任务。
      - 未映射的已认证用户：返回哨兵 ``__no_access__``，匹配空集，
        避免泄露他人观看元数据（pending_sync_queue 含 title/season/episode
        等隐私字段，比 airing_calendar 的在看列表更敏感）。
    """
    # 认证禁用时返回 None，避免自托管场景下管理员看到空队列
    if current_user.get("auth_disabled"):
        return None

    from app.core.accounts import count_bangumi_accounts, get_user_mappings

    try:
        multi_user = count_bangumi_accounts() > 1
    except Exception:
        # DB 异常时回退到安全默认（管理员可见全部），避免阻断补发接口
        return None

    if not multi_user:
        return None

    # 多用户模式：反查当前应用登录名是否是某账号的 media_server_username
    login_name = current_user.get("username") or ""
    if login_name and login_name in get_user_mappings():
        return login_name
    # 未映射的已认证用户：返回哨兵匹配空集，避免泄露他人观看元数据
    return _SENTINEL_NO_ACCESS


def _filter_kwargs(user_name: Optional[str]) -> dict[str, Any]:
    """构造 user_name 过滤参数：None 时不传（保持向后兼容），非 None 时传 user_name"""
    return {"user_name": user_name} if user_name is not None else {}


class ReplayStatusResponse(BaseModel):
    enabled: bool = Field(description="是否启用补发调度器")
    cron: str = Field(description="补发 cron 表达式")
    running: bool = Field(description="调度器是否运行中")
    queue_stats: dict[str, int] = Field(
        default_factory=dict, description="队列状态计数 {pending,synced,abandoned}"
    )


class QueueListResponse(BaseModel):
    status: str
    data: dict[str, Any]


class ReplayBatchResponse(BaseModel):
    status: str
    data: dict[str, Any]


@router.get("/status", response_model=ReplayStatusResponse)
async def get_replay_status(
    current_user: dict = Depends(get_current_user_flexible),
) -> ReplayStatusResponse:
    """获取补发调度器状态与队列统计"""
    try:
        from app.plugins.builtin.bangumi_replay.scheduler import (
            bangumi_replay_scheduler,
        )

        status = bangumi_replay_scheduler.get_status()
        return ReplayStatusResponse(**status)
    except Exception as e:
        logger.error(f"获取 replay 状态失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/queue", response_model=QueueListResponse)
async def get_queue(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=200),
    status: Optional[str] = Query(
        None, description="按状态过滤：pending/synced/abandoned"
    ),
    current_user: dict = Depends(get_current_user_flexible),
) -> QueueListResponse:
    """获取待同步队列列表（分页）"""
    try:
        offset = (page - 1) * limit
        user_name = _resolve_user_filter(current_user)
        result = database_manager.get_pending_sync_queue(
            limit=limit, offset=offset, status=status, **_filter_kwargs(user_name)
        )
        return QueueListResponse(status="success", data=result)
    except Exception as e:
        logger.error(f"获取待同步队列失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/queue/{record_id}", response_model=QueueListResponse)
async def get_queue_item(
    record_id: int,
    current_user: dict = Depends(get_current_user_flexible),
) -> QueueListResponse:
    """获取单条待同步任务详情（含 payload_json）"""
    try:
        user_name = _resolve_user_filter(current_user)
        record = database_manager.get_pending_sync_record_by_id(
            record_id, **_filter_kwargs(user_name)
        )
        if not record:
            raise HTTPException(status_code=404, detail="记录不存在")
        return QueueListResponse(status="success", data={"record": record})
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取待同步任务详情失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/replay", response_model=ReplayBatchResponse)
async def replay_batch(
    limit: int = Query(20, ge=1, le=200),
    current_user: dict = Depends(get_current_user_flexible),
) -> ReplayBatchResponse:
    """手动触发批量补发"""
    try:
        from app.services.sync_service import sync_service

        user_name = _resolve_user_filter(current_user)
        stats = await asyncio.to_thread(
            sync_service.replay_pending_batch, limit, **_filter_kwargs(user_name)
        )
        return ReplayBatchResponse(status="success", data=stats)
    except Exception as e:
        logger.error(f"手动批量补发失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/replay/{record_id}", response_model=ReplayBatchResponse)
async def replay_single(
    record_id: int,
    current_user: dict = Depends(get_current_user_flexible),
) -> ReplayBatchResponse:
    """手动补发单条待同步任务"""
    try:
        from app.services.sync_service import sync_service

        user_name = _resolve_user_filter(current_user)
        record = database_manager.get_pending_sync_record_by_id(
            record_id, **_filter_kwargs(user_name)
        )
        if not record:
            raise HTTPException(status_code=404, detail="记录不存在")

        result = await asyncio.to_thread(sync_service.replay_pending_item, record)
        sync_record_id = result.get("sync_record_id")
        if result.get("should_mark_synced") and result["success"]:
            database_manager.mark_pending_sync_synced(
                record_id, **_filter_kwargs(user_name)
            )
            # 回写 sync_records：queued → retried（补发成功统一为 retried）
            if sync_record_id:
                try:
                    database_manager.update_sync_record_status(
                        sync_record_id,
                        "retried",
                        f"📚 手动补发成功（{result.get('message', '')}）",
                    )
                except Exception as e:
                    logger.warning(
                        f"回写 sync_records 状态失败 "
                        f"sync_record_id={sync_record_id}: {e}"
                    )
        elif not result["success"]:
            msg = (result.get("message") or "").lower()
            if "不可达" not in msg and "unreachable" not in msg:
                if result.get("should_mark_synced"):
                    database_manager.mark_pending_sync_abandoned(
                        record_id,
                        reason=result.get("message", "") or "unrecoverable error",
                        **_filter_kwargs(user_name),
                    )
                    if sync_record_id:
                        try:
                            database_manager.update_sync_record_status(
                                sync_record_id,
                                "error",
                                f"手动补发失败：{result.get('message', '')}",
                            )
                        except Exception as e:
                            logger.warning(
                                f"回写 sync_records 状态失败 "
                                f"sync_record_id={sync_record_id}: {e}"
                            )
                else:
                    # 手动补发不累加 attempts，仅记录错误信息
                    # 避免用户手动重试几次后被自动补发标记为 abandoned
                    database_manager.update_pending_sync_error_message(
                        record_id,
                        result.get("message", ""),
                        **_filter_kwargs(user_name),
                    )

        return ReplayBatchResponse(status="success", data=result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"手动补发单条失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/queue/{record_id}")
async def delete_queue_item(
    record_id: int,
    current_user: dict = Depends(get_current_user_flexible),
) -> dict[str, str]:
    """删除单条待同步任务（用户手动清理）"""
    try:
        user_name = _resolve_user_filter(current_user)
        if not database_manager.delete_pending_sync_record(
            record_id, **_filter_kwargs(user_name)
        ):
            raise HTTPException(status_code=404, detail="记录不存在")
        return {"status": "success", "message": "已删除"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除待同步任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/probe", response_model=ReplayBatchResponse)
async def probe_api(
    current_user: dict = Depends(get_current_user_flexible),
) -> ReplayBatchResponse:
    """手动探测 Bangumi API 可达性"""
    try:
        from app.plugins.builtin.bangumi_replay.scheduler import (
            bangumi_replay_scheduler,
        )

        reachable = await bangumi_replay_scheduler._probe_api()
        return ReplayBatchResponse(
            status="success",
            data={
                "reachable": reachable,
                "message": "API 可达" if reachable else "API 不可达",
            },
        )
    except Exception as e:
        logger.error(f"探测 API 失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
