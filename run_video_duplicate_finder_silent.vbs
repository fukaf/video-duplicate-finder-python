' VBScript launcher for Video Duplicate Finder
' This runs the application without showing a console window
' Double-click this file for a cleaner launch experience

Set WshShell = CreateObject("WScript.Shell")

' Get the script directory
scriptDir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)

' Change to the application directory
WshShell.CurrentDirectory = scriptDir

' Run the batch file hidden (0 = hide window, True = wait for completion)
' Change to False if you don't want to wait
batFile = scriptDir & "\run_video_duplicate_finder.bat"

' Check if batch file exists
Set fso = CreateObject("Scripting.FileSystemObject")
If Not fso.FileExists(batFile) Then
    MsgBox "Error: Could not find " & batFile, vbCritical, "Video Duplicate Finder"
    WScript.Quit 1
End If

' Run the batch file without showing console window
' 0 = hidden, 1 = normal, 2 = minimized
WshShell.Run """" & batFile & """", 0, False

' Clean up
Set WshShell = Nothing
Set fso = Nothing
