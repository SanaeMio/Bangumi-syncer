"""
配置相关API
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..core.config import config_manager, to_bool
from ..core.config_secret_crypto import (
    decrypt_api_config_payload,
    is_sensitive_ini_field,
)
from ..core.logging import logger
from ..core.security import security_manager
from ..services.config_runtime import config_runtime
from .deps import get_current_user_flexible

router = APIRouter(prefix="/api", tags=["config"])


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

        previous_snapshot = config_manager.get_raw_snapshot()

        # 更新常规配置
        with config_manager.batch():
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

        # 统一热重载：通过快照差异驱动调度器/通知/LLM/认证/飞牛等联动
        await config_runtime.apply_config_changes(previous_snapshot=previous_snapshot)

        return {"status": "success", "message": "配置更新成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"更新配置失败: {e}")
        raise HTTPException(status_code=500, detail=f"更新配置失败: {str(e)}")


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
