@echo off
rem arayuzu_ac.bat - Cift tiklayinca web arayuzunu acar (Windows).
rem Tarayicida http://127.0.0.1:8000 acilir. Kapatmak icin bu pencerede Ctrl+C.
chcp 65001 >nul
cd /d "%~dp0"

if not exist "venv\Scripts\activate.bat" (
  echo venv bulunamadi. README'deki kurulum adimlarini yap.
  pause
  exit /b 1
)
call "venv\Scripts\activate.bat"
python arayuz.py %*
pause
