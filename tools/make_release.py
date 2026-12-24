"""
make_release.py — собирает архив для друзей из уже собранной программы (dist/SCDownloader).

Структура архива:
    SC Downloader/
        SCDownloader.exe                      ← запуск программы
        _internal/                            ← служебные файлы (не трогать)
        Создать ярлык на рабочем столе.bat
        ПРОЧТИ МЕНЯ.txt
        source/                               ← исходный код с комментариями
"""
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.config import APP_VERSION  # noqa: E402  (импорт после настройки пути)

DIST = ROOT / "dist" / "SCDownloader"
RELEASE_FILES = ROOT / "tools" / "release_files"
OUT_DIR = ROOT / "release"
TOP = "SC Downloader"

# Что из проекта кладём в source/ (без .venv, build, dist и тяжёлого ffmpeg.exe)
SOURCE_ITEMS = ["app", "tools", "main.py", "SCDownloader.spec", "requirements.txt", "setup_dev.bat", "run.bat",
                "build.bat", "icon.ico", "logo.png", "README.md", "README.ru.md", "LICENSE", ".gitignore"]


def add_tree(zf: zipfile.ZipFile, src: Path, arc_prefix: str) -> None:
    """Добавляет файл или папку целиком в архив (пропуская кэш Python)."""
    files = [src] if src.is_file() else sorted(p for p in src.rglob("*") if p.is_file())
    for f in files:
        if "__pycache__" in f.parts or f.suffix == ".pyc":
            continue
        rel = f.name if src.is_file() else f.relative_to(src).as_posix()
        zf.write(f, f"{arc_prefix}/{rel}")


def main() -> None:
    if not (DIST / "SCDownloader.exe").exists():
        sys.exit("Не найдена сборка dist/SCDownloader — сначала запустите build.bat")
    OUT_DIR.mkdir(exist_ok=True)
    zip_path = OUT_DIR / f"SCDownloader_v{APP_VERSION}.zip"
    zip_path.unlink(missing_ok=True)

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        add_tree(zf, DIST, TOP)                                   # программа
        for f in RELEASE_FILES.iterdir():                         # ярлык + инструкция
            zf.write(f, f"{TOP}/{f.name}")
        for item in SOURCE_ITEMS:                                 # исходники
            p = ROOT / item
            if p.exists():
                add_tree(zf, p, f"{TOP}/source/{item}" if p.is_dir() else f"{TOP}/source")

    size = zip_path.stat().st_size / 1024 / 1024
    print(f"Архив готов: {zip_path}  ({size:.0f} МБ)")
    shutil.rmtree(ROOT / "build", ignore_errors=True)            # временные файлы PyInstaller


if __name__ == "__main__":
    main()
