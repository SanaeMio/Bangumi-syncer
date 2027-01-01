"""
配置管理模块
"""

import copy
import os
import platform
import re
import threading
import time
from collections.abc import Callable, Iterator
from configparser import ConfigParser, Error as ConfigParserError
from contextlib import contextmanager
from datetime import date as _date
from pathlib import Path
from typing import Any

from .config_schema import (
    MIGRATED_PLUGIN_SECTIONS,
    SECTIONS,
    all_env_overrides,
    non_account_bangumi_sections,
)
from .config_secret_crypto import (
    LLM_SECTION,
    decrypt_if_sensitive,
    encrypt_if_sensitive,
)
from .logging import logger
from .startup_info import startup_info

# 非多账号的 bangumi-* section：从 SectionMeta 注册表派生
# （bangumi-data / bangumi-mapping / bangumi-archive / bangumi-replay）
_BANGUMI_NON_ACCOUNT_SECTIONS: tuple[str, ...] = non_account_bangumi_sections()

# 段名/key 白名单正则：仅允许小写字母、数字、下划线、连字符
# 拒绝换行、等号、方括号等可用于 INI 注入的字符
_SECTION_KEY_RE = re.compile(r"^[a-z0-9_-]+$")

# 配置文件变更探测的最小间隔（秒）。只在自动发现外部修改时生效。
_CONFIG_STAT_THROTTLE_SECONDS = 1.0

# INI / DB 中视为「真」的字符串取值。
# 账号段与 LLM 段曾各有一套判定：账号段不认 "enabled"，同一个词写在不同段里
# 得到相反结果。这里收成单一来源。
_TRUE_VALUES = frozenset({"1", "true", "yes", "on", "enabled"})


def to_bool(value: Any, default: bool = False) -> bool:
    """把配置值规范化为 bool（兼容 INI 字符串、DB 0/1 与 None）。

    - bool 原样返回
    - None 返回 ``default``（调用方据此表达「缺失时的语义」）
    - 数字按真值转换（0 → False）
    - 字符串按 ``_TRUE_VALUES`` 匹配，其余一律 False（fail-closed）
    """
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in _TRUE_VALUES


def _resolve_section_name(config: ConfigParser, section: str) -> str | None:
    """按段名查找配置段，兼容连字符与下划线两种写法。

    INI 段名约定用连字符（``[bangumi-data]``），而前端 form name 和部分调用方
    用下划线（``bangumi_data``）。只做**一次** - ↔ _ 互换重试，不做模糊匹配，
    避免误命中相邻段；两种写法同时存在时精确匹配优先。
    """
    if config.has_section(section):
        return section
    alt = section.replace("-", "_") if "-" in section else section.replace("_", "-")
    if alt == section:
        return None
    # 只对 schema 登记过的段名（及已迁入插件的旧段）重试：动态段名
    # （summary-<用户命名>、notify-email-N …）里的下划线属于用户数据，
    # 把 summary-a_b 重试成 summary-a-b 会静默读到另一个任务的配置。
    if (
        section not in SECTIONS
        and alt not in SECTIONS
        and section not in MIGRATED_PLUGIN_SECTIONS
        and alt not in MIGRATED_PLUGIN_SECTIONS
    ):
        return None
    return alt if config.has_section(alt) else None


def _validate_section_key(section: str, key: str) -> None:
    """校验段名/key 格式合法性，防止 INI 注入。

    仅做**格式**校验：段名/key 必须匹配 ``^[a-z0-9_-]+$``，否则 raise ValueError。
    拒绝换行、等号、方括号等字符，避免写出 ``[auth]`` 之类的注入段落。

    这里刻意**不做**「该段是否允许写此 key」的语义判断：
    ``ConfigManager`` 是通用数据层，语义策略（如 MCP 禁改清单）属于调用方职责。
    早期版本曾在此处按 ``SectionMeta.fields`` 做 fail-closed，但 ``fields`` 只是
    「需特殊渲染的项」而非完整键清单，会误拒合法键；且对 fields 为空的段
    （bangumi / trakt / web）因各种豁免标志反而完全放行。相关语义策略见
    ``app.mcp.tools._MCP_WRITE_DENIED``。
    """
    if not _SECTION_KEY_RE.match(section):
        raise ValueError(f"非法配置段名: {section!r}（仅允许 a-z0-9_-）")
    if not _SECTION_KEY_RE.match(key):
        raise ValueError(f"非法配置键名: {key!r}（仅允许 a-z0-9_-）")


def parse_media_server_username_value(raw: str | None) -> list[str]:
    """解析 media_server_username 配置值（英文或中文逗号分隔）为去重前的用户名列表。"""
    if raw is None:
        return []
    s = str(raw).strip().replace("，", ",")
    if not s:
        return []
    return [p.strip() for p in s.split(",") if p.strip()]


class ConfigManager:
    """配置管理器"""

    _lock = threading.Lock()

    # 配置 mtime 探测节流时间戳。声明为类属性作兜底：测试会用
    # ConfigManager.__new__() 跳过 __init__，实例上可能没有该字段。
    _last_stat_check: float = 0.0

    def __init__(self) -> None:
        self.platform = platform.system()
        self.cwd = Path(__file__).parent.parent.parent

        # 配置文件路径（env 可能为 None/str，其余键为 Path）
        self.config_paths: dict[str, Path | str | None] = self._get_config_paths()
        self.active_config_path = self._find_active_config()
        # 首次运行：active 是 default 路径但文件不存在时，从 config.example.ini 自动复制
        self._ensure_default_config()

        # 配置缓存
        self._config_cache: ConfigParser | None = None
        self._last_modified = 0
        # 配置文件 mtime 探测节流：每条同步记录会读几十次配置，每次都
        # exists()+stat() 是纯固定开销（实测 ~70µs/次）。热更新是人工操作，
        # 1 秒的发现延迟无感知；显式 reload_config() 不受节流影响。
        self._last_stat_check = 0.0

        # 配置变更追踪：版本号自增 + 变更监听回调。
        # 供各模块的进程级缓存（watching/poster/bangumi-data 等）在配置
        # 变更后统一失效，与 ``get_dev_http_snapshot`` + BangumiApi 实例
        # 缓存的思路对齐：读配置的模块负责订阅失效，而不是每次现取。
        self._config_version = 0
        self._change_listeners: list[Callable[[], None]] = []
        self._change_dirty = False

        # 批量写入状态（见 batch()）：深度 > 0 时暂缓写盘与回调
        self._batch_depth = 0
        self._batch_dirty = False
        self._batch_snapshot: ConfigParser | None = None

        # 配置读取/恢复状态：解析失败且无可用备份时置为降级，阻止默认认证初始化覆盖原文件
        self._config_load_degraded = False

        # 初始化配置
        self._load_config()

        # 检查并执行配置迁移
        if self._needs_migration():
            self._migrate_webhook_config()
            self._migrate_email_config()
            # 重新加载配置
            self._load_config()

        # 立即输出启动信息（在模块导入时）
        startup_info.print_banner()
        startup_info.print_system_info(self.active_config_path)

    def _get_config_paths(self) -> dict[str, Path | str | None]:
        """获取可能的配置文件路径（env 为 None/str，其余为 Path）"""
        return {
            "env": os.environ.get("CONFIG_FILE"),
            "mounted": Path("/app/config/config.ini"),
            "dev": self.cwd / "config.dev.ini",
            "default": self.cwd / "config.ini",
        }

    def _find_active_config(self) -> Path:
        """查找活动的配置文件"""
        # 1. 环境变量指定的配置文件
        env_path = self.config_paths["env"]
        if env_path and Path(env_path).exists():
            return Path(env_path)

        # 2/3. 显式路径候选（mounted / dev），构造时恒为 Path
        for key in ("mounted", "dev"):
            candidate = self.config_paths[key]
            if isinstance(candidate, Path) and candidate.exists():
                return candidate

        # 4. 默认配置文件（可能尚不存在，由 _ensure_default_config 兜底创建）
        default_path = self.config_paths["default"]
        if isinstance(default_path, Path):
            return default_path

        # config_paths 被外部注入非法值（正常构造不会走到）→ 显式告警并回退
        logger.warning(
            "config_paths['default'] 非 Path，回退 cwd/config.ini: %r", default_path
        )
        return self.cwd / "config.ini"

    def _ensure_default_config(self) -> None:
        """首次运行时从 config.example.ini 复制到 config.ini。

        仅在 active_config_path 指向 default 路径（即没有 env/mounted/dev 配置）
        且 default 文件不存在时触发，避免在测试或自定义配置环境下产生副作用。
        """
        default_path = self.config_paths["default"]
        if not isinstance(default_path, Path):
            # config_paths 被外部注入非法值（正常构造不会走到）→ 跳过并告警
            logger.warning(
                "config_paths['default'] 非 Path，跳过默认配置生成: %r", default_path
            )
            return
        # active 不是 default 路径时，说明用户通过 env/mounted/dev 指定了配置，无需复制
        if self.active_config_path != default_path:
            return
        # default 已存在，无需复制
        if default_path.exists():
            return
        example_path = self.cwd / "config.example.ini"
        if not example_path.exists():
            return
        try:
            import shutil

            shutil.copy2(str(example_path), str(default_path))
            # 模块导入阶段不便使用 logger，输出到 stdout 作为首次运行提示
            print(
                f"[config] 首次运行：已从 {example_path.name} 复制生成 {default_path.name}，"
                "请按需修改后重启。"
            )
        except Exception as e:
            print(f"[config] 自动复制 config.example.ini 失败: {e}")

    def _load_config(self) -> None:
        """加载配置文件（解析失败时自动回退最近可用备份，避免启动崩溃）"""
        self._config_load_degraded = False
        # interpolation=None：配置值一律按字面量处理，不做 %(key)s 模板展开。
        # ConfigParser 默认启用 BasicInterpolation，会把配置值当模板：写入时
        # 只校验插值语法、读取时才解析引用，查不到即抛
        # InterpolationMissingOptionError。由于 get_section() 用 items() 遍历
        # 整段，段内任一值形如 %(...)s 便导致整段不可读（22 处调用受影响）。
        # 本项目的配置值从不使用插值（config.example.ini 中 0 处），故关闭，
        # 使写入与读取的判定标准一致。
        config = ConfigParser(interpolation=None)
        loaded_from_recovery: str | None = None

        # 读取配置文件
        try:
            config.read(self.active_config_path, encoding="utf-8-sig")
            if self.active_config_path.exists() and not config.sections():
                raise ConfigParserError("配置文件为空或缺少任何配置段")
        except (ConfigParserError, UnicodeError, OSError) as e:
            logger.error(
                f"配置文件解析失败（{self.active_config_path}）: {e}，尝试回退最近配置备份"
            )
            self._preserve_corrupt_config()
            recovered = self._recover_config_from_backup()
            config = ConfigParser(interpolation=None)
            if recovered is not None:
                backup_text, backup_path = recovered
                try:
                    backup_parser = ConfigParser(interpolation=None)
                    backup_parser.read_string(backup_text)
                except ConfigParserError as parse_err:
                    logger.error(f"配置备份内容无法解析（{backup_path}）: {parse_err}")
                    backup_parser = None
                    backup_text = ""
                if backup_parser is not None:
                    try:
                        self._atomic_write_text(self.active_config_path, backup_text)
                        logger.warning(
                            f"已从配置备份恢复: {backup_path} -> {self.active_config_path}"
                        )
                    except Exception as restore_err:
                        logger.warning(
                            f"从配置备份恢复写盘失败（{backup_path}）: {restore_err}，"
                            "本次继续使用内存中的备份配置"
                        )
                        loaded_from_recovery = backup_text
                    config = backup_parser
            if not config.sections():
                self._config_load_degraded = True
                logger.error(
                    "未找到可用的配置备份，使用空配置继续运行（原配置已保留为 .corrupt.bak）；"
                    "请检查配置文件后重启"
                )

        # 将旧版 sync.single_username 迁移到 bangumi.media_server_username
        self._migrate_sync_single_username_to_bangumi(config)

        # 通知配置段重命名迁移：webhook-N → notify-webhook-N, email-N → notify-email-N
        self._migrate_notification_section_names(config)

        # 应用环境变量覆盖
        self._apply_env_overrides(config)

        # 更新缓存
        self._config_cache = config
        self._last_modified = (
            self.active_config_path.stat().st_mtime
            if self.active_config_path.exists()
            else 0
        )

        # 成功加载后维护最近可用副本（降级态不覆盖已有副本）。
        # 从备份恢复时直接记住恢复文本，避免活动文件写盘失败时把损坏内容写进 last-good。
        if loaded_from_recovery is not None:
            self._remember_last_good_config_text(loaded_from_recovery)
        else:
            self._remember_last_good_config()

        # 版本自增并标记待触发变更回调（由锁外的 _fire_pending_changes 统一触发）
        # getattr 兜底：部分测试绕过 __init__ 构造实例（patch __init__）
        self._config_version = getattr(self, "_config_version", 0) + 1
        self._change_dirty = True

    def is_config_degraded(self) -> bool:
        """当前配置是否处于损坏降级状态（无可用配置、阻止写入默认值覆盖原文件）。"""
        return getattr(self, "_config_load_degraded", False) is True

    def _preserve_corrupt_config(self) -> None:
        """解析失败时保留原损坏配置副本，避免后续写入覆盖导致无法人工恢复。"""
        try:
            if not self.active_config_path.exists():
                return
            corrupt_copy = self.active_config_path.with_name(
                self.active_config_path.name + ".corrupt.bak"
            )
            import shutil

            shutil.copy2(self.active_config_path, corrupt_copy)
            logger.warning(f"已保留损坏配置副本: {corrupt_copy}")
        except OSError as e:
            logger.warning(f"保留损坏配置副本失败: {e}")

    @staticmethod
    def _atomic_write_text(target: Path, text: str) -> None:
        """原子写入配置文本（临时文件 + fsync + os.replace）。"""
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_name(f"{target.name}.tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(str(tmp_path), str(target))
        except OSError:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def _last_good_config_path(self) -> Path:
        """自动维护的最近可用配置副本路径（与活动配置同目录）。"""
        return self.active_config_path.with_name(
            self.active_config_path.name + ".last_good.ini"
        )

    def _remember_last_good_config_text(self, text: str) -> None:
        """保存最近一份可成功解析的配置文本；失败只告警，不影响主流程。"""
        target = self._last_good_config_path()
        try:
            if target.is_file():
                try:
                    if target.read_text(encoding="utf-8-sig") == text:
                        return
                except (OSError, UnicodeError):
                    pass
            self._atomic_write_text(target, text)
        except OSError as e:
            logger.warning(f"写入最近可用配置副本失败（{target}）: {e}")

    def _remember_last_good_config(self) -> None:
        """从当前活动配置文件读取文本并维护 last-good 副本。"""
        if getattr(self, "_config_load_degraded", False) is True:
            return
        try:
            text = self.active_config_path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            return
        self._remember_last_good_config_text(text)

    def _recover_config_from_backup(self) -> tuple[str, Path] | None:
        """查找并返回最近可用的配置备份文本及路径；无可用备份返回 None。

        优先使用与活动配置同目录的自动 last-good 副本；保留对历史
        ``config_backups/*.ini`` 的只读兼容扫描。
        """
        candidates: list[Path] = []
        seen_paths: set[str] = set()
        last_good = self._last_good_config_path()
        try:
            last_good_key = str(last_good.resolve())
        except OSError:
            last_good_key = str(last_good)
        if last_good.is_file():
            candidates.append(last_good)
            seen_paths.add(last_good_key)

        legacy_candidates: list[Path] = []
        seen_dirs: set[str] = set()
        backup_dirs = [Path("config_backups"), self.cwd / "config_backups"]
        for backup_dir in backup_dirs:
            try:
                resolved = backup_dir.resolve()
            except OSError:
                continue
            key = str(resolved)
            if key in seen_dirs or not resolved.is_dir():
                continue
            seen_dirs.add(key)
            for file_path in resolved.glob("*.ini"):
                try:
                    file_key = str(file_path.resolve())
                except OSError:
                    file_key = str(file_path)
                if file_key in seen_paths:
                    continue
                if file_path.name.endswith(".corrupt.bak"):
                    continue
                seen_paths.add(file_key)
                legacy_candidates.append(file_path)
        try:
            legacy_candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            pass
        candidates.extend(legacy_candidates)

        for backup_path in candidates:
            try:
                text = backup_path.read_text(encoding="utf-8-sig")
                parser = ConfigParser(interpolation=None)
                parser.read_string(text)
                if not parser.sections():
                    raise ConfigParserError("配置为空或缺少任何配置段")
            except (ConfigParserError, UnicodeError, OSError) as e:
                logger.warning(f"跳过无法使用的配置备份 {backup_path}: {e}")
                continue
            return text, backup_path
        return None

    def restore_config_from_file(self, source_path: Path) -> None:
        """校验后用指定文件原子替换当前配置，并在锁内重新加载。"""
        try:
            text = source_path.read_text(encoding="utf-8-sig")
        except (UnicodeError, OSError) as e:
            raise ValueError(f"读取配置备份失败: {e}") from e
        parser = ConfigParser(interpolation=None)
        try:
            parser.read_string(text)
        except ConfigParserError as e:
            raise ValueError(f"备份配置格式无效: {e}") from e
        if not parser.sections():
            raise ValueError("备份配置格式无效: 配置为空或缺少任何配置段")
        with self._lock:
            self._atomic_write_text(self.active_config_path, text)
            self._load_config()
        self._fire_pending_changes()

    def _apply_env_overrides(self, config: ConfigParser) -> None:
        """应用环境变量覆盖（映射来源：SectionMeta.env_overrides）"""
        env_overrides = all_env_overrides()

        for (section, option), env_var in env_overrides.items():
            env_value = os.environ.get(env_var)
            if env_value:
                if not config.has_section(section):
                    config.add_section(section)
                config.set(section, option, env_value)

    def _check_config_updated(self) -> bool:
        """检查配置文件是否已更新（1 秒节流）

        节流只影响「自动发现外部修改」这一条路径：显式调用
        :meth:`reload_config` 仍会立即重载。节流窗口内返回 False 表示
        「按缓存继续用」，不会掩盖任何一次真实的文件变更——窗口外的
        下一次调用仍会比对 mtime。
        """
        now = time.monotonic()
        if now - self._last_stat_check < _CONFIG_STAT_THROTTLE_SECONDS:
            return False
        self._last_stat_check = now

        if not self.active_config_path.exists():
            return False

        current_mtime = self.active_config_path.stat().st_mtime
        if current_mtime > self._last_modified:
            return True

        return False

    def _get_config_parser_nolock(self) -> ConfigParser:
        """获取配置对象（内部调用，需已持有锁或单线程上下文）"""
        if self._check_config_updated():
            self._load_config()
        assert self._config_cache is not None  # _load_config 已保证
        return self._config_cache

    def get_config_parser(self) -> ConfigParser:
        """获取配置对象（线程安全）。

        若检测到配置文件被外部修改，会重载配置并在锁外触发变更回调。
        """
        with self._lock:
            config = self._get_config_parser_nolock()
        self._fire_pending_changes()
        return config

    def reload_config(self) -> None:
        """重新加载配置（线程安全，重载完成后触发变更回调）"""
        with self._lock:
            self._load_config()
        self._fire_pending_changes()

    def reload(self) -> None:
        """重新加载配置（别名）"""
        self.reload_config()

    # ------------------------------------------------------------------
    # 配置变更回调（供模块级缓存订阅失效）
    # ------------------------------------------------------------------

    @contextmanager
    def batch(self) -> Iterator[None]:
        """批量写入上下文：期间的 set_config 只改内存，退出时统一写盘并触发一次回调。

        保存配置页这类场景会逐键调用 set_config（一次保存几十个键），若每次都
        写整个 INI 并对全部监听者触发一次变更回调，会产生几十次文件写入与
        「缓存全量重建」风暴（表现为日志里同一请求刷出几十条刷新记录）。

        退出时若发生异常，丢弃本次批量的内存修改并恢复进入前的配置快照，
        不写盘也不触发回调，避免半份配置落盘或残留在内存里被下一次保存带出去。
        """
        # getattr 兜底：部分测试绕过 __init__ 构造实例（patch __init__）
        with self._lock:
            depth = getattr(self, "_batch_depth", 0) + 1
            self._batch_depth = depth
            if depth == 1:
                parser = self._config_cache
                self._batch_snapshot = (
                    copy.deepcopy(parser) if parser is not None else None
                )
        try:
            yield
        except BaseException:
            with self._lock:
                self._batch_depth -= 1
                if self._batch_depth == 0:
                    self._batch_dirty = False
                    snapshot = getattr(self, "_batch_snapshot", None)
                    if snapshot is not None:
                        self._config_cache = snapshot
                    self._batch_snapshot = None
            raise
        else:
            flush = False
            with self._lock:
                self._batch_depth -= 1
                if self._batch_depth == 0:
                    self._batch_snapshot = None
                    if getattr(self, "_batch_dirty", False):
                        self._batch_dirty = False
                        parser = self._config_cache
                        if parser is not None:
                            self._save_config(parser)
                            flush = True
            if flush:
                self._fire_pending_changes()

    def get_config_version(self) -> int:
        """当前配置版本号（每次配置重载/保存自增）。

        可用于进程级缓存 key 或只读比较，取到不变量后无需再轮询 mtime。
        """
        with self._lock:
            return getattr(self, "_config_version", 0)

    def get_raw_snapshot(
        self, *, fire_changes: bool = True
    ) -> dict[str, dict[str, str]]:
        """返回原始配置段快照（存储值，不解密），用于热重载差异比较。"""
        with self._lock:
            config = self._get_config_parser_nolock()
            snapshot = {
                section: {key: value for key, value in config.items(section)}
                for section in config.sections()
            }
        if fire_changes:
            self._fire_pending_changes()
        return snapshot

    def register_config_change_listener(self, callback: Callable[[], None]) -> None:
        """注册配置变更回调：配置重载或保存后触发，用于各模块缓存失效。

        回调在锁外执行且捕获异常（单个回调失败不影响其他回调），
        但回调内不要做耗时操作。
        """
        with self._lock:
            if callback not in self._change_listeners:
                self._change_listeners.append(callback)

    def unregister_config_change_listener(self, callback: Callable[[], None]) -> None:
        """注销配置变更回调。"""
        with self._lock:
            if callback in self._change_listeners:
                self._change_listeners.remove(callback)

    def _fire_pending_changes(self) -> None:
        """在锁外触发待执行的变更回调（幂等：无未消费变更时直接返回）。

        必须持有锁外的上下文调用，避免回调内部再次获取配置时死锁
        （threading.Lock 不可重入）。
        """
        if not getattr(self, "_change_dirty", False):
            return
        with self._lock:
            listeners = list(getattr(self, "_change_listeners", ()))
            self._change_dirty = False
        for cb in listeners:
            try:
                cb()
            except Exception as e:
                logger.warning(f"配置变更回调执行失败（不影响主流程）: {e}")

    def _get_master_secret(self, config: ConfigParser) -> str:
        """从配置中提取 master secret（不加锁，需已持有锁或外部调用）"""
        return str(config.get("auth", "secret_key", fallback="") or "")

    def get_section(
        self, section: str, fallback: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """获取配置段（段名兼容 - 与 _ 两种写法）"""
        config = self.get_config_parser()
        resolved = _resolve_section_name(config, section)
        if resolved is not None:
            result = {}
            for key, value in config.items(resolved):
                # 尝试转换为适当的数据类型
                if value.lower() in ("true", "false"):
                    result[key] = value.lower() == "true"
                elif value.isdigit():
                    result[key] = int(value)
                else:
                    result[key] = value

            master = self._get_master_secret(config)
            for k, v in list(result.items()):
                if isinstance(v, str):
                    result[k] = decrypt_if_sensitive(resolved, k, v, master=master)

            return result
        try:
            from app.plugins.compat import read_plugin_section, resolve_plugin_id

            if resolve_plugin_id(section):
                plugin_section = read_plugin_section(section)
                if plugin_section is not None:
                    return plugin_section
        except Exception:
            pass
        return fallback or {}

    def get_config(self, section: str, key: str, fallback: Any = None) -> Any:
        """获取配置值（段名兼容 - 与 _ 两种写法）"""
        config = self.get_config_parser()
        resolved = _resolve_section_name(config, section)
        if resolved is not None and config.has_option(resolved, key):
            value = config.get(resolved, key)

            # 尝试转换为适当的数据类型
            if value.lower() in ("true", "false"):
                return value.lower() == "true"
            elif value.isdigit():
                return int(value)
            else:
                master = self._get_master_secret(config)
                out = decrypt_if_sensitive(resolved, key, value, master=master)
                return out if isinstance(out, str) else value
        try:
            from app.plugins.compat import (
                _LLM_KEYS,
                MISSING,
                read_plugin_value,
                resolve_plugin_id,
            )

            if resolve_plugin_id(section) or (section == "sync" and key in _LLM_KEYS):
                plugin_value = read_plugin_value(section, key, fallback)
                if plugin_value is not MISSING:
                    return plugin_value
        except Exception:
            pass
        return fallback

    def get(self, section: str, key: str, fallback: Any = None) -> Any:
        """获取配置值（别名）"""
        return self.get_config(section, key, fallback)

    def set_config(self, section: str, key: str, value: Any) -> None:
        """设置配置值（线程安全）

        安全校验：
        - 段名/key 必须匹配白名单正则 ``^[a-z0-9_-]+$``，防止 INI 注入
          （换行/等号/方括号可写出任意新段，如 ``[auth]``）。
        - 对已在 schema 中登记但 fields 为空的段，拒绝写任意 key（fail-closed），
          避免通过未知 key 写入非预期配置。多实例段、账号段、含 sensitive_fields
          或 env_overrides 的段除外（它们有动态字段需求）。
        """
        _validate_section_key(section, key)
        write_ini_section: str | None = None
        with self._lock:
            config = self._get_config_parser_nolock()
            write_ini_section = _resolve_section_name(config, section)
        if write_ini_section is None:
            try:
                from app.plugins.compat import (
                    _LLM_KEYS,
                    resolve_plugin_id,
                    write_plugin_value,
                )
                from app.plugins.store import plugin_store

                plugin_id = resolve_plugin_id(section)
                should_write_plugin = bool(
                    plugin_id and plugin_store.get_record(plugin_id)
                )
                if section == "sync" and key in _LLM_KEYS:
                    should_write_plugin = (
                        plugin_store.get_record("builtin-llm-match") is not None
                    )
                if should_write_plugin and write_plugin_value(section, key, value):
                    return
            except Exception:
                pass
            write_ini_section = section
        with self._lock:
            config = self._get_config_parser_nolock()
            if not config.has_section(write_ini_section):
                config.add_section(write_ini_section)

            master = self._get_master_secret(config)
            stored = encrypt_if_sensitive(
                write_ini_section, key, str(value), master=master
            )
            config.set(write_ini_section, key, stored)
            # getattr 兜底：部分测试绕过 __init__ 构造实例（patch __init__）
            if getattr(self, "_batch_depth", 0):
                # 批量模式：只改内存，由 batch() 退出时统一写盘 + 触发一次回调
                self._batch_dirty = True
                deferred = True
            else:
                self._save_config(config)
                deferred = False
        if not deferred:
            self._fire_pending_changes()

    def set(self, section: str, key: str, value: Any) -> None:
        """设置配置值（别名）"""
        self.set_config(section, key, value)

    def _save_config(self, config: ConfigParser) -> None:
        """保存配置文件（原子写入，需在锁内调用）"""
        from io import StringIO

        buf = StringIO()
        config.write(buf)
        text = buf.getvalue()
        self._atomic_write_text(self.active_config_path, text)
        self._remember_last_good_config_text(text)

        # 更新缓存
        self._config_cache = config
        self._last_modified = self.active_config_path.stat().st_mtime

        # 保存即配置变更：版本自增并标记待触发变更回调
        self._config_version = getattr(self, "_config_version", 0) + 1
        self._change_dirty = True

    def get_bangumi_configs(self) -> dict[str, dict[str, Any]]:
        """获取所有 Bangumi 账号配置段（仅迁移用，DB 为唯一真相源）。

        遍历 INI 中 ``bangumi-*`` 段（排除系统功能段），返回有 username+access_token 的段。
        仅供 ``app.core.accounts._collect_ini_accounts`` 启动迁移使用，运行时请用
        ``app.core.accounts.list_bangumi_configs``。
        """
        config = self.get_config_parser()
        bangumi_configs = {}

        # 遍历所有配置段，查找多账号 bangumi-* 配置段（排除非账号的系统功能段）
        for section_name in config.sections():
            if section_name.startswith("bangumi-") and section_name not in (
                _BANGUMI_NON_ACCOUNT_SECTIONS
            ):
                section_config = self.get_section(section_name)
                if section_config.get("username") and section_config.get(
                    "access_token"
                ):
                    bangumi_configs[section_name] = section_config

        return bangumi_configs

    def get_dev_http_snapshot(self) -> dict[str, Any]:
        """读取 [dev] 段影响 HTTP 请求的字段快照

        返回 dict 含 script_proxy/ssl_verify/bgm_api_proxy/bgm_next_proxy 与
        ECH 相关字段（ech_mode/ech_doh_url/ech_doh_use_proxy/ech_hosts/ech_ech_config），
        ECH 默认值与其他层（config_schema / ech.py 常量）保持一致。
        """
        return {
            "script_proxy": self.get("dev", "script_proxy", fallback=""),
            "ssl_verify": self.get("dev", "ssl_verify", fallback=True),
            "bgm_api_proxy": self.get("dev", "bgm_api_proxy", fallback=""),
            "bgm_next_proxy": self.get("dev", "bgm_next_proxy", fallback=""),
            "ech_mode": self.get("dev", "ech_mode", fallback="off"),
            "ech_doh_url": self.get(
                "dev", "ech_doh_url", fallback="https://dns.alidns.com/resolve"
            ),
            "ech_doh_use_proxy": self.get("dev", "ech_doh_use_proxy", fallback=False),
            "ech_hosts": self.get(
                "dev", "ech_hosts", fallback="bgm.tv,chii.in,next.bgm.tv,lain.bgm.tv"
            ),
            "ech_ech_config": self.get("dev", "ech_ech_config", fallback=""),
        }

    def _migrate_sync_single_username_to_bangumi(self, config: ConfigParser) -> None:
        """将 [sync] single_username 迁移到 [bangumi] media_server_username 后删除旧键。"""
        if not config.has_section("sync") or not config.has_option(
            "sync", "single_username"
        ):
            return

        old_val = config.get("sync", "single_username", fallback="").strip()
        if not old_val:
            config.remove_option("sync", "single_username")
            self._save_config(config)
            return

        existing = ""
        if config.has_section("bangumi") and config.has_option(
            "bangumi", "media_server_username"
        ):
            existing = config.get(
                "bangumi", "media_server_username", fallback=""
            ).strip()

        if existing:
            config.remove_option("sync", "single_username")
            self._save_config(config)
            logger.info(
                "配置迁移：已删除废弃项 sync.single_username（bangumi.media_server_username 已有值）"
            )
            return

        if not config.has_section("bangumi"):
            config.add_section("bangumi")
        config.set("bangumi", "media_server_username", old_val)
        config.remove_option("sync", "single_username")
        self._save_config(config)
        logger.info(
            "配置迁移：已将 sync.single_username 写入 bangumi.media_server_username 并删除旧键"
        )

    def _migrate_notification_section_names(self, config: ConfigParser) -> None:
        """通知配置段重命名：webhook-N → notify-webhook-N, email-N → notify-email-N

        幂等：已重命名的配置不会再次迁移。仅迁移 section 名，字段不变。
        """
        renamed = False
        for section in list(config.sections()):
            # webhook-N → notify-webhook-N（跳过已是 notify- 前缀的）
            if section.startswith("webhook-") and not section.startswith(
                "notify-webhook-"
            ):
                suffix = section[len("webhook-") :]
                new_name = f"notify-webhook-{suffix}"
                items = dict(config.items(section))
                config.remove_section(section)
                config.add_section(new_name)
                for k, v in items.items():
                    config.set(new_name, k, v)
                renamed = True
            elif section.startswith("email-") and not section.startswith(
                "notify-email-"
            ):
                suffix = section[len("email-") :]
                new_name = f"notify-email-{suffix}"
                items = dict(config.items(section))
                config.remove_section(section)
                config.add_section(new_name)
                for k, v in items.items():
                    config.set(new_name, k, v)
                renamed = True
        if renamed:
            self._save_config(config)
            logger.info("配置迁移：通知段已重命名为 notify-webhook-N / notify-email-N")

    def get_trakt_config(self) -> dict[str, Any]:
        """获取 Trakt 配置"""
        config = self.get_config_parser()

        # 检查 trakt 节是否存在
        if not config.has_section("trakt"):
            return {}

        trakt_config = self.get_section("trakt")

        # 确保配置有默认值
        default_config = {
            "client_id": "",
            "client_secret": "",
            "redirect_uri": "http://localhost:8000/api/trakt/auth/callback",
            "default_sync_interval": "0 */6 * * *",
            "default_enabled": True,
        }

        # 合并配置，确保所有键都存在
        for key, default_value in default_config.items():
            if key not in trakt_config:
                trakt_config[key] = default_value
            elif key == "default_enabled":
                # 转换布尔值
                value = trakt_config[key]
                if isinstance(value, str):
                    trakt_config[key] = value.lower() in (
                        "true",
                        "1",
                        "yes",
                        "on",
                        "enabled",
                    )
                else:
                    trakt_config[key] = bool(value)

        return trakt_config

    def get_scheduler_config(self) -> dict[str, Any]:
        """获取调度器配置"""
        config = self.get_config_parser()

        # 检查 scheduler 节是否存在
        if not config.has_section("scheduler"):
            # 即使没有 scheduler 段，也返回 timezone 默认值（含 TZ 环境变量覆盖）
            tz = os.environ.get("TZ") or "Asia/Shanghai"
            return {"timezone": tz}

        scheduler_config = self.get_section("scheduler")

        # 确保配置有默认值并转换类型
        default_config = {
            "startup_delay": 30,
            "max_concurrent_syncs": 3,
            "job_timeout": 300,
            "max_retries": 3,
            "retry_delay": 60,
        }

        # 合并配置并转换类型
        result_config = {}
        for key, default_value in default_config.items():
            value = scheduler_config.get(key)
            if value is None or value == "":
                result_config[key] = default_value
            else:
                # 转换为整数
                try:
                    result_config[key] = int(value)
                except (ValueError, TypeError):
                    result_config[key] = default_value

        # 时区配置（字符串类型）：优先 config.ini，其次 TZ 环境变量，兜底 Asia/Shanghai
        tz = scheduler_config.get("timezone") or os.environ.get("TZ") or "Asia/Shanghai"
        result_config["timezone"] = tz.strip() or "Asia/Shanghai"

        return result_config

    def get_scheduler_timezone(self) -> str:
        """获取调度器配置的时区名（默认 Asia/Shanghai）

        供需要与 cron 调度保持同一"今日"边界的模块使用，
        避免服务器系统时区与配置时区不一致导致日期错位。
        """
        return self.get_scheduler_config().get("timezone", "Asia/Shanghai")

    def today_in_scheduler_tz(self) -> _date:
        """返回调度器时区下的今日 date

        服务器系统时区（Docker 默认 UTC）可能与 [scheduler] timezone 不一致，
        date.today() 取系统时区会导致跨时区场景下"今日"错位。
        """
        from datetime import datetime
        from zoneinfo import ZoneInfo

        tz_name = self.get_scheduler_timezone()
        try:
            return datetime.now(ZoneInfo(tz_name)).date()
        except Exception:
            # 时区名无效等异常降级到系统本地日期
            return _date.today()

    def get_feiniu_config(self) -> dict[str, Any]:
        """飞牛 trimmedia 同步配置（默认关闭）"""
        defaults: dict[str, Any] = {
            "enabled": False,
            "db_path": "",
            "min_percent": 85,
            "user_filter": "all",
            "time_range": "all",
            "sync_interval": "*/15 * * * *",
            "limit": 100,
        }
        raw = self.get_section("feiniu", {})
        out: dict[str, Any] = {**defaults, **raw}
        ev = out.get("enabled", False)
        if isinstance(ev, str):
            out["enabled"] = ev.strip().lower() in ("true", "1", "yes", "on")
        else:
            out["enabled"] = bool(ev)

        try:
            out["min_percent"] = int(out.get("min_percent", 85))
        except (TypeError, ValueError):
            out["min_percent"] = 85
        try:
            out["limit"] = int(out.get("limit", 100))
        except (TypeError, ValueError):
            out["limit"] = 100

        out["db_path"] = str(out.get("db_path") or "").strip()
        out["user_filter"] = str(out.get("user_filter") or "all").strip() or "all"
        out["time_range"] = str(out.get("time_range") or "all").strip() or "all"
        out["sync_interval"] = str(
            out.get("sync_interval") or defaults["sync_interval"]
        ).strip()

        return out

    def get_llm_config(self) -> dict[str, Any]:
        """获取 LLM 全局配置（含默认值）。"""

        defaults: dict[str, Any] = {
            "provider": "openai_compat",
            "api_base": "https://api.openai.com/v1",
            "api_key": "",
            "model": "gpt-4o-mini",
            "max_tokens": 2000,
            "temperature": 0.7,
            "timeout": 60,
            # LLM 调用记录保留天数：DB 启动时按此清理 llm_usage 旧记录
            # （见 app/core/database/__init__.py）；属活配置而非死键。
            "retention_days": 365,
        }
        raw = self.get_section(LLM_SECTION, {})
        merged: dict[str, Any] = {**defaults, **raw}
        # 空字符串会覆盖默认值（{**defaults, **raw} 语义），对关键枚举字段兜底
        if not merged.get("provider"):
            merged["provider"] = "openai_compat"
        # 确保类型正确（使用 is not None 以允许 0 等 falsy 值）
        if merged.get("max_tokens") is not None:
            merged["max_tokens"] = int(merged["max_tokens"])
        if merged.get("temperature") is not None:
            merged["temperature"] = float(merged["temperature"])
        if merged.get("timeout") is not None:
            merged["timeout"] = int(merged["timeout"])
        return merged

    def get_sync_llm_match_config(self) -> dict[str, Any]:
        """获取 [sync] 段 LLM 匹配增强（llm_match_*）配置，集中填充默认值。

        上游调度器/编排曾各自直接 ``get("sync", "llm_match_*", fallback=...)``；
        本方法将其正式化为单一读取入口，保证默认值一致。

        返回字段：
        - llm_match_assist (bool, 默认 false)
        - llm_match_cron (str, 默认 "*/1 * * * *")
        - llm_match_retention_days (int, 默认 30)
        - llm_match_max_iterations (str, 默认空=按 thinking_level 映射)
        - llm_match_recovery_timeout_s (int, 默认 120)
        - llm_match_concurrency (int, 默认 3)
        - llm_match_thinking_level (str, 默认 "medium")
        """

        def _to_int(v: Any, default: int) -> int:
            try:
                return int(v)
            except (TypeError, ValueError):
                return default

        return {
            "llm_match_assist": to_bool(
                self.get("sync", "llm_match_assist", fallback=False), False
            ),
            "llm_match_cron": self.get(
                "sync", "llm_match_cron", fallback="*/1 * * * *"
            ),
            "llm_match_retention_days": _to_int(
                self.get("sync", "llm_match_retention_days", fallback=30), 30
            ),
            "llm_match_max_iterations": self.get(
                "sync", "llm_match_max_iterations", fallback=""
            )
            or "",
            "llm_match_recovery_timeout_s": _to_int(
                self.get("sync", "llm_match_recovery_timeout_s", fallback=120), 120
            ),
            "llm_match_concurrency": _to_int(
                self.get("sync", "llm_match_concurrency", fallback=3), 3
            ),
            "llm_match_thinking_level": self._normalize_thinking_level(
                self.get("sync", "llm_match_thinking_level", fallback="medium"),
                default="medium",
            ),
        }

    def get_fongmi_config(self) -> dict[str, Any]:
        """fongmi 局域网轮询同步配置（默认关闭）

        与 feiniu 驱动不同，fongmi 不依赖本地数据库，而是通过局域网 HTTP
        轮询设备的 /media 端点获取播放状态。
        """
        defaults: dict[str, Any] = {
            "enabled": False,
            "devices": "",
            "subnet": "",
            "auto_scan": True,
            "sync_interval": "*/3 * * * *",
            "min_percent": 80,
        }
        raw = self.get_section("fongmi", {})
        out: dict[str, Any] = {**defaults, **raw}

        ev = out.get("enabled", False)
        if isinstance(ev, str):
            out["enabled"] = ev.strip().lower() in ("true", "1", "yes", "on")
        else:
            out["enabled"] = bool(ev)

        av = out.get("auto_scan", True)
        if isinstance(av, str):
            out["auto_scan"] = av.strip().lower() in ("true", "1", "yes", "on")
        else:
            out["auto_scan"] = bool(av)

        try:
            out["min_percent"] = int(out.get("min_percent", 80))
        except (TypeError, ValueError):
            out["min_percent"] = 80

        out["devices"] = str(out.get("devices") or "").strip()
        out["subnet"] = str(out.get("subnet") or "").strip()
        out["sync_interval"] = str(
            out.get("sync_interval") or defaults["sync_interval"]
        ).strip()

        return out

    def get_episode_sync_limits(self) -> tuple[int, int]:
        """季/集同步上限，用于超长连载番（默认 season≤100、episode≤9999）。"""
        max_season = self.get("sync", "max_sync_season", fallback=100)
        max_episode = self.get("sync", "max_sync_episode", fallback=9999)
        try:
            max_season = int(max_season)
        except (TypeError, ValueError):
            max_season = 100
        try:
            max_episode = int(max_episode)
        except (TypeError, ValueError):
            max_episode = 9999
        return max_season, max_episode

    # ── summary 配置增删改查 ────────────────────────────────────────────

    _SUMMARY_FIELDS = (
        "enabled",
        "name",
        "cron",
        "lookback_days",
        "user_name",
        "system_prompt",
        "max_records",
        "memory_limit",
        "related_limit",
        "thinking_level",
    )

    _VALID_THINKING_LEVELS = frozenset({"off", "low", "medium", "high"})

    def _normalize_thinking_level(self, raw: Any, *, default: str) -> str:
        """归一化 thinking_level：strip + 小写，非法值回落 ``default``。

        合法值集合复用 ``_VALID_THINKING_LEVELS``（与 summary 配置同一来源）。
        调用方显式传入 ``default``（llm_match 为 medium，summary 为 off），避免隐藏默认值。
        """
        normalized = str(raw or "").strip().lower()
        if normalized not in self._VALID_THINKING_LEVELS:
            logger.warning(f"thinking_level 非法值 {raw!r}，回落默认档 {default!r}")
            return default
        return normalized

    def get_summary_configs(self) -> list[dict[str, Any]]:
        """获取所有 summary 配置节，按名称排序。"""
        configs: list[dict[str, Any]] = []
        config = self.get_config_parser()
        for section_name in config.sections():
            if section_name.startswith("summary-"):
                section_config = self.get_section(section_name)
                section_config["name"] = section_name[len("summary-") :]
                # 容错：先归一化（去空格+小写），非法才回落默认值
                section_config["thinking_level"] = self._normalize_thinking_level(
                    section_config.get("thinking_level", ""), default="off"
                )
                configs.append(section_config)
        configs.sort(key=lambda x: x.get("name", ""))
        return configs

    def save_summary_config(
        self, config_data: dict[str, Any], old_name: str = ""
    ) -> None:
        """创建或更新 [summary-{name}] 配置节。

        如果提供了 old_name（重命名场景），则先删除旧配置节。
        """
        with self._lock:
            config = self._get_config_parser_nolock()
            name = config_data.get("name") or old_name
            if not name:
                raise ValueError("save_summary_config: name 不能为空")
            section_name = f"summary-{name}"

            if old_name and old_name != name:
                old_section = f"summary-{old_name}"
                if config.has_section(old_section):
                    config.remove_section(old_section)

            if not config.has_section(section_name):
                config.add_section(section_name)

            for field in self._SUMMARY_FIELDS:
                if field in config_data:
                    config.set(section_name, field, str(config_data[field]))

            self._save_config(config)
        self._fire_pending_changes()

    def delete_summary_config(self, name: str) -> None:
        """删除 [summary-{name}] 配置节。"""
        with self._lock:
            config = self._get_config_parser_nolock()
            section_name = f"summary-{name}"
            if config.has_section(section_name):
                config.remove_section(section_name)
                self._save_config(config)
        self._fire_pending_changes()

    def rename_notification_type(self, old_type: str, new_type: str) -> int:
        """将 webhook/邮件配置中的通知类型从 old_type 替换为 new_type。

        用于追番总结任务改名时，自动更新已订阅该任务通知的 webhook/邮件配置，
        避免用户手动重新勾选。
        """
        updated = 0
        with self._lock:
            config = self._get_config_parser_nolock()
            for section in config.sections():
                if not (
                    section.startswith("notify-webhook-")
                    or section.startswith("notify-email-")
                ):
                    continue
                types_raw = config.get(section, "types", fallback="")
                if not types_raw or types_raw.strip() == "all":
                    continue
                type_list = [t.strip() for t in types_raw.split(",")]
                if old_type not in type_list:
                    continue
                type_list = [new_type if t == old_type else t for t in type_list]
                config.set(section, "types", ", ".join(type_list))
                updated += 1
            if updated:
                self._save_config(config)
        self._fire_pending_changes()
        return updated

    # ────────────────────────────────────────────────────────────────────

    def get_all_config(self) -> dict[str, dict[str, Any]]:
        """获取所有配置（Bangumi 账号由 DB 管理，不在此返回）"""
        config = self.get_config_parser()
        result = {}

        for section_name in config.sections():
            # 跳过 bangumi-* 账号段（已迁移到 DB，由 /api/bangumi/accounts 管理）
            if section_name.startswith("bangumi-") and section_name not in (
                _BANGUMI_NON_ACCOUNT_SECTIONS
            ):
                continue
            # 跳过遗留单用户段 [bangumi]（账号字段已迁移到 DB，
            # 避免 decrypt_api_config_payload 解密后明文返回 access_token）
            if section_name == "bangumi":
                continue
            # 统一键名格式：将连字符转换为下划线
            normalized_key = section_name.replace("-", "_")
            result[normalized_key] = self.get_section(section_name)

        return result

    def save_config(self) -> None:
        """保存配置（批量模式下并入 batch() 的统一写盘）。"""
        config = self.get_config_parser()
        with self._lock:
            deferred = bool(getattr(self, "_batch_depth", 0))
            if deferred:
                self._batch_dirty = True
            else:
                self._save_config(config)
        if not deferred:
            self._fire_pending_changes()

    def _needs_migration(self) -> bool:
        """检查是否需要执行配置迁移"""
        config = self.get_config_parser()

        # 检查是否存在旧的webhook配置
        has_old_webhook = config.has_option("notification", "webhook_url")

        # 检查是否已经存在新的webhook配置段
        has_new_webhook = any(
            section.startswith("notify-webhook-") for section in config.sections()
        )

        # 检查是否存在旧的邮件配置
        has_old_email = config.has_option("notification", "email_enabled")

        # 检查是否已经存在新的邮件配置段
        has_new_email = any(
            section.startswith("notify-email-") for section in config.sections()
        )

        # 如果存在旧配置且不存在新配置，则需要迁移
        return (has_old_webhook and not has_new_webhook) or (
            has_old_email and not has_new_email
        )

    def _migrate_webhook_config(self) -> None:
        """将旧的webhook配置迁移到新的多webhook结构"""
        config = self.get_config_parser()

        # 读取旧的webhook配置
        webhook_enabled = config.get(
            "notification", "webhook_enabled", fallback="False"
        )
        webhook_url = config.get("notification", "webhook_url", fallback="")
        webhook_method = config.get("notification", "webhook_method", fallback="POST")
        webhook_headers = config.get("notification", "webhook_headers", fallback="")
        webhook_template = config.get("notification", "webhook_template", fallback="")

        # 删除旧的webhook配置字段
        if config.has_option("notification", "webhook_enabled"):
            config.remove_option("notification", "webhook_enabled")
        if config.has_option("notification", "webhook_url"):
            config.remove_option("notification", "webhook_url")
        if config.has_option("notification", "webhook_method"):
            config.remove_option("notification", "webhook_method")
        if config.has_option("notification", "webhook_headers"):
            config.remove_option("notification", "webhook_headers")
        if config.has_option("notification", "webhook_template"):
            config.remove_option("notification", "webhook_template")

        if webhook_url and webhook_headers and webhook_template:
            # 创建新的webhook-1配置段
            if not config.has_section("notify-webhook-1"):
                config.add_section("notify-webhook-1")

            config.set("notify-webhook-1", "id", "1")
            config.set("notify-webhook-1", "enabled", webhook_enabled)
            config.set("notify-webhook-1", "url", webhook_url)
            config.set("notify-webhook-1", "method", webhook_method)
            config.set("notify-webhook-1", "headers", webhook_headers)
            config.set("notify-webhook-1", "template", webhook_template)

            # 迁移策略：只启用错误通知类型，保持原有行为
            config.set("notify-webhook-1", "types", "mark_failed")

            # 保存配置
            self._save_config(config)

            logger.info(
                "配置迁移完成：旧webhook配置已迁移到notify-webhook-1配置段（仅启用mark_failed类型）"
            )
        else:
            # 字段不完整，删除旧配置但不创建新配置
            self._save_config(config)
            logger.info("配置迁移：旧webhook配置字段不完整，已删除旧配置")

    def _migrate_email_config(self) -> None:
        """将旧的邮件配置迁移到新的多邮件结构"""
        config = self.get_config_parser()

        # 读取旧的邮件配置
        email_enabled = config.get("notification", "email_enabled", fallback="False")
        smtp_server = config.get("notification", "smtp_server", fallback="")
        smtp_port = config.get("notification", "smtp_port", fallback="587")
        smtp_username = config.get("notification", "smtp_username", fallback="")
        smtp_password = config.get("notification", "smtp_password", fallback="")
        smtp_use_tls = config.get("notification", "smtp_use_tls", fallback="True")
        email_from = config.get("notification", "email_from", fallback="")
        email_to = config.get("notification", "email_to", fallback="")
        email_subject = config.get("notification", "email_subject", fallback="")
        template = config.get("notification", "template", fallback="")

        # 删除旧的邮件配置字段
        if config.has_option("notification", "email_enabled"):
            config.remove_option("notification", "email_enabled")
        if config.has_option("notification", "smtp_server"):
            config.remove_option("notification", "smtp_server")
        if config.has_option("notification", "smtp_port"):
            config.remove_option("notification", "smtp_port")
        if config.has_option("notification", "smtp_username"):
            config.remove_option("notification", "smtp_username")
        if config.has_option("notification", "smtp_password"):
            config.remove_option("notification", "smtp_password")
        if config.has_option("notification", "smtp_use_tls"):
            config.remove_option("notification", "smtp_use_tls")
        if config.has_option("notification", "email_from"):
            config.remove_option("notification", "email_from")
        if config.has_option("notification", "email_to"):
            config.remove_option("notification", "email_to")
        if config.has_option("notification", "email_subject"):
            config.remove_option("notification", "email_subject")
        if config.has_option("notification", "template"):
            config.remove_option("notification", "template")
        # 清理旧字段名（如果存在）
        if config.has_option("notification", "email_template_file"):
            config.remove_option("notification", "email_template_file")

        # 删除notification配置空间
        if config.has_section("notification"):
            config.remove_section("notification")

        if smtp_server and smtp_username and smtp_password and email_from:
            # 创建新的email-1配置段
            if not config.has_section("notify-email-1"):
                config.add_section("notify-email-1")

            config.set("notify-email-1", "id", "1")
            config.set("notify-email-1", "enabled", email_enabled)
            config.set("notify-email-1", "smtp_server", smtp_server)
            config.set("notify-email-1", "smtp_port", smtp_port)
            config.set("notify-email-1", "smtp_username", smtp_username)
            config.set("notify-email-1", "smtp_password", smtp_password)
            config.set("notify-email-1", "smtp_use_tls", smtp_use_tls)
            config.set("notify-email-1", "email_from", email_from)
            config.set("notify-email-1", "email_to", email_to)
            config.set("notify-email-1", "email_subject", email_subject)
            config.set("notify-email-1", "template", template)

            # 迁移策略：只启用错误通知类型，保持原有行为
            config.set("notify-email-1", "types", "mark_failed")

            # 保存配置
            self._save_config(config)

            logger.info(
                "配置迁移完成：旧邮件配置已迁移到email-1配置段（仅启用mark_failed类型）"
            )
        else:
            # 字段不完整，删除旧配置但不创建新配置
            self._save_config(config)
            logger.info("配置迁移：旧邮件配置字段不完整，已删除旧配置")


# 全局配置实例
config_manager = ConfigManager()

# 可注入钩子：默认返回模块级单例；测试/DI 可通过 set_config_manager 替换。
# 注意：仅显式调用 get_config_manager() 的消费方会感知替换，
# 直接 ``from ..core.config import config_manager`` 的代码仍用默认单例。
_config_manager_override: ConfigManager | None = None


def get_config_manager() -> ConfigManager:
    """获取全局配置管理器（优先返回被注入的实例）。"""
    global _config_manager_override
    return (
        _config_manager_override
        if _config_manager_override is not None
        else config_manager
    )


def set_config_manager(instance: ConfigManager) -> None:
    """替换配置管理器实例（测试/DI 注入）。"""
    global _config_manager_override
    _config_manager_override = instance


def reset_config_manager() -> None:
    """复位配置管理器，恢复默认模块级单例。"""
    global _config_manager_override
    _config_manager_override = None
