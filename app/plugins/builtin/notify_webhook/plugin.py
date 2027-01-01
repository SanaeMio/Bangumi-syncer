from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(
                name="channels",
                type="object_list",
                label="渠道列表",
                description="可添加多个Webhook 通知渠道。通知规则仍在配置管理页维护。",
                default=[],
            )
        ]
    )

    def on_enable(self, ctx: PluginContext) -> None:
        from app.core.config import config_manager
        from app.services.notification_service import get_notification_service

        get_notification_service().load_channels_from_config(config_manager)

    def on_config_changed(self, ctx: PluginContext, config: dict) -> None:
        self.on_enable(ctx)
