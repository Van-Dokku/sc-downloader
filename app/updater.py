"""
updater.py — проверка и установка обновлений SC Downloader в 1 клик через GitHub Releases.

Использует каскад источников проверки:
  1. HEAD / GET редирект https://github.com/Van-Dokku/sc-downloader/releases/latest
     (не подвержен лимиту REST API GitHub на анонимные запросы);
  2. RSS/Atom-лента релизов https://github.com/Van-Dokku/sc-downloader/releases.atom;
  3. GitHub REST API (запасной вариант + получение прямой ссылки на .zip и SHA-256).

Самообновление (1-Click Self-Updater):
  • Скачивает релизный .zip во временную папку %TEMP%\\SCDownloader_Update;
  • Проверяет контрольную сумму SHA-256 (если опубликована GitHub) и целостность ZIP (CRC-32);
  • Распаковывает архив с защитой от Zip-Slip и запускает фоновый скрипт замены файлов
    после штатного закрытия текущего процесса SCDownloader.exe.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from . import config

_CACHE_LOCK = threading.Lock()
_CACHED_INFO: dict = {}
_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def parse_version(raw: str) -> tuple[int, int, int]:
    """Извлекает до 3 числовых компонентов версии из строк вида '1.4', 'v1.6', '1.6.0'."""
    nums = [int(x) for x in re.findall(r"\d+", str(raw or ""))[:3]]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def _extract_tag_from_url(url: str) -> str:
    m = re.search(r"/releases/tag/([^/?#]+)", str(url or ""))
    return urllib.parse.unquote(m.group(1)).strip() if m else ""


def _fetch_latest_via_redirect(timeout: float) -> str:
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(config.GITHUB_LATEST_URL, headers=_HEADERS, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            tag = _extract_tag_from_url(resp.url)
            if tag:
                return tag
    return ""


def _fetch_latest_via_atom(timeout: float) -> str:
    req = urllib.request.Request(config.GITHUB_ATOM_URL, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        xml = resp.read().decode("utf-8", "ignore")
    m = re.search(r'/releases/tag/([^"/?#<]+)', xml)
    return urllib.parse.unquote(m.group(1)).strip() if m else ""


def _fetch_latest_via_api(timeout: float) -> str:
    api_url = "https://api.github.com/repos/Van-Dokku/sc-downloader/releases/latest"
    req = urllib.request.Request(api_url, headers={"User-Agent": "SCDownloader"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return str((data or {}).get("tag_name") or "").strip()


def get_cached_update_info() -> dict:
    """Возвращает последний закэшированный результат проверки обновлений (потокобезопасно)."""
    with _CACHE_LOCK:
        return dict(_CACHED_INFO)


def check_for_updates(current_version: str = config.APP_VERSION, timeout: float = 6.0) -> dict:
    """
    Проверяет наличие новой версии на GitHub Releases.
    Возвращает словарь:
      {'ok', 'has_update', 'latest_version', 'tag', 'current_version', 'url', 'error'}
    """
    latest_tag = ""
    last_err = ""
    for fetcher in (_fetch_latest_via_redirect, _fetch_latest_via_atom, _fetch_latest_via_api):
        try:
            tag = fetcher(timeout)
            if tag:
                latest_tag = tag
                break
        except Exception as exc:
            last_err = str(exc) or exc.__class__.__name__

    if not latest_tag:
        return {
            "ok": False,
            "has_update": False,
            "latest_version": "",
            "tag": "",
            "current_version": str(current_version),
            "url": config.GITHUB_RELEASES_URL,
            "error": last_err or "Failed to fetch release info",
        }

    clean_latest = latest_tag.lstrip("vV")
    has_update = parse_version(clean_latest) > parse_version(current_version)
    result = {
        "ok": True,
        "has_update": has_update,
        "latest_version": clean_latest,
        "tag": latest_tag,
        "current_version": str(current_version),
        "url": f"{config.GITHUB_RELEASES_URL}/tag/{urllib.parse.quote(latest_tag)}"
        if has_update
        else config.GITHUB_RELEASES_URL,
        "error": "",
    }
    with _CACHE_LOCK:
        _CACHED_INFO.clear()
        _CACHED_INFO.update(result)
    return result


def resolve_release_asset(tag: str, clean_ver: str = "", timeout: float = 8.0) -> tuple[str, str]:
    """
    Находит прямую ссылку на релизный .zip десктопного приложения и его SHA-256 (если есть).
    Возвращает (asset_url, expected_sha256).
    """
    tag = (tag or "").strip()
    if not tag:
        info = check_for_updates(timeout=timeout)
        tag = info.get("tag") or (f"v{info['latest_version']}" if info.get("latest_version") else "")
    if not clean_ver:
        clean_ver = tag.lstrip("vV")

    # 1) Пробуем GitHub REST API (возвращает точную ссылку и поле digest = 'sha256:...')
    if tag:
        api_url = f"https://api.github.com/repos/Van-Dokku/sc-downloader/releases/tags/{urllib.parse.quote(tag)}"
        try:
            req = urllib.request.Request(api_url, headers={"User-Agent": "SCDownloader"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            assets = [a for a in (data.get("assets") or []) if str(a.get("name") or "").lower().endswith(".zip")]
            # Предпочитаем архив десктоп-приложения (не расширение firefox)
            desktop_assets = [
                a for a in assets
                if "firefox" not in str(a.get("name") or "").lower()
                and "xpi" not in str(a.get("name") or "").lower()
            ]
            chosen = (desktop_assets or assets or [None])[0]
            if chosen and chosen.get("browser_download_url"):
                digest = str(chosen.get("digest") or "")
                sha = digest.split("sha256:", 1)[1].strip() if "sha256:" in digest.lower() else ""
                return str(chosen["browser_download_url"]), sha
        except Exception:
            pass

    # 2) Запасной путь без API-лимитов: публичный HTML фрагмент expanded_assets/<tag>
    if tag:
        exp_url = f"https://github.com/Van-Dokku/sc-downloader/releases/expanded_assets/{urllib.parse.quote(tag)}"
        try:
            req = urllib.request.Request(exp_url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                html = resp.read().decode("utf-8", "ignore")
            hrefs = re.findall(r'href="(/Van-Dokku/sc-downloader/releases/download/[^"]+\.zip)"', html, re.I)
            desktop_hrefs = [h for h in hrefs if "firefox" not in h.lower()]
            pick = (desktop_hrefs or hrefs or [""])[0]
            if pick:
                sha_m = re.search(r"sha256:([0-9a-fA-F]{64})", html)
                return "https://github.com" + pick, (sha_m.group(1) if sha_m else "")
        except Exception:
            pass

    # 3) Стандартные имена архивов из tools/make_release.py
    if tag and clean_ver:
        qtag = urllib.parse.quote(tag)
        for cand_name in (f"SCDownloader_v{clean_ver}.zip", "SCDownloader.zip"):
            cand_url = f"https://github.com/Van-Dokku/sc-downloader/releases/download/{qtag}/{cand_name}"
            try:
                req = urllib.request.Request(cand_url, headers=_HEADERS, method="HEAD")
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    if resp.status < 400:
                        return cand_url, ""
            except Exception:
                continue

    return "", ""


def _safe_extract_zip(zf: zipfile.ZipFile, dest_dir: Path) -> None:
    """Безопасная распаковка архива с проверкой на выход за пределы целевой папки (Zip-Slip)."""
    root = dest_dir.resolve()
    for member in zf.infolist():
        target = (root / member.filename).resolve()
        if root not in target.parents and target != root:
            raise RuntimeError(f"Unsafe archive entry: {member.filename}")
    zf.extractall(root)


def download_and_stage_update(
    update_info: dict | None = None,
    on_progress: Callable[[float, str], None] | None = None,
    timeout: float = 30.0,
) -> dict:
    """
    Скачивает .zip новой версии, проверяет SHA-256 и целостность архива,
    распаковывает во временную папку и находит корень с SCDownloader.exe.
    """
    info = update_info or get_cached_update_info() or check_for_updates()
    tag = str(info.get("tag") or "").strip()
    ver = str(info.get("latest_version") or "").strip()
    if not tag and ver:
        tag = f"v{ver}"

    if on_progress:
        on_progress(0.04, "Поиск пакета обновления на GitHub…")

    asset_url, expected_sha = resolve_release_asset(tag, ver)
    if not asset_url:
        raise RuntimeError("В релизе на GitHub не найден ZIP-архив для автоматической установки.")

    stage_base = Path(tempfile.gettempdir()) / "SCDownloader_Update"
    shutil.rmtree(stage_base, ignore_errors=True)
    stage_base.mkdir(parents=True, exist_ok=True)
    zip_path = stage_base / f"SCDownloader_v{ver or 'latest'}.zip"
    extract_dir = stage_base / "extracted"

    hasher = hashlib.sha256()
    req = urllib.request.Request(asset_url, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(zip_path, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            out.write(chunk)
            hasher.update(chunk)
            done += len(chunk)
            if on_progress:
                pct = (done / total) if total > 0 else 0.5
                mb_done = done / (1024 * 1024)
                mb_tot = total / (1024 * 1024) if total > 0 else 0.0
                label = (
                    f"Скачивание обновления: {mb_done:.1f} / {mb_tot:.1f} МБ…"
                    if total > 0
                    else f"Скачивание обновления: {mb_done:.1f} МБ…"
                )
                on_progress(0.08 + 0.76 * min(1.0, pct), label)

    actual_sha = hasher.hexdigest()
    if expected_sha and actual_sha.lower() != expected_sha.lower():
        raise RuntimeError("Контрольная сумма SHA-256 скачанного архива не совпала.")

    if on_progress:
        on_progress(0.88, "Проверка целостности и распаковка архива…")

    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f"Архив повреждён (ошибка CRC в файле {bad}).")
        extract_dir.mkdir(parents=True, exist_ok=True)
        _safe_extract_zip(zf, extract_dir)

    # Ищем распакованный SCDownloader.exe (в корне или в подпапке «SC Downloader/»)
    exe_candidates = list(extract_dir.rglob("SCDownloader.exe"))
    staged_app_dir = exe_candidates[0].parent if exe_candidates else extract_dir

    if on_progress:
        on_progress(1.0, "Обновление готово к установке!")

    return {
        "ok": True,
        "version": ver,
        "staged_dir": str(staged_app_dir),
        "zip_path": str(zip_path),
        "sha256": actual_sha,
    }


def apply_staged_update_and_restart(staged_dir: str | Path) -> dict:
    """
    Запускает отсоединенный .bat-скрипт замены файлов для собранного .exe,
    либо открывает папку с распакованным релизом при запуске из исходного кода.
    """
    src_dir = Path(staged_dir).resolve()
    if not src_dir.is_dir():
        raise RuntimeError("Папка подготовленного обновления не найдена.")

    # В режиме разработки не перезаписываем исходники репозитория
    if not getattr(sys, "frozen", False):
        if sys.platform == "win32":
            os.startfile(str(src_dir))
        return {"ok": True, "mode": "opened_folder", "staged_dir": str(src_dir)}

    target_dir = Path(sys.executable).resolve().parent
    exe_name = Path(sys.executable).name
    pid = os.getpid()
    bat_path = src_dir.parent / "apply_sc_update.bat"

    bat_script = "\r\n".join([
        "@echo off",
        "chcp 65001 >nul",
        "setlocal",
        f'set "PID={pid}"',
        f'set "SRC={src_dir}"',
        f'set "DST={target_dir}"',
        f'set "EXE={exe_name}"',
        "for /L %%i in (1,1,25) do (",
        '    tasklist /FI "PID eq %PID%" 2>nul | find /I "%PID%" >nul',
        "    if errorlevel 1 goto :do_copy",
        "    timeout /t 1 /nobreak >nul",
        ")",
        ":do_copy",
        'robocopy "%SRC%" "%DST%" /E /IS /IT /R:5 /W:1 /NFL /NDL /NJH /NJS >nul',
        'start "" "%DST%\\%EXE%"',
        'rmdir /S /Q "%SRC%\\.." 2>nul',
        "endlocal",
        "exit /b 0",
        "",
    ])
    bat_path.write_text(bat_script, encoding="utf-8")

    creation_flags = 0x08000000 | 0x00000008  # CREATE_NO_WINDOW | DETACHED_PROCESS
    subprocess.Popen(
        ["cmd.exe", "/c", str(bat_path)],
        cwd=str(src_dir.parent),
        creationflags=creation_flags,
        close_fds=True,
    )
    return {"ok": True, "mode": "restart", "staged_dir": str(src_dir)}
