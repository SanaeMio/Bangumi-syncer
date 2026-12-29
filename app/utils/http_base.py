"""HTTP 客户端基类：统一日志/重试/异常处理

通过封装 httpx.Client / httpx.AsyncClient，在请求前后注入日志钩子，
支持链式配置自定义成功/失败消息，不改变原有 httpx API 行为。

日志策略：
  INFO  — 失败摘要（METHOD url → error）
  DEBUG — 成功摘要（METHOD url → status elapsed）+ 请求/响应详情

使用示例::

    from app.utils.http_base import SyncHttpClient

    client = (
        SyncHttpClient(label="Webhook", timeout=10.0)
        .prefix("🔔")
        .success_tpl("推送成功")
        .failure_tpl("推送失败")
    )
    with client:
        resp = client.post(url, json=payload)
"""

from __future__ import annotations

import asyncio
import json as _json
import time
from collections.abc import Callable
from typing import Any, TypeVar
from urllib.parse import parse_qsl, urlparse, urlunparse

import httpx

from ..core.logging import logger
from .http_client import create_async_client, create_sync_client
from .retry import RETRY_EXCEPTIONS, RETRY_STATUS_CODES, compute_backoff_delay

# ===== 敏感信息脱敏 =====
# 键名（头 / JSON / 表单字段）包含以下子串即视为敏感，DEBUG 详情日志中值置 ***。
# 避免 email_login / token 刷新等请求把 OTP、cookie、access/refresh token
# 写进日志（log.txt）。
_SENSITIVE_KEY_PARTS = (
    "token",
    "secret",
    "password",
    "passwd",
    "otp",
    "verifier",
    "cookie",
    "authorization",
    "api_key",
    "apikey",
)
# 精确匹配的敏感键（避免 "code" 子串误伤 status_code / country_code 等）
_SENSITIVE_EXACT_KEYS = {"code", "state", "id_token"}


def _is_sensitive_key(name: str) -> bool:
    """判断键名是否敏感（头 / JSON 键 / 表单字段名）。"""
    low = str(name).lower()
    return low in _SENSITIVE_EXACT_KEYS or any(
        part in low for part in _SENSITIVE_KEY_PARTS
    )


_HttpClientT = TypeVar("_HttpClientT", bound="HttpClientBase")


class HttpClientBase:
    """日志与重试的公共逻辑（不直接实例化）。

    子类需实现 ``_create_client()`` 返回底层 httpx 客户端，
    并在 ``request()`` 中调用 ``_log_request`` / ``_log_success`` / ``_log_failure``。
    """

    def __init__(
        self,
        *,
        label: str = "HTTP",
        max_retries: int = 0,
        backoff_base: int = 2,
        backoff_cap: float | None = None,
        **client_kwargs: Any,
    ) -> None:
        self._label = label
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._backoff_cap = backoff_cap
        self._client_kwargs = client_kwargs
        # 该 client 是否实际注入了 ECH 上下文（ech 启用且 ECH 上下文构建成功）
        self._ech_active = False
        ech_arg = client_kwargs.get("ech")
        if ech_arg:
            from .http_client import _ech_enabled

            if _ech_enabled(ech_arg):
                from .ech import get_ech_ssl_context

                self._ech_active = get_ech_ssl_context() is not None
        # 日志钩子默认值
        self._prefix: str = ""
        self._success_msg: Callable[[httpx.Response, str], str] | None = None
        self._failure_msg: Callable[[Exception, str], str] | None = None
        self._success_tpl: str = "请求成功"
        self._failure_tpl: str = "请求失败"
        self._silent_failure: bool = False
        # 静默请求/成功日志（用于批量探测/扫描场景，避免 N 个 IP 各打一行请求日志造成噪声）
        # 由调用方统一记录汇总日志
        self._silent_request: bool = False

    # ===== 链式配置方法 =====

    def prefix(self: _HttpClientT, text: str) -> _HttpClientT:
        """日志前缀（emoji 或短标签）"""
        self._prefix = f"{text} " if text else ""
        return self

    def success_tpl(self: _HttpClientT, tpl: str) -> _HttpClientT:
        """成功日志模板，支持纯文本或带变量: {url} {status_code} {elapsed}"""
        self._success_tpl = tpl
        return self

    def failure_tpl(self: _HttpClientT, tpl: str) -> _HttpClientT:
        """失败日志模板，支持纯文本或带变量: {url} {error} {error_type}"""
        self._failure_tpl = tpl
        return self

    def on_success(
        self: _HttpClientT, fn: Callable[[httpx.Response, str], str]
    ) -> _HttpClientT:
        """回调模式：fn(response, url) -> str，完全控制成功日志内容"""
        self._success_msg = fn
        return self

    def on_failure(
        self: _HttpClientT, fn: Callable[[Exception, str], str]
    ) -> _HttpClientT:
        """回调模式：fn(error, url) -> str，完全控制失败日志内容"""
        self._failure_msg = fn
        return self

    def silent_failure(self: _HttpClientT, enabled: bool = True) -> _HttpClientT:
        """静默失败日志（用于批量探测/扫描场景，由调用方统一记录汇总日志）"""
        self._silent_failure = enabled
        return self

    def silent_request(self: _HttpClientT, enabled: bool = True) -> _HttpClientT:
        """静默请求/成功日志（用于批量探测/扫描场景，避免 N 个 IP 各打一行请求日志）"""
        self._silent_request = enabled
        return self

    # ===== 日志格式化 =====

    def _format_success(self, response: httpx.Response, url: str) -> str:
        if self._success_msg:
            return self._success_msg(response, url)
        try:
            return self._success_tpl.format(
                url=url,
                status_code=response.status_code,
                elapsed=f"{response.elapsed.total_seconds():.2f}s",
            )
        except KeyError:
            return self._success_tpl

    def _format_failure(self, error: Exception, url: str) -> str:
        if self._failure_msg:
            return self._failure_msg(error, url)
        try:
            return self._failure_tpl.format(
                url=url,
                error=error,
                error_type=type(error).__name__,
            )
        except KeyError:
            return self._failure_tpl

    # ===== 日志输出（分层） =====

    def _ech_tag(self, url: str) -> str:
        """请求命中 ECH 目标域名时返回 "[ECH] " 前缀，否则空串。"""
        if not self._ech_active:
            return ""
        from .ech import is_ech_host

        host = urlparse(url).hostname or ""
        return "[ECH] " if is_ech_host(host) else ""

    # ===== 敏感信息脱敏（DEBUG 详情日志不得泄漏 token/验证码/会话） =====

    def _redact_url_query(self, value: Any) -> Any:
        """对 URL 字符串中的敏感 query 参数（code/state 等）脱敏。

        授权回调的 code/state 出现在 302 Location 头与 JSON url 字段里，
        仅按键名脱敏覆盖不到，必须对 URL query 逐项处理。
        """
        if not isinstance(value, str) or "?" not in value:
            return value
        try:
            parts = urlparse(value)
            if not parts.query:
                return value
            pairs = parse_qsl(parts.query, keep_blank_values=True)
            query = "&".join(
                f"{k}=***" if _is_sensitive_key(k) else f"{k}={v}" for k, v in pairs
            )
            return urlunparse(
                (
                    parts.scheme,
                    parts.netloc,
                    parts.path,
                    parts.params,
                    query,
                    parts.fragment,
                )
            )
        except ValueError:
            return value

    def _redact_headers(self, headers: Any) -> dict:
        """请求/响应头脱敏：Authorization / Cookie / Set-Cookie 等敏感头值置 ***；
        URL 型头值（如 Location）中的 code/state 参数脱敏。"""
        return {
            k: ("***" if _is_sensitive_key(k) else self._redact_url_query(v))
            for k, v in dict(headers).items()
        }

    def _redact_body(self, body: Any) -> Any:
        """请求体脱敏：dict 按敏感键置 *** 并对 URL 型字符串值脱敏；
        表单串按 k=v 解析后逐项脱敏。"""
        if isinstance(body, dict):
            return {
                k: ("***" if _is_sensitive_key(k) else self._redact_url_query(v))
                for k, v in body.items()
            }
        if isinstance(body, str):
            pairs = []
            for pair in body.split("&"):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    pairs.append(f"{k}=***" if _is_sensitive_key(k) else pair)
                else:
                    pairs.append(pair)
            return "&".join(pairs)
        return body

    def _redact_response_body(self, text: str) -> str:
        """响应体脱敏：JSON 对象的敏感键（如 /oauth/token 的 access/refresh）置 ***，
        URL 型字符串值（如授权回跳 url）中的 code/state 参数脱敏。"""
        if not text:
            return "<空>"
        try:
            data = _json.loads(text)
        except (ValueError, TypeError):
            return text[:500]
        if isinstance(data, dict):
            try:
                return _json.dumps(
                    self._redact_body(data), ensure_ascii=False, default=str
                )[:500]
            except (TypeError, ValueError):
                return text[:500]
        return text[:500]

    def _log_request(self, method: str, url: str, **kwargs: Any) -> None:
        """DEBUG: 请求详情（method, url, headers, params, body，敏感字段脱敏）"""
        if self._silent_request:
            return
        parts: list[str] = [
            f"{self._ech_tag(url)}[{self._label}] 请求 → {method.upper()} {url}"
        ]

        headers = kwargs.get("headers")
        if headers:
            parts.append(f"  Headers: {self._redact_headers(headers)}")

        params = kwargs.get("params")
        if params:
            parts.append(f"  Params: {self._redact_body(params)}")

        json_body = kwargs.get("json")
        if json_body is not None:
            try:
                parts.append(
                    f"  Body(JSON): "
                    f"{_json.dumps(self._redact_body(json_body), ensure_ascii=False, default=str)[:500]}"
                )
            except (TypeError, ValueError):
                parts.append("  Body(JSON): <无法序列化>")

        data_body = kwargs.get("data")
        if data_body is not None:
            parts.append(f"  Body(Form): {self._redact_body(data_body)}")

        logger.debug("\n".join(parts))

    def _log_success(self, response: httpx.Response, method: str, url: str) -> None:
        """DEBUG: 成功摘要（prefix + 技术信息）+ 响应详情（敏感字段脱敏）"""
        if self._silent_request:
            return
        elapsed = response.elapsed.total_seconds()
        logger.debug(
            f"{self._ech_tag(url)}{self._prefix}[{self._label}] {method.upper()} {url} "
            f"→ {response.status_code} ({elapsed:.2f}s)"
        )

        # DEBUG: 响应详情
        parts: list[str] = [
            f"{self._ech_tag(url)}[{self._label}] 响应 ← {response.status_code} ({elapsed:.2f}s)"
        ]
        parts.append(f"  Headers: {self._redact_headers(response.headers)}")
        parts.append(f"  Body: {self._redact_response_body(response.text)}")
        logger.debug("\n".join(parts))

    def _log_failure(self, error: Exception, method: str, url: str) -> None:
        """INFO: 合并摘要；silent_failure 时静默"""
        if self._silent_failure:
            return
        logger.info(
            f"{self._ech_tag(url)}{self._prefix}[{self._label}] {method.upper()} {url} "
            f"→ {type(error).__name__}: {error}"
        )

    def _log_retry(self, attempt: int, reason: str, delay: float) -> None:
        """WARNING: 重试信息"""
        logger.warning(
            f"[{self._label}] 第 {attempt} 次重试，{delay}s 后重试（{reason}）"
        )

    # ===== 重试判断 =====

    def _should_retry_status(self, status_code: int) -> bool:
        return status_code in RETRY_STATUS_CODES

    def _should_retry_exception(self, error: Exception) -> bool:
        return isinstance(error, RETRY_EXCEPTIONS)


class SyncHttpClient(HttpClientBase):
    """同步 HTTP 客户端：封装 httpx.Client，注入日志与重试"""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._client: httpx.Client = create_sync_client(**self._client_kwargs)

    @property
    def client(self) -> httpx.Client:
        """底层 httpx.Client（供需要直接操作的场景使用）"""
        return self._client

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """发起请求，自动日志 + 可选重试"""
        self._log_request(method, url, **kwargs)
        response: httpx.Response | None = None

        for attempt in range(self._max_retries + 1):
            try:
                response = self._client.request(method, url, **kwargs)

                if (
                    self._should_retry_status(response.status_code)
                    and attempt < self._max_retries
                ):
                    delay = compute_backoff_delay(
                        attempt, base=self._backoff_base, cap=self._backoff_cap
                    )
                    self._log_retry(attempt + 1, f"HTTP {response.status_code}", delay)
                    time.sleep(delay)
                    continue

                self._log_success(response, method, url)
                return response

            except Exception as e:
                if self._should_retry_exception(e) and attempt < self._max_retries:
                    delay = compute_backoff_delay(
                        attempt, base=self._backoff_base, cap=self._backoff_cap
                    )
                    self._log_retry(attempt + 1, type(e).__name__, delay)
                    time.sleep(delay)
                    continue
                self._log_failure(e, method, url)
                raise

        # 状态码重试耗尽：返回最后一次响应
        assert response is not None
        self._log_success(response, method, url)
        return response

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", url, **kwargs)

    def put(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("PUT", url, **kwargs)

    def patch(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("PATCH", url, **kwargs)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> SyncHttpClient:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


class AsyncHttpClient(HttpClientBase):
    """异步 HTTP 客户端：封装 httpx.AsyncClient，注入日志与重试"""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._client: httpx.AsyncClient = create_async_client(**self._client_kwargs)

    @property
    def client(self) -> httpx.AsyncClient:
        """底层 httpx.AsyncClient（供需要直接操作的场景使用）"""
        return self._client

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """发起请求，自动日志 + 可选重试"""
        self._log_request(method, url, **kwargs)
        response: httpx.Response | None = None

        for attempt in range(self._max_retries + 1):
            try:
                response = await self._client.request(method, url, **kwargs)

                if (
                    self._should_retry_status(response.status_code)
                    and attempt < self._max_retries
                ):
                    delay = compute_backoff_delay(
                        attempt, base=self._backoff_base, cap=self._backoff_cap
                    )
                    self._log_retry(attempt + 1, f"HTTP {response.status_code}", delay)
                    await asyncio.sleep(delay)
                    continue

                self._log_success(response, method, url)
                return response

            except Exception as e:
                if self._should_retry_exception(e) and attempt < self._max_retries:
                    delay = compute_backoff_delay(
                        attempt, base=self._backoff_base, cap=self._backoff_cap
                    )
                    self._log_retry(attempt + 1, type(e).__name__, delay)
                    await asyncio.sleep(delay)
                    continue
                self._log_failure(e, method, url)
                raise

        # 状态码重试耗尽：返回最后一次响应
        assert response is not None
        self._log_success(response, method, url)
        return response

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("POST", url, **kwargs)

    async def put(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("PUT", url, **kwargs)

    async def patch(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("PATCH", url, **kwargs)

    def stream(self, method: str, url: str, **kwargs: Any):
        """流式请求（仅记录请求日志，响应由调用方处理）"""
        self._log_request(method, url, **kwargs)
        return self._client.stream(method, url, **kwargs)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> AsyncHttpClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.aclose()
