@echo off
title Mail Popup setup
cd /d "%~dp0"
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY goto nopython
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul || goto nopython
echo Installing the password helper - keyring...
%PY% -m pip install --user --quiet --disable-pip-version-check keyring
%PY% mail_popup.py --setup
echo.
pause
exit /b 0

:nopython
echo Python 3.9 or newer isn't installed yet.
echo Download it from https://www.python.org/downloads/
echo During install, tick "Add python.exe to PATH". Then double-click this file again.
echo.
pause
exit /b 1
