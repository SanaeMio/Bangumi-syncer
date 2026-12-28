"""
一键升级服务

仅支持直装模式（非 Docker）。Docker 用户需手动升级。
"""

# ruff: noqa: UP045 — 兼容 Python 3.9

from __future__ import annotations

import asyncio
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Optional

import httpx

from ..core.app_version import get_version
from ..core.background_tasks import register_background_task
from ..core.config import config_manager
from ..core.database import database_manager
from ..core.logging import logger
from ..utils.console_output import decode_console_bytes
from ..utils.docker_helper import docker_helper
from ..utils.github_mirror import (
    get_github_mirror,
    github_http_kwargs_for_url,
    github_url_candidates,
)
from ..utils.http_base import AsyncHttpClient
from ..utils.runtime_python import persist_runtime_python

DOWNLOAD_URL = "https://github.com/SanaeMio/Bangumi-syncer/releases/latest/download/Bangumi-syncer.zip"
DOWNLOAD_TIMEOUT = 300.0
DOWNLOAD_MAX_RETRIES = 3
KEEP_BACKUPS = 3
# 下载与解压安全上限，防止异常响应/损坏包占满磁盘
MAX_DOWNLOAD_SIZE_BYTES = 512 * 1024 * 1024
MAX_EXTRACTED_SIZE_BYTES = 1024 * 1024 * 1024
MAX_ZIP_MEMBERS = 2000


class _RetryableDownloadError(RuntimeError):
    """GitHub 下载返回瞬态 HTTP 状态，允许进入下一次重试。"""


class _PermanentDownloadError(RuntimeError):
    """GitHub 下载返回永久 HTTP 状态（如 403/404），不再重试但保留统一提示。"""


class UpgradeStage(str, Enum):
    DOWNLOADING = "downloading"
    BACKING_UP = "backing_up"
    APPLYING = "applying"
    INSTALLING_DEPS = "installing_deps"
    RESTARTING = "restarting"
    DONE = "done"
    ERROR = "error"


@dataclass
class UpgradeProgress:
    upgrade_id: str
    stage: UpgradeStage = UpgradeStage.DOWNLOADING
    percent: int = 0
    message: str = ""
    error: Optional[str] = None


class UpgradeService:
    def __init__(self) -> None:
        self._progress: dict[str, UpgradeProgress] = {}
        self._queues: dict[str, asyncio.Queue] = {}
        self._queue_loops: dict[str, asyncio.AbstractEventLoop] = {}
        self._lock = asyncio.Lock()
        self._in_progress = False

    @property
    def is_upgrade_in_progress(self) -> bool:
        return self._in_progress

    def is_upgrade_capable(self) -> bool:
        """检查是否支持一键升级（仅直装模式）"""
        if docker_helper.is_docker:
            return False
        # 检查 app/ 目录是否可写
        app_dir = Path("app")
        return app_dir.is_dir() and os.access(str(app_dir), os.W_OK)

    def get_progress(self, upgrade_id: str) -> Optional[UpgradeProgress]:
        return self._progress.get(upgrade_id)

    def get_progress_queue(self, upgrade_id: str) -> Optional[asyncio.Queue]:
        return self._queues.get(upgrade_id)

    def _cleanup_queue(self, upgrade_id: str):
        self._queues.pop(upgrade_id, None)
        self._queue_loops.pop(upgrade_id, None)

    def _get_proxy(self) -> Optional[str]:
        """获取代理配置"""
        proxy = config_manager.get("dev", "script_proxy", fallback="")
        return proxy if proxy else None

    @staticmethod
    def _fmt_size(size_bytes: int) -> str:
        """格式化文件大小，自动选择 KB 或 MB"""
        if size_bytes >= 1024 * 1024:
            return f"{size_bytes // 1024 // 1024}MB"
        return f"{size_bytes // 1024}KB"

    def _update_progress(
        self,
        upgrade_id: str,
        stage: UpgradeStage,
        percent: int = 0,
        message: str = "",
        error: Optional[str] = None,
    ) -> None:
        p = self._progress.get(upgrade_id)
        if p:
            p.stage = stage
            p.percent = percent
            p.message = message
            p.error = error

        q = self._queues.get(upgrade_id)
        if q:
            event = UpgradeProgress(
                upgrade_id=upgrade_id,
                stage=stage,
                percent=percent,
                message=message,
                error=error,
            )

            def _put_latest() -> None:
                try:
                    q.put_nowait(event)
                except asyncio.QueueFull:
                    pass

            loop = self._queue_loops.get(upgrade_id)
            try:
                running_loop = asyncio.get_running_loop()
            except RuntimeError:
                running_loop = None
            if loop is not None and running_loop is not loop:
                loop.call_soon_threadsafe(_put_latest)
            else:
                _put_latest()

    @staticmethod
    async def _run_sync_shielded(fn, *args):
        """在线程中执行阻塞操作；协程被取消时先等待线程完成再继续传播取消。

        避免升级任务在替换文件/装依赖中途被取消后，后台线程仍继续修改磁盘
        或与回滚并发造成半替换状态。
        """
        task = asyncio.create_task(asyncio.to_thread(fn, *args))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            try:
                await task
            except Exception:
                pass
            raise

    async def start_upgrade(self, target_version: Optional[str] = None) -> str:
        """启动升级任务，返回 upgrade_id"""
        if self._in_progress:
            raise RuntimeError("已有升级任务进行中")

        import uuid

        upgrade_id = str(uuid.uuid4())[:8]
        self._progress[upgrade_id] = UpgradeProgress(
            upgrade_id=upgrade_id,
            message="准备开始升级...",
        )
        self._in_progress = True

        current = get_version()
        logger.info(
            f"启动升级任务 {upgrade_id}，当前版本: {current}，目标版本: {target_version or 'latest'}"
        )

        self._queues[upgrade_id] = asyncio.Queue(maxsize=100)
        self._queue_loops[upgrade_id] = asyncio.get_running_loop()
        register_background_task(self._run_upgrade(upgrade_id, target_version))
        return upgrade_id

    async def _run_upgrade(self, upgrade_id: str, target_version: Optional[str]):
        temp_dir = Path("data/upgrade_temp")
        backup_dir = Path("backups")
        app_backup_dir: Optional[Path] = None
        replace_dirs = list(self._REPLACE_DIRS)
        replace_files = list(self._REPLACE_FILES)

        logger.info(f"{upgrade_id} 开始执行升级流程")
        full_backup_dir: Optional[Path] = None

        try:
            # 1. 下载
            logger.info(f"{upgrade_id} 阶段 1/4: 下载新版本")
            self._update_progress(
                upgrade_id, UpgradeStage.DOWNLOADING, 5, "正在连接 GitHub..."
            )
            zip_path = await self._download_zip(upgrade_id, temp_dir)
            size_str = (
                self._fmt_size(zip_path.stat().st_size) if zip_path.exists() else "?"
            )
            logger.info(f"{upgrade_id} 下载完成: {zip_path} ({size_str})")
            self._update_progress(
                upgrade_id, UpgradeStage.DOWNLOADING, 55, f"下载完成 ({size_str})"
            )

            # 2. 备份数据库和关键文件
            logger.info(f"{upgrade_id} 阶段 2/4: 备份数据库和关键文件")
            self._update_progress(
                upgrade_id, UpgradeStage.BACKING_UP, 60, "正在备份数据库和关键文件..."
            )
            full_backup_dir = await self._run_sync_shielded(
                self._backup_all, backup_dir, upgrade_id
            )
            await asyncio.sleep(0.5)

            # 3. 替换文件
            logger.info(f"{upgrade_id} 阶段 3/4: 替换应用文件")
            self._update_progress(
                upgrade_id, UpgradeStage.APPLYING, 70, "正在替换应用文件..."
            )
            app_backup_dir = await self._run_sync_shielded(
                self._apply_update, zip_path, temp_dir, upgrade_id
            )
            logger.info(f"{upgrade_id} 文件替换完成")
            await asyncio.sleep(0.5)

            # 4. 安装依赖
            logger.info(f"{upgrade_id} 阶段 4/4: 安装依赖")
            self._update_progress(
                upgrade_id,
                UpgradeStage.INSTALLING_DEPS,
                90,
                "正在安装依赖（可能需要几分钟）...",
            )
            # 在线程池中执行，避免 subprocess.run 阻塞事件循环导致 SSE 推送中断
            await self._run_sync_shielded(self._install_deps)
            logger.info(f"{upgrade_id} 依赖安装完成")
            self._update_progress(
                upgrade_id, UpgradeStage.INSTALLING_DEPS, 95, "依赖安装完成"
            )

            # 5. 清理旧备份
            await self._run_sync_shielded(
                self._cleanup_old_backups, backup_dir, KEEP_BACKUPS
            )

            # 6. 清理临时文件
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)

            new_ver = get_version()
            logger.info(f"{upgrade_id} 升级流程全部完成，当前版本: {new_ver}")
            self._update_progress(
                upgrade_id, UpgradeStage.DONE, 100, "升级完成，即将重启..."
            )

        except BaseException as e:
            logger.error(f"{upgrade_id} 升级失败: {e}")
            self._update_progress(
                upgrade_id, UpgradeStage.ERROR, 0, "升级失败", error=str(e)
            )
            # 回滚数据库（回滚自身异常不得掩盖原始升级错误）
            if full_backup_dir and full_backup_dir.exists():
                try:
                    await self._run_sync_shielded(
                        self._restore_database, full_backup_dir
                    )
                except Exception as rollback_err:
                    logger.error(
                        f"{upgrade_id} 数据库回滚失败（不掩盖原始错误）: {rollback_err}"
                    )
            # 回滚已替换的文件
            if app_backup_dir and app_backup_dir.exists():
                logger.warning(f"{upgrade_id} 正在回滚应用文件...")
                try:
                    await self._run_sync_shielded(
                        self._rollback_files,
                        app_backup_dir,
                        replace_dirs,
                        replace_files,
                    )
                except Exception as rollback_err:
                    logger.error(
                        f"{upgrade_id} 应用文件回滚失败（不掩盖原始错误）: {rollback_err}"
                    )
            # 尝试清理临时文件
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)
            if isinstance(e, asyncio.CancelledError):
                raise
        finally:
            self._in_progress = False
            self._cleanup_queue(upgrade_id)

    async def _download_zip(self, upgrade_id: str, temp_dir: Path) -> Path:
        """从 GitHub 镜像或官方地址下载 release zip，带重试。"""
        temp_dir.mkdir(parents=True, exist_ok=True)
        zip_path = temp_dir / "Bangumi-syncer.zip"

        proxy = self._get_proxy()
        if proxy:
            logger.info(f"使用代理: {proxy}")

        last_failure_msg = f"下载失败（已重试 {DOWNLOAD_MAX_RETRIES} 次）"
        candidates = github_url_candidates(DOWNLOAD_URL)

        for download_url in candidates:
            http_kwargs = github_http_kwargs_for_url(download_url)
            client_proxy = http_kwargs.get("proxy")
            client_verify = http_kwargs.get("verify", True)
            permanent_error: _PermanentDownloadError | None = None
            last_failure_msg = f"下载失败（已重试 {DOWNLOAD_MAX_RETRIES} 次）"

            for attempt in range(DOWNLOAD_MAX_RETRIES):
                if attempt > 0:
                    wait = min(2**attempt, 10)
                    logger.warning(
                        f"GitHub 下载失败，{wait}秒后重试（第{attempt + 1}/{DOWNLOAD_MAX_RETRIES}次）"
                    )
                    self._update_progress(
                        upgrade_id,
                        UpgradeStage.DOWNLOADING,
                        10,
                        f"下载失败，{wait} 秒后重试（第 {attempt + 1}/{DOWNLOAD_MAX_RETRIES} 次）...",
                    )
                    await asyncio.sleep(wait)

                try:
                    async with AsyncHttpClient(
                        label="Upgrade",
                        timeout=DOWNLOAD_TIMEOUT,
                        proxy=client_proxy,
                        verify=client_verify,
                        follow_redirects=True,
                        max_retries=0,
                    ).prefix("⬆️") as client:
                        async with client.stream("GET", download_url) as resp:
                            if resp.status_code != 200:
                                if resp.status_code in (408, 429, 500, 502, 503, 504):
                                    raise _RetryableDownloadError(
                                        f"下载失败: HTTP {resp.status_code}"
                                    )
                                raise _PermanentDownloadError(
                                    f"下载失败: HTTP {resp.status_code}"
                                )

                            try:
                                total = int(resp.headers.get("content-length", 0) or 0)
                            except (TypeError, ValueError):
                                total = 0
                            if total > MAX_DOWNLOAD_SIZE_BYTES:
                                raise RuntimeError(
                                    f"升级包过大（{self._fmt_size(total)}），"
                                    f"超过上限 {self._fmt_size(MAX_DOWNLOAD_SIZE_BYTES)}"
                                )
                            downloaded = 0
                            last_reported = 0

                            with open(zip_path, "wb") as f:
                                async for chunk in resp.aiter_bytes(chunk_size=8192):
                                    f.write(chunk)
                                    downloaded += len(chunk)
                                    if downloaded > MAX_DOWNLOAD_SIZE_BYTES:
                                        raise RuntimeError(
                                            f"升级包下载超过大小上限 "
                                            f"{self._fmt_size(MAX_DOWNLOAD_SIZE_BYTES)}"
                                        )
                                    # 每下载 512KB 或有总量时按百分比更新
                                    if total > 0:
                                        pct = 5 + int(downloaded / total * 50)
                                        self._update_progress(
                                            upgrade_id,
                                            UpgradeStage.DOWNLOADING,
                                            pct,
                                            f"正在下载... {self._fmt_size(downloaded)} / {self._fmt_size(total)}",
                                        )
                                    elif downloaded - last_reported >= 512 * 1024:
                                        last_reported = downloaded
                                        self._update_progress(
                                            upgrade_id,
                                            UpgradeStage.DOWNLOADING,
                                            30,
                                            f"正在下载... {self._fmt_size(downloaded)}",
                                        )

                    logger.info(
                        f"从 GitHub 下载成功 ({download_url})，"
                        f"文件大小: {zip_path.stat().st_size // 1024}KB"
                    )
                    return zip_path

                except httpx.TimeoutException:
                    logger.warning(f"GitHub 下载超时: {download_url}")
                except _RetryableDownloadError as e:
                    logger.warning(f"GitHub 下载失败: {e}")
                except _PermanentDownloadError as e:
                    permanent_error = e
                    logger.warning(f"GitHub 下载失败 ({download_url}): {e}")
                    break
                except httpx.RequestError as e:
                    logger.warning(f"GitHub 下载连接失败 ({download_url}): {e}")

            if permanent_error is not None:
                last_failure_msg = str(permanent_error)

        hint_parts: list[str] = []
        if not get_github_mirror():
            hint_parts.append("github_mirror（GitHub 镜像）")
        if not proxy:
            hint_parts.append("script_proxy（HTTP 代理）")
        network_hint = ""
        if hint_parts:
            network_hint = "。若网络受限，可在配置文件 [dev] 中设置 " + " 或 ".join(
                hint_parts
            )

        msg = f"{last_failure_msg}{network_hint}"
        logger.error(f"{msg}")
        raise RuntimeError(msg)

    def _backup_all(self, backup_dir: Path, upgrade_id: str = "") -> Path:
        """备份数据库和关键应用文件到同一个目录，返回备份目录路径"""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = backup_dir / f"backup_{timestamp}"
        dest.mkdir(parents=True, exist_ok=True)
        backed_up = []

        # 备份数据库
        db_path = database_manager.db_path
        if db_path.exists():
            src_conn = None
            dst_conn = None
            try:
                db_backup_path = dest / "sync_records.db"
                src_conn = sqlite3.connect(str(db_path))
                dst_conn = sqlite3.connect(str(db_backup_path))
                src_conn.backup(dst_conn)
                backed_up.append("sync_records.db")
                logger.info(f"数据库已备份到: {db_backup_path}")
                if upgrade_id:
                    self._update_progress(
                        upgrade_id, UpgradeStage.BACKING_UP, 61, "数据库备份完成"
                    )
            except Exception as e:
                raise RuntimeError(f"数据库备份失败: {e}")
            finally:
                for conn in (dst_conn, src_conn):
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass

        # 备份单个文件
        for name in self._BACKUP_FILES:
            src = Path(name)
            if src.exists():
                shutil.copy2(src, dest / name)
                backed_up.append(name)

        # 备份目录
        _ignore = shutil.ignore_patterns("__pycache__")
        for d in self._BACKUP_DIRS:
            src = Path(d)
            if src.is_dir():
                shutil.copytree(src, dest / d, dirs_exist_ok=True, ignore=_ignore)
                backed_up.append(f"{d}/")

        if backed_up:
            logger.info(f"已备份: {', '.join(backed_up)}")
            if upgrade_id:
                self._update_progress(
                    upgrade_id,
                    UpgradeStage.BACKING_UP,
                    65,
                    f"已备份 {len(backed_up)} 项",
                )

        return dest

    def _restore_database(self, backup_dir: Path):
        """从备份目录原子恢复数据库，并清理旧 WAL/SHM sidecar。"""
        db_backup = backup_dir / "sync_records.db"
        if not db_backup.exists():
            return

        db_path = Path(database_manager.db_path)
        tmp_path = db_path.with_name(db_path.name + ".restore.tmp")
        try:
            # 关闭现有连接
            database_manager.close()
        except Exception as e:
            logger.debug("database_manager.close 失败: %s", e)

        try:
            tmp_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(db_backup, tmp_path)
            os.replace(str(tmp_path), str(db_path))
            # 仅替换成功后再清理旧 WAL/SHM，避免替换失败时丢失旧库未合并事务
            for suffix in ("-wal", "-shm"):
                sidecar = Path(str(db_path) + suffix)
                if sidecar.exists():
                    try:
                        sidecar.unlink()
                    except OSError as e:
                        logger.warning(f"数据库恢复清理 sidecar 失败 {sidecar}: {e}")
            logger.info(f"数据库已从备份恢复: {db_backup}")
        except Exception as e:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            logger.error(f"数据库恢复失败: {e}")
            raise

    # 需要持久化备份的关键文件（升级后可能被覆盖）
    _BACKUP_FILES = [
        "release_manifest.json",
        "requirements.txt",
        "pyproject.toml",
        "uv.lock",
        "start.bat",
        "config.ini",
        "config.dev.ini",
        "bangumi_mapping.json",
    ]

    # 需要持久化备份的目录
    _BACKUP_DIRS = ["app", "templates", "static"]

    # 升级时实际替换的目录与文件（与 _BACKUP_DIRS/_BACKUP_FILES 区分：config 不替换）
    _REPLACE_DIRS = ["app", "templates", "static"]
    _REPLACE_FILES = [
        "release_manifest.json",
        "requirements.txt",
        "pyproject.toml",
        "uv.lock",
        "start.bat",
    ]

    def _safe_extract_zip(self, zip_path: Path, extract_dir: Path) -> None:
        """校验升级包完整性/大小并逐成员安全解压（防 Zip-Slip 与解压炸弹）。"""
        extract_dir.mkdir(parents=True, exist_ok=True)
        extract_root = extract_dir.resolve()
        with zipfile.ZipFile(zip_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_MEMBERS:
                raise RuntimeError(
                    f"升级包文件数量异常（{len(infos)}），超过上限 {MAX_ZIP_MEMBERS}"
                )
            total_size = 0
            members: list[tuple[zipfile.ZipInfo, Path]] = []
            names: list[str] = []
            for info in infos:
                norm_name = info.filename.replace("\\", "/")
                first_part = norm_name.split("/", 1)[0]
                if (
                    norm_name.startswith("/")
                    or ".." in norm_name.split("/")
                    or ":" in first_part
                ):
                    raise RuntimeError(f"升级包包含非法路径: {info.filename!r}")
                target = (extract_dir / Path(*norm_name.split("/"))).resolve()
                if not target.is_relative_to(extract_root):
                    raise RuntimeError(f"升级包包含越界路径: {info.filename!r}")
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise RuntimeError(f"升级包包含符号链接: {info.filename!r}")
                total_size += info.file_size
                if total_size > MAX_EXTRACTED_SIZE_BYTES:
                    raise RuntimeError(
                        f"升级包解压总量超过上限 "
                        f"{self._fmt_size(MAX_EXTRACTED_SIZE_BYTES)}"
                    )
                members.append((info, target))
                names.append(norm_name)
            if not any(n == "app" or n.startswith("app/") for n in names):
                raise RuntimeError("升级包内容不完整：缺少 app/ 目录")
            # 先完成成员数量/解压大小/路径校验，再执行 CRC 全量读取，避免压缩炸弹
            bad_member = zf.testzip()
            if bad_member is not None:
                raise zipfile.BadZipFile(f"CRC 校验失败: {bad_member}")
            for info, target in members:
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)

    def _apply_update(
        self, zip_path: Path, temp_dir: Path, upgrade_id: str = ""
    ) -> Path:
        """校验并解压 zip、替换应用文件，返回备份目录路径（用于回滚）"""
        extract_dir = temp_dir / "extracted"
        if extract_dir.exists():
            shutil.rmtree(extract_dir)

        logger.info(f"正在解压 {zip_path.name}")
        if upgrade_id:
            self._update_progress(
                upgrade_id, UpgradeStage.APPLYING, 70, f"正在解压 {zip_path.name}..."
            )
        try:
            self._safe_extract_zip(zip_path, extract_dir)
        except zipfile.BadZipFile:
            logger.error("下载的 zip 文件损坏")
            raise RuntimeError("下载的文件损坏，请重试")

        # 替换目录/文件列表
        replace_dirs = list(self._REPLACE_DIRS)
        replace_files = list(self._REPLACE_FILES)

        project_root = Path(".")

        # 备份当前应用文件（用于回滚，排除 __pycache__）
        app_backup_dir = temp_dir / "app_backup"
        app_backup_dir.mkdir(exist_ok=True)
        _ignore = shutil.ignore_patterns("__pycache__")

        for d in replace_dirs:
            src = project_root / d
            if src.exists():
                shutil.copytree(
                    src, app_backup_dir / d, dirs_exist_ok=True, ignore=_ignore
                )
        for f in replace_files:
            src = project_root / f
            if src.exists():
                shutil.copy2(src, app_backup_dir / f)

        try:
            # 替换目录
            dir_progress = {"app": 72, "templates": 74, "static": 76}
            for d in replace_dirs:
                src = extract_dir / d
                dst = project_root / d
                if src.exists():
                    if dst.exists():
                        shutil.rmtree(dst)
                    shutil.copytree(src, dst)
                    logger.info(f"已替换目录: {d}/")
                    if upgrade_id:
                        self._update_progress(
                            upgrade_id,
                            UpgradeStage.APPLYING,
                            dir_progress.get(d, 75),
                            f"已替换 {d}/",
                        )

            # 替换文件
            for f in replace_files:
                src = extract_dir / f
                if src.exists():
                    shutil.copy2(src, project_root / f)
                    logger.info(f"已替换文件: {f}")

            if upgrade_id:
                self._update_progress(
                    upgrade_id, UpgradeStage.APPLYING, 78, "文件替换完成"
                )

        except Exception as e:
            # 回滚
            logger.error(f"文件替换失败，正在回滚: {e}")
            self._rollback_files(app_backup_dir, replace_dirs, replace_files)
            raise RuntimeError(f"文件替换失败: {e}")

        return app_backup_dir

    def _rollback_files(
        self,
        backup_dir: Path,
        replace_dirs: list[str],
        replace_files: list[str] | None = None,
    ) -> None:
        """从备份目录回滚应用目录与文件"""
        project_root = Path(".")
        for d in replace_dirs:
            backup = backup_dir / d
            dst = project_root / d
            if backup.exists():
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(backup, dst)
            elif dst.exists():
                # 升级前不存在的目录，回滚时删除新版本创建的目录
                shutil.rmtree(dst, ignore_errors=True)
        if replace_files:
            for f in replace_files:
                backup = backup_dir / f
                dst = project_root / f
                if backup.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(backup, dst)
                elif dst.exists():
                    # 升级前不存在的文件，回滚时删除新版本写入的文件
                    try:
                        dst.unlink()
                    except OSError:
                        pass
        logger.info("已从备份回滚应用文件")

    def _install_deps(self):
        """安装 Python 依赖"""
        # 写入当前解释器路径，供 start.bat 在升级重启时使用同一 Python
        try:
            persist_runtime_python()
        except Exception as e:
            logger.warning(f"记录运行时 Python 路径失败: {e}")

        proxy = self._get_proxy()
        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "-r",
            "requirements.txt",
            "--upgrade",
        ]
        if proxy:
            cmd.extend(["--proxy", proxy])

        logger.info(f"开始安装依赖: {' '.join(cmd)}")

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=600,
            )
            if result.returncode != 0:
                stderr_tail = decode_console_bytes(result.stderr)[-500:]
                logger.error(f"pip 安装失败 (exit={result.returncode}):\n{stderr_tail}")
                raise RuntimeError(f"依赖安装失败:\n{stderr_tail}")
            logger.info("pip install 执行成功")
        except subprocess.TimeoutExpired:
            logger.error("pip install 超时（超过10分钟）")
            raise RuntimeError("依赖安装超时（超过10分钟）")

    def _cleanup_old_backups(self, backup_dir: Path, keep: int):
        """清理旧备份，只保留最近 keep 个"""
        if not backup_dir.exists():
            return

        backups = sorted(
            [
                d
                for d in backup_dir.iterdir()
                if d.is_dir() and d.name.startswith("backup_")
            ],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        removed = 0
        for old in backups[keep:]:
            shutil.rmtree(old, ignore_errors=True)
            removed += 1

        if removed:
            logger.info(f"已清理 {removed} 个旧备份")

    def verify_upgrade(self, expected_version: str) -> bool:
        """验证升级后版本是否正确"""
        current = get_version()
        return current == expected_version

    def rollback_version(self):
        """回滚版本文件（从备份恢复关键文件和目录）"""
        backup_dir = Path("backups")
        if not backup_dir.exists():
            return

        # 找最近的备份目录
        backups = sorted(
            [
                d
                for d in backup_dir.iterdir()
                if d.is_dir() and d.name.startswith("backup_")
            ],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not backups:
            return

        latest = backups[0]
        restored = []

        # 恢复单个文件
        for name in self._BACKUP_FILES:
            src = latest / name
            if src.exists():
                shutil.copy2(src, name)
                restored.append(name)

        # 恢复目录
        for d in self._BACKUP_DIRS:
            src = latest / d
            if src.is_dir():
                dst = Path(d)
                if dst.exists():
                    shutil.rmtree(dst)
                _ignore = shutil.ignore_patterns("__pycache__")
                shutil.copytree(src, dst, ignore=_ignore)
                restored.append(f"{d}/")

        if restored:
            logger.info(f"已从备份恢复: {', '.join(restored)}")


def restart_application() -> None:
    """重启应用进程

    Windows 优先使用 start.bat（与手动启动一致），
    依赖 data/runtime_python.txt 确保与 pip 安装使用同一解释器。
    Linux/macOS 使用 os.execv 替换当前进程。
    """
    logger.info("正在重启应用...")
    try:
        database_manager.close()
    except Exception as e:
        logger.debug("database_manager.close 失败: %s", e)

    if sys.platform == "win32":
        start_bat = Path("start.bat")
        if start_bat.exists():
            logger.info("通过 start.bat 启动新进程")
            subprocess.Popen(["cmd", "/c", str(start_bat)], cwd=str(Path.cwd()))
            logger.info("新进程已启动，当前进程即将退出")
            os._exit(0)

        # 回退：用 python -m uvicorn 重建命令
        is_uvicorn = "uvicorn" in sys.argv[0].lower()
        if is_uvicorn:
            cmd = [sys.executable, "-m", "uvicorn"] + sys.argv[1:]
        else:
            cmd = [sys.executable] + sys.argv

        logger.info(f"命令: {' '.join(cmd)}")
        subprocess.Popen(cmd)
        logger.info("新进程已启动，当前进程即将退出")
        os._exit(0)
    else:
        os.execv(sys.executable, [sys.executable] + sys.argv)


upgrade_service = UpgradeService()
