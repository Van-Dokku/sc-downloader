"""
config.py — пути и настройки приложения.

Где что хранится:
  • музыка          — по умолчанию «Музыка\\SC Downloader» (можно сменить в приложении);
  • история/настройки — %APPDATA%\\SCDownloader (history.db и settings.json);
  • ffmpeg.exe      — в папке bin/ рядом с программой (или внутри собранного .exe).
"""
import json
import os
import sys
from pathlib import Path

APP_NAME = "SC Downloader"
APP_VERSION = "1.4"
BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 17891
YT_COOKIES_MODES = ("auto", "firefox", "chrome", "edge", "brave", "off")


def base_dir() -> Path:
    """
    Папка с ресурсами программы.
    Когда приложение собрано PyInstaller'ом в .exe, sys.frozen = True, а файлы лежат
    во временной/внутренней папке sys._MEIPASS. При запуске из исходников — это корень проекта.
    """
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def resource(name: str) -> Path:
    """Путь к файлу-ресурсу (например, иконке) — работает и в .exe, и из исходников."""
    return base_dir() / name


def data_dir() -> Path:
    """Папка для служебных данных. У каждого пользователя Windows — своя."""
    d = Path(os.environ.get("APPDATA", Path.home())) / "SCDownloader"
    d.mkdir(parents=True, exist_ok=True)
    return d


def ffmpeg_dir() -> Path:
    return base_dir() / "bin"


def default_music_root() -> Path:
    return Path.home() / "Music" / APP_NAME


def _settings_file() -> Path:
    return data_dir() / "settings.json"


def load_settings() -> dict:
    """Читает settings.json. Если файла нет или он повреждён — пустые настройки."""
    try:
        return json.loads(_settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(settings: dict) -> None:
    _settings_file().write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")


def get_music_root() -> Path:
    """Корневая папка библиотеки (создаётся, если её нет)."""
    root = Path(load_settings().get("music_root") or default_music_root())
    root.mkdir(parents=True, exist_ok=True)
    return root


def set_music_root(path: Path) -> None:
    s = load_settings()
    s["music_root"] = str(path)
    save_settings(s)


def normalize_lang(lang: str | None) -> str:
    """Нормализует код языка: 'en' или 'ru' (по умолчанию 'ru')."""
    if lang and str(lang).strip().lower().startswith("en"):
        return "en"
    return "ru"


def get_lang() -> str:
    """Текущий язык интерфейса ('ru' или 'en')."""
    return normalize_lang(load_settings().get("lang"))


def set_lang(lang: str) -> str:
    """Сохраняет выбранный язык интерфейса в settings.json."""
    code = normalize_lang(lang)
    s = load_settings()
    s["lang"] = code
    save_settings(s)
    return code


def normalize_yt_cookies(mode: str | None) -> str:
    """Нормализует режим cookies для YouTube ('auto', 'firefox', 'chrome', 'edge', 'brave', 'off')."""
    val = (mode or "auto").strip().lower()
    return val if val in YT_COOKIES_MODES else "auto"


def get_yt_cookies_browser() -> str:
    """Откуда брать личные cookies YouTube при проверке на бота."""
    return normalize_yt_cookies(load_settings().get("yt_cookies_browser"))


def set_yt_cookies_browser(mode: str) -> str:
    val = normalize_yt_cookies(mode)
    s = load_settings()
    s["yt_cookies_browser"] = val
    save_settings(s)
    return val


def get_sync_mode() -> bool:
    """Включена ли единая папка скачивания (Desktop + Firefox)."""
    return bool(load_settings().get("sync_mode", False))


def set_sync_mode(enabled: bool) -> bool:
    val = bool(enabled)
    s = load_settings()
    s["sync_mode"] = val
    save_settings(s)
    return val


def get_sync_folder() -> str:
    """Путь к единой папке скачивания (пустая строка = ещё не выбрана)."""
    return str(load_settings().get("sync_folder") or "").strip()


def set_sync_folder(path: str | Path) -> str:
    val = str(path).strip() if path else ""
    s = load_settings()
    s["sync_folder"] = val
    save_settings(s)
    return val
