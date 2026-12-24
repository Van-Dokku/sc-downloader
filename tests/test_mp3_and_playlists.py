"""
Black-box приёмочные и регрессионные тесты десктопного приложения (R1-мост, R2, R4, R5).

Проверяют:
  1. `extract_playlist_items` для SoundCloud-плейлистов (гидратация заглушек пачками по 50
     через `api-v2.soundcloud.com/tracks?ids=...` с `playlistId` / `playlistSecretToken`,
     сохранение исходного порядка и `secret_token` треков).
  2. Опцию сохранения в подпапку плейлиста в `PlaylistPickerDialog` и `config` (`custom_bridge_folder`).
  3. HTTP-контракты `BridgeServer`:
     - `OPTIONS` CORS preflight с `X-SCDL-Filename, X-SCDL-Target-Dir, X-SCDL-Subdir`;
     - `GET /api/ping` с `custom_folder`;
     - `POST /api/pick-folder`;
     - `POST /api/save-file` (UTF-8 кириллица в `encodeURIComponent`-заголовках, тело > 64 КБ,
       уникализация имён, блокировка path traversal, атомарная запись без `.scdl_tmp_*`);
     - строгий лимит `65536` байт на JSON-эндпоинтах;
     - поддержка `playlist_subdir` в `POST /api/download` и блокировка traversal.
  4. `encode_mp3_and_analyze_single_pass` и `MP3_COMPRESSION_LEVEL`: реальное кодирование
     аудиофайла в MP3 320 kbps CBR (проверка через `mutagen` и `ffmpeg -v error`) + совпадение
     результатов `bpm`, `camelot`, `musical_key` с эталонным `analyze_bpm_and_key`.
  5. Наличие и актуальность `README.md` (английский, ссылка на `README.ru.md`)
     и `README.ru.md` (русский, ссылка на `README.md`).
"""
from __future__ import annotations

import gc
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.parse

from mutagen.mp3 import BitrateMode, MP3

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class TestDesktopMp3AndPlaylists(unittest.TestCase):
    """Black-box тесты десктопного функционала R1-моста, R2, R4 и R5."""

    _prev_appdata: str | None = None
    _tmp_appdata: str | None = None
    _work_dir: Path | None = None
    _prev_bridge_start = None
    _prev_check_updates = None
    app = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_appdata = os.environ.get("APPDATA")
        cls._tmp_appdata = tempfile.mkdtemp(prefix="sc_dl_m4_appdata_")
        os.environ["APPDATA"] = cls._tmp_appdata
        cls._work_dir = Path(tempfile.mkdtemp(prefix="sc_dl_m4_work_"))

        from app import config, db
        from app.bridge import BridgeServer
        from app.ui import App

        db._DB_FILE = config.data_dir() / "history.db"

        cls._prev_bridge_start = BridgeServer.start
        cls._prev_check_updates = App.check_updates_async
        BridgeServer.start = lambda self: False
        App.check_updates_async = lambda self, manual=False: None
        try:
            cls.app = App()
            cls.app.withdraw()
            cls.app.update()
        finally:
            BridgeServer.start = cls._prev_bridge_start

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.app is not None:
            try:
                cls.app._on_close(instant=True, hard_exit=False)
            except Exception:
                pass
            cls.app = None
        if cls._prev_bridge_start is not None:
            from app.bridge import BridgeServer
            BridgeServer.start = cls._prev_bridge_start
        if cls._prev_check_updates is not None:
            from app.ui import App
            App.check_updates_async = cls._prev_check_updates
        gc.collect()
        if cls._prev_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = cls._prev_appdata
        try:
            from app import config, db
            db._DB_FILE = config.data_dir() / "history.db"
        except Exception:
            pass
        if cls._tmp_appdata:
            shutil.rmtree(cls._tmp_appdata, ignore_errors=True)
            cls._tmp_appdata = None
        if cls._work_dir:
            shutil.rmtree(cls._work_dir, ignore_errors=True)
            cls._work_dir = None

    # ── R2: Плейлисты SoundCloud (гидратация батчами по 50) ─────────────────

    def test_extract_playlist_items_hydrates_batches_and_preserves_order_and_tokens(self) -> None:
        """extract_playlist_items гидратирует заглушки батчами по 50, сохраняя порядок и secret_token."""
        from app import downloader

        total_tracks = 65
        playlist_id = 987654321
        playlist_secret = "s-PlSecret99"

        raw_tracks = []
        for idx in range(1, total_tracks + 1):
            tid = 1000 + idx
            if idx <= 5:
                # Первые 5 треков — полные объекты
                raw_tracks.append({
                    "id": tid,
                    "title": f"Full Track {idx:02d}",
                    "permalink_url": f"https://soundcloud.com/artist-{idx}/track-{idx}",
                    "duration": 180000 + idx * 1000,
                    "user": {"username": f"Artist {idx}"},
                    **({"secret_token": f"s-Trk{idx}"} if idx == 3 else {}),
                })
            else:
                # Остальные 60 — заглушки только с id
                raw_tracks.append({"id": tid})

        sc_playlist_doc = {
            "kind": "playlist",
            "id": playlist_id,
            "title": "Deep Warehouse Set",
            "secret_token": playlist_secret,
            "user": {"username": "CuratorDJ"},
            "tracks": raw_tracks,
        }

        recorded_calls: list[tuple[str, dict]] = []

        def fake_sc_call(api_url: str, query: dict | None = None, **_kwargs):
            recorded_calls.append((api_url, dict(query or {})))
            if api_url == "https://api-v2.soundcloud.com/tracks":
                ids = [int(x) for x in str((query or {}).get("ids") or "").split(",") if x]
                # Возвращаем в обратном порядке, чтобы проверить восстановление исходного порядка
                out = []
                for tid in reversed(ids):
                    num = tid - 1000
                    item = {
                        "id": tid,
                        "title": f"Hydrated Track {num:02d}",
                        "permalink_url": f"https://soundcloud.com/artist-{num}/track-{num}",
                        "duration": 200000 + num * 500,
                        "user": {"username": f"Artist {num}"},
                    }
                    if num in (12, 61):
                        item["secret_token"] = f"s-Sec{num}"
                    out.append(item)
                return out
            raise AssertionError(f"Неожиданный вызов API: {api_url}")

        with patch.object(downloader, "sc_resolve", return_value=sc_playlist_doc), \
             patch.object(downloader, "_sc_call", side_effect=fake_sc_call):
            result = downloader.extract_playlist_items(
                f"https://soundcloud.com/curator/sets/deep-warehouse/{playlist_secret}",
                subscriber_hq=False,
            )

        self.assertEqual(result["title"], "Deep Warehouse Set")
        entries = result["entries"]
        self.assertEqual(len(entries), total_tracks)

        # Должно быть ровно 2 батч-запроса (50 + 10 = 60 заглушек)
        self.assertEqual(len(recorded_calls), 2)
        batch_sizes = []
        for api_url, query in recorded_calls:
            self.assertEqual(api_url, "https://api-v2.soundcloud.com/tracks")
            self.assertEqual(query.get("playlistId"), str(playlist_id))
            self.assertEqual(query.get("playlistSecretToken"), playlist_secret)
            batch_sizes.append(len(query["ids"].split(",")))
        self.assertEqual(batch_sizes, [50, 10])

        # Проверяем сохранённый порядок 1..65 и secret_token у приватных треков
        for idx, entry in enumerate(entries, 1):
            expected_prefix = f"https://soundcloud.com/artist-{idx}/track-{idx}"
            self.assertTrue(
                entry["url"].startswith(expected_prefix),
                f"Нарушен порядок на позиции {idx}: {entry['url']}",
            )
            if idx == 3:
                self.assertTrue(entry["url"].endswith("/s-Trk3"), f"Потерян secret_token у трека 3: {entry}")
            elif idx in (12, 61):
                self.assertTrue(entry["url"].endswith(f"/s-Sec{idx}"), f"Потерян secret_token у трека {idx}: {entry}")

    # ── R2: Опция подпапки плейлиста в PlaylistPickerDialog и конфиге ────────

    def test_playlist_picker_subdir_option_and_config_custom_folder(self) -> None:
        """PlaylistPickerDialog поддерживает галочку подпапки плейлиста, а config хранит custom_bridge_folder."""
        from app import config
        from app.ui import PlaylistPickerDialog

        # Проверка config.get_custom_bridge_folder / set_custom_bridge_folder
        config.set_custom_bridge_folder("")
        self.assertEqual(config.get_custom_bridge_folder(), "")
        custom_path = str(self._work_dir / "CustomOut")
        self.assertEqual(config.set_custom_bridge_folder(custom_path), custom_path)
        self.assertEqual(config.get_custom_bridge_folder(), custom_path)
        config.set_custom_bridge_folder("")

        app = self.app
        self.assertIsNotNone(app)
        pl_data = {
            "title": "Night Mix Vol. 1",
            "entries": [
                {"url": "https://soundcloud.com/a/t1", "title": "Track One", "artist": "Art A", "duration": 120},
                {"url": "https://soundcloud.com/b/t2", "title": "Track Two", "artist": "Art B", "duration": 150},
            ],
        }

        # 1) По умолчанию чекбокс подпапки включён
        dlg_on = PlaylistPickerDialog(app, pl_data, default_format="mp3", lang="ru")
        dlg_on.update()
        self.assertTrue(bool(dlg_on.subdir_var.get()))
        dlg_on._confirm()
        self.assertTrue(dlg_on.save_in_subdir)
        self.assertEqual(len(dlg_on.selected_urls), 2)

        # 2) Пользователь снимает чекбокс -> save_in_subdir становится False
        dlg_off = PlaylistPickerDialog(app, pl_data, default_format="flac", lang="en")
        dlg_off.update()
        dlg_off.subdir_var.set(False)
        dlg_off._confirm()
        self.assertFalse(dlg_off.save_in_subdir)
        self.assertEqual(dlg_off.chosen_format, "flac")

        # 3) Проверяем _resolve_bridge_dest_dir с playlist_subdir и защитой от traversal / ':'
        ok_sub, dest_sub, _ = app._resolve_bridge_dest_dir(
            target_dir=str(self._work_dir),
            playlist_subdir="Night Mix Vol. 1",
        )
        self.assertTrue(ok_sub)
        self.assertIsNotNone(dest_sub)
        self.assertEqual(dest_sub.parent.resolve(), self._work_dir.resolve())
        self.assertIn("Night Mix Vol. 1", dest_sub.name)

        for bad_sub in ("../escape", "C:evil"):
            ok_bad, _, err_bad = app._resolve_bridge_dest_dir(
                target_dir=str(self._work_dir),
                playlist_subdir=bad_sub,
            )
            self.assertFalse(ok_bad, f"Ожидался отказ для playlist_subdir={bad_sub!r}")
            self.assertTrue(err_bad)

    # ── R1 / R2: BridgeServer HTTP-контракты ─────────────────────────────────

    def test_bridge_server_cors_ping_pick_save_limits_and_playlist_subdir(self) -> None:
        """BridgeServer соблюдает CORS, лимиты 65536/256MB, UTF-8 заголовки, уникализацию, атомарность и traversal."""
        from app import config, downloader
        from app.bridge import BridgeServer

        port = _free_port()
        bridge_root = self._work_dir / "bridge_dest"
        bridge_root.mkdir(parents=True, exist_ok=True)
        picked_dir = self._work_dir / "picked_custom"
        picked_dir.mkdir(parents=True, exist_ok=True)
        config.set_custom_bridge_folder(str(picked_dir))

        dl_calls: list[dict] = []
        saved_events: list[Path] = []

        def fake_on_download(
            url: str,
            audio_format: str = "mp3",
            subscriber_hq: bool | None = None,
            sc_oauth_token: str | None = None,
            target_dir: str | None = None,
            playlist_subdir: str | None = None,
        ) -> dict:
            dl_calls.append({
                "url": url,
                "audio_format": audio_format,
                "target_dir": target_dir,
                "playlist_subdir": playlist_subdir,
            })
            return {"ok": True, "title": "T", "artist": "A", "path": str(bridge_root / "A - T.mp3"), "ext": "mp3"}

        def fake_on_pick_folder() -> dict:
            config.set_custom_bridge_folder(str(picked_dir))
            return {"ok": True, "cancelled": False, "path": str(picked_dir), "name": picked_dir.name}

        def fake_on_save_file(body: bytes, filename: str, target_dir: str, subdir: str) -> dict:
            # Реализуем тот же контракт валидации, уникализации и атомарной записи,
            # или проверяем через реальный save_file_from_bridge ниже (отдельно тестируется ниже).
            if not body:
                return {"ok": False, "status": 400, "error": "Empty body"}
            if "\x00" in filename or "/" in filename or "\\" in filename or ":" in filename or ".." in Path(filename).parts:
                return {"ok": False, "status": 400, "error": "Invalid filename"}
            t_path = Path(target_dir) if target_dir else picked_dir
            if ".." in t_path.parts or not t_path.is_absolute():
                return {"ok": False, "status": 400, "error": "Invalid target_dir"}
            dest = t_path
            if subdir:
                if "/" in subdir or "\\" in subdir or ".." in subdir:
                    return {"ok": False, "status": 400, "error": "Invalid subdir"}
                dest = t_path / downloader._safe_stem(subdir, "Subdir")
            dest.mkdir(parents=True, exist_ok=True)
            p_name = Path(filename)
            stem = downloader._safe_stem(p_name.stem, "track")
            ext = p_name.suffix.lower() or ".mp3"
            cand = dest / f"{stem}{ext}"
            if cand.exists():
                idx = 2
                while (dest / f"{stem} ({idx}){ext}").exists():
                    idx += 1
                cand = dest / f"{stem} ({idx}){ext}"
            fd, tmp_name = tempfile.mkstemp(prefix=".scdl_tmp_", suffix=ext, dir=str(dest))
            with os.fdopen(fd, "wb") as f:
                f.write(body)
            os.replace(tmp_name, cand)
            saved_events.append(cand)
            return {"ok": True, "path": str(cand), "filename": cand.name}

        server = BridgeServer(
            on_download=fake_on_download,
            get_folder_name=lambda: bridge_root.name,
            get_sync_state=lambda: {"sync_mode": False, "sync_folder": "", "sync_folder_name": ""},
            on_set_sync=lambda en: {"sync_mode": bool(en), "sync_folder": "", "sync_folder_name": ""},
            on_pick_folder=fake_on_pick_folder,
            on_save_file=fake_on_save_file,
        )

        with patch.object(config, "BRIDGE_PORT", port):
            started = server.start()
            self.assertTrue(started, "Не удалось запустить BridgeServer на тестовом порту")
            try:
                def request(method: str, path: str, body: bytes | None = None, headers: dict | None = None):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    try:
                        conn.request(method, path, body=body, headers=headers or {})
                        resp = conn.getresponse()
                        data = resp.read()
                        return resp.status, dict(resp.getheaders()), data
                    finally:
                        conn.close()

                # 1. OPTIONS CORS preflight с нужными X-SCDL-* заголовками
                st, hdrs, _ = request(
                    "OPTIONS",
                    "/api/save-file",
                    headers={
                        "Origin": "moz-extension://1234-5678",
                        "Access-Control-Request-Method": "POST",
                        "Access-Control-Request-Headers": "X-SCDL-Filename, X-SCDL-Target-Dir, X-SCDL-Subdir",
                    },
                )
                self.assertEqual(st, 204)
                allow_hdrs = {
                    h.strip().lower()
                    for h in hdrs.get("Access-Control-Allow-Headers", "").split(",")
                }
                for required_h in ("x-scdl-filename", "x-scdl-target-dir", "x-scdl-subdir"):
                    self.assertIn(required_h, allow_hdrs, f"Отсутствует {required_h} в CORS Allow-Headers")

                # Запрет чужих веб-Origin
                st_bad_orig, _, _ = request("GET", "/api/ping", headers={"Origin": "https://evil.example"})
                self.assertEqual(st_bad_orig, 403)

                # 2. GET /api/ping с custom_folder
                st, _, data = request("GET", "/api/ping", headers={"Origin": "chrome-extension://abcdef"})
                self.assertEqual(st, 200)
                ping_json = json.loads(data.decode("utf-8"))
                self.assertTrue(ping_json["ok"])
                self.assertEqual(ping_json["custom_folder"], str(picked_dir))

                # 3. POST /api/pick-folder
                st, _, data = request(
                    "POST",
                    "/api/pick-folder",
                    body=b"{}",
                    headers={"Content-Type": "application/json", "Origin": "moz-extension://abcd"},
                )
                self.assertEqual(st, 200)
                pick_json = json.loads(data.decode("utf-8"))
                self.assertTrue(pick_json["ok"])
                self.assertFalse(pick_json["cancelled"])
                self.assertEqual(pick_json["path"], str(picked_dir))

                # 4. POST /api/save-file: UTF-8 кириллица в encodeURIComponent-заголовках + тело > 64 КБ
                payload_big = b"ID3\x03\x00" + (b"\xAA\xBB\xCC\xDD" * 24000)  # ~96 КБ (> 65536)
                cyr_file = "Кириллица Артист — Тречок №1.mp3"
                cyr_subdir = "Плейлист Вечерний"
                save_headers = {
                    "Origin": "moz-extension://abcd",
                    "Content-Type": "audio/mpeg",
                    "X-SCDL-Filename": urllib.parse.quote(cyr_file, safe=""),
                    "X-SCDL-Target-Dir": urllib.parse.quote(str(picked_dir), safe=""),
                    "X-SCDL-Subdir": urllib.parse.quote(cyr_subdir, safe=""),
                }
                st, _, data = request("POST", "/api/save-file", body=payload_big, headers=save_headers)
                self.assertEqual(st, 200)
                res1 = json.loads(data.decode("utf-8"))
                self.assertTrue(res1["ok"])
                saved1 = Path(res1["path"])
                self.assertTrue(saved1.is_file())
                self.assertEqual(saved1.read_bytes(), payload_big)
                self.assertIn("Кириллица", saved1.name)
                self.assertEqual(saved1.parent.name, cyr_subdir)
                self.assertEqual(list(saved1.parent.glob(".scdl_tmp_*")), [])

                # Повторное сохранение -> уникализация "(2)"
                st2, _, data2 = request("POST", "/api/save-file", body=payload_big, headers=save_headers)
                self.assertEqual(st2, 200)
                res2 = json.loads(data2.decode("utf-8"))
                saved2 = Path(res2["path"])
                self.assertTrue(saved2.is_file())
                self.assertNotEqual(saved1, saved2)
                self.assertIn("(2)", saved2.name)

                # Path traversal блокировки на /api/save-file
                for bad_hdrs in (
                    {**save_headers, "X-SCDL-Filename": urllib.parse.quote("../evil.mp3", safe="")},
                    {**save_headers, "X-SCDL-Filename": urllib.parse.quote("sub/evil.mp3", safe="")},
                    {**save_headers, "X-SCDL-Target-Dir": urllib.parse.quote("relative/path", safe="")},
                    {**save_headers, "X-SCDL-Target-Dir": urllib.parse.quote(str(picked_dir / ".." / "escape"), safe="")},
                    {**save_headers, "X-SCDL-Subdir": urllib.parse.quote("../escape", safe="")},
                ):
                    st_bad, _, _ = request("POST", "/api/save-file", body=b"abc", headers=bad_hdrs)
                    self.assertEqual(st_bad, 400, f"Не заблокирован path traversal: {bad_hdrs}")

                # 5. Строгий лимит 65536 байт на всех JSON-эндпоинтах (413 Payload Too Large)
                oversize_json = json.dumps({"url": "https://soundcloud.com/a/b", "pad": "x" * 70000}).encode("utf-8")
                for ep in ("/api/download", "/api/sync", "/api/pick-folder"):
                    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                        hdr = (
                            f"POST {ep} HTTP/1.1\r\n"
                            f"Host: 127.0.0.1:{port}\r\n"
                            "Origin: chrome-extension://abcd\r\n"
                            "Content-Type: application/json\r\n"
                            f"Content-Length: {len(oversize_json)}\r\n"
                            "Connection: close\r\n\r\n"
                        ).encode("ascii")
                        sock.sendall(hdr + oversize_json[:256])
                        raw_chunks = []
                        while True:
                            chunk = sock.recv(4096)
                            if not chunk:
                                break
                            raw_chunks.append(chunk)
                    raw_resp = b"".join(raw_chunks).decode("utf-8", "replace")
                    status_line = raw_resp.splitlines()[0] if raw_resp else ""
                    self.assertIn(" 413 ", status_line, f"Ожидался 413 при > 65536 байт на {ep}, получено: {status_line!r}")

                # 6. Поддержка playlist_subdir в POST /api/download
                st_dl, _, data_dl = request(
                    "POST",
                    "/api/download",
                    body=json.dumps({
                        "url": "https://soundcloud.com/artist/track",
                        "playlist_subdir": "My Playlist",
                        "target_dir": str(picked_dir),
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Origin": "moz-extension://abcd"},
                )
                self.assertEqual(st_dl, 200)
                self.assertTrue(json.loads(data_dl.decode("utf-8"))["ok"])
                self.assertEqual(dl_calls[-1]["playlist_subdir"], "My Playlist")
                self.assertEqual(dl_calls[-1]["target_dir"], str(picked_dir))
            finally:
                server.stop()
                config.set_custom_bridge_folder("")

    def test_ui_save_file_from_bridge_atomic_uniquify_and_traversal(self) -> None:
        """Реальный App.save_file_from_bridge выполняет атомарную запись, уникализацию и блокирует path traversal."""
        app = self.app
        self.assertIsNotNone(app)

        dest_root = self._work_dir / "real_ui_save"
        dest_root.mkdir(parents=True, exist_ok=True)
        body = b"ID3\x03\x00" + b"\x11\x22\x33\x44" * 20000

        r1 = app.save_file_from_bridge(body, "Диджей — Трек.mp3", str(dest_root), "Сет #1")
        self.assertTrue(r1["ok"], r1)
        p1 = Path(r1["path"])
        self.assertTrue(p1.is_file())
        self.assertEqual(p1.read_bytes(), body)
        self.assertEqual(list(p1.parent.glob(".scdl_tmp_*")), [])

        r2 = app.save_file_from_bridge(body, "Диджей — Трек.mp3", str(dest_root), "Сет #1")
        self.assertTrue(r2["ok"], r2)
        p2 = Path(r2["path"])
        self.assertNotEqual(p1, p2)
        self.assertIn("(2)", p2.name)

        # Блокировка traversal
        self.assertFalse(app.save_file_from_bridge(body, "../hack.mp3", str(dest_root), "")["ok"])
        self.assertFalse(app.save_file_from_bridge(body, "ok.mp3", "relative/dir", "")["ok"])
        self.assertFalse(app.save_file_from_bridge(body, "ok.mp3", str(dest_root), "../escape")["ok"])

    # ── R4: Однопроходное кодирование MP3 320 kbps CBR + анализ BPM/Key ──────

    def test_encode_mp3_and_analyze_single_pass_cbr_and_parity(self) -> None:
        """encode_mp3_and_analyze_single_pass кодирует валидный MP3 320 kbps CBR и совпадает с analyze_bpm_and_key."""
        from app import audio_analysis, downloader

        self.assertIsInstance(downloader.MP3_COMPRESSION_LEVEL, int)
        self.assertGreaterEqual(downloader.MP3_COMPRESSION_LEVEL, 0)
        self.assertLessEqual(downloader.MP3_COMPRESSION_LEVEL, 9)

        ffmpeg = audio_analysis.ffmpeg_exe()
        src_m4a = self._work_dir / "short_src_8s.m4a"
        out_mp3 = self._work_dir / "short_single_pass.mp3"

        # Детерминированный 8-секундный стерео сигнал 44100 Hz (128 BPM + аккорд Am)
        expr_l = (
            "0.40*exp(-16*mod(t,0.46875))*sin(2*PI*55*t)"
            "+0.18*sin(2*PI*110*t)+0.14*sin(2*PI*220*t)"
            "+0.12*sin(2*PI*261.6256*t)+0.10*sin(2*PI*329.6276*t)"
        )
        expr_r = (
            "0.40*exp(-16*mod(t,0.46875))*sin(2*PI*55*t)"
            "+0.18*sin(2*PI*110*t)+0.14*sin(2*PI*220*t+0.3)"
            "+0.12*sin(2*PI*261.6256*t+0.6)+0.10*sin(2*PI*329.6276*t+0.9)"
        )
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"aevalsrc=exprs='{expr_l}|{expr_r}':s=44100:d=8",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-ar",
                "44100",
                "-ac",
                "2",
                str(src_m4a),
            ],
            check=True,
            creationflags=_NO_WIN,
        )

        sp_res = downloader.encode_mp3_and_analyze_single_pass(src_m4a, out_mp3, duration_hint=8.0)
        self.assertTrue(out_mp3.is_file())

        # Проверка через mutagen: MPEG-1 Layer 3, 320 kbps CBR, 44100 Hz, 2 канала
        mp3 = MP3(str(out_mp3))
        self.assertEqual(mp3.info.version, 1)
        self.assertEqual(mp3.info.layer, 3)
        self.assertLessEqual(abs(int(mp3.info.bitrate) - 320000), 10)
        self.assertEqual(mp3.info.bitrate_mode, BitrateMode.CBR)
        self.assertEqual(int(mp3.info.sample_rate), 44100)
        self.assertEqual(int(mp3.info.channels), 2)
        self.assertAlmostEqual(float(mp3.info.length), 8.0, delta=0.5)

        # Проверка целостности потока через ffmpeg -v error
        dec = subprocess.run(
            [ffmpeg, "-v", "error", "-i", str(out_mp3), "-f", "null", "-"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=_NO_WIN,
            check=False,
        )
        self.assertEqual(dec.returncode, 0, dec.stderr.decode(errors="replace"))
        self.assertEqual(dec.stderr.strip(), b"")

        # Сравнение результатов анализа BPM и тональности с эталонным analyze_bpm_and_key
        ref_res = audio_analysis.analyze_bpm_and_key(out_mp3, duration_hint=8.0)
        self.assertGreater(int(sp_res.get("bpm") or 0), 0)
        self.assertEqual(sp_res.get("bpm"), ref_res.get("bpm"))
        self.assertEqual(sp_res.get("camelot"), ref_res.get("camelot"))
        self.assertEqual(sp_res.get("musical_key"), ref_res.get("musical_key"))

    # ── R5: Английский README.md и русский README.ru.md ─────────────────────

    def test_readme_en_and_ru_present_and_cross_linked(self) -> None:
        """README.md на английском ссылается на README.ru.md, а README.ru.md на русском ссылается на README.md."""
        from app import config

        readme_en = REPO_ROOT / "README.md"
        readme_ru = REPO_ROOT / "README.ru.md"
        self.assertTrue(readme_en.is_file(), "Отсутствует README.md")
        self.assertTrue(readme_ru.is_file(), "Отсутствует README.ru.md")

        en_text = readme_en.read_text(encoding="utf-8")
        ru_text = readme_ru.read_text(encoding="utf-8")

        self.assertIn("README.ru.md", en_text)
        self.assertIn("README.md", ru_text)
        self.assertIn(config.APP_VERSION, en_text)
        self.assertIn(config.APP_VERSION, ru_text)

        # Проверяем, что README.md написан на английском (нет кириллических описаний, кроме ссылки на «Русский»)
        en_wo_lang_link = en_text.replace("[Русский](README.ru.md)", "")
        self.assertIsNone(
            re.search(r"[А-Яа-яЁё]{3,}", en_wo_lang_link),
            "В английском README.md обнаружен непереведённый русский текст",
        )
        self.assertIn("Features", en_text)
        self.assertIn("Project Structure", en_text)

        # Проверяем, что README.ru.md содержит русский текст
        self.assertIsNotNone(re.search(r"[А-Яа-яЁё]{5,}", ru_text))
        self.assertIn("Возможности", ru_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
