"""
library.py — работа с папками и треками на диске (вкладка «Библиотека»).

Здесь нет ничего про интерфейс: только операции с файлами.
Интерфейс (ui.py) вызывает эти функции и показывает результат.
"""
import re
import shutil
from datetime import datetime
from pathlib import Path

from mutagen import File as MutagenFile   # читает длительность и битрейт аудиофайлов
from send2trash import send2trash         # удаляет в Корзину Windows, а не навсегда

from .i18n import tr

# Какие файлы считаем треками
AUDIO_EXT = {".mp3", ".m4a", ".opus", ".ogg", ".wav", ".flac", ".aiff", ".aif"}
# Символы, которые Windows запрещает в именах файлов и папок
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# Кэш «файл → (длительность, битрейт, секунды, kbps)». Ключ включает время изменения и размер файла,
# поэтому если файл заменили — данные перечитаются. Без кэша при каждом обновлении списка
# пришлось бы заново открывать КАЖДЫЙ файл папки (на сотнях треков это заметно тормозит).
_info_cache: dict[tuple[str, float, int], tuple[str, str, int, int]] = {}


class LibraryError(Exception):
    """Понятная пользователю ошибка (показывается в окошке)."""


def is_within(path: Path, root: Path) -> bool:
    """Лежит ли path внутри папки root (защита от операций за пределами библиотеки)."""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def clean_name(name: str) -> str:
    """Проверяет имя, которое ввёл пользователь, и убирает пробелы/точки по краям."""
    name = name.strip().rstrip(".")
    if not name or _BAD_CHARS.search(name):
        raise LibraryError(tr("lib_bad_name"))
    return name


def subfolders(folder: Path) -> list[Path]:
    """Список подпапок, отсортированный по алфавиту."""
    return sorted((p for p in folder.iterdir() if p.is_dir()), key=lambda p: p.name.lower())


def _audio_info(path: Path, mtime: float, size: int) -> tuple[str, str, int, int]:
    """Возвращает ('ММ:СС', '320 kbps', sec, kbps) для файла — с кэшированием."""
    key = (str(path), mtime, size)
    if key in _info_cache:
        return _info_cache[key]
    result = ("—", "—", 0, 0)
    try:
        audio = MutagenFile(str(path))
        if audio is not None and getattr(audio, "info", None):
            sec = int(round(getattr(audio.info, "length", 0) or 0))
            kbps = int(round((getattr(audio.info, "bitrate", 0) or 0) / 1000))
            result = (
                f"{sec // 60:02d}:{sec % 60:02d}" if sec else "—",
                f"{kbps} kbps" if kbps else "—",
                sec,
                kbps,
            )
    except Exception:
        pass  # битый файл — просто покажем прочерки
    _info_cache[key] = result
    return result


def tracks(folder: Path) -> list[dict]:
    """Все треки в папке (без подпапок) с данными для таблицы и сортировки."""
    items = []
    for p in folder.iterdir():
        if p.is_file() and p.suffix.lower() in AUDIO_EXT:
            st = p.stat()
            dur, bitrate, sec, kbps = _audio_info(p, st.st_mtime, st.st_size)
            items.append({
                "path": p,
                "name": p.stem,                       # имя без расширения
                "duration": dur,
                "duration_sec": sec,
                "bitrate": bitrate,
                "bitrate_kbps": kbps,
                "size_mb": st.st_size / 1024 / 1024,
                "date": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "mtime": st.st_mtime,
            })
    return sorted(items, key=lambda t: t["name"].lower())


def create_folder(parent: Path, name: str) -> Path:
    new = parent / clean_name(name)
    if new.exists():
        raise LibraryError(tr("lib_folder_exists"))
    new.mkdir()
    return new


def rename(path: Path, new_name: str) -> Path:
    """Переименование файла (расширение сохраняется) или папки."""
    new = path.with_name(clean_name(new_name) + (path.suffix if path.is_file() else ""))
    if new.exists():
        raise LibraryError(tr("lib_item_exists"))
    return path.rename(new)


def delete(path: Path, root: Path) -> None:
    """Удаление в Корзину (можно восстановить). Корень библиотеки удалить нельзя."""
    if path.resolve() == root.resolve() or not is_within(path, root):
        raise LibraryError(tr("lib_cannot_delete_root"))
    send2trash(str(path))


def _unique(dest: Path) -> Path:
    """Если файл уже есть — подбираем имя 'Трек (1).mp3', 'Трек (2).mp3'…"""
    if not dest.exists():
        return dest
    n = 1
    while True:
        cand = dest.with_name(f"{dest.stem} ({n}){dest.suffix}")
        if not cand.exists():
            return cand
        n += 1


def move(src: Path, dest_dir: Path, root: Path) -> Path:
    """Переместить файл или папку в папку dest_dir. Возвращает новый путь."""
    if not (is_within(src, root) and is_within(dest_dir, root)):
        raise LibraryError(tr("lib_outside_root"))
    if src.resolve() == root.resolve():
        raise LibraryError(tr("lib_cannot_move_root"))
    if src.parent.resolve() == dest_dir.resolve():
        return src  # уже там
    if src.is_dir() and is_within(dest_dir, src):
        raise LibraryError(tr("lib_cannot_move_into_self"))
    target = _unique(dest_dir / src.name)
    shutil.move(str(src), str(target))
    return target
