@echo off
REM Video Duplicate Finder - launcher
REM Prefers the packaged executable, falls back to running from source.

cd /d "%~dp0"

if exist "%~dp0VideoDuplicateFinder.exe" (
    start "" "%~dp0VideoDuplicateFinder.exe"
    exit /b 0
)

if exist "%~dp0venv\Scripts\python.exe" (
    "%~dp0venv\Scripts\python.exe" "%~dp0src\main.py"
    goto :done
)

if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%~dp0src\main.py"
    goto :done
)

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: neither VideoDuplicateFinder.exe nor Python was found.
    echo Run this from the project folder, or install Python 3.9+.
    pause
    exit /b 1
)

python "%~dp0src\main.py"

:done
if errorlevel 1 (
    echo.
    echo Application exited with error code: %errorlevel%
    pause
)
exit /b %errorlevel%
