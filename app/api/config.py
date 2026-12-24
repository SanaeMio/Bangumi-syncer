"""
配置相关API
"""

from __future__ import annotations

import asyncio
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..core.config import config_manager, to_bool
from ..core.config_secret_crypto import (
    decrypt_api_config_payload,
    is_sensitive_ini_field,
)
from ..core.logging import logger
from ..core.security import security_manager
from ..services.feiniu.sync_service import feiniu_sync_service
from ..services.llm import reset_llm_client
from .deps import get_current_user_flexible

router = APIRouter(prefix="/api", tags=["config"])


# ------------------------------------------------------------------
# 配置备份 I/O 辅助函数（同步阻塞，需通过 asyncio.to_thread 调用）
# ------------------------------------------------------------------

_BACKUP_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+\.ini$")


def _safe_backup_path(filename: str) -> Path:
    """校验备份文件名并返回备份目录内的安全路径"""
    if not _BACKUP_NAME_RE.fullmatch(filename):
        raise HTTPException(status_code=404, detail="备份文件不存在")
    backup_dir = Path("config_backups").resolve()
    backup_path = (Path("config_backups") / filename).resolve()
    if backup_path == backup_dir or not backup_path.is_relative_to(backup_dir):
        raise HTTPException(status_code=404, detail="备份文件不存在")
    if not backup_path.is_file():
        raise HTTPException(status_code=404, detail="备份文件不存在")
    return backup_path


def _list_config_backups() -> list[dict]:
    """扫描 config_backups 目录，返回备份列表"""
    backup_dir = Path("config_backups")
    if not backup_dir.exists():
        return []

    backups = []
    for file in backup_dir.glob("*.ini"):
        stat = file.stat()
        backups.append(
            {
                "filename": file.name,
                "size": stat.st_size,
                "modified": stat.st_mtime * 1000,  # 转换为毫秒
                "created": datetime.fromtimestamp(stat.st_ctime).strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),
            }
        )

    # 按修改时间排序
    backups.sort(key=lambda x: x["modified"], reverse=True)
    return backups


def _read_config_backup(filename: str) -> str:
    """读取指定备份文件内容，不存在则抛 HTTPException"""
    backup_path = _safe_backup_path(filename)
    with open(backup_path, encoding="utf-8") as f:
        return f.read()


def _delete_config_backup(filename: str) -> None:
    """删除指定备份文件，不存在则抛 HTTPException"""
    backup_path = _safe_backup_path(filename)
    backup_path.unlink()


def _create_config_backup() -> str:
    """创建配置备份，返回备份文件名"""
    backup_dir = Path("config_backups")
    backup_dir.mkdir(exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_filename = f"config_backup_{timestamp}.ini"
    backup_path = backup_dir / backup_filename
    shutil.copy2(config_manager.active_config_path, backup_path)
    return backup_filename


def _restore_config_backup(filename: str) -> None:
    """从指定备份恢复配置：校验格式 + 锁内原子替换 + 重新加载"""
    backup_path = _safe_backup_path(filename)
    try:
        config_manager.restore_config_from_file(backup_path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _cleanup_config_backups(strategy: str, data: dict) -> int:
    """按策略清理配置备份，返回删除数量"""
    backup_dir = Path("config_backups")
    if not backup_dir.exists():
        return 0

    backup_files = list(backup_dir.glob("*.ini"))
    if not backup_files:
        return 0

    deleted_count = 0

    if strategy == "all":
        for file in backup_files:
            file.unlink()
            deleted_count += 1
    elif strategy == "recent":
        keep_count = data.get("keep_count", 10)
        backup_files.sort(key=lambda x: x.stat().st_mtime, reverse=True)
        for file in backup_files[keep_count:]:
            file.unlink()
            deleted_count += 1
    elif strategy == "date":
        keep_days = data.get("keep_days", 30)
        cutoff_time = time.time() - (keep_days * 24 * 60 * 60)
        for file in backup_files:
            if file.stat().st_mtime < cutoff_time:
                file.unlink()
                deleted_count += 1

    return deleted_count


def _mask_llm_api_key(config_data: dict[str, Any]) -> None:
    """就地掩码 ``llm.api_key``，避免明文密钥随 GET /api/config 下发前端。

    口径与 ``GET /api/llm/conf`` 一致：``***`` + 后 4 位，短于 5 位全遮。
    前端 ``getLLMApiKeyValue()`` 见到 ``***`` 前缀返回 null，``update_config``
    亦跳过 ``***`` 开头的敏感值，故掩码不会被写回配置文件。
    """
    llm = config_data.get("llm")
    if not isinstance(llm, dict):
        return
    key = llm.get("api_key")
    if not isinstance(key, str) or not key:
        return
    llm["api_key"] = "***" + key[-4:] if len(key) > 4 else "***"


@router.get("/config")
async def get_config(_=Depends(get_current_user_flexible)) -> dict[str, Any]:
    """获取配置信息"""
    try:
        config_data = config_manager.get_all_config()
        decrypt_api_config_payload(config_data)
        _mask_llm_api_key(config_data)

        # 处理敏感信息：不向前端返回加密的密码
        if "auth" in config_data and "password" in config_data["auth"]:
            # 检查密码是否已加密（长度为64的十六进制字符串）
            password = config_data["auth"]["password"]
            if password and len(str(password)) == 64:
                # 已加密的密码，返回空字符串给前端
                config_data["auth"]["password"] = ""
                logger.debug("已隐藏加密密码，返回空字符串给前端")

        return {"status": "success", "data": config_data}
    except Exception as e:
        logger.error(f"获取配置失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取配置失败: {str(e)}")


@router.get("/config/schema")
async def get_config_schema(_=Depends(get_current_user_flexible)) -> dict[str, Any]:
    """获取配置段元数据 schema

    暴露 SectionMeta 注册表（段排序、可见性、敏感字段、关联调度器）以及
    字段级元数据（默认值、default_true/loose_true 布尔语义），供前端动态
    驱动表单默认值回填与 checkbox 语义，替代散落的硬编码字典。
    """
    from ..core.config_schema import serialize_schema

    return {"status": "success", "data": serialize_schema()}


@router.get("/scheduler/status")
async def get_scheduler_status(
    _=Depends(get_current_user_flexible),
) -> dict[str, Any]:
    """获取所有已注册调度器的运行状态

    返回 SchedulerRegistry.get_status_list() 的结果，包含每个调度器的
    display_name（来自 SectionMeta）和 job 列表（trigger / next_run_time），
    供配置页侧栏调度器状态卡展示。
    """
    from ..core.scheduler_registry import scheduler_registry

    return {"status": "success", "data": scheduler_registry.get_status_list()}


def _truthy(value: Any) -> bool:
    """宽松布尔解析：实现统一在 ``app.core.config.to_bool``（单一来源）。"""
    return to_bool(value)


def _llm_match_assist_will_be_enabled(data: dict) -> bool:
    """计算保存后 llm_match_assist 是否将处于开启态。

    payload 携带 sync.llm_match_assist 时以 payload 为准，否则取当前配置。
    """
    sync = data.get("sync") or {}
    if "llm_match_assist" in sync:
        return _truthy(sync["llm_match_assist"])
    return bool(config_manager.get("sync", "llm_match_assist", fallback=False))


def _effective_llm_api_key_nonempty(data: dict) -> bool:
    """计算保存后生效的 LLM api_key 是否非空。

    payload 同时携带 llm.api_key（非空且非掩码值）时视为将生效；
    否则以当前 get_llm_config()["api_key"] 为准。
    """
    current = (config_manager.get_llm_config().get("api_key") or "").strip()
    llm = data.get("llm") or {}
    incoming = llm.get("api_key")
    if (
        isinstance(incoming, str)
        and incoming.strip()
        and not incoming.startswith("***")
    ):
        return True
    return bool(current)


@router.post("/config")
async def update_config(
    request: Request, _=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    """更新配置信息"""
    try:
        data = await request.json()

        old_feiniu_enabled = bool(
            config_manager.get_feiniu_config().get("enabled", False)
        )

        # multi_accounts 已由 /api/bangumi/accounts 独立管理，忽略旧字段
        data.pop("multi_accounts", None)
        # 遗留单用户段 [bangumi] 账号字段已迁移到 DB，忽略前端回写避免与 DB 真相源分裂
        data.pop("bangumi", None)

        # ── 开启 llm_match_assist 时校验 LLM api_key 已配置 ──
        # 拒绝原因须为"需先配置 LLM"。HTTPException 需透传，
        # 不能被下方 except Exception 吞掉成 500。
        if _llm_match_assist_will_be_enabled(data) and not (
            _effective_llm_api_key_nonempty(data)
        ):
            raise HTTPException(status_code=400, detail="需先配置 LLM")

        # 更新常规配置
        with config_manager.batch():
            password_updated = False
            for section, items in data.items():
                # 将下划线转换为连字符，以匹配配置文件格式
                normalized_section = section.replace("_", "-")
                for key, value in items.items():
                    # 特殊处理auth段的password字段
                    if normalized_section == "auth" and key == "password":
                        # 如果提交的密码为空，跳过更新（保持现有密码不变）
                        if not value or str(value).strip() == "":
                            logger.debug("跳过空密码更新，保持现有密码不变")
                            continue

                        # 检查密码是否需要加密（如果长度小于64，说明是明文密码）
                        if len(str(value)) < 64:
                            # 获取当前的secret_key用于加密
                            auth_config = security_manager.get_auth_config()
                            encrypted_password = security_manager.hash_password(
                                str(value), auth_config["secret_key"]
                            )
                            config_manager.set_config(
                                normalized_section, key, encrypted_password
                            )
                            password_updated = True
                            logger.info("密码已在保存时自动加密")
                        else:
                            # 已经是加密密码，直接保存
                            config_manager.set_config(normalized_section, key, value)
                    else:
                        if is_sensitive_ini_field(normalized_section, key) and (
                            value is None
                            or str(value).strip() == ""
                            or str(value).startswith("***")
                        ):
                            logger.debug(
                                "跳过空/掩码敏感字段更新: %s.%s",
                                normalized_section,
                                key,
                            )
                            continue
                        # 其他配置项正常保存（敏感项在 set_config 中加密）
                        config_manager.set_config(normalized_section, key, value)

            # 保存配置
            config_manager.save_config()

        new_feiniu_enabled = bool(
            config_manager.get_feiniu_config().get("enabled", False)
        )
        if old_feiniu_enabled != new_feiniu_enabled:
            if new_feiniu_enabled:
                feiniu_sync_service.set_min_update_watermark_now()
                logger.info("飞牛已启用：同步起点已设为当前时刻（不追溯历史观看记录）")
            else:
                feiniu_sync_service.clear_min_update_watermark()
                logger.info("飞牛已关闭：已清除同步起点水位")

        # ── 统一联动：遍历本次变更的 section，通过 SectionMeta 驱动 ──
        from ..core.config_schema import (
            multi_instance_prefixes,
            scheduler_id_for_section,
        )
        from ..core.scheduler_registry import scheduler_registry

        changed_sections = set()
        for section in data.keys():
            normalized = section.replace("_", "-")
            # 多实例段归一化：webhook-1 → webhook, email-2 → email
            for prefix in multi_instance_prefixes():
                if normalized.startswith(f"{prefix}-"):
                    normalized = prefix
                    break
            changed_sections.add(normalized)

        for section in changed_sections:
            # 调度器联动（通过 SectionMeta.scheduler_id 反查）
            sid = scheduler_id_for_section(section)
            if sid:
                await scheduler_registry.apply_config_by_section(section)

            # 通知配置段（notify-webhook / notify-email 等）由通知配置接口
            # 在保存后调用 _reload_notification_channels 重新装配渠道，
            # 此处无需重复处理。

            # LLM 客户端重置（llm 段或 summary 段变更时）
            if section in ("llm", "summary"):
                reset_llm_client()

        # 如果密码被更新，需要重新初始化安全管理器以确保运行时状态一致
        if password_updated:
            await asyncio.to_thread(security_manager._init_auth_config)
            logger.info("密码更新完成，认证配置已重新加载")

        return {"status": "success", "message": "配置更新成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"更新配置失败: {e}")
        raise HTTPException(status_code=500, detail=f"更新配置失败: {str(e)}")


@router.get("/config/backups")
async def get_config_backups(_=Depends(get_current_user_flexible)) -> dict[str, Any]:
    """获取配置备份列表"""
    try:
        backups = await asyncio.to_thread(_list_config_backups)
        return {"status": "success", "data": {"backups": backups}}
    except Exception as e:
        logger.error(f"获取配置备份列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取配置备份列表失败: {str(e)}")


@router.get("/config/backup/{filename}")
async def get_config_backup(
    filename: str, _=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    """获取特定配置备份内容"""
    try:
        content = await asyncio.to_thread(_read_config_backup, filename)
        return {"status": "success", "data": {"filename": filename, "content": content}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取配置备份失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取配置备份失败: {str(e)}")


@router.delete("/config/backup/{filename}")
async def delete_config_backup(
    filename: str, _=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    """删除配置备份文件"""
    try:
        await asyncio.to_thread(_delete_config_backup, filename)
        return {"status": "success", "message": "备份文件删除成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除配置备份失败: {e}")
        raise HTTPException(status_code=500, detail=f"删除配置备份失败: {str(e)}")


@router.post("/config/backup")
async def create_config_backup(
    _=Depends(get_current_user_flexible),
) -> dict[str, Any]:
    """创建配置备份"""
    try:
        backup_filename = await asyncio.to_thread(_create_config_backup)
        return {
            "status": "success",
            "message": "配置备份创建成功",
            "data": {"filename": backup_filename},
        }
    except Exception as e:
        logger.error(f"创建配置备份失败: {e}")
        raise HTTPException(status_code=500, detail=f"创建配置备份失败: {str(e)}")


@router.post("/config/restore/{filename}")
async def restore_config_backup(
    filename: str, _=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    """恢复配置备份，并联动刷新受配置驱动的调度器"""
    try:
        await asyncio.to_thread(_restore_config_backup, filename)

        from ..core.config_schema import (
            SECTIONS,
            scheduler_id_for_section,
        )
        from ..core.scheduler_registry import scheduler_registry

        sections = set(config_manager.get_config_parser().sections()) | set(
            SECTIONS.keys()
        )
        for section in sections:
            if scheduler_id_for_section(section):
                await scheduler_registry.apply_config_by_section(section)

        return {"status": "success", "message": "配置恢复成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"恢复配置备份失败: {e}")
        raise HTTPException(status_code=500, detail=f"恢复配置备份失败: {str(e)}")


@router.post("/config/backups/cleanup")
async def cleanup_config_backups(
    request: Request, _=Depends(get_current_user_flexible)
) -> dict[str, Any]:
    """清理配置备份"""
    try:
        data = await request.json()
        strategy = data.get("strategy", "recent")
        deleted_count = await asyncio.to_thread(_cleanup_config_backups, strategy, data)
        if deleted_count == 0:
            return {"status": "success", "message": "没有备份文件需要清理"}
        return {
            "status": "success",
            "message": f"清理完成，删除了 {deleted_count} 个备份文件",
        }
    except Exception as e:
        logger.error(f"清理配置备份失败: {e}")
        raise HTTPException(status_code=500, detail=f"清理配置备份失败: {str(e)}")


@router.post("/config/auth/refresh-webhook-key")
async def refresh_webhook_key(_=Depends(get_current_user_flexible)) -> dict[str, Any]:
    """刷新webhook密钥"""
    try:
        new_webhook_key = await asyncio.to_thread(security_manager.refresh_webhook_key)
        return {
            "status": "success",
            "message": "webhook密钥刷新成功",
            "data": {"webhook_key": new_webhook_key},
        }
    except Exception as e:
        logger.error(f"刷新webhook密钥失败: {e}")
        raise HTTPException(status_code=500, detail=f"刷新webhook密钥失败: {str(e)}")
