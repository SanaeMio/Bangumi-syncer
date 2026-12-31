from app.plugins.sdk import PluginBase, PluginConfigSchema, PluginContext, PluginField


class Plugin(PluginBase):
    config_schema = PluginConfigSchema(
        fields=[
            PluginField(
                name="llm_match_cron",
                type="cron",
                label="处理周期",
                default="*/1 * * * *",
            ),
            PluginField(
                name="llm_match_retention_days",
                type="integer",
                label="结果保留天数",
                default=30,
                advanced=True,
            ),
            PluginField(
                name="llm_match_thinking_level",
                type="select",
                label="思考强度",
                default="medium",
                options=[
                    {"value": "off", "label": "关闭"},
                    {"value": "low", "label": "低"},
                    {"value": "medium", "label": "中"},
                    {"value": "high", "label": "高"},
                ],
                advanced=True,
            ),
            PluginField(
                name="llm_match_concurrency",
                type="integer",
                label="并发数",
                default=3,
                advanced=True,
            ),
        ]
    )

    def on_enable(self, ctx: PluginContext) -> None:
        from app.core.config import config_manager
        from app.core.scheduler_registry import JobSpec, scheduler_registry
        from app.plugins.builtin.llm_match.scheduler import llm_match_scheduler

        api_key = str(config_manager.get("llm", "api_key", fallback="") or "").strip()
        if not api_key:
            raise RuntimeError("请先在配置管理中填写 LLM 接口密钥")
        scheduler_registry.register_spec(
            JobSpec(scheduler_id="llm_match", runner=llm_match_scheduler)
        )
        scheduler_registry.set_display_name("llm_match", "LLM 智能匹配")

    def on_config_changed(self, ctx: PluginContext, config: dict) -> None:
        ctx.scheduler.reschedule("main")
