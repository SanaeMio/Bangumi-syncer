from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(
                name="ssl_verify", type="boolean", label="校验证书", default=True
            ),
            PluginField(
                name="update_cron",
                type="cron",
                label="检查更新时间",
                default="0 8 * * 3",
            ),
            PluginField(
                name="data_dir", type="path", label="数据目录", default="./data/archive"
            ),
            PluginField(
                name="min_disk_space_mb",
                type="integer",
                label="最小剩余磁盘(MB)",
                default=3000,
            ),
            PluginField(
                name="use_bktree",
                type="boolean",
                label="模糊标题索引",
                default=False,
                advanced=True,
            ),
        ]
    )

    def on_enable(self, ctx: PluginContext) -> None:
        from app.core.dashboard_registry import (
            DashboardCard,
            height_for_rows,
            register_card,
        )
        from app.core.scheduler_registry import JobSpec, scheduler_registry
        from app.plugins.builtin.bangumi_archive.archive import bangumi_archive
        from app.plugins.builtin.bangumi_archive.scheduler import (
            bangumi_archive_scheduler,
        )
        from app.plugins.builtin.bangumi_archive.step import ArchiveShortcutStep

        ctx.hooks.register_match_step(ArchiveShortcutStep(), priority=200)
        scheduler_registry.register_spec(
            JobSpec(
                scheduler_id="bangumi_archive",
                runner=bangumi_archive_scheduler,
                pre_reload_hook=bangumi_archive.reload_config,
            )
        )
        scheduler_registry.set_display_name("bangumi_archive", "Bangumi Archive")
        register_card(
            DashboardCard(
                id="airing-calendar",
                title="我在追的放送",
                description="未来 30 天在追番剧的放送日程（需启用 Archive 离线库）。",
                template="dashboard/cards/airing_calendar.html",
                group="activity",
                width=6,
                height=height_for_rows(8),
                width_presets=(4, 6, 12),
                height_presets=(height_for_rows(8), height_for_rows(10)),
                min_width=3,
                default_visible=False,
                plugin_id=ctx.plugin_id,
            )
        )

    def on_config_changed(self, ctx: PluginContext, config: dict) -> None:
        ctx.scheduler.reschedule("main")
