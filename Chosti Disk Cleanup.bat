@echo off
rem Starts Chosti Disk Cleanup without a console window.
rem Right-click this file and choose "Run as administrator" to also clean Windows Update / Windows Temp / system logs.
where pyw >nul 2>nul && (start "" pyw -3 "%~dp0disk_cleanup.py" & exit /b)
where pythonw >nul 2>nul && (start "" pythonw "%~dp0disk_cleanup.py" & exit /b)
echo Python 3 was not found. Install it from https://www.python.org/downloads/
echo (tick "Add python.exe to PATH" during setup), then run this file again.
pause
