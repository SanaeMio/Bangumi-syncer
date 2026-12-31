"""插件清单、分类、权限与状态模型。"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator


class PluginCategory(str, Enum):
    data_source = "data_source"
    matcher = "matcher"
    notifier = "notifier"
    dashboard = "dashboard"
    utility = "utility"
    mcp = "mcp"


CATEGORY_LABELS: dict[PluginCategory, str] = {
    PluginCategory.data_source: "数据源",
    PluginCategory.matcher: "匹配增强",
    PluginCategory.notifier: "通知渠道",
    PluginCategory.dashboard: "看板视图",
    PluginCategory.utility: "实用工具",
    PluginCategory.mcp: "AI 扩展",
}

CATEGORY_ORDER: tuple[PluginCategory, ...] = (
    PluginCategory.data_source,
    PluginCategory.matcher,
    PluginCategory.notifier,
    PluginCategory.dashboard,
    PluginCategory.utility,
    PluginCategory.mcp,
)

CATEGORY_ICONS: dict[PluginCategory, str] = {
    PluginCategory.data_source: "hdd-network",
    PluginCategory.matcher: "search-heart",
    PluginCategory.notifier: "bell",
    PluginCategory.dashboard: "grid-1x2",
    PluginCategory.utility: "magic",
    PluginCategory.mcp: "cpu",
}


class PluginPermission(str, Enum):
    sync_submit = "sync:submit"
    routes_register = "routes:register"
    webhook_register = "webhook:register"
    ui_card = "ui:card"
    ui_nav = "ui:nav"
    scheduler_register = "scheduler:register"
    notify_channel = "notify:channel"
    notify_type = "notify:type"
    hook_sync = "hook:sync"
    hook_match = "hook:match"
    mcp_tool = "mcp:tool"
    storage_kv = "storage:kv"
    network_http = "network:http"
    config_read_readonly = "config:read_readonly"


PERMISSION_LABELS: dict[PluginPermission, str] = {
    PluginPermission.sync_submit: "向 Bangumi 提交观看进度",
    PluginPermission.routes_register: "添加网页或接口地址",
    PluginPermission.webhook_register: "接收外部播放器推送",
    PluginPermission.ui_card: "在数据看板添加卡片",
    PluginPermission.ui_nav: "在侧栏添加导航入口",
    PluginPermission.scheduler_register: "在后台定时运行任务",
    PluginPermission.notify_channel: "发送外部通知",
    PluginPermission.notify_type: "登记新的通知事件",
    PluginPermission.hook_sync: "在同步前后插入处理步骤",
    PluginPermission.hook_match: "参与番剧识别",
    PluginPermission.mcp_tool: "为 AI 助手增加可调用工具",
    PluginPermission.storage_kv: "在本机保存插件自己的数据",
    PluginPermission.network_http: "访问网络",
    PluginPermission.config_read_readonly: "读取只读的系统配置",
}

HIGH_RISK_PERMISSIONS = frozenset(
    {
        PluginPermission.sync_submit,
        PluginPermission.webhook_register,
        PluginPermission.network_http,
        PluginPermission.mcp_tool,
        PluginPermission.notify_channel,
    }
)


class PluginOrigin(str, Enum):
    builtin = "builtin"
    community = "community"


class PluginStatus(str, Enum):
    available = "available"
    enabled = "enabled"
    disabled = "disabled"
    error = "error"
    needs_config = "needs_config"


class PluginDependency(BaseModel):
    plugin_id: str
    reason: str = ""
    on_enable: str = "prompt"


AUTHOR_CARD_VISIBLE = 2
_AUTHOR_SPLIT = re.compile(r"[,;、/|]+")


def normalize_authors(raw: Any) -> list[str]:
    """把 author 字符串或 authors 数组收成去重后的名单。"""
    parts: list[str] = []
    if isinstance(raw, str):
        parts = [item.strip() for item in _AUTHOR_SPLIT.split(raw)]
    elif isinstance(raw, list):
        for item in raw:
            text = str(item).strip() if item is not None else ""
            if text:
                parts.append(text)
    seen: set[str] = set()
    names: list[str] = []
    for name in parts:
        if not name or name in seen:
            continue
        if len(name) > 64:
            raise ValueError("作者名称过长")
        seen.add(name)
        names.append(name)
    if len(names) > 32:
        raise ValueError("作者数量过多")
    return names


def format_author_label(names: list[str], *, visible: int = AUTHOR_CARD_VISIBLE) -> str:
    """卡片用紧凑文案：一到两位全显示，更多则「A、B 等N人」。"""
    cleaned = [str(name).strip() for name in names if str(name).strip()]
    if not cleaned:
        return ""
    limit = max(1, int(visible))
    if len(cleaned) <= limit:
        return "、".join(cleaned)
    shown = "、".join(cleaned[:limit])
    rest = len(cleaned) - limit
    return f"{shown} 等{rest}人"


class PluginManifest(BaseModel):
    id: str
    name: str
    version: str
    category: PluginCategory
    api_version: str = ">=1.0,<2.0"
    permissions: list[PluginPermission] = Field(default_factory=list)
    config_version: int = 1
    schema_version: int = 1
    description: str = ""
    authors: list[str] = Field(default_factory=list)
    homepage: str = ""
    min_app_version: str = ""
    max_app_version: str = ""
    depends_on: list[PluginDependency] = Field(default_factory=list)
    entry: str = "plugin:Plugin"
    default_enabled: bool = False
    icon: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce_authors(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        raw = data.get("authors")
        if raw is None:
            raw = data.get("author", [])
        out = dict(data)
        out["authors"] = normalize_authors(raw)
        out.pop("author", None)
        return out

    @field_validator("id")
    @classmethod
    def _id_ok(cls, value: str) -> str:
        text = (value or "").strip()
        if not text or len(text) > 64:
            raise ValueError("插件 id 长度不合法")
        if not text[0].isalpha() or any(
            ch not in "abcdefghijklmnopqrstuvwxyz0123456789-" for ch in text
        ):
            raise ValueError("插件 id 只能是小写字母、数字和连字符")
        return text

    @field_validator("icon")
    @classmethod
    def _icon_ok(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            return ""
        if "/" in text or "\\" in text or ".." in text:
            raise ValueError("图标必须是插件目录内的文件名")
        lowered = text.lower()
        if not lowered.endswith((".svg", ".png", ".webp")):
            raise ValueError("图标仅支持 svg / png / webp")
        if any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789._-" for ch in text):
            raise ValueError("图标文件名不合法")
        if len(text) > 64:
            raise ValueError("图标文件名过长")
        return text

    @property
    def author(self) -> str:
        return self.authors[0] if self.authors else ""

    @property
    def author_label(self) -> str:
        return format_author_label(self.authors)


class PluginRecord(BaseModel):
    plugin_id: str
    origin: PluginOrigin
    enabled: bool = False
    version: str = ""
    config_version: int = 1
    config: dict[str, Any] = Field(default_factory=dict)
    source_spec: str = ""
    installed_ref: str = ""
    installed_commit: str = ""
    update_channel: str = "stable"
    pinned: bool = False
    error_message: str = ""
