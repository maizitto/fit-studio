@echo off
rem FIT Studio for Windows: double-click this file.
setlocal
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && py -3 -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && python -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo FIT Studio needs Python 3.11 or later. Install it from https://www.python.org/downloads/ and open this file again.
  pause
  exit /b 1
)

if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>nul || rmdir /s /q .venv
)
if not exist .venv\Scripts\python.exe %PY% -m venv .venv || goto :failed

for /f %%h in ('.venv\Scripts\python.exe -c "import hashlib; print(hashlib.sha256(open('requirements.txt','rb').read()).hexdigest())"') do set "WANTED=%%h"
set "STAMP="
if exist .venv\requirements.sha256 set /p STAMP=<.venv\requirements.sha256
if not "%STAMP%"=="%WANTED%" (
  echo Setting up FIT Studio: downloading dependencies ^(first launch or after an update^).
  .venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt || goto :failed
  > .venv\requirements.sha256 echo %WANTED%
)
.venv\Scripts\python.exe run.py %*
exit /b %errorlevel%

:failed
echo Setup failed. Check your internet connection and try again.
pause
exit /b 1
