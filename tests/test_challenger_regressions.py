"""
Регрессионные тесты выявленных в Gate 2 (challenger) багов.

Покрывает воспроизводимые дефекты:
  1. Гонка потоков (TOCTOU) в `App.save_file_from_bridge` при конкурентных
     `POST /api/save-file` с одинаковым именем файла (WinError 5 / потеря и перезапись файлов).
  2. Двойная обрезка окна анализа в `downloader.encode_mp3_and_analyze_single_pass`
     на длинных треках (> 105 с): передача `duration_hint=dur` при `already_windowed=True`
     заставляет `analyze_pcm_s16_bytes` повторно сдвигать окно и отбрасывать начало трека.
"""
from __future__ import annotations

import concurrent.futures
import gc
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.parse

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class TestChallengerRegressions(unittest.TestCase):
    """Регрессионные тесты Gate 2 для Bridge concurrency и single-pass анализа >105s."""

    _prev_appdata: str | None = None
    _tmp_appdata: str | None = None
    _work_dir: Path | None = None
    _prev_db_file: Path | None = None
    _prev_bridge_start = None
    _prev_check_updates = None
    app = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_appdata = os.environ.get("APPDATA")
        cls._tmp_appdata = tempfile.mkdtemp(prefix="sc_dl_chal_app_")
        os.environ["APPDATA"] = cls._tmp_appdata
        cls._work_dir = Path(tempfile.mkdtemp(prefix="sc_dl_chal_work_"))

        from app import config, db
        from app.bridge import BridgeServer
        from app.ui import App

        cls._prev_db_file = db._DB_FILE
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
        if cls._prev_db_file is not None:
            from app import db
            db._DB_FILE = cls._prev_db_file
            cls._prev_db_file = None
        if cls._tmp_appdata:
            shutil.rmtree(cls._tmp_appdata, ignore_errors=True)
            cls._tmp_appdata = None
        if cls._work_dir:
            shutil.rmtree(cls._work_dir, ignore_errors=True)
            cls._work_dir = None

    def test_concurrent_save_file_preserves_all_files_without_race(self) -> None:
        """Конкурентные POST /api/save-file с одинаковым именем не теряют файлы и не падают с 500."""
        from app import config
        from app.bridge import BridgeServer

        port = _free_port()
        dest_dir = self._work_dir / "concurrent_save"
        dest_dir.mkdir(parents=True, exist_ok=True)
        config.set_custom_bridge_folder(str(dest_dir))

        server = BridgeServer(
            on_download=self.app.download_from_bridge,
            get_folder_name=lambda: dest_dir.name,
            get_sync_state=lambda: {"sync_mode": False, "sync_folder": "", "sync_folder_name": ""},
            on_set_sync=lambda en: {"sync_mode": bool(en), "sync_folder": "", "sync_folder_name": ""},
            on_pick_folder=self.app.pick_folder_from_bridge,
            on_save_file=self.app.save_file_from_bridge,
        )

        n_threads = 10
        barrier = threading.Barrier(n_threads)

        def send_one(idx: int):
            payload = (f"CHALLENGER-PAYLOAD-{idx:02d}-" * 1024).encode("utf-8")
            headers = {
                "Origin": "moz-extension://challenger-test",
                "Content-Type": "audio/mpeg",
                "X-SCDL-Filename": urllib.parse.quote("Same Track Name.mp3", safe=""),
                "X-SCDL-Target-Dir": urllib.parse.quote(str(dest_dir), safe=""),
            }
            barrier.wait(timeout=10)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
            try:
                conn.request("POST", "/api/save-file", body=payload, headers=headers)
                resp = conn.getresponse()
                data = json.loads(resp.read().decode("utf-8"))
                return idx, resp.status, data, payload
            finally:
                conn.close()

        with patch.object(config, "BRIDGE_PORT", port):
            self.assertTrue(server.start())
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=n_threads) as pool:
                    results = list(pool.map(send_one, range(n_threads)))
            finally:
                server.stop()
                config.set_custom_bridge_folder("")

        failures = [(idx, st, res) for idx, st, res, _ in results if st != 200 or not res.get("ok")]
        self.assertEqual(failures, [], f"Конкурентные /api/save-file упали: {failures}")

        saved_files = [p for p in dest_dir.iterdir() if p.is_file()]
        self.assertEqual(len(saved_files), n_threads)
        saved_payloads = {p.read_bytes() for p in saved_files}
        expected_payloads = {payload for _, _, _, payload in results}
        self.assertEqual(saved_payloads, expected_payloads)

    def test_encode_mp3_and_analyze_single_pass_long_track_no_double_window(self) -> None:
        """Для трека > 105 с single-pass анализ совпадает с эталонным analyze_bpm_and_key без двойной обрезки."""
        from app import audio_analysis, downloader

        ffmpeg = audio_analysis.ffmpeg_exe()
        src_400 = self._work_dir / "long_400s.m4a"
        out_400 = self._work_dir / "long_400s.mp3"

        def gen_seg(path: Path, dur_s: int, bpm: int, f1: float, f2: float, f3: float) -> None:
            bp = 60.0 / bpm
            expr = (
                f"0.40*exp(-16*mod(t,{bp}))*sin(2*PI*55*t)"
                f"+0.18*sin(2*PI*{f1}*t)+0.14*sin(2*PI*{f2}*t)+0.12*sin(2*PI*{f3}*t)"
            )
            subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", f"aevalsrc=exprs='{expr}|{expr}':s=44100:d={dur_s}",
                    "-c:a", "pcm_s16le", str(path),
                ],
                check=True,
                creationflags=_NO_WIN,
            )

        # Для 400 с окно compute_analysis_window(400) = (64.0, 90.0), т.е. [64..154s]:
        #   0..64s   = 92 BPM C major
        #   64..136s = 128 BPM Am (72 с из 90 с окна — доминирует 128 BPM / 8A)
        #   136..400s = 174 BPM F#m (при двойном сдвиге окна остаётся [128..154s], где доминирует 174 BPM / 11A)
        s1 = self._work_dir / "seg_64.wav"
        s2 = self._work_dir / "seg_72.wav"
        s3 = self._work_dir / "seg_264.wav"
        gen_seg(s1, 64, 92, 130.81, 164.81, 196.00)
        gen_seg(s2, 72, 128, 110.00, 130.81, 164.81)
        gen_seg(s3, 264, 174, 185.00, 220.00, 277.18)

        c_txt = self._work_dir / "concat_400.txt"
        c_txt.write_text(
            f"file '{s1.as_posix()}'\nfile '{s2.as_posix()}'\nfile '{s3.as_posix()}'\n",
            encoding="utf-8",
        )
        subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(c_txt),
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                str(src_400),
            ],
            check=True,
            creationflags=_NO_WIN,
        )

        sp_res = downloader.encode_mp3_and_analyze_single_pass(src_400, out_400, duration_hint=400.0)
        ref_res = audio_analysis.analyze_bpm_and_key(out_400, duration_hint=400.0)

        self.assertEqual(sp_res.get("bpm"), ref_res.get("bpm"), f"sp={sp_res}, ref={ref_res}")
        self.assertEqual(sp_res.get("camelot"), ref_res.get("camelot"), f"sp={sp_res}, ref={ref_res}")
        self.assertEqual(sp_res.get("musical_key"), ref_res.get("musical_key"), f"sp={sp_res}, ref={ref_res}")

    def test_bridge_oversize_json_returns_413(self) -> None:
        """POST /api/download и другие JSON-эндпоинты с телом > 64 КБ возвращают HTTP 413."""
        from app import config
        from app.bridge import BridgeServer

        port = _free_port()
        server = BridgeServer(
            on_download=self.app.download_from_bridge,
            get_folder_name=lambda: "Music",
            get_sync_state=lambda: {"sync_mode": False, "sync_folder": "", "sync_folder_name": ""},
            on_set_sync=lambda en: {"sync_mode": bool(en), "sync_folder": "", "sync_folder_name": ""},
            on_pick_folder=self.app.pick_folder_from_bridge,
            on_save_file=self.app.save_file_from_bridge,
        )
        oversize = json.dumps({"url": "https://soundcloud.com/a/b", "pad": "x" * 70000}).encode("utf-8")

        with patch.object(config, "BRIDGE_PORT", port):
            self.assertTrue(server.start())
            try:
                for ep in ("/api/download", "/api/sync", "/api/pick-folder"):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    try:
                        conn.request(
                            "POST",
                            ep,
                            body=oversize,
                            headers={"Origin": "chrome-extension://test", "Content-Type": "application/json"},
                        )
                        resp = conn.getresponse()
                        resp.read()
                        self.assertEqual(resp.status, 413, f"Ожидался 413 для {ep}, получено {resp.status}")
                    finally:
                        conn.close()
            finally:
                server.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
