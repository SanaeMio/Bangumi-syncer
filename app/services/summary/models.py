"""Summary job 配置数据类。"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.llm.models import Usage


@dataclass
class SummaryJobConfig:
    name: str = ""
    enabled: bool = True
    cron: str = "0 21 * * *"
    lookback_days: int = 1
    user_name: str = ""
    system_prompt: str = (
        "你是一个轻松有趣的追番助手。用户会给你一段指定时间范围内的观影记录，请你用亲切自然的中文生成追番总结。\n\n"
        "规则：\n"
        '1. 如果记录为 0 条，告知用户"这段时间还没有追番记录哦~"\n'
        '2. 按番剧分组，简要描述观看进度（如"《芙莉莲》追到 S1E10"）\n'
        "3. 如果涉及多用户（记录中 user_name 不同），按用户分开描述\n"
        "4. 加一两句轻松评论，语气像朋友聊天，不要太正式\n"
        "5. 限制在 300 字以内"
    )
    max_records: int = -1  # -1 表示不限制
    # 记忆特性（未发布，直接重构）：
    # memory_limit=0 关闭记忆特性（不注入最近 N 条摘要/不写入/不排除已消费记录）；
    # >0 注入最近 N 条摘要 + 已消费记录排除（信息由摘要承继）。
    # related_limit 独立于 memory_limit 生效：memory_limit=0 时仍可单独开启同剧关联，
    # 但只能召回本任务曾写入过的历史摘要（从未写入过则无内容可注入）。
    memory_limit: int = 0  # 0=关；1–1000=注入最近 N 条摘要（对齐 prune 上限）
    related_limit: int = 0  # 0=关；1–1000=同剧关联最近 N 条（日期倒序）
    thinking_level: str = "off"  # off | low | medium | high
    # 统计周期：空串=按 lookback_days 滚动；previous_week=上个自然周；previous_month=上个自然月
    report_period: str = ""
    # LLM 不可用或返回空内容时，改用本地同步记录统计生成降级总结继续发送
    llm_fallback: bool = False

    @classmethod
    def from_config_dict(cls, data: dict) -> SummaryJobConfig:
        """从 config_manager.get_summary_configs() 字典创建实例。"""

        def _limit(key: str) -> int:
            try:
                # 0–1000，负值/非法回落 0
                return max(0, min(1000, int(data.get(key, 0))))
            except (TypeError, ValueError):
                return 0

        def _int(key: str, default: int) -> int:
            """非法值回落默认——单个坏配置不得拖垮调度注册（与 _limit 同款保护）。"""
            try:
                return int(data.get(key, default))
            except (TypeError, ValueError):
                return default

        def _thinking_level(key: str) -> str:
            """校验 thinking_level 取值，非法回落 'off'。"""
            valid = ("off", "low", "medium", "high")
            value = str(data.get(key, "off")).strip().lower()
            return value if value in valid else "off"

        def _report_period(key: str) -> str:
            """校验 report_period 取值，非法回落空串（按 lookback_days 滚动）。"""
            valid = ("", "previous_week", "previous_month")
            value = str(data.get(key, "") or "").strip().lower()
            return value if value in valid else ""

        def _bool(key: str, default: bool) -> bool:
            raw = data.get(key, default)
            if isinstance(raw, bool):
                return raw
            return str(raw or "").strip().lower() in ("true", "1", "yes")

        return cls(
            name=str(data.get("name", "")),
            enabled=_bool("enabled", True),
            cron=str(data.get("cron", "0 21 * * *")),
            lookback_days=_int("lookback_days", 1),
            user_name=str(data.get("user_name", "")),
            system_prompt=str(data.get("system_prompt", cls.system_prompt)),
            max_records=_int("max_records", -1),
            memory_limit=_limit("memory_limit"),
            related_limit=_limit("related_limit"),
            thinking_level=_thinking_level("thinking_level"),
            report_period=_report_period("report_period"),
            llm_fallback=_bool("llm_fallback", False),
        )


@dataclass
class SummaryRecord:
    """summary 链路内部观影记录载体（_query_records 返回类型）。"""

    id: int
    timestamp: str
    user_name: str
    title: str
    bgm_title: str
    season: int
    episode: int
    media_type: str
    source: str
    status: str
    consumed_run_ids: set[str] = field(
        default_factory=set
    )  # 消费标记（多对多，空集=未消费）
    subject_id: str = ""
    episode_id: str = ""


@dataclass
class SummaryResult:
    """``generate_summary`` / 成功通知链路的聚合结果 DTO。

    字段与旧结果 dict 的键集一一对应
    （summary_text/model/usage/latency_ms/record_count/date_from/date_to）。
    """

    summary_text: str = ""
    model: str = ""
    usage: Usage | None = None
    latency_ms: int = 0
    record_count: int = 0
    date_from: str = ""
    date_to: str = ""
    report_fields: dict = field(default_factory=dict)
