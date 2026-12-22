@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Installing JobRadar. This takes a few minutes.
set PY=python
where python >nul 2>nul || set PY=py -3
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3,12) else 1)" 2>nul
if errorlevel 1 (
  echo Python 3.12 or newer is required: https://www.python.org/downloads/  Tick "Add python.exe to PATH" during setup.
  pause
  exit /b 1
)
%PY% -m pip install --upgrade requests pyyaml playwright pypdf openpyxl tzdata anthropic
if errorlevel 1 goto fail
%PY% -m playwright install chromium
if errorlevel 1 goto fail
if not exist .env copy .env.example .env >nul
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath(\"Desktop\")+\"\JobRadar.lnk\"); $s.TargetPath=\"%~dp0start_jobradar.bat\"; $s.WorkingDirectory=\"%~dp0.\"; $s.Save()"
echo.
echo Done. A JobRadar shortcut is on your desktop. Next steps are in README.md.
pause
exit /b 0
:fail
echo Something failed to install. Take a screenshot of this window and send it to whoever shared the app.
pause
exit /b 1
