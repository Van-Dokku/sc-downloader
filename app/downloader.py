"""
downloader.py — «мотор» приложения: получает ссылку и превращает её в готовый MP3-файл.

Общая схема
-----------
    Ссылка SoundCloud
        │
        ├─► 1 запрос к API SoundCloud → получаем карточку трека (название, артист, обложка, потоки)
        │
        ├─► трек открыт?  ── да ──► БЫСТРАЯ загрузка ──► ffmpeg → MP3 ──► теги + обложка ──► готово
        │
        └─► нет (DRM / блок в регионе / только 30-сек превью)
                └─► ищем тот же трек на YouTube, сверяем длительность ──► MP3 + теги SoundCloud

    Ссылка YouTube
        └─► yt-dlp скачивает аудио ──► MP3 ──► параллельно ищем трек на SoundCloud,
            чтобы взять оттуда квадратную обложку, альбом, лейбл, ISRC

Какие инструменты используются
------------------------------
* yt-dlp  — библиотека, которая «разговаривает» с SoundCloud и YouTube и умеет скачивать аудио;
* ffmpeg  — программа-конвертер (лежит в папке bin/), перекодирует аудио в MP3;
* mutagen — библиотека для записи тегов (название, артист, обложка…) внутрь MP3.

Почему загрузка быстрая (что оптимизировано)
--------------------------------------------
1. К API SoundCloud обращаемся ОДИН раз и переиспользуем ответ
   (стандартный путь yt-dlp делал 2–3 одинаковых запроса).
2. Из всех вариантов аудиопотока сами выбираем один лучший — yt-dlp не опрашивает остальные.
3. Трек на SoundCloud обычно нарезан на десятки маленьких кусочков (формат HLS).
   Качаем их не по одному, а в FRAGMENT_THREADS параллельных потоков.
4. Обложку скачиваем одновременно с аудио (в фоне), а теги пишем одним проходом через mutagen —
   без лишних запусков ffmpeg.
5. «Ключ» доступа к API SoundCloud (client_id) получаем заранее, при запуске приложения (warmup).

Важно: защищённые (зашифрованные DRM) потоки этот код никогда не скачивает и не расшифровывает.
Для таких треков используется только поиск открытой версии на YouTube.
"""
import contextlib
import errno
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterator

import yt_dlp
from mutagen import File as MutagenFile
from mutagen.aiff import AIFF
from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    APIC,
    ID3,
    ID3NoHeaderError,
    TALB,
    TBPM,
    TCON,
    TDRC,
    TIT2,
    TKEY,
    TPE1,
    TPUB,
    TSRC,
    TXXX,
    WOAS,
)
from mutagen.wave import WAVE

from . import audio_analysis, blacklist, config, logger
from .config import ffmpeg_dir
from .i18n import tr

# Тип функции, через которую мотор сообщает интерфейсу о прогрессе:
# первый аргумент — доля выполнения от 0.0 до 1.0, второй — текст для строки статуса.
ProgressCallback = Callable[[float, str], None]


# ════════════════════════════════════════════════════════════════════════════
#  НАСТРОЙКИ — их можно смело менять и экспериментировать
# ════════════════════════════════════════════════════════════════════════════
FRAGMENT_THREADS = 8        # сколько кусочков HLS-потока качать одновременно
MP3_BITRATE = "320"         # битрейт итогового MP3 в kbps (CBR — постоянный битрейт)
MP3_COMPRESSION_LEVEL = 7   # оптимальный уровень сжатия libmp3lame для быстрого CBR 320 kbps (R4)
MAX_DURATION_DIFF = 8.0     # строгий допуск длительности (сек), отсекающий клипы со вставками и концерты
ALT_MAX_DURATION_DIFF = 4.0 # ещё более строгий допуск для альтернативных площадок (SC-копии, Bandcamp, DM)
HTTP_TIMEOUT = 10           # таймаут простых HTTP-запросов (сек)
_HEADERS = {"User-Agent": "Mozilla/5.0"}  # представляемся браузером при простых запросах

# Регулярные выражения (шаблоны для поиска в тексте)
_SC_RE = re.compile(r"^https?://([\w-]+\.)?(soundcloud\.com|snd\.sc)/\S+$", re.I)
_YT_RE = re.compile(r"^https?://([\w-]+\.)?(youtube\.com|youtu\.be)/\S+$", re.I)
_WORD_RE = re.compile(r"[\wа-яё]+", re.I)                     # «слова» для сравнения названий
_ALNUM_SPLIT_RE = re.compile(r"[a-zа-яё]+|\d+", re.I)         # разбиение слитных ников ('pig1987' → 'pig', '1987')
_NON_ALNUM_RE = re.compile(r"[^0-9a-zа-яё]+", re.I)
_BAD_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')    # символы, запрещённые в Windows

# Двусторонние маркеры версий: оригинал не должен путаться с ремиксом/VIP/лайвом/эдитом и наоборот
_SYMMETRIC_VARIANTS = {
    "remix", "vip", "bootleg", "flip", "mashup",
    "instrumental", "acapella", "live", "concert", "acoustic",
    "nightcore", "daycore", "slowed", "sped", "cover",
    "edit", "rework", "remake", "dub", "extended", "radio", "demo",
    "orchestral", "symphonic", "piano", "guitar", "lofi",
    # Русскоязычные эквиваленты для Rutube / Яндекс Музыки / YouTube
    "ремикс", "бутлег", "мэшап", "инструментал", "минус", "минусовка",
    "акапелла", "лайв", "концерт", "акустика", "кавер", "эдит", "демо",
}
# Односторонний «шум» лайвов, переводов, реакций и трибьютов (отсекаем, если нет в оригинале)
_ONEWAY_BAD_VARIANTS = {
    "karaoke", "reverb", "8d", "16d", "3d", "spatial", "boosted", "earrape",
    "reaction", "review", "tutorial", "lesson", "tabs", "chords",
    "teaser", "trailer", "snippet", "preview", "leak", "parody", "tribute", "ringtone",
    "shorts", "compilation", "megamix", "medley", "gameplay", "amv", "gmv",
    "boiler", "festival", "coachella", "tomorrowland", "glastonbury", "lollapalooza",
    "tinydesk", "kexp", "freestyle", "cypher", "rehearsal", "fancam", "crowd",
    "tour", "session", "sessions", "performance", "b2b",
    "originally", "performed",
    # Русскоязычные маркеры переводов, субтитров, каверов и перезаливов
    "караоке", "перевод", "субтитры", "субтитрами", "озвучка",
    "реакция", "обзор", "разбор", "урок", "аккорды", "табы",
    "тизер", "трейлер", "сниппет", "превью", "пародия", "трибьют", "рингтон",
    "шортс", "сборник", "мегамикс", "геймплей", "фестиваль", "репетиция", "фанкам",
}
_LIVE_OR_SET_RE = re.compile(
    r"(?:\blive\s+(?:at|in|from|on|@)\b|\bdj\s*set\b|\bfull\s*set\b|\blive\s*set\b|"
    r"\bradio\s*rip\b|\btiny\s*desk\b|\bboiler\s*room\b|\bbass\s*boosted\b)",
    re.I,
)
_MUSIC_VIDEO_RE = re.compile(
    r"(?:\bofficial\s+music\s+video\b|\bmusic\s+video\b|\bofficial\s+video\b|[\(\[]\s*m/?v\s*[\)\]])",
    re.I,
)
_OFFICIAL_AUDIO_RE = re.compile(
    r"(?:\bofficial\s+audio\b|[\(\[]\s*audio\s*[\)\]]|\bprovided\s+to\s+youtube\s+by\b)",
    re.I,
)
_STOP_WORDS = {"feat", "ft", "prod", "by"}
_SAFE_CAND_EXTRA_TOKENS = {
    "official", "audio", "music", "video", "hd", "hq", "4k", "mv",
    "lyrics", "lyric", "visualizer", "original", "mix", "remastered", "remaster",
    "explicit", "clean", "topic", "auto", "generated",
}

# «Мусор» в названиях треков на YouTube и SoundCloud: (Official Audio), (Original Mix), [FREE DL] и т.п.
# ВАЖНО: Extended Mix и Radio Edit НЕ вырезаются, чтобы не путать разные по хронометражу версии!
_TITLE_NOISE_RE = re.compile(
    r"\s*[\(\[]\s*(?:"
    r"official\s*(?:music\s*)?(?:video|audio|visualizer|lyric\s*video|stream)?|"
    r"lyrics?|lyric\s*video|audio|video|visualizer|hd|hq|4k|mv|"
    r"original\s*mix|"
    r"out\s*now[^\)\]]*|free\s*(?:dl|download)[^\)\]]*|premiere|"
    r"prod\.?\s*(?:by\s*)?[^\)\]]*"
    r")\s*[\)\]]",
    re.I,
)
_TRAILING_PROD_RE = re.compile(r"\s+\b(?:prod\.?\s+by|prod\.)\s+.+$", re.I)
_FEAT_RE = re.compile(
    r"\s*(?:[\(\[]\s*\b(?:feat|ft|featuring|with)\b\.?\s+[^\)\]]+[\)\]]|\b(?:feat|ft|featuring)\b\.?\s+.+)$",
    re.I,
)

# Запомненный рабочий браузер с cookies YouTube (чтобы не перебирать заново)
_working_cookie_browser: str | None = None
_cookie_warn_lock = threading.Lock()
_last_cookie_lock_browser: str = ""

# Кэш OAuth-токена SoundCloud из браузера: (token, timestamp)
_sc_oauth_lock = threading.Lock()
_sc_oauth_cache: tuple[str, float] = ("", 0.0)
_SC_OAUTH_TTL = 20 * 60

# Пул фоновых потоков для мелких параллельных задач (обложка, поиск на SoundCloud, warmup)
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="bg")
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


# ════════════════════════════════════════════════════════════════════════════
#  ОШИБКИ — свои типы исключений, чтобы интерфейс понимал, что произошло
# ════════════════════════════════════════════════════════════════════════════
class DownloadError(Exception):
    """Любая понятная пользователю ошибка скачивания."""


class PlaylistDetectedError(DownloadError):
    """Обнаружен плейлист/сет — интерфейс открывает окно выбора треков из плейлиста."""

    def __init__(self, url: str):
        self.url = url
        super().__init__(tr("err_playlists_unsupported"))


class TrackUnavailableError(DownloadError):
    """Трек закрыт на SoundCloud (DRM / регион / Go+), и открытая копия на YouTube не нашлась."""

    def __init__(self, title: str = "", artist: str = "", label: str = "", reason: str = ""):
        self.title, self.artist, self.label = title, artist, label
        by = tr("err_unavailable_label", label=label) if label else ""
        super().__init__(
            tr("err_unavailable", reason=reason or tr("restr_unavailable"), by=by)
        )


# ════════════════════════════════════════════════════════════════════════════
#  МЕЛКИЕ ПОМОЩНИКИ
# ════════════════════════════════════════════════════════════════════════════
def is_soundcloud_url(url: str) -> bool:
    return bool(_SC_RE.match(url.strip()))


def is_youtube_url(url: str) -> bool:
    return bool(_YT_RE.match(url.strip()))


def is_valid_url(url: str) -> bool:
    """Проверка ссылки перед постановкой в очередь (вызывается из интерфейса)."""
    return is_soundcloud_url(url) or is_youtube_url(url)


def is_playlist_url(url: str) -> bool:
    """Определяет явные ссылки на плейлисты/сеты SoundCloud и YouTube."""
    u = (url or "").strip()
    if not is_valid_url(u):
        return False
    parsed = urllib.parse.urlsplit(u)
    path_low = (parsed.path or "").lower()
    if is_soundcloud_url(u):
        return "/sets/" in path_low or path_low.endswith("/sets")
    if is_youtube_url(u):
        return path_low.startswith("/playlist")
    return False


def _record_chromium_cookie_lock(err: Exception, browser: str) -> None:
    """Фиксирует ошибку блокировки/DPAPI App-Bound Encryption БД cookies Chrome/Edge/Brave."""
    global _last_cookie_lock_browser
    b = (browser or "").lower()
    if b not in ("chrome", "edge", "brave"):
        return
    low = str(err or "").lower()
    if any(
        k in low
        for k in ("dpapi", "decrypt", "cookie", "permission", "locked", "app-bound", "database", "copy")
    ):
        with _cookie_warn_lock:
            _last_cookie_lock_browser = b.capitalize()


def consume_cookie_lock_warning() -> str:
    """Возвращает имя браузера (Chrome/Edge/Brave), если его cookies заблокированы в Windows, и сбрасывает флаг."""
    global _last_cookie_lock_browser
    with _cookie_warn_lock:
        val = _last_cookie_lock_browser
        _last_cookie_lock_browser = ""
        return val


def _strip_title_noise(text: str) -> str:
    """Убирает служебные приписки ('(Official Audio)', '(feat. ...)', '(Original Mix)'), не трогая Remix/VIP."""
    cleaned = _TITLE_NOISE_RE.sub("", text or "")
    cleaned = _FEAT_RE.sub("", cleaned)
    cleaned = _TRAILING_PROD_RE.sub("", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" -–—")


def _compact(text: str) -> str:
    """Склеивает строку из букв и цифр ('PIG 1987' → 'pig1987', 'L.I.A.R.' → 'liar')."""
    return _NON_ALNUM_RE.sub("", (text or "").lower())


def _tokens(text: str) -> set[str]:
    """Все слова в нижнем регистре, включая однобуквенные ('I', 'U', 'X', '2')."""
    return {w.lower() for w in _WORD_RE.findall(text or "") if w}


def _expanded_tokens(text: str) -> set[str]:
    """Слова + буквенно-цифровые части слитных ников ('pig1987' → {'pig1987', 'pig', '1987'})."""
    base = _tokens(text)
    extra: set[str] = set()
    for w in base:
        parts = _ALNUM_SPLIT_RE.findall(w)
        if len(parts) > 1:
            extra.update(p for p in parts if len(p) >= 2)
    return base | extra


def _words(text: str) -> set[str]:
    """Совместимый алиас для токенизации названия."""
    return _expanded_tokens(text)


def _safe_stem(text: str, fallback: str = "track") -> str:
    """Делает из 'AC/DC - Back: In Black' допустимое имя файла 'AC_DC - Back_ In Black'."""
    text = _BAD_FILENAME_CHARS.sub("_", text or "")
    text = re.sub(r"\s+", " ", text).strip().strip(".")
    return text[:150] or fallback


def _normalize_youtube_url(url: str) -> str:
    """
    Очищает ссылку на одиночное видео YouTube от хвостов автомиксов/радио (`&list=RD...`, `&start_radio=1`),
    из-за которых `extract_info(process=False)` возвращал `title=None` и терял название трека.
    Ссылки на полноценные страницы плейлистов (`/playlist?list=...`) не изменяет.
    """
    u = (url or "").strip()
    if not is_youtube_url(u) or is_playlist_url(u):
        return u
    try:
        sp = urllib.parse.urlsplit(u)
        host = (sp.netloc or "").lower()
        path = sp.path or ""
        if "youtu.be" in host:
            vid = path.strip("/").split("/")[0]
            if vid:
                return f"https://www.youtube.com/watch?v={vid}"
        if path.lower() == "/watch":
            qs = urllib.parse.parse_qs(sp.query)
            vid = (qs.get("v") or [""])[0].strip()
            if vid:
                return f"https://www.youtube.com/watch?v={vid}"
        if path.lower().startswith("/shorts/"):
            vid = path.split("/shorts/", 1)[1].strip("/").split("/")[0]
            if vid:
                return f"https://www.youtube.com/watch?v={vid}"
    except Exception:
        pass
    return u


def _is_yt_auth_error(e: Exception) -> bool:
    """Проверяет, требует ли ошибка yt-dlp повторной попытки с cookies браузера или резервным клиентом."""
    low = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).lower()
    return any(
        s in low
        for s in (
            "sign in to confirm",
            "confirm your age",
            "inappropriate",
            "not a bot",
            "cookies-from-browser",
            "login required",
            "authentication",
            "http error 403",
            "precondition check failed",
            "requested format is not available",
        )
    )


def _is_yt_network_or_block_error(e: Exception) -> bool:
    """Определяет сетевой сбой / блокировку соединения с YouTube (когда подменять трек другой площадкой нельзя)."""
    if _is_yt_auth_error(e):
        return True
    low = str(e or "").lower()
    return any(
        s in low
        for s in (
            "timed out",
            "timeout",
            "getaddrinfo",
            "connection reset",
            "connection aborted",
            "network is unreachable",
            "ssl",
            "eof occurred",
            "unable to download webpage",
        )
    )


def _yt_cookie_candidates() -> list[tuple[str]]:
    """Список браузеров для штатной передачи личных cookies YouTube через yt-dlp."""
    mode = config.get_yt_cookies_browser()
    if mode == "off":
        return []
    if mode != "auto":
        if mode in ("chrome", "edge", "brave", "opera", "vivaldi", "chromium"):
            return [(mode,), ("firefox",)]
        return [(mode,)]
    order = ["firefox", "edge", "chrome", "brave", "opera", "vivaldi", "chromium"]
    if _working_cookie_browser and _working_cookie_browser in order:
        order = [_working_cookie_browser] + [b for b in order if b != _working_cookie_browser]
    return [(b,) for b in order]


def _yt_run_with_cookies(
    fn: Callable[[tuple[str] | None], object],
    on_progress: ProgressCallback | None = None,
    prefer_cookies: bool = False,
    alt_client_fn: Callable[[], object] | None = None,
):
    """
    Выполняет операцию yt-dlp.
    Если `prefer_cookies=True` (режим повышенного качества для подписчиков), сначала пробует
    сессию браузера для получения потоков YouTube Premium (774/141), а при неудаче откатывается
    на гостевой запрос. Иначе — сначала без cookies, при проверке на бота/403 пробует браузеры,
    а если cookies недоступны (DPAPI в Chrome) — резервный `player_client` YouTube без cookies.
    """
    global _working_cookie_browser
    candidates = _yt_cookie_candidates()

    if prefer_cookies and candidates:
        for spec in candidates:
            try:
                res = fn(spec)
                _working_cookie_browser = spec[0]
                return res
            except DownloadError:
                raise
            except Exception as err:
                _record_chromium_cookie_lock(err, spec[0])
                continue
        try:
            return fn(None)
        except DownloadError:
            raise
        except Exception:
            if alt_client_fn is not None:
                return alt_client_fn()
            raise

    try:
        return fn(None)
    except DownloadError:
        raise
    except Exception as first_err:
        if not _is_yt_auth_error(first_err):
            raise
        last_err = first_err
        for spec in candidates:
            if on_progress:
                on_progress(0.08, tr("dl_yt_cookies_retry", browser=spec[0].capitalize()))
            try:
                res = fn(spec)
                _working_cookie_browser = spec[0]
                return res
            except DownloadError:
                raise
            except Exception as err:
                _record_chromium_cookie_lock(err, spec[0])
                last_err = err
                continue
        if alt_client_fn is not None:
            try:
                return alt_client_fn()
            except Exception:
                pass
        raise last_err


def _friendly_error(e: Exception) -> str:
    """Переводит технические ошибки yt-dlp на текущий язык интерфейса."""
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "").strip()
    low = msg.lower()
    if _is_yt_auth_error(e):
        return tr("err_yt_signin")
    if "404" in low or "not found" in low:
        return tr("err_404")
    if any(s in low for s in ("getaddrinfo", "timed out", "connection", "network is unreachable")):
        return tr("err_network")
    return msg[:300]


def _fetch_bytes(url: str) -> bytes | None:
    """Скачивает небольшой файл (обложку) целиком в память. При ошибке возвращает None."""
    if not url:
        return None
    try:
        from curl_cffi import requests as cffi_requests
        resp = cffi_requests.get(url, impersonate="chrome", timeout=HTTP_TIMEOUT)
        ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
        if resp.status_code == 200 and ctype in ("image/jpeg", "image/png", "image/jpg"):
            return resp.content
    except Exception:
        pass
    try:
        req = urllib.request.Request(url, headers=_HEADERS)
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            if resp.headers.get_content_type() in ("image/jpeg", "image/png"):
                return resp.read()
    except Exception:
        pass
    return None


def _http_get_json(url: str, headers: dict | None = None, timeout: float = 8.0):
    """
    Выполняет быстрый GET-запрос к публичному JSON API (с TLS-совместимостью через curl_cffi
    и резервом на стандартный urllib). Если сервис вернул HTML/капчу или ошибку — возвращает None.
    """
    hdrs = {"Accept": "application/json", **(headers or {})}
    try:
        from curl_cffi import requests as cffi_requests
        resp = cffi_requests.get(url, headers=hdrs, impersonate="chrome", timeout=timeout)
        if resp.status_code != 200:
            return None
        text = (resp.text or "").lstrip()
        if not text or text.startswith("<"):
            return None
        return json.loads(text)
    except ImportError:
        pass
    except Exception:
        return None

    try:
        req = urllib.request.Request(url, headers={**_HEADERS, **hdrs})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "ignore").lstrip()
            if not raw or raw.startswith("<"):
                return None
            return json.loads(raw)
    except Exception:
        return None


def _http_post_json(url: str, payload: dict, headers: dict | None = None, timeout: float = 8.0):
    """Выполняет POST-запрос к публичному JSON API. При любом не-JSON ответе возвращает None."""
    hdrs = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        **(headers or {}),
    }
    body_bytes = json.dumps(payload).encode("utf-8")
    try:
        from curl_cffi import requests as cffi_requests
        resp = cffi_requests.post(url, data=body_bytes, headers=hdrs, impersonate="chrome", timeout=timeout)
        if resp.status_code != 200:
            return None
        text = (resp.text or "").lstrip()
        if not text or text.startswith("<"):
            return None
        return json.loads(text)
    except ImportError:
        pass
    except Exception:
        return None

    try:
        req = urllib.request.Request(url, data=body_bytes, headers={**_HEADERS, **hdrs}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "ignore").lstrip()
            if not raw or raw.startswith("<"):
                return None
            return json.loads(raw)
    except Exception:
        return None


def _quiet() -> dict:
    """Базовые настройки yt-dlp: ничего не печатать в консоль."""
    return {"quiet": True, "no_warnings": True, "noprogress": True}


# ════════════════════════════════════════════════════════════════════════════
#  РАБОТА С API SOUNDCLOUD
# ════════════════════════════════════════════════════════════════════════════
# Внутри yt-dlp есть готовый «экстрактор» SoundCloud, который умеет получать client_id
# (ключ доступа к публичному API) и делать запросы. Создаём его один раз и переиспользуем.
# ВНИМАНИЕ: методы с подчёркиванием (_call_api и т.п.) — внутренние для yt-dlp и могут
# измениться в новых версиях. Поэтому у быстрого пути всегда есть запасной (стандартный) путь.
_api_lock = threading.Lock()
_api_ie = None


def _sc_api():
    """Возвращает готовый экстрактор SoundCloud (создаётся при первом вызове)."""
    global _api_ie
    with _api_lock:
        if _api_ie is None:
            ydl = yt_dlp.YoutubeDL(_quiet())
            ie = ydl.get_info_extractor("Soundcloud")
            ie.initialize()  # здесь загружается/обновляется client_id
            _api_ie = ie
        return _api_ie


def _get_sc_oauth_token(explicit_token: str | None = None) -> str:
    """
    Возвращает OAuth-токен пользователя SoundCloud (переданный из расширения или
    извлечённый из cookies браузера при включённом режиме повышенного качества).
    Никогда не выбрасывает исключений при блокировке БД cookies.
    """
    tok = (explicit_token or "").strip()
    if tok:
        return tok
    global _sc_oauth_cache
    now = time.time()
    with _sc_oauth_lock:
        if _sc_oauth_cache[0] and (now - _sc_oauth_cache[1]) < _SC_OAUTH_TTL:
            return _sc_oauth_cache[0]

    found = ""
    try:
        from yt_dlp.cookies import extract_cookies_from_browser
        for spec in _yt_cookie_candidates():
            try:
                jar = extract_cookies_from_browser(spec[0])
                for c in jar:
                    if "soundcloud.com" in (c.domain or "") and c.name == "oauth_token" and c.value:
                        found = str(c.value).strip()
                        break
            except Exception as err:
                _record_chromium_cookie_lock(err, spec[0])
                continue
            if found:
                break
    except Exception:
        found = ""

    with _sc_oauth_lock:
        _sc_oauth_cache = (found, now)
    return found


def _sc_auth_headers(subscriber_hq: bool = False, explicit_token: str | None = None) -> dict:
    """Формирует заголовки авторизации SoundCloud, если включён режим подписки."""
    ie = _sc_api()
    headers = dict(getattr(ie, "_HEADERS", {}) or {})
    if subscriber_hq or explicit_token:
        tok = _get_sc_oauth_token(explicit_token)
        if tok:
            headers["Authorization"] = f"OAuth {tok}"
    return headers


def _sc_call(
    api_url: str,
    query: dict | None = None,
    *,
    subscriber_hq: bool = False,
    explicit_token: str | None = None,
) -> dict:
    """GET-запрос к API SoundCloud v2 с опциональной авторизацией подписчика и откатом на гостя."""
    ie = _sc_api()
    headers = _sc_auth_headers(subscriber_hq, explicit_token)
    try:
        return ie._call_api(api_url, "sc", query=query or {}, headers=headers, note=False)
    except Exception:
        if "Authorization" in headers:
            # Если токен истёк/отозван — прозрачно повторяем как гость
            plain_headers = dict(getattr(ie, "_HEADERS", {}) or {})
            return ie._call_api(api_url, "sc", query=query or {}, headers=plain_headers, note=False)
        raise


def warmup() -> None:
    """Вызывается при запуске приложения: заранее готовит доступ к API и чистит старые temp-папки (в фоне)."""
    _pool.submit(_sc_api)
    _pool.submit(_cleanup_stale_staging_dirs)


def _expand_short_link(url: str) -> str:
    """on.soundcloud.com/AbC → https://soundcloud.com/artist/track (следуем по редиректу)."""
    if "on.soundcloud.com" not in url.lower() and "snd.sc" not in url.lower():
        return url
    for method in ("HEAD", "GET"):  # HEAD быстрее (без тела страницы); GET — запасной вариант
        try:
            req = urllib.request.Request(url, headers=_HEADERS, method=method)
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
                return resp.url
        except Exception:
            continue
    return url


def sc_resolve(url: str, *, subscriber_hq: bool = False, explicit_token: str | None = None) -> dict:
    """Ссылка на трек → полная «карточка» трека из API SoundCloud (словарь JSON)."""
    full = _expand_short_link(url.strip())
    clean = full.split("?")[0].split("#")[0]  # убираем ?utm_source=... и прочие хвосты
    clean = re.sub(r"^(https?://(?:[\w-]+\.)?soundcloud\.com)/n(?=/|$)", r"\1", clean, flags=re.I)
    info = _sc_call(
        _sc_api()._resolv_url(clean),
        subscriber_hq=subscriber_hq,
        explicit_token=explicit_token,
    )
    info["_resolved_url"] = clean
    return info


def _detect_restriction(info: dict) -> str:
    """
    Смотрит на карточку трека и возвращает причину, по которой его нельзя скачать целиком,
    или пустую строку, если трек открыт.
      policy = BLOCK        → трек заблокирован в вашей стране;
      policy = SNIP         → доступно только 30-секундное превью (подписка SoundCloud Go+);
      cbc-/ctr-encrypted    → поток защищён DRM;
      нет потоков вообще    → скачивать нечего.
    """
    policy = (info.get("policy") or "").upper()
    trans = (info.get("media") or {}).get("transcodings") or []
    if policy == "BLOCK":
        return tr("restr_geo")
    full_ms, dur_ms = info.get("full_duration") or 0, info.get("duration") or 0
    if policy == "SNIP" or (trans and all(t.get("snipped") for t in trans)) or (full_ms > 45000 and dur_ms <= 31000):
        return tr("restr_snip")
    if trans and _pick_best_transcoding(info) is None:
        return tr("restr_drm")
    if not trans:
        return tr("restr_no_streams")
    return ""


def _pick_best_transcoding(info: dict, prefer_hq: bool = False) -> dict | None:
    """
    SoundCloud отдаёт один трек в нескольких вариантах («transcodings»):
    aac_hq (256 kbps для Go+), aac_160k, mp3_128, aac_96k, opus_64 …
    Выбираем открытый (незашифрованный) вариант с максимальным битрейтом.
    """
    best, best_score = None, -1
    for t in (info.get("media") or {}).get("transcodings") or []:
        protocol = (t.get("format") or {}).get("protocol") or ""
        preset = (t.get("preset") or "").lower()
        if not t.get("url") or "encrypted" in protocol or t.get("snipped") or preset.startswith("abr"):
            continue
        is_hq = (t.get("quality") == "hq") or ("256" in preset) or ("hq" in preset)
        m = re.search(r"(\d+)k", preset)
        if is_hq:
            kbps = max(256, int(m.group(1)) if m else 256)
        elif m:
            kbps = int(m.group(1))
        elif preset.startswith("mp3"):
            kbps = 128
        else:
            kbps = 64

        hq_bonus = (5000 if prefer_hq else 2500) if is_hq else 0
        # AAC 160 kbps превосходит по качеству MP3 128 kbps при перекодировании
        codec_bonus = 2 if preset.startswith("aac") else (1 if preset.startswith("mp3") else 0)
        prog_bonus = 5 if protocol == "progressive" else 0
        score = hq_bonus + kbps * 10 + codec_bonus + prog_bonus
        if score > best_score:
            best, best_score = t, score
    return best


def _info_to_meta(info: dict) -> dict:
    """Достаёт из карточки SoundCloud всё нужное для тегов MP3 (Rekordbox / Traktor читают их)."""
    pub = info.get("publisher_metadata") or {}  # «официальные» данные от лейбла, если есть
    user = info.get("user") or {}
    artist = (pub.get("artist") or user.get("username") or "").strip()

    # Сохраняем все варианты имени артиста (официальный тег, ник на SC, полное имя, permalink)
    aliases: list[str] = []
    for raw_alias in (pub.get("artist"), user.get("username"), user.get("full_name"), user.get("permalink")):
        val = (raw_alias or "").strip()
        if val and val.lower() not in {a.lower() for a in aliases}:
            aliases.append(val)

    title = (info.get("title") or "").strip()
    # Если название уже содержит артиста ('KAVARI - SERPENT CHAMBER'), убираем дубль
    for sep in (" - ", " – ", " — "):
        if sep in title:
            left, right = title.split(sep, 1)
            left_comp = _compact(left)
            if right.strip() and left_comp and any(left_comp == _compact(a) for a in aliases):
                title = right.strip()
                break

    # Для превью (SNIP) duration = 30 сек, а настоящая длина лежит в full_duration (в миллисекундах)
    duration = (info.get("full_duration") or info.get("duration") or 0) / 1000.0

    # Обложка: по умолчанию API отдаёт маленькую 100×100 ('-large'), меняем на 500×500
    artwork = info.get("artwork_url") or user.get("avatar_url") or ""
    artwork = re.sub(r"-(large|t\d+x\d+|mini|tiny|small|badge)\.(jpg|png)", "-t500x500.jpg", artwork)

    date = str(info.get("release_date") or info.get("created_at") or "")
    return {
        "id": str(info.get("id") or ""),
        "kind": info.get("kind") or "",
        "title": title,
        "artist": artist,
        "artist_aliases": aliases,
        "album": (pub.get("album_title") or pub.get("release_title") or "").strip(),
        "genre": (info.get("genre") or "").strip(),
        "label": (info.get("label_name") or "").strip(),
        "isrc": (pub.get("isrc") or "").strip(),
        "year": date[:4],
        "duration": duration,
        "artwork_url": artwork,
        "restriction": _detect_restriction(info) if "media" in info else "",
        "permalink_url": info.get("permalink_url") or "",
    }


# ════════════════════════════════════════════════════════════════════════════
#  ЗАПИСЬ ТЕГОВ В MP3, WAV, AIFF И FLAC + DSP-АНАЛИЗ (BPM & CAMELOT KEY)
# ════════════════════════════════════════════════════════════════════════════
def apply_id3_tags(audio_path: Path, meta: dict, cover: bytes | None = None) -> None:
    """
    Записывает теги и обложку в файлы .mp3, .wav, .aiff и .flac:
      • .mp3 / .wav / .aiff — ID3v2.3 (TIT2, TPE1, TALB, TCON, TPUB, TSRC, TDRC, TBPM, TKEY, APIC),
        которую надёжнее всего читают Rekordbox, Serato, Traktor и CDJ;
      • .wav — дополнительно записывает стандартный чанк RIFF LIST/INFO (INAM, IART, IPRD, IGNR, ICRD)
        для отображения метаданных в Проводнике Windows;
      • .flac — Vorbis Comments (TITLE, ARTIST, ALBUM, GENRE, LABEL, ISRC, DATE, BPM, INITIALKEY)
        + встроенный блок обложки Picture.
    """
    if not audio_path.is_file():
        return
    ext = audio_path.suffix.lower()
    if ext not in (".mp3", ".wav", ".aiff", ".aif", ".flac"):
        return

    if ext == ".flac":
        try:
            flac_file = FLAC(str(audio_path))
            vorbis_map = {
                "title": "TITLE",
                "artist": "ARTIST",
                "album": "ALBUM",
                "genre": "GENRE",
                "label": "LABEL",
                "isrc": "ISRC",
                "year": "DATE",
                "bpm": "BPM",
                "key": "INITIALKEY",
            }
            for src_key, tag_name in vorbis_map.items():
                val = str(meta.get(src_key) or "").strip()
                if val:
                    flac_file[tag_name] = [val]
            if meta.get("label"):
                flac_file["ORGANIZATION"] = [str(meta["label"]).strip()]
            src_u = str(meta.get("source_url") or "").strip()
            org_u = str(meta.get("origin_url") or "").strip()
            if src_u:
                flac_file["SOURCE_URL"] = [src_u]
                flac_file["WEBSITE"] = [src_u]
            if org_u:
                flac_file["ORIGIN_URL"] = [org_u]
            if cover:
                mime = "image/png" if cover[:4] == b"\x89PNG" else "image/jpeg"
                pic = Picture()
                pic.type = 3
                pic.mime = mime
                pic.desc = "Cover"
                pic.data = cover
                flac_file.clear_pictures()
                flac_file.add_picture(pic)
            flac_file.save()
        except Exception:
            return
        return

    container_file = None
    if ext == ".wav":
        try:
            container_file = WAVE(str(audio_path))
            if container_file.tags is None:
                container_file.add_tags()
            tags = container_file.tags
        except Exception:
            return
    elif ext in (".aiff", ".aif"):
        try:
            container_file = AIFF(str(audio_path))
            if container_file.tags is None:
                container_file.add_tags()
            tags = container_file.tags
        except Exception:
            return
    else:
        try:
            tags = ID3(str(audio_path))
        except ID3NoHeaderError:
            tags = ID3()

    frames = {
        "title": TIT2,
        "artist": TPE1,
        "album": TALB,
        "genre": TCON,
        "label": TPUB,
        "isrc": TSRC,
        "year": TDRC,
        "bpm": TBPM,
        "key": TKEY,
    }
    for key, frame_cls in frames.items():
        val = str(meta.get(key) or "").strip()
        if val:
            tags.delall(frame_cls.__name__)
            tags.add(frame_cls(encoding=3, text=val))

    src_u = str(meta.get("source_url") or "").strip()
    org_u = str(meta.get("origin_url") or "").strip()
    if src_u or org_u:
        kept_txxx = [
            f for f in tags.getall("TXXX")
            if getattr(f, "desc", "") not in ("SOURCE_URL", "ORIGIN_URL")
        ]
        tags.delall("TXXX")
        for f in kept_txxx:
            tags.add(f)
        if src_u:
            tags.add(TXXX(encoding=3, desc="SOURCE_URL", text=src_u))
            tags.delall("WOAS")
            tags.add(WOAS(url=src_u))
        if org_u:
            tags.add(TXXX(encoding=3, desc="ORIGIN_URL", text=org_u))

    if cover:
        mime = "image/png" if cover[:4] == b"\x89PNG" else "image/jpeg"
        tags.delall("APIC")
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=cover))

    if container_file is not None:
        container_file.save(v2_version=3)
    else:
        tags.save(str(audio_path), v2_version=3)

    # Для WAV дублируем базовые метаданные в RIFF LIST/INFO для Проводника Windows
    if ext == ".wav":
        audio_analysis.write_wav_riff_info(audio_path, meta)


ALLOWED_OUTPUT_EXTS: frozenset[str] = frozenset({".mp3", ".wav", ".flac", ".aiff"})
_unlock_hook: Callable[[Path], None] | None = None


def register_file_unlock_hook(fn: Callable[[Path], None] | None) -> None:
    """Регистрирует колбэк интерфейса (например, мини-плеера) для освобождения занятого файла перед перезаписью."""
    global _unlock_hook
    _unlock_hook = fn


def _unlock_file(path: Path) -> None:
    """Просит интерфейс освободить дескриптор файла (если трек загружен в мини-плеер)."""
    hook = _unlock_hook
    if hook is None:
        return
    try:
        hook(path)
    except Exception:
        pass


def _is_file_locked(path: Path) -> bool:
    """Проверяет, удерживается ли существующий файл другим процессом в Windows."""
    if not path.exists():
        return False
    for _ in range(4):
        try:
            with open(path, "r+b"):
                return False
        except PermissionError:
            time.sleep(0.06)
        except OSError:
            return False
    return True


def _prepare_safe_stem(dest_dir: Path, stem: str, audio_format: str) -> str:
    """
    Освобождает целевой файл в мини-плеере перед загрузкой.
    Если файл всё ещё удерживается внешней программой (Rekordbox, проводник и т.п.),
    подбирает свободный суффикс `(2)`, `(3)`..., чтобы избежать [WinError 32].
    """
    fmt = config.normalize_audio_format(audio_format)
    yt_ext = _yt_codec_for_format(fmt)
    candidates = {dest_dir / f"{stem}.{fmt}", dest_dir / f"{stem}.{yt_ext}"}
    for cand in candidates:
        _unlock_file(cand)

    if not any(_is_file_locked(cand) for cand in candidates):
        return stem

    for idx in range(2, 100):
        alt_stem = f"{stem} ({idx})"
        alt_cands = {dest_dir / f"{alt_stem}.{fmt}", dest_dir / f"{alt_stem}.{yt_ext}"}
        if not any(c.exists() and _is_file_locked(c) for c in alt_cands):
            return alt_stem
    return f"{stem} ({int(time.time()) % 10000})"


def _cleanup_stale_staging_dirs(max_age_sec: float = 6 * 3600) -> None:
    """Удаляет осиротевшие временные папки scdl_* в системном TEMP (если ПК ранее выключился аварийно)."""
    try:
        tmp_root = Path(tempfile.gettempdir())
        now = time.time()
        for entry in tmp_root.glob("scdl_*"):
            try:
                if entry.is_dir() and (now - entry.stat().st_mtime) > max_age_sec:
                    shutil.rmtree(entry, ignore_errors=True)
            except OSError:
                continue
    except Exception:
        pass


@contextlib.contextmanager
def _isolated_staging_dir() -> Iterator[Path]:
    """
    Создаёт изолированную временную папку в системном %TEMP% для всех промежуточных файлов
    yt-dlp и FFmpeg (.part, .part-Frag*, .ytdl, сырых контейнеров и .__conv__) и гарантированно
    удаляет её в finally. В целевую папку музыки попадает только готовый финальный файл.
    """
    with tempfile.TemporaryDirectory(prefix="scdl_", ignore_cleanup_errors=True) as tmp_dir:
        yield Path(tmp_dir)


def _clear_dir_contents(folder: Path) -> None:
    """Очищает содержимое временной папки перед повторной попыткой yt-dlp."""
    try:
        for item in folder.iterdir():
            try:
                if item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                else:
                    item.unlink(missing_ok=True)
            except OSError:
                continue
    except OSError:
        pass


def _resolve_staged_file(staging_dir: Path, preferred: Path) -> Path:
    """Находит готовый файл внутри staging_dir (игнорируя недокачанные .part и .ytdl)."""
    if preferred.is_file():
        return preferred
    try:
        candidates = [
            p
            for p in staging_dir.iterdir()
            if p.is_file() and not p.name.endswith(".part") and not p.name.endswith(".ytdl")
        ]
        if candidates:
            candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            return candidates[0]
    except OSError:
        pass
    return preferred


def _atomic_move_file(src: Path, target: Path) -> Path:
    """
    Переносит файл из src в target. Корректно обрабатывает перемещение между разными
    дисками Windows (WinError 17 / errno.EXDEV), используя copy2 + удаление исходника.
    """
    try:
        return src.replace(target)
    except PermissionError:
        raise
    except OSError as exc:
        if getattr(exc, "winerror", None) != 17 and exc.errno != errno.EXDEV:
            raise
        if target.exists() and _is_file_locked(target):
            raise PermissionError(str(target)) from exc
        try:
            shutil.copy2(src, target)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        try:
            src.unlink(missing_ok=True)
        except OSError:
            pass
        return target


def _safe_replace_file(src: Path, dst: Path) -> Path:
    """
    Безопасно перемещает `src` в `dst`: сначала снимает блокировку мини-плеера,
    делает несколько коротких попыток (включая кросс-дисковый перенос из %TEMP%),
    а при внешней блокировке сохраняет под свободным именем.
    """
    if src == dst:
        return dst
    _unlock_file(dst)
    last_err: Exception | None = None
    for _ in range(5):
        try:
            return _atomic_move_file(src, dst)
        except PermissionError as exc:
            last_err = exc
            _unlock_file(dst)
            time.sleep(0.07)

    # Файл удерживается сторонним процессом — сохраняем рядом без потери загрузки
    base_stem = dst.stem
    suffix = dst.suffix
    for idx in range(2, 100):
        alt = dst.with_name(f"{base_stem} ({idx}){suffix}")
        if not alt.exists() or not _is_file_locked(alt):
            try:
                return _atomic_move_file(src, alt)
            except PermissionError:
                continue
    if last_err is not None:
        raise last_err
    return src


def _yt_codec_for_format(audio_format: str) -> str:
    """Возвращает кодек для FFmpegExtractAudio в yt-dlp (AIFF сначала извлекается как WAV)."""
    fmt = config.normalize_audio_format(audio_format)
    if fmt == "flac":
        return "flac"
    if fmt in ("wav", "aiff"):
        return "wav"
    return "mp3"


def _finalize_audio_format(
    path: Path,
    audio_format: str,
    on_progress: ProgressCallback | None = None,
    prefix: str = "",
) -> Path:
    """
    Строго гарантирует, что итоговый файл имеет один из 4 поддерживаемых форматов
    интерфейса: `.mp3`, `.wav`, `.flac` или `.aiff`. Любой промежуточный контейнер
    (`.webm`, `.m4a`, `.opus`, `.ogg`, `.wav` для AIFF) конвертируется через FFmpeg и удаляется.
    """
    fmt = config.normalize_audio_format(audio_format)
    target_suffix = f".{fmt}"

    if not path.is_file():
        # Проверяем, не сохранил ли yt-dlp файл с тем же именем и другим расширением
        for sibling in path.parent.glob(f"{glob_escape(path.stem)}.*"):
            if sibling.is_file() and not sibling.name.endswith(".part"):
                path = sibling
                break

    if not path.is_file():
        return path

    if path.suffix.lower() == target_suffix and target_suffix in ALLOWED_OUTPUT_EXTS:
        return path

    if on_progress:
        if fmt == "aiff":
            on_progress(0.94, tr("dl_converting_aiff", prefix=prefix))
        elif fmt == "wav":
            on_progress(0.94, tr("dl_converting_wav", prefix=prefix))
        elif fmt == "flac":
            on_progress(0.94, tr("dl_converting_flac", prefix=prefix))
        else:
            on_progress(0.94, tr("dl_converting", prefix=prefix, bitrate=MP3_BITRATE))

    target_path = path.with_suffix(target_suffix)
    tmp_path = path.with_name(f"{path.stem}.__conv__{target_suffix}")
    _unlock_file(target_path)

    codec_args: list[str]
    if fmt == "aiff":
        codec_args = ["-vn", "-c:a", "pcm_s16be", "-f", "aiff"]
    elif fmt == "wav":
        codec_args = ["-vn", "-c:a", "pcm_s16le", "-f", "wav"]
    elif fmt == "flac":
        codec_args = ["-vn", "-c:a", "flac", "-f", "flac"]
    else:
        codec_args = [
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            f"{MP3_BITRATE}k",
            "-compression_level",
            str(MP3_COMPRESSION_LEVEL),
            "-threads",
            "0",
            "-f",
            "mp3",
        ]

    cmd = [
        audio_analysis.ffmpeg_exe(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(path),
        *codec_args,
        str(tmp_path),
    ]
    subprocess.run(cmd, check=True, creationflags=_NO_WINDOW)
    if path != target_path:
        path.unlink(missing_ok=True)
    return _safe_replace_file(tmp_path, target_path)


def encode_mp3_and_analyze_single_pass(
    src_path: Path | str,
    out_mp3_path: Path | str,
    duration_hint: float = 0.0,
) -> dict:
    """
    Кодирует `src_path` в MP3 320 kbps CBR (`-compression_level 7 -threads 0`) и одновременно
    отдаёт моно PCM 22050 Hz в stdout для расчёта BPM и тональности без повторного запуска FFmpeg.
    """
    src = Path(src_path)
    dst = Path(out_mp3_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    same_file = False
    try:
        same_file = src.resolve() == dst.resolve()
    except OSError:
        same_file = str(src) == str(dst)

    write_target = dst.with_name(f"{dst.stem}.__sp__{dst.suffix or '.mp3'}") if same_file else dst

    dur = float(duration_hint or 0.0)
    if dur <= 0.0:
        try:
            mf = MutagenFile(str(src))
            dur = float(getattr(getattr(mf, "info", None), "length", 0.0) or 0.0)
        except Exception:
            dur = 0.0

    pcm_sr = 22050
    pcm_opts: list[str] = ["-map", "0:a:0", "-vn"]
    already_windowed = False
    if dur > 105.0:
        start_sec, take_sec = audio_analysis.compute_analysis_window(dur)
        pcm_opts += ["-ss", f"{start_sec:.2f}", "-t", f"{take_sec:.2f}"]
        already_windowed = True
    elif dur > 0.0:
        already_windowed = True
    else:
        # Ограничиваем буфер stdout для неизвестной длительности, чтобы не держать в ОЗУ многочасовые миксы
        pcm_opts += ["-t", "110.00"]

    pcm_opts += ["-ac", "1", "-ar", str(pcm_sr), "-f", "s16le", "-"]

    cmd = [
        audio_analysis.ffmpeg_exe(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-map",
        "0:a:0",
        "-vn",
        "-c:a",
        "libmp3lame",
        "-b:a",
        f"{MP3_BITRATE}k",
        "-compression_level",
        str(MP3_COMPRESSION_LEVEL),
        "-threads",
        "0",
        "-f",
        "mp3",
        str(write_target),
        *pcm_opts,
    ]

    raw_pcm = b""
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=_NO_WINDOW,
            check=True,
        )
        raw_pcm = proc.stdout or b""
    except Exception:
        write_target.unlink(missing_ok=True)
        # Надёжный откат: отдельное кодирование + штатный анализ
        fallback_cmd = [
            audio_analysis.ffmpeg_exe(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src),
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            f"{MP3_BITRATE}k",
            "-compression_level",
            str(MP3_COMPRESSION_LEVEL),
            "-threads",
            "0",
            "-f",
            "mp3",
            str(write_target),
        ]
        subprocess.run(fallback_cmd, check=True, creationflags=_NO_WINDOW)
        if same_file:
            _safe_replace_file(write_target, dst)
        return audio_analysis.analyze_bpm_and_key(dst, dur)

    if same_file:
        _safe_replace_file(write_target, dst)

    if len(raw_pcm) < pcm_sr * 3 * 2:
        return audio_analysis.analyze_bpm_and_key(dst, dur)

    return audio_analysis.analyze_pcm_s16_bytes(
        raw_pcm,
        sample_rate=pcm_sr,
        duration_hint=dur if already_windowed else 0.0,
        already_windowed=already_windowed,
    )


def _finalize_audio_with_analysis(
    path: Path,
    audio_format: str,
    meta: dict,
    on_progress: ProgressCallback | None = None,
    prefix: str = "",
) -> Path:
    """
    Финализирует аудиофайл и для MP3 320 kbps при включённом анализе BPM/Key выполняет
    кодирование и расчёт BPM/Key в один проход FFmpeg без повторного декодирования.
    """
    fmt = config.normalize_audio_format(audio_format)
    if fmt != "mp3" or not config.get_bpm_key_enabled():
        return _finalize_audio_format(path, fmt, on_progress, prefix)

    if not path.is_file():
        for sibling in path.parent.glob(f"{glob_escape(path.stem)}.*"):
            if sibling.is_file() and not sibling.name.endswith(".part"):
                path = sibling
                break

    if not path.is_file():
        return path

    if on_progress:
        on_progress(0.94, tr("dl_converting", prefix=prefix, bitrate=MP3_BITRATE))

    target_path = path.with_suffix(".mp3")
    tmp_path = path.with_name(f"{path.stem}.__conv__.mp3")
    _unlock_file(target_path)

    dur_hint = float(meta.get("duration") or 0.0)
    info = encode_mp3_and_analyze_single_pass(path, tmp_path, duration_hint=dur_hint)
    if info.get("bpm", 0) > 0 and not meta.get("bpm"):
        meta["bpm"] = str(info["bpm"])
    if info.get("camelot") and not meta.get("key"):
        meta["key"] = str(info["camelot"])
    meta["_analysis_done"] = True

    if path != target_path:
        path.unlink(missing_ok=True)
    return _safe_replace_file(tmp_path, target_path)


def glob_escape(stem: str) -> str:
    """Экранирует спецсимволы `[` `]` `*` `?` для Path.glob."""
    return re.sub(r"([\[\]*?])", r"[\1]", stem)


def _enrich_bpm_and_key(
    path: Path,
    meta: dict,
    on_progress: ProgressCallback | None = None,
) -> None:
    """Вычисляет BPM и тональность Camelot Key (если включено в настройках) и пишет в словарь meta."""
    if meta.get("_analysis_done") or not config.get_bpm_key_enabled() or not path.is_file():
        return
    if on_progress:
        on_progress(0.96, tr("dl_analyzing_audio"))
    info = audio_analysis.analyze_bpm_and_key(path, float(meta.get("duration") or 0.0))
    if info.get("bpm", 0) > 0 and not meta.get("bpm"):
        meta["bpm"] = str(info["bpm"])
    if info.get("camelot") and not meta.get("key"):
        meta["key"] = str(info["camelot"])
    meta["_analysis_done"] = True


# ════════════════════════════════════════════════════════════════════════════
#  ОБЩИЕ НАСТРОЙКИ СКАЧИВАНИЯ ДЛЯ yt-dlp
# ════════════════════════════════════════════════════════════════════════════
def _make_hook(on_progress: ProgressCallback, prefix: str = "", audio_format: str = "mp3"):
    """yt-dlp вызывает эту функцию много раз во время загрузки — пересчитываем в проценты."""
    fmt = config.normalize_audio_format(audio_format)

    def hook(d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                pct = d.get("downloaded_bytes", 0) / total
            elif d.get("fragment_count"):
                pct = d.get("fragment_index", 0) / d["fragment_count"]
            else:
                pct = 0
            on_progress(0.1 + 0.8 * min(pct, 1.0), tr("dl_downloading", prefix=prefix))
        elif d["status"] == "finished":
            if fmt == "wav":
                on_progress(0.92, tr("dl_converting_wav", prefix=prefix))
            elif fmt == "aiff":
                on_progress(0.92, tr("dl_converting_aiff", prefix=prefix))
            elif fmt == "flac":
                on_progress(0.92, tr("dl_converting_flac", prefix=prefix))
            else:
                on_progress(0.92, tr("dl_converting", prefix=prefix, bitrate=MP3_BITRATE))
    return hook


def _download_opts(
    work_dir: Path,
    name_template: str,
    on_progress: ProgressCallback,
    prefix: str = "",
    cookies_from_browser: tuple[str] | None = None,
    audio_format: str = "mp3",
    subscriber_hq: bool = False,
    alt_player_client: bool = False,
    format_override: str = "",
    defer_mp3_encode: bool = False,
) -> dict:
    """
    Настройки yt-dlp для скачивания одного трека в изолированную рабочую папку `work_dir`.
    Поддерживает форматы 'mp3' (320 kbps CBR), 'wav', 'aiff' и 'flac',
    приоритет HQ-потоков для подписчиков (774/141/bestaudio), ретраи HLS-фрагментов и защиту от зависания сокета.
    """
    codec = _yt_codec_for_format(audio_format)
    postprocessors: list[dict] = []
    if not defer_mp3_encode:
        pp: dict = {"key": "FFmpegExtractAudio", "preferredcodec": codec}
        if codec == "mp3":
            pp["preferredquality"] = MP3_BITRATE
        postprocessors.append(pp)

    if format_override:
        fmt = format_override
    elif subscriber_hq:
        fmt = "774/141/bestaudio[abr>=200]/bestaudio/best"
    else:
        fmt = "bestaudio/best"
    opts = {
        **_quiet(),
        "format": fmt,
        "paths": {"home": str(work_dir), "temp": str(work_dir)},
        "outtmpl": f"{name_template}.%(ext)s",
        "noplaylist": True,
        "keepvideo": False,                                      # не оставлять сырые .webm/.m4a/.opus
        "overwrites": True,                                      # повторная загрузка заменяет файл
        "concurrent_fragment_downloads": FRAGMENT_THREADS,       # ← главное ускорение для HLS
        "retries": 5,                                            # повторы HTTP-запросов основного потока
        "fragment_retries": 8,                                   # повторы отдельных HLS/DASH фрагментов
        "file_access_retries": 5,                                # защита от блокировки .part антивирусом Windows
        "socket_timeout": 20,                                    # не зависать навечно на одном сегменте
        "http_chunk_size": 10 * 1024 * 1024,                     # большие файлы — кусками по 10 МБ
        "ffmpeg_location": str(ffmpeg_dir()),
        "progress_hooks": [_make_hook(on_progress, prefix, audio_format)],
        "postprocessors": postprocessors,
    }
    if not defer_mp3_encode and codec == "mp3":
        opts["postprocessor_args"] = {
            "extractaudio": ["-compression_level", str(MP3_COMPRESSION_LEVEL), "-threads", "0"]
        }
    if cookies_from_browser:
        opts["cookiesfrombrowser"] = cookies_from_browser
    if alt_player_client:
        opts["extractor_args"] = {"youtube": {"player_client": ["tv_embedded", "mweb", "default"]}}
    return opts


def _result_path(result: dict, fallback: Path) -> Path:
    """Путь к итоговому файлу из ответа yt-dlp (после конвертации это уже целевой формат)."""
    return Path((result.get("requested_downloads") or [{}])[0].get("filepath") or fallback)


def _describe_source_stream(
    result: dict | None,
    audio_format: str,
    sc_transcoding: dict | None = None,
) -> tuple[str, str]:
    """
    Определяет реальный кодек и битрейт исходного потока площадки (до локальной конвертации),
    возвращая `('AAC 256 kbps', 'AAC 256 kbps → AIFF')` для честной индикации качества.
    """
    fmt = config.normalize_audio_format(audio_format)
    target_lbl = f"MP3 {MP3_BITRATE}" if fmt == "mp3" else fmt.upper()

    src_desc = ""
    if sc_transcoding:
        preset = str(sc_transcoding.get("preset") or "").lower()
        is_hq = (sc_transcoding.get("quality") == "hq") or ("256" in preset) or ("hq" in preset)
        m = re.search(r"(\d+)k", preset)
        if "aac" in preset:
            kbps = max(256, int(m.group(1))) if (is_hq and m) else (256 if is_hq else (int(m.group(1)) if m else 160))
            src_desc = f"AAC {kbps} kbps"
        elif "mp3" in preset:
            kbps = int(m.group(1)) if m else 128
            src_desc = f"MP3 {kbps} kbps"
        elif "opus" in preset:
            kbps = int(m.group(1)) if m else 64
            src_desc = f"Opus {kbps} kbps"

    if not src_desc and isinstance(result, dict):
        req = (result.get("requested_downloads") or [{}])[0] if result.get("requested_downloads") else {}
        acodec = str(req.get("acodec") or result.get("acodec") or "").lower()
        vcodec = str(req.get("vcodec") or result.get("vcodec") or "none").lower()
        has_video = bool(vcodec and vcodec != "none")
        ext_raw = str(req.get("ext") or result.get("ext") or "").lower()
        abr_raw = req.get("abr") or result.get("abr") or (
            0 if has_video else (req.get("tbr") or result.get("tbr") or 0)
        )
        try:
            abr = int(round(float(abr_raw)))
        except (TypeError, ValueError):
            abr = 0

        if abr <= 0 and not has_video:
            fsize = req.get("filesize") or result.get("filesize") or (
                (req.get("http_headers") or {}).get("Content-Length")
            ) or ((result.get("http_headers") or {}).get("Content-Length"))
            dur_s = float(result.get("duration") or 0)
            try:
                if fsize and dur_s > 0:
                    est = int(round((float(fsize) * 8.0) / dur_s / 1000.0))
                    if 32 <= est <= 1600:
                        abr = 320 if 305 <= est <= 335 else est
            except (TypeError, ValueError):
                pass

        if "mp4a" in acodec or "aac" in acodec or ext_raw == "m4a":
            codec_lbl = "AAC"
        elif "opus" in acodec:
            codec_lbl = "Opus"
        elif "vorbis" in acodec:
            codec_lbl = "Vorbis"
        elif "mp3" in acodec or ext_raw == "mp3":
            codec_lbl = "MP3"
        elif "flac" in acodec or ext_raw == "flac":
            codec_lbl = "FLAC"
        elif "pcm" in acodec or ext_raw in ("wav", "aiff"):
            codec_lbl = "PCM"
        else:
            codec_lbl = (ext_raw or "Audio").upper()

        src_desc = f"{codec_lbl} {abr} kbps" if abr > 0 else codec_lbl

    if not src_desc:
        src_desc = "Stream"
    return src_desc, f"{src_desc} → {target_lbl}"


def _escape(name: str) -> str:
    """Символ % в имени файла yt-dlp воспримет как шаблон — экранируем его."""
    return name.replace("%", "%%")


# ════════════════════════════════════════════════════════════════════════════
#  SOUNDCLOUD
# ════════════════════════════════════════════════════════════════════════════
def _apply_blacklist(meta: dict) -> dict:
    """Очищает метаданные от фраз из пользовательского чёрного списка."""
    return blacklist.clean_meta_dict(meta, config.get_metadata_blacklist())


def _sc_fast_download(
    info: dict,
    meta: dict,
    dest_dir: Path,
    on_progress: ProgressCallback,
    *,
    audio_format: str = "mp3",
    subscriber_hq: bool = False,
    sc_oauth_token: str | None = None,
) -> Path:
    """
    БЫСТРЫЙ путь: карточка трека уже есть, поэтому отдаём yt-dlp готовые данные
    с одним-единственным (лучшим) вариантом потока — он не делает лишних запросов.
    """
    best = _pick_best_transcoding(info, prefer_hq=subscriber_hq)
    if best is None and not (subscriber_hq and info.get("downloadable") and info.get("has_downloads_left")):
        raise DownloadError(tr("err_no_open_stream"))

    slim = dict(info)
    slim["media"] = {"transcodings": [best]} if best else {"transcodings": []}
    slim["artwork_url"] = None                                      # обложку качаем сами, параллельно
    slim["user"] = {**(info.get("user") or {}), "avatar_url": None}
    token = info.get("secret_token")                                # для приватных ссылок /s-xxxx
    if not token:
        m = re.search(r"/(s-[A-Za-z0-9]+)$", info.get("_resolved_url", ""))
        token = m.group(1) if m else None

    tok = _get_sc_oauth_token(sc_oauth_token) if (subscriber_hq or sc_oauth_token) else ""
    ie = _sc_api()
    with _api_lock:
        prev_headers = dict(getattr(ie, "_HEADERS", {}) or {})
        try:
            if tok:
                ie._HEADERS["Authorization"] = f"OAuth {tok}"
            ie_result = ie._extract_info_dict(slim, None, token)    # 1 запрос: адрес потока
        finally:
            ie._HEADERS.clear()
            ie._HEADERS.update(prev_headers)

    stem = _prepare_safe_stem(
        dest_dir, _safe_stem(f"{meta['artist']} - {meta['title']}"), audio_format
    )
    ext = _yt_codec_for_format(audio_format)
    defer_mp3 = (config.normalize_audio_format(audio_format) == "mp3" and config.get_bpm_key_enabled())
    with _isolated_staging_dir() as staging_dir:
        with yt_dlp.YoutubeDL(
            _download_opts(
                staging_dir,
                _escape(stem),
                on_progress,
                audio_format=audio_format,
                defer_mp3_encode=defer_mp3,
            )
        ) as ydl:
            ydl.add_default_extra_info(ie_result, ie, info["_resolved_url"])
            result = ydl.process_ie_result(ie_result, download=True)
        src_s, chain_s = _describe_source_stream(result, audio_format, sc_transcoding=best)
        meta["_source_stream"] = src_s
        meta["_stream_chain"] = chain_s
        raw_path = _resolve_staged_file(staging_dir, _result_path(result, staging_dir / f"{stem}.{ext}"))
        staged_final = _finalize_audio_with_analysis(raw_path, audio_format, meta, on_progress)
        return _safe_replace_file(staged_final, dest_dir / f"{stem}{staged_final.suffix}")


def _sc_standard_download(
    url: str,
    meta: dict,
    dest_dir: Path,
    on_progress: ProgressCallback,
    *,
    audio_format: str = "mp3",
    subscriber_hq: bool = False,
    sc_oauth_token: str | None = None,
) -> Path:
    """ЗАПАСНОЙ путь: обычная загрузка через yt-dlp (медленнее, но не зависит от его внутренностей)."""
    if meta.get("title"):
        safe_base = _prepare_safe_stem(
            dest_dir, _safe_stem(f"{meta['artist']} - {meta['title']}"), audio_format
        )
        name = _escape(safe_base)
    else:
        safe_base = ""
        name = "%(uploader)s - %(title)s"
    defer_mp3 = (config.normalize_audio_format(audio_format) == "mp3" and config.get_bpm_key_enabled())
    with _isolated_staging_dir() as staging_dir:
        opts = _download_opts(
            staging_dir,
            name,
            on_progress,
            audio_format=audio_format,
            defer_mp3_encode=defer_mp3,
        )
        tok = _get_sc_oauth_token(sc_oauth_token) if (subscriber_hq or sc_oauth_token) else ""
        if tok:
            opts["username"] = "oauth"
            opts["password"] = tok
        with yt_dlp.YoutubeDL(opts) as ydl:
            result = ydl.extract_info(url, download=True)
            if result.get("_type") == "playlist":
                raise PlaylistDetectedError(url)
        if not meta.get("title"):  # карточку не получили заранее — берём данные из ответа yt-dlp
            meta.update(title=result.get("title") or "", artist=result.get("uploader") or "")
            meta.update(_apply_blacklist(meta))
        src_s, chain_s = _describe_source_stream(result, audio_format)
        meta["_source_stream"] = src_s
        meta["_stream_chain"] = chain_s
        ext = _yt_codec_for_format(audio_format)
        final_stem = safe_base or _prepare_safe_stem(
            dest_dir,
            _safe_stem(f"{meta.get('artist', '')} - {meta.get('title', 'track')}"),
            audio_format,
        )
        raw_path = _resolve_staged_file(staging_dir, _result_path(result, staging_dir / f"{final_stem}.{ext}"))
        staged_final = _finalize_audio_with_analysis(raw_path, audio_format, meta, on_progress)
        return _safe_replace_file(staged_final, dest_dir / f"{final_stem}{staged_final.suffix}")


def _download_soundcloud(
    url: str,
    dest_dir: Path,
    on_progress: ProgressCallback,
    *,
    audio_format: str = "mp3",
    subscriber_hq: bool = False,
    sc_oauth_token: str | None = None,
) -> dict:
    on_progress(0.02, tr("dl_sc_resolving"))
    try:
        info = sc_resolve(url, subscriber_hq=subscriber_hq, explicit_token=sc_oauth_token)
    except Exception:
        info = {}  # не страшно — попробуем стандартным путём ниже

    kind = info.get("kind")
    if kind == "playlist":
        raise PlaylistDetectedError(url)
    if kind and kind != "track":
        raise DownloadError(tr("err_not_a_track"))

    raw_meta = _info_to_meta(info) if info else {}
    if raw_meta:
        raw_meta["origin_url"] = url

    # 1) Трек закрыт на SoundCloud → ищем на YouTube по сырым (неочищенным) метаданным,
    # а чёрный список применяем перед сохранением файла и тегов
    if raw_meta.get("restriction") and raw_meta.get("title"):
        return _fallback_sc_to_youtube(
            raw_meta, dest_dir, on_progress, audio_format=audio_format, subscriber_hq=subscriber_hq
        )

    meta = _apply_blacklist(raw_meta) if raw_meta else {}

    # Обложку начинаем качать в фоне прямо сейчас — к концу загрузки аудио она уже будет готова
    cover: Future | None = _pool.submit(_fetch_bytes, meta.get("artwork_url", "")) if meta else None

    # 2) Быстрый путь → 3) при любой неожиданной ошибке — стандартный путь
    path = None
    if info:
        try:
            path = _sc_fast_download(
                info,
                meta,
                dest_dir,
                on_progress,
                audio_format=audio_format,
                subscriber_hq=subscriber_hq,
                sc_oauth_token=sc_oauth_token,
            )
        except Exception:
            path = None
    if path is None:
        try:
            path = _sc_standard_download(
                url,
                meta,
                dest_dir,
                on_progress,
                audio_format=audio_format,
                subscriber_hq=subscriber_hq,
                sc_oauth_token=sc_oauth_token,
            )
        except DownloadError:
            raise
        except Exception as e:
            msg = str(e).lower()
            if raw_meta.get("title") and ("drm" in msg or "geo" in msg or "not available" in msg):
                raw_meta["restriction"] = tr("restr_drm") if "drm" in msg else tr("restr_geo")
                return _fallback_sc_to_youtube(
                    raw_meta, dest_dir, on_progress, audio_format=audio_format, subscriber_hq=subscriber_hq
                )
            raise DownloadError(_friendly_error(e)) from e

    actual_src = str(meta.get("permalink_url") or (info.get("_resolved_url") if info else "") or url).strip()
    meta["source_url"] = actual_src
    meta["origin_url"] = url

    _enrich_bpm_and_key(path, meta, on_progress)
    on_progress(0.98, tr("dl_writing_tags"))
    apply_id3_tags(path, meta, cover.result(timeout=HTTP_TIMEOUT + 5) if cover else None)
    return {
        "title": meta.get("title", ""),
        "artist": meta.get("artist", ""),
        "path": str(path),
        "source": "soundcloud",
        "source_url": actual_src,
        "origin_url": url,
        "ext": path.suffix.lstrip(".").lower() or audio_format,
        "hq_used": bool(subscriber_hq),
        "bpm": meta.get("bpm", ""),
        "key": meta.get("key", ""),
        "source_stream": meta.get("_source_stream", ""),
        "stream_chain": meta.get("_stream_chain", ""),
    }


# ════════════════════════════════════════════════════════════════════════════
#  ПОИСК СОВПАДЕНИЙ (SoundCloud ⇄ YouTube)
# ════════════════════════════════════════════════════════════════════════════
def _norm_variant_set(words: set[str]) -> set[str]:
    out = set(words)
    if "rmx" in out:
        out.add("remix")
    if "acappella" in out:
        out.add("acapella")
    if "unplugged" in out:
        out.add("acoustic")
    if "lo" in out and "fi" in out:
        out.add("lofi")
    return out


def _has_version_conflict(orig_title: str, orig_artist: str, cand_title: str) -> bool:
    """
    Строго проверяет, не отличается ли тип версии (Remix / VIP / Live / Concert / Acoustic / Edit / Slowed).
    Также отсекает записи концертов и DJ-сетов по фразовым шаблонам (`live at ...`, `boiler room`, `dj set`).
    """
    if _LIVE_OR_SET_RE.search(cand_title or "") and not _LIVE_OR_SET_RE.search(orig_title or ""):
        return True

    orig_w = _norm_variant_set(_tokens(orig_title))
    art_w = _norm_variant_set(_tokens(orig_artist))
    cand_w = _norm_variant_set(_tokens(cand_title))

    orig_markers = (orig_w - art_w) & _SYMMETRIC_VARIANTS
    cand_markers = (cand_w - art_w) & _SYMMETRIC_VARIANTS
    if orig_markers != cand_markers:
        return True
    if (cand_w - orig_w - art_w) & _ONEWAY_BAD_VARIANTS:
        return True
    return False


def _extract_candidate_song_title(clean_cand: str, artist_names: list[str]) -> str:
    """
    Отделяет префикс исполнителя из заголовка ролика ('KAVARI - Like That' → 'Like That'),
    чтобы сверять именно название трека и не пропускать чужие песни с похожими словами.
    """
    artist_comps = {_compact(a) for a in artist_names if _compact(a)}
    for sep in (" - ", " – ", " — ", ": "):
        if sep in clean_cand:
            left, right = clean_cand.split(sep, 1)
            l_comp = _compact(left)
            if right.strip() and l_comp and any(
                ac == l_comp or (len(ac) >= 3 and ac in l_comp) for ac in artist_comps
            ):
                return right.strip()
    return clean_cand


def _match_track_candidate(
    title: str,
    artist: str,
    cand_title: str,
    cand_author: str,
    aliases: list[str] | None = None,
    label: str = "",
    via_isrc: bool = False,
) -> tuple[bool, float]:
    """
    Строгое двустороннее сопоставление трека по очищенному названию, псевдонимам артиста и маркерам версий.
    Не допускает ложных совпадений по короткой подстроке ('Run' ≠ 'Blood Run Cold', 'Like That' ≠ 'How You Like That').
    Возвращает (совпало_ли, текстовый_бонус_точности).
    """
    if _has_version_conflict(title, artist, cand_title):
        return False, 0.0

    clean_sc = _strip_title_noise(title) or title
    clean_cand = _strip_title_noise(cand_title) or cand_title
    clean_author = re.sub(r"\s*-\s*Topic$", "", (cand_author or "").strip(), flags=re.I)

    artist_names = list(aliases or [])
    if artist and artist.lower() not in {a.lower() for a in artist_names}:
        artist_names.insert(0, artist)

    cand_song = _extract_candidate_song_title(clean_cand, artist_names)

    # 1) Двусторонняя сверка названия трека (без подстрочного поиска коротких слов!)
    t_toks = _expanded_tokens(clean_sc) - _STOP_WORDS
    if not t_toks:
        t_toks = _expanded_tokens(clean_sc)

    c_title_toks = _expanded_tokens(clean_cand)
    c_song_toks = _expanded_tokens(cand_song)

    comp_sc = _compact(clean_sc)
    comp_cand_song = _compact(cand_song)

    overlap = (len(t_toks & c_song_toks) / len(t_toks)) if t_toks else 0.0
    exact_comp_hit = bool(comp_sc and comp_sc == comp_cand_song)

    min_overlap = 1.0 if len(t_toks) <= 2 else 0.75
    if overlap < min_overlap and not exact_comp_hit:
        return False, 0.0

    # Защита от лишних слов чужих треков ('How You Like That' при поиске 'Like That')
    artist_toks: set[str] = set()
    for al in artist_names:
        artist_toks |= _expanded_tokens(al)
    if label:
        artist_toks |= _expanded_tokens(label)

    cand_core_toks = c_song_toks - artist_toks - _STOP_WORDS - _SAFE_CAND_EXTRA_TOKENS
    if cand_core_toks and not exact_comp_hit:
        precision = len(t_toks & cand_core_toks) / len(cand_core_toks)
        if precision < 0.6:
            return False, 0.0

    # 2) Сверка артиста (по всем известным алиасам, слитному/раздельному написанию или лейблу)
    cand_all_toks = c_title_toks | _expanded_tokens(clean_author)
    cand_all_comp = _compact(f"{clean_cand} {clean_author}")

    artist_ok = not artist_names
    exact_channel_hit = False
    comp_author = _compact(clean_author)

    for al in artist_names:
        al_comp = _compact(al)
        al_toks = _expanded_tokens(al) - _STOP_WORDS
        if al_comp and comp_author and (al_comp == comp_author or (len(al_comp) >= 4 and al_comp in comp_author)):
            artist_ok = True
            exact_channel_hit = True
            break
        if (len(al_comp) >= 4 and al_comp in cand_all_comp) or (al_toks and al_toks <= cand_all_toks):
            artist_ok = True
            break

    if not artist_ok and label:
        lbl_comp = _compact(label)
        if len(lbl_comp) >= 4 and lbl_comp in cand_all_comp:
            artist_ok = True

    if not artist_ok and not via_isrc:
        return False, 0.0

    bonus = overlap * 14.0
    if exact_comp_hit:
        bonus += 12.0
    if exact_channel_hit:
        bonus += 16.0
    return True, bonus


def _classify_yt_release_type(yt_title: str, channel: str) -> tuple[float, bool]:
    """
    Оценивает студийность ролика YouTube ДО очистки скобок:
      • Авто-канал 'Artist - Topic'        → +28 баллов (чистый мастер-релиз дистрибьютора);
      • '(Official Audio)' / '(Audio)'     → +20 баллов (официальная аудиодорожка без клиповых вставок);
      • 'Official Music Video' / '(MV)'    → -22 балла и флаг is_music_video=True (строгий лимит длительности).
    """
    ch_low = (channel or "").strip().lower()
    is_topic = ch_low.endswith("- topic") or ch_low == "various artists - topic"
    if is_topic:
        return 28.0, False
    if _MUSIC_VIDEO_RE.search(yt_title or ""):
        return -22.0, True
    if _OFFICIAL_AUDIO_RE.search(yt_title or ""):
        return 20.0, False
    return 0.0, False


def _is_same_track(title: str, artist: str, cand_title: str, cand_author: str) -> bool:
    """Обратно-совместимая булева обёртка над _match_track_candidate."""
    ok, _ = _match_track_candidate(title, artist, cand_title, cand_author)
    return ok


def _yt_search_entries(query: str, limit: int = 10) -> list[dict]:
    """Выполняет быстрый плоский поиск на YouTube с повторной попыткой при временном сбое."""
    q = query.strip(" -")
    if not q:
        return []
    opts = {**_quiet(), "extract_flat": True}
    for attempt in range(2):
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                res = ydl.extract_info(f"ytsearch{limit}:{q}", download=False)
            entries = [e for e in ((res or {}).get("entries") or []) if e and e.get("id")]
            if entries:
                return entries
        except Exception:
            pass
        if attempt == 0:
            time.sleep(0.5)
    return []


def _probe_yt_duration(url: str) -> float:
    """Дозапрашивает точную длительность ролика, если extract_flat вернул None/0."""
    try:
        with yt_dlp.YoutubeDL(_quiet()) as ydl:
            info = ydl.extract_info(url, download=False, process=False)
        return float((info or {}).get("duration") or 0)
    except Exception:
        return 0.0


def find_youtube_candidates(meta: dict, max_results: int = 4) -> list[dict]:
    """
    Ищет студийные копии трека на YouTube с каскадом запросов (Official Audio, ISRC, название+артист, алиасы)
    и возвращает до `max_results` проверенных кандидатов по убыванию точности.
    Если кандидат №1 (например, авто-релиз Topic) заблокирован в стране пользователя,
    загрузчик сможет сразу скачать проверенного студийного кандидата №2 вместо сторонних площадок.
    """
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    aliases = list(meta.get("artist_aliases") or ([artist] if artist else []))
    label = (meta.get("label") or "").strip()
    isrc = (meta.get("isrc") or "").strip()
    target = float(meta.get("duration") or 0)
    if not title:
        return []

    clean_title = _strip_title_noise(title) or title

    queries: list[tuple[str, int, bool]] = []
    seen_q: set[str] = set()

    def add_query(q: str, limit: int = 10, via_isrc: bool = False):
        norm = q.strip(" -").lower()
        if norm and norm not in seen_q:
            seen_q.add(norm)
            queries.append((q.strip(" -"), limit, via_isrc))

    base_q = f"{artist} - {clean_title}" if artist else clean_title
    add_query(base_q, 10, False)
    if isrc:
        add_query(f'"{isrc}"', 6, True)
    add_query(f"{base_q} Official Audio", 8, False)
    if clean_title.lower() != title.lower():
        add_query(f"{artist} - {title}" if artist else title, 8, False)
    for alt in aliases:
        if _compact(alt) != _compact(artist):
            add_query(f"{alt} - {clean_title}", 8, False)
    if artist:
        add_query(f'"{artist}" "{clean_title}"', 8, False)

    seen_ids: set[str] = set()
    scored_hits: list[tuple[float, dict]] = []
    missing_dur_candidates: list[tuple[dict, float, bool]] = []

    def evaluate_entry(e: dict, via_isrc: bool, resolved_dur: float | None = None):
        vid = e.get("id")
        yt_title = (e.get("title") or "").strip()
        channel = (e.get("channel") or e.get("uploader") or "").strip()
        if not vid or not yt_title:
            return
        ok, text_bonus = _match_track_candidate(
            title, artist, yt_title, channel, aliases=aliases, label=label, via_isrc=via_isrc
        )
        if not ok:
            return

        dur = resolved_dur if resolved_dur is not None else float(e.get("duration") or 0)
        if target > 0 and dur <= 0 and resolved_dur is None:
            missing_dur_candidates.append((e, text_bonus, via_isrc))
            return

        type_bonus, is_mv = _classify_yt_release_type(yt_title, channel)
        diff = abs(dur - target) if (target > 0 and dur > 0) else 0.0
        max_diff = 3.5 if is_mv else (
            5.0 if (via_isrc and not _expanded_tokens(artist) & _expanded_tokens(f"{yt_title} {channel}"))
            else MAX_DURATION_DIFF
        )
        if target > 0 and (dur <= 0 or diff > max_diff):
            return

        score = 100.0 - diff * 4.0 + text_bonus + type_bonus
        if diff <= 1.5:
            score += 28.0
        elif diff <= 3.5:
            score += 18.0
        elif diff <= 5.5:
            score += 6.0
        if via_isrc:
            score += 22.0
        if label and _compact(label) and _compact(label) in _compact(channel):
            score += 10.0

        scored_hits.append((
            score,
            {
                "id": vid,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "title": yt_title,
                "channel": channel,
                "duration": dur,
                "diff": diff,
                "score": round(score, 1),
            },
        ))

    for query_str, limit, via_isrc in queries:
        for e in _yt_search_entries(query_str, limit=limit):
            vid = e.get("id")
            if not vid or vid in seen_ids:
                continue
            seen_ids.add(vid)
            evaluate_entry(e, via_isrc)

        # Если уже есть минимум 2 сильных студийных кандидата (или 1 эталонный + запасной) — экономим время
        scored_hits.sort(key=lambda item: item[0], reverse=True)
        strong = [h for sc, h in scored_hits if sc >= 132.0 and h["diff"] <= 3.0]
        if len(strong) >= 2:
            break

    if not scored_hits and missing_dur_candidates:
        missing_dur_candidates.sort(key=lambda item: item[1], reverse=True)
        for e, _, via_isrc in missing_dur_candidates[:2]:
            probed = _probe_yt_duration(f"https://www.youtube.com/watch?v={e['id']}")
            if probed > 0:
                evaluate_entry(e, via_isrc, resolved_dur=probed)

    scored_hits.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored_hits[:max(1, int(max_results))]]


def find_youtube_match(meta: dict) -> dict | None:
    """Возвращает лучшего проверенного кандидата на YouTube (или None)."""
    cands = find_youtube_candidates(meta, max_results=1)
    return cands[0] if cands else None


def find_soundcloud_match(artist: str, title: str, target_dur: float = 0.0) -> dict | None:
    """Обратный поиск на SoundCloud: используется только при строгом совпадении названия и длительности."""
    query = f"{artist} {title}".strip()
    if not query:
        return None
    try:
        res = _sc_call("https://api-v2.soundcloud.com/search/tracks", {"q": query, "limit": 10})
    except Exception:
        return None

    best, best_score = None, float("-inf")
    for info in (res or {}).get("collection") or []:
        meta = _info_to_meta(info)
        dur = float(meta.get("duration") or 0.0)
        if target_dur > 0 and dur <= 0:
            continue
        diff = abs(dur - target_dur) if (target_dur > 0 and dur > 0) else 0.0
        ok, text_bonus = _match_track_candidate(
            title, artist, meta["title"], meta["artist"], aliases=meta.get("artist_aliases")
        )
        if not ok:
            continue
        if target_dur > 0 and diff > ALT_MAX_DURATION_DIFF:
            continue
        # Если длительность неизвестна (target_dur <= 0), требуем идеального совпадения склеенного названия
        if target_dur <= 0 and _compact(_strip_title_noise(title) or title) != _compact(
            _strip_title_noise(meta["title"]) or meta["title"]
        ):
            continue
        score = 100.0 - diff * 4.0 + text_bonus + (0 if meta["restriction"] else 15)
        if score > best_score:
            best, best_score = {**meta, "diff": diff}, score
    return best


def enrich_meta_via_deezer(meta: dict) -> bool:
    """
    Обогащает карточку закрытого трека точным кодом ISRC, альбомом, годом и длительностью
    через бесплатный публичный API Deezer (без ключей и авторизации).
    Возвращает True, если метаданные были дополнены.
    """
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    target = float(meta.get("duration") or 0.0)
    if not title:
        return False
    if meta.get("isrc") and meta.get("album") and target > 0:
        return False

    clean_title = _strip_title_noise(title) or title
    query = f"{artist} {clean_title}".strip()
    if not query:
        return False

    search_url = f"https://api.deezer.com/search?q={urllib.parse.quote(query)}&limit=6"
    data = _http_get_json(search_url, timeout=6.0)
    items = (data or {}).get("data") if isinstance(data, dict) else None
    if not items:
        return False

    best_item = None
    best_score = float("-inf")
    comp_target_title = _compact(clean_title)

    for item in items:
        if not isinstance(item, dict):
            continue
        dz_id = item.get("id")
        dz_title = (item.get("title") or "").strip()
        dz_artist = ((item.get("artist") or {}).get("name") or "").strip()
        dz_dur = float(item.get("duration") or 0.0)
        if not dz_id or not dz_title or dz_dur <= 0:
            continue
        diff = abs(dz_dur - target) if target > 0 else 0.0
        if target > 0 and diff > 3.5:
            continue
        ok, text_bonus = _match_track_candidate(
            title,
            artist,
            dz_title,
            dz_artist,
            aliases=meta.get("artist_aliases"),
            label=meta.get("label") or "",
        )
        if not ok:
            continue
        if target <= 0 and _compact(_strip_title_noise(dz_title) or dz_title) != comp_target_title:
            continue
        score = 100.0 - diff * 5.0 + text_bonus
        if score > best_score:
            best_score = score
            best_item = item

    if not best_item:
        return False

    det = _http_get_json(f"https://api.deezer.com/track/{best_item['id']}", timeout=6.0)
    if not isinstance(det, dict):
        det = best_item

    changed = False
    isrc = str(det.get("isrc") or "").strip()
    if isrc and not meta.get("isrc"):
        meta["isrc"] = isrc
        changed = True
    alb_obj = det.get("album") if isinstance(det.get("album"), dict) else (best_item.get("album") or {})
    alb_title = str((alb_obj or {}).get("title") or "").strip()
    if alb_title and not meta.get("album"):
        meta["album"] = alb_title
        changed = True
    if target <= 0:
        dz_dur = float(det.get("duration") or best_item.get("duration") or 0.0)
        if dz_dur > 0:
            meta["duration"] = dz_dur
            changed = True
    if not meta.get("artwork_url"):
        art = str((alb_obj or {}).get("cover_xl") or (alb_obj or {}).get("cover_big") or "").strip()
        if art:
            meta["artwork_url"] = art
            changed = True
    if not meta.get("year"):
        rdate = str(det.get("release_date") or "")[:4]
        if rdate.isdigit():
            meta["year"] = rdate
            changed = True

    if changed:
        logger.info(
            f"Deezer enriched meta for '{artist} - {title}': ISRC={meta.get('isrc') or '-'}, dur={float(meta.get('duration') or 0):.0f}s",
            tag="MATCH",
        )
    return changed


def find_audius_match(meta: dict) -> dict | None:
    """
    Ищет открытый студийный поток 320 kbps MP3 в децентрализованной сети Audius
    (0 региональных блокировок по всему миру, строгая сверка длительности ≤ 4 сек).
    """
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    target = float(meta.get("duration") or 0)
    if target <= 0 or not title:
        return None
    clean_title = _strip_title_noise(title) or title
    query = f"{artist} {clean_title}".strip()
    if not query:
        return None

    api = f"https://api.audius.co/v1/tracks/search?query={urllib.parse.quote(query)}&app_name=SCDownloader"
    data = _http_get_json(api, timeout=7.0)
    items = (data or {}).get("data") if isinstance(data, dict) else None
    if not items:
        return None

    best, best_score = None, float("-inf")
    for item in items[:12]:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("id") or "").strip()
        if not tid or item.get("is_delete") or item.get("is_streamable") is False or item.get("is_premium"):
            continue
        au_title = (item.get("title") or "").strip()
        user = item.get("user") or {}
        au_artist = (user.get("name") or user.get("handle") or "").strip()
        au_handle = (user.get("handle") or "").strip()
        dur = float(item.get("duration") or 0)
        if not au_title or dur <= 0:
            continue
        diff = abs(dur - target)
        if diff > ALT_MAX_DURATION_DIFF:
            continue
        cand_author = f"{au_artist} {au_handle}".strip() if au_handle and au_handle.lower() != au_artist.lower() else au_artist
        ok, text_bonus = _match_track_candidate(
            title,
            artist,
            au_title,
            cand_author,
            aliases=meta.get("artist_aliases"),
            label=meta.get("label") or "",
        )
        if not ok:
            continue
        score = 100.0 - diff * 4.0 + text_bonus
        if score > best_score:
            best_score = score
            perm = str(item.get("permalink") or "").strip()
            web_url = (
                f"https://audius.co{perm}"
                if perm.startswith("/")
                else (perm if perm.startswith("http") else f"https://audius.co/tracks/{tid}")
            )
            art_obj = item.get("artwork") if isinstance(item.get("artwork"), dict) else {}
            best = {
                "id": tid,
                "url": f"https://api.audius.co/v1/tracks/{tid}/stream?app_name=SCDownloader",
                "webpage_url": web_url,
                "title": au_title,
                "channel": au_artist or au_handle,
                "duration": dur,
                "diff": diff,
                "provider": "Audius",
                "artwork_url": str(art_obj.get("1000x1000") or art_obj.get("480x480") or "").strip(),
            }
    return best


def find_open_sc_copy(meta: dict) -> dict | None:
    """Ищет открытую (не DRM / не превью) копию того же трека на SoundCloud со строгой сверкой длительности."""
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    target = float(meta.get("duration") or 0)
    if target <= 0:
        return None
    sc_id = str(meta.get("id") or "")
    clean_title = _strip_title_noise(title) or title
    query = f"{artist} {clean_title}".strip()
    if not query:
        return None
    try:
        res = _sc_call("https://api-v2.soundcloud.com/search/tracks", {"q": query, "limit": 10})
    except Exception:
        return None

    best, best_score = None, float("-inf")
    for info in (res or {}).get("collection") or []:
        cand = _info_to_meta(info)
        if cand["id"] == sc_id or cand.get("restriction") or not cand.get("permalink_url"):
            continue
        dur = float(cand.get("duration") or 0)
        if dur <= 0:
            continue
        diff = abs(dur - target)
        if diff > ALT_MAX_DURATION_DIFF:
            continue
        ok, text_bonus = _match_track_candidate(
            title,
            artist,
            cand["title"],
            cand["artist"],
            aliases=meta.get("artist_aliases"),
            label=meta.get("label") or "",
        )
        if not ok:
            continue
        score = 100.0 - diff * 4.0 + text_bonus
        if score > best_score:
            best_score = score
            best = {
                "id": cand["id"],
                "url": cand["permalink_url"],
                "title": cand["title"],
                "channel": cand["artist"],
                "duration": dur,
                "diff": diff,
                "provider": "SoundCloud",
            }
    return best


def find_bandcamp_match(meta: dict) -> dict | None:
    """
    Ищет открытый студийный трек через публичный JSON API Bandcamp
    (с предварительной фильтрацией по названию/артисту и проверкой длительности ≤ 4 сек).
    """
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    target = float(meta.get("duration") or 0)
    if target <= 0 or not title:
        return None
    clean_title = _strip_title_noise(title) or title
    query = f"{artist} {clean_title}".strip()
    if not query:
        return None

    data = _http_post_json(
        "https://bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic",
        {"search_text": query, "search_filter": "t", "full_page": False, "fan_id": None},
        headers={"Origin": "https://bandcamp.com", "Referer": "https://bandcamp.com/"},
        timeout=7.0,
    )
    results = (((data or {}).get("auto") or {}).get("results") or []) if isinstance(data, dict) else []
    links: list[str] = []
    for item in results:
        if not isinstance(item, dict) or item.get("type") != "t":
            continue
        link = str(item.get("item_url_path") or "").strip()
        if not link.startswith("http") or link in links:
            continue
        bc_name = (item.get("name") or "").strip()
        bc_band = (item.get("band_name") or "").strip()
        ok, _ = _match_track_candidate(
            title,
            artist,
            bc_name,
            bc_band,
            aliases=meta.get("artist_aliases"),
            label=meta.get("label") or "",
        )
        if ok:
            links.append(link)
        if len(links) >= 3:
            break

    if not links:
        return None

    best, best_score = None, float("-inf")
    with yt_dlp.YoutubeDL(_quiet()) as ydl:
        for link in links:
            try:
                info = ydl.extract_info(link, download=False)
            except Exception:
                continue
            if not info or not (info.get("formats") or info.get("url")):
                continue
            bc_title = (info.get("track") or info.get("title") or "").strip()
            bc_artist = (info.get("artist") or info.get("uploader") or "").strip()
            dur = float(info.get("duration") or 0)
            if dur <= 0:
                continue
            diff = abs(dur - target)
            if diff > ALT_MAX_DURATION_DIFF:
                continue
            ok, text_bonus = _match_track_candidate(
                title,
                artist,
                bc_title,
                bc_artist,
                aliases=meta.get("artist_aliases"),
                label=meta.get("label") or "",
            )
            if not ok:
                continue
            score = 100.0 - diff * 4.0 + text_bonus
            if score > best_score:
                best_score = score
                best = {
                    "id": str(info.get("id") or link),
                    "url": link,
                    "webpage_url": link,
                    "title": bc_title,
                    "channel": bc_artist,
                    "duration": dur,
                    "diff": diff,
                    "provider": "Bandcamp",
                }
    return best


def find_hearthis_match(meta: dict) -> dict | None:
    """
    Ищет открытый трек на DJ-платформе Hearthis.at (128–320 kbps MP3 / WAV,
    без региональных ограничений, строгая сверка длительности ≤ 4 сек).
    """
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    target = float(meta.get("duration") or 0)
    if target <= 0 or not title:
        return None
    clean_title = _strip_title_noise(title) or title
    query = f"{artist} {clean_title}".strip()
    if not query:
        return None

    api = f"https://api-v2.hearthis.at/search/?t={urllib.parse.quote(query)}&page=1&count=12"
    items = _http_get_json(api, timeout=7.0)
    if not isinstance(items, list) or not items:
        return None

    best, best_score = None, float("-inf")
    for item in items:
        if not isinstance(item, dict) or str(item.get("private") or "0") == "1":
            continue
        ht_title = (item.get("title") or "").strip()
        user = item.get("user") or {}
        ht_artist = (user.get("username") or user.get("permalink") or "").strip()
        try:
            dur = float(item.get("duration") or 0)
        except (TypeError, ValueError):
            dur = 0.0
        perm_url = str(item.get("permalink_url") or "").strip()
        stream_u = str(item.get("stream_url") or "").strip()
        target_u = perm_url or stream_u
        if not ht_title or not target_u or dur <= 0:
            continue
        diff = abs(dur - target)
        if diff > ALT_MAX_DURATION_DIFF:
            continue
        ok, text_bonus = _match_track_candidate(
            title,
            artist,
            ht_title,
            ht_artist,
            aliases=meta.get("artist_aliases"),
            label=meta.get("label") or "",
        )
        if not ok:
            continue
        score = 100.0 - diff * 4.0 + text_bonus + (6.0 if str(item.get("downloadable") or "0") == "1" else 0.0)
        if score > best_score:
            best_score = score
            best = {
                "id": str(item.get("id") or target_u),
                "url": target_u,
                "webpage_url": perm_url or target_u,
                "title": ht_title,
                "channel": ht_artist,
                "duration": dur,
                "diff": diff,
                "provider": "Hearthis.at",
            }
    return best


def find_dailymotion_match(meta: dict) -> dict | None:
    """Ищет открытую копию трека через публичный API Dailymotion (строго ≤ 4 сек расхождения длительности)."""
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    target = float(meta.get("duration") or 0)
    if target <= 0 or not title:
        return None
    clean_title = _strip_title_noise(title) or title
    query = f"{artist} {clean_title}".strip()
    if not query:
        return None

    api = (
        "https://api.dailymotion.com/videos?search="
        + urllib.parse.quote(query)
        + "&fields=id,title,duration,owner.screenname&limit=10"
    )
    data = _http_get_json(api, timeout=7.0)
    if not isinstance(data, dict):
        return None

    best, best_score = None, float("-inf")
    for item in (data or {}).get("list") or []:
        vid = item.get("id")
        dm_title = (item.get("title") or "").strip()
        channel = (item.get("owner.screenname") or "").strip()
        dur = float(item.get("duration") or 0)
        if not vid or not dm_title or dur <= 0:
            continue
        diff = abs(dur - target)
        if diff > ALT_MAX_DURATION_DIFF:
            continue
        ok, text_bonus = _match_track_candidate(
            title,
            artist,
            dm_title,
            channel,
            aliases=meta.get("artist_aliases"),
            label=meta.get("label") or "",
        )
        if not ok:
            continue
        score = 100.0 - diff * 4.0 + text_bonus
        if score > best_score:
            best_score = score
            dm_url = f"https://www.dailymotion.com/video/{vid}"
            best = {
                "id": vid,
                "url": dm_url,
                "webpage_url": dm_url,
                "title": dm_title,
                "channel": channel,
                "duration": dur,
                "diff": diff,
                "provider": "Dailymotion",
            }
    return best


def find_rutube_match(meta: dict) -> dict | None:
    """
    Ищет студийную аудиокопию на Rutube (работает в РФ/СНГ без VPN даже при недоступном YouTube,
    строго отсекает переводы, субтитры, каверы, концерты и расхождение длительности > 4 сек).
    """
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    target = float(meta.get("duration") or 0)
    if target <= 0 or not title:
        return None
    clean_title = _strip_title_noise(title) or title
    query = f"{artist} {clean_title}".strip()
    if not query:
        return None

    api = f"https://rutube.ru/api/search/video/?query={urllib.parse.quote(query)}&page=1"
    data = _http_get_json(api, timeout=7.0)
    results = (data or {}).get("results") if isinstance(data, dict) else None
    if not results:
        return None

    best, best_score = None, float("-inf")
    for item in results[:20]:
        if not isinstance(item, dict):
            continue
        if (
            item.get("is_livestream")
            or item.get("is_paid")
            or item.get("is_adult")
            or item.get("is_locked")
            or item.get("is_hidden")
        ):
            continue
        vid = str(item.get("id") or "").strip()
        rt_title = (item.get("title") or "").strip()
        author = item.get("author") or {}
        rt_channel = (author.get("name") or "").strip()
        dur = float(item.get("duration") or 0)
        v_url = str(item.get("video_url") or (f"https://rutube.ru/video/{vid}/" if vid else "")).strip()
        if not v_url or not rt_title or dur <= 0:
            continue
        diff = abs(dur - target)
        if diff > ALT_MAX_DURATION_DIFF:
            continue
        ok, text_bonus = _match_track_candidate(
            title,
            artist,
            rt_title,
            rt_channel,
            aliases=meta.get("artist_aliases"),
            label=meta.get("label") or "",
        )
        if not ok:
            continue
        score = 100.0 - diff * 4.0 + text_bonus
        if score > best_score:
            best_score = score
            best = {
                "id": vid or v_url,
                "url": v_url,
                "webpage_url": v_url,
                "title": rt_title,
                "channel": rt_channel,
                "duration": dur,
                "diff": diff,
                "provider": "Rutube",
            }
    return best


def find_yandex_music_match(meta: dict) -> dict | None:
    """
    Опциональный поиск студийного трека на Яндекс Музыке (вызывается ТОЛЬКО при `subscriber_hq=True`).
    Отсекает трибьюты ('Originally Performed by...') и требует активную сессию Яндекс Плюс в браузере.
    """
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    target = float(meta.get("duration") or 0)
    if target <= 0 or not title or not _yt_cookie_candidates():
        return None
    clean_title = _strip_title_noise(title) or title
    query = f"{artist} {clean_title}".strip()
    if not query:
        return None

    api = f"https://api.music.yandex.net/search?text={urllib.parse.quote(query)}&type=track&page=0&nococr=true"
    data = _http_get_json(api, timeout=6.0)
    tracks = ((((data or {}).get("result") or {}).get("tracks") or {}).get("results") or []) if isinstance(data, dict) else []
    if not tracks:
        return None

    best, best_score = None, float("-inf")
    for item in tracks[:10]:
        if not isinstance(item, dict) or item.get("available") is False:
            continue
        tid = item.get("id")
        albums = item.get("albums") or []
        aid = albums[0].get("id") if albums and isinstance(albums[0], dict) else None
        if not tid or not aid:
            continue
        t_base = (item.get("title") or "").strip()
        t_ver = (item.get("version") or "").strip()
        ym_title = f"{t_base} ({t_ver})" if t_ver else t_base
        ym_artists = ", ".join(
            (a.get("name") or "").strip()
            for a in (item.get("artists") or [])
            if isinstance(a, dict) and (a.get("name") or "").strip()
        )
        dur = float(item.get("durationMs") or 0) / 1000.0
        if not ym_title or dur <= 0:
            continue
        diff = abs(dur - target)
        if diff > ALT_MAX_DURATION_DIFF:
            continue
        ok, text_bonus = _match_track_candidate(
            title,
            artist,
            ym_title,
            ym_artists,
            aliases=meta.get("artist_aliases"),
            label=meta.get("label") or "",
        )
        if not ok:
            continue
        score = 100.0 - diff * 4.0 + text_bonus
        if score > best_score:
            best_score = score
            ym_url = f"https://music.yandex.ru/album/{aid}/track/{tid}"
            best = {
                "id": str(tid),
                "url": ym_url,
                "webpage_url": ym_url,
                "title": ym_title,
                "channel": ym_artists,
                "duration": dur,
                "diff": diff,
                "provider": "Яндекс Музыка",
                "requires_cookies": True,
            }
    return best


_OPEN_ALT_FINDERS = (
    find_audius_match,
    find_open_sc_copy,
    find_bandcamp_match,
    find_hearthis_match,
    find_dailymotion_match,
    find_rutube_match,
)


def iter_alternative_matches(meta: dict):
    """
    Последовательно ищет проверенные копии трека на открытых площадках без региональных блокировок:
    Audius (320 kbps) → SoundCloud (открытая копия) → Bandcamp → Hearthis.at → Dailymotion → Rutube.
    """
    for finder in _OPEN_ALT_FINDERS:
        try:
            hit = finder(meta)
            if hit:
                yield hit
        except Exception:
            continue


def find_alternative_match(meta: dict) -> dict | None:
    """Возвращает первого найденного кандидата из открытого анти-геоблок каскада."""
    return next(iter_alternative_matches(meta), None)


# ════════════════════════════════════════════════════════════════════════════
#  YOUTUBE
# ════════════════════════════════════════════════════════════════════════════
def _clean_yt_title(raw_title: str, raw_channel: str) -> tuple[str, str]:
    """'KAVARI - SERPENT CHAMBER (Official Audio)' + 'KAVARI - Topic' → ('KAVARI', 'SERPENT CHAMBER')."""
    cleaned = _strip_title_noise(raw_title or "")
    channel = re.sub(r"\s*-\s*Topic$", "", (raw_channel or "").strip(), flags=re.I)
    channel = re.sub(r"(?:VEVO|Official)$", "", channel, flags=re.I).strip() or (raw_channel or "").strip()
    for sep in (" - ", " – ", " — "):
        if sep in cleaned:
            left, right = cleaned.split(sep, 1)
            if left.strip() and right.strip():
                return left.strip(), right.strip()
    return channel, cleaned or (raw_title or "").strip()


def _download_with_match(
    match: dict,
    meta: dict,
    dest_dir: Path,
    cover: Future,
    reason: str,
    on_progress: ProgressCallback,
    source_tag: str,
    *,
    audio_format: str = "mp3",
    subscriber_hq: bool = False,
) -> dict:
    """Скачивает найденную альтернативную/YouTube-копию, проверяет полноту длительности и ставит теги."""
    clean_meta = _apply_blacklist(meta)
    provider = match.get("provider") or "YouTube"
    actual_src = str(match.get("webpage_url") or match.get("url") or "").strip()
    origin_u = str(meta.get("origin_url") or meta.get("permalink_url") or actual_src).strip()
    clean_meta["source_url"] = actual_src
    clean_meta["origin_url"] = origin_u

    raw_stem = _safe_stem(
        f"{clean_meta.get('artist') or match.get('channel') or 'Unknown'} - "
        f"{clean_meta.get('title') or match.get('title') or 'track'}"
    )
    stem = _prepare_safe_stem(dest_dir, raw_stem, audio_format)
    ext = _yt_codec_for_format(audio_format)

    dl_url = str(match.get("url") or actual_src).strip()
    fmt_override = ""
    if provider == "Rutube" or "rutube.ru" in dl_url.lower():
        # Выбираем минимальный по весу видеопоток с полноценным звуком AAC-LC (mp4a.40.2, ≤720p), избегая тяжёлых 1080p/4K
        fmt_override = "bestaudio/best[acodec*=mp4a.40.2][height<=720]/best[height<=720]/best[height<=480]/best"

    defer_mp3 = (config.normalize_audio_format(audio_format) == "mp3" and config.get_bpm_key_enabled())
    with _isolated_staging_dir() as staging_dir:
        def _run(cookies_spec: tuple[str] | None, alt_client: bool = False):
            _clear_dir_contents(staging_dir)
            opts = _download_opts(
                staging_dir,
                _escape(stem),
                on_progress,
                f"{provider}: ",
                cookies_spec,
                audio_format=audio_format,
                subscriber_hq=subscriber_hq,
                alt_player_client=alt_client,
                format_override=fmt_override,
                defer_mp3_encode=defer_mp3,
            )
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(dl_url, download=True)

        if source_tag == "yt_fallback":
            result = _yt_run_with_cookies(
                _run,
                on_progress,
                prefer_cookies=subscriber_hq,
                alt_client_fn=lambda: _run(None, alt_client=True),
            )
        elif match.get("requires_cookies"):
            global _working_cookie_browser
            result = None
            last_cookie_err: Exception | None = None
            for spec in _yt_cookie_candidates():
                try:
                    result = _run(spec)
                    _working_cookie_browser = spec[0]
                    break
                except Exception as err:
                    _record_chromium_cookie_lock(err, spec[0])
                    last_cookie_err = err
                    continue
            if result is None:
                raise DownloadError(str(last_cookie_err or f"{provider}: нет активной подписки в браузере"))
        else:
            result = _run(None)

        if isinstance(result, dict) and not result.get("duration") and match.get("duration"):
            result["duration"] = match["duration"]

        src_s, chain_s = _describe_source_stream(result, audio_format)
        if provider == "Audius" and src_s in ("MP3", "Stream", "AUDIO"):
            target_lbl = f"MP3 {MP3_BITRATE}" if config.normalize_audio_format(audio_format) == "mp3" else config.normalize_audio_format(audio_format).upper()
            src_s, chain_s = "MP3 320 kbps", f"MP3 320 kbps → {target_lbl}"

        raw_path = _resolve_staged_file(staging_dir, _result_path(result, staging_dir / f"{stem}.{ext}"))
        staged_final = _finalize_audio_with_analysis(
            raw_path, audio_format, clean_meta, on_progress, f"{provider}: "
        )

        # Жёсткая защита от 30-секундных превью прямо в staging_dir ДО переноса в папку пользователя
        target_dur = float(meta.get("duration") or match.get("duration") or 0.0)
        if target_dur > 45.0 and staged_final.is_file():
            try:
                af = MutagenFile(str(staged_final))
                actual_len = float(getattr(getattr(af, "info", None), "length", 0) or 0.0)
                if 0.5 < actual_len < (target_dur - 12.0):
                    staged_final.unlink(missing_ok=True)
                    raise DownloadError(
                        f"{provider}: отдано короткое превью ({actual_len:.0f} сек вместо {target_dur:.0f} сек)"
                    )
            except DownloadError:
                raise
            except Exception:
                pass

        path = _safe_replace_file(staged_final, dest_dir / f"{stem}{staged_final.suffix}")

    _enrich_bpm_and_key(path, clean_meta, on_progress)
    on_progress(0.98, tr("dl_writing_sc_tags"))
    fallback_art = (
        f"https://i.ytimg.com/vi/{match['id']}/hqdefault.jpg"
        if source_tag == "yt_fallback"
        else str(match.get("artwork_url") or "")
    )
    art = cover.result(timeout=HTTP_TIMEOUT + 5) or (_fetch_bytes(fallback_art) if fallback_art else None)
    apply_id3_tags(path, clean_meta, art)
    out = {
        "title": clean_meta.get("title", ""),
        "artist": clean_meta.get("artist", ""),
        "path": str(path),
        "source": source_tag,
        "source_url": actual_src,
        "origin_url": origin_u,
        "restriction": reason,
        "ext": path.suffix.lstrip(".").lower() or config.normalize_audio_format(audio_format),
        "hq_used": bool(subscriber_hq),
        "bpm": clean_meta.get("bpm", ""),
        "key": clean_meta.get("key", ""),
        "source_stream": src_s,
        "stream_chain": chain_s,
    }
    if source_tag == "yt_fallback":
        out.update({"yt_url": actual_src, "yt_diff": match["diff"]})
    else:
        out.update({"alt_url": actual_src, "alt_diff": match["diff"], "alt_provider": provider})
    return out


def _fallback_sc_to_youtube(
    meta: dict,
    dest_dir: Path,
    on_progress: ProgressCallback,
    *,
    audio_format: str = "mp3",
    subscriber_hq: bool = False,
    skip_youtube: bool = False,
) -> dict:
    """
    Анти-геоблок каскад для закрытых треков (DRM / 30-сек превью Go+ / региональная блокировка):
      1. Обогащение официального ISRC и альбома через публичный API Deezer;
      2. До 4 проверенных студийных кандидатов на YouTube (Topic / Official Audio);
      3. При `✦ HQ: ВКЛ` — Яндекс Музыка через сессию браузера (с отсевом 30-сек превью);
      4. Открытый глобальный + RU каскад без геоблоков:
         Audius (320 kbps) → SoundCloud (открытая копия) → Bandcamp → Hearthis.at → Dailymotion → Rutube.
    """
    reason = meta.get("restriction") or tr("restr_unavailable")
    # Обогащаем ISRC / альбом / обложку через Deezer ДО запуска фоновой загрузки обложки и поиска на YouTube
    try:
        enrich_meta_via_deezer(meta)
    except Exception:
        pass

    cover = _pool.submit(_fetch_bytes, meta.get("artwork_url", ""))   # обложка SoundCloud/Deezer — в фоне
    yt_err: Exception | None = None

    if not skip_youtube:
        on_progress(
            0.05,
            tr("dl_searching_yt", reason=reason, artist=meta.get("artist", ""), title=meta.get("title", "")),
        )
        try:
            candidates = find_youtube_candidates(meta, max_results=4)
        except Exception:
            candidates = []

        for idx, match in enumerate(candidates):
            logger.info(
                f"YT match #{idx + 1}: '{match.get('title')}' [{match.get('channel')}] "
                f"(diff={match.get('diff', 0):.1f}s, score={match.get('score', 0)}) -> {match.get('url')}",
                tag="MATCH",
            )
            on_progress(0.1, tr("dl_found_yt", diff=match["diff"]))
            try:
                return _download_with_match(
                    match,
                    meta,
                    dest_dir,
                    cover,
                    reason,
                    on_progress,
                    "yt_fallback",
                    audio_format=audio_format,
                    subscriber_hq=subscriber_hq,
                )
            except Exception as e:
                yt_err = e
                logger.warn(f"YT candidate #{idx + 1} failed ({match.get('url')}): {e}", tag="MATCH")
                # Если YouTube недоступен целиком по сети — сразу переходим к открытым площадкам без ожидания
                if _is_yt_network_or_block_error(e) and not _is_yt_auth_error(e):
                    break

    # При включённом HQ-режиме подписчика пробуем Яндекс Музыку (работает в РФ без VPN при наличии Плюса в браузере)
    if subscriber_hq:
        try:
            ym_hit = find_yandex_music_match(meta)
        except Exception:
            ym_hit = None
        if ym_hit:
            logger.info(
                f"HQ subscriber match (Яндекс Музыка): '{ym_hit.get('title')}' (diff={ym_hit.get('diff', 0):.1f}s) -> {ym_hit.get('webpage_url')}",
                tag="MATCH",
            )
            on_progress(0.10, tr("dl_found_alt", provider=ym_hit["provider"], diff=ym_hit["diff"]))
            try:
                return _download_with_match(
                    ym_hit,
                    meta,
                    dest_dir,
                    cover,
                    reason,
                    on_progress,
                    "alt_fallback",
                    audio_format=audio_format,
                    subscriber_hq=subscriber_hq,
                )
            except Exception as e:
                logger.warn(f"Yandex Music HQ attempt skipped ({ym_hit.get('webpage_url')}): {e}", tag="MATCH")

    # Запасной каскад по открытым источникам (только строгие совпадения длительности ≤ 4 сек)
    on_progress(0.08, tr("dl_searching_alt"))
    for alt in iter_alternative_matches(meta):
        logger.info(
            f"Alt match ({alt.get('provider')}): '{alt.get('title')}' "
            f"(diff={alt.get('diff', 0):.1f}s) -> {alt.get('webpage_url') or alt.get('url')}",
            tag="MATCH",
        )
        on_progress(0.12, tr("dl_found_alt", provider=alt["provider"], diff=alt["diff"]))
        try:
            return _download_with_match(
                alt,
                meta,
                dest_dir,
                cover,
                reason,
                on_progress,
                "alt_fallback",
                audio_format=audio_format,
                subscriber_hq=subscriber_hq,
            )
        except Exception as e:
            logger.warn(f"Alt candidate ({alt.get('provider')}) failed: {e}", tag="MATCH")
            if yt_err is None:
                yt_err = e
            continue

    if yt_err is not None:
        raise DownloadError(_friendly_error(yt_err)) from yt_err
    raise TrackUnavailableError(meta.get("title", ""), meta.get("artist", ""), meta.get("label", ""), reason)


def _yt_oembed(url: str) -> tuple[str, str]:
    """Название и автор ролика через публичный сервис oEmbed — работает даже для недоступных видео."""
    try:
        api = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe="")
        with urllib.request.urlopen(urllib.request.Request(api, headers=_HEADERS), timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return _clean_yt_title(data.get("title") or "", data.get("author_name") or "")
    except Exception:
        return "", ""


def _download_youtube(
    url: str,
    dest_dir: Path,
    on_progress: ProgressCallback,
    *,
    audio_format: str = "mp3",
    subscriber_hq: bool = False,
) -> dict:
    """
    Ссылка YouTube → MP3 320 kbps, WAV, AIFF или FLAC.
    Очищает хвосты автомиксов (`&list=RD...`), использует cookies браузера / резервный клиент при антиботе,
    и аккуратно обогащает обложку 500×500 и теги с SoundCloud без подмены названия чужим треком.
    """
    on_progress(0.02, tr("dl_yt_resolving"))
    clean_url = _normalize_youtube_url(url)
    raw_box: dict = {}
    sc_holder: list[Future | None] = [None]
    ext = _yt_codec_for_format(audio_format)

    defer_mp3 = (config.normalize_audio_format(audio_format) == "mp3" and config.get_bpm_key_enabled())
    with _isolated_staging_dir() as staging_dir:
        def _run_yt(cookies_spec: tuple[str] | None, alt_client: bool = False):
            _clear_dir_contents(staging_dir)
            opts = _download_opts(
                staging_dir,
                "%(id)s",
                on_progress,
                "YouTube: ",
                cookies_spec,
                audio_format=audio_format,
                subscriber_hq=subscriber_hq,
                alt_player_client=alt_client,
                defer_mp3_encode=defer_mp3,
            )
            with yt_dlp.YoutubeDL(opts) as ydl:
                raw = ydl.extract_info(clean_url, download=False, process=False)
                if raw.get("_type") == "playlist":
                    raise PlaylistDetectedError(url)
                if raw.get("_type") not in ("url", "url_transparent") and (raw.get("track") or raw.get("title")):
                    artist_i, title_i = _clean_yt_title(
                        raw.get("track") or raw.get("title") or "",
                        raw.get("artist") or raw.get("channel") or raw.get("uploader") or "",
                    )
                    dur_i = float(raw.get("duration") or 0)
                    if sc_holder[0] is None and title_i and dur_i > 0:
                        sc_holder[0] = _pool.submit(find_soundcloud_match, artist_i, title_i, dur_i)
                    raw_box.update(raw=raw, artist=artist_i, title=title_i, duration=dur_i)
                    return ydl.process_ie_result(raw, download=True)
                return ydl.extract_info(clean_url, download=True)

        try:
            result = _yt_run_with_cookies(
                _run_yt,
                on_progress,
                prefer_cookies=subscriber_hq,
                alt_client_fn=lambda: _run_yt(None, alt_client=True),
            )
        except DownloadError:
            raise
        except Exception as e:
            _clear_dir_contents(staging_dir)
            # ВАЖНО: если ролик недоступен на YouTube (геоблок/удаление), но название известно из oEmbed —
            # сначала ищем открытый оригинал на SoundCloud, а если и на SC он под DRM — запускаем открытый каскад
            # со строгой эталонной длительностью из карточки SoundCloud или Deezer!
            if not _is_yt_network_or_block_error(e):
                artist_oe, title_oe = _yt_oembed(clean_url)
                if title_oe and artist_oe:
                    match = find_soundcloud_match(artist_oe, title_oe, target_dur=0.0)
                    if match and match.get("permalink_url") and not match.get("restriction"):
                        logger.info(
                            f"YT video unavailable; strict SC fallback: '{artist_oe} - {title_oe}' -> {match['permalink_url']}",
                            tag="MATCH",
                        )
                        on_progress(0.08, tr("dl_yt_to_sc", artist=artist_oe, title=title_oe))
                        res = _download_soundcloud(
                            match["permalink_url"],
                            dest_dir,
                            on_progress,
                            audio_format=audio_format,
                            subscriber_hq=subscriber_hq,
                        )
                        return {
                            **res,
                            "source": "sc_fallback",
                            "sc_url": match["permalink_url"],
                            "source_url": match["permalink_url"],
                            "origin_url": clean_url,
                        }
                    fb_meta = dict(match) if (match and float(match.get("duration") or 0) > 0) else {
                        "title": title_oe,
                        "artist": artist_oe,
                        "artist_aliases": [artist_oe],
                        "duration": 0.0,
                        "origin_url": clean_url,
                        "restriction": tr("restr_geo"),
                    }
                    fb_meta["origin_url"] = clean_url
                    enrich_meta_via_deezer(fb_meta)
                    if float(fb_meta.get("duration") or 0) > 0:
                        try:
                            return _fallback_sc_to_youtube(
                                fb_meta,
                                dest_dir,
                                on_progress,
                                audio_format=audio_format,
                                subscriber_hq=subscriber_hq,
                                skip_youtube=True,
                            )
                        except Exception:
                            pass
            raise DownloadError(_friendly_error(e)) from e

        # Берём метаданные из финального раскрытого `result` (гарантированно не None даже для &list=RD...)
        info_doc = result if isinstance(result, dict) and (result.get("title") or result.get("track")) else raw_box.get("raw", {})
        artist, title = _clean_yt_title(
            info_doc.get("track") or info_doc.get("title") or raw_box.get("title") or "",
            info_doc.get("artist") or info_doc.get("channel") or info_doc.get("uploader") or raw_box.get("artist") or "",
        )
        dur_val = float(info_doc.get("duration") or raw_box.get("duration") or 0.0)
        vid_id = str(info_doc.get("id") or "track")
        actual_yt_url = str(info_doc.get("webpage_url") or clean_url).strip()

        sc_future = sc_holder[0]
        if sc_future is None and title and dur_val > 0:
            sc_future = _pool.submit(find_soundcloud_match, artist, title, dur_val)

        src_s, chain_s = _describe_source_stream(result, audio_format)
        raw_path = _resolve_staged_file(staging_dir, _result_path(result, staging_dir / f"{vid_id}.{ext}"))
        sp_meta: dict = {"duration": dur_val}
        staged_final = _finalize_audio_with_analysis(raw_path, audio_format, sp_meta, on_progress, "YouTube: ")
        try:
            sc_meta = sc_future.result(timeout=15) if sc_future else None
        except Exception:
            sc_meta = None

        # Используем обложку 500×500 и доп. теги с SoundCloud ТОЛЬКО при точном совпадении длительности (≤ 3.5 сек),
        # не подменяя название/артиста скачанного YouTube-трека, если они уже определены из самого ролика.
        use_sc = bool(sc_meta and float(sc_meta.get("diff", 99.0)) <= 3.5)
        meta = {
            "title": (title or (sc_meta.get("title") if use_sc else "") or vid_id).strip(),
            "artist": (artist or (sc_meta.get("artist") if use_sc else "") or "").strip(),
            "album": ((sc_meta.get("album") if use_sc else "") or info_doc.get("album") or "").strip(),
            "genre": ((sc_meta.get("genre") if use_sc else "") or "").strip(),
            "label": ((sc_meta.get("label") if use_sc else "") or "").strip(),
            "isrc": ((sc_meta.get("isrc") if use_sc else "") or "").strip(),
            "year": ((sc_meta.get("year") if use_sc else "") or str(info_doc.get("upload_date") or "")[:4]).strip(),
            "duration": dur_val,
            "artwork_url": (
                (sc_meta.get("artwork_url") if use_sc else "")
                or f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"
            ),
            "source_url": actual_yt_url,
            "origin_url": clean_url,
        }
        if sp_meta.get("_analysis_done"):
            meta["bpm"] = sp_meta.get("bpm", "")
            meta["key"] = sp_meta.get("key", "")
            meta["_analysis_done"] = True

        meta = _apply_blacklist(meta)
        meta["source_url"] = actual_yt_url
        meta["origin_url"] = clean_url

        stem_label = f"{meta['artist']} - {meta['title']}" if meta.get("artist") else meta["title"]
        final_stem = _prepare_safe_stem(dest_dir, _safe_stem(stem_label), audio_format)
        path = _safe_replace_file(staged_final, dest_dir / f"{final_stem}{staged_final.suffix}")

    _enrich_bpm_and_key(path, meta, on_progress)
    on_progress(0.98, tr("dl_writing_tags"))
    apply_id3_tags(path, meta, _fetch_bytes(meta.get("artwork_url", "")))
    return {
        "title": meta["title"],
        "artist": meta["artist"],
        "path": str(path),
        "source": "youtube",
        "source_url": actual_yt_url,
        "origin_url": clean_url,
        "enriched_from_sc": use_sc,
        "ext": path.suffix.lstrip(".").lower() or config.normalize_audio_format(audio_format),
        "hq_used": bool(subscriber_hq),
        "bpm": meta.get("bpm", ""),
        "key": meta.get("key", ""),
        "source_stream": src_s,
        "stream_chain": chain_s,
    }


# ════════════════════════════════════════════════════════════════════════════
#  ПЛЕЙЛИСТЫ И СЕТЫ (SOUNDCLOUD SETS / YOUTUBE PLAYLISTS)
# ════════════════════════════════════════════════════════════════════════════
def extract_playlist_items(url: str, *, subscriber_hq: bool | None = None) -> dict:
    """
    Извлекает список треков из плейлиста YouTube или сета SoundCloud (до 200 позиций)
    для окна выбора треков пользователем.
    Возвращает:
      {'title': str, 'url': str, 'entries': [{'url', 'title', 'artist', 'duration'}, ...]}
    """
    full_url = _expand_short_link(url.strip())
    hq = config.get_subscriber_hq() if subscriber_hq is None else bool(subscriber_hq)
    is_yt = is_youtube_url(full_url)

    # Быстрый путь для сетов SoundCloud через API v2 (дозапрос заглушек пачками по 50 через /tracks?ids=...)
    if not is_yt:
        try:
            sc_info = sc_resolve(full_url, subscriber_hq=hq)
            if sc_info.get("kind") == "playlist":
                raw_tracks = (sc_info.get("tracks") or [])[:200]
                if raw_tracks:
                    missing_ids: list[str] = []
                    seen_missing: set[str] = set()
                    for t in raw_tracks:
                        if not isinstance(t, dict):
                            continue
                        if not (t.get("permalink_url") and t.get("title")):
                            tid = str(t.get("id") or "").strip()
                            if tid and tid not in seen_missing:
                                seen_missing.add(tid)
                                missing_ids.append(tid)

                    by_id: dict[str, dict] = {}
                    if missing_ids:
                        pl_id = str(sc_info.get("id") or "").strip()
                        pl_secret = str(sc_info.get("secret_token") or "").strip()
                        if not pl_secret:
                            m_sec = re.search(r"/(s-[A-Za-z0-9]+)(?:[/?#]|$)", full_url)
                            pl_secret = m_sec.group(1) if m_sec else ""

                        for pos in range(0, len(missing_ids), 50):
                            chunk = missing_ids[pos : pos + 50]
                            query: dict[str, str] = {"ids": ",".join(chunk)}
                            if pl_id:
                                query["playlistId"] = pl_id
                            if pl_secret:
                                query["playlistSecretToken"] = pl_secret
                            batch = _sc_call(
                                "https://api-v2.soundcloud.com/tracks",
                                query,
                                subscriber_hq=hq,
                            )
                            if isinstance(batch, list):
                                for tr_obj in batch:
                                    if isinstance(tr_obj, dict) and tr_obj.get("id"):
                                        by_id[str(tr_obj["id"])] = tr_obj

                    pl_user = (sc_info.get("user") or {}).get("username") or ""
                    items: list[dict] = []
                    for t in raw_tracks:
                        if not isinstance(t, dict):
                            continue
                        full_t = t if (t.get("permalink_url") and t.get("title")) else by_id.get(str(t.get("id") or ""))
                        if not full_t:
                            continue
                        m = _info_to_meta(full_t)
                        t_url = str(m.get("permalink_url") or "").strip()
                        if not t_url:
                            continue
                        t_secret = str(full_t.get("secret_token") or "").strip()
                        if t_secret and f"/{t_secret}" not in t_url and "secret_token=" not in t_url:
                            t_url = f"{t_url.rstrip('/')}/{t_secret}"
                        items.append({
                            "url": t_url,
                            "title": m["title"] or "Track",
                            "artist": m["artist"] or pl_user,
                            "duration": float(m.get("duration") or 0.0),
                        })

                    if items:
                        return {
                            "title": (sc_info.get("title") or "SoundCloud Set").strip(),
                            "url": full_url,
                            "entries": items,
                        }
        except Exception:
            pass

    def _run_flat(cookies_spec: tuple[str] | None):
        opts = {
            **_quiet(),
            "extract_flat": "in_playlist",
            "playlistend": 200,
        }
        if cookies_spec:
            opts["cookiesfrombrowser"] = cookies_spec
        if not is_yt and hq:
            tok = _get_sc_oauth_token()
            if tok:
                opts["username"] = "oauth"
                opts["password"] = tok
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(full_url, download=False)

    try:
        info = _yt_run_with_cookies(_run_flat, prefer_cookies=hq) if is_yt else _run_flat(None)
    except Exception as exc:
        raise DownloadError(_friendly_error(exc)) from exc

    if not info:
        raise DownloadError(tr("err_404"))

    pl_title = (info.get("title") or ("YouTube Playlist" if is_yt else "SoundCloud Set")).strip()
    pl_uploader = (info.get("uploader") or info.get("channel") or "").strip()
    items: list[dict] = []

    for idx, entry in enumerate((info.get("entries") or [])[:200], 1):
        if not entry:
            continue
        raw_url = str(entry.get("url") or entry.get("webpage_url") or "").strip()
        vid = str(entry.get("id") or "").strip()
        if raw_url.startswith("http"):
            entry_url = raw_url
        elif is_yt and vid:
            entry_url = f"https://www.youtube.com/watch?v={vid}"
        else:
            continue

        raw_t = str(entry.get("title") or "").strip()
        if raw_t in ("[Deleted video]", "[Private video]"):
            continue
        raw_u = str(entry.get("uploader") or entry.get("channel") or entry.get("artist") or pl_uploader).strip()
        if is_yt:
            art, tit = _clean_yt_title(raw_t, raw_u)
        else:
            art, tit = raw_u, raw_t or f"Track {idx}"
        dur = float(entry.get("duration") or 0.0)
        items.append({
            "url": entry_url,
            "title": tit or raw_t or f"Track {idx}",
            "artist": art,
            "duration": dur,
        })

    if not items:
        raise DownloadError(tr("err_404"))

    return {"title": pl_title, "url": full_url, "entries": items}


# ════════════════════════════════════════════════════════════════════════════
#  ТОЧКА ВХОДА — эту функцию вызывает интерфейс
# ════════════════════════════════════════════════════════════════════════════
def download(
    url: str,
    dest_dir: Path,
    on_progress: ProgressCallback,
    *,
    audio_format: str = "mp3",
    subscriber_hq: bool | None = None,
    sc_oauth_token: str | None = None,
) -> dict:
    """
    Скачивает трек по ссылке в папку dest_dir и возвращает словарь:
      {'title', 'artist', 'path', 'source', 'ext', 'hq_used', 'bpm', 'key', ...}
    Поддерживает форматы 'mp3', 'wav', 'aiff' и 'flac',
    а также режим повышенного качества `subscriber_hq` для подписчиков SC Go+ / YT Premium.
    """
    url = url.strip()
    if not is_valid_url(url):
        raise DownloadError(tr("err_invalid_url"))
    dest_dir.mkdir(parents=True, exist_ok=True)
    fmt = config.normalize_audio_format(audio_format)
    hq = config.get_subscriber_hq() if subscriber_hq is None else bool(subscriber_hq)
    t0 = time.perf_counter()
    logger.info(f"Start download ({fmt.upper()}, HQ={hq}): {url}", tag="DL")
    try:
        if is_youtube_url(url):
            res = _download_youtube(url, dest_dir, on_progress, audio_format=fmt, subscriber_hq=hq)
        else:
            res = _download_soundcloud(
                url,
                dest_dir,
                on_progress,
                audio_format=fmt,
                subscriber_hq=hq,
                sc_oauth_token=sc_oauth_token,
            )
        elapsed = time.perf_counter() - t0
        chain = res.get("stream_chain") or fmt.upper()
        logger.ok(
            f"Saved in {elapsed:.1f}s [{chain}] -> {Path(res.get('path', '')).name}",
            tag="DL",
        )
        return res
    except PlaylistDetectedError:
        logger.info(f"Playlist/set detected: {url}", tag="DL")
        raise
    except Exception as exc:
        logger.error(f"Download failed for {url}: {exc}", tag="DL")
        raise


def shutdown_background_pool() -> None:
    """Мгновенно отменяет ожидающие задачи пула потоков, чтобы процесс не задерживался при выходе."""
    try:
        _pool.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass
