"""搬走的宿主兼容层不应再存在。"""

from __future__ import annotations

import importlib.util


def _gone(name: str) -> None:
    assert importlib.util.find_spec(name) is None, name


def test_moved_api_modules_are_gone() -> None:
    for name in (
        "app.api.feiniu",
        "app.api.fongmi",
        "app.api.trakt",
        "app.api.bangumi_archive",
        "app.api.bangumi_replay",
        "app.api.summary_jobs",
        "app.api.airing_calendar",
    ):
        _gone(name)


def test_moved_service_packages_are_gone() -> None:
    for name in (
        "app.services.feiniu",
        "app.services.fongmi",
        "app.services.trakt",
        "app.services.plex",
        "app.services.emby",
        "app.services.jellyfin",
        "app.services.custom",
        "app.services.summary",
        "app.services.memory",
        "app.services.llm_match_scheduler",
        "app.services.matching.llm_assist",
        "app.utils.bangumi_data",
        "app.utils.bangumi_archive",
        "app.utils.notifier.channels_impl",
        "app.models.trakt",
        "app.core.database.feiniu",
        "app.core.database.trakt",
    ):
        _gone(name)
