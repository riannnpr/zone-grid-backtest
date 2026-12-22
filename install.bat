@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (
  py -3 -m venv venv 2>nul || python -m venv venv
)
if not exist "venv\Scripts\python.exe" (
  echo Python tidak ditemukan. Install Python 3.10+ dari python.org lalu jalankan lagi.
  pause & exit /b 1
)
"venv\Scripts\python.exe" -m pip install -q --upgrade pip
"venv\Scripts\python.exe" -m pip install -q -r requirements.txt && echo SELESAI. Jalankan contoh.bat
pause
