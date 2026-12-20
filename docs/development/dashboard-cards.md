---
title: 🧱 仪表盘卡片接入指南
order: 12
---

# 🧱 仪表盘卡片接入指南

首页仪表板的卡片清单、默认尺寸与摆放位置集中在 `app/core/dashboard_registry.py`，
模板只做循环渲染，前端（`static/js/dashboard-cards.js`）只做拖动 / 拉伸 / 显隐。
新增一张卡片不需要改首页模板骨架、路由或前端布局代码。

## 组成

| 位置 | 职责 |
| --- | --- |
| `app/core/dashboard_registry.py` | `DashboardCard` 数据结构、内置卡片登记、默认摆放算法、插件登记入口 |
| `templates/dashboard/cards/*.html` | 卡片本体的局部模板（一个 `.card` 元素）；卡片头用 `card_header`，统计卡用 `stats_card`（`llm_calls` 的详情角标走 `stats_card` 的 `extra_head` 槽位，热力图图例走 `card_header` 的 `head_extra` + `head_wrapper_class`） |
| `templates/dashboard.html` | 单一 `#dashboardGrid` 容器，循环 `dashboard_layout` |
| `static/js/dashboard-cards.js` | 12 栏自由布局、编辑态拖动 / 拉伸、显隐弹窗、按内容长高、`localStorage` 偏好 |
| `static/css/dashboard.css` | `.dashboard-grid*` / `.dashboard-card__*` / `.dashboard-customize__*` 样式 |
| `templates/_macros/ui.html` | 通用宏库（8 个宏）：`card_header`、`stats_card`、`filter_card`、`pagination`、`loading_state`、`empty_state`、`icon`、`modal`，用法见 [前端设计规范](./frontend-design-system) |
| `tests/api/test_dashboard_cards.py` | 注册表、默认布局与页面渲染的契约测试 |

## 布局语义

- **横向**按 12 栏栅格（`GRID_COLUMNS`），**纵向**按像素，间距 `GRID_GAP = 24`。
- **固定尺寸档位**：每张卡在注册表里用 `width_presets` / `height_presets` 声明允许的
  宽度（列）与高度（行）档位，默认尺寸 `width` / `height` 必须在档位内；未声明时只允许
  默认单档。前端编辑态拖右下角不再自由改像素，而是在这些档位间吸附；方向键也能在
  宽（列）/ 高（行）档位间切换，卡片始终落在固定尺寸上，整体排版更齐整。
  高度按统一行高换算：**1 行 = `GRID_ROW_HEIGHT = 48px`（3rem），实际高度 = 行数 × 48 − 间距 24**。
  内置档位（行）：统计卡 `3 行`；时间胶囊 `5 行`；趋势 / LLM 趋势 `7 / 10 行`；
  放送 / 调度器 `8 / 10 行`；最近同步 `15 行`。因此默认布局天然对齐：
  热力图 5 行 + 间距 + 趋势 10 行 = 最近同步 15 行。
- 默认活动区左右两列等高：热力图 5 行（216px）+ 缝 24 + 趋势 10 行（456px）= 最近同步 15 行（696px）。
- 卡片位置写成 `--dg-x` / `--dg-y` / `--dg-w` / `--dg-h` 四个自定义属性，
  服务端在 `style` 里给出默认值，**没有 JS 也能正确落位**；前端只负责改写它们。
- 默认摆放由 `dashboard_layout()` 按登记顺序做「首次适配」：先从左到右排满一行，
  再往下找第一个放得下的位置，效果与旧版两列仪表盘一致
  （最近同步占左 6 列，热力图 + 趋势叠在右 6 列）。
- 用户拖动后按「重力」向上压缩，不留悬空缝隙；偏好存 `localStorage`
  的 `app-dashboard-cards`（`{version: 2, layout, hidden}`），不落服务端。读取时
  宽高会按当前卡片档位校验并就近归整。
- **编辑态**：点顶栏「自定义」才进入编辑态（按钮变成「完成」、卡片显示虚线框、
  拖动与右下角尺寸把手可用；拖动按主屏幕方式插入、行满换行；拉伸只在预设档位间切换，
  松手后才把挡住的卡往下推），此时才出现「管理卡片」按钮打开显隐弹窗；
  每张卡右上角同时出现拖动把手与 × 关闭按钮，点 × 等价于在「管理卡片」里关闭该卡片
  （只隐藏卡片、不改数据，可随时重新打开），焦点会回到「管理卡片」按钮并播报；
  拖动 / 尺寸把手只对当前卡片生效。
  进入后栅格上方会出现操作说明（桌面与窄屏文案不同）。
  点「完成」或按 `Esc` 退出并保存。平时卡片不可拖动、不可拉伸，避免误操作。
- 宽度 `< 992px` 时降级为单列堆叠（表单式阅读），拖动与拉伸自动禁用。
- **取消语义**：拖动 / 拉伸在按下时保存整份布局快照（顺序、尺寸、位置）与焦点元素；拖拽监听挂到 `window` 的捕获阶段，只认与本次 `pointerId` 匹配的 `pointerup` 提交并落盘。以下情况一律撤销本次操作：`pointercancel`、并非正常释放后的 `lostpointercapture`、拖动 / 拉伸中按 `Esc`、拖动中跨入单列断点（与 `MOBILE_MAX_WIDTH` 同一媒体条件）——停掉 rAF、移除占位框与 `is-dragging` / `is-resizing` / `is-interacting` / `is-dropped` 类、把快照写回并 `apply()`、恢复焦点；`localStorage` 与 `window.dashboardCards.layout` 都保持拖动前。正常松手后再来的 `lostpointercapture` 因会话已清空会被忽略，不会二次撤销。
- `fit_height=True` 的卡片（最近同步）在数据渲染后按内容高度自动长高，但只跳到该卡
  `height_presets` 里更高的档位；到最高档仍放不下时由卡片内部滚动，不再产生任意高度。
  默认档位已保证两列齐底，因此不再自动拉伸某张卡去凑列高。
- **键盘操作**：编辑态下卡片抓柄（右上角）与右下角尺寸把手会被加上 `tabindex="0"` 和 `aria-label`（非编辑态移除）。卡片右上角另有 × 关闭按钮（编辑态可 Tab 聚焦，回车隐藏卡片并把焦点交还「管理卡片」）。方向键按阅读顺序换位，Enter / Space 进入拖动模式再按一次放下，Esc 取消，Home / End 直接移到首尾；右下角把手用上 / 下箭头在高度档位间切换、左 / 右箭头在宽度档位间切换（不越界）。每次移动 / 换档的结果写进 `role="status" aria-live="polite"` 的 `#dashboardCardLiveRegion`，读屏会念「XXX 移到第 N 行第 M 列」「尺寸调整为 宽 N 列、高 N 行」。
  键盘换位复用指针拖拽的 `layoutDragMove`，换档复用 `pushDown` + `persist`，两条路径不会分叉。键盘抓取中按 Esc 只回滚这次移动，不退出编辑态。播报区首次播报时会在同一节点里顺带建出隐藏的快捷键提示文字 `#dashboardCardHotkeys`，只供查阅，不进 live 播报。
- **脚本依赖**：`records-detail.js` 的候选表渲染在 `table-utils.js` 里，dashboard 分支先加载 `table-utils.js` 再加载 `records-detail.js`。

## 新增内置卡片

1. 新建局部模板 `templates/dashboard/cards/<名字>.html`，根元素写一个 `.card`
   （卡片高度由栅格决定，内容区请自行处理溢出）。卡片头用 `_macros/ui.html` 的
   `card_header(icon, title)`，统计数字卡用 `stats_card(icon, label, value_id, value)`，
   别手抄一份；宏输出的 id / class 与手写 HTML 等价，id 与尺寸仍以注册表为准。
   卡片头右侧要放开关组、图例一类内容时，用 `card_header` 的 `head_extra` 与
   `head_wrapper_class` 槽位（例如热力图卡的图例），不要再手抄 `card-header` 结构；
   统计卡要带角标时用 `stats_card` 的 `extra_head`。
2. 在 `app/core/dashboard_registry.py` 的 `_register_builtin_cards()` 里登记：

```python
from app.core.dashboard_registry import DashboardCard, height_for_rows, register_card

register_card(
    DashboardCard(
        id="sync-weekly-report",          # 小写 kebab-case，前端偏好以此为准，发布后不要改
        title="每周同步报表",
        description="按周汇总的同步成功与失败数量。",
        template="dashboard/cards/sync_weekly_report.html",
        width=6,                           # 默认占 6 列（一半）
        height=height_for_rows(8),         # 默认高度按行声明：8 行 = 8×48 − 24 = 360px
        width_presets=(4, 6, 12),          # 编辑态允许切换的宽度档位（列）
        height_presets=(height_for_rows(8), height_for_rows(10)),  # 8 / 10 行
        fit_height=True,                   # 内容更高时跳到更高的预设档位
        group="activity",                  # stats / llm / activity
    )
)
```

3. 若卡片需要前端行为（例如图表在尺寸变化后重绘），监听首页事件，不要改
   `dashboard-cards.js`：

```javascript
document.addEventListener('dashboard:layout-changed', function (event) {
    // event.detail.layout: { cardId: { x, y, w, h } }
    myChart.resize()
})
```

- `dashboard:cards-ready`：布局首次就绪（含 `layout`、`reset()`、`setVisible()`、`relayout()`）。
  同一份 API 也挂在 `window.dashboardCards` 上，供先于它执行的脚本直接调用。
- `dashboard:layout-changed`：用户拖动 / 拉伸 / 显隐后触发。

默认隐藏的卡片（例如「我在追的放送」「调度器状态」）在用户打开前**不要发起网络请求**：
脚本先判断 `document.querySelector('[data-dashboard-card="<id>"]')` 是否带 `d-none`，
隐藏时只监听上面两个事件，等卡片可见后再加载。

## 插件接入自定义卡片

插件没有模板文件时，用 `render` 回调直接返回 HTML 字符串（与 `template` 二选一）：

```python
from app.core.dashboard_registry import DashboardCard, register_card


def render_plugin_card() -> str:
    return '<div class="card"><div class="card-body p-4">来自插件的卡片</div></div>'


register_card(
    DashboardCard(
        id="plugin-pluginname-status",
        title="插件运行状态",
        description="由插件注册的自定义卡片。",
        render=render_plugin_card,
        width=4,
        height=180,
    )
)
```

约定与校验（`DashboardCard.__post_init__` 会直接抛 `ValueError`，让插件加载显式失败）：

- `id`：非空小写 kebab-case，**全局唯一**（重复登记直接报错），建议加插件名前缀；
- `width`：`1..12`，且 `min_width <= width`；`height >= min_height >= 96`；
- `width_presets` / `height_presets`：编辑态可切换的宽度（列）/ 高度档位，必须包含默认
  `width` / `height`，宽度不小于 `min_width` 且不超过 12 列，高度不小于 `min_height`；
  内置卡片高度统一用 `height_for_rows(n)` 按 48px 行高换算；不声明时默认只有
  `(width,)` / `(height,)` 单档（前端编辑态不显示该卡尺寸把手）；
- `fit_height`：内容高度随数据变化（列表、日历一类）时设 `True`，
  前端渲染后会按内容跳到更高的 `height_presets` 档位；纯图表、统计数字、格子尺寸固定的
  热力图保持 `False`；
- `group`：只能是 `stats` / `llm` / `activity`；
- `template` 与 `render` 必须且只能提供一个；
- `default_visible=False` 的卡片同样会渲染进 DOM（自定义弹窗要能列出它），
  但默认隐藏、不参与默认摆放，用户打开时由前端按「首次适配」找第一个空位；
- 移除卡片用 `unregister_card(card_id)`；本地偏好里已不存在的 id 会被自动丢弃。

## 卡片常量速查

| 常量 | 位置 | 值 |
| --- | --- | --- |
| `GRID_COLUMNS` | `app/core/dashboard_registry.py` | `12`（与 CSS `--dg-cols`、JS `COLUMNS` 一致） |
| `GRID_GAP` | `app/core/dashboard_registry.py` | `24`（px，与 `--dg-gap` 一致） |
| `GRID_ROW_HEIGHT` | `app/core/dashboard_registry.py` | `48`（px，1 行 = 3rem；卡片高度 = 行数 × 48 − 24） |
| `height_for_rows()` | `app/core/dashboard_registry.py` | 行数 → 卡片像素高度（内置卡片高度都用它换算） |
| `HEIGHT_STEP` | `app/core/dashboard_registry.py` | `8`（px，拖动换位时 y 对齐网格步长；卡片高度只取预设行档） |
| `MIN_CARD_HEIGHT` | `app/core/dashboard_registry.py` | `96`（px） |
| `DEFAULT_CARD_HEIGHT` | `app/core/dashboard_registry.py` | `height_for_rows(3)` = `120`（px，统计卡 3 行） |
| `DashboardCard.min_width` / `min_height` 默认 | `app/core/dashboard_registry.py` | `2` / `96`（min_height 取 `MIN_CARD_HEIGHT`） |
| `STORAGE_VERSION` / `STORAGE_KEY` | `static/js/dashboard-cards.js` | `2` / `app-dashboard-cards` |
| `FALLBACK_HEIGHT` | `static/js/dashboard-cards.js` | `120`（px，统计卡 3 行默认高度兜底） |
| `MAX_HEIGHT` | `static/js/dashboard-cards.js` | `1600`（px） |
| `MOBILE_MAX_WIDTH` | `static/js/dashboard-cards.js` | `991`（与 CSS `max-width: 991.98px` 对齐，窄屏禁用拖动） |

卡片 id 全部由注册表登记，模板里用 `data-dashboard-card="<id>"` 标记，前端偏好以 id 为准，发布后不要改名。

## 自检

改动卡片区后至少跑：

```bash
uv run pytest tests/api/test_dashboard_cards.py tests/api/test_pages.py -q
uv run ruff check . && uv run ruff format --check .
uv run djlint templates/ --check
```
