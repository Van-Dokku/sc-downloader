"""
logger.py — лёгкая фоновая система логирования работы SC Downloader и ненавязчивый просмотрщик.

Особенности:
  • Кольцевой буфер в оперативной памяти (600 записей) с нулевой нагрузкой на интерфейс;
  • Запись в `%APPDATA%\\SCDownloader\\logs\\app.log` с автоматической ротацией при 1 МБ (`app.log.1`);
  • Перехват необработанных исключений главного потока, фоновых потоков и колбэков Tkinter;
  • Тихий диагностический раздел `LogViewerPage` (0% CPU в фоне — рендерится только при открытии).
"""
from collections import deque
import datetime as dt
import os
from pathlib import Path
import sys
import threading
import tkinter as tk
import traceback

import customtkinter as ctk

from . import config
from .fx import AnimatedButton, bind_tooltip
from .i18n import tr

MAX_LOG_BYTES = 1_048_576  # 1 МБ до ротации в app.log.1
MAX_MEM_ENTRIES = 600

_lock = threading.Lock()
_entries: deque[dict] = deque(maxlen=MAX_MEM_ENTRIES)
_seq = 0
_hooks_installed = False


def log_file_path() -> Path:
    """Путь к основному файлу журнала `app.log`."""
    return config.logs_dir() / "app.log"


def _write_disk_line(line: str) -> None:
    try:
        p = log_file_path()
        if p.is_file() and p.stat().st_size >= MAX_LOG_BYTES:
            bak = p.with_name("app.log.1")
            try:
                bak.unlink(missing_ok=True)
                p.replace(bak)
            except OSError:
                pass
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def log(level: str, message: str, tag: str = "APP", exc: BaseException | None = None) -> None:
    """Потокобезопасно добавляет запись в память и записывает её в ротируемый `app.log`."""
    global _seq
    lvl = (level or "INFO").upper()
    ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    clean_msg = (message or "").strip()
    if exc is not None:
        tb_txt = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
        clean_msg = f"{clean_msg}\n{tb_txt}" if clean_msg else tb_txt

    disk_line = f"[{ts}] [{lvl:<5}] [{tag}] {clean_msg}"
    with _lock:
        _seq += 1
        _entries.append(
            {
                "seq": _seq,
                "ts": ts,
                "time_short": ts[11:],
                "level": lvl,
                "tag": tag,
                "msg": clean_msg,
                "line": disk_line,
            }
        )
        _write_disk_line(disk_line)


def info(message: str, tag: str = "APP") -> None:
    log("INFO", message, tag=tag)


def ok(message: str, tag: str = "DL") -> None:
    log("OK", message, tag=tag)


def warn(message: str, tag: str = "WARN") -> None:
    log("WARN", message, tag=tag)


def error(message: str, tag: str = "ERR", exc: BaseException | None = None) -> None:
    log("ERROR", message, tag=tag, exc=exc)


def get_entries(errors_only: bool = False) -> list[dict]:
    with _lock:
        items = list(_entries)
    if errors_only:
        return [e for e in items if e["level"] in ("WARN", "ERROR")]
    return items


def current_seq() -> int:
    with _lock:
        return _seq


def format_text(errors_only: bool = False) -> str:
    return "\n".join(e["line"] for e in get_entries(errors_only=errors_only))


def clear_memory() -> None:
    global _seq
    with _lock:
        _entries.clear()
        _seq += 1


def open_logs_folder() -> Path:
    folder = config.logs_dir()
    p = log_file_path()
    if not p.exists():
        _write_disk_line(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] [INFO ] [APP] Log file initialized")
    if sys.platform == "win32":
        try:
            os.startfile(str(folder))
        except OSError:
            pass
    return folder


def install_exception_hooks(tk_root: tk.Tk | None = None) -> None:
    """Подключает мягкий перехват необработанных исключений Python, потоков и Tkinter в `app.log`."""
    global _hooks_installed
    if not _hooks_installed:
        _hooks_installed = True
        prev_sys_hook = sys.excepthook

        def _sys_hook(exc_type, exc_val, exc_tb):
            if issubclass(exc_type, KeyboardInterrupt):
                prev_sys_hook(exc_type, exc_val, exc_tb)
                return
            error("Uncaught main-thread exception", tag="CRASH", exc=exc_val)
            prev_sys_hook(exc_type, exc_val, exc_tb)

        def _thread_hook(args):
            if issubclass(args.exc_type, SystemExit):
                return
            tname = getattr(args.thread, "name", "thread")
            error(f"Uncaught exception in thread '{tname}'", tag="THREAD", exc=args.exc_value)

        sys.excepthook = _sys_hook
        threading.excepthook = _thread_hook

    if tk_root is not None:
        def _tk_callback_exc(exc_type, exc_val, _exc_tb):
            # Игнорируем безобидные TclError при закрытии дочерних всплывающих окон
            if issubclass(exc_type, tk.TclError) and "application has been destroyed" in str(exc_val):
                return
            error("Tkinter UI callback exception", tag="UI", exc=exc_val)

        tk_root.report_callback_exception = _tk_callback_exc


class LogViewerPage(ctk.CTkFrame):
    """
    Спокойный диагностический раздел просмотра логов («на заднем плане»).
    Не тратит ресурсы, пока скрыт; при открытии показывает живую ленту событий с фильтрацией.
    """

    def __init__(self, master, lang: str = "ru", on_back=None):
        super().__init__(
            master,
            fg_color="#141720",
            border_width=1,
            border_color="#232938",
            corner_radius=12,
        )
        self.lang = lang
        self._on_back = on_back
        self._errors_only = False
        self._rendered_seq = -1
        self._suppress = False
        self._build_ui()

    def _filter_labels(self) -> list[str]:
        return [tr("logs_filter_all", self.lang), tr("logs_filter_err", self.lang)]

    def _build_ui(self) -> None:
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(12, 4))

        if self._on_back is not None:
            self.back_btn = AnimatedButton(
                head,
                text="←",
                width=32,
                height=28,
                corner_radius=8,
                fg_color="#1d2230",
                hover_color="#283044",
                border_width=1,
                border_color="#2e364b",
                text_color="#cbd5e1",
                font=ctk.CTkFont(size=13, weight="bold"),
                command=self._on_back,
            )
            self.back_btn.pack(side="left", padx=(0, 10))
            bind_tooltip(self.back_btn, lambda: tr("tip_logs_back", self.lang))

        self.title_lbl = ctk.CTkLabel(
            head,
            text=tr("logs_title", self.lang),
            text_color="#e2e8f0",
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        self.title_lbl.pack(side="left")

        self.clear_btn = AnimatedButton(
            head,
            text=tr("logs_clear_btn", self.lang),
            width=96,
            height=28,
            corner_radius=8,
            fg_color="#1b202e",
            hover_color="#262e42",
            border_width=1,
            border_color="#2d3548",
            text_color="#94a3b8",
            font=ctk.CTkFont(size=11),
            command=self._clear_view,
        )
        self.clear_btn.pack(side="right")

        self.open_dir_btn = AnimatedButton(
            head,
            text=tr("logs_open_dir_btn", self.lang),
            width=126,
            height=28,
            corner_radius=8,
            fg_color="#1b202e",
            hover_color="#262e42",
            border_width=1,
            border_color="#2d3548",
            text_color="#cbd5e1",
            font=ctk.CTkFont(size=11),
            command=open_logs_folder,
        )
        self.open_dir_btn.pack(side="right", padx=(0, 6))

        self.copy_btn = AnimatedButton(
            head,
            text=tr("logs_copy_btn", self.lang),
            width=126,
            height=28,
            corner_radius=8,
            fg_color="#1d2638",
            hover_color="#26334d",
            border_width=1,
            border_color="#3b4c6b",
            text_color="#bae6fd",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._copy_logs,
        )
        self.copy_btn.pack(side="right", padx=(0, 6))

        vals = self._filter_labels()
        self.filter_seg = ctk.CTkSegmentedButton(
            head,
            values=vals,
            height=28,
            corner_radius=8,
            fg_color="#10131b",
            selected_color="#252d42",
            selected_hover_color="#2f3954",
            unselected_color="#10131b",
            unselected_hover_color="#191e2b",
            text_color="#cbd5e1",
            font=ctk.CTkFont(size=11),
            command=self._on_filter,
        )
        self.filter_seg.set(vals[0])
        self.filter_seg.pack(side="right", padx=(0, 10))

        self.path_lbl = ctk.CTkLabel(
            self,
            text=f"{tr('logs_file_prefix', self.lang)}  {log_file_path()}",
            text_color="#64748b",
            font=ctk.CTkFont(size=11),
            anchor="w",
        )
        self.path_lbl.pack(fill="x", padx=16, pady=(0, 6))

        self.textbox = ctk.CTkTextbox(
            self,
            fg_color="#0e1118",
            border_width=1,
            border_color="#222838",
            corner_radius=9,
            text_color="#cbd5e1",
            font=ctk.CTkFont(family="Consolas", size=11),
            wrap="word",
        )
        self.textbox.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        tb = self.textbox._textbox
        tb.tag_config("OK", foreground="#34d399")
        tb.tag_config("WARN", foreground="#fbbf24")
        tb.tag_config("ERROR", foreground="#f87171")
        tb.tag_config("INFO", foreground="#94a3b8")
        self.textbox.configure(state="disabled")

    def apply_language(self, lang: str) -> None:
        self.lang = lang
        self._suppress = True
        try:
            self.title_lbl.configure(text=tr("logs_title", lang))
            self.copy_btn.configure(text=tr("logs_copy_btn", lang))
            self.open_dir_btn.configure(text=tr("logs_open_dir_btn", lang))
            self.clear_btn.configure(text=tr("logs_clear_btn", lang))
            self.path_lbl.configure(text=f"{tr('logs_file_prefix', lang)}  {log_file_path()}")
            vals = self._filter_labels()
            self.filter_seg.configure(values=vals)
            self.filter_seg.set(vals[1 if self._errors_only else 0])
        finally:
            self._suppress = False
        self.refresh_if_needed(force=True)

    def _on_filter(self, val: str) -> None:
        if self._suppress:
            return
        vals = self._filter_labels()
        self._errors_only = val == vals[1]
        self.refresh_if_needed(force=True)

    def _clear_view(self) -> None:
        clear_memory()
        self.refresh_if_needed(force=True)

    def _copy_logs(self) -> None:
        txt = format_text(errors_only=self._errors_only)
        self.clipboard_clear()
        self.clipboard_append(txt or "(empty)")
        self.copy_btn.configure(text=tr("logs_copied_btn", self.lang))
        self.after(1300, lambda: self.copy_btn.configure(text=tr("logs_copy_btn", self.lang)))

    def refresh_if_needed(self, force: bool = False) -> None:
        seq = current_seq()
        if not force and seq == self._rendered_seq:
            return
        self._rendered_seq = seq
        items = get_entries(errors_only=self._errors_only)
        self.textbox.configure(state="normal")
        tb = self.textbox._textbox
        tb.delete("1.0", "end")
        if not items:
            tb.insert("end", tr("logs_empty", self.lang), ("INFO",))
        else:
            for item in items:
                lvl = item["level"]
                tag = lvl if lvl in ("OK", "WARN", "ERROR") else "INFO"
                tb.insert("end", item["line"] + "\n", (tag,))
            tb.see("end")
        self.textbox.configure(state="disabled")
