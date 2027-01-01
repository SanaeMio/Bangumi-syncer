from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(
                name="cron", type="cron", label="提醒时间", default="0 9 * * *"
            ),
            PluginField(
                name="only_watching",
                type="boolean",
                label="仅提醒在看",
                default=True,
            ),
        ]
    )

    def on_enable(self, ctx: PluginContext) -> None:
        from app.core.scheduler_registry import JobSpec, scheduler_registry
        from app.plugins.builtin.airing_today.scheduler import airing_today_scheduler

        scheduler_registry.register_spec(
            JobSpec(scheduler_id="airing_today", runner=airing_today_scheduler)
        )
        scheduler_registry.set_display_name("airing_today", "今日放送提醒")

    def on_config_changed(self, ctx: PluginContext, config: dict) -> None:
        ctx.scheduler.reschedule("main")
