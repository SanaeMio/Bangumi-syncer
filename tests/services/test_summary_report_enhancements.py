"""追番总结自然周期、海报墙结构化字段、内置海报墙邮件模板与 LLM 降级测试。"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.core.config import ConfigManager
from app.models.summary import SummaryJobCreate, SummaryJobResponse, SummaryJobUpdate
from app.services.llm.models import StreamChunk
from app.services.summary.models import SummaryJobConfig, SummaryRecord
from app.services.summary.report_fields import (
    build_local_fallback_summary,
    build_report_fields,
    resolve_calendar_bounds,
)
from app.services.summary.service import SummaryService
from app.utils.notifier.template_manager import NotificationTemplateManager


def _make_record(**overrides) -> SummaryRecord:
    base = {
        "id": 1,
        "timestamp": "2026-04-08 21:00:00",
        "user_name": "alice",
        "title": "Frieren",
        "bgm_title": "葬送的芙莉莲",
        "season": 1,
        "episode": 10,
        "media_type": "episode",
        "source": "emby",
        "status": "success",
        "subject_id": "400602",
        "episode_id": "123456",
    }
    base.update(overrides)
    return SummaryRecord(**base)


class TestResolveCalendarBounds:
    """自然周期边界计算测试。"""

    def test_previous_week_monday_sunday_and_year_boundary(self):
        # 2026-04-13 是周一 → 上周 2026-04-06（周一）~ 2026-04-12（周日）
        assert resolve_calendar_bounds(
            "previous_week", datetime(2026, 4, 13, 9, 0)
        ) == (
            "2026-04-06",
            "2026-04-12",
        )
        # 2026-04-19 是周日 → 上周同样是 2026-04-06 ~ 2026-04-12
        assert resolve_calendar_bounds(
            "previous_week", datetime(2026, 4, 19, 23, 59)
        ) == (
            "2026-04-06",
            "2026-04-12",
        )
        # 跨年：2026-01-01（周四）→ 2025-12-22 ~ 2025-12-28
        assert resolve_calendar_bounds("previous_week", datetime(2026, 1, 1, 8, 0)) == (
            "2025-12-22",
            "2025-12-28",
        )

    def test_previous_month_regular_year_boundary_and_leap_year(self):
        assert resolve_calendar_bounds(
            "previous_month", datetime(2026, 4, 1, 9, 0)
        ) == (
            "2026-03-01",
            "2026-03-31",
        )
        # 跨年：1 月 → 上年 12 月
        assert resolve_calendar_bounds(
            "previous_month", datetime(2026, 1, 15, 0, 0)
        ) == (
            "2025-12-01",
            "2025-12-31",
        )
        # 闰年 2 月
        assert resolve_calendar_bounds(
            "previous_month", datetime(2024, 3, 2, 10, 0)
        ) == (
            "2024-02-01",
            "2024-02-29",
        )
        # 平年 2 月
        assert resolve_calendar_bounds(
            "previous_month", datetime(2025, 3, 2, 10, 0)
        ) == (
            "2025-02-01",
            "2025-02-28",
        )

    def test_empty_or_invalid_returns_none(self):
        assert resolve_calendar_bounds("", datetime(2026, 4, 13)) is None
        assert resolve_calendar_bounds("rolling", datetime(2026, 4, 13)) is None


class TestBuildLocalFallbackSummary:
    """LLM 不可用时的本地确定性摘要生成测试。"""

    def test_grouped_summary_deduplicates_episodes_and_handles_movies(self):
        records = [
            _make_record(
                id=1, episode=10, episode_id="101", timestamp="2026-04-07 20:00:00"
            ),
            # 同一集重复同步应去重
            _make_record(
                id=2, episode=10, episode_id="101", timestamp="2026-04-07 20:05:00"
            ),
            _make_record(
                id=3, episode=11, episode_id="102", timestamp="2026-04-08 21:00:00"
            ),
            _make_record(
                id=4,
                title="Suzume",
                bgm_title="铃芽之旅",
                season=1,
                episode=1,
                media_type="movie",
                subject_id="362577",
                episode_id="999",
                timestamp="2026-04-09 22:00:00",
            ),
        ]
        text = build_local_fallback_summary(records, "2026-04-06", "2026-04-12")
        assert "2026-04-06 ~ 2026-04-12" in text
        assert "共观看 2 部作品、去重 3 集（成功同步 4 条，活跃 3 天）" in text
        assert "1. 《葬送的芙莉莲》：2 集（至 S1E11）" in text
        assert "2. 《铃芽之旅》：1 集（剧场版）" in text

    def test_failed_only_and_empty_records(self):
        failed = [_make_record(status="error")]
        failed_text = build_local_fallback_summary(failed, "2026-04-06", "2026-04-12")
        assert "暂无成功标记的观看进度" in failed_text

        empty_text = build_local_fallback_summary([], "2026-04-06", "2026-04-12")
        assert "还没有追番同步记录" in empty_text

    def test_truncates_beyond_top_8_works(self):
        records = [
            _make_record(
                id=i,
                title=f"Anime {i}",
                bgm_title=f"番剧{i}",
                subject_id=str(1000 + i),
                episode_id=str(2000 + i),
            )
            for i in range(1, 11)
        ]
        text = build_local_fallback_summary(records, "2026-04-06", "2026-04-12")
        assert "另有其余 2 部作品未一一列出" in text


class TestBuildReportFieldsAndTemplate:
    """结构化统计字段、封面解析与内置 summary-posters 模板渲染测试。"""

    def test_report_fields_with_mocked_covers_and_html_render(self):
        records = [
            _make_record(
                id=1,
                bgm_title="葬送的芙莉莲 <S1>",
                subject_id="400602",
                episode=10,
                episode_id="1001",
                source="emby",
                timestamp="2026-04-06 20:00:00",
            ),
            _make_record(
                id=2,
                bgm_title="葬送的芙莉莲 <S1>",
                subject_id="400602",
                episode=11,
                episode_id="1002",
                source="emby",
                timestamp="2026-04-06 20:30:00",
            ),
            _make_record(
                id=3,
                bgm_title="迷宫饭",
                subject_id="395378",
                episode=5,
                episode_id="2001",
                source="trakt",
                timestamp="2026-04-08 21:00:00",
            ),
            _make_record(
                id=4,
                bgm_title="失败条目",
                subject_id="999999",
                status="error",
                timestamp="2026-04-08 22:00:00",
            ),
        ]

        mock_api = MagicMock()

        def _get_subject(sid: int, use_archive: bool = False):
            return {
                "images": {
                    "medium": f"https://lain.bgm.tv/pic/cover/m/{sid}.jpg",
                }
            }

        mock_api.get_subject.side_effect = _get_subject

        with (
            patch(
                "app.services.summary.report_fields.get_shared_bangumi_api",
                return_value=mock_api,
            ),
            patch(
                "app.services.summary.report_fields.config_manager.get",
                return_value="https://img.example.com",
            ),
        ):
            fields = build_report_fields(
                records, "2026-04-06", "2026-04-12", job_name="上周总结"
            )

        assert fields["report_works"] == 2
        assert fields["report_unique"] == 3
        assert fields["report_success"] == 3
        assert fields["report_failed"] == 1
        assert fields["report_active"] == 2
        assert fields["report_period_days"] == 7
        assert fields["report_peak"] == "2026-04-06"
        assert fields["report_peak_count"] == 2
        assert fields["report_poster_count"] == 2
        assert fields["report_no_posters_display"] == "none"

        assert fields["poster_1_display"] == "table-cell"
        assert (
            fields["poster_1_url"] == "https://img.example.com/pic/cover/m/400602.jpg"
        )
        assert fields["poster_1_link"] == "https://bgm.tv/subject/400602"
        assert fields["poster_1_count"] == 2
        assert (
            fields["poster_2_url"] == "https://img.example.com/pic/cover/m/395378.jpg"
        )
        assert fields["poster_3_display"] == "none"

        assert fields["rank_1_title"] == "葬送的芙莉莲 <S1>"
        assert fields["rank_1_progress"] == "S1E11"
        assert fields["rank_2_title"] == "迷宫饭"
        assert fields["rank_3_display"] == "none"

        assert fields["day_1_display"] == "table-cell"
        assert fields["day_1_count"] == 2
        assert fields["day_7_display"] == "table-cell"
        assert fields["day_8_display"] == "none"

        # 验证内置 summary-posters 模板（HTML + TXT）可自动发现、完整渲染并自动转义
        variables = {
            "payload_title": "📊 追番总结 - 上周总结",
            "date_range": "2026-04-06 ~ 2026-04-12",
            "summary_text": "本周看了<script>alert(1)</script>很过瘾！",
            "timestamp": "2026-04-13 09:00:00",
            **fields,
        }
        rendered_email = NotificationTemplateManager().render_email(
            variables, template_name="summary-posters"
        )
        assert rendered_email["subject"] == "📊 追番总结 - 上周总结"
        rendered = rendered_email["html"] or ""
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
        assert "&lt;S1&gt;" in rendered
        assert "https://img.example.com/pic/cover/m/400602.jpg" in rendered
        assert "{poster_1_url}" not in rendered
        assert "{report_works}" not in rendered
        assert "{rank_1_title}" not in rendered
        assert "本周看了<script>alert(1)</script>很过瘾！" in (
            rendered_email["body"] or ""
        )


class TestSummaryServiceEnhancements:
    """SummaryService 自然周期查询、结构化字段透传与 LLM 降级行为测试。"""

    def test_query_records_uses_calendar_bounds_ignoring_incremental_memory(self):
        mock_db = MagicMock()
        mock_db.get_records_in_date_range.return_value = [
            {
                "id": 10,
                "timestamp": "2026-04-08 21:00:00",
                "user_name": "alice",
                "title": "Frieren",
                "bgm_title": "葬送的芙莉莲",
                "season": 1,
                "episode": 10,
                "media_type": "episode",
                "source": "emby",
                "status": "success",
                "subject_id": "400602",
                "episode_id": "123456",
            }
        ]
        mock_memory = MagicMock()

        with (
            patch("app.services.summary.service.database_manager", mock_db),
            patch("app.services.summary.service.datetime") as mock_dt,
        ):
            mock_dt.now.return_value = datetime(2026, 4, 13, 9, 0, 0)
            service = SummaryService()
            service.memory = mock_memory
            cfg = SummaryJobConfig(
                name="周报",
                lookback_days=1,
                report_period="previous_week",
                memory_limit=5,
            )
            records, date_from, date_to = service._query_records(cfg, incremental=True)

        assert (date_from, date_to) == ("2026-04-06", "2026-04-12")
        mock_memory.recent.assert_not_called()
        assert len(records) == 1
        assert records[0].subject_id == "400602"
        assert records[0].episode_id == "123456"

    @pytest.mark.asyncio
    async def test_execute_job_llm_exception_triggers_local_fallback_when_enabled(self):
        mock_db = MagicMock()
        mock_db.get_records_in_date_range.return_value = [
            {
                "id": 1,
                "timestamp": "2026-04-08 21:00:00",
                "user_name": "alice",
                "title": "Frieren",
                "bgm_title": "葬送的芙莉莲",
                "season": 1,
                "episode": 10,
                "media_type": "episode",
                "source": "emby",
                "status": "success",
                "subject_id": "400602",
                "episode_id": "123456",
            }
        ]

        failing_client = MagicMock()

        def _boom(messages, **kwargs):
            async def _gen():
                raise RuntimeError("upstream timeout")
                yield  # pragma: no cover

            return _gen()

        failing_client.stream_chat = MagicMock(side_effect=_boom)

        mock_memory = MagicMock()
        mock_memory.get_task_run_ids.return_value = set()
        mock_memory.recent.return_value = []
        mock_memory.related.return_value = []
        mock_memory.extract_and_store = AsyncMock()

        with (
            patch("app.services.summary.service.database_manager", mock_db),
            patch(
                "app.services.summary.service.get_llm_client",
                return_value=failing_client,
            ),
            patch("app.services.summary.service.notification_service") as mock_notify,
            patch(
                "app.services.summary.report_fields._resolve_cover_url",
                return_value="https://lain.bgm.tv/pic/cover/m/400602.jpg",
            ),
        ):
            service = SummaryService()
            service.memory = mock_memory
            cfg = SummaryJobConfig(
                name="周报",
                report_period="previous_week",
                llm_fallback=True,
                memory_limit=5,
            )
            executed = await service.execute_job(cfg)

        assert executed is True
        mock_memory.extract_and_store.assert_not_called()
        mock_notify.notify.assert_called_once()
        kwargs = mock_notify.notify.call_args.kwargs
        assert kwargs["model"] == "local-fallback"
        assert "本地同步记录汇总" in kwargs["summary_text"]
        assert kwargs["report_works"] == 1
        assert kwargs["poster_1_url"] == "https://lain.bgm.tv/pic/cover/m/400602.jpg"

    @pytest.mark.asyncio
    async def test_execute_job_empty_llm_content_triggers_fallback_when_enabled(self):
        mock_db = MagicMock()
        mock_db.get_records_in_date_range.return_value = []

        empty_client = MagicMock()

        def _empty(messages, **kwargs):
            async def _gen():
                yield StreamChunk(type="text_delta", text="", model="gpt-test")

            return _gen()

        empty_client.stream_chat = MagicMock(side_effect=_empty)

        with (
            patch("app.services.summary.service.database_manager", mock_db),
            patch(
                "app.services.summary.service.get_llm_client",
                return_value=empty_client,
            ),
            patch("app.services.summary.service.notification_service") as mock_notify,
        ):
            service = SummaryService()
            cfg = SummaryJobConfig(name="周报", llm_fallback=True)
            await service.execute_job(cfg)

        mock_notify.notify.assert_called_once()
        kwargs = mock_notify.notify.call_args.kwargs
        assert kwargs["model"] == "local-fallback"
        assert "还没有追番同步记录" in kwargs["summary_text"]

    @pytest.mark.asyncio
    async def test_execute_job_llm_exception_sends_failure_when_fallback_disabled(self):
        mock_db = MagicMock()
        mock_db.get_records_in_date_range.return_value = []

        failing_client = MagicMock()

        def _boom(messages, **kwargs):
            async def _gen():
                raise RuntimeError("upstream timeout")
                yield  # pragma: no cover

            return _gen()

        failing_client.stream_chat = MagicMock(side_effect=_boom)

        with (
            patch("app.services.summary.service.database_manager", mock_db),
            patch(
                "app.services.summary.service.get_llm_client",
                return_value=failing_client,
            ),
            patch("app.services.summary.service.notification_service") as mock_notify,
        ):
            service = SummaryService()
            cfg = SummaryJobConfig(name="周报", llm_fallback=False)
            await service.execute_job(cfg)

        mock_notify.notify.assert_called_once()
        kwargs = mock_notify.notify.call_args.kwargs
        assert "upstream timeout" in kwargs["summary_text"]
        assert "本地同步记录汇总" not in kwargs["summary_text"]


class TestSummaryConfigAndApiRoundTrip:
    """配置模型、API Pydantic 校验与 INI 读写往返测试。"""

    def test_from_config_dict_parses_and_sanitizes_new_fields(self):
        cfg = SummaryJobConfig.from_config_dict(
            {
                "name": "月报",
                "report_period": "previous_month",
                "llm_fallback": "true",
            }
        )
        assert cfg.report_period == "previous_month"
        assert cfg.llm_fallback is True

        invalid = SummaryJobConfig.from_config_dict(
            {
                "name": "非法周期",
                "report_period": "next_decade",
                "llm_fallback": "false",
            }
        )
        assert invalid.report_period == ""
        assert invalid.llm_fallback is False

    def test_pydantic_models_validate_report_period_and_llm_fallback(self):
        created = SummaryJobCreate(
            name="周报",
            report_period="previous_week",
            llm_fallback=True,
        )
        assert created.report_period == "previous_week"
        assert created.llm_fallback is True

        updated = SummaryJobUpdate(report_period="previous_month", llm_fallback=False)
        assert updated.report_period == "previous_month"
        assert updated.llm_fallback is False

        resp = SummaryJobResponse.from_config_dict(
            {"name": "周报", "report_period": "previous_week", "llm_fallback": "true"}
        )
        assert resp.report_period == "previous_week"
        assert resp.llm_fallback is True

        with pytest.raises(ValidationError):
            SummaryJobCreate(name="非法", report_period="invalid_period")

    def test_config_manager_summary_round_trip(self, tmp_path, monkeypatch):
        ini_path = tmp_path / "config.ini"
        ini_path.write_text("[dev]\ndebug = false\n", encoding="utf-8")
        monkeypatch.setenv("CONFIG_FILE", str(ini_path))

        cm = ConfigManager()
        cm.save_summary_config(
            {
                "name": "上周回顾",
                "enabled": True,
                "cron": "0 9 * * 1",
                "lookback_days": 7,
                "report_period": "previous_week",
                "llm_fallback": True,
                "user_name": "",
                "max_records": -1,
                "memory_limit": 0,
                "related_limit": 0,
                "thinking_level": "off",
                "system_prompt": "总结上周番剧",
            }
        )
        cm.reload_config()
        configs = cm.get_summary_configs()
        assert len(configs) == 1
        assert configs[0]["report_period"] == "previous_week"
        assert str(configs[0]["llm_fallback"]).lower() == "true"
