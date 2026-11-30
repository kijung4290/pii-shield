@echo off
setlocal
cd /d "%~dp0"

set "PY_EXE=C:\Users\Owner\AppData\Local\Programs\Python\Python313\python.exe"
if not exist "%PY_EXE%" (
  for /f "delims=" %%P in ('where python 2^>nul') do (
    set "PY_EXE=%%P"
    goto :found_py
  )
  echo Python 3.10 이상이 필요합니다.
  pause
  exit /b 1
)

:found_py
echo [PII 쉴드] 로컬 개인정보 비식별화 서버를 시작합니다...
"%PY_EXE%" server.py --open
if errorlevel 1 pause
