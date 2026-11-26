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
import json
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import yt_dlp
from mutagen.id3 import APIC, ID3, ID3NoHeaderError, TALB, TCON, TDRC, TIT2, TPE1, TPUB, TSRC

from . import config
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
MAX_DURATION_DIFF = 15.0    # макс. разница длительности (сек), чтобы считать треки «одинаковыми»
HTTP_TIMEOUT = 10           # таймаут простых HTTP-запросов (сек)
_HEADERS = {"User-Agent": "Mozilla/5.0"}  # представляемся браузером при простых запросах

# Регулярные выражения (шаблоны для поиска в тексте)
_SC_RE = re.compile(r"^https?://([\w-]+\.)?(soundcloud\.com|snd\.sc)/\S+$", re.I)
_YT_RE = re.compile(r"^https?://([\w-]+\.)?(youtube\.com|youtu\.be)/\S+$", re.I)
_WORD_RE = re.compile(r"[\wа-яё]+", re.I)                     # «слова» для сравнения названий
_ALNUM_SPLIT_RE = re.compile(r"[a-zа-яё]+|\d+", re.I)         # разбиение слитных ников ('pig1987' → 'pig', '1987')
_NON_ALNUM_RE = re.compile(r"[^0-9a-zа-яё]+", re.I)
_BAD_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')    # символы, запрещённые в Windows

# Двусторонние маркеры версий: оригинал не должен путаться с ремиксом/VIP/лайвом и наоборот
_SYMMETRIC_VARIANTS = {
    "remix", "vip", "bootleg", "flip", "mashup",
    "instrumental", "acapella", "live", "nightcore", "slowed", "sped", "cover",
}
# Односторонний «шум» перезаливов на YouTube (отсекаем, если этого нет в оригинале)
_ONEWAY_BAD_VARIANTS = {
    "karaoke", "reverb", "8d", "reaction", "tutorial", "teaser", "snippet", "preview",
}
_STOP_WORDS = {"feat", "ft", "prod", "by"}

# «Мусор» в названиях треков на YouTube и SoundCloud: (Official Audio), (Original Mix), [FREE DL] и т.п.
_TITLE_NOISE_RE = re.compile(
    r"\s*[\(\[]\s*(?:"
    r"official\s*(?:music\s*)?(?:video|audio|visualizer|lyric\s*video|stream)?|"
    r"lyrics?|lyric\s*video|audio|video|visualizer|hd|hq|4k|mv|"
    r"original\s*mix|extended\s*mix|radio\s*edit|"
    r"out\s*now[^\)\]]*|free\s*(?:dl|download)[^\)\]]*|premiere|"
    r"prod\.?\s*(?:by\s*)?[^\)\]]*"
    r")\s*[\)\]]",
    re.I,
)
_TRAILING_PROD_RE = re.compile(r"\s+(?:prod\.?\s+by|prod\.)\s+.+$", re.I)
_FEAT_RE = re.compile(
    r"\s*(?:[\(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s+[^\)\]]+[\)\]]|(?:feat\.?|ft\.?|featuring)\s+.+)$",
    re.I,
)

# Запомненный рабочий браузер с cookies YouTube (чтобы не перебирать заново)
_working_cookie_browser: str | None = None

# Пул фоновых потоков для мелких параллельных задач (обложка, поиск на SoundCloud, warmup)
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="bg")


# ════════════════════════════════════════════════════════════════════════════
#  ОШИБКИ — свои типы исключений, чтобы интерфейс понимал, что произошло
# ════════════════════════════════════════════════════════════════════════════
class DownloadError(Exception):
    """Любая понятная пользователю ошибка скачивания."""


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


def _is_yt_auth_error(e: Exception) -> bool:
    """Проверяет, является ли ошибка yt-dlp запросом авторизации YouTube ('confirm you're not a bot')."""
    low = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).lower()
    return any(
        s in low
        for s in (
            "sign in to confirm",
            "not a bot",
            "cookies-from-browser",
            "login required",
            "authentication",
        )
    )


def _yt_cookie_candidates() -> list[tuple[str]]:
    """Список браузеров для штатной передачи личных cookies YouTube через yt-dlp."""
    mode = config.get_yt_cookies_browser()
    if mode == "off":
        return []
    if mode != "auto":
        return [(mode,)]
    order = ["firefox", "edge", "chrome", "brave"]
    if _working_cookie_browser and _working_cookie_browser in order:
        order = [_working_cookie_browser] + [b for b in order if b != _working_cookie_browser]
    return [(b,) for b in order]


def _yt_run_with_cookies(fn: Callable[[tuple[str] | None], object], on_progress: ProgressCallback | None = None):
    """
    Выполняет операцию yt-dlp сначала без cookies; при запросе входа в YouTube
    штатно пробует передать cookies из выбранного пользователем браузера.
    """
    global _working_cookie_browser
    try:
        return fn(None)
    except DownloadError:
        raise
    except Exception as first_err:
        if not _is_yt_auth_error(first_err):
            raise
        candidates = _yt_cookie_candidates()
        if not candidates:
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
                last_err = err
                continue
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
        req = urllib.request.Request(url, headers=_HEADERS)
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            if resp.headers.get_content_type() in ("image/jpeg", "image/png"):
                return resp.read()
    except Exception:
        pass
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


def _sc_call(api_url: str, query: dict | None = None) -> dict:
    """Один GET-запрос к API SoundCloud v2. client_id подставляется автоматически."""
    ie = _sc_api()
    return ie._call_api(api_url, "sc", query=query or {}, headers=ie._HEADERS, note=False)


def warmup() -> None:
    """Вызывается при запуске приложения: заранее готовит доступ к API (в фоне)."""
    _pool.submit(_sc_api)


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


def sc_resolve(url: str) -> dict:
    """Ссылка на трек → полная «карточка» трека из API SoundCloud (словарь JSON)."""
    full = _expand_short_link(url.strip())
    clean = full.split("?")[0].split("#")[0]  # убираем ?utm_source=... и прочие хвосты
    clean = re.sub(r"^(https?://(?:[\w-]+\.)?soundcloud\.com)/n(?=/|$)", r"\1", clean, flags=re.I)
    info = _sc_call(_sc_api()._resolv_url(clean))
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


def _pick_best_transcoding(info: dict) -> dict | None:
    """
    SoundCloud отдаёт один трек в нескольких вариантах («transcodings»):
    aac_160k (лучший для бесплатного доступа), aac_96k, mp3_128, opus_64 …
    Выбираем открытый вариант с максимальным битрейтом. Зашифрованные (DRM) — пропускаем.
    """
    best, best_score = None, -1
    for t in (info.get("media") or {}).get("transcodings") or []:
        protocol = (t.get("format") or {}).get("protocol") or ""
        preset = t.get("preset") or ""
        if not t.get("url") or "encrypted" in protocol or t.get("snipped") or preset.startswith("abr"):
            continue
        m = re.search(r"(\d+)k", preset)
        kbps = int(m.group(1)) if m else (128 if preset.startswith("mp3") else 64)
        score = kbps * 10 + (1 if protocol == "progressive" else 0)  # при равенстве — цельный файл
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
#  ЗАПИСЬ ТЕГОВ В MP3
# ════════════════════════════════════════════════════════════════════════════
def apply_id3_tags(mp3_path: Path, meta: dict, cover: bytes | None = None) -> None:
    """
    Записывает теги ID3v2.3 — версию, которую надёжнее всего читают Rekordbox, Traktor и CDJ.
    Каждый тег — это «фрейм» с коротким кодом:
      TIT2 — название, TPE1 — артист, TALB — альбом, TCON — жанр,
      TPUB — лейбл, TSRC — ISRC (международный код записи), TDRC — год, APIC — обложка.
    """
    if not mp3_path.is_file() or mp3_path.suffix.lower() != ".mp3":
        return
    try:
        tags = ID3(str(mp3_path))
    except ID3NoHeaderError:
        tags = ID3()

    frames = {"title": TIT2, "artist": TPE1, "album": TALB, "genre": TCON,
              "label": TPUB, "isrc": TSRC, "year": TDRC}
    for key, frame_cls in frames.items():
        if meta.get(key):
            tags.delall(frame_cls.__name__)                      # удаляем старое значение
            tags.add(frame_cls(encoding=3, text=meta[key]))      # encoding=3 → UTF-8

    if cover:
        mime = "image/png" if cover[:4] == b"\x89PNG" else "image/jpeg"
        tags.delall("APIC")
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=cover))  # type=3 → передняя обложка

    tags.save(str(mp3_path), v2_version=3)


# ════════════════════════════════════════════════════════════════════════════
#  ОБЩИЕ НАСТРОЙКИ СКАЧИВАНИЯ ДЛЯ yt-dlp
# ════════════════════════════════════════════════════════════════════════════
def _make_hook(on_progress: ProgressCallback, prefix: str = ""):
    """yt-dlp вызывает эту функцию много раз во время загрузки — пересчитываем в проценты."""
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
            on_progress(0.92, tr("dl_converting", prefix=prefix, bitrate=MP3_BITRATE))
    return hook


def _download_opts(
    dest_dir: Path,
    name_template: str,
    on_progress: ProgressCallback,
    prefix: str = "",
    cookies_from_browser: tuple[str] | None = None,
) -> dict:
    """
    Настройки yt-dlp для скачивания одного трека.
    name_template — имя файла без расширения; '%(...)s' внутри — это шаблоны yt-dlp.
    """
    opts = {
        **_quiet(),
        "format": "bestaudio/best",                              # лучшая аудиодорожка
        "outtmpl": str(dest_dir / f"{name_template}.%(ext)s"),
        "noplaylist": True,
        "overwrites": True,                                      # повторная загрузка заменяет файл
        "concurrent_fragment_downloads": FRAGMENT_THREADS,       # ← главное ускорение для HLS
        "http_chunk_size": 10 * 1024 * 1024,                     # большие файлы — кусками по 10 МБ
        "ffmpeg_location": str(ffmpeg_dir()),
        "progress_hooks": [_make_hook(on_progress, prefix)],
        "postprocessors": [
            # Единственный запуск ffmpeg: перекодировать в MP3. Теги и обложку пишем сами (mutagen).
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": MP3_BITRATE},
        ],
    }
    if cookies_from_browser:
        opts["cookiesfrombrowser"] = cookies_from_browser
    return opts


def _result_path(result: dict, fallback: Path) -> Path:
    """Путь к итоговому файлу из ответа yt-dlp (после конвертации это уже .mp3)."""
    return Path((result.get("requested_downloads") or [{}])[0].get("filepath") or fallback)


def _escape(name: str) -> str:
    """Символ % в имени файла yt-dlp воспримет как шаблон — экранируем его."""
    return name.replace("%", "%%")


# ════════════════════════════════════════════════════════════════════════════
#  SOUNDCLOUD
# ════════════════════════════════════════════════════════════════════════════
def _sc_fast_download(info: dict, meta: dict, dest_dir: Path, on_progress: ProgressCallback) -> Path:
    """
    БЫСТРЫЙ путь: карточка трека уже есть, поэтому отдаём yt-dlp готовые данные
    с одним-единственным (лучшим) вариантом потока — он не делает лишних запросов.
    """
    best = _pick_best_transcoding(info)
    if best is None:
        raise DownloadError(tr("err_no_open_stream"))

    slim = dict(info)
    slim["media"] = {"transcodings": [best]}                        # только лучший поток
    slim["artwork_url"] = None                                      # обложку качаем сами, параллельно
    slim["user"] = {**(info.get("user") or {}), "avatar_url": None}
    token = info.get("secret_token")                                # для приватных ссылок /s-xxxx
    if not token:
        m = re.search(r"/(s-[A-Za-z0-9]+)$", info.get("_resolved_url", ""))
        token = m.group(1) if m else None

    ie = _sc_api()
    ie_result = ie._extract_info_dict(slim, None, token)            # 1 запрос: адрес потока
    stem = _safe_stem(f"{meta['artist']} - {meta['title']}")
    with yt_dlp.YoutubeDL(_download_opts(dest_dir, _escape(stem), on_progress)) as ydl:
        ydl.add_default_extra_info(ie_result, ie, info["_resolved_url"])
        result = ydl.process_ie_result(ie_result, download=True)
    return _result_path(result, dest_dir / f"{stem}.mp3")


def _sc_standard_download(url: str, meta: dict, dest_dir: Path, on_progress: ProgressCallback) -> Path:
    """ЗАПАСНОЙ путь: обычная загрузка через yt-dlp (медленнее, но не зависит от его внутренностей)."""
    if meta.get("title"):
        name = _escape(_safe_stem(f"{meta['artist']} - {meta['title']}"))
    else:
        name = "%(uploader)s - %(title)s"
    with yt_dlp.YoutubeDL(_download_opts(dest_dir, name, on_progress)) as ydl:
        result = ydl.extract_info(url, download=True)
        if result.get("_type") == "playlist":
            raise DownloadError(tr("err_playlists_unsupported"))
    if not meta.get("title"):  # карточку не получили заранее — берём данные из ответа yt-dlp
        meta.update(title=result.get("title") or "", artist=result.get("uploader") or "")
    return _result_path(result, dest_dir / f"{name}.mp3")


def _download_soundcloud(url: str, dest_dir: Path, on_progress: ProgressCallback) -> dict:
    on_progress(0.02, tr("dl_sc_resolving"))
    try:
        info = sc_resolve(url)
    except Exception:
        info = {}  # не страшно — попробуем стандартным путём ниже

    kind = info.get("kind")
    if kind == "playlist":
        raise DownloadError(tr("err_playlists_unsupported"))
    if kind and kind != "track":
        raise DownloadError(tr("err_not_a_track"))

    meta = _info_to_meta(info) if info else {}

    # 1) Трек закрыт на SoundCloud → сразу ищем на YouTube (не тратим время на заведомо неудачную загрузку)
    if meta.get("restriction") and meta.get("title"):
        return _fallback_sc_to_youtube(meta, dest_dir, on_progress)

    # Обложку начинаем качать в фоне прямо сейчас — к концу загрузки аудио она уже будет готова
    cover: Future | None = _pool.submit(_fetch_bytes, meta.get("artwork_url", "")) if meta else None

    # 2) Быстрый путь → 3) при любой неожиданной ошибке — стандартный путь
    path = None
    if info:
        try:
            path = _sc_fast_download(info, meta, dest_dir, on_progress)
        except Exception:
            path = None
    if path is None:
        try:
            path = _sc_standard_download(url, meta, dest_dir, on_progress)
        except DownloadError:
            raise
        except Exception as e:
            msg = str(e).lower()
            if meta.get("title") and ("drm" in msg or "geo" in msg or "not available" in msg):
                meta["restriction"] = tr("restr_drm") if "drm" in msg else tr("restr_geo")
                return _fallback_sc_to_youtube(meta, dest_dir, on_progress)
            raise DownloadError(_friendly_error(e)) from e

    on_progress(0.98, tr("dl_writing_tags"))
    apply_id3_tags(path, meta, cover.result(timeout=HTTP_TIMEOUT + 5) if cover else None)
    return {"title": meta.get("title", ""), "artist": meta.get("artist", ""),
            "path": str(path), "source": "soundcloud"}


# ════════════════════════════════════════════════════════════════════════════
#  ПОИСК СОВПАДЕНИЙ (SoundCloud ⇄ YouTube)
# ════════════════════════════════════════════════════════════════════════════
def _norm_variant_set(words: set[str]) -> set[str]:
    out = set(words)
    if "rmx" in out or "rework" in out:
        out.add("remix")
    return out


def _has_version_conflict(orig_title: str, orig_artist: str, cand_title: str) -> bool:
    """Проверяет, не отличается ли тип версии (Remix / VIP / Live / Slowed / Instrumental)."""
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
    Устойчивое сопоставление трека по очищенному названию, псевдонимам артиста и маркерам версий.
    Возвращает (совпало_ли, текстовый_бонус_точности).
    """
    if _has_version_conflict(title, artist, cand_title):
        return False, 0.0

    clean_sc = _strip_title_noise(title) or title
    clean_cand = _strip_title_noise(cand_title) or cand_title
    clean_author = re.sub(r"\s*-\s*Topic$", "", (cand_author or "").strip(), flags=re.I)

    # 1) Сверка названия
    t_toks = _expanded_tokens(clean_sc) - _STOP_WORDS
    if not t_toks:
        t_toks = _expanded_tokens(clean_sc)
    c_title_toks = _expanded_tokens(clean_cand)

    comp_sc = _compact(clean_sc)
    comp_cand = _compact(clean_cand)

    overlap = (len(t_toks & c_title_toks) / len(t_toks)) if t_toks else 0.0
    compact_hit = bool(comp_sc and ((len(comp_sc) >= 3 and comp_sc in comp_cand) or comp_sc == comp_cand))
    if overlap < 0.6 and not compact_hit:
        return False, 0.0

    # 2) Сверка артиста (по всем известным алиасам, слитному/раздельному написанию или лейблу)
    cand_all_toks = c_title_toks | _expanded_tokens(clean_author)
    cand_all_comp = _compact(f"{clean_cand} {clean_author}")

    artist_names = list(aliases or [])
    if artist and artist.lower() not in {a.lower() for a in artist_names}:
        artist_names.insert(0, artist)

    artist_ok = not artist_names
    exact_channel_hit = False
    comp_author = _compact(clean_author)

    for al in artist_names:
        al_comp = _compact(al)
        al_toks = _expanded_tokens(al) - _STOP_WORDS
        if al_comp and comp_author and (al_comp == comp_author or al_comp in comp_author):
            artist_ok = True
            exact_channel_hit = True
            break
        if (len(al_comp) >= 2 and al_comp in cand_all_comp) or (al_toks and (al_toks & cand_all_toks)):
            artist_ok = True
            break

    if not artist_ok and label:
        lbl_comp = _compact(label)
        if len(lbl_comp) >= 3 and lbl_comp in cand_all_comp:
            artist_ok = True

    if not artist_ok and not via_isrc:
        return False, 0.0

    bonus = overlap * 12.0
    if comp_sc and (comp_sc == comp_cand or f"-{comp_sc}" in _compact(cand_title)):
        bonus += 6.0
    if exact_channel_hit:
        bonus += 16.0
    return True, bonus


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


def find_youtube_match(meta: dict) -> dict | None:
    """
    Ищет трек на YouTube с каскадом запросов (название+артист, ISRC, очищенный заголовок, псевдонимы)
    и выбирает лучшего кандидата по совпадению названия/артиста и близости длительности (в т.ч. 1–3 сек).
    """
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    aliases = list(meta.get("artist_aliases") or ([artist] if artist else []))
    label = (meta.get("label") or "").strip()
    isrc = (meta.get("isrc") or "").strip()
    target = float(meta.get("duration") or 0)
    if not title:
        return None

    clean_title = _strip_title_noise(title) or title

    # Формируем каскад поисковых запросов без дублей
    queries: list[tuple[str, int, bool]] = []
    seen_q: set[str] = set()

    def add_query(q: str, limit: int = 10, via_isrc: bool = False):
        norm = q.strip(" -").lower()
        if norm and norm not in seen_q:
            seen_q.add(norm)
            queries.append((q.strip(" -"), limit, via_isrc))

    add_query(f"{artist} - {clean_title}" if artist else clean_title, 10, False)
    if isrc:
        add_query(f'"{isrc}"', 6, True)
    if clean_title.lower() != title.lower():
        add_query(f"{artist} - {title}" if artist else title, 8, False)
    for alt in aliases:
        if _compact(alt) != _compact(artist):
            add_query(f"{alt} - {clean_title}", 8, False)
    if artist:
        add_query(f'"{artist}" "{clean_title}"', 8, False)

    seen_ids: set[str] = set()
    best: dict | None = None
    best_score = float("-inf")
    missing_dur_candidates: list[tuple[dict, float, bool]] = []

    def evaluate_entry(e: dict, via_isrc: bool, resolved_dur: float | None = None):
        nonlocal best, best_score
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

        diff = abs(dur - target) if (target > 0 and dur > 0) else 0.0
        max_diff = 5.0 if (via_isrc and not _expanded_tokens(artist) & _expanded_tokens(f"{yt_title} {channel}")) else MAX_DURATION_DIFF
        if target > 0 and (dur <= 0 or diff > max_diff):
            return

        score = 100.0 - diff * 3.0 + text_bonus
        if diff <= 1.5:
            score += 24.0
        elif diff <= 3.5:
            score += 18.0
        elif diff <= 6.0:
            score += 8.0
        if "topic" in channel.lower():
            score += 20.0
        if via_isrc:
            score += 22.0
        if label and _compact(label) and _compact(label) in _compact(channel):
            score += 10.0

        if score > best_score:
            best_score = score
            best = {
                "id": vid,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "title": yt_title,
                "channel": channel,
                "duration": dur,
                "diff": diff,
            }

    for query_str, limit, via_isrc in queries:
        for e in _yt_search_entries(query_str, limit=limit):
            vid = e.get("id")
            if not vid or vid in seen_ids:
                continue
            seen_ids.add(vid)
            evaluate_entry(e, via_isrc)

        # Если уже найден высокоточный результат (расхождение ≤ 4 сек и высокий балл) — не тратим время дальше
        if best is not None and best_score >= 112.0 and best["diff"] <= 4.0:
            return best

    # Если у перспективных кандидатов в плоском поиске не было длительности — уточняем её точечно (до 2 видео)
    if best is None and missing_dur_candidates:
        missing_dur_candidates.sort(key=lambda item: item[1], reverse=True)
        for e, _, via_isrc in missing_dur_candidates[:2]:
            probed = _probe_yt_duration(f"https://www.youtube.com/watch?v={e['id']}")
            if probed > 0:
                evaluate_entry(e, via_isrc, resolved_dur=probed)

    return best


def find_soundcloud_match(artist: str, title: str, target_dur: float = 0.0) -> dict | None:
    """Обратный поиск на SoundCloud: нужен для обложки/тегов YouTube-треков или как запасной источник."""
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
        dur = meta["duration"]
        diff = abs(dur - target_dur) if target_dur and dur else 0.0
        ok, text_bonus = _match_track_candidate(
            title, artist, meta["title"], meta["artist"], aliases=meta.get("artist_aliases")
        )
        if diff > MAX_DURATION_DIFF or not ok:
            continue
        score = 100 - diff * 3.0 + text_bonus + (0 if meta["restriction"] else 15)  # открытые треки — в приоритете
        if score > best_score:
            best, best_score = {**meta, "diff": diff}, score
    return best


def find_open_sc_copy(meta: dict) -> dict | None:
    """Ищет открытую (не DRM / не превью) перезалитую копию того же трека на SoundCloud."""
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    target = float(meta.get("duration") or 0)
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
        diff = abs(dur - target) if (target and dur) else 0.0
        if target and (dur <= 0 or diff > 6.0):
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
        score = 100.0 - diff * 3.0 + text_bonus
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
    """Ищет открытый трек на Bandcamp (публичный поиск + проверка через yt-dlp без скачивания)."""
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    target = float(meta.get("duration") or 0)
    clean_title = _strip_title_noise(title) or title
    query = f"{artist} {clean_title}".strip()
    if not query:
        return None
    try:
        search_url = "https://bandcamp.com/search?q=" + urllib.parse.quote(query)
        req = urllib.request.Request(search_url, headers=_HEADERS)
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            html = resp.read().decode("utf-8", "ignore")
    except Exception:
        return None

    links = list(dict.fromkeys(re.findall(r"https://[a-z0-9-]+\.bandcamp\.com/track/[a-z0-9-]+", html)))[:4]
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
            diff = abs(dur - target) if (target and dur) else 0.0
            if target and (dur <= 0 or diff > MAX_DURATION_DIFF):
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
            score = 100.0 - diff * 3.0 + text_bonus
            if score > best_score:
                best_score = score
                best = {
                    "id": str(info.get("id") or link),
                    "url": link,
                    "title": bc_title,
                    "channel": bc_artist,
                    "duration": dur,
                    "diff": diff,
                    "provider": "Bandcamp",
                }
    return best


def find_dailymotion_match(meta: dict) -> dict | None:
    """Ищет открытую копию трека через публичный API Dailymotion."""
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()
    target = float(meta.get("duration") or 0)
    clean_title = _strip_title_noise(title) or title
    query = f"{artist} {clean_title}".strip()
    if not query:
        return None
    try:
        api = (
            "https://api.dailymotion.com/videos?search="
            + urllib.parse.quote(query)
            + "&fields=id,title,duration,owner.screenname&limit=8"
        )
        req = urllib.request.Request(api, headers=_HEADERS)
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None

    best, best_score = None, float("-inf")
    for item in (data or {}).get("list") or []:
        vid = item.get("id")
        dm_title = (item.get("title") or "").strip()
        channel = (item.get("owner.screenname") or "").strip()
        dur = float(item.get("duration") or 0)
        if not vid or not dm_title:
            continue
        diff = abs(dur - target) if (target and dur) else 0.0
        if target and (dur <= 0 or diff > MAX_DURATION_DIFF):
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
        score = 100.0 - diff * 3.0 + text_bonus
        if score > best_score:
            best_score = score
            best = {
                "id": vid,
                "url": f"https://www.dailymotion.com/video/{vid}",
                "title": dm_title,
                "channel": channel,
                "duration": dur,
                "diff": diff,
                "provider": "Dailymotion",
            }
    return best


def find_alternative_match(meta: dict) -> dict | None:
    """Каскадный поиск открытых копий вне YouTube: SoundCloud-копия → Bandcamp → Dailymotion."""
    for finder in (find_open_sc_copy, find_bandcamp_match, find_dailymotion_match):
        try:
            hit = finder(meta)
            if hit:
                return hit
        except Exception:
            continue
    return None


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


def _download_with_match(match: dict, meta: dict, dest_dir: Path, cover: Future, reason: str, on_progress: ProgressCallback, source_tag: str) -> dict:
    """Скачивает найденную альтернативную/YouTube-копию и ставит теги SoundCloud."""
    provider = match.get("provider") or "YouTube"
    stem = _safe_stem(f"{meta.get('artist') or match.get('channel') or 'Unknown'} - {meta.get('title') or match.get('title') or 'track'}")

    def _run(cookies_spec: tuple[str] | None):
        opts = _download_opts(dest_dir, _escape(stem), on_progress, f"{provider}: ", cookies_spec)
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(match["url"], download=True)

    result = _yt_run_with_cookies(_run, on_progress) if source_tag == "yt_fallback" else _run(None)
    path = _result_path(result, dest_dir / f"{stem}.mp3")

    on_progress(0.98, tr("dl_writing_sc_tags"))
    fallback_art = f"https://i.ytimg.com/vi/{match['id']}/hqdefault.jpg" if source_tag == "yt_fallback" else ""
    art = cover.result(timeout=HTTP_TIMEOUT + 5) or (_fetch_bytes(fallback_art) if fallback_art else None)
    apply_id3_tags(path, meta, art)
    out = {
        "title": meta.get("title", ""),
        "artist": meta.get("artist", ""),
        "path": str(path),
        "source": source_tag,
        "restriction": reason,
    }
    if source_tag == "yt_fallback":
        out.update({"yt_url": match["url"], "yt_diff": match["diff"]})
    else:
        out.update({"alt_url": match["url"], "alt_diff": match["diff"], "alt_provider": provider})
    return out


def _fallback_sc_to_youtube(meta: dict, dest_dir: Path, on_progress: ProgressCallback) -> dict:
    """
    SoundCloud не отдаёт трек → ищем открытую копию на YouTube (с поддержкой cookies браузера),
    а если YouTube недоступен или просит капчу/вход — ищем на SoundCloud / Bandcamp / Dailymotion.
    """
    reason = meta.get("restriction") or tr("restr_unavailable")
    on_progress(
        0.05,
        tr("dl_searching_yt", reason=reason, artist=meta.get("artist", ""), title=meta.get("title", "")),
    )
    cover = _pool.submit(_fetch_bytes, meta.get("artwork_url", ""))   # обложка SoundCloud — в фоне
    try:
        match = find_youtube_match(meta)
    except Exception:
        match = None

    yt_err: Exception | None = None
    if match:
        on_progress(0.1, tr("dl_found_yt", diff=match["diff"]))
        try:
            return _download_with_match(match, meta, dest_dir, cover, reason, on_progress, "yt_fallback")
        except Exception as e:
            yt_err = e

    # Запасной каскад по открытым источникам (если YT не нашёл или затребовал вход без сессии)
    on_progress(0.08, tr("dl_searching_alt"))
    alt = find_alternative_match(meta)
    if alt:
        on_progress(0.12, tr("dl_found_alt", provider=alt["provider"], diff=alt["diff"]))
        try:
            return _download_with_match(alt, meta, dest_dir, cover, reason, on_progress, "alt_fallback")
        except Exception as e:
            if yt_err is None:
                yt_err = e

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


def _download_youtube(url: str, dest_dir: Path, on_progress: ProgressCallback) -> dict:
    """
    Ссылка YouTube → MP3. Поддерживает личные cookies браузера при проверке на бота.
    Параллельно ищет трек на SoundCloud для обложки 500×500 и тегов.
    Если видео недоступно на YouTube — пробует SoundCloud / Bandcamp / Dailymotion.
    """
    on_progress(0.02, tr("dl_yt_resolving"))
    raw_box: dict = {}
    sc_holder: list[Future | None] = [None]

    def _run_yt(cookies_spec: tuple[str] | None):
        opts = _download_opts(dest_dir, "%(id)s", on_progress, "YouTube: ", cookies_spec)
        with yt_dlp.YoutubeDL(opts) as ydl:
            raw = ydl.extract_info(url, download=False, process=False)
            if raw.get("_type") == "playlist":
                raise DownloadError(tr("err_yt_playlists_unsupported"))
            artist_i, title_i = _clean_yt_title(
                raw.get("track") or raw.get("title") or "",
                raw.get("artist") or raw.get("channel") or raw.get("uploader") or "",
            )
            dur_i = float(raw.get("duration") or 0)
            if sc_holder[0] is None and title_i:
                sc_holder[0] = _pool.submit(find_soundcloud_match, artist_i, title_i, dur_i)
            raw_box.update(raw=raw, artist=artist_i, title=title_i, duration=dur_i)
            return ydl.process_ie_result(raw, download=True)

    try:
        result = _yt_run_with_cookies(_run_yt, on_progress)
    except DownloadError:
        raise
    except Exception as e:
        # Видео заблокировано / YouTube запросил вход → узнаём метаданные через oEmbed и ищем открытую копию
        artist_oe, title_oe = _yt_oembed(url)
        if title_oe:
            match = find_soundcloud_match(artist_oe, title_oe)
            if match and match.get("permalink_url") and not match.get("restriction"):
                on_progress(0.08, tr("dl_yt_to_sc", artist=artist_oe, title=title_oe))
                res = _download_soundcloud(match["permalink_url"], dest_dir, on_progress)
                return {**res, "source": "sc_fallback", "sc_url": match["permalink_url"]}
            alt_meta = {"title": title_oe, "artist": artist_oe, "artist_aliases": [artist_oe], "duration": 0}
            alt = find_alternative_match(alt_meta)
            if alt:
                on_progress(0.1, tr("dl_found_alt", provider=alt["provider"], diff=0.0))
                cover_fut = _pool.submit(_fetch_bytes, "")
                return _download_with_match(alt, alt_meta, dest_dir, cover_fut, "", on_progress, "alt_fallback")
        raise DownloadError(_friendly_error(e)) from e

    raw = raw_box["raw"]
    artist, title = raw_box["artist"], raw_box["title"]
    sc_future = sc_holder[0]

    path = _result_path(result, dest_dir / f"{raw.get('id', 'track')}.mp3")
    try:
        sc_meta = sc_future.result(timeout=20) if sc_future else None
    except Exception:
        sc_meta = None

    if sc_meta:  # трек нашёлся на SoundCloud — берём его «чистые» данные
        meta = sc_meta
    else:        # иначе — данные самого ролика
        meta = {"title": title, "artist": artist, "album": raw.get("album") or "",
                "year": str(raw.get("upload_date") or "")[:4],
                "artwork_url": f"https://i.ytimg.com/vi/{raw.get('id')}/hqdefault.jpg"}

    final = path.with_name(_safe_stem(f"{meta['artist']} - {meta['title']}") + path.suffix)
    if final != path:
        path = path.replace(final)  # переименование (заменит старый файл с тем же именем)

    on_progress(0.98, tr("dl_writing_tags"))
    apply_id3_tags(path, meta, _fetch_bytes(meta.get("artwork_url", "")))
    return {"title": meta["title"], "artist": meta["artist"], "path": str(path),
            "source": "youtube", "enriched_from_sc": bool(sc_meta)}


# ════════════════════════════════════════════════════════════════════════════
#  ТОЧКА ВХОДА — эту функцию вызывает интерфейс
# ════════════════════════════════════════════════════════════════════════════
def download(url: str, dest_dir: Path, on_progress: ProgressCallback) -> dict:
    """
    Скачивает трек по ссылке в папку dest_dir и возвращает словарь:
      {'title', 'artist', 'path', 'source', ...}
    source: 'soundcloud' | 'yt_fallback' (SC→YouTube) | 'youtube' | 'sc_fallback' (YouTube→SC).
    """
    url = url.strip()
    if not is_valid_url(url):
        raise DownloadError(tr("err_invalid_url"))
    dest_dir.mkdir(parents=True, exist_ok=True)
    if is_youtube_url(url):
        return _download_youtube(url, dest_dir, on_progress)
    return _download_soundcloud(url, dest_dir, on_progress)
