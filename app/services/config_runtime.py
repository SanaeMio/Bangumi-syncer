"""配置热重载统一运行时同步器。

所有配置变更入口（Web 保存、外部手改配置检测、还原点导入）都通过本模块
把变更应用到调度器、通知渠道、LLM 客户端、认证、飞牛水位等运行时对象，
避免副作用散落在各 API 中。
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from ..core.config import config_manager, to_bool
from ..core.config_schema import multi_instance_prefixes
from ..core.logging import logger


@dataclass
class ConfigReloadReport:
    """一次热重载的结果摘要（用于日志/测试）。"""

    changed_sections: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def normalize_changed_section(section: str) -> str:
    """把多实例段名归一化到父段（如 notify-email-1 → notify-email）。"""
    for prefix in multi_instance_prefixes():
        if section == prefix or section.startswith(prefix + "-"):
            return prefix
    return section


def normalize_changed_sections(sections: set[str]) -> set[str]:
    return {normalize_changed_section(s) for s in sections}


def _diff_sections(
    previous: dict[str, dict[str, str]], current: dict[str, dict[str, str]]
) -> set[str]:
    changed: set[str] = set()
    for section in set(previous) | set(current):
        if previous.get(section) != current.get(section):
            changed.add(section)
    return changed


def _raw_bool(snapshot: dict[str, dict[str, str]], section: str, key: str) -> bool:
    value = (snapshot.get(section) or {}).get(key)
    return to_bool(value, False)


class ConfigRuntime:
    """配置运行时热重载协调器（进程级单例）。"""

    def __init__(self) -> None:
        self._apply_lock = asyncio.Lock()
        self._snapshot: dict[str, dict[str, str]] | None = None
        self._applied_version = -1
        self._loop: asyncio.AbstractEventLoop | None = None
        self._listener_registered = False
        self._suspend_depth = 0
        self._suspend_lock = threading.Lock()

    # ------------------------------------------------------------------
    # 生命周期 / 外部配置修改监听
    # ------------------------------------------------------------------

    def bind_event_loop(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        """绑定主事件循环并注册配置变更监听器（应用启动时调用）。"""
        if loop is None:
            loop = asyncio.get_running_loop()
        self._loop = loop
        self._snapshot = config_manager.get_raw_snapshot()
        self._applied_version = config_manager.get_config_version()
        if not self._listener_registered:
            config_manager.register_config_change_listener(self._on_config_changed)
            self._listener_registered = True

    def reset_for_tests(self) -> None:
        """复位内部状态（测试用）。"""
        self._snapshot = None
        self._applied_version = -1
        self._loop = None
        self._suspend_depth = 0

    @contextmanager
    def suspend_external_reload(self) -> Iterator[None]:
        """暂停外部监听器自动排队（导入/恢复等显式全量重载期间使用）。"""
        with self._suspend_lock:
            self._suspend_depth += 1
        try:
            yield
        finally:
            with self._suspend_lock:
                self._suspend_depth = max(0, self._suspend_depth - 1)

    def _is_suspended(self) -> bool:
        with self._suspend_lock:
            return self._suspend_depth > 0

    def _on_config_changed(self) -> None:
        """配置保存/重载后的同步监听器：把热重载调度到主事件循环。"""
        if self._is_suspended():
            return
        if config_manager.is_config_degraded():
            logger.warning("配置处于降级状态，跳过自动热重载副作用")
            return
        loop = self._loop
        if loop is None or loop.is_closed() or not loop.is_running():
            return
        try:
            asyncio.run_coroutine_threadsafe(self.apply_config_changes(), loop)
        except RuntimeError:
            # 事件循环正在关闭
            pass

    # ------------------------------------------------------------------
    # 增量热重载
    # ------------------------------------------------------------------

    async def apply_config_changes(
        self,
        changed_sections: set[str] | None = None,
        previous_snapshot: dict[str, dict[str, str]] | None = None,
        *,
        force: bool = False,
    ) -> ConfigReloadReport:
        """按变更配置段应用运行时副作用；幂等且按快照去重。"""
        async with self._apply_lock:
            new_snapshot = config_manager.get_raw_snapshot()
            prev = (
                previous_snapshot
                if previous_snapshot is not None
                else (self._snapshot or {})
            )
            version = config_manager.get_config_version()
            if (
                not force
                and version == self._applied_version
                and new_snapshot == self._snapshot
            ):
                # 已由监听器或前一次调用应用过该版本（API 显式调用与监听器可能并发）
                return ConfigReloadReport()
            diff = _diff_sections(prev, new_snapshot)

            raw_changed: set[str]
            if changed_sections is not None and not diff and changed_sections:
                raw_changed = set(changed_sections)
            else:
                raw_changed = diff

            report = ConfigReloadReport(changed_sections=sorted(raw_changed))

            if not force and not raw_changed and self._applied_version == version:
                self._snapshot = new_snapshot
                return report

            categories = normalize_changed_sections(raw_changed)
            # API 传入的是下划线形态时统一成段名连字符
            categories = {
                normalize_changed_section(c.replace("_", "-")) for c in categories
            }
            raw_for_scheduler = {s.replace("_", "-") for s in raw_changed}

            await self._apply_effects(
                prev,
                new_snapshot,
                raw_for_scheduler,
                categories,
                report,
            )
            self._snapshot = new_snapshot
            self._applied_version = version
            return report

    async def _apply_effects(
        self,
        prev: dict[str, dict[str, str]],
        new_snapshot: dict[str, dict[str, str]],
        raw_changed: set[str],
        categories: set[str],
        report: ConfigReloadReport,
    ) -> None:
        from ..core.scheduler_registry import scheduler_registry

        # 1. 调度器按 section 联动（spec 调度器）
        for raw_section in sorted(raw_changed):
            try:
                await scheduler_registry.apply_config_by_section(raw_section)
            except Exception as e:  # noqa: BLE001
                msg = f"调度器随 {raw_section} 更新失败: {e}"
                logger.warning(msg)
                report.errors.append(msg)

        # 2. [scheduler] 全局参数：时区变化时重建调度器，其余刷新缓存并重排任务
        if "scheduler" in categories:
            prev_tz = str(
                (prev.get("scheduler") or {}).get("timezone") or "Asia/Shanghai"
            )
            new_tz = str(
                config_manager.get("scheduler", "timezone", fallback="Asia/Shanghai")
                or "Asia/Shanghai"
            )
            try:
                await scheduler_registry.apply_global_scheduler_config(
                    timezone_changed=prev_tz.strip() != new_tz.strip()
                )
            except Exception as e:  # noqa: BLE001
                msg = f"调度器全局配置热重载失败: {e}"
                logger.warning(msg)
                report.errors.append(msg)

        # 3. 通知渠道重载
        if any(c.startswith("notify-") for c in categories):
            try:
                from .notification_service import notification_service

                await asyncio.to_thread(
                    notification_service.load_channels_from_config, config_manager
                )
            except Exception as e:  # noqa: BLE001
                msg = f"通知渠道热重载失败: {e}"
                logger.warning(msg)
                report.errors.append(msg)

        # 4. LLM 客户端与 archive 代理联动
        if categories & {"llm", "dev", "summary"}:
            try:
                from .llm import reset_llm_client

                reset_llm_client()
            except Exception as e:  # noqa: BLE001
                msg = f"LLM 客户端重置失败: {e}"
                logger.warning(msg)
                report.errors.append(msg)

        if "dev" in categories:
            try:
                from app.plugins.builtin.bangumi_archive.archive import bangumi_archive

                await asyncio.to_thread(bangumi_archive.reload_config)
            except Exception as e:  # noqa: BLE001
                msg = f"Archive 配置重载失败: {e}"
                logger.warning(msg)
                report.errors.append(msg)

        # 5. summary 任务调度
        if "summary" in categories:
            try:
                from app.plugins.builtin.summary.scheduler import summary_scheduler

                await summary_scheduler.apply_config_after_save()
            except Exception as e:  # noqa: BLE001
                msg = f"Summary 调度器热重载失败: {e}"
                logger.warning(msg)
                report.errors.append(msg)

        # 6. 认证配置与登录会话
        if "auth" in categories:
            prev_auth = prev.get("auth") or {}
            new_auth = new_snapshot.get("auth") or {}
            credentials_changed = any(
                str(prev_auth.get(k, "") or "") != str(new_auth.get(k, "") or "")
                for k in ("username", "password", "secret_key")
            )
            try:
                from ..core.security import security_manager

                await asyncio.to_thread(security_manager._init_auth_config)
                if credentials_changed:
                    security_manager.active_sessions.clear()
            except Exception as e:  # noqa: BLE001
                msg = f"认证配置热重载失败: {e}"
                logger.warning(msg)
                report.errors.append(msg)

        # 7. 飞牛开关切换时同步水位
        if "feiniu" in categories:
            try:
                prev_enabled = _raw_bool(prev, "feiniu", "enabled")
                new_enabled = to_bool(
                    config_manager.get("feiniu", "enabled", fallback=False), False
                )
                if prev_enabled != new_enabled:
                    from app.plugins.builtin.feiniu.sync_service import (
                        feiniu_sync_service,
                    )

                    if new_enabled:
                        await asyncio.to_thread(
                            feiniu_sync_service.set_min_update_watermark_now
                        )
                        logger.info(
                            "飞牛已启用：同步起点已设为当前时刻（不追溯历史观看记录）"
                        )
                    else:
                        await asyncio.to_thread(
                            feiniu_sync_service.clear_min_update_watermark
                        )
                        logger.info("飞牛已关闭：已清除同步起点水位")
            except Exception as e:  # noqa: BLE001
                msg = f"飞牛水位联动失败: {e}"
                logger.warning(msg)
                report.errors.append(msg)

        # 8. Bangumi API 限速器随 [sync] 速率/突发配置重建
        if "sync" in categories:
            try:
                from ..utils.bangumi_api.rate_limit import reset_bgm_rate_limiter

                reset_bgm_rate_limiter()
            except Exception as e:  # noqa: BLE001
                msg = f"Bangumi API 限速器重载失败: {e}"
                logger.warning(msg)
                report.errors.append(msg)

    # ------------------------------------------------------------------
    # 全量重载（还原点导入等）
    # ------------------------------------------------------------------

    async def apply_full_reload(
        self, *, clear_sessions: bool = False, report_errors: list[str] | None = None
    ) -> ConfigReloadReport:
        """按当前配置与映射做一次完整运行时重载（不负责启停调度器）。"""
        async with self._apply_lock:
            report = ConfigReloadReport()
            errors = report_errors if report_errors is not None else report.errors

            def _run(label: str, fn: Any, *args: Any) -> None:
                try:
                    fn(*args)
                except Exception as e:  # noqa: BLE001
                    msg = f"{label}失败: {e}"
                    logger.warning(msg)
                    errors.append(msg)

            try:
                from .mapping_service import mapping_service

                await asyncio.to_thread(
                    _run, "映射重载", mapping_service.reload_custom_mappings
                )
            except Exception as e:  # noqa: BLE001
                logger.warning(f"映射重载失败: {e}")

            try:
                from .llm import reset_llm_client

                reset_llm_client()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"LLM 客户端重置失败: {e}")

            try:
                from .notification_service import notification_service

                await asyncio.to_thread(
                    _run,
                    "通知渠道重载",
                    notification_service.load_channels_from_config,
                    config_manager,
                )
            except Exception as e:  # noqa: BLE001
                logger.warning(f"通知渠道重载失败: {e}")

            try:
                from app.plugins.builtin.bangumi_archive.archive import bangumi_archive

                await asyncio.to_thread(
                    _run, "Archive 重载", bangumi_archive.reload_config
                )
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Archive 重载失败: {e}")

            try:
                from ..core.security import security_manager

                await asyncio.to_thread(
                    _run, "认证初始化", security_manager._init_auth_config
                )
                if clear_sessions:
                    security_manager.active_sessions.clear()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"认证初始化失败: {e}")

            try:
                from ..core.scheduler_registry import scheduler_registry

                scheduler_registry.refresh_scheduler_configs()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"调度器配置刷新失败: {e}")

            try:
                from ..utils.bangumi_api.rate_limit import reset_bgm_rate_limiter

                reset_bgm_rate_limiter()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Bangumi API 限速器重置失败: {e}")

            self._snapshot = config_manager.get_raw_snapshot()
            self._applied_version = config_manager.get_config_version()
            return report


config_runtime = ConfigRuntime()
