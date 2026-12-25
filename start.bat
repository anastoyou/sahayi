@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Setting up Sahayi for the first time...
  python -m venv .venv || goto failed
  .venv\Scripts\python -m pip install --disable-pip-version-check -r requirements.txt || goto failed
)
start "" ".venv\Scripts\pythonw.exe" -m sahayi
exit /b 0

:failed
echo.
echo Setup did not finish. Check that Python 3.12 is installed and you are online.
echo Delete the .venv folder before trying again.
pause
exit /b 1