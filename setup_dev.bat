@echo off
chcp 65001 >nul
rem ════════════════════════════════════════════════════════════════════
rem  setup_dev.bat — ОДИН РАЗ подготавливает проект к разработке:
rem    1) создаёт виртуальное окружение .venv (отдельный Python для проекта)
rem    2) устанавливает библиотеки из requirements.txt
rem    3) кладёт ffmpeg.exe в папку bin\
rem  Нужен установленный Python 3.10+ (https://www.python.org/downloads/,
rem  при установке отметьте галочку "Add python.exe to PATH").
rem ════════════════════════════════════════════════════════════════════
cd /d "%~dp0"

rem Ищем Python: сначала через лаунчер py, потом просто python
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY python --version >nul 2>&1 && set "PY=python"
if not defined PY (
    echo [!] Python не найден. Установите его с https://www.python.org/downloads/
    pause & exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo === Создаю виртуальное окружение .venv ...
    %PY% -m venv .venv || (pause & exit /b 1)
)

echo === Устанавливаю библиотеки ...
.venv\Scripts\python.exe -m pip install --upgrade pip >nul
.venv\Scripts\python.exe -m pip install -r requirements.txt || (pause & exit /b 1)

echo === Копирую ffmpeg.exe в bin\ ...
if not exist bin mkdir bin
.venv\Scripts\python.exe -c "import imageio_ffmpeg, shutil; shutil.copy(imageio_ffmpeg.get_ffmpeg_exe(), r'bin\ffmpeg.exe')" || (pause & exit /b 1)

echo.
echo Готово! Запуск из исходников: run.bat     Сборка .exe: build.bat
pause
