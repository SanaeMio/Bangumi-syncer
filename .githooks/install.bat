@echo off
chcp 65001 >nul
REM 安装 git hooks（设置 core.hooksPath 指向 .githooks：commit 静态检查 + push 前单测）
REM 适用于 Windows（无需 bash）

setlocal

REM 切换到仓库根目录（脚本所在目录的上一级）
cd /d "%~dp0\.."

REM 设置 core.hooksPath
git config core.hooksPath .githooks
if errorlevel 1 (
    echo ❌ 设置 core.hooksPath 失败，请确认已安装 git
    exit /b 1
)

echo ✅ 已安装 git hooks（core.hooksPath = .githooks）
echo.
echo 钩子行为:
echo   git commit（pre-commit，快速静态检查）:
echo     ruff check / ruff format / djlint
echo     pyproject.toml 修改时同步 uv lock + requirements.txt
echo     config.ini 污染自动恢复
echo   git push（pre-push，全量回归）:
echo     pytest tests/（并行，排除 slow / e2e）
echo.
echo 如需跳过（紧急情况）: git commit --no-verify / git push --no-verify
echo 如需定向/加速测试: set PREPUSH_TEST_ARGS=-x tests/services ^&^& git push

endlocal
