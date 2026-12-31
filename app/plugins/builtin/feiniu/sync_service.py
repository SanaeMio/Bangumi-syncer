"""飞牛观看记录 → CustomItem → SyncService"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from app.core.config import config_manager
from app.core.database import FEINIU_MIN_UPDATE_WATERMARK_META_KEY, database_manager
from app.core.logging import logger
from app.models.sync import CustomItem
from app.plugins.builtin.feiniu.models import FeiniuWatchRecord
from app.plugins.builtin.feiniu.reader import fetch_completed_watch_records
from app.services.base.models import BaseSyncResult
from app.services.base.notifier_helpers import notify_source_event
from app.utils.media_type_detector import normalize_source_media_type

# 同步记录 / 通知中的来源标识（与 Plex、Trakt 等并列）
FEINIU_SYNC_SOURCE = "feiniu"


def _feiniu_detect_media_type(rec: FeiniuWatchRecord) -> str:
    """检测飞牛记录的媒体类型。

    返回值：movie / episode / real_action（飞牛的 item_type 只能表达这几种；
    OVA/OAD 不在请求侧细分 —— 它们与 episode 在下游无控制流差异）。

    飞牛**自带 item_type 字段**（权威声明），故直接采信；仅当 item_type
    缺失或无法识别时，才回退「有无季集信息」的结构化启发式。

    历史实现会先用标题关键词判 OVA/三次元，导致源的声明被覆盖 ——
    现已移除该路径（理由见 utils/media_type_detector.py 的模块说明）。
    """
    detected = normalize_source_media_type(rec.item_type or "")
    if detected:
        return detected

    # 回退：无可用 item_type 时，按「是否解析出季集」判定
    if rec.episode_from_db and rec.season_from_db:
        return "episode"
    if not rec.episode_from_db and not rec.season_from_db:
        return "movie"
    return "episode"


def ensure_feiniu_startup_watermark() -> None:
    """仅手改 config.ini 启用飞牛时：启动进程若尚无水位则立即写入，避免等到首次定时同步。"""
    cfg = config_manager.get_feiniu_config()
    if not cfg.get("enabled"):
        return
    db_path = (cfg.get("db_path") or "").strip()
    if not db_path or not Path(db_path).is_file():
        return
    if database_manager.get_feiniu_meta(FEINIU_MIN_UPDATE_WATERMARK_META_KEY):
        return
    database_manager.set_feiniu_min_update_watermark_now()


@dataclass
class FeiniuSyncResult(BaseSyncResult):
    """飞牛同步结果（继承 BaseSyncResult，无扩展字段）"""


class FeiniuSyncService:
    def _record_to_custom_item(self, rec: FeiniuWatchRecord) -> CustomItem | None:
        if rec.display_title.startswith("视频-"):
            return None
        ori = rec.original_title if rec.original_title else rec.display_title
        detected_type = _feiniu_detect_media_type(rec)
        # 驱动原始 payload：飞牛观看记录关键字段
        raw_payload = {
            "source": "feiniu",
            "username": rec.username,
            "item_guid": rec.item_guid,
            "display_title": rec.display_title,
            "original_title": rec.original_title,
            "season": rec.season,
            "episode": rec.episode,
            "release_date": rec.release_date,
            "item_type": rec.item_type,
            "update_time_ms": rec.update_time_ms,
        }
        # 非剧集类型（movie/ova/oad/real_action）统一按单集处理
        if detected_type in ("movie", "ova", "oad", "real_action"):
            return CustomItem(
                media_type=detected_type,
                title=rec.display_title.strip(),
                ori_title=ori if ori and str(ori).strip() else None,
                season=1,
                episode=1,
                release_date=rec.release_date or "",
                user_name=rec.username,
                source=FEINIU_SYNC_SOURCE,
                raw_payload=raw_payload,
            )
        return CustomItem(
            media_type="episode",
            title=rec.display_title,
            ori_title=ori,
            season=rec.season,
            episode=rec.episode,
            release_date=rec.release_date,
            user_name=rec.username,
            source=FEINIU_SYNC_SOURCE,
            raw_payload=raw_payload,
        )

    async def run_sync(
        self,
        *,
        user_filter: str | None = None,
        ignore_enabled: bool = False,
    ) -> FeiniuSyncResult:
        """飞牛同步入口：同一时刻只允许一个同步在运行，避免手动/定时重复。"""
        if getattr(self, "_sync_in_progress", False):
            logger.info("飞牛同步任务正在运行，跳过本次触发")
            return FeiniuSyncResult(
                True,
                "已有飞牛同步任务正在运行，跳过本次触发",
                skipped_due_to_overlap=True,
            )
        self._sync_in_progress = True
        try:
            return await self._run_sync_inner(
                user_filter=user_filter, ignore_enabled=ignore_enabled
            )
        finally:
            self._sync_in_progress = False

    async def _run_sync_inner(
        self,
        *,
        user_filter: str | None = None,
        ignore_enabled: bool = False,
    ) -> FeiniuSyncResult:
        cfg = config_manager.get_feiniu_config()
        if not ignore_enabled and not cfg.get("enabled"):
            return FeiniuSyncResult(True, "飞牛同步未启用", 0, 0, 0)

        db_path = (cfg.get("db_path") or "").strip()
        if not db_path:
            return FeiniuSyncResult(False, "未配置飞牛数据库路径 db_path", 0, 0, 1)

        uf = (
            user_filter
            if user_filter is not None
            else (cfg.get("user_filter") or "all")
        )

        # 前置阻塞 I/O（文件校验 + SQLite 水位 + 跨库读取 + 已同步集合）合并到线程执行
        prepared = await asyncio.to_thread(self._prepare_sync_data, db_path, uf, cfg)
        if isinstance(prepared, FeiniuSyncResult):
            # 准备阶段失败（如文件不存在）→ 触发拉取失败通知
            if not prepared.success:
                await asyncio.to_thread(
                    notify_source_event,
                    "feiniu",
                    "failed",
                    error_message=prepared.message,
                )
            return prepared
        records, synced_set = prepared

        # 拉取成功但记录为空 → 触发空结果通知
        if not records:
            await asyncio.to_thread(
                notify_source_event,
                "feiniu",
                "empty",
                message="飞牛数据库未拉取到任何观看记录",
                user_filter=uf,
            )

        from app.services.sync_service import sync_service  # 延迟导入避免循环依赖

        synced = skipped = errors = 0
        for rec in records:
            if (rec.user_guid, rec.item_guid) in synced_set:
                skipped += 1
                continue

            item = self._record_to_custom_item(rec)
            if not item:
                skipped += 1
                continue

            try:
                result = await asyncio.to_thread(
                    sync_service.sync_custom_item, item, FEINIU_SYNC_SOURCE
                )
            except Exception as e:
                logger.error(f"飞牛单条同步执行失败: {e}")
                errors += 1
                await asyncio.sleep(0.05)
                continue

            if result.status == "success":
                # SQLite 写入放入线程避免阻塞事件循环
                await asyncio.to_thread(
                    database_manager.save_feiniu_sync_history,
                    rec.user_guid,
                    rec.item_guid,
                    rec.update_time_ms or None,
                )
                synced_set.add((rec.user_guid, rec.item_guid))
                synced += 1
            elif result.status == "ignored":
                skipped += 1
            else:
                errors += 1
            await asyncio.sleep(0.05)

        ok = errors == 0
        return FeiniuSyncResult(
            ok,
            f"飞牛同步: 已提交 {synced}, 跳过 {skipped}, 失败 {errors}",
            synced,
            skipped,
            errors,
        )

    def _prepare_sync_data(
        self, db_path: str, uf: str, cfg: dict
    ) -> tuple[list, set] | FeiniuSyncResult:
        """同步执行前置数据准备（阻塞 I/O，需在线程中调用）。

        - 校验数据库文件存在性
        - 读取/创建飞牛水位
        - 跨库读取飞牛观看记录
        - 加载已同步集合

        返回 (records, synced_set) 或出错时返回 FeiniuSyncResult。
        """
        if not Path(db_path).is_file():
            return FeiniuSyncResult(False, f"数据库文件不存在: {db_path}", 0, 0, 1)

        # 仅同步水位建立之后（含首次运行写入时刻）在库中更新的记录，不追溯启用前存量
        wm_ms = database_manager.get_or_create_feiniu_min_update_watermark_ms()
        records = fetch_completed_watch_records(
            db_path,
            user_guid=str(uf),
            time_range=str(cfg.get("time_range") or "all"),
            limit=int(cfg.get("limit") or 100),
            min_percent=int(cfg.get("min_percent") or 85),
            min_update_time_ms=wm_ms,
        )

        # 一次性加载已同步集合，后续 O(1) 查找（消除 N+1 查询）
        user_guids = list({rec.user_guid for rec in records})
        synced_set = database_manager.get_feiniu_synced_set(user_guids)
        return records, synced_set

    # ------------------------------------------------------------------
    # 飞牛水位管理（API 层入口，避免跨层直访数据库）
    # ------------------------------------------------------------------

    def set_min_update_watermark_now(self) -> int:
        """将同步起点设为当前时刻（Web 勾选启用并保存时调用，不追溯历史）"""
        return database_manager.set_feiniu_min_update_watermark_now()

    def clear_min_update_watermark(self) -> None:
        """清除「启用后仅同步新进度」水位（飞牛关闭时调用）"""
        database_manager.clear_feiniu_min_update_watermark()


feiniu_sync_service = FeiniuSyncService()
