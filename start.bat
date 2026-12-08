@echo off
setlocal
cd /d "%~dp0"

set "PY_CMD="
where python >nul 2>&1 && set "PY_CMD=python"
if not defined PY_CMD (
  where py >nul 2>&1 && set "PY_CMD=py -3"
)

if not defined PY_CMD (
  echo [LOI] Khong tim thay Python 3.10+ tren may. Vui long cai dat Python roi chay lai.
  pause
  exit /b 1
)

echo [FlowAffiliate Studio] Dang khoi dong cau noi tai http://127.0.0.1:8765 ...
start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8765/"
%PY_CMD% "%~dp0server.py"
if errorlevel 1 (
  echo.
  echo [LOI] Server da dung voi ma loi %errorlevel%.
  pause
  exit /b %errorlevel%
)
