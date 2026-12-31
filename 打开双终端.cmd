@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYDIR="
if exist "%~dp0.venv\Scripts\python.exe" set "PYDIR=%~dp0.venv\Scripts"
if not defined PYDIR if exist "E:\aidamoxingruanjian\anaconda\python.exe" set "PYDIR=E:\aidamoxingruanjian\anaconda"
if not defined PYDIR for %%I in (python.exe) do set "PYDIR=%%~dp$PATH:I"
if not defined PYDIR goto :missing
set "PATH=%PYDIR%;%PYDIR%\Library\bin;%PYDIR%\Scripts;%PATH%"
if /i "%~1"=="--check" goto :check
if not "%~1"=="" exit /b 2
"%PYDIR%\python.exe" -B -X utf8 "%~dp0dual.py"
if errorlevel 1 goto :error
exit /b 0
:check
"%PYDIR%\python.exe" -B -X utf8 "%~dp0dual.py" --check
exit /b %errorlevel%
:missing
echo Python not found. See README.md.
if /i "%~1"=="--check" exit /b 1
:error
pause
exit /b 1
