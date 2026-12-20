/**
 * 仪表盘卡片的拖动、拉伸与显示开关。
 *
 * 卡片清单与默认尺寸 / 摆放由后端注册表给出（app/core/dashboard_registry.py），
 * 本文件只做三件事：
 *   1. 把布局写进卡片的 --dg-x/--dg-y/--dg-w/--dg-h 自定义属性（定位交给 CSS）；
 *   2. 拖动换位、拖右下角在预设档位间切换宽高，并把偏好存进 localStorage（不落服务端）；
 *   3. 自定义弹窗里只控制「显示哪些卡片」，顺序与大小在首页拖出来。
 *
 * 布局单位：横向按 12 栏栅格（列），纵向按「行」（1 行 = 48px，卡片高度 =
 * 行数 × 48 - gap）；卡片尺寸不再自由取值，只能吸附到每张卡注册的宽度 / 高度预设档位
 * （DOM 上的 data-width-presets / data-height-presets，由 app/core/dashboard_registry.py
 * 换算后下发）。
 * 拖动换位（像编辑手机桌面图标）：拖动开始时把被拖卡从「可见卡片顺序」里取出来，
 * 指针落到某个槽位 → 用 insertIndexFromPointer 算出插入索引 → packClusters 按
 * 12 栏行优先流式重排其余卡片并自动补齐空洞（displayLayout）；其它卡片按顺序滑到新槽位、
 * 被挤开的卡回填空位（交换 / 让位），占位框平滑跟到被拖卡的槽位。
 * 被拖卡视觉位置当帧跟指针（0 滞后），不参与流式重排；松手后它从指针处滑落到槽位（FLIP）。
 * 拉伸：只改当前这张，松手后再把被挡住的卡往下推。
 * 键盘换位：仍走 layoutDragMove（按坐标吸附 + 让位），与指针拖拽互不干扰。
 */
(function () {
    'use strict'

    var STORAGE_KEY = 'app-dashboard-cards'
    var STORAGE_VERSION = 2
    var FALLBACK_COLUMNS = 12
    // 24px（1.5rem），与注册表 GRID_GAP 一致
    var FALLBACK_GAP = 24
    var FALLBACK_HEIGHT = 120
    var FALLBACK_MIN_HEIGHT = 96
    var HEIGHT_STEP = 8
    // 与注册表 GRID_ROW_HEIGHT 一致：纵向 1 行 = 3rem = 48px，卡片高度 = 行数 × 48 - gap
    var GRID_ROW_HEIGHT = 48
    var MAX_HEIGHT = 1600
    // 与 CSS max-width: 991.98px 对齐：整数视口宽 ≤991 流式栅格，禁止拖 / 拉
    var MOBILE_MAX_WIDTH = 991
    // 指针移动超过这个距离才开始重排（卡片的视觉位移从按下那刻起就跟手，不等阈值）：
    // 手抖不出重排，单击标题仍是单击
    var DRAG_THRESHOLD = 4
    // 纵向吸附到对齐线（0、其它卡的顶 / 底边）的磁吸半径（px），超出就用 HEIGHT_STEP 网格
    var SNAP_TOLERANCE = 12
    // 卡片视觉位置贴到占位框的磁吸半径（px）：靠拢就被吸过去，离开就跟着指针走
    var MAGNET_TOLERANCE = 40
    // 按编辑顺序重排（指针拖动）时，落点插槽的滞后：换槽位后指针继续前进超过这个距离
    // 才换到下一个槽位，免得卡在槽位边界上来回跳（同 iOS 图标拖动的手感）
    var SLOT_HYSTERESIS = 12
    // 松手落位动画（ms）：被拖卡从指针处滑回槽位、邻居收尾，与 CSS 的落位过渡对齐
    var DROP_DURATION = 220

    var grid = null
    var placeholder = null
    var modalEl = null
    var modalInstance = null
    var state = null
    var defaults = null
    var dragState = null
    var resizeTimer = null
    var fitTimer = null
    var readyDispatched = false
    var editing = false
    // metrics() 缓存：几何只在初始化 / 尺寸变化 / 进出编辑态时重算，指针移动中不读布局
    var metricsCache = null
    var metricsGridWidth = -1
    var metricsObserver = null

    // ========== 基础工具 ==========

    function getGrid() {
        if (!grid || !grid.isConnected) grid = document.getElementById('dashboardGrid')
        return grid
    }

    function getItems() {
        var target = getGrid()
        if (!target) return []
        return Array.prototype.slice.call(
            target.querySelectorAll('.dashboard-grid__item')
        )
    }

    function cardId(el) {
        return el.getAttribute('data-dashboard-card') || ''
    }

    /** 卡片标题：优先注册表写在 DOM 上的 data-card-title，供播报与 aria-label 使用 */
    function cardTitle(el) {
        var title = el && el.getAttribute('data-card-title')
        if (title) return title
        var header = el && el.querySelector('.card-header-title')
        return (header && header.textContent.trim()) || cardId(el)
    }

    function numberAttr(el, name, fallback) {
        var value = parseInt(el.getAttribute(name), 10)
        return isNaN(value) ? fallback : value
    }

    function clamp(value, min, max) {
        return Math.min(max, Math.max(min, value))
    }

    // HTML 转义统一用 ui-utils.js 的 window.escapeHtml（base.html 先于本文件加载）
    function escapeHtml(text) {
        if (typeof window.escapeHtml === 'function') return window.escapeHtml(text)
        return String(text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;')
    }

    function isMobile() {
        return window.innerWidth <= MOBILE_MAX_WIDTH
    }

    function invalidateMetrics() {
        metricsCache = null
    }

    /**
     * 网格几何（列数 / 间距 / 列宽 / 步长）。
     * 曾经每调一次就挂探针读 gap；现在是「读一次就缓存」：只在初始化、窗口 resize、
     * 网格尺寸变动（ResizeObserver）与进出编辑态时失效重算，拖动中只读缓存。
     */
    function metrics() {
        var target = getGrid()
        if (!target) {
            return {
                columns: FALLBACK_COLUMNS,
                gap: FALLBACK_GAP,
                width: 0,
                colWidth: 0,
                stride: 0
            }
        }
        if (metricsCache && metricsGridWidth === target.clientWidth) {
            return metricsCache
        }
        var style = window.getComputedStyle(target)
        var columns =
            parseInt(style.getPropertyValue('--dg-cols'), 10) || FALLBACK_COLUMNS
        // --dg-gap 是 rem（1.5rem = 24px）：读它的实际像素宽度，不能 parseInt 原值（得到 1.5）
        var gap = gapOf(target)
        // 栅格内宽 = 容器宽 - 1 个 gap，每列 (内宽 + gap) / 列数，与 CSS calc 同一组数
        var width = target.clientWidth
        var colWidth = (width - (columns - 1) * gap) / columns
        metricsCache = {
            columns: columns,
            gap: gap,
            width: width,
            colWidth: colWidth,
            stride: colWidth + gap
        }
        metricsGridWidth = width
        return metricsCache
    }

    /**
     * --dg-gap 声明为 rem（1.5rem）：getComputedStyle 对一个未注册的自定义属性只返回原始
     * 声明串，parseFloat 会得到 1.5 而不是 24。挂一个探针元素用同一条 token 求它的
     * 实际像素宽度，零假设地拿到 24。只在 metrics() 缓存失效时调用。
     */
    function gapOf(target) {
        var probe = document.createElement('div')
        probe.style.cssText =
            'position:absolute;left:-9999px;top:0;visibility:hidden;pointer-events:none;width:var(--dg-gap,' +
            FALLBACK_GAP +
            'px)'
        target.appendChild(probe)
        var gap = probe.getBoundingClientRect().width
        probe.parentNode.removeChild(probe)
        if (!gap || isNaN(gap) || gap < 0) return FALLBACK_GAP
        return gap
    }

    /** 指针在栅格里的位置：列按 12 栏（含 gap 的步长）折算，y 相对容器顶边 */
    function pointerOnGrid(event) {
        var m = metrics()
        var rect = dragState && dragState.gridRect ? dragState.gridRect : getGrid().getBoundingClientRect()
        // 指针事件自带 clientX/clientY；重算目标时也接受任意 { clientX, clientY }
        var col = (event.clientX - rect.left + m.gap) / m.stride
        var x = clamp(col, 0, m.columns)
        return {
            col: x,
            y: event.clientY - rect.top
        }
    }

    function minWidthOf(el) {
        return numberAttr(el, 'data-min-width', 2)
    }

    function minHeightOf(el) {
        return numberAttr(el, 'data-min-height', FALLBACK_MIN_HEIGHT)
    }

    /** 解析 "2,3,4,6" 这类预设档位列表；去重、升序、非法值忽略 */
    function numericPresets(raw) {
        if (!raw) return []
        var seen = {}
        return String(raw)
            .split(',')
            .map(function (part) {
                return parseInt(part, 10)
            })
            .filter(function (value) {
                if (isNaN(value) || value <= 0 || seen[value]) return false
                seen[value] = true
                return true
            })
            .sort(function (a, b) {
                return a - b
            })
    }

    /** 卡片允许的宽度档位（列）；缺省退化为只允许默认宽度 */
    function widthPresetsOf(el) {
        var minW = minWidthOf(el)
        var fallback = clamp(
            numberAttr(el, 'data-card-width', 3),
            minW,
            FALLBACK_COLUMNS
        )
        var list = numericPresets(
            el && el.getAttribute('data-width-presets')
        ).filter(function (w) {
            return w >= minW && w <= FALLBACK_COLUMNS
        })
        if (!list.length) list = [fallback]
        return list
    }

    /** 卡片允许的高度档位（px）；缺省退化为只允许默认高度 */
    function heightPresetsOf(el) {
        var minH = minHeightOf(el)
        var fallback = clamp(
            numberAttr(el, 'data-card-height', FALLBACK_HEIGHT),
            minH,
            MAX_HEIGHT
        )
        var list = numericPresets(
            el && el.getAttribute('data-height-presets')
        ).filter(function (h) {
            return h >= minH && h <= MAX_HEIGHT
        })
        if (!list.length) list = [fallback]
        return list
    }

    function hasResizeOptions(el) {
        return widthPresetsOf(el).length > 1 || heightPresetsOf(el).length > 1
    }

    /** 把卡片像素高度换算成纵向行数，供播报 / 提示使用（3 行 = 120px 这类） */
    function rowsOfHeight(height) {
        var gap = metrics().gap || FALLBACK_GAP
        return Math.max(1, Math.round((height + gap) / GRID_ROW_HEIGHT))
    }

    /** 在预设档位里取离目标值最近的一档；maxValue 限制不能超过可用空间 */
    function nearestPreset(presets, value, maxValue) {
        var best = null
        var bestDiff = Infinity
        presets.forEach(function (preset) {
            if (maxValue != null && preset > maxValue) return
            var diff = Math.abs(preset - value)
            if (
                diff < bestDiff - 1e-6 ||
                (Math.abs(diff - bestDiff) <= 1e-6 &&
                    (best == null || preset < best))
            ) {
                best = preset
                bestDiff = diff
            }
        })
        if (best != null) return best
        if (maxValue != null) return Math.max(1, maxValue)
        return value
    }

    /** 预设档位按方向（+1 更大 / -1 更小）切到相邻一档，到头或没得选返回 null */
    function stepPreset(presets, current, direction, maxValue) {
        var valid = presets.filter(function (preset) {
            return maxValue == null || preset <= maxValue
        })
        if (!valid.length) return null
        var index = 0
        var bestDiff = Infinity
        valid.forEach(function (preset, i) {
            var diff = Math.abs(preset - current)
            if (diff < bestDiff - 1e-6) {
                bestDiff = diff
                index = i
            }
        })
        var nextIndex = clamp(index + direction, 0, valid.length - 1)
        if (nextIndex === index) return null
        return valid[nextIndex]
    }


    // ========== 状态读写 ==========

    function geometryOf(el) {
        var style = el.style
        var x = parseInt(style.getPropertyValue('--dg-x'), 10)
        var y = parseFloat(style.getPropertyValue('--dg-y'))
        var w = parseInt(style.getPropertyValue('--dg-w'), 10)
        var h = parseFloat(style.getPropertyValue('--dg-h'))
        return {
            x: isNaN(x) ? 0 : x,
            y: isNaN(y) ? 0 : y,
            w: isNaN(w) ? numberAttr(el, 'data-card-width', 3) : w,
            h: isNaN(h) ? numberAttr(el, 'data-card-height', FALLBACK_HEIGHT) : h
        }
    }

    function captureDefaults() {
        var layout = {}
        var hidden = []
        getItems().forEach(function (el) {
            var id = cardId(el)
            if (!id) return
            layout[id] = geometryOf(el)
            if (el.classList.contains('d-none')) hidden.push(id)
        })
        defaults = { version: STORAGE_VERSION, layout: layout, hidden: hidden }
    }

    function sanitize(raw) {
        if (!raw || raw.version !== STORAGE_VERSION) return null
        if (!raw.layout || typeof raw.layout !== 'object') return null

        var layout = {}
        Object.keys(raw.layout).forEach(function (id) {
            var item = raw.layout[id]
            if (!item) return
            var x = parseInt(item.x, 10)
            var y = parseFloat(item.y)
            var w = parseInt(item.w, 10)
            var h = parseFloat(item.h)
            layout[id] = {
                x: isNaN(x) ? 0 : clamp(x, 0, FALLBACK_COLUMNS - 1),
                y: isNaN(y) ? 0 : Math.max(0, y),
                w: isNaN(w) ? 3 : clamp(w, 1, FALLBACK_COLUMNS),
                h: isNaN(h)
                    ? FALLBACK_HEIGHT
                    : clamp(h, FALLBACK_MIN_HEIGHT, MAX_HEIGHT)
            }
        })

        var hidden = Array.isArray(raw.hidden)
            ? raw.hidden.filter(function (id) {
                  return typeof id === 'string'
              })
            : []
        return { version: STORAGE_VERSION, layout: layout, hidden: hidden }
    }

    function readState() {
        try {
            var raw = window.localStorage.getItem(STORAGE_KEY)
            if (!raw) return null
            return sanitize(JSON.parse(raw))
        } catch (e) {
            return null
        }
    }

    function writeState(next) {
        try {
            window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
        } catch (e) {
            // 隐私模式等场景写不进去：本次会话内的排序仍然生效
        }
    }

    function cloneDefaults() {
        var layout = {}
        Object.keys(defaults.layout).forEach(function (id) {
            var item = defaults.layout[id]
            layout[id] = { x: item.x, y: item.y, w: item.w, h: item.h }
        })
        return {
            version: STORAGE_VERSION,
            layout: layout,
            hidden: defaults.hidden.slice()
        }
    }

    /** 注册表新增 / 删除了卡片时，让本地偏好跟上 DOM */
    function normalize(next) {
        var result = { version: STORAGE_VERSION, layout: {}, hidden: [] }
        var known = {}

        getItems().forEach(function (el) {
            var id = cardId(el)
            if (!id) return
            known[id] = true
            var item = next.layout[id]
            if (!item) {
                item = defaults.layout[id] || geometryOf(el)
            }
            var h = clamp(item.h, FALLBACK_MIN_HEIGHT, MAX_HEIGHT)
            var x = clamp(item.x, 0, FALLBACK_COLUMNS - 1)
            var y = Math.max(0, item.y)
            // 卡片尺寸只允许落在当前注册的预设档位（防止偏好里的越界 / 失效值）
            var w = nearestPreset(
                widthPresetsOf(el),
                clamp(item.w, 1, FALLBACK_COLUMNS),
                Math.max(1, FALLBACK_COLUMNS - x)
            )
            h = nearestPreset(heightPresetsOf(el), h)
            result.layout[id] = {
                x: x,
                y: y,
                w: w,
                h: h
            }
        })

        result.hidden = next.hidden.filter(function (id) {
            return known[id]
        })
        return result
    }

    // ========== 布局运算 ==========

    function overlaps(a, b, gap) {
        return (
            a.x < b.x + b.w &&
            b.x < a.x + a.w &&
            a.y < b.y + b.h + gap &&
            b.y < a.y + a.h + gap
        )
    }

    /** 把被移动卡片压到的其它卡片依次往下推（连锁）；让位后的 y 落在 HEIGHT_STEP 网格上 */
    function pushDown(movedId, gap) {
        var queue = [movedId]
        var guard = 0
        while (queue.length && guard < 500) {
            guard += 1
            var currentId = queue.shift()
            var current = state.layout[currentId]
            if (!current) continue
            Object.keys(state.layout).forEach(function (id) {
                if (id === currentId || state.hidden.indexOf(id) !== -1) return
                var other = state.layout[id]
                if (overlaps(current, other, gap)) {
                    other.y = snapToStep(current.y + current.h + gap)
                    queue.push(id)
                }
            })
        }
    }

    /** 重力压缩：按 (y, x) 顺序让每张卡尽量往上贴，消除悬空空隙 */
    function cloneLayout(layout) {
        var out = {}
        Object.keys(layout).forEach(function (id) {
            var item = layout[id]
            out[id] = { x: item.x, y: item.y, w: item.w, h: item.h }
        })
        return out
    }

    /** 只含可见卡片的布局副本：隐藏卡片（llm-* 等）坐标一律 0,0，参与拖拽会把它们拖进来 */
    function visibleLayout() {
        var out = {}
        visibleLayoutIds().forEach(function (id) {
            var item = state.layout[id]
            out[id] = { x: item.x, y: item.y, w: item.w, h: item.h }
        })
        return out
    }

    function assignLayout(next) {
        Object.keys(state.layout).forEach(function (id) {
            var item = next[id]
            if (!item) return
            state.layout[id].x = item.x
            state.layout[id].y = item.y
            state.layout[id].w = item.w
            state.layout[id].h = item.h
        })
    }

    function visibleLayoutIds() {
        return Object.keys(state.layout).filter(function (id) {
            return state.hidden.indexOf(id) === -1
        })
    }

    /** 同一列、上下紧贴的卡片成一组（热力图+趋势），整组上下让位 */
    function columnCluster(id, layout, gap) {
        var item = layout[id]
        if (!item) return [id]
        var col = visibleLayoutIds().filter(function (otherId) {
            var other = layout[otherId]
            return other && other.x === item.x && other.w === item.w
        })
        col.sort(function (a, b) {
            return layout[a].y - layout[b].y
        })
        var index = col.indexOf(id)
        if (index < 0) return [id]
        var start = index
        var end = index
        while (start > 0) {
            var above = layout[col[start - 1]]
            var current = layout[col[start]]
            if (Math.abs(above.y + above.h + gap - current.y) < 0.5) start -= 1
            else break
        }
        while (end < col.length - 1) {
            var currentEnd = layout[col[end]]
            var below = layout[col[end + 1]]
            if (Math.abs(currentEnd.y + currentEnd.h + gap - below.y) < 0.5) end += 1
            else break
        }
        return col.slice(start, end + 1)
    }

    function clusterHeight(members, layout, gap) {
        var height = 0
        members.forEach(function (id, index) {
            height += layout[id].h
            if (index < members.length - 1) height += gap
        })
        return height
    }

    function restackCluster(members, y, gap) {
        var nextY = y
        members.forEach(function (id) {
            state.layout[id].y = nextY
            nextY += state.layout[id].h + gap
        })
    }

    /** 拖动结束：占位框缩回一张卡的高度，同列下面的成员能上提的提回来（只上提到不 overlap 为止） */
    function settleCluster(id, gap) {
        var members = columnCluster(id, state.layout, gap)
        if (members.length < 2) return
        var index = members.indexOf(id)
        var head = state.layout[id]
        var floor = head.y + head.h + gap
        for (var i = index + 1; i < members.length; i += 1) {
            var member = state.layout[members[i]]
            if (member.y > floor) member.y = floor
            floor = member.y + member.h + gap
        }
    }

    function allClusters(layout, gap) {
        var seen = {}
        var clusters = []
        visibleLayoutIds().forEach(function (id) {
            if (seen[id]) return
            var members = columnCluster(id, layout, gap)
            members.forEach(function (member) {
                seen[member] = true
            })
            clusters.push({
                ids: members,
                x: layout[members[0]].x,
                w: layout[members[0]].w,
                y: layout[members[0]].y,
                h: clusterHeight(members, layout, gap)
            })
        })
        return clusters
    }

    /** 拖动中卡片所在的集群（可能只有它自己，也可能带着上下紧贴的同列卡） */
    function clusterOf(id, layout, gap) {
        var result = null
        allClusters(layout, gap).forEach(function (cluster) {
            if (cluster.ids.indexOf(id) !== -1) result = cluster
        })
        return result
    }

    /**
     * 从左到右、行满换行，类似主屏幕图标流式排布。
     * 只计算并返回槽位 { cluster, x, y, w, h }，不改 state.layout；
     * 键盘换位与最近槽位兜底都拿它的结果当「第 i 个槽位」。
     */
    function packClusters(order, gap, columns) {
        // 按「行」分批：每行从左到右累计 x，放不下就换行、行高取本行最高的卡。
        // 先按行分组再写 y，避免「本行先放矮卡、后跟高卡」时下一行按矮卡起算。
        var rows = []
        var row = []
        var x = 0
        order.forEach(function (cluster) {
            var width = cluster.w
            if (x > 0 && x + width > columns) {
                rows.push(row)
                row = []
                x = 0
            }
            row.push(cluster)
            x += width
        })
        if (row.length) rows.push(row)

        var slots = []
        var y = 0
        rows.forEach(function (members) {
            var slotY = y
            var x2 = 0
            var rowH = 0
            members.forEach(function (cluster) {
                slots.push({
                    cluster: cluster,
                    x: x2,
                    y: slotY,
                    w: cluster.w,
                    h: cluster.h
                })
                x2 += cluster.w
                rowH = Math.max(rowH, cluster.h)
            })
            y += rowH + gap
        })
        return slots
    }

    function measurePack(order, gap, columns) {
        return packClusters(order, gap, columns)
    }

    /**
     * 指针（列单位 + 相对网格顶部的 px）是否落在槽位里。
     * pointerCol 来自 pointerOnGrid，带 gap 偏移：px = pointerCol * stride - gap。
     */
    function slotContains(slot, pointerCol, pointerY) {
        var m = metrics()
        var box = clusterBox(slot, m.stride, m.gap)
        var px = pointerCol * m.stride - m.gap
        return px >= box.left && px <= box.right && pointerY >= box.top && pointerY <= box.bottom
    }

    /** 点到槽位框的最近距离平方（在框里就是 0） */
    function boxDistance(box, px, py) {
        var dx = px < box.left ? box.left - px : px > box.right ? px - box.right : 0
        var dy = py < box.top ? box.top - py : py > box.bottom ? py - box.bottom : 0
        return dx * dx + dy * dy
    }

    /**
     * 指针落点的插入索引（0..others.length，others 是去掉被拖簇之后的顺序）。
     * 以「当前顺序」（被拖簇插在 current 处）的槽位为参照 —— 也就是画面上看到的布局：
     * 1. 指针还在被拖卡自己的槽位里 → 索引不动（占位框没让开）；
     * 2. 指针在别的槽位里 / 离最近的槽位最近 → 用被压住那张卡的中心线分前后：
     *    宽卡（宽 > 高）按中心线左 / 右，高卡（时间线这类，高 > 宽）按中心线上 / 下；
     *    插在它前面 = base，后面 = base + 1（base 是那张卡在 others 里的序号）；
     * 3. 滞后：指针在中心线 ± SLOT_HYSTERESIS 内、且当前索引就在这两侧之一时保持不变，
     *    指针在中心线附近来回晃不会让卡片左右跳。
     */
    function insertIndexFromPointer(others, dragged, pointerCol, pointerY, gap, columns) {
        var stride = metrics().stride
        if (!others.length) return 0
        var current = dragState && dragState.insertIndex != null ? dragState.insertIndex : 0
        current = clamp(current, 0, others.length)
        var order = others.slice()
        order.splice(current, 0, dragged)
        var slots = measurePack(order, gap, columns)
        var px = pointerCol * stride - gap
        var cursor = { x: px, y: pointerY }

        var currentSlot = slots[current]
        if (currentSlot && slotContains(currentSlot, pointerCol, pointerY)) {
            return current
        }

        var best = -1
        var bestDist = Infinity
        slots.forEach(function (slot, i) {
            if (i === current) return
            var dist = boxDistance(clusterBox(slot, stride, gap), cursor.x, cursor.y)
            if (dist < bestDist) {
                bestDist = dist
                best = i
            }
        })
        if (best < 0) return current

        var slot = slots[best]
        var box = clusterBox(slot, stride, gap)
        // 高卡（时间线）看上下，宽卡看左右
        var tall = slot.h > box.right - box.left
        var center = tall ? (box.top + box.bottom) / 2 : (box.left + box.right) / 2
        var along = tall ? cursor.y - center : cursor.x - center
        // 槽位 best 在「去掉被拖簇」的顺序里的序号
        var base = best > current ? best - 1 : best
        var candidate = along < 0 ? base : base + 1
        if (
            Math.abs(along) < SLOT_HYSTERESIS &&
            (current === base || current === base + 1)
        ) {
            return current
        }
        return candidate
    }

    function snapToColumn(rawX, width, columns) {
        return clamp(Math.round(rawX), 0, Math.max(0, columns - width))
    }

    /** 纵向兜底吸附到 8px 网格（行高 48px 与预设高度都落在这一网格上） */
    function snapToStep(value) {
        return Math.max(0, Math.round(value / HEIGHT_STEP) * HEIGHT_STEP)
    }

    /**
     * 拖动时纵向的对齐线：0、其它可见卡的顶边（y）与底边 + gap。
     * 指针算出的 y 先往最近的线上吸（SNAP_TOLERANCE 内），吸不上再落到 HEIGHT_STEP 网格。
     * 邻居让位的底界也取同一组线，使拖出来的所有 y 都是齐的。
     */
    function dragGuideLines(id, base, gap) {
        var lines = [0]
        Object.keys(base).forEach(function (key) {
            if (key === id) return
            var other = base[key]
            lines.push(other.y)
            lines.push(other.y + other.h + gap)
        })
        return lines
    }

    /** 把 rawY 吸附到最近的参考线上（超出磁吸半径就落到 HEIGHT_STEP 网格） */
    function snapToGuide(rawY, lines) {
        var value = Math.max(0, rawY)
        var best = value
        var bestDist = SNAP_TOLERANCE + 0.001
        lines.forEach(function (line) {
            var dist = Math.abs(line - value)
            if (dist < bestDist) {
                bestDist = dist
                best = line
            }
        })
        if (best === value) return snapToStep(value)
        return Math.max(0, best)
    }

    /** 邻居让位后的 y：能用「另一张卡的底边 + gap」刚好让开就取它，否则退到 HEIGHT_STEP 网格 */
    function snapPushY(value, lines) {
        var v = Math.max(0, value)
        var best = null
        lines.forEach(function (line) {
            if (line + 0.001 < v) return
            if (best === null || line < best) best = line
        })
        return best !== null ? best : snapToStep(v)
    }

    /** 占位框去舍入误差，保证与落盘后的 --dg-y 完全一致（邻居让位坐标也是整数） */
    function tidyY(value) {
        var rounded = Math.round(value)
        return Math.abs(value - rounded) < 0.01 ? rounded : value
    }

    /**
     * 编辑态拖动：12 栏落点吸附。
     * - 被拖卡片吸附到指针所在的列（四舍五入后夹在 0..cols-w）；纵向先吸到对齐线
     *   （0、其它卡的顶边 / 底边 + gap），不在磁吸范围内就落到 HEIGHT_STEP 网格。
     * - 同一列里上下紧贴的卡（热力图 / 趋势）是一簇：落回原列时整簇一起参与占位
     *   （占位框框住整块），换列就只算被拖的单张。
     * - 其余卡片按 base 里 (y, x) 的阅读顺序逐簇检查：被已放置的卡片压住的整簇下移
     *   到恰好让开并吸附到同一条对齐线上（链式到稳定），被让位的卡不回挤被拖的卡；
     *   每帧都从 base 重算。
     */
    function layoutDragMove(target, gap) {
        var m = metrics()
        var columns = m.columns
        var id = dragState.id
        var base = dragState.baseLayout
        if (!base || !base[id]) return
        var item = base[id]
        var snappedX = snapToColumn(target.x, item.w, columns)
        var guideY = dragGuideLines(id, base, gap)
        // 键盘移槽位时给的目标已是整数槽位，不再二次吸附；指针拖动则吸到对齐线 / 8px 网格
        var y = dragState.snapY === false ? Math.max(0, target.y) : snapToGuide(target.y, guideY)
        target.y = y
        // 对齐线：除被拖卡外的每张卡的顶边与底边 + gap（包含被让位后的新位置，供邻居取整）
        var lines = guideY.slice()

        var dragged = dragState.cluster
        if (!dragged || dragged.ids.indexOf(id) === -1) {
            dragged = clusterOf(id, base, gap) || { ids: [id], x: item.x, w: item.w }
        }
        var members = dragged.ids.slice()
        if (snappedX !== dragged.x) members = [id]
        var pos = dragged.ids.indexOf(id)

        // 落回原列且是整簇之一：上面紧贴的成员留在原位，被拖项至少贴到它下面
        if (members.length > 1 && pos > 0) {
            for (var i = 0; i < pos; i += 1) {
                y = Math.max(y, base[dragged.ids[i]].y + base[dragged.ids[i]].h + gap)
            }
            y = tidyY(y)
            target.y = y
        }

        // 从 base 生成布局副本，被拖卡（及同簇成员）先放好
        var layout = {}
        Object.keys(base).forEach(function (key) {
            var src = base[key]
            layout[key] = { x: src.x, y: src.y, w: src.w, h: src.h }
        })
        layout[id].x = snappedX
        layout[id].y = y
        if (members.length > 1) {
            var shift = y - base[id].y
            dragged.ids.forEach(function (memberId) {
                layout[memberId].x = snappedX
                layout[memberId].y = base[memberId].y + shift
            })
        }

        // 其余卡片按 base 阅读顺序（先上后下、再左到右）逐张检查：
        // 与任何已放好的卡片重叠就下移到刚好让开，再把它加入已放置集合（链式让位）。
        // 只下移不改列；被拖区固定不动；让位后的 y 取对齐线上的最近值（吸不上就 8px 网格）。
        var placed = []
        if (members.length > 1) {
            dragged.ids.forEach(function (key) {
                placed.push({ x: layout[key].x, y: layout[key].y, w: layout[key].w, h: layout[key].h })
            })
        } else {
            placed.push({ x: layout[id].x, y: layout[id].y, w: layout[id].w, h: layout[id].h })
        }

        var restIds = visibleLayoutIds().filter(function (key) {
            return members.indexOf(key) === -1
        })
        restIds.sort(function (a, b) {
            return base[a].y - base[b].y || base[a].x - base[b].x
        })
        restIds.forEach(function (otherId) {
            var box = layout[otherId]
            var guard = 0
            var moved = true
            while (moved && guard < 50) {
                moved = false
                guard += 1
                var push = 0
                placed.forEach(function (act) {
                    if (!(act.x < box.x + box.w && box.x < act.x + act.w)) return
                    if (box.y < act.y + act.h + gap && act.y < box.y + box.h + gap) {
                        var need = act.y + act.h + gap - box.y
                        if (need > push) push = need
                    }
                })
                if (push > 0.5) {
                    box.y = snapPushY(box.y + push, lines)
                    moved = true
                }
            }
            lines.push(box.y)
            lines.push(box.y + box.h + gap)
            placed.push({ x: box.x, y: box.y, w: box.w, h: box.h })
        })

        // 同列上下紧贴的卡片保持紧贴：整列重新按 (top-顺序、gap) 排一遍（不动被拖簇和已让位的簇）
        Object.keys(layout).forEach(function (key) {
            var cur = state.layout[key]
            var next = layout[key]
            if (!cur || !next) return
            cur.x = next.x
            cur.y = tidyY(next.y)
            cur.w = next.w
            cur.h = next.h
        })
    }

    /**
     * 与 columnCluster 相同，但只在「不包含被拖集群成员」的卡片间成簇。
     * y 判断以 base 为准（拖底那一刻的布局，之后每帧都从它推）。
     */
    function columnClusterIn(id, base, gap, excludeIds) {
        var item = base[id]
        if (!item) return [id]
        var col = visibleLayoutIds().filter(function (otherId) {
            if (excludeIds.indexOf(otherId) !== -1) return false
            var other = base[otherId]
            return other && other.x === item.x && other.w === item.w
        })
        col.sort(function (a, b) {
            return base[a].y - base[b].y
        })
        var index = col.indexOf(id)
        if (index < 0) return [id]
        var start = index
        var end = index
        while (start > 0) {
            var above = base[col[start - 1]]
            var current = base[col[start]]
            if (Math.abs(above.y + above.h + gap - current.y) < 0.5) start -= 1
            else break
        }
        while (end < col.length - 1) {
            var currentEnd = base[col[end]]
            var below = base[col[end + 1]]
            if (Math.abs(currentEnd.y + currentEnd.h + gap - below.y) < 0.5) end += 1
            else break
        }
        return col.slice(start, end + 1)
    }

    /**
     * 为刚打开的卡片找第一个空位（与后端 dashboard_registry._first_fit 同语义：
     * 自上而下扫描候选 y，自左向右找第一个不冲突的列）。隐藏卡片不参与占用。
     */
    function firstFit(w, h, gap, skipId) {
        var occupied = getItems()
            .filter(function (el) {
                var id = cardId(el)
                return id !== skipId && state.hidden.indexOf(id) === -1
            })
            .map(function (el) {
                return state.layout[cardId(el)]
            })
            .filter(Boolean)
        if (!occupied.length) return { x: 0, y: 0 }

        var columns = metrics().columns
        var candidates = [0]
        occupied.forEach(function (item) {
            candidates.push(item.y + item.h + gap)
        })
        candidates.sort(function (a, b) {
            return a - b
        })

        for (var c = 0; c < candidates.length; c += 1) {
            var y = candidates[c]
            for (var x = 0; x + w <= columns; x += 1) {
                var box = { x: x, y: y, w: w, h: h }
                var clash = occupied.some(function (item) {
                    return overlaps(box, item, gap)
                })
                if (!clash) return { x: x, y: y }
            }
        }
        return { x: 0, y: maxBottom() + gap }
    }

    /**
     * 只处理真正重叠的卡片：读取已保存布局时，若历史版本把卡叠在一起（老数据或缩放
     * 后宽度变了），把被压到的卡下移到刚好让开；没有重叠时一张都不动（不按 y 重排）。
     * 按 (y, x) 顺序逐张检查，被压到的卡整簇下移。
     */
    function resolveOverlaps(gap) {
        var ids = visibleLayoutIds().slice()
        ids.sort(function (a, b) {
            var la = state.layout[a]
            var lb = state.layout[b]
            return la.y - lb.y || la.x - lb.x
        })
        var placed = []
        ids.forEach(function (id) {
            var item = state.layout[id]
            var guard = 0
            var moved = true
            while (moved && guard < 50) {
                moved = false
                guard += 1
                var push = 0
                placed.forEach(function (other) {
                    if (!(other.x < item.x + item.w && item.x < other.x + other.w)) return
                    if (item.y < other.y + other.h + gap && other.y < item.y + item.h + gap) {
                        var need = other.y + other.h + gap - item.y
                        if (need > push) push = need
                    }
                })
                if (push > 0.5) {
                    item.y += Math.ceil(push)
                    moved = true
                }
            }
            placed.push({
                id: id,
                x: item.x,
                y: item.y,
                w: item.w,
                h: item.h
            })
        })
    }

    function compact(gap) {
        var ids = Object.keys(state.layout).filter(function (id) {
            return state.hidden.indexOf(id) === -1
        })
        ids.sort(function (a, b) {
            var left = state.layout[a]
            var right = state.layout[b]
            return left.y - right.y || left.x - right.x
        })

        var placed = []
        ids.forEach(function (id) {
            var item = state.layout[id]
            var y = 0
            placed.forEach(function (other) {
                if (item.x < other.x + other.w && other.x < item.x + item.w) {
                    y = Math.max(y, other.y + other.h + gap)
                }
            })
            item.y = y
            placed.push(item)
        })
    }

    function maxBottom() {
        var bottom = 0
        getItems().forEach(function (el) {
            var id = cardId(el)
            if (state.hidden.indexOf(id) !== -1) return
            var item = state.layout[id]
            if (item) bottom = Math.max(bottom, item.y + item.h)
        })
        return bottom
    }

    // ========== 渲染 ==========

    // 内容比当前高度高的卡片（最近同步）按内容长高：只跳到该卡片高度预设里更高的档位，
    // 不产生任意像素高度；到最高档仍放不下时由卡片内部滚动，保持整体排版齐整。
    // 只长不缩：数据变少时保持当前档位，重置布局即可回到默认。
    function fitCardHeight(el, item) {
        var prev = el.style.height
        el.style.height = 'auto'
        var natural = Math.ceil(el.getBoundingClientRect().height)
        el.style.height = prev
        if (!natural || natural >= 100000) return false
        if (natural <= item.h) return false
        var target = null
        heightPresetsOf(el).forEach(function (height) {
            if (height <= item.h || height < natural) return
            if (target == null || height < target) target = height
        })
        if (target == null) return false
        item.h = Math.min(target, MAX_HEIGHT)
        return true
    }

    function fitHeights() {
        if (!state || isMobile()) return
        var gap = metrics().gap
        var changed = false

        getItems().forEach(function (el) {
            if (el.getAttribute('data-fit-height') !== '1') return
            var id = cardId(el)
            var item = state.layout[id]
            if (!item || state.hidden.indexOf(id) !== -1) return
            if (fitCardHeight(el, item)) {
                pushDown(id, gap)
                changed = true
            }
        })

        if (changed) compact(gap)
        if (changed) apply()
    }

    function scheduleFit() {
        if (fitTimer) window.clearTimeout(fitTimer)
        fitTimer = window.setTimeout(function () {
            fitTimer = null
            fitHeights()
        }, 80)
    }

    function writeGeometry(el, item) {
        el.style.setProperty('--dg-x', String(Math.round(item.x)))
        el.style.setProperty('--dg-y', Math.round(item.y) + 'px')
        el.style.setProperty('--dg-w', String(item.w))
        el.style.setProperty('--dg-h', Math.round(item.h) + 'px')
    }

    function apply() {
        var target = getGrid()
        if (!target) return

        var mobile = isMobile()
        var bottom = 0

        getItems().forEach(function (el) {
            var id = cardId(el)
            var item = state.layout[id]
            if (!item) return
            var hidden = state.hidden.indexOf(id) !== -1
            el.classList.toggle('d-none', hidden)
            writeGeometry(el, item)
            if (!hidden && !mobile) bottom = Math.max(bottom, item.y + item.h)
        })

        target.style.setProperty('--dg-height', mobile ? 'auto' : bottom + 'px')
        target.classList.toggle('is-mobile', mobile)

        if (readyDispatched) {
            document.dispatchEvent(
                new CustomEvent('dashboard:layout-changed', {
                    detail: { layout: snapshot() }
                })
            )
        }
    }

    function snapshot() {
        var out = {}
        Object.keys(state.layout).forEach(function (id) {
            var item = state.layout[id]
            out[id] = { x: item.x, y: item.y, w: item.w, h: item.h }
        })
        return out
    }

    function persist() {
        writeState(state)
        apply()
    }

    // ========== 键盘等价：不用指针也能换位 / 拉伸 ==========

    /** 卡片标题（用于播报）；取不到时退回注册表里的 id（cardTitle 定义在本文件开头） */

    // ========== 拖动 / 拉伸 ==========

    function ensurePlaceholder() {
        if (placeholder && placeholder.isConnected) return placeholder
        placeholder = document.createElement('div')
        placeholder.className = 'dashboard-grid__item dashboard-grid__placeholder'
        placeholder.setAttribute('aria-hidden', 'true')
        getGrid().appendChild(placeholder)
        return placeholder
    }

    function removePlaceholder() {
        if (placeholder && placeholder.parentNode) {
            placeholder.parentNode.removeChild(placeholder)
        }
        placeholder = null
    }

    function movePlaceholder(target, m) {
        var el = ensurePlaceholder()
        var mm = m || metrics()
        el.style.left = target.x * mm.stride + 'px'
        el.style.top = target.y + 'px'
        el.style.width = Math.max(0, target.w * mm.stride - mm.gap) + 'px'
        el.style.height = target.h + 'px'
    }

    /** 记住占位框最后一次的位置：落盘后的 --dg-x/--dg-y 与它一致 */
    function rememberPlaceholderBox(box) {
        if (dragState) dragState.slot = box
    }

    function grabPointer(el, event, mode) {
        var pointerId = event.pointerId
        if (pointerId == null || typeof el.setPointerCapture !== 'function') return
        try {
            el.setPointerCapture(pointerId)
            dragState.pointerId = pointerId
            // 捕获在 pointerdown 派发结束后才生效（真拖动中 pointermove 的 target 就是这张卡）；
            // 合成事件（无真实指针）不会触发 gotpointercapture，也要挂到卡上兜底
            el.addEventListener('gotpointercapture', onPointerCapture)
        } catch (e) {
            dragState.pointerId = null
        }
    }

    /** 指针捕获到手：pointermove / up 只在卡片上派发，不再冒泡到 document */
    function onPointerCapture() {
        if (!dragState) return
        dragState.el.removeEventListener('gotpointercapture', onPointerCapture)
    }

    function releasePointer(el, pointerId) {
        if (pointerId == null || typeof el.releasePointerCapture !== 'function') return
        try {
            if (el.hasPointerCapture(pointerId)) el.releasePointerCapture(pointerId)
        } catch (e) {
            // 已经释放 / 元素被移除：忽略
        }
    }

    function startInteraction(event, el, mode) {
        var id = cardId(el)
        var item = state.layout[id]
        if (!item || isMobile()) return
        // 键盘正在抓取时不能另起指针拖拽，否则 Esc 回滚会拿到半截布局
        if (keyboardMove) cancelKeyboardMove()

        var m = metrics()
        var rect = getGrid().getBoundingClientRect()
        var pointer = pointerOnGrid(event)
        // 拖动开始前拍一份完整布局快照：取消（pointercancel / 意外失去捕获 / Esc / 跨入单列断点）
        // 时靠它把 state 与 DOM 恢复原样，且不写 localStorage。正常松手提交后才落盘。
        var snapshot = cloneLayout(state.layout)
        // 记下拖动前的焦点（以及卡片把手）供取消后归还焦点
        var focusEl = document.activeElement
        if (
            !focusEl ||
            focusEl === document.body ||
            focusEl === document.documentElement
        ) {
            focusEl =
                event.target instanceof Element
                    ? event.target.closest('[data-card-drag], [data-card-resize]')
                    : null
        }
        // 一次拖动只读一次网格矩形与卡片矩形：之后每帧只算数、不读布局
        // 有序重排（指针拖动）：拖动开始时拍一份「可见卡片顺序」：按当前布局的阅读顺序
        // （先上后下、同行左到右）；被拖卡不在顺序里，拖动中插到目标索引处。
        // 键盘拖动不填：键盘仍走 layoutDragMove 的坐标吸附 + 让位。
        var sortOrder = null
        var dragCluster = null
        var startIndex = null
        if (mode === 'move') {
            var baseSnap = visibleLayout()
            sortOrder = dragClusters(baseSnap, m.gap)
            dragCluster = clusterOfId(sortOrder, id) || {
                ids: [id],
                x: item.x,
                y: item.y,
                w: item.w,
                h: item.h
            }
            // 初始插入索引 = 被拖簇在「去掉它之后」的顺序里的位置（也就是它原来排第几）
            startIndex = 0
            sortOrder.forEach(function (cluster, i) {
                if (cluster === dragCluster) startIndex = i
            })
        }
        dragState = {
            id: id,
            el: el,
            mode: mode,
            sortOrder: sortOrder,
            dragCluster: dragCluster,
            gridIndex: startIndex,
            displayLayout: null,
            startX: event.clientX,
            startY: event.clientY,
            originLeft: rect.left + item.x * m.stride,
            originTop: rect.top + item.y,
            gridRect: { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
            pointerId: null,
            grabCol: pointer.col - item.x,
            grabRow: pointer.y - item.y,
            origin: { x: item.x, y: item.y, w: item.w, h: item.h },
            target: { x: item.x, y: item.y, w: item.w, h: item.h },
            slot: null,
            // baseLayout 只记可见卡片：拖动时的让位只发生在可见卡之间
            baseLayout: visibleLayout(),
            // 拖动前的完整布局（含隐藏卡坐标）：取消时原样恢复
            snapshot: snapshot,
            focusEl: focusEl,
            cluster: null,
            minWidth: minWidthOf(el),
            minHeight: minHeightOf(el),
            insertIndex: startIndex,
            pointer: null,
            moved: false,
            frame: 0,
            pending: null,
            resize: null
        }

        el.classList.add(mode === 'move' ? 'is-dragging' : 'is-resizing')
        getGrid().classList.add('is-interacting')
        grabPointer(el, event, mode)
        if (mode === 'move') movePlaceholder(dragState.target, m)

        // pointermove / up 都挂在卡片自身上（捕获后事件就是派给它的，不会再多绕一层 document）；
        // 没有捕获能力（合成事件 / 老浏览器）时再加 window 捕获阶段的全局兜底
        // pointercancel / lostpointercapture 是「取消」而不是松手：分别走撤销流程；
        // 正常松手时先清 dragState 再释放捕获，补派的 lostpointercapture 不会再触发撤销
        el.addEventListener('pointermove', onPointerMove)
        el.addEventListener('pointerup', onPointerUpEvent)
        el.addEventListener('pointercancel', onPointerCancel)
        el.addEventListener('lostpointercapture', onLostPointerCapture)
        // 取消类事件始终加一层 window 捕获监听：即使合成事件直接派到 window / document 上也能撤销
        window.addEventListener('pointercancel', onPointerCancel, true)
        window.addEventListener('lostpointercapture', onLostPointerCapture, true)
        if (dragState.pointerId == null) {
            window.addEventListener('pointermove', onPointerMove, true)
            window.addEventListener('pointerup', onPointerUpEvent, true)
        }
        event.preventDefault()
    }

    /**
     * pointermove 可能一帧来好几次（高刷鼠标 / 触控板）：
     * - 被拖卡的 transform（视觉位置）同步写，不等 rAF，人眼看得到的就是指针在哪卡在哪；
     * - 重排 / 占位框 / 邻居让位这些会引发样式的活交给 rAF，只记最后一个位置，每帧最多算一次。
     */
    function onPointerMove(event) {
        if (!dragState) return
        // 只有发起这次拖动的指针能驱动它；多指触控时其它指针的移动直接忽略
        if (!samePointer(event)) return
        // 跨入单列断点：本次拖动立即撤销（resize 监听也会兜底，这里防一帧滞后）
        if (isMobile()) {
            cancelInteraction()
            return
        }
        dragState.stillFrames = 0
        dragState.pending = { x: event.clientX, y: event.clientY }
        followPointer(event.clientX, event.clientY)
        if (!dragState.moved) return
        if (dragState.frame) return
        dragState.frame = window.requestAnimationFrame(function () {
            if (!dragState) return
            dragState.frame = 0
            settlePointer()
        })
    }

    function settlePointer() {
        if (!dragState) return
        var pending = dragState.pending
        dragState.pending = null
        if (pending) applyPointer(pending.x, pending.y)
    }

    /**
     * 跟手：把被拖卡片视觉上摆到指针处。
     * 拉伸：跟手变宽 / 变高，占位框同时预览。
     * 还没过 DRAG_THRESHOLD 之前不写 transform：卡片不动，过了阈值那一下立刻出现在指针处（不跳旧位）。
     */
    function followPointer(clientX, clientY) {
        if (!dragState) return
        var dx = clientX - dragState.startX
        var dy = clientY - dragState.startY
        dragState.pointerOffset = { x: dx, y: dy }
        if (!dragState.moved) {
            if (Math.abs(dx) < DRAG_THRESHOLD && Math.abs(dy) < DRAG_THRESHOLD) return
            dragState.moved = true
        }
        if (dragState.mode === 'move') {
            magnetToTarget()
        } else {
            resizeFollow()
        }
    }

    /**
     * 拉伸的吸附：宽高分别吸附到该卡片注册的预设档位（宽度按列 / 高度按行换算的像素），
     * 宽度不超过当前列起点右侧的可用空间；高度档位已经过注册表校验。
     * 跟手预览（resizeFollow）与 rAF 落盘（applyPointer）都用这一套公式。
     */
    function resizeTarget(origin, dx, dy, m) {
        var el = dragState && dragState.el
        var available = Math.max(1, m.columns - origin.x)
        var rawW = Math.round((origin.w * m.stride + dx) / m.stride)
        var widths = el ? widthPresetsOf(el) : [origin.w]
        var heights = el ? heightPresetsOf(el) : [origin.h]
        return {
            w: nearestPreset(widths, rawW, available),
            h: nearestPreset(heights, origin.h + dy)
        }
    }

    /** 拉伸中的视觉尺寸：宽高跟指针，邻居不动 */
    function resizeFollow() {
        if (!dragState) return
        var offset = dragState.pointerOffset || { x: 0, y: 0 }
        var m = metrics()
        var size = resizeTarget(dragState.origin, offset.x, offset.y, m)
        dragState.el.style.width = Math.max(0, size.w * m.stride - m.gap) + 'px'
        dragState.el.style.height = size.h + 'px'
    }

    /**
     * 磁性贴合：卡片的视觉左上角靠近占位框（已吸附的列 / 对齐线）就吸到框上，
     * 离开磁吸半径（MAGNET_TOLERANCE）又回到指针处。
     * 占位框位置由 rAF 那一轮算好，这里只读几次数字，不读布局。
     */
    function magnetToTarget() {
        if (!dragState) return
        if (sortedPreview()) {
            // 有序重排：卡片视觉位置紧贴指针，不再磁性吸到槽位（槽位由占位框提示）
            var raw = dragState.pointerOffset || { x: 0, y: 0 }
            dragState.el.style.transform =
                'translate3d(' + raw.x + 'px,' + raw.y + 'px,0)'
            return
        }
        var offset = dragState.pointerOffset || { x: 0, y: 0 }
        var slot = dragState.moved ? dragState.slot : null
        var place = magnetOffsets(slot, offset)
        dragState.el.style.transform =
            'translate3d(' + place.x + 'px,' + place.y + 'px,0)'
    }

    /**
     * 真正的目标计算与重排（一帧一次，rAF 里调）。
     * 被拖卡片的视觉位置（transform / 宽高）在 pointermove 里已同步写进元素，这里只算吸附后的
     * 目标列 / 对齐后的 y / 占位框 / 邻居让位。
     */
    function applyPointer(clientX, clientY) {
        applyPointerMove(clientX, clientY, true)
    }

    /**
     * applyPointer 的实现：notify 为 false 时不补帧（松手收尾用，避免动到已清空的 dragState）。
     */
    function applyPointerMove(clientX, clientY, notify) {
        if (!dragState) return
        // 跨入单列断点时不再重排：先撤销，保留拖动前的 12 栏布局
        if (isMobile()) {
            cancelInteraction()
            return
        }
        var dx = clientX - dragState.startX
        var dy = clientY - dragState.startY
        var offset = dragState.pointerOffset || { x: dx, y: dy }
        if (!dragState.moved) {
            if (Math.abs(dx) < DRAG_THRESHOLD && Math.abs(dy) < DRAG_THRESHOLD) return
            dragState.moved = true
        }

        var m = metrics()
        var origin = dragState.origin
        var target = dragState.target
        dragState.pointer = pointerOnGrid({ clientX: clientX, clientY: clientY })

        if (dragState.mode === 'move') {
            // 指针在网格里的列位置减去抓取时的偏移列 = 卡片左上角应落的列
            target.x = dragState.pointer.col - dragState.grabCol
            target.y = Math.max(0, dragState.pointer.y - dragState.grabRow)
        } else {
            // 拉伸的尺寸吸附：宽高分别落在该卡片的预设档位上（与 pointermove 里跟手的尺寸同一套公式）
            var resizedTarget = resizeTarget(origin, offset.x, offset.y, m)
            target.w = resizedTarget.w
            target.h = resizedTarget.h
        }

        previewDrag()
        // 磁吸把指针与占位框拉开（差 1~MAGNET_TOLERANCE）之后，指针不动就不会再有 pointermove：
        // 这里补一帧 rAF 把卡片再往占位框贴一次（最多 5 帧），停在原地时卡片最终与框重合。
        dragState.pending = { x: clientX, y: clientY }
        if (
            notify &&
            dragState.mode === 'move' &&
            dragState.slot &&
            slotLagsVisual(dragState.slot)
        ) {
            scheduleSettle()
        }
    }

    /**
     * 指针停住但卡片视觉位置还没贴到占位框（磁吸把卡片拉到框上、离指针有 1~MAGNET_TOLERANCE 的差）时，
     * 补一帧 rAF 重算目标，使卡片与占位框重合（磁吸后卡片贴在框上，不再贴着指针偏一截）。
     * 只在「有滞差」时排，最多 4 帧；不读布局，只算数字。
     */
    function scheduleSettle() {
        if (!dragState || dragState.mode !== 'move') return
        if (!dragState.slot || !dragState.pending) return
        if ((dragState.stillFrames || 0) >= 4) {
            dragState.stillFrames = 0
            return
        }
        dragState.stillFrames = (dragState.stillFrames || 0) + 1
        if (dragState.frame) return
        dragState.frame = window.requestAnimationFrame(function () {
            if (!dragState) return
            dragState.frame = 0
            settlePointer()
        })
    }

    /**
     * 指针拖动预览用的布局是不是「按顺序重排」：
     * 指针拖动（带 sortOrder）、且当前视口还是 12 栏绝对定位那一套（宽 > MOBILE_MAX_WIDTH）。
     * 移动端 / 键盘拖动（sortOrder 为空）走 layoutDragMove 那一套。
     */
    function sortedPreview() {
        return !!(dragState && dragState.mode === 'move' && dragState.sortOrder && !isMobile())
    }

    /**
     * 拖动时的「顺序单位」：一簇卡片（同列上下紧贴的整组，比如热力图+趋势）算一个单元，
     * 其余单张卡各算一个。默认布局里六簇的顺序是 [四张统计卡, 时间线, 热力图+趋势]，
     * packClusters 排出来与默认两列布局完全一致。
     */
    function dragClusters(base, gap) {
        return readingOrder(allClusters(base, gap)).map(function (cluster) {
            return {
                ids: cluster.ids.slice(),
                x: cluster.x,
                y: cluster.y,
                w: cluster.w,
                h: cluster.h
            }
        })
    }

    /** 顺序里包含某张卡的簇 */
    function clusterOfId(clusters, id) {
        var found = null
        clusters.forEach(function (cluster) {
            if (cluster.ids.indexOf(id) !== -1) found = cluster
        })
        return found
    }

    /**
     * 一簇占用的矩形（px，相对网格左上角）：x 是列、y 是像素
     */
    function clusterBox(cluster, stride, gap) {
        return {
            left: cluster.x * stride,
            right: (cluster.x + cluster.w) * stride - gap,
            top: cluster.y,
            bottom: cluster.y + cluster.h
        }
    }

    /**
     * 按顺序流式重排：簇是单位，packClusters 行优先排；排完再做一次「向上补位」
     * 把能上提的卡片提到贴住上面的卡片（消除不同宽度卡片留下的悬空空洞）。
     * 返回 { id: { x, y, w, h } }：多成员簇按成员高度上下叠回同一列。
     */
    function packOrder(clusters, gap, columns) {
        var slots = packClusters(clusters, gap, columns)
        var next = {}
        var order = []
        slots.forEach(function (slot, i) {
            var cluster = clusters[i]
            var top = slot.y
            cluster.ids.forEach(function (id) {
                // 成员高度取快照（拖动时是拖动开始时的 baseLayout；关闭卡片补位时退回当前布局）
                var base =
                    (dragState && dragState.baseLayout && dragState.baseLayout[id]) ||
                    state.layout[id]
                var h = base ? base.h : cluster.h
                next[id] = { x: slot.x, y: top, w: cluster.w, h: h }
                top += h + gap
            })
        })
        Object.keys(next).forEach(function (id) {
            order.push(id)
        })
        order.sort(function (a, b) {
            return next[a].y - next[b].y || next[a].x - next[b].x
        })
        // 向上补位：按 (y, x) 顺序，每张卡尽量贴到「重叠列里已放置卡片的底边 + gap」
        var placed = []
        order.forEach(function (id) {
            var item = next[id]
            var y = 0
            placed.forEach(function (other) {
                if (item.x < other.x + other.w && other.x < item.x + item.w) {
                    y = Math.max(y, other.y + other.h + gap)
                }
            })
            item.y = y
            placed.push(item)
        })
        return next
    }

    /**
     * 关闭 / 隐藏卡片后的自动补位：按可见卡片当前的阅读顺序（先上后下、同行左到右，
     * 同列上下紧贴的卡片仍成簇）复用 packOrder 做 12 栏流式重排 + 向上补位，
     * 填掉被关闭卡片留下的横向 / 纵向空洞。隐藏卡片坐标保持 0,0，不参与重排。
     */
    function reflowVisibleCards(gap) {
        var clusters = readingOrder(allClusters(state.layout, gap))
        if (!clusters.length) return
        assignLayout(packOrder(clusters, gap, metrics().columns))
    }

    /**
     * 指针拖动：把被拖簇插到顺序的第 index 位，其余卡片按 12 栏流式重排（含向上补位），
     * 写进 displayLayout（含被拖簇的最终槽位，占位框与松手落点都从它来）。
     * 被拖卡自己跟手由 transform 摆，--dg-* 不动（见 previewSortedDrag）。
     * 返回被拖卡的槽位 { x, y, w, h }。
     */
    function applySortedDrag(index, gap) {
        var m = metrics()
        var clusters = dragState.sortOrder
        var dragged = dragState.dragCluster
        var rest = clusters.filter(function (cluster) {
            return cluster !== dragged
        })
        var insertAt = clamp(index, 0, rest.length)
        var order = rest.slice()
        order.splice(insertAt, 0, dragged)
        dragState.displayLayout = packOrder(order, gap, m.columns)
        return dragState.displayLayout[dragState.id]
    }

    /** 被拖卡当前在流式布局里的槽位（占位框用；没算过就退回它原来的位置） */
    function dragSlotBox() {
        var m = metrics()
        var next = dragState.displayLayout || dragState.baseLayout
        var item = (next && next[dragState.id]) || state.layout[dragState.id]
        return { x: item.x, y: item.y, left: item.x * m.stride, top: item.y, w: item.w, h: item.h }
    }

    /**
     * 指针拖动（有序重排）的预览：
     * - 指针落点 → insertIndexFromPointer 算插入索引（指针所在的槽位主人说了算，中心线分前后）；
     * - 只有插入索引真的变了才重排（packClusters + 向上补位），不是每像素重算；
     * - 把 displayLayout 与卡片当前 --dg-* 逐张比对，只给「槽位变了」的卡片写 --dg-*；
     *   卡片带 CSS transition（240ms）所以是滑到新槽位而不是瞬跳，被挤开的卡自动回填空位；
     * - 被拖卡自己（--dg-* 不动）跟手由 transform 摆，占位框平滑跟到它的槽位。
     */
    function previewSortedDrag(m, gap) {
        if (!dragState) return
        var pointer = dragState.pointer || { col: 0, y: 0 }
        var clusters = dragState.sortOrder || []
        var dragged = dragState.dragCluster
        var rest = clusters.filter(function (cluster) {
            return cluster !== dragged
        })
        // 指针落点 → 离指针最近的槽位（按「其余卡片当前顺序」流式排一遍）→ 插到它前面还是后面
        var index = insertIndexFromPointer(
            rest,
            dragged,
            pointer.col,
            pointer.y,
            gap,
            m.columns
        )
        if (index !== dragState.gridIndex || !dragState.displayLayout) {
            // 只有插入索引真的变了才重排：不在每个像素上重算 / 重写样式
            dragState.gridIndex = index
            dragState.insertIndex = index
            applySortedDrag(index, gap)
        }
        // 其它卡片滑到新槽位；被拖卡不动（自己跟手），它若挪了位由下面的更新把 state 对齐到 display
        var layoutSource = dragState.displayLayout || {}
        getItems().forEach(function (el) {
            var id = cardId(el)
            var next = layoutSource[id]
            if (!next) return
            if (id === dragState.id && dragState.mode === 'move') return
            if (!geometryChanged(el, next)) return
            writeGeometry(el, next)
        })
        var slotBox = dragSlotBox()
        movePlaceholder(slotBox, m)
        rememberPlaceholderBox(slotBox)
        if (dragState.mode === 'move') magnetToTarget()
        var target = getGrid()
        if (target && !isMobile()) {
            // 网格高度按重排后的布局（displayLayout）算：卡片被挤到更下面时画布跟着长
            target.style.setProperty('--dg-height', layoutBottom(layoutSource) + 'px')
        }
    }

    /** 一份布局（{id:{x,y,w,h}}，含被拖卡的槽位）里可见卡片的最低点 */
    function layoutBottom(layout) {
        var bottom = 0
        Object.keys(layout || {}).forEach(function (id) {
            if (state.hidden.indexOf(id) !== -1) return
            var item = layout[id]
            if (item) bottom = Math.max(bottom, item.y + item.h)
        })
        return bottom
    }

    function previewDrag() {
        if (!dragState) return
        if (sortedPreview()) {
            // 指针拖动：按顺序流式重排（交换 / 自动补位）
            var mm = metrics()
            previewSortedDrag(mm, mm.gap)
            return
        }
        var m = metrics()
        var gap = m.gap
        if (dragState.mode === 'move') {
            // 键盘换位：layoutDragMove 自己从 baseLayout 重算整个布局
            layoutDragMove(dragState.target, gap)
        } else {
            var item = state.layout[dragState.id]
            item.w = dragState.target.w
            item.h = dragState.target.h
            movePlaceholder(
                { x: item.x, y: item.y, w: item.w, h: item.h },
                m
            )
        }

        getItems().forEach(function (el) {
            var id = cardId(el)
            var next = state.layout[id]
            if (!next) return
            if (id === dragState.id && dragState.mode === 'move') return
            if (!geometryChanged(el, next)) return
            writeGeometry(el, next)
        })
        if (dragState.mode === 'resize') {
            // 拉伸：占位框预览吸附后的列宽 / 网格高度（CSS 宽高过渡已关闭）
            var resized = state.layout[dragState.id]
            movePlaceholder(
                { x: resized.x, y: resized.y, w: resized.w, h: resized.h },
                m
            )
        }
        if (dragState.mode === 'move') {
            var itemNow = state.layout[dragState.id]
            var list = [dragState.id]
            var topY = itemNow.y
            var boxH = itemNow.h
            // 落回原列时占位框覆盖整簇（上下紧贴的同列卡），换列就只框被拖的单张
            if (
                dragState.cluster &&
                dragState.cluster.ids.length > 1 &&
                itemNow.x === dragState.cluster.x
            ) {
                list = dragState.cluster.ids
                topY = Infinity
                boxH = 0
                list.forEach(function (memberId) {
                    var mm2 = state.layout[memberId]
                    if (!mm2) return
                    if (mm2.y < topY) topY = mm2.y
                    boxH += mm2.h
                })
                boxH += gap * (list.length - 1)
            }
            var box = { x: itemNow.x, y: topY, w: itemNow.w, h: boxH }
            movePlaceholder(box, m)
            rememberPlaceholderBox({
                x: itemNow.x,
                y: topY,
                left: itemNow.x * m.stride,
                top: topY,
                w: itemNow.w,
                h: boxH
            })
        } else {
            var sized = state.layout[dragState.id]
            rememberPlaceholderBox({
                x: sized.x,
                y: sized.y,
                left: sized.x * m.stride,
                top: sized.y,
                w: sized.w,
                h: sized.h
            })
        }
        // 占位框可能刚变，视觉上的磁性贴合跟着新位置走（只算数字）
        if (dragState.mode === 'move') magnetToTarget()
        var target = getGrid()
        if (target && !isMobile()) {
            target.style.setProperty('--dg-height', maxBottom() + 'px')
        }
    }

    /**
     * 磁吸把指针与占位框拉开后：卡片视觉位置（指针 + 磁性贴合）是否还没贴到占位框。
     * 有滞差就说明该补算一帧（不读布局，只算数字）。
     */
    function slotLagsVisual(slot) {
        if (!slot || !dragState || !dragState.moved) return false
        // 有序重排（指针拖动）：卡片一直贴指针、不磁吸到槽位，没有「滞差要补」这回事
        if (sortedPreview()) return false
        var offset = dragState.pointerOffset || { x: 0, y: 0 }
        var place = magnetOffsets(slot, offset)
        return (
            Math.abs(slot.left - dragState.originLeft - place.x) > 0.5 ||
            Math.abs(slot.top - dragState.originTop - place.y) > 0.5
        )
    }

    /** 磁吸后的视觉偏移：指针偏移 + 靠近占位框那半边（x / y 各自独立）。magnetToTarget 与 slotLagsVisual 共用。 */
    function magnetOffsets(slot, offset) {
        var x = offset.x
        var y = offset.y
        if (!slot) return { x: x, y: y }
        var slackX = slot.left - (dragState.originLeft + x)
        var slackY = slot.top - (dragState.originTop + y)
        if (Math.abs(slackX) <= MAGNET_TOLERANCE) x += slackX
        if (Math.abs(slackY) <= MAGNET_TOLERANCE) y += slackY
        return { x: x, y: y }
    }

    /** 只在几何量真的变了才写 CSS 变量：避免每帧无意义地触发样式重算 */
    function geometryChanged(el, item) {
        return (
            parseFloat(el.style.getPropertyValue('--dg-x')) !== item.x ||
            parseFloat(el.style.getPropertyValue('--dg-y')) !== item.y ||
            parseFloat(el.style.getPropertyValue('--dg-w')) !== item.w ||
            parseFloat(el.style.getPropertyValue('--dg-h')) !== item.h
        )
    }

    /**
     * 事件是否属于发起本次操作的那个指针。
     * pointerId 缺省 / 为 0 的视为合成事件（没有真实指针）：按匹配处理。
     */
    function samePointer(event) {
        if (!dragState || dragState.pointerId == null) return true
        if (!event || event.pointerId == null || event.pointerId === 0) return true
        return event.pointerId === dragState.pointerId
    }

    function releasePointerListeners(el) {
        var target = el || (dragState && dragState.el)
        window.removeEventListener('pointermove', onPointerMove, true)
        window.removeEventListener('pointerup', onPointerUpEvent, true)
        window.removeEventListener('pointercancel', onPointerCancel, true)
        window.removeEventListener('lostpointercapture', onLostPointerCapture, true)
        if (target) {
            target.removeEventListener('pointermove', onPointerMove)
            target.removeEventListener('pointerup', onPointerUpEvent)
            target.removeEventListener('pointercancel', onPointerCancel)
            target.removeEventListener('lostpointercapture', onLostPointerCapture)
            target.removeEventListener('gotpointercapture', onPointerCapture)
        }
    }

    /** 摘掉拖动 / 拉伸留下的全部视觉痕迹（不动 state，不落盘） */
    function clearInteractionDom(el) {
        getItems().forEach(function (item) {
            item.classList.remove('is-dropped')
        })
        if (el) {
            el.classList.remove('is-dragging', 'is-resizing')
            el.style.transition = ''
            el.style.transform = ''
            el.style.width = ''
            el.style.height = ''
        }
        getGrid().classList.remove('is-interacting')
        removePlaceholder()
    }

    function restoreFocus(target) {
        if (!target || typeof target.focus !== 'function') return
        if (target.isConnected === false) return
        try {
            target.focus({ preventScroll: true })
        } catch (err) {
            target.focus()
        }
    }

    /**
     * 撤销当前这次拖动 / 拉伸：停止 rAF、摘掉类与占位框、把 state 与 DOM 还原成拖动前的
     * 快照并 apply()，不写 localStorage（存储里仍是上一次已提交的结果），最后归还焦点。
     * 正常松手不会走到这里（只有 pointercancel / 意外 lostpointercapture / Esc / 跨入单列断点）。
     */
    function cancelInteraction(restoreFocusEnabled) {
        if (!dragState) return
        var current = dragState
        dragState = null
        if (current.frame) {
            window.cancelAnimationFrame(current.frame)
            current.frame = 0
        }
        current.pending = null
        releasePointerListeners(current.el)
        releasePointer(current.el, current.pointerId)
        clearInteractionDom(current.el)
        assignLayout(current.snapshot || current.baseLayout)
        apply()
        if (restoreFocusEnabled !== false) restoreFocus(current.focusEl)
    }

    /**
     * 拖动被系统取消（触屏被滚动 / 手势接管、页面切走、元素被移除等）：撤销本次操作。
     * pointercancel 不是「松手」，不能走 onPointerUp 的提交路径。
     */
    function onPointerCancel(event) {
        if (!dragState) return
        if (!samePointer(event)) return
        cancelInteraction()
    }

    /**
     * 意外失去指针捕获（窗口失焦、捕获目标被移出文档、浏览器介入）：按取消处理。
     * 正常松手时 onPointerUp 已先把 dragState 置空并摘掉监听，这里直接返回，不会二次撤销；
     * 捕获从未建立（合成事件）时浏览器也不会派发它。
     */
    function onLostPointerCapture(event) {
        if (!dragState) return
        if (!samePointer(event)) return
        cancelInteraction()
    }

    /**
     * pointerup 事件入口：先做「是不是这根指针、是否还能提交」的判定，
     * 通过后才交给 onPointerUp() 走正常松手提交。
     */
    function onPointerUpEvent(event) {
        if (!dragState) return
        // 只认发起本次操作的那个指针的松手：其它指针的 up 既不能提交也不能清状态
        if (!samePointer(event)) return
        // 停在单列断点时不把 12 栏坐标提交进单列布局：按取消处理
        if (isMobile()) {
            cancelInteraction()
            return
        }
        onPointerUp()
    }

    function onPointerUp() {
        if (!dragState) return
        releasePointerListeners(dragState.el)

        var pending = dragState.pending
        if (dragState.frame) {
            window.cancelAnimationFrame(dragState.frame)
            dragState.frame = 0
        }
        dragState.pending = null
        // 松手前还有没算的最后一帧位置：先落到目标再结算，避免丢最后一格
        if (pending && dragState.moved) applyPointer(pending.x, pending.y)

        // 还没开始拖（未过阈值）就松手：什么都不动，但挂上的类 / 占位框要摘掉
        // （不能先清 dragState 再 return，那样 grid 上的 is-interacting / 占位框 / is-dragging 会留在页面上）
        var current = dragState
        dragState = null
        if (!current.moved) {
            releasePointer(current.el, current.pointerId)
            current.el.classList.remove('is-dragging', 'is-resizing')
            getGrid().classList.remove('is-interacting')
            removePlaceholder()
            assignLayout(current.baseLayout)
            apply()
            return
        }

        releasePointer(current.el, current.pointerId)
        getItems().forEach(function (el) {
            el.classList.remove('is-dropped')
        })
        current.el.style.width = ''
        current.el.style.height = ''
        getGrid().classList.remove('is-interacting')

        var gapUp = metrics().gap
        if (current.mode === 'resize') {
            pushDown(current.id, metrics().gap)
            current.el.classList.remove('is-resizing')
            current.el.style.transform = ''
            removePlaceholder()
            persist()
            getItems().forEach(function (el) {
                if (el.classList.contains('d-none')) return
                el.classList.add('is-dropped')
            })
            window.requestAnimationFrame(function () {
                window.requestAnimationFrame(function () {
                    getItems().forEach(function (el) {
                        el.classList.remove('is-dropped')
                    })
                })
            })
            return
        }

        if (current.mode === 'move' && current.displayLayout) {
            // 有序重排：拖动中邻居已滑到 displayLayout 的槽位，写进 state 后
            // 被拖卡从指针处 FLIP 滑落到槽位，再落盘
            assignLayout(current.displayLayout)
            settleCluster(current.id, gapUp)
            dropWithFlip(current)
            return
        }

        // 键盘拖动（无 displayLayout）或旧路径：沿用「同帧写入 + 短过渡收尾」
        settleCluster(current.id, gapUp)
        current.el.classList.remove('is-dragging')
        current.el.style.transform = ''
        removePlaceholder()
        persist()
        getItems().forEach(function (el) {
            if (el.classList.contains('d-none')) return
            el.classList.add('is-dropped')
        })
        window.requestAnimationFrame(function () {
            window.requestAnimationFrame(function () {
                getItems().forEach(function (el) {
                    el.classList.remove('is-dropped')
                })
            })
        })
    }

    /**
     * 有序重排松手：被拖卡从指针处滑落到它的槽位（FLIP：先把 transform 改成「相对最终槽位
     * 的位移」并关闭过渡，强制回流后过渡回 0）。邻居已经在拖动中滑到槽位（state 已写），
     * 这里只落盘。reduced-motion 下直接落位。
     */
    function dropWithFlip(current) {
        var el = current.el
        var m = metrics()
        var item = state.layout[current.id]
        // 先把被拖卡摆到最终槽位（去掉跟手的 transform，--dg-* 写进槽位）
        el.classList.remove('is-dragging')
        el.style.transition = 'none'
        el.style.transform = ''
        apply()
        removePlaceholder()
        var reduce =
            typeof window.prefersReducedMotion === 'function' && window.prefersReducedMotion()
        if (!reduce && item) {
            // 起点 = 松手瞬间卡片的视觉位置（跟手 transform，未吸附）：originLeft/Top + 指针偏移
            var offset = current.pointerOffset || { x: 0, y: 0 }
            var fromX =
                current.originLeft + offset.x - (current.gridRect.left + item.x * m.stride)
            var fromY = current.originTop + offset.y - (current.gridRect.top + item.y)
            if (Math.abs(fromX) > 0.5 || Math.abs(fromY) > 0.5) {
                el.style.transform = 'translate3d(' + fromX + 'px,' + fromY + 'px,0)'
                // 强制回流一次，让起点的 transform 先生效，再过渡回 0
                void el.offsetWidth
                el.style.transition =
                    'transform ' + DROP_DURATION + 'ms var(--app-ease-smooth, ease)'
                el.style.transform = 'translate3d(0,0,0)'
                window.setTimeout(function () {
                    el.style.transition = ''
                    el.style.transform = ''
                }, DROP_DURATION + 60)
            } else {
                el.style.transition = ''
                el.style.transform = ''
            }
        } else {
            el.style.transition = ''
            el.style.transform = ''
        }
        persist()
    }

    function onPointerDown(event) {
        if (!editing || event.button !== 0 || isMobile()) return
        var el = event.target.closest('.dashboard-grid__item')
        if (!el || el.classList.contains('dashboard-grid__placeholder')) return

        // 右上角关闭按钮：交给 click 处理，不进入拖动 / 拉伸
        if (event.target.closest('[data-card-close]')) return

        if (event.target.closest('[data-card-resize]')) {
            if (!hasResizeOptions(el)) return
            startInteraction(event, el, 'resize')
            return
        }

        var grip = event.target.closest('[data-card-drag]')
        var header = event.target.closest('.card-header')
        // 统计卡（stats_card 宏）没有 .card-header：编辑态整张统计卡都能抓（按钮/链接除外）
        var statBody =
            editing && !el.querySelector('.card-header') &&
            event.target.closest('.dashboard-grid__item > .dashboard-card__body')
        if (!grip && !header && !statBody) return
        if (event.target.closest('a, button, input, select, textarea') && !grip) return
        startInteraction(event, el, 'move')
    }

    /** 编辑态点击卡片右上角 ×：隐藏该卡片（与「管理卡片」里关闭开关等价） */
    function closeCardFromButton(id) {
        var el = cardElementById(id)
        if (!el) return
        var title = cardTitle(el)
        if (dragState && dragState.id === id) cancelInteraction(false)
        if (keyboardMove && keyboardMove.id === id) cancelKeyboardMove()
        setVisible(id, false)
        announce('已关闭 ' + title + '，可在「管理卡片」重新打开')
        var focusTarget = manageButton() || customizeButton()
        if (focusTarget) restoreFocus(focusTarget)
    }

    function onCardCloseClick(event) {
        var target = event.target
        if (!(target instanceof Element)) return
        var btn = target.closest('[data-card-close]')
        if (!btn || !editing) return
        var card = btn.closest('.dashboard-grid__item')
        if (!card || card.classList.contains('dashboard-grid__placeholder')) return
        var id = cardId(card)
        if (!id || !state.layout[id] || state.hidden.indexOf(id) !== -1) return
        event.preventDefault()
        event.stopPropagation()
        closeCardFromButton(id)
    }

    // ========== 编辑态键盘操作 ==========
    //
    // 指针拖拽走 startInteraction / onPointerMove / previewDrag / onPointerUp 那一套；
    // 键盘走下面几个函数。落布局时同样复用 layoutDragMove / pushDown / persist / apply
    // 这批函数，换位语义（按阅读顺序插到第几个槽位）与指针一致，避免两套重排逻辑分叉。

    function cardElementById(id) {
        var items = getItems()
        for (var i = 0; i < items.length; i += 1) {
            if (cardId(items[i]) === id) return items[i]
        }
        return null
    }

    /**
     * 播报区与编辑态键盘快捷键提示（#dashboardCardHotkeys）都懒建在 #dashboardCardLiveRegion
     * 里：提示文字是普通 span，不进 live 内容变动，免得到每次播报都重念一遍；
     * 也不用 aria-describedby 关联（会在多条描述之间被覆盖）。
     */
    function announce(text) {
        var region = document.getElementById('dashboardCardLiveRegion')
        if (!region) {
            region = document.createElement('div')
            region.id = 'dashboardCardLiveRegion'
            region.className = 'visually-hidden'
            region.setAttribute('role', 'status')
            region.setAttribute('aria-live', 'polite')
            region.appendChild(buildCardHotkeys())
            document.body.appendChild(region)
        }
        var message = region.querySelector('.dashboard-card-live__message')
        if (!message) {
            message = document.createElement('span')
            message.className = 'dashboard-card-live__message'
            region.appendChild(message)
        }
        // 同一句话连播两次时先清空再写入，否则读屏认为内容没变会跳过；
        // 只动 message，提示文字留在原位不被当成新内容重念
        message.textContent = ''
        window.setTimeout(function () {
            message.textContent = text
        }, 0)
    }

    /** 编辑态键盘快捷键提示文字（纯文本，不单独播报；随播报区一起懒建） */
    function buildCardHotkeys() {
        var box = document.createElement('span')
        box.id = 'dashboardCardHotkeys'
        box.textContent =
            '编辑态键盘操作：Tab 聚焦卡片标题或右下角把手；方向键换位 / 切换宽（列）高（行）档位，' +
            'Home / End 到首尾，Enter 或空格进入拖动模式（再按一次放下），Esc 取消。'
        return box
    }

    /** 按阅读顺序（行 → 列）列出卡片 id；只读，空位不影响 */
    function readingCardIds(gap) {
        var columns = metrics().columns
        var clusters = readingOrder(allClusters(state.layout, gap))
        var slots = measurePack(clusters, gap, columns)
        var order = []
        slots.forEach(function (slot) {
            slot.cluster.ids.forEach(function (id) {
                order.push(id)
            })
        })
        return order
    }

    function readingOrder(clusters) {
        return clusters.slice().sort(function (a, b) {
            return a.y - b.y || a.x - b.x
        })
    }

    /** 播报用：卡片落在第几行、第几列（按当前布局里 y / x 的相对位置算） */
    function describeCard(id) {
        var item = state.layout[id]
        if (!item) return ''
        var row = 1
        var col = 1
        Object.keys(state.layout).forEach(function (otherId) {
            if (otherId === id || state.hidden.indexOf(otherId) !== -1) return
            var other = state.layout[otherId]
            if (other.y + other.h <= item.y) row += 1
            if (other.y < item.y + item.h && item.y < other.y + other.h && other.x < item.x) {
                col += 1
            }
        })
        return '第 ' + row + ' 行第 ' + col + ' 列'
    }

    var keyboardMove = null

    /**
     * 方向键 / Home / End：用 12 栏网格的「槽位表」（见 keyboardSlots）找目标落点。
     * 左右 = 移到相邻槽位（同行下一张卡的位置）；上下 = 移到相邻行同列（按槽位表的 y 行）；
     * Home / End = 首个 / 末个槽位。落位后由 layoutDragMove 让位。
     */
    function keyboardOrderMove(delta, edge) {
        if (!keyboardMove) return false
        var id = keyboardMove.id
        var gap = metrics().gap
        var base = visibleLayout()
        var item = base[id]
        if (!item) return false
        var slots = keyboardSlots(base, gap)
        var index = -1
        slots.forEach(function (slot, i) {
            if (slot.id === id) index = i
        })
        if (index === -1) return false
        var target = null
        if (edge === 'first') target = slots[0]
        else if (edge === 'last') target = slots[slots.length - 1]
        else if (delta !== 0) target = slots[clamp(index + delta, 0, slots.length - 1)]
        if (!target) return false
        if (target.id === id) return false
        // 目标槽位：左右键保持当前 y，只改 x；上下键保持当前 x，只改 y
        var to = { x: item.x, y: item.y }
        if (edge === 'first' || edge === 'last') {
            to.x = target.x
            to.y = target.y
        } else if (Math.abs(target.y - item.y) < 0.5) {
            // 同一行的相邻槽位：左右换列
            to.x = target.x
        } else if (Math.abs(target.x - item.x) < 0.5) {
            // 同列的相邻槽位：上下换行
            to.y = target.y
        } else {
            to.x = target.x
            to.y = item.y
        }
        // 键盘的目标槽位是已对齐的整数 x / y：喂给 layoutDragMove 的 y 是「已对齐」的，
        // 不能被吸附线 / HEIGHT_STEP 的四舍五入再带走（比如 152 这种非 8 倍数的行距）
        dragState = {
            id: id,
            el: cardElementById(id),
            mode: 'move',
            target: { x: to.x, y: to.y, w: item.w, h: item.h },
            baseLayout: base,
            cluster: { ids: [id], x: item.x, w: item.w, y: item.y, h: item.h },
            pointer: { col: to.x + item.w / 2, y: to.y + item.h / 2 },
            snapY: false,
            moved: true,
            slot: null
        }
        assignLayout(base)
        layoutDragMove(dragState.target, gap)
        dragState = null
        apply()
        // 占位框跟着卡片的新槽位走（否则键盘移动中框还停在抓取时那一格）
        var movedItem = state.layout[id]
        if (movedItem) matchItemPlaceholder(movedItem)
        return true
    }

    /**
     * 键盘用的槽位表：按当前布局每一行的卡片（按 y 分组成行），
     * 行内从左到右按 packClusters 的 12 栏槽位编号：每行从 x=0 起依卡片宽度顺序排，
     * 槽位的 y 取该行的实际 y。返回按 (行, 列) 线性排列的槽位列表。
     */
    function keyboardSlots(base, gap) {
        var columns = metrics().columns
        var packs = measurePack(readingOrder(allClusters(base, gap)), gap, columns)
        var slots = []
        packs.forEach(function (pack) {
            pack.cluster.ids.forEach(function (id) {
                var m = base[id]
                if (!m) return
                slots.push({ id: id, x: pack.x, y: m.y, w: pack.w, h: m.h })
            })
        })
        return slots
    }

    function startKeyboardMove(id) {
        var item = state.layout[id]
        var el = cardElementById(id)
        if (!item || isMobile()) return
        // 指针拖拽进行中先按「松手」收尾：有位移就落盘，避免两套状态同时存在
        if (dragState) onPointerUp()
        keyboardMove = {
            id: id,
            snapshot: cloneLayout(state.layout),
            // 取消后把焦点还给抓柄（键盘操作不依赖指针，焦点不能丢）
            focusEl: document.activeElement
        }
        if (el) el.classList.add('is-dragging')
        getGrid().classList.add('is-interacting')
        matchItemPlaceholder(item)
        announce('已抓取 ' + cardTitle(el) + '，方向键移动，Enter 放下，Esc 取消')
    }

    /** 键盘抓取时的占位框：贴到卡片当前的实际位置（与拖动时的框同一套几何） */
    function matchItemPlaceholder(item) {
        var m = metrics()
        movePlaceholder({ x: item.x, y: item.y, w: item.w, h: item.h }, m)
    }

    function commitKeyboardMove() {
        if (!keyboardMove) return
        var id = keyboardMove.id
        var gap = metrics().gap
        keyboardMove = null
        var el = cardElementById(id)
        if (el) el.classList.remove('is-dragging')
        getGrid().classList.remove('is-interacting')
        removePlaceholder()
        // 键盘拖动中同样从 base 重算邻居；放下前再收拢一下同簇成员，跟指针落盘的规矩一致
        settleCluster(id, gap)
        persist()
        announce('已放下 ' + cardTitle(el) + '（' + describeCard(id) + '）')
    }

    function cancelKeyboardMove() {
        if (!keyboardMove) return
        var id = keyboardMove.id
        var snapshot = keyboardMove.snapshot
        var focusEl = keyboardMove.focusEl
        keyboardMove = null
        assignLayout(snapshot)
        var el = cardElementById(id)
        if (el) el.classList.remove('is-dragging')
        getGrid().classList.remove('is-interacting')
        removePlaceholder()
        apply()
        restoreFocus(focusEl)
        announce('已取消移动，' + cardTitle(el) + '回到原位')
    }

    function keyboardResizeCard(id, axis, direction) {
        var item = state.layout[id]
        var el = cardElementById(id)
        if (!item || !el) return false
        var isWidth = axis === 'width'
        var presets = isWidth ? widthPresetsOf(el) : heightPresetsOf(el)
        var current = isWidth ? item.w : item.h
        var maxValue = isWidth
            ? Math.max(1, metrics().columns - item.x)
            : null
        var next = stepPreset(presets, current, direction, maxValue)
        if (next == null || next === current) return false
        if (isWidth) item.w = next
        else item.h = next
        pushDown(id, metrics().gap)
        return true
    }

    function onGripKeydown(event, card, id) {
        var key = event.key
        if (key === 'Enter' || key === ' ') {
            event.preventDefault()
            if (keyboardMove && keyboardMove.id === id) commitKeyboardMove()
            else if (!keyboardMove) startKeyboardMove(id)
            return
        }
        if (key === 'Escape') {
            if (keyboardMove && keyboardMove.id === id) {
                // 先拦下事件再取消：init() 里同一个 document 上的 Esc 监听靠
                // keyboardMove 仍在来跳过，不随这一次 Esc 退出编辑态
                event.preventDefault()
                event.stopPropagation()
                cancelKeyboardMove()
            }
            return
        }
        if (!keyboardMove || keyboardMove.id !== id) return
        var moved = false
        if (key === 'ArrowLeft' || key === 'ArrowUp') {
            event.preventDefault()
            moved = keyboardOrderMove(-1)
        } else if (key === 'ArrowRight' || key === 'ArrowDown') {
            event.preventDefault()
            moved = keyboardOrderMove(1)
        } else if (key === 'Home') {
            event.preventDefault()
            moved = keyboardOrderMove(0, 'first')
        } else if (key === 'End') {
            event.preventDefault()
            moved = keyboardOrderMove(0, 'last')
        }
        if (moved) announce(cardTitle(card) + ' 移到 ' + describeCard(id))
    }

    function onResizeKeydown(event, card, id) {
        var key = event.key
        // 右下角把手：方向键在预设档位间切换（上/下 = 高度档位，左/右 = 宽度档位）
        var axis = null
        var direction = 0
        if (key === 'ArrowUp') {
            axis = 'height'
            direction = 1
        } else if (key === 'ArrowDown') {
            axis = 'height'
            direction = -1
        } else if (key === 'ArrowRight') {
            axis = 'width'
            direction = 1
        } else if (key === 'ArrowLeft') {
            axis = 'width'
            direction = -1
        } else {
            return
        }
        event.preventDefault()
        if (!keyboardResizeCard(id, axis, direction)) return
        persist()
        var sized = state.layout[id]
        announce(
            cardTitle(card) +
                ' 尺寸调整为 宽 ' +
                sized.w +
                ' 列、高 ' +
                rowsOfHeight(sized.h) +
                ' 行'
        )
    }

    function onCardKeydown(event) {
        if (!editing) return
        var target = event.target
        if (!(target instanceof Element)) return
        var card = target.closest('.dashboard-grid__item')
        if (!card || card.classList.contains('dashboard-grid__placeholder')) return
        var id = cardId(card)
        if (!id || !state.layout[id]) return
        // 卡片内容里的链接 / 输入框保持原生键盘行为
        if (target.closest('a, input, select, textarea')) return
        if (target.closest('[data-card-drag]')) {
            onGripKeydown(event, card, id)
            return
        }
        if (target.closest('[data-card-resize]')) {
            onResizeKeydown(event, card, id)
        }
    }

    function syncKeyboardHandles() {
        getItems().forEach(function (el) {
            var grip = el.querySelector('[data-card-drag]')
            var close = el.querySelector('[data-card-close]')
            var resize = el.querySelector('[data-card-resize]')
            if (grip) {
                if (editing) {
                    grip.setAttribute('tabindex', '0')
                    grip.setAttribute('aria-label', cardTitle(el) + '：拖动调整位置')
                } else {
                    grip.removeAttribute('tabindex')
                }
            }
            if (close) {
                if (editing) {
                    close.setAttribute('tabindex', '0')
                    close.setAttribute('aria-label', cardTitle(el) + '：关闭卡片')
                } else {
                    close.setAttribute('tabindex', '-1')
                }
            }
            if (resize) {
                // 只有一档宽高的卡片（插件自带固定尺寸）没有可切换的预设，编辑态也不显示把手
                resize.hidden = !hasResizeOptions(el)
                if (editing) {
                    resize.setAttribute('tabindex', '0')
                    resize.setAttribute('aria-label', cardTitle(el) + '：切换预设尺寸')
                } else {
                    resize.removeAttribute('tabindex')
                }
            }
        })
    }

    // ========== 自定义弹窗 ==========

    function ensureModal() {
        if (modalEl && modalEl.isConnected) return modalEl

        modalEl = document.createElement('div')
        modalEl.className = 'modal fade dashboard-customize-modal'
        modalEl.id = 'dashboardCustomizeModal'
        modalEl.tabIndex = -1
        modalEl.setAttribute('aria-labelledby', 'dashboardCustomizeModalLabel')
        modalEl.setAttribute('aria-hidden', 'true')
        modalEl.innerHTML =
            '<div class="modal-dialog modal-dialog-centered modal-dialog-scrollable">' +
            '<div class="modal-content dashboard-customize__content">' +
            '<div class="modal-header dashboard-customize__header">' +
            '<div class="dashboard-customize__head">' +
            '<h5 class="modal-title dashboard-customize__title" id="dashboardCustomizeModalLabel">自定义仪表盘</h5>' +
            '<div class="dashboard-customize__hint">勾选要显示的卡片。位置和大小在首页点「自定义」后调整：拖动标题栏换位置，拖右下角在预设尺寸间切换（宽按列、高按行），点卡片右上角 × 可关闭卡片。偏好只保存在当前浏览器。</div>' +
            '</div>' +
            '<button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="关闭"></button>' +
            '</div>' +
            '<div class="modal-body dashboard-customize__body">' +
            '<ul class="dashboard-customize__list" id="dashboardCustomizeList"></ul>' +
            '</div>' +
            '<div class="modal-footer dashboard-customize__footer">' +
            '<button type="button" class="btn btn-outline-secondary btn-sm dashboard-customize__reset" id="dashboardCustomizeReset">恢复默认布局</button>' +
            '<button type="button" class="btn btn-primary btn-sm dashboard-customize__done" data-bs-dismiss="modal">完成</button>' +
            '</div>' +
            '</div></div>'
        document.body.appendChild(modalEl)

        modalEl.addEventListener('change', onModalChange)
        modalEl.addEventListener('click', onModalClick)
        return modalEl
    }

    var GROUP_LABELS = {
        stats: '统计',
        llm: 'LLM 用量',
        activity: '活动'
    }

    // LLM 未配置时，LLM 卡片仍然列出，但开关先禁掉并给出提示
    function isLocked(el) {
        var group = el.getAttribute('data-card-group') || 'stats'
        var target = getGrid()
        if (group !== 'llm') return false
        return !target || target.getAttribute('data-llm-available') === '0'
    }

    function buildRow(el) {
        var id = cardId(el)
        var title = el.getAttribute('data-card-title') || id
        var description = el.getAttribute('data-card-description') || ''
        var group = el.getAttribute('data-card-group') || 'stats'
        var visible = state.hidden.indexOf(id) === -1
        var locked = isLocked(el)

        return {
            group: GROUP_LABELS[group] || group,
            html:
                '<li class="dashboard-customize__row' +
                (visible ? '' : ' dashboard-customize__row--off') +
                (locked ? ' dashboard-customize__row--locked' : '') +
                '" data-card-id="' +
                escapeHtml(id) +
                '">' +
                '<div class="dashboard-customize__info">' +
                '<div class="dashboard-customize__name">' +
                escapeHtml(title) +
                '</div>' +
                (locked
                    ? '<div class="dashboard-customize__desc">未配置 LLM，先在配置页填写 API Key 后可用。</div>'
                    : description
                      ? '<div class="dashboard-customize__desc">' +
                        escapeHtml(description) +
                        '</div>'
                      : '') +
                '</div>' +
                '<div class="dashboard-customize__actions">' +
                '<div class="form-check form-switch dashboard-customize__switch mb-0">' +
                '<input class="form-check-input" type="checkbox" role="switch" data-role="visible"' +
                (visible ? ' checked' : '') +
                (locked ? ' disabled' : '') +
                ' aria-label="显示' +
                escapeHtml(title) +
                '">' +
                '</div>' +
                '</div></li>'
        }
    }

    function renderList() {
        if (!modalEl) return
        var list = modalEl.querySelector('#dashboardCustomizeList')
        if (!list) return

        var html = ''
        var lastGroup = ''
        getItems().forEach(function (el) {
            var row = buildRow(el)
            if (row.group !== lastGroup) {
                lastGroup = row.group
                html +=
                    '<li class="dashboard-customize__group">' +
                    escapeHtml(row.group) +
                    '</li>'
            }
            html += row.html
        })
        list.innerHTML = html
    }

    function setVisible(id, visible) {
        var hidden = state.hidden.filter(function (item) {
            return item !== id
        })
        if (!visible) {
            hidden.push(id)
        } else if (!state.layout[id]) {
            state.layout[id] = { x: 0, y: maxBottom(), w: 3, h: FALLBACK_HEIGHT }
        }
        state.hidden = hidden

        if (visible) {
            var gap = metrics().gap
            var el = getItems().filter(function (item) {
                return cardId(item) === id
            })[0]
            var item = state.layout[id]
            if (item) {
                if (el) {
                    if (!item.w) item.w = numberAttr(el, 'data-card-width', 3)
                    if (!item.h) {
                        item.h = numberAttr(el, 'data-card-height', FALLBACK_HEIGHT)
                    }
                }
                var slot = firstFit(item.w, item.h, gap, id)
                item.x = slot.x
                item.y = slot.y
            }
            pushDown(id, gap)
            compact(gap)
        } else {
            if (state.layout[id]) {
                state.layout[id].x = 0
                state.layout[id].y = 0
            }
            // 关闭卡片（编辑态右上角 × / 管理卡片取消勾选）后让可见卡片自动补位
            reflowVisibleCards(metrics().gap)
        }
        resetHiddenPositions()
        persist()
        renderList()
    }

    /** 隐藏卡片坐标一律归零：它们在布局里只是占位，不能被别的卡让位或压缩拉进来 */
    function resetHiddenPositions() {
        state.hidden.forEach(function (id) {
            var item = state.layout[id]
            if (!item) return
            item.x = 0
            item.y = 0
        })
    }

    function onModalChange(event) {
        var input = event.target.closest('input[data-role="visible"]')
        if (!input) return
        var row = input.closest('[data-card-id]')
        if (!row) return
        setVisible(row.getAttribute('data-card-id'), input.checked)
    }

    function onModalClick(event) {
        if (event.target.closest('#dashboardCustomizeReset')) resetAll()
    }

    function resetAll() {
        try {
            window.localStorage.removeItem(STORAGE_KEY)
        } catch (e) {
            // 忽略：删不掉时内存状态也会回到默认
        }
        state = cloneDefaults()
        apply()
        renderList()
    }

    // ========== 编辑态：只有开启后才能拖动 / 拉伸 ==========

    function customizeButton() {
        return document.getElementById('dashboardCustomizeBtn')
    }

    function manageButton() {
        return document.getElementById('dashboardManageCardsBtn')
    }

    function setEditing(next) {
        editing = !!next
        // 进出编辑态会切换拖拽/把手类，网格几何可能变：缓存的 metrics 作废（不在拖动中）
        invalidateMetrics()
        document.body.classList.toggle('is-dashboard-editing', editing)

        var gridEl = getGrid()
        if (gridEl) gridEl.classList.toggle('is-editing', editing)

        var btn = customizeButton()
        if (btn) {
            btn.classList.toggle('is-active', editing)
            btn.setAttribute('aria-pressed', editing ? 'true' : 'false')
            btn.title = editing ? '完成布局调整' : '自定义卡片显示与布局'
            var label = btn.querySelector('.inbox-header-chip__label')
            if (label) label.textContent = editing ? '完成' : '自定义'
            var icon = btn.querySelector('.bi')
            if (icon) icon.className = editing ? 'bi bi-check-lg' : 'bi bi-sliders'
        }

        var manage = manageButton()
        if (manage) manage.classList.toggle('d-none', !editing)

        if (!editing) {
            if (keyboardMove) cancelKeyboardMove()
            // 拖动 / 拉伸进行中退出编辑态：按取消处理，恢复拖动前快照，不把半截布局写进存储
            if (dragState) cancelInteraction(false)
        }
        syncKeyboardHandles()

        if (!editing) {
            if (gridEl) gridEl.classList.remove('is-interacting')
            persist()
        }
    }

    function openModal() {
        ensureModal()
        renderList()

        if (window.bootstrap && window.bootstrap.Modal) {
            if (!modalInstance) modalInstance = new window.bootstrap.Modal(modalEl)
            modalInstance.show()
        }
    }

    // ========== 初始化 ==========

    function onResize() {
        invalidateMetrics()
        // 跨入单列断点（与 CSS 单列、apply() 的 isMobile 同一条件）：本次拖动 / 拉伸立即撤销，
        // 保留拖动前的 12 栏布局，而不是把 12 栏坐标留在单列里等下一次视口变宽才复原
        if (dragState && isMobile()) {
            cancelInteraction()
        }
        if (resizeTimer) window.clearTimeout(resizeTimer)
        resizeTimer = window.setTimeout(function () {
            resizeTimer = null
            invalidateMetrics()
            apply()
            fitHeights()
        }, 160)
    }

    function init() {
        if (!getGrid()) return
        captureDefaults()

        var stored = readState()
        state = normalize(stored || cloneDefaults())
        var gap = metrics().gap
        // 只有默认布局 / 旧数据才压缩排布；用户存过布局就尊重原落点（compaction 会
        // 按 y 重排把拖过的卡片位置改掉，刷新后看起来像没保存）
        if (!stored) compact(gap)
        else resolveOverlaps(gap)
        apply()

        var btn = customizeButton()
        if (btn) {
            btn.addEventListener('click', function () {
                setEditing(!editing)
            })
        }

        var manage = manageButton()
        if (manage) manage.addEventListener('click', openModal)

        document.addEventListener('keydown', function (event) {
            if (!editing) return
            if (event.key !== 'Escape') return
            if (modalEl && modalEl.classList.contains('show')) return
            // 指针拖动 / 拉伸进行中按 Esc：撤销这次操作、恢复快照与焦点，留在编辑态。
            // 先于 onCardKeydown（本监听注册在前）执行，并拦下默认行为避免后续监听重复处理
            if (dragState) {
                event.preventDefault()
                cancelInteraction()
                return
            }
            // 键盘抓取中按 Esc 只取消移动：onGripKeydown 已 preventDefault，
            // 但 stopPropagation 拦不住挂在同一个 document 上的后续监听，
            // 所以这里再看一次键盘阶段；能正常冒泡到这里且处理过的事件直接跳过
            if (event.defaultPrevented || keyboardMove) return
            setEditing(false)
        })

        getGrid().addEventListener('pointerdown', onPointerDown)
        getGrid().addEventListener('click', onCardCloseClick)
        document.addEventListener('keydown', onCardKeydown)
        window.addEventListener('resize', onResize)
        // 网格宽度变（侧栏折叠 / 容器变化）时也重算缓存：包含 gap 探针只在失效时跑一次
        if (typeof window.ResizeObserver === 'function') {
            metricsObserver = new window.ResizeObserver(function () {
                if (!getGrid()) return
                invalidateMetrics()
            })
            metricsObserver.observe(getGrid())
        }
        document.addEventListener('dashboard:content-changed', scheduleFit)
        window.requestAnimationFrame(fitHeights)

        readyDispatched = true
        // 同一份 API 既挂到 window（供先执行的脚本/插件直接调用），
        // 也通过事件分发给后执行的脚本
        var api = {
            layout: snapshot(),
            reset: resetAll,
            setVisible: setVisible,
            relayout: apply,
            setEditing: setEditing,
            isEditing: function () {
                return editing
            },
            fit: fitHeights
        }
        window.dashboardCards = api
        document.dispatchEvent(
            new CustomEvent('dashboard:cards-ready', { detail: api })
        )
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init)
    } else {
        init()
    }
})()
