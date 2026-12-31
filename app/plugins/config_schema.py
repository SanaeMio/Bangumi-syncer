"""插件配置字段类型与校验。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

FIELD_TYPES = (
    "string",
    "secret",
    "integer",
    "number",
    "boolean",
    "select",
    "multi_select",
    "textarea",
    "url",
    "cron",
    "path",
    "readonly",
    "callout",
    "divider",
    "object_list",
    "tags",
    "key_value",
    "json",
)


class PluginField(BaseModel):
    name: str
    type: str = "string"
    label: str = ""
    description: str = ""
    default: Any = None
    secret: bool = False
    required: bool = False
    options: list[dict[str, Any]] = Field(default_factory=list)
    group: str = ""
    advanced: bool = False
    visible_when: dict[str, Any] | None = None
    readonly: bool = False
    copyable: bool = False
    fields: list[PluginField] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)

    model_config = {"extra": "allow"}


class PluginConfigSchema(BaseModel):
    version: int = 1
    fields: list[PluginField] = Field(default_factory=list)


def default_config(schema: PluginConfigSchema) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field in schema.fields:
        if field.type in {"callout", "divider"}:
            continue
        result[field.name] = field.default
    return result


def apply_defaults(
    schema: PluginConfigSchema, config: dict[str, Any]
) -> dict[str, Any]:
    merged = default_config(schema)
    merged.update(config or {})
    return merged
