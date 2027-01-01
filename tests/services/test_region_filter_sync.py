"""同步管线制作地区过滤与多账号偏好路由集成测试。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.core.accounts import AccountSyncPreferences, ResolvedUserSyncPreferences
from app.models.sync import CustomItem
from app.services.sync_service import SyncService
from app.services.sync_service.match_trace import MatchTrace


def _make_item(**kwargs) -> CustomItem:
    defaults = {
        "title": "Test Show",
        "ori_title": "Test Show",
        "season": 1,
        "episode": 1,
        "release_date": "2025-01-01",
        "user_name": "shared_user",
        "media_type": "episode",
        "source": "emby",
    }
    defaults.update(kwargs)
    return CustomItem(**defaults)


def _mock_bgm(username: str) -> MagicMock:
    bgm = MagicMock()
    bgm.username = username
    bgm.is_api_unreachable.return_value = False
    bgm.get_subject.return_value = {
        "id": 999,
        "type": 2,
        "name": "Test",
        "meta_tags": ["中国"],
    }
    return bgm


def _prefs(
    *,
    allowed_regions: tuple[str, ...] = (),
    enable_real_action: bool = False,
    movie_playback_start_mark_watching: bool = True,
    movie_mark_subject_completed: bool = True,
    anime_mark_subject_completed: bool = False,
    overrides: frozenset[str] = frozenset(),
) -> AccountSyncPreferences:
    return AccountSyncPreferences(
        movie_playback_start_mark_watching=movie_playback_start_mark_watching,
        movie_mark_subject_completed=movie_mark_subject_completed,
        anime_mark_subject_completed=anime_mark_subject_completed,
        enable_real_action=enable_real_action,
        allowed_regions=allowed_regions,
        overrides=overrides,
    )


class TestRegionFilterSingleAccount:
    def test_region_mismatch_ignored_no_extra_get_subject_no_notif(self):
        svc = SyncService()
        bgm = _mock_bgm("alice")
        prefs_a = _prefs(
            allowed_regions=("jp",), overrides=frozenset({"allowed_regions"})
        )
        user_prefs = ResolvedUserSyncPreferences(
            global_prefs=prefs_a,
            per_section={"bangumi-a": prefs_a},
            any_enable_real_action=False,
            any_movie_playback_start=True,
            union_allowed_regions=("jp",),
            needs_subject_filter=True,
        )

        def fake_match(
            item,
            actual_source,
            *,
            is_movie_watching=False,
            enable_real_action=None,
            subject_info_out=None,
        ):
            if subject_info_out is not None:
                subject_info_out.update(
                    {"id": 999, "type": 2, "name": "凡人修仙传", "meta_tags": ["中国"]}
                )
            trace = MatchTrace(final_subject_id="999", final_match_method="api_search")
            return "999", True, None, trace

        with (
            patch.object(svc, "_check_idempotent_skip", return_value=None),
            patch.object(svc, "_normalize_custom_item_params", return_value=None),
            patch.object(
                svc, "_resolve_user_sync_preferences", return_value=user_prefs
            ),
            patch.object(svc, "_get_bangumi_api_for_user", return_value=bgm),
            patch.object(
                svc,
                "_get_bangumi_account_targets_for_user",
                return_value=[("bangumi-a", bgm)],
            ),
            patch.object(svc._orchestrator, "_match_subject", side_effect=fake_match),
            patch("app.services.sync_service.database_manager") as mock_db,
            patch("app.services.sync_service.notification_service") as mock_notif,
        ):
            mock_db.get_subject_region_override.return_value = None
            mock_db.log_sync_record.return_value = 1
            resp = svc.sync_custom_item(_make_item(), source="emby")

        assert resp.status == "ignored"
        bgm.get_subject.assert_not_called()
        mock_db.log_sync_record.assert_called_once()
        kwargs = mock_db.log_sync_record.call_args.kwargs
        assert kwargs["status"] == "ignored"
        assert kwargs["subject_id"] == "999"
        stages = [s["stage"] for s in kwargs["match_trace"]["steps"]]
        assert "subject_filter" in stages
        # 只发 request_received，不发 bangumi_id_found / mark_failed
        notified_events = [c.args[0] for c in mock_notif.notify.call_args_list]
        assert "bangumi_id_found" not in notified_events
        assert "mark_failed" not in notified_events

    def test_layer0_override_allows_item_and_invalidate_clears_cache(self):
        svc = SyncService()
        svc._match_cache[("dummy",)] = (("1", True, ""), {}, 1.0)
        svc.invalidate_match_cache()
        assert svc._match_cache == {}

        bgm = _mock_bgm("alice")
        prefs_a = _prefs(
            allowed_regions=("jp",), overrides=frozenset({"allowed_regions"})
        )
        user_prefs = ResolvedUserSyncPreferences(
            global_prefs=prefs_a,
            per_section={"bangumi-a": prefs_a},
            any_enable_real_action=False,
            any_movie_playback_start=True,
            union_allowed_regions=("jp",),
            needs_subject_filter=True,
        )
        trace = MatchTrace(final_subject_id="999", final_match_method="api_search")
        with (
            patch.object(
                svc,
                "_get_bangumi_account_targets_for_user",
                return_value=[("bangumi-a", bgm)],
            ),
            patch("app.services.sync_service.database_manager") as mock_db,
        ):
            mock_db.get_subject_region_override.return_value = "jp"
            eligible, skipped, summary = svc._orchestrator._evaluate_subject_targets(
                _make_item(),
                "999",
                trace,
                user_prefs,
                {"id": 999, "type": 2, "meta_tags": ["中国"]},
                bgm,
            )

        assert len(eligible) == 1
        assert skipped == []
        assert summary["detection_source"] == "manual_override"

    def test_custom_mapping_exempts_region_filter_but_respects_real_action(self):
        svc = SyncService()
        bgm_a = _mock_bgm("alice")
        bgm_b = _mock_bgm("bob")
        prefs_a = _prefs(
            allowed_regions=("jp",),
            enable_real_action=False,
            overrides=frozenset({"allowed_regions", "enable_real_action"}),
        )
        prefs_b = _prefs(
            allowed_regions=("jp",),
            enable_real_action=True,
            overrides=frozenset({"allowed_regions", "enable_real_action"}),
        )
        user_prefs = ResolvedUserSyncPreferences(
            global_prefs=prefs_a,
            per_section={"bangumi-a": prefs_a, "bangumi-b": prefs_b},
            any_enable_real_action=True,
            any_movie_playback_start=True,
            union_allowed_regions=("jp",),
            needs_subject_filter=True,
        )
        # 动画：自定义映射豁免地区过滤，两账号均放行
        trace_anime = MatchTrace(
            final_subject_id="100", final_match_method="custom_mapping"
        )
        with patch.object(
            svc,
            "_get_bangumi_account_targets_for_user",
            return_value=[("bangumi-a", bgm_a), ("bangumi-b", bgm_b)],
        ):
            eligible, skipped, _ = svc._orchestrator._evaluate_subject_targets(
                _make_item(),
                "100",
                trace_anime,
                user_prefs,
                {"id": 100, "type": 2, "meta_tags": ["中国"]},
                bgm_a,
            )
        assert [s for s, _, _ in eligible] == ["bangumi-a", "bangumi-b"]
        assert skipped == []

        # 三次元：即使自定义映射，关闭 enable_real_action 的账号仍跳过
        trace_real = MatchTrace(
            final_subject_id="200", final_match_method="custom_mapping"
        )
        with patch.object(
            svc,
            "_get_bangumi_account_targets_for_user",
            return_value=[("bangumi-a", bgm_a), ("bangumi-b", bgm_b)],
        ):
            eligible, skipped, _ = svc._orchestrator._evaluate_subject_targets(
                _make_item(),
                "200",
                trace_real,
                user_prefs,
                {"id": 200, "type": 6, "meta_tags": ["日本"]},
                bgm_a,
            )
        assert [s for s, _, _ in eligible] == ["bangumi-b"]
        assert [o["section"] for o in skipped] == ["bangumi-a"]
        assert skipped[0]["status"] == "ignored"


class TestMultiAccountRoutingAndNotifications:
    def test_lead_account_promoted_and_ignored_account_never_triggers_mark_failed(self):
        svc = SyncService()
        bgm_a = _mock_bgm("alice")
        bgm_b = _mock_bgm("bob")
        prefs_a = _prefs(
            allowed_regions=("jp",), overrides=frozenset({"allowed_regions"})
        )
        prefs_b = _prefs(
            allowed_regions=(),
            anime_mark_subject_completed=True,
            overrides=frozenset({"allowed_regions", "anime_mark_subject_completed"}),
        )
        user_prefs = ResolvedUserSyncPreferences(
            global_prefs=prefs_a,
            per_section={"bangumi-a": prefs_a, "bangumi-b": prefs_b},
            any_enable_real_action=False,
            any_movie_playback_start=True,
            union_allowed_regions=(),
            needs_subject_filter=True,
        )

        def fake_match(
            item,
            actual_source,
            *,
            is_movie_watching=False,
            enable_real_action=None,
            subject_info_out=None,
        ):
            if subject_info_out is not None:
                subject_info_out.update(
                    {"id": 999, "type": 2, "name": "国漫", "meta_tags": ["中国"]}
                )
            return (
                "999",
                True,
                None,
                MatchTrace(final_subject_id="999", final_match_method="api_search"),
            )

        fake_exec = MagicMock()
        fake_exec.terminal = None
        fake_exec.current_outputs = {
            "subject_id": "999",
            "episode_id": "888",
            "bgm_title": "国漫",
            "mark_status": 2,
            "message": "已标记看过",
        }

        with (
            patch.object(svc, "_check_idempotent_skip", return_value=None),
            patch.object(svc, "_normalize_custom_item_params", return_value=None),
            patch.object(
                svc, "_resolve_user_sync_preferences", return_value=user_prefs
            ),
            patch.object(svc, "_get_bangumi_api_for_user", return_value=bgm_a),
            patch.object(
                svc,
                "_get_bangumi_account_targets_for_user",
                return_value=[("bangumi-a", bgm_a), ("bangumi-b", bgm_b)],
            ),
            patch.object(svc._orchestrator, "_match_subject", side_effect=fake_match),
            patch.object(
                svc._orchestrator, "_run_execution_pipeline", return_value=fake_exec
            ) as mock_run_exec,
            patch.object(svc, "_apply_sync_status"),
            patch.object(svc, "_mark_subject_completed_if_needed") as mock_completed,
            patch("app.services.sync_service.database_manager") as mock_db,
            patch("app.services.sync_service.notification_service") as mock_notif,
        ):
            mock_db.get_subject_region_override.return_value = None
            mock_db.log_sync_record.return_value = 2
            resp = svc.sync_custom_item(_make_item(), source="emby")

        assert resp.status == "success"
        # 提升 bob（eligible[0]）作为执行管线主账号
        assert mock_run_exec.call_args.args[0] is bgm_b
        # bob 的独立完结偏好被传入
        assert mock_completed.call_args.kwargs.get("prefs") is prefs_b
        # 账号结果保持原登记顺序，alice 为 ignored，bob 为 primary success
        outcomes = resp.data["account_results"]
        assert [(o["section"], o["status"], o["primary"]) for o in outcomes] == [
            ("bangumi-a", "ignored", False),
            ("bangumi-b", "success", True),
        ]
        # 通知绝不对 ignored 账号发 mark_failed
        for c in mock_notif.notify.call_args_list:
            assert c.args[0] != "mark_failed"

    def test_sync_movie_watching_skips_only_account_that_disabled_it(self):
        svc = SyncService()
        bgm_a = _mock_bgm("alice")
        bgm_b = _mock_bgm("bob")
        bgm_b.ensure_subject_watching.return_value = 1
        prefs_a = _prefs(
            movie_playback_start_mark_watching=False,
            overrides=frozenset({"movie_playback_start_mark_watching"}),
        )
        prefs_b = _prefs(
            movie_playback_start_mark_watching=True,
            overrides=frozenset({"movie_playback_start_mark_watching"}),
        )
        user_prefs = ResolvedUserSyncPreferences(
            global_prefs=prefs_b,
            per_section={"bangumi-a": prefs_a, "bangumi-b": prefs_b},
            any_enable_real_action=False,
            any_movie_playback_start=True,
            union_allowed_regions=(),
            needs_subject_filter=False,
        )
        movie_item = _make_item(
            media_type="movie", episode=0, sync_action="mark_watching"
        )
        with (
            patch.object(
                svc, "_resolve_user_sync_preferences", return_value=user_prefs
            ),
            patch.object(svc, "_check_user_permission", return_value=(True, "")),
            patch.object(svc, "_is_title_blocked", return_value=False),
            patch.object(
                svc,
                "_find_matching_subject",
                return_value=(
                    "777",
                    True,
                    None,
                    MatchTrace(final_subject_id="777", final_match_method="api_search"),
                ),
            ),
            patch.object(svc, "_get_bangumi_api_for_user", return_value=bgm_a),
            patch.object(
                svc,
                "_get_bangumi_account_targets_for_user",
                return_value=[("bangumi-a", bgm_a), ("bangumi-b", bgm_b)],
            ),
            patch("app.services.sync_service.database_manager"),
            patch("app.services.sync_service.notification_service"),
        ):
            resp = svc.sync_movie_watching(movie_item, source="emby")

        assert resp.status == "success"
        bgm_a.ensure_subject_watching.assert_not_called()
        bgm_b.ensure_subject_watching.assert_called_once_with("777")
        outcomes = resp.data["account_results"]
        assert [(o["section"], o["status"]) for o in outcomes] == [
            ("bangumi-a", "ignored"),
            ("bangumi-b", "success"),
        ]

    def test_archive_hit_projects_subject_info_and_skips_get_subject(self):
        from app.plugins.builtin.bangumi_archive.api_shortcut import ShortcutResult
        from app.plugins.builtin.bangumi_archive.step import ArchiveShortcutStep
        from app.services.matching.context import MatchContext
        from app.services.matching.pipeline import MatchPipeline
        from app.services.matching.steps.api_search_main import APISearchStep

        svc = SyncService()
        bgm = _mock_bgm("alice")
        archive_subject = {
            "id": 999,
            "type": 2,
            "platform": "TV",
            "name": "Test CN",
            "name_cn": "测试国漫",
            "summary": "长简介" * 20,
            "meta_tags": ["中国"],
            "tags": [{"name": "中国", "count": 10}],
            "infobox": [],
        }
        bgm._archive.enabled = True
        bgm._archive.try_search.return_value = ShortcutResult(
            True, [archive_subject], "archive_hit", "exact"
        )
        bgm.title_diff_ratio.return_value = 1.0

        item = _make_item(title="测试国漫", ori_title="Test CN")
        trace = MatchTrace()
        ctx = MatchContext(
            item=item,
            bgm=bgm,
            trace=trace,
            service=svc,
            enable_real_action=False,
        )
        with (
            patch.object(svc, "_get_bangumi_api_for_user", return_value=bgm),
            patch.object(svc, "_get_match_confidence_threshold", return_value=0.6),
            patch(
                "app.services.matching.arbiter.policy_from_config",
                return_value=MagicMock(enabled=False),
            ),
        ):
            match_result = MatchPipeline([ArchiveShortcutStep(), APISearchStep()]).run(
                ctx
            )

        assert match_result.subject_id == "999"
        assert match_result.matched_subject_info is not None
        assert match_result.matched_subject_info["meta_tags"] == ["中国"]
        assert "summary" not in match_result.matched_subject_info

        prefs_a = _prefs(
            allowed_regions=("jp",), overrides=frozenset({"allowed_regions"})
        )
        user_prefs = ResolvedUserSyncPreferences(
            global_prefs=prefs_a,
            per_section={"bangumi-a": prefs_a},
            any_enable_real_action=False,
            any_movie_playback_start=True,
            union_allowed_regions=("jp",),
            needs_subject_filter=True,
        )
        with (
            patch.object(
                svc,
                "_get_bangumi_account_targets_for_user",
                return_value=[("bangumi-a", bgm)],
            ),
            patch("app.services.sync_service.database_manager") as mock_db,
        ):
            mock_db.get_subject_region_override.return_value = None
            eligible, skipped, _summary = svc._orchestrator._evaluate_subject_targets(
                item,
                "999",
                trace,
                user_prefs,
                match_result.matched_subject_info,
                bgm,
            )

        assert eligible == []
        assert len(skipped) == 1
        assert skipped[0]["status"] == "ignored"
        bgm.get_subject.assert_not_called()
