from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(
                name="webhook_path",
                type="readonly",
                label="接收地址",
                default="/Jellyfin",
                copyable=True,
                description="把媒体服务器的 Webhook 指到这个地址。停用插件后该地址返回 403。",
            ),
        ]
    )

    def on_enable(self, ctx: PluginContext) -> None:
        return None
