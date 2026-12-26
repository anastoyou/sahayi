@echo off
setlocal
cd /d "%~dp0"
set "SYS=%SystemRoot%\System32"
set "PY=.venv\Scripts\python.exe"
set "UV=.tools\uv.exe"

rem Ready when Python runs and the installed list matches requirements.txt.
"%PY%" -c "" >nul 2>&1 || goto setup
"%SYS%\fc.exe" /b requirements.txt .venv\installed.txt >nul 2>&1 || goto setup

:run
start "" ".venv\Scripts\pythonw.exe" -m sahayi
exit /b 0

:setup
echo Setting up Sahayi. This happens once and takes a few minutes...
if exist "%UV%" goto python
rem uv is a small installer that also brings its own Python.
if not exist .tools mkdir .tools
"%SYS%\curl.exe" -fL --retry 3 -o .tools\uv.zip https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip || goto failed
"%SYS%\tar.exe" -xf .tools\uv.zip -C .tools || goto failed
del .tools\uv.zip

:python
"%PY%" -c "" >nul 2>&1 && goto packages
"%UV%" venv --clear --managed-python --python 3.12 .venv || goto failed

:packages
"%UV%" pip install --python "%PY%" -r requirements.txt || goto failed
copy /y requirements.txt .venv\installed.txt >nul || goto failed
goto run

:failed
echo.
echo Setup did not finish. Check the internet connection, then run start.bat again.
pause
exit /b 1
