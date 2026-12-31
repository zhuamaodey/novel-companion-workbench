@echo off
setlocal
cd /d "%~dp0"
set "PYDIR="
if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYDIR=%~dp0.venv\Scripts"
if not defined PYDIR if exist "E:\aidamoxingruanjian\anaconda\pythonw.exe" set "PYDIR=E:\aidamoxingruanjian\anaconda"
if not defined PYDIR for %%I in (pythonw.exe) do set "PYDIR=%%~dp$PATH:I"
if not defined PYDIR goto :missing
set "PATH=%PYDIR%;%PYDIR%\Library\bin;%PYDIR%\Scripts;%PATH%"
"%PYDIR%\python.exe" -B -X utf8 -c "import companion.panel" || goto :missing
if /i "%~1"=="--check" exit /b 0
start "" "%PYDIR%\pythonw.exe" -B -X utf8 "%~dp0main.py"
exit /b 0
:missing
echo Python or dependencies missing. See README.md in this folder.
pause
exit /b 1
