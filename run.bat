@echo off
chcp 65001 >nul
rem run.bat — запуск программы из исходного кода (для разработки).
rem Перед первым запуском выполните setup_dev.bat.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Сначала запустите setup_dev.bat
    pause & exit /b 1
)
.venv\Scripts\python.exe main.py
