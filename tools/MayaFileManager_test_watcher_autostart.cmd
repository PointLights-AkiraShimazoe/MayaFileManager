@echo off
rem MayaFileManager test watcher - start at logon (minimized).
rem Put a copy of this file in the Startup folder (Win+R, shell:startup). Remove it there to stop auto start.
start "MayaFileManager watcher" /min cmd /c "D:\Claude\PLs-Tools\MayaFileManager\tools\run_test_watcher.bat"
