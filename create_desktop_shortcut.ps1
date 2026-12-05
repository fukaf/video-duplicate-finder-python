# PowerShell script to create a desktop shortcut for Video Duplicate Finder
# Run this script to automatically create a shortcut on your desktop

Write-Host "================================================" -ForegroundColor Cyan
Write-Host "   Video Duplicate Finder - Shortcut Creator" -ForegroundColor Cyan
Write-Host "================================================" -ForegroundColor Cyan
Write-Host ""

# Get the current script directory (application root)
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BatFile = Join-Path $AppDir "run_video_duplicate_finder.bat"

# Check if batch file exists
if (-not (Test-Path $BatFile)) {
    Write-Host "ERROR: Batch file not found at: $BatFile" -ForegroundColor Red
    Write-Host "Please ensure run_video_duplicate_finder.bat exists in the application directory" -ForegroundColor Red
    pause
    exit 1
}

# Get desktop path
$DesktopPath = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $DesktopPath "Video Duplicate Finder.lnk"

# Create WScript Shell object
$WScriptShell = New-Object -ComObject WScript.Shell

# Create the shortcut
$Shortcut = $WScriptShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $BatFile
$Shortcut.WorkingDirectory = $AppDir
$Shortcut.Description = "Video Duplicate Finder - Fast duplicate video detection"
$Shortcut.IconLocation = "shell32.dll,117"  # Video/Movie icon from Windows

# Save the shortcut
$Shortcut.Save()

Write-Host "SUCCESS: Desktop shortcut created!" -ForegroundColor Green
Write-Host ""
Write-Host "Shortcut location: $ShortcutPath" -ForegroundColor Yellow
Write-Host "Application directory: $AppDir" -ForegroundColor Yellow
Write-Host ""
Write-Host "You can now double-click the shortcut on your desktop to run the application." -ForegroundColor Green
Write-Host ""

pause
