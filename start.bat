@echo off
chcp 65001 >nul
rem Select the Python interpreter used to run the app:
rem   1. interpreter recorded in data\runtime_python.txt (written on upgrade / online update)
rem   2. dev checkout: project virtualenv .venv, or uv-managed environment
rem   3. global python (release zip users: pip install -r requirements.txt)
rem Keep this file ASCII: Chinese text after chcp 65001 is misparsed when the console code page is GBK.
if exist "data\runtime_python.txt" goto read_runtime
goto dev_or_global

:read_runtime
set /p RUNTIME_PY=<data\runtime_python.txt
if defined RUNTIME_PY if exist "%RUNTIME_PY%" goto use_runtime
goto dev_or_global

:use_runtime
set "PY=%RUNTIME_PY%"
goto run

:dev_or_global
if exist ".venv\Scripts\python.exe" goto use_venv
where uv >nul 2>nul
if not errorlevel 1 goto use_uv
set "PY=python"
goto run

:use_venv
set "PY=.venv\Scripts\python.exe"
goto run

:use_uv
uv run python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
if errorlevel 1 goto deps_missing_hint
goto done

:run
rem fastmcp 4.x needs pydantic >= 2.12; an old global fastmcp 2.x crashes on import
rem (TypeError), and a missing package raises ModuleNotFoundError. Check the version
rem explicitly so both cases show the hint below instead of a traceback.
rem (This one-liner also works on Python 3.10/3.11, where sys.exit(msg) really does print
rem the message.)
"%PY%" -c "from importlib.metadata import version; exit(0 if int(version('fastmcp').split('.')[0]) >= 4 else 1)" >nul 2>nul
if errorlevel 1 goto deps_missing
"%PY%" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
if errorlevel 1 goto deps_missing_hint
goto done

:deps_missing
echo [ERROR] Interpreter "%PY%" is missing runtime dependencies, or its fastmcp is older than 4.x.
echo         Python 3.10+ and fastmcp 4.x are required (see requirements.txt).
echo         Install / upgrade dependencies, then run start.bat again:
goto deps_missing_hint

:deps_missing_hint
echo          1. Release zip:  "%PY%" -m pip install -r requirements.txt --upgrade
echo          2. Dev with uv:  uv sync --group dev
echo          3. If uv is not installed: install uv first, then run  uv sync
goto done

:done
if errorlevel 1 pause
