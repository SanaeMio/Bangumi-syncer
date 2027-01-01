"""调度器注册表（SchedulerRegistry）

集中管理所有调度器实例，作为 lifespan 启停、配置保存联动、状态查询的单一入口。
替代原先散落在 main.py（6 行 start/stop 列表）和 config.py（4 个 try/except 联动）的硬编码。

两种注册模式：
- ``register_spec(JobSpec)``：INI 驱动的单 job 调度器（feiniu/fongmi/archive/replay）
  JobSpec 声明 scheduler_id / 关联配置段 / 预 reload 钩子，runner 持有 BaseScheduler 实例。
- ``register_instance(scheduler_id, scheduler)``：命令式调度器（trakt）
  scheduler 需实现 ``async start()`` / ``async stop()`` / ``get_all_jobs_status()`` 鸭子接口。

与 SectionMeta 的联动：
- ``apply_config_by_section(section)`` 通过 ``scheduler_id_for_section(section)``
  反查 scheduler_id，找到对应 spec/instance 并触发 ``apply_config_after_save``。
  若该 section 无 scheduler_id 关联或调度器未注册，静默跳过。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .config_schema import scheduler_id_for_section
from .logging import logger


async def wait_scheduler_stopped(scheduler: Any, max_yields: int = 10) -> bool:
    """等待 AsyncIOScheduler 真正完成异步关闭。

    APScheduler 3.x 的 ``AsyncIOScheduler.shutdown()`` 通过
    ``call_soon_threadsafe`` 把实际关闭投递回事件循环；调用后立即返回。
    stop 流程需要多次让出事件循环，确保 state 变为 stopped（以及被取消的
    job task 取消回调）真正执行，再继续关闭线程池/数据库。
    """
    for _ in range(max_yields):
        if not getattr(scheduler, "running", False):
            # 再让出一次，给被取消的 job task 执行 finally 清理的机会
            await asyncio.sleep(0)
            return True
        await asyncio.sleep(0)
    return not getattr(scheduler, "running", False)


@runtime_checkable
class SchedulerInstance(Protocol):
    """命令式调度器鸭子接口（trakt 等非 INI 驱动调度器）"""

    async def start(self) -> bool: ...

    async def stop(self) -> bool: ...

    def get_all_jobs_status(self) -> dict[str, dict]: ...


@dataclass(frozen=True)
class JobSpec:
    """INI 驱动单 job 调度器的声明式描述

    runner 持有 BaseScheduler 实例，Registry 仅做编排，不替代 BaseScheduler 的内部逻辑。
    pre_reload_hook 用于 archive 等需要在 apply_config_after_save 前重载单例配置的场景。
    """

    scheduler_id: str  # 与 SectionMeta.scheduler_id 对应，如 "feiniu"
    runner: Any  # BaseScheduler 实例，需实现 start/stop/apply_config_after_save
    pre_reload_hook: Any = field(default=None)  # Optional[() -> None]


class SchedulerRegistry:
    """调度器注册表单例"""

    def __init__(self) -> None:
        self._specs: dict[str, JobSpec] = {}
        self._instances: dict[str, SchedulerInstance] = {}
        self._display_names: dict[str, str] = {}

    # ===== 注册 =====

    def register_spec(self, spec: JobSpec) -> None:
        """注册 INI 驱动的单 job 调度器"""
        if spec.scheduler_id in self._specs:
            logger.warning("JobSpec 重复注册，覆盖: %s", spec.scheduler_id)
        if spec.scheduler_id in self._instances:
            logger.warning(
                "scheduler_id %s 已作为 instance 注册，将被 spec 覆盖",
                spec.scheduler_id,
            )
            self._instances.pop(spec.scheduler_id, None)
        self._specs[spec.scheduler_id] = spec

    def register_instance(
        self, scheduler_id: str, scheduler: SchedulerInstance
    ) -> None:
        """注册命令式调度器（trakt 等 DB 驱动多用户调度器）"""
        if scheduler_id in self._instances:
            logger.warning("scheduler instance 重复注册，覆盖: %s", scheduler_id)
        if scheduler_id in self._specs:
            logger.warning(
                "scheduler_id %s 已作为 spec 注册，将被 instance 覆盖",
                scheduler_id,
            )
            self._specs.pop(scheduler_id, None)
        self._instances[scheduler_id] = scheduler

    def set_display_name(self, scheduler_id: str, display_name: str) -> None:
        """覆盖状态卡上的展示名（插件中文名优先于 SectionMeta）。"""
        self._display_names[scheduler_id] = display_name

    def unregister(self, scheduler_id: str) -> None:
        """移除登记（调用方应先 stop_one）。"""
        self._specs.pop(scheduler_id, None)
        self._instances.pop(scheduler_id, None)
        self._display_names.pop(scheduler_id, None)

    # ===== 查询 =====

    def get(self, scheduler_id: str) -> Any | None:
        """按 id 查调度器（spec.runner 或 instance）"""
        spec = self._specs.get(scheduler_id)
        if spec:
            return spec.runner
        return self._instances.get(scheduler_id)

    def all_scheduler_ids(self) -> list[str]:
        """所有已注册调度器 id"""
        return list(self._specs.keys()) + list(self._instances.keys())

    def get_all_jobs_status(self) -> dict[str, dict]:
        """汇总所有调度器的 job 状态

        spec 调度器通过 APScheduler get_job 获取单 job 状态；
        instance 调度器通过 get_all_jobs_status() 获取多 job 状态。
        """
        status: dict[str, dict] = {}
        for _sid, spec in self._specs.items():
            runner = spec.runner
            sched = getattr(runner, "scheduler", None)
            job_id = getattr(runner, "JOB_ID", "")
            if sched and job_id:
                job = sched.get_job(job_id)
                if job:
                    status[job_id] = {
                        "name": job.name,
                        "next_run_time": (
                            job.next_run_time.timestamp() if job.next_run_time else None
                        ),
                        "trigger": str(job.trigger),
                    }
        for sid, inst in self._instances.items():
            try:
                inst_status = inst.get_all_jobs_status()
                if isinstance(inst_status, dict):
                    status.update(inst_status)
            except Exception as e:
                logger.debug("获取 %s 调度器状态失败: %s", sid, e)
        return status

    def get_status_list(self) -> list[dict]:
        """返回调度器状态列表（带 display_name），供前端状态卡展示

        每个元素结构：
        ```
        {
            "scheduler_id": "feiniu",
            "display_name": "飞牛影视",  # 从 SectionMeta 取
            "jobs": [
                {"job_id": "feiniu_sync", "name": "...", "next_run_time": 123.0, "trigger": "*/15 * * * *"}
            ]
        }
        ```
        """
        from .config_schema import SECTIONS, sections_for_scheduler

        result: list[dict] = []
        for sid in self.all_scheduler_ids():
            display_name = self._display_names.get(sid, sid)
            if display_name == sid:
                for sec_name in sections_for_scheduler(sid):
                    meta = SECTIONS.get(sec_name)
                    if meta:
                        display_name = meta.display_name
                        break

            jobs: list[dict] = []
            # spec 调度器：单 job
            spec = self._specs.get(sid)
            if spec:
                runner = spec.runner
                sched = getattr(runner, "scheduler", None)
                job_id = getattr(runner, "JOB_ID", "")
                if sched and job_id:
                    job = sched.get_job(job_id)
                    if job:
                        jobs.append(
                            {
                                "job_id": job.id,
                                "name": job.name,
                                "next_run_time": (
                                    job.next_run_time.timestamp()
                                    if job.next_run_time
                                    else None
                                ),
                                "trigger": str(job.trigger),
                            }
                        )
            # instance 调度器：多 job
            inst = self._instances.get(sid)
            if inst:
                try:
                    inst_status = inst.get_all_jobs_status()
                    if isinstance(inst_status, dict):
                        for jid, jinfo in inst_status.items():
                            jobs.append({"job_id": str(jid), **jinfo})
                        # SectionMeta 未提供 display_name 时，回退到 instance job 的 name
                        if display_name == sid and inst_status:
                            first_name = next(
                                (
                                    j.get("name")
                                    for j in inst_status.values()
                                    if j.get("name")
                                ),
                                None,
                            )
                            if first_name:
                                display_name = first_name
                except Exception as e:
                    logger.debug("获取 %s 调度器状态失败: %s", sid, e)

            result.append(
                {
                    "scheduler_id": sid,
                    "display_name": display_name,
                    "jobs": jobs,
                }
            )
        return result

    # ===== 生命周期 =====

    async def start_all(self) -> None:
        """启动所有已注册调度器（spec 优先，instance 随后）"""
        for sid, spec in self._specs.items():
            try:
                await spec.runner.start()
            except Exception as e:
                logger.error("%s 调度器启动异常: %s", sid, e)
        for sid, inst in self._instances.items():
            try:
                await inst.start()
            except Exception as e:
                logger.error("%s 调度器启动异常: %s", sid, e)

    async def stop_all(self) -> None:
        """停止所有已注册调度器（instance 优先，spec 随后）"""
        for sid, inst in self._instances.items():
            try:
                await inst.stop()
            except Exception as e:
                logger.error("停止%s调度器失败: %s", sid, e)
        for sid, spec in self._specs.items():
            try:
                await spec.runner.stop()
            except Exception as e:
                logger.error("停止%s调度器失败: %s", sid, e)

    async def start_one(self, scheduler_id: str) -> bool:
        """启动单个已注册调度器。"""
        spec = self._specs.get(scheduler_id)
        if spec:
            try:
                await spec.runner.start()
                return True
            except Exception as e:
                logger.error("%s 调度器启动异常: %s", scheduler_id, e)
                return False
        inst = self._instances.get(scheduler_id)
        if inst:
            try:
                return bool(await inst.start())
            except Exception as e:
                logger.error("%s 调度器启动异常: %s", scheduler_id, e)
                return False
        return False

    async def stop_one(self, scheduler_id: str) -> bool:
        """停止单个已注册调度器。"""
        spec = self._specs.get(scheduler_id)
        if spec:
            try:
                await spec.runner.stop()
                return True
            except Exception as e:
                logger.error("停止%s调度器失败: %s", scheduler_id, e)
                return False
        inst = self._instances.get(scheduler_id)
        if inst:
            try:
                return bool(await inst.stop())
            except Exception as e:
                logger.error("停止%s调度器失败: %s", scheduler_id, e)
                return False
        return False

    async def run_job_now(self, scheduler_id: str, job_id: str | None = None) -> bool:
        """立即触发一次任务（若 runner 提供 run_now / run_once）。"""
        runner = self.get(scheduler_id)
        if runner is None:
            return False
        for name in ("run_now", "run_once", "run_job_now"):
            fn = getattr(runner, name, None)
            if callable(fn):
                try:
                    result = fn() if job_id is None else fn(job_id)
                    if hasattr(result, "__await__"):
                        await result
                    return True
                except TypeError:
                    result = fn()
                    if hasattr(result, "__await__"):
                        await result
                    return True
                except Exception as e:
                    logger.error("%s 立即运行失败: %s", scheduler_id, e)
                    return False
        sched = getattr(runner, "scheduler", None)
        target_id = job_id or getattr(runner, "JOB_ID", "")
        if sched is not None and target_id:
            try:
                job = sched.get_job(target_id)
                if job is None:
                    return False
                from datetime import datetime

                job.modify(
                    next_run_time=datetime.now(
                        job.next_run_time.tzinfo if job.next_run_time else None
                    )
                )
                return True
            except Exception as e:
                logger.error("%s 立即运行失败: %s", scheduler_id, e)
                return False
        return False

    # ===== 配置联动 =====

    def refresh_scheduler_configs(self) -> None:
        """刷新所有调度器缓存的全局配置（不启动/停止调度器）。"""
        for _sid, spec in self._specs.items():
            refresh = getattr(spec.runner, "refresh_scheduler_config", None)
            if callable(refresh):
                refresh()
        for _sid, inst in self._instances.items():
            refresh = getattr(inst, "refresh_scheduler_config", None)
            if callable(refresh):
                refresh()

    async def apply_global_scheduler_config(
        self, *, timezone_changed: bool = False
    ) -> None:
        """应用 [scheduler] 全局配置变更（超时/时区）。

        - 时区变化：停止并按新时区重建各调度器（APScheduler 实例时区创建时固化）。
        - 仅超时等参数变化：刷新缓存并重注册任务，不重启调度器。
        """
        for _sid, spec in self._specs.items():
            runner = spec.runner
            refresh = getattr(runner, "refresh_scheduler_config", None)
            if callable(refresh):
                refresh()
            try:
                if timezone_changed:
                    await runner.stop()
                    await runner.start()
                else:
                    await runner.apply_config_after_save()
            except Exception as e:
                logger.error("%s 调度器全局配置更新失败: %s", _sid, e)

        for sid, inst in self._instances.items():
            refresh = getattr(inst, "refresh_scheduler_config", None)
            if callable(refresh):
                refresh()
            try:
                if timezone_changed:
                    await inst.stop()
                    await inst.start()
                else:
                    apply = getattr(inst, "apply_config_after_save", None)
                    if callable(apply):
                        await apply()
            except Exception as e:
                logger.error("%s 调度器全局配置更新失败: %s", sid, e)

    async def apply_config_by_section(self, section: str) -> None:
        """配置保存后按 section 反查并联动对应调度器

        通过 SectionMeta.scheduler_id 反查；无关联或未注册则静默跳过。
        spec 调度器：先执行 pre_reload_hook（如有），再调 apply_config_after_save。
        instance 调度器：不参与 INI 联动（trakt 配置在 DB，由 API 直调）。
        """
        scheduler_id = scheduler_id_for_section(section)
        if not scheduler_id:
            for candidate in (
                section,
                section.replace("-", "_"),
                section.replace("_", "-"),
            ):
                if candidate in self._specs or candidate in self._instances:
                    scheduler_id = candidate
                    break
        if not scheduler_id:
            return
        spec = self._specs.get(scheduler_id)
        if not spec:
            # instance 调度器不参与 INI 联动，静默跳过
            return
        try:
            if spec.pre_reload_hook is not None:
                spec.pre_reload_hook()
            await spec.runner.apply_config_after_save()
        except Exception as e:
            logger.warning("%s 调度器随配置更新失败: %s", scheduler_id, e)


# 模块级单例
scheduler_registry = SchedulerRegistry()
