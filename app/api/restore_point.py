"""还原点导出/导入 API。"""

from __future__ import annotations

import asyncio
from typing import NoReturn

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ..core.logging import logger
from ..services import restore_point_service as rp
from .deps import get_current_user_flexible

router = APIRouter(prefix="/api/config/restore-point", tags=["restore-point"])


class RestorePointExportRequest(BaseModel):
    browser_preferences: dict[str, str] = Field(default_factory=dict)


def _raise_http(exc: rp.RestorePointError) -> NoReturn:
    raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/summary")
async def get_restore_point_summary(
    _=Depends(get_current_user_flexible),
) -> dict:
    """导出前概览（不含密钥/Token）。"""
    try:
        summary = await asyncio.to_thread(rp.collect_export_summary)
        return {
            "status": "success",
            "data": {
                "summary": summary,
                "browser_preference_keys": list(rp.BROWSER_PREFERENCE_KEYS),
            },
        }
    except Exception as e:  # noqa: BLE001
        logger.error(f"获取还原点概览失败: {e}")
        raise HTTPException(status_code=500, detail="获取还原点概览失败") from e


@router.post("/export")
async def export_restore_point(
    body: RestorePointExportRequest,
    _=Depends(get_current_user_flexible),
):
    """生成并下载完整还原点 zip。"""
    try:
        result = await asyncio.to_thread(rp.build_export, body.browser_preferences)
    except rp.RestorePointError as e:
        _raise_http(e)
    except Exception as e:  # noqa: BLE001
        logger.error(f"生成还原点失败: {e}")
        raise HTTPException(status_code=500, detail="生成还原点失败") from e

    headers = {
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
        "X-Content-Type-Options": "nosniff",
        "X-Restore-Point-Filename": result.filename,
        "X-Restore-Point-Size": str(result.size),
    }
    return FileResponse(
        result.zip_path,
        media_type="application/zip",
        filename=result.filename,
        headers=headers,
        background=BackgroundTask(rp.cleanup_export, result),
    )


@router.post("/inspect")
async def inspect_restore_point(
    file: UploadFile = File(...),
    _=Depends(get_current_user_flexible),
) -> dict:
    """上传并校验还原点，返回预览摘要与短期 import_id。"""
    temp_path = rp.create_upload_temp_path()
    try:
        total = 0
        with open(temp_path, "wb") as target:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > rp.MAX_RESTORE_POINT_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="还原点文件过大")
                target.write(chunk)
        if total <= 0:
            raise HTTPException(status_code=400, detail="上传文件为空")
        data = await asyncio.to_thread(rp.inspect_upload, temp_path)
        return {"status": "success", "data": data}
    except HTTPException:
        rp.discard_upload_temp(temp_path)
        raise
    except rp.RestorePointError as e:
        rp.discard_upload_temp(temp_path)
        _raise_http(e)
    except Exception as e:  # noqa: BLE001
        rp.discard_upload_temp(temp_path)
        logger.error(f"解析还原点失败: {e}")
        raise HTTPException(status_code=500, detail="解析还原点失败") from e
    finally:
        try:
            await file.close()
        except Exception:  # noqa: BLE001
            pass


@router.delete("/inspect/{import_id}")
async def discard_restore_point_import(
    import_id: str,
    _=Depends(get_current_user_flexible),
) -> dict:
    """取消已解析但未确认的还原点导入。"""
    deleted = await asyncio.to_thread(rp.discard_pending_import, import_id)
    return {"status": "success", "data": {"deleted": deleted}}


@router.post("/import/{import_id}")
async def import_restore_point(
    import_id: str,
    response: Response,
    _=Depends(get_current_user_flexible),
) -> dict:
    """确认整体还原：覆盖配置/数据库/映射/MCP 密钥并应用浏览器偏好。"""
    try:
        data = await rp.apply_import(import_id)
    except rp.RestorePointError as e:
        _raise_http(e)
    except Exception as e:  # noqa: BLE001
        logger.error(f"导入还原点失败: {e}")
        raise HTTPException(status_code=500, detail="导入还原点失败") from e
    try:
        response.delete_cookie("session_token")
    except Exception:  # noqa: BLE001
        pass
    return {"status": "success", "message": "还原点导入成功", "data": data}
