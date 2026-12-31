from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(name="client_id", type="string", label="Client ID", default=""),
            PluginField(
                name="client_secret", type="secret", label="Client Secret", default=""
            ),
        ]
    )

    def on_enable(self, ctx: PluginContext) -> None:
        from app.core.scheduler_registry import scheduler_registry
        from app.plugins.builtin.trakt.scheduler import trakt_scheduler

        scheduler_registry.register_instance("trakt", trakt_scheduler)
        scheduler_registry.set_display_name("trakt", "Trakt 同步")

    def on_config_changed(self, ctx: PluginContext, config: dict) -> None:
        ctx.scheduler.reschedule("main")
