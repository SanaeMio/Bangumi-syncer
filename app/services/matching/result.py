"""管道最终产物

编排器据此决定后续动作（标记 bgm / 失败处理 / 沉淀候选）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.services.sync_service.match_trace import MatchTrace


@dataclass
class MatchResult:
    """管道最终输出"""

    subject_id: str | None
    bgm_se_id: str | None
    bgm_ep_id: str | None
    bgm_title: str
    is_season_matched_id: bool
    trace: MatchTrace
    failure_detail: str = ""
    is_ambiguous: bool = False
    # 自定义映射是否显式指定了目标条目（True 时禁止跨季链改选）
    mapping_is_explicit: bool = False
    # 换算后的目标集号（自定义映射 segments / 集级起点；非 None 时执行阶段直接采用）
    mapping_target_episode: int | None = None
    # 命中条目的轻量地区元数据投影
    matched_subject_info: dict[str, Any] | None = None
