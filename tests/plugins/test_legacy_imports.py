"""旧 import 路径必须仍指向迁入插件包后的同一模块对象。"""

from __future__ import annotations

import sys


def test_feiniu_scheduler_alias_is_same_module() -> None:
    import app.plugins.builtin.feiniu.scheduler
    import app.services.feiniu.scheduler

    assert (
        sys.modules["app.services.feiniu.scheduler"]
        is sys.modules["app.plugins.builtin.feiniu.scheduler"]
    )
    assert (
        app.services.feiniu.scheduler.feiniu_scheduler
        is app.plugins.builtin.feiniu.scheduler.feiniu_scheduler
    )


def test_trakt_api_alias_is_same_module() -> None:
    import app.api.trakt
    import app.plugins.builtin.trakt.api

    assert sys.modules["app.api.trakt"] is sys.modules["app.plugins.builtin.trakt.api"]
    assert app.api.trakt.router is app.plugins.builtin.trakt.api.router


def test_bangumi_data_package_alias_is_same_module() -> None:
    import app.plugins.builtin.bangumi_data.data
    import app.utils.bangumi_data

    assert (
        sys.modules["app.utils.bangumi_data"]
        is sys.modules["app.plugins.builtin.bangumi_data.data"]
    )
    assert (
        app.utils.bangumi_data.bangumi_data
        is app.plugins.builtin.bangumi_data.data.bangumi_data
    )


def test_llm_assist_alias_is_same_module() -> None:
    import app.plugins.builtin.llm_match.assist
    import app.services.matching.llm_assist

    assert (
        sys.modules["app.services.matching.llm_assist"]
        is sys.modules["app.plugins.builtin.llm_match.assist"]
    )
    assert (
        app.services.matching.llm_assist.get_scenario_runtime
        is app.plugins.builtin.llm_match.assist.get_scenario_runtime
    )


def test_archive_shortcut_step_alias_is_same_class() -> None:
    import app.plugins.builtin.bangumi_archive.step
    import app.services.matching.steps.archive_shortcut

    assert (
        sys.modules["app.services.matching.steps.archive_shortcut"]
        is sys.modules["app.plugins.builtin.bangumi_archive.step"]
    )
    assert (
        app.services.matching.steps.archive_shortcut.ArchiveShortcutStep
        is app.plugins.builtin.bangumi_archive.step.ArchiveShortcutStep
    )


def test_notify_channel_classes_reexport_same_object() -> None:
    from app.plugins.builtin.notify_email.channel import EmailChannel as plugin_email
    from app.plugins.builtin.notify_webhook.channel import (
        WebhookChannel as plugin_webhook,
    )
    from app.utils.notifier.channels_impl import EmailChannel, WebhookChannel

    assert EmailChannel is plugin_email
    assert WebhookChannel is plugin_webhook


def test_replay_scheduler_alias_is_same_module() -> None:
    import app.plugins.builtin.bangumi_replay.scheduler
    import app.services.bangumi_replay_scheduler

    assert (
        sys.modules["app.services.bangumi_replay_scheduler"]
        is sys.modules["app.plugins.builtin.bangumi_replay.scheduler"]
    )
    assert (
        app.services.bangumi_replay_scheduler.bangumi_replay_scheduler
        is app.plugins.builtin.bangumi_replay.scheduler.bangumi_replay_scheduler
    )
