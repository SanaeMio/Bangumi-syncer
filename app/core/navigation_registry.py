"""侧栏与移动端导航注册表。

PC 侧栏与移动端抽屉共用同一份条目，空分组自动隐藏眉标。插件通过
``plugin_id`` 归属，停用时按插件回收。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

NAV_GROUPS = ("core", "sync", "plugins", "debug")

GROUP_LABELS: dict[str, str | None] = {
    "core": None,
    "sync": "同步管理",
    "plugins": "插件",
    "debug": "调试管理",
}


@dataclass(frozen=True)
class NavItem:
    """一条导航。"""

    id: str
    title: str
    href: str
    icon: str
    group: str = "core"
    plugin_id: str | None = None
    visible: bool | Callable[[], bool] = True
    extra_item_class: str = ""
    extra_link_class: str = ""
    order: int = 100
    desktop_item_class: str = "nav-item mb-1"

    def __post_init__(self) -> None:
        if self.group not in NAV_GROUPS:
            raise ValueError(f"未知导航分组：{self.group!r}")
        from app.plugins.policy import sanitize_nav_href

        object.__setattr__(self, "href", sanitize_nav_href(self.href))

    def is_visible(self) -> bool:
        vis = self.visible
        if callable(vis):
            try:
                return bool(vis())
            except Exception:
                return False
        return bool(vis)


@dataclass(frozen=True)
class NavGroupView:
    """渲染用分组（已过滤不可见条目）。"""

    id: str
    label: str | None
    items: tuple[NavItem, ...]


_ITEMS: dict[str, NavItem] = {}
_ORDER: list[str] = []


def register_nav(item: NavItem) -> NavItem:
    """登记导航条目；id 重复则覆盖并保持原顺序。"""
    if item.id not in _ITEMS:
        _ORDER.append(item.id)
    _ITEMS[item.id] = item
    return item


def unregister_nav(item_id: str) -> None:
    """按 id 移除。"""
    _ITEMS.pop(item_id, None)
    if item_id in _ORDER:
        _ORDER.remove(item_id)


def unregister_nav_by_plugin(plugin_id: str) -> None:
    """回收某插件登记的全部导航。"""
    for item_id in [i for i, item in _ITEMS.items() if item.plugin_id == plugin_id]:
        unregister_nav(item_id)


def get_nav(item_id: str) -> NavItem | None:
    return _ITEMS.get(item_id)


def registered_nav_items() -> tuple[NavItem, ...]:
    return tuple(_ITEMS[i] for i in _ORDER if i in _ITEMS)


def _norm_nav_path(path: str) -> str:
    raw = (path or "/").split("?", 1)[0].split("#", 1)[0].strip()
    if not raw.startswith("/"):
        raw = "/" + raw
    if len(raw) > 1:
        raw = raw.rstrip("/")
    return raw or "/"


def nav_href_is_active(current_path: str, href: str) -> bool:
    """判断侧栏条目是否应对应当前页。

    精确对齐路径，避免 ``/trakt/config`` 因后缀匹配误亮 ``/config``。
    同时兼容反代子路径：当前 URL 带公开前缀时也能对上未加前缀的 ``href``。
    """
    from app.core.public_url import join_public

    current = _norm_nav_path(current_path)
    target = _norm_nav_path(href)
    if current == target:
        return True
    prefixed = _norm_nav_path(join_public(href))
    if current == prefixed:
        return True
    plugins_root = _norm_nav_path(join_public("/plugins"))
    if target in {_norm_nav_path("/plugins"), plugins_root} and current.endswith(
        "/config"
    ):
        root = plugins_root if current.startswith(plugins_root + "/") else "/plugins"
        return current.startswith(root + "/")
    return False


def nav_groups(current_path: str | None = None) -> list[NavGroupView]:
    """可见分组（空组不返回，因而眉标自动隐藏）。

    ``current_path`` 有值时，即使插件已停用，当前页对应的条目仍保留，
    避免打开 ``/trakt/config`` 时侧栏没有任何高亮。
    """
    buckets: dict[str, list[NavItem]] = {g: [] for g in NAV_GROUPS}
    for item in registered_nav_items():
        if item.is_visible() or (
            current_path and nav_href_is_active(current_path, item.href)
        ):
            buckets[item.group].append(item)
    views: list[NavGroupView] = []
    for group_id in NAV_GROUPS:
        items = tuple(sorted(buckets[group_id], key=lambda it: (it.order, it.id)))
        if not items:
            continue
        views.append(
            NavGroupView(id=group_id, label=GROUP_LABELS[group_id], items=items)
        )
    return views


def nav_summary() -> list[dict[str, object]]:
    """供启停接口返回、前端热更新侧栏。"""
    rows: list[dict[str, object]] = []
    for group in nav_groups():
        for item in group.items:
            rows.append(
                {
                    "id": item.id,
                    "title": item.title,
                    "href": item.href,
                    "icon": item.icon,
                    "group": item.group,
                    "group_label": group.label,
                    "plugin_id": item.plugin_id,
                    "extra_item_class": item.extra_item_class,
                    "desktop_item_class": item.desktop_item_class,
                }
            )
    return rows


def _archive_visible() -> bool:
    try:
        from app.plugins.manager import plugin_manager

        return plugin_manager.is_enabled("builtin-bangumi-archive")
    except Exception:
        try:
            from app.plugins.builtin.bangumi_archive.archive import bangumi_archive

            return bool(bangumi_archive.enabled)
        except Exception:
            return False


def _replay_visible() -> bool:
    try:
        from app.plugins.manager import plugin_manager

        return plugin_manager.is_enabled("builtin-bangumi-replay")
    except Exception:
        try:
            from app.utils.bangumi_api.collection import is_replay_enabled

            return bool(is_replay_enabled())
        except Exception:
            return True


def _trakt_visible() -> bool:
    try:
        from app.plugins.manager import plugin_manager

        return plugin_manager.is_enabled("builtin-trakt")
    except Exception:
        return True


def _summary_visible() -> bool:
    try:
        from app.plugins.manager import plugin_manager

        return plugin_manager.is_enabled("builtin-summary")
    except Exception:
        return False


def _register_core_nav() -> None:
    register_nav(
        NavItem(
            id="dashboard",
            title="数据看板",
            href="/dashboard",
            icon="home",
            group="core",
            order=10,
        )
    )
    register_nav(
        NavItem(
            id="config",
            title="配置管理",
            href="/config",
            icon="gear",
            group="core",
            order=20,
        )
    )
    register_nav(
        NavItem(
            id="plugins",
            title="插件中心",
            href="/plugins",
            icon="plugins",
            group="core",
            order=30,
        )
    )
    register_nav(
        NavItem(
            id="records",
            title="同步记录",
            href="/records",
            icon="records",
            group="sync",
            order=10,
        )
    )
    register_nav(
        NavItem(
            id="mappings",
            title="映射管理",
            href="/mappings",
            icon="mappings",
            group="sync",
            order=20,
        )
    )
    register_nav(
        NavItem(
            id="pending-candidates",
            title="候选确认",
            href="/pending-candidates",
            icon="candidates",
            group="sync",
            order=30,
        )
    )
    register_nav(
        NavItem(
            id="bangumi-archive",
            title="离线数据",
            href="/bangumi-archive",
            icon="archive",
            group="sync",
            plugin_id="builtin-bangumi-archive",
            visible=_archive_visible,
            extra_item_class="sidebar-nav__archive",
            order=40,
        )
    )
    register_nav(
        NavItem(
            id="bangumi-replay",
            title="待同步队列",
            href="/bangumi-replay",
            icon="replay",
            group="sync",
            plugin_id="builtin-bangumi-replay",
            visible=_replay_visible,
            order=50,
        )
    )
    register_nav(
        NavItem(
            id="trakt",
            title="Trakt 同步",
            href="/trakt/config",
            icon="trakt",
            group="sync",
            plugin_id="builtin-trakt",
            visible=_trakt_visible,
            order=60,
        )
    )
    register_nav(
        NavItem(
            id="summary",
            title="AI 追番总结",
            href="/plugins/builtin-summary/",
            icon="robot",
            group="sync",
            plugin_id="builtin-summary",
            visible=_summary_visible,
            order=70,
        )
    )
    register_nav(
        NavItem(
            id="agent-runs",
            title="运行观测",
            href="/agent-runs",
            icon="activity",
            group="debug",
            order=10,
        )
    )
    register_nav(
        NavItem(
            id="debug",
            title="调试工具",
            href="/debug",
            icon="bug",
            group="debug",
            order=20,
        )
    )
    register_nav(
        NavItem(
            id="logs",
            title="日志管理",
            href="/logs",
            icon="logs",
            group="debug",
            order=30,
        )
    )


_register_core_nav()


__all__ = [
    "GROUP_LABELS",
    "NAV_GROUPS",
    "NavGroupView",
    "NavItem",
    "get_nav",
    "nav_groups",
    "nav_href_is_active",
    "nav_summary",
    "register_nav",
    "registered_nav_items",
    "unregister_nav",
    "unregister_nav_by_plugin",
]
