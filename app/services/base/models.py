"""驱动抽象基类的数据模型

为各驱动（feiniu/fongmi/trakt 等）提供统一的同步结果与观看记录基类。
各驱动可继承后扩展自己的字段。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class BaseSyncResult:
    """驱动同步结果基类

    字段与现有 FeiniuSyncResult / FongmiSyncResult 完全一致，
    各驱动可继承后添加扩展字段（如 FongmiSyncResult.discovered_devices）。
    """

    success: bool
    message: str
    synced_count: int = 0
    skipped_count: int = 0
    error_count: int = 0
    # 与手动/定时任务重叠被跳过（调度器据此避免发送空的批量汇总通知）
    skipped_due_to_overlap: bool = field(default=False, kw_only=True)


def sync_skipped_due_to_overlap(result: object) -> bool:
    """驱动同步结果是否因并发重叠而跳过（兼容 TraktSyncResult 等扩展类型）。"""
    return bool(getattr(result, "skipped_due_to_overlap", False))


@dataclass(frozen=True)
class BaseWatchRecord:
    """观看记录基类

    各驱动的 WatchRecord 可继承后扩展自己的字段
    （如 FongmiWatchRecord.device_ip、FeiniuWatchRecord.item_guid）。
    """

    title: str
    season: int
    episode: int
    release_date: str
    user_name: str
