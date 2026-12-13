"""
db.py — история скачиваний (вкладка «История»).

Хранится в маленькой базе данных SQLite — это один файл history.db в %APPDATA%\\SCDownloader.
SQLite встроен в Python, ничего устанавливать не нужно.

Таблица history — одна строка на одну ссылку:
  url           — ссылка (уникальна: при повторной загрузке строка обновляется, а не дублируется)
  title, artist — название и автор трека
  path          — где лежит скачанный файл
  status        — результат:
                    ok           — скачано с SoundCloud
                    ok_yt        — на SoundCloud закрыт, скачан с YouTube (SC → YouTube)
                    ok_direct_yt — скачано по ссылке YouTube
                    ok_sc_fb     — видео YouTube недоступно, скачано с SoundCloud (YouTube → SC)
                    drm          — трек недоступен нигде
                    error        — другая ошибка
  error         — пояснение (текст ошибки или откуда взят звук)
  downloaded_at — дата и время
"""
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from .config import data_dir

_DB_FILE = data_dir() / "history.db"
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s\),\"'<>]+", re.I)


def _conn() -> sqlite3.Connection:
    """Открывает соединение с базой. row_factory позволяет обращаться к полям по имени: row['title']."""
    conn = sqlite3.connect(_DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def init() -> None:
    """Создаёт таблицу при первом запуске и безопасно добавляет колонку source_url."""
    with _conn() as c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL UNIQUE,
                title TEXT,
                artist TEXT,
                path TEXT,
                status TEXT NOT NULL,
                error TEXT,
                downloaded_at TEXT NOT NULL,
                source_url TEXT DEFAULT ''
            )"""
        )
        cols = {row[1] for row in c.execute("PRAGMA table_info(history)").fetchall()}
        if "source_url" not in cols:
            c.execute("ALTER TABLE history ADD COLUMN source_url TEXT DEFAULT ''")
        # Совместимость со старыми версиями: ошибки DRM раньше хранились как 'error'
        c.execute("UPDATE history SET status='drm' WHERE status='error' AND error LIKE '%DRM%'")


def save(
    url: str,
    status: str,
    title: str = "",
    artist: str = "",
    path: str = "",
    error: str = "",
    source_url: str = "",
) -> None:
    """Добавить запись или обновить существующую (ON CONFLICT — если такая ссылка уже есть)."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    actual_src = (source_url or url or "").strip()
    with _conn() as c:
        old = c.execute("SELECT title, artist, source_url FROM history WHERE url=?", (url,)).fetchone()
        if old and not status.startswith("ok"):  # при неудаче не затираем известное название
            title, artist = title or old["title"], artist or old["artist"]
            actual_src = source_url or old["source_url"] or url
        c.execute(
            """INSERT INTO history (url, title, artist, path, status, error, downloaded_at, source_url)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(url) DO UPDATE SET title=excluded.title, artist=excluded.artist,
                 path=excluded.path, status=excluded.status, error=excluded.error,
                 downloaded_at=excluded.downloaded_at, source_url=excluded.source_url""",
            (url, title, artist, path, status, error, now, actual_src),
        )


def extract_urls_from_row(row) -> tuple[str, str]:
    """
    Возвращает `(actual_source_url, origin_url)` из записи истории.
    Если в старой записи колонка `source_url` ещё пуста, извлекает реальный URL
    фоллбэк-источника (YouTube / Bandcamp / SoundCloud / Dailymotion) из текста примечания `error`.
    """
    if not row:
        return ("", "")
    keys = set(row.keys()) if hasattr(row, "keys") else set()
    origin_url = str(row["url"] if "url" in keys else "").strip()
    saved_src = str(row["source_url"] if "source_url" in keys else "").strip()
    note_text = str(row["error"] if "error" in keys else "").strip()
    status = str(row["status"] if "status" in keys else "").strip()

    if saved_src:
        return (saved_src, origin_url or saved_src)

    if note_text and status in ("ok_yt", "ok_alt", "ok_sc_fb"):
        m = _URL_IN_TEXT_RE.search(note_text)
        if m:
            extracted = m.group(0).rstrip(".,;:")
            return (extracted, origin_url or extracted)

    return (origin_url, origin_url)


def find_sources_for_file(file_path: Path) -> tuple[str, str]:
    """
    Находит `(actual_source_url, origin_url)` в истории по пути аудиофайла,
    либо по имени файла / паре `artist - title` (если файл был перемещён вручную).
    """
    if not file_path:
        return ("", "")
    p_str = str(file_path)
    p_low = p_str.lower()
    name_low = file_path.name.lower()
    stem_low = file_path.stem.lower()
    # Срезаем возможный суффикс дубликата ' (2)'
    clean_stem_low = re.sub(r"\s*\(\d+\)$", "", stem_low).strip()

    with _conn() as c:
        exact = c.execute(
            "SELECT * FROM history WHERE LOWER(path)=? ORDER BY downloaded_at DESC, id DESC LIMIT 1",
            (p_low,),
        ).fetchone()
        if exact:
            return extract_urls_from_row(exact)

        rows = c.execute(
            "SELECT * FROM history WHERE status LIKE 'ok%' ORDER BY downloaded_at DESC, id DESC"
        ).fetchall()

    for r in rows:
        rp = str(r["path"] or "").strip()
        if rp:
            rp_obj = Path(rp)
            if rp_obj.name.lower() == name_low or rp_obj.stem.lower() in (stem_low, clean_stem_low):
                return extract_urls_from_row(r)
        art = str(r["artist"] or "").strip()
        tit = str(r["title"] or "").strip()
        combo = (f"{art} - {tit}" if art and tit else tit).lower()
        if combo and combo in (stem_low, clean_stem_low):
            return extract_urls_from_row(r)

    return ("", "")


def all_items() -> list[sqlite3.Row]:
    """Вся история, новые записи сверху."""
    with _conn() as c:
        return c.execute("SELECT * FROM history ORDER BY downloaded_at DESC, id DESC").fetchall()


def delete(item_id: int) -> None:
    with _conn() as c:
        c.execute("DELETE FROM history WHERE id=?", (item_id,))


def delete_many(item_ids: list[int]) -> int:
    """Удаляет выбранные записи истории за одну транзакцию и возвращает число удалённых строк."""
    ids = [int(i) for i in item_ids]
    if not ids:
        return 0
    deleted = 0
    with _conn() as c:
        for start in range(0, len(ids), 500):
            batch = ids[start:start + 500]
            placeholders = ",".join("?" for _ in batch)
            cur = c.execute(f"DELETE FROM history WHERE id IN ({placeholders})", batch)
            deleted += cur.rowcount or 0
    return deleted


def clear_all() -> int:
    """Полностью очищает таблицу истории скачиваний (файлы на диске не затрагиваются)."""
    with _conn() as c:
        cur = c.execute("DELETE FROM history")
        return cur.rowcount or 0


def update_path(old: str, new: str) -> None:
    """Файл переместили/переименовали — обновляем путь в истории."""
    with _conn() as c:
        c.execute("UPDATE history SET path=? WHERE path=?", (new, old))


def update_prefix(old_dir: str, new_dir: str) -> None:
    """Папку переместили/переименовали — обновляем пути всех файлов внутри неё."""
    with _conn() as c:
        for r in c.execute("SELECT id, path FROM history WHERE path LIKE ?", (old_dir + "\\%",)).fetchall():
            c.execute("UPDATE history SET path=? WHERE id=?", (new_dir + r["path"][len(old_dir):], r["id"]))
