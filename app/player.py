"""
player.py — встроенный предпросмотр-плеер (Mini-Player) для SC Downloader.

Особенности:
  • Декодирует аудиоформаты (.mp3, .wav, .aiff, .flac) через штатный bin/ffmpeg.exe в поток
    PCM s16le 44.1 kHz Stereo и выводит звук напрямую через системный WinMM (waveOut);
  • Аппаратно-микшерная регулировка громкости `waveOutSetVolume` с нулевой задержкой (< 0.1 мс)
    при быстром движении ползунка туда-обратно и отложенным сохранением настроек;
  • Кнопка «Освободить плеер» (`⏏`) и автоматическое снятие файлового дескриптора `ffmpeg.exe`
    перед перезаписью, переименованием, перемещением или удалением трека (защита от [WinError 32]);
  • Векторные иконки 4× суперсэмплинга, поддержка Camelot / классических тональностей и масштабирование высоты.
"""
import ctypes
import ctypes.wintypes as wt
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import tkinter as tk
from typing import Callable

import customtkinter as ctk

from . import audio_analysis, config, icons
from .fx import AnimatedButton, bind_tooltip
from .i18n import tr

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_SAMPLE_RATE = 44100
_CHANNELS = 2
_BYTES_PER_SEC = _SAMPLE_RATE * _CHANNELS * 2  # 176 400 байт/сек
_CHUNK_BYTES = 17640                            # 0.10 сек на один аудиобуфер (высокая отзывчивость)
_NUM_BUFFERS = 4
_WAVE_MAPPER = 0xFFFFFFFF
_WHDR_DONE = 0x00000001
_WHDR_PREPARED = 0x00000002


class _WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("wFormatTag", wt.WORD),
        ("nChannels", wt.WORD),
        ("nSamplesPerSec", wt.DWORD),
        ("nAvgBytesPerSec", wt.DWORD),
        ("nBlockAlign", wt.WORD),
        ("wBitsPerSample", wt.WORD),
        ("cbSize", wt.WORD),
    ]


class _WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_void_p),
        ("dwBufferLength", wt.DWORD),
        ("dwBytesRecorded", wt.DWORD),
        ("dwUser", ctypes.c_size_t),
        ("dwFlags", wt.DWORD),
        ("dwLoops", wt.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_size_t),
    ]


def _setup_winmm():
    if sys.platform != "win32":
        return None
    try:
        mm = ctypes.windll.winmm
        mm.waveOutGetNumDevs.argtypes = []
        mm.waveOutGetNumDevs.restype = wt.UINT

        mm.waveOutOpen.argtypes = [
            ctypes.POINTER(ctypes.c_void_p),
            wt.UINT,
            ctypes.POINTER(_WAVEFORMATEX),
            ctypes.c_size_t,
            ctypes.c_size_t,
            wt.DWORD,
        ]
        mm.waveOutOpen.restype = wt.UINT

        mm.waveOutPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), wt.UINT]
        mm.waveOutPrepareHeader.restype = wt.UINT

        mm.waveOutWrite.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), wt.UINT]
        mm.waveOutWrite.restype = wt.UINT

        mm.waveOutUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), wt.UINT]
        mm.waveOutUnprepareHeader.restype = wt.UINT

        mm.waveOutPause.argtypes = [ctypes.c_void_p]
        mm.waveOutPause.restype = wt.UINT

        mm.waveOutRestart.argtypes = [ctypes.c_void_p]
        mm.waveOutRestart.restype = wt.UINT

        mm.waveOutReset.argtypes = [ctypes.c_void_p]
        mm.waveOutReset.restype = wt.UINT

        mm.waveOutSetVolume.argtypes = [ctypes.c_void_p, wt.DWORD]
        mm.waveOutSetVolume.restype = wt.UINT

        mm.waveOutClose.argtypes = [ctypes.c_void_p]
        mm.waveOutClose.restype = wt.UINT
        return mm
    except Exception:
        return None


_WINMM = _setup_winmm()


def _pack_waveout_volume(vol: float) -> int:
    """Упаковывает громкость [0.0..1.0] в 32-битное слово (левый + правый канал) для waveOutSetVolume."""
    v = max(0.0, min(1.0, float(vol)))
    lvl = int(round(v * 0xFFFF)) & 0xFFFF
    return lvl | (lvl << 16)


class WaveOutPlayer:
    """Потоковый аудиоплеер на базе ffmpeg + WinMM waveOut с мгновенной регулировкой громкости."""

    def __init__(self, on_natural_end: Callable[[], None] | None = None):
        self._lock = threading.Lock()
        self._gen = 0
        self._playing = False
        self._paused = False
        self._current_path: Path | None = None
        self._duration = 0.0
        self._start_offset = 0.0
        self._played_bytes = 0
        self._wall_anchor = 0.0
        self._volume = config.get_player_volume()
        self._hwo_active: ctypes.c_void_p | None = None
        self._proc_active: subprocess.Popen | None = None
        self._worker_thread: threading.Thread | None = None
        self._on_natural_end = on_natural_end

    @property
    def is_playing(self) -> bool:
        return self._playing and not self._paused

    @property
    def is_paused(self) -> bool:
        return self._playing and self._paused

    @property
    def current_path(self) -> Path | None:
        return self._current_path

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def volume(self) -> float:
        return self._volume

    def set_volume(self, vol: float) -> None:
        """Мгновенно меняет громкость аудиопотока напрямую через микшер WinMM без пересчёта буферов в Python."""
        clamped = max(0.0, min(1.0, float(vol)))
        with self._lock:
            self._volume = clamped
            hwo = self._hwo_active
        if hwo and _WINMM is not None:
            try:
                _WINMM.waveOutSetVolume(hwo, _pack_waveout_volume(clamped))
            except Exception:
                pass

    def position(self) -> float:
        """Текущая позиция воспроизведения в секундах."""
        with self._lock:
            base = self._start_offset + (self._played_bytes / _BYTES_PER_SEC)
            if self._playing and not self._paused and self._wall_anchor > 0:
                extra = min(0.14, max(0.0, time.perf_counter() - self._wall_anchor))
                pos = base + extra
            else:
                pos = base
            return min(self._duration, max(0.0, pos)) if self._duration > 0 else max(0.0, pos)

    def play(self, path: Path, start_sec: float = 0.0, duration: float = 0.0) -> bool:
        """Запускает воспроизведение файла с указанной секунды в фоновом потоке."""
        if _WINMM is None or not path.is_file():
            return False
        try:
            if _WINMM.waveOutGetNumDevs() == 0:
                return False
        except Exception:
            return False

        with self._lock:
            self._gen += 1
            my_gen = self._gen
            self._current_path = path
            if duration > 0:
                self._duration = float(duration)
            self._start_offset = max(0.0, float(start_sec))
            self._played_bytes = 0
            self._wall_anchor = time.perf_counter()
            self._playing = True
            self._paused = False
            old_hwo = self._hwo_active
            old_proc = self._proc_active
            self._hwo_active = None
            self._proc_active = None

        if old_proc is not None:
            try:
                old_proc.kill()
            except Exception:
                pass
        if old_hwo:
            try:
                _WINMM.waveOutReset(old_hwo)
            except Exception:
                pass

        t = threading.Thread(
            target=self._stream_worker,
            args=(my_gen, path, max(0.0, float(start_sec))),
            name="mini-player-audio",
            daemon=True,
        )
        with self._lock:
            if self._gen == my_gen:
                self._worker_thread = t
        t.start()
        return True

    def toggle_pause(self) -> bool:
        """Переключает паузу/продолжение. Возвращает True, если сейчас играет."""
        with self._lock:
            if not self._playing or not self._hwo_active:
                return False
            hwo = self._hwo_active
            if not self._paused:
                self._paused = True
                try:
                    _WINMM.waveOutPause(hwo)
                except Exception:
                    pass
                return False
            self._paused = False
            self._wall_anchor = time.perf_counter()
            try:
                _WINMM.waveOutRestart(hwo)
            except Exception:
                pass
            return True

    def seek(self, target_sec: float) -> None:
        with self._lock:
            path = self._current_path
            dur = self._duration
        if path is not None and path.is_file():
            clamped = max(0.0, min(dur - 0.05 if dur > 0.1 else target_sec, float(target_sec)))
            self.play(path, start_sec=clamped, duration=dur)

    def stop(self) -> None:
        """Останавливает воспроизведение и завершает процесс декодирования ffmpeg, оставляя карточку трека."""
        with self._lock:
            self._gen += 1
            self._playing = False
            self._paused = False
            self._played_bytes = 0
            self._start_offset = 0.0
            self._wall_anchor = 0.0
            hwo = self._hwo_active
            proc = self._proc_active
            self._hwo_active = None
            self._proc_active = None
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        if hwo and _WINMM is not None:
            try:
                _WINMM.waveOutReset(hwo)
            except Exception:
                pass

    def unload(self) -> None:
        """
        Полностью выгружает трек из плеера, синхронно завершает `ffmpeg.exe`
        и гарантированно освобождает файловый дескриптор Windows.
        """
        with self._lock:
            self._gen += 1
            self._playing = False
            self._paused = False
            self._current_path = None
            self._duration = 0.0
            self._played_bytes = 0
            self._start_offset = 0.0
            self._wall_anchor = 0.0
            hwo = self._hwo_active
            proc = self._proc_active
            worker = self._worker_thread
            self._hwo_active = None
            self._proc_active = None
            self._worker_thread = None

        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=0.4)
            except Exception:
                pass

        if hwo and _WINMM is not None:
            try:
                _WINMM.waveOutReset(hwo)
            except Exception:
                pass

        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=0.35)

    def _stream_worker(self, gen: int, path: Path, start_sec: float) -> None:
        wfx = _WAVEFORMATEX(1, _CHANNELS, _SAMPLE_RATE, _BYTES_PER_SEC, _CHANNELS * 2, 16, 0)
        hwo = ctypes.c_void_p()
        res = _WINMM.waveOutOpen(ctypes.byref(hwo), _WAVE_MAPPER, ctypes.byref(wfx), 0, 0, 0)
        if res != 0 or not hwo.value:
            with self._lock:
                if self._gen == gen:
                    self._playing = False
            return

        with self._lock:
            if self._gen != gen:
                _WINMM.waveOutClose(hwo)
                return
            self._hwo_active = hwo
            init_vol = self._volume

        try:
            _WINMM.waveOutSetVolume(hwo, _pack_waveout_volume(init_vol))
        except Exception:
            pass

        cmd = [audio_analysis.ffmpeg_exe(), "-hide_banner", "-loglevel", "error"]
        if start_sec > 0.02:
            cmd += ["-ss", f"{start_sec:.3f}"]
        cmd += [
            "-i",
            str(path),
            "-vn",
            "-ac",
            str(_CHANNELS),
            "-ar",
            str(_SAMPLE_RATE),
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-",
        ]

        proc: subprocess.Popen | None = None
        buffers = [ctypes.create_string_buffer(_CHUNK_BYTES) for _ in range(_NUM_BUFFERS)]
        headers = [_WAVEHDR() for _ in range(_NUM_BUFFERS)]
        in_flight = [False] * _NUM_BUFFERS
        sizes = [0] * _NUM_BUFFERS
        eof = False
        natural_finish = False

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
            with self._lock:
                if self._gen != gen:
                    proc.kill()
                    return
                self._proc_active = proc

            assert proc.stdout is not None

            while True:
                with self._lock:
                    if self._gen != gen:
                        break
                    paused = self._paused

                active_count = 0
                for idx in range(_NUM_BUFFERS):
                    if in_flight[idx]:
                        if headers[idx].dwFlags & _WHDR_DONE:
                            _WINMM.waveOutUnprepareHeader(hwo, ctypes.byref(headers[idx]), ctypes.sizeof(_WAVEHDR))
                            in_flight[idx] = False
                            with self._lock:
                                if self._gen == gen:
                                    self._played_bytes += sizes[idx]
                                    self._wall_anchor = time.perf_counter()
                        else:
                            active_count += 1

                if paused:
                    time.sleep(0.02)
                    continue

                filled_any = False
                if not eof:
                    for idx in range(_NUM_BUFFERS):
                        if not in_flight[idx]:
                            with self._lock:
                                if self._gen != gen:
                                    break
                            chunk = proc.stdout.read(_CHUNK_BYTES)
                            if not chunk:
                                eof = True
                                break
                            valid_len = len(chunk) - (len(chunk) % 4)
                            if valid_len <= 0:
                                eof = True
                                break
                            ctypes.memmove(buffers[idx], chunk, valid_len)
                            hdr = headers[idx]
                            hdr.lpData = ctypes.cast(buffers[idx], ctypes.c_void_p)
                            hdr.dwBufferLength = valid_len
                            hdr.dwBytesRecorded = 0
                            hdr.dwUser = 0
                            hdr.dwFlags = 0
                            hdr.dwLoops = 0
                            hdr.lpNext = None
                            hdr.reserved = 0
                            if _WINMM.waveOutPrepareHeader(hwo, ctypes.byref(hdr), ctypes.sizeof(_WAVEHDR)) == 0:
                                if _WINMM.waveOutWrite(hwo, ctypes.byref(hdr), ctypes.sizeof(_WAVEHDR)) == 0:
                                    in_flight[idx] = True
                                    sizes[idx] = valid_len
                                    active_count += 1
                                    filled_any = True
                                else:
                                    _WINMM.waveOutUnprepareHeader(hwo, ctypes.byref(hdr), ctypes.sizeof(_WAVEHDR))

                if eof and active_count == 0:
                    natural_finish = True
                    break

                if not filled_any:
                    time.sleep(0.012)
        except Exception:
            pass
        finally:
            if proc is not None:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=0.8)
                except Exception:
                    pass

            try:
                _WINMM.waveOutReset(hwo)
            except Exception:
                pass
            for idx in range(_NUM_BUFFERS):
                if in_flight[idx] or (headers[idx].dwFlags & _WHDR_PREPARED):
                    try:
                        _WINMM.waveOutUnprepareHeader(hwo, ctypes.byref(headers[idx]), ctypes.sizeof(_WAVEHDR))
                    except Exception:
                        pass
            try:
                _WINMM.waveOutClose(hwo)
            except Exception:
                pass

            fire_cb = False
            with self._lock:
                if self._gen == gen:
                    self._hwo_active = None
                    self._proc_active = None
                    self._playing = False
                    self._paused = False
                    fire_cb = natural_finish
            if fire_cb and self._on_natural_end is not None:
                try:
                    self._on_natural_end()
                except Exception:
                    pass


def _fmt_mmss(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    m, sec = divmod(s, 60)
    return f"{m:02d}:{sec:02d}"


def _same_or_inside(cur_path: Path, target: Path) -> bool:
    """Проверяет, совпадает ли загруженный в плеер файл с `target` (или лежит внутри папки `target`)."""
    try:
        cur_norm = os.path.normcase(os.path.abspath(str(cur_path)))
        tgt_norm = os.path.normcase(os.path.abspath(str(target)))
        if cur_norm == tgt_norm:
            return True
        return cur_norm.startswith(tgt_norm.rstrip("\\/") + os.sep)
    except Exception:
        return False


class MiniPlayerBar(ctk.CTkFrame):
    """
    Нижняя панель встроенного мини-плеера с интерактивной звуковой волной (Waveform),
    векторными кнопками транспорта и кнопкой освобождения занятого файла.
    """

    WAVE_BARS = 96

    def __init__(
        self,
        master,
        on_prev: Callable[[], None] | None = None,
        on_next: Callable[[], None] | None = None,
        on_hide: Callable[[], None] | None = None,
        lang: str = "ru",
        bar_height: int = 58,
    ):
        init_h = max(54, min(148, int(bar_height)))
        super().__init__(
            master,
            fg_color="#141822",
            border_width=1,
            border_color="#262e42",
            corner_radius=12,
            height=init_h,
        )
        self.pack_propagate(False)
        self.lang = lang
        self._bar_height = init_h
        self._on_prev = on_prev
        self._on_next = on_next
        self._on_hide = on_hide
        self._peaks_cache: dict[tuple[str, int], list[float]] = {}
        self._peaks: list[float] = [0.16] * self.WAVE_BARS
        self._peaks_ver = 0
        self._track_meta: dict = {}
        self._hover_ratio: float | None = None
        self._muted = False
        self._pre_mute_vol = max(0.25, config.get_player_volume())
        self._tick_job: str | None = None
        self._vol_save_job: str | None = None
        self._wave_redraw_job: str | None = None
        self._cur_vol_icon_key = ""
        self._last_time_text = "00:00 / 00:00"
        self._wave_bar_ids: list[int] = []
        self._wave_bar_colors: list[str] = []
        self._wave_playhead_id: int | None = None
        self._wave_playhead_visible = False
        self._wave_last_geom: tuple[int, int, int] | None = None

        self._icons = icons.make_transport_icons()
        self.engine = WaveOutPlayer(on_natural_end=self._handle_natural_end_bg)
        self._build_ui()
        self._schedule_tick()

    def _build_ui(self) -> None:
        # Левый блок премиальных векторных кнопок транспорта
        ctrl = ctk.CTkFrame(self, fg_color="transparent")
        ctrl.pack(side="left", padx=(10, 8), pady=8)

        self.prev_btn = AnimatedButton(
            ctrl,
            text="",
            image=self._icons["prev"],
            width=34,
            height=32,
            corner_radius=9,
            border_width=1,
            fg_color="#1c2231",
            hover_color="#273147",
            border_color="#2e3952",
            hover_border_color="#4f6085",
            command=lambda: self._on_prev() if self._on_prev else None,
        )
        self.prev_btn.pack(side="left", padx=(0, 5))

        self.play_btn = AnimatedButton(
            ctrl,
            text="",
            image=self._icons["play"],
            width=40,
            height=34,
            corner_radius=10,
            border_width=1,
            fg_color="#ff5500",
            hover_color="#ff6a1f",
            border_color="#ff8547",
            hover_border_color="#ffb38a",
            command=self.toggle_play_pause,
        )
        self.play_btn.pack(side="left", padx=(0, 5))

        self.next_btn = AnimatedButton(
            ctrl,
            text="",
            image=self._icons["next"],
            width=34,
            height=32,
            corner_radius=9,
            border_width=1,
            fg_color="#1c2231",
            hover_color="#273147",
            border_color="#2e3952",
            hover_border_color="#4f6085",
            command=lambda: self._on_next() if self._on_next else None,
        )
        self.next_btn.pack(side="left", padx=(0, 5))

        self.stop_btn = AnimatedButton(
            ctrl,
            text="",
            image=self._icons["stop"],
            width=32,
            height=32,
            corner_radius=9,
            border_width=1,
            fg_color="#191f2d",
            hover_color="#252e42",
            border_color="#2a3349",
            hover_border_color="#475569",
            command=self.stop_playback,
        )
        self.stop_btn.pack(side="left", padx=(0, 5))

        # Кнопка «Освободить плеер» (выгружает трек и снимает блокировку файла в Windows)
        self.eject_btn = AnimatedButton(
            ctrl,
            text="",
            image=self._icons["eject"],
            width=32,
            height=32,
            corner_radius=9,
            border_width=1,
            fg_color="#132535",
            hover_color="#1a344a",
            border_color="#295273",
            hover_border_color="#38bdf8",
            command=self.unload_track,
        )
        self.eject_btn.pack(side="left")

        bind_tooltip(self.prev_btn, lambda: tr("tip_player_prev", self.lang))
        bind_tooltip(self.play_btn, lambda: tr("tip_player_play", self.lang))
        bind_tooltip(self.next_btn, lambda: tr("tip_player_next", self.lang))
        bind_tooltip(self.stop_btn, lambda: tr("tip_player_stop", self.lang))
        bind_tooltip(self.eject_btn, lambda: tr("tip_player_eject", self.lang))

        # Инфо-блок текущего трека
        info = ctk.CTkFrame(self, fg_color="transparent", width=232)
        info.pack(side="left", fill="y", padx=(4, 10), pady=6)
        info.pack_propagate(False)

        self.title_lbl = ctk.CTkLabel(
            info,
            text=tr("player_idle_title", self.lang),
            text_color="#f1f5f9",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        )
        self.title_lbl.pack(fill="x", pady=(2, 0))

        self.sub_lbl = ctk.CTkLabel(
            info,
            text=tr("player_idle_sub", self.lang),
            text_color="#64748b",
            font=ctk.CTkFont(size=10),
            anchor="w",
        )
        self.sub_lbl.pack(fill="x")

        # Правый блок: время + громкость
        right = ctk.CTkFrame(self, fg_color="transparent")
        right.pack(side="right", padx=(8, 12), pady=8)

        self.time_lbl = ctk.CTkLabel(
            right,
            text="00:00 / 00:00",
            text_color="#94a3b8",
            font=ctk.CTkFont(family="Consolas", size=11),
            width=96,
            anchor="e",
        )
        self.time_lbl.pack(side="left", padx=(0, 8))

        self.mute_btn = AnimatedButton(
            right,
            text="",
            image=self._icons["vol_high"],
            width=28,
            height=28,
            corner_radius=8,
            border_width=1,
            fg_color="#1a202f",
            hover_color="#252f45",
            border_color="#283248",
            hover_border_color="#475569",
            command=self._toggle_mute,
        )
        self.mute_btn.pack(side="left", padx=(0, 5))
        bind_tooltip(self.mute_btn, lambda: tr("tip_player_mute", self.lang))

        # Без `number_of_steps` ползунок движется субпиксельно без ступенчатых рывков
        self.vol_slider = ctk.CTkSlider(
            right,
            width=92,
            height=15,
            from_=0.0,
            to=1.0,
            fg_color="#262e42",
            progress_color="#ff5500",
            button_color="#f8fafc",
            button_hover_color="#ffb38a",
            command=self._on_volume_slide,
        )
        self.vol_slider.set(self.engine.volume)
        self.vol_slider.pack(side="left")
        self._sync_vol_icon(self.engine.volume)
        bind_tooltip(self.vol_slider, lambda: tr("tip_player_volume", self.lang))

        self.hide_btn = AnimatedButton(
            right,
            text="",
            image=self._icons["hide"],
            width=26,
            height=26,
            corner_radius=7,
            border_width=1,
            fg_color="#181e2c",
            hover_color="#252f45",
            border_color="#263046",
            hover_border_color="#475569",
            command=lambda: self._on_hide() if self._on_hide else None,
        )
        self.hide_btn.pack(side="left", padx=(8, 0))
        bind_tooltip(self.hide_btn, lambda: tr("tip_player_hide", self.lang))

        # Центральная интерактивная звуковая волна (Waveform Scrub Bar)
        self.wave_canvas = tk.Canvas(
            self,
            bg="#141822",
            width=120,
            height=max(32, self._bar_height - 20),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.wave_canvas.pack(side="left", fill="both", expand=True, padx=4, pady=8)
        self.wave_canvas.bind("<Configure>", self._on_wave_configure)
        self.wave_canvas.bind("<Button-1>", self._on_wave_seek)
        self.wave_canvas.bind("<B1-Motion>", self._on_wave_seek)
        self.wave_canvas.bind("<Motion>", self._on_wave_hover)
        self.wave_canvas.bind("<Leave>", self._on_wave_leave)

    def _on_wave_configure(self, _e=None) -> None:
        """Коалесцирует события `<Configure>` холста волны для плавного ресайза окна."""
        if self._wave_redraw_job is None:
            try:
                self._wave_redraw_job = self.after(16, self._flush_wave_configure)
            except tk.TclError:
                self._wave_redraw_job = None

    def _flush_wave_configure(self) -> None:
        self._wave_redraw_job = None
        self._redraw_waveform()

    def set_bar_height(self, height: int) -> int:
        """Масштабирует высоту мини-плеера и его звуковой волны при растягивании сплиттером."""
        clamped = max(54, min(148, int(height)))
        self._bar_height = clamped
        self.configure(height=clamped)
        self.wave_canvas.configure(height=max(32, clamped - 20))
        self._on_wave_configure()
        return clamped

    def _set_play_icon(self, playing: bool) -> None:
        self.play_btn.configure(image=self._icons["pause" if playing else "play"])

    def _sync_vol_icon(self, vol: float) -> None:
        key = "vol_mute" if (self._muted or vol <= 0.005) else ("vol_low" if vol < 0.45 else "vol_high")
        if key != self._cur_vol_icon_key:
            self._cur_vol_icon_key = key
            self.mute_btn.configure(image=self._icons[key])

    def apply_language(self, lang: str) -> None:
        self.lang = lang
        if self.engine.current_path is None:
            self.title_lbl.configure(text=tr("player_idle_title", lang))
            self.sub_lbl.configure(text=tr("player_idle_sub", lang), text_color="#64748b")
        else:
            self._refresh_meta_subtitle()

    def refresh_key_notation(self) -> None:
        """Мгновенно обновляет отображение тональности (Camelot ⇄ Am/C) в инфо-блоке плеера."""
        if self.engine.current_path is not None and self._track_meta:
            self._refresh_meta_subtitle()

    def _refresh_meta_subtitle(self) -> None:
        track = self._track_meta
        p = self.engine.current_path
        if not track and p is None:
            return
        badges: list[str] = []
        ext = (track.get("ext") or (p.suffix.lstrip(".") if p else "")).upper()
        if ext:
            badges.append(ext)
        if track.get("bpm"):
            badges.append(f"{track['bpm']} BPM")
        if track.get("key"):
            fmt_k = audio_analysis.format_key(str(track["key"]), config.get_key_notation())
            if fmt_k:
                badges.append(fmt_k)
        if track.get("bitrate_str") and track.get("bitrate_str") != "—":
            badges.append(str(track["bitrate_str"]))
        fallback = p.parent.name if p is not None else ""
        self.sub_lbl.configure(
            text=" · ".join(badges) if badges else fallback,
            text_color="#94a3b8",
        )

    def load_and_play(self, track: dict) -> None:
        """Загружает карточку трека из библиотеки и сразу запускает воспроизведение."""
        p = Path(track.get("path") or "")
        if not p.is_file():
            return
        self._track_meta = dict(track)
        dur = float(track.get("duration") or 0.0)
        if dur <= 0:
            try:
                from mutagen import File as MutagenFile

                mf = MutagenFile(str(p))
                if mf and getattr(mf, "info", None):
                    dur = float(getattr(mf.info, "length", 0.0) or 0.0)
            except Exception:
                dur = 0.0

        raw_name = str(track.get("name") or p.stem)
        disp = raw_name if len(raw_name) <= 34 else raw_name[:33] + "…"
        self.title_lbl.configure(text=disp)
        self._refresh_meta_subtitle()

        try:
            key = (str(p), int(p.stat().st_mtime))
        except OSError:
            key = (str(p), 0)
        if key in self._peaks_cache:
            self._peaks = self._peaks_cache[key]
        else:
            self._peaks = [0.22] * self.WAVE_BARS
            threading.Thread(
                target=self._compute_peaks_bg,
                args=(p, key),
                name="waveform-peaks",
                daemon=True,
            ).start()
        self._peaks_ver += 1

        ok = self.engine.play(p, start_sec=0.0, duration=dur)
        self._set_play_icon(ok)
        self._redraw_waveform()

    def _compute_peaks_bg(self, path: Path, cache_key: tuple[str, int]) -> None:
        peaks = audio_analysis.extract_waveform_peaks(path, bars=self.WAVE_BARS)
        self._peaks_cache[cache_key] = peaks
        if self.engine.current_path == path:
            try:
                self.after(0, lambda: self._apply_peaks(peaks))
            except Exception:
                pass

    def _apply_peaks(self, peaks: list[float]) -> None:
        self._peaks = peaks
        self._peaks_ver += 1
        self._redraw_waveform()

    def toggle_play_pause(self) -> None:
        if self.engine.current_path is None:
            if self._on_next:
                self._on_next()
            return
        if not self.engine.is_playing and not self.engine.is_paused:
            ok = self.engine.play(self.engine.current_path, start_sec=0.0, duration=self.engine.duration)
            self._set_play_icon(ok)
            return
        now_playing = self.engine.toggle_pause()
        self._set_play_icon(now_playing)

    def stop_playback(self) -> None:
        self.engine.stop()
        self._set_play_icon(False)
        self._redraw_waveform()

    def unload_track(self) -> None:
        """
        Полностью освобождает плеер: останавливает декодер, закрывает дескриптор файла
        и переводит панель в состояние покоя (решает проблему занятого файла [WinError 32]).
        """
        self.engine.unload()
        self._track_meta = {}
        self._peaks = [0.16] * self.WAVE_BARS
        self._peaks_ver += 1
        self._set_play_icon(False)
        self.title_lbl.configure(text=tr("player_idle_title", self.lang))
        self.sub_lbl.configure(text=tr("player_released_sub", self.lang), text_color="#38bdf8")
        self._last_time_text = "00:00 / 00:00"
        self.time_lbl.configure(text=self._last_time_text)
        self._redraw_waveform()

    def release_if_using(self, target: Path) -> bool:
        """
        Если `target` (файл или содержащая его папка) сейчас загружен в плеер —
        мгновенно выгружает его, чтобы не допустить [WinError 32]. Возвращает True при выгрузке.
        """
        cur = self.engine.current_path
        if cur is None:
            return False
        if _same_or_inside(cur, target):
            self.unload_track()
            return True
        return False

    def shutdown(self) -> None:
        if self._wave_redraw_job is not None:
            try:
                self.after_cancel(self._wave_redraw_job)
            except Exception:
                pass
            self._wave_redraw_job = None
        if self._tick_job is not None:
            try:
                self.after_cancel(self._tick_job)
            except Exception:
                pass
            self._tick_job = None
        if self._vol_save_job is not None:
            try:
                self.after_cancel(self._vol_save_job)
            except Exception:
                pass
            self._vol_save_job = None
            if not self._muted:
                config.set_player_volume(self.engine.volume)
        self.engine.unload()

    def _handle_natural_end_bg(self) -> None:
        try:
            self.after(0, self._on_track_ended_ui)
        except Exception:
            pass

    def _on_track_ended_ui(self) -> None:
        self._set_play_icon(False)
        self._redraw_waveform()
        if self._on_next:
            self._on_next()

    def _on_volume_slide(self, val: float) -> None:
        v = max(0.0, min(1.0, float(val)))
        self._muted = v <= 0.005
        if not self._muted:
            self._pre_mute_vol = v
        # 1) Аппаратно меняем громкость в WinMM (< 0.1 мс, ноль лагов при движении туда-обратно)
        self.engine.set_volume(v)
        # 2) Обновляем иконку только при смене порога
        self._sync_vol_icon(v)
        # 3) Откладываем запись JSON на диск, чтобы не тормозить поток интерфейса
        if self._vol_save_job is not None:
            try:
                self.after_cancel(self._vol_save_job)
            except tk.TclError:
                pass
        try:
            self._vol_save_job = self.after(350, self._flush_volume_setting)
        except tk.TclError:
            self._vol_save_job = None

    def _flush_volume_setting(self) -> None:
        self._vol_save_job = None
        if not self._muted:
            config.set_player_volume(self.engine.volume)

    def _toggle_mute(self) -> None:
        if not self._muted:
            self._muted = True
            self.vol_slider.set(0.0)
            self.engine.set_volume(0.0)
            self._sync_vol_icon(0.0)
        else:
            self._muted = False
            v = max(0.15, self._pre_mute_vol)
            self.vol_slider.set(v)
            self.engine.set_volume(v)
            config.set_player_volume(v)
            self._sync_vol_icon(v)

    def _on_wave_seek(self, e) -> None:
        if self.engine.current_path is None or self.engine.duration <= 0:
            return
        w = max(1, self.wave_canvas.winfo_width())
        ratio = max(0.0, min(1.0, e.x / w))
        self.engine.seek(ratio * self.engine.duration)
        self._set_play_icon(True)
        self._redraw_waveform()

    def _on_wave_hover(self, e) -> None:
        w = max(1, self.wave_canvas.winfo_width())
        self._hover_ratio = max(0.0, min(1.0, e.x / w))
        if not self.engine.is_playing:
            self._redraw_waveform()

    def _on_wave_leave(self, _e=None) -> None:
        self._hover_ratio = None
        if not self.engine.is_playing:
            self._redraw_waveform()

    def _schedule_tick(self) -> None:
        self._tick()

    def _tick(self) -> None:
        try:
            if self.engine.current_path is None:
                time_txt = "00:00 / 00:00"
            else:
                pos = self.engine.position()
                dur = self.engine.duration
                time_txt = f"{_fmt_mmss(pos)} / {_fmt_mmss(dur)}"
            if time_txt != self._last_time_text:
                self._last_time_text = time_txt
                self.time_lbl.configure(text=time_txt)
            if self.engine.current_path is not None and (self.engine.is_playing or self._hover_ratio is not None):
                self._redraw_waveform()
            self._tick_job = self.after(45, self._tick)
        except tk.TclError:
            self._tick_job = None

    def _ensure_wave_items(self, c: tk.Canvas, count: int) -> None:
        """Создаёт постоянный пул canvas-примитивов волны и линии плейхеда для переиспользования."""
        if len(self._wave_bar_ids) == count and self._wave_playhead_id is not None:
            return
        c.delete("all")
        self._wave_bar_ids = [
            c.create_rectangle(0, 0, 0, 0, fill="#232a3b", outline="")
            for _ in range(count)
        ]
        self._wave_bar_colors = ["#232a3b"] * count
        self._wave_playhead_id = c.create_line(0, 0, 0, 0, fill="#ffb38a", width=2, state="hidden")
        self._wave_playhead_visible = False
        self._wave_last_geom = None

    def _redraw_waveform(self) -> None:
        c = self.wave_canvas
        try:
            w = c.winfo_width()
            h = c.winfo_height()
        except tk.TclError:
            return
        if w < 20 or h < 10:
            return

        peaks = self._peaks
        n = len(peaks) or self.WAVE_BARS
        self._ensure_wave_items(c, n)

        dur = self.engine.duration
        pos = self.engine.position()
        progress = (pos / dur) if dur > 0 else 0.0
        progress = max(0.0, min(1.0, progress))

        geom_key = (w, h, self._peaks_ver)
        update_geom = geom_key != self._wave_last_geom
        if update_geom:
            step = w / n
            bar_w = max(2.0, step * 0.64)
            mid_y = h / 2.0
            max_half = max(4.0, (h - 6) / 2.0)
            bar_x_pad = (step - bar_w) * 0.5
            for i, amp in enumerate(peaks):
                x0 = i * step + bar_x_pad
                x1 = x0 + bar_w
                half_h = max(2.0, float(amp) * max_half)
                c.coords(self._wave_bar_ids[i], x0, mid_y - half_h, x1, mid_y + half_h)
            self._wave_last_geom = geom_key

        cur_path = self.engine.current_path
        hover_r = self._hover_ratio
        for i in range(n):
            bar_ratio = (i + 0.5) / n
            if cur_path is None:
                col = "#232a3b"
            elif bar_ratio <= progress:
                col = "#ff5500"
            elif hover_r is not None and bar_ratio <= hover_r:
                col = "#4a3830"
            else:
                col = "#2c354a"
            if col != self._wave_bar_colors[i]:
                c.itemconfig(self._wave_bar_ids[i], fill=col)
                self._wave_bar_colors[i] = col

        if self._wave_playhead_id is not None:
            if cur_path is not None and dur > 0:
                px = max(1.0, min(w - 1.0, progress * w))
                c.coords(self._wave_playhead_id, px, 2, px, h - 2)
                if not self._wave_playhead_visible:
                    c.itemconfig(self._wave_playhead_id, state="normal")
                    self._wave_playhead_visible = True
            elif self._wave_playhead_visible:
                c.itemconfig(self._wave_playhead_id, state="hidden")
                self._wave_playhead_visible = False
