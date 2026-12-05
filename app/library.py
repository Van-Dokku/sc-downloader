"""
library.py — работа с папками, треками, обложками и временными диапазонами на диске.

Поддерживает строго 4 рабочих формата приложения: MP3, WAV, FLAC и AIFF (.aiff / .aif).
"""
from datetime import datetime
from pathlib import Path
import re
import shutil
import time

from mutagen import File as MutagenFile
from mutagen.aiff import AIFF
from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.wave import WAVE
from send2trash import send2trash

from .i18n import tr

# Строго форматы интерфейса: MP3, WAV, FLAC, AIFF
AUDIO_EXT = {".mp3", ".wav", ".flac", ".aiff", ".aif"}
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# Кэш «файл → (длительность, битрейт, секунды, kbps, bpm_str, bpm_int, key_str)»
_info_cache: dict[tuple[str, float, int], tuple[str, str, int, int, str, int, str]] = {}


class LibraryError(Exception):
    """Понятная пользователю ошибка файловой операции."""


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


def extract_cover_bytes(path: Path) -> bytes | None:
    """Извлекает встроенную обложку трека из тегов .mp3, .wav, .aiff или .flac."""
    if not path or not path.is_file():
        return None
    ext = path.suffix.lower()
    try:
        if ext == ".flac":
            fl = FLAC(str(path))
            if fl.pictures:
                return bytes(fl.pictures[0].data)
            return None
        if ext == ".wav":
            wf = WAVE(str(path))
            tags = wf.tags
        elif ext in (".aiff", ".aif"):
            af = AIFF(str(path))
            tags = af.tags
        elif ext == ".mp3":
            tags = ID3(str(path))
        else:
            return None
        if tags:
            apics = tags.getall("APIC")
            if apics and apics[0].data:
                return bytes(apics[0].data)
    except Exception:
        return None
    return None


def _ru_plural(n: int, one: str, few: str, many: str) -> str:
    m10 = n % 10
    m100 = n % 100
    if m10 == 1 and m100 != 11:
        return one
    if 2 <= m10 <= 4 and not (12 <= m100 <= 14):
        return few
    return many


def relative_age_info(timestamp: float, lang: str = "ru", now_ts: float | None = None) -> tuple[int, str, str]:
    """
    Вычисляет временной диапазон и подпись давности трека:
      • Первые 6 дней (0..6 дн.)
      • Неделя (7..13 дн.)
      • 2 недели (14..20 дн.)
      • 3 недели (21..29 дн.)
      • Месяц, 2 месяца .. 11 месяцев включительно (30..364 дн.)
      • Год и подсчёт годов (≥ 365 дн.)
    Возвращает: (индекс_группы, заголовок_раздела, подпись_в_колонке).
    """
    now = time.time() if now_ts is None else float(now_ts)
    if timestamp <= 0:
        return (999, "—", "—")
    diff_sec = max(0.0, now - float(timestamp))
    days = int(diff_sec // 86400)
    is_en = str(lang or "ru").lower().startswith("en")

    if days <= 6:
        sec_hdr = "First 6 days" if is_en else "Первые 6 дней"
        if days == 0:
            col = "Today" if is_en else "Сегодня"
        elif days == 1:
            col = "Yesterday" if is_en else "Вчера"
        else:
            col = f"{days} days ago" if is_en else f"{days} {_ru_plural(days, 'день', 'дня', 'дней')} назад"
        return (0, sec_hdr, col)

    if days <= 13:
        return (1, "1 week" if is_en else "Неделя", "1 week ago" if is_en else "1 неделю назад")

    if days <= 20:
        return (2, "2 weeks" if is_en else "2 недели", "2 weeks ago" if is_en else "2 недели назад")

    if days <= 29:
        return (3, "3 weeks" if is_en else "3 недели", "3 weeks ago" if is_en else "3 недели назад")

    if days < 365:
        months = min(11, max(1, days // 30))
        bucket = 3 + months  # 4..14
        if is_en:
            unit = "month" if months == 1 else "months"
            sec_hdr = f"{months} {unit}"
            col = f"{months} {unit} ago"
        else:
            if months == 1:
                sec_hdr = "Месяц"
                col = "1 месяц назад"
            else:
                word = _ru_plural(months, "месяц", "месяца", "месяцев")
                sec_hdr = f"{months} {word}"
                col = f"{months} {word} назад"
        return (bucket, sec_hdr, col)

    years = max(1, days // 365)
    bucket = 14 + years
    if is_en:
        unit = "year" if years == 1 else "years"
        sec_hdr = f"{years} {unit}"
        col = f"{years} {unit} ago"
    else:
        if years == 1:
            sec_hdr = "Год"
            col = "1 год назад"
        else:
            word = _ru_plural(years, "год", "года", "лет")
            sec_hdr = f"{years} {word}"
            col = f"{years} {word} назад"
    return (bucket, sec_hdr, col)


def parse_history_timestamp(dt_str: str) -> float:
    """Преобразует дату записи из БД истории ('YYYY-MM-DD HH:MM[:SS]') в Unix timestamp."""
    s = (dt_str or "").strip()
    if not s:
        return 0.0
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).timestamp()
        except ValueError:
            continue
    return 0.0


def _read_tag_str(tags, *keys: str) -> str:
    if not tags:
        return ""
    for k in keys:
        try:
            val = tags.get(k)
        except Exception:
            val = None
        if not val:
            continue
        if hasattr(val, "text") and val.text:
            return str(val.text[0]).strip()
        if isinstance(val, (list, tuple)) and val:
            return str(val[0]).strip()
        return str(val).strip()
    return ""


def _audio_info(path: Path, mtime: float, size: int) -> tuple[str, str, int, int, str, int, str]:
    """Возвращает ('ММ:СС', '320 kbps', sec, kbps, bpm_str, bpm_int, key_str) — с кэшированием."""
    key = (str(path), mtime, size)
    if key in _info_cache:
        return _info_cache[key]
    ext_lbl = path.suffix.lstrip(".").upper()
    if ext_lbl == "AIF":
        ext_lbl = "AIFF"
    result = ("—", ext_lbl or "—", 0, 0, "—", 0, "—")
    try:
        audio = MutagenFile(str(path))
        if audio is not None and getattr(audio, "info", None):
            sec = int(round(getattr(audio.info, "length", 0) or 0))
            kbps = int(round((getattr(audio.info, "bitrate", 0) or 0) / 1000))
            if not kbps and sec > 0:
                kbps = int(round((size * 8) / sec / 1000))
            tags = getattr(audio, "tags", None)
            raw_bpm = _read_tag_str(tags, "TBPM", "bpm", "BPM", "tmpo")
            bpm_int = 0
            if raw_bpm:
                m = re.search(r"\d+", raw_bpm)
                if m:
                    bpm_int = int(m.group(0))
            raw_key = _read_tag_str(tags, "TKEY", "initialkey", "INITIALKEY", "key")
            br_str = f"{ext_lbl} · {kbps}k" if ext_lbl in ("WAV", "AIFF", "FLAC") and kbps else (
                f"{kbps} kbps" if kbps else (ext_lbl or "—")
            )
            result = (
                f"{sec // 60:02d}:{sec % 60:02d}" if sec else "—",
                br_str,
                sec,
                kbps,
                str(bpm_int) if bpm_int else "—",
                bpm_int,
                raw_key or "—",
            )
    except Exception:
        pass
    _info_cache[key] = result
    return result


def tracks(folder: Path) -> list[dict]:
    """Все треки в папке (без подпапок) в разрешённых форматах MP3/WAV/FLAC/AIFF."""
    items = []
    for p in folder.iterdir():
        if p.is_file() and p.suffix.lower() in AUDIO_EXT:
            st = p.stat()
            dur, bitrate, sec, kbps, bpm_str, bpm_int, key_str = _audio_info(p, st.st_mtime, st.st_size)
            ext_norm = "aiff" if p.suffix.lower() == ".aif" else p.suffix.lstrip(".").lower()
            items.append({
                "path": p,
                "name": p.stem,
                "ext": ext_norm,
                "duration": dur,
                "duration_sec": sec,
                "bitrate": bitrate,
                "bitrate_kbps": kbps,
                "bpm": bpm_str,
                "bpm_int": bpm_int,
                "key": key_str,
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
        return src
    if src.is_dir() and is_within(dest_dir, src):
        raise LibraryError(tr("lib_cannot_move_into_self"))
    target = _unique(dest_dir / src.name)
    shutil.move(str(src), str(target))
    return target
