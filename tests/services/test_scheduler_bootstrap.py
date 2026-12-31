"""调度器注册引导（scheduler_bootstrap.register_all）测试

内置调度器改由对应插件 on_enable 登记；register_all() 只装配 Agent 场景。
"""

from __future__ import annotations

from app.core.scheduler_registry import scheduler_registry
from app.services.agent.run.registry import get_scenario
from app.services.scheduler_bootstrap import register_all


class TestRegisterAllDoesNotRegisterBuiltinSchedulers:
    """register_all() 不再把内置调度器写进注册表"""

    def test_register_all_does_not_register_llm_match(self):
        before = set(scheduler_registry.all_scheduler_ids())
        register_all()
        added = set(scheduler_registry.all_scheduler_ids()) - before
        assert "llm_match" not in added


class TestRegisterAllWiresScenarios:
    """register_all() 装配 Agent 场景（Composition Root 生产接入点）"""

    def test_register_all_wires_scenarios(self, monkeypatch):
        """清空场景表后调用 register_all()，match 场景被重新装配可用"""
        monkeypatch.setattr("app.services.agent.run.registry._scenarios", {})

        register_all()

        runtime = get_scenario("match")
        assert runtime.task_type == "match"
