import type { Theme } from 'vitepress'
import DefaultTheme from 'vitepress/theme'
import { nextTick } from 'vue'
import HomePage from './components/HomePage.vue'
import Layout from './Layout.vue'
import './custom.css'

function prefersReducedMotion(): boolean {
  return (
    typeof window !== 'undefined' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )
}

/** 文档路由切换：内容区淡入 + 轻微上移（自定义首页不叠加位移以免干扰交互舞台） */
function runRouteContentAnimation(): void {
  if (typeof document === 'undefined') return
  if (prefersReducedMotion()) return
  requestAnimationFrame(() => {
    const el = document.querySelector('.VPContent')
    if (!(el instanceof HTMLElement)) return
    if (el.closest('.bs-home-page') || el.querySelector('.bs-home')) {
      el.classList.remove('vp-route-enter')
      return
    }
    el.classList.remove('vp-route-enter')
    void el.offsetWidth
    el.classList.add('vp-route-enter')
    const done = (): void => {
      el.classList.remove('vp-route-enter')
    }
    window.setTimeout(done, 520)
  })
}

let skipFirstRouteAnim = true

export default {
  extends: DefaultTheme,
  Layout,
  enhanceApp({ app, router }) {
    app.component('HomePage', HomePage)
    const prev = router.onAfterRouteChange
    router.onAfterRouteChange = (href) => {
      void prev?.(href)
      if (typeof document === 'undefined') return
      if (skipFirstRouteAnim) {
        skipFirstRouteAnim = false
        return
      }
      void nextTick(() => runRouteContentAnimation())
    }
  },
} satisfies Theme
