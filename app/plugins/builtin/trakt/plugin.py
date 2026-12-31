from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(
                name="ops_hint",
                type="callout",
                description="账号授权、手动同步和过滤规则在「Trakt 同步」页。",
            ),
            PluginField(name="client_id", type="string", label="Client ID", default=""),
            PluginField(
                name="client_secret", type="secret", label="Client Secret", default=""
            ),
            PluginField(
                name="redirect_uri",
                type="url",
                label="回调地址",
                default="",
                description="Trakt 应用里填写的 Redirect URI，例如 http://localhost:8000/api/trakt/auth/callback",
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
