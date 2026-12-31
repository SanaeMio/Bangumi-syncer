"""
Summary AI 观影报告数据模型。
"""

from typing import Literal

from pydantic import BaseModel, Field


class LLMConfigResponse(BaseModel):
    """GET /llm 响应"""

    api_base: str = "https://api.openai.com/v1"
    api_key: str = ""  # 掩码值（前端展示为 "***"）
    model: str = "gpt-4o-mini"
    max_tokens: int = 2000
    temperature: float = 0.7
    timeout: int = 60
    provider: str = "openai_compat"


class LLMConfigUpdate(BaseModel):
    """PUT /llm 请求

    provider 为受控枚举：在 API 边界用 Literal 收口，非法值直接 422，
    避免脏值写入配置后在运行时才暴露（如未知 provider 延迟到客户端
    构建才抛错）。全局 thinking_level 已移除——思考强度按任务在各自
    配置处设置。
    """

    api_base: str | None = None
    api_key: str | None = None
    model: str | None = None
    max_tokens: int | None = None
    temperature: float | None = None
    timeout: int | None = None
    provider: (
        Literal["openai_compat", "anthropic_compat", "openai_responses"] | None
    ) = None


class LLMTestResponse(BaseModel):
    """POST /llm/test 响应"""

    success: bool
    message: str
    model: str | None = None
    latency_ms: int | None = None


class SummaryJobCreate(BaseModel):
    """POST /api/summary/jobs 请求"""

    name: str = "New Summary"
    cron: str = "0 21 * * *"
    lookback_days: int = 1
    user_name: str = ""
    system_prompt: str = ""
    max_records: int = -1  # -1 表示不限制
    enabled: bool = True
    # 记忆特性（未发布）：0=关闭；1–1000=注入最近 N 条摘要（对齐 prune 上限）
    memory_limit: int = Field(default=0, ge=0, le=1000)
    related_limit: int = Field(default=0, ge=0, le=1000)  # 0=关；>0=同剧关联最近 N 条
    # 任务级思考强度：透传到 LLM provider（anthropic=budget_tokens / openai=reasoning_effort）
    thinking_level: Literal["off", "low", "medium", "high"] = "off"
    # 统计周期：""=按回溯天数滚动；previous_week=上个自然周；previous_month=上个自然月
    report_period: Literal["", "previous_week", "previous_month"] = ""
    # LLM 失败或返回空时，自动降级为基于本地同步记录的统计汇总继续发通知
    llm_fallback: bool = False


class SummaryJobUpdate(BaseModel):
    """PUT /api/summary/jobs/{id} 请求"""

    name: str | None = None
    cron: str | None = None
    lookback_days: int | None = None
    user_name: str | None = None
    system_prompt: str | None = None
    max_records: int | None = None
    enabled: bool | None = None
    memory_limit: int | None = Field(default=None, ge=0, le=1000)
    related_limit: int | None = Field(default=None, ge=0, le=1000)
    thinking_level: Literal["off", "low", "medium", "high"] | None = None
    report_period: Literal["", "previous_week", "previous_month"] | None = None
    llm_fallback: bool | None = None


class SummaryJobResponse(BaseModel):
    """summary job CRUD 响应"""

    name: str
    cron: str
    lookback_days: int
    user_name: str
    system_prompt: str
    max_records: int
    enabled: bool
    memory_limit: int = 0
    related_limit: int = 0
    thinking_level: str = "off"
    report_period: str = ""
    llm_fallback: bool = False
    # 只读的 notification_type，供前端展示
    notification_type: str = ""

    @classmethod
    def from_config_dict(cls, data: dict) -> "SummaryJobResponse":
        """从 config_manager.get_summary_configs() 字典构建"""

        def _int(key: str, default: int) -> int:
            """同源：非法值回落默认——单个坏配置不得拖垮列表接口。"""
            v = data.get(key, default)
            if v == "" or v is None:
                return default
            try:
                return int(v)
            except (TypeError, ValueError):
                return default

        def _limit(key: str) -> int:
            try:
                return max(0, min(1000, _int(key, 0)))
            except (TypeError, ValueError):
                return 0

        name = str(data.get("name", ""))
        user_name = str(data.get("user_name", "") or "")
        notif_type = f"watching_summary_{name}"

        enabled = data.get("enabled", True)
        if not isinstance(enabled, bool):
            enabled = str(enabled).lower() in ("true", "1")

        raw_period = str(data.get("report_period") or "").strip().lower()
        report_period = (
            raw_period if raw_period in ("", "previous_week", "previous_month") else ""
        )

        raw_fallback = data.get("llm_fallback", False)
        llm_fallback = (
            raw_fallback
            if isinstance(raw_fallback, bool)
            else str(raw_fallback or "").strip().lower() in ("true", "1", "yes")
        )

        return cls(
            name=str(data.get("name", "")),
            cron=str(data.get("cron", "0 21 * * *")),
            lookback_days=_int("lookback_days", 1),
            user_name=user_name,
            system_prompt=str(data.get("system_prompt", "")),
            max_records=_int("max_records", -1),
            enabled=enabled,
            memory_limit=_limit("memory_limit"),
            related_limit=_limit("related_limit"),
            thinking_level=str(data.get("thinking_level") or "off"),
            report_period=report_period,
            llm_fallback=llm_fallback,
            notification_type=notif_type,
        )


class ClearMemoryRequest(BaseModel):
    """POST /api/summary/jobs/{name}/clear-memory 请求（二次确认）"""

    confirm: bool = False


class SummaryJobTestResponse(BaseModel):
    """POST /api/summary/jobs/{id}/test 响应"""

    success: bool
    job_name: str
    summary_text: str = ""
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0
    record_count: int = 0
    error_message: str = ""


class LLMUsageStatsResponse(BaseModel):
    """GET /llm/stats 响应"""

    total_calls: int = 0
    total_tokens: int = 0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    error_count: int = 0
    avg_latency_ms: int = 0
    by_model: list[dict] = []
    by_job: list[dict] = []
    daily: list[dict] = []
