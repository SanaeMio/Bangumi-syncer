"""
日志管理模块
"""

import contextvars
import datetime
import logging as _stdlib_logging
import os
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from ..utils.secret_redact import redact_secrets

if TYPE_CHECKING:
    from .config import ConfigManager

# 与 config.ini / Web 日志 API 对齐的默认相对路径（相对项目根）
DEFAULT_DEV_LOG_FILE = "./log.txt"

# 日志文件超过该大小后轮转（新内容写入 log.txt，旧内容保留为 log.txt.1/.2）
MAX_LOG_FILE_SIZE = 20 * 1024 * 1024
MAX_LOG_BACKUPS = 2

# 级别权重：数字越大越重要
_LEVEL_WEIGHT = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}


def normalize_log_level(raw) -> str:
    """将配置中的日志级别规范化为 DEBUG/INFO/WARNING/ERROR；无效值回退为 INFO。"""
    value = str(raw or "").strip().upper()
    if value == "WARN":
        return "WARNING"
    if value in _LEVEL_WEIGHT:
        return value
    return "INFO"


_REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# 模块路径 -> 中文短模块标签（按前缀匹配，具体规则在前；供日志头 [mod:...] 使用）
_COMPONENT_RULES: tuple[tuple[str, str], ...] = (
    ("app.core.logging", "日志"),
    ("app.core.config_secret_crypto", "配置"),
    ("app.core.config", "配置"),
    ("app.core.accounts", "账号"),
    ("app.core.database.pending_candidates", "LLM 匹配"),
    ("app.core.database.agent_runs", "Agent 执行"),
    ("app.core.database.pending_sync_queue", "Bangumi 补发"),
    ("app.core.database.sync_records", "同步服务"),
    ("app.core.database.plugins", "插件"),
    ("app.core.database", "数据库"),
    ("app.core.security", "认证"),
    ("app.core.scheduler_registry", "调度"),
    ("app.core.startup_info", "启动"),
    ("app.core.navigation_registry", "导航"),
    ("app.core", "核心"),
    ("app.api", "Web 接口"),
    ("app.main", "主程序"),
    ("app.mcp", "MCP 服务"),
    ("app.services.agent.budget", "LLM 匹配"),
    ("app.services.agent", "Agent 执行"),
    ("app.plugins.builtin.airing_today.scheduler", "今日放送"),
    ("app.plugins.builtin.bangumi_archive.scheduler", "Bangumi 归档"),
    ("app.plugins.builtin.bangumi_replay.scheduler", "Bangumi 补发"),
    ("app.services.bangumi", "Bangumi 账号"),
    ("app.services.base.notifier_helpers", "通知"),
    ("app.services.base", "调度"),
    ("app.services.config_runtime", "配置"),
    ("app.plugins.builtin.custom", "自定义同步"),
    ("app.plugins.builtin.emby", "Emby 同步"),
    ("app.plugins.builtin.feiniu", "飞牛同步"),
    ("app.plugins.builtin.fongmi", "fongmi 同步"),
    ("app.plugins.builtin.jellyfin", "Jellyfin 同步"),
    ("app.plugins.builtin.llm_match.scheduler", "LLM 匹配"),
    ("app.services.llm", "LLM 调用"),
    ("app.services.mapping_service", "映射"),
    ("app.plugins.builtin.llm_match.assist", "LLM 匹配"),
    ("app.services.matching", "匹配"),
    ("app.plugins.builtin.summary.memory", "记忆"),
    ("app.services.notification_service", "通知"),
    ("app.plugins.builtin.plex", "Plex 同步"),
    ("app.services.restore_point_service", "还原点"),
    ("app.services.scheduler_bootstrap", "调度"),
    ("app.plugins.builtin.summary", "追番总结"),
    ("app.services.sync_service.orchestrator", "同步编排"),
    ("app.services.sync_service", "同步服务"),
    ("app.plugins.builtin.trakt", "Trakt 同步"),
    ("app.services.upgrade_service", "升级"),
    ("app.services", "服务"),
    ("app.utils.announcements_fetcher", "公告"),
    ("app.utils.bangumi_api", "Bangumi 接口"),
    ("app.plugins.builtin.bangumi_archive.archive", "Bangumi 归档"),
    ("app.plugins.builtin.bangumi_archive", "Bangumi 归档"),
    ("app.plugins.builtin.bangumi_data.data", "Bangumi 数据"),
    ("app.plugins.builtin.bangumi_data", "Bangumi 数据"),
    ("app.plugins.builtin.bangumi_replay", "Bangumi 补发"),
    ("app.plugins.builtin.notify_dingtalk", "通知"),
    ("app.plugins.builtin.notify_email", "通知"),
    ("app.plugins.builtin.notify_in_app", "通知"),
    ("app.plugins.builtin.notify_webhook", "通知"),
    ("app.plugins.builtin.notify_wecom", "通知"),
    ("app.plugins", "插件"),
    ("app.utils.bgm_poster_service", "封面"),
    ("app.utils.docker_helper", "Docker 环境"),
    ("app.utils.ech", "ECH 加密"),
    ("app.utils.github_release", "GitHub 发布"),
    ("app.utils.http_base", "HTTP 请求"),
    ("app.utils.notifier", "通知"),
    ("app.utils.retry", "重试"),
    ("app.utils.truncate", "文本截断"),
    ("app.utils", "工具"),
    ("uvicorn.access", "访问日志"),
    ("uvicorn", "Uvicorn 服务"),
    ("fastmcp", "MCP 服务"),
    ("httpx", "HTTP 请求"),
    ("httpcore", "HTTP 请求"),
    ("apscheduler", "调度服务"),
)


def component_label_for_module(module_name: str | None) -> str:
    """将（标准库）日志器名或调用模块路径映射为中文短标签。"""
    name = str(module_name or "").strip()
    if not name or name == "__main__":
        return "主程序"
    for prefix, label in _COMPONENT_RULES:
        if name == prefix or name.startswith(prefix + "."):
            return label
    tail = name.rsplit(".", 1)[-1].strip()
    return tail or "系统"


def _infer_caller_component() -> str:
    """根据调用栈推断第一条非 logging.py 帧的模块中文标签。"""
    try:
        frame = sys._getframe(1)
    except (AttributeError, ValueError):
        return "系统"
    while frame is not None:
        module_name = frame.f_globals.get("__name__", "")
        if module_name != __name__:
            return component_label_for_module(module_name)
        frame = frame.f_back
    return "系统"


# 同步日志关联 ID（线程内通过 ContextVar 传播）
sync_run_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "sync_run_id", default=None
)

RUN_ID_FIELD_WIDTH = 28  # 供 UI 等宽展示参考；写入文件时不填充空格


def get_sync_run_id() -> str | None:
    """当前同步 run_id；无上下文时为 None。"""
    return sync_run_id.get()


# 请求关联 ID（由 HTTP 中间件注入，随 copy_context 进入工作线程）
log_request_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "log_request_id", default=""
)

# 批次关联 ID（批量补发等过程覆盖多个 run）
log_batch_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "log_batch_id", default=""
)


def get_request_id() -> str:
    """当前请求关联 ID；无请求上下文时返回空字符串。"""
    return log_request_id.get()


def get_batch_id() -> str:
    """当前批次关联 ID；无批次上下文时返回空字符串。"""
    return log_batch_id.get()


@contextmanager
def sync_log_context(run_id: str) -> Iterator[str]:
    """在作用域内为日志行附加 [run:...] 标记。"""
    token = sync_run_id.set(run_id)
    try:
        yield run_id
    finally:
        sync_run_id.reset(token)


@contextmanager
def batch_log_context(bid: str) -> Iterator[str]:
    """在作用域内为日志行附加 [batch:...] 标记（通常包裹一批 run）。"""
    token = log_batch_id.set(bid)
    try:
        yield bid
    finally:
        log_batch_id.reset(token)


def new_batch_id() -> str:
    """生成唯一批次 ID。"""
    return f"batch_{int(time.time() * 1000)}"


def new_inline_sync_run_id(counter: int) -> str:
    """直调 sync_custom_item 时生成 run_id。"""
    return f"sync_inline_{counter}_{int(time.time())}"


def new_retry_sync_run_id(record_id: int) -> str:
    """手动重试同步记录时生成 run_id。"""
    return f"retry_{record_id}_{int(time.time())}"


def new_sync_run_id(prefix: str = "sync") -> str:
    """通用同步 run_id 生成器（用于未显式包裹 sync_log_context 的同步入口，
    保证每条同步记录都有关联 run_id，从而可在日志页按 run 跳转定位）。"""
    return f"{prefix}_{int(time.time() * 1000)}"


def resolve_dev_log_file_path(raw: str) -> Path:
    """将配置中的 log_file 转为绝对 Path（仅将以 ./ 开头的视为相对项目根）。"""
    if raw.startswith("./"):
        return _REPO_ROOT / raw.split("./", 1)[1]
    return Path(raw)


def effective_dev_log_file_raw(config_manager: "ConfigManager") -> str | None:
    """
    返回将用于打开日志文件的原始配置字符串；None 表示显式留空、禁用文件日志。
    缺键时使用 DEFAULT_DEV_LOG_FILE。
    """
    cfg = config_manager.get_config_parser()
    if not cfg.has_section("dev"):
        return DEFAULT_DEV_LOG_FILE
    if not cfg.has_option("dev", "log_file"):
        return DEFAULT_DEV_LOG_FILE
    raw = str(cfg.get("dev", "log_file", fallback="")).strip()
    if raw == "":
        return None
    return raw


def resolved_dev_log_file_path(
    config_manager: "ConfigManager",
) -> Path | None:
    """当前配置下解析后的日志文件绝对路径；禁用时为 None。"""
    raw = effective_dev_log_file_raw(config_manager)
    if raw is None:
        return None
    return resolve_dev_log_file_path(raw).resolve()


class Logger:
    """日志管理器"""

    # 日志级别常量
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"

    def __init__(self) -> None:
        self.need_mix = True
        self.api_key = "_hide_api_key_"
        self.netloc = "_mix_netloc_"
        self.netloc_replace = "_mix_netloc_"
        self.user_name = self._get_safe_username()

        # 延迟获取debug_mode，避免循环依赖
        self._debug_mode = None
        self._log_level: str | None = None
        self._log_file_path: Path | None = None
        # 不在 __init__ 中打开日志文件：模块执行 logger = Logger() 时，若此处导入
        # config，而 config 初始化链又 import logger，会触发 partially initialized 循环依赖。
        self._log_file_lazy_initialized = False
        self._log_file_import_warned = False
        self._file_lock = threading.RLock()
        # 日志监听器列表（用于实时捕获日志，如重试 SSE 推送）
        self._listeners: list[Callable[[str, str], None]] = []
        # 是否已注册配置变更监听（幂等，避免重复注册）
        self._config_change_listener_registered = False

    def add_listener(self, callback: Callable[[str, str], None]) -> None:
        """添加日志监听器

        callback 签名: callback(log_line: str, level: str)
        log_line 为完整日志行（含时间戳和级别前缀），level 为级别字符串（DEBUG/INFO/WARNING/ERROR）
        """
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[str, str], None]) -> None:
        """移除日志监听器"""
        try:
            self._listeners.remove(callback)
        except ValueError:
            pass

    def _notify_listeners(self, log_line: str, level: str | None) -> None:
        """通知所有监听器（监听器异常不影响日志输出）"""
        if not self._listeners:
            return
        level_str = level or ""
        for cb in list(self._listeners):
            try:
                cb(log_line, level_str)
            except Exception:
                pass

    def _get_safe_username(self) -> str:
        """安全地获取用户名"""
        try:
            return os.getlogin()
        except (OSError, AttributeError):
            # Docker环境或其他无法获取登录用户的环境
            return os.environ.get("USER", os.environ.get("USERNAME", "docker_user"))

    def _close_log_file_handle(self) -> None:
        if hasattr(self, "log_file"):
            try:
                self.log_file.close()
            except OSError:
                pass
            del self.log_file
        self._log_file_path = None

    def _lazy_init_log_file_once(self) -> None:
        """首次写日志前再绑定文件与 config（避免与 config 模块循环导入）。"""
        if self._log_file_lazy_initialized:
            return
        with self._file_lock:
            if self._log_file_lazy_initialized:
                return
            try:
                if self._setup_log_file():
                    self._log_file_lazy_initialized = True
            except Exception as e:
                try:
                    print(f"文件日志初始化异常: {e!r}", file=sys.stderr)
                except Exception:
                    pass

    def _setup_log_file(self) -> bool:
        """设置日志文件（成功/跳过/失败均向 stderr 输出一行，便于排查）。

        返回 True 表示已尝试绑定 config（含显式禁用文件日志）；False 表示
        config 尚未可导入或日志文件初始化失败，调用方应稍后重试。
        """
        self._close_log_file_handle()

        try:
            from .config import config_manager
        except ImportError as e:
            if not self._log_file_import_warned:
                print(
                    f"文件日志未启用: 无法导入 config（{e!r}），仅输出到控制台",
                    file=sys.stderr,
                )
                self._log_file_import_warned = True
            return False

        raw = effective_dev_log_file_raw(config_manager)
        if raw is None:
            print(
                "文件日志已禁用: [dev] log_file 为空（留空则禁用）",
                file=sys.stderr,
            )
            return True

        log_path = resolve_dev_log_file_path(raw)
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            if log_path.exists() and log_path.stat().st_size >= MAX_LOG_FILE_SIZE:
                self._rotate_log_file(log_path)
            # 始终用追加模式打开：轮转失败时不会截断原日志；轮转成功时自动创建新文件
            self.log_file = open(log_path, "a", encoding="utf-8", buffering=1)
            self._log_file_path = log_path.resolve()
            print(
                f"文件日志已启用: {self._log_file_path}",
                file=sys.stderr,
            )
            return True
        except OSError as e:
            try:
                print(
                    f"文件日志打开失败: {e!r} 路径={log_path}",
                    file=sys.stderr,
                )
            except Exception:
                pass
            return False

    def _rotate_log_file(self, log_path: Path) -> None:
        """日志文件超出大小上限时轮转，保留最近的 MAX_LOG_BACKUPS 份备份。"""
        for i in range(MAX_LOG_BACKUPS, 0, -1):
            prev = log_path if i == 1 else Path(f"{log_path}.{i - 1}")
            cur = Path(f"{log_path}.{i}")
            if prev.exists():
                if cur.exists():
                    try:
                        cur.unlink()
                    except OSError:
                        continue
                try:
                    prev.rename(cur)
                except OSError:
                    continue

    def _ensure_log_file_for_write(self) -> None:
        """写前检查：路径丢失时重新打开；运行期达到大小阈值时轮转并重开。"""
        with self._file_lock:
            if not hasattr(self, "log_file") or self._log_file_path is None:
                return
            log_path = self._log_file_path
            try:
                exists = log_path.exists()
            except OSError:
                exists = False
            if not exists:
                print(
                    f"文件日志路径已丢失，尝试重新打开: {log_path}",
                    file=sys.stderr,
                )
                if not self._setup_log_file():
                    self._log_file_lazy_initialized = False
                return
            try:
                size = log_path.stat().st_size
            except (OSError, TypeError, ValueError):
                size = 0
            if not isinstance(size, (int, float)) or size < MAX_LOG_FILE_SIZE:
                return
            # 先关闭句柄再轮转，避免 Windows 上文件占用导致 rename 失败
            self._close_log_file_handle()
            try:
                self._rotate_log_file(log_path)
            except OSError:
                pass
            try:
                self.log_file = open(log_path, "a", encoding="utf-8", buffering=1)
                self._log_file_path = log_path.resolve()
            except OSError as e:
                self._log_file_lazy_initialized = False
                try:
                    print(
                        f"日志轮转后重新打开失败: {e!r} 路径={log_path}",
                        file=sys.stderr,
                    )
                except Exception:
                    pass

    def _ensure_config_change_listener(self) -> None:
        """注册配置变更监听：配置变更后失效日志级别/调试开关缓存（幂等）。

        延迟到首次真正访问 config_manager 时才注册，避免模块初始化期
        与 config 初始化链形成循环依赖（logger = Logger() 时不可 import config）。
        """
        if self._config_change_listener_registered:
            return
        try:
            from .config import config_manager
        except ImportError:
            return
        config_manager.register_config_change_listener(self._invalidate_config_cache)
        self._config_change_listener_registered = True

    def _invalidate_config_cache(self) -> None:
        """配置变更回调：清空 log_level/debug_mode 缓存并同步日志文件路径。"""
        self._debug_mode = None
        self._log_level = None
        self._sync_log_file_path()

    def _sync_log_file_path(self) -> None:
        """配置变更后比较生效路径；路径变化则关闭旧句柄，下次写入按新配置重开。"""
        with self._file_lock:
            if not self._log_file_lazy_initialized and not hasattr(self, "log_file"):
                # 尚未首次打开：保持懒初始化，下次写入自然读取新配置。
                return
            try:
                from .config import config_manager

                new_path = resolved_dev_log_file_path(config_manager)
            except Exception:
                return
            if new_path == self._log_file_path:
                return
            self._close_log_file_handle()
            self._log_file_lazy_initialized = False

    @property
    def debug_mode(self) -> bool:
        """获取调试模式状态"""
        if self._debug_mode is None:
            # 延迟导入，避免循环依赖
            try:
                from .config import config_manager
            except ImportError:
                return False
            self._debug_mode = config_manager.get("dev", "debug", fallback=False)
            self._ensure_config_change_listener()
        return self._debug_mode

    @property
    def log_level(self) -> str:
        """当前配置的日志级别（DEBUG/INFO/WARNING/ERROR）。"""
        if self._log_level is None:
            # 延迟导入，避免循环依赖
            try:
                from .config import config_manager
            except ImportError:
                return "INFO"
            raw = config_manager.get("dev", "log_level", fallback="INFO")
            self._log_level = normalize_log_level(raw)
            self._ensure_config_change_listener()
        return self._log_level

    def log_level_enabled(self, level: str | None) -> bool:
        """判断某级别在当前阈值下是否输出到控制台/文件（监听器不受阈值限制）。"""
        if self.debug_mode:
            return True
        return (
            _LEVEL_WEIGHT.get((level or "INFO").upper(), 20)
            >= _LEVEL_WEIGHT[self.log_level]
        )

    @staticmethod
    def mix_host_gen(netloc: str) -> str:
        """混淆主机名"""
        host, *port = netloc.split(":")
        port_str = ":" + port[0] if port else ""
        new = host[: len(host) // 2] + "_mix_host_" + port_str
        return new

    def mix_args_str(self, *args) -> list:
        """混淆敏感信息（保留旧接口；仅在占位值非空时替换，避免空串误伤正文）。"""
        result: list[str] = []
        for item in args:
            text = str(item)
            if self.api_key:
                text = text.replace(self.api_key, "_hide_api_key_")
            if self.netloc:
                text = text.replace(self.netloc, self.netloc_replace)
            if self.user_name:
                text = text.replace(self.user_name, "_hide_user_")
            result.append(text)
        return result

    def _sanitize_message(self, message: str) -> str:
        """日志消息统一脱敏：用户名遮蔽 + 常见密钥模式脱敏。"""
        if self.need_mix:
            message = self.mix_args_str(message)[0]
        masked = redact_secrets(message)
        return masked if isinstance(masked, str) else message

    @staticmethod
    def _format_message(*args) -> str:
        """将日志参数格式化为消息文本（兼容 stdlib 风格的 % 占位符）。"""
        if not args:
            return ""
        if len(args) == 1:
            return str(args[0])
        if isinstance(args[0], str):
            try:
                return args[0] % args[1:]
            except (TypeError, ValueError):
                pass
        return " ".join(str(i) for i in args)

    @staticmethod
    def _format_exception(exc_info) -> str:
        """把 exc_info（True / 异常对象 / 三元组）格式化为堆栈文本。"""
        if not exc_info:
            return ""
        if exc_info is True:
            info = sys.exc_info()
        elif isinstance(exc_info, BaseException):
            info = (type(exc_info), exc_info, exc_info.__traceback__)
        else:
            info = exc_info
        if not info or info[0] is None:
            return ""
        try:
            return "".join(traceback.format_exception(*info)).rstrip("\n")
        except Exception:
            return ""

    def _format_level_field(self, level: str | None) -> str:
        """级别标签，如 [INFO]、[DEBUG]。"""
        if not level:
            return ""
        return f"[{level}]"

    def _format_log_line(
        self,
        *args,
        level: str | None,
        exc_info=None,
        component: str | None = None,
    ) -> str:
        """格式化日志行（不输出）"""
        timestamp = f"[{datetime.datetime.now().strftime('%Y/%m/%d %H:%M:%S.%f')[:-3]}]"
        message = self._format_message(*args)
        exception_text = self._format_exception(exc_info)
        if exception_text:
            message = f"{message}\n{exception_text}" if message else exception_text
        message = self._sanitize_message(message)
        if component is None:
            component = _infer_caller_component()
        head = timestamp
        if level:
            head += " " + self._format_level_field(level)
        if component:
            head += f" [mod:{component}]"
        run_id = get_sync_run_id()
        if run_id:
            head += f" [run:{run_id}]"
        rid = get_request_id()
        if rid:
            head += f" [req:{rid}]"
        bid = get_batch_id()
        if bid:
            head += f" [batch:{bid}]"
        return f"{head} {message}"

    def log(
        self,
        *args,
        end: str | None = None,
        silence: bool = False,
        level: str | None = None,
        exc_info=None,
        component: str | None = None,
    ) -> None:
        """统一的日志输出方法"""
        if silence:
            return

        # 控制台/文件受阈值过滤；监听器不受限制（重试等场景仍需低级别日志）
        if not self.log_level_enabled(level):
            if self._listeners:
                self._notify_listeners(
                    self._format_log_line(
                        *args,
                        level=level,
                        exc_info=exc_info,
                        component=component,
                    ),
                    level,
                )
            return

        self._lazy_init_log_file_once()

        log_line = self._format_log_line(
            *args,
            level=level,
            exc_info=exc_info,
            component=component,
        )

        # 确保有换行符
        if end is None:
            end = "\n"

        # 输出到控制台（终端异常不得影响业务/文件日志）
        try:
            print(log_line, end=end)
        except Exception:
            pass

        # 输出到日志文件（写前轮转/重开；磁盘写满等异常不得向上传播）
        with self._file_lock:
            self._ensure_log_file_for_write()
            if hasattr(self, "log_file"):
                try:
                    self.log_file.write(log_line + end)
                except Exception:
                    self._close_log_file_handle()
                    self._log_file_lazy_initialized = False

        # 通知监听器
        self._notify_listeners(log_line, level)

    def info(
        self,
        *args,
        end: str | None = None,
        silence: bool = False,
        exc_info=None,
    ) -> None:
        """INFO级别日志"""
        self.log(*args, end=end, silence=silence, level=self.INFO, exc_info=exc_info)

    def debug(
        self,
        *args,
        end: str | None = None,
        silence: bool = False,
        exc_info=None,
    ) -> None:
        """DEBUG级别日志"""
        self.log(*args, end=end, silence=silence, level=self.DEBUG, exc_info=exc_info)

    def error(
        self,
        *args,
        end: str | None = None,
        silence: bool = False,
        exc_info=None,
    ) -> None:
        """ERROR级别日志"""
        self.log(*args, end=end, silence=silence, level=self.ERROR, exc_info=exc_info)

    def warning(
        self,
        *args,
        end: str | None = None,
        silence: bool = False,
        exc_info=None,
    ) -> None:
        """WARNING级别日志"""
        self.log(*args, end=end, silence=silence, level=self.WARNING, exc_info=exc_info)

    def exception(
        self,
        *args,
        end: str | None = None,
        silence: bool = False,
        exc_info=True,
    ) -> None:
        """ERROR 级别并附带异常堆栈（默认取当前正在处理的异常）。"""
        self.log(
            *args,
            end=end,
            silence=silence,
            level=self.ERROR,
            exc_info=exc_info,
        )


# 全局日志实例
logger = Logger()


def _custom_level_for_record(record: _stdlib_logging.LogRecord) -> str:
    """标准库 LogRecord 级别 -> 自研 Logger 级别。"""
    if record.levelno >= _stdlib_logging.ERROR:
        return "ERROR"
    if record.levelno >= _stdlib_logging.WARNING:
        return "WARNING"
    if record.levelno >= _stdlib_logging.INFO:
        return "INFO"
    return "DEBUG"


class StdlibLoggingBridgeHandler(_stdlib_logging.Handler):
    """把标准库 logging 记录转发到自研 Logger（统一文件/控制台/监听器/阈值）。"""

    def __init__(self, target: Logger) -> None:
        super().__init__(level=_stdlib_logging.DEBUG)
        self._target = target

    def emit(self, record: _stdlib_logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            if record.stack_info:
                message = f"{message}\n{record.stack_info}"
            self._target.log(
                message,
                level=_custom_level_for_record(record),
                exc_info=record.exc_info,
                component=component_label_for_module(record.name),
            )
        except Exception:
            self.handleError(record)


_bridge_lock = threading.RLock()
_bridge_handler: StdlibLoggingBridgeHandler | None = None
_bridge_saved_loggers: list[
    tuple[_stdlib_logging.Logger, list[_stdlib_logging.Handler], int, bool, bool]
] = []


def install_stdlib_logging_bridge(
    target: Logger | None = None,
) -> StdlibLoggingBridgeHandler:
    """安装标准库 logging 桥接器（幂等）。

    - root logger 追加桥接 handler，保留 pytest caplog 等已有 handler；
    - `app` logger 调低到 DEBUG，由自研 Logger 统一按配置阈值过滤；
    - 接管 Uvicorn 日志器，移除其自带 handler 并关闭访问日志，避免重复输出。
    """
    global _bridge_handler, _bridge_saved_loggers
    with _bridge_lock:
        if _bridge_handler is not None:
            return _bridge_handler

        handler = StdlibLoggingBridgeHandler(target or logger)
        saved: list[
            tuple[
                _stdlib_logging.Logger, list[_stdlib_logging.Handler], int, bool, bool
            ]
        ] = []
        root = _stdlib_logging.getLogger()
        root.addHandler(handler)

        for name, level, propagate, disable in (
            ("app", _stdlib_logging.DEBUG, None, False),
            ("uvicorn", _stdlib_logging.DEBUG, True, False),
            ("uvicorn.error", _stdlib_logging.DEBUG, True, False),
            ("uvicorn.access", None, None, True),
        ):
            std_logger = _stdlib_logging.getLogger(name)
            saved.append(
                (
                    std_logger,
                    list(std_logger.handlers),
                    std_logger.level,
                    std_logger.propagate,
                    std_logger.disabled,
                )
            )
            if propagate is not None:
                for existing in list(std_logger.handlers):
                    std_logger.removeHandler(existing)
                std_logger.propagate = propagate
            if level is not None and std_logger.level != level:
                std_logger.setLevel(level)
            if disable:
                std_logger.disabled = True

        _bridge_handler = handler
        _bridge_saved_loggers = saved
        return handler


def uninstall_stdlib_logging_bridge() -> None:
    """卸载桥接器并恢复被接管的 logger 状态（测试/热重载清理用）。"""
    global _bridge_handler, _bridge_saved_loggers
    with _bridge_lock:
        if _bridge_handler is None:
            return
        _stdlib_logging.getLogger().removeHandler(_bridge_handler)
        for std_logger, handlers, level, propagate, disabled in _bridge_saved_loggers:
            std_logger.handlers[:] = handlers
            std_logger.setLevel(level)
            std_logger.propagate = propagate
            std_logger.disabled = disabled
        _bridge_handler = None
        _bridge_saved_loggers = []
