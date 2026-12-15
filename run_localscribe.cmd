@echo off
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\python.exe" (
    set "LOCALSCRIBE_PYTHON=%~dp0.venv\Scripts\python.exe"
) else (
    set "LOCALSCRIBE_PYTHON=python"
)
"%LOCALSCRIBE_PYTHON%" -m localscribe %*
if errorlevel 1 pause
