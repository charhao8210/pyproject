@echo off
rem Double-click to start. The first run makes .venv and installs the packages.
rem Keep this file ASCII with CRLF line ends: cmd misreads anything else.
setlocal
cd /d "%~dp0"
title Code Visual Debugger
set "VENV=.venv\Scripts\python.exe"

if not exist requirements.txt (
    echo Extract the whole ZIP first, then run start.bat from the extracted folder.
    goto failed
)
"%VENV%" -c "import fastapi, jinja2, pydantic, uvicorn" >nul 2>nul && goto run

set "PYTHON="
for %%P in ("py -3" "python") do if not defined PYTHON (
    %%~P -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PYTHON=%%~P"
)
if not defined PYTHON (
    echo Python 3.11 or newer was not found.
    echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
    echo then run start.bat again.
    goto failed
)
echo First run: installing the packages. This needs the internet and takes about a minute.
%PYTHON% -m venv .venv || goto failed
"%VENV%" -m pip install --disable-pip-version-check -r requirements.txt || goto failed

:run
"%VENV%" -m app && exit /b 0

:failed
echo.
echo Code Visual Debugger did not start. See the message above.
pause
exit /b 1
