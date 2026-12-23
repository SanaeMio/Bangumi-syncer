---
title: 🎨 前端设计规范
order: 17
---

# 🎨 前端设计规范

这份文档记录 Web 界面这套样式的来龙去脉：颜色、间距、圆角、阴影从哪来，动效怎么收敛，可访问性要做到什么程度，页面脚本和样式怎样按页加载。改样式或加页面之前先看这里，避免又写出第二套值。

文中的命令都在仓库根目录执行。

## 文件地图

| 位置 | 负责什么 |
| --- | --- |
| `static/css/tokens.css` | 设计 token 层：间距、字号、行高、字重、圆角、阴影分级、z-index、动效曲线与时长、状态层颜色。只定义自定义属性，不写选择器规则 |
| `static/css/theme-base.css` | 7 套主题色（亮/暗各一套）与 `:root` 基础变量，以及 `--app-primary-ink` / `--app-on-primary` 等语义色 |
| `static/css/states.css` | 空态 / 错误态 / 骨架屏、skip-link、全局 `:focus-visible` 轮廓 |
| `static/css/components.css` | 按钮、表单、卡片、下拉、分页、弹窗等通用组件 |
| `static/css/pages.css` | 各页面独有的排版（侧栏、登录页、配置页目录等） |
| `static/css/dashboard.css` | 仪表板栅格、卡片拖拽 / 拉伸、编辑态与自定义弹窗（只由 dashboard 引） |
| `static/css/records-detail.css` | 同步记录详情弹窗（dashboard 与 records 引） |
| `static/css/version-banner.css` | 版本胶囊与发行说明弹窗（只由 dashboard 引） |
| `static/css/app-anim.css` | 共享的 `@keyframes` 与入场错峰变量 |
| `static/css/motion.css` | 全站唯一的 `prefers-reduced-motion` 降级块，必须最后加载 |
| `static/css/records-list.css` | 列表页通用的小块样式（含 `.is-hidden`） |
| `static/css/confirm-dialog.css` | 全站确认框（`appConfirm`）样式，随 `base.html` 常驻 |
| `static/css/config.css`、`archive.css`、`replay.css`、`debug.css`、`mappings.css`、`pending-candidates.css`、`trakt-config.css`、`logs.css`、`agent-runs.css` | 各页面专属样式，只在对应模板的 `{% block page_css %}` 里引 |
| `static/js/ui-utils.js` | 通用工具：`escapeHtml`、`prefersReducedMotion()`、弹窗焦点还原、FormValidator |
| `static/js/confirm-dialog.js` | 全站确认框 `appConfirm({ title, message, confirmText, danger })` → Promise，替代原生 `confirm()` |
| `static/js/app-select.js` | 自定义下拉：把 `<select class="form-select">` 换成带 listbox 语义的组合框 |
| `static/js/app-filter.js` | 即时筛选：桌面改控件即拉取、手机底部面板点应用才提交；records / agent-runs / bangumi-replay / pending-candidates 共用 |
| `static/js/config/page-ui.js` | 配置页交互增强：目录搜索 / 定位 / 折叠、未保存修改提示与底部保存栏 |
| `static/js/dashboard-cards.js` | 仪表板卡片的拖动 / 拉伸 / 显隐与键盘操作 |

## 设计 token

所有 token 都在 `static/css/tokens.css` 的 `:root` 里（暗色阴影分级在 `[data-theme="dark"]` 块）。新样式优先引用 token，不要再写死数值；确实需要新档位时，先加到 token 层再引用。

### 间距（4px 基准）

| token | 值 | 用途 |
| --- | --- | --- |
| `--app-space-0` | `0` | 无间距 |
| `--app-space-1` | `0.25rem` | 图标与文字间隙 |
| `--app-space-2` | `0.5rem` | 紧凑控件内边距 |
| `--app-space-3` | `0.75rem` | 卡片内元素间距 |
| `--app-space-4` | `1rem` | 移动端卡片内边距 |
| `--app-space-5` | `1.25rem` | 卡片内边距 |
| `--app-space-6` | `1.5rem` | 卡片内边距（桌面）/ 区块间距 |
| `--app-space-8` | `2rem` | 区块间距 |
| `--app-space-10` | `2.5rem` | 页面级间距 |
| `--app-space-12` | `3rem` | 空态上下留白 |

### 字号、行高、字重

| token | 值 | 用途 |
| --- | --- | --- |
| `--app-fs-xs` | `0.75rem` | 12px：徽章、辅助说明 |
| `--app-fs-sm` | `0.8125rem` | 13px：表格次要信息 |
| `--app-fs-base` | `0.875rem` | 14px：正文、表格 |
| `--app-fs-md` | `1rem` | 16px：强调正文 |
| `--app-fs-lg` | `1.125rem` | 18px：卡片标题 |
| `--app-fs-xl` | `1.375rem` | 22px：页面标题 |
| `--app-fs-2xl` | `1.75rem` | 28px：统计数字 |
| `--app-lh-tight` / `-snug` / `-base` / `-relaxed` | `1.25` / `1.35` / `1.5` / `1.65` | 行高四档 |
| `--app-fw-regular` / `-medium` / `-semibold` | `400` / `500` / `600` | 字重三档 |

### 圆角与阴影

新增三档圆角 `--app-radius-xs`（6px）/ `-sm`（10px）/ `-md`（14px）。原有的 `--app-radius-card` / `-card-sm` / `-pill` / `-input` / `-btn` / `-shell` 留在 `theme-base.css`，其中按钮圆角是胶囊值（`--app-radius-btn: var(--app-radius-pill)`），有测试逐字锁定。

阴影分五级 `--app-shadow-xs` 到 `-xl`，旧的 `--app-shadow-card` / `-card-hover` / `-card-strong` / `-elevated` 是指向这五级的别名。暗色下五级换成更深的黑色，避免浅色阴影在深底上发灰。

### z-index

| token | 值 | 用途 |
| --- | --- | --- |
| `--app-z-base` | 0 | 普通内容 |
| `--app-z-raised` | 10 | 浮起的小块（下拉、悬浮按钮） |
| `--app-z-sticky` | 100 | 吸顶 / 吸底 |
| `--app-z-sidebar` | 1030 | 侧边栏 |
| `--app-z-backdrop` | 1040 | 弹窗遮罩 |
| `--app-z-modal` | 1055 | 弹窗本体 |
| `--app-z-toast` | 1080 | Toast，必须高于弹窗（有测试断言） |
| `--app-z-tooltip` | 1090 | tooltip |

### 动效

曲线与时长也在 token 层：

| token | 值 |
| --- | --- |
| `--app-ease-smooth` | `cubic-bezier(0.22, 1, 0.36, 1)`（`theme-base.css` 已有） |
| `--app-ease-out` | `cubic-bezier(0.16, 1, 0.3, 1)` |
| `--app-ease-in` | `cubic-bezier(0.4, 0, 1, 1)` |
| `--app-ease-in-out` | `cubic-bezier(0.65, 0, 0.35, 1)` |
| `--app-ease-spring` | `cubic-bezier(0.34, 1.56, 0.64, 1)`，只给开关 / 复选这类单元素微反馈，别用在列表和整页 |
| `--app-duration-instant` | `0.09s`：hover 颜色 |
| `--app-duration-fast` | `0.14s`：按压、小位移 |
| `--app-duration` | `0.2s`：默认（`theme-base.css`） |
| `--app-duration-slow` | `0.32s`：面板展开 |
| `--app-duration-enter` | `0.36s`：入场（`theme-base.css`） |
| `--app-duration-page` | `0.48s`：页面级 / 主题切换 |

入场错峰由 `--app-stagger-step: 14ms` 与 `--app-stagger-max: 3` 决定，元素上写 `--app-stagger-i`，由 CSS 算出延迟，不要再手写 `nth-child` 延迟表。主区入场统一是 `opacity: 0 → 1` 加 `translateY(6px) → 0`、0.22s（`app-anim.css`），新页只让正文入场，页头与首区最多差 40ms；侧栏菜单项只做 0.2s 淡入，不随主区上浮。退场反过来但比入场短。

几个固定动效：主题明暗 / 主题色切换由 `theme.js` 用 View Transition 做圆形扩散（上限 320ms，无 View Transitions 时走 `html.is-color-fading` 的 160ms 表面色淡变，不再克隆 `documentElement`）；确认框入场 200ms / 退场 140ms（`confirm-dialog.css`）；站内切页只有右侧主区内容重新入场，侧栏不重播。

性能上有几条红线：

- 只动 `transform` 和 `opacity`，别动 `top` / `left` / `width` / `height` / `box-shadow`；阴影要过渡就放到伪元素的 `opacity` 上。
- `will-change` 只在真正在动的元素上临时加，动完去掉。
- 不在 `requestAnimationFrame` 里交替读尺寸和写样式，先读完再批量写。

View Transition 只用于主题明暗 / 主题色切换的圆形扩散，不用于页面跳转。

### `prefers-reduced-motion`

降级规则全部集中在 `static/css/motion.css` 的那一个 `@media (prefers-reduced-motion: reduce)` 块里，由五处重复的块合并而来，**必须最后加载**。新增动效时把对应的降级规则补进这块，别在别处另写。JS 侧统一用 `ui-utils.js` 的 `prefersReducedMotion()` 判断。降级策略：关位移和错峰，保留不超过 120ms 的 `opacity` 淡入，关掉无限循环动画（例如进度条条纹）。

### 颜色与对比度

`theme-base.css` 为 7 个主题（sakura / amber / sakuragi / sanae / hatsune / tianyi / violet）各写了一组亮色与暗色，共 14 组。每组补充了：

- `--app-primary-ink`：主题色深色版，用作文字 / 图标色。要求对 `--app-bg-card` 和 `--app-bg` 都 ≥ 4.5:1；
- `--app-on-primary`：浅主题色实底上的前景（头像、徽标、详情主操作等）。要求同时对 `--app-primary` 和 `--app-primary-hover` ≥ 4.5:1（hover 背景与渐变都要覆盖）；
- `--app-primary-solid` / `--app-primary-solid-hover` / `--app-on-solid`：主按钮 `.btn-primary` 的实色亮面与白字。14 组主题（7 主题 × 明暗）各选一枚同色相、鲜亮但仍够深的实面色（如樱粉主题为莓粉 `#cc3f63`），不再用主题色混 40% 黑；悬停态在常态基础上压暗 12%，按下再压暗 10%，白字对常态、悬停与按下背景均 ≥ 4.5:1；
- `--app-state-hover` / `-focus` / `-pressed` / `-selected`：基于 `--app-primary-rgb` 的状态层；
- `--app-focus-ring` 与 `--app-border-focus`：键盘焦点环。

对比度用 `tools/wcag_contrast.py` 校验（`uv run python tools/wcag_contrast.py`），测试里直接调用同一份实现（`tests/test_tokens.py::TestWcagContrast`）。改主题色时先跑一遍脚本。`color-mix()` 算出来的画布底色脚本会按 sRGB 逐通道还原，不用手算。

## 可访问性清单

| # | 项 | 怎么验收 |
| --- | --- | --- |
| 1 | 正文 ≥ 4.5:1，大字 ≥ 3:1，组件边界 ≥ 3:1 | DevTools 对比度检查 + 对比度脚本 |
| 2 | 焦点指示器 ≥ 3:1 且不被遮挡 | Tab 遍历看一遍 |
| 3 | 7 主题 × 明暗共 14 组主题色文字对比度达标 | `tests/test_tokens.py::TestWcagContrast` |
| 4 | `<label>` 都有 `for` 指向控件（分组标题改用 `div` / `role="group"`） | `grep -rn "<label" templates/ \| grep -v "for="` 为空 |
| 5 | 每个控件有 `id` + 对应 `label[for]`，或用 `aria-label` | 同上 + 站点静态扫描 |
| 6 | skip-link 与 `<main id="mainContent" tabindex="-1">` | `base.html` / `login.html` 里 `mainContent` 各出现一次 |
| 7 | 每页恰好一个 `h1`，标题不跳级（`h1 → h2/h3/h4/h5`） | `grep -c "<h1"` 每页为 1；`grep -rn "<h6" templates/` 为空 |
| 8 | 装饰图标 `aria-hidden="true"`，纯图标按钮带 `aria-label` | `grep -rn '<i class="bi'` 逐条看 |
| 9 | 模态框根节点都有 `aria-labelledby`（指向同文件内的 id）和 `aria-modal="true"` | `tests/test_tokens.py::TestA11yStaticScan::test_all_modals_have_aria_labelledby` |
| 10 | 模态框打开时焦点进入，关闭时焦点还原到触发元素（`ui-utils.js` 统一处理） | 手工 Tab / 关闭 |
| 11 | `app-select` 有 listbox 语义与完整键盘操作 | `tests/test_tokens.py::TestA11yStaticScan::test_app_select_has_listbox_role` |
| 12 | 卡片拖拽 / 拉伸有键盘等价操作，结果写入 `aria-live` 区域 | 编辑态 Tab 到把手，方向键操作 |
| 13 | `:focus-visible` 统一，没有裸的 `outline: none` | `grep -rn "outline: none" static/css/` 只剩 `states.css` 里 `main:focus` 一处 |
| 14 | 表单错误有 `aria-invalid` + `aria-describedby` + `role="alert"` | `FormValidator` 生成的反馈 |
| 15 | 表格表头 `<th scope="col">`，排序按钮 `aria-sort` | 逐个列表页检查 |
| 16 | 动态区域（加载态、Toast、卡片播报）有 `aria-live` | `grep -rn "aria-live" templates/ static/js/` |
| 17 | 触摸目标 ≥ 44×44px | 移动端实际点一遍 |

## 组件宏库

`templates/_macros/ui.html` 提供 8 个宏。迁移页面时只做「手抄 HTML → 宏调用」的替换，宏输出与原来的 id / class / 结构逐字一致（JS 以及 `tests/test_ui_css.py` 都锁着这些锚点），语义化改动另开提交。

| 宏 | 参数 | 说明 |
| --- | --- | --- |
| `card_header` | `icon, title, extra_class="", icon_class="", title_class="", actions="", head_extra="", head_wrapper_class=""` | 卡片头：图标 + 标题。`actions` 排在标题后，`head_extra` 放在右侧（日志开关组、热力图图例），`head_wrapper_class` 非空时把标题行与 `head_extra` 包进同一层 flex 容器 |
| `stats_card` | `icon, label, value_id, value="--", icon_class="bg-primary-soft", body_class="p-4", extra_head="", value_class="", root_class="card stats-card h-100"` | 统计数字卡。`extra_head` 插在 `card-body` 之前（LLM 调用卡的详情角标）；id / group / 尺寸以注册表为准 |
| `filter_card` | `title, extra_class=""`，内容用 `{% call %}` | 筛选卡外壳：`card mb-4 filter-card` 加漏斗图标卡片头，`card-body` 内放调用方内容 |
| `pagination` | `nav_id, list_id, summary_id`（默认 `pagination-nav` / `pagination` / `pagination-summary`） | 分页三件套：`nav` + 页码 `ul` + 右侧统计。`renderAppPagination` 依赖这三个 id |
| `loading_state` | `id="loading", skeleton=true, label="加载中..."` | 默认 `is-hidden` 的加载态，由 `setAppTableLoading` 按 id 显隐 |
| `empty_state` | `id="empty-state", icon="inbox", title="", description="", extra_class="", actions=none` | 空态：图标 + 标题 + 描述 + 动作区；`--sm` 变体用 `extra_class="app-empty-state--sm"` |
| `icon` | `name, aria_hidden=true` | 装饰性图标默认对读屏隐藏；有语义的图标按钮传 `aria_hidden=false` 并自配 `aria-label` |
| `modal` | `id, title_id, title, modal_size="", dialog_attrs="", title_icon="", close_label="关闭"` | 模态框骨架：根节点带 `aria-labelledby` 与 `aria-modal="true"`，`caller()` 写 `modal-body` 内容 |

`mappings.html` 的 `#empty-state` 仍是手写块（结构里没有动作区），暂未迁到 `empty_state`；其余列表页已迁完。

## 页面样式与脚本加载约定

- **样式按页裁剪**：`base.html` 常驻 12 个样式表（`tokens.css`、`bootstrap.min.css`、`bootstrap-icons.css`、`theme-base.css`、`states.css`、`components.css`、`pages.css`、`app-anim.css`、`effects.css`、`records-list.css`、`motion.css`、`confirm-dialog.css`）。页面专属样式只在 `{% block page_css %}` 里追加：dashboard 引 `dashboard.css` + `version-banner.css` + `records-detail.css`，records 引 `records-detail.css`，config / debug / mappings / pending_candidates / bangumi_archive / bangumi_replay / logs / agent_runs / trakt/config 各引自己的页面样式（`pending_candidates.html` 另引 `mappings.css`）；新增页面样式时必须同时在 `static/css/` 建好文件（`test_other_base_pages_page_css_references_existing_files` 会查）。登录页与 trakt 授权结果页是独立模板，只引公共的 8 个（不带 `states.css`、`app-anim.css`、`records-list.css`、`confirm-dialog.css`）。
- **脚本全部 `defer`**：`<script src>` 一律加 `defer`，包括 `table-utils.js` 这类以前阻塞加载的。页面级脚本在模板里按依赖顺序写，别在模板里再写内联 `<script>` 块。
- **页面专属脚本**：只在用到它的模板里加载，并用 `TestPageScriptLoading` 的清单锁住（例如 `chart.js` / `sync-retry.js` / `version-release.js` / `upgrade.js` 只在 dashboard 分支）。`records-detail.js` 是 dashboard 与 records 两页共用，`table-utils.js` 由需要列表表格的页面各自加载：dashboard 分支里它排在 `records-detail.js` 前面（候选表要靠 `renderMatchCandidatesTable`），其余页面写在各自的 `{% block scripts %}` 里。
- **config 页脚本**：`static/js/config/*.js` 按 `common → oauth → accounts → proxy → webhook → llm → summary → notification` 的顺序加载，每个只出现一次。
- **`/static` 缓存**：静态资源统一加版本参数（`static_v` 过滤器）；带 `?v=` 的请求由 `CachedStaticFiles` 写长缓存 + `immutable`，裸地址 1 小时，响应再经 `GZipMiddleware` 压缩。
- **自托管**：不引任何外部 CDN 的字体、样式或脚本，图标用 `bootstrap-icons.css` 本地字体，图表用本地 `chart.js`。`tests/test_static_self_hosted.py` 会扫模板与手写静态文件。

### 三个通用交互约定

- **确认框**：危险 / 不可逆操作统一 `await appConfirm({ title, message, confirmText, danger: true })`（`static/js/confirm-dialog.js`，随 `base.html` 常驻）。约定：危险操作初始聚焦「取消」；Esc / 关闭按钮 / 遮罩点击都按取消处理；关闭后焦点回到触发元素。同步流程里的轻量确认可用 `confirmAction(message, callback)`（内部优先 `appConfirm`，无实现时退回原生 `confirm`）；配置页脚本用 `common.js` 的 `appConfirmDialog(options)`（同样带退回）。不要再新增裸 `confirm()`。

- **app-select**：`select.form-select` 会被 `static/js/app-select.js` 换成按钮 + 面板的组合框。按钮是 `role="combobox"`（`aria-expanded` / `aria-controls` / `aria-activedescendant`），面板是 `role="listbox"`，选项是 `role="option"` 且带 `aria-selected`。键盘：方向键、Home / End 移动高亮，Enter / Space 在按钮上展开、在面板里选定，Tab 收起，Escape 关闭；这些按键在按钮 / 面板的处理函数里都拦住了冒泡，不会再传到 Bootstrap 挂在 `document` 上的下拉键盘处理。原生 `select` 仍在表单里（`visually-hidden` + `aria-hidden`），`select.value = ''` 这类直接赋值会被 setter 拦截并同步按钮文案；`FormValidator` 写错误态时，`aria-invalid` 与 `aria-describedby` 会镜像到组合框按钮上（原有描述保留，只追加 / 移除本校验器那一个 id）；改了取值后按钮上的 `aria-invalid` 自动清掉。
- **仪表板键盘操作**：编辑态（点「自定义」进入）下，卡片抓柄和右下角尺寸把手才有 `tabindex="0"` 与 `aria-label`。右上角 × 按钮也在编辑态可聚焦，回车关闭卡片并把焦点交还「管理卡片」。方向键按阅读顺序换位，Enter / Space 进入拖动模式再按一次放下，Esc 取消，Home / End 直接移到首尾；右下角把手用上 / 下箭头在高度行档位间切换、左 / 右箭头在宽度列档位间切换。每次操作结果通过 `role="status" aria-live="polite"` 的 `#dashboardCardLiveRegion` 播报。同一区域里还懒建了一段隐藏的键盘快捷键提示文字 `#dashboardCardHotkeys`（不参与 live 播报）。键盘抓取中按 Esc 只取消这次移动，不会顺带退出编辑态。

## 性能预算

| 页面 | CSS 文件数 | 阻塞脚本 | 内联脚本 |
| --- | --- | --- | --- |
| 登录 / trakt 授权结果 | 8（独立模板，不带 `states.css` / `app-anim.css` / `records-list.css` / `confirm-dialog.css`） | 0 | ≤ 20 行 |
| dashboard | 15（公共 12 + `dashboard.css` + `version-banner.css` + `records-detail.css`） | 0 | ≤ 300 行（初始化数据） |
| records | 13（公共 12 + `records-detail.css`） | 0 | ≤ 300 行 |
| config / debug / mappings / pending_candidates / bangumi_archive / bangumi_replay / logs / agent_runs / trakt/config | 13（公共 12 + 1 个页面样式；`pending_candidates` 另加 `mappings.css` 共 14） | 0 | ≤ 300 行 |

`/static` 的缓存与 gzip 在 `app/main.py` 里做；`states.css`、`app-anim.css`、`records-list.css`、`confirm-dialog.css` 都在公共列表里，不要再单独加回页面模板。

## 自检

改前端后至少跑：

```bash
uv run ruff check . && uv run ruff format --check .
uv run djlint templates/ --check
uv run pytest tests/test_tokens.py tests/test_ui_css.py tests/test_theme_css.py tests/api/test_pages.py tests/api/test_dashboard_cards.py -q
node --check static/js/<改过的脚本>.js
```
