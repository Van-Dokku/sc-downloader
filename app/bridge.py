"""
bridge.py — локальный HTTP-мост для связи с браузерными расширениями (Firefox / Chrome).

Работает строго на 127.0.0.1:17891 (только на этом компьютере).
Принимает от браузерных расширений запросы на синхронизацию единой папки и скачивание треков,
передавая их в очередь десктопного приложения. Разрешает запросы только от локальных
клиентов и расширений (chrome-extension://, moz-extension://), поддерживает Chrome PNA/LNA.
"""
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from . import config, downloader, updater

_JSON_MAX_BODY = 65536
_SAVE_FILE_MAX_BODY = 256 * 1024 * 1024


class BridgeServer:
    """Лёгкий фоновый HTTP-сервер на стандартной библиотеке Python."""

    def __init__(
        self,
        on_download: Callable[..., dict],
        get_folder_name: Callable[[], str],
        get_sync_state: Callable[[], dict] | None = None,
        on_set_sync: Callable[[bool], dict] | None = None,
        on_pick_folder: Callable[[], dict] | None = None,
        on_save_file: Callable[[bytes, str, str, str], dict] | None = None,
    ):
        self._on_download = on_download
        self._get_folder_name = get_folder_name
        self._get_sync_state = get_sync_state
        self._on_set_sync = on_set_sync
        self._on_pick_folder = on_pick_folder
        self._on_save_file = on_save_file
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        """Запускает сервер в daemon-потоке. Возвращает False, если порт занят."""
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                # В windowed-режиме PyInstaller консоль отключена — подавляем вывод
                return

            def _resolve_allowed_origin(self) -> str | None:
                origin = str(self.headers.get("Origin") or "").strip()
                if not origin:
                    return "*"
                low = origin.lower()
                if low.startswith(("chrome-extension://", "moz-extension://", "extension://")):
                    return origin
                return None

            def _send_cors_headers(self, allow_origin: str) -> None:
                self.send_header("Access-Control-Allow-Origin", allow_origin)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header(
                    "Access-Control-Allow-Headers",
                    "Content-Type, X-SCDL-Filename, X-SCDL-Target-Dir, X-SCDL-Subdir",
                )
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Vary", "Origin")

            def _send_json(self, code: int, payload: dict, allow_origin: str | None = None) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                if allow_origin:
                    self._send_cors_headers(allow_origin)
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                allow_origin = self._resolve_allowed_origin()
                if allow_origin is None:
                    self._send_json(403, {"ok": False, "error": "Origin not allowed"})
                    return
                self.send_response(204)
                self._send_cors_headers(allow_origin)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                allow_origin = self._resolve_allowed_origin()
                if allow_origin is None:
                    self._send_json(403, {"ok": False, "error": "Origin not allowed"})
                    return
                path = self.path.split("?")[0]
                if path == "/api/ping":
                    sync_info = bridge._get_sync_state() if bridge._get_sync_state else {}
                    upd_info = updater.get_cached_update_info()
                    self._send_json(200, {
                        "ok": True,
                        "app": config.APP_NAME,
                        "version": config.APP_VERSION,
                        "folder": bridge._get_folder_name(),
                        "sync_mode": bool(sync_info.get("sync_mode", False)),
                        "sync_folder": str(sync_info.get("sync_folder") or ""),
                        "sync_folder_name": str(sync_info.get("sync_folder_name") or ""),
                        "custom_folder": config.get_custom_bridge_folder(),
                        "subscriber_hq": config.get_subscriber_hq(),
                        "latest_version": str(upd_info.get("latest_version") or ""),
                    }, allow_origin)
                    return
                self._send_json(404, {"ok": False, "error": "Not found"}, allow_origin)

            def do_POST(self):
                allow_origin = self._resolve_allowed_origin()
                if allow_origin is None:
                    self._send_json(403, {"ok": False, "error": "Origin not allowed"})
                    return
                path = self.path.split("?")[0]
                if path not in ("/api/download", "/api/sync", "/api/pick-folder", "/api/save-file"):
                    self._send_json(404, {"ok": False, "error": "Not found"}, allow_origin)
                    return

                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = -1

                if path == "/api/save-file":
                    if length > _SAVE_FILE_MAX_BODY:
                        self._send_json(413, {"ok": False, "error": "Payload too large"}, allow_origin)
                        return
                    if length <= 0:
                        self._send_json(400, {"ok": False, "error": "Invalid file payload size"}, allow_origin)
                        return
                    try:
                        body = self.rfile.read(length)
                    except Exception:
                        self._send_json(400, {"ok": False, "error": "Failed to read body"}, allow_origin)
                        return
                    if len(body) > _SAVE_FILE_MAX_BODY:
                        self._send_json(413, {"ok": False, "error": "Payload too large"}, allow_origin)
                        return
                    if len(body) != length:
                        self._send_json(400, {"ok": False, "error": "Incomplete file body"}, allow_origin)
                        return

                    filename = urllib.parse.unquote(
                        str(self.headers.get("X-SCDL-Filename") or ""),
                        encoding="utf-8",
                        errors="replace",
                    ).strip()
                    target_dir = urllib.parse.unquote(
                        str(self.headers.get("X-SCDL-Target-Dir") or ""),
                        encoding="utf-8",
                        errors="replace",
                    ).strip()
                    subdir = urllib.parse.unquote(
                        str(self.headers.get("X-SCDL-Subdir") or ""),
                        encoding="utf-8",
                        errors="replace",
                    ).strip()

                    if not bridge._on_save_file:
                        self._send_json(501, {"ok": False, "error": "Save handler unavailable"}, allow_origin)
                        return
                    try:
                        res = bridge._on_save_file(body, filename, target_dir, subdir)
                    except Exception as e:
                        self._send_json(500, {"ok": False, "error": str(e) or "Internal error"}, allow_origin)
                        return
                    if res and res.get("ok"):
                        self._send_json(200, res, allow_origin)
                    else:
                        code = int((res or {}).get("status") or 400)
                        payload = {k: v for k, v in (res or {"ok": False, "error": "Save failed"}).items() if k != "status"}
                        self._send_json(code, payload, allow_origin)
                    return

                # Строгий лимит 64 КБ для всех JSON-эндпоинтов
                if path == "/api/pick-folder":
                    if length > _JSON_MAX_BODY:
                        self._send_json(413, {"ok": False, "error": "Payload too large"}, allow_origin)
                        return
                    if length < 0:
                        self._send_json(400, {"ok": False, "error": "Invalid request body"}, allow_origin)
                        return
                    if length > 0:
                        try:
                            raw_pick = self.rfile.read(length).decode("utf-8")
                            if raw_pick.strip():
                                json.loads(raw_pick)
                        except Exception:
                            self._send_json(400, {"ok": False, "error": "Invalid JSON"}, allow_origin)
                            return
                    if not bridge._on_pick_folder:
                        self._send_json(501, {"ok": False, "error": "Folder picker unavailable"}, allow_origin)
                        return
                    try:
                        res = bridge._on_pick_folder()
                    except Exception as e:
                        self._send_json(500, {"ok": False, "error": str(e) or "Internal error"}, allow_origin)
                        return
                    if res and res.get("ok"):
                        self._send_json(200, res, allow_origin)
                    else:
                        self._send_json(422, res or {"ok": False, "error": "Pick folder failed"}, allow_origin)
                    return

                if length > _JSON_MAX_BODY:
                    self._send_json(413, {"ok": False, "error": "Payload too large"}, allow_origin)
                    return
                if length <= 0:
                    self._send_json(400, {"ok": False, "error": "Invalid request body"}, allow_origin)
                    return

                try:
                    raw = self.rfile.read(length).decode("utf-8")
                    data = json.loads(raw)
                except Exception:
                    self._send_json(400, {"ok": False, "error": "Invalid JSON"}, allow_origin)
                    return

                if path == "/api/sync":
                    enabled = bool((data or {}).get("enabled", False))
                    if bridge._on_set_sync:
                        info = bridge._on_set_sync(enabled)
                    else:
                        info = {"sync_mode": enabled, "sync_folder": "", "sync_folder_name": ""}
                    self._send_json(200, {"ok": True, **info}, allow_origin)
                    return

                url = str((data or {}).get("url") or "").strip()
                if not url or not downloader.is_valid_url(url):
                    self._send_json(400, {"ok": False, "error": "Invalid track URL"}, allow_origin)
                    return

                hq_raw = (data or {}).get("hq")
                hq = None if hq_raw is None else bool(hq_raw)
                sc_token = str((data or {}).get("sc_oauth_token") or "").strip() or None
                audio_format = str((data or {}).get("format") or "mp3").strip().lower()
                target_dir = str((data or {}).get("target_dir") or "").strip() or None
                playlist_subdir = str((data or {}).get("playlist_subdir") or "").strip() or None

                try:
                    res = bridge._on_download(
                        url,
                        audio_format=audio_format,
                        subscriber_hq=hq,
                        sc_oauth_token=sc_token,
                        target_dir=target_dir,
                        playlist_subdir=playlist_subdir,
                    )
                except TypeError:
                    try:
                        res = bridge._on_download(
                            url,
                            audio_format=audio_format,
                            subscriber_hq=hq,
                            sc_oauth_token=sc_token,
                        )
                    except TypeError:
                        res = bridge._on_download(url)
                except Exception as e:
                    self._send_json(500, {"ok": False, "error": str(e) or "Internal error"}, allow_origin)
                    return

                if res and res.get("ok"):
                    self._send_json(200, res, allow_origin)
                else:
                    self._send_json(422, res or {"ok": False, "error": "Download failed"}, allow_origin)

        try:
            self._server = ThreadingHTTPServer(
                (config.BRIDGE_HOST, config.BRIDGE_PORT),
                Handler,
            )
            self._server.daemon_threads = True
        except OSError:
            self._server = None
            return False

        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="browser-bridge",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        """Аккуратно останавливает локальный сервер при закрытии приложения."""
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
