@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
    python run.py %*
) else (
    py -3 run.py %*
)
if errorlevel 1 (
    echo Cutnote could not start. See README.md for setup help.
    pause
    exit /b 1
)
