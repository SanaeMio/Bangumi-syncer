@echo off
chcp 65001 >nul
rem 优先使用项目虚拟环境解释器，其次使用升级/安装时记录的运行解释器
if exist ".venv\Scripts\python.exe" goto use_venv
if exist "data\runtime_python.txt" goto use_runtime
echo [提示] 未找到项目虚拟环境 .venv\Scripts\python.exe，回退到全局 python。
echo        建议先执行: uv sync --group dev
goto use_python
:use_venv
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
goto done
:use_runtime
set /p RUNTIME_PY=<data\runtime_python.txt
if not defined RUNTIME_PY goto use_python
if not exist "%RUNTIME_PY%" goto use_python
"%RUNTIME_PY%" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
goto done
:use_python
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
:done
if errorlevel 1 pause
