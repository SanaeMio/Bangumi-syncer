"""
Bangumi 账号统一访问层（全列表化重构的核心）。

- 账号（含 OAuth 令牌）唯一真相源 = SQLite（``bangumi_accounts`` 表）。
- 列表长度 = 1 即单用户，无需 ``sync.mode`` 单/多判断。
- 启动时 ``migrate_ini_accounts_to_db`` 把旧 INI 账号段一次性迁移入库（幂等）。
- 本模块是对 ``DatabaseManager`` 账号仓库的薄封装，供 config/api/service 各层调用。
- 同时提供与原 ``config_manager.get_primary_bangumi_config`` / ``get_bangumi_configs``
  / ``get_user_mappings`` 同语义的 DB 版本，便于上层逐点切换。
"""

import threading
from dataclasses import dataclass
from typing import Any

from ..utils.region_detector import VALID_REGIONS, parse_allowed_regions
from .config import config_manager, parse_media_server_username_value, to_bool
from .database import database_manager

_BANGUMI_SECTION = "bangumi"

ACCOUNT_SYNC_PREFERENCE_KEYS: tuple[str, ...] = (
    "movie_playback_start_mark_watching",
    "movie_mark_subject_completed",
    "anime_mark_subject_completed",
    "enable_real_action",
    "allowed_regions",
)
_BOOL_PREF_KEYS: frozenset[str] = frozenset(
    {
        "movie_playback_start_mark_watching",
        "movie_mark_subject_completed",
        "anime_mark_subject_completed",
        "enable_real_action",
    }
)


@dataclass(frozen=True)
class AccountSyncPreferences:
    """单个账号合并后的生效同步偏好。"""

    movie_playback_start_mark_watching: bool
    movie_mark_subject_completed: bool
    anime_mark_subject_completed: bool
    enable_real_action: bool
    allowed_regions: tuple[str, ...] = ()
    overrides: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ResolvedUserSyncPreferences:
    """某个媒体服务器用户名下全部启用账号的聚合同步偏好快照。"""

    global_prefs: AccountSyncPreferences
    per_section: dict[str, AccountSyncPreferences]
    any_enable_real_action: bool
    any_movie_playback_start: bool
    union_allowed_regions: tuple[str, ...]
    needs_subject_filter: bool


def normalize_account_sync_preferences(raw: Any) -> dict[str, Any]:
    """规整账号级 sync_preferences 覆写字典。

    - 忽略未知键和 ``None`` 值（表示沿用全局设置）；
    - 布尔键统一经 ``to_bool`` 归一；
    - ``allowed_regions`` 保留显式空列表 ``[]``（表达「覆写为不限地区」），
      全选 5 类同样归一为 ``[]``。
    """
    if not isinstance(raw, dict):
        return {}
    result: dict[str, Any] = {}
    for key in ACCOUNT_SYNC_PREFERENCE_KEYS:
        if key not in raw or raw[key] is None:
            continue
        if key in _BOOL_PREF_KEYS:
            result[key] = to_bool(raw[key])
        elif key == "allowed_regions":
            result[key] = parse_allowed_regions(raw[key])
    return result


def get_global_sync_preferences(cfg_manager: Any = None) -> AccountSyncPreferences:
    """从全局 [sync] 配置读取默认同步偏好。"""
    cm = cfg_manager if cfg_manager is not None else config_manager
    return AccountSyncPreferences(
        movie_playback_start_mark_watching=to_bool(
            cm.get("sync", "movie_playback_start_mark_watching", fallback=True)
        ),
        movie_mark_subject_completed=to_bool(
            cm.get("sync", "movie_mark_subject_completed", fallback=True)
        ),
        anime_mark_subject_completed=to_bool(
            cm.get("sync", "anime_mark_subject_completed", fallback=False)
        ),
        enable_real_action=to_bool(
            cm.get("sync", "enable_real_action", fallback=False)
        ),
        allowed_regions=tuple(
            parse_allowed_regions(cm.get("sync", "allowed_regions", fallback=""))
        ),
        overrides=frozenset(),
    )


def resolve_account_sync_preferences(
    account: dict[str, Any] | None,
    global_prefs: AccountSyncPreferences | None = None,
) -> AccountSyncPreferences:
    """合并全局默认与单账号 ``sync_preferences`` 覆写。"""
    base = global_prefs if global_prefs is not None else get_global_sync_preferences()
    raw_overrides = (account or {}).get("sync_preferences")
    overrides = normalize_account_sync_preferences(raw_overrides)
    if not overrides:
        return base
    return AccountSyncPreferences(
        movie_playback_start_mark_watching=overrides.get(
            "movie_playback_start_mark_watching",
            base.movie_playback_start_mark_watching,
        ),
        movie_mark_subject_completed=overrides.get(
            "movie_mark_subject_completed",
            base.movie_mark_subject_completed,
        ),
        anime_mark_subject_completed=overrides.get(
            "anime_mark_subject_completed",
            base.anime_mark_subject_completed,
        ),
        enable_real_action=overrides.get(
            "enable_real_action",
            base.enable_real_action,
        ),
        allowed_regions=tuple(
            overrides["allowed_regions"]
            if "allowed_regions" in overrides
            else base.allowed_regions
        ),
        overrides=frozenset(overrides.keys()),
    )


def _is_syncable_pref_row(row: dict[str, Any]) -> bool:
    """判断轻读账号行是否实际可参与同步（对齐 _account_to_cfg 与 enabled 过滤）。"""
    if not row.get("enabled", True):
        return False
    if not row.get("has_token", True):
        return False
    if "username" in row and not str(row.get("username") or "").strip():
        return False
    return True


def _match_sections_for_user_from_rows(
    rows: list[dict[str, Any]], user_name: str
) -> list[dict[str, Any]]:
    """根据轻读账号行计算某个媒体服务器用户名命中的可同步账号列表（按登记顺序）。"""
    if not rows:
        return []
    if not user_name:
        if len(rows) > 1:
            return []
        primary = next((r for r in rows if r.get("is_primary")), rows[0])
        return [primary] if _is_syncable_pref_row(primary) else []

    matched: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        section = row.get("section_name")
        if not section or section in seen:
            continue
        names = row.get("media_server_usernames") or []
        if user_name in names:
            seen.add(section)
            if _is_syncable_pref_row(row):
                matched.append(row)
    return matched


def resolve_user_sync_preferences(
    user_name: str,
    *,
    cfg_manager: Any = None,
) -> ResolvedUserSyncPreferences:
    """一次性免解密解析某媒体服务器用户名下所有启用账号的偏好快照。

    兼容仅 mock 了全局 ``config_manager`` 或无 DB 账号的单测环境：
    当轻读列表为空或不可用时安全回退到 ``global_prefs``。
    """
    global_prefs = get_global_sync_preferences(cfg_manager=cfg_manager)
    raw_rows: Any = None
    try:
        raw_rows = database_manager.list_bangumi_account_sync_prefs()
    except Exception:
        raw_rows = None

    rows = (
        [r for r in raw_rows if isinstance(r, dict)]
        if isinstance(raw_rows, list)
        else []
    )
    matched_rows = _match_sections_for_user_from_rows(rows, user_name)

    if not matched_rows:
        return ResolvedUserSyncPreferences(
            global_prefs=global_prefs,
            per_section={},
            any_enable_real_action=global_prefs.enable_real_action,
            any_movie_playback_start=global_prefs.movie_playback_start_mark_watching,
            union_allowed_regions=global_prefs.allowed_regions,
            needs_subject_filter=bool(global_prefs.allowed_regions),
        )

    per_section: dict[str, AccountSyncPreferences] = {}
    for row in matched_rows:
        section = str(row.get("section_name") or "")
        if section:
            per_section[section] = resolve_account_sync_preferences(row, global_prefs)

    prefs_list = list(per_section.values())
    any_real = any(p.enable_real_action for p in prefs_list)
    any_movie_start = any(p.movie_playback_start_mark_watching for p in prefs_list)

    # 地区允许集合并集：只要有任一账号不限地区，则并集为空（Trakt 不前置丢弃）
    if any(not p.allowed_regions for p in prefs_list):
        union_regions: tuple[str, ...] = ()
    else:
        combined: set[str] = set()
        for p in prefs_list:
            combined.update(p.allowed_regions)
        union_regions = (
            ()
            if len(combined) == len(VALID_REGIONS)
            else tuple(r for r in VALID_REGIONS if r in combined)
        )

    has_real_diff = len({p.enable_real_action for p in prefs_list}) > 1
    has_any_region_filter = any(bool(p.allowed_regions) for p in prefs_list)
    has_explicit_real_disable = any(
        (not p.enable_real_action) and "enable_real_action" in p.overrides
        for p in prefs_list
    )

    return ResolvedUserSyncPreferences(
        global_prefs=global_prefs,
        per_section=per_section,
        any_enable_real_action=any_real,
        any_movie_playback_start=any_movie_start,
        union_allowed_regions=union_regions,
        needs_subject_filter=(
            has_any_region_filter or has_real_diff or has_explicit_real_disable
        ),
    )


# 账号整行写入（配置页保存 / OAuth 持久化 / profile 缓存落库）共用串行锁，
# 避免不同路径基于旧快照互相覆盖 token、绑定或资料字段。
account_write_lock = threading.RLock()


def _to_str(value) -> str:
    """规范化配置值为字符串（兼容 get() 将纯数字转为 int）。"""
    if value is None:
        return ""
    return str(value).strip()


def _to_int(value):
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _collect_ini_accounts() -> list[dict]:
    """收集旧 INI 中的账号（兼容单用户段 [bangumi] 与多用户段 [bangumi-*]）。"""
    accounts: list[dict] = []

    # 多用户段
    for section, cfg in config_manager.get_bangumi_configs().items():
        accounts.append(_cfg_to_account(section, cfg))

    # 单用户段 [bangumi]（仅当真实存在且有 username + access_token 时，
    # 与多用户段 get_bangumi_configs 的过滤条件对齐，避免迁入"半配置"幽灵账号）
    if config_manager.get_config_parser().has_section(_BANGUMI_SECTION):
        username = _to_str(
            config_manager.get(_BANGUMI_SECTION, "username", fallback="")
        )
        access_token = _to_str(
            config_manager.get(_BANGUMI_SECTION, "access_token", fallback="")
        )
        if (
            username
            and access_token
            and _BANGUMI_SECTION not in {a["section_name"] for a in accounts}
        ):
            raw = {
                "username": username,
                "media_server_username": config_manager.get(
                    _BANGUMI_SECTION, "media_server_username", fallback=[]
                ),
                "auth_method": config_manager.get(
                    _BANGUMI_SECTION, "auth_method", fallback="manual"
                ),
                "access_token": access_token,
                "refresh_token": config_manager.get(
                    _BANGUMI_SECTION, "refresh_token", fallback=""
                ),
                "token_type": config_manager.get(
                    _BANGUMI_SECTION, "token_type", fallback="Bearer"
                ),
                "expires_at": config_manager.get(
                    _BANGUMI_SECTION, "expires_at", fallback=""
                ),
                "bangumi_user_id": config_manager.get(
                    _BANGUMI_SECTION, "bangumi_user_id", fallback=""
                ),
                "nickname": config_manager.get(
                    _BANGUMI_SECTION, "nickname", fallback=""
                ),
                "avatar": config_manager.get(_BANGUMI_SECTION, "avatar", fallback=""),
                "private": config_manager.get(
                    _BANGUMI_SECTION, "private", fallback=False
                ),
            }
            accounts.append(_cfg_to_account(_BANGUMI_SECTION, raw))

    return accounts


def _normalize_media_server_usernames(raw) -> list[str]:
    """规范化 media_server_username（兼容 get() 将纯数字转为 int）。"""
    if isinstance(raw, (list, tuple)):
        return list(raw)
    return parse_media_server_username_value(raw)


def _cfg_to_account(section_name: str, cfg: dict) -> dict:
    return {
        "section_name": section_name,
        "username": _to_str(cfg.get("username")),
        "media_server_usernames": _normalize_media_server_usernames(
            cfg.get("media_server_username")
        ),
        "auth_method": _to_str(cfg.get("auth_method")) or "manual",
        "access_token": _to_str(cfg.get("access_token")),
        "refresh_token": _to_str(cfg.get("refresh_token")),
        "token_type": _to_str(cfg.get("token_type")) or "Bearer",
        "expires_at": _to_int(cfg.get("expires_at")),
        "bangumi_user_id": _to_str(cfg.get("bangumi_user_id")),
        "nickname": _to_str(cfg.get("nickname")),
        "avatar": _to_str(cfg.get("avatar")),
        "private": to_bool(cfg.get("private")),
        "sync_preferences": normalize_account_sync_preferences(
            cfg.get("sync_preferences")
        ),
        "is_primary": False,
        # enabled 与 is_primary 职责分离：enabled 控制是否参与任务同步，
        # 有效账户默认为启用，可手动停用（停用后不被同步枚举命中）
        "enabled": True,
    }


def migrate_ini_accounts_to_db() -> int:
    """一次性把旧 INI 账号段迁移到 DB（幂等）。返回迁移的账号数。

    仅在 DB 中不存在对应 section 时写入，避免覆盖已通过 DB 管理的账号。
    迁移完成后清理 INI 中已入库的账号段，兑现"DB 为唯一真相源"。
    """
    ini_accounts = _collect_ini_accounts()
    migrated = 0
    for acc in ini_accounts:
        if database_manager.get_bangumi_account(acc["section_name"]):
            continue
        database_manager.save_bangumi_account(acc)
        migrated += 1

    # 若已有账号但无首选项，默认首选首个（旧单用户段或首个映射段）。
    # 注意：get_primary_bangumi_account 在无 is_primary=1 时会回退返回首个账号，
    # 因此不能用 `primary is None` 判断，必须直接检查 is_primary 标记，
    # 否则 set_primary 永不执行，DB 中所有账号 is_primary=0。
    if database_manager.count_bangumi_accounts() > 0:
        accounts = database_manager.list_bangumi_accounts()
        if not any(a.get("is_primary") for a in accounts):
            database_manager.set_primary_bangumi_account(accounts[0]["section_name"])

    # 清理已迁移到 DB 的 INI 账号段（仅清理 DB 中已存在的段，确认迁移成功）
    _cleanup_migrated_ini_sections(ini_accounts)
    return migrated


def _cleanup_migrated_ini_sections(ini_accounts: list[dict]) -> None:
    """清理 INI 中已迁移到 DB 的 bangumi 账号段。

    只清理 DB 中已存在对应账号的段（确认迁移成功），绝不清理系统功能段
    （如 bangumi-data）。清理后 INI 不再残留账号配置，避免双重真相源与
    加密 token 密文残留。

    注意：DB 检查必须在 config 锁外执行。仓储层 ``_row_to_account`` 解密
    token 时会调 ``_master_secret()`` → ``config_manager.get()`` 需获取
    ``ConfigManager._lock``，若在 config 锁内调 DB 会形成 AB-BA 死锁
    （config_lock → db_lock vs db_lock → config_lock）。
    """
    from .config_schema import non_account_bangumi_sections
    from .logging import logger

    non_account = non_account_bangumi_sections()

    # 1. 在 config 锁外检查 DB 中已存在的段（避免 AB-BA 死锁）
    sections_to_remove: list[str] = []
    for acc in ini_accounts:
        section = acc["section_name"]
        # 只清理 DB 中已存在的段（确认迁移成功，避免误删未迁移数据）
        if not database_manager.get_bangumi_account(section):
            continue
        # 只清理账号段：[bangumi] 单用户段 或 [bangumi-*] 非系统功能段
        if section == _BANGUMI_SECTION:
            pass
        elif section.startswith("bangumi-") and section not in non_account:
            pass
        else:
            continue
        sections_to_remove.append(section)

    if not sections_to_remove:
        return

    # 2. 在 config 锁内执行 INI 段删除（仅操作 ConfigParser，不调 DB）
    try:
        with config_manager._lock:
            config = config_manager._get_config_parser_nolock()
            removed: list[str] = []
            for section in sections_to_remove:
                if config.has_section(section):
                    config.remove_section(section)
                    removed.append(section)
            if removed:
                config_manager._save_config(config)
                logger.info("已清理 INI 中迁移完成的 bangumi 账号段: " + str(removed))
    except Exception as e:
        logger.warning(f"清理 INI bangumi 账号段失败（不影响 DB 迁移）: {e}")


# ── 统一访问层（DB 为唯一真相源）───────────────────────────────
def list_bangumi_accounts() -> list[dict]:
    return database_manager.list_bangumi_accounts()


def get_bangumi_account(section_name: str) -> dict | None:
    return database_manager.get_bangumi_account(section_name)


def get_primary_bangumi_account() -> dict | None:
    return database_manager.get_primary_bangumi_account()


def save_bangumi_account(account: dict) -> bool:
    return database_manager.save_bangumi_account(account)


def delete_bangumi_account(section_name: str) -> bool:
    return database_manager.delete_bangumi_account(section_name)


def set_primary_bangumi_account(section_name: str) -> bool:
    return database_manager.set_primary_bangumi_account(section_name)


def set_enabled_bangumi_account(section_name: str, enabled: bool) -> bool:
    """启用/停用指定账号；停用后该账号不参与任务同步。"""
    return database_manager.set_enabled_bangumi_account(section_name, enabled)


def update_bangumi_account_token(section_name: str, token: dict) -> bool:
    return database_manager.update_bangumi_account_token(section_name, token)


def count_bangumi_accounts() -> int:
    return database_manager.count_bangumi_accounts()


# ── 与原 INI 方法同语义的 DB 版本（供上层切换）──────────────────
def _account_to_cfg(account: dict | None) -> dict[str, Any] | None:
    """把 DB 账号行转换为与 ``config_manager.get_bangumi_configs`` 同结构的 dict。

    返回 None 表示账号不存在；空账号（无 username 或 access_token）也返回 None，
    与原 INI ``get_bangumi_configs`` 中 ``if section_config.get('username') and
    section_config.get('access_token')`` 的过滤语义一致。
    """
    if not account:
        return None
    if not account.get("username") or not account.get("access_token"):
        return None
    return {
        "username": account.get("username", ""),
        "access_token": account.get("access_token", ""),
        "refresh_token": account.get("refresh_token", ""),
        "token_type": account.get("token_type", "Bearer"),
        "expires_at": account.get("expires_at"),
        "auth_method": account.get("auth_method", "manual"),
        "media_server_username": account.get("media_server_usernames", []),
        "bangumi_user_id": account.get("bangumi_user_id", ""),
        "nickname": account.get("nickname", ""),
        "avatar": account.get("avatar", ""),
        "private": to_bool(account.get("private")),
        "sync_preferences": normalize_account_sync_preferences(
            account.get("sync_preferences")
        ),
    }


def list_bangumi_configs() -> dict[str, dict[str, Any]]:
    """列出全部账号配置（与 ``config_manager.get_bangumi_configs`` 同结构）。

    返回 ``{section_name: cfg_dict}``；过滤掉无 username/access_token 的账号，
    与原 INI 版本语义一致。
    """
    result: dict[str, dict[str, Any]] = {}
    for acc in database_manager.list_bangumi_accounts():
        cfg = _account_to_cfg(acc)
        if cfg is not None:
            result[acc["section_name"]] = cfg
    return result


def get_bangumi_config_by_section(
    section_name: str,
) -> dict[str, Any] | None:
    """按 section_name 获取账号配置（与 ``list_bangumi_configs`` 同结构）。

    供需要精确指定账号的场景（如"我的追番"卡片切换账号）使用；
    账号不存在或无效返回 None。
    """
    return _account_to_cfg(database_manager.get_bangumi_account(section_name))


def get_user_account_mappings() -> dict[str, list[str]]:
    """返回 ``media_server_username -> [section_name, ...]`` 映射。

    与原 INI 版本的一对一映射不同，此处保留全部声明：同一媒体服务器用户名
    可被多个 Bangumi 账号声明，声明它的账号按登记顺序全部列出；该用户的
    同步任务会写入列表中每一个账号，适用于一人多号或与亲友共享观看记录的
    场景。列表首元素为该用户的首选账号。
    """
    mappings: dict[str, list[str]] = {}
    for acc in database_manager.list_bangumi_accounts():
        section = acc.get("section_name")
        if not section:
            continue
        for name in acc.get("media_server_usernames") or []:
            sections = mappings.setdefault(name, [])
            if section not in sections:
                sections.append(section)
    return mappings


def get_user_mappings() -> dict[str, str]:
    """返回 ``media_server_username -> section_name`` 首选账号映射。

    同一用户名被多个账号声明时取首个声明的账号（与 ``get_user_account_mappings``
    列表首元素一致），供只需要单一账号的调用方（追番日历、补发鉴权等）使用。
    """
    return {name: sections[0] for name, sections in get_user_account_mappings().items()}


def _filter_disabled_sections(sections: list[str]) -> list[str]:
    """剔除已停用的账号段名（enabled=0 的账号不参与任务同步）。

    账号不存在时无法判定启用状态，按启用处理以保留既有行为。
    """
    enabled_sections: list[str] = []
    for section in sections:
        account = database_manager.get_bangumi_account(section)
        if account is not None and not account.get("enabled", True):
            continue
        enabled_sections.append(section)
    return enabled_sections


def get_bangumi_sections_for_user(user_name: str) -> list[str]:
    """按媒体服务器用户名返回参与同步的 Bangumi 账号配置段名（按登记顺序）。

    已停用的账号（enabled=0）被排除，用于多账号场景下的临时停用：停用的
    账号不被同步枚举命中，但仍在账号列表中可见以便重新启用。

    空用户名保护集中在本函数：多账号模式下空 user_name 不回退首选账号，
    避免数据串号（某条记录的 user_name 异常为空时，回退首选账号会把该记录
    同步到他人账号）；单账号模式（账号数<=1）空 user_name 仍回退首选账号
    （只有一个账号，无串号风险）。``get_bangumi_config_for_user`` 通过委托
    复用同一保护。
    """
    if not user_name:
        try:
            if database_manager.count_bangumi_accounts() > 1:
                from .logging import logger

                logger.warning(
                    "多用户模式下 user_name 为空，不回退首选账号以避免数据串号；"
                    "请检查上游是否正确传递媒体服务器用户名"
                )
                return []
        except Exception:
            pass
        primary = database_manager.get_primary_bangumi_account()
        sections = (
            [primary["section_name"]] if primary and primary.get("section_name") else []
        )
    else:
        sections = list(get_user_account_mappings().get(user_name) or [])
    return _filter_disabled_sections(sections)


def get_bangumi_configs_for_user(user_name: str) -> list[dict[str, Any]]:
    """按媒体服务器用户名返回全部 Bangumi 账号配置（按登记顺序）。

    过滤掉无 username/access_token 的账号；无匹配时返回空列表。
    """
    configs: list[dict[str, Any]] = []
    for section in get_bangumi_sections_for_user(user_name):
        cfg = _account_to_cfg(database_manager.get_bangumi_account(section))
        if cfg is not None:
            configs.append(cfg)
    return configs


def get_primary_bangumi_config(
    user_name: str | None = None,
) -> dict[str, Any] | None:
    """按媒体服务器用户名返回对应 Bangumi 账号配置（与原 INI 版本同结构）。

    - ``user_name`` 为 None 或空字符串：返回当前首选账号配置；
      若无首选账号则取首个可用账号。
    - ``user_name`` 为具体值：按 ``media_server_usernames`` 反查对应账号；
      找不到或账号无效返回 None。

    返回的 dict 结构与 ``config_manager.get_primary_bangumi_config`` 一致，
    包含 ``username/access_token/private`` 等字段，便于上层无缝替换。
    """
    # 无指定用户：取首选账号（兼容原 multi 模式下 user_name=None 取首个映射的语义）
    if not user_name:
        return _account_to_cfg(database_manager.get_primary_bangumi_account())

    # 按媒体服务器用户名反查
    target_section = get_user_mappings().get(user_name)
    if not target_section:
        return None
    return _account_to_cfg(database_manager.get_bangumi_account(target_section))


def get_bangumi_config_for_user(user_name: str) -> dict[str, Any] | None:
    """按媒体服务器用户名获取首选 Bangumi 账号配置。

    供 ``sync_service._get_bangumi_config_for_user`` 切换到 DB 时直接替换。
    同一用户名绑定多个账号时返回首选（首个声明的）账号；需要全部账号时使用
    ``get_bangumi_configs_for_user``。

    多用户模式下空 user_name 不回退首选账号，避免数据串号（某条记录的
    user_name 异常为空时，回退首选账号会把该记录同步到他人账号）。
    单用户模式（账号数<=1）空 user_name 仍回退首选账号（只有一个账号，
    无串号风险）。
    """
    configs = get_bangumi_configs_for_user(user_name)
    return configs[0] if configs else None


def get_single_mode_media_usernames() -> list[str]:
    """单用户模式下允许的媒体服务器用户名列表。

    DB 列表化后无 single/multi 之分：当 DB 中只有一个账号时，返回该账号的
    ``media_server_usernames``；多账号时返回空列表（调用方应走多用户分支）。
    与原 ``config_manager.get_single_mode_media_usernames`` 语义对齐。
    """
    accounts = database_manager.list_bangumi_accounts()
    if len(accounts) == 1:
        return list(accounts[0].get("media_server_usernames") or [])
    return []
