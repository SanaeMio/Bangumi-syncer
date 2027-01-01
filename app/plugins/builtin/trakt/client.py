"""
Trakt.tv API 异步客户端
"""

import asyncio
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.config import config_manager
from app.core.logging import logger

# ===== 数据模型导入 =====
from app.plugins.builtin.trakt.models import (
    TraktCollectionItem,
    TraktHistoryItem,
    TraktRatingItem,
)
from app.utils.http_base import AsyncHttpClient

# trakt 官方静态 client_id（硬编码于前端，实测 apiz 数据域 + oauth/token 刷新均可用）
TRAKT_API_KEY = "201dc70c5ec6af530f12f079ea1922733f6e1085ad7b02f36d8e011b75bcea7d"
# trakt 官方 OAuth2 token 刷新端点
TRAKT_OAUTH_TOKEN_URL = "https://auth.trakt.tv/oauth/token"


class TraktAuthError(Exception):
    """Trakt 认证失败（401）：access token 失效，需刷新凭证后重试。

    与普通 API 错误区分：此异常必须向上传播到同步层，由同步层
    触发「刷新凭证 → 重建客户端 → 重试」流程，而不是被吞掉返回空数据。
    """


class TraktApiError(Exception):
    """Trakt 普通 API 请求失败（非 401）。

    例如分页请求重试耗尽、超时或响应格式异常。必须向上传播，避免
    增量同步把失败当成“没有新记录”并错误推进 last_sync_time。
    """


# 观看历史自动分页安全上限（每页 1000 条，防止服务端异常导致无限循环）
DEFAULT_MAX_HISTORY_PAGES = 1000
# 速率限制/Retry-After 最长等待秒数，避免异常响应头导致任务长时间挂起
MAX_RETRY_AFTER_SECONDS = 300


# ===== Trakt 客户端 =====
class TraktClient:
    """Trakt.tv API 异步客户端

    auth_type 决定数据域与 api key：
    - oauth：api.trakt.tv + 用户注册的 client_id（授权码流程）
    - bearer：apiz.trakt.tv + trakt 官方静态 client_id（从浏览器粘贴 access/refresh）
    """

    def __init__(self, access_token: str, auth_type: str = "oauth") -> None:
        self.access_token = access_token
        if auth_type == "bearer":
            self.base_url = "https://apiz.trakt.tv"
            self.client_id = TRAKT_API_KEY
        else:
            self.base_url = "https://api.trakt.tv"
            self.client_id = config_manager.get_trakt_config().get("client_id", "")

        # 请求头
        self.headers = {
            "Authorization": f"Bearer {access_token}",
            "trakt-api-version": "2",
            "trakt-api-key": self.client_id,
            "Content-Type": "application/json",
        }

        # 速率限制控制
        self.rate_limit_remaining: int = 1000
        self.rate_limit_reset: int = 0

        # 重试配置
        self.max_retries = 3
        self.retry_delay = 1.0

        # HTTP 客户端
        self._http: AsyncHttpClient | None = None

    async def __aenter__(self) -> "TraktClient":
        """异步上下文管理器入口"""
        await self._ensure_client()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """异步上下文管理器出口"""
        await self.close()

    async def _ensure_client(self) -> None:
        """确保 HTTP 客户端已初始化"""
        if self._http is None:
            self._http = (
                AsyncHttpClient(
                    label="Trakt",
                    headers=self.headers,
                    timeout=30.0,
                    follow_redirects=True,
                    max_retries=0,
                )
                .prefix("🎬")
                .success_tpl("Trakt API [{status_code}]")
                .failure_tpl("Trakt API 失败: {error_type}")
            )

    async def close(self) -> None:
        """关闭 HTTP 客户端"""
        if self._http:
            await self._http.aclose()
            self._http = None

    async def _make_request(
        self,
        method: str,
        endpoint: str,
        params: dict | None = None,
        data: dict | None = None,
    ) -> dict | None:
        """发送 HTTP 请求，处理速率限制和重试"""
        await self._ensure_client()
        assert self._http is not None

        # 检查速率限制
        await self._check_rate_limit()

        url = f"{self.base_url}{endpoint}"
        if params:
            url = f"{url}?{urlencode(params)}"

        for attempt in range(self.max_retries):
            try:
                response = await self._http.request(
                    method=method,
                    url=url,
                    json=data,
                    headers=self.headers,
                )

                # 更新速率限制信息
                self._update_rate_limit(response.headers)

                if response.status_code == 200:
                    return response.json()
                elif response.status_code == 204:
                    return {}  # 无内容
                elif response.status_code == 401:
                    logger.error("Trakt 认证失败，令牌可能已过期")
                    raise TraktAuthError("Trakt 认证失败（401），令牌可能已过期")
                elif response.status_code == 429:
                    # 速率限制，等待后重试；最后一次尝试不再无意义等待
                    retry_after_str = response.headers.get("Retry-After", "60")
                    try:
                        retry_after = int(retry_after_str)
                    except (ValueError, TypeError):
                        retry_after = 60  # 默认值
                    retry_after = max(0, min(retry_after, MAX_RETRY_AFTER_SECONDS))
                    if attempt < self.max_retries - 1:
                        logger.warning(f"达到速率限制，等待 {retry_after} 秒后重试")
                        await asyncio.sleep(retry_after)
                        continue
                    logger.warning(
                        f"达到速率限制且重试次数已耗尽，放弃本次请求（Retry-After={retry_after}s）"
                    )
                    return None
                else:
                    logger.error(
                        f"Trakt API 请求失败: {response.status_code} - {response.text}"
                    )
                    if attempt < self.max_retries - 1:
                        await asyncio.sleep(self.retry_delay * (2**attempt))
                        continue
                    return None

            except TraktAuthError:
                # 401：token 已失效，重试无意义，立即向上传播
                raise
            except httpx.RequestError as e:
                logger.error(f"Trakt API 请求错误: {e}")
                if attempt < self.max_retries - 1:
                    await asyncio.sleep(self.retry_delay * (2**attempt))
                    continue
                return None
            except ValueError:
                raise
            except Exception as e:
                logger.error(f"Trakt API 请求异常: {e}")
                if attempt < self.max_retries - 1:
                    await asyncio.sleep(self.retry_delay * (2**attempt))
                    continue
                return None

        return None

    def _update_rate_limit(self, headers: httpx.Headers) -> None:
        """更新速率限制信息"""
        try:
            remaining = headers.get("X-RateLimit-Remaining")
            reset = headers.get("X-RateLimit-Reset")

            if remaining is not None:
                self.rate_limit_remaining = int(remaining)
            if reset is not None:
                self.rate_limit_reset = int(reset)
        except (ValueError, TypeError):
            logger.warning(
                "从 HTTP 响应头解析速率限制信息失败: remaining=%s, reset=%s",
                remaining,
                reset,
            )

    async def _check_rate_limit(self) -> None:
        """检查速率限制，必要时等待"""
        if self.rate_limit_remaining <= 10:
            # 剩余配额不足，等待重置
            now = time.time()
            if self.rate_limit_reset > now:
                wait_time = min(
                    self.rate_limit_reset - now + 1, MAX_RETRY_AFTER_SECONDS
                )
                logger.warning(f"速率限制配额不足，等待 {wait_time:.1f} 秒")
                await asyncio.sleep(wait_time)

    # ===== API 方法 =====

    async def get_watched_history(
        self, start_date: datetime | None = None, limit: int = 1000, page: int = 1
    ) -> list[TraktHistoryItem]:
        """获取用户观看历史

        Args:
            start_date: 开始日期，用于增量同步
            limit: 每页数量 (默认1000，最大1000)
            page: 页码 (默认1)
        """
        endpoint = "/sync/history"
        params: dict[str, str | int] = {"limit": limit, "page": page}

        if start_date:
            # Trakt 使用 YYYY-MM-DD 格式
            params["start_at"] = start_date.strftime("%Y-%m-%d")

        data = await self._make_request("GET", endpoint, params)

        # 请求失败（重试耗尽/超时/5xx）时 _make_request 返回 None；
        # 必须抛出异常，不能当成“没有观看历史”，否则增量同步会错误推进游标。
        if data is None:
            raise TraktApiError(f"获取观看历史失败: Trakt API 请求失败(page={page})")
        if data == {}:
            # 204 No Content：视为空列表
            return []
        if not isinstance(data, list):
            raise TraktApiError(
                f"获取观看历史响应格式异常(page={page}): {type(data).__name__}"
            )

        history_items = []
        for item in data:
            try:
                history_item = TraktHistoryItem(**item)
                history_items.append(history_item)
            except Exception as e:
                logger.warning(f"解析观看历史项失败: {e}, 数据: {item}")

        return history_items

    async def get_all_watched_history(
        self,
        start_date: datetime | None = None,
        max_pages: int = DEFAULT_MAX_HISTORY_PAGES,
    ) -> list[TraktHistoryItem]:
        """获取所有分页的观看历史（自动分页）

        Args:
            start_date: 开始日期，用于增量同步
            max_pages: 安全上限，防止服务端异常导致无限分页
        """
        all_items: list[TraktHistoryItem] = []
        page = 1

        while page <= max_pages:
            # 任一页请求失败都向上抛出：让同步失败且不推进 last_sync_time
            items: list[TraktHistoryItem] = await self.get_watched_history(
                start_date=start_date,
                limit=1000,  # 每页最大数量
                page=page,
            )

            if not items:
                # 没有更多数据
                break

            all_items.extend(items)

            # 如果返回的数量少于限制，可能是最后一页
            if len(items) < 1000:
                break

            page += 1

            # 避免请求过快，小延迟
            await asyncio.sleep(0.1)

        if page > max_pages:
            logger.warning(
                f"观看历史达到分页安全上限 {max_pages} 页（已拉取 {len(all_items)} 条），"
                "中止拉取以避免漏数据"
            )
            raise TraktApiError(
                f"观看历史超过分页安全上限 {max_pages} 页，已中止同步以避免漏数据"
            )

        # 去重：基于 trakt_item_id 和 watched_at
        seen: set[str] = set()
        unique_items: list[TraktHistoryItem] = []

        for item in all_items:
            key = f"{item.trakt_item_id}:{item.watched_at}"
            if key not in seen:
                seen.add(key)
                unique_items.append(item)

        logger.debug(
            f"获取到 {len(all_items)} 条历史记录，去重后 {len(unique_items)} 条"
        )
        return unique_items

    async def get_ratings(
        self,
        rating_type: str = "all",  # all, movies, shows, seasons, episodes
        limit: int = 1000,
        page: int = 1,
    ) -> list[TraktRatingItem]:
        """获取用户评分

        Args:
            rating_type: 评分类型
            limit: 每页数量 (默认1000，最大1000)
            page: 页码 (默认1)
        """
        try:
            endpoint = f"/sync/ratings/{rating_type}"
            params = {"limit": limit, "page": page}

            data = await self._make_request("GET", endpoint, params)

            if not data or not isinstance(data, list):
                return []

            rating_items = []
            for item in data:
                try:
                    rating_item = TraktRatingItem(**item)
                    rating_items.append(rating_item)
                except Exception as e:
                    logger.warning(f"解析评分项失败: {e}, 数据: {item}")

            return rating_items

        except TraktAuthError:
            raise
        except Exception as e:
            logger.error(f"获取评分失败: {e}")
            return []

    async def get_collection(
        self,
        collection_type: str = "all",  # all, movies, shows, seasons, episodes
        limit: int = 1000,
        page: int = 1,
    ) -> list[TraktCollectionItem]:
        """获取用户收藏

        Args:
            collection_type: 收藏类型
            limit: 每页数量 (默认1000，最大1000)
            page: 页码 (默认1)
        """
        try:
            endpoint = f"/sync/collection/{collection_type}"
            params = {"limit": limit, "page": page}

            data = await self._make_request("GET", endpoint, params)

            if not data or not isinstance(data, list):
                return []

            collection_items = []
            for item in data:
                try:
                    collection_item = TraktCollectionItem(**item)
                    collection_items.append(collection_item)
                except Exception as e:
                    logger.warning(f"解析收藏项失败: {e}, 数据: {item}")

            return collection_items

        except TraktAuthError:
            raise
        except Exception as e:
            logger.error(f"获取收藏失败: {e}")
            return []

    async def get_user_profile(self) -> dict | None:
        """获取用户个人信息"""
        try:
            endpoint = "/users/me"

            data = await self._make_request("GET", endpoint)

            return data if isinstance(data, dict) else None

        except TraktAuthError:
            raise
        except Exception as e:
            logger.error(f"获取用户信息失败: {e}")
            return None

    async def get_movie_info(self, trakt_id: int) -> dict | None:
        """获取电影详细信息"""
        try:
            endpoint = f"/movies/{trakt_id}"
            params = {"extended": "full"}
            data = await self._make_request("GET", endpoint, params)

            return data if isinstance(data, dict) else None

        except TraktAuthError:
            raise
        except Exception as e:
            logger.error(f"获取电影 {trakt_id} 信息失败: {e}")
            return None

    async def get_show_info(self, trakt_id: str) -> dict | None:
        """获取剧集完整元数据（包含 original_title、genres 等精简接口不返回的字段）

        Args:
            trakt_id: Trakt 剧集 ID 或 slug

        Returns:
            剧集详情 dict，失败时返回 None
        """
        try:
            endpoint = f"/shows/{trakt_id}"
            params = {"extended": "full"}
            data = await self._make_request("GET", endpoint, params)

            return data if isinstance(data, dict) else None
        except TraktAuthError:
            raise
        except Exception as e:
            logger.error(f"获取剧集 {trakt_id} 信息失败: {e}")
            return None

    async def get_episode_info(
        self, show_id: int, season: int, episode: int
    ) -> dict | None:
        """获取单集剧集详细信息

        返回值默认包含 season、number、first_aired 等字段。适用于只需要
        单集的场景；同一季有多集需要时用 get_season_episodes 一次取回整季。

        Args:
            show_id: Trakt 剧集 ID
            season: 季编号
            episode: 集编号

        Returns:
            单集详情 dict；请求失败或返回结构不符时返回 None
        """
        try:
            endpoint = f"/shows/{show_id}/seasons/{season}/episodes/{episode}"

            data = await self._make_request("GET", endpoint)

            return data if isinstance(data, dict) else None

        except TraktAuthError:
            raise
        except Exception as e:
            logger.error(f"获取剧集详情失败: {e}")
            return None

    async def get_season_episodes(self, show_id: str, season: int) -> list[dict]:
        """获取整季的剧集列表（含每集 first_aired）

        整季一次取回：同一季的多条观看记录只需一次请求，避免逐集请求
        把请求量放大到集数级别。

        返回的每条记录默认包含 number 与 first_aired；extended=full 额外带回
        单集元数据（简介、片长、评分等），与 get_show_info / get_movie_info
        的取数方式保持一致。

        Args:
            show_id: Trakt 剧集 ID 或 slug
            season: 季编号

        Returns:
            剧集 dict 列表；请求失败或返回结构不符时返回空列表
        """
        try:
            endpoint = f"/shows/{show_id}/seasons/{season}"
            params = {"extended": "full"}
            data = await self._make_request("GET", endpoint, params)

            if isinstance(data, list):
                return [ep for ep in data if isinstance(ep, dict)]
            return []

        except TraktAuthError:
            raise
        except Exception as e:
            logger.error(f"获取剧集 {show_id} 第 {season} 季剧集列表失败: {e}")
            return []

    async def get_translations(
        self,
        media: str,
        trakt_id: int | str,
        language: str | None = None,
    ) -> dict[str, str]:
        """获取电影或剧集的翻译标题，按语言代码索引

        一次取回全部语言：原名与中文译名共用同一次请求，避免逐语言重复
        请求。Trakt 观看记录只带英文标题，部分 Bangumi 条目没有英文别名，
        按原名或中文译名搜索才能命中。

        中文按地区择简体：Trakt 的 ``zh`` 同时给出 cn/sg（简体）与
        tw/hk（繁体）多种译名，按 cn、sg、tw、hk 的顺序取首个可用者，
        与 Bangumi 的中文条目名一致。

        Args:
            media: ``movies`` 或 ``shows``
            trakt_id: Trakt ID 或 slug
            language: 可选的两位语言代码；给出时只返回该语言，
                缺省时返回全部语言

        Returns:
            ``{语言代码: 标题}``；请求失败或响应中无标题时返回空字典
        """
        try:
            endpoint = f"/{media}/{trakt_id}/translations"
            if language:
                endpoint = f"{endpoint}/{language}"
            data = await self._make_request("GET", endpoint)

            titles: dict[str, str] = {}
            zh_priority = {"cn": 0, "sg": 1, "tw": 2, "hk": 3}
            zh_best: tuple[int, str] | None = None
            if isinstance(data, list):
                for entry in data:
                    if not isinstance(entry, dict):
                        continue
                    title = entry.get("title")
                    lang = entry.get("language")
                    if not title or not lang:
                        continue
                    if str(lang) == "zh":
                        country = str(entry.get("country") or "").lower()
                        rank = zh_priority.get(country, 4)
                        if zh_best is None or rank < zh_best[0]:
                            zh_best = (rank, str(title))
                        continue
                    if str(lang) not in titles:
                        titles[str(lang)] = str(title)
            if zh_best is not None:
                titles["zh"] = zh_best[1]
            return titles

        except TraktAuthError:
            raise
        except Exception as e:
            logger.error(f"获取 {media}/{trakt_id} 的翻译标题失败: {e}")
            return {}

    async def test_connection(self) -> bool:
        """测试连接是否正常"""
        try:
            data = await self.get_user_profile()
            return data is not None
        except TraktAuthError:
            raise
        except Exception as e:
            logger.error(f"测试 Trakt 连接失败: {e}")
            return False


# ===== 客户端工厂 =====


class TraktClientFactory:
    """Trakt 客户端工厂"""

    @staticmethod
    async def create_client(
        access_token: str, auth_type: str = "oauth"
    ) -> TraktClient | None:
        """创建 Trakt 客户端"""
        try:
            client = TraktClient(access_token, auth_type=auth_type)
            # 测试连接
            success = await client.test_connection()
            if success:
                return client
            else:
                await client.close()
                return None
        except TraktAuthError:
            # 认证失败：向上传播，由同步层刷新凭证后重试
            raise
        except Exception as e:
            logger.error(f"创建 Trakt 客户端失败: {e}")
            return None
