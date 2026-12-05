@echo off
REM Create desktop shortcut using VBScript (no PowerShell needed)

echo ================================================
echo    Creating Desktop Shortcut...
echo ================================================
echo.

REM Get the current directory
set "APP_DIR=%~dp0"
set "BAT_FILE=%APP_DIR%run_video_duplicate_finder.bat"

REM Create temporary VBScript
set "TEMP_VBS=%TEMP%\create_shortcut_%RANDOM%.vbs"

REM Write VBScript content
(
echo Set WshShell = WScript.CreateObject^("WScript.Shell"^)
echo DesktopPath = WshShell.SpecialFolders^("Desktop"^)
echo Set oShellLink = WshShell.CreateShortcut^(DesktopPath ^& "\Video Duplicate Finder.lnk"^)
echo oShellLink.TargetPath = "%BAT_FILE%"
echo oShellLink.WorkingDirectory = "%APP_DIR%"
echo oShellLink.Description = "Video Duplicate Finder - Fast duplicate video detection"
echo oShellLink.IconLocation = "shell32.dll,117"
echo oShellLink.Save
) > "%TEMP_VBS%"

REM Run the VBScript
cscript //nologo "%TEMP_VBS%"

REM Clean up
del "%TEMP_VBS%"

if errorlevel 1 (
    echo.
    echo ERROR: Failed to create desktop shortcut
    pause
    exit /b 1
)

echo.
echo SUCCESS! Desktop shortcut created.
echo.
echo You can now find "Video Duplicate Finder" shortcut on your desktop.
echo.
pause
