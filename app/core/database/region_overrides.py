"""条目制作地区手动纠正仓库（Layer 0 覆写）。

采用极小表 + 进程内 dict 内存缓存设计：
- 同步热路径读取走 O(1) 内存字典查表，零 SQLite 开销、零网络开销；
- 写入 / 删除 / 清空时同步刷新内存缓存；
- 还原点导入替换数据库文件后调用 ``invalidate_cache()`` 重新加载。
"""

from __future__ import annotations

import threading
import time
from typing import Any

from ...utils.region_detector import VALID_REGION_SET
from .base_repository import BaseRepository


class SubjectRegionOverrideRepository(BaseRepository):
    """Bangumi 条目制作地区手动纠正仓库。"""

    _TABLE = "subject_region_overrides"

    def __init__(self, conn) -> None:
        super().__init__(conn)
        self._cache_lock = threading.RLock()
        self._cache: dict[str, str] | None = None
        self._ensure_table()

    def _ensure_table(self) -> None:
        """创建表（幂等）。"""

        def _write(conn):
            conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {self._TABLE} (
                    subject_id TEXT PRIMARY KEY,
                    region     TEXT NOT NULL,
                    bgm_title  TEXT NOT NULL DEFAULT '',
                    updated_at INTEGER NOT NULL
                )
                """
            )
            conn.commit()

        self._run_write(_write, error_msg="创建条目地区纠正表失败")

    def invalidate_cache(self) -> None:
        """清空内存缓存，下次读取时从数据库重新加载。"""
        with self._cache_lock:
            self._cache = None

    def _load_cache_locked(self) -> dict[str, str]:
        if self._cache is not None:
            return self._cache

        def _read(conn):
            cursor = conn.execute(f"SELECT subject_id, region FROM {self._TABLE}")
            return {
                str(row[0]): str(row[1])
                for row in cursor.fetchall()
                if row[0] and str(row[1]) in VALID_REGION_SET
            }

        loaded = self._run_read(
            _read,
            error_msg="加载条目地区纠正缓存失败",
            default={},
        )
        self._cache = loaded
        return loaded

    def get_region(self, subject_id: str | int) -> str | None:
        """按 subject_id 读取手动纠正的地区代码（O(1) 内存缓存）。"""
        sid = str(subject_id or "").strip()
        if not sid:
            return None
        with self._cache_lock:
            cache = self._load_cache_locked()
            return cache.get(sid)

    def set_override(
        self,
        subject_id: str | int,
        region: str,
        bgm_title: str = "",
    ) -> dict[str, Any]:
        """新增或更新一条条目地区纠正记录，并同步刷新内存缓存。"""
        sid = str(subject_id or "").strip()
        if not sid:
            raise ValueError("条目 ID 不能为空")
        norm_region = str(region or "").strip().lower()
        if norm_region not in VALID_REGION_SET:
            raise ValueError(f"不支持的地区代码: {region}")
        title = str(bgm_title or "").strip()
        now = int(time.time())

        def _write(conn):
            conn.execute(
                f"""
                INSERT INTO {self._TABLE} (subject_id, region, bgm_title, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(subject_id) DO UPDATE SET
                    region = excluded.region,
                    bgm_title = CASE
                        WHEN excluded.bgm_title != '' THEN excluded.bgm_title
                        ELSE {self._TABLE}.bgm_title
                    END,
                    updated_at = excluded.updated_at
                """,
                (sid, norm_region, title, now),
            )
            cursor = conn.execute(
                f"SELECT subject_id, region, bgm_title, updated_at "
                f"FROM {self._TABLE} WHERE subject_id = ?",
                (sid,),
            )
            return cursor.fetchone()

        with self._cache_lock:
            row = self._run_write(
                _write,
                error_msg="保存条目地区纠正失败",
                default=None,
            )
            if row is None:
                raise RuntimeError("保存条目地区纠正失败")

            if self._cache is not None:
                self._cache[sid] = norm_region

        return {
            "subject_id": str(row[0]),
            "region": str(row[1]),
            "bgm_title": str(row[2] or ""),
            "updated_at": int(row[3] or now),
        }

    def delete_override(self, subject_id: str | int) -> bool:
        """删除单条地区纠正记录，恢复自动识别。"""
        sid = str(subject_id or "").strip()
        if not sid:
            return False

        def _write(conn):
            cursor = conn.execute(
                f"DELETE FROM {self._TABLE} WHERE subject_id = ?",
                (sid,),
            )
            return cursor.rowcount

        with self._cache_lock:
            affected = self._run_write(
                _write,
                error_msg="删除条目地区纠正失败",
                default=0,
            )
            if self._cache is not None:
                self._cache.pop(sid, None)
        return affected > 0

    def clear_overrides(self) -> int:
        """清空全部地区纠正记录。"""

        def _write(conn):
            cursor = conn.execute(f"DELETE FROM {self._TABLE}")
            return cursor.rowcount

        with self._cache_lock:
            affected = self._run_write(
                _write,
                error_msg="清空条目地区纠正失败",
                default=0,
            )
            self._cache = {}
        return int(affected or 0)

    def list_overrides(self) -> list[dict[str, Any]]:
        """按更新时间倒序列出全部地区纠正记录。"""

        def _read(conn):
            cursor = conn.execute(
                f"SELECT subject_id, region, bgm_title, updated_at "
                f"FROM {self._TABLE} ORDER BY updated_at DESC, subject_id ASC"
            )
            return [
                {
                    "subject_id": str(row[0]),
                    "region": str(row[1]),
                    "bgm_title": str(row[2] or ""),
                    "updated_at": int(row[3] or 0),
                }
                for row in cursor.fetchall()
            ]

        return self._run_read(
            _read,
            error_msg="列出条目地区纠正记录失败",
            default=[],
        )
