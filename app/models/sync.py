"""
同步相关数据模型
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field, field_validator

# 同步来源标识的字符集白名单：字母、数字与 ``_ . : -``，长度 1–64。
# ``source`` 会参与页面渲染（同步记录 / 候选 / 详情）并作为记录分类键，
# 因此只接受可安全嵌入 HTML 文本与 class 属性的字符，杜绝 HTML 元字符。
SYNC_SOURCE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$"


def sanitize_sync_source(value: Any, default: str = "custom") -> str:
    """把任意来源值收敛为符合 ``SYNC_SOURCE_PATTERN`` 的标识。

    用于内部路径（旧记录重试、补发、由记录反序列化）——这些场景的既有数据
    可能是历史脏值，直接抛校验错误会让重试/补发整体失败，故退回 ``default``。
    """
    text = str(value or "").strip()
    if re.fullmatch(SYNC_SOURCE_PATTERN, text):
        return text
    return default


class CustomItem(BaseModel):
    """自定义同步项目模型"""

    media_type: str = Field(
        "episode",
        description="媒体类型 episode 或 movie；省略时按剧集处理（兼容旧版自定义 Webhook）",
    )
    title: str = Field(..., description="番剧标题")
    ori_title: str | None = Field(None, description="原始标题")
    season: int = Field(..., description="季度")
    episode: int = Field(..., description="集数")
    release_date: str = Field(..., description="发行日期")
    user_name: str = Field(..., description="用户名")
    source: str | None = Field(
        None,
        pattern=SYNC_SOURCE_PATTERN,
        description="来源标识，仅允许字母、数字与 _ . : -（1–64 字符）",
    )
    sync_action: str | None = Field(
        None,
        description='可选：如 "mark_watching" 时仅将剧场版条目标为在看（用于 Tautulli 等 /Custom）',
    )
    raw_payload: dict[str, Any] | None = Field(
        None,
        description="驱动获取到的原始数据（webhook payload / /media response 等），"
        "用于在同步记录详情的「接收请求」步骤展示驱动原始输入",
    )
    tmdb_id: str | None = Field(
        None,
        description="剧集在 TMDB 的基 id（形如 tv/278043）。由携带该 id 的驱动填入，"
        "供 bangumi-data 集级起点解析条目归属与条目内集号",
    )
    origin_country: str | None = Field(
        None,
        description="可选：来源给出的制作国家/地区代码（如 jp/cn/us）",
    )
    origin_language: str | None = Field(
        None,
        description="可选：来源给出的原始语言代码（如 ja/zh/en/ko）",
    )

    @field_validator("ori_title", "source", "sync_action", "tmdb_id", mode="before")
    @classmethod
    def _blank_optional_to_none(cls, v: Any) -> Any:
        """把空白串哨兵值统一为 None（248-A 根因）

        各驱动对「无原题」的表示不一致：emby extractor 一处写 ``None``、
        一处写 ``" "``；plex 写 ``" "``。空白串既不是有效标题又不等于 None，
        会顶掉 ``if title and … and not ori_title:`` 这条正确分支，
        最多损失 0.3 分。在入口归一一次，胜过在 N 个消费点各修一次。
        """
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("origin_country", "origin_language", mode="before")
    @classmethod
    def _normalize_origin_code(cls, v: Any) -> Any:
        """国家/语言代码去空白并转小写，空白串转为 None。"""
        if v is None:
            return None
        if isinstance(v, str):
            cleaned = v.strip().lower()
            return cleaned or None
        return v

    @field_validator("title", mode="before")
    @classmethod
    def _strip_title(cls, v: Any) -> Any:
        """标题去除两端空白；空串/None 保持原样（必填字段由 pydantic 校验兜底）"""
        if isinstance(v, str):
            stripped = v.strip()
            return stripped or v
        return v


class SyncResponse(BaseModel):
    """同步响应模型"""

    status: str = Field(..., description="状态")
    message: str = Field(..., description="消息")
    data: dict | None = Field(None, description="数据")


# ===== Webhook 数据模型已迁移至各驱动子包，此处重新导出以向后兼容 =====
from app.plugins.builtin.emby.models import EmbyWebhookData  # noqa: E402, F401
from app.plugins.builtin.jellyfin.models import JellyfinWebhookData  # noqa: E402, F401
from app.plugins.builtin.plex.models import PlexWebhookData  # noqa: E402, F401


class SyncRecord(BaseModel):
    """同步记录模型"""

    id: int
    timestamp: str
    user_name: str
    title: str
    ori_title: str | None
    season: int
    episode: int
    subject_id: str | None
    episode_id: str | None
    status: str
    message: str
    source: str
    media_type: str = "episode"


class SyncStats(BaseModel):
    """同步统计模型"""

    total_syncs: int
    success_syncs: int
    error_syncs: int
    today_syncs: int
    success_rate: float
    user_stats: list
    daily_stats: list


class HeatmapDay(BaseModel):
    """热力图单日数据"""

    date: str
    count: int


class TestSyncRequest(BaseModel):
    """测试同步请求模型"""

    title: str = Field(..., description="番剧标题")
    ori_title: str | None = Field(None, description="原始标题")
    season: int = Field(1, description="季度")
    episode: int = Field(1, description="集数")
    release_date: str | None = Field(None, description="发行日期")
    user_name: str = Field("test_user", description="用户名")
    source: str = Field("test", description="来源")
    media_type: str = Field("episode", description="媒体类型 episode 或 movie")
