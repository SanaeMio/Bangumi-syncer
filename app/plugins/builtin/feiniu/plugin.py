from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(
                name="db_path", type="path", label="飞牛数据库路径", default=""
            ),
            PluginField(
                name="min_percent", type="integer", label="完成百分比阈值", default=85
            ),
            PluginField(
                name="limit", type="integer", label="每次读取条数", default=100
            ),
            PluginField(
                name="user_filter", type="string", label="用户过滤", default="all"
            ),
            PluginField(
                name="time_range", type="string", label="时间范围", default="all"
            ),
            PluginField(
                name="sync_interval",
                type="cron",
                label="同步周期",
                default="*/15 * * * *",
            ),
        ]
    )

    def on_enable(self, ctx: PluginContext) -> None:
        from app.core.scheduler_registry import JobSpec, scheduler_registry
        from app.plugins.builtin.feiniu.scheduler import feiniu_scheduler

        scheduler_registry.register_spec(
            JobSpec(scheduler_id="feiniu", runner=feiniu_scheduler)
        )
        scheduler_registry.set_display_name("feiniu", "飞牛影视")

    def on_config_changed(self, ctx: PluginContext, config: dict) -> None:
        ctx.scheduler.reschedule("main")
