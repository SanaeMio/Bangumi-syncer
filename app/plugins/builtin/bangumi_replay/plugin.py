from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(
                name="api_probe_interval",
                type="integer",
                label="探活间隔（秒）",
                default=300,
            ),
            PluginField(
                name="replay_cron",
                type="cron",
                label="补发周期",
                default="*/10 * * * *",
            ),
            PluginField(
                name="replay_batch_size",
                type="integer",
                label="每批条数",
                default=20,
            ),
            PluginField(
                name="max_attempts",
                type="integer",
                label="最大尝试次数",
                default=50,
            ),
        ]
    )

    def on_enable(self, ctx: PluginContext) -> None:
        from app.core.scheduler_registry import JobSpec, scheduler_registry
        from app.plugins.builtin.bangumi_replay.scheduler import (
            bangumi_replay_scheduler,
        )

        scheduler_registry.register_spec(
            JobSpec(
                scheduler_id="bangumi_replay",
                runner=bangumi_replay_scheduler,
            )
        )
        scheduler_registry.set_display_name("bangumi_replay", "自动补发")

    def on_config_changed(self, ctx: PluginContext, config: dict) -> None:
        ctx.scheduler.reschedule("main")
