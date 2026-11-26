@echo off
setlocal EnableExtensions
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"

set "VENV=%~dp0.venv"
set "PY=%VENV%\Scripts\python.exe"
set "RUNTIME_DIR=%~dp0.runtime"
set "RUNTIME=%RUNTIME_DIR%\python\python.exe"

if exist "%PY%" goto deps

if not exist "%RUNTIME%" goto try_system
if not exist "%RUNTIME_DIR%\.abi-ready" goto try_system
set "PY=%RUNTIME%"
goto run

:try_system
echo.
echo [ABI] Python not found in .venv - looking for system Python...
set "BASEPY="
where py >nul 2>nul && set "BASEPY=py -3"
if not defined BASEPY (
    where python >nul 2>nul && set "BASEPY=python"
)
if not defined BASEPY goto portable

echo [ABI] Creating virtual environment...
%BASEPY% -m venv "%VENV%"
if errorlevel 1 goto portable
set "PY=%VENV%\Scripts\python.exe"
goto deps

:deps
"%PY%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 goto portable
if exist "%VENV%\.abi-ready" goto run
echo [ABI] Installing dependencies (first run, internet required)...
"%PY%" -m pip install --upgrade pip
if errorlevel 1 goto portable
"%PY%" -m pip install --no-warn-script-location -r requirements.txt -r requirements-local.txt
if errorlevel 1 goto err
echo ready > "%VENV%\.abi-ready"
goto run

:portable
echo.
echo [ABI] Downloading portable Python (first run, ~100 MB, internet required)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\bootstrap_windows.ps1"
if errorlevel 1 goto nopython
if not exist "%RUNTIME%" goto nopython
if not exist "%RUNTIME_DIR%\.abi-ready" goto nopython
set "PY=%RUNTIME%"
goto run

:run
"%PY%" run_local.py %*
if errorlevel 1 goto err
exit /b 0

:nopython
echo.
echo ============================================================
echo  Could not prepare Python automatically.
echo  Install Python 3.12 from https://www.python.org/downloads/
echo  and enable "Add python.exe to PATH", then run start.bat again.
echo ============================================================
pause
exit /b 1

:err
echo.
echo ============================================================
echo  Could not start ABI Sound Listener.
echo  Check the error above and your internet connection.
echo ============================================================
pause
exit /b 1
