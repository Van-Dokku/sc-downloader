@echo off
chcp 65001 >nul
rem ════════════════════════════════════════════════════════════════════
rem  build.bat — собирает программу в dist\SCDownloader\SCDownloader.exe
rem  и упаковывает архив для друзей в release\SCDownloader_v*.zip
rem ════════════════════════════════════════════════════════════════════
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Сначала запустите setup_dev.bat
    pause & exit /b 1
)

rem Иконку рисуем, только если её ещё нет (свою можно положить как icon.ico)
if not exist icon.ico .venv\Scripts\python.exe tools\make_icon.py

rem Параметры PyInstaller:
rem   --windowed            без чёрного окна консоли
rem   --collect-all ...     забрать файлы темы CustomTkinter
rem   --add-binary/--add-data  положить ffmpeg и иконку внутрь сборки
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --windowed --name SCDownloader ^
  --icon icon.ico ^
  --collect-all customtkinter ^
  --hidden-import mutagen.wave ^
  --hidden-import mutagen.id3 ^
  --hidden-import mutagen.aiff ^
  --hidden-import mutagen.flac ^
  --add-binary "bin\ffmpeg.exe;bin" ^
  --add-data "icon.ico;." ^
  --add-data "logo.png;." ^
  main.py || (pause & exit /b 1)

.venv\Scripts\python.exe tools\make_release.py || (pause & exit /b 1)
pause
