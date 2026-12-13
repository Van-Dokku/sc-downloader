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

from . import config, logger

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
            # Предпочитаем архив десктоп-приложения (SCDownloader_v*.zip, не расширение Firefox/Chrome)
            exact_desktop = [
                a for a in assets
                if str(a.get("name") or "").lower().startswith("scdownloader")
            ]
            desktop_assets = exact_desktop or [
                a for a in assets
                if not any(
                    bad in str(a.get("name") or "").lower()
                    for bad in ("firefox", "chrome", "cws", "crx", "xpi", "amo", "extension")
                )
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
            exact_hrefs = [h for h in hrefs if h.rsplit("/", 1)[-1].lower().startswith("scdownloader")]
            desktop_hrefs = exact_hrefs or [
                h for h in hrefs
                if not any(bad in h.lower() for bad in ("firefox", "chrome", "cws", "crx", "xpi", "amo", "extension"))
            ]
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


def _ps_quote(val: str) -> str:
    """Безопасное экранирование строки в одинарных кавычках PowerShell."""
    return "'" + str(val).replace("'", "''") + "'"


def build_ps_update_script(
    *,
    wait_pid: int,
    src_dir: Path,
    target_dir: Path,
    exe_name: str,
    stage_root: Path,
    relaunch: bool = True,
) -> str:
    """
    Генерирует чистый .NET/PowerShell-скрипт обновления без вызова внешних консольных утилит
    (без cmd/tasklist/find/robocopy), чтобы Windows Terminal никогда не открывал фоновых вкладок.
    """
    log_path = Path(tempfile.gettempdir()) / "sc_downloader_last_update.log"
    relaunch_str = "$true" if relaunch else "$false"
    lines = [
        "param([switch]$Elevated)",
        "$ErrorActionPreference = 'Stop'",
        f"$WaitPid   = {int(wait_pid)}",
        f"$SrcDir    = {_ps_quote(str(src_dir))}",
        f"$DstDir    = {_ps_quote(str(target_dir))}",
        f"$ExeName   = {_ps_quote(exe_name)}",
        f"$StageRoot = {_ps_quote(str(stage_root))}",
        f"$LogFile   = {_ps_quote(str(log_path))}",
        f"$Relaunch  = {relaunch_str}",
        "",
        "function Write-UpdLog([string]$Msg) {",
        "    try {",
        "        $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')",
        "        [System.IO.File]::AppendAllText($LogFile, \"[$ts] $Msg`r`n\", [System.Text.Encoding]::UTF8)",
        "    } catch {}",
        "}",
        "",
        'Write-UpdLog "Updater started (WaitPid=$WaitPid, Src=$SrcDir, Dst=$DstDir, Elevated=$Elevated)"',
        "try {",
        "    $p = Get-Process -Id $WaitPid -ErrorAction SilentlyContinue",
        "    if ($p) {",
        "        $ok = $p.WaitForExit(20000)",
        "        if (-not $ok) {",
        '            Write-UpdLog "WaitForExit timed out; terminating PID $WaitPid"',
        "            Stop-Process -Id $WaitPid -Force -ErrorAction SilentlyContinue",
        "            Start-Sleep -Milliseconds 400",
        "        }",
        "    }",
        "} catch {}",
        "Start-Sleep -Milliseconds 350",
        "",
        "function Copy-TreeWithRetry([string]$Source, [string]$Dest) {",
        "    $files = Get-ChildItem -LiteralPath $Source -Recurse -Force",
        "    foreach ($item in $files) {",
        "        $rel = $item.FullName.Substring($Source.Length).TrimStart('\\', '/')",
        "        if (-not $rel) { continue }",
        "        $targetPath = Join-Path $Dest $rel",
        "        if ($item.PSIsContainer) {",
        "            if (-not (Test-Path -LiteralPath $targetPath)) {",
        "                [System.IO.Directory]::CreateDirectory($targetPath) | Out-Null",
        "            }",
        "        } else {",
        "            $parentDir = Split-Path -Parent $targetPath",
        "            if ($parentDir -and -not (Test-Path -LiteralPath $parentDir)) {",
        "                [System.IO.Directory]::CreateDirectory($parentDir) | Out-Null",
        "            }",
        "            $copied = $false",
        "            $lastErr = $null",
        "            for ($try = 1; $try -le 14; $try++) {",
        "                try {",
        "                    [System.IO.File]::Copy($item.FullName, $targetPath, $true)",
        "                    $copied = $true",
        "                    break",
        "                } catch [System.UnauthorizedAccessException] {",
        "                    $lastErr = $_",
        "                    if (-not $Elevated -and $try -ge 3) { throw $_ }",
        "                    Start-Sleep -Milliseconds 400",
        "                } catch {",
        "                    $lastErr = $_",
        "                    Start-Sleep -Milliseconds 400",
        "                }",
        "            }",
        "            if (-not $copied) { throw $lastErr }",
        "        }",
        "    }",
        "}",
        "",
        "try {",
        "    if (-not (Test-Path -LiteralPath $DstDir)) {",
        "        [System.IO.Directory]::CreateDirectory($DstDir) | Out-Null",
        "    }",
        "    Copy-TreeWithRetry -Source $SrcDir -Dest $DstDir",
        '    Write-UpdLog "Files copied successfully"',
        "} catch [System.UnauthorizedAccessException] {",
        "    if (-not $Elevated) {",
        '        Write-UpdLog "Access denied in target folder; requesting UAC elevation"',
        "        $argList = @('-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath, '-Elevated')",
        "        Start-Process -FilePath 'powershell.exe' -ArgumentList $argList -Verb RunAs -WindowStyle Hidden",
        "        exit 0",
        "    }",
        '    Write-UpdLog ("Copy failed even elevated: " + $_.Exception.Message)',
        "    exit 1",
        "} catch {",
        '    Write-UpdLog ("Copy failed: " + $_.Exception.Message)',
        "    exit 1",
        "}",
        "",
        "$exePath = Join-Path $DstDir $ExeName",
        "if ($Relaunch -and (Test-Path -LiteralPath $exePath)) {",
        '    Write-UpdLog "Launching updated executable: $exePath"',
        "    Start-Process -FilePath $exePath -WorkingDirectory $DstDir",
        "}",
        "Start-Sleep -Milliseconds 400",
        "try {",
        "    if (Test-Path -LiteralPath $StageRoot) {",
        "        Remove-Item -LiteralPath $StageRoot -Recurse -Force -ErrorAction SilentlyContinue",
        "    }",
        "    if ($PSCommandPath -and (Test-Path -LiteralPath $PSCommandPath)) {",
        "        Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue",
        "    }",
        "} catch {}",
        'Write-UpdLog "Update finished cleanly"',
        "exit 0",
        "",
    ]
    return "\r\n".join(lines)


def launch_hidden_ps_script(ps_path: Path) -> subprocess.Popen:
    """
    Запускает PowerShell-скрипт строго в скрытом режиме БЕЗ флага DETACHED_PROCESS.
    ВАЖНО: в Win32 API комбинация CREATE_NO_WINDOW | DETACHED_PROCESS игнорирует CREATE_NO_WINDOW,
    что в Windows 11 открывало окно Windows Terminal! Используем только CREATE_NO_WINDOW.
    """
    CREATE_NO_WINDOW = 0x08000000
    CREATE_NEW_PROCESS_GROUP = 0x00000200
    flags = (CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP) if sys.platform == "win32" else 0

    si = None
    if sys.platform == "win32":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE

    ps_exe = os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"),
        "System32",
        "WindowsPowerShell",
        "v1.0",
        "powershell.exe",
    )
    if not os.path.isfile(ps_exe):
        ps_exe = "powershell.exe"

    return subprocess.Popen(
        [
            ps_exe,
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ps_path),
        ],
        cwd=str(tempfile.gettempdir()),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        startupinfo=si,
        creationflags=flags,
        close_fds=True,
    )


def apply_staged_update_and_restart(staged_dir: str | Path) -> dict:
    """
    Запускает скрытый PowerShell-скрипт замены файлов для собранного .exe,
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
    stage_base = Path(tempfile.gettempdir()) / "SCDownloader_Update"
    # Скрипт кладём в корень %TEMP%, чтобы он мог спокойно удалить саму папку SCDownloader_Update
    ps_path = Path(tempfile.gettempdir()) / f"scdl_apply_update_{pid}.ps1"

    ps_script = build_ps_update_script(
        wait_pid=pid,
        src_dir=src_dir,
        target_dir=target_dir,
        exe_name=exe_name,
        stage_root=stage_base if stage_base.exists() else src_dir.parent,
        relaunch=True,
    )
    # utf-8-sig пишет UTF-8 с BOM — обязательно для корректного чтения кириллицы в Windows PowerShell 5.1
    ps_path.write_text(ps_script, encoding="utf-8-sig")
    logger.info(f"Launching hidden self-updater script for PID {pid} -> {target_dir}", tag="UPD")
    launch_hidden_ps_script(ps_path)
    return {"ok": True, "mode": "restart", "staged_dir": str(src_dir)}
