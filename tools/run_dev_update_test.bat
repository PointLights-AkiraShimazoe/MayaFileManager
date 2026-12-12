@echo off
rem Update button check (dev): pretend the running version is 0.0.0 so the Update button appears.
rem If Maya File Manager is installed, clicking it downloads the latest Setup.exe, checks SHA256,
rem quits this Manager and installs silently. Relaunch after install needs an installer of v0.9.34 or later.
set MFM_UPDATE_TEST=1
call "%~dp0..\run_dev.bat" %*
