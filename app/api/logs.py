"""
日志相关API
"""

import asyncio
import datetime
import os
import shutil
from collections import deque
from collections.abc import Iterable, Iterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from ..core.config import config_manager
from ..core.logging import logger, resolved_dev_log_file_path
from ..utils.log_grouping import group_log_lines, parse_log_header
from .deps import get_current_user_flexible

router = APIRouter(prefix="/api", tags=["logs"])


class ClearLogsRequest(BaseModel):
    """清空日志请求体；未传或旧客户端省略时按不备份处理。"""

    backup: bool = False


_VALID_FILTER_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR"})


def _normalize_filter_level(level: str | None) -> str | None:
    """规范化级别筛选值；WARN 映射为 WARNING。"""
    raw = str(level or "").strip().upper()
    if raw == "WARN":
        return "WARNING"
    return raw or None


def _parse_limit(limit: str) -> int | None:
    """解析 limit：all/非法值表示不限；0 或负数表示不返回条目。"""
    if not limit or limit == "all":
        return None
    try:
        return int(limit)
    except (TypeError, ValueError):
        return None


def _empty_stats() -> dict[str, Any]:
    return {
        "size": 0,
        "lines": 0,
        "modified": None,
        "errors": 0,
        "matched_lines": 0,
    }


def _iter_log_entries(lines: Iterable[str]) -> Iterator[tuple[str | None, list[str]]]:
    """把日志行流式拆分为条目：(级别, 条目内全部行)。

    带时间戳/级别头的行开启新条目；紧随其后的无头行视为该条目的续行
    （例如 traceback）。纯无头文本文件每行独立成条。
    """
    current_level: str | None = None
    current_lines: list[str] = []
    current_has_header = False
    for raw_line in lines:
        header = parse_log_header(raw_line)
        is_header = header["timestamp"] is not None or header["level"] is not None
        if is_header or not (current_lines and current_has_header):
            if current_lines:
                yield current_level, current_lines
            current_level = header["level"]
            current_lines = [raw_line]
            current_has_header = is_header
        else:
            current_lines.append(raw_line)
    if current_lines:
        yield current_level, current_lines


def _truncate_log_entries(content: str, limit: int) -> str:
    """按日志条目截取最新 ``limit`` 条，堆栈续行随所属主条目保留。"""
    if limit <= 0 or not content:
        return ""
    entries = list(_iter_log_entries(content.splitlines(keepends=True)))
    if not entries:
        return ""
    return "".join(
        line for _entry_level, entry_lines in entries[-limit:] for line in entry_lines
    )


def _read_log_file(
    log_file_path: str,
    level: str | None,
    search: str | None,
    limit: str,
    grouped: bool = False,
    client_modified: str | None = None,
    client_size: str | None = None,
) -> dict:
    """同步读取日志文件并应用筛选（阻塞 I/O，需在线程中执行）。

    语义：
    - 每条日志以带时间戳/级别头的行开始，紧随其后的无头行视为该条的续行
      （如 traceback），筛选命中主行或任一续行时整条保留；纯无头文本文件
      每行独立成条。
    - 先筛选、再按 ``limit`` 取最新 N 条（N 按日志条目数计，续行不单独计数）。
    - ``stats.lines`` / ``stats.errors`` 为整文件总行数 / 整文件 ERROR 条目数；
      ``stats.matched_lines`` 为本次筛选并截断后返回的物理行数。
    - 传入与当前文件一致的 ``client_modified``/``client_size`` 时直接返回
      ``{"not_modified": True}``，供日志页轮询避免无变化时的全量读取。
    """
    if not os.path.exists(log_file_path):
        result: dict[str, Any] = {"stats": _empty_stats()}
        if grouped:
            result["groups"] = []
            result["orphans"] = []
            result["debug_mode"] = config_manager.get("dev", "debug", fallback=False)
        else:
            result["content"] = ""
        return result

    file_stats = os.stat(log_file_path)
    file_size = file_stats.st_size
    file_modified = file_stats.st_mtime
    current_modified = file_modified * 1000
    if client_modified is not None and client_size is not None:
        try:
            if (
                int(client_size) == file_size
                and abs(float(client_modified) - current_modified) < 0.001
            ):
                return {"not_modified": True}
        except (TypeError, ValueError):
            pass

    target_level = _normalize_filter_level(level)
    if target_level is not None and target_level not in _VALID_FILTER_LEVELS:
        # 无效级别按无匹配处理，避免退化为整行子串误命中
        target_level = "__INVALID__"
    search_lower = search.lower() if search else ""
    limit_n = _parse_limit(limit)
    if limit_n is None:
        selected: list[tuple[str | None, list[str]]] = []
    else:
        selected = deque(maxlen=max(0, limit_n))

    total_lines = 0
    total_errors = 0

    def _consume_entry(entry_level: str | None, entry_lines: list[str]) -> None:
        nonlocal total_lines, total_errors
        if not entry_lines:
            return
        total_lines += len(entry_lines)
        if entry_level == "ERROR":
            total_errors += 1
        if target_level is not None and entry_level != target_level:
            return
        if search_lower and not any(
            search_lower in line.lower() for line in entry_lines
        ):
            return
        selected.append((entry_level, entry_lines))

    with open(log_file_path, encoding="utf-8", errors="ignore") as f:
        for entry_level, entry_lines in _iter_log_entries(f):
            _consume_entry(entry_level, entry_lines)

    selected_entries = list(selected)
    returned_content = "".join(
        line for _entry_level, entry_lines in selected_entries for line in entry_lines
    )
    stats = {
        "size": file_size,
        "lines": total_lines,
        "modified": current_modified,
        "errors": total_errors,
        "matched_lines": len(returned_content.splitlines()),
    }

    if grouped:
        grouped_lines = [
            line
            for _entry_level, entry_lines in selected_entries
            for line in entry_lines
        ]
        grouping = group_log_lines(grouped_lines)
        return {
            "groups": grouping["groups"],
            "orphans": grouping["orphans"],
            "debug_mode": config_manager.get("dev", "debug", fallback=False),
            "stats": stats,
        }

    return {
        "content": returned_content,
        "stats": stats,
    }


def _clear_log_file(log_file_path: str, backup: bool = False) -> str | None:
    """同步清空日志文件；backup=True 时先生成带时间戳的同目录备份。

    备份失败会抛出异常且不会截断原日志，保证“勾选备份”不会静默丢数据。
    """
    if not os.path.exists(log_file_path):
        return None

    backup_path: str | None = None
    if backup:
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        base = f"{log_file_path}.bak.{stamp}"
        candidate = base
        counter = 1
        while os.path.exists(candidate):
            candidate = f"{base}-{counter}"
            counter += 1
        try:
            with open(log_file_path, "rb") as src, open(candidate, "xb") as dst:
                shutil.copyfileobj(src, dst)
        except Exception:
            try:
                os.unlink(candidate)
            except OSError:
                pass
            raise
        backup_path = candidate

    with open(log_file_path, "w", encoding="utf-8") as f:
        f.write("")
    return backup_path


@router.get("/logs")
async def get_logs(
    request: Request,
    level: str | None = None,
    search: str | None = None,
    limit: str = Query("100"),
    grouped: bool = Query(False),
    modified: str | None = None,
    size: str | None = None,
    current_user: dict = Depends(get_current_user_flexible),
) -> dict[str, Any]:
    """获取日志内容（可带上次 modified/size 做条件刷新）。"""
    try:
        log_path = resolved_dev_log_file_path(config_manager)
        if log_path is None:
            empty = {"stats": _empty_stats()}
            if grouped:
                empty["groups"] = []
                empty["orphans"] = []
                empty["debug_mode"] = config_manager.get("dev", "debug", fallback=False)
            else:
                empty["content"] = ""
            return {"status": "success", "data": empty}

        log_file_path = os.fspath(log_path)

        result = await asyncio.to_thread(
            _read_log_file,
            log_file_path,
            level,
            search,
            limit,
            grouped,
            modified,
            size,
        )

        return {"status": "success", "data": result}
    except Exception as e:
        logger.error(f"获取日志失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取日志失败: {str(e)}")


@router.post("/logs/clear")
async def clear_logs(
    request: Request,
    payload: ClearLogsRequest | None = None,
    current_user: dict = Depends(get_current_user_flexible),
) -> dict[str, Any]:
    """清空日志文件；可选在清空前创建备份。"""
    backup = bool(payload.backup) if payload is not None else False
    try:
        log_path = resolved_dev_log_file_path(config_manager)
        if log_path is None:
            return {"status": "success", "message": "日志清空成功", "backup_path": None}

        log_file_path = os.fspath(log_path)

        backup_path = await asyncio.to_thread(_clear_log_file, log_file_path, backup)

        message = "日志清空成功"
        if backup_path:
            message += f"，备份已保存: {backup_path}"
        return {
            "status": "success",
            "message": message,
            "backup_path": backup_path,
        }
    except Exception as e:
        action = "备份日志失败，未清空日志" if backup else "清空日志失败"
        logger.error(f"{action}: {e}")
        raise HTTPException(status_code=500, detail=f"{action}: {str(e)}")
