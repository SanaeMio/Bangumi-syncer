from app.plugins.sdk import PluginBase, PluginContext


class Plugin(PluginBase):
    def on_enable(self, ctx: PluginContext) -> None:
        from app.core.config import config_manager
        from app.services.notification_service import get_notification_service

        get_notification_service().load_channels_from_config(config_manager)
