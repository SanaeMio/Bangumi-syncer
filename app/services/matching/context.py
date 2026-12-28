"""管道中间产物

替代当前用局部变量在 _find_subject_id / _sync_custom_item_body 间传递
subject_id / bgm_se_id / bgm_ep_id 等状态的方式。步骤间显式传递状态，
不再依赖 bgm 实例属性的隐式传递（last_match_method / last_hit_source
死状态已全部移除，改用 ctx.archive_hit 与 bgm_search 的 out_meta 回传）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.models.sync import CustomItem
from app.services.sync_service.match_trace import MatchTrace


@dataclass
class MatchContext:
    """管道中间产物，步骤间传递

    编排器注入 item / bgm / trace，各 step 执行时读写 ctx 字段，
    最终由 MatchPipeline._build_result 映射为 MatchResult。
    """

    # 请求输入（编排器注入）
    # bgm 类型收窄为 BangumiSearchPort（只读端口）：
    # 匹配阶段只能调读方法，写方法在编排器标记阶段通过完整 BangumiApi 实例调用。
    # 运行时传入完整 BangumiApi 实例（结构化满足 Protocol），无需包装。
    item: CustomItem
    bgm: Any  # BangumiSearchPort | BangumiApi | None（Any 兼容测试 mock）
    trace: MatchTrace
    # sync_service 实例句柄，供 step 调用 normalize_title /
    # _get_bangumi_data / _check_season_info_in_title / _sort_candidates_by_platform
    # 等方法。保留：step 仍需访问 service 的匹配辅助方法（非 bgm 写操作）。
    service: Any = None

    # 阶段A输出：subject 匹配
    normalized_title: str = ""
    subject_id: str | None = None
    is_season_matched_id: bool = False
    # 自定义映射是否「显式指定了目标条目」（季度感知格式 / 带 segments）。
    # 为 True 时执行阶段禁止跨季链改选 —— 用户已明确指定条目，改选等于
    # 否定用户意图（issue #267 的错误即由此产生）。
    mapping_is_explicit: bool = False
    # 换算后的目标条目内集号（自定义映射 segments / bangumi-data 集级起点）。
    # 非 None 时执行阶段直接按它定位，不再用 item.episode 重新推导。
    # 与 mapping_is_explicit 解耦：后者才决定是否禁止跨季链改选。
    mapping_target_episode: int | None = None
    match_stage: str = ""  # archive / api_search
    match_method_detail: str = ""  # 细粒度派生方式（替代死状态 last_match_method）
    # archive 短路命中标记（替代死状态 bgm.last_hit_source）：
    # ArchiveShortcutStep 命中时置 True，APISearchStep 据此区分 archive/api_search。
    # 媒体类型不匹配降级清空 bgm_data 走 API 搜索时仍保持 True，
    # 保证 stage_override 与 match_method_detail 保留 archive 语义。
    archive_hit: bool = False
    final_score: float | None = None
    is_ambiguous: bool = False  # 歧义标记（原 _maybe_notify_match_ambiguous）

    # 阶段B输出：episode 解析
    bgm_se_id: str | None = None
    bgm_ep_id: str | None = None
    bgm_title: str = ""

    # 阶段二新增：bgm_search 内部状态
    stripped_title: str = ""
    stripped_ori: str = ""
    bgm_data: list[dict[str, Any]] | None = None  # bgm_search 返回的候选列表
    matched_variant_method: str = ""  # 命中的变体 method（bgm_search 内部 ctx 使用）
    # bgm_search 调用方传入的 subject_types，供各 step 读取
    subject_types: list[int] | None = None
    # 日期精确搜索结果（用于 debug 日志）
    start_date_str: str = "无日期"
    end_date_str: str = "无日期"

    # 请求级覆盖：是否允许搜索三次元（多账号聚合后的并集，None 回退全局配置）
    enable_real_action: bool | None = None
    # 命中条目的轻量地区元数据投影（供同步编排层做制作地区过滤，避免重复 GET /subjects/{id}）
    matched_subject_info: dict[str, Any] | None = None

    # 失败信息
    failure_detail: str = ""
