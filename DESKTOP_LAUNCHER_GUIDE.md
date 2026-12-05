# How to Run Video Duplicate Finder from Desktop

## Quick Start (Easiest Method)

### Option 0: Run the executable (no Python needed)
1. Double-click `VideoDuplicateFinder.exe`
2. That's it — the cache database and thumbnails are kept in the same folder

### Option 1: Automatic Desktop Shortcut (Batch File - Easiest!)
1. Double-click `create_desktop_shortcut.bat`
2. A shortcut will appear on your desktop
3. Double-click the desktop shortcut to run the application
4. ✅ **Recommended for most users**

### Option 2: Automatic Desktop Shortcut (PowerShell)
1. Right-click on `create_desktop_shortcut.ps1`
2. Select "Run with PowerShell"
3. A shortcut will appear on your desktop
4. Double-click the desktop shortcut to run the application

### Option 3: Manual Desktop Shortcut
1. Right-click on `run_video_duplicate_finder.bat`
2. Select "Send to" > "Desktop (create shortcut)"
3. Double-click the shortcut on your desktop to run the application

### Option 4: Silent Launch (No Console Window)
1. Create a shortcut to `run_video_duplicate_finder_silent.vbs`
2. Use this for a cleaner experience without showing the console window

### Option 5: Direct Execution
1. Double-click `run_video_duplicate_finder.bat` in the application folder
2. The application will start directly

## Available Launcher Files

### `run_video_duplicate_finder.bat` (Simple) ⭐
- Basic launcher that runs the application
- Checks if Python is installed
- Shows errors if something goes wrong
- **Best for most users**

### `run_video_duplicate_finder_advanced.bat` (Advanced)
- Automatically detects and activates virtual environment if present
- Checks for required dependencies
- Better error handling and status messages
- Use this if you have a Python virtual environment

### `run_video_duplicate_finder_silent.vbs` (Silent)
- Runs the application without showing a console window
- Cleaner desktop experience
- Create a shortcut to this file for silent launches

### `create_desktop_shortcut.bat` (Helper) ⭐
- Automatically creates a desktop shortcut
- No administrator privileges needed
- **Easiest way to get started**

### `create_desktop_shortcut.ps1` (Helper - Alternative)
- PowerShell version of the shortcut creator
- May require execution policy changes
- Use the .bat version if this doesn't work

## Requirements

Before running the application, ensure:
1. **Python 3.8 or higher** is installed
2. **Dependencies are installed**: Run `pip install -r requirements.txt`
3. (Optional) Create a virtual environment for better isolation

## Troubleshooting

### "Python is not installed or not in PATH"
- Install Python from [python.org](https://www.python.org)
- During installation, check "Add Python to PATH"

### "Some dependencies may be missing"
- Open Command Prompt or PowerShell
- Navigate to the application folder: `cd E:\AI-tools\video-duplicate-finder-python`
- Run: `pip install -r requirements.txt`

### PowerShell Script Won't Run
- Open PowerShell as Administrator
- Run: `Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser`
- Try running the script again

### Application Won't Close Properly
- The thread termination fixes have been applied
- All background threads should close properly now
- If issues persist, check `FIXES.md` for details

## Virtual Environment (Recommended)

To create and use a virtual environment:

```cmd
cd E:\AI-tools\video-duplicate-finder-python
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

The advanced launcher will automatically detect and use your virtual environment.

## File Locations

- **Application Root**: `E:\AI-tools\video-duplicate-finder-python`
- **Executable**: `VideoDuplicateFinder.exe` (no Python required)
- **Main Script**: `src\main.py`
- **Launcher Files**: Root directory
- **Cache database**: `video_duplicates.db` next to the exe (or next to `src/`)
- **Thumbnails / quarantine**: `thumbnails\`, `.quarantine\` next to the exe
- **Desktop Shortcut**: Created by PowerShell script or manually

## Support

For issues or questions, check:
- `README.md` - Main project documentation
- `FIXES.md` - What was fixed and why
- `QUICK_START.txt` - One-page usage card
- Application logs in the GUI log panel
