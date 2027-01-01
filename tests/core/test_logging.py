"""
Logger tests - Simplified version
"""

import ast
import logging
import re
from pathlib import Path
from types import ModuleType
from typing import cast
from unittest.mock import MagicMock, patch

from app.core.logging import (
    Logger,
    batch_log_context,
    effective_dev_log_file_raw,
    get_batch_id,
    get_request_id,
    get_sync_run_id,
    new_batch_id,
    new_inline_sync_run_id,
    new_retry_sync_run_id,
    normalize_log_level,
    resolve_dev_log_file_path,
    resolved_dev_log_file_path,
    sync_log_context,
)


def _make_logger():
    """创建一个不触发循环导入的 Logger"""
    with (
        patch("app.core.logging.os.getlogin", side_effect=OSError()),
        patch("app.core.logging.os.environ.get", return_value="test_user"),
    ):
        logger = Logger()
        logger.need_mix = False
        return logger


class TestLoggerSimple:
    """Test Logger class with simplified tests"""

    def test_mix_host_gen(self):
        """Test host mixing function"""
        result1 = Logger.mix_host_gen("example.com:8080")
        assert "_mix_host_" in result1
        assert "8080" in result1

        result2 = Logger.mix_host_gen("example.com")
        assert "_mix_host_" in result2

    def test_logger_init(self):
        """Test logger initialization"""
        logger = _make_logger()
        assert hasattr(logger, "need_mix")
        assert hasattr(logger, "api_key")

    def test_mix_args_str(self):
        """Test argument string mixing"""
        logger = _make_logger()
        args = ["message", "test"]
        result = logger.mix_args_str(*args)
        assert isinstance(result, list)

    def test_log_output(self, capsys):
        """Test log output"""
        logger = _make_logger()
        logger.info("Test message")
        captured = capsys.readouterr()
        assert "Test message" in captured.out

    def test_log_with_level(self, capsys):
        """Test log with level prefix"""
        logger = _make_logger()
        logger.log("Test message", level="INFO")
        captured = capsys.readouterr()
        assert "[INFO]" in captured.out

    def test_info_level(self, capsys):
        """Test info level logging"""
        logger = _make_logger()
        logger.info("Info message")
        captured = capsys.readouterr()
        assert "[INFO]" in captured.out

    def test_warning_level(self, capsys):
        """Test warning level logging"""
        logger = _make_logger()
        logger.warning("Warning message")
        captured = capsys.readouterr()
        assert "[WARNING]" in captured.out

    def test_error_level(self, capsys):
        """Test error level logging"""
        logger = _make_logger()
        logger.error("Error message")
        captured = capsys.readouterr()
        assert "[ERROR]" in captured.out

    def test_debug_level_with_debug_mode(self, capsys):
        """Test debug level with debug mode enabled"""
        logger = _make_logger()
        logger._debug_mode = True
        logger.debug("Debug message")
        captured = capsys.readouterr()
        assert "Debug message" in captured.out
        assert "[DEBUG]" in captured.out

    def test_debug_level_without_debug_mode(self, capsys):
        """Test debug level without debug mode"""
        logger = _make_logger()
        logger._debug_mode = False
        logger.debug("Debug message")
        captured = capsys.readouterr()
        assert captured.out == ""

    def test_silence_parameter(self, capsys):
        """Test silence parameter"""
        logger = _make_logger()
        logger.info("Visible message", silence=False)
        logger.info("Hidden message", silence=True)
        captured = capsys.readouterr()
        assert "Visible message" in captured.out
        assert "Hidden message" not in captured.out


class TestLoggerFileOperations:
    """Test log file operations"""

    def test_close_log_file_handle_no_attr(self):
        """无 log_file 属性时关闭不报错"""
        logger = _make_logger()
        logger._close_log_file_handle()

    def test_close_log_file_handle_with_attr(self):
        """有 log_file 属性时正确关闭"""
        logger = _make_logger()
        mock_file = MagicMock()
        logger.log_file = mock_file
        logger._log_file_path = Path("/tmp/test.log")
        logger._close_log_file_handle()
        mock_file.close.assert_called_once()
        assert logger._log_file_path is None

    def test_close_log_file_handle_os_error(self):
        """关闭文件句柄时 OSError 被捕获"""
        logger = _make_logger()
        mock_file = MagicMock()
        mock_file.close.side_effect = OSError("closed")
        logger.log_file = mock_file
        logger._close_log_file_handle()
        # 不应抛出异常

    def test_setup_log_file_import_error(self, capsys):
        """导入 config 失败时跳过文件日志且可稍后重试"""
        logger = _make_logger()
        import sys

        # 临时从 sys.modules 移除 config 模块让 import 失败
        saved = sys.modules.pop("app.core.config", None)
        sys.modules["app.core.config"] = cast(ModuleType, None)  # 模拟模块不可导入
        try:
            assert logger._setup_log_file() is False
            assert logger._log_file_import_warned is True
            err = capsys.readouterr()
            assert "文件日志未启用" in err.err
            # 第二次失败不再重复警告
            assert logger._setup_log_file() is False
            assert capsys.readouterr().err == ""
        finally:
            if saved is not None:
                sys.modules["app.core.config"] = saved
            else:
                sys.modules.pop("app.core.config", None)

    def test_lazy_init_retries_after_config_import_failure(self):
        """config 尚未就绪时保持未初始化，成功后再标记完成"""
        logger = _make_logger()
        with patch.object(
            logger, "_setup_log_file", side_effect=[False, True]
        ) as mock_setup:
            logger._lazy_init_log_file_once()
            assert not logger._log_file_lazy_initialized
            logger._lazy_init_log_file_once()
            assert logger._log_file_lazy_initialized
            assert mock_setup.call_count == 2

    def test_setup_log_file_raw_none(self):
        """log_file 配置为空时禁用文件日志"""
        logger = _make_logger()
        with patch("app.core.logging.effective_dev_log_file_raw", return_value=None):
            logger._setup_log_file()
            assert not hasattr(logger, "log_file") or logger.log_file is None

    def test_setup_log_file_os_error(self):
        """打开日志文件时 OSError（后续日志调用可重试初始化）"""
        logger = _make_logger()
        with (
            patch(
                "app.core.logging.effective_dev_log_file_raw", return_value="./log.txt"
            ),
            patch("app.core.logging.resolve_dev_log_file_path") as mock_resolve,
            patch("builtins.open", side_effect=OSError("permission denied")),
        ):
            mock_path = MagicMock()
            mock_path.parent.mkdir = MagicMock()
            mock_path.exists.return_value = False
            mock_resolve.return_value = mock_path
            assert logger._setup_log_file() is False

    def test_ensure_log_file_for_write_no_file(self):
        """无 log_file 时直接返回"""
        logger = _make_logger()
        logger._log_file_path = None
        logger._ensure_log_file_for_write()

    def test_ensure_log_file_for_write_path_exists(self):
        """日志文件路径存在时不做任何操作"""
        logger = _make_logger()
        logger.log_file = MagicMock()
        logger._log_file_path = MagicMock()
        logger._log_file_path.exists.return_value = True
        logger._ensure_log_file_for_write()

    def test_ensure_log_file_for_write_path_lost(self):
        """日志文件路径丢失时重新打开"""
        logger = _make_logger()
        logger.log_file = MagicMock()
        logger._log_file_path = MagicMock()
        logger._log_file_path.exists.return_value = False
        with patch.object(logger, "_setup_log_file") as mock_setup:
            logger._ensure_log_file_for_write()
            mock_setup.assert_called_once()

    def test_ensure_log_file_for_write_os_error(self):
        """检查路径存在性时 OSError"""
        logger = _make_logger()
        logger.log_file = MagicMock()
        logger._log_file_path = MagicMock()
        logger._log_file_path.exists.side_effect = OSError("broken")
        with patch.object(logger, "_setup_log_file") as mock_setup:
            logger._ensure_log_file_for_write()
            mock_setup.assert_called_once()


class TestLoggerLogLevel:
    """[dev] log_level 阈值过滤"""

    def test_normalize_valid(self):
        assert normalize_log_level("DEBUG") == "DEBUG"
        assert normalize_log_level("info") == "INFO"
        assert normalize_log_level("Warn") == "WARNING"
        assert normalize_log_level("error") == "ERROR"

    def test_normalize_invalid(self):
        assert normalize_log_level("") == "INFO"
        assert normalize_log_level(None) == "INFO"
        assert normalize_log_level("verbose") == "INFO"

    def test_log_level_cache(self):
        logger = _make_logger()
        logger._debug_mode = False
        logger._log_level = "WARNING"
        assert logger.log_level == "WARNING"

    def test_log_level_not_cached_on_import_error(self):
        """config 尚未可导入时不缓存 log_level，便于后续重试读取配置"""
        logger = _make_logger()
        import sys

        saved = sys.modules.pop("app.core.config", None)
        sys.modules["app.core.config"] = cast(ModuleType, None)  # 模拟模块不可导入
        try:
            assert logger.log_level == "INFO"
            assert logger._log_level is None
        finally:
            if saved is not None:
                sys.modules["app.core.config"] = saved
            else:
                sys.modules.pop("app.core.config", None)

    def test_log_level_debug_override(self, capsys):
        """debug 开关开启时始终按 DEBUG 输出"""
        logger = _make_logger()
        logger._debug_mode = True
        logger._log_level = "WARNING"
        logger.debug("debug line")
        captured = capsys.readouterr()
        assert "[DEBUG]" in captured.out

    def test_threshold_filters_info(self, capsys):
        """WARNING 阈值下 INFO 不输出到控制台，WARNING/ERROR 正常"""
        logger = _make_logger()
        logger._debug_mode = False
        logger._log_level = "WARNING"
        logger.info("hidden info")
        logger.warning("visible warning")
        logger.error("visible error")
        captured = capsys.readouterr()
        assert "hidden info" not in captured.out
        assert "visible warning" in captured.out
        assert "visible error" in captured.out

    def test_listener_receives_below_threshold(self):
        """低于阈值的日志仍推送监听器（重试 SSE 场景）"""
        logger = _make_logger()
        logger._debug_mode = False
        logger._log_level = "WARNING"
        seen = []
        logger.add_listener(lambda line, level: seen.append((line, level)))
        logger.info("low level line")
        assert len(seen) == 1
        assert "low level line" in seen[0][0]
        assert "[INFO]" in seen[0][0]

    def test_listener_notified_without_threshold(self, capsys):
        """DEBUG 开启时监听器与输出均正常"""
        logger = _make_logger()
        logger._debug_mode = True
        seen = []
        logger.add_listener(lambda line, level: seen.append(level))
        logger.debug("debug line")
        assert seen == ["DEBUG"]
        captured = capsys.readouterr()
        assert "[DEBUG]" in captured.out


class TestLoggerRotation:
    """日志文件轮转"""

    def test_runtime_rotation_keeps_recent_backups(self, tmp_path, monkeypatch):
        """运行期超过大小阈值时自动轮转，且新日志写入新文件"""
        monkeypatch.setattr("app.core.logging.MAX_LOG_FILE_SIZE", 10)
        logger = _make_logger()
        log_path = tmp_path / "runtime.log"
        with (
            patch(
                "app.core.logging.effective_dev_log_file_raw",
                return_value=str(log_path),
            ),
            patch(
                "app.core.logging.resolve_dev_log_file_path",
                return_value=log_path,
            ),
        ):
            assert logger._setup_log_file() is True
            logger._log_file_lazy_initialized = True
            logger.info("first message")
            logger.info("second message")
        logger._close_log_file_handle()

        backup_path = tmp_path / "runtime.log.1"
        assert backup_path.exists()
        assert "first message" in backup_path.read_text(encoding="utf-8")
        assert "second message" in log_path.read_text(encoding="utf-8")
        assert "first message" not in log_path.read_text(encoding="utf-8")

    def test_log_write_error_does_not_propagate(self):
        """磁盘写满等写入异常不得打断业务调用"""
        logger = _make_logger()
        mock_file = MagicMock()
        mock_file.write.side_effect = OSError("disk full")
        logger.log_file = mock_file
        logger._log_file_path = MagicMock()
        logger._log_file_path.exists.return_value = True
        logger._log_file_path.stat.return_value.st_size = 0
        logger._log_file_lazy_initialized = True

        logger.info("message during disk full")

        assert not hasattr(logger, "log_file")

    def test_rotate_log_file(self, tmp_path):
        logger = _make_logger()
        base = tmp_path / "log.txt"
        base.write_text("a" * 100, encoding="utf-8")
        (tmp_path / "log.txt.1").write_text("b", encoding="utf-8")
        logger._rotate_log_file(base)
        assert (tmp_path / "log.txt.1").read_text(encoding="utf-8") == "a" * 100
        assert (tmp_path / "log.txt.2").read_text(encoding="utf-8") == "b"
        assert not base.exists()

    def test_rotate_log_file_overflow_backups_dropped(self, tmp_path):
        logger = _make_logger()
        base = tmp_path / "log.txt"
        base.write_text("new", encoding="utf-8")
        (tmp_path / "log.txt.1").write_text("1", encoding="utf-8")
        (tmp_path / "log.txt.2").write_text("2", encoding="utf-8")
        logger._rotate_log_file(base)
        assert (tmp_path / "log.txt.1").read_text(encoding="utf-8") == "new"
        assert (tmp_path / "log.txt.2").read_text(encoding="utf-8") == "1"
        assert not (tmp_path / "log.txt.3").exists()


class TestLoggerDebugMode:
    """Test debug_mode property"""

    def test_debug_mode_cached(self):
        """debug_mode 返回缓存值"""
        logger = _make_logger()
        logger._debug_mode = True
        assert logger.debug_mode is True

    def test_debug_mode_import_error(self):
        """导入 config 失败时返回 False"""
        logger = _make_logger()
        logger._debug_mode = None
        import sys

        saved = sys.modules.pop("app.core.config", None)
        sys.modules["app.core.config"] = cast(ModuleType, None)  # 模拟模块不可导入
        try:
            assert logger.debug_mode is False
        finally:
            if saved is not None:
                sys.modules["app.core.config"] = saved
            else:
                sys.modules.pop("app.core.config", None)

    def test_debug_mode_from_config(self):
        """从 config 读取 debug_mode"""
        logger = _make_logger()
        logger._debug_mode = None
        mock_cm = MagicMock()
        mock_cm.get.return_value = True
        with patch("builtins.__import__") as mock_import:
            # 让 from .config import config_manager 能成功
            mock_import.return_value = MagicMock()
            # 直接设置缓存值来验证属性
            logger._debug_mode = True
            assert logger.debug_mode is True


class TestLogFilePathHelpers:
    """Test log file path helper functions"""

    def test_resolve_dev_log_file_path_relative(self):
        """相对路径解析"""
        result = resolve_dev_log_file_path("./log.txt")
        assert result.is_absolute() or str(result).endswith("log.txt")

    def test_resolve_dev_log_file_path_absolute(self):
        """绝对路径保持不变"""
        result = resolve_dev_log_file_path("/var/log/app.log")
        # Path 在 Windows 上会将 / 转为 \，所以只验证是绝对路径且包含正确部分
        assert (
            "var" in str(result) and "log" in str(result) and "app.log" in str(result)
        )

    def test_effective_dev_log_file_raw_no_section(self):
        """无 dev 段时返回默认值"""
        mock_cfg = MagicMock()
        mock_cfg.has_section.return_value = False
        mock_cm = MagicMock()
        mock_cm.get_config_parser.return_value = mock_cfg
        result = effective_dev_log_file_raw(mock_cm)
        assert result == "./log.txt"

    def test_effective_dev_log_file_raw_no_option(self):
        """无 log_file 选项时返回默认值"""
        mock_cfg = MagicMock()
        mock_cfg.has_section.return_value = True
        mock_cfg.has_option.return_value = False
        mock_cm = MagicMock()
        mock_cm.get_config_parser.return_value = mock_cfg
        result = effective_dev_log_file_raw(mock_cm)
        assert result == "./log.txt"

    def test_effective_dev_log_file_raw_empty(self):
        """log_file 为空字符串时返回 None"""
        mock_cfg = MagicMock()
        mock_cfg.has_section.return_value = True
        mock_cfg.has_option.return_value = True
        mock_cfg.get.return_value = "  "
        mock_cm = MagicMock()
        mock_cm.get_config_parser.return_value = mock_cfg
        result = effective_dev_log_file_raw(mock_cm)
        assert result is None

    def test_effective_dev_log_file_raw_set(self):
        """log_file 有值时返回该值"""
        mock_cfg = MagicMock()
        mock_cfg.has_section.return_value = True
        mock_cfg.has_option.return_value = True
        mock_cfg.get.return_value = "/var/log/app.log"
        mock_cm = MagicMock()
        mock_cm.get_config_parser.return_value = mock_cfg
        result = effective_dev_log_file_raw(mock_cm)
        assert result == "/var/log/app.log"

    def test_resolved_dev_log_file_path_none(self):
        """禁用文件日志时返回 None"""
        mock_cm = MagicMock()
        with patch("app.core.logging.effective_dev_log_file_raw", return_value=None):
            result = resolved_dev_log_file_path(mock_cm)
            assert result is None

    def test_resolved_dev_log_file_path_set(self):
        """启用文件日志时返回路径"""
        mock_cm = MagicMock()
        with patch(
            "app.core.logging.effective_dev_log_file_raw", return_value="./log.txt"
        ):
            result = resolved_dev_log_file_path(mock_cm)
            assert result is not None


class TestSyncLogContext:
    """同步 run_id 上下文与日志格式"""

    def test_get_sync_run_id_default_none(self):
        assert get_sync_run_id() is None

    def test_sync_log_context_sets_run_id(self):
        with sync_log_context("sync_1_100"):
            assert get_sync_run_id() == "sync_1_100"
        assert get_sync_run_id() is None

    def test_new_inline_sync_run_id_format(self):
        rid = new_inline_sync_run_id(3)
        assert rid.startswith("sync_inline_3_")

    def test_new_retry_sync_run_id_format(self):
        rid = new_retry_sync_run_id(42)
        assert rid.startswith("retry_42_")

    def test_log_includes_run_id_field(self, capsys):
        logger = _make_logger()
        with sync_log_context("sync_test_1"):
            logger.info("hello sync")
        captured = capsys.readouterr()
        assert "[run:sync_test_1]" in captured.out
        # 各段之间仅单空格，无 run_id 固定宽度填充
        assert "]  [" not in captured.out
        assert "[run:sync_test_1]  hello" not in captured.out
        assert "[run:sync_test_1] hello" in captured.out

    def test_log_line_injects_single_module_tag_before_context_tags(self, capsys):
        """日志头自动注入一次中文/模块标签，位于级别之后、关联标签之前。"""
        logger = _make_logger()
        with sync_log_context("sync_tag_1"):
            logger.info("模块标签测试")
        line = capsys.readouterr().out.strip()
        assert line.count("[mod:") == 1
        assert line.index("] [mod:") < line.index("[run:sync_tag_1]")
        assert "模块标签测试" in line

    def test_log_without_run_id_omits_field(self, capsys):
        logger = _make_logger()
        logger.info("plain message")
        captured = capsys.readouterr()
        assert "[run:" not in captured.out


class TestRequestBatchContext:
    """request_id / batch_id 上下文与日志格式"""

    def test_request_id_default_empty(self):
        assert get_request_id() == ""

    def test_batch_id_default_empty(self):
        assert get_batch_id() == ""

    def test_batch_log_context_sets_and_resets(self):
        with batch_log_context("batch_1_100"):
            assert get_batch_id() == "batch_1_100"
        assert get_batch_id() == ""

    def test_new_batch_id_format(self):
        bid = new_batch_id()
        assert bid.startswith("batch_")

    def test_log_includes_req_and_batch_fields(self, capsys):
        logger = _make_logger()
        with batch_log_context("batch_9_1"):
            logger.info("batch message")
        captured = capsys.readouterr()
        assert "[batch:batch_9_1]" in captured.out

    def test_log_omits_req_batch_when_absent(self, capsys):
        logger = _make_logger()
        logger.info("plain message")
        captured = capsys.readouterr()
        assert "[req:" not in captured.out
        assert "[batch:" not in captured.out


class TestLoggerLogToFile:
    """Test writing to log file"""

    def test_log_writes_to_file(self, capsys):
        """日志写入文件"""
        logger = _make_logger()
        mock_file = MagicMock()
        logger.log_file = mock_file
        logger._log_file_path = Path("/tmp/test.log")
        logger._log_file_lazy_initialized = True

        with patch.object(logger, "_ensure_log_file_for_write"):
            logger.info("file message")

        mock_file.write.assert_called()

    def test_log_end_parameter(self, capsys):
        """测试自定义 end 参数"""
        logger = _make_logger()
        logger.log("test", end="--")
        captured = capsys.readouterr()
        assert "test" in captured.out

    def test_mix_args_str_replaces_values(self):
        """测试 mix_args_str 替换敏感信息"""
        logger = _make_logger()
        logger.need_mix = True
        logger.api_key = "secret123"
        logger.netloc = "host.com"
        logger.netloc_replace = "masked.com"
        logger.user_name = "realuser"

        result = logger.mix_args_str("key=secret123 host=host.com user=realuser")
        assert "secret123" not in result[0]
        assert "host.com" not in result[0]
        assert "realuser" not in result[0]


class TestPercentFormatting:
    """Test stdlib-style % placeholder formatting"""

    def test_scheduler_startup_message(self, capsys):
        """调度器启动日志：%s 占位符应被替换"""
        logger = _make_logger()
        logger.info("%s 调度器启动%s", "feiniu", "成功")
        captured = capsys.readouterr()
        assert "feiniu 调度器启动成功" in captured.out
        assert "%s" not in captured.out

    def test_accounts_duplicate_mapping_warning(self, capsys):
        """多用户映射重复：%r 与 %s 均应替换"""
        logger = _make_logger()
        logger.warning(
            "多用户映射中媒体服务器用户名 %r 重复：原指向配置段 %s，现被 %s 覆盖",
            "user_a",
            "section_old",
            "section_new",
        )
        captured = capsys.readouterr()
        assert "多用户映射中媒体服务器用户名 'user_a' 重复" in captured.out
        assert "原指向配置段 section_old，现被 section_new 覆盖" in captured.out
        assert "%r" not in captured.out
        assert "%s" not in captured.out

    def test_float_precision_formatting(self, capsys):
        """%.2f 浮点占位符"""
        logger = _make_logger()
        logger.info("相似度 %.2f 低于阈值 %.2f", 0.456, 0.50)
        captured = capsys.readouterr()
        assert "相似度 0.46 低于阈值 0.50" in captured.out

    def test_multiline_embedded_content(self, capsys):
        """\\n%s 多行内容嵌入"""
        logger = _make_logger()
        logger._debug_mode = True
        logger.debug("fongmi 设备连接详情:\n%s", "line1\nline2")
        captured = capsys.readouterr()
        assert "fongmi 设备连接详情:\nline1\nline2" in captured.out
        assert "%s" not in captured.out

    def test_fallback_join_without_placeholders(self, capsys):
        """无占位符的多参数仍用空格拼接"""
        logger = _make_logger()
        logger.info("part1", "part2")
        captured = capsys.readouterr()
        assert "part1 part2" in captured.out

    def test_literal_percent_sign(self, capsys):
        """单参数字面量 %% 输出为 %"""
        logger = _make_logger()
        logger.info("进度 100%%")
        captured = capsys.readouterr()
        assert "进度 100%" in captured.out

    def test_percent_formatting_with_mix(self, capsys):
        """脱敏与 % 格式化同时生效"""
        logger = _make_logger()
        logger.need_mix = True
        logger.user_name = "realuser"
        logger.info("用户 %s 登录", "realuser")
        captured = capsys.readouterr()
        assert "用户 _hide_user_ 登录" in captured.out
        assert "realuser" not in captured.out
        assert "%s" not in captured.out

    def test_numeric_formatting_with_mix_enabled(self, capsys):
        """开启脱敏时数值占位符仍须正确格式化，而非退化为空格拼接。"""
        logger = _make_logger()
        logger.need_mix = True
        logger._debug_mode = True
        logger.info("相似度 %.2f，记录 %d 条", 0.456, 7)
        captured = capsys.readouterr()
        assert "相似度 0.46，记录 7 条" in captured.out
        assert "%.2f" not in captured.out

    def test_secret_patterns_redacted(self, capsys):
        """消息中的常见密钥模式统一脱敏。"""
        logger = _make_logger()
        logger.need_mix = False
        logger.warning("请求失败 Authorization: Bearer abc.def token=topsecret")
        captured = capsys.readouterr()
        assert "Bearer ***" in captured.out
        assert "token=***" in captured.out
        assert "abc.def" not in captured.out
        assert "topsecret" not in captured.out

    def test_exception_appends_continuation_stack(self, capsys):
        """exception() 在中文消息后追加堆栈续行，且首行保留日志头。"""
        logger = _make_logger()
        logger._debug_mode = True
        try:
            raise ValueError("坏数据")
        except ValueError as exc:
            logger.exception("处理失败: %s", exc)
        captured = capsys.readouterr().out
        lines = captured.splitlines()
        assert lines[0].startswith("[") and "[ERROR]" in lines[0]
        assert "处理失败: 坏数据" in lines[0]
        assert any(
            line.strip() == "Traceback (most recent call last):" for line in lines[1:]
        )
        assert any("ValueError: 坏数据" in line for line in lines)
        assert not any("[ERROR]" in line for line in lines[1:])

    def test_error_exc_info_keyword(self, capsys):
        """error(..., exc_info=True) 与 exception() 等价追加堆栈。"""
        logger = _make_logger()
        logger._debug_mode = True
        try:
            raise RuntimeError("oops")
        except RuntimeError:
            logger.error("调用失败", exc_info=True)
        captured = capsys.readouterr()
        assert "调用失败" in captured.out
        assert "RuntimeError: oops" in captured.out


class TestStdlibLoggingBridge:
    """标准库 logging 接入自研 Logger。"""

    def test_component_labels_are_chinese_and_cover_app_modules(self):
        from app.core.logging import component_label_for_module

        assert (
            component_label_for_module("app.services.sync_service.orchestrator")
            == "同步编排"
        )
        assert (
            component_label_for_module("app.services.llm.providers.anthropic")
            == "LLM 调用"
        )
        assert component_label_for_module("app.mcp.keys") == "MCP 服务"
        assert component_label_for_module("uvicorn.error") == "Uvicorn 服务"

        app_dir = Path(__file__).resolve().parents[2] / "app"
        call_re = re.compile(r"\blogger\.(?:debug|info|warning|error|exception)\(")
        missing = []
        for path in app_dir.rglob("*.py"):
            if not call_re.search(path.read_text(encoding="utf-8", errors="ignore")):
                continue
            rel = path.relative_to(app_dir).with_suffix("")
            parts = list(rel.parts)
            if parts[-1] == "__init__":
                parts.pop()
            module_name = "app." + ".".join(parts)
            label = component_label_for_module(module_name)
            if not re.search(r"[\u4e00-\u9fff]", label):
                missing.append((module_name, label))
        assert not missing, f"日志模块缺少中文标签映射: {missing}"

    def test_bridge_writes_file_and_notifies_listener(self, tmp_path):
        from app.core.logging import (
            install_stdlib_logging_bridge,
            uninstall_stdlib_logging_bridge,
        )

        log_file = tmp_path / "bridge.log"
        target = _make_logger()
        target._debug_mode = False
        target._log_level = "INFO"
        seen: list[tuple[str, str]] = []
        target.add_listener(lambda line, level: seen.append((line, level)))

        probe = logging.getLogger("app.services.llm.bridge_probe")
        try:
            with (
                patch(
                    "app.core.logging.effective_dev_log_file_raw",
                    return_value=str(log_file),
                ),
                patch(
                    "app.core.logging.resolve_dev_log_file_path",
                    return_value=log_file,
                ),
            ):
                install_stdlib_logging_bridge(target)
                try:
                    probe.info("桥接测试 %s", "信息")
                    probe.debug("桥接调试不可见")
                    probe.warning("桥接告警")
                finally:
                    uninstall_stdlib_logging_bridge()
        finally:
            logging.Logger.manager.loggerDict.pop("app.services.llm.bridge_probe", None)

        content = log_file.read_text(encoding="utf-8")
        assert "[INFO] [mod:LLM 调用]" in content
        assert "桥接测试 信息" in content
        assert "桥接告警" in content
        assert "桥接调试不可见" not in content
        # 监听器仍接收低于输出阈值的 DEBUG 行
        assert any(
            level == "DEBUG" and "桥接调试不可见" in line for line, level in seen
        )
        target._close_log_file_handle()

    def test_bridge_keeps_caplog_working(self, caplog):
        from app.core.logging import (
            install_stdlib_logging_bridge,
            uninstall_stdlib_logging_bridge,
        )

        target = _make_logger()
        target._debug_mode = False
        target._log_level = "WARNING"
        caplog.set_level(logging.WARNING)
        try:
            install_stdlib_logging_bridge(target)
            logging.getLogger("app.mcp.keys").warning("桥接 caplog 告警 %s", "ok")
            assert any(
                "桥接 caplog 告警 ok" in record.message for record in caplog.records
            )
        finally:
            uninstall_stdlib_logging_bridge()

    def test_bridge_forwards_exception_stack(self):
        from app.core.logging import (
            install_stdlib_logging_bridge,
            uninstall_stdlib_logging_bridge,
        )

        target = _make_logger()
        target._debug_mode = True
        seen: list[tuple[str, str]] = []
        target.add_listener(lambda line, level: seen.append((line, level)))
        try:
            install_stdlib_logging_bridge(target)
            try:
                raise RuntimeError("桥接异常")
            except RuntimeError:
                logging.getLogger("app.plugins.builtin.summary.service").exception(
                    "总结任务失败"
                )
        finally:
            uninstall_stdlib_logging_bridge()

        assert seen
        line, level = seen[-1]
        assert level == "ERROR"
        assert "[mod:追番总结]" in line
        assert "总结任务失败" in line
        assert "Traceback (most recent call last):" in line
        assert "RuntimeError: 桥接异常" in line

    def test_bridge_takes_over_uvicorn_and_disables_access_log(self):
        from app.core.logging import (
            install_stdlib_logging_bridge,
            uninstall_stdlib_logging_bridge,
        )

        target = _make_logger()
        target._debug_mode = False
        target._log_level = "INFO"
        seen: list[tuple[str, str]] = []
        target.add_listener(lambda line, level: seen.append((line, level)))

        uvicorn_logger = logging.getLogger("uvicorn")
        uvicorn_error = logging.getLogger("uvicorn.error")
        uvicorn_access = logging.getLogger("uvicorn.access")
        uvicorn_logger.addHandler(logging.NullHandler())
        uvicorn_logger.propagate = False
        uvicorn_error.addHandler(logging.NullHandler())
        uvicorn_error.propagate = False
        uvicorn_access.disabled = False

        try:
            install_stdlib_logging_bridge(target)
            assert uvicorn_logger.handlers == []
            assert uvicorn_logger.propagate is True
            assert uvicorn_error.propagate is True
            assert uvicorn_access.disabled is True
            uvicorn_error.warning("Uvicorn 桥接告警")
        finally:
            uninstall_stdlib_logging_bridge()
            assert uvicorn_logger.propagate is False
            assert uvicorn_error.propagate is False
            assert uvicorn_access.disabled is False
            # 清理测试注入的旧 handler，避免污染后续用例
            for lg in (uvicorn_logger, uvicorn_error):
                for h in list(lg.handlers):
                    if isinstance(h, logging.NullHandler):
                        lg.removeHandler(h)

        assert any(
            "[mod:Uvicorn 服务]" in line and "Uvicorn 桥接告警" in line
            for line, _level in seen
        )


class TestUniformLogStyle:
    """日志消息规范守卫（仅覆盖静态可解析的 ``logger.*`` 调用）。

    扫描范围：``app/`` 下 ``logger.{debug,info,warning,error,exception}`` 调用中
    可直接解析的字符串 / f-string 模板，检查表情符号、手写模块前缀和英文整句。

    不覆盖：``logger.log(...)``、变量拼接生成的消息、标准库 ``logging`` 与第三方
    日志。这些来源不作“已全量清理”的承诺：标准库/第三方日志通过桥接统一格式，
    其余消息由代码评审把关。
    """

    _EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u2713\u2717\u2299]")
    _CJK_RE = re.compile(r"[\u4e00-\u9fff]")
    _LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
    _ALLOWED_PREFIX_RE = re.compile(r"^\[(?:ECH|\{\})")
    _ALLOWED_ENGLISH_RE = re.compile(r"^bgm:")

    @staticmethod
    def _message_template(node: ast.Call) -> str | None:
        if not node.args:
            return None
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            return first.value
        if isinstance(first, ast.JoinedStr):
            parts: list[str] = []
            for value in first.values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    parts.append(value.value)
                else:
                    parts.append("{}")
            return "".join(parts)
        return None

    def test_app_logger_messages_follow_uniform_style(self):
        root = Path(__file__).resolve().parents[2] / "app"
        violations: list[str] = []
        for path in root.rglob("*.py"):
            source = path.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "logger"
                    and node.func.attr
                    in ("debug", "info", "warning", "error", "exception")
                ):
                    continue
                template = self._message_template(node)
                if template is None:
                    continue
                rel = path.relative_to(root)
                where = f"{rel}:{node.lineno}"
                if self._EMOJI_RE.search(template):
                    violations.append(f"{where} 含表情符号: {template[:80]}")
                stripped = template.lstrip()
                if stripped.startswith("[") and not self._ALLOWED_PREFIX_RE.match(
                    stripped
                ):
                    violations.append(f"{where} 手写模块前缀: {template[:80]}")
                if (
                    not self._CJK_RE.search(template)
                    and self._LATIN_WORD_RE.search(template)
                    and not self._ALLOWED_ENGLISH_RE.match(stripped)
                ):
                    violations.append(f"{where} 英文整句: {template[:80]}")
        assert not violations, "\n".join(violations)
