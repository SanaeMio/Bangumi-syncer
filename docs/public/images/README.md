# 文档配图目录（`docs/public/images`）

构建后可通过站点根路径引用。明暗模式截图分别为 `screenshot.png` 和 `screenshot-dark.png`。

- GitHub README：用 `#gh-light-mode-only` / `#gh-dark-mode-only` fragment
- 文档站点：使用标准 Markdown 图片路径 `/images/...`（VitePress 构建时会自动补全站点前缀）

建议子目录：

- `branding/`：Logo、吉祥物、横幅等（如 `logo_simple.png`、`mascot.png`、`mascot-invite-light.webp`、`mascot-invite-dark.webp`、`banner.png`）
- `overview/`：简介、总览与首页展示台截图（`screenshot*.png` 为数据看板，`showcase-records*.webp` 为同步记录，`showcase-config*.webp` 为配置管理）
- `usage/<功能名>/`：各接入方式的分步截图（文件名建议 `step-01.jpg` 递增）

新增图片请放入本目录并提交仓库，勿再依赖外链图床（除非版权或体积特殊原因）。
