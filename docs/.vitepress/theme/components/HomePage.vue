<script setup lang="ts">
import { withBase } from 'vitepress'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

/* ==========================================================================
   1. Hero 展示台：3 屏真实界面切换 + 7 套项目原生 ACG 主题色
   ========================================================================== */

type ScreenId = 'dashboard' | 'records' | 'config'
type AccentId = 'sakura' | 'amber' | 'sakuragi' | 'sanae' | 'hatsune' | 'tianyi' | 'violet'

interface ShowcaseScreen {
  id: ScreenId
  label: string
  url: string
  width: number
  height: number
  altLight: string
  altDark: string
  lightSrc: string
  darkSrc: string
}

const SHOWCASE_SCREENS: ShowcaseScreen[] = [
  {
    id: 'dashboard',
    label: '数据看板',
    url: 'localhost:8000/dashboard',
    width: 2520,
    height: 1470,
    altLight: 'Bangumi-syncer 数据看板（浅色模式）',
    altDark: 'Bangumi-syncer 数据看板（暗色模式）',
    lightSrc: '/images/overview/screenshot.png',
    darkSrc: '/images/overview/screenshot-dark.png',
  },
  {
    id: 'records',
    label: '同步记录',
    url: 'localhost:8000/records',
    width: 1920,
    height: 1120,
    altLight: 'Bangumi-syncer 同步记录（浅色模式）',
    altDark: 'Bangumi-syncer 同步记录（暗色模式）',
    lightSrc: '/images/overview/showcase-records.webp',
    darkSrc: '/images/overview/showcase-records-dark.webp',
  },
  {
    id: 'config',
    label: '配置管理',
    url: 'localhost:8000/config',
    width: 1920,
    height: 1120,
    altLight: 'Bangumi-syncer 配置管理（浅色模式）',
    altDark: 'Bangumi-syncer 配置管理（暗色模式）',
    lightSrc: '/images/overview/showcase-config.webp',
    darkSrc: '/images/overview/showcase-config-dark.webp',
  },
]

interface AccentTheme {
  id: AccentId
  name: string
  dot: string
}

const ACCENT_THEMES: AccentTheme[] = [
  { id: 'sakura', name: '班娘粉', dot: '#f3a2a8' },
  { id: 'amber', name: 'LCL 橘', dot: '#f78c50' },
  { id: 'sakuragi', name: '樱木红', dot: '#e9485e' },
  { id: 'sanae', name: '早苗绿', dot: '#8cb48c' },
  { id: 'hatsune', name: '初音绿', dot: '#39c5bb' },
  { id: 'tianyi', name: '天依蓝', dot: '#00a2ff' },
  { id: 'violet', name: '罗兰紫', dot: '#a682e6' },
]

const activeScreenId = ref<ScreenId>('dashboard')
const activeAccent = ref<AccentId>('sakura')

const activeScreen = computed(
  () => SHOWCASE_SCREENS.find((s) => s.id === activeScreenId.value) ?? SHOWCASE_SCREENS[0],
)

const activeAccentObj = computed(
  () => ACCENT_THEMES.find((t) => t.id === activeAccent.value) ?? ACCENT_THEMES[0],
)

/* 悬浮控制底座滑动胶囊指示器 */
const dockScreensRef = ref<HTMLElement | null>(null)
const screenTabRefs = new Map<ScreenId, HTMLButtonElement>()
const dockIndicator = ref({ x: 0, width: 0, ready: false })

function setScreenTabRef(id: ScreenId, el: unknown): void {
  if (el instanceof HTMLButtonElement) {
    screenTabRefs.set(id, el)
  } else {
    screenTabRefs.delete(id)
  }
}

function updateDockIndicator(): void {
  const btn = screenTabRefs.get(activeScreenId.value)
  if (!btn) return
  dockIndicator.value = {
    x: btn.offsetLeft,
    width: btn.offsetWidth,
    ready: true,
  }
}

watch(activeScreenId, () => {
  void nextTick(updateDockIndicator)
})

function onScreenTabKeydown(event: KeyboardEvent, index: number): void {
  let next = -1
  if (event.key === 'ArrowRight') next = (index + 1) % SHOWCASE_SCREENS.length
  else if (event.key === 'ArrowLeft')
    next = (index - 1 + SHOWCASE_SCREENS.length) % SHOWCASE_SCREENS.length
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = SHOWCASE_SCREENS.length - 1
  if (next === -1) return
  event.preventDefault()
  const target = SHOWCASE_SCREENS[next]
  activeScreenId.value = target.id
  screenTabRefs.get(target.id)?.focus()
}

/* ==========================================================================
   2. 媒体源数据（支持矩阵严格对齐 README）
   ========================================================================== */

interface MediaLink {
  label: string
  to: string
}

interface MediaSource {
  id: string
  tab: string
  name: string
  trigger: string
  pathLabel: string
  pathText: string
  epWatched: boolean
  movieWatching: boolean
  movieWatched: boolean
  summary: string
  links: MediaLink[]
}

const MEDIA_SOURCES: MediaSource[] = [
  {
    id: 'plex',
    tab: 'Plex',
    name: 'Plex',
    trigger: '实时推送',
    pathLabel: '推荐路径',
    pathText: 'Tautulli → /Custom  ·  Plex Pass → /Plex',
    epWatched: true,
    movieWatching: true,
    movieWatched: true,
    summary:
      '没有 Plex Pass 也能通过免费的 Tautulli 秒级同步；有 Pass 直接用官方原生 Webhooks，两套方案都开箱即用。',
    links: [
      { label: 'Tautulli 接入（免费）', to: '/usage/tautulli' },
      { label: '官方 Webhooks', to: '/usage/plex-webhooks' },
    ],
  },
  {
    id: 'emby',
    tab: 'Emby',
    name: 'Emby',
    trigger: '实时推送',
    pathLabel: 'Webhook 地址',
    pathText: 'http://主机IP:8000/Emby',
    epWatched: true,
    movieWatching: true,
    movieWatched: true,
    summary:
      '直接用 Emby 自带通知推送，免装第三方插件；多人共用一台服务器时，按各自的用户名分别记账。',
    links: [{ label: '查看 Emby 指南', to: '/usage/emby' }],
  },
  {
    id: 'jellyfin',
    tab: 'Jellyfin',
    name: 'Jellyfin',
    trigger: '实时推送',
    pathLabel: 'Webhook 地址',
    pathText: 'http://主机IP:8000/Jellyfin',
    epWatched: true,
    movieWatching: true,
    movieWatched: true,
    summary:
      '装上官方 Webhook 插件，把播放结束事件发过来即可；剧集和剧场版的观看进度都能自动同步。',
    links: [{ label: '查看 Jellyfin 指南', to: '/usage/jellyfin' }],
  },
  {
    id: 'trakt',
    tab: 'Trakt.tv',
    name: 'Trakt.tv',
    trigger: '定时拉取',
    pathLabel: '适用范围',
    pathText: 'Trakt 及所有可同步至 Trakt 的播放器',
    epWatched: true,
    movieWatching: false,
    movieWatched: true,
    summary:
      '支持邮箱验证码一键登录，也兼容新版免 Secret 授权；Infuse 等播放器借道 Trakt 也能自动记进度。',
    links: [{ label: '查看 Trakt 指南', to: '/usage/trakt' }],
  },
  {
    id: 'feiniu',
    tab: '飞牛影视',
    name: '飞牛影视',
    trigger: '定时拉取',
    pathLabel: '同步方式',
    pathText: '只读挂载本地数据库，默认每 15 分钟检查',
    epWatched: true,
    movieWatching: false,
    movieWatched: true,
    summary:
      '只读读取飞牛影视观看记录，不改动原库数据；开启后从当前时间点开始跟进，不会乱扫早年历史。',
    links: [{ label: '查看飞牛指南', to: '/usage/feiniu' }],
  },
  {
    id: 'fongmi',
    tab: 'fongmi',
    name: 'fongmi 及其二开',
    trigger: '定时拉取',
    pathLabel: '同步方式',
    pathText: '局域网轮询设备，默认每 3 分钟检查',
    epWatched: true,
    movieWatching: false,
    movieWatched: true,
    summary:
      '电视或平板端打开局域网控制即可自动发现并拉取进度；把设备名填到账号里就能对应到个人 Bangumi。',
    links: [{ label: '查看 fongmi 指南', to: '/usage/fongmi' }],
  },
  {
    id: 'custom',
    tab: '自定义 Webhook',
    name: '自定义 Webhook',
    trigger: '实时推送',
    pathLabel: 'Webhook 地址',
    pathText: 'http://主机IP:8000/Custom',
    epWatched: true,
    movieWatching: true,
    movieWatched: true,
    summary:
      '任意支持发送 JSON 请求的脚本或播放器，只要传入标题、集数和用户名，就能直接接入整套匹配与通知流程。',
    links: [{ label: '查看字段说明', to: '/usage/custom-webhook' }],
  },
]

const activeMediaId = ref<string>('plex')
const activeMedia = computed(
  () => MEDIA_SOURCES.find((s) => s.id === activeMediaId.value) ?? MEDIA_SOURCES[0],
)

function onMediaTabKeydown(event: KeyboardEvent, index: number): void {
  let next = -1
  if (event.key === 'ArrowRight') next = (index + 1) % MEDIA_SOURCES.length
  else if (event.key === 'ArrowLeft')
    next = (index - 1 + MEDIA_SOURCES.length) % MEDIA_SOURCES.length
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = MEDIA_SOURCES.length - 1
  if (next === -1) return
  event.preventDefault()
  const target = MEDIA_SOURCES[next]
  activeMediaId.value = target.id
  document.getElementById(`bs-media-tab-${target.id}`)?.focus()
}

/* ==========================================================================
   3. 五步匹配路径 + 在线/断网容错切换
   ========================================================================== */

interface MatchNode {
  index: string
  title: string
  note: string
}

const MATCH_NODES: MatchNode[] = [
  { index: '1', title: '自定义映射', note: '你亲手指定的最高优先' },
  { index: '2', title: 'bangumi-data', note: '精准对照外部 ID 与日期' },
  { index: '3', title: '离线快照 Archive', note: '本地检索别名与多季关系' },
  { index: '4', title: '双阈值把关', note: '分不够高绝不强行打格' },
  { index: '5', title: 'AI 建议 · 人工确认', note: '疑难条目留给你一键拍板' },
]

const networkMode = ref<'online' | 'offline'>('online')

interface ResilienceNode {
  title: string
  detail: string
}

const RESILIENCE_NODES = computed<ResilienceNode[]>(() => {
  if (networkMode.value === 'online') {
    return [
      { title: '收到观看事件', detail: '实时接收媒体库推送，或按时拉取新记录。' },
      { title: '本地优先命中', detail: '优先查映射与离线快照，少走慢接口。' },
      { title: '即时写入进度', detail: '通过 Bangumi API 秒级更新对应集数状态。' },
    ]
  }
  return [
    { title: '离线库照常查', detail: '开启 Archive 后，无网也能把剧名和集数认准。' },
    { title: '安全排入队列', detail: '暂时写不进去的记录，自动落入「待同步队列」。' },
    { title: '恢复自动补发', detail: '网络探测恢复后立即续传，不漏掉任何一集。' },
  ]
})

/* ==========================================================================
   4. 更多顺手的能力（单卡内细线分隔）
   ========================================================================== */

interface FeatureRow {
  title: string
  desc: string
  linkText: string
  to: string
}

const EXTRA_ROWS: FeatureRow[] = [
  {
    title: 'AI 追番总结与记忆',
    desc: '按日 / 周 / 月 / 季 / 年自动回顾看过的番，记住上次聊过的内容，并支持 Webhook、邮件、企微、钉钉与站内信推送。',
    linkText: '总结与记忆',
    to: '/config/summary-memory',
  },
  {
    title: 'MCP 原生接入',
    desc: '把 Claude Code、OpenCode 等助手直连进来，直接对话查日志、排查匹配失败、调整常规配置。',
    linkText: '接入指南',
    to: '/config/mcp',
  },
  {
    title: '热重载与整包还原点',
    desc: '配置改动自动保存并即刻生效；换设备或重装时，一键导出导入包含配置、映射与记录的完整还原包。',
    linkText: '配置与备份',
    to: '/config/',
  },
]

/* ==========================================================================
   5. 部署切换卡（结构化语法着色 tokens，不使用 v-html）
   ========================================================================== */

type TokenKind = 'plain' | 'comment' | 'key' | 'val' | 'str' | 'cmd'

interface CodeToken {
  k: TokenKind
  t: string
}

interface DeployTab {
  id: 'docker' | 'windows' | 'synology'
  label: string
  filename: string
  docTo: string
  docLabel: string
  raw: string
  lines: CodeToken[][]
}

const c = (t: string): CodeToken => ({ k: 'comment', t })
const ky = (t: string): CodeToken => ({ k: 'key', t })
const vl = (t: string): CodeToken => ({ k: 'val', t })
const st = (t: string): CodeToken => ({ k: 'str', t })
const cm = (t: string): CodeToken => ({ k: 'cmd', t })
const pl = (t: string): CodeToken => ({ k: 'plain', t })

const DEPLOY_TABS: DeployTab[] = [
  {
    id: 'docker',
    label: 'Docker Compose',
    filename: 'compose.yaml',
    docTo: '/quick-start/docker',
    docLabel: '完整 Docker 指南',
    raw: `services:
  bangumi-syncer:
    image: sanaemio/bangumi-syncer:latest
    container_name: bangumi-syncer
    network_mode: bridge
    ports:
      - '8000:8000'
    # 使用 fongmi 自动扫网段时改为 host 模式，并注释掉上面两项
    # network_mode: host
    volumes:
      - /docker/bangumi-syncer/config:/app/config
      - /docker/bangumi-syncer/logs:/app/logs
      - /docker/bangumi-syncer/data:/app/data
    restart: unless-stopped
    environment:
      - PUID=1000
      - PGID=1000
      - TZ=Asia/Shanghai`,
    lines: [
      [ky('services'), pl(':')],
      [pl('  '), ky('bangumi-syncer'), pl(':')],
      [pl('    '), ky('image'), pl(': '), vl('sanaemio/bangumi-syncer:latest')],
      [pl('    '), ky('container_name'), pl(': '), vl('bangumi-syncer')],
      [pl('    '), ky('network_mode'), pl(': '), vl('bridge')],
      [pl('    '), ky('ports'), pl(':')],
      [pl('      - '), st("'8000:8000'")],
      [pl('    '), c('# 使用 fongmi 自动扫网段时改为 host 模式，并注释掉上面两项')],
      [pl('    '), c('# network_mode: host')],
      [pl('    '), ky('volumes'), pl(':')],
      [pl('      - '), vl('/docker/bangumi-syncer/config:/app/config')],
      [pl('      - '), vl('/docker/bangumi-syncer/logs:/app/logs')],
      [pl('      - '), vl('/docker/bangumi-syncer/data:/app/data')],
      [pl('    '), ky('restart'), pl(': '), vl('unless-stopped')],
      [pl('    '), ky('environment'), pl(':')],
      [pl('      - '), st('PUID=1000')],
      [pl('      - '), st('PGID=1000')],
      [pl('      - '), st('TZ=Asia/Shanghai')],
    ],
  },
  {
    id: 'windows',
    label: 'Windows',
    filename: 'powershell',
    docTo: '/quick-start/windows',
    docLabel: '完整 Windows 指南',
    raw: `# 1. 解压最新 Release 包（需要 Python 3.10+）
# https://github.com/SanaeMio/Bangumi-syncer/releases/latest

# 2. 安装运行依赖（老版本升级加上 --upgrade）
pip install -r requirements.txt

# 3. 启动服务，浏览器访问 http://localhost:8000
.\\start.bat`,
    lines: [
      [c('# 1. 解压最新 Release 包（需要 Python 3.10+）')],
      [c('# https://github.com/SanaeMio/Bangumi-syncer/releases/latest')],
      [pl('')],
      [c('# 2. 安装运行依赖（老版本升级加上 --upgrade）')],
      [cm('pip'), pl(' install -r '), st('requirements.txt')],
      [pl('')],
      [c('# 3. 启动服务，浏览器访问 http://localhost:8000')],
      [cm('.\\start.bat')],
    ],
  },
  {
    id: 'synology',
    label: '群晖 NAS',
    filename: 'docker-compose.yml',
    docTo: '/quick-start/synology',
    docLabel: '完整群晖指南',
    raw: `# Container Manager → 项目 → 新增
# 路径选择：/docker/bangumi-syncer
services:
  bangumi-syncer:
    image: sanaemio/bangumi-syncer:latest
    container_name: bangumi-syncer
    network_mode: bridge
    ports:
      - '8000:8000'
    volumes:
      - ./config:/app/config
      - ./logs:/app/logs
      - ./data:/app/data
    restart: unless-stopped
    environment:
      - PUID=1000
      - PGID=1000
      - TZ=Asia/Shanghai`,
    lines: [
      [c('# Container Manager → 项目 → 新增')],
      [c('# 路径选择：/docker/bangumi-syncer')],
      [ky('services'), pl(':')],
      [pl('  '), ky('bangumi-syncer'), pl(':')],
      [pl('    '), ky('image'), pl(': '), vl('sanaemio/bangumi-syncer:latest')],
      [pl('    '), ky('container_name'), pl(': '), vl('bangumi-syncer')],
      [pl('    '), ky('network_mode'), pl(': '), vl('bridge')],
      [pl('    '), ky('ports'), pl(':')],
      [pl('      - '), st("'8000:8000'")],
      [pl('    '), ky('volumes'), pl(':')],
      [pl('      - '), vl('./config:/app/config')],
      [pl('      - '), vl('./logs:/app/logs')],
      [pl('      - '), vl('./data:/app/data')],
      [pl('    '), ky('restart'), pl(': '), vl('unless-stopped')],
      [pl('    '), ky('environment'), pl(':')],
      [pl('      - '), st('PUID=1000')],
      [pl('      - '), st('PGID=1000')],
      [pl('      - '), st('TZ=Asia/Shanghai')],
    ],
  },
]

const activeDeployId = ref<'docker' | 'windows' | 'synology'>('docker')
const copied = ref(false)
let copyTimer: number | null = null

const activeDeploy = computed(
  () => DEPLOY_TABS.find((t) => t.id === activeDeployId.value) ?? DEPLOY_TABS[0],
)

function selectDeploy(id: 'docker' | 'windows' | 'synology'): void {
  activeDeployId.value = id
  copied.value = false
}

function onDeployTabKeydown(event: KeyboardEvent, index: number): void {
  let next = -1
  if (event.key === 'ArrowRight') next = (index + 1) % DEPLOY_TABS.length
  else if (event.key === 'ArrowLeft')
    next = (index - 1 + DEPLOY_TABS.length) % DEPLOY_TABS.length
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = DEPLOY_TABS.length - 1
  if (next === -1) return
  event.preventDefault()
  const target = DEPLOY_TABS[next]
  selectDeploy(target.id)
  document.getElementById(`bs-deploy-tab-${target.id}`)?.focus()
}

function fallbackCopy(text: string): boolean {
  const el = document.createElement('textarea')
  el.value = text
  el.setAttribute('readonly', '')
  el.style.position = 'fixed'
  el.style.top = '-9999px'
  el.style.opacity = '0'
  document.body.appendChild(el)
  el.select()
  let ok = false
  try {
    ok = document.execCommand('copy')
  } catch {
    ok = false
  }
  document.body.removeChild(el)
  return ok
}

async function copySnippet(): Promise<void> {
  const text = activeDeploy.value.raw
  let ok = false
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      ok = true
    } catch {
      ok = fallbackCopy(text)
    }
  } else {
    ok = fallbackCopy(text)
  }
  if (!ok) return
  copied.value = true
  if (copyTimer !== null) window.clearTimeout(copyTimer)
  copyTimer = window.setTimeout(() => {
    copied.value = false
  }, 2000)
}

/* ==========================================================================
   6. 卡片柔光随指针微动（仅桌面端精确指针设备）
   ========================================================================== */

function onCardPointerMove(event: PointerEvent): void {
  if (event.pointerType === 'touch') return
  const card = event.currentTarget
  if (!(card instanceof HTMLElement)) return
  const rect = card.getBoundingClientRect()
  const x = ((event.clientX - rect.left) / (rect.width || 1)) * 100
  const y = ((event.clientY - rect.top) / (rect.height || 1)) * 100
  card.style.setProperty('--spot-x', `${x.toFixed(1)}%`)
  card.style.setProperty('--spot-y', `${y.toFixed(1)}%`)
}

/* ==========================================================================
   7. rAF 平滑插值视差（Hero 吉祥物三层深度 + 邀请卡插画微视差）+ 滚动渐显
   ========================================================================== */

const rootEl = ref<HTMLElement | null>(null)
const mascotOffset = ref({ x: 0, y: 0 })
let cleanupMotion: (() => void) | undefined
let revealObserver: IntersectionObserver | undefined
let dockResizeObserver: ResizeObserver | undefined
let rafId: number | null = null

onMounted(() => {
  if (typeof window === 'undefined') return

  void nextTick(updateDockIndicator)
  if (document.fonts?.ready) {
    void document.fonts.ready.then(updateDockIndicator)
  }
  if (typeof ResizeObserver !== 'undefined' && dockScreensRef.value) {
    dockResizeObserver = new ResizeObserver(updateDockIndicator)
    dockResizeObserver.observe(dockScreensRef.value)
  }

  const mqReduced = window.matchMedia('(prefers-reduced-motion: reduce)')
  const mqWide = window.matchMedia('(min-width: 960px)')

  // 滚动错层浮现：保证首屏外区块滑入即可见，减少动态偏好时直接显示
  const targets = rootEl.value?.querySelectorAll<HTMLElement>('[data-reveal]') ?? []
  if (mqReduced.matches || typeof IntersectionObserver === 'undefined') {
    targets.forEach((el) => el.classList.add('is-revealed'))
  } else {
    revealObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add('is-revealed')
            revealObserver?.unobserve(entry.target)
          }
        })
      },
      { threshold: 0.1, rootMargin: '0px 0px -36px 0px' },
    )
    targets.forEach((el) => revealObserver?.observe(el))
  }

  // rAF 阻尼视差（仅宽屏且未开启减少动态效果）
  let targetX = 0
  let targetY = 0
  let currentX = 0
  let currentY = 0

  const tick = (): void => {
    currentX += (targetX - currentX) * 0.08
    currentY += (targetY - currentY) * 0.08
    mascotOffset.value = { x: currentX, y: currentY }
    if (Math.abs(targetX - currentX) > 0.04 || Math.abs(targetY - currentY) > 0.04) {
      rafId = window.requestAnimationFrame(tick)
    } else {
      currentX = targetX
      currentY = targetY
      mascotOffset.value = { x: currentX, y: currentY }
      rafId = null
    }
  }

  const schedule = (): void => {
    if (rafId === null) {
      rafId = window.requestAnimationFrame(tick)
    }
  }

  const reset = (): void => {
    targetX = 0
    targetY = 0
    if (mqReduced.matches) {
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId)
        rafId = null
      }
      currentX = 0
      currentY = 0
      mascotOffset.value = { x: 0, y: 0 }
      return
    }
    schedule()
  }

  const onMove = (e: PointerEvent): void => {
    if (!mqWide.matches || mqReduced.matches || e.pointerType === 'touch') {
      reset()
      return
    }
    const nx = Math.max(-1, Math.min(1, (e.clientX / (window.innerWidth || 1)) * 2 - 1))
    const ny = Math.max(-1, Math.min(1, (e.clientY / (window.innerHeight || 1)) * 2 - 1))
    targetX = nx * 12
    targetY = ny * 9
    schedule()
  }

  const onVisibility = (): void => {
    if (document.visibilityState === 'hidden') reset()
  }

  window.addEventListener('pointermove', onMove, { passive: true })
  window.addEventListener('blur', reset)
  document.addEventListener('visibilitychange', onVisibility)
  mqWide.addEventListener('change', reset)
  mqReduced.addEventListener('change', reset)

  cleanupMotion = () => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('blur', reset)
    document.removeEventListener('visibilitychange', onVisibility)
    mqWide.removeEventListener('change', reset)
    mqReduced.removeEventListener('change', reset)
    if (rafId !== null) {
      window.cancelAnimationFrame(rafId)
      rafId = null
    }
  }
})

onBeforeUnmount(() => {
  if (copyTimer !== null) window.clearTimeout(copyTimer)
  cleanupMotion?.()
  revealObserver?.disconnect()
  dockResizeObserver?.disconnect()
})
</script>

<template>
  <div ref="rootEl" class="bs-home" :data-accent="activeAccent">
    <!-- ==================== 第一幕：分栏编辑风 Hero + 板娘视觉焦点 + 多屏控制台舞台 ==================== -->
    <section class="bs-hero" aria-labelledby="bs-hero-title">
      <!-- 随 7 套主题色平滑过渡的真实柔和光晕球 -->
      <div class="bs-hero-atmosphere" aria-hidden="true">
        <div class="bs-orb bs-orb-a" />
        <div class="bs-orb bs-orb-b" />
      </div>

      <!-- 呼应品牌横幅基因的极细丝光波 + 流光束 -->
      <svg
        class="bs-hero-ribbons"
        viewBox="0 0 1440 380"
        fill="none"
        preserveAspectRatio="xMidYMid slice"
        aria-hidden="true"
      >
        <path
          d="M-60 228 C 220 92, 480 318, 760 188 C 1020 72, 1240 248, 1500 132"
          stroke="currentColor"
          stroke-width="1.2"
        />
        <path
          d="M-60 274 C 260 162, 510 342, 810 220 C 1080 108, 1280 286, 1500 180"
          stroke="currentColor"
          stroke-width="1"
          opacity="0.52"
        />
        <path
          class="bs-ribbon-beam"
          d="M-60 228 C 220 92, 480 318, 760 188 C 1020 72, 1240 248, 1500 132"
          stroke="var(--bs-brand-solid)"
          stroke-width="2"
          stroke-linecap="round"
        />
      </svg>

      <div class="bs-container bs-hero-inner">
        <!-- 上半区：左文案 + 右透明板娘三层视差舞台 -->
        <div class="bs-hero-top">
          <div class="bs-hero-copy">
            <div class="bs-brand-lockup bs-hero-anim" style="--delay: 0ms">
              <img
                :src="withBase('/images/branding/logo_simple.png')"
                alt=""
                class="bs-brand-logo"
                width="30"
                height="26"
                aria-hidden="true"
              />
              <span class="bs-brand-word">Bangumi-syncer</span>
            </div>

            <h1 id="bs-hero-title" class="bs-hero-title bs-hero-anim" style="--delay: 70ms">
              自在追番，<span class="bs-phrase">同步随心。</span>
            </h1>

            <p class="bs-hero-subtitle bs-hero-anim" style="--delay: 140ms">
              连上 Plex、Emby、Jellyfin、Trakt、飞牛或 fongmi。<br class="bs-br-desktop" />
              照常看番，看完自动替你打好 Bangumi 格子。
            </p>

            <div class="bs-hero-actions bs-hero-anim" style="--delay: 210ms">
              <a :href="withBase('/getting-started')" class="bs-btn bs-btn-primary">
                <span>立即上手</span>
              </a>
              <a :href="withBase('/intro')" class="bs-btn bs-btn-secondary">
                <span>浏览文档</span>
              </a>
              <a
                href="https://github.com/SanaeMio/Bangumi-syncer"
                target="_blank"
                rel="noopener noreferrer"
                class="bs-hero-ext"
              >
                <span>GitHub</span>
                <svg
                  class="bs-ext-arrow"
                  width="13"
                  height="13"
                  viewBox="0 0 16 16"
                  fill="none"
                  aria-hidden="true"
                >
                  <path
                    d="M5 11L11 5M6.5 5H11V9.5"
                    stroke="currentColor"
                    stroke-width="1.6"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
              </a>
            </div>

            <p class="bs-hero-whisper bs-hero-anim" style="--delay: 250ms">
              <span>离线快照</span>
              <i aria-hidden="true">·</i>
              <span>断网自动补发</span>
              <i aria-hidden="true">·</i>
              <span>AI 总结与记忆</span>
              <i aria-hidden="true">·</i>
              <span>MCP 原生接入</span>
            </p>
          </div>

          <!-- 官方透明吉祥物板娘：三层深度阻尼视差 + 六边形轨道光环 + 轻浮呼吸 -->
          <div
            class="bs-hero-mascot-stage bs-hero-anim"
            style="--delay: 110ms"
            :style="{
              '--mx': `${mascotOffset.x.toFixed(2)}px`,
              '--my': `${mascotOffset.y.toFixed(2)}px`,
            }"
          >
            <div class="bs-mascot-halo" aria-hidden="true" />

            <svg
              class="bs-mascot-orbit"
              viewBox="0 0 360 360"
              fill="none"
              aria-hidden="true"
            >
              <circle
                cx="180"
                cy="180"
                r="152"
                stroke="currentColor"
                stroke-width="1"
                stroke-dasharray="4 8"
                opacity="0.45"
              />
              <polygon
                points="180,38 303,109 303,251 180,322 57,251 57,109"
                stroke="var(--bs-brand-solid)"
                stroke-width="1.15"
                opacity="0.32"
              />
              <circle cx="180" cy="38" r="3.5" fill="var(--bs-brand-solid)" opacity="0.65" />
              <circle cx="303" cy="251" r="2.8" fill="currentColor" opacity="0.55" />
              <circle cx="57" cy="109" r="2.8" fill="var(--bs-brand-solid)" opacity="0.48" />
            </svg>

            <svg
              class="bs-sparkle bs-sparkle-1"
              viewBox="0 0 24 24"
              fill="currentColor"
              aria-hidden="true"
            >
              <path d="M12 1L14.4 9.6L23 12L14.4 14.4L12 23L9.6 14.4L1 12L9.6 9.6L12 1Z" />
            </svg>
            <svg
              class="bs-sparkle bs-sparkle-2"
              viewBox="0 0 24 24"
              fill="currentColor"
              aria-hidden="true"
            >
              <path d="M12 1L14.4 9.6L23 12L14.4 14.4L12 23L9.6 14.4L1 12L9.6 9.6L12 1Z" />
            </svg>
            <svg
              class="bs-sparkle bs-sparkle-3"
              viewBox="0 0 24 24"
              fill="currentColor"
              aria-hidden="true"
            >
              <path d="M12 1L14.4 9.6L23 12L14.4 14.4L12 23L9.6 14.4L1 12L9.6 9.6L12 1Z" />
            </svg>

            <div class="bs-mascot-float-wrap">
              <img
                :src="withBase('/images/branding/mascot.png')"
                alt="Bangumi-syncer 吉祥物板娘"
                class="bs-mascot-hero"
                width="651"
                height="634"
                loading="eager"
                decoding="async"
              />
            </div>
          </div>
        </div>

        <!-- 真实 Web 管理界面多屏交叉淡入展示台 -->
        <div class="bs-showcase-wrap bs-hero-anim" style="--delay: 260ms">
          <div class="bs-showcase-glow" aria-hidden="true" />
          <figure class="bs-showcase-frame">
            <div class="bs-window-chrome" aria-hidden="true">
              <span class="bs-window-dots">
                <i />
                <i />
                <i />
              </span>
              <div class="bs-window-bar-wrap">
                <Transition name="bs-url-slide" mode="out-in">
                  <span :key="activeScreen.url" class="bs-window-bar">
                    {{ activeScreen.url }}
                  </span>
                </Transition>
              </div>
              <span class="bs-window-spacer" />
            </div>

            <div class="bs-window-screen">
              <div
                v-for="screen in SHOWCASE_SCREENS"
                :key="screen.id"
                class="bs-shot-layer"
                :class="{ 'is-active': activeScreenId === screen.id }"
                :aria-hidden="activeScreenId !== screen.id"
              >
                <img
                  :src="withBase(screen.lightSrc)"
                  :alt="screen.altLight"
                  class="bs-shot bs-shot-light"
                  :width="screen.width"
                  :height="screen.height"
                  loading="eager"
                  decoding="async"
                />
                <img
                  :src="withBase(screen.darkSrc)"
                  :alt="screen.altDark"
                  class="bs-shot bs-shot-dark"
                  :width="screen.width"
                  :height="screen.height"
                  loading="eager"
                  decoding="async"
                />
              </div>
            </div>
          </figure>

          <!-- 悬浮磨砂控制底座：滑动胶囊 3 屏切换 + 7 套原生 ACG 主题色 -->
          <div
            class="bs-showcase-dock bs-hero-anim"
            style="--delay: 340ms"
            aria-label="切换预览界面与主题配色"
          >
            <div ref="dockScreensRef" class="bs-dock-screens" role="tablist" aria-label="选择预览页面">
              <span
                class="bs-dock-indicator"
                :class="{ 'is-ready': dockIndicator.ready }"
                :style="{
                  width: `${dockIndicator.width}px`,
                  transform: `translateX(${dockIndicator.x}px)`,
                }"
                aria-hidden="true"
              />
              <button
                v-for="(screen, idx) in SHOWCASE_SCREENS"
                :id="`bs-screen-tab-${screen.id}`"
                :ref="(el) => setScreenTabRef(screen.id, el)"
                :key="screen.id"
                type="button"
                role="tab"
                class="bs-dock-tab"
                :class="{ 'is-active': activeScreenId === screen.id }"
                :aria-selected="activeScreenId === screen.id"
                :tabindex="activeScreenId === screen.id ? 0 : -1"
                @click="activeScreenId = screen.id"
                @keydown="onScreenTabKeydown($event, idx)"
              >
                {{ screen.label }}
              </button>
            </div>

            <span class="bs-dock-sep" aria-hidden="true" />

            <div class="bs-dock-theme-group">
              <div class="bs-dock-colors" role="group" aria-label="切换主题配色">
                <button
                  v-for="theme in ACCENT_THEMES"
                  :key="theme.id"
                  type="button"
                  class="bs-swatch"
                  :class="{ 'is-active': activeAccent === theme.id }"
                  :style="{ '--swatch': theme.dot }"
                  :title="theme.name"
                  :aria-label="`切换主题色：${theme.name}`"
                  :aria-pressed="activeAccent === theme.id"
                  @click="activeAccent = theme.id"
                />
              </div>
              <span class="bs-accent-label-wrap" aria-live="polite">
                <Transition name="bs-url-slide" mode="out-in">
                  <span :key="activeAccentObj.id" class="bs-accent-label">
                    {{ activeAccentObj.name }}
                  </span>
                </Transition>
              </span>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- ==================== 第二幕：全媒体库无感接入 ==================== -->
    <section class="bs-section" data-reveal aria-labelledby="bs-sources-title">
      <div class="bs-container">
        <header class="bs-head-center">
          <h2 id="bs-sources-title" class="bs-section-title">常用的播放器，几乎都能接</h2>
          <p class="bs-section-desc">
            实时推送与定时拉取都已内置，不必改变你的看番习惯。
          </p>
        </header>

        <div class="bs-pill-bar-wrap" data-stagger style="--stagger: 1">
          <div class="bs-pill-bar" role="tablist" aria-label="支持的媒体源">
            <button
              v-for="(src, idx) in MEDIA_SOURCES"
              :id="`bs-media-tab-${src.id}`"
              :key="src.id"
              type="button"
              role="tab"
              class="bs-pill-tab"
              :class="{ 'is-active': activeMediaId === src.id }"
              :aria-selected="activeMediaId === src.id"
              :aria-controls="`bs-media-panel-${src.id}`"
              :tabindex="activeMediaId === src.id ? 0 : -1"
              @click="activeMediaId = src.id"
              @keydown="onMediaTabKeydown($event, idx)"
            >
              {{ src.tab }}
            </button>
          </div>
        </div>

        <div
          class="bs-surface-card bs-media-shell"
          data-stagger
          style="--stagger: 2"
          @pointermove="onCardPointerMove"
        >
          <Transition name="bs-panel-swap" mode="out-in">
            <div
              :id="`bs-media-panel-${activeMedia.id}`"
              :key="activeMedia.id"
              role="tabpanel"
              :aria-labelledby="`bs-media-tab-${activeMedia.id}`"
              class="bs-media-card"
            >
              <div class="bs-media-left">
                <div class="bs-media-title-row">
                  <h3 class="bs-card-title">{{ activeMedia.name }}</h3>
                  <span class="bs-trigger-label">{{ activeMedia.trigger }}</span>
                </div>
                <p class="bs-media-desc">{{ activeMedia.summary }}</p>
                <div class="bs-media-links">
                  <a
                    v-for="link in activeMedia.links"
                    :key="link.to"
                    :href="withBase(link.to)"
                    class="bs-pill-link"
                  >
                    <span>{{ link.label }}</span>
                    <span class="bs-arrow" aria-hidden="true">→</span>
                  </a>
                </div>
              </div>

              <dl class="bs-media-right">
                <div class="bs-status-row">
                  <dt>番剧单集看过</dt>
                  <dd :class="activeMedia.epWatched ? 'is-yes' : 'is-no'">
                    <svg
                      v-if="activeMedia.epWatched"
                      width="16"
                      height="16"
                      viewBox="0 0 16 16"
                      fill="none"
                      aria-hidden="true"
                    >
                      <path
                        d="M3.5 8.5L6.5 11.5L12.5 5"
                        stroke="currentColor"
                        stroke-width="1.8"
                        stroke-linecap="round"
                        stroke-linejoin="round"
                      />
                    </svg>
                    <span v-else class="bs-dash" aria-hidden="true" />
                    <span class="bs-sr-only">{{ activeMedia.epWatched ? '支持' : '不支持' }}</span>
                  </dd>
                </div>
                <div class="bs-status-row">
                  <dt>剧场版在看</dt>
                  <dd :class="activeMedia.movieWatching ? 'is-yes' : 'is-no'">
                    <svg
                      v-if="activeMedia.movieWatching"
                      width="16"
                      height="16"
                      viewBox="0 0 16 16"
                      fill="none"
                      aria-hidden="true"
                    >
                      <path
                        d="M3.5 8.5L6.5 11.5L12.5 5"
                        stroke="currentColor"
                        stroke-width="1.8"
                        stroke-linecap="round"
                        stroke-linejoin="round"
                      />
                    </svg>
                    <span v-else class="bs-dash" aria-hidden="true" />
                    <span class="bs-sr-only">{{ activeMedia.movieWatching ? '支持' : '不支持' }}</span>
                  </dd>
                </div>
                <div class="bs-status-row">
                  <dt>剧场版看过</dt>
                  <dd :class="activeMedia.movieWatched ? 'is-yes' : 'is-no'">
                    <svg
                      v-if="activeMedia.movieWatched"
                      width="16"
                      height="16"
                      viewBox="0 0 16 16"
                      fill="none"
                      aria-hidden="true"
                    >
                      <path
                        d="M3.5 8.5L6.5 11.5L12.5 5"
                        stroke="currentColor"
                        stroke-width="1.8"
                        stroke-linecap="round"
                        stroke-linejoin="round"
                      />
                    </svg>
                    <span v-else class="bs-dash" aria-hidden="true" />
                    <span class="bs-sr-only">{{ activeMedia.movieWatched ? '支持' : '不支持' }}</span>
                  </dd>
                </div>
                <div class="bs-path-row">
                  <dt>{{ activeMedia.pathLabel }}</dt>
                  <dd>{{ activeMedia.pathText }}</dd>
                </div>
              </dl>
            </div>
          </Transition>
        </div>
      </div>
    </section>

    <!-- ==================== 第三幕：三张旗舰能力画廊卡 ==================== -->
    <section class="bs-section bs-section-tight" data-reveal aria-labelledby="bs-gallery-title">
      <div class="bs-container">
        <header class="bs-head-center">
          <h2 id="bs-gallery-title" class="bs-section-title">不只是打格子，每一步都放心</h2>
          <p class="bs-section-desc">
            把匹配、容错与日常追番体验，做成了省心顺手的完整工具。
          </p>
        </header>

        <article
          class="bs-surface-card bs-flagship-card"
          data-stagger
          style="--stagger: 1"
          @pointermove="onCardPointerMove"
        >
          <div class="bs-flagship-copy">
            <h3 class="bs-card-title">匹配够准，绝不乱打格</h3>
            <p class="bs-card-desc">
              多季续作、分割放送、剧场版和同名真人剧最容易认错。每条观看记录都会顺序通过五道把关；真拿不准时宁可留到「候选确认」等你一键拍板，也绝不瞎点收藏。
            </p>
            <a :href="withBase('/mapping/')" class="bs-text-link">
              <span>了解自定义映射与正则</span>
              <span class="bs-arrow" aria-hidden="true">→</span>
            </a>
          </div>

          <div class="bs-track-stage" aria-label="五层匹配把关路径">
            <div class="bs-track-line" aria-hidden="true">
              <span class="bs-track-pulse" />
            </div>
            <ol class="bs-track-list">
              <li
                v-for="(node, idx) in MATCH_NODES"
                :key="node.index"
                class="bs-track-node"
                :style="{ '--node-idx': idx }"
              >
                <span class="bs-node-num">{{ node.index }}</span>
                <div class="bs-node-text">
                  <strong>{{ node.title }}</strong>
                  <span>{{ node.note }}</span>
                </div>
              </li>
            </ol>
          </div>
        </article>

        <div class="bs-gallery-split">
          <article
            class="bs-surface-card bs-split-card"
            data-stagger
            style="--stagger: 2"
            @pointermove="onCardPointerMove"
          >
            <div class="bs-split-head">
              <h3 class="bs-card-title">离线也能查，断网不丢记录</h3>
              <p class="bs-card-desc">
                离线快照与待同步队列相互独立。就算 Bangumi 暂时连不上，也不会白看一集。
              </p>
            </div>

            <!-- 弹簧滑动分段切换器 -->
            <div class="bs-toggle-bar" role="group" aria-label="切换网络状态示意">
              <span
                class="bs-toggle-thumb"
                :class="{ 'is-offline': networkMode === 'offline' }"
                aria-hidden="true"
              />
              <button
                type="button"
                class="bs-toggle-btn"
                :class="{ 'is-active': networkMode === 'online' }"
                :aria-pressed="networkMode === 'online'"
                @click="networkMode = 'online'"
              >
                正常在线
              </button>
              <button
                type="button"
                class="bs-toggle-btn"
                :class="{ 'is-active': networkMode === 'offline' }"
                :aria-pressed="networkMode === 'offline'"
                @click="networkMode = 'offline'"
              >
                Bangumi 不可达
              </button>
            </div>

            <ol :key="networkMode" class="bs-res-list">
              <li
                v-for="(item, i) in RESILIENCE_NODES"
                :key="item.title"
                class="bs-res-item"
                :style="{ '--item-i': i }"
              >
                <span
                  class="bs-res-dot"
                  :class="networkMode === 'offline' ? 'is-offline' : 'is-online'"
                  aria-hidden="true"
                >
                  {{ i + 1 }}
                </span>
                <div>
                  <strong>{{ item.title }}</strong>
                  <p>{{ item.detail }}</p>
                </div>
              </li>
            </ol>

            <div class="bs-card-foot-links">
              <a :href="withBase('/config/bangumi-archive')" class="bs-text-link">
                <span>离线数据库</span>
                <span class="bs-arrow" aria-hidden="true">→</span>
              </a>
              <a :href="withBase('/config/bangumi-replay')" class="bs-text-link">
                <span>自动补发</span>
                <span class="bs-arrow" aria-hidden="true">→</span>
              </a>
            </div>
          </article>

          <article
            class="bs-surface-card bs-split-card"
            data-stagger
            style="--stagger: 3"
            @pointermove="onCardPointerMove"
          >
            <div class="bs-split-head">
              <h3 class="bs-card-title">更多顺手的能力</h3>
              <p class="bs-card-desc">
                从 AI 总结、助手直连到配置迁移，日常维护也变得格外轻松。
              </p>
            </div>

            <ul class="bs-clean-list">
              <li v-for="row in EXTRA_ROWS" :key="row.title" class="bs-clean-row">
                <div class="bs-clean-row-head">
                  <strong>{{ row.title }}</strong>
                  <a :href="withBase(row.to)" class="bs-text-link bs-row-link">
                    <span>{{ row.linkText }}</span>
                    <span class="bs-arrow" aria-hidden="true">→</span>
                  </a>
                </div>
                <p>{{ row.desc }}</p>
              </li>
            </ul>
          </article>
        </div>
      </div>
    </section>

    <!-- ==================== 第四幕：三步跑起来 + 语法着色部署卡 ==================== -->
    <section class="bs-section" data-reveal aria-labelledby="bs-qs-title">
      <div class="bs-container bs-qs-grid">
        <div class="bs-qs-left" data-stagger style="--stagger: 1">
          <h2 id="bs-qs-title" class="bs-section-title">三步跑起来</h2>
          <p class="bs-section-desc bs-qs-desc">
            不需要写代码，也不用折腾复杂命令行，几分钟就能看到第一条自动打格记录。
          </p>

          <ol class="bs-qs-steps">
            <li>
              <span class="bs-step-idx">01</span>
              <div>
                <h3>拉起服务</h3>
                <p>
                  用 Docker、Windows 或群晖启动，打开浏览器 <code>:8000</code>（默认账号密码
                  <code>admin</code> / <code>admin</code>，登录后记得修改）。
                </p>
              </div>
            </li>
            <li>
              <span class="bs-step-idx">02</span>
              <div>
                <h3>连接 Bangumi 账号</h3>
                <p>
                  在「配置管理 → 账号配置」点击 OAuth 授权，并填上你的媒体服务器用户名。
                </p>
              </div>
            </li>
            <li>
              <span class="bs-step-idx">03</span>
              <div>
                <h3>接入媒体库</h3>
                <p>
                  填入 Webhook 地址，或打开 Trakt、飞牛、fongmi 定时同步，看完一集就能在「同步记录」看到结果。
                </p>
              </div>
            </li>
          </ol>

          <a :href="withBase('/quick-start/')" class="bs-text-link">
            <span>查看全部安装指南</span>
            <span class="bs-arrow" aria-hidden="true">→</span>
          </a>
        </div>

        <div class="bs-code-shell" data-stagger style="--stagger: 2">
          <div class="bs-code-head">
            <div class="bs-code-tabs" role="tablist" aria-label="选择部署方式">
              <button
                v-for="(tab, idx) in DEPLOY_TABS"
                :id="`bs-deploy-tab-${tab.id}`"
                :key="tab.id"
                type="button"
                role="tab"
                class="bs-code-tab"
                :class="{ 'is-active': activeDeployId === tab.id }"
                :aria-selected="activeDeployId === tab.id"
                :aria-controls="`bs-deploy-panel-${tab.id}`"
                :tabindex="activeDeployId === tab.id ? 0 : -1"
                @click="selectDeploy(tab.id)"
                @keydown="onDeployTabKeydown($event, idx)"
              >
                {{ tab.label }}
              </button>
            </div>
            <button
              type="button"
              class="bs-copy-btn"
              :class="{ 'is-copied': copied }"
              :aria-label="copied ? '已复制' : '复制部署配置'"
              @click="copySnippet"
            >
              <svg
                v-if="!copied"
                width="14"
                height="14"
                viewBox="0 0 16 16"
                fill="none"
                aria-hidden="true"
              >
                <rect
                  x="5.5"
                  y="5.5"
                  width="7.5"
                  height="7.5"
                  rx="1.6"
                  stroke="currentColor"
                  stroke-width="1.4"
                />
                <path
                  d="M10.5 5.5V4.2C10.5 3.4 9.9 2.8 9.1 2.8H4.2C3.4 2.8 2.8 3.4 2.8 4.2V9.1C2.8 9.9 3.4 10.5 4.2 10.5H5.5"
                  stroke="currentColor"
                  stroke-width="1.4"
                  stroke-linecap="round"
                />
              </svg>
              <svg
                v-else
                width="14"
                height="14"
                viewBox="0 0 16 16"
                fill="none"
                aria-hidden="true"
              >
                <path
                  d="M3.5 8.5L6.5 11.5L12.5 5"
                  stroke="currentColor"
                  stroke-width="1.7"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                />
              </svg>
              <span>{{ copied ? '已复制' : '复制' }}</span>
            </button>
          </div>

          <div
            :id="`bs-deploy-panel-${activeDeploy.id}`"
            role="tabpanel"
            :aria-labelledby="`bs-deploy-tab-${activeDeploy.id}`"
            class="bs-code-body"
          >
            <Transition name="bs-code-fade" mode="out-in">
              <pre :key="activeDeploy.id" class="bs-pre"><code><span
                v-for="(line, li) in activeDeploy.lines"
                :key="li"
                class="bs-code-line"
              ><span
                  v-for="(tok, ti) in line"
                  :key="ti"
                  :class="`bs-tok-${tok.k}`"
                >{{ tok.t }}</span><template v-if="line.length === 1 && line[0].t === ''">&#10;</template></span></code></pre>
            </Transition>
          </div>

          <div class="bs-code-foot">
            <span class="bs-code-file">{{ activeDeploy.filename }}</span>
            <a :href="withBase(activeDeploy.docTo)" class="bs-code-doc">
              <span>{{ activeDeploy.docLabel }}</span>
              <span class="bs-arrow" aria-hidden="true">→</span>
            </a>
          </div>
        </div>
      </div>
    </section>

    <!-- ==================== 第五幕：定制日/夜板娘插画邀请卡 + 极简页脚 ==================== -->
    <section class="bs-cta-section" data-reveal aria-labelledby="bs-cta-title">
      <div class="bs-container">
        <div class="bs-invite-card" @pointermove="onCardPointerMove">
          <div class="bs-invite-copy" data-stagger style="--stagger: 1">
            <h2 id="bs-cta-title" class="bs-invite-title">
              准备好让追番记录<br />自己运转了吗？
            </h2>
            <p class="bs-invite-desc">
              离线快照、自动补发、AI 总结与 MCP 接入都已内置。从快速上手开始，几分钟配完就能安心追番。
            </p>
            <div class="bs-invite-actions">
              <a :href="withBase('/getting-started')" class="bs-btn bs-btn-primary">
                <span>开始 3 分钟配置</span>
              </a>
              <a :href="withBase('/changelog')" class="bs-btn bs-btn-secondary">
                <span>查看更新日志</span>
              </a>
            </div>
          </div>

          <div
            class="bs-invite-art"
            data-stagger
            style="--stagger: 2"
            :style="{
              '--mx': `${(mascotOffset.x * 0.55).toFixed(2)}px`,
              '--my': `${(mascotOffset.y * 0.55).toFixed(2)}px`,
            }"
          >
            <div class="bs-invite-scene">
              <img
                :src="withBase('/images/branding/mascot-invite-light.webp')"
                alt="日光窗边挥手并展示追番清单的 Bangumi-syncer 吉祥物板娘"
                class="bs-scene-img bs-scene-light"
                width="960"
                height="720"
                loading="eager"
                decoding="async"
              />
              <img
                :src="withBase('/images/branding/mascot-invite-dark.webp')"
                alt="月夜云端挥手并展示追番清单的 Bangumi-syncer 吉祥物板娘"
                class="bs-scene-img bs-scene-dark"
                width="960"
                height="720"
                loading="eager"
                decoding="async"
              />
            </div>
          </div>
        </div>
      </div>
    </section>

    <footer class="bs-footer">
      <div class="bs-container">
        <div class="bs-footer-grid">
          <div class="bs-footer-brand-col">
            <div class="bs-footer-brand">
              <img
                :src="withBase('/images/branding/logo_simple.png')"
                alt=""
                class="bs-footer-logo"
                width="22"
                height="20"
              />
              <strong>Bangumi-syncer</strong>
            </div>
            <p>把日常观看进度，安静地同步到 Bangumi。</p>
          </div>

          <nav class="bs-footer-nav" aria-label="用户文档">
            <span class="bs-footer-heading">用户文档</span>
            <a :href="withBase('/getting-started')">快速上手</a>
            <a :href="withBase('/usage/')">媒体源接入</a>
            <a :href="withBase('/config/')">配置与功能</a>
            <a :href="withBase('/troubleshooting')">常见排障</a>
          </nav>

          <nav class="bs-footer-nav" aria-label="开发者与 Agent">
            <span class="bs-footer-heading">开发者与 Agent</span>
            <a :href="withBase('/development/')">架构总览</a>
            <a :href="withBase('/development/new-driver-guide')">新增驱动</a>
            <a :href="withBase('/development/mcp')">MCP 开发</a>
            <a :href="withBase('/development/contributing')">贡献指南</a>
          </nav>
        </div>

        <div class="bs-footer-base">
          <span>MIT License © SanaeMio</span>
          <div class="bs-footer-ext">
            <a :href="withBase('/changelog')">更新日志</a>
            <a
              href="https://github.com/SanaeMio/Bangumi-syncer"
              target="_blank"
              rel="noopener noreferrer"
            >
              GitHub
            </a>
            <a href="https://bgm.tv/" target="_blank" rel="noopener noreferrer">
              Bangumi
            </a>
          </div>
        </div>
      </div>
    </footer>
  </div>
</template>

<style scoped>
/* ==========================================================================
   基础结构令牌（默认班娘粉 · 浅色模式）
   7 套原生 ACG 配色与暗色覆盖位于文末非 scoped <style> 块
   ========================================================================== */
.bs-home {
  --bs-bg: #faf5f6;
  --bs-surface: #ffffff;
  --bs-surface-soft: #f5edef;
  --bs-surface-subtle: #f8f1f3;
  --bs-ink: #2c272e;
  --bs-ink-2: #544d57;
  --bs-ink-3: #766d7a;

  --bs-brand-solid: #cc3f63;
  --bs-brand-solid-hover: #b53456;
  --bs-brand-rgb: 204, 63, 99;
  --bs-accent-rgb: 243, 162, 168;
  --bs-brand-ink: #b93656;

  --bs-ok: #2f8560;
  --bs-border: rgba(44, 39, 46, 0.09);
  --bs-border-strong: rgba(44, 39, 46, 0.15);
  --bs-border-top: rgba(255, 255, 255, 0.94);
  --bs-chrome-bg: rgba(248, 243, 244, 0.92);
  --bs-chrome-dot: rgba(44, 39, 46, 0.16);
  --bs-dock-bg: rgba(255, 255, 255, 0.84);
  --bs-spot-alpha: 0.085;

  --bs-brand-shadow:
    0 10px 26px -8px rgba(var(--bs-brand-rgb), 0.42),
    0 2px 6px rgba(var(--bs-brand-rgb), 0.16);
  --bs-brand-soft: rgba(var(--bs-accent-rgb), 0.2);
  --bs-orb-a-alpha: 0.34;
  --bs-orb-b-alpha: 0.14;
  --bs-showcase-glow: rgba(var(--bs-accent-rgb), 0.26);
  --bs-ribbon-color: rgba(var(--bs-brand-rgb), 0.18);
  --bs-orbit-color: rgba(var(--bs-brand-rgb), 0.34);
  --bs-invite-bg: linear-gradient(
    140deg,
    #ffffff 0%,
    rgba(var(--bs-accent-rgb), 0.12) 60%,
    rgba(var(--bs-accent-rgb), 0.22) 100%
  );
  --bs-halo-alpha: 0.34;

  --bs-shadow-card: 0 1px 2px rgba(44, 39, 46, 0.04), 0 14px 36px -16px rgba(44, 39, 46, 0.12);
  --bs-shadow-stage:
    0 2px 6px rgba(44, 39, 46, 0.05),
    0 30px 68px -24px rgba(44, 39, 46, 0.22),
    0 12px 38px -18px rgba(var(--bs-brand-rgb), 0.16);

  --bs-code-bg: #1a1c24;
  --bs-code-bar: #222530;
  --bs-code-line: rgba(255, 255, 255, 0.09);
  --bs-code-ink: #e8e4ec;
  --bs-code-muted: #9a93a2;

  --bs-ease-out: cubic-bezier(0.22, 1, 0.36, 1);
  --bs-ease-expo: cubic-bezier(0.16, 1, 0.3, 1);
  --bs-ease-spring: cubic-bezier(0.32, 1.25, 0.58, 1);

  --bs-sans: var(
    --vp-font-family-base,
    -apple-system,
    BlinkMacSystemFont,
    'PingFang SC',
    'HarmonyOS Sans SC',
    'Microsoft YaHei',
    sans-serif
  );
  --bs-mono: var(
    --vp-font-family-mono,
    ui-monospace,
    SFMono-Regular,
    Menlo,
    Monaco,
    Consolas,
    monospace
  );

  background-color: var(--bs-bg);
  color: var(--bs-ink);
  font-family: var(--bs-sans);
  line-height: 1.65;
  overflow-x: clip;
  width: 100%;
  -webkit-font-smoothing: antialiased;
  transition: background-color 0.45s var(--bs-ease-out);
}

.bs-home *,
.bs-home *::before,
.bs-home *::after {
  box-sizing: border-box;
}

.bs-home :is(a, button):focus-visible {
  outline: 2px solid var(--bs-brand-solid);
  outline-offset: 2px;
}

.bs-sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.bs-container {
  width: 100%;
  max-width: 1120px;
  margin-inline: auto;
  padding-inline: clamp(1.25rem, 4vw, 2.25rem);
}

/* 编排式入场动画 + 滚动错层浮现 */
.bs-hero-anim {
  animation: bs-hero-rise 0.78s var(--bs-ease-expo) var(--delay, 0ms) both;
}

@keyframes bs-hero-rise {
  from {
    opacity: 0;
    transform: translateY(18px) scale(0.985);
  }
  to {
    opacity: 1;
    transform: translateY(0) scale(1);
  }
}

[data-reveal] {
  opacity: 0;
  transform: translateY(22px);
  transition:
    opacity 0.72s var(--bs-ease-out),
    transform 0.72s var(--bs-ease-out);
}

[data-reveal].is-revealed {
  opacity: 1;
  transform: translateY(0);
}

[data-reveal] [data-stagger] {
  opacity: 0;
  transform: translateY(16px);
  transition:
    opacity 0.65s var(--bs-ease-out) calc(var(--stagger, 0) * 80ms),
    transform 0.65s var(--bs-ease-out) calc(var(--stagger, 0) * 80ms);
}

[data-reveal].is-revealed [data-stagger] {
  opacity: 1;
  transform: translateY(0);
}

/* 通用箭头微位移 */
.bs-arrow,
.bs-ext-arrow {
  display: inline-block;
  transition: transform 0.24s var(--bs-ease-out);
}

.bs-text-link:hover .bs-arrow,
.bs-pill-link:hover .bs-arrow,
.bs-code-doc:hover .bs-arrow {
  transform: translateX(3px);
}

.bs-hero-ext:hover .bs-ext-arrow {
  transform: translate(2px, -2px);
}

/* ==========================================================================
   第一幕：编辑感分栏 Hero + 透明板娘舞台 + 交叉淡入展示台
   ========================================================================== */
.bs-hero {
  position: relative;
  padding-top: clamp(1.7rem, 3.2vw, 2.55rem);
  padding-bottom: clamp(3rem, 5.5vw, 4.75rem);
  overflow: hidden;
}

/* 真实柔和光晕球：随主题色平滑过渡 */
.bs-hero-atmosphere {
  position: absolute;
  inset: 0;
  overflow: hidden;
  pointer-events: none;
  z-index: 0;
}

.bs-orb {
  position: absolute;
  border-radius: 50%;
  filter: blur(92px);
  will-change: transform;
  transition:
    background-color 0.65s var(--bs-ease-out),
    opacity 0.65s var(--bs-ease-out);
}

.bs-orb-a {
  top: -150px;
  left: calc(50% - 240px);
  width: min(640px, 85vw);
  height: min(440px, 60vw);
  background-color: rgba(var(--bs-accent-rgb), var(--bs-orb-a-alpha));
  animation: bs-orb-drift-a 16s ease-in-out infinite alternate;
}

.bs-orb-b {
  top: -90px;
  left: calc(50% + 40px);
  width: min(500px, 72vw);
  height: min(400px, 55vw);
  background-color: rgba(var(--bs-brand-rgb), var(--bs-orb-b-alpha));
  animation: bs-orb-drift-b 19s ease-in-out infinite alternate;
}

@keyframes bs-orb-drift-a {
  from {
    transform: translate(-18px, 0) scale(1);
  }
  to {
    transform: translate(26px, 22px) scale(1.06);
  }
}

@keyframes bs-orb-drift-b {
  from {
    transform: translate(18px, -10px) scale(1.04);
  }
  to {
    transform: translate(-24px, 24px) scale(0.96);
  }
}

/* 丝光波纹 + 流光束 */
.bs-hero-ribbons {
  position: absolute;
  top: 22px;
  left: 50%;
  width: min(1440px, 118vw);
  height: 380px;
  transform: translateX(-50%);
  color: var(--bs-ribbon-color);
  pointer-events: none;
  z-index: 0;
  transition: color 0.55s var(--bs-ease-out);
}

.bs-ribbon-beam {
  stroke-dasharray: 160 1700;
  stroke-dashoffset: 1860;
  opacity: 0.42;
  animation: bs-ribbon-sweep 11s linear infinite;
  transition: stroke 0.55s var(--bs-ease-out);
}

@keyframes bs-ribbon-sweep {
  from {
    stroke-dashoffset: 1860;
  }
  to {
    stroke-dashoffset: 0;
  }
}

.bs-hero-inner {
  position: relative;
  z-index: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
}

/* 上半区：分栏编辑构图 */
.bs-hero-top {
  width: 100%;
  max-width: 1040px;
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr);
  align-items: center;
  gap: clamp(1.5rem, 4vw, 3rem);
}

.bs-hero-copy {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  text-align: left;
}

/* 无方框、无背景色的纯净品牌签名 */
.bs-brand-lockup {
  display: inline-flex;
  align-items: center;
  gap: 0.62rem;
  margin-bottom: 1.05rem;
}

.bs-brand-logo {
  display: block;
  width: 30px;
  height: auto;
  background: transparent;
  border: 0;
  box-shadow: none;
  filter: drop-shadow(0 4px 12px rgba(var(--bs-brand-rgb), 0.22));
  transition:
    transform 0.42s var(--bs-ease-spring),
    filter 0.42s var(--bs-ease-out);
}

.bs-brand-lockup:hover .bs-brand-logo {
  transform: rotate(-8deg) scale(1.08);
}

.bs-brand-word {
  font-size: 1rem;
  font-weight: 700;
  letter-spacing: -0.018em;
  color: var(--bs-ink);
}

.bs-hero-title {
  margin: 0;
  font-size: clamp(2.25rem, 4.6vw, 3.85rem);
  font-weight: 800;
  line-height: 1.14;
  letter-spacing: -0.04em;
  color: var(--bs-ink);
}

.bs-phrase {
  display: inline-block;
}

.bs-hero-subtitle {
  margin: 0.95rem 0 0;
  max-width: 520px;
  font-size: clamp(0.98rem, 1.4vw, 1.1rem);
  line-height: 1.72;
  color: var(--bs-ink-2);
}

.bs-hero-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.85rem;
  margin-top: 1.55rem;
}

.bs-hero-whisper {
  margin: 1.1rem 0 0;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.3rem 0.55rem;
  font-size: 0.82rem;
  color: var(--bs-ink-3);
  letter-spacing: 0.01em;
}

.bs-hero-whisper i {
  font-style: normal;
  opacity: 0.55;
}

/* 胶囊按钮：斜向高光掠影 + 弹簧按压反馈 */
.bs-btn {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.4rem;
  min-height: 44px;
  padding: 0 1.6rem;
  border-radius: 999px;
  font-size: 0.94rem;
  font-weight: 600;
  text-decoration: none;
  white-space: nowrap;
  cursor: pointer;
  overflow: hidden;
}

.bs-btn-primary {
  background-color: var(--bs-brand-solid);
  color: #ffffff;
  border: 1px solid rgba(0, 0, 0, 0.06);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.28),
    var(--bs-brand-shadow);
}

.bs-btn-primary::after {
  content: '';
  position: absolute;
  inset: 0;
  background: linear-gradient(
    115deg,
    transparent 20%,
    rgba(255, 255, 255, 0.28) 50%,
    transparent 80%
  );
  transform: translateX(-120%);
  transition: transform 0.65s var(--bs-ease-out);
  pointer-events: none;
}

.bs-btn-primary:hover::after {
  transform: translateX(120%);
}

.bs-btn-primary:hover {
  background-color: var(--bs-brand-solid-hover);
  color: #ffffff;
}

.bs-btn:active {
  transform: translateY(0) scale(0.975);
}

.bs-btn-secondary {
  background-color: var(--bs-surface);
  color: var(--bs-ink);
  border: 1px solid var(--bs-border-strong);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04);
}

.bs-btn-secondary:hover {
  background-color: var(--bs-surface-soft);
  color: var(--bs-ink);
}

.bs-hero-ext {
  display: inline-flex;
  align-items: center;
  gap: 0.28rem;
  padding: 0.5rem 0.65rem;
  font-size: 0.9rem;
  font-weight: 500;
  color: var(--bs-ink-2);
  text-decoration: none;
}

.bs-hero-ext:hover {
  color: var(--bs-brand-ink);
}

/* 右侧透明板娘三层视差舞台 */
.bs-hero-mascot-stage {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 280px;
  padding-block: 0.25rem;
  user-select: none;
}

.bs-mascot-halo {
  position: absolute;
  width: min(270px, 78%);
  aspect-ratio: 1;
  border-radius: 50%;
  background-color: rgba(var(--bs-accent-rgb), var(--bs-halo-alpha));
  filter: blur(42px);
  transform: translate3d(calc(var(--mx, 0px) * -0.75), calc(var(--my, 0px) * -0.75), 0);
  transition: background-color 0.65s var(--bs-ease-out);
  pointer-events: none;
}

.bs-mascot-orbit {
  position: absolute;
  width: min(332px, 94%);
  height: auto;
  color: var(--bs-orbit-color);
  transform: translate3d(calc(var(--mx, 0px) * -0.35), calc(var(--my, 0px) * -0.35), 0);
  transition: color 0.6s var(--bs-ease-out);
  pointer-events: none;
  animation: bs-orbit-spin 44s linear infinite;
}

@keyframes bs-orbit-spin {
  from {
    rotate: 0deg;
  }
  to {
    rotate: 360deg;
  }
}

.bs-sparkle {
  position: absolute;
  color: var(--bs-brand-solid);
  pointer-events: none;
  opacity: 0.35;
  animation: bs-twinkle 4.2s ease-in-out infinite;
  transition: color 0.55s var(--bs-ease-out);
}

.bs-sparkle-1 {
  width: 15px;
  top: 14%;
  right: 11%;
  animation-delay: 0s;
}

.bs-sparkle-2 {
  width: 11px;
  top: 28%;
  left: 8%;
  animation-delay: 1.4s;
}

.bs-sparkle-3 {
  width: 12px;
  bottom: 18%;
  right: 7%;
  animation-delay: 2.7s;
}

@keyframes bs-twinkle {
  0%,
  100% {
    opacity: 0.22;
    transform: scale(0.84);
  }
  50% {
    opacity: 0.68;
    transform: scale(1.12);
  }
}

.bs-mascot-float-wrap {
  position: relative;
  z-index: 1;
  width: 100%;
  display: flex;
  justify-content: center;
  transform: translate3d(var(--mx, 0px), var(--my, 0px), 0);
  will-change: transform;
}

.bs-mascot-hero {
  display: block;
  width: min(296px, 84%);
  height: auto;
  filter: drop-shadow(0 18px 28px rgba(44, 39, 46, 0.14));
  animation: bs-float 5.8s ease-in-out infinite;
}

@keyframes bs-float {
  0%,
  100% {
    transform: translateY(0);
  }
  50% {
    transform: translateY(-9px);
  }
}

/* 真实控制台交叉淡入悬浮展示台 */
.bs-showcase-wrap {
  position: relative;
  width: 100%;
  max-width: 1040px;
  margin-top: clamp(1.5rem, 2.7vw, 2.15rem);
  display: flex;
  flex-direction: column;
  align-items: center;
}

.bs-showcase-glow {
  position: absolute;
  inset: -12px 10% auto;
  height: 62%;
  border-radius: 50%;
  background-color: var(--bs-showcase-glow);
  filter: blur(56px);
  pointer-events: none;
  z-index: 0;
  transition: background-color 0.65s var(--bs-ease-out);
}

.bs-showcase-frame {
  position: relative;
  z-index: 1;
  width: 100%;
  margin: 0;
  border-radius: 22px;
  background-color: var(--bs-surface);
  border: 1px solid var(--bs-border);
  box-shadow:
    inset 0 1px 0 var(--bs-border-top),
    var(--bs-shadow-stage);
  overflow: hidden;
  transition: box-shadow 0.5s var(--bs-ease-out);
}

.bs-window-chrome {
  display: grid;
  grid-template-columns: 64px 1fr 64px;
  align-items: center;
  height: 38px;
  padding-inline: 16px;
  background-color: var(--bs-chrome-bg);
  border-bottom: 1px solid var(--bs-border);
}

.bs-window-dots {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}

.bs-window-dots i {
  display: block;
  width: 10px;
  height: 10px;
  border-radius: 999px;
  background-color: var(--bs-chrome-dot);
}

.bs-window-bar-wrap {
  display: flex;
  justify-content: center;
  overflow: hidden;
}

.bs-window-bar {
  display: inline-block;
  font-family: var(--bs-mono);
  font-size: 0.72rem;
  color: var(--bs-ink-3);
  text-align: center;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.bs-window-spacer {
  display: block;
}

.bs-window-screen {
  position: relative;
  width: 100%;
  aspect-ratio: 12 / 7;
  line-height: 0;
  background-color: var(--bs-surface);
  overflow: hidden;
}

.bs-shot-layer {
  position: absolute;
  inset: 0;
  opacity: 0;
  transform: scale(1.014);
  pointer-events: none;
  z-index: 0;
  transition:
    opacity 0.42s var(--bs-ease-out),
    transform 0.52s var(--bs-ease-out);
}

.bs-shot-layer.is-active {
  opacity: 1;
  transform: scale(1);
  pointer-events: auto;
  z-index: 1;
}

.bs-shot {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
  object-position: top left;
}

.bs-shot-dark {
  display: none;
}

/* 轻磨砂悬浮控制底座（带滑动胶囊指示器与主题名微标签） */
.bs-showcase-dock {
  position: relative;
  z-index: 2;
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 0.65rem 0.9rem;
  margin-top: 1.15rem;
  padding: 6px 14px 6px 6px;
  border-radius: 999px;
  background-color: var(--bs-dock-bg);
  border: 1px solid var(--bs-border);
  box-shadow: var(--bs-shadow-card);
  -webkit-backdrop-filter: blur(16px) saturate(160%);
  backdrop-filter: blur(16px) saturate(160%);
}

.bs-dock-screens {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.bs-dock-indicator {
  position: absolute;
  top: 0;
  left: 0;
  height: 100%;
  border-radius: 999px;
  background-color: var(--bs-surface);
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.09);
  opacity: 0;
  pointer-events: none;
  z-index: 0;
  transition:
    transform 0.38s var(--bs-ease-spring),
    width 0.34s var(--bs-ease-out),
    opacity 0.2s ease;
}

.bs-dock-indicator.is-ready {
  opacity: 1;
}

.bs-dock-tab {
  position: relative;
  z-index: 1;
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--bs-ink-2);
  font-family: var(--bs-sans);
  font-size: 0.82rem;
  font-weight: 500;
  padding: 0.42rem 0.92rem;
  border-radius: 999px;
  cursor: pointer;
  white-space: nowrap;
}

.bs-dock-tab:hover {
  color: var(--bs-ink);
}

.bs-dock-tab.is-active {
  color: var(--bs-ink);
  font-weight: 600;
}

.bs-dock-sep {
  width: 1px;
  height: 18px;
  background-color: var(--bs-border-strong);
}

.bs-dock-theme-group {
  display: inline-flex;
  align-items: center;
  gap: 0.6rem;
}

.bs-dock-colors {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding-inline: 2px;
}

.bs-swatch {
  appearance: none;
  position: relative;
  width: 18px;
  height: 18px;
  padding: 0;
  border-radius: 999px;
  border: 1px solid rgba(0, 0, 0, 0.14);
  background-color: var(--swatch);
  cursor: pointer;
}

.bs-swatch:hover {
  transform: scale(1.16);
}

.bs-swatch.is-active {
  transform: scale(1.08);
  box-shadow:
    0 0 0 2px var(--bs-surface),
    0 0 0 3.7px var(--swatch);
}

.bs-accent-label-wrap {
  display: inline-flex;
  align-items: center;
  min-width: 3.9em;
  overflow: hidden;
}

.bs-accent-label {
  display: inline-block;
  font-size: 0.76rem;
  font-weight: 600;
  color: var(--bs-ink-2);
  white-space: nowrap;
}

/* ==========================================================================
   Vue 过渡动画定义
   ========================================================================== */
.bs-url-slide-enter-active,
.bs-url-slide-leave-active {
  transition:
    opacity 0.18s ease,
    transform 0.22s var(--bs-ease-out);
}

.bs-url-slide-enter-from {
  opacity: 0;
  transform: translateY(6px);
}

.bs-url-slide-leave-to {
  opacity: 0;
  transform: translateY(-6px);
}

.bs-panel-swap-enter-active {
  transition:
    opacity 0.28s var(--bs-ease-out),
    transform 0.32s var(--bs-ease-out);
}

.bs-panel-swap-leave-active {
  transition:
    opacity 0.16s ease,
    transform 0.18s ease;
}

.bs-panel-swap-enter-from {
  opacity: 0;
  transform: translateY(9px);
}

.bs-panel-swap-leave-to {
  opacity: 0;
  transform: translateY(-6px);
}

.bs-code-fade-enter-active {
  transition:
    opacity 0.24s var(--bs-ease-out),
    transform 0.28s var(--bs-ease-out);
}

.bs-code-fade-leave-active {
  transition: opacity 0.14s ease;
}

.bs-code-fade-enter-from {
  opacity: 0;
  transform: translateY(5px);
}

.bs-code-fade-leave-to {
  opacity: 0;
}

/* ==========================================================================
   通用章节与表面柔光卡片
   ========================================================================== */
.bs-section {
  padding-block: clamp(3.5rem, 6.5vw, 5.5rem);
}

.bs-section-tight {
  padding-top: clamp(1rem, 2vw, 1.5rem);
}

.bs-head-center {
  text-align: center;
  max-width: 620px;
  margin-inline: auto;
  margin-bottom: clamp(1.85rem, 3.2vw, 2.5rem);
}

.bs-section-title {
  margin: 0;
  font-size: clamp(1.75rem, 3.2vw, 2.45rem);
  font-weight: 800;
  line-height: 1.22;
  letter-spacing: -0.028em;
  color: var(--bs-ink);
}

.bs-section-desc {
  margin: 0.85rem 0 0;
  font-size: 1rem;
  line-height: 1.7;
  color: var(--bs-ink-2);
}

.bs-surface-card {
  position: relative;
  background-color: var(--bs-surface);
  border: 1px solid var(--bs-border);
  border-radius: 24px;
  box-shadow:
    inset 0 1px 0 var(--bs-border-top),
    var(--bs-shadow-card);
  overflow: hidden;
  transition:
    border-color 0.3s ease,
    box-shadow 0.35s var(--bs-ease-out);
}

.bs-surface-card::before {
  content: '';
  position: absolute;
  inset: 0;
  background: radial-gradient(
    420px circle at var(--spot-x, 50%) var(--spot-y, 0%),
    rgba(var(--bs-accent-rgb), var(--bs-spot-alpha)),
    transparent 62%
  );
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.35s ease;
  z-index: 0;
}

.bs-surface-card > * {
  position: relative;
  z-index: 1;
}

@media (hover: hover) and (pointer: fine) {
  .bs-surface-card:hover::before {
    opacity: 1;
  }
}

.bs-card-title {
  margin: 0;
  font-size: clamp(1.25rem, 2vw, 1.48rem);
  font-weight: 700;
  line-height: 1.32;
  letter-spacing: -0.02em;
  color: var(--bs-ink);
}

.bs-card-desc {
  margin: 0.65rem 0 0;
  font-size: 0.95rem;
  line-height: 1.7;
  color: var(--bs-ink-2);
}

.bs-text-link {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-size: 0.9rem;
  font-weight: 600;
  color: var(--bs-brand-ink);
  text-decoration: none;
  white-space: nowrap;
}

.bs-text-link:hover {
  text-decoration: underline;
  text-underline-offset: 4px;
}

/* ==========================================================================
   第二幕：全媒体库无感接入
   ========================================================================== */
.bs-pill-bar-wrap {
  display: flex;
  justify-content: center;
  margin-bottom: 1.5rem;
}

.bs-pill-bar {
  display: inline-flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 4px;
  padding: 5px;
  border-radius: 999px;
  background-color: var(--bs-surface-soft);
  border: 1px solid var(--bs-border);
}

.bs-pill-tab {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--bs-ink-2);
  font-family: var(--bs-sans);
  font-size: 0.88rem;
  font-weight: 500;
  line-height: 1;
  padding: 0.6rem 1.05rem;
  border-radius: 999px;
  cursor: pointer;
  white-space: nowrap;
}

.bs-pill-tab:hover {
  color: var(--bs-ink);
}

.bs-pill-tab.is-active {
  background-color: var(--bs-surface);
  color: var(--bs-ink);
  font-weight: 600;
  box-shadow:
    0 1px 2px rgba(0, 0, 0, 0.06),
    0 4px 12px -4px rgba(0, 0, 0, 0.08);
}

.bs-media-shell {
  min-height: 290px;
  display: flex;
  align-items: center;
}

.bs-media-card {
  width: 100%;
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.95fr);
  gap: clamp(1.75rem, 4vw, 3.5rem);
  padding: clamp(1.75rem, 3.6vw, 2.75rem);
  align-items: center;
}

.bs-media-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.7rem;
}

.bs-trigger-label {
  display: inline-flex;
  align-items: center;
  font-size: 0.76rem;
  font-weight: 600;
  color: var(--bs-brand-ink);
  background-color: var(--bs-brand-soft);
  padding: 0.24rem 0.68rem;
  border-radius: 999px;
}

.bs-media-desc {
  margin: 0.9rem 0 0;
  font-size: 0.98rem;
  line-height: 1.75;
  color: var(--bs-ink-2);
  max-width: 500px;
}

.bs-media-links {
  display: flex;
  flex-wrap: wrap;
  gap: 0.65rem;
  margin-top: 1.5rem;
}

.bs-pill-link {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.5rem 1.05rem;
  border-radius: 999px;
  background-color: var(--bs-surface-subtle);
  border: 1px solid var(--bs-border);
  font-size: 0.87rem;
  font-weight: 600;
  color: var(--bs-ink);
  text-decoration: none;
}

.bs-pill-link:hover {
  border-color: var(--bs-brand-solid);
  color: var(--bs-brand-ink);
}

.bs-media-right {
  margin: 0;
  display: flex;
  flex-direction: column;
}

.bs-status-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-block: 0.8rem;
  border-bottom: 1px solid var(--bs-border);
}

.bs-status-row dt {
  font-size: 0.92rem;
  font-weight: 500;
  color: var(--bs-ink);
}

.bs-status-row dd {
  margin: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: 999px;
}

.bs-status-row dd.is-yes {
  color: var(--bs-ok);
  background-color: rgba(47, 133, 96, 0.12);
}

.bs-status-row dd.is-no {
  color: var(--bs-ink-3);
}

.bs-dash {
  display: block;
  width: 11px;
  height: 1.6px;
  border-radius: 99px;
  background-color: currentColor;
  opacity: 0.55;
}

.bs-path-row {
  padding-top: 0.95rem;
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
}

.bs-path-row dt {
  font-size: 0.78rem;
  color: var(--bs-ink-3);
}

.bs-path-row dd {
  margin: 0;
  font-family: var(--bs-mono);
  font-size: 0.82rem;
  color: var(--bs-ink);
  word-break: break-word;
}

/* ==========================================================================
   第三幕：三张旗舰能力画廊卡
   ========================================================================== */
.bs-flagship-card {
  display: grid;
  grid-template-columns: minmax(0, 0.92fr) minmax(0, 1.08fr);
  gap: clamp(1.75rem, 4vw, 3.5rem);
  padding: clamp(1.75rem, 3.6vw, 2.75rem);
  align-items: center;
}

.bs-flagship-copy .bs-text-link {
  margin-top: 1.35rem;
}

.bs-track-stage {
  position: relative;
  padding-left: 0.25rem;
}

.bs-track-line {
  position: absolute;
  left: 19px;
  top: 22px;
  bottom: 22px;
  width: 2px;
  border-radius: 99px;
  background-color: var(--bs-border);
  overflow: hidden;
}

.bs-track-pulse {
  display: block;
  width: 100%;
  height: 44%;
  background: linear-gradient(
    to bottom,
    transparent 0%,
    var(--bs-brand-solid) 50%,
    transparent 100%
  );
  opacity: 0.75;
  animation: bs-track-flow 3.6s cubic-bezier(0.45, 0, 0.55, 1) infinite;
}

@keyframes bs-track-flow {
  0% {
    transform: translateY(-100%);
  }
  100% {
    transform: translateY(260%);
  }
}

.bs-track-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.85rem;
}

.bs-track-node {
  position: relative;
  display: flex;
  align-items: center;
  gap: 1rem;
  z-index: 1;
  transition: transform 0.25s var(--bs-ease-out);
}

.bs-track-node:hover {
  transform: translateX(4px);
}

.bs-node-num {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border-radius: 999px;
  background-color: var(--bs-surface);
  border: 1px solid var(--bs-border-strong);
  font-family: var(--bs-mono);
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--bs-brand-ink);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);
  animation: bs-node-pulse 3.6s ease-in-out infinite;
  animation-delay: calc(var(--node-idx, 0) * 0.55s);
  transition:
    background-color 0.25s ease,
    border-color 0.25s ease,
    color 0.25s ease;
}

.bs-track-node:hover .bs-node-num {
  background-color: var(--bs-brand-solid);
  border-color: var(--bs-brand-solid);
  color: #ffffff;
}

@keyframes bs-node-pulse {
  0%,
  18%,
  100% {
    border-color: var(--bs-border-strong);
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);
  }
  9% {
    border-color: var(--bs-brand-solid);
    box-shadow: 0 0 0 4px rgba(var(--bs-accent-rgb), 0.28);
  }
}

.bs-node-text {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.25rem 0.65rem;
}

.bs-node-text strong {
  font-size: 0.94rem;
  font-weight: 600;
  color: var(--bs-ink);
}

.bs-node-text span {
  font-size: 0.85rem;
  color: var(--bs-ink-3);
}

.bs-gallery-split {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1.5rem;
  margin-top: 1.5rem;
}

.bs-split-card {
  display: flex;
  flex-direction: column;
  padding: clamp(1.65rem, 3vw, 2.35rem);
}

/* 弹簧滑动分段切换器 */
.bs-toggle-bar {
  position: relative;
  display: grid;
  grid-template-columns: 1fr 1fr;
  align-self: flex-start;
  padding: 4px;
  margin-top: 1.35rem;
  border-radius: 999px;
  background-color: var(--bs-surface-soft);
  border: 1px solid var(--bs-border);
}

.bs-toggle-thumb {
  position: absolute;
  top: 4px;
  left: 4px;
  width: calc(50% - 4px);
  height: calc(100% - 8px);
  border-radius: 999px;
  background-color: var(--bs-surface);
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.09);
  pointer-events: none;
  z-index: 0;
  transform: translateX(0%);
  transition: transform 0.34s var(--bs-ease-spring);
}

.bs-toggle-thumb.is-offline {
  transform: translateX(100%);
}

.bs-toggle-btn {
  position: relative;
  z-index: 1;
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--bs-ink-2);
  font-family: var(--bs-sans);
  font-size: 0.83rem;
  font-weight: 500;
  padding: 0.44rem 1rem;
  border-radius: 999px;
  cursor: pointer;
  white-space: nowrap;
}

.bs-toggle-btn.is-active {
  color: var(--bs-ink);
  font-weight: 600;
}

.bs-res-list {
  list-style: none;
  margin: 1.4rem 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 1rem;
  flex: 1;
}

.bs-res-item {
  display: flex;
  align-items: flex-start;
  gap: 0.85rem;
  animation: bs-item-glide 0.4s var(--bs-ease-out) calc(var(--item-i, 0) * 60ms) both;
}

@keyframes bs-item-glide {
  from {
    opacity: 0;
    transform: translateY(8px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

.bs-res-dot {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  margin-top: 2px;
  border-radius: 999px;
  font-family: var(--bs-mono);
  font-size: 0.72rem;
  font-weight: 600;
}

.bs-res-dot.is-online {
  color: var(--bs-ok);
  background-color: rgba(47, 133, 96, 0.14);
}

.bs-res-dot.is-offline {
  color: var(--bs-brand-ink);
  background-color: var(--bs-brand-soft);
}

.bs-res-item strong {
  display: block;
  font-size: 0.92rem;
  font-weight: 600;
  color: var(--bs-ink);
}

.bs-res-item p {
  margin: 0.15rem 0 0;
  font-size: 0.86rem;
  line-height: 1.6;
  color: var(--bs-ink-2);
}

.bs-card-foot-links {
  display: flex;
  flex-wrap: wrap;
  gap: 1.25rem;
  margin-top: 1.5rem;
  padding-top: 1.15rem;
  border-top: 1px solid var(--bs-border);
}

.bs-clean-list {
  list-style: none;
  margin: 1.35rem 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  flex: 1;
}

.bs-clean-row {
  padding-block: 1rem;
  border-top: 1px solid var(--bs-border);
}

.bs-clean-row:first-child {
  border-top: 0;
  padding-top: 0.25rem;
}

.bs-clean-row-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.75rem;
}

.bs-clean-row-head strong {
  font-size: 0.95rem;
  font-weight: 600;
  color: var(--bs-ink);
}

.bs-row-link {
  font-size: 0.84rem;
}

.bs-clean-row p {
  margin: 0.35rem 0 0;
  font-size: 0.87rem;
  line-height: 1.65;
  color: var(--bs-ink-2);
}

/* ==========================================================================
   第四幕：三步跑起来 + 深炭语法着色部署卡
   ========================================================================== */
.bs-qs-grid {
  display: grid;
  grid-template-columns: minmax(0, 0.88fr) minmax(0, 1.12fr);
  gap: clamp(2rem, 4.5vw, 3.75rem);
  align-items: start;
}

.bs-qs-desc {
  margin-bottom: 1.75rem;
}

.bs-qs-steps {
  list-style: none;
  margin: 0 0 1.6rem;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 1.3rem;
}

.bs-qs-steps li {
  display: flex;
  align-items: flex-start;
  gap: 1rem;
  transition: transform 0.24s var(--bs-ease-out);
}

.bs-qs-steps li:hover {
  transform: translateX(3px);
}

.bs-step-idx {
  flex: 0 0 auto;
  font-family: var(--bs-mono);
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--bs-brand-ink);
  padding-top: 0.2rem;
  transition: transform 0.24s var(--bs-ease-spring);
}

.bs-qs-steps li:hover .bs-step-idx {
  transform: scale(1.1);
}

.bs-qs-steps h3 {
  margin: 0;
  font-size: 1rem;
  font-weight: 700;
  color: var(--bs-ink);
}

.bs-qs-steps p {
  margin: 0.25rem 0 0;
  font-size: 0.9rem;
  line-height: 1.65;
  color: var(--bs-ink-2);
}

.bs-qs-steps code {
  font-family: var(--bs-mono);
  font-size: 0.82rem;
  padding: 0.1rem 0.36rem;
  border-radius: 6px;
  background-color: var(--bs-surface-soft);
  color: var(--bs-ink);
}

.bs-code-shell {
  border-radius: 22px;
  background-color: var(--bs-code-bg);
  border: 1px solid var(--bs-code-line);
  box-shadow:
    0 2px 6px rgba(0, 0, 0, 0.12),
    0 24px 48px -20px rgba(0, 0, 0, 0.34);
  overflow: hidden;
}

.bs-code-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  padding: 0.7rem 0.95rem;
  background-color: var(--bs-code-bar);
  border-bottom: 1px solid var(--bs-code-line);
}

.bs-code-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.bs-code-tab {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--bs-code-muted);
  font-family: var(--bs-sans);
  font-size: 0.82rem;
  font-weight: 500;
  padding: 0.36rem 0.8rem;
  border-radius: 999px;
  cursor: pointer;
  white-space: nowrap;
}

.bs-code-tab:hover {
  color: var(--bs-code-ink);
}

.bs-code-tab.is-active {
  background-color: rgba(255, 255, 255, 0.12);
  color: #ffffff;
  font-weight: 600;
}

.bs-copy-btn {
  appearance: none;
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  border: 1px solid var(--bs-code-line);
  background: rgba(255, 255, 255, 0.05);
  color: var(--bs-code-ink);
  font-family: var(--bs-sans);
  font-size: 0.78rem;
  font-weight: 500;
  padding: 0.34rem 0.78rem;
  border-radius: 999px;
  cursor: pointer;
  white-space: nowrap;
}

.bs-copy-btn:hover {
  background: rgba(255, 255, 255, 0.11);
}

.bs-copy-btn.is-copied {
  color: #7ee2b8;
  border-color: rgba(126, 226, 184, 0.35);
  animation: bs-copy-pop 0.32s var(--bs-ease-spring);
}

@keyframes bs-copy-pop {
  0% {
    transform: scale(0.94);
  }
  60% {
    transform: scale(1.06);
  }
  100% {
    transform: scale(1);
  }
}

.bs-code-body {
  padding: 1.25rem 1.35rem;
  overflow-x: auto;
  min-height: 220px;
}

.bs-pre {
  margin: 0;
  font-family: var(--bs-mono);
  font-size: 0.82rem;
  line-height: 1.72;
  color: var(--bs-code-ink);
  background: transparent;
}

.bs-code-line {
  display: block;
  white-space: pre;
}

.bs-tok-comment {
  color: #7d8594;
}

.bs-tok-key {
  color: #f29ab0;
}

.bs-tok-val {
  color: #dce1ec;
}

.bs-tok-str {
  color: #9be0b5;
}

.bs-tok-cmd {
  color: #f5c28d;
}

.bs-code-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 0.75rem 1.35rem;
  border-top: 1px solid var(--bs-code-line);
  font-size: 0.8rem;
}

.bs-code-file {
  font-family: var(--bs-mono);
  color: var(--bs-code-muted);
}

.bs-code-doc {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  color: #f2a2b6;
  font-weight: 500;
  text-decoration: none;
  white-space: nowrap;
}

.bs-code-doc:hover {
  text-decoration: underline;
  text-underline-offset: 3px;
}

/* ==========================================================================
   第五幕：定制日/夜双场景板娘插画邀请卡 + 极简双栏页脚
   ========================================================================== */
.bs-cta-section {
  padding-top: clamp(1rem, 2.5vw, 2rem);
  padding-bottom: clamp(3.5rem, 6.5vw, 5rem);
}

.bs-invite-card {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 0.95fr);
  gap: clamp(1.75rem, 4vw, 3rem);
  align-items: center;
  padding: clamp(2rem, 4vw, 3.25rem);
  border-radius: 28px;
  background: var(--bs-invite-bg);
  border: 1px solid var(--bs-border);
  box-shadow:
    inset 0 1px 0 var(--bs-border-top),
    var(--bs-shadow-card);
  overflow: hidden;
}

.bs-invite-card::before {
  content: '';
  position: absolute;
  inset: 0;
  background: radial-gradient(
    480px circle at var(--spot-x, 50%) var(--spot-y, 50%),
    rgba(var(--bs-accent-rgb), var(--bs-spot-alpha)),
    transparent 65%
  );
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.35s ease;
  z-index: 0;
}

.bs-invite-card > * {
  position: relative;
  z-index: 1;
}

@media (hover: hover) and (pointer: fine) {
  .bs-invite-card:hover::before {
    opacity: 1;
  }
}

.bs-invite-title {
  margin: 0;
  font-size: clamp(1.75rem, 3.2vw, 2.45rem);
  font-weight: 800;
  line-height: 1.24;
  letter-spacing: -0.03em;
  color: var(--bs-ink);
}

.bs-invite-desc {
  margin: 1rem 0 0;
  max-width: 440px;
  font-size: 0.98rem;
  line-height: 1.72;
  color: var(--bs-ink-2);
}

.bs-invite-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.85rem;
  margin-top: 1.85rem;
}

.bs-invite-art {
  display: flex;
  align-items: center;
  justify-content: center;
}

.bs-invite-scene {
  position: relative;
  width: 100%;
  max-width: 460px;
  aspect-ratio: 4 / 3;
  border-radius: 22px;
  overflow: hidden;
  border: 1px solid var(--bs-border);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.35),
    0 20px 44px -18px rgba(44, 39, 46, 0.24);
  transform: translate3d(var(--mx, 0px), var(--my, 0px), 0);
  will-change: transform;
}

.bs-invite-scene::after {
  content: '';
  position: absolute;
  inset: 0;
  border-radius: 22px;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.22);
  pointer-events: none;
}

.bs-scene-img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
  transition: transform 0.65s var(--bs-ease-out);
}

.bs-invite-card:hover .bs-scene-img {
  transform: scale(1.035);
}

.bs-scene-dark {
  display: none;
}

/* 极简双栏页脚 */
.bs-footer {
  padding-top: 2.5rem;
  padding-bottom: 2.75rem;
  border-top: 1px solid var(--bs-border);
}

.bs-footer-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr) minmax(0, 1fr);
  gap: 2rem;
}

.bs-footer-brand {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  font-size: 0.96rem;
  color: var(--bs-ink);
}

.bs-footer-logo {
  display: block;
  width: 22px;
  height: auto;
  background: transparent;
  border: 0;
  box-shadow: none;
}

.bs-footer-brand-col p {
  margin: 0.6rem 0 0;
  font-size: 0.88rem;
  color: var(--bs-ink-2);
}

.bs-footer-nav {
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
}

.bs-footer-heading {
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  color: var(--bs-ink-3);
  margin-bottom: 0.25rem;
}

.bs-footer-nav a {
  font-size: 0.88rem;
  color: var(--bs-ink-2);
  text-decoration: none;
  width: fit-content;
}

.bs-footer-nav a:hover {
  color: var(--bs-brand-ink);
}

.bs-footer-base {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem 1.5rem;
  margin-top: 2.5rem;
  padding-top: 1.25rem;
  border-top: 1px solid var(--bs-border);
  font-size: 0.82rem;
  color: var(--bs-ink-3);
}

.bs-footer-ext {
  display: inline-flex;
  gap: 1.25rem;
}

.bs-footer-ext a {
  color: var(--bs-ink-2);
  text-decoration: none;
}

.bs-footer-ext a:hover {
  color: var(--bs-brand-ink);
}

/* ==========================================================================
   微交互 & 严格尊重 prefers-reduced-motion
   ========================================================================== */
@media (prefers-reduced-motion: no-preference) {
  .bs-btn,
  .bs-dock-tab,
  .bs-swatch,
  .bs-pill-tab,
  .bs-pill-link,
  .bs-toggle-btn,
  .bs-code-tab,
  .bs-copy-btn {
    transition:
      background-color 0.24s var(--bs-ease-out),
      border-color 0.24s var(--bs-ease-out),
      color 0.24s var(--bs-ease-out),
      box-shadow 0.24s var(--bs-ease-out),
      transform 0.24s var(--bs-ease-spring);
  }

  .bs-btn:hover {
    transform: translateY(-1px);
  }
}

@media (prefers-reduced-motion: reduce) {
  .bs-hero-anim,
  [data-reveal],
  [data-reveal] [data-stagger] {
    animation: none !important;
    opacity: 1 !important;
    transform: none !important;
    transition: none !important;
  }

  .bs-orb,
  .bs-ribbon-beam,
  .bs-mascot-orbit,
  .bs-sparkle,
  .bs-mascot-hero,
  .bs-track-pulse,
  .bs-node-num,
  .bs-res-item,
  .bs-copy-btn.is-copied {
    animation: none !important;
  }

  .bs-ribbon-beam {
    opacity: 0;
  }

  .bs-track-pulse {
    height: 100%;
    opacity: 0.28;
  }

  .bs-mascot-halo,
  .bs-mascot-orbit,
  .bs-mascot-float-wrap,
  .bs-invite-scene,
  .bs-scene-img {
    transform: none !important;
    transition: none !important;
  }

  .bs-shot-layer,
  .bs-dock-indicator,
  .bs-toggle-thumb {
    transition: none !important;
  }
}

/* ==========================================================================
   响应式布局（平板 / 手机 360px+ 零溢出）
   ========================================================================== */
@media (max-width: 960px) {
  .bs-hero-top {
    grid-template-columns: minmax(0, 1fr);
    text-align: center;
    gap: 1.5rem;
  }

  .bs-hero-copy {
    align-items: center;
    text-align: center;
  }

  .bs-hero-actions,
  .bs-hero-whisper {
    justify-content: center;
  }

  .bs-hero-mascot-stage {
    min-height: 230px;
  }

  .bs-mascot-hero {
    width: min(230px, 68vw);
  }

  .bs-mascot-orbit {
    width: min(268px, 78vw);
  }

  .bs-mascot-halo {
    width: min(240px, 72vw);
  }

  .bs-media-card,
  .bs-flagship-card,
  .bs-qs-grid,
  .bs-invite-card {
    grid-template-columns: minmax(0, 1fr);
  }

  .bs-media-shell {
    min-height: 0;
  }

  .bs-gallery-split {
    grid-template-columns: minmax(0, 1fr);
  }

  .bs-invite-copy {
    text-align: center;
    display: flex;
    flex-direction: column;
    align-items: center;
  }

  .bs-invite-actions {
    justify-content: center;
  }

  .bs-footer-grid {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }

  .bs-footer-brand-col {
    grid-column: 1 / -1;
  }
}

@media (max-width: 640px) {
  .bs-br-desktop {
    display: none;
  }

  .bs-showcase-dock {
    border-radius: 22px;
    padding: 8px 12px;
    gap: 0.55rem 0.7rem;
  }

  .bs-dock-sep {
    display: none;
  }

  .bs-accent-label-wrap {
    min-width: auto;
  }

  .bs-pill-bar {
    border-radius: 20px;
    padding: 6px;
  }

  .bs-pill-tab {
    font-size: 0.84rem;
    padding: 0.5rem 0.82rem;
  }

  .bs-window-chrome {
    grid-template-columns: 48px 1fr 12px;
    height: 34px;
    padding-inline: 12px;
  }

  .bs-window-dots i {
    width: 8px;
    height: 8px;
  }

  .bs-window-bar {
    font-size: 0.68rem;
  }

  .bs-clean-row-head {
    flex-direction: column;
    gap: 0.25rem;
  }

  .bs-code-body {
    min-height: 0;
  }
}
</style>

<style>
/* ==========================================================================
   非 scoped 块：7 套项目原生 ACG 主题色（浅色 & 暗色）+ 暗色基础令牌
   色值严格取自 static/css/theme-base.css（已通过 WCAG AA 校验）
   ========================================================================== */

/* 浅色模式下 7 套主题色 */
.bs-home[data-accent='sakura'] {
  --bs-brand-solid: #cc3f63;
  --bs-brand-solid-hover: #b53456;
  --bs-brand-rgb: 204, 63, 99;
  --bs-accent-rgb: 243, 162, 168;
  --bs-brand-ink: #b93656;
}

.bs-home[data-accent='amber'] {
  --bs-brand-solid: #c24f1c;
  --bs-brand-solid-hover: #aa4416;
  --bs-brand-rgb: 194, 79, 28;
  --bs-accent-rgb: 247, 140, 80;
  --bs-brand-ink: #af5827;
}

.bs-home[data-accent='sakuragi'] {
  --bs-brand-solid: #c92f48;
  --bs-brand-solid-hover: #b0263d;
  --bs-brand-rgb: 201, 47, 72;
  --bs-accent-rgb: 233, 72, 94;
  --bs-brand-ink: #cb354a;
}

.bs-home[data-accent='sanae'] {
  --bs-brand-solid: #2c7f4e;
  --bs-brand-solid-hover: #236a40;
  --bs-brand-rgb: 44, 127, 78;
  --bs-accent-rgb: 140, 180, 140;
  --bs-brand-ink: #20743f;
}

.bs-home[data-accent='hatsune'] {
  --bs-brand-solid: #0b8079;
  --bs-brand-solid-hover: #086963;
  --bs-brand-rgb: 11, 128, 121;
  --bs-accent-rgb: 57, 197, 187;
  --bs-brand-ink: #0f7670;
}

.bs-home[data-accent='tianyi'] {
  --bs-brand-solid: #0a74c4;
  --bs-brand-solid-hover: #0860a4;
  --bs-brand-rgb: 10, 116, 196;
  --bs-accent-rgb: 0, 162, 255;
  --bs-brand-ink: #0e69a8;
}

.bs-home[data-accent='violet'] {
  --bs-brand-solid: #7a4fd0;
  --bs-brand-solid-hover: #663db8;
  --bs-brand-rgb: 122, 79, 208;
  --bs-accent-rgb: 166, 130, 230;
  --bs-brand-ink: #7240c4;
}

/* 暗色模式基础令牌 */
html.dark .bs-home {
  --bs-bg: #15171e;
  --bs-surface: #1e212b;
  --bs-surface-soft: #252834;
  --bs-surface-subtle: #232631;
  --bs-ink: #f0edf2;
  --bs-ink-2: #c2bcc7;
  --bs-ink-3: #8f8896;

  --bs-ok: #46c48c;
  --bs-border: rgba(255, 255, 255, 0.09);
  --bs-border-strong: rgba(255, 255, 255, 0.16);
  --bs-border-top: rgba(255, 255, 255, 0.13);
  --bs-chrome-bg: #191b24;
  --bs-chrome-dot: rgba(255, 255, 255, 0.18);
  --bs-dock-bg: rgba(30, 33, 43, 0.8);
  --bs-spot-alpha: 0.11;

  --bs-brand-shadow:
    0 10px 26px -8px rgba(var(--bs-brand-rgb), 0.52),
    0 2px 8px rgba(0, 0, 0, 0.32);
  --bs-brand-soft: rgba(var(--bs-accent-rgb), 0.16);
  --bs-orb-a-alpha: 0.19;
  --bs-orb-b-alpha: 0.12;
  --bs-showcase-glow: rgba(var(--bs-accent-rgb), 0.16);
  --bs-ribbon-color: rgba(var(--bs-accent-rgb), 0.17);
  --bs-orbit-color: rgba(var(--bs-accent-rgb), 0.34);
  --bs-invite-bg: linear-gradient(
    140deg,
    #212430 0%,
    rgba(var(--bs-brand-rgb), 0.14) 64%,
    rgba(var(--bs-accent-rgb), 0.14) 100%
  );
  --bs-halo-alpha: 0.22;

  --bs-shadow-card: 0 2px 4px rgba(0, 0, 0, 0.28), 0 20px 44px -16px rgba(0, 0, 0, 0.52);
  --bs-shadow-stage:
    0 2px 8px rgba(0, 0, 0, 0.36),
    0 32px 72px -20px rgba(0, 0, 0, 0.72),
    0 12px 36px -18px rgba(var(--bs-brand-rgb), 0.18);
}

/* 暗色模式下 7 套主题色 */
html.dark .bs-home[data-accent='sakura'] {
  --bs-brand-solid: #bd4863;
  --bs-brand-solid-hover: #cf5672;
  --bs-brand-rgb: 189, 72, 99;
  --bs-accent-rgb: 200, 134, 146;
  --bs-brand-ink: #e09eaa;
}

html.dark .bs-home[data-accent='amber'] {
  --bs-brand-solid: #b85522;
  --bs-brand-solid-hover: #ca622c;
  --bs-brand-rgb: 184, 85, 34;
  --bs-accent-rgb: 208, 136, 88;
  --bs-brand-ink: #e5a87a;
}

html.dark .bs-home[data-accent='sakuragi'] {
  --bs-brand-solid: #bd3d54;
  --bs-brand-solid-hover: #cf4a62;
  --bs-brand-rgb: 189, 61, 84;
  --bs-accent-rgb: 197, 78, 98;
  --bs-brand-ink: #e28d9c;
}

html.dark .bs-home[data-accent='sanae'] {
  --bs-brand-solid: #3a8055;
  --bs-brand-solid-hover: #459263;
  --bs-brand-rgb: 58, 128, 85;
  --bs-accent-rgb: 125, 166, 125;
  --bs-brand-ink: #9cc99c;
}

html.dark .bs-home[data-accent='hatsune'] {
  --bs-brand-solid: #15827b;
  --bs-brand-solid-hover: #1b968e;
  --bs-brand-rgb: 21, 130, 123;
  --bs-accent-rgb: 69, 181, 173;
  --bs-brand-ink: #72d1c9;
}

html.dark .bs-home[data-accent='tianyi'] {
  --bs-brand-solid: #2379b5;
  --bs-brand-solid-hover: #2d88c8;
  --bs-brand-rgb: 35, 121, 181;
  --bs-accent-rgb: 90, 158, 204;
  --bs-brand-ink: #8bc2e5;
}

html.dark .bs-home[data-accent='violet'] {
  --bs-brand-solid: #7e58c4;
  --bs-brand-solid-hover: #8e68d4;
  --bs-brand-rgb: 126, 88, 196;
  --bs-accent-rgb: 154, 124, 196;
  --bs-brand-ink: #c1aaea;
}

html.dark .bs-home .bs-shot-light {
  display: none;
}

html.dark .bs-home .bs-shot-dark {
  display: block;
}

html.dark .bs-home .bs-scene-light {
  display: none;
}

html.dark .bs-home .bs-scene-dark {
  display: block;
}

html.dark .bs-home .bs-mascot-hero {
  filter: drop-shadow(0 20px 36px rgba(0, 0, 0, 0.56));
}

html.dark .bs-home .bs-brand-logo {
  filter: drop-shadow(0 4px 14px rgba(var(--bs-accent-rgb), 0.28));
}

html.dark .bs-home .bs-invite-scene {
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.14),
    0 24px 52px -18px rgba(0, 0, 0, 0.65);
}

html.dark .bs-home .bs-btn-secondary {
  box-shadow: none;
}
</style>
