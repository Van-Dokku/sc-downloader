@echo off
chcp 65001 >nul
rem Создаёт ярлык «SC Downloader» на рабочем столе и в меню «Пуск».
cd /d "%~dp0"
if not exist "SCDownloader.exe" (
    echo [!] Не найден SCDownloader.exe. Сначала РАСПАКУЙТЕ архив целиком, а потом запустите этот файл.
    pause & exit /b 1
)
set "TARGET=%~dp0SCDownloader.exe"
powershell -NoProfile -Command ^
  "$w = New-Object -ComObject WScript.Shell;" ^
  "foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {" ^
  "  $s = $w.CreateShortcut((Join-Path $dir 'SC Downloader.lnk'));" ^
  "  $s.TargetPath = $env:TARGET; $s.WorkingDirectory = Split-Path $env:TARGET; $s.IconLocation = $env:TARGET + ',0'; $s.Save() }"
if errorlevel 1 (
    echo [!] Не получилось создать ярлык. Можно просто запускать SCDownloader.exe из этой папки.
) else (
    echo Готово! Ярлык «SC Downloader» появился на рабочем столе и в меню «Пуск».
    echo Важно: не перемещайте и не удаляйте эту папку — ярлык ведёт сюда.
)
pause
