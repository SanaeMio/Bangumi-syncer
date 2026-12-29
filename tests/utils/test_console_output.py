"""控制台输出解码工具测试。"""

from __future__ import annotations

from app.utils.console_output import decode_console_bytes


class TestDecodeConsoleBytes:
    def test_none_and_other_types_return_empty(self):
        assert decode_console_bytes(None) == ""
        assert decode_console_bytes(object()) == ""  # type: ignore[arg-type]

    def test_str_passthrough(self):
        assert decode_console_bytes("DNS 服务器") == "DNS 服务器"

    def test_utf8_bytes(self):
        assert decode_console_bytes("服务器: 8.8.8.8".encode()) == "服务器: 8.8.8.8"

    def test_gbk_bytes(self):
        text = "DNS 服务器  . . . : 192.168.1.1"
        assert decode_console_bytes(text.encode("gbk")) == text

    def test_invalid_bytes_do_not_raise(self):
        result = decode_console_bytes(b"\xff\xfe\x00\x01")
        assert isinstance(result, str)

    def test_bytearray_accepted(self):
        assert decode_console_bytes(bytearray(b"Server: 8.8.8.8")) == "Server: 8.8.8.8"
