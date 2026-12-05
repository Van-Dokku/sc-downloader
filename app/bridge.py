"""
bridge.py — локальный HTTP-мост для связи с расширением Firefox.

Работает строго на 127.0.0.1:17891 (только на этом компьютере).
Принимает от браузерного расширения запросы на скачивание защищённых треков
(DRM / Geo-block / 30-сек превью Go+) и передаёт их в очередь десктопного приложения,
которое находит открытую версию на YouTube и собирает MP3 320 kbps с тегами ID3v2.3.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from . import config, downloader, updater


class BridgeServer:
    """Лёгкий фоновый HTTP-сервер на стандартной библиотеке Python."""

    def __init__(
        self,
        on_download: Callable[..., dict],
        get_folder_name: Callable[[], str],
        get_sync_state: Callable[[], dict] | None = None,
        on_set_sync: Callable[[bool], dict] | None = None,
    ):
        self._on_download = on_download
        self._get_folder_name = get_folder_name
        self._get_sync_state = get_sync_state
        self._on_set_sync = on_set_sync
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        """Запускает сервер в daemon-потоке. Возвращает False, если порт занят."""
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                # В windowed-режиме PyInstaller консоль отключена — подавляем вывод
                return

            def _send_json(self, code: int, payload: dict) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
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
                        "subscriber_hq": config.get_subscriber_hq(),
                        "latest_version": str(upd_info.get("latest_version") or ""),
                    })
                    return
                self._send_json(404, {"ok": False, "error": "Not found"})

            def do_POST(self):
                path = self.path.split("?")[0]
                if path not in ("/api/download", "/api/sync"):
                    self._send_json(404, {"ok": False, "error": "Not found"})
                    return

                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                if length <= 0 or length > 65536:
                    self._send_json(400, {"ok": False, "error": "Invalid request body"})
                    return

                try:
                    raw = self.rfile.read(length).decode("utf-8")
                    data = json.loads(raw)
                except Exception:
                    self._send_json(400, {"ok": False, "error": "Invalid JSON"})
                    return

                if path == "/api/sync":
                    enabled = bool((data or {}).get("enabled", False))
                    if bridge._on_set_sync:
                        info = bridge._on_set_sync(enabled)
                    else:
                        info = {"sync_mode": enabled, "sync_folder": "", "sync_folder_name": ""}
                    self._send_json(200, {"ok": True, **info})
                    return

                url = str((data or {}).get("url") or "").strip()
                if not url or not downloader.is_valid_url(url):
                    self._send_json(400, {"ok": False, "error": "Invalid track URL"})
                    return

                hq_raw = (data or {}).get("hq")
                hq = None if hq_raw is None else bool(hq_raw)
                sc_token = str((data or {}).get("sc_oauth_token") or "").strip() or None
                audio_format = str((data or {}).get("format") or "mp3").strip().lower()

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
                    self._send_json(500, {"ok": False, "error": str(e) or "Internal error"})
                    return

                if res and res.get("ok"):
                    self._send_json(200, res)
                else:
                    self._send_json(422, res or {"ok": False, "error": "Download failed"})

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
            name="firefox-bridge",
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
