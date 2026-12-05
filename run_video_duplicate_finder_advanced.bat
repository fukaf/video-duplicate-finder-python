@echo off
REM Video Duplicate Finder - Advanced Launcher with venv support
REM This version checks for and activates a virtual environment if present

echo ================================================
echo    Video Duplicate Finder - Python Edition
echo ================================================
echo.

REM Change to the application directory (where this bat file is located)
cd /d "%~dp0"

REM Check if Python is available
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not installed or not in PATH
    echo Please install Python 3.8 or higher from python.org
    echo.
    pause
    exit /b 1
)

echo Python found: 
python --version
echo.

REM Check if virtual environment exists and activate it
if exist "venv\Scripts\activate.bat" (
    echo Activating virtual environment...
    call venv\Scripts\activate.bat
    echo Virtual environment activated
    echo.
) else if exist ".venv\Scripts\activate.bat" (
    echo Activating virtual environment...
    call .venv\Scripts\activate.bat
    echo Virtual environment activated
    echo.
) else (
    echo No virtual environment found, using system Python
    echo.
)

REM Check if dependencies are installed
python -c "import cv2, PIL, imagehash, numpy" >nul 2>&1
if errorlevel 1 (
    echo WARNING: Some dependencies may be missing
    echo Run: pip install -r requirements.txt
    echo.
    echo Continuing anyway...
    echo.
)

echo Starting Video Duplicate Finder...
echo.

REM Run the main Python script
python src\main.py

REM Capture the exit code
set EXIT_CODE=%errorlevel%

REM If there was an error, pause so user can see it
if %EXIT_CODE% neq 0 (
    echo.
    echo Application exited with error code: %EXIT_CODE%
    echo.
    pause
)

REM Deactivate venv if it was activated
if defined VIRTUAL_ENV (
    deactivate
)

exit /b %EXIT_CODE%
