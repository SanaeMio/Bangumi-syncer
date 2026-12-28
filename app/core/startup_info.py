"""
启动信息显示模块
提供统一的跨平台启动信息显示
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from ..utils.console_output import decode_console_bytes
from .app_version import get_version, get_version_name

_stream_checked = False


def _ensure_safe_stdout() -> None:
    """兜底：让 stdout 编码不支持的字符降级为 '?'，避免 GBK 等控制台/重定向下抛 UnicodeEncodeError。

    正常输出路径会先用 ``_can_encode`` 去掉当前编码无法表示的符号，不会走到这个兜底；
    仅在首次打印时处理一次，不改动编码与正常 UTF-8 输出内容。
    """
    global _stream_checked
    if _stream_checked:
        return
    _stream_checked = True
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(errors="replace")
        except (ValueError, OSError, LookupError):
            pass


def _stdout_encoding() -> str:
    """当前 stdout 的编码名，无法获取时按 UTF-8 处理。"""
    return getattr(sys.stdout, "encoding", None) or "utf-8"


def _can_encode(text: str) -> bool:
    """当前 stdout 编码能否原样输出该文本（如 GBK 下无法输出 emoji）。"""
    try:
        text.encode(_stdout_encoding())
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def _prefix(symbol: str, text: str) -> str:
    """给文本加可选前缀符号：符号在当前 stdout 编码下可表示时原样保留，否则只留文本。"""
    return f"{symbol} {text}" if _can_encode(symbol) else text


class StartupInfo:
    """启动信息显示类"""

    # 颜色代码（ANSI转义序列）
    COLORS = {
        "reset": "\033[0m",
        "bold": "\033[1m",
        "dim": "\033[2m",
        "red": "\033[31m",
        "green": "\033[32m",
        "yellow": "\033[33m",
        "blue": "\033[34m",
        "magenta": "\033[35m",
        "cyan": "\033[36m",
        "white": "\033[37m",
        "bg_blue": "\033[44m",
        "bg_green": "\033[42m",
        "bg_yellow": "\033[43m",
        "bg_red": "\033[41m",
    }

    def __init__(self) -> None:
        self.supports_color = self._check_color_support()

    def _check_color_support(self) -> bool:
        """检查是否支持颜色输出"""
        # 检查环境变量
        if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
            return False

        # Windows 10+ 支持ANSI颜色，但需要特殊处理
        if platform.system() == "Windows":
            # Windows CMD可能不支持ANSI颜色，PowerShell支持
            try:
                # 检查是否在PowerShell中运行
                result = subprocess.run(
                    ["powershell", "-Command", "$Host.Name"],
                    capture_output=True,
                    timeout=2,
                )
                output = decode_console_bytes(result.stdout)
                if "PowerShell" in output:
                    return True
                # 检查是否在Windows Terminal中
                if "WT_SESSION" in os.environ:
                    return True
                # 检查是否在Git Bash中
                if "MSYSTEM" in os.environ:
                    return True
                # 默认CMD不支持，返回False
                return False
            except (OSError, ValueError, subprocess.SubprocessError):
                return False

        # Unix/Linux/macOS 通常支持
        return hasattr(sys.stdout, "isatty") and sys.stdout.isatty()

    def colorize(self, text: str, color: str) -> str:
        """为文本添加颜色"""
        if not self.supports_color:
            return text
        color_code = self.COLORS.get(color, "")
        return f"{color_code}{text}{self.COLORS['reset']}"

    def print_banner(
        self, title: str | None = None, version: str | None = None
    ) -> None:
        """打印应用横幅"""
        _ensure_safe_stdout()
        if title is None:
            title = get_version_name()
        if version is None:
            version = get_version()
        """打印应用横幅"""
        banner_width = 60
        title_with_version = f"{title} v{version}"

        # 顶部边框
        top_border = "╔" + "═" * (banner_width - 2) + "╗"
        print(self.colorize(top_border, "cyan"))

        # 标题行
        title_padding = (banner_width - 2 - len(title_with_version)) // 2
        title_line = "║" + " " * title_padding + title_with_version
        title_line += " " * (banner_width - 2 - len(title_line) + 1) + "║"
        print(self.colorize(title_line, "bold"))

        # 底部边框
        bottom_border = "╚" + "═" * (banner_width - 2) + "╝"
        print(self.colorize(bottom_border, "cyan"))
        print()

    def print_system_info(self, config_path: Path) -> None:
        """打印系统信息"""
        _ensure_safe_stdout()
        print(self.colorize(_prefix("🔧", "系统信息"), "bold"))
        print(self.colorize("─" * 40, "dim"))

        # Python信息
        python_info = f"Python: {sys.executable}"
        print(f"  {python_info}")

        # 版本信息
        version_info = f"版本: {platform.python_version()}"
        print(f"  {version_info}")

        # 操作系统信息
        os_info = f"系统: {platform.platform(True)}"
        print(f"  {os_info}")

        # 配置文件路径
        config_info = f"配置: {config_path}"
        print(f"  {config_info}")

        # 工作目录
        work_dir = f"目录: {os.getcwd()}"
        print(f"  {work_dir}")
        print()

    def print_startup_progress(self, step: int, total: int, message: str) -> None:
        """打印启动进度"""
        _ensure_safe_stdout()
        progress_bar_width = 30
        filled_width = int(progress_bar_width * step / total)
        bar_chars = ("█", "░")
        if not all(_can_encode(c) for c in bar_chars):
            # 当前编码画不出进度条方块时退回 ASCII，避免变成 '?'
            bar_chars = ("#", "-")
        bar = bar_chars[0] * filled_width + bar_chars[1] * (
            progress_bar_width - filled_width
        )
        percentage = int(100 * step / total)

        progress_text = f"[{bar}] {percentage:3d}% {message}"
        print(self.colorize(progress_text, "green"))

    def print_success(self, message: str) -> None:
        """打印成功信息"""
        _ensure_safe_stdout()
        print(self.colorize(_prefix("✅", message), "green"))

    def print_warning(self, message: str) -> None:
        """打印警告信息"""
        _ensure_safe_stdout()
        print(self.colorize(_prefix("⚠️", message), "yellow"))

    def print_error(self, message: str) -> None:
        """打印错误信息"""
        _ensure_safe_stdout()
        print(self.colorize(_prefix("❌", message), "red"))

    def print_info(self, message: str) -> None:
        """打印信息"""
        _ensure_safe_stdout()
        print(self.colorize(_prefix("ℹ️", message), "blue"))

    def print_separator(self) -> None:
        """打印分隔线"""
        _ensure_safe_stdout()
        print(self.colorize("─" * 50, "dim"))

    def print_startup_complete(self, host: str = "0.0.0.0", port: int = 8000) -> None:
        """打印启动完成信息"""
        _ensure_safe_stdout()
        print()
        print(self.colorize(_prefix("🎉", "启动完成!"), "bold"))
        print(self.colorize("─" * 40, "dim"))

        # 根据环境显示不同的访问地址
        if os.environ.get("DOCKER_CONTAINER") or os.path.exists("/.dockerenv"):
            # Docker环境显示localhost
            access_url = f"http://localhost:{port}"
            print(self.colorize(_prefix("🌐", f"访问地址: {access_url}"), "cyan"))
            print(
                self.colorize(_prefix("🔗", f"容器内地址: http://{host}:{port}"), "dim")
            )
        else:
            # 本地环境显示实际地址
            access_url = f"http://{host}:{port}"
            print(self.colorize(_prefix("🌐", f"访问地址: {access_url}"), "cyan"))

        print(
            self.colorize(
                _prefix(
                    "🕐",
                    f"启动时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                ),
                "dim",
            )
        )
        print()


# 全局实例
startup_info = StartupInfo()
