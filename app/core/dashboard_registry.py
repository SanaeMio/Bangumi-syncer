"""首页仪表盘卡片注册表（纯机制 + 内置卡片登记）。

首页的卡片清单、局部模板、默认尺寸与摆放都由这里集中登记：模板只负责循环渲染，
前端 (:mod:`static.js.dashboard-cards`) 只负责拖动 / 拉伸 / 显隐的交互与本地偏好，
新增卡片不必改路由、模板骨架或前端逻辑。

扩展方式（插件系统接入新卡片时照此登记）：

1. 在任意模板可查找的位置提供卡片本体的局部模板（``dashboard/cards/xxx.html``），
   或在 ``DashboardCard.render`` 里给出一个返回 HTML 字符串的函数；
2. 调用 :func:`register_card` 登记一张 :class:`DashboardCard`，字段含义见其文档；
3. 需要额外前端行为时监听 ``document`` 上的 ``dashboard:cards-ready`` 事件
   （detail 为当前布局），不要直接改 ``dashboard-cards.js``。

布局单位：横向以 12 栏栅格计（``GRID_COLUMNS``），纵向以像素计；
卡片不再自由拉伸，每张卡通过 ``width_presets`` / ``height_presets`` 声明允许的
宽度 / 高度档位（默认尺寸必须在档位内，未声明时只允许默认单档）。
默认布局由 :func:`dashboard_layout` 按登记顺序做「首次适配」摆放。
"""

from __future__ import annotations

import html as html_lib
import re
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser

_CARD_TAGS = frozenset(
    {
        "div",
        "span",
        "p",
        "strong",
        "em",
        "b",
        "i",
        "ul",
        "ol",
        "li",
        "h3",
        "h4",
        "small",
        "br",
    }
)
_CLASS_OK = re.compile(r"^[A-Za-z0-9 _-]+$")


class _CardHtmlSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _CARD_TAGS:
            return
        safe: list[str] = []
        for key, value in attrs:
            if key == "class" and value and _CLASS_OK.fullmatch(value):
                safe.append(f'class="{html_lib.escape(value, quote=True)}"')
        joined = (" " + " ".join(safe)) if safe else ""
        if tag == "br":
            self._parts.append("<br>")
            return
        self._parts.append(f"<{tag}{joined}>")

    def handle_endtag(self, tag: str) -> None:
        if tag in _CARD_TAGS and tag != "br":
            self._parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        self._parts.append(html_lib.escape(data))

    def result(self) -> str:
        return "".join(self._parts)


def _sanitize_card_html(raw: str) -> str:
    parser = _CardHtmlSanitizer()
    parser.feed(raw or "")
    parser.close()
    return parser.result()


#: 栅格列数，与 ``static/css/dashboard.css`` 的 ``--dg-cols``、
#: ``static/js/dashboard-cards.js`` 的 ``COLUMNS`` 保持一致。
GRID_COLUMNS = 12
#: 卡片之间的间距（px），与 CSS 变量 ``--dg-gap`` 保持一致。
GRID_GAP = 24
#: 卡片最小高度（px）。
MIN_CARD_HEIGHT = 96
#: 纵向网格行高（px）：1 行 = 3rem = 48px，卡片高度按整数行声明。
GRID_ROW_HEIGHT = 48


def height_for_rows(rows: int) -> int:
    """把纵向行数换算成卡片像素高度：``rows * 48 - GRID_GAP``。

    用「行高 - 间距」而不是纯行高，是为了让相邻卡片叠放后底边自然对齐：
    5 行（216px）+ gap 24 + 10 行（456px）= 15 行（696px）。
    """
    if rows < 1:
        raise ValueError("rows 必须 >= 1")
    return rows * GRID_ROW_HEIGHT - GRID_GAP


#: 卡片默认高度（px）：统计卡 3 行（120px），单行完整显示（图标 + ``.card-body``）。
DEFAULT_CARD_HEIGHT = height_for_rows(3)
#: 前端拖动换位时行距 / 对齐线兜底的吸附步长（px）；与 `GRID_GAP` 成倍数，左右列容易齐底。
#: 卡片高度本身只取 `DashboardCard.height_presets` 里的档位（由整数行换算而来）。
HEIGHT_STEP = 8

#: 卡片分组：统计 / LLM 用量 / 活动可视化 / 插件。仅用于默认可见性与样式归类。
GROUPS = ("stats", "llm", "activity", "plugin")


@dataclass(frozen=True)
class DashboardCard:
    """一张首页卡片的登记信息（不可变，注册后按 id 索引）。

    :param id: 唯一标识（小写 kebab-case），前端本地偏好以此为准，发布后不要改名；
    :param title: 自定义弹窗里显示的标题；
    :param description: 自定义弹窗里的一行说明，说清这张卡展示什么；
    :param template: 卡片本体的局部模板路径；与 ``render`` 二选一；
    :param render: 返回 HTML 字符串的函数（插件没有模板文件时的入口）；
    :param width: 默认占用的栅格列数（1..12）；
    :param height: 默认高度（px，>= ``min_height``）；
    :param width_presets: 允许的栅格宽度档位（列数）；为空时只允许默认 ``width``；
    :param height_presets: 允许的高度档位（px）；为空时只允许默认 ``height``；
    :param min_width: 允许拖到的最小列数（所有宽度档位都必须不小于它）；
    :param min_height: 允许拖到的最小高度（px，所有高度档位都必须不小于它）；
    :param fit_height: 是否按内容自动长高（只长不缩，且只跳到 ``height_presets``
        内更高的档位），用于列表类卡片；纯图表、统计卡与热力图保持 ``False``；
    :param group: 分组，见 :data:`GROUPS`；
    :param default_visible: 首次访问时是否显示（``False`` 的卡不进默认布局）。
    """

    id: str
    title: str
    description: str
    template: str | None = None
    render: Callable[[], str] | None = None
    width: int = 3
    height: int = DEFAULT_CARD_HEIGHT
    width_presets: tuple[int, ...] | None = None
    height_presets: tuple[int, ...] | None = None
    min_width: int = 2
    min_height: int = MIN_CARD_HEIGHT
    fit_height: bool = False
    group: str = "stats"
    default_visible: bool = True
    plugin_id: str | None = None
    assets_css: tuple[str, ...] = ()
    assets_js: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.id or self.id != self.id.lower():
            raise ValueError("卡片 id 必须非空且为小写")
        if not self.id.replace("-", "").isalnum() or " " in self.id or "_" in self.id:
            raise ValueError(f"卡片 id 只能是 kebab-case：{self.id!r}")
        if self.group not in GROUPS:
            raise ValueError(f"未知的卡片分组：{self.group!r}")
        if not 1 <= self.width <= GRID_COLUMNS:
            raise ValueError(f"{self.id}: width 必须在 1..{GRID_COLUMNS}")
        if not 1 <= self.min_width <= self.width:
            raise ValueError(f"{self.id}: min_width 必须在 1..width")
        if self.height < self.min_height or self.min_height < MIN_CARD_HEIGHT:
            raise ValueError(
                f"{self.id}: height 不能小于 min_height 与 {MIN_CARD_HEIGHT}"
            )

        widths = tuple(
            sorted({int(item) for item in (self.width_presets or (self.width,))})
        )
        heights = tuple(
            sorted({int(item) for item in (self.height_presets or (self.height,))})
        )
        if self.width not in widths:
            raise ValueError(f"{self.id}: width 必须在 width_presets 内")
        if self.height not in heights:
            raise ValueError(f"{self.id}: height 必须在 height_presets 内")
        if any(item < self.min_width or item > GRID_COLUMNS for item in widths):
            raise ValueError(
                f"{self.id}: width_presets 必须位于 min_width..{GRID_COLUMNS}"
            )
        if any(item < self.min_height for item in heights):
            raise ValueError(f"{self.id}: height_presets 不能小于 min_height")
        object.__setattr__(self, "width_presets", widths)
        object.__setattr__(self, "height_presets", heights)

        if (self.template is None) == (self.render is None):
            raise ValueError(f"{self.id}: template 与 render 必须二选一")
        for asset in (*self.assets_css, *self.assets_js):
            if ".." in asset.replace("\\", "/") or asset.startswith("/"):
                raise ValueError(f"{self.id}: 插件资产路径必须是插件目录内相对路径")

    def render_html(self) -> str | None:
        """返回卡片本体的 HTML（模板型卡片返回 ``None``，由模板 include 渲染）。"""
        if self.render is None:
            return None
        return self.render()

    def safe_render_html(self) -> str:
        """插件卡片渲染失败时降级，不拖垮整个看板。"""
        import html as html_lib

        try:
            raw = self.render_html() or ""
            if self.plugin_id and not str(self.plugin_id).startswith("builtin-"):
                return _sanitize_card_html(raw)
            return raw
        except Exception:
            from .logging import logger

            logger.error(f"仪表盘卡片渲染失败: {self.id}")
            title = html_lib.escape(self.title)
            return (
                '<div class="card-body text-muted small">'
                f"卡片「{title}」暂时无法显示</div>"
            )


@dataclass(frozen=True)
class DashboardCardLayout:
    """卡片 + 默认摆放位置（``x``/``w`` 以栅格列计，``y``/``h`` 以像素计）。"""

    card: DashboardCard
    x: int
    y: int
    w: int
    h: int
    visible: bool = True

    @property
    def grid_style(self) -> str:
        """写成 CSS 自定义属性，供 ``.dashboard-grid__item`` 定位。"""
        return f"--dg-x:{self.x}; --dg-y:{self.y}px; --dg-w:{self.w}; --dg-h:{self.h}px"


_CARDS: dict[str, DashboardCard] = {}


def register_card(card: DashboardCard) -> DashboardCard:
    """登记一张卡片；id 重复或模板缺失时抛 ``ValueError``（插件加载应显式失败）。"""
    if card.id in _CARDS:
        raise ValueError(f"仪表盘卡片 id 重复：{card.id!r}")
    _CARDS[card.id] = card
    return card


def unregister_card(card_id: str) -> None:
    """移除登记（主要供插件热卸载与测试使用）。"""
    _CARDS.pop(card_id, None)


def unregister_cards_by_plugin(plugin_id: str) -> None:
    """回收某插件登记的全部卡片。"""
    for card_id in [cid for cid, card in _CARDS.items() if card.plugin_id == plugin_id]:
        unregister_card(card_id)


def registered_card_assets() -> dict[str, list[str]]:
    """返回已登记插件卡片声明的同源 CSS/JS（相对 ``/plugins/{id}/static/``）。"""
    css: list[str] = []
    js: list[str] = []
    for card in _CARDS.values():
        if not card.plugin_id:
            continue
        prefix = f"/plugins/{card.plugin_id}/static/"
        css.extend(prefix + path.lstrip("/") for path in card.assets_css)
        js.extend(prefix + path.lstrip("/") for path in card.assets_js)
    return {"css": css, "js": js}


def get_card(card_id: str) -> DashboardCard | None:
    """按 id 取卡片，未登记返回 ``None``。"""
    return _CARDS.get(card_id)


def registered_cards() -> tuple[DashboardCard, ...]:
    """按登记顺序返回全部卡片（含默认隐藏的卡）。"""
    return tuple(_CARDS.values())


def _conflicts(x: int, y: int, w: int, h: int, other: DashboardCardLayout) -> bool:
    """判断矩形是否与已摆放的卡片冲突（横向按列重叠，纵向留出 ``GRID_GAP``）。"""
    overlap_x = x < other.x + other.w and other.x < x + w
    overlap_y = y < other.y + other.h + GRID_GAP and other.y < y + h + GRID_GAP
    return overlap_x and overlap_y


def _first_fit(placed: list[DashboardCardLayout], w: int, h: int) -> tuple[int, int]:
    """自上而下、自左而右找第一个放得下的位置（保持旧版两列的观感）。"""
    candidates = sorted({0} | {item.y + item.h + GRID_GAP for item in placed})
    for y in candidates:
        for x in range(GRID_COLUMNS - w + 1):
            if not any(_conflicts(x, y, w, h, item) for item in placed):
                return x, y
    bottom = max((item.y + item.h + GRID_GAP for item in placed), default=0)
    return 0, bottom


def dashboard_layout() -> list[DashboardCardLayout]:
    """返回每张卡片的默认摆放位置（含默认隐藏的卡，隐藏卡不参与排版）。

    隐藏卡也一并返回，首页据此渲染出全部卡片节点，自定义弹窗才能列出它们；
    它们的 ``x``/``y`` 为 0，实际位置在用户打开时由前端按当前布局追加。
    """
    placed: list[DashboardCardLayout] = []
    for card in _CARDS.values():
        if not card.default_visible:
            placed.append(
                DashboardCardLayout(
                    card=card, x=0, y=0, w=card.width, h=card.height, visible=False
                )
            )
            continue
        x, y = _first_fit(
            [item for item in placed if item.visible], card.width, card.height
        )
        placed.append(
            DashboardCardLayout(card=card, x=x, y=y, w=card.width, h=card.height)
        )
    return placed


def layout_height(layout: list[DashboardCardLayout]) -> int:
    """默认布局的总高度（px），用于给容器一个占位高度，避免加载时页面跳动。"""
    return max((item.y + item.h for item in layout if item.visible), default=0)


def _register_builtin_cards() -> None:
    """登记内置卡片（顺序即默认摆放顺序）。"""
    stats = (
        ("stats-totals", "总同步次数", "累计同步成功的记录总数。", "stats_totals.html"),
        ("stats-today", "今日同步", "今天完成的同步记录数量。", "stats_today.html"),
        ("stats-success", "成功率", "最近同步的成功率占比。", "stats_success.html"),
        ("stats-errors", "失败次数", "最近同步中失败的记录数量。", "stats_errors.html"),
    )
    for card_id, title, description, template in stats:
        register_card(
            DashboardCard(
                id=card_id,
                title=title,
                description=description,
                template=f"dashboard/cards/{template}",
                width=3,
                height=DEFAULT_CARD_HEIGHT,
                width_presets=(2, 3, 4, 6),
                height_presets=(DEFAULT_CARD_HEIGHT,),
            )
        )

    for suffix, title, description, template in (
        (
            "calls",
            "LLM 调用次数",
            "最近一段时间内 LLM 匹配的调用总量。",
            "llm_calls.html",
        ),
        (
            "tokens",
            "LLM Token",
            "LLM 匹配消耗的输入输出 Token 总量。",
            "llm_tokens.html",
        ),
        ("latency", "LLM 延迟", "LLM 匹配的平均响应耗时。", "llm_latency.html"),
        ("errors", "LLM 失败", "LLM 匹配调用失败的数量。", "llm_errors.html"),
    ):
        register_card(
            DashboardCard(
                id=f"llm-{suffix}",
                title=title,
                description=description,
                template=f"dashboard/cards/{template}",
                width=3,
                height=DEFAULT_CARD_HEIGHT,
                width_presets=(2, 3, 4, 6),
                height_presets=(DEFAULT_CARD_HEIGHT,),
                group="llm",
                default_visible=False,
            )
        )

    register_card(
        DashboardCard(
            id="llm-trend",
            title="LLM 用量趋势",
            description="Token 用量与匹配质量随时间的变化。",
            template="dashboard/cards/llm_trend.html",
            width=12,
            height=height_for_rows(7),
            width_presets=(6, 12),
            height_presets=(height_for_rows(7), height_for_rows(10)),
            min_height=200,
            group="llm",
            default_visible=False,
        )
    )

    register_card(
        DashboardCard(
            id="sync-timeline",
            title="最近同步",
            description="最近的同步记录，新的从顶部出现。",
            template="dashboard/cards/sync_timeline.html",
            group="activity",
            width=6,
            height=height_for_rows(15),
            width_presets=(4, 6, 12),
            height_presets=(height_for_rows(15),),
            min_width=3,
            min_height=280,
            fit_height=True,
        )
    )
    register_card(
        DashboardCard(
            id="sync-heatmap",
            title="时间胶囊",
            description="按天展示最近一年的同步活跃度。",
            template="dashboard/cards/sync_heatmap.html",
            group="activity",
            width=6,
            height=height_for_rows(5),
            width_presets=(4, 6, 12),
            height_presets=(height_for_rows(5),),
            min_width=3,
            min_height=140,
        )
    )
    register_card(
        DashboardCard(
            id="sync-daily-trend",
            title="最近7天趋势",
            description="最近 7 天的同步数量走势。",
            template="dashboard/cards/sync_daily_trend.html",
            group="activity",
            width=6,
            height=height_for_rows(10),
            width_presets=(4, 6, 12),
            height_presets=(height_for_rows(7), height_for_rows(10)),
            min_width=3,
            min_height=280,
        )
    )
    register_card(
        DashboardCard(
            id="scheduler-status",
            title="调度器状态",
            description="各调度器任务的下次运行时间。",
            template="dashboard/cards/scheduler_status.html",
            group="activity",
            width=6,
            height=height_for_rows(8),
            width_presets=(4, 6, 12),
            height_presets=(height_for_rows(8), height_for_rows(10)),
            min_width=3,
            default_visible=False,
        )
    )


_register_builtin_cards()


__all__ = [
    "DEFAULT_CARD_HEIGHT",
    "GRID_COLUMNS",
    "GRID_GAP",
    "GRID_ROW_HEIGHT",
    "GROUPS",
    "HEIGHT_STEP",
    "MIN_CARD_HEIGHT",
    "DashboardCard",
    "DashboardCardLayout",
    "dashboard_layout",
    "get_card",
    "height_for_rows",
    "layout_height",
    "register_card",
    "registered_card_assets",
    "registered_cards",
    "unregister_card",
    "unregister_cards_by_plugin",
]
