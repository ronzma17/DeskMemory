@echo off
setlocal
rem Place this launcher beside the unpacked DeskMemory folder in Windows test archives.
if not defined LOCALAPPDATA goto :missing
if not exist "%~dp0DeskMemory\DeskMemory.exe" goto :missing
if not exist "%~dp0DeskMemory\_internal\deskmemory\web\index.html" goto :missing
set "DESKMEMORY_HOME=%LOCALAPPDATA%\DeskMemory-PairTest"
set "DESKMEMORY_PAIR_TEST=1"
start "" /D "%~dp0DeskMemory" "%~dp0DeskMemory\DeskMemory.exe"
exit /b %errorlevel%

:missing
echo Extract the entire ZIP first. Keep Start-DeskMemory.cmd next to the DeskMemory folder.
pause
exit /b 1
