"""
Bangumi 数据工具测试
"""

import json
import time
from typing import Any, cast
from unittest.mock import MagicMock, mock_open, patch

import pytest

from app.plugins.builtin.bangumi_data.data import BangumiData


def _make_data():
    """创建跳过初始化副作用的 BangumiData"""
    with (
        patch.object(BangumiData, "_check_and_download_cache_on_startup"),
        patch.object(BangumiData, "_preload_data_to_memory"),
        patch.object(BangumiData, "_build_tmdb_mapping"),
        patch.object(BangumiData, "_build_title_index"),
    ):
        return BangumiData()


class TestBangumiData:
    """Bangumi 数据工具测试"""

    def test_bangumi_data_init(self):
        data = _make_data()
        assert data is not None

    @patch("app.plugins.builtin.bangumi_data.data.httpx.Client")
    def test_fetch_data(self, mock_client):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json = MagicMock(return_value={"data": []})
        mock_response.elapsed.total_seconds.return_value = 0.01
        mock_response.headers = {}
        mock_response.text = ""
        mock_client.return_value.request.return_value = mock_response
        data = _make_data()
        assert data is not None


class TestBangumiDataSearch:
    """Bangumi 数据搜索测试"""

    def test_search_empty(self):
        data = _make_data()
        if hasattr(data, "search"):
            # search 为可选/动态属性，静态类型为 object；cast 后调用（运行期由 hasattr 守卫）
            result = cast(Any, data.search)("")
            assert result is not None

    def test_search_with_query(self):
        data = _make_data()
        if hasattr(data, "search"):
            result = cast(Any, data.search)("test")
            assert result is not None


class TestBangumiDataCacheValidity:
    """测试缓存有效性检查"""

    def test_is_cache_valid_no_file(self):
        data = _make_data()
        with patch("os.path.exists", return_value=False):
            assert data._is_cache_valid() is False

    def test_is_cache_valid_recent_file(self):
        data = _make_data()
        with (
            patch("os.path.exists", return_value=True),
            patch("os.path.getmtime", return_value=time.time()),
        ):
            assert data._is_cache_valid() is True

    def test_is_cache_valid_expired_file(self):
        data = _make_data()
        with (
            patch("os.path.exists", return_value=True),
            patch("os.path.getmtime", return_value=time.time() - 8 * 24 * 3600),
        ):
            assert data._is_cache_valid() is False

    def test_is_cache_valid_exception(self):
        data = _make_data()
        with (
            patch("os.path.exists", return_value=True),
            patch("os.path.getmtime", side_effect=Exception("Error")),
        ):
            assert data._is_cache_valid() is False


class TestBangumiDataDownload:
    """测试数据下载"""

    @patch("app.plugins.builtin.bangumi_data.data._request_with_retry")
    def test_download_data_success(self, mock_request):
        mock_response = MagicMock()
        mock_response.iter_content.return_value = [b"test data"]
        mock_request.return_value = mock_response
        data = _make_data()
        data.use_cache = True
        with patch("builtins.open", MagicMock()):
            assert data._download_data() is True

    @patch("app.plugins.builtin.bangumi_data.data._request_with_retry")
    def test_download_data_failure(self, mock_request):
        mock_request.side_effect = Exception("Network error")
        data = _make_data()
        assert data._download_data() is False

    @patch("app.plugins.builtin.bangumi_data.data._request_with_retry")
    def test_download_data_with_proxy(self, mock_request):
        mock_response = MagicMock()
        mock_response.iter_content.return_value = [b"data"]
        mock_request.return_value = mock_response
        data = _make_data()
        data.use_cache = True
        data.http_proxy = "http://proxy:8080"
        with patch("builtins.open", MagicMock()):
            result = data._download_data()
            assert result is True
            call_kwargs = mock_request.call_args
            assert call_kwargs[1]["proxies"] == {
                "http": "http://proxy:8080",
                "https": "http://proxy:8080",
            }

    @patch("app.plugins.builtin.bangumi_data.data._request_with_retry")
    def test_download_data_no_cache(self, mock_request):
        mock_response = MagicMock()
        mock_response.iter_content.return_value = [b"data"]
        mock_request.return_value = mock_response
        data = _make_data()
        data.use_cache = False
        result = data._download_data()
        assert result is True


class TestBangumiDataEnsureFresh:
    """测试数据新鲜度确保"""

    def test_ensure_fresh_data_no_cache(self):
        data = _make_data()
        data.use_cache = False
        assert data._ensure_fresh_data() is True

    def test_ensure_fresh_data_cache_valid(self):
        data = _make_data()
        data.use_cache = True
        with patch.object(data, "_is_cache_valid", return_value=True):
            assert data._ensure_fresh_data() is True

    def test_ensure_fresh_data_cache_expired(self):
        data = _make_data()
        data.use_cache = True
        with (
            patch.object(data, "_is_cache_valid", return_value=False),
            patch.object(data, "_download_data", return_value=True),
        ):
            assert data._ensure_fresh_data() is True

    def test_ensure_fresh_data_download_fail(self):
        data = _make_data()
        data.use_cache = True
        with (
            patch.object(data, "_is_cache_valid", return_value=False),
            patch.object(data, "_download_data", return_value=False),
        ):
            assert data._ensure_fresh_data() is False


class TestBangumiDataMatchTitle:
    """测试标题匹配"""

    def test_match_title_zh_hans_match(self):
        data = _make_data()
        item = {
            "title": "原版标题",
            "titleTranslate": {"zh-Hans": ["中文标题", "测试标题"]},
        }
        assert data._match_title(item, "中文标题") == "zh-hans"

    def test_match_title_ori_title_match(self):
        data = _make_data()
        item = {"title": "原版标题"}
        assert data._match_title(item, "其他标题", "原版标题") == "title"

    def test_match_title_title_field_match(self):
        data = _make_data()
        item = {"title": "标题"}
        assert data._match_title(item, "标题") == "title"

    def test_match_title_no_match(self):
        data = _make_data()
        item = {"title": "其他标题"}
        assert data._match_title(item, "完全不同的标题") is None

    def test_match_title_no_item(self):
        data = _make_data()
        assert data._match_title(None, "标题") is None

    def test_match_title_no_title_field(self):
        data = _make_data()
        item = {"name": "something"}
        assert data._match_title(item, "标题") is None


class TestBangumiDataMatchTitleFuzzy:
    """测试模糊匹配"""

    def test_match_title_fuzzy_zh_hans_contain(self):
        data = _make_data()
        item = {"title": "原版", "titleTranslate": {"zh-Hans": ["测试番剧第一季"]}}
        assert data._match_title_fuzzy(item, "测试番剧") is True

    def test_match_title_fuzzy_zh_hans_high_similarity(self):
        data = _make_data()
        item = {"title": "原版", "titleTranslate": {"zh-Hans": ["测试番剧第一季"]}}
        assert data._match_title_fuzzy(item, "测试番剧第二季") is True

    def test_match_title_fuzzy_ori_title_contain(self):
        data = _make_data()
        item = {"title": "原版标题动画"}
        assert data._match_title_fuzzy(item, "测试", "原版标题") is True

    def test_match_title_fuzzy_title_contain(self):
        data = _make_data()
        item = {"title": "原版标题"}
        assert data._match_title_fuzzy(item, "原版") is True

    def test_match_title_fuzzy_no_match(self):
        data = _make_data()
        item = {"title": "完全不同的标题"}
        assert data._match_title_fuzzy(item, "测试") is False

    def test_match_title_fuzzy_no_item(self):
        data = _make_data()
        assert data._match_title_fuzzy(None, "标题") is False

    def test_match_title_fuzzy_no_title_field(self):
        data = _make_data()
        item = {"name": "something"}
        assert data._match_title_fuzzy(item, "标题") is False


class TestBangumiDataGetZhHansTitles:
    """测试获取中文标题"""

    def test_get_zh_hans_titles_with_translate(self):
        data = _make_data()
        item = {"title": "原版标题", "titleTranslate": {"zh-Hans": ["中文1", "中文2"]}}
        titles = data._get_zh_hans_titles(item)
        assert "原版标题" in titles
        assert "中文1" in titles
        assert "中文2" in titles

    def test_get_zh_hans_titles_no_translate(self):
        data = _make_data()
        item = {"title": "原版标题"}
        titles = data._get_zh_hans_titles(item)
        assert titles == ["原版标题"]

    def test_get_zh_hans_titles_no_title(self):
        data = _make_data()
        item = {"titleTranslate": {"zh-Hans": ["中文"]}}
        titles = data._get_zh_hans_titles(item)
        assert titles == ["中文"]


class TestBangumiDataGetBestMatchedTitle:
    """测试获取最佳匹配标题"""

    def test_get_best_matched_title_with_zh(self):
        data = _make_data()
        item = {"title": "原版", "titleTranslate": {"zh-Hans": ["中文1", "中文2"]}}
        assert data._get_best_matched_title(item) == "中文1"

    def test_get_best_matched_title_no_zh(self):
        data = _make_data()
        item = {"title": "原版标题"}
        assert data._get_best_matched_title(item) == "原版标题"

    def test_get_best_matched_title_empty_zh(self):
        data = _make_data()
        item = {"title": "原版", "titleTranslate": {"zh-Hans": []}}
        assert data._get_best_matched_title(item) == "原版"

    def test_get_best_matched_title_no_title(self):
        data = _make_data()
        item = {}
        assert data._get_best_matched_title(item) == ""


class TestBangumiDataDateDiff:
    """测试日期差计算"""

    def test_date_diff_normal(self):
        data = _make_data()
        assert data._date_diff("2024-01-01", "2024-01-10") == 9

    def test_date_diff_same_date(self):
        data = _make_data()
        assert data._date_diff("2024-01-01", "2024-01-01") == 0

    def test_date_diff_with_time(self):
        data = _make_data()
        assert data._date_diff("2024-01-01T12:00:00", "2024-01-10T00:00:00") == 9

    def test_date_diff_invalid_date(self):
        data = _make_data()
        assert data._date_diff("invalid", "2024-01-01") == 999999


class TestBangumiDataIsDateClose:
    """测试日期接近判断"""

    def test_is_date_close_within_range(self):
        data = _make_data()
        assert data._is_date_close("2024-01-01", "2024-01-30", max_days=60) is True

    def test_is_date_close_out_of_range(self):
        data = _make_data()
        assert data._is_date_close("2024-01-01", "2024-06-01", max_days=60) is False

    def test_is_date_close_parse_error(self):
        data = _make_data()
        assert data._is_date_close("invalid", "2024-01-01") is False


class TestBangumiDataCheckKeyCharacters:
    """测试关键字符检查"""

    def test_check_key_characters_identical(self):
        data = _make_data()
        assert data._check_key_characters("测试番剧", "测试番剧") is True

    def test_check_key_characters_different(self):
        data = _make_data()
        assert data._check_key_characters("测试", "完全不同") is False

    def test_check_key_characters_with_spaces(self):
        data = _make_data()
        assert data._check_key_characters("测试 番剧", "测试番剧") is True

    def test_check_key_characters_empty(self):
        data = _make_data()
        assert data._check_key_characters("", "测试") is False

    def test_check_key_characters_short_similar(self):
        data = _make_data()
        assert data._check_key_characters("ab", "ac") is False


class TestBangumiDataExtractBangumiId:
    """测试提取Bangumi ID"""

    def test_extract_bangumi_id_found(self):
        data = _make_data()
        item = {"sites": [{"site": "bangumi", "id": "12345"}]}
        assert data._extract_bangumi_id(item) == "12345"

    def test_extract_bangumi_id_not_found(self):
        data = _make_data()
        item = {"sites": [{"site": "other", "id": "12345"}]}
        assert data._extract_bangumi_id(item) is None

    def test_extract_bangumi_id_no_sites(self):
        data = _make_data()
        item = {"title": "测试"}
        assert data._extract_bangumi_id(item) is None

    def test_extract_bangumi_id_empty_item(self):
        data = _make_data()
        assert data._extract_bangumi_id(None) is None

    def test_extract_bangumi_id_empty_id(self):
        data = _make_data()
        item = {"sites": [{"site": "bangumi", "id": ""}]}
        assert data._extract_bangumi_id(item) is None


class TestBangumiDataCacheStats:
    """测试缓存统计"""

    def test_get_cache_stats_no_requests(self):
        data = _make_data()
        data._cache_hit_count = 0
        data._cache_miss_count = 0
        data._data_cache = None
        stats = data.get_cache_stats()
        assert stats["cache_hits"] == 0
        assert stats["total_requests"] == 0
        assert stats["hit_rate"] == 0

    def test_get_cache_stats_with_hits(self):
        data = _make_data()
        data._cache_hit_count = 8
        data._cache_miss_count = 2
        data._data_cache = [1, 2, 3]
        data._cache_timestamp = time.time()
        stats = data.get_cache_stats()
        assert stats["cache_hits"] == 8
        assert stats["total_requests"] == 10
        assert stats["hit_rate"] == 80.0
        assert stats["cache_size"] == 3

    def test_get_cache_stats_no_timestamp(self):
        data = _make_data()
        data._cache_timestamp = None
        stats = data.get_cache_stats()
        assert stats["cache_age_minutes"] == 0


class TestBangumiDataClearCache:
    """测试缓存清理"""

    def test_clear_cache(self):
        data = _make_data()
        data._data_cache = [1, 2, 3]
        data._cache_timestamp = time.time()
        data._title_index = {"test": []}
        data.clear_cache()
        assert data._data_cache is None
        assert data._cache_timestamp is None
        assert len(data._title_index) == 0


class TestBangumiDataForceUpdate:
    """测试强制更新"""

    @patch(
        "app.plugins.builtin.bangumi_data.data.BangumiData._download_data",
        return_value=True,
    )
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData.clear_cache")
    def test_force_update_success(self, mock_clear, mock_download):
        data = _make_data()
        result = data.force_update()
        assert result is True
        mock_clear.assert_called_once()

    @patch(
        "app.plugins.builtin.bangumi_data.data.BangumiData._download_data",
        return_value=False,
    )
    def test_force_update_failure(self, mock_download):
        data = _make_data()
        result = data.force_update()
        assert result is False


class TestBangumiDataSearchTitle:
    """测试标题搜索"""

    def test_search_title_empty_query(self):
        data = _make_data()
        with patch.object(data, "_parse_data", return_value=[]):
            result = data.search_title("")
            assert isinstance(result, list)

    def test_search_title_with_results(self):
        data = _make_data()
        items = [
            {
                "title": "测试番剧",
                "titleTranslate": {"zh-Hans": ["测试"]},
                "begin": "2024-01-01",
                "sites": [{"site": "bangumi", "id": "123"}],
            }
        ]
        with patch.object(data, "_parse_data", return_value=items):
            result = data.search_title("测试")
            assert len(result) > 0

    def test_search_title_no_bangumi_site(self):
        data = _make_data()
        items = [
            {
                "title": "测试",
                "sites": [{"site": "other", "id": "123"}],
            }
        ]
        with patch.object(data, "_parse_data", return_value=items):
            result = data.search_title("测试")
            assert len(result) == 0

    def test_search_title_zh_hans_match(self):
        data = _make_data()
        items = [
            {
                "title": "原名",
                "titleTranslate": {"zh-Hans": ["匹配标题"]},
                "begin": "2024-01-01",
                "sites": [{"site": "bangumi", "id": "456"}],
            }
        ]
        with patch.object(data, "_parse_data", return_value=items):
            result = data.search_title("匹配标题")
            assert len(result) == 1
            assert result[0]["bangumi_id"] == "456"


class TestBangumiDataCalculateMatchInfo:
    """测试匹配信息计算"""

    def test_calculate_match_info_zh_hans_exact(self):
        data = _make_data()
        item = {"title": "原版", "titleTranslate": {"zh-Hans": ["测试标题"]}}
        result = data._calculate_match_info(item, "测试标题")
        assert result["exact_match"] is True
        assert result["match_type"] == "zh-hans"
        assert result["score"] == 1.0

    def test_calculate_match_info_ori_title_exact(self):
        data = _make_data()
        item = {"title": "测试标题"}
        result = data._calculate_match_info(item, "其他", "测试标题")
        assert result["exact_match"] is True
        assert result["match_type"] == "title"

    def test_calculate_match_info_title_exact_no_ori(self):
        data = _make_data()
        item = {"title": "标题"}
        result = data._calculate_match_info(item, "标题")
        assert result["exact_match"] is True

    def test_calculate_match_info_no_match(self):
        data = _make_data()
        item = {"title": "完全不同的标题"}
        result = data._calculate_match_info(item, "测试")
        assert result["exact_match"] is False
        assert result["score"] < 1.0

    def test_calculate_match_info_with_date(self):
        data = _make_data()
        item = {
            "title": "原版",
            "titleTranslate": {"zh-Hans": ["测试"]},
            "begin": "2024-01-01",
        }
        result = data._calculate_match_info(item, "测试", release_date="2024-01-15")
        assert result["score"] > 0

    def test_calculate_match_info_date_far(self):
        data = _make_data()
        item = {
            "title": "原版",
            "titleTranslate": {"zh-Hans": ["测试"]},
            "begin": "2024-01-01",
        }
        result = data._calculate_match_info(item, "测试", release_date="2024-06-01")
        assert result["score"] >= 0

    def test_calculate_match_info_zh_hans_high_similarity(self):
        """相似度>0.9 触发 exact_match"""
        data = _make_data()
        item = {"title": "原版", "titleTranslate": {"zh-Hans": ["测试番剧标题一二三"]}}
        result = data._calculate_match_info(item, "测试番剧标题一二")
        assert result["exact_match"] is True

    def test_calculate_match_info_containment_score(self):
        """包含关系得分"""
        data = _make_data()
        item = {"title": "原版", "titleTranslate": {"zh-Hans": ["测试番剧第一季"]}}
        result = data._calculate_match_info(item, "测试番剧")
        assert result["score"] > 0

    def test_calculate_match_info_ori_fuzzy_score(self):
        """ori_title 模糊匹配得分"""
        data = _make_data()
        item = {"title": "TestShowTitle"}
        result = data._calculate_match_info(item, "中文", "TestShowName")
        assert result["score"] > 0

    def test_calculate_match_info_ori_containment(self):
        """ori_title 包含关系"""
        data = _make_data()
        item = {"title": "TestShowTitleExtra"}
        result = data._calculate_match_info(item, "中文", "TestShowTitle")
        assert result["score"] > 0

    def test_calculate_match_info_title_no_ori(self):
        """无 ori_title 时用 title 匹配"""
        data = _make_data()
        item = {"title": "TestTitle"}
        result = data._calculate_match_info(item, "TestTitle")
        assert result["exact_match"] is True

    def test_calculate_match_info_no_title_translate(self):
        data = _make_data()
        item = {"title": "原版"}
        result = data._calculate_match_info(item, "", "原版")
        assert result["exact_match"] is True


class TestBangumiDataGetTitleByTmdbId:
    """测试通过TMDB ID获取标题"""

    def test_get_title_by_tmdb_id_found(self):
        data = _make_data()
        data._cache_tmdb_mapping = {"12345": "测试番剧"}
        assert data.get_title_by_tmdb_id("12345") == "测试番剧"

    def test_get_title_by_tmdb_id_not_found(self):
        data = _make_data()
        data._cache_tmdb_mapping = {}
        assert data.get_title_by_tmdb_id("99999") is None


class TestParseData:
    """测试 _parse_data"""

    def test_cache_hit(self):
        data = _make_data()
        data._data_cache = [{"title": "a"}, {"title": "b"}]
        data._cache_timestamp = time.time()
        items = list(data._parse_data())
        assert len(items) == 2
        assert data._cache_hit_count == 1

    def test_cache_miss_from_file(self):
        data = _make_data()
        data._data_cache = None
        data.use_cache = True
        data.local_cache_path = "/tmp/test_cache.json"
        mock_items = [{"title": "test"}]
        with (
            patch.object(data, "_ensure_fresh_data"),
            patch("os.path.exists", return_value=True),
            patch("builtins.open", mock_open()),
            patch(
                "app.plugins.builtin.bangumi_data.data.ijson.items",
                return_value=iter(mock_items),
            ),
            patch.object(data, "_build_title_index"),
        ):
            items = list(data._parse_data())
            assert len(items) == 1
            assert data._cache_miss_count == 1

    def test_cache_miss_file_parse_fail_redownload(self):
        data = _make_data()
        data._data_cache = None
        data.use_cache = True
        data.local_cache_path = "/tmp/test_cache.json"
        mock_items = [{"title": "test"}]
        with (
            patch.object(data, "_ensure_fresh_data"),
            patch("os.path.exists", return_value=True),
            patch("builtins.open", mock_open()),
            patch(
                "app.plugins.builtin.bangumi_data.data.ijson.items",
                side_effect=[Exception("parse err"), iter(mock_items)],
            ),
            patch.object(data, "_download_data", return_value=True),
            patch.object(data, "_build_title_index"),
        ):
            items = list(data._parse_data())
            assert len(items) == 1

    def test_cache_miss_network(self):
        data = _make_data()
        data._data_cache = None
        data.use_cache = False
        data.local_cache_path = "/tmp/test_cache.json"
        with (
            patch.object(data, "_ensure_fresh_data"),
            patch("os.path.exists", return_value=False),
            patch(
                "app.plugins.builtin.bangumi_data.data._request_with_retry"
            ) as mock_req,
            patch(
                "app.plugins.builtin.bangumi_data.data.ijson.items",
                return_value=iter([]),
            ),
            patch.object(data, "_build_title_index"),
        ):
            mock_resp = MagicMock()
            mock_resp.raw = MagicMock()
            mock_resp.__enter__ = MagicMock(return_value=mock_resp)
            mock_resp.__exit__ = MagicMock(return_value=False)
            mock_req.return_value = mock_resp
            items = list(data._parse_data())
            assert isinstance(items, list)

    def test_cache_miss_network_fail_fallback_cache(self):
        data = _make_data()
        data._data_cache = None
        data.use_cache = False
        data.local_cache_path = "/tmp/test_cache.json"
        mock_items = [{"title": "fallback"}]
        with (
            patch.object(data, "_ensure_fresh_data"),
            patch("os.path.exists", return_value=True),
            patch(
                "app.plugins.builtin.bangumi_data.data._request_with_retry",
                side_effect=Exception("network err"),
            ),
            patch("builtins.open", mock_open()),
            patch(
                "app.plugins.builtin.bangumi_data.data.ijson.items",
                return_value=iter(mock_items),
            ),
            patch.object(data, "_build_title_index"),
        ):
            items = list(data._parse_data())
            assert len(items) == 1

    def test_cache_miss_network_fail_no_fallback(self):
        data = _make_data()
        data._data_cache = None
        data.use_cache = False
        data.local_cache_path = "/tmp/test_cache.json"
        with (
            patch.object(data, "_ensure_fresh_data"),
            patch("os.path.exists", return_value=False),
            patch(
                "app.plugins.builtin.bangumi_data.data._request_with_retry",
                side_effect=Exception("network err"),
            ),
            patch.object(data, "_build_title_index"),
        ):
            items = list(data._parse_data())
            assert items == []


class TestCheckAndDownloadCacheOnStartup:
    """测试 _check_and_download_cache_on_startup"""

    def test_no_cache(self):
        data = _make_data()
        data.use_cache = False
        data._check_and_download_cache_on_startup()

    def test_file_not_exists_download_success(self):
        data = _make_data()
        data.use_cache = True
        with (
            patch("os.path.exists", return_value=False),
            patch.object(data, "_download_data", return_value=True),
        ):
            data._check_and_download_cache_on_startup()

    def test_file_not_exists_download_fail(self):
        data = _make_data()
        data.use_cache = True
        with (
            patch("os.path.exists", return_value=False),
            patch.object(data, "_download_data", return_value=False),
        ):
            data._check_and_download_cache_on_startup()

    def test_file_expired_update_success(self):
        data = _make_data()
        data.use_cache = True
        with (
            patch("os.path.exists", return_value=True),
            patch.object(data, "_is_cache_valid", return_value=False),
            patch.object(data, "_download_data", return_value=True),
        ):
            data._check_and_download_cache_on_startup()

    def test_file_expired_update_fail(self):
        data = _make_data()
        data.use_cache = True
        with (
            patch("os.path.exists", return_value=True),
            patch.object(data, "_is_cache_valid", return_value=False),
            patch.object(data, "_download_data", return_value=False),
        ):
            data._check_and_download_cache_on_startup()

    def test_file_valid(self):
        data = _make_data()
        data.use_cache = True
        with (
            patch("os.path.exists", return_value=True),
            patch.object(data, "_is_cache_valid", return_value=True),
        ):
            data._check_and_download_cache_on_startup()


class TestPreloadDataToMemory:
    """测试 _preload_data_to_memory"""

    def test_cache_file_preload(self):
        data = _make_data()
        data.use_cache = True
        data.local_cache_path = "/tmp/test.json"
        mock_items = [{"title": "a"}]
        with (
            patch.object(data, "_ensure_fresh_data"),
            patch("os.path.exists", return_value=True),
            patch("builtins.open", mock_open()),
            patch(
                "app.plugins.builtin.bangumi_data.data.ijson.items",
                return_value=iter(mock_items),
            ),
        ):
            data._preload_data_to_memory()
            assert data._data_cache == mock_items

    def test_cache_file_parse_error(self):
        data = _make_data()
        data.use_cache = True
        data.local_cache_path = "/tmp/test.json"
        with (
            patch.object(data, "_ensure_fresh_data"),
            patch("os.path.exists", return_value=True),
            patch("builtins.open", mock_open()),
            patch(
                "app.plugins.builtin.bangumi_data.data.ijson.items",
                side_effect=Exception("parse err"),
            ),
        ):
            data._preload_data_to_memory()
            assert data._data_cache is None

    def test_network_preload(self):
        data = _make_data()
        data.use_cache = False
        data.local_cache_path = "/tmp/test.json"
        with (
            patch.object(data, "_ensure_fresh_data"),
            patch("os.path.exists", return_value=False),
            patch(
                "app.plugins.builtin.bangumi_data.data._request_with_retry"
            ) as mock_req,
            patch(
                "app.plugins.builtin.bangumi_data.data.ijson.items",
                return_value=iter([]),
            ),
        ):
            mock_resp = MagicMock()
            mock_resp.raw = MagicMock()
            mock_resp.__enter__ = MagicMock(return_value=mock_resp)
            mock_resp.__exit__ = MagicMock(return_value=False)
            mock_req.return_value = mock_resp
            data._preload_data_to_memory()
            assert data._data_cache == []

    def test_network_error(self):
        data = _make_data()
        data.use_cache = False
        data.local_cache_path = "/tmp/test.json"
        with (
            patch.object(data, "_ensure_fresh_data"),
            patch("os.path.exists", return_value=False),
            patch(
                "app.plugins.builtin.bangumi_data.data._request_with_retry",
                side_effect=Exception("fail"),
            ),
        ):
            data._preload_data_to_memory()
            assert data._data_cache is None

    def test_exception_handler(self):
        data = _make_data()
        with patch.object(
            data, "_ensure_fresh_data", side_effect=RuntimeError("fatal")
        ):
            data._preload_data_to_memory()


class TestBuildTmdbMapping:
    """测试 _build_tmdb_mapping"""

    def test_build_mapping(self):
        data = _make_data()
        items = [
            {
                "title": "番剧A",
                "sites": [
                    {"site": "tmdb", "id": "tv/12345"},
                    {"site": "bangumi", "id": "100"},
                ],
            },
            {
                "title": "番剧B",
                "sites": [{"site": "bangumi", "id": "200"}],
            },
        ]
        with patch.object(data, "_parse_data", return_value=items):
            data._build_tmdb_mapping()
            assert data._cache_tmdb_mapping.get("tv/12345") == "番剧A"
            assert len(data._cache_tmdb_mapping) == 1


class TestBuildTitleIndex:
    """测试 _build_title_index"""

    def test_build_index(self):
        data = _make_data()
        items = [
            {
                "title": "原名",
                "titleTranslate": {"zh-Hans": ["中文1", "中文2"]},
            },
            {"title": "原名2"},
            {"title": ""},
        ]
        with patch.object(data, "_parse_data", return_value=items):
            data._build_title_index()
            assert "原名" in data._title_index
            assert "中文1" in data._title_index
            assert "中文2" in data._title_index
            assert "原名2" in data._title_index
            assert "" not in data._title_index


class TestFindBangumiIdOptimizedTitleIndex:
    """测试 _find_bangumi_id_optimized 标题索引命中"""

    def test_exact_index_hit_with_date(self):
        data = _make_data()
        data._title_index = {
            "标题": [
                {
                    "title": "标题",
                    "begin": "2024-01-15",
                    "sites": [{"site": "bangumi", "id": "100"}],
                }
            ]
        }
        result = data._find_bangumi_id_optimized("标题", release_date="2024-01-16")
        assert result is not None
        assert result[0] == "100"
        assert result[2] is True

    def test_exact_index_hit_no_date(self):
        data = _make_data()
        data._title_index = {
            "标题": [
                {
                    "title": "标题",
                    "sites": [{"site": "bangumi", "id": "200"}],
                }
            ]
        }
        with patch.object(data, "_parse_data", return_value=[]):
            result = data._find_bangumi_id_optimized("标题")
        assert result is not None
        assert result[0] == "200"
        assert result[2] is False

    def test_exact_index_hit_ori_title(self):
        data = _make_data()
        data._title_index = {
            "OriginalTitle": [
                {
                    "title": "OriginalTitle",
                    "sites": [{"site": "bangumi", "id": "300"}],
                }
            ]
        }
        with patch.object(data, "_parse_data", return_value=[]):
            result = data._find_bangumi_id_optimized("中文", ori_title="OriginalTitle")
        assert result is not None
        assert result[0] == "300"

    def test_exact_index_no_date_multi_candidates_episode_prefers_non_movie(self):
        """无 release_date 且多个同标题候选时，media_type=episode 应优先选非剧场版候选。

        场景：fongmi 上看"完美世界"，bangumi-data 中"完美世界"对应多个条目：
        - 542046 完美世界剧场版 九劫焚天（剧场版）
        - 244224 完美世界（第一季）
        - 577198 完美世界 第六季

        请求 media_type=episode，应跳过剧场版，返回剧集条目。
        """
        data = _make_data()
        # 注意：_title_index 中"完美世界"对应多个 item，顺序模拟真实数据集（剧场版在前）
        movie_item = {
            "title": "完美世界剧场版 九劫焚天",
            "titleTranslate": {"zh-Hans": ["完美世界"]},
            "sites": [{"site": "bangumi", "id": "542046"}],
        }
        s1_item = {
            "title": "完美世界",
            "titleTranslate": {"zh-Hans": ["完美世界"]},
            "begin": "2021-04-23",
            "sites": [{"site": "bangumi", "id": "244224"}],
        }
        s6_item = {
            "title": "完美世界 第六季",
            "titleTranslate": {"zh-Hans": ["完美世界"]},
            "begin": "2025-10-03",
            "sites": [{"site": "bangumi", "id": "577198"}],
        }
        data._title_index = {
            "完美世界": [movie_item, s1_item, s6_item],
        }
        with patch.object(data, "_parse_data", return_value=[]):
            result = data._find_bangumi_id_optimized("完美世界", media_type="episode")
        assert result is not None
        # 不应命中剧场版 542046
        assert result[0] != "542046"
        # 应命中剧集条目（第一季 244224 或第六季 577198）
        assert result[0] in {"244224", "577198"}

    def test_exact_index_no_date_multi_candidates_movie_prefers_movie(self):
        """无 release_date 且多个同标题候选时，media_type=movie 应优先选剧场版候选。"""
        data = _make_data()
        movie_item = {
            "title": "完美世界剧场版 九劫焚天",
            "titleTranslate": {"zh-Hans": ["完美世界"]},
            "sites": [{"site": "bangumi", "id": "542046"}],
        }
        s1_item = {
            "title": "完美世界",
            "titleTranslate": {"zh-Hans": ["完美世界"]},
            "begin": "2021-04-23",
            "sites": [{"site": "bangumi", "id": "244224"}],
        }
        data._title_index = {
            "完美世界": [s1_item, movie_item],  # 剧场版不在首位
        }
        with patch.object(data, "_parse_data", return_value=[]):
            result = data._find_bangumi_id_optimized("完美世界", media_type="movie")
        assert result is not None
        assert result[0] == "542046"

    def test_exact_index_no_date_no_media_type_falls_back_to_first(self):
        """无 release_date 且未传 media_type 时，保持原有行为（返回首个候选）。"""
        data = _make_data()
        movie_item = {
            "title": "完美世界剧场版 九劫焚天",
            "titleTranslate": {"zh-Hans": ["完美世界"]},
            "sites": [{"site": "bangumi", "id": "542046"}],
        }
        s1_item = {
            "title": "完美世界",
            "titleTranslate": {"zh-Hans": ["完美世界"]},
            "begin": "2021-04-23",
            "sites": [{"site": "bangumi", "id": "244224"}],
        }
        data._title_index = {
            "完美世界": [movie_item, s1_item],
        }
        with patch.object(data, "_parse_data", return_value=[]):
            result = data._find_bangumi_id_optimized("完美世界")
        assert result is not None
        # 无 media_type 时回退首个候选
        assert result[0] == "542046"

    def test_exact_index_hit_with_date_best_match(self):
        """多个精确匹配时选择日期最近的"""
        data = _make_data()
        data._title_index = {
            "标题": [
                {
                    "title": "标题",
                    "begin": "2024-01-01",
                    "sites": [{"site": "bangumi", "id": "100"}],
                },
                {
                    "title": "标题",
                    "begin": "2024-06-01",
                    "sites": [{"site": "bangumi", "id": "200"}],
                },
            ]
        }
        result = data._find_bangumi_id_optimized("标题", release_date="2024-05-30")
        assert result is not None
        assert result[0] == "200"

    def test_exact_index_date_diff_gt_180_falls_through(self):
        """标题索引命中但日期差>180天时，应回退线性扫描检查部分匹配"""
        data = _make_data()
        # 标题索引只有第一季（2016年）
        data._title_index = {
            "Re：从零开始的异世界生活": [
                {
                    "title": "Re:ゼロから始める異世界生活",
                    "begin": "2016-04-01",
                    "titleTranslate": {"zh-Hans": ["Re：从零开始的异世界生活"]},
                    "sites": [{"site": "bangumi", "id": "140001"}],
                }
            ]
        }
        # 线性扫描数据包含第一季和第四季
        all_items = [
            {
                "title": "Re:ゼロから始める異世界生活",
                "begin": "2016-04-01",
                "titleTranslate": {"zh-Hans": ["Re：从零开始的异世界生活"]},
                "sites": [{"site": "bangumi", "id": "140001"}],
            },
            {
                "title": "Re:ゼロから始める異世界生活 第4期",
                "begin": "2026-04-01",
                "titleTranslate": {
                    "zh-Hans": [
                        "Re：从零开始的异世界生活 第四季",
                        "Re：从零开始的异世界生活 第四季 丧失篇",
                    ]
                },
                "sites": [{"site": "bangumi", "id": "547888"}],
            },
        ]
        with patch.object(data, "_parse_data", return_value=all_items):
            result = data._find_bangumi_id_optimized(
                "Re：从零开始的异世界生活", release_date="2026-04-28"
            )
        assert result is not None
        assert result[0] == "547888"
        assert result[2] is True  # date_matched

    def test_exact_index_date_diff_le_180_returns_directly(self):
        """标题索引命中且日期差≤180天时，直接返回不回退"""
        data = _make_data()
        data._title_index = {
            "标题": [
                {
                    "title": "标题",
                    "begin": "2024-01-01",
                    "sites": [{"site": "bangumi", "id": "100"}],
                }
            ]
        }
        with patch.object(data, "_parse_data", return_value=[]):
            result = data._find_bangumi_id_optimized("标题", release_date="2024-06-01")
        assert result is not None
        assert result[0] == "100"

    def test_mushoku_tensei_s2_episode_24_returns_correct_id(self):
        """无职转生 S2E24 (2024-04-07) 搜索标题匹配到S1，日期差>180天，
        180天回退机制检查部分匹配，S2 Part 2日期差=0天且标题包含搜索词，
        直接返回S2 Part 2 (ID=444557, date_matched=True)"""
        data = _make_data()
        # 标题索引：搜索词"无职转生～到了异世界就拿出真本事～"精确匹配S1
        data._title_index = {
            "无职转生～到了异世界就拿出真本事～": [
                {
                    "title": "無職転生～異世界行ったら本気だす～",
                    "begin": "2021-01-10T15:00:00.000Z",
                    "titleTranslate": {
                        "zh-Hans": ["无职转生～到了异世界就拿出真本事～"]
                    },
                    "sites": [{"site": "bangumi", "id": "277554"}],
                }
            ]
        }
        all_items = [
            # S1 - 精确匹配
            {
                "title": "無職転生～異世界行ったら本気だす～",
                "begin": "2021-01-10T15:00:00.000Z",
                "titleTranslate": {"zh-Hans": ["无职转生～到了异世界就拿出真本事～"]},
                "sites": [{"site": "bangumi", "id": "277554"}],
            },
            # S2 Part 1 - 部分匹配（标题包含搜索词）
            {
                "title": "無職転生Ⅱ ～異世界行ったら本気だす～",
                "begin": "2023-07-02T15:00:00.000Z",
                "titleTranslate": {
                    "zh-Hans": [
                        "无职转生Ⅱ ～到了异世界就拿出真本事～",
                        "无职转生 ～在异世界认真地活下去～ 第二季",
                    ]
                },
                "sites": [{"site": "bangumi", "id": "373247"}],
            },
            # S2 Part 2 (ID=444557) - 不同标题，不在索引候选中
            {
                "title": "無職転生Ⅱ ～異世界行ったら本気だす～(第2クール)",
                "begin": "2024-04-07T15:00:00.000Z",
                "titleTranslate": {
                    "zh-Hans": [
                        "无职转生Ⅱ ～到了异世界就拿出真本事～ 第2部分",
                        "无职转生 ～在异世界认真地活下去～ 第二季 第2部分",
                    ]
                },
                "sites": [{"site": "bangumi", "id": "444557"}],
            },
        ]
        with patch.object(data, "_parse_data", return_value=all_items):
            # S2E24 首播日期 2024-04-07
            result = data._find_bangumi_id_optimized(
                "无职转生～到了异世界就拿出真本事～",
                release_date="2024-04-07",
            )
        # 180天回退：S2 Part 2 日期差=0天，标题包含搜索词，直接返回
        assert result is not None
        assert result[0] == "444557"
        assert result[2] is True  # date_matched=True

    def test_mushoku_tensei_s3_episode_1_returns_correct_id(self):
        """无职转生 S03E01 (2026-07-04) Plex 冒号标题应匹配到 S3 (ID=501963)"""
        data = _make_data()
        data._title_index = {
            "无职转生：到了异世界就拿出真本事": [
                {
                    "title": "無職転生～異世界行ったら本気だす～",
                    "begin": "2021-01-10T15:00:00.000Z",
                    "titleTranslate": {
                        "zh-Hans": ["无职转生～到了异世界就拿出真本事～"]
                    },
                    "sites": [{"site": "bangumi", "id": "277554"}],
                }
            ]
        }
        all_items = [
            {
                "title": "無職転生～異世界行ったら本気だす～",
                "begin": "2021-01-10T15:00:00.000Z",
                "titleTranslate": {"zh-Hans": ["无职转生～到了异世界就拿出真本事～"]},
                "sites": [{"site": "bangumi", "id": "277554"}],
            },
            {
                "title": "無職転生Ⅱ ～異世界行ったら本気だす～",
                "begin": "2023-07-02T15:00:00.000Z",
                "titleTranslate": {
                    "zh-Hans": [
                        "无职转生Ⅱ ～到了异世界就拿出真本事～",
                        "无职转生 ～在异世界认真地活下去～ 第二季",
                    ]
                },
                "sites": [{"site": "bangumi", "id": "373247"}],
            },
            {
                "title": "無職転生Ⅱ ～異世界行ったら本気だす～(第2クール)",
                "begin": "2024-04-07T15:00:00.000Z",
                "titleTranslate": {
                    "zh-Hans": [
                        "无职转生Ⅱ ～到了异世界就拿出真本事～ 第2部分",
                        "无职转生 ～在异世界认真地活下去～ 第二季 第2部分",
                    ]
                },
                "sites": [{"site": "bangumi", "id": "444557"}],
            },
            {
                "title": "無職転生Ⅲ ～異世界行ったら本気だす～",
                "begin": "2026-07-04T15:00:00.000Z",
                "titleTranslate": {
                    "zh-Hans": [
                        "无职转生Ⅲ ～到了异世界就拿出真本事～",
                        "无职转生 ～在异世界认真地活下去～ 第三季",
                    ]
                },
                "sites": [{"site": "bangumi", "id": "501963"}],
            },
        ]
        with patch.object(data, "_parse_data", return_value=all_items):
            result = data._find_bangumi_id_optimized(
                "无职转生：到了异世界就拿出真本事",
                release_date="2026-07-04",
                season=3,
            )
        assert result is not None
        assert result[0] == "501963"
        assert result[2] is True

    def test_oshi_no_ko_s3_matches_517057(self):
        """【我推的孩子】 S03E01 (2026-01-14) 应匹配到 S3 (ID=517057)"""
        data = _make_data()
        data._title_index = {
            "【我推的孩子】": [
                {
                    "title": "【推しの子】",
                    "begin": "2023-04-12T14:00:00.000Z",
                    "titleTranslate": {"zh-Hans": ["【我推的孩子】"]},
                    "sites": [{"site": "bangumi", "id": "386809"}],
                }
            ]
        }
        all_items = [
            {
                "title": "【推しの子】",
                "begin": "2023-04-12T14:00:00.000Z",
                "titleTranslate": {"zh-Hans": ["【我推的孩子】"]},
                "sites": [{"site": "bangumi", "id": "386809"}],
            },
            {
                "title": "【推しの子】(第2期)",
                "begin": "2024-07-03T14:00:00.000Z",
                "titleTranslate": {"zh-Hans": ["【我推的孩子】 第二季"]},
                "sites": [{"site": "bangumi", "id": "443428"}],
            },
            {
                "title": "【推しの子】(第3期)",
                "begin": "2026-01-14T14:00:00.000Z",
                "titleTranslate": {"zh-Hans": ["【我推的孩子】 第三季"]},
                "sites": [{"site": "bangumi", "id": "517057"}],
            },
        ]
        with patch.object(data, "_parse_data", return_value=all_items):
            result = data._find_bangumi_id_optimized(
                "【我推的孩子】", release_date="2026-01-14"
            )
        assert result is not None
        assert result[0] == "517057"
        assert result[2] is True

    def test_kanojo_okarishimasu_s5_matches_533027(self):
        """租借女友 S05E01 (2026-04-09) 应匹配到 S5 (ID=533027)"""
        data = _make_data()
        data._title_index = {
            "租借女友": [
                {
                    "title": "彼女、お借りします",
                    "begin": "2020-07-10T16:25:00.000Z",
                    "titleTranslate": {"zh-Hans": ["租借女友"]},
                    "sites": [{"site": "bangumi", "id": "296076"}],
                }
            ]
        }
        all_items = [
            {
                "title": "彼女、お借りします",
                "begin": "2020-07-10T16:25:00.000Z",
                "titleTranslate": {"zh-Hans": ["租借女友"]},
                "sites": [{"site": "bangumi", "id": "296076"}],
            },
            {
                "title": "彼女、お借りします(第2期)",
                "begin": "2022-07-01T16:25:00.000Z",
                "titleTranslate": {"zh-Hans": ["租借女友 第二季"]},
                "sites": [{"site": "bangumi", "id": "315745"}],
            },
            {
                "title": "彼女、お借りします(第3期)",
                "begin": "2023-07-06T16:23:00.000Z",
                "titleTranslate": {"zh-Hans": ["租借女友 第三季"]},
                "sites": [{"site": "bangumi", "id": "401783"}],
            },
            {
                "title": "彼女、お借りします(第4期)",
                "begin": "2025-07-03T17:23:00.000Z",
                "titleTranslate": {"zh-Hans": ["租借女友 第四季"]},
                "sites": [{"site": "bangumi", "id": "503450"}],
            },
            {
                "title": "彼女、お借りします(第5期)",
                "begin": "2026-04-09T16:53:00.000Z",
                "titleTranslate": {"zh-Hans": ["租借女友 第五季"]},
                "sites": [{"site": "bangumi", "id": "533027"}],
            },
        ]
        with patch.object(data, "_parse_data", return_value=all_items):
            result = data._find_bangumi_id_optimized(
                "租借女友", release_date="2026-04-09"
            )
        assert result is not None
        assert result[0] == "533027"
        assert result[2] is True

    def test_youkoso_jitsuryoku_s4_matches_510710(self):
        """欢迎来到实力至上主义教室 S04E01 (2026-04-01) 应匹配到 S4 (ID=510710)"""
        data = _make_data()
        data._title_index = {
            "欢迎来到实力至上主义教室": [
                {
                    "title": "ようこそ実力至上主義の教室へ",
                    "begin": "2017-07-12T14:30:00.000Z",
                    "titleTranslate": {"zh-Hans": ["欢迎来到实力至上主义教室"]},
                    "sites": [{"site": "bangumi", "id": "214272"}],
                }
            ]
        }
        all_items = [
            {
                "title": "ようこそ実力至上主義の教室へ",
                "begin": "2017-07-12T14:30:00.000Z",
                "titleTranslate": {"zh-Hans": ["欢迎来到实力至上主义教室"]},
                "sites": [{"site": "bangumi", "id": "214272"}],
            },
            {
                "title": "ようこそ実力至上主義の教室へ 2nd Season",
                "begin": "2022-07-04T12:00:00.000Z",
                "titleTranslate": {
                    "zh-Hans": [
                        "欢迎来到实力至上主义教室 2nd Season",
                        "欢迎来到实力至上主义教室 第二季",
                    ]
                },
                "sites": [{"site": "bangumi", "id": "371546"}],
            },
            {
                "title": "ようこそ実力至上主義の教室へ 3rd Season",
                "begin": "2024-01-03T13:30:00.000Z",
                "titleTranslate": {"zh-Hans": ["欢迎来到实力至上主义教室 第三季"]},
                "sites": [{"site": "bangumi", "id": "373266"}],
            },
            {
                "title": "ようこそ実力至上主義の教室へ 4th Season 2年生編1学期",
                "begin": "2026-04-01T13:00:00.000Z",
                "titleTranslate": {"zh-Hans": ["欢迎来到实力至上主义教室 第四季"]},
                "sites": [{"site": "bangumi", "id": "510710"}],
            },
        ]
        with patch.object(data, "_parse_data", return_value=all_items):
            result = data._find_bangumi_id_optimized(
                "欢迎来到实力至上主义教室", release_date="2026-04-01"
            )
        assert result is not None
        assert result[0] == "510710"
        assert result[2] is True

    def test_maou_gakuen_s2_matches_455981(self):
        """魔王学院的不适任者 S2E13 (2024-04-12) 应匹配到 S2 Part 2 (ID=455981)"""
        data = _make_data()
        data._title_index = {
            "魔王学院的不适任者～史上最强的魔王始祖，转生就读子孙们的学校～": [
                {
                    "title": "魔王学院の不適合者～史上最強の魔王の始祖、転生して子孫たちの学校へ通う～",
                    "begin": "2020-07-04T14:30:00.000Z",
                    "titleTranslate": {
                        "zh-Hans": [
                            "魔王学院的不适任者～史上最强的魔王始祖，转生就读子孙们的学校～"
                        ]
                    },
                    "sites": [{"site": "bangumi", "id": "292222"}],
                }
            ]
        }
        all_items = [
            {
                "title": "魔王学院の不適合者～史上最強の魔王の始祖、転生して子孫たちの学校へ通う～",
                "begin": "2020-07-04T14:30:00.000Z",
                "titleTranslate": {
                    "zh-Hans": [
                        "魔王学院的不适任者～史上最强的魔王始祖，转生就读子孙们的学校～"
                    ]
                },
                "sites": [{"site": "bangumi", "id": "292222"}],
            },
            {
                "title": "魔王学院の不適合者II～史上最強の魔王の始祖、転生して子孫たちの学校へ通う～",
                "begin": "2023-01-07T15:30:00.000Z",
                "titleTranslate": {
                    "zh-Hans": [
                        "魔王学院的不适任者～史上最强的魔王始祖，转生就读子孙们的学校～ Ⅱ",
                        "魔王学院的不适任者～史上最强的魔王始祖，转生就读子孙们的学校～ 第二季",
                    ]
                },
                "sites": [{"site": "bangumi", "id": "330054"}],
            },
            {
                "title": "魔王学院の不適合者II～史上最強の魔王の始祖、転生して子孫たちの学校へ通う～(2ndクール)",
                "begin": "2024-04-12T13:00:00.000Z",
                "titleTranslate": {
                    "zh-Hans": [
                        "魔王学院的不适任者～史上最强的魔王始祖，转生就读子孙们的学校～ 第二季 第2部分"
                    ]
                },
                "sites": [{"site": "bangumi", "id": "455981"}],
            },
        ]
        with patch.object(data, "_parse_data", return_value=all_items):
            result = data._find_bangumi_id_optimized(
                "魔王学院的不适任者～史上最强的魔王始祖，转生就读子孙们的学校～",
                release_date="2024-04-12",
            )
        assert result is not None
        assert result[0] == "455981"
        assert result[2] is True

    def test_aharen_san_s2_matches_506922(self):
        """测不准的阿波连同学 S2E9 (2025-04-07) 应匹配到 S2 (ID=506922)"""
        data = _make_data()
        data._title_index = {
            "测不准的阿波连同学": [
                {
                    "title": "阿波連さんははかれない",
                    "begin": "2022-04-01T17:25:00.000Z",
                    "titleTranslate": {"zh-Hans": ["测不准的阿波连同学"]},
                    "sites": [{"site": "bangumi", "id": "343656"}],
                }
            ]
        }
        all_items = [
            {
                "title": "阿波連さんははかれない",
                "begin": "2022-04-01T17:25:00.000Z",
                "titleTranslate": {"zh-Hans": ["测不准的阿波连同学"]},
                "sites": [{"site": "bangumi", "id": "343656"}],
            },
            {
                "title": "阿波連さんははかれない season2",
                "begin": "2025-04-07T13:00:00.000Z",
                "titleTranslate": {
                    "zh-Hans": [
                        "测不准的阿波连同学 第二季",
                        "不会拿捏距离的阿波连同学 第二季",
                    ]
                },
                "sites": [{"site": "bangumi", "id": "506922"}],
            },
        ]
        with patch.object(data, "_parse_data", return_value=all_items):
            result = data._find_bangumi_id_optimized(
                "测不准的阿波连同学", release_date="2025-04-07"
            )
        assert result is not None
        assert result[0] == "506922"
        assert result[2] is True

    def test_akane_banashi_chinese_title_matches_576121(self):
        """落语朱音 S1E1 (中文标题) 应匹配到 576121"""
        data = _make_data()
        data._title_index = {
            "落语朱音": [
                {
                    "title": "あかね噺",
                    "begin": "2026-04-04T14:30:00.000Z",
                    "titleTranslate": {"zh-Hans": ["落语朱音", "朱音落语"]},
                    "sites": [{"site": "bangumi", "id": "576121"}],
                }
            ]
        }
        with patch.object(data, "_parse_data", return_value=[]):
            result = data._find_bangumi_id_optimized(
                "落语朱音", release_date="2026-04-04"
            )
        assert result is not None
        assert result[0] == "576121"
        assert result[2] is True

    def test_akane_banashi_japanese_title_matches_576121(self):
        """あかね噺 S1E1 (日文原标题) 应匹配到 576121"""
        data = _make_data()
        data._title_index = {
            "あかね噺": [
                {
                    "title": "あかね噺",
                    "begin": "2026-04-04T14:30:00.000Z",
                    "titleTranslate": {"zh-Hans": ["落语朱音", "朱音落语"]},
                    "sites": [{"site": "bangumi", "id": "576121"}],
                }
            ]
        }
        with patch.object(data, "_parse_data", return_value=[]):
            result = data._find_bangumi_id_optimized(
                "あかね噺", release_date="2026-04-04"
            )
        assert result is not None
        assert result[0] == "576121"
        assert result[2] is True

    # ── 边界测试 ──────────────────────────────────────────

    def test_index_date_diff_exactly_180_returns_directly(self):
        """标题索引日期差恰好=180天时，应直接返回（<=180边界）"""
        data = _make_data()
        data._title_index = {
            "标题": [
                {
                    "title": "标题",
                    "begin": "2024-01-01",
                    "sites": [{"site": "bangumi", "id": "100"}],
                }
            ]
        }
        # 2024-01-01 + 180天 = 2024-06-29
        with patch.object(data, "_parse_data", return_value=[]):
            result = data._find_bangumi_id_optimized("标题", release_date="2024-06-29")
        assert result is not None
        assert result[0] == "100"
        assert result[2] is True

    def test_index_date_diff_exactly_181_falls_through(self):
        """标题索引日期差恰好=181天时，应回退线性扫描（>180边界）"""
        data = _make_data()
        data._title_index = {
            "标题": [
                {
                    "title": "标题",
                    "begin": "2024-01-01",
                    "titleTranslate": {"zh-Hans": ["标题"]},
                    "sites": [{"site": "bangumi", "id": "100"}],
                }
            ]
        }
        exact_item = {
            "title": "标题",
            "begin": "2024-01-01",
            "titleTranslate": {"zh-Hans": ["标题"]},
            "sites": [{"site": "bangumi", "id": "100"}],
        }
        # 2024-01-01 + 181天 = 2024-06-30
        with (
            patch.object(data, "_parse_data", return_value=[exact_item]),
            patch.object(
                data,
                "_calculate_match_info",
                return_value={
                    "exact_match": True,
                    "match_type": "zh-hans",
                    "score": 1.0,
                    "best_zh_score": 1.0,
                    "best_zh_title": "标题",
                },
            ),
        ):
            result = data._find_bangumi_id_optimized("标题", release_date="2024-06-30")
        # 回退到线性扫描后，精确匹配日期差181天>180，无部分匹配，返回精确匹配
        assert result is not None
        assert result[0] == "100"

    def test_partial_match_date_diff_exactly_90_accepts(self):
        """部分匹配日期差恰好=90天时，应采纳（<=90边界）"""
        data = _make_data()
        data._title_index = {
            "测试番剧": [
                {
                    "title": "テスト",
                    "begin": "2020-01-01",
                    "titleTranslate": {"zh-Hans": ["测试番剧"]},
                    "sites": [{"site": "bangumi", "id": "100"}],
                }
            ]
        }
        exact_item = {
            "title": "テスト",
            "begin": "2020-01-01",
            "titleTranslate": {"zh-Hans": ["测试番剧"]},
            "sites": [{"site": "bangumi", "id": "100"}],
        }
        partial_item = {
            "title": "テスト2",
            "begin": "2022-04-11",  # 与搜索日期差90天
            "titleTranslate": {"zh-Hans": ["测试番剧 第二季"]},
            "sites": [{"site": "bangumi", "id": "200"}],
        }

        def fake_match_info(item, title, ori_title=None, release_date=None):
            zh = item.get("titleTranslate", {}).get("zh-Hans", [""])[0]
            if zh == "测试番剧":
                return {
                    "exact_match": True,
                    "match_type": "zh-hans",
                    "score": 1.0,
                    "best_zh_score": 1.0,
                    "best_zh_title": zh,
                }
            return {
                "exact_match": False,
                "match_type": None,
                "score": 0.7,
                "best_zh_score": 0.7,
                "best_zh_title": zh,
            }

        # 搜索日期 2022-07-10, 精确匹配diff=920天>180, 部分匹配diff=90天
        with (
            patch.object(data, "_parse_data", return_value=[exact_item, partial_item]),
            patch.object(data, "_calculate_match_info", side_effect=fake_match_info),
        ):
            result = data._find_bangumi_id_optimized(
                "测试番剧", release_date="2022-07-10"
            )
        assert result is not None
        assert result[0] == "200"
        assert result[2] is True

    def test_partial_match_date_diff_exactly_91_rejects(self):
        """部分匹配日期差恰好=91天时，应拒绝回退精确匹配（>90边界）"""
        data = _make_data()
        data._title_index = {
            "测试番剧": [
                {
                    "title": "テスト",
                    "begin": "2020-01-01",
                    "titleTranslate": {"zh-Hans": ["测试番剧"]},
                    "sites": [{"site": "bangumi", "id": "100"}],
                }
            ]
        }
        exact_item = {
            "title": "テスト",
            "begin": "2020-01-01",
            "titleTranslate": {"zh-Hans": ["测试番剧"]},
            "sites": [{"site": "bangumi", "id": "100"}],
        }
        partial_item = {
            "title": "テスト2",
            "begin": "2022-04-11",  # 与搜索日期差91天
            "titleTranslate": {"zh-Hans": ["测试番剧 第二季"]},
            "sites": [{"site": "bangumi", "id": "200"}],
        }

        def fake_match_info(item, title, ori_title=None, release_date=None):
            zh = item.get("titleTranslate", {}).get("zh-Hans", [""])[0]
            if zh == "测试番剧":
                return {
                    "exact_match": True,
                    "match_type": "zh-hans",
                    "score": 1.0,
                    "best_zh_score": 1.0,
                    "best_zh_title": zh,
                }
            return {
                "exact_match": False,
                "match_type": None,
                "score": 0.7,
                "best_zh_score": 0.7,
                "best_zh_title": zh,
            }

        with (
            patch.object(data, "_parse_data", return_value=[exact_item, partial_item]),
            patch.object(data, "_calculate_match_info", side_effect=fake_match_info),
        ):
            result = data._find_bangumi_id_optimized(
                "测试番剧", release_date="2022-07-11"
            )
        # 91天>90，拒绝部分匹配，回退到精确匹配
        assert result is not None
        assert result[0] == "100"

    def test_safety_check_rejects_when_title_not_contained_and_low_score(self):
        """安全校验：标题不包含且分数<0.8时，应拒绝部分匹配"""
        data = _make_data()
        data._title_index = {
            "测试番剧": [
                {
                    "title": "テスト",
                    "begin": "2020-01-01",
                    "titleTranslate": {"zh-Hans": ["测试番剧"]},
                    "sites": [{"site": "bangumi", "id": "100"}],
                }
            ]
        }
        exact_item = {
            "title": "テスト",
            "begin": "2020-01-01",
            "titleTranslate": {"zh-Hans": ["测试番剧"]},
            "sites": [{"site": "bangumi", "id": "100"}],
        }
        # 标题完全不同，不包含搜索词，且分数低
        partial_item = {
            "title": "别的动画",
            "begin": "2022-04-11",
            "titleTranslate": {"zh-Hans": ["完全不同的作品名"]},
            "sites": [{"site": "bangumi", "id": "300"}],
        }

        def fake_match_info(item, title, ori_title=None, release_date=None):
            zh = item.get("titleTranslate", {}).get("zh-Hans", [""])[0]
            if zh == "测试番剧":
                return {
                    "exact_match": True,
                    "match_type": "zh-hans",
                    "score": 1.0,
                    "best_zh_score": 1.0,
                    "best_zh_title": zh,
                }
            # 低分部分匹配
            return {
                "exact_match": False,
                "match_type": None,
                "score": 0.5,
                "best_zh_score": 0.5,
                "best_zh_title": zh,
            }

        with (
            patch.object(data, "_parse_data", return_value=[exact_item, partial_item]),
            patch.object(data, "_calculate_match_info", side_effect=fake_match_info),
        ):
            result = data._find_bangumi_id_optimized(
                "测试番剧", release_date="2022-07-10"
            )
        # 安全校验失败：标题不包含且分数0.5<0.8，回退精确匹配
        assert result is not None
        assert result[0] == "100"

    def test_safety_check_passes_when_high_score_despite_no_containment(self):
        """安全校验：标题不包含但分数>=0.8时，应采纳部分匹配"""
        data = _make_data()
        data._title_index = {
            "测试番剧": [
                {
                    "title": "テスト",
                    "begin": "2020-01-01",
                    "titleTranslate": {"zh-Hans": ["测试番剧"]},
                    "sites": [{"site": "bangumi", "id": "100"}],
                }
            ]
        }
        exact_item = {
            "title": "テスト",
            "begin": "2020-01-01",
            "titleTranslate": {"zh-Hans": ["测试番剧"]},
            "sites": [{"site": "bangumi", "id": "100"}],
        }
        # 标题不包含搜索词，但分数高
        partial_item = {
            "title": "テスト2",
            "begin": "2022-04-11",
            "titleTranslate": {"zh-Hans": ["测试番外剧集"]},
            "sites": [{"site": "bangumi", "id": "300"}],
        }

        def fake_match_info(item, title, ori_title=None, release_date=None):
            zh = item.get("titleTranslate", {}).get("zh-Hans", [""])[0]
            if zh == "测试番剧":
                return {
                    "exact_match": True,
                    "match_type": "zh-hans",
                    "score": 1.0,
                    "best_zh_score": 1.0,
                    "best_zh_title": zh,
                }
            # 高分部分匹配但标题不包含
            return {
                "exact_match": False,
                "match_type": None,
                "score": 0.85,
                "best_zh_score": 0.85,
                "best_zh_title": zh,
            }

        with (
            patch.object(data, "_parse_data", return_value=[exact_item, partial_item]),
            patch.object(data, "_calculate_match_info", side_effect=fake_match_info),
        ):
            result = data._find_bangumi_id_optimized(
                "测试番剧", release_date="2022-07-10"
            )
        # 安全校验通过：分数0.85>=0.8，采纳部分匹配
        assert result is not None
        assert result[0] == "300"
        assert result[2] is True


class TestRequestWithRetry:
    """测试带重试的请求"""

    @patch("app.plugins.builtin.bangumi_data.data.httpx.Client")
    def test_request_with_retry_success(self, mock_client_cls):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()
        mock_response.elapsed.total_seconds.return_value = 0.01
        mock_response.headers = {}
        mock_response.text = ""
        mock_client_cls.return_value.request.return_value = mock_response
        from app.plugins.builtin.bangumi_data.data import _request_with_retry

        result = _request_with_retry("https://example.com")
        assert result.status_code == 200

    @patch("app.plugins.builtin.bangumi_data.data.time.sleep")
    @patch("app.plugins.builtin.bangumi_data.data.httpx.Client")
    def test_request_with_retry_server_error(self, mock_client_cls, mock_sleep):
        mock_response1 = MagicMock()
        mock_response1.status_code = 500
        mock_response1.raise_for_status = MagicMock()
        mock_response2 = MagicMock()
        mock_response2.status_code = 200
        mock_response2.raise_for_status = MagicMock()
        mock_response2.elapsed.total_seconds.return_value = 0.01
        mock_response2.headers = {}
        mock_response2.text = ""
        mock_client_cls.return_value.request.side_effect = [
            mock_response1,
            mock_response2,
        ]
        from app.plugins.builtin.bangumi_data.data import _request_with_retry

        result = _request_with_retry("https://example.com", max_retries=1)
        assert result.status_code == 200

    @patch("app.plugins.builtin.bangumi_data.data.time.sleep")
    @patch("app.plugins.builtin.bangumi_data.data.httpx.Client")
    def test_request_with_retry_connection_error(self, mock_client_cls, mock_sleep):
        import httpx

        ok = MagicMock(status_code=200, raise_for_status=MagicMock())
        ok.elapsed.total_seconds.return_value = 0.01
        ok.headers = {}
        ok.text = ""
        mock_client_cls.return_value.request.side_effect = [
            httpx.ConnectError("Connection failed"),
            ok,
        ]
        from app.plugins.builtin.bangumi_data.data import _request_with_retry

        result = _request_with_retry("https://example.com", max_retries=1)
        assert result.status_code == 200

    @patch("app.plugins.builtin.bangumi_data.data.httpx.Client")
    def test_request_with_retry_ssl_disabled(self, mock_client_cls):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()
        mock_response.elapsed.total_seconds.return_value = 0.01
        mock_response.headers = {}
        mock_response.text = ""
        mock_client_cls.return_value.request.return_value = mock_response
        from app.plugins.builtin.bangumi_data.data import _request_with_retry

        _request_with_retry("https://example.com", ssl_verify=False)
        mock_client_cls.assert_called_once()
        call_kwargs = mock_client_cls.call_args[1]
        assert call_kwargs["verify"] is False

    @patch("app.plugins.builtin.bangumi_data.data.time.sleep")
    @patch("app.plugins.builtin.bangumi_data.data.httpx.Client")
    def test_request_with_retry_exhausted(self, mock_client_cls, mock_sleep):
        import httpx

        mock_client_cls.return_value.request.side_effect = httpx.ConnectError("fail")
        from app.plugins.builtin.bangumi_data.data import _request_with_retry

        with pytest.raises(httpx.ConnectError):
            _request_with_retry("https://example.com", max_retries=0)


class TestTmdbMappingMultiSeason:
    """TMDB 映射多条目选择与季度感知查询（合成条目，不依赖本地 8MB 缓存）"""

    @staticmethod
    def _make_mapping(items):
        bd = _make_data()
        with patch.object(bd, "_parse_data", return_value=items):
            bd._build_tmdb_mapping()
        return bd

    @staticmethod
    def _items():
        return [
            {
                "title": "無職転生 ～異世界行ったら本気だす～",
                "begin": "2021-01-10T15:00:00.000Z",
                "sites": [
                    {"site": "tmdb", "id": "tv/94664"},
                    {"site": "bangumi", "id": "40001"},
                ],
            },
            {
                "title": "無職転生Ⅱ ～異世界行ったら本気だす～",
                "begin": "2023-07-02T15:00:00.000Z",
                "sites": [
                    {"site": "tmdb", "id": "tv/94664/season/2"},
                    {"site": "bangumi", "id": "40002"},
                ],
            },
            {
                "title": "無職転生Ⅱ ～異世界行ったら本気だす～(第2クール)",
                "begin": "2024-04-07T15:00:00.000Z",
                "sites": [
                    {"site": "tmdb", "id": "tv/94664/season/2"},
                    {"site": "bangumi", "id": "40003"},
                ],
            },
            {
                "title": "無職転生Ⅲ ～異世界行ったら本気だす～",
                "begin": "2026-07-05T15:00:00.000Z",
                "sites": [
                    {"site": "tmdb", "id": "tv/94664/season/3"},
                    {"site": "bangumi", "id": "40004"},
                ],
            },
            {
                "title": "ソードアート・オンライン",
                "begin": "2012-07-08T15:00:00.000Z",
                "sites": [
                    {"site": "tmdb", "id": "tv/44832"},
                    {"site": "bangumi", "id": "40005"},
                ],
            },
        ]

    def test_multi_entry_picks_no_season_indicator(self):
        """同 TMDB 多条无季标优先于带季标条目"""
        bd = self._make_mapping(self._items())
        title = bd._cache_tmdb_mapping.get("tv/94664/season/2", "")
        assert title.startswith("無職転生Ⅱ")
        assert "クール" not in title

    def test_no_season_entries_pick_earliest_begin(self):
        """均含季度标记时按 begin 最早条目选择日期"""
        items = [
            {
                "title": "作品 第二季",
                "begin": "2024-01-01T00:00:00.000Z",
                "sites": [
                    {"site": "tmdb", "id": "tv/99999/season/1"},
                    {"site": "bangumi", "id": "50002"},
                ],
            },
            {
                "title": "作品 第一季",
                "begin": "2023-01-01T00:00:00.000Z",
                "sites": [
                    {"site": "tmdb", "id": "tv/99999/season/1"},
                    {"site": "bangumi", "id": "50001"},
                ],
            },
        ]
        bd = self._make_mapping(items)
        assert bd._cache_tmdb_begin.get("tv/99999/season/1") == (
            "2023-01-01T00:00:00.000Z"
        )
        assert bd._cache_tmdb_mapping.get("tv/99999/season/1", "").startswith("作品")

    def test_get_title_by_tmdb_id_with_season(self):
        """季度感知查询：提供 season 时优先返回对应季标题"""
        bd = self._make_mapping(self._items())
        base = bd.get_title_by_tmdb_id("tv/94664")
        assert base is not None
        assert "クール" not in base

        s2 = bd.get_title_by_tmdb_id("tv/94664", season=2)
        assert s2 is not None
        assert "Ⅱ" in s2

        s3 = bd.get_title_by_tmdb_id("tv/94664", season=3)
        assert s3 is not None
        assert "Ⅲ" in s3

    def test_get_title_by_tmdb_id_season_fallback(self):
        """季度不存在时回退到基 key"""
        bd = self._make_mapping(self._items())
        title_s99 = bd.get_title_by_tmdb_id("tv/94664", season=99)
        assert title_s99 is not None
        assert "クール" not in title_s99
        assert title_s99.startswith("無職転生")

    def test_single_episode_tmdb_no_unnecessary_strip(self):
        """单条目的 TMDB 映射保持原标题不变"""
        bd = self._make_mapping(self._items())
        sao = bd.get_title_by_tmdb_id("tv/44832")
        assert sao == "ソードアート・オンライン"


class TestReloadConfigRebuildTmdbMapping:
    """reload_config 清空映射后首次查询懒重建"""

    def test_reload_config_clears_tmdb_mapping(self):
        """配置刷新后 TMDB 标题/日期映射被清空"""
        data = _make_data()
        data._cache_tmdb_mapping = {"tv/old": "旧标题"}
        data._cache_tmdb_begin = {"tv/old": "旧日期"}
        with patch("app.plugins.builtin.bangumi_data.data.config_manager") as mock_cm:
            mock_cm.get.return_value = ""
            data.reload_config()
            assert data._cache_tmdb_mapping == {}
            assert data._cache_tmdb_begin == {}

    def test_get_title_by_tmdb_id_lazy_rebuilds_mapping(self):
        """映射清空后首次查询懒重建标题/日期映射"""
        data = _make_data()
        data._cache_tmdb_mapping = {}
        data._cache_tmdb_begin = {}
        items = [
            {
                "title": "番剧A",
                "begin": "2026-07-17T00:00:00.000Z",
                "sites": [{"site": "tmdb", "id": "tv/12345"}],
            }
        ]
        with patch.object(data, "_parse_data", return_value=items):
            assert data.get_title_by_tmdb_id("tv/12345") == "番剧A"
            assert data.get_begin_by_tmdb_id("tv/12345") == "2026-07-17T00:00:00.000Z"


class TestReloadConfigGranularInvalidation:
    """reload_config 细粒度触发：仅 bangumi-data 专属配置变化才清空缓存"""

    @staticmethod
    def _reload_with(data, mock_cm, **overrides):
        """构造 reload 场景：config_manager.get 返回当前值 + 指定覆盖。"""
        defaults = {
            "bangumi-data.data_url": data.data_url,
            "bangumi-data.local_cache_path": data.local_cache_path,
            "bangumi-data.use_cache": data.use_cache,
            "bangumi-data.cache_ttl_days": data.cache_ttl_days,
            "bangumi-data.http_proxy": data.http_proxy,
            "dev.script_proxy": "",
            "dev.ssl_verify": data.ssl_verify,
            "dev.debug": data.verbose_logging,
        }
        for key, value in overrides.items():
            defaults[key] = value

        def get_side_effect(section, key, fallback=None):
            return defaults.get(f"{section}.{key}", fallback)

        mock_cm.get.side_effect = get_side_effect
        return data

    def test_unrelated_config_change_keeps_cache(self):
        """无关配置（通知/同步等）变化不清空内存缓存与 TMDB 映射"""
        data = _make_data()
        data._data_cache = [{"title": "x"}]
        data._cache_tmdb_mapping = {"tv/1": "旧标题"}
        with patch("app.plugins.builtin.bangumi_data.data.config_manager") as mock_cm:
            self._reload_with(data, mock_cm)  # 全部与旧值一致
            data.reload_config()
        assert data._data_cache == [{"title": "x"}]
        assert data._cache_tmdb_mapping == {"tv/1": "旧标题"}
        assert data._force_redownload is False

    def test_cache_ttl_change_clears_cache(self):
        """cache_ttl_days 变化应清空内存缓存与 TMDB 映射"""
        data = _make_data()
        data._data_cache = [{"title": "x"}]
        data._cache_tmdb_mapping = {"tv/1": "旧标题"}
        with patch("app.plugins.builtin.bangumi_data.data.config_manager") as mock_cm:
            self._reload_with(data, mock_cm, **{"bangumi-data.cache_ttl_days": 30})
            data.reload_config()
        assert data._data_cache is None
        assert data._cache_tmdb_mapping == {}
        assert data._force_redownload is False

    def test_data_url_change_sets_force_redownload(self):
        """data_url 变化应清空缓存并置位强制重下标记"""
        data = _make_data()
        data._data_cache = [{"title": "x"}]
        with patch("app.plugins.builtin.bangumi_data.data.config_manager") as mock_cm:
            self._reload_with(
                data,
                mock_cm,
                **{"bangumi-data.data_url": "https://mirror.example.com/data.json"},
            )
            data.reload_config()
        assert data._data_cache is None
        assert data._force_redownload is True

    def test_invalid_config_types_keep_previous_state(self):
        """重读到非字符串配置值时不覆写已有的数据源与缓存配置"""
        data = _make_data()
        old_url = data.data_url
        old_cache_path = data.local_cache_path
        old_use_cache = data.use_cache
        data._data_cache = [{"title": "x"}]
        with patch("app.plugins.builtin.bangumi_data.data.config_manager") as mock_cm:
            mock_cm.get.return_value = 0
            data.reload_config()
        assert data.data_url == old_url
        assert data.local_cache_path == old_cache_path
        assert data.use_cache == old_use_cache
        assert data._data_cache == [{"title": "x"}]


class TestForceRedownloadOnUrlChange:
    """数据源 URL 变更后 _ensure_fresh_data 应强制重下（mtime+TTL 无法感知）"""

    def test_ensure_fresh_data_downloads_when_forced(self):
        data = _make_data()
        data._force_redownload = True
        with (
            patch.object(data, "_download_data", return_value=True) as mock_dl,
            patch.object(data, "_is_cache_valid", return_value=True),
        ):
            assert data._ensure_fresh_data() is True
        mock_dl.assert_called_once()

    def test_ensure_fresh_data_clears_flag_after_download(self):
        data = _make_data()
        data._force_redownload = True
        with patch.object(data, "_download_data", return_value=True):
            data._ensure_fresh_data()
        assert data._force_redownload is False

    def test_ensure_fresh_data_skips_download_without_flag(self):
        data = _make_data()
        data._force_redownload = False
        with (
            patch.object(data, "_download_data") as mock_dl,
            patch.object(data, "_is_cache_valid", return_value=True),
        ):
            data._ensure_fresh_data()
        mock_dl.assert_not_called()


class TestParseDataSymmetricRebuild:
    """_parse_data 缓存 miss 时对称重建标题索引与 TMDB 映射"""

    def test_parse_data_miss_rebuilds_tmdb_mapping(self, tmp_path):
        data = _make_data()
        data._data_cache = None
        cache_file = tmp_path / "data.json"
        cache_file.write_text(
            json.dumps(
                {
                    "items": [
                        {
                            "title": "番剧A",
                            "begin": "2026-07-17T00:00:00.000Z",
                            "sites": [{"site": "tmdb", "id": "tv/12345"}],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        data.local_cache_path = str(cache_file)
        data.use_cache = True
        with patch.object(data, "_ensure_fresh_data"):
            results = list(data._parse_data())
        assert len(results) == 1
        # 对称重建：解析完成后 TMDB 映射已恢复（无需等首次查询）
        assert data._cache_tmdb_mapping.get("tv/12345") == "番剧A"
        assert data._cache_tmdb_begin.get("tv/12345") == "2026-07-17T00:00:00.000Z"


class TestEnsureTmdbMappingConcurrency:
    """_ensure_tmdb_mapping 双重检查锁防止并发重复构建"""

    def test_concurrent_ensure_builds_once(self):
        data = _make_data()
        data._cache_tmdb_mapping = {}
        data._data_cache = [{"title": "x"}]

        import threading

        barrier = threading.Barrier(4)
        results = []

        def worker():
            barrier.wait()
            results.append(data._ensure_tmdb_mapping())

        def fake_build():
            # 模拟构建完成：填充映射，使其余线程在锁外直接短路
            data._cache_tmdb_mapping["tv/x"] = "x"

        with patch.object(data, "_build_tmdb_mapping", side_effect=fake_build) as mb:
            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        assert mb.call_count == 1
        assert len(results) == 4

    def test_ensure_parses_when_data_cache_empty(self, tmp_path):
        """数据缓存缺失时 _ensure_tmdb_mapping 触发 _parse_data（对称重建）"""
        data = _make_data()
        data._cache_tmdb_mapping = {}
        data._data_cache = None
        cache_file = tmp_path / "data.json"
        cache_file.write_text(
            json.dumps(
                {
                    "items": [
                        {
                            "title": "番剧A",
                            "begin": "2026-07-17T00:00:00.000Z",
                            "sites": [{"site": "tmdb", "id": "tv/12345"}],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        data.local_cache_path = str(cache_file)
        data.use_cache = True
        with patch.object(data, "_ensure_fresh_data"):
            data._ensure_tmdb_mapping()
        # _parse_data 被消费后对称重建已填充映射
        assert data._cache_tmdb_mapping.get("tv/12345") == "番剧A"
        assert data._data_cache is not None


class TestFindBangumiCandidates:
    """find_bangumi_candidates 候选回传测试"""

    def test_empty_title_returns_empty(self):
        """空标题返回空列表"""
        bd = _make_data()
        assert bd.find_bangumi_candidates("") == []

    def test_returns_exact_matches_with_score_1(self):
        """精确匹配候选 score=1.0"""
        bd = _make_data()
        exact_items = [
            (
                {"title": "test", "titleTranslate": {"zh-Hans": ["测试"]}},
                "111",
                "title",
            ),
        ]
        with (
            patch.object(bd, "_scan_candidates", return_value=(exact_items, [], 1)),
            patch.object(bd, "_get_best_matched_title", return_value="测试"),
        ):
            result = bd.find_bangumi_candidates("test")
        assert len(result) == 1
        assert result[0]["id"] == "111"
        assert result[0]["score"] == 1.0
        assert result[0]["source"] == "bangumi_data_exact"

    def test_partial_matches_sorted_by_score_desc(self):
        """部分匹配按 score 降序排列"""
        bd = _make_data()
        partial = [
            ({"title": "a"}, 0.6, "222"),
            ({"title": "b"}, 0.9, "333"),
            ({"title": "c"}, 0.7, "444"),
        ]
        with (
            patch.object(bd, "_scan_candidates", return_value=([], partial, 3)),
            patch.object(bd, "_get_best_matched_title", return_value="x"),
        ):
            result = bd.find_bangumi_candidates("test", limit=5)
        assert len(result) == 3
        assert result[0]["id"] == "333"  # 0.9 最高
        assert result[1]["id"] == "444"  # 0.7
        assert result[2]["id"] == "222"  # 0.6
        assert result[0]["score"] == 0.9

    def test_limit_truncates_result(self):
        """limit 截断候选数量"""
        bd = _make_data()
        exact = [({"title": f"t{i}"}, f"id{i}", "title") for i in range(10)]
        with (
            patch.object(bd, "_scan_candidates", return_value=(exact, [], 10)),
            patch.object(bd, "_get_best_matched_title", return_value="x"),
        ):
            result = bd.find_bangumi_candidates("test", limit=3)
        assert len(result) == 3

    def test_exception_returns_empty(self):
        """扫描异常时返回空列表"""
        bd = _make_data()
        with patch.object(bd, "_scan_candidates", side_effect=RuntimeError("boom")):
            result = bd.find_bangumi_candidates("test")
        assert result == []

    def test_exact_preferred_over_partial(self):
        """精确匹配优先于部分匹配"""
        bd = _make_data()
        exact = [({"title": "exact"}, "111", "title")]
        partial = [({"title": "partial"}, 0.9, "222")]
        with (
            patch.object(bd, "_scan_candidates", return_value=(exact, partial, 2)),
            patch.object(bd, "_get_best_matched_title", return_value="x"),
        ):
            result = bd.find_bangumi_candidates("test", limit=5)
        assert len(result) == 2
        assert result[0]["id"] == "111"  # exact 优先
        assert result[0]["score"] == 1.0
        assert result[1]["id"] == "222"  # partial 次之


# ===== 以下自 test_bangumi_data_comprehensive.py / _internals.py 并入的独有用例 =====


class TestBangumiDataComprehensiveMerged:
    """自 test_bangumi_data_comprehensive.py 并入的强断言用例。"""

    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._preload_data_to_memory")
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._parse_data")
    def test_find_bangumi_id_optimized_date_override(
        self, mock_parse_data, mock_preload
    ):
        """日期择优机制：完全匹配的日期差距过大时，采用日期接近的部分匹配。"""

        data = _make_data()
        mock_parse_data.return_value = [
            {
                "title": "玉响",
                "titleTranslate": {"zh-Hans": ["玉响"]},
                "begin": "2010-11-26",
                "sites": [{"site": "bangumi", "id": "8452"}],
            },
            {
                "title": "たまゆら～hitotose～",
                "titleTranslate": {"zh-Hans": ["玉响～hitotose～", "玉响～1年～"]},
                "begin": "2011-10-03",
                "sites": [{"site": "bangumi", "id": "18605"}],
            },
        ]
        result = data._find_bangumi_id_optimized(
            title="玉响", ori_title="", release_date="2011-10-02", season=1
        )
        assert result is not None
        assert result[0] == "18605"
        assert result[1] == "玉响～hitotose～"
        assert result[2] is True

    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._preload_data_to_memory")
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._parse_data")
    def test_find_bangumi_id_date_override_rejected_by_safety_lock(
        self, mock_parse_data, mock_preload
    ):
        """日期择优的安全校验：日期接近但名称完全不包含时，拒绝采用该匹配条目。"""

        data = _make_data()
        mock_parse_data.return_value = [
            {
                "title": "魔法少女まどか☆マギカ",
                "titleTranslate": {"zh-Hans": ["魔法少女小圆"]},
                "begin": "2011-01-07",
                "sites": [{"site": "bangumi", "id": "10001"}],
            },
            {
                "title": "Fate/kaleid liner プリズマ☆イリヤ",
                "titleTranslate": {"zh-Hans": ["魔法少女伊莉雅"]},
                "begin": "2013-07-13",
                "sites": [{"site": "bangumi", "id": "90009"}],
            },
        ]
        result = data._find_bangumi_id_optimized(
            title="魔法少女小圆", ori_title="", release_date="2013-07-12", season=1
        )
        assert result is not None
        assert result[0] == "10001"
        assert result[1] == "魔法少女小圆"
        assert result[2] is False

    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._preload_data_to_memory")
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._parse_data")
    def test_find_bangumi_id_ori_title_without_zh_hans(
        self, mock_parse_data, mock_preload
    ):
        """条目无简中翻译时，仍可用 ori_title 与日文 title 精确匹配。"""

        data = _make_data()
        mock_parse_data.return_value = [
            {
                "title": "劇場版サンプル映画",
                "begin": "2020-03-15",
                "sites": [{"site": "bangumi", "id": "123456"}],
            },
        ]
        result = data.find_bangumi_id(
            title="某中文片名",
            ori_title="劇場版サンプル映画",
            release_date="2020-03-15",
            season=1,
        )
        assert result is not None
        assert result[0] == "123456"
        assert result[1] == "劇場版サンプル映画"

    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._preload_data_to_memory")
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._parse_data")
    def test_find_bangumi_id_returns_matched_item_as_fourth_element(
        self, mock_parse_data, mock_preload
    ):
        """find_bangumi_id 返回 4 元组：前 3 元素保留原语义，第 4 元素为命中条目本身。

        上游原返回 3 元组 (bangumi_id, matched_title, date_matched)；扩展后新增
        matched_item 供季度可信度判定与下游季节过滤器共用同一证据基。该测试固定这一
        契约：避免后续改动悄悄把第 4 元素改回 None 或错对象（会破坏 is_season_matched_id
        的变体证据基判定），同时确认前 3 元素语义未因扩展而漂移。
        """

        data = _make_data()
        item = {
            "title": "劇場版サンプル映画",
            "begin": "2020-03-15",
            "sites": [{"site": "bangumi", "id": "123456"}],
        }
        mock_parse_data.return_value = [item]
        result = data.find_bangumi_id(
            title="某中文片名",
            ori_title="劇場版サンプル映画",
            release_date="2020-03-15",
            season=1,
        )
        assert result is not None
        assert len(result) == 4
        bangumi_id, matched_title, date_matched, matched_item = result
        assert bangumi_id == "123456"
        assert matched_title == "劇場版サンプル映画"
        assert isinstance(date_matched, bool)
        assert matched_item is not None
        assert matched_item.get("title") == "劇場版サンプル映画"
        assert matched_item.get("sites") == [{"site": "bangumi", "id": "123456"}]

    def test_calculate_match_score(self):
        """计算匹配分数返回数值。"""

        data = _make_data()
        item = {"name": "Test", "name_cn": "测试"}
        result = data._calculate_match_score(item, "测试", "Test")
        assert isinstance(result, (int, float))


def _truncation_rezero_dataset():
    """构造 Re:Zero 风格数据集：S1 完全匹配 + 10 个干扰部分匹配 + 正确季置末。"""
    search_title = "Re:从零开始的异世界生活"
    items = [
        {
            "title": search_title,
            "titleTranslate": {"zh-Hans": [search_title]},
            "begin": "2016-04-03",
            "sites": [{"site": "bangumi", "id": "140001"}],
        }
    ]
    decoy_begins = [
        "2016-07-06",
        "2018-10-09",
        "2019-06-25",
        "2020-01-01",
        "2021-03-15",
        "2022-07-20",
        "2023-09-10",
        "2024-04-01",
        "2024-10-05",
        "2025-12-12",
    ]
    for i, begin in enumerate(decoy_begins, start=2):
        title = f"{search_title} 第{i}季"
        items.append(
            {
                "title": title,
                "titleTranslate": {"zh-Hans": [title]},
                "begin": begin,
                "sites": [{"site": "bangumi", "id": f"20000{i}"}],
            }
        )
    items.append(
        {
            "title": f"{search_title} 第四季 夺还篇",
            "titleTranslate": {"zh-Hans": [f"{search_title} 第四季 夺还篇"]},
            "begin": "2026-07-20",
            "sites": [{"site": "bangumi", "id": "633836"}],
        }
    )
    return items


def _truncation_all_partial_dataset():
    """构造无完全匹配的数据集，用于验证无 release_date 时仍按 10 截断。"""
    search_title = "Re:从零开始的异世界生活"
    items = []
    for i in range(11):
        title = f"{search_title} 第{i + 1}季"
        items.append(
            {
                "title": title,
                "titleTranslate": {"zh-Hans": [title]},
                "begin": "2020-01-01",
                "sites": [{"site": "bangumi", "id": f"30000{i}"}],
            }
        )
    return items


class TestPartialMatchScanTruncation:
    """部分匹配扫描截断修复：带 release_date 时保留全部候选供日期择优。"""

    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._preload_data_to_memory")
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._parse_data")
    def test_release_date_keeps_late_correct_season(self, mock_parse, mock_preload):
        """带 release_date 时，排在扫描末位的正确季应进入部分匹配池（11 个）。"""
        data = _make_data()
        mock_parse.return_value = _truncation_rezero_dataset()

        exact, partial, _ = data._scan_candidates(
            "Re:从零开始的异世界生活", "", "2026-08-18"
        )

        ids = [bid for _, _, bid in partial]
        assert "633836" in ids
        # S1 为完全匹配进入 exact，部分匹配池含 10 个干扰 + 正确季共 11 个
        assert len(partial) == 11

    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._preload_data_to_memory")
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._parse_data")
    def test_no_release_date_still_caps_at_ten(self, mock_parse, mock_preload):
        """无 release_date 时仍按 10 截断，避免线性扫描性能回归。"""
        data = _make_data()
        mock_parse.return_value = _truncation_all_partial_dataset()

        # release_date 传 None 属刻意覆盖：验证无日期时仍截断，cast 绕过静态类型
        _, partial, _ = data._scan_candidates(
            "Re:从零开始的异世界生活", "", cast(Any, None)
        )

        assert len(partial) == 10
        # 第 11 个（id 300010）应被截断
        ids = [bid for _, _, bid in partial]
        assert "300010" not in ids

    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._preload_data_to_memory")
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._parse_data")
    def test_rezero_s04_selects_season4_recapture(self, mock_parse, mock_preload):
        """Re:Zero S04 经日期择优应命中第四季 夺还篇（633836）而非第一季。"""
        data = _make_data()
        mock_parse.return_value = _truncation_rezero_dataset()
        with patch.object(data, "_title_index", {}):
            result = data._find_bangumi_id_optimized(
                title="Re:从零开始的异世界生活",
                ori_title="",
                release_date="2026-08-18",
                season=1,
            )

        assert result is not None
        assert result[0] == "633836"
        assert result[2] is True


class TestBangumiDataDateOptimalTamayura:
    """日期择优的候选筛选：同名前传抢占正片（玉响 S01E03）。

    玉响 2010-11-26 开播的前传（8452）与 2011-10-03 开播的正片
    ～hitotose～（18605）共享「玉响」译名；同期播出的 ましろ色シンフォニー
    （12557）仅晚一天开播，是最容易被误当作正片的干扰项。
    """

    PREQUEL_ID = "8452"
    HITOTOSE_ID = "18605"
    DISTRACTOR_ID = "12557"
    RELEASE = "2011-10-16"

    @classmethod
    def _dataset(cls):
        return [
            {
                "title": "たまゆら",
                "titleTranslate": {"zh-Hans": ["玉响"]},
                "begin": "2010-11-26",
                "sites": [{"site": "bangumi", "id": cls.PREQUEL_ID}],
            },
            {
                "title": "たまゆら～hitotose～",
                "titleTranslate": {
                    "zh-Hans": ["玉响～hitotose～", "幸福光斑", "玉响～1年～"]
                },
                "begin": "2011-10-03",
                "sites": [{"site": "bangumi", "id": cls.HITOTOSE_ID}],
            },
            {
                "title": "ましろ色シンフォニー -The color of lovers-",
                "titleTranslate": {"zh-Hans": ["纯白交响曲"]},
                "begin": "2011-10-04",
                "sites": [{"site": "bangumi", "id": cls.DISTRACTOR_ID}],
            },
        ]

    @classmethod
    def _candidate(cls, begin, title, zh_titles, score, bangumi_id):
        """构造一个部分匹配候选（与 _scan_candidates 的输出结构一致）"""
        return (
            {
                "title": title,
                "titleTranslate": {"zh-Hans": list(zh_titles)},
                "begin": begin,
            },
            score,
            bangumi_id,
        )

    @classmethod
    def _distractor_candidate(cls, begin="2011-10-04", score=0.55):
        return cls._candidate(
            begin,
            "ましろ色シンフォニー -The color of lovers-",
            ["纯白交响曲"],
            score,
            cls.DISTRACTOR_ID,
        )

    @classmethod
    def _hitotose_candidate(cls, begin="2011-10-03", score=0.9):
        return cls._candidate(
            begin,
            "たまゆら～hitotose～",
            ["玉响～hitotose～", "玉响～1年～"],
            score,
            cls.HITOTOSE_ID,
        )

    def _select(self, data, partial):
        """以玉响前传为唯一完全匹配，驱动日期择优选择"""
        exact = [
            (
                {
                    "title": "たまゆら",
                    "titleTranslate": {"zh-Hans": ["玉响"]},
                    "begin": "2010-11-26",
                },
                self.PREQUEL_ID,
                "zh-hans",
            )
        ]
        return data._select_from_exact_matches("玉响", exact, partial, self.RELEASE, 1)

    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._preload_data_to_memory")
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._parse_data")
    def test_blank_ori_title_earns_no_containment_bonus(self, mock_parse, mock_preload):
        """空白原标题按缺失处理：名称含空格的无关条目不得因此获得包含判定加分。"""
        data = _make_data()
        mock_parse.return_value = self._dataset()
        distractor = mock_parse.return_value[2]

        # ましろ色シンフォニー 的日文名含空格，空白原标题会命中「原标题被包含于条目名」
        assert " " in distractor["title"]
        blank = data._calculate_match_score(distractor, "玉响", " ", self.RELEASE)
        # ori_title 传 None 属刻意覆盖（空/缺失原标题），cast 绕过静态类型
        absent = data._calculate_match_score(
            distractor, "玉响", cast(Any, None), self.RELEASE
        )

        assert blank == absent
        assert blank < 0.4

    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._preload_data_to_memory")
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._parse_data")
    def test_emby_blank_ori_title_hits_hitotose(self, mock_parse, mock_preload):
        """Emby 传入空白原标题时，仍应命中正片 ～hitotose～（18605）。"""
        data = _make_data()
        mock_parse.return_value = self._dataset()
        with patch.object(data, "_title_index", {}):
            result = data._find_bangumi_id_optimized(
                title="玉响", ori_title=" ", release_date=self.RELEASE, season=1
            )

        assert result is not None
        assert result[0] == self.HITOTOSE_ID
        assert result[2] is True

    def test_date_override_skips_closest_rejected_candidate(self):
        """日期最近的候选未通过安全校验时，继续校验其余候选而非整体放弃。"""
        data = _make_data()
        partial = [
            self._distractor_candidate(),  # 2011-10-04，日期更近但名称无关
            self._hitotose_candidate(),  # 2011-10-03，名称相关
        ]

        result = self._select(data, partial)

        assert result is not None
        assert result[0] == self.HITOTOSE_ID
        assert result[2] is True

    def test_date_override_falls_back_when_all_rejected(self):
        """所有候选均未通过安全校验时，回落到日期最远的完全匹配。"""
        data = _make_data()
        partial = [self._distractor_candidate()]

        result = self._select(data, partial)

        assert result is not None
        assert result[0] == self.PREQUEL_ID
        assert result[2] is False

    def test_date_override_ignores_candidates_beyond_90_days(self):
        """日期误差超过 90 天的候选不参与日期择优。"""
        data = _make_data()
        partial = [self._hitotose_candidate(begin="2011-04-03")]

        result = self._select(data, partial)

        assert result is not None
        assert result[0] == self.PREQUEL_ID
        assert result[2] is False

    def test_date_override_picks_nearest_qualified_candidate(self):
        """多个候选均通过安全校验时，采纳日期最近的那一个。"""
        data = _make_data()
        partial = [
            self._candidate("2011-10-10", "たまゆら OVA", ["玉响 OVA"], 0.9, "99001"),
            self._hitotose_candidate(),  # 2011-10-03
        ]

        result = self._select(data, partial)

        assert result is not None
        assert result[0] == "99001"
        assert result[2] is True

    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._preload_data_to_memory")
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._parse_data")
    def test_date_override_unchanged_when_archive_enabled(
        self, mock_parse, mock_preload
    ):
        """Archive 启用不改变 bangumi-data 的日期择优结果。

        Archive 仅在 BangumiDataStep 未命中时作为 API 搜索短路，本例
        BangumiDataStep 已命中，故开/关 Archive 走相同的日期择优逻辑。
        """
        data = _make_data()
        mock_parse.return_value = self._dataset()
        # _archive 由运行期注入（非类声明属性），用 cast(Any) 赋值避免静态类型误报
        archive_mock = MagicMock()
        cast(Any, data)._archive = archive_mock
        archive_mock.enabled = True
        with patch.object(data, "_title_index", {}):
            result = data._find_bangumi_id_optimized(
                title="玉响", ori_title=" ", release_date=self.RELEASE, season=1
            )

        assert result is not None
        assert result[0] == self.HITOTOSE_ID
        assert result[2] is True

    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._preload_data_to_memory")
    @patch("app.plugins.builtin.bangumi_data.data.BangumiData._parse_data")
    def test_title_index_exact_match_picks_nearest_by_date(
        self, mock_parse, mock_preload
    ):
        """索引命中路径按日期差选取最近条目，独立于日期择优逻辑（trakt 路径）。

        trakt 经 tmdb 回查得到 bangumi 标题后由 _try_exact_match 经标题索引
        O(1) 命中并直接返回，不经过 _select_from_exact_matches，故本次改动
        对其无影响。
        """
        data = _make_data()
        prequel = {
            "title": "たまゆら",
            "titleTranslate": {"zh-Hans": ["玉响"]},
            "begin": "2010-11-26",
            "sites": [{"site": "bangumi", "id": self.PREQUEL_ID}],
        }
        hitotose = {
            "title": "たまゆら～hitotose～",
            "titleTranslate": {"zh-Hans": ["玉响～hitotose～"]},
            "begin": "2011-10-03",
            "sites": [{"site": "bangumi", "id": self.HITOTOSE_ID}],
        }
        data._title_index = {"玉响": [prequel, hitotose]}
        # ori_title 传 None 属刻意覆盖，cast 绕过静态类型
        result = data._try_exact_match("玉响", cast(Any, None), self.RELEASE, "")

        assert result is not None
        assert result[0] == self.HITOTOSE_ID
        assert result[2] is True

    def test_upstream_single_candidate_logic_selects_prequel_here(self):
        """对照（实现前）：「仅考察日期最近单个候选」策略在此场景回落前传（错误）。

        复刻旧逻辑用于对照：取日期最近的单个部分匹配做安全校验，未通过则放弃
        整个日期择优并回落到日期最远的完全匹配。玉响场景中最近的候选是同期播出
        的无关番剧 ましろ色シンフォニー，安全校验必然失败，旧逻辑因此放弃正片。
        """
        data = _make_data()
        exact = [
            (
                {
                    "title": "たまゆら",
                    "titleTranslate": {"zh-Hans": ["玉响"]},
                    "begin": "2010-11-26",
                },
                self.PREQUEL_ID,
                "zh-hans",
            )
        ]
        partial = [self._distractor_candidate(), self._hitotose_candidate()]

        # 复刻旧逻辑：仅取日期最近的单个部分匹配
        nearest = min(
            partial,
            key=lambda c: data._date_diff(c[0].get("begin", ""), self.RELEASE),
        )
        names = [nearest[0].get("title", "")] + data._get_zh_hans_titles(nearest[0])
        safe = (
            nearest[1] >= 0.8
            or any("玉响" in n for n in names)
            or any(data._check_key_characters("玉响", n) for n in names)
        )
        # 旧逻辑：安全校验未通过则放弃日期择优，回落日期最远的完全匹配
        result = exact[0][1] if not safe else nearest[1]

        assert result == self.PREQUEL_ID


class TestBangumiDataCacheHelpersMerged:
    """自 test_bangumi_data_internals.py 并入的缓存/下载边界用例。"""

    def test_is_cache_valid_false_when_missing(self):
        from unittest.mock import patch

        data = _make_data()
        with patch("os.path.exists", return_value=False):
            assert data._is_cache_valid() is False

    def test_is_cache_valid_false_on_mtime_error(self):
        from unittest.mock import patch

        data = _make_data()
        with patch("os.path.exists", return_value=True):
            with patch("os.path.getmtime", side_effect=OSError("no mtime")):
                assert data._is_cache_valid() is False

    def test_download_data_returns_false_on_request_failure(self):
        from unittest.mock import patch

        import httpx

        data = _make_data()
        with patch(
            "app.plugins.builtin.bangumi_data.data._request_with_retry",
            side_effect=httpx.HTTPError("fail"),
        ):
            assert data._download_data() is False


@patch("app.plugins.builtin.bangumi_data.data.time.sleep")
@patch("app.plugins.builtin.bangumi_data.data.httpx.Client")
def test_module_request_with_retry_raises_after_exhausted(mock_client_cls, _sleep):

    import httpx
    import pytest

    from app.plugins.builtin.bangumi_data import data as bangumi_data

    mock_client = mock_client_cls.return_value
    mock_client.request.side_effect = httpx.ConnectError("down")
    with pytest.raises(httpx.ConnectError):
        bangumi_data._request_with_retry(
            "https://example.test/data.json", max_retries=1, ssl_verify=True
        )
    assert mock_client.request.call_count == 2


@patch("app.plugins.builtin.bangumi_data.data.time.sleep")
@patch("app.plugins.builtin.bangumi_data.data.httpx.Client")
def test_module_request_with_retry_connection_error_then_success(
    mock_client_cls, _sleep
):
    from unittest.mock import MagicMock

    import httpx

    from app.plugins.builtin.bangumi_data import data as bangumi_data

    ok = MagicMock()
    ok.status_code = 200
    ok.raise_for_status = MagicMock()
    ok.elapsed.total_seconds.return_value = 0.01
    ok.headers = {}
    ok.text = ""
    mock_client = mock_client_cls.return_value
    mock_client.request.side_effect = [httpx.ConnectError("down"), ok]
    out = bangumi_data._request_with_retry(
        "https://example.test/retry.json", max_retries=2, ssl_verify=True
    )
    assert out.status_code == 200
    assert mock_client.request.call_count == 2


@patch("app.plugins.builtin.bangumi_data.data.time.sleep")
@patch("app.plugins.builtin.bangumi_data.data.httpx.Client")
def test_module_request_with_retry_ssl_verify_false_sets_warnings(
    mock_client_cls, _sleep
):
    from unittest.mock import MagicMock

    from app.plugins.builtin.bangumi_data import data as bangumi_data

    ok = MagicMock()
    ok.status_code = 200
    ok.raise_for_status = MagicMock()
    ok.elapsed.total_seconds.return_value = 0.01
    ok.headers = {}
    ok.text = ""
    mock_client = mock_client_cls.return_value
    mock_client.request.return_value = ok
    bangumi_data._request_with_retry(
        "https://example.test/x", max_retries=0, ssl_verify=False
    )
    mock_client_cls.assert_called_once()


# ----- P1：日期解析记忆化 / 候选出参（见 CONTRACT-AND-PERF.md 1.4）-----


class TestDateParseMemoization:
    """日期解析记忆化后语义必须与原实现一致

    原实现对每条候选都重新 strptime 两次（占全表扫描 ~78% 耗时）；
    记忆化只消除常量上的重复解析，不应改变任何返回值。
    """

    def test_repeated_calls_consistent(self):
        bd = _make_data()
        first = bd._date_diff("2024-01-01", "2024-03-01")
        assert first == 60
        for _ in range(3):
            assert bd._date_diff("2024-01-01", "2024-03-01") == first

    def test_invalid_then_valid(self):
        """缓存命中与未命中混合时结果不变"""
        bd = _make_data()
        assert bd._date_diff("2024-01-01", "2024-01-10") == 9
        assert bd._date_diff("invalid", "2024-01-01") == 999999
        assert bd._date_diff("2024-01-01", "2024-01-10") == 9

    def test_non_string_inputs(self):
        """None / 空串：与原实现一致返回 999999，不抛异常"""
        bd = _make_data()
        assert bd._date_diff(None, "2024-01-01") == 999999
        assert bd._date_diff("", "2024-01-01") == 999999
        assert bd._date_diff("2024-01-01", None) == 999999

    def test_is_date_close_after_memoization(self):
        bd = _make_data()
        assert bd._is_date_close("2024-01-01", "2024-01-30", max_days=60) is True
        assert bd._is_date_close("2024-01-01", "2024-06-01", max_days=60) is False


class TestFindBangumiIdCandidatesOut:
    """candidates_out 出参与 find_bangumi_candidates 等价

    未命中时 BangumiDataStep 直接复用该出参回传 trace，
    因此其内容必须与单独调用 find_bangumi_candidates 完全一致。
    """

    @staticmethod
    def _fixture():
        bd = _make_data()
        bd._title_index = {}
        exact = [
            (
                {"title": "test", "titleTranslate": {"zh-Hans": ["测试"]}},
                "111",
                "title",
            ),
        ]
        partial = [({"title": "b"}, 0.9, "333"), ({"title": "a"}, 0.6, "222")]
        return bd, exact, partial

    def test_equivalent_to_find_bangumi_candidates(self):
        bd, exact, partial = self._fixture()
        with (
            patch.object(bd, "_scan_candidates", return_value=(exact, partial, 3)),
            patch.object(bd, "_get_best_matched_title", return_value="测试"),
        ):
            out = []
            bd.find_bangumi_id("test", candidates_out=out)
            expected = bd.find_bangumi_candidates("test", limit=5)
        assert out == expected

    def test_does_not_change_match_result(self):
        """带与不带 candidates_out 应返回相同的匹配结果"""
        bd, exact, partial = self._fixture()
        with (
            patch.object(bd, "_scan_candidates", return_value=(exact, partial, 3)),
            patch.object(bd, "_get_best_matched_title", return_value="测试"),
        ):
            r1 = bd.find_bangumi_id("test")
        with (
            patch.object(bd, "_scan_candidates", return_value=(exact, partial, 3)),
            patch.object(bd, "_get_best_matched_title", return_value="测试"),
        ):
            out = []
            r2 = bd.find_bangumi_id("test", candidates_out=out)
        assert r1 == r2

    def test_written_on_miss(self):
        """未命中时也必须写入（可能为空列表），供 step 直接复用"""
        bd = _make_data()
        bd._title_index = {}
        with (
            patch.object(bd, "_scan_candidates", return_value=([], [], 0)),
            patch.object(bd, "_get_best_matched_title", return_value=""),
        ):
            out = []
            result = bd.find_bangumi_id("不存在的番剧", candidates_out=out)
        assert result is None
        assert out == []

    def test_not_written_on_exact_index_hit(self):
        """精确索引命中不触发扫描，出参保持为空（命中时无需候选）"""
        bd = _make_data()
        bd._title_index = {
            "标题": [
                {
                    "title": "标题",
                    "begin": "2024-01-15",
                    "sites": [{"site": "bangumi", "id": "100"}],
                }
            ]
        }
        out = []
        result = bd.find_bangumi_id(
            "标题", release_date="2024-01-16", candidates_out=out
        )
        assert result is not None
        assert out == []


class TestCollectCandidatesDedup:
    """候选列表按 bangumi id 去重

    bangumi-data 里同一个 subject 可能有两条记录（原文一条 + 中文名一条，
    或两条重复登记），它们共享同一个 id。不去重时同一条目会占掉多个 top-5
    名额（实测 Fate/strange Fake 的 5 个位置里 2 个是 443831）。
    """

    @staticmethod
    def _item(title: str) -> dict[str, Any]:
        return {"title": title, "begin": "2020-01-01"}

    def test_same_id_appears_once(self):
        data = _make_data()
        cands = data._collect_candidates(
            [
                (self._item("銀の守墓り"), "173850", "exact"),
                (self._item("银之守墓人"), "173850", "exact"),
            ],
            [],
            limit=5,
        )
        assert [c["id"] for c in cands] == ["173850"]

    def test_dedup_does_not_shrink_final_limit(self):
        """去重腾出的名额要由部分匹配补上，而不是提前 return"""
        data = _make_data()
        exact = [
            (self._item("甲"), "1", "exact"),
            (self._item("甲-重复"), "1", "exact"),
            (self._item("乙"), "2", "exact"),
            (self._item("丙"), "3", "exact"),
            (self._item("丁"), "4", "exact"),
        ]
        partial = [(self._item("戊"), 0.9, "5")]
        cands = data._collect_candidates(exact, partial, limit=5)
        assert [c["id"] for c in cands] == ["1", "2", "3", "4", "5"]

    def test_partial_dedup_keeps_highest_score(self):
        """部分匹配按分数降序，去重保留首个 = 最高分那条"""
        data = _make_data()
        cands = data._collect_candidates(
            [],
            [(self._item("低分"), 0.6, "9"), (self._item("高分"), 0.95, "9")],
            limit=5,
        )
        assert len(cands) == 1
        assert cands[0]["score"] == 0.95
        assert cands[0]["name"] == "高分"


class TestBuildFixtureItems:
    """离线夹具必须保留同 id 的全部记录

    旧实现 ``{_bgm_id(it): it}`` 一个 id 只留最后一条，会把「中文名那条」
    整条丢掉；媒体库的请求标题常常正是被丢掉的那一半。
    """

    @staticmethod
    def _module():
        import importlib.util
        from pathlib import Path

        path = Path(__file__).resolve().parents[2] / "scripts" / "gen_golden_cases.py"
        spec = importlib.util.spec_from_file_location("gen_golden_cases_ut", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_same_id_keeps_both_language_records(self):
        items = [
            {
                "title": "銀の守墓り",
                "titleTranslate": {"zh-Hans": ["银之守墓人"]},
                "begin": "2017-04-01",
                "sites": [{"site": "bangumi", "id": "173850"}],
            },
            {
                "title": "银之守墓人",
                "begin": "2017-04-01",
                "sites": [{"site": "bangumi", "id": "173850"}],
            },
            {
                "title": "无关干扰",
                "begin": "2019-01-01",
                "sites": [{"site": "bangumi", "id": "999"}],
            },
        ]
        cases = [
            {
                "input": {"title": "银之守墓人"},
                "oracle": {"subject_id": "173850", "alt_ids": []},
            }
        ]
        fixture, n = self._module().build_fixture_items(items, cases, k=1)
        titles = [it["title"] for it in fixture]
        assert n == len(fixture)
        assert "銀の守墓り" in titles
        assert "银之守墓人" in titles
        assert titles.count("銀の守墓り") == 1


class TestOriginalTitlePriority:
    """请求**原名**与候选原名逐字相同时，优先于 media_type 旁证

    L1-S4_无日期-039（Candy☆Boy）的实际数据：95419 的 title 与请求原名逐字
    相等，但它的 zh-Hans 别名是 ``Candy☆Boy OVA``；2829 的 title 是大小写
    不同的 ``Candy boy``，别名恰好就是请求名。media_type 择优只从别名里找
    类型词，于是把 95419 判成 OVA、改选了**另一部作品** 2829。

    结论：媒体库给的原名与条目原名逐字一致，比「别名里含 OVA / 剧场版」这种
    旁证更硬。但只认 ori_title —— title 常常是中文名，它命中候选的原文标题只
    说明「这个名字被当成原名登记了」，不足以推翻类型识别。
    """

    OVA_ID = "95419"
    TV_ID = "2829"

    @staticmethod
    def _data():
        data = _make_data()
        data._title_index = {
            "Candy☆Boy": [
                {
                    "title": "Candy☆Boy",
                    "titleTranslate": {"zh-Hans": ["Candy☆Boy OVA"]},
                    "begin": "2007-11-22",
                    "sites": [{"site": "bangumi", "id": "95419"}],
                },
                {
                    "title": "Candy boy",
                    "titleTranslate": {"zh-Hans": ["Candy☆Boy", "糖果男孩"]},
                    "begin": "2008-05-02",
                    "sites": [{"site": "bangumi", "id": "2829"}],
                },
            ]
        }
        return data

    def test_original_title_exact_wins_over_media_type(self):
        data = self._data()
        result = data._try_exact_match(
            "Candy☆Boy", "Candy☆Boy", "", media_type="episode"
        )
        assert result is not None
        assert result[0] == self.OVA_ID

    def test_no_ori_title_keeps_media_type_decision(self):
        """没有原名信号时行为不变：media_type 择优仍是唯一依据"""
        data = self._data()
        result = data._try_exact_match("Candy☆Boy", "", "", media_type="episode")
        assert result is not None
        assert result[0] == self.TV_ID


class TestExactIndexUsesSharedDateDiff:
    """O(1) 标题索引路径的日期比较必须走 ``_date_diff``

    历史实现里索引路径自带一份 ``abs((d1 - d2).days)``，与线性扫描路径的
    ``_date_diff`` 构成两套口径。重复代码本身无害，问题是**分叉**：任何日期
    语义调整只要落在 ``_date_diff`` 里，索引路径就会静默绕过 —— 实测
    ``MFゴースト`` 在索引路径按首播日 400 天否决、在扫描路径按外推 288 天通过，
    同一请求在同一次调用里得到两种答案。
    """

    @staticmethod
    def _data(begin: str):
        data = _make_data()
        data._title_index = {
            "某番": [
                {
                    "title": "某番",
                    "begin": begin,
                    "sites": [{"site": "bangumi", "id": "1"}],
                }
            ]
        }
        return data

    def test_index_path_skips_when_date_diff_says_too_far(self):
        data = self._data("2000-01-01")
        result = data._try_exact_match("某番", None, "2010-01-01", "", 1, "某番")
        assert result is None

    def test_index_path_honours_overridden_date_diff(self):
        """把 _date_diff 改成 0 后必须命中 —— 否则说明索引路径没走它"""
        data = self._data("2000-01-01")
        data._date_diff = lambda date1, date2: 0
        result = data._try_exact_match("某番", None, "2010-01-01", "", 1, "某番")
        assert result is not None
        assert result[0] == "1"
        assert result[2] is True
