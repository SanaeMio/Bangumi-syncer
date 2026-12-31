"""bangumi-data 数据查询与缓存

原 bangumi_data.py (1120 行) 拆分为 package：
- __init__.py: BangumiData 组合类 + 单例 + 配置初始化
- _http.py: _BufferedResponse + _request_with_retry（兼容测试 patch 路径）
- cache.py: CacheMixin（下载/缓存/预加载/统计）
- matching.py: MatchingMixin（标题匹配/番剧 ID 查找/相似度）
- index.py: IndexMixin（TMDB 映射/标题索引）

测试兼容性：httpx / time / ijson / _request_with_retry 在 __init__.py 顶层
重新导出，以兼容 patch 路径 app.utils.bangumi_data.{httpx,time,ijson,
_request_with_retry}。
"""

from __future__ import annotations

import threading
import time  # noqa: F401

# ===== 重新导出以兼容测试 patch 路径 =====
import httpx  # noqa: F401
import ijson  # noqa: F401

from app.core.config import config_manager
from app.core.logging import logger
from app.plugins.builtin.bangumi_data.data._http import (  # noqa: F401
    _BufferedResponse,
    _request_with_retry,
)
from app.plugins.builtin.bangumi_data.data.cache import CacheMixin
from app.plugins.builtin.bangumi_data.data.index import IndexMixin, _TmdbEpisodeRange
from app.plugins.builtin.bangumi_data.data.matching import MatchingMixin


class BangumiData(CacheMixin, MatchingMixin, IndexMixin):
    """处理 bangumi-data 数据的类"""

    def __init__(self) -> None:
        self.data_url = config_manager.get(
            "bangumi-data",
            "data_url",
            fallback="https://unpkg.com/bangumi-data@0.3/dist/data.json",
        )
        self.local_cache_path = config_manager.get(
            "bangumi-data", "local_cache_path", fallback="./bangumi_data_cache.json"
        )
        self.http_proxy = config_manager.get(
            "bangumi-data",
            "http_proxy",
            fallback=config_manager.get("dev", "script_proxy", fallback=""),
        )
        self.ssl_verify = config_manager.get("dev", "ssl_verify", fallback=True)
        self.use_cache = config_manager.get("bangumi-data", "use_cache", fallback=True)
        # 缓存有效期（天），默认7天
        self.cache_ttl_days = config_manager.get(
            "bangumi-data", "cache_ttl_days", fallback=7
        )
        self._cached_data = None
        self._cache_items = None
        # 内存缓存，避免重复解析文件
        self._data_cache = None
        self._cache_timestamp = None
        self._cache_hit_count = 0  # 缓存命中次数
        self._cache_miss_count = 0  # 缓存未命中次数
        # 是否启用更详细的日志，用于调试匹配问题
        self.verbose_logging = config_manager.get("dev", "debug", fallback=False)
        self._cache_tmdb_mapping: dict[str, str] = {}
        # TMDB id → begin 日期，供 trakt 同步取 release_date
        self._cache_tmdb_begin: dict[str, str] = {}
        # TMDB id / bangumi subject_id → lang，供制作地区识别零 IO 复用
        self._cache_tmdb_lang: dict[str, str] = {}
        self._cache_bangumi_id_lang: dict[str, str] = {}
        # TMDB id → bangumi subject_id，供 Trakt 预过滤查询 Layer 0 人工纠正
        self._cache_tmdb_bangumi_id: dict[str, str] = {}
        # (基 TMDB id, 季) → 按 start_episode 升序的集边界
        self._cache_tmdb_episode_ranges: dict[
            tuple[str, int], list[_TmdbEpisodeRange]
        ] = {}
        # 精确匹配索引：title → [item]，加速常用查询
        self._title_index: dict[str, list[dict]] = {}
        # TMDB 映射/索引构建互斥锁（防并发重建重复解析与交错写入）
        self._build_lock = threading.Lock()
        # 数据源 URL 变更标记：缓存文件有效性只看 mtime+TTL，改源后强制重下
        self._force_redownload = False

        # 启动时检查缓存，如果缺少则下载
        self._check_and_download_cache_on_startup()

        # 启动时预加载数据到内存
        self._preload_data_to_memory()

        # 启动时构建 TMDB 映射番剧名, 用于 trakt 同步时快速查找
        self._build_tmdb_mapping()

        # 启动时构建标题精确匹配索引
        self._build_title_index()

    def reload_config(self) -> None:
        """配置变更后重读 bangumi-data 相关配置。

        由 config_manager 的变更监听触发（改配置无需重启生效），
        与 BangumiArchive.reload_config 的语义一致；重读失败时保留旧值。

        细粒度触发：仅当 bangumi-data 专属配置（数据源 URL/缓存路径/缓存开关/
        TTL）实际变化时才清空内存缓存与索引；无关配置（通知、同步等）变更
        只重读字段，避免每次保存配置都触发全量重建风暴。
        """
        old_data_url = self.data_url
        old_local_cache_path = self.local_cache_path
        old_use_cache = self.use_cache
        old_cache_ttl_days = self.cache_ttl_days
        try:
            new_data_url = config_manager.get(
                "bangumi-data",
                "data_url",
                fallback="https://unpkg.com/bangumi-data@0.3/dist/data.json",
            )
            new_local_cache_path = config_manager.get(
                "bangumi-data",
                "local_cache_path",
                fallback="./bangumi_data_cache.json",
            )
            new_http_proxy = config_manager.get(
                "bangumi-data",
                "http_proxy",
                fallback=config_manager.get("dev", "script_proxy", fallback=""),
            )
            new_ssl_verify = config_manager.get("dev", "ssl_verify", fallback=True)
            new_use_cache = config_manager.get(
                "bangumi-data", "use_cache", fallback=True
            )
            new_cache_ttl_days = config_manager.get(
                "bangumi-data", "cache_ttl_days", fallback=7
            )
            new_verbose_logging = config_manager.get("dev", "debug", fallback=False)
            if not isinstance(new_data_url, str) or not isinstance(
                new_local_cache_path, str
            ):
                raise ValueError(
                    "data_url/local_cache_path 配置类型无效: "
                    f"{type(new_data_url).__name__}/{type(new_local_cache_path).__name__}"
                )
            self.data_url = new_data_url
            self.local_cache_path = new_local_cache_path
            self.http_proxy = new_http_proxy
            self.ssl_verify = new_ssl_verify
            self.use_cache = new_use_cache
            self.cache_ttl_days = new_cache_ttl_days
            self.verbose_logging = new_verbose_logging
        except Exception as e:
            logger.warning(f"bangumi-data 配置重读失败（保留旧值）: {e}")
        data_cfg_changed = (
            self.data_url != old_data_url
            or self.local_cache_path != old_local_cache_path
            or self.use_cache != old_use_cache
            or self.cache_ttl_days != old_cache_ttl_days
        )
        if data_cfg_changed:
            # 清空内存缓存，下次访问按新配置重新加载
            self.clear_cache()
            self._cache_tmdb_mapping.clear()
            self._cache_tmdb_begin.clear()
            self._cache_tmdb_lang.clear()
            self._cache_bangumi_id_lang.clear()
            self._cache_tmdb_bangumi_id.clear()
            self._cache_tmdb_episode_ranges.clear()
            if self.data_url != old_data_url:
                # 缓存文件有效性检查只看 mtime+TTL，改数据源 URL 需强制重下
                self._force_redownload = True
            logger.info(
                "bangumi-data 已按最新配置刷新（数据源/缓存配置变更，内存缓存已清空）"
            )
        else:
            # 无关配置变更只重读字段，不打 INFO 日志（保存配置会触发一次回调）
            logger.debug("bangumi-data 配置已重读（专属配置未变化，缓存保留）")


# 全局 bangumi_data 实例
bangumi_data = BangumiData()

# 配置变更（[bangumi-data] / [dev] 等）时刷新配置与缓存，无需重启生效
config_manager.register_config_change_listener(bangumi_data.reload_config)
