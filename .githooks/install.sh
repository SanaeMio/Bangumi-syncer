#!/usr/bin/env bash
# 安装 git hooks（设置 core.hooksPath 指向 .githooks：commit 静态检查 + push 前单测）
# 适用于 Linux / macOS / Git for Windows（bash）

set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || echo "$(cd "$(dirname "$0")/.." && pwd)")"
cd "$REPO_ROOT"

HOOKS_DIR="$REPO_ROOT/.githooks"

if [ ! -d "$HOOKS_DIR" ]; then
    echo "❌ 未找到 .githooks 目录: $HOOKS_DIR"
    exit 1
fi

# 设置 core.hooksPath
git config core.hooksPath .githooks

# 确保钩子可执行（Unix / Git for Windows）
chmod +x "$HOOKS_DIR"/* 2>/dev/null || true

echo "✅ 已安装 git hooks（core.hooksPath = .githooks）"
echo ""
echo "钩子列表:"
ls -1 "$HOOKS_DIR" | sed 's/^/  - /'
echo ""
echo "钩子行为:"
echo "  git commit（pre-commit，快速静态检查）:"
echo "    ruff check / ruff format / djlint"
echo "    pyproject.toml 修改时同步 uv lock + requirements.txt"
echo "    config.ini 污染自动恢复"
echo "  git push（pre-push，全量回归）:"
echo "    pytest tests/（并行，排除 slow / e2e）"
echo ""
echo "如需跳过（紧急情况）: git commit --no-verify / git push --no-verify"
echo "如需定向/加速测试: PREPUSH_TEST_ARGS=\"-x tests/services\" git push"
