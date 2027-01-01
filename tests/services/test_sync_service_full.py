"""
同步服务完整流程 HTTP Mock 测试
使用 responses 和 mock 测试完整的同步流程
"""

from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from app.models.sync import CustomItem
from app.plugins.builtin.bangumi_archive.api_shortcut import ShortcutResult
from app.services.mapping_service import mapping_service
from app.services.sync_service import SyncService
from app.services.sync_service.match_trace import MatchTrace


@pytest.fixture
def mock_config():
    """创建模拟的 config"""
    with patch("app.services.sync_service.config_manager") as mock_cm:
        # 使用 side_effect 根据不同参数返回不同值
        def get_side_effect(section, key, fallback=None):
            if section == "sync" and key == "mode":
                return "single"
            elif section == "sync" and key == "blocked_keywords":
                return ""
            elif section == "sync" and key == "movie_mark_subject_completed":
                return True
            elif section == "sync" and key == "movie_playback_start_mark_watching":
                return True
            return fallback

        mock_cm.get.side_effect = get_side_effect
        mock_cm.get_single_mode_media_usernames.return_value = ["testuser"]
        mock_cm.get_user_mappings.return_value = {}
        mock_cm.get_bangumi_configs.return_value = {}

        with (
            patch(
                "app.core.accounts.list_bangumi_accounts",
                return_value=[{"section_name": "bangumi"}],
            ),
            patch(
                "app.core.accounts.get_single_mode_media_usernames",
                return_value=["testuser"],
            ),
        ):
            yield mock_cm


@pytest.fixture
def mock_database():
    """创建模拟的 database"""
    with patch("app.services.sync_service.database_manager") as mock_db:
        mock_db.log_sync_record.return_value = None
        yield mock_db


@pytest.fixture
def mock_bangumi_api():
    """创建模拟的 BangumiApi"""
    with patch("app.services.sync_service.BangumiApi") as mock_api:
        mock_instance = MagicMock()

        # 阶段五：ArchiveShortcutStep 检查 bgm._archive.enabled，
        # MagicMock 属性默认 truthy 会导致 archive 短路返回 MagicMock 数据。
        # API 命中测试需显式禁用 archive 短路，让 APISearchStep 正常走 bgm_search()。
        mock_instance._archive.enabled = False

        # Mock search 方法
        mock_instance.search.return_value = [
            {"id": 123, "name": "Test Anime", "name_cn": "测试动画"}
        ]

        # Mock bgm_search 方法（_find_subject_id 阶段3 调用）
        mock_instance.bgm_search.return_value = [
            {
                "id": 123,
                "name": "Test Anime",
                "name_cn": "测试动画",
                "platform": "TV",
                "date": "2024-01-01",
            }
        ]

        # Mock get_subject 方法
        mock_instance.get_subject.return_value = {
            "id": 123,
            "name": "Test Anime",
            "name_cn": "测试动画",
            "type": 2,
            "eps": 12,
            "platform": "TV",
        }

        # Mock get_episodes 方法
        mock_instance.get_episodes.return_value = {
            "data": [
                {"id": 1, "ep": 1, "sort": 1, "name": "第1话"},
                {"id": 2, "ep": 2, "sort": 2, "name": "第2话"},
            ],
            "total": 2,
        }

        # Mock get_related_subjects 方法
        mock_instance.get_related_subjects.return_value = []

        # Mock mark_episode_watched 方法
        mock_instance.mark_episode_watched.return_value = 1
        mock_instance.ensure_subject_watching.return_value = 1

        mock_instance.get_target_season_episode_id.return_value = (123, 1)
        mock_instance.get_movie_main_episode_id.return_value = ("123", 1)
        # 剧场版条目标「看过」前会查询收藏；默认非「看过」以便断言会调用 change_collection_state
        mock_instance.get_subject_collection.return_value = {}

        mock_api.return_value = mock_instance
        yield mock_api


def test_sync_custom_item_success(mock_config, mock_database, mock_bangumi_api):
    """测试成功同步自定义项目"""
    service = SyncService()

    # 创建测试数据
    item = CustomItem(
        user_name="testuser",
        title="Test Anime",
        ori_title="Test Anime",
        season=1,
        episode=1,
        media_type="episode",
        release_date="2024-01-01",
    )

    # Mock get_bangumi_config_for_user
    with patch.object(
        service,
        "_get_bangumi_config_for_user",
        return_value={
            "username": "testuser",
            "access_token": "test_token",
            "private": True,
        },
    ):
        result = service.sync_custom_item(item, "custom")

    assert result.status == "success"
    assert result.message == "已标记为看过"


def test_sync_custom_item_episode_not_found(mock_config, mock_database):
    """测试同步 - 剧集未找到"""
    service = SyncService()

    with patch("app.services.sync_service.BangumiApi") as mock_api:
        mock_instance = MagicMock()
        mock_instance._archive.enabled = False
        mock_instance.bgm_search.return_value = [{"id": 123, "name": "Test"}]
        mock_instance.get_target_season_episode_id.return_value = (None, None)
        # 关联季条目链回退也返回 None（不命中），走原有 error 分支
        mock_instance.find_episode_across_seasons.return_value = None
        mock_api.return_value = mock_instance

        item = CustomItem(
            user_name="testuser",
            title="Test Anime",
            ori_title="",
            season=1,
            episode=999,  # 不存在的集数
            media_type="episode",
            release_date="2024-01-01",
        )

        with patch.object(
            service,
            "_get_bangumi_config_for_user",
            return_value={
                "username": "testuser",
                "access_token": "test_token",
                "private": True,
            },
        ):
            with patch(
                "app.services.sync_service.notification_service.notify"
            ) as mock_notify:
                result = service.sync_custom_item(item, "custom")

        assert result.status == "error"
        assert "剧集" in result.message
        # 集数不存在时不应先发"已找到"通知（避免矛盾通知序列）
        found_calls = [
            c for c in mock_notify.call_args_list if c.args[0] == "bangumi_id_found"
        ]
        assert found_calls == []


def test_sync_custom_item_already_watched(mock_config, mock_database):
    """测试同步 - 已经看过"""
    service = SyncService()

    with patch("app.services.sync_service.BangumiApi") as mock_api:
        mock_instance = MagicMock()
        mock_instance._archive.enabled = False
        mock_instance.bgm_search.return_value = [{"id": 123, "name": "Test"}]
        mock_instance.get_target_season_episode_id.return_value = (123, 1)
        mock_instance.mark_episode_watched.return_value = 0  # 已看过
        mock_api.return_value = mock_instance

        item = CustomItem(
            user_name="testuser",
            title="Test Anime",
            ori_title="",
            season=1,
            episode=1,
            media_type="episode",
            release_date="2024-01-01",
        )

        with patch.object(
            service,
            "_get_bangumi_config_for_user",
            return_value={
                "username": "testuser",
                "access_token": "test_token",
                "private": True,
            },
        ):
            with patch(
                "app.services.sync_service.notification_service.notify"
            ) as mock_notify:
                result = service.sync_custom_item(item, "custom")

        assert result.status == "success"
        assert "已看过" in result.message
        # bangumi_id_found 使用集数解析后的条目 ID（resolve 成功后发送，结果链产物为字符串）
        found_calls = [
            c for c in mock_notify.call_args_list if c.args[0] == "bangumi_id_found"
        ]
        assert len(found_calls) == 1
        assert found_calls[0].kwargs["subject_id"] == "123"


def test_sync_custom_item_add_collection(mock_config, mock_database):
    """测试同步 - 添加收藏"""
    service = SyncService()

    with patch("app.services.sync_service.BangumiApi") as mock_api:
        mock_instance = MagicMock()
        mock_instance._archive.enabled = False
        mock_instance.bgm_search.return_value = [{"id": 123, "name": "Test"}]
        mock_instance.get_target_season_episode_id.return_value = (123, 1)
        mock_instance.mark_episode_watched.return_value = 2  # 添加收藏
        mock_api.return_value = mock_instance

        item = CustomItem(
            user_name="testuser",
            title="Test Anime",
            ori_title="",
            season=1,
            episode=1,
            media_type="episode",
            release_date="2024-01-01",
        )

        with patch.object(
            service,
            "_get_bangumi_config_for_user",
            return_value={
                "username": "testuser",
                "access_token": "test_token",
                "private": True,
            },
        ):
            result = service.sync_custom_item(item, "custom")

        assert result.status == "success"
        assert "添加" in result.message


def test_sync_custom_item_movie_skips_collection_when_subject_already_completed(
    mock_config, mock_database, mock_bangumi_api
):
    """剧场版条目收藏已是「看过」时不再调用 change_collection_state"""
    service = SyncService()
    mock_instance = mock_bangumi_api.return_value
    mock_instance.get_subject_collection.return_value = {"type": 2}

    item = CustomItem(
        user_name="testuser",
        title="剧场版 X",
        ori_title=None,
        season=1,
        episode=1,
        media_type="movie",
        release_date="",
    )

    with patch.object(service, "_find_subject_id", return_value=("456", False, "")):
        with patch.object(
            service,
            "_get_bangumi_config_for_user",
            return_value={
                "username": "testuser",
                "access_token": "test_token",
                "private": True,
            },
        ):
            result = service.sync_custom_item(item, "custom")

    assert result.status == "success"
    mock_instance.change_collection_state.assert_not_called()


def test_sync_custom_item_movie_no_subject_collection_when_mark_flag_off(
    mock_database, mock_bangumi_api
):
    """movie_mark_subject_completed 关闭时不查询收藏、不调 change_collection_state"""
    service = SyncService()
    mock_instance = mock_bangumi_api.return_value

    with (
        patch("app.services.sync_service.config_manager") as mock_cfg,
        patch(
            "app.core.accounts.list_bangumi_accounts",
            return_value=[{"section_name": "bangumi"}],
        ),
        patch(
            "app.core.accounts.get_single_mode_media_usernames",
            return_value=["testuser"],
        ),
    ):

        def get_side_effect(section, key, fallback=None):
            if section == "sync" and key == "movie_mark_subject_completed":
                return False
            if section == "sync" and key == "mode":
                return "single"
            if section == "sync" and key == "blocked_keywords":
                return ""
            if section == "bangumi_data" and key == "enabled":
                return False
            return fallback

        mock_cfg.get.side_effect = get_side_effect
        mock_cfg.get_single_mode_media_usernames.return_value = ["testuser"]
        mock_cfg.get_user_mappings.return_value = {}
        mock_cfg.get_bangumi_configs.return_value = {}

        item = CustomItem(
            user_name="testuser",
            title="剧场版 X",
            ori_title=None,
            season=1,
            episode=1,
            media_type="movie",
            release_date="",
        )

        with patch.object(service, "_find_subject_id", return_value=("456", False, "")):
            with patch.object(
                service,
                "_get_bangumi_config_for_user",
                return_value={
                    "username": "testuser",
                    "access_token": "test_token",
                    "private": True,
                },
            ):
                result = service.sync_custom_item(item, "custom")

    assert result.status == "success"
    mock_instance.get_subject_collection.assert_not_called()
    mock_instance.change_collection_state.assert_not_called()


def test_sync_custom_item_anime_completes_collection(mock_database, mock_bangumi_api):
    """TV番剧所有剧集看完时自动归档为看过"""
    service = SyncService()
    mock_instance = mock_bangumi_api.return_value
    mock_instance.get_subject_collection.return_value = {"type": 3, "ep_status": 12}
    mock_instance.get_subject.return_value = {"eps": 12}

    with (
        patch("app.services.sync_service.config_manager") as mock_cfg,
        patch(
            "app.core.accounts.list_bangumi_accounts",
            return_value=[{"section_name": "bangumi"}],
        ),
        patch(
            "app.core.accounts.get_single_mode_media_usernames",
            return_value=["testuser"],
        ),
    ):

        def get_side_effect(section, key, fallback=None):
            if section == "sync" and key == "anime_mark_subject_completed":
                return True
            if section == "sync" and key == "mode":
                return "single"
            if section == "sync" and key == "blocked_keywords":
                return ""
            if section == "bangumi_data" and key == "enabled":
                return False
            return fallback

        mock_cfg.get.side_effect = get_side_effect
        mock_cfg.get_single_mode_media_usernames.return_value = ["testuser"]
        mock_cfg.get_user_mappings.return_value = {}
        mock_cfg.get_bangumi_configs.return_value = {}

        item = CustomItem(
            user_name="testuser",
            title="TV Anime X",
            ori_title=None,
            season=1,
            episode=12,
            media_type="episode",
            release_date="",
        )

        with patch.object(service, "_find_subject_id", return_value=("456", False, "")):
            with patch.object(
                service,
                "_get_bangumi_config_for_user",
                return_value={
                    "username": "testuser",
                    "access_token": "***",
                    "private": True,
                },
            ):
                result = service.sync_custom_item(item, "custom")

    assert result.status == "success"
    mock_instance.change_collection_state.assert_called_once_with(
        subject_id="123", state=2
    )


def test_sync_custom_item_anime_completes_collection_with_archive(
    mock_database, mock_bangumi_api
):
    """开启 Archive 离线层时总集数取自 Archive 补全的 eps，自动归档照常生效。"""
    service = SyncService()
    mock_instance = mock_bangumi_api.return_value
    mock_instance.get_subject_collection.return_value = {"type": 3, "ep_status": 12}

    def get_subject_side_effect(subject_id, use_archive=True):
        # Archive 在 get_subject 数据边界补全 eps，离线命中同样带总集数
        return {"id": 123, "name": "Test Anime", "eps": 12}

    mock_instance.get_subject.side_effect = get_subject_side_effect

    with (
        patch("app.services.sync_service.config_manager") as mock_cfg,
        patch(
            "app.core.accounts.list_bangumi_accounts",
            return_value=[{"section_name": "bangumi"}],
        ),
        patch(
            "app.core.accounts.get_single_mode_media_usernames",
            return_value=["testuser"],
        ),
    ):

        def get_side_effect(section, key, fallback=None):
            if section == "sync" and key == "anime_mark_subject_completed":
                return True
            if section == "sync" and key == "mode":
                return "single"
            if section == "sync" and key == "blocked_keywords":
                return ""
            if section == "bangumi_data" and key == "enabled":
                return False
            return fallback

        mock_cfg.get.side_effect = get_side_effect
        mock_cfg.get_single_mode_media_usernames.return_value = ["testuser"]
        mock_cfg.get_user_mappings.return_value = {}
        mock_cfg.get_bangumi_configs.return_value = {}

        item = CustomItem(
            user_name="testuser",
            title="TV Anime X",
            ori_title=None,
            season=1,
            episode=12,
            media_type="episode",
            release_date="",
        )

        with patch.object(service, "_find_subject_id", return_value=("456", False, "")):
            with patch.object(
                service,
                "_get_bangumi_config_for_user",
                return_value={
                    "username": "testuser",
                    "access_token": "***",
                    "private": True,
                },
            ):
                result = service.sync_custom_item(item, "custom")

    assert result.status == "success"
    mock_instance.change_collection_state.assert_called_once_with(
        subject_id="123", state=2
    )
    # 总集数不绕过 Archive：use_archive 保持默认，eps 由 Archive 数据边界补全
    assert "use_archive" not in mock_instance.get_subject.call_args.kwargs


def test_other_accounts_archive_uses_archive_total_eps():
    """其余账号的归档判定同样以 Archive 补全的 eps 为总集数，不绕过 Archive。"""
    from unittest.mock import MagicMock

    service = SyncService()
    other = MagicMock()
    other.get_subject_collection.return_value = {"type": 3, "ep_status": 12}

    def get_subject_side_effect(subject_id, use_archive=True):
        # Archive 在 get_subject 数据边界补全 eps，离线命中同样带总集数
        return {"id": 123, "name": "Test Anime", "eps": 12}

    other.get_subject.side_effect = get_subject_side_effect

    item = CustomItem(
        user_name="testuser",
        title="TV Anime X",
        ori_title=None,
        season=1,
        episode=12,
        media_type="episode",
        release_date="",
    )

    with patch("app.services.sync_service.config_manager") as mock_cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "sync" and key == "anime_mark_subject_completed":
                return True
            return fallback

        mock_cfg.get.side_effect = get_side_effect
        service._mark_subject_completed_if_needed(item, other, "123", "TV Anime X")

    other.change_collection_state.assert_called_once_with(subject_id="123", state=2)
    # 其余账号同样不绕过 Archive
    assert "use_archive" not in other.get_subject.call_args.kwargs


def _anime_complete_config():
    def get_side_effect(section, key, fallback=None):
        if section == "sync" and key == "anime_mark_subject_completed":
            return True
        return fallback

    return get_side_effect


def _tv_item(episode=12):
    return CustomItem(
        user_name="testuser",
        title="TV Anime X",
        ori_title=None,
        season=1,
        episode=episode,
        media_type="episode",
        release_date="",
    )


def test_anime_archive_uses_collection_embedded_eps_without_extra_request():
    """总集数取自收藏响应内嵌的 subject.eps，不额外调用 get_subject。"""
    service = SyncService()
    bgm = MagicMock()
    bgm.get_subject_collection.return_value = {
        "type": 3,
        "ep_status": 12,
        "subject": {"id": 123, "eps": 12},
    }

    with patch("app.services.sync_service.config_manager") as mock_cfg:
        mock_cfg.get.side_effect = _anime_complete_config()
        service._mark_subject_completed_if_needed(_tv_item(), bgm, "123", "TV Anime X")

    bgm.get_subject.assert_not_called()
    bgm.change_collection_state.assert_called_once_with(subject_id="123", state=2)


def test_anime_archive_ignores_stale_subject_cache():
    """连载中条目开播后才补全 eps：实例缓存仍为旧的 eps=0 时，以收藏响应的实时 eps 为准。"""
    from app.utils.bangumi_api import BangumiApi

    service = SyncService()
    bgm = BangumiApi()
    # 模拟进程早先（wiki 尚未填写话数时）缓存的条目数据
    bgm._put_cache("get_subject", ("123", True), {"id": 123, "eps": 0})

    with (
        patch.object(
            bgm,
            "get_subject_collection",
            return_value={
                "type": 3,
                "ep_status": 12,
                "subject": {"id": 123, "eps": 12},
            },
        ),
        patch.object(bgm, "get") as mock_get,
        patch.object(bgm, "change_collection_state") as mock_change,
        patch("app.services.sync_service.config_manager") as mock_cfg,
    ):
        mock_cfg.get.side_effect = _anime_complete_config()
        service._mark_subject_completed_if_needed(_tv_item(), bgm, "123", "TV Anime X")

    mock_get.assert_not_called()
    mock_change.assert_called_once_with(subject_id="123", state=2)


@pytest.mark.parametrize(
    "coll_subject",
    [None, {"id": 123}, {"id": 123, "eps": 0}, {"id": 123, "eps": None}],
)
def test_anime_archive_falls_back_to_get_subject(coll_subject):
    """收藏响应缺少有效 subject.eps 时回退 get_subject（保留 Archive 补全）。"""
    service = SyncService()
    bgm = MagicMock()
    coll = {"type": 3, "ep_status": 12}
    if coll_subject is not None:
        coll["subject"] = coll_subject
    bgm.get_subject_collection.return_value = coll
    bgm.get_subject.return_value = {"eps": 12}

    with patch("app.services.sync_service.config_manager") as mock_cfg:
        mock_cfg.get.side_effect = _anime_complete_config()
        service._mark_subject_completed_if_needed(_tv_item(), bgm, "123", "TV Anime X")

    bgm.get_subject.assert_called_once_with("123")
    bgm.change_collection_state.assert_called_once_with(subject_id="123", state=2)


def test_anime_archive_not_completed_when_episodes_remain():
    """已看集数未达到收藏响应中的总集数时不归档。"""
    service = SyncService()
    bgm = MagicMock()
    bgm.get_subject_collection.return_value = {
        "type": 3,
        "ep_status": 11,
        "subject": {"id": 123, "eps": 12},
    }

    with patch("app.services.sync_service.config_manager") as mock_cfg:
        mock_cfg.get.side_effect = _anime_complete_config()
        service._mark_subject_completed_if_needed(
            _tv_item(11), bgm, "123", "TV Anime X"
        )

    bgm.get_subject.assert_not_called()
    bgm.change_collection_state.assert_not_called()


@pytest.mark.parametrize("eps", [0, None])
def test_anime_archive_skips_when_total_eps_unknown(eps):
    """收藏响应与 get_subject 均无有效总集数时不归档，也不抛异常。"""
    service = SyncService()
    bgm = MagicMock()
    bgm.get_subject_collection.return_value = {
        "type": 3,
        "ep_status": 12,
        "subject": {"id": 123, "eps": eps},
    }
    bgm.get_subject.return_value = {"eps": eps}

    with patch("app.services.sync_service.config_manager") as mock_cfg:
        mock_cfg.get.side_effect = _anime_complete_config()
        service._mark_subject_completed_if_needed(_tv_item(), bgm, "123", "TV Anime X")

    bgm.change_collection_state.assert_not_called()


def test_check_season_info_in_title(mock_config, mock_database):
    """测试检查标题中的季度信息"""
    service = SyncService()

    # 测试中文数字
    assert service._check_season_info_in_title("测试动画 第一季", 1) is True
    assert service._check_season_info_in_title("测试动画 第二季", 2) is True

    # 测试阿拉伯数字
    assert service._check_season_info_in_title("测试动画 第1季", 1) is True
    assert service._check_season_info_in_title("测试动画 1季", 1) is True

    # 测试 Season 关键字
    assert service._check_season_info_in_title("Test Anime Season 1", 1) is True

    # 测试 S 关键字
    assert service._check_season_info_in_title("Test Anime S1", 1) is True

    # 测试无季度信息
    assert service._check_season_info_in_title("Test Anime", 1) is False

    assert service._check_season_info_in_title("某番第3季上半", 3) is True

    # 结尾数字形式的续作名（无「第N季」字样）。
    # Bangumi 11145 = 「バカとテストと召喚獸にっ！」即第二季，
    # 它既不含第N季也不含 S2；中文名则是「笨蛋，测验，召唤兽2」。
    # 旧实现判为 False → 后续沿续集链找第 2 季失败 →
    # 「不存在或集数过多」。
    assert service._check_season_info_in_title("笨蛋，测验，召唤兽2", 2) is True
    assert service._check_season_info_in_title("偶像大师 II", 2) is True
    # 作品编号不得当成季号
    assert service._check_season_info_in_title("機動戦士ガンダム0083", 2) is False


@contextmanager
def _patched_sync_service_deps():
    with patch("app.services.sync_service.config_manager") as mock_cfg:
        with patch("app.services.sync_service.database_manager"):
            with patch("app.services.sync_service.notification_service"):
                with patch(
                    "app.services.sync_service.mapping_service"
                ) as mock_mapping_service:
                    # 默认 find_mapping 返回未命中（subject_id, match_type, reason）
                    mock_mapping_service.find_mapping.return_value = ("", "", "", False)
                    yield mock_cfg


def _branch_custom_item_for_find(**kwargs):
    defaults: dict[str, Any] = dict(
        user_name="testuser",
        title="番剧A",
        ori_title="A",
        season=1,
        episode=1,
        media_type="episode",
        release_date="2024-01-15",
        source=None,
    )
    defaults.update(kwargs)
    return CustomItem(**defaults)


def _find_subject_via_bangumi_data(mock_cfg, find_return, season=2):
    def get_side_effect(section, key, fallback=None):
        if section == "bangumi_data" and key == "enabled":
            return True
        return fallback

    mock_cfg.get.side_effect = get_side_effect
    service = SyncService()
    mock_data = MagicMock()
    mock_data.find_bangumi_id.return_value = find_return
    # find_mapping 已由 _patched_sync_service_deps 默认置为未命中
    with patch.object(service, "_get_bangumi_data", return_value=mock_data):
        return service._find_subject_id(
            _branch_custom_item_for_find(season=season, title="T", ori_title="O")
        )


def test_find_subject_id_from_mapping(mock_config, mock_database):
    """测试从自定义映射查找 subject ID"""
    service = SyncService()

    # Mock 自定义映射（季度感知 + 正则规则统一通过 find_mapping）
    with patch.object(
        mapping_service,
        "find_mapping",
        return_value=("12345", "exact", "自定义映射命中：Test Anime=12345", False),
    ):
        item = CustomItem(
            user_name="testuser",
            title="Test Anime",
            ori_title="",
            season=1,
            episode=1,
            media_type="episode",
            release_date="2024-01-01",
        )

        result = service._find_subject_id(item)

        assert result[0] == "12345"
        assert result[1] is False  # 自定义映射不视为特定季度ID
        assert result[2] == ""


def test_find_subject_id_movie_passes_is_movie_to_bgm_search(mock_database):
    """电影走 API 搜索时向 bgm_search 传入 is_movie=True"""
    service = SyncService()

    with patch("app.services.sync_service.config_manager") as mock_cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return False
            if section == "sync" and key == "mode":
                return "single"
            return fallback

        mock_cfg.get.side_effect = get_side_effect
        mock_cfg.get_single_mode_media_usernames.return_value = ["testuser"]
        mock_cfg.get_user_mappings.return_value = {}
        mock_cfg.get_bangumi_configs.return_value = {}

        bgm = MagicMock()
        bgm._archive.enabled = False
        bgm.bgm_search.return_value = [{"id": 4242, "name_cn": "剧场版"}]

        item = CustomItem(
            user_name="testuser",
            title="某剧场版",
            ori_title=None,
            season=1,
            episode=1,
            media_type="movie",
            release_date="",
            source="custom",
        )

        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_api_for_user", return_value=bgm):
                sid, is_season, _ = service._find_subject_id(item)

    assert str(sid) == "4242"
    assert is_season is False
    bgm.bgm_search.assert_called_once()
    assert bgm.bgm_search.call_args.kwargs.get("is_movie") is True


def test_plex_sync_item_success(mock_config, mock_database, mock_bangumi_api):
    """测试 Plex 同步 - 成功"""
    service = SyncService()

    plex_data = {
        "event": "media.scrobble",
        "Account": {"title": "testuser"},
        "Metadata": {
            "type": "episode",
            "parentIndex": 1,
            "index": 1,
            "grandparentTitle": "Test Anime",
        },
    }

    with patch("app.services.sync_service.BangumiApi") as mock_api:
        mock_instance = MagicMock()
        mock_instance._archive.enabled = False
        mock_instance.bgm_search.return_value = [{"id": 123, "name": "Test"}]
        mock_instance.get_target_season_episode_id.return_value = (123, 1)
        mock_instance.mark_episode_watched.return_value = 1
        mock_api.return_value = mock_instance

        with patch.object(
            service,
            "_get_bangumi_config_for_user",
            return_value={
                "username": "testuser",
                "access_token": "test_token",
                "private": True,
            },
        ):
            result = service.sync_plex_item(plex_data)

    assert result.status == "success"


def test_emby_sync_item_success(mock_config, mock_database, mock_bangumi_api):
    """测试 Emby 同步 - 成功"""
    service = SyncService()

    emby_data = {
        "Event": "item.markplayed",
        "Item": {
            "Type": "Episode",
            "SeriesName": "Test Anime",
            "ParentIndexNumber": 1,
            "IndexNumber": 1,
        },
        "User": {"Name": "testuser"},
    }

    with patch("app.services.sync_service.BangumiApi") as mock_api:
        mock_instance = MagicMock()
        mock_instance._archive.enabled = False
        mock_instance.bgm_search.return_value = [{"id": 123, "name": "Test"}]
        mock_instance.get_target_season_episode_id.return_value = (123, 1)
        mock_instance.mark_episode_watched.return_value = 1
        mock_api.return_value = mock_instance

        with patch.object(
            service,
            "_get_bangumi_config_for_user",
            return_value={
                "username": "testuser",
                "access_token": "test_token",
                "private": True,
            },
        ):
            result = service.sync_emby_item(emby_data)

    assert result.status == "success"


def test_jellyfin_sync_item_success(mock_config, mock_database, mock_bangumi_api):
    """测试 Jellyfin 同步 - 成功"""
    service = SyncService()

    # 提供 extract_jellyfin_data 所需的字段
    jellyfin_data = {
        "NotificationType": "PlaybackStop",
        "PlayedToCompletion": "True",
        "ItemType": "Episode",
        "SeriesName": "Test Anime",
        "SeasonNumber": 1,
        "EpisodeNumber": 1,
        "UserName": "testuser",
        # extract_jellyfin_data 需要的字段
        "media_type": "episode",
        "title": "Test Anime",
        "ori_title": "",
        "season": 1,
        "episode": 1,
        "user_name": "testuser",
    }

    with patch("app.services.sync_service.BangumiApi") as mock_api:
        mock_instance = MagicMock()
        mock_instance._archive.enabled = False
        mock_instance.bgm_search.return_value = [{"id": 123, "name": "Test"}]
        mock_instance.get_target_season_episode_id.return_value = (123, 1)
        mock_instance.mark_episode_watched.return_value = 1
        mock_api.return_value = mock_instance

        with patch.object(
            service,
            "_get_bangumi_config_for_user",
            return_value={
                "username": "testuser",
                "access_token": "test_token",
                "private": True,
            },
        ):
            result = service.sync_jellyfin_item(jellyfin_data)

    assert result.status == "success"


def test_find_subject_id_season_gt1_date_matched_sets_season_flag():
    with _patched_sync_service_deps() as cfg:
        sid, flag, _ = _find_subject_via_bangumi_data(
            cfg, ("99", "标题", True, None), season=2
        )
        assert sid == "99"
        assert flag is True


def test_find_subject_id_season_gt1_title_has_season_info():
    with _patched_sync_service_deps() as cfg:
        sid, flag, _ = _find_subject_via_bangumi_data(
            cfg, ("88", "某番 第2季", False, None), season=2
        )
        assert sid == "88"
        assert flag is True


def test_find_subject_id_season_gt1_no_date_no_season_keyword():
    with _patched_sync_service_deps() as cfg:
        sid, flag, _ = _find_subject_via_bangumi_data(
            cfg, ("77", "无季标", False, None), season=2
        )
        assert sid == "77"
        assert flag is False


def test_find_subject_id_season1_sets_season_matched_true():
    with _patched_sync_service_deps() as cfg:
        sid, flag, _ = _find_subject_via_bangumi_data(
            cfg, ("66", "第一季", False, None), season=1
        )
        assert sid == "66"
        assert flag is True


def test_find_subject_id_find_bangumi_id_exception_falls_through_to_api():
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return True
            return fallback

        cfg.get.side_effect = get_side_effect
        service = SyncService()
        mock_data = MagicMock()
        mock_data.find_bangumi_id.side_effect = RuntimeError("parse fail")
        bgm = MagicMock()
        bgm._archive.enabled = False
        bgm.bgm_search.return_value = [{"id": 42}]
        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_data", return_value=mock_data):
                with patch.object(
                    service, "_get_bangumi_api_for_user", return_value=bgm
                ):
                    sid, flag, _ = service._find_subject_id(
                        _branch_custom_item_for_find()
                    )
        assert sid == 42 or sid == "42"
        assert flag is False


def test_find_subject_id_api_top_is_movie_falls_back_to_related_mainline():
    """完美世界场景：bangumi-data 未命中，API 搜索首条是剧场版（movie），
    候选列表无 episode，通过关联条目改选到主线剧集。

    模拟真实数据：
    - bgm_search 返回首条 542046 完美世界剧场版 九劫焚天（movie）
    - get_related_subjects(542046) 返回关联条目含 577198 完美世界 第六季（主线故事）
    - get_subject(577198) 返回完整条目
    - 应改选到 577198，而非保持 542046
    """
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return True
            if section == "sync" and key == "enable_real_action":
                return False
            return fallback

        cfg.get.side_effect = get_side_effect
        service = SyncService()
        mock_data = MagicMock()
        mock_data.find_bangumi_id.return_value = None  # bangumi-data 未命中

        bgm = MagicMock()
        bgm._archive.enabled = False
        # bgm_search 返回首条是剧场版（标题命中"剧场版"关键词 → detect = movie）
        bgm.bgm_search.return_value = [
            {
                "id": 542046,
                "name": "完美世界剧场版 九劫焚天",
                "name_cn": "完美世界剧场版 九劫焚天",
                "platform": "剧场版",
                "date": "",
            }
        ]
        # 关联条目返回 577198 第六季（主线故事）
        bgm.get_related_subjects.return_value = [
            {
                "id": 485902,
                "name": "完美世界剧场版 火之灰烬",
                "name_cn": "",
                "relation": "前传",
                "type": 2,
            },
            {
                "id": 577198,
                "name": "完美世界 第六季",
                "name_cn": "",
                "relation": "主线故事",
                "type": 2,
            },
        ]
        # get_subject 返回 577198 的完整信息
        bgm.get_subject.return_value = {
            "id": 577198,
            "name": "完美世界 第六季",
            "name_cn": "完美世界 第六季",
            "type": 2,
            "platform": "WEB",
            "date": "2025-10-03",
        }

        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_data", return_value=mock_data):
                with patch.object(
                    service, "_get_bangumi_api_for_user", return_value=bgm
                ):
                    sid, flag, _ = service._find_subject_id(
                        _branch_custom_item_for_find(
                            title="完美世界",
                            ori_title="",
                            season=1,
                            media_type="episode",
                            release_date="",
                        )
                    )
        # 应改选到 577198（主线故事），而非保持 542046
        assert str(sid) == "577198"
        assert flag is True
        # 验证调用了 get_related_subjects
        bgm.get_related_subjects.assert_called_once()
        # 验证 get_subject 被调用以获取关联条目详情
        bgm.get_subject.assert_called_with(577198)


def test_find_subject_id_api_top_is_movie_no_related_keeps_first():
    """首条候选是 movie 但关联条目里没有 episode 时，保持首条不报错。"""
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return True
            if section == "sync" and key == "enable_real_action":
                return False
            return fallback

        cfg.get.side_effect = get_side_effect
        service = SyncService()
        mock_data = MagicMock()
        mock_data.find_bangumi_id.return_value = None

        bgm = MagicMock()
        bgm._archive.enabled = False
        bgm.bgm_search.return_value = [
            {
                "id": 542046,
                "name": "完美世界剧场版 九劫焚天",
                "name_cn": "完美世界剧场版 九劫焚天",
                "platform": "剧场版",
                "date": "",
            }
        ]
        # 关联条目为空
        bgm.get_related_subjects.return_value = []
        bgm.get_subject.return_value = {
            "id": 542046,
            "name": "完美世界剧场版 九劫焚天",
            "name_cn": "完美世界剧场版 九劫焚天",
        }

        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_data", return_value=mock_data):
                with patch.object(
                    service, "_get_bangumi_api_for_user", return_value=bgm
                ):
                    sid, flag, _ = service._find_subject_id(
                        _branch_custom_item_for_find(
                            title="完美世界",
                            ori_title="",
                            season=1,
                            media_type="episode",
                            release_date="",
                        )
                    )
        # 关联条目为空，保持首条 542046
        assert str(sid) == "542046"


def test_find_subject_id_api_top_movie_picks_mainline_over_derivative():
    """完美世界场景回归测试（行为变更，2026-09-08 匹配调研决策）。

    模拟真实搜索结果：
    - 542046 完美世界剧场版 九劫焚天（movie，detect 排除）
    - 175141 完美世界双食记（episode，但 eps=6 是衍生短番）
    - 403251 完美世界 第三季（episode，eps=52 主线剧集）
    - 345811 完美世界 第二季（episode，eps=52 主线剧集）

    **新行为**（收紧 `_media_type_reselect` 触发条件后）：API 排序将
    剧场版排到末尾，175141（双食记，WEB）成为 top。top 与 request 同为
    episode → 不触发改选 → 直接接受 175141。

    **旧行为**（已删除）：`need_reselect = top_detected != request_media_type or
    not top_exact_match` —— 后者 `not top_exact_match` 在 "完美世界" 不等于
    "完美世界双食记" 时为真 → 触发改选 → `_pick_mainline_episode_candidate`
    按"eps 最大"跨季择优选到 403251/345811（但跨季时反而选到集数更多的前作，
    副作用见 S3_季后缀 4 条错配）。

    **决策**（grill-me 2026-09-08）：宁可信任 top / API 排序，宁可漏标。
    本测试在权衡下接受 175141 作为新基线，理由：用户对"错标污染 Bangumi 收藏"
    的容忍度更低，宁可错配衍生短番（用户能立刻发现并补映射），也不要让
    `not top_exact_match` 这种宽触发条件继续在跨季场景制造隐式错配。
    """
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return True
            if section == "sync" and key == "enable_real_action":
                return False
            return fallback

        cfg.get.side_effect = get_side_effect
        service = SyncService()
        mock_data = MagicMock()
        mock_data.find_bangumi_id.return_value = None

        bgm = MagicMock()
        bgm._archive.enabled = False
        bgm.bgm_search.return_value = [
            {
                "id": 542046,
                "name": "完美世界剧场版 九劫焚天",
                "name_cn": "完美世界剧场版 九劫焚天",
                "platform": "剧场版",
                "eps": 1,
            },
            {
                "id": 175141,
                "name": "完美世界双食记",
                "name_cn": "完美世界双食记",
                "platform": "WEB",
                "eps": 6,
            },
            {
                "id": 403251,
                "name": "完美世界 第三季",
                "name_cn": "完美世界 第三季",
                "platform": "WEB",
                "eps": 52,
            },
            {
                "id": 345811,
                "name": "完美世界 第二季",
                "name_cn": "完美世界 第二季",
                "platform": "WEB",
                "eps": 52,
            },
        ]

        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_data", return_value=mock_data):
                with patch.object(
                    service, "_get_bangumi_api_for_user", return_value=bgm
                ):
                    sid, flag, _ = service._find_subject_id(
                        _branch_custom_item_for_find(
                            title="完美世界",
                            ori_title="",
                            season=1,
                            media_type="episode",
                            release_date="",
                        )
                    )
        # 新行为：top 175141（双食记，WEB，episode 类型一致 → 不触发改选）
        # 旧行为：会改选到 403251/345811（主线剧集），但跨季副作用是 S3 错配 4 条
        sid_str = str(sid)
        assert sid_str == "175141", (
            f"新行为：信任 API 排序，应直接接受 top 175141（双食记），"
            f"实际命中 {sid_str}。如确需重新启用跨季改选，请评估 S3 4 条错配的回归。"
        )


def test_pick_mainline_episode_candidate_prefers_exact_title_match():
    """_pick_mainline_episode_candidate：标题精确匹配优先。"""
    service = SyncService()
    candidates = [
        {"id": 175141, "name": "完美世界双食记", "name_cn": "完美世界双食记", "eps": 6},
        {"id": 244224, "name": "完美世界", "name_cn": "完美世界", "eps": 26},
    ]
    result = service._pick_mainline_episode_candidate(candidates, "完美世界")
    assert result is not None
    assert result["id"] == 244224


def test_pick_mainline_episode_candidate_prefers_season_keyword():
    """_pick_mainline_episode_candidate：无精确匹配时优先含"第N季"声明的候选。"""
    service = SyncService()
    candidates = [
        {"id": 175141, "name": "完美世界双食记", "name_cn": "完美世界双食记", "eps": 6},
        {
            "id": 403251,
            "name": "完美世界 第三季",
            "name_cn": "完美世界 第三季",
            "eps": 52,
        },
    ]
    result = service._pick_mainline_episode_candidate(candidates, "完美世界")
    assert result is not None
    assert result["id"] == 403251


def test_pick_mainline_episode_candidate_falls_back_to_first_when_no_season_keyword():
    """_pick_mainline_episode_candidate：无精确匹配且无季番声明时取第一个候选。

    行为变更（2026-09-08 匹配调研决策）：原「按 eps 最大择优」被删除，
    跨季场景下该规则不安全（凡人修仙传 81 集会盖过凡人修仙传 新年番 48 集）。
    新语义：宁可取第一个候选（API 返回顺序），不再按集数取最大。
    "宁可漏标"原则 —— 错选比漏选代价更高。
    """
    service = SyncService()
    candidates = [
        {"id": 1, "name": "完美世界A", "name_cn": "完美世界A", "eps": 10},
        {"id": 2, "name": "完美世界B", "name_cn": "完美世界B", "eps": 100},
        {"id": 3, "name": "完美世界C", "name_cn": "完美世界C", "eps": 50},
    ]
    result = service._pick_mainline_episode_candidate(candidates, "完美世界")
    assert result is not None
    assert result["id"] == 1  # 取第一个（不再按 eps 排序）


def test_find_subject_id_api_disabled_no_bgm_instance():
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return False
            return fallback

        cfg.get.side_effect = get_side_effect
        service = SyncService()
        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_api_for_user", return_value=None):
                sid, flag, err = service._find_subject_id(
                    _branch_custom_item_for_find()
                )
        assert sid is None
        assert flag is False
        assert err == "无法创建 Bangumi API 实例，无法搜索条目"


def test_find_subject_id_api_search_exception_returns_none():
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return False
            return fallback

        cfg.get.side_effect = get_side_effect
        service = SyncService()
        bgm = MagicMock()
        bgm._archive.enabled = False
        bgm.bgm_search.side_effect = OSError("net")
        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_api_for_user", return_value=bgm):
                sid, flag, err = service._find_subject_id(
                    _branch_custom_item_for_find()
                )
        assert sid is None
        assert "Bangumi API 搜索出错" in err


def test_find_subject_id_archive_hit_marks_stage_as_archive():
    """archive 短路命中时，trace.step.stage 和 final_match_method 都标记为 "archive"，
    而不是 "api_search"。让"本地归档匹配"在同步记录详情中可见。
    """
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return False
            if section == "sync" and key == "enable_real_action":
                return False
            return fallback

        cfg.get.side_effect = get_side_effect
        service = SyncService()
        mock_data = MagicMock()
        mock_data.find_bangumi_id.return_value = None

        bgm = MagicMock()
        bgm._archive.enabled = True
        archive_data = [
            {
                "id": 12345,
                "name": "测试番剧",
                "name_cn": "测试番剧",
                "platform": "TV",
                "date": "2024-01-15",
            }
        ]
        # 阶段五：archive 短路提升为 ArchiveShortcutStep，通过 try_search 命中。
        # archive 命中时 APISearchStep 跳过 bgm_search()，直接走候选排序 + post_search 改选。
        bgm._archive.try_search.return_value = ShortcutResult(
            True, archive_data, "archive_hit", "exact"
        )
        # 候选评分需要返回数值（满足置信度阈值，避免沉淀待审）
        bgm.title_diff_ratio.return_value = 1.0

        trace = MatchTrace()
        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_data", return_value=mock_data):
                with patch.object(
                    service, "_get_bangumi_api_for_user", return_value=bgm
                ):
                    sid, flag, _ = service._find_subject_id(
                        _branch_custom_item_for_find(
                            title="测试番剧",
                            ori_title="",
                            season=1,
                            media_type="episode",
                            release_date="2024-01-15",
                        ),
                        trace=trace,
                    )

        assert str(sid) == "12345"
        # 验证 trace：final_match_method 应为 "archive"
        assert trace.final_match_method == "archive"
        assert trace.final_subject_id == "12345"
        # 阶段五：ArchiveShortcutStep 和 APISearchStep（stage_override=archive）
        # 各产生一个 stage="archive" 的 step
        archive_steps = [s for s in trace.steps if s.stage == "archive"]
        assert len(archive_steps) == 2
        assert all(s.status == "hit" for s in archive_steps)
        # archive 短路 step 与 APISearchStep（stage_override=archive）都携带候选。
        # 此前只有 APISearchStep 落地时才产出候选，archive 短路是「无候选盲信」。
        steps_with_candidates = [s for s in archive_steps if s.candidates]
        assert len(steps_with_candidates) == 2
        assert all(
            c.source == "archive" for s in steps_with_candidates for c in s.candidates
        )
        # 不应出现 stage="api_search" 的命中步骤
        api_hit_steps = [
            s for s in trace.steps if s.stage == "api_search" and s.status == "hit"
        ]
        assert len(api_hit_steps) == 0


def test_find_subject_id_api_hit_keeps_stage_as_api_search():
    """API 命中（非 archive）时保持 stage="api_search"，确认 archive/api 分流正确。"""
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return False
            if section == "sync" and key == "enable_real_action":
                return False
            return fallback

        cfg.get.side_effect = get_side_effect
        service = SyncService()
        mock_data = MagicMock()
        mock_data.find_bangumi_id.return_value = None

        bgm = MagicMock()
        bgm._archive.enabled = False
        bgm.bgm_search.return_value = [
            {
                "id": 67890,
                "name": "API番剧",
                "name_cn": "API番剧",
                "platform": "TV",
                "date": "2024-02-20",
            }
        ]

        trace = MatchTrace()
        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_data", return_value=mock_data):
                with patch.object(
                    service, "_get_bangumi_api_for_user", return_value=bgm
                ):
                    sid, flag, _ = service._find_subject_id(
                        _branch_custom_item_for_find(
                            title="API番剧",
                            ori_title="",
                            season=1,
                            media_type="episode",
                            release_date="2024-02-20",
                        ),
                        trace=trace,
                    )

        assert str(sid) == "67890"
        assert trace.final_match_method == "api_search"
        assert trace.final_subject_id == "67890"
        api_steps = [s for s in trace.steps if s.stage == "api_search"]
        assert len(api_steps) == 1
        assert api_steps[0].status == "hit"
        # ArchiveShortcutStep 运行但 archive 未启用（skipped），不应出现 archive 命中
        archive_hit_steps = [
            s for s in trace.steps if s.stage == "archive" and s.status == "hit"
        ]
        assert len(archive_hit_steps) == 0


def test_find_subject_id_low_confidence_sediments_to_pending():
    """功能三：API 匹配相似度低于 match_confidence_threshold 时沉淀待审，不自动采用。"""
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return False
            if section == "sync" and key == "enable_real_action":
                return False
            if section == "sync" and key == "match_confidence_threshold":
                return 0.6
            return fallback

        cfg.get.side_effect = get_side_effect

        service = SyncService()
        mock_data = MagicMock()
        mock_data.find_bangumi_id.return_value = None

        bgm = MagicMock()
        bgm._archive.enabled = False
        bgm.bgm_search.return_value = [
            {
                "id": 67890,
                "name": "API番剧",
                "name_cn": "API番剧",
                "platform": "TV",
                "date": "2024-02-20",
            }
        ]
        # 控制真实相似度为 0.5（低于阈值 0.6），模拟把握不大的模糊匹配
        bgm.title_diff_ratio.return_value = 0.5

        trace = MatchTrace()
        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_data", return_value=mock_data):
                with patch.object(
                    service, "_get_bangumi_api_for_user", return_value=bgm
                ):
                    sid, flag, detail = service._find_subject_id(
                        _branch_custom_item_for_find(
                            title="API番剧",
                            ori_title="",
                            season=1,
                            media_type="episode",
                            release_date="2024-02-20",
                        ),
                        trace=trace,
                    )

        # 未自动采用
        assert sid is None
        assert "confidence" in detail or "阈值" in detail
        # 写回真实相似度（而非固定 0.9）
        assert trace.final_score == 0.5
        api_steps = [s for s in trace.steps if s.stage == "api_search"]
        assert api_steps[0].status == "low_confidence"
        # 候选已收集，可供下游沉淀到待审队列
        assert len(service._collect_candidates_from_trace(trace)) > 0


def test_find_subject_id_above_threshold_auto_accepts():
    """功能三：API 匹配相似度 >= 阈值时自动采用，并写回真实相似度。"""
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return False
            if section == "sync" and key == "enable_real_action":
                return False
            if section == "sync" and key == "match_confidence_threshold":
                return 0.6
            return fallback

        cfg.get.side_effect = get_side_effect

        service = SyncService()
        mock_data = MagicMock()
        mock_data.find_bangumi_id.return_value = None

        bgm = MagicMock()
        bgm._archive.enabled = False
        bgm.bgm_search.return_value = [
            {
                "id": 67890,
                "name": "API番剧",
                "name_cn": "API番剧",
                "platform": "TV",
                "date": "2024-02-20",
            }
        ]
        # 真实相似度为 0.9（高于阈值 0.6）
        bgm.title_diff_ratio.return_value = 0.9

        trace = MatchTrace()
        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_data", return_value=mock_data):
                with patch.object(
                    service, "_get_bangumi_api_for_user", return_value=bgm
                ):
                    sid, flag, detail = service._find_subject_id(
                        _branch_custom_item_for_find(
                            title="API番剧",
                            ori_title="",
                            season=1,
                            media_type="episode",
                            release_date="2024-02-20",
                        ),
                        trace=trace,
                    )

        assert str(sid) == "67890"
        assert trace.final_score == 0.9
        assert trace.final_match_method == "api_search"
        api_steps = [s for s in trace.steps if s.stage == "api_search"]
        assert api_steps[0].status == "hit"


def test_sync_custom_item_no_bgm_api_after_find_subject():
    with _patched_sync_service_deps():
        svc = SyncService()
        with patch.object(svc, "_check_user_permission", return_value=(True, "")):
            with patch.object(svc, "_is_title_blocked", return_value=False):
                with patch.object(
                    svc, "_find_subject_id", return_value=("123", False, "")
                ):
                    with patch.object(
                        svc, "_get_bangumi_api_for_user", return_value=None
                    ):
                        r = svc.sync_custom_item(
                            _branch_custom_item_for_find(), "custom"
                        )
        assert r.status == "error"
        assert "bangumi" in r.message and "错误" in r.message


def test_sync_custom_item_get_target_season_value_error_auth_message():
    with _patched_sync_service_deps():
        svc = SyncService()
        bgm = MagicMock()
        bgm._archive.enabled = False
        bgm.get_target_season_episode_id.side_effect = ValueError(
            "认证失败 access_token 过期"
        )
        with patch.object(svc, "_check_user_permission", return_value=(True, "")):
            with patch.object(svc, "_is_title_blocked", return_value=False):
                with patch.object(
                    svc, "_find_subject_id", return_value=("1", False, "")
                ):
                    with patch.object(
                        svc, "_get_bangumi_api_for_user", return_value=bgm
                    ):
                        r = svc.sync_custom_item(
                            _branch_custom_item_for_find(), "custom"
                        )
        assert r.status == "error"
        assert "access_token" in r.message or "认证" in r.message


def test_sync_custom_item_mark_value_error_auth_message():
    with _patched_sync_service_deps():
        svc = SyncService()
        bgm = MagicMock()
        bgm._archive.enabled = False
        bgm.get_target_season_episode_id.return_value = ("1", "10")
        bgm.mark_episode_watched.side_effect = ValueError("access_token 无效")
        with patch.object(svc, "_find_subject_id", return_value=("1", False, "")):
            with patch.object(svc, "_get_bangumi_api_for_user", return_value=bgm):
                r = svc.sync_custom_item(_branch_custom_item_for_find(), "custom")
        assert r.status == "error"


def test_sync_custom_item_outer_exception_returns_error():
    with _patched_sync_service_deps():
        svc = SyncService()
        with patch.object(
            svc, "_check_user_permission", side_effect=RuntimeError("perm boom")
        ):
            r = svc.sync_custom_item(_branch_custom_item_for_find(), "custom")
        assert r.status == "error"
        assert "处理失败" in r.message


def test_find_subject_id_api_search_season_gt1_title_matched():
    """测试 API 搜索返回结果标题包含季度信息时，正确设置 is_season_matched_id = True"""
    with _patched_sync_service_deps() as cfg:
        # 强制禁用本地 bangumi-data，确保代码走进 API 搜索分支
        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return False
            return fallback

        cfg.get.side_effect = get_side_effect
        service = SyncService()
        bgm = MagicMock()
        bgm._archive.enabled = False

        # 模拟 API 搜索完美命中了包含季度信息的标题
        bgm.bgm_search.return_value = [
            {
                "id": 451757,
                "name": "Rick and Morty Season 9",
                "name_cn": "瑞克和莫蒂 第九季",
            }
        ]

        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_api_for_user", return_value=bgm):
                sid, flag, err = service._find_subject_id(
                    _branch_custom_item_for_find(season=9, title="瑞克和莫蒂")
                )

    assert sid == "451757"
    assert flag is True  # 核心断言：智能判定成功生效，阻止后续的链式爬取
    assert err == ""


def test_find_subject_id_api_search_season_gt1_title_not_matched():
    """测试 API 搜索返回结果标题不包含季度信息时，保留 is_season_matched_id = False"""
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return False
            return fallback

        cfg.get.side_effect = get_side_effect
        service = SyncService()
        bgm = MagicMock()
        bgm._archive.enabled = False

        # 模拟 API 搜索由于模糊匹配，只返回了第一季的条目（标题中不含 Season 9）
        bgm.bgm_search.return_value = [
            {"id": 146457, "name": "Rick and Morty", "name_cn": "瑞克和莫蒂"}
        ]

        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_api_for_user", return_value=bgm):
                sid, flag, err = service._find_subject_id(
                    _branch_custom_item_for_find(season=9, title="瑞克和莫蒂")
                )

    assert sid == "146457"
    assert flag is False  # 核心断言：智能判定未生效，安全地回退给后续的关系链爬虫去处理
    assert err == ""


def test_find_subject_id_api_season_gt1_top_movie_reselects_mainline_via_related():
    """完美世界 S06E279 场景：season > 1 且首条候选是剧场版（标题不含季度信息），
    通过关联条目改选命中主线剧集。

    复现真实失败案例：
    - 用户请求：完美世界 S06E279
    - bgm_search 返回首条 542046 完美世界剧场版 九劫焚天（platform=剧场版，仅 1 集）
    - get_related_subjects(542046) 含 577198 完美世界 第六季（relation=主线故事）
    - 应改选到 577198，而非在 542046 上找 ep 279 导致 400 错误
    """
    with _patched_sync_service_deps() as cfg:

        def get_side_effect(section, key, fallback=None):
            if section == "bangumi_data" and key == "enabled":
                return False
            if section == "sync" and key == "enable_real_action":
                return False
            return fallback

        cfg.get.side_effect = get_side_effect
        service = SyncService()
        mock_data = MagicMock()
        mock_data.find_bangumi_id.return_value = None

        bgm = MagicMock()
        bgm._archive.enabled = False
        # bgm_search 返回首条是剧场版（detect_media_type 命中"剧场版"关键词 → movie）
        bgm.bgm_search.return_value = [
            {
                "id": 542046,
                "name": "完美世界剧场版 九劫焚天",
                "name_cn": "完美世界剧场版 九劫焚天",
                "platform": "剧场版",
                "date": "",
            }
        ]
        # 关联条目返回 577198 第六季（主线故事）
        bgm.get_related_subjects.return_value = [
            {
                "id": 485902,
                "name": "完美世界剧场版 火之灰烬",
                "name_cn": "",
                "relation": "前传",
                "type": 2,
            },
            {
                "id": 577198,
                "name": "完美世界 第六季",
                "name_cn": "",
                "relation": "主线故事",
                "type": 2,
            },
        ]
        # get_subject 返回 577198 的完整信息
        bgm.get_subject.return_value = {
            "id": 577198,
            "name": "完美世界 第六季",
            "name_cn": "完美世界 第六季",
            "type": 2,
            "platform": "WEB",
            "date": "2025-10-03",
        }

        with patch.object(
            mapping_service, "find_mapping", return_value=("", "", "", False)
        ):
            with patch.object(service, "_get_bangumi_data", return_value=mock_data):
                with patch.object(
                    service, "_get_bangumi_api_for_user", return_value=bgm
                ):
                    sid, flag, err = service._find_subject_id(
                        _branch_custom_item_for_find(
                            title="完美世界",
                            ori_title="",
                            season=6,
                            episode=279,
                            media_type="episode",
                            release_date="",
                        )
                    )

    # 应改选到 577198（主线故事），而非保持 542046
    assert str(sid) == "577198"
    assert flag is True  # 改选成功标记
    assert err == ""
    # 验证调用了 get_related_subjects
    bgm.get_related_subjects.assert_called_once()
    # 验证 get_subject 被调用以获取关联条目详情
    bgm.get_subject.assert_called_with(577198)


# --------------------------------------------------------------------------
# _resolve_season_episode 的 media_type 分派
# --------------------------------------------------------------------------


class TestResolveSeasonEpisodeMediaTypeDispatch:
    """media_type → 解析路径的映射必须与整体口径一致

    历史疑点：mark_watching 短路径把 movie 与 real_action **都**当剧场版
    处理（orchestrator.py），而 _resolve_season_episode 只对 movie 走
    「条目内首集」短路径。两者口径看似矛盾，实则有明确分工：

    - **只有 movie** 适合「条目内首集」：剧场版是单集条目，媒体库推来的
      episode 往往是 1 或片源序号，用它是危险的（会当成章节定位）；
    - **real_action 必须走季番解析**：三次元剧集（如日剧）在
      _normalize_custom_item_params 中被归入剧集路径（不允许 season=0、
      episode 不能为 0），其 episode 是真实集号。

    因此 real_action 绝不能进电影分支 —— 否则 episode 会被当章节定位用，
    把剧集解析到错误的一集。本用例把该不变量固定下来。
    """

    @staticmethod
    def _item(media_type: str):
        return CustomItem(
            user_name="u",
            title="某番",
            season=1,
            episode=5,
            media_type=media_type,
            release_date="2024-01-01",
        )

    def test_movie_uses_movie_shortcut(self):
        svc = SyncService()
        bgm = MagicMock()
        bgm.get_movie_main_episode_id.return_value = ("100", "200")

        result = svc._resolve_season_episode(bgm, self._item("movie"), "100", False)

        assert result == ("100", "200")
        bgm.get_movie_main_episode_id.assert_called_once()
        bgm.get_target_season_episode_id.assert_not_called()

    def test_real_action_uses_season_path(self):
        """real_action 必须走季番解析（其 episode 是真实集号）"""
        svc = SyncService()
        bgm = MagicMock()
        bgm.get_target_season_episode_id.return_value = ("100", "300")

        result = svc._resolve_season_episode(
            bgm, self._item("real_action"), "100", False
        )

        assert result == ("100", "300")
        bgm.get_target_season_episode_id.assert_called_once()
        # 关键：绝不能走电影短路径（那会把 episode 当章节定位用）
        bgm.get_movie_main_episode_id.assert_not_called()

    def test_episode_uses_season_path(self):
        svc = SyncService()
        bgm = MagicMock()
        bgm.get_target_season_episode_id.return_value = ("100", "300")

        result = svc._resolve_season_episode(bgm, self._item("episode"), "100", False)

        assert result == ("100", "300")
        bgm.get_movie_main_episode_id.assert_not_called()

    def test_movie_honours_target_episode_override(self):
        """分段映射换算出的目标集号必须传给电影短路径（而非用 item.episode）"""
        svc = SyncService()
        bgm = MagicMock()
        bgm.get_movie_main_episode_id.return_value = ("100", "200")
        item = self._item("movie")
        assert item.episode == 5

        svc._resolve_season_episode(bgm, item, "100", False, target_episode=9)

        # target_sort 应为换算后的 9，而不是媒体库集号 5
        assert bgm.get_movie_main_episode_id.call_args.kwargs["target_sort"] == 9

    def test_season_path_honours_target_episode_override(self):
        """分段映射的目标集号必须优先于 item.episode（剧集路径）"""
        svc = SyncService()
        bgm = MagicMock()
        bgm.get_target_season_episode_id.return_value = ("100", "300")

        svc._resolve_season_episode(
            bgm, self._item("episode"), "100", False, target_episode=9
        )

        assert bgm.get_target_season_episode_id.call_args.kwargs["target_ep"] == 9


class TestVerifySeasonByRelation:
    """bangumi-data 命中条目的季度关系验证

    回归 Emby S02E12「バカとテストと召喚獣にっ！」：bangumi-data 精确命中
    第二季条目（11145），但该原名不含任何季号、日期也对不上，于是被判成
    「只命中了系列根条目」→ 执行阶段爬续集链找第 2 季 → 链上无下一季 →
    报「不存在或集数过多」。
    """

    @staticmethod
    def _ctx(season: int, subject_id: str = "11145", prequels=None, raise_exc=None):
        from app.plugins.builtin.bangumi_data.step import BangumiDataStep

        ctx = MagicMock()
        ctx.item.season = season
        ctx.subject_id = subject_id
        if raise_exc is not None:
            ctx.bgm.search_previous_subjects.side_effect = raise_exc
        else:
            ctx.bgm.search_previous_subjects.return_value = prequels or []
        return ctx, BangumiDataStep

    def test_one_prequel_confirms_second_season(self):
        """前传链长度 1 == season-1 → 命中条目就是第二季"""
        ctx, step = self._ctx(season=2, prequels=[879])
        assert step._verify_season_by_relation(ctx) is True

    def test_no_prequel_rejects_second_season(self):
        """无前传 → 命中条目是第一季，不能当第二季用"""
        ctx, step = self._ctx(season=2, prequels=[])
        assert step._verify_season_by_relation(ctx) is False

    def test_too_many_prequels_rejects(self):
        """前传链长度不等于 season-1 → 不是目标季"""
        ctx, step = self._ctx(season=2, prequels=[1, 2])
        assert step._verify_season_by_relation(ctx) is False

    def test_third_season_needs_two_prequels(self):
        ctx, step = self._ctx(season=3, prequels=[1, 2])
        assert step._verify_season_by_relation(ctx) is True

    def test_max_hops_follows_season(self):
        """回溯层数随 season 取（max_hops=season）：多一跳防截断误判"""
        ctx, step = self._ctx(season=3, prequels=[1, 2])
        step._verify_season_by_relation(ctx)
        ctx.bgm.search_previous_subjects.assert_called_once_with(11145, max_hops=3)

    def test_truncated_longer_chain_is_rejected(self):
        """请求第 2 季但命中第 3 季条目：max_hops 截断不得伪装成 season-1

        回归 review 指出的截断误判：真实前传链长 2（命中条目实为第 3 季），
        若按 max_hops=season-1=1 截断只剩 1 条，会被误判成「就是第 2 季」。
        max_hops=season 后返回 2 条 ≠ season-1，正确拒绝。
        """
        ctx, step = self._ctx(season=2)
        real_chain = [879, 11144]  # 第 2 季、第 1 季（命中条目实为第 3 季）
        ctx.bgm.search_previous_subjects.side_effect = lambda subject_id, max_hops: (
            real_chain[:max_hops]
        )
        assert step._verify_season_by_relation(ctx) is False
        ctx.bgm.search_previous_subjects.assert_called_once_with(11145, max_hops=2)

    def test_exception_falls_back_to_false(self):
        """关系查询异常 → 按无法确认处理，不引入新的失败面"""
        ctx, step = self._ctx(season=2, raise_exc=RuntimeError("network"))
        assert step._verify_season_by_relation(ctx) is False

    def test_missing_subject_id_is_false(self):
        ctx, step = self._ctx(season=2, subject_id="")
        assert step._verify_season_by_relation(ctx) is False

    def test_bgm_unavailable_is_false(self):
        ctx, step = self._ctx(season=2)
        ctx.bgm = None
        assert step._verify_season_by_relation(ctx) is False
