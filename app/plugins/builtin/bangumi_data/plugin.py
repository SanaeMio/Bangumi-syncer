from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(
                name="use_cache", type="boolean", label="使用本地缓存", default=True
            ),
            PluginField(
                name="cache_ttl_days", type="integer", label="缓存有效天数", default=7
            ),
            PluginField(
                name="data_url",
                type="url",
                label="数据地址",
                default="https://unpkg.com/bangumi-data@0.3/dist/data.json",
            ),
            PluginField(
                name="local_cache_path",
                type="path",
                label="本地缓存路径",
                default="./bangumi_data_cache.json",
            ),
        ]
    )

    def on_enable(self, ctx: PluginContext) -> None:
        from app.services.matching.steps.bangumi_data import BangumiDataStep

        ctx.hooks.register_match_step(BangumiDataStep(), priority=100)
