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
import sqlite3
from datetime import datetime

from .config import data_dir

_DB_FILE = data_dir() / "history.db"


def _conn() -> sqlite3.Connection:
    """Открывает соединение с базой. row_factory позволяет обращаться к полям по имени: row['title']."""
    conn = sqlite3.connect(_DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def init() -> None:
    """Создаёт таблицу при первом запуске."""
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
                downloaded_at TEXT NOT NULL
            )"""
        )
        # Совместимость со старыми версиями: ошибки DRM раньше хранились как 'error'
        c.execute("UPDATE history SET status='drm' WHERE status='error' AND error LIKE '%DRM%'")


def save(url: str, status: str, title: str = "", artist: str = "", path: str = "", error: str = "") -> None:
    """Добавить запись или обновить существующую (ON CONFLICT — если такая ссылка уже есть)."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with _conn() as c:
        old = c.execute("SELECT title, artist FROM history WHERE url=?", (url,)).fetchone()
        if old and not status.startswith("ok"):  # при неудаче не затираем известное название
            title, artist = title or old["title"], artist or old["artist"]
        c.execute(
            """INSERT INTO history (url, title, artist, path, status, error, downloaded_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(url) DO UPDATE SET title=excluded.title, artist=excluded.artist,
                 path=excluded.path, status=excluded.status, error=excluded.error,
                 downloaded_at=excluded.downloaded_at""",
            (url, title, artist, path, status, error, now),
        )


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
