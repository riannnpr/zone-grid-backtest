@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (echo Jalankan install.bat dulu. & pause & exit /b 1)
echo Membandingkan zona 50/75/100 vs 30/60/100 vs grid standar vs beli langsung (HYPE, 180 hari, 1h)
"venv\Scripts\python.exe" backtest.py --config configs\hype_zona.yaml --config configs\hype_zona_30_60_100.yaml --days 180
if exist results\grafik.png start "" results\grafik.png
pause
