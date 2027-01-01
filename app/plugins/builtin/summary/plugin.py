from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(
                name="thinking_level",
                type="select",
                label="默认思考强度",
                default="off",
                options=[
                    {"value": "off", "label": "关闭"},
                    {"value": "low", "label": "低"},
                    {"value": "medium", "label": "中"},
                    {"value": "high", "label": "高"},
                ],
            ),
            PluginField(
                name="jobs",
                type="object_list",
                label="总结任务",
                default=[],
                description="在插件专属页管理任务卡片。",
            ),
        ]
    )

    def on_enable(self, ctx: PluginContext) -> None:
        from app.core.scheduler_registry import scheduler_registry
        from app.plugins.builtin.summary.scheduler import summary_scheduler

        scheduler_registry.register_instance("summary", summary_scheduler)
        scheduler_registry.set_display_name("summary", "AI 追番总结")

    def on_config_changed(self, ctx: PluginContext, config: dict) -> None:
        ctx.scheduler.reschedule("main")
