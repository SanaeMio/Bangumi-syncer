"""子进程控制台输出解码。

Windows 控制台工具（ipconfig / nslookup / ping 等）按系统 OEM 代码页输出，中文
系统为 GBK；而 Python 处于 UTF-8 模式（如 ``PYTHONUTF8=1``）时，``subprocess.run``
的 ``text=True`` 默认按 UTF-8 解码，解码失败发生在内部读取线程，调用方收不到异常、
只能得到 ``None`` 的 stdout。统一以字节读取，再经本模块按候选编码顺序解码。
"""

from __future__ import annotations

import locale


def decode_console_bytes(raw: bytes | bytearray | str | None) -> str:
    """将子进程输出解码为文本。

    输入为 ``str`` 时原样返回；为 ``None`` 或其它类型时返回空串。
    字节依次尝试 UTF-8、GBK、系统首选编码，全部失败时以系统首选编码加
    ``errors="replace"`` 兜底，保证不因编码差异抛异常。
    """
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    if not isinstance(raw, (bytes, bytearray)):
        return ""
    data = bytes(raw)

    candidates = ["utf-8", "gbk"]
    preferred = locale.getpreferredencoding(False)
    if preferred:
        candidates.append(preferred)

    seen: set[str] = set()
    for encoding in candidates:
        key = encoding.lower().replace("_", "-")
        if key in seen:
            continue
        seen.add(key)
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue

    return data.decode(preferred or "utf-8", errors="replace")
