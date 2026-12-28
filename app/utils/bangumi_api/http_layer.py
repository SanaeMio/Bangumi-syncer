"""BangumiApi HTTP 层：直连/诊断/状态码通知（mixin）

重试逻辑由 SyncHttpClient 内置 max_retries 统一处理，
本模块仅负责代理失败后直连回退、DNS 诊断和重试耗尽通知。
"""

from __future__ import annotations

import socket
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from ...core.logging import logger
from ..http_base import SyncHttpClient
from ..retry import (
    RETRY_EXCEPTIONS,
    RETRY_STATUS_CODES,
    compute_backoff_delay,
)
from .failure import FailureKind, classify_status, should_mark_unreachable
from .rate_limit import get_bgm_rate_limiter

#: Bangumi 请求的 User-Agent（同步 ``init`` 与异步请求层共用）
BGM_USER_AGENT = "SanaeMio/Bangumi-syncer (https://github.com/SanaeMio/Bangumi-syncer)"

# 单次逻辑请求的最大尝试次数（首次 + 3 次重试，与原 max_retries=3 对齐）
BGM_REQUEST_MAX_ATTEMPTS = 4
# 指数退避基数（1s / 2s / 4s ...）
BGM_REQUEST_BACKOFF_BASE = 2


def _parse_retry_after(res: httpx.Response) -> float | None:
    """解析响应头 ``Retry-After`` 为秒数

    支持纯秒数与 HTTP-date；缺失或无法解析时返回 None（由令牌桶走默认冷却）。
    """
    headers = getattr(res, "headers", None) or {}
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None

    # 纯秒数
    try:
        return max(0.0, float(text))
    except (TypeError, ValueError) as e:
        # 正常降级路径：Retry-After 也可能是 HTTP-date，继续按 date 解析
        logger.warning(f"Retry-After 非纯秒数，尝试按 HTTP-date 解析: {text!r} ({e})")

    # HTTP-date
    try:
        from email.utils import parsedate_to_datetime

        dt = parsedate_to_datetime(text)
        if dt is None:
            logger.warning(f"Retry-After 无法解析: {text!r}，使用默认冷却")
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, delta)
    except (TypeError, ValueError, OverflowError) as e:
        logger.warning(f"Retry-After 无法解析: {text!r} ({e})，使用默认冷却")
        return None


# 上游网关以 2xx 返回错误页（HTML 等非 JSON）时，其语义等价于 502 Bad Gateway。
# 据此构造等价状态码，让既有的服务端不可用降级链路（5xx 标记不可达并入队待补发）
# 正常接管，避免错误页被当作成功。
_UPSTREAM_GATEWAY_ERROR_STATUS = 502


def notify_limiter_from_response(res: httpx.Response) -> None:
    """按响应状态通知进程级令牌桶（429 冻结 / 成功重置升级计数）。

    仅 ``< 400``（成功）重置 429 升级计数；5xx 等服务端错误保持计数不变
    （既不重置也不额外冻结），避免误重置弱化自适应冷却。同步/异步请求层共用。
    """
    limiter = get_bgm_rate_limiter()
    if res.status_code == 429:
        limiter.notify_rate_limited(_parse_retry_after(res))
    elif res.status_code < 400:
        limiter.notify_success()
    else:
        logger.debug(
            f"⏳ HTTP {res.status_code} 非成功响应：保留 429 升级计数（不重置）"
        )


class HttpLayerMixin:
    """HTTP 请求层相关方法（供 BangumiApi 组合）

    本 mixin 依赖宿主类（``BangumiApi``）提供的状态与方法；以下类级注解
    仅用于静态类型解析，不产生运行时属性（真正的赋值发生在 ``BangumiApi.__init__``）。
    """

    # 宿主类提供的实例状态
    ssl_verify: bool
    access_token: str | None
    http_proxy: str | None
    _proxy_failed: bool
    username: str | None

    def mark_api_unreachable(self) -> None:
        """由宿主类实现：标记 API 不可达（TTL 内走降级）"""
        ...

    def _apply_rate_limit_notification(self, res: httpx.Response) -> None:
        """按响应状态通知进程级令牌桶（薄委托，同步/异步同源口径）。"""
        notify_limiter_from_response(res)

    def _request_once(
        self, method: str, session: SyncHttpClient, url: str, **kwargs: Any
    ) -> httpx.Response:
        """单次请求：令牌门控 → 发送 → 响应通知（每次触网都经过限流器）。"""
        get_bgm_rate_limiter().acquire()
        res = session.request(method, url, **kwargs)
        self._apply_rate_limit_notification(res)
        return res

    def _try_direct_connection(
        self, method: str, url: str, **kwargs: Any
    ) -> httpx.Response | None:
        """尝试直连（不使用代理）"""
        logger.debug(f"尝试直连: {url}")

        # 创建一个临时的 SyncHttpClient，不使用代理
        # 链式配置方法返回 HttpClientBase，会丢失 SyncHttpClient 的 client/request/close；
        # 故逐条调用保留 temp_session 的 SyncHttpClient 静态类型（运行时等价）。
        temp_session = SyncHttpClient(
            label="Bangumi-直连",
            verify=self.ssl_verify,
            ech=getattr(self, "ech_mode", "off"),
            max_retries=0,
        )
        temp_session.prefix("📚")
        temp_session.success_tpl("直连请求成功")
        temp_session.failure_tpl("直连请求失败")
        temp_session.client.headers.update(
            {
                "Accept": "application/json",
                "User-Agent": "SanaeMio/Bangumi-syncer (https://github.com/SanaeMio/Bangumi-syncer)",
            }
        )

        if self.access_token:
            temp_session.client.headers.update(
                {"Authorization": f"Bearer {self.access_token}"}
            )

        # 移除kwargs中可能存在的代理设置（httpx 通过构造函数传代理）
        kwargs_copy = kwargs.copy()
        if "proxies" in kwargs_copy:
            del kwargs_copy["proxies"]

        # 设置较短的超时时间，避免直连等待过久
        if "timeout" not in kwargs_copy:
            kwargs_copy["timeout"] = 15

        try:
            get_bgm_rate_limiter().acquire()
            res = temp_session.request(method, url, **kwargs_copy)

            # 检查响应状态
            self._apply_rate_limit_notification(res)
            # 2xx/3xx 与 4xx（含 404 未收藏、401 认证失败、429 限流）均说明直连链路已通，
            # 原样交回调用方处理，避免将正常业务 404 误判为 API 不可达。
            # 仅 5xx 服务端错误按直连失败（None）返回。
            if res.status_code < 500:
                return res
            else:
                logger.warning(f"直连请求返回错误状态码: {res.status_code}")
                return None

        except Exception as e:
            logger.error(f"直连请求失败: {str(e)}")
            raise e
        finally:
            temp_session.close()

    def _diagnose_network_issue(self, url: str) -> None:
        """诊断网络连接问题"""
        from urllib.parse import urlparse

        parsed = urlparse(url)
        hostname = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)

        logger.debug(f"开始网络诊断 - 目标: {hostname}:{port}")

        # 1. DNS解析测试
        try:
            ip_list = socket.getaddrinfo(
                hostname, port, socket.AF_UNSPEC, socket.SOCK_STREAM
            )
            ips = [ip[4][0] for ip in ip_list]
            # 地址可能是 str/bytes/int 混合，统一 str 后再去重拼接
            logger.debug(
                f"DNS解析成功: {hostname} -> {', '.join({str(ip) for ip in ips})}"
            )
        except socket.gaierror as e:
            logger.error(f"DNS解析失败: {e}")
            logger.debug("建议检查:")
            logger.debug("   1. 网络连接是否正常")
            logger.debug("   2. DNS设置是否正确 (可尝试8.8.8.8或114.114.114.114)")
            logger.debug("   3. 是否需要配置代理")
            return
        except Exception as e:
            logger.error(f"DNS解析异常: {e}")
            return

        # 2. TCP连接测试
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(10)
            result = sock.connect_ex((ips[0], port))
            sock.close()

            if result == 0:
                logger.debug(f"TCP连接成功: {ips[0]}:{port}")
            else:
                logger.error(f"TCP连接失败: {ips[0]}:{port} (错误码: {result})")
                logger.debug("建议检查:")
                logger.debug("   1. 防火墙设置")
                logger.debug("   2. 网络代理配置")
                logger.debug("   3. 是否需要VPN或其他网络工具")
        except OSError as e:
            logger.error(f"TCP连接测试异常: {e}")

    def _handle_rate_limit_response(
        self, method: str, url: str, res: httpx.Response, attempt: int = 0
    ) -> None:
        """统一处理 HTTP 429 快速失败（仅冻结令牌桶，不标记 300s 不可达）。"""
        from ...services.notification_service import notification_service

        notification_service.notify(
            "api_retry_failed",
            status_code=429,
            url=url,
            method=method,
            error_message="HTTP 429 触发限流冷却（快速失败，不重试）",
            retry_count=attempt,
        )
        raise httpx.HTTPStatusError(
            "HTTP 429 错误，令牌桶已进入冷却（快速失败）",
            request=res.request,
            response=res,
        )

    def _request_with_retry(
        self,
        method: str,
        session: SyncHttpClient,
        url: str,
        **kwargs: Any,
    ) -> httpx.Response:
        """请求方法：外层重试 + 每次尝试限速/响应通知。

        - 每次尝试（含重试）前 acquire，响应后 notify_limiter_from_response；
        - 429：首次即冻结令牌桶并**不再重试**（C1 快速失败），交由上层重试/降级；
        - 5xx：按指数退避重试，重试前仍 acquire；
        - 网络异常：按退避重试；代理失败保留直连回退；
        - 重试耗尽/快速失败：标记 API 不可达并抛错（保留既有通知语义）。
        """
        kwargs.setdefault("timeout", 15)
        # httpx.Client 在构造时已设置 verify 和 proxy，移除 per-request 残留
        kwargs.pop("verify", None)
        kwargs.pop("proxies", None)

        # 如果之前代理已经失败过，直接使用直连（直连内部已 acquire + notify）
        if self.http_proxy and self._proxy_failed:
            logger.debug("检测到代理之前已失败，本次请求直接使用直连")
            try:
                direct_result = self._try_direct_connection(method, url, **kwargs)
            except RETRY_EXCEPTIONS as e:
                # 直连也失败时复位 _proxy_failed，避免代理恢复后仍被永久锁死在直连分支
                self._proxy_failed = False
                if should_mark_unreachable(e):
                    self.mark_api_unreachable()
                raise
            if direct_result is None:
                # _try_direct_connection 仅在直连返回 5xx 时返回 None；
                # 复位 _proxy_failed 并标记不可达，避免向调用方返回 None。
                self._proxy_failed = False
                self.mark_api_unreachable()
                raise httpx.HTTPError(
                    f"代理不可用且直连返回服务端错误状态码: {method.upper()} {url}"
                )
            if direct_result.status_code == 429:
                self._handle_rate_limit_response(method, url, direct_result, attempt=0)
            return direct_result

        for attempt in range(BGM_REQUEST_MAX_ATTEMPTS):
            try:
                res = self._request_once(method, session, url, **kwargs)
            except RETRY_EXCEPTIONS as e:
                # 网络异常：不 notify_success、不冻结令牌桶；升级计数保留到下次成功。
                dns_error = "Failed to resolve" in str(
                    e
                ) or "Temporary failure in name resolution" in str(e)

                # 如果配置了代理且重试失败，尝试直连
                if self.http_proxy:
                    logger.warning("代理请求失败，尝试抛弃代理直连...")
                    try:
                        direct_result = self._try_direct_connection(
                            method, url, **kwargs
                        )
                        if direct_result is not None:
                            self._proxy_failed = True
                            if direct_result.status_code == 429:
                                self._handle_rate_limit_response(
                                    method, url, direct_result, attempt=attempt
                                )
                            logger.debug("直连成功！已成功绕过代理问题")
                            return direct_result
                    except (httpx.HTTPError, ValueError) as direct_error:
                        logger.error(f"直连也失败了: {str(direct_error)}")

                if attempt < BGM_REQUEST_MAX_ATTEMPTS - 1:
                    delay = compute_backoff_delay(
                        attempt, base=BGM_REQUEST_BACKOFF_BASE
                    )
                    logger.warning(
                        f"Bangumi 请求异常（{type(e).__name__}），"
                        f"第 {attempt + 1}/{BGM_REQUEST_MAX_ATTEMPTS} 次尝试，"
                        f"{delay}秒后重试"
                    )
                    time.sleep(delay)
                    continue

                # 如果是DNS错误，进行网络诊断（仅在最终失败时诊断一次）
                if dns_error:
                    logger.warning("检测到DNS解析问题，开始网络诊断...")
                    self._diagnose_network_issue(url)

                # 标记 API 不可达，TTL 内后续请求直接走降级（写/读降级由配置控制）
                if should_mark_unreachable(e):
                    self.mark_api_unreachable()
                raise

            # 429：_request_once 已冻结令牌桶；快速失败，不重试。
            # 不调用 mark_api_unreachable：否则 300s TTL 会把 search 短路，
            # 60s 冷却与 Retry-After 都无法生效。
            if res.status_code == 429:
                self._handle_rate_limit_response(method, url, res, attempt=attempt)

            if (
                res.status_code in RETRY_STATUS_CODES
                and attempt < BGM_REQUEST_MAX_ATTEMPTS - 1
            ):
                delay = compute_backoff_delay(attempt, base=BGM_REQUEST_BACKOFF_BASE)
                logger.warning(
                    f"Bangumi API HTTP {res.status_code}，"
                    f"第 {attempt + 1}/{BGM_REQUEST_MAX_ATTEMPTS} 次尝试，"
                    f"{delay}秒后重试"
                )
                time.sleep(delay)
                continue

            if res.status_code in RETRY_STATUS_CODES:
                from ...services.notification_service import notification_service

                notification_service.notify(
                    "api_retry_failed",
                    status_code=res.status_code,
                    url=url,
                    method=method,
                    error_message=(f"HTTP {res.status_code} 重试 {attempt} 次后仍失败"),
                    retry_count=attempt,
                )
                if classify_status(res.status_code) is FailureKind.UNREACHABLE:
                    self.mark_api_unreachable()
                raise httpx.HTTPStatusError(
                    f"HTTP {res.status_code} 错误，已达到最大重试次数",
                    request=res.request,
                    response=res,
                )

            return res

    def _check_auth_error(self, res: httpx.Response) -> httpx.Response:
        """统一检查认证错误"""
        if res.status_code == 401:
            error_msg = "Bangumi API 认证失败: access_token可能已过期或无效，请重新授权或更新token（OAuth 授权会在临近过期时自动刷新）"
            logger.error(error_msg)

            # 发送API认证失败通知（webhook和邮件）
            from ...services.notification_service import notification_service

            notification_service.notify(
                "api_auth_error",
                user_name=self.username,
                status_code=res.status_code,
                error_message=error_msg,
            )
            # 同时触发 token 过期事件，便于用户精细订阅该场景
            notification_service.notify(
                "bangumi_token_expired",
                user_name=self.username,
                status_code=res.status_code,
                error_message=error_msg,
            )

            raise ValueError(error_msg)
        return res

    def _check_upstream_error_page(self, res: httpx.Response) -> httpx.Response:
        """识别上游网关以 2xx 返回错误页（响应体非 JSON）的情形

        Bangumi API 各端点均返回 JSON。上游网关故障时会以 HTTP 200 返回错误页
        （如 ``502 Bad Gateway`` 的 HTML），此时状态码不属于重试状态码，
        若只按状态码判定会被当作成功——收藏查询拿不到数据、标记请求「成功」，
        最终同步记录却是成功，实际并未标记。故对带响应体的 2xx 响应校验内容
        类型，非 JSON 即视为网关故障：标记 API 不可达，并以等价的 502 状态码
        抛出，交由既有的服务端不可用降级链路处理。
        """
        if res.status_code >= 400:
            return res
        # 无响应体的成功状态（204/205）无需校验
        if res.status_code in (204, 205):
            return res

        content_type = res.headers.get("content-type")
        # 内容类型缺失或无法判定时跳过校验，避免误判合法响应
        if not isinstance(content_type, str) or not content_type:
            return res
        value = content_type.lower()
        if "json" in value:
            return res
        # 仅对明确声明为文本类型（错误页以 text/html 居多）判定为网关故障
        if not value.startswith("text/"):
            return res
        if not res.content:
            return res

        logger.error(
            f"上游网关返回错误页: HTTP {res.status_code} 但响应体非 JSON "
            f"(content-type={content_type or '未知'})，按网关故障处理"
        )
        self.mark_api_unreachable()
        raise httpx.HTTPStatusError(
            f"上游网关返回错误页（HTTP {res.status_code}，响应体非 JSON）",
            request=res.request,
            response=httpx.Response(
                _UPSTREAM_GATEWAY_ERROR_STATUS,
                request=res.request,
                headers=res.headers,
                content=res.content,
            ),
        )

    def _validate_response(self, res: httpx.Response) -> httpx.Response:
        """统一响应校验：先认证错误，再识别上游网关错误页"""
        return self._check_upstream_error_page(self._check_auth_error(res))
