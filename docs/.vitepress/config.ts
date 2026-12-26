import { defineConfig } from 'vitepress'
import { withSidebar } from 'vitepress-sidebar'

const SITE = 'https://sanaemio.github.io'

export default defineConfig(
  withSidebar(
    {
      title: 'Bangumi-syncer',
      description:
        '把 Plex、Emby、Jellyfin、Trakt、飞牛与 fongmi 的观看进度自动同步到 Bangumi，支持离线快照、断网补发、AI 追番总结与 MCP 接入。',
      base: '/Bangumi-syncer/',
      lang: 'zh-Hans',
      cleanUrls: true,
      lastUpdated: true,
      head: [['link', { rel: 'icon', href: '/Bangumi-syncer/images/branding/logo_simple.png' }]],
      srcExclude: ['development/_includes/**'],
      sitemap: {
        hostname: `${SITE}/Bangumi-syncer/`,
      },
      themeConfig: {
        logo: '/images/branding/logo_simple.png',
        appearance: true,
        nav: [
          { text: '首页', link: '/' },
          { text: '用户文档', link: '/intro' },
          { text: '开发文档', link: '/development/' },
          { text: '更新日志', link: '/changelog' },
        ],
        outline: { label: '本页目录' },
        docFooter: { prev: '上一页', next: '下一页' },
        lastUpdated: {
          text: '更新于',
          formatOptions: { dateStyle: 'short', timeStyle: 'short' },
        },
        socialLinks: [
          {
            icon: 'github',
            link: 'https://github.com/SanaeMio/Bangumi-syncer',
          },
        ],
        search: {
          provider: 'local',
          options: {
            translations: {
              button: { buttonText: '搜索文档', buttonAriaLabel: '搜索文档' },
              modal: {
                displayDetails: '显示详细列表',
                resetButtonTitle: '清除查询条件',
                noResultsText: '无法找到相关结果',
                footer: {
                  selectText: '选择',
                  navigateText: '切换',
                  closeText: '关闭',
                },
              },
            },
          },
        },
      },
    },
    {
      documentRootPath: '/docs',
      useTitleFromFrontmatter: true,
      sortMenusByFrontmatterOrder: true,
      frontmatterOrderDefaultValue: 999,
      includeRootIndexFile: false,
      includeFolderIndexFile: false,
      useFolderTitleFromIndexFile: true,
      useFolderLinkFromIndexFile: true,
      collapsed: false,
      capitalizeFirst: false,
      hyphenToSpace: true,
      manualSortFileNameByPriority: [
        'intro.md',
        'getting-started.md',
        'quick-start',
        'usage',
        'config',
        'mapping',
        'troubleshooting.md',
        'changelog.md',
        'community.md',
        'development',
      ],
      excludeByGlobPattern: ['**/public/**', '**/.vitepress/**', '**/_includes/**'],
    },
  ),
)
