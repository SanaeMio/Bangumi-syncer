from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(name="devices", type="textarea", label="设备列表", default=""),
            PluginField(name="subnet", type="string", label="扫描网段", default=""),
            PluginField(
                name="auto_scan", type="boolean", label="自动扫描设备", default=True
            ),
            PluginField(
                name="min_percent", type="integer", label="完成百分比阈值", default=80
            ),
            PluginField(
                name="sync_interval",
                type="cron",
                label="轮询周期",
                default="*/3 * * * *",
            ),
        ]
    )

    def on_enable(self, ctx: PluginContext) -> None:
        from app.core.scheduler_registry import JobSpec, scheduler_registry
        from app.plugins.builtin.fongmi.scheduler import fongmi_scheduler

        scheduler_registry.register_spec(
            JobSpec(scheduler_id="fongmi", runner=fongmi_scheduler)
        )
        scheduler_registry.set_display_name("fongmi", "Fongmi")

    def on_config_changed(self, ctx: PluginContext, config: dict) -> None:
        ctx.scheduler.reschedule("main")
