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
APP_VERSION = "1.9.2"
BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 17891
YT_COOKIES_MODES = ("auto", "firefox", "chrome", "edge", "brave", "off")
AUDIO_FORMATS = ("mp3", "wav", "aiff", "flac")
KEY_NOTATIONS = ("camelot", "musical")

GITHUB_PROFILE_URL = "https://github.com/Van-Dokku"
GITHUB_RELEASES_URL = "https://github.com/Van-Dokku/sc-downloader/releases"
GITHUB_LATEST_URL = "https://github.com/Van-Dokku/sc-downloader/releases/latest"
GITHUB_ATOM_URL = "https://github.com/Van-Dokku/sc-downloader/releases.atom"
DEFAULT_METADATA_BLACKLIST = ("FREE DOWNLOAD", "FREE DL")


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


def get_custom_bridge_folder() -> str:
    """Путь к произвольной папке сохранения, выбранной через мост браузера (пустая строка = не выбрана)."""
    return str(load_settings().get("custom_bridge_folder") or "").strip()


def set_custom_bridge_folder(path: str | Path) -> str:
    """Сохраняет путь к произвольной папке для POST /api/pick-folder и POST /api/save-file."""
    val = str(path).strip() if path else ""
    s = load_settings()
    s["custom_bridge_folder"] = val
    save_settings(s)
    return val


def get_subscriber_hq() -> bool:
    """Включено ли повышенное качество скачивания для подписчиков (SC Go+ / YT Premium)."""
    return bool(load_settings().get("subscriber_hq", False))


def set_subscriber_hq(enabled: bool) -> bool:
    """Сохраняет настройку повышенного качества для подписчиков."""
    val = bool(enabled)
    s = load_settings()
    s["subscriber_hq"] = val
    save_settings(s)
    return val


def get_metadata_blacklist() -> list[str]:
    """Возвращает чёрный список подстрок для очистки названий и тегов треков."""
    s = load_settings()
    if not s.get("blacklist_initialized"):
        items = list(DEFAULT_METADATA_BLACKLIST)
        s["metadata_blacklist"] = items
        s["blacklist_initialized"] = True
        save_settings(s)
        return items
    raw = s.get("metadata_blacklist")
    if not isinstance(raw, list):
        return []
    return [str(x).strip() for x in raw if str(x).strip()]


def set_metadata_blacklist(items: list[str]) -> list[str]:
    """Сохраняет пользовательский чёрный список подстрок (поддерживает в т.ч. пустой список)."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in items:
        val = str(item).strip()
        if not val:
            continue
        low = val.lower()
        if low not in seen:
            seen.add(low)
            cleaned.append(val)
    s = load_settings()
    s["metadata_blacklist"] = cleaned
    s["blacklist_initialized"] = True
    save_settings(s)
    return cleaned


def get_notes_panel_open() -> bool:
    """Открыта ли правая панель DJ-заметок."""
    return bool(load_settings().get("notes_panel_open", True))


def set_notes_panel_open(enabled: bool) -> bool:
    """Сохраняет состояние открытия/сворачивания панели DJ-заметок."""
    val = bool(enabled)
    s = load_settings()
    s["notes_panel_open"] = val
    save_settings(s)
    return val


def normalize_audio_format(fmt: str | None) -> str:
    """Нормализует целевой формат аудио ('mp3', 'wav', 'aiff', 'flac')."""
    val = (fmt or "mp3").strip().lower().lstrip(".")
    return val if val in AUDIO_FORMATS else "mp3"


def get_audio_format() -> str:
    """Выбранный по умолчанию выходной формат аудио."""
    return normalize_audio_format(load_settings().get("audio_format"))


def set_audio_format(fmt: str) -> str:
    val = normalize_audio_format(fmt)
    s = load_settings()
    s["audio_format"] = val
    save_settings(s)
    return val


def get_bpm_key_enabled() -> bool:
    """Включён ли автоматический расчёт BPM и тональности (Camelot Key) при скачивании."""
    return bool(load_settings().get("bpm_key_enabled", True))


def set_bpm_key_enabled(enabled: bool) -> bool:
    val = bool(enabled)
    s = load_settings()
    s["bpm_key_enabled"] = val
    save_settings(s)
    return val


def get_player_volume() -> float:
    """Громкость встроенного мини-плеера [0.0..1.0]."""
    try:
        v = float(load_settings().get("player_volume", 0.85))
    except (TypeError, ValueError):
        v = 0.85
    return max(0.0, min(1.0, v))


def set_player_volume(volume: float) -> float:
    val = max(0.0, min(1.0, float(volume)))
    s = load_settings()
    s["player_volume"] = round(val, 3)
    save_settings(s)
    return val


def notes_export_dir() -> Path:
    """Папка с текстовыми файлами всех сохранённых DJ-заметок для открытия в Проводнике."""
    d = data_dir() / "DJ Notes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def logs_dir() -> Path:
    """Папка с ротируемыми логами работы приложения (%APPDATA%\\SCDownloader\\logs)."""
    d = data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_player_visible() -> bool:
    """Показана ли нижняя панель встроенного мини-плеера."""
    return bool(load_settings().get("player_visible", True))


def set_player_visible(visible: bool) -> bool:
    """Сохраняет видимость нижней панели мини-плеера."""
    val = bool(visible)
    s = load_settings()
    s["player_visible"] = val
    save_settings(s)
    return val


def normalize_key_notation(mode: str | None) -> str:
    """Нормализует систему записи тональностей: 'camelot' (8A) или 'musical' (Am)."""
    val = (mode or "camelot").strip().lower()
    return val if val in KEY_NOTATIONS else "camelot"


def get_key_notation() -> str:
    """Текущий режим отображения тональностей ('camelot' или 'musical')."""
    return normalize_key_notation(load_settings().get("key_notation"))


def set_key_notation(mode: str) -> str:
    val = normalize_key_notation(mode)
    s = load_settings()
    s["key_notation"] = val
    save_settings(s)
    return val


def get_layout_sizes() -> dict[str, int]:
    """Возвращает сохранённые пользователем размеры растягиваемых панелей интерфейса."""
    raw = load_settings().get("layout_sizes")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, int] = {}
    for k, v in raw.items():
        try:
            out[str(k)] = int(v)
        except (TypeError, ValueError):
            continue
    return out


def set_layout_size(key: str, value: int) -> None:
    """Сохраняет размер конкретной растягиваемой области интерфейса."""
    s = load_settings()
    cur = s.get("layout_sizes")
    if not isinstance(cur, dict):
        cur = {}
    cur[str(key)] = int(value)
    s["layout_sizes"] = cur
    save_settings(s)
