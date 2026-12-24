"""
ui.py — графический интерфейс (CustomTkinter) + интеграция с локальным мостом Firefox (v1.7).

Окно построено на современной тёмной графитовой палитре с интерактивными сплиттерами разделов,
премиальными векторными контролами, предпросмотром обложки трека по разовому клику,
горизонтальными временными разделами, разделом «Гайд» и защитой файлов от блокировки в плеере.
"""
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

import customtkinter as ctk
from mutagen import File as MutagenFile
from PIL import Image

from . import audio_analysis, blacklist, config, db, downloader, icons, library, logger, updater
from .bridge import BridgeServer
from .config import APP_NAME, APP_VERSION, BRIDGE_PORT
from .cover_viewer import CoverLightbox, load_cover_pil
from .embers import EmberProgressBar
from .fx import (
    SKY_BTN_BORDER,
    SKY_BTN_FG,
    SKY_BTN_HOVER,
    SKY_BTN_HOVER_BORDER,
    SKY_BTN_TEXT,
    AnimatedButton,
    BlueRefreshButton,
    SkySparkleButton,
    SplitterBar,
    bind_tooltip,
    enable_smooth_window_resize,
    flush_ctk_redraw_batch,
    freeze_window_redraw,
    install_ctk_smooth_resize_scheduler,
    install_win32_resize_coalescer,
    is_ctk_resize_active,
    lerp_color,
    play_close_sparkles,
    set_ctk_resize_active,
    uninstall_win32_resize_coalescer,
)
from .guide import GuidePage
from .i18n import (
    audio_format_labels,
    hist_col_titles,
    hist_sort_presets,
    history_status_map,
    tr,
    track_col_titles,
    track_sort_presets,
    yt_cookies_labels,
)
from .logger import LogViewerPage
from .notes import DJNotesPanel, save_notes_data
from .player import MiniPlayerBar, _same_or_inside

# Современная тёмная графитовая палитра
WIN_BG = "#0f1117"
CARD_BG = "#161922"
CARD_BORDER = "#262b38"
INPUT_BG = "#11141c"
INPUT_BORDER = "#2b3142"
BTN_BG = "#222736"
BTN_HOVER = "#2c3347"
BTN_BORDER = "#30384d"
ACCENT = "#ff5500"
ACCENT_HOVER = "#ff6a1f"
FG = "#f1f5f9"
MUTED = "#94a3b8"
ROW_SEL = "#242c40"
ROW_HOVER = "#1b2131"
ROW_ODD = "#161922"
ROW_EVEN = "#181c27"
CHECKED_ROW_BG = "#1d2538"
GROUP_ROW_BG = "#1b2335"
GROUP_ROW_FG = "#7dd3fc"
HEAD_BG = "#1c202c"

# Цветовые акценты кнопок папки и YT .WAV / Обновить
FOLDER_BTN_BG = "#12352e"
FOLDER_BTN_HOVER = "#1b4d43"
FOLDER_BTN_BORDER = "#10b981"
FOLDER_BTN_BORDER_HI = "#6ee7b7"
FOLDER_BTN_TEXT = "#6ee7b7"

WAV_BTN_BG = SKY_BTN_FG
WAV_BTN_HOVER = SKY_BTN_HOVER
WAV_BTN_BORDER = SKY_BTN_BORDER
WAV_BTN_TEXT = SKY_BTN_TEXT

HISTORY_STATUS_COLORS = {
    "ok": None,
    "ok_yt": "#60a5fa",
    "ok_alt": "#38bdf8",
    "ok_direct_yt": "#34d399",
    "ok_sc_fb": "#60a5fa",
    "drm": "#fbbf24",
    "error": "#f87171",
}

_GROUP_PREFIX = "__grp__:"
_FALLBACK_BRIDGE_SAVE_LOCK = threading.Lock()
_DEFAULT_LAYOUT = {
    "folders_w": 236,
    "actions_w": 176,
    "notes_w": 328,
    "cover_h": 254,
    "player_h": 58,
    "hero_extra": 0,
    "lib_box_h": 172,
    "sel_box_h": 276,
}


def set_window_icon(window) -> None:
    """Ставит нашу иконку на окно (если файл icon.ico есть рядом с программой)."""
    ico = config.resource("icon.ico")
    if ico.exists():
        try:
            window.iconbitmap(str(ico))
        except tk.TclError:
            pass


def reveal_path_in_explorer(target: Path) -> bool:
    """
    Надёжно открывает Проводник Windows и выделяет конкретный файл внутри его папки
    через нативный Win32 Shell API (`SHOpenFolderAndSelectItems`), исключая баги кавычек explorer.exe.
    """
    p = Path(os.path.abspath(str(target)))
    if sys.platform != "win32":
        return False

    if p.is_file():
        try:
            shell32 = ctypes.windll.shell32
            ole32 = ctypes.windll.ole32
            ole32.CoInitialize(None)
            shell32.ILCreateFromPathW.argtypes = [wt.LPCWSTR]
            shell32.ILCreateFromPathW.restype = ctypes.c_void_p
            shell32.SHOpenFolderAndSelectItems.argtypes = [
                ctypes.c_void_p,
                wt.UINT,
                ctypes.c_void_p,
                wt.DWORD,
            ]
            shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long
            shell32.ILFree.argtypes = [ctypes.c_void_p]
            shell32.ILFree.restype = None

            pidl = shell32.ILCreateFromPathW(str(p))
            if pidl:
                try:
                    hr = shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0)
                    if hr == 0:
                        return True
                finally:
                    shell32.ILFree(pidl)
        except Exception:
            pass

        # Запасной вызов строкой без list2cmdline, чтобы explorer не склеил кавычку перед /select
        try:
            subprocess.Popen(f'explorer.exe /select,"{p}"')
            return True
        except OSError:
            pass

    folder = p if p.is_dir() else p.parent
    if folder.is_dir():
        try:
            os.startfile(str(folder))
            return True
        except OSError:
            return False
    return False


def setup_tree_style() -> None:
    """Перекрашивает таблицы ttk.Treeview под графитовую тему и настраивает стиль премиальных чекбоксов."""
    style = ttk.Style()
    style.theme_use("clam")
    style.configure(
        "Treeview",
        background=CARD_BG,
        fieldbackground=CARD_BG,
        foreground=FG,
        rowheight=36,
        borderwidth=0,
        relief="flat",
        font=("Segoe UI", 10),
    )
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.map("Treeview", background=[("selected", ROW_SEL)], foreground=[("selected", "#ffffff")])
    style.configure(
        "Treeview.Heading",
        background=HEAD_BG,
        foreground=MUTED,
        relief="flat",
        borderwidth=0,
        padding=(8, 6),
        font=("Segoe UI", 9, "bold"),
    )
    style.map("Treeview.Heading", background=[("active", BTN_BG)], foreground=[("active", FG)])

    # Стиль таблиц с графическими чекбоксами в колонке #0 (без древовидного отступа)
    style.configure(
        "Check.Treeview",
        background=CARD_BG,
        fieldbackground=CARD_BG,
        foreground=FG,
        rowheight=36,
        indent=0,
        padding=(7, 0, 0, 0),
        borderwidth=0,
        relief="flat",
        font=("Segoe UI", 10),
    )
    style.layout("Check.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.map("Check.Treeview", background=[("selected", ROW_SEL)], foreground=[("selected", "#ffffff")])
    style.configure(
        "Check.Treeview.Heading",
        background=HEAD_BG,
        foreground=MUTED,
        relief="flat",
        borderwidth=0,
        padding=(6, 6),
        font=("Segoe UI", 9, "bold"),
    )
    style.map("Check.Treeview.Heading", background=[("active", BTN_BG)], foreground=[("active", FG)])


def make_tree(parent, *, xscroll: bool = False, **kw) -> ttk.Treeview:
    """
    Создаёт таблицу с вертикальным скроллбаром и (при `xscroll=True`) автоматическим
    нижним горизонтальным ползунком, который появляется, когда не помещаются все столбцы.
    """
    holder = ctk.CTkFrame(parent, fg_color="transparent")
    holder.grid_rowconfigure(0, weight=1)
    holder.grid_columnconfigure(0, weight=1)

    tree = ttk.Treeview(holder, **kw)
    vsb = ctk.CTkScrollbar(
        holder,
        orientation="vertical",
        command=tree.yview,
        fg_color="transparent",
        button_color=BTN_BG,
        button_hover_color=BTN_HOVER,
    )
    tree.configure(yscrollcommand=vsb.set)
    tree.grid(row=0, column=0, sticky="nsew")
    vsb.grid(row=0, column=1, sticky="ns", padx=(2, 0))

    hsb = None
    _sync_hsb_fn = lambda force=False: None
    if xscroll:
        hsb = ctk.CTkScrollbar(
            holder,
            orientation="horizontal",
            height=13,
            command=tree.xview,
            fg_color="#121620",
            button_color="#2a3347",
            button_hover_color="#38bdf8",
        )
        x_state: dict = {"need": False, "job": None}

        def _sync_hsb_visibility(force: bool = False) -> None:
            x_state["job"] = None
            try:
                if not holder.winfo_exists():
                    return
                if not force and is_ctk_resize_active():
                    if x_state["job"] is None:
                        x_state["job"] = holder.after(32, _sync_hsb_visibility)
                    return
                need = bool(x_state["need"])
                mapped = bool(hsb.winfo_manager())
                if need and not mapped:
                    hsb.grid(row=1, column=0, sticky="ew", pady=(3, 0))
                elif not need and mapped:
                    hsb.grid_remove()
            except tk.TclError:
                pass

        def _on_xscroll(first: str, last: str) -> None:
            hsb.set(first, last)
            try:
                x_state["need"] = (float(first) > 0.002) or (float(last) < 0.998)
                if is_ctk_resize_active():
                    # Коалесцируем переключение grid для горизонтального скроллбара во время активного ресайза
                    if x_state["job"] is None:
                        x_state["job"] = holder.after(32, _sync_hsb_visibility)
                    return
                _sync_hsb_visibility(force=True)
            except (ValueError, tk.TclError):
                pass

        _sync_hsb_fn = _sync_hsb_visibility
        tree.configure(xscrollcommand=_on_xscroll)

    tree.holder = holder
    tree.hsb = hsb
    tree._sync_hsb_visibility = _sync_hsb_fn
    return tree


class ModernContextMenu(ctk.CTkToplevel):
    """Современное всплывающее контекстное меню ПКМ на тёмной палитре."""

    def __init__(self, master: tk.Misc):
        super().__init__(master, fg_color="#1a1f2b")
        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self._items: list[dict | None] = []
        self._container = ctk.CTkFrame(
            self,
            fg_color="#1a1f2b",
            border_width=1,
            border_color="#323a4f",
            corner_radius=10,
        )
        self._container.pack(fill="both", expand=True)
        self.bind("<Escape>", lambda _e: self.hide())
        self.bind("<FocusOut>", self._on_focus_out)

    def set_items(self, items: list[dict | None]) -> None:
        self._items = items
        for ch in list(self._container.winfo_children()):
            ch.destroy()

        for entry in items:
            if entry is None:
                sep = ctk.CTkFrame(self._container, fg_color="#2a3042", height=1)
                sep.pack(fill="x", padx=8, pady=4)
                continue
            fg = entry.get("fg") or "transparent"
            hov = entry.get("hover") or BTN_HOVER
            txt_col = entry.get("text_color") or FG
            border_w = 1 if entry.get("border") else 0
            border_c = entry.get("border") or "#1a1f2b"
            cmd = entry["command"]

            btn = ctk.CTkButton(
                self._container,
                text=entry["label"],
                anchor="w",
                width=214,
                height=30,
                corner_radius=7,
                fg_color=fg,
                hover_color=hov,
                border_width=border_w,
                border_color=border_c,
                text_color=txt_col,
                font=ctk.CTkFont(size=12, weight="bold" if entry.get("bold") else "normal"),
                command=lambda c=cmd: self._run(c),
            )
            btn.pack(fill="x", padx=6, pady=2)

    def _run(self, cmd) -> None:
        self.hide()
        try:
            cmd()
        except Exception:
            pass

    def _on_focus_out(self, _e=None) -> None:
        self.after(60, self._check_hide)

    def _check_hide(self) -> None:
        try:
            f = self.focus_get()
            if f is None or not str(f).startswith(str(self)):
                self.hide()
        except tk.TclError:
            self.hide()

    def popup(self, x_root: int, y_root: int) -> None:
        self.update_idletasks()
        w = max(226, self._container.winfo_reqwidth())
        h = max(40, self._container.winfo_reqheight())
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        px = min(x_root, max(8, sw - w - 12))
        py = min(y_root, max(8, sh - h - 12))
        self.geometry(f"{w}x{h}+{px}+{py}")
        self.deiconify()
        self.lift()
        try:
            self.focus_force()
        except tk.TclError:
            pass

    def hide(self) -> None:
        try:
            self.withdraw()
        except tk.TclError:
            pass


class FolderPicker(ctk.CTkToplevel):
    """Окно выбора папки внутри библиотеки (для команды «Переместить»)."""

    def __init__(self, master, root: Path, title: str | None = None):
        super().__init__(master, fg_color=WIN_BG)
        dlg_title = title or tr("picker_default_title")
        self.title(dlg_title)
        self.geometry("400x480")
        self.transient(master)
        self.result: Path | None = None

        ctk.CTkLabel(
            self,
            text=dlg_title,
            text_color=FG,
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(pady=(14, 8))

        card = ctk.CTkFrame(
            self,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
        )
        card.pack(fill="both", expand=True, padx=14, pady=(0, 10))
        self.tree = make_tree(card, show="tree", selectmode="browse")
        self.tree.holder.pack(fill="both", expand=True, padx=8, pady=8)
        self._fill("", root, True)
        self.tree.selection_set(str(root))

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(pady=(0, 14))
        ctk.CTkButton(
            row,
            text=tr("picker_choose"),
            width=120,
            height=34,
            corner_radius=8,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color="#ffffff",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._ok,
        ).pack(side="left", padx=6)
        ctk.CTkButton(
            row,
            text=tr("picker_cancel"),
            width=120,
            height=34,
            corner_radius=8,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            command=self.destroy,
        ).pack(side="left", padx=6)

        self.tree.bind("<Double-1>", lambda _e: self._ok())
        self.after(150, self._grab)
        self.after(250, lambda: set_window_icon(self))

    def _grab(self):
        try:
            self.grab_set()
            self.focus_force()
        except tk.TclError:
            pass

    def _fill(self, parent, path: Path, is_root=False):
        iid = str(path)
        self.tree.insert(
            parent,
            "end",
            iid=iid,
            open=True,
            text=("🏠 " if is_root else "📁 ") + path.name,
        )
        for sub in library.subfolders(path):
            self._fill(iid, sub)

    def _ok(self):
        sel = self.tree.selection()
        if sel:
            self.result = Path(sel[0])
            self.destroy()


class BpmKeyDialog(ctk.CTkToplevel):
    """
    Диалог анализа и ручного переопределения BPM и тональности (Camelot / классические ноты).
    Поддерживает одиночный трек (с кнопками ÷2 / -1 / +1 / ×2 и авто-пересчётом DSP)
    и пакетный режим для нескольких выбранных треков.
    """

    def __init__(
        self,
        master,
        tracks: list[Path],
        initial_bpm: str = "",
        initial_key: str = "",
        lang: str = "ru",
    ):
        super().__init__(master, fg_color=WIN_BG)
        self.tracks = list(tracks)
        self.lang = lang
        self.result: dict | None = None
        self._analyzing = False
        self._is_batch = len(self.tracks) > 1

        self.title(tr("bpm_dlg_title", lang))
        dlg_w = 468
        dlg_h = 376 if self._is_batch else 348
        self.resizable(False, False)
        self.transient(master)

        # Центрирование окна диалога относительно главного окна
        try:
            mx = master.winfo_rootx() + (master.winfo_width() - dlg_w) // 2
            my = master.winfo_rooty() + (master.winfo_height() - dlg_h) // 2
            self.geometry(f"{dlg_w}x{dlg_h}+{max(24, mx)}+{max(24, my)}")
        except tk.TclError:
            self.geometry(f"{dlg_w}x{dlg_h}")

        ctk.CTkLabel(
            self,
            text=tr("bpm_dlg_title", lang),
            text_color=FG,
            font=ctk.CTkFont(size=15, weight="bold"),
            anchor="w",
        ).pack(fill="x", padx=18, pady=(14, 2))

        if self._is_batch:
            sub_txt = tr("bpm_dlg_batch_sub", lang, count=len(self.tracks))
        else:
            raw_stem = self.tracks[0].stem if self.tracks else ""
            sub_txt = raw_stem if len(raw_stem) <= 58 else raw_stem[:57] + "…"
        ctk.CTkLabel(
            self,
            text=sub_txt,
            text_color="#94a3b8",
            font=ctk.CTkFont(size=12),
            anchor="w",
        ).pack(fill="x", padx=18, pady=(0, 10))

        # Кнопка автоматического пересчёта новым DSP-движком
        auto_lbl = (
            tr("bpm_dlg_auto_batch_btn", lang, count=len(self.tracks))
            if self._is_batch
            else tr("bpm_dlg_auto_btn", lang)
        )
        self.auto_btn = AnimatedButton(
            self,
            text=auto_lbl,
            height=36,
            corner_radius=10,
            fg_color=SKY_BTN_FG,
            hover_color=SKY_BTN_HOVER,
            border_width=1,
            border_color=SKY_BTN_BORDER,
            hover_border_color=SKY_BTN_HOVER_BORDER,
            text_color=SKY_BTN_TEXT,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._on_auto_click,
        )
        self.auto_btn.pack(fill="x", padx=18, pady=(0, 10))

        card = ctk.CTkFrame(
            self,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
        )
        card.pack(fill="both", expand=True, padx=18, pady=(0, 12))

        # Строка темпа (BPM) + быстрые DJ-кнопки ÷2, -1, +1, ×2
        ctk.CTkLabel(
            card,
            text=tr("bpm_dlg_lbl_bpm", lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
            anchor="w",
        ).pack(fill="x", padx=14, pady=(12, 4))

        bpm_row = ctk.CTkFrame(card, fg_color="transparent")
        bpm_row.pack(fill="x", padx=14, pady=(0, 10))

        self.bpm_entry = ctk.CTkEntry(
            bpm_row,
            width=102,
            height=34,
            corner_radius=8,
            fg_color=INPUT_BG,
            border_width=1,
            border_color=INPUT_BORDER,
            text_color=FG,
            placeholder_text="128",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.bpm_entry.pack(side="left", padx=(0, 8))
        if not self._is_batch and initial_bpm and initial_bpm != "—":
            self.bpm_entry.insert(0, str(initial_bpm).strip())

        self.btn_half = self._make_bpm_step_btn(bpm_row, "÷2", lambda: self._adjust_bpm(mult=0.5))
        self.btn_minus = self._make_bpm_step_btn(bpm_row, "−1", lambda: self._adjust_bpm(delta=-1.0))
        self.btn_plus = self._make_bpm_step_btn(bpm_row, "+1", lambda: self._adjust_bpm(delta=1.0))
        self.btn_double = self._make_bpm_step_btn(bpm_row, "×2", lambda: self._adjust_bpm(mult=2.0))

        # Строка тональности (все 24 значения Camelot · Note + ручной ввод)
        ctk.CTkLabel(
            card,
            text=tr("bpm_dlg_lbl_key", lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
            anchor="w",
        ).pack(fill="x", padx=14, pady=(0, 4))

        key_values = ["—"] + [f"{c} · {m}" for c, m in audio_analysis.all_camelot_keys()]
        self.key_combo = ctk.CTkComboBox(
            card,
            values=key_values,
            width=240,
            height=34,
            corner_radius=8,
            fg_color=INPUT_BG,
            border_width=1,
            border_color=INPUT_BORDER,
            button_color=BTN_BORDER,
            button_hover_color=BTN_HOVER,
            dropdown_fg_color=CARD_BG,
            dropdown_hover_color=ROW_SEL,
            dropdown_text_color=FG,
            text_color=FG,
            font=ctk.CTkFont(size=12, weight="bold"),
            dropdown_font=ctk.CTkFont(size=11),
        )
        self.key_combo.pack(anchor="w", padx=14, pady=(0, 8))

        if self._is_batch:
            self.key_combo.set("")
        else:
            init_k = (initial_key or "").strip()
            cam = audio_analysis.normalize_to_camelot(init_k) if init_k and init_k != "—" else ""
            if cam:
                mus = audio_analysis.format_key(cam, "musical")
                self.key_combo.set(f"{cam} · {mus}")
            elif init_k and init_k != "—":
                self.key_combo.set(init_k)
            else:
                self.key_combo.set("—")

        hint_text = tr("bpm_dlg_batch_hint", lang) if self._is_batch else ""
        self.exact_lbl = ctk.CTkLabel(
            card,
            text=hint_text,
            text_color="#7dd3fc" if not self._is_batch else "#94a3b8",
            font=ctk.CTkFont(size=11),
            anchor="w",
            justify="left",
            wraplength=dlg_w - 64,
        )
        self.exact_lbl.pack(fill="x", padx=14, pady=(0, 10))

        # Кнопки Сохранить / Отмена
        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=18, pady=(0, 14))

        ctk.CTkButton(
            btn_row,
            text=tr("picker_cancel", lang),
            width=116,
            height=34,
            corner_radius=8,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            font=ctk.CTkFont(size=12),
            command=self.destroy,
        ).pack(side="right", padx=(8, 0))

        ctk.CTkButton(
            btn_row,
            text=tr("bpm_dlg_save", lang),
            width=164,
            height=34,
            corner_radius=8,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color="#ffffff",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._save,
        ).pack(side="right")

        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Return>", lambda _e: self._save())
        self.after(120, self._grab)
        self.after(220, lambda: set_window_icon(self))

    def _make_bpm_step_btn(self, parent, text: str, cmd) -> ctk.CTkButton:
        btn = ctk.CTkButton(
            parent,
            text=text,
            width=46,
            height=34,
            corner_radius=8,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color="#e2e8f0",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=cmd,
        )
        btn.pack(side="left", padx=(0, 5))
        return btn

    def _grab(self) -> None:
        try:
            self.grab_set()
            self.focus_force()
            if not self._is_batch:
                self.bpm_entry.focus_set()
        except tk.TclError:
            pass

    def _adjust_bpm(self, *, mult: float = 1.0, delta: float = 0.0) -> None:
        raw = self.bpm_entry.get().strip().replace(",", ".")
        if not raw:
            if delta == 0.0:
                return
            cur = 128.0
        else:
            try:
                cur = float(raw)
            except ValueError:
                return
        nxt = max(30.0, min(300.0, cur * mult + delta))
        txt = str(int(round(nxt))) if abs(nxt - round(nxt)) < 0.05 else f"{nxt:.1f}".rstrip("0").rstrip(".")
        self.bpm_entry.delete(0, "end")
        self.bpm_entry.insert(0, txt)

    def _on_auto_click(self) -> None:
        if self._is_batch:
            self.result = {"mode": "auto_batch"}
            self.destroy()
            return
        if self._analyzing or not self.tracks:
            return
        self._analyzing = True
        self.auto_btn.configure(state="disabled", text=tr("bpm_dlg_analyzing", self.lang))
        target = self.tracks[0]

        def _worker():
            try:
                res = audio_analysis.analyze_bpm_and_key(target)
            except Exception as exc:
                res = {"error": str(exc)}
            try:
                self.after(0, lambda r=res: self._on_auto_done(r))
            except tk.TclError:
                pass

        threading.Thread(target=_worker, name="bpm-reanalyze", daemon=True).start()

    def _on_auto_done(self, res: dict) -> None:
        self._analyzing = False
        try:
            if not self.winfo_exists():
                return
            self.auto_btn.configure(state="normal", text=tr("bpm_dlg_auto_btn", self.lang))
            if res.get("error"):
                self.exact_lbl.configure(text=res["error"], text_color="#f87171")
                return
            bpm_i = int(res.get("bpm") or 0)
            bpm_ex = float(res.get("bpm_exact") or bpm_i)
            cam = str(res.get("camelot") or "")
            mus = str(res.get("musical_key") or "")
            if bpm_i > 0:
                self.bpm_entry.delete(0, "end")
                self.bpm_entry.insert(0, str(bpm_i))
            if cam:
                self.key_combo.set(f"{cam} · {mus}" if mus else cam)
            self.exact_lbl.configure(
                text=tr("bpm_dlg_exact_hint", self.lang, bpm=bpm_ex, cam=cam or "—", mus=mus or "—"),
                text_color="#7dd3fc",
            )
        except tk.TclError:
            pass

    def _save(self) -> None:
        raw_bpm = self.bpm_entry.get().strip()
        raw_key = self.key_combo.get().strip()
        if raw_bpm and raw_bpm not in ("—", "-"):
            try:
                bf = float(raw_bpm.replace(",", "."))
                if not (30.0 <= bf <= 300.0):
                    raise ValueError
            except ValueError:
                self.exact_lbl.configure(text=tr("bpm_invalid_value", self.lang), text_color="#f87171")
                return
        self.result = {"mode": "manual", "bpm": raw_bpm, "key": raw_key}
        self.destroy()


_URL_EXTRACT_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_GENERIC_MUSIC_WORDS = {
    "mix", "edit", "vip", "dub", "live", "club", "feat", "ft", "rmx", "wav", "mp3", "flac", "aiff", "set", "dj",
}


def _read_clipboard_text(widget: tk.Misc) -> str:
    """Надёжное чтение текста из буфера обмена (Tk clipboard + Win32 CF_UNICODETEXT)."""
    try:
        val = widget.clipboard_get()
        if val:
            return str(val)
    except tk.TclError:
        pass

    if sys.platform == "win32":
        try:
            u32 = ctypes.windll.user32
            k32 = ctypes.windll.kernel32
            u32.OpenClipboard.argtypes = [wt.HWND]
            u32.OpenClipboard.restype = wt.BOOL
            u32.GetClipboardData.argtypes = [wt.UINT]
            u32.GetClipboardData.restype = ctypes.c_void_p
            u32.CloseClipboard.argtypes = []
            u32.CloseClipboard.restype = wt.BOOL
            k32.GlobalLock.argtypes = [ctypes.c_void_p]
            k32.GlobalLock.restype = ctypes.c_void_p
            k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            k32.GlobalUnlock.restype = wt.BOOL

            if u32.OpenClipboard(None):
                try:
                    handle = u32.GetClipboardData(13)  # CF_UNICODETEXT
                    if handle:
                        ptr = k32.GlobalLock(handle)
                        if ptr:
                            try:
                                return ctypes.wstring_at(ptr)
                            finally:
                                k32.GlobalUnlock(handle)
                finally:
                    u32.CloseClipboard()
        except Exception:
            pass
    return ""


def _extract_best_paste_text(raw: str) -> str:
    """Извлекает чистую ссылку из текста «Поделиться» с описанием."""
    txt = (raw or "").strip()
    if not txt:
        return ""
    urls = [u.rstrip(").,;!]") for u in _URL_EXTRACT_RE.findall(txt)]
    for u in urls:
        if downloader.is_valid_url(u):
            return u
    if urls:
        return urls[0]
    return txt.splitlines()[0].strip()


class PlaylistPickerDialog(ctk.CTkToplevel):
    """Модальное окно выбора треков из плейлиста YouTube или сета SoundCloud с премиальными чекбоксами."""

    def __init__(self, master, playlist_data: dict, default_format: str = "mp3", lang: str = "ru"):
        super().__init__(master, fg_color=WIN_BG)
        self.lang = lang
        self._chk_imgs = icons.get_checkbox_images(self)
        pl_title = str(playlist_data.get("title") or "Playlist")
        self.entries: list[dict] = list(playlist_data.get("entries") or [])
        self.playlist_title: str = pl_title
        self.save_in_subdir: bool = True
        self.selected_urls: list[str] = []
        self.chosen_format: str = config.normalize_audio_format(default_format)

        dlg_title = tr("pl_dlg_title", lang, title=pl_title[:60])
        self.title(dlg_title)
        self.geometry("680x520")
        self.minsize(560, 400)
        self.transient(master)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(14, 8))

        ctk.CTkLabel(
            head,
            text=dlg_title,
            text_color=FG,
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        fmt_pairs = audio_format_labels(lang)
        self._fmt_pairs = fmt_pairs
        self.fmt_menu = ctk.CTkOptionMenu(
            head,
            values=[lbl for _, lbl in fmt_pairs],
            width=98,
            height=28,
            corner_radius=8,
            fg_color=BTN_BG,
            button_color=BTN_BORDER,
            button_hover_color=BTN_HOVER,
            dropdown_fg_color=CARD_BG,
            dropdown_hover_color=ROW_SEL,
            dropdown_text_color=FG,
            text_color=FG,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_fmt_change,
        )
        cur_lbl = next((lbl for code, lbl in fmt_pairs if code == self.chosen_format), fmt_pairs[0][1])
        self.fmt_menu.set(cur_lbl)
        self.fmt_menu.pack(side="right")

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=(0, 6))

        ctk.CTkButton(
            bar,
            text=tr("pl_select_all", lang),
            width=116,
            height=26,
            corner_radius=7,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            font=ctk.CTkFont(size=11),
            command=lambda: self._set_all(True),
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            bar,
            text=tr("pl_select_none", lang),
            width=112,
            height=26,
            corner_radius=7,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=MUTED,
            font=ctk.CTkFont(size=11),
            command=lambda: self._set_all(False),
        ).pack(side="left")

        card = ctk.CTkFrame(
            self,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
        )
        card.pack(fill="both", expand=True, padx=16, pady=(0, 10))

        self.tree = make_tree(
            card,
            style="Check.Treeview",
            columns=("num", "title", "dur"),
            show="tree headings",
            selectmode="browse",
        )
        self.tree.heading("#0", image=self._chk_imgs["hdr_on"], anchor="center", command=self._toggle_all)
        self.tree.heading("num", text=tr("pl_col_num", lang), anchor="center")
        self.tree.heading("title", text=tr("pl_col_title", lang), anchor="w")
        self.tree.heading("dur", text=tr("pl_col_dur", lang), anchor="center")

        self.tree.column("#0", width=38, minwidth=36, stretch=False, anchor="w")
        self.tree.column("num", width=42, stretch=False, anchor="center")
        self.tree.column("title", width=460, anchor="w")
        self.tree.column("dur", width=68, stretch=False, anchor="center")
        self.tree.holder.pack(fill="both", expand=True, padx=8, pady=8)

        self._checked: set[str] = set()
        for idx, item in enumerate(self.entries, 1):
            iid = str(idx - 1)
            self._checked.add(iid)
            dur = float(item.get("duration") or 0)
            dur_str = f"{int(dur // 60):02d}:{int(dur % 60):02d}" if dur > 0 else "—"
            art = (item.get("artist") or "").strip()
            tit = (item.get("title") or "").strip()
            disp = f"{art} — {tit}" if art else tit
            self.tree.insert(
                "",
                "end",
                iid=iid,
                image=self._chk_imgs["on"],
                values=(idx, disp, dur_str),
            )

        self.tree.bind("<ButtonRelease-1>", self._on_row_click)

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=16, pady=(0, 14))

        self.subdir_var = tk.BooleanVar(value=True)
        self.subdir_chk = ctk.CTkCheckBox(
            foot,
            text=tr("pl_subdir_chk", lang),
            variable=self.subdir_var,
            onvalue=True,
            offvalue=False,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=5,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            border_color=BTN_BORDER,
            text_color=FG,
            font=ctk.CTkFont(size=12),
        )
        self.subdir_chk.pack(side="left", pady=4)

        self.dl_btn = ctk.CTkButton(
            foot,
            text=tr("pl_download_btn", lang, count=len(self._checked)),
            height=36,
            corner_radius=9,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color="#ffffff",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._confirm,
        )
        self.dl_btn.pack(side="right")

        ctk.CTkButton(
            foot,
            text=tr("picker_cancel", lang),
            width=106,
            height=36,
            corner_radius=9,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            command=self.destroy,
        ).pack(side="right", padx=(0, 8))

        self.after(120, self._grab)
        self.after(200, lambda: set_window_icon(self))

    def _grab(self):
        try:
            self.grab_set()
            self.focus_force()
        except tk.TclError:
            pass

    def _on_fmt_change(self, choice: str) -> None:
        for code, lbl in self._fmt_pairs:
            if lbl == choice:
                self.chosen_format = code
                break

    def _on_row_click(self, e) -> None:
        if self.tree.identify_region(e.x, e.y) not in ("tree", "cell"):
            return
        iid = self.tree.identify_row(e.y)
        if not iid:
            return
        if iid in self._checked:
            self._checked.discard(iid)
        else:
            self._checked.add(iid)
        self.tree.item(iid, image=self._chk_imgs["on" if iid in self._checked else "off"])
        all_on = len(self._checked) == len(self.entries) and len(self.entries) > 0
        self.tree.heading("#0", image=self._chk_imgs["hdr_on" if all_on else "hdr_off"])
        self._sync_btn()

    def _toggle_all(self) -> None:
        self._set_all(len(self._checked) < len(self.entries))

    def _set_all(self, check: bool) -> None:
        self._checked = {str(i) for i in range(len(self.entries))} if check else set()
        img = self._chk_imgs["on" if check else "off"]
        for iid in self.tree.get_children():
            self.tree.item(iid, image=img)
        self.tree.heading("#0", image=self._chk_imgs["hdr_on" if check else "hdr_off"])
        self._sync_btn()

    def _sync_btn(self) -> None:
        n = len(self._checked)
        self.dl_btn.configure(
            text=tr("pl_download_btn", self.lang, count=n),
            state="normal" if n > 0 else "disabled",
        )

    def _confirm(self) -> None:
        self.save_in_subdir = bool(self.subdir_var.get())
        ordered = sorted(int(i) for i in self._checked)
        self.selected_urls = [self.entries[i]["url"] for i in ordered if 0 <= i < len(self.entries)]
        self.destroy()


class App(ctk.CTk):
    """Главное окно приложения SC Downloader."""

    TRACKS_MIN_TOTAL_W = 716
    TRACKS_FIXED_COLS_W = 486  # #0 (38) + bpm (54) + key (68) + dur (58) + bitrate (84) + size (56) + date (128)
    MIN_FOLDERS_W = 170
    MAX_FOLDERS_W = 540
    MIN_ACTIONS_W = 148
    MAX_ACTIONS_W = 310
    MIN_TRACKS_PANEL_W = 220
    MIN_COVER_H = 168
    MAX_COVER_H = 560
    MIN_LIB_BOX_H = 148
    MAX_LIB_BOX_H = 310
    MIN_SEL_BOX_H = 98
    MAX_SEL_BOX_H = 430
    ACTIONS_SPLITTERS_H = 18
    LIB_SPLITTERS_W = 20
    NOTES_SPLITTER_W = 12

    def __init__(self):
        # Устанавливаем пакетный планировщик CustomTkinter до создания каких-либо виджетов
        install_ctk_smooth_resize_scheduler(None)
        super().__init__(fg_color=WIN_BG)
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title(APP_NAME)
        self.geometry("1280x800")
        self.minsize(1000, 620)
        set_window_icon(self)

        db.init()
        downloader.warmup()
        self.lang = config.get_lang()
        self.root_dir = config.get_music_root()
        self.current = self.root_dir
        self.sync_mode = config.get_sync_mode()
        self.sync_folder = config.get_sync_folder()
        self.yt_cookies_mode = config.get_yt_cookies_browser()
        self.subscriber_hq = config.get_subscriber_hq()
        self.audio_format = config.get_audio_format()
        self.bpm_key_enabled = config.get_bpm_key_enabled()
        self.key_notation = config.get_key_notation()
        self.blacklist_items = config.get_metadata_blacklist()
        self.notes_open = config.get_notes_panel_open()
        self.player_visible = config.get_player_visible()
        self._layout = {**_DEFAULT_LAYOUT, **config.get_layout_sizes()}
        self._applied_layout = dict(self._layout)

        self._logo_ctk = None
        self._chk_imgs = icons.get_checkbox_images(self)
        self._cover_master_cache: dict[tuple[str, int], Image.Image] = {}
        self._cover_cache: dict[tuple[str, int, int], ctk.CTkImage] = {}
        self._cover_track_path: Path | None = None
        self._last_cover_px: int = 0
        self._tracks_narrow_mode: bool | None = None
        self._tracks_cfg_job: str | None = None
        self._pending_tracks_avail: int = 0
        self._t_head_mode: int | None = None
        self._t_head_job: str | None = None
        self._t_head_state: tuple | None = None

        self.jobs: queue.Queue = queue.Queue()
        self.events: queue.Queue = queue.Queue()
        self._bridge_save_lock = threading.Lock()

        # Состояние интерфейса, ресайза, анимаций и обновлений
        self._active_tab = "lib"
        self._prev_tab_before_logs = "lib"
        self._status_is_default = True
        self._hist_info_is_default = True
        self._suppress_lang_cb = False
        self._suppress_yt_cb = False
        self._suppress_fmt_cb = False
        self._suppress_sort_cb = False
        self._closing = False

        self._last_size = (1280, 800)
        self._is_resizing = False
        self._is_dragging_splitter = False
        self._resize_done_after: str | None = None
        self._notes_clip_applied = bool(self.notes_open)
        self._player_clip_applied = bool(self.player_visible)
        self._known_overhead_h: int | None = None

        self._update_info: dict = {}
        self._checking_update = False
        self._installing_update = False
        self._loading_playlist = False

        # По умолчанию сортируем треки по дате (новые сверху), чтобы сразу отображались разделы времени
        self.checked_tracks: set[str] = set()
        self.track_sort_col = "date"
        self.track_sort_desc = True
        self._tracks_items: list[dict] = []
        self._hover_track_iid: str | None = None
        self._track_anchor_iid: str | None = None
        self._hist_anchor_iid: str | None = None
        self._last_downloaded_path: Path | None = None
        self._highlight_after: str | None = None
        self._track_search_query = ""
        self._sel_had_items = False

        self.checked_hist: set[str] = set()
        self.hist_sort_col = "date"
        self.hist_sort_desc = True
        self._hist_items: list = []

        self._folder_pulse_after: str | None = None
        self._folder_pulse_phase = 0.0
        self._folder_boost_ticks = 0
        self._poll_after: str | None = None
        self._ctx_menu: ModernContextMenu | None = None
        self._ctx_kind: str = "track"
        self._dirty_lang_tabs: set[str] = set()
        self._lang_warm_after: str | None = None

        setup_tree_style()

        # Локальный HTTP-мост для браузерных расширений (Firefox / Chrome)
        self.bridge = BridgeServer(
            on_download=self.download_from_bridge,
            get_folder_name=lambda: self._target_download_dir().name,
            get_sync_state=self.get_sync_state,
            on_set_sync=self.apply_sync_from_bridge,
            on_pick_folder=self.pick_folder_from_bridge,
            on_save_file=self.save_file_from_bridge,
        )
        self.bridge_online = self.bridge.start()
        logger.install_exception_hooks(self)
        logger.info(
            f"{APP_NAME} v{APP_VERSION} started (bridge :{BRIDGE_PORT}={'online' if self.bridge_online else 'offline'})",
            tag="APP",
        )

        self._build_header()
        self._build_hero_card()
        self._build_nav_and_workspace()
        self._bind_clipboard_shortcuts()

        # Регистрируем автоматическое снятие блокировки файла в плеере перед перезаписью загрузчиком
        downloader.register_file_unlock_hook(self._unlock_file_for_downloader)

        # Примечание: эффекты сворачивания окна убраны — работает 100% классическое системное поведение Windows.
        self.bind("<Configure>", self._on_window_configure)
        self.bind("<ButtonPress-1>", self._on_global_click, add="+")
        self.refresh()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        threading.Thread(target=self._worker, daemon=True).start()
        self._poll_after = self.after(100, self._poll)
        self.after_idle(self._post_init_layout)
        self.after(90, self._apply_win32_clip_styles)
        self.after(320, self._start_folder_pulse)
        self.after(700, lambda: self.check_updates_async(manual=False))

    def _post_init_layout(self) -> None:
        if self._closing:
            return
        try:
            self.update_idletasks()
        except tk.TclError:
            pass
        self._clamp_layout_to_window()
        self._sync_t_head_layout()
        self._sync_sel_actions_scroll()

    def _apply_win32_clip_styles(self) -> None:
        """
        Включает `WS_CLIPCHILDREN` только на основных крупных контейнерах окна
        (без лишних клиппированных HWND и без `WS_CLIPSIBLINGS`) и подключает
        Win32-коалесцер перерисовки для плавного ресайза окна.
        """
        for w in (
            self,
            getattr(self, "main_split", None),
            getattr(self, "workspace", None),
            getattr(self, "notes_panel", None),
            getattr(self, "tracks_card", None),
        ):
            if w is not None:
                enable_smooth_window_resize(w)
        install_win32_resize_coalescer(self)

    def _on_splitter_drag_start(self) -> None:
        self._is_dragging_splitter = True
        set_ctk_resize_active(True)

    def _on_splitter_drag_end(self, key: str) -> None:
        self._is_dragging_splitter = False
        config.set_layout_size(key, int(self._layout[key]))
        if key == "notes_w":
            self.notes_panel.set_panel_width(int(self._applied_layout.get("notes_w", self._layout["notes_w"])), finalize=True)
        elif key in ("folders_w", "cover_h"):
            self._refresh_cover_image_size(fast=False)
        elif key == "actions_w":
            cur_w = int(self._applied_layout.get("actions_w", self._layout["actions_w"]))
            self.act_sel_badge.configure(wraplength=max(110, cur_w - 20))
            self._sync_sel_actions_scroll()
        elif key in ("lib_box_h", "sel_box_h"):
            self._sync_sel_actions_scroll()
        self._sync_t_head_layout()
        self._apply_tracks_tree_columns(force=True)
        try:
            self.tracks._sync_hsb_visibility(force=True)
        except Exception:
            pass
        set_ctk_resize_active(False)
        flush_ctk_redraw_batch()

    def _unlock_file_for_downloader(self, target_path: Path) -> None:
        """Потокобезопасно освобождает аудиофайл в плеере, если загрузчик собирается перезаписать его."""
        cur = self.player_bar.engine.current_path
        if cur is not None and _same_or_inside(cur, target_path):
            self.player_bar.engine.unload()
            self.events.put(("player_auto_unloaded",))

    @staticmethod
    def _is_group_row(iid: str) -> bool:
        return str(iid).startswith(_GROUP_PREFIX)

    def _data_children(self, tree: ttk.Treeview) -> list[str]:
        return [iid for iid in tree.get_children() if not self._is_group_row(iid)]

    @staticmethod
    def _is_check_col_event(tree: ttk.Treeview, e) -> bool:
        return tree.identify_column(e.x) == "#0" and tree.identify_region(e.x, e.y) in ("tree", "cell")

    # ════════════════════════════════════════════════════════════ сборка интерфейса
    def _build_header(self):
        """Верхняя панель: логотип, версия, кнопка «Обновить» с небесными искорками, мост Firefox и RU/EN."""
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        self._hdr_frame = hdr
        hdr.pack(fill="x", padx=18, pady=(12, 8))

        left = ctk.CTkFrame(hdr, fg_color="transparent")
        left.pack(side="left")

        logo_path = config.resource("logo.png")
        if logo_path.is_file():
            try:
                pil_logo = Image.open(logo_path).convert("RGBA")
                self._logo_ctk = ctk.CTkImage(light_image=pil_logo, dark_image=pil_logo, size=(28, 28))
                ctk.CTkLabel(left, image=self._logo_ctk, text="").pack(side="left", padx=(0, 8))
            except Exception:
                self._logo_ctk = None

        ctk.CTkLabel(
            left,
            text=APP_NAME,
            text_color=FG,
            font=ctk.CTkFont(family="Segoe UI", size=16, weight="bold"),
        ).pack(side="left")

        badge = ctk.CTkFrame(
            left,
            fg_color=BTN_BG,
            border_width=1,
            border_color=BTN_BORDER,
            corner_radius=8,
        )
        badge.pack(side="left", padx=(8, 0))
        ctk.CTkLabel(
            badge,
            text=f"v{APP_VERSION}",
            text_color=MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
        ).pack(padx=8, pady=2)

        # Кнопка «Обновить» с искорками в цветовой палитре кнопки «YT .WAV»
        self.update_btn = SkySparkleButton(
            left,
            text=tr("btn_check_update", self.lang),
            width=114,
            height=27,
            corner_radius=8,
            fg_color=SKY_BTN_FG,
            hover_color=SKY_BTN_HOVER,
            border_color=SKY_BTN_BORDER,
            hover_border_color=SKY_BTN_HOVER_BORDER,
            text_color=SKY_BTN_TEXT,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_update_btn_click,
        )
        self.update_btn.pack(side="left", padx=(10, 0))
        bind_tooltip(self.update_btn, lambda: tr("tip_update_btn", self.lang))

        self.lang_seg = ctk.CTkSegmentedButton(
            hdr,
            values=["RU", "EN"],
            width=76,
            height=28,
            corner_radius=8,
            fg_color=CARD_BG,
            selected_color="#283044",
            selected_hover_color="#313b54",
            unselected_color=CARD_BG,
            unselected_hover_color="#1e2330",
            text_color=FG,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_lang_segment,
        )
        self.lang_seg.set(self.lang.upper())
        self.lang_seg.pack(side="right", padx=(10, 0))

        self.bridge_pill = ctk.CTkFrame(
            hdr,
            fg_color=CARD_BG,
            border_width=1,
            border_color="#1f4d36" if self.bridge_online else CARD_BORDER,
            corner_radius=12,
        )
        self.bridge_pill.pack(side="right")
        self.bridge_label = ctk.CTkLabel(
            self.bridge_pill,
            text=tr("bridge_online", self.lang, port=BRIDGE_PORT)
            if self.bridge_online
            else tr("bridge_offline", self.lang),
            text_color="#34d399" if self.bridge_online else MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.bridge_label.pack(padx=10, pady=4)

    def _build_hero_card(self):
        """Карточка ввода ссылки, форматов, тональностей (Camelot ⇄ Am/C), HQ и нижнего сплиттера."""
        self.hero_card = ctk.CTkFrame(
            self,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
        )
        self.hero_card.pack(fill="x", padx=18, pady=(0, 2))

        self.hero_row = ctk.CTkFrame(self.hero_card, fg_color="transparent")
        extra = max(0, min(64, int(self._layout.get("hero_extra", 0))))
        self.hero_row.pack(fill="x", padx=14, pady=(12 + extra // 3, 8 + extra // 3))

        self.entry = ctk.CTkEntry(
            self.hero_row,
            height=42 + extra // 4,
            corner_radius=10,
            fg_color=INPUT_BG,
            border_width=1,
            border_color=INPUT_BORDER,
            text_color=FG,
            placeholder_text_color="#64748b",
            font=ctk.CTkFont(size=13),
            placeholder_text=tr("url_placeholder", self.lang),
        )
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda _e: self.start_download())
        self.entry.bind("<KeyRelease>", lambda _e: self._sync_wav_btn_highlight())

        self.paste_btn = AnimatedButton(
            self.hero_row,
            text=tr("btn_paste", self.lang),
            width=102,
            height=42,
            corner_radius=10,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.paste,
        )
        self.paste_btn.pack(side="left", padx=(8, 6))
        bind_tooltip(self.paste_btn, lambda: tr("tip_paste", self.lang))

        self.fmt_menu = ctk.CTkOptionMenu(
            self.hero_row,
            values=[lbl for _, lbl in audio_format_labels(self.lang)],
            width=96,
            height=42,
            corner_radius=10,
            fg_color=BTN_BG,
            button_color=BTN_BORDER,
            button_hover_color=BTN_HOVER,
            dropdown_fg_color=CARD_BG,
            dropdown_hover_color=ROW_SEL,
            dropdown_text_color=FG,
            text_color=FG,
            font=ctk.CTkFont(size=12, weight="bold"),
            dropdown_font=ctk.CTkFont(size=11),
            command=self._on_audio_format_change,
        )
        self.fmt_menu.pack(side="left", padx=(0, 6))
        bind_tooltip(self.fmt_menu, lambda: tr("tip_format", self.lang))

        self.download_btn = ctk.CTkButton(
            self.hero_row,
            text=tr("btn_download", self.lang),
            width=126,
            height=42,
            corner_radius=12,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            border_width=1,
            border_color="#ff7733",
            text_color="#ffffff",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=lambda: self.start_download(),
        )
        self.download_btn.pack(side="left", padx=(0, 6))
        bind_tooltip(self.download_btn, lambda: tr("tip_download", self.lang))

        self.download_wav_btn = AnimatedButton(
            self.hero_row,
            text=tr("btn_download_wav", self.lang),
            width=108,
            height=42,
            corner_radius=12,
            fg_color=WAV_BTN_BG,
            hover_color=WAV_BTN_HOVER,
            border_width=1,
            border_color=WAV_BTN_BORDER,
            hover_border_color="#7dd3fc",
            text_color=WAV_BTN_TEXT,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.start_youtube_wav_download,
        )
        self.download_wav_btn.pack(side="left")
        bind_tooltip(self.download_wav_btn, lambda: tr("tip_download_wav", self.lang))

        meta_row = ctk.CTkFrame(self.hero_card, fg_color="transparent", height=28)
        meta_row.pack(fill="x", padx=16, pady=(0, 4))
        meta_row.pack_propagate(False)

        controls_right = ctk.CTkFrame(meta_row, fg_color="transparent")
        controls_right.pack(side="right", padx=(8, 0))

        self.save_label = ctk.CTkLabel(
            meta_row,
            text="",
            anchor="w",
            text_color=MUTED,
            font=ctk.CTkFont(size=12),
        )
        self.save_label.pack(side="left", fill="x", expand=True)

        self.bpm_btn = ctk.CTkButton(
            controls_right,
            text="",
            width=118,
            height=26,
            corner_radius=8,
            border_width=1,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.toggle_bpm_key,
        )
        self.bpm_btn.pack(side="left", padx=(0, 5))
        bind_tooltip(self.bpm_btn, lambda: tr("tip_bpm_toggle", self.lang))

        # Переключатель тональностей: Камелот (8A) ⇄ привычные музыкальные (Am / C)
        self.key_mode_btn = ctk.CTkButton(
            controls_right,
            text="",
            width=116,
            height=26,
            corner_radius=8,
            border_width=1,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.toggle_key_notation,
        )
        self.key_mode_btn.pack(side="left", padx=(0, 5))
        bind_tooltip(self.key_mode_btn, lambda: tr("tip_key_notation", self.lang))

        self.hq_btn = ctk.CTkButton(
            controls_right,
            text="",
            width=98,
            height=26,
            corner_radius=8,
            border_width=1,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.toggle_subscriber_hq,
        )
        self.hq_btn.pack(side="left", padx=(0, 5))
        bind_tooltip(self.hq_btn, lambda: tr("tip_hq_toggle", self.lang))

        self.yt_auth_menu = ctk.CTkOptionMenu(
            controls_right,
            values=[lbl for _, lbl in yt_cookies_labels(self.lang)],
            width=106,
            height=26,
            corner_radius=8,
            fg_color=BTN_BG,
            button_color=BTN_BORDER,
            button_hover_color=BTN_HOVER,
            dropdown_fg_color=CARD_BG,
            dropdown_hover_color=ROW_SEL,
            dropdown_text_color=FG,
            text_color=FG,
            font=ctk.CTkFont(size=11),
            dropdown_font=ctk.CTkFont(size=11),
            command=self._on_yt_cookies_change,
        )
        self.yt_auth_menu.pack(side="left", padx=(0, 5))
        bind_tooltip(self.yt_auth_menu, lambda: tr("tip_yt_cookies", self.lang))

        self.sync_btn = ctk.CTkButton(
            controls_right,
            text="",
            width=120,
            height=26,
            corner_radius=8,
            border_width=1,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.toggle_sync_mode,
        )
        self.sync_btn.pack(side="left", padx=(0, 4))
        bind_tooltip(self.sync_btn, lambda: tr("tip_sync_toggle", self.lang))

        self.sync_pick_btn = ctk.CTkButton(
            controls_right,
            text=tr("sync_pick_btn", self.lang),
            width=80,
            height=26,
            corner_radius=8,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            font=ctk.CTkFont(size=11),
            command=self.choose_sync_folder,
        )
        self.sync_pick_btn.pack(side="left")
        bind_tooltip(self.sync_pick_btn, lambda: tr("tip_sync_pick", self.lang))

        self._refresh_format_menu()
        self._refresh_bpm_controls()
        self._refresh_key_mode_btn()
        self._refresh_hq_controls()
        self._refresh_sync_controls()
        self._refresh_yt_menu()

        self.progress = EmberProgressBar(
            self.hero_card,
            bg_color=CARD_BG,
            track_color="#232838",
            accent_color=ACCENT,
        )
        self.progress.set(0)
        self.progress.pack(fill="x", padx=16, pady=(0, 4))

        self.status = ctk.CTkLabel(
            self.hero_card,
            text=tr("status_ready", self.lang),
            anchor="w",
            text_color=MUTED,
            font=ctk.CTkFont(size=12),
        )
        self.status.pack(fill="x", padx=16, pady=(0, 10 + extra // 3))

        # Сплиттер под верхней карточкой (красная горизонтальная линия 1 со скриншота 1)
        self.hero_splitter = SplitterBar(
            self,
            orientation="horizontal",
            thickness=7,
            on_drag_start=self._on_splitter_drag_start,
            on_drag=self._drag_hero_splitter,
            on_release=lambda: self._on_splitter_drag_end("hero_extra"),
            on_reset=lambda: self._reset_splitter("hero_extra"),
        )
        self.hero_splitter.pack(fill="x", padx=18, pady=(0, 4))

    def _apply_hero_height(self) -> None:
        extra = max(0, min(64, int(self._layout["hero_extra"])))
        self.hero_row.pack_configure(pady=(12 + extra // 3, 8 + extra // 3))
        self.entry.configure(height=42 + extra // 4)
        self.status.pack_configure(pady=(0, 10 + extra // 3))

    def _drag_hero_splitter(self, delta_y: int) -> None:
        self._layout["hero_extra"] = max(0, min(64, int(self._layout["hero_extra"]) + delta_y))
        self._apply_hero_height()
        self._known_overhead_h = None

    def _build_nav_and_workspace(self):
        """Панель вкладок (включая «Гайд» и тихие «Логи») + сплиттеры, мини-плеер и DJ-заметки."""
        nav = ctk.CTkFrame(self, fg_color="transparent")
        self._nav_frame = nav
        nav.pack(fill="x", padx=18, pady=(0, 8))

        self.nav_seg = ctk.CTkSegmentedButton(
            nav,
            values=self._nav_values(),
            height=34,
            corner_radius=10,
            fg_color=CARD_BG,
            selected_color="#283044",
            selected_hover_color="#313b54",
            unselected_color=CARD_BG,
            unselected_hover_color="#1e2330",
            text_color=FG,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._on_tab_change,
        )
        self.nav_seg.set(tr("tab_library", self.lang))
        self.nav_seg.pack(side="left")

        # Ненавязчивая фоновая кнопка диагностического журнала логов («на заднем плане»)
        self.subtle_logs_btn = AnimatedButton(
            nav,
            text=tr("logs_btn_subtle", self.lang),
            width=66,
            height=28,
            corner_radius=8,
            fg_color=WIN_BG,
            hover_color="#1b2030",
            border_width=0,
            border_color=WIN_BG,
            text_color="#56637a",
            font=ctk.CTkFont(size=11),
            command=self.open_logs_section,
        )
        self.subtle_logs_btn.pack(side="left", padx=(6, 0))
        bind_tooltip(self.subtle_logs_btn, lambda: tr("tip_logs_btn", self.lang))

        right_nav = ctk.CTkFrame(nav, fg_color="transparent")
        right_nav.pack(side="right")

        self.notes_toggle_btn = AnimatedButton(
            right_nav,
            text=tr("btn_toggle_notes_on" if self.notes_open else "btn_toggle_notes_off", self.lang),
            width=124,
            height=34,
            corner_radius=10,
            fg_color="#232942" if self.notes_open else CARD_BG,
            hover_color="#2f3854",
            border_width=1,
            border_color="#818cf8" if self.notes_open else BTN_BORDER,
            text_color="#e0e7ff" if self.notes_open else MUTED,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.toggle_notes_panel,
        )
        self.notes_toggle_btn.pack(side="right", padx=(6, 0))
        bind_tooltip(self.notes_toggle_btn, lambda: tr("tip_toggle_notes", self.lang))

        # Кнопка скрытия / показа нижней панели мини-плеера
        self.player_toggle_btn = AnimatedButton(
            right_nav,
            text=tr("btn_toggle_player_on" if self.player_visible else "btn_toggle_player_off", self.lang),
            width=102,
            height=34,
            corner_radius=10,
            fg_color="#1d2738" if self.player_visible else CARD_BG,
            hover_color="#28354c",
            border_width=1,
            border_color="#38bdf8" if self.player_visible else BTN_BORDER,
            text_color="#bae6fd" if self.player_visible else MUTED,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.toggle_player_bar,
        )
        self.player_toggle_btn.pack(side="right", padx=(6, 0))
        bind_tooltip(self.player_toggle_btn, lambda: tr("tip_toggle_player", self.lang))

        self.open_folder_btn = AnimatedButton(
            right_nav,
            text=tr("btn_open_dl_folder", self.lang),
            width=144,
            height=34,
            corner_radius=10,
            fg_color=FOLDER_BTN_BG,
            hover_color=FOLDER_BTN_HOVER,
            border_width=2,
            border_color=FOLDER_BTN_BORDER,
            hover_border_color=FOLDER_BTN_BORDER_HI,
            text_color=FOLDER_BTN_TEXT,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.open_download_location,
        )
        self.open_folder_btn.pack(side="right", padx=(6, 0))
        bind_tooltip(self.open_folder_btn, lambda: tr("tip_open_dl_folder", self.lang))

        self.hist_bar = ctk.CTkFrame(right_nav, fg_color="transparent")
        self._hist_toolbar_buttons: list[tuple[ctk.CTkButton, str]] = []
        for key, cmd, tip_key, is_accent in [
            ("tb_play_hist", self.play_history_selected, "tip_hist_play", True),
            ("tb_redownload", self.redownload, "tip_hist_redownload", False),
            ("tb_copy_link", self.copy_link, "tip_hist_copy", False),
            ("tb_delete", self.delete_history_item, "tip_hist_delete", False),
            ("tb_clear_history", self.clear_history, "tip_hist_clear", False),
        ]:
            if is_accent:
                btn = AnimatedButton(
                    self.hist_bar,
                    text=tr(key, self.lang),
                    width=10,
                    height=30,
                    corner_radius=8,
                    fg_color="#381d11",
                    hover_color="#4d2615",
                    border_width=1,
                    border_color=ACCENT,
                    text_color="#ffd7ba",
                    font=ctk.CTkFont(size=12, weight="bold"),
                    command=cmd,
                )
            else:
                btn = self._toolbar_btn(self.hist_bar, tr(key, self.lang), cmd)
            btn.pack(side="left", padx=(5, 0))
            bind_tooltip(btn, lambda tk_k=tip_key: tr(tk_k, self.lang))
            self._hist_toolbar_buttons.append((btn, key))

        # Нижняя панель встроенного предпросмотр-плеера + горизонтальный сплиттер над ней
        self.player_bar = MiniPlayerBar(
            self,
            on_prev=self._play_prev_track,
            on_next=self._play_next_track,
            on_hide=lambda: self._set_player_visible(False),
            lang=self.lang,
            bar_height=int(self._layout.get("player_h", 58)),
        )
        self.player_splitter = SplitterBar(
            self,
            orientation="horizontal",
            thickness=7,
            on_drag_start=self._on_splitter_drag_start,
            on_drag=self._drag_player_splitter,
            on_release=lambda: self._on_splitter_drag_end("player_h"),
            on_reset=lambda: self._reset_splitter("player_h"),
        )
        if self.player_visible:
            self.player_bar.pack(side="bottom", fill="x", padx=18, pady=(0, 12))
            self.player_splitter.pack(side="bottom", fill="x", padx=18, pady=(0, 2))

        # Главный горизонтальный сплит: слева рабочая область, справа сплиттер + DJ-заметки
        self.main_split = ctk.CTkFrame(self, fg_color="transparent")
        self.main_split.pack(fill="both", expand=True, padx=18, pady=(0, 2))

        self.notes_panel = DJNotesPanel(
            self.main_split,
            lang=self.lang,
            width=int(self._layout.get("notes_w", 328)),
        )
        self.notes_splitter = SplitterBar(
            self.main_split,
            orientation="vertical",
            thickness=8,
            on_drag_start=self._on_splitter_drag_start,
            on_drag=self._drag_notes_splitter,
            on_release=lambda: self._on_splitter_drag_end("notes_w"),
            on_reset=lambda: self._reset_splitter("notes_w"),
        )
        if self.notes_open:
            self.notes_panel.pack(side="right", fill="y")
            self.notes_splitter.pack(side="right", fill="y", padx=2)

        self.workspace = ctk.CTkFrame(self.main_split, fg_color="transparent")
        self.workspace.pack(side="left", fill="both", expand=True)

        self.lib_page = ctk.CTkFrame(self.workspace, fg_color="transparent")
        self.hist_page = ctk.CTkFrame(self.workspace, fg_color="transparent")
        self.blacklist_page = ctk.CTkFrame(self.workspace, fg_color="transparent")
        self.guide_page = GuidePage(self.workspace, lang=self.lang)
        self.about_page = ctk.CTkFrame(self.workspace, fg_color="transparent")
        self.logs_page = LogViewerPage(
            self.workspace,
            lang=self.lang,
            on_back=self._close_logs_to_prev_tab,
        )

        self._build_library(self.lib_page)
        self._build_history(self.hist_page)
        self._build_blacklist_page(self.blacklist_page)
        self._build_about_page(self.about_page)

        self.lib_page.pack(fill="both", expand=True)

    def _drag_player_splitter(self, delta_y: int) -> None:
        new_h = self.player_bar.set_bar_height(int(self._layout["player_h"]) - delta_y)
        self._layout["player_h"] = new_h
        self._applied_layout["player_h"] = new_h
        self._known_overhead_h = None
        self._clamp_layout_to_window()

    def _drag_notes_splitter(self, delta_x: int) -> None:
        main_w = self._main_split_logical_w()
        dyn_max = max(
            DJNotesPanel.MIN_WIDTH,
            min(
                DJNotesPanel.MAX_WIDTH,
                main_w
                - self.NOTES_SPLITTER_W
                - (self.MIN_FOLDERS_W + self.MIN_ACTIONS_W + self.MIN_TRACKS_PANEL_W + self.LIB_SPLITTERS_W),
            ),
        )
        base_w = int(self._applied_layout.get("notes_w", self._layout["notes_w"]))
        target_w = max(DJNotesPanel.MIN_WIDTH, min(dyn_max, base_w - delta_x))
        new_w = self.notes_panel.set_panel_width(target_w, finalize=False)
        self._layout["notes_w"] = new_w
        self._applied_layout["notes_w"] = new_w
        self._clamp_layout_to_window()

    def _reset_splitter(self, key: str) -> None:
        val = _DEFAULT_LAYOUT[key]
        self._layout[key] = val
        config.set_layout_size(key, val)
        if key == "hero_extra":
            self._apply_hero_height()
        elif key == "player_h":
            self.player_bar.set_bar_height(val)
            self._applied_layout["player_h"] = val
        elif key == "notes_w":
            self.notes_panel.set_panel_width(val, finalize=True)
            self._applied_layout["notes_w"] = val
        elif key == "folders_w":
            self.left_col.configure(width=val)
            self._applied_layout["folders_w"] = val
            self.cover_track_lbl.configure(wraplength=max(136, val - 22))
            self._refresh_cover_image_size(fast=False)
        elif key == "actions_w":
            self.actions_col.configure(width=val)
            self._applied_layout["actions_w"] = val
            self.act_sel_badge.configure(wraplength=max(110, val - 28))
        elif key == "cover_h":
            self.cover_card.configure(height=val)
            self._applied_layout["cover_h"] = val
            self._refresh_cover_image_size(fast=False)
        elif key == "lib_box_h":
            self.lib_box.configure(height=val)
            self._applied_layout["lib_box_h"] = val
        elif key == "sel_box_h":
            self.sel_actions_box.configure(height=val)
            self._applied_layout["sel_box_h"] = val
        self._clamp_layout_to_window()
        self._sync_t_head_layout()
        self._apply_tracks_tree_columns(force=True)

    def _nav_values(self) -> list[str]:
        return [
            tr("tab_library", self.lang),
            tr("tab_history", self.lang),
            tr("tab_blacklist", self.lang),
            tr("tab_guide", self.lang),
            tr("tab_about", self.lang),
        ]

    def _toolbar_btn(self, parent, text: str, cmd) -> AnimatedButton:
        return AnimatedButton(
            parent,
            text=text,
            width=10,
            height=30,
            corner_radius=8,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            font=ctk.CTkFont(size=12),
            command=cmd,
        )

    def _on_tab_change(self, value: str):
        with freeze_window_redraw(self):
            for p in (
                self.lib_page,
                self.hist_page,
                self.blacklist_page,
                self.guide_page,
                self.about_page,
                self.logs_page,
            ):
                p.pack_forget()
            self.hist_bar.pack_forget()
            self.subtle_logs_btn.set_palette(WIN_BG, "#1b2030", WIN_BG, WIN_BG, "#56637a")

            if value == tr("tab_library", self.lang):
                self._active_tab = "lib"
                self._flush_dirty_tab("lib")
                self.lib_page.pack(fill="both", expand=True)
            elif value == tr("tab_history", self.lang):
                self._active_tab = "hist"
                self._flush_dirty_tab("hist")
                self.hist_bar.pack(side="left")
                self.hist_page.pack(fill="both", expand=True)
            elif value == tr("tab_blacklist", self.lang):
                self._active_tab = "blacklist"
                self._flush_dirty_tab("blacklist")
                self.blacklist_page.pack(fill="both", expand=True)
                self._refresh_blacklist_list()
            elif value == tr("tab_guide", self.lang):
                self._active_tab = "guide"
                self._flush_dirty_tab("guide")
                self.guide_page.ensure_language_ready()
                self.guide_page.pack(fill="both", expand=True)
            else:
                self._active_tab = "about"
                self._flush_dirty_tab("about")
                self.about_page.pack(fill="both", expand=True)

    def open_logs_section(self) -> None:
        """Открывает ненавязчивый диагностический раздел журнала логов."""
        with freeze_window_redraw(self):
            if self._active_tab != "logs":
                self._prev_tab_before_logs = self._active_tab
            for p in (
                self.lib_page,
                self.hist_page,
                self.blacklist_page,
                self.guide_page,
                self.about_page,
            ):
                p.pack_forget()
            self.hist_bar.pack_forget()
            self._active_tab = "logs"
            self._flush_dirty_tab("logs")
            # Снимаем активное выделение в переключателе разделов, чтобы клик по прошлой вкладке сразу срабатывал
            self.nav_seg.set("")
            self.subtle_logs_btn.set_palette("#1c2233", "#252e45", "#334155", "#475569", "#cbd5e1")
            self.logs_page.refresh_if_needed(force=True)
            self.logs_page.pack(fill="both", expand=True)

    def _close_logs_to_prev_tab(self) -> None:
        target = self._prev_tab_before_logs or "lib"
        key = {
            "lib": "tab_library",
            "hist": "tab_history",
            "blacklist": "tab_blacklist",
            "guide": "tab_guide",
            "about": "tab_about",
        }.get(target, "tab_library")
        lbl = tr(key, self.lang)
        self.nav_seg.set(lbl)
        self._on_tab_change(lbl)

    def _refresh_player_toggle_btn(self) -> None:
        if self.player_visible:
            self.player_toggle_btn.configure(text=tr("btn_toggle_player_on", self.lang))
            self.player_toggle_btn.set_palette("#1d2738", "#28354c", "#38bdf8", "#7dd3fc", "#bae6fd")
        else:
            self.player_toggle_btn.configure(text=tr("btn_toggle_player_off", self.lang))
            self.player_toggle_btn.set_palette(CARD_BG, BTN_HOVER, BTN_BORDER, "#64748b", MUTED)

    def _set_player_visible(self, visible: bool) -> None:
        next_val = bool(visible)
        if next_val == self.player_visible and (
            bool(self.player_bar.winfo_manager()) == next_val
        ):
            return
        self.player_visible = config.set_player_visible(next_val)
        with freeze_window_redraw(self):
            if self.player_visible:
                self.player_bar.pack(side="bottom", fill="x", padx=18, pady=(0, 12), before=self.main_split)
                self.player_splitter.pack(side="bottom", fill="x", padx=18, pady=(0, 2), before=self.main_split)
                if not self._player_clip_applied:
                    self._player_clip_applied = True
                    enable_smooth_window_resize(self.player_bar)
            else:
                self.player_splitter.pack_forget()
                self.player_bar.pack_forget()
            self._refresh_player_toggle_btn()
        self._known_overhead_h = None
        self.after_idle(self._clamp_layout_to_window)

    def toggle_player_bar(self) -> None:
        self._set_player_visible(not self.player_visible)

    def _refresh_notes_toggle_btn(self) -> None:
        if self.notes_open:
            self.notes_toggle_btn.configure(text=tr("btn_toggle_notes_on", self.lang))
            self.notes_toggle_btn.set_palette("#232942", "#2f3854", "#818cf8", "#a5b4fc", "#e0e7ff")
        else:
            self.notes_toggle_btn.configure(text=tr("btn_toggle_notes_off", self.lang))
            self.notes_toggle_btn.set_palette(CARD_BG, BTN_HOVER, BTN_BORDER, "#64748b", MUTED)

    def toggle_notes_panel(self):
        self.notes_open = config.set_notes_panel_open(not self.notes_open)
        with freeze_window_redraw(self):
            if self.notes_open:
                self._flush_dirty_tab("notes")
                self.notes_panel.pack(side="right", fill="y", before=self.workspace)
                self.notes_splitter.pack(side="right", fill="y", padx=2, before=self.workspace)
                if not self._notes_clip_applied:
                    self._notes_clip_applied = True
                    enable_smooth_window_resize(self.notes_panel)
            else:
                self.notes_splitter.pack_forget()
                self.notes_panel.pack_forget()
            self._refresh_notes_toggle_btn()
        self.after_idle(self._clamp_layout_to_window)

    def _build_library(self, page):
        """
        Вкладка «Библиотека» с плавными 120-Гц сплиттерами и увеличенной витриной обложки:
          • Левая колонка: ПАПКИ + сплиттер + крупная карточка ОБЛОЖКА ТРЕКА (до 440×440 px);
          • Средняя колонка: ПАПКА И БИБЛИОТЕКА (с синими искорками на «↻ Обновить») + ДЕЙСТВИЯ;
          • Правая колонка: ТРЕКИ с горизонтальными разделами дат и авто-скроллбаром.
        """
        folders_w = max(170, min(540, int(self._layout.get("folders_w", 236))))
        actions_w = max(148, min(310, int(self._layout.get("actions_w", 176))))
        cover_h = max(168, min(560, int(self._layout.get("cover_h", 254))))
        lib_box_h = max(162, min(310, int(self._layout.get("lib_box_h", 172))))
        sel_box_h = max(274, min(430, int(self._layout.get("sel_box_h", 276))))

        # 1) Левая колонка: ПАПКИ (сверху) + ОБЛОЖКА ТРЕКА (снизу)
        self.left_col = ctk.CTkFrame(page, fg_color="transparent", width=folders_w)
        self.left_col.pack(side="left", fill="y")
        self.left_col.pack_propagate(False)

        # Карточка обложки выбранного трека внизу левой колонки (скриншот 6)
        self.cover_card = ctk.CTkFrame(
            self.left_col,
            fg_color=CARD_BG,
            border_width=1,
            border_color="#2a3246",
            corner_radius=12,
            height=cover_h,
        )
        self.cover_card.pack(side="bottom", fill="x")
        self.cover_card.pack_propagate(False)

        cov_head = ctk.CTkFrame(self.cover_card, fg_color="transparent")
        cov_head.pack(fill="x", padx=12, pady=(8, 2))
        self.cover_card_title_lbl = ctk.CTkLabel(
            cov_head,
            text=tr("cover_card_title", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=10, weight="bold"),
        )
        self.cover_card_title_lbl.pack(side="left")

        self.cover_ext_badge = ctk.CTkLabel(
            cov_head,
            text="",
            text_color="#7dd3fc",
            font=ctk.CTkFont(size=10, weight="bold"),
        )
        self.cover_ext_badge.pack(side="right")

        self.cover_img_lbl = ctk.CTkLabel(self.cover_card, text="", cursor="hand2")
        self.cover_img_lbl.pack(pady=(2, 4))
        # Клик по обложке открывает её крупно поверх окна (как в Spotify)
        self.cover_img_lbl.bind("<ButtonRelease-1>", lambda _e: self.open_cover_viewer())
        bind_tooltip(self.cover_img_lbl, lambda: tr("tip_cover_open", self.lang))

        self.cover_track_lbl = ctk.CTkLabel(
            self.cover_card,
            text=tr("cover_empty_title", self.lang),
            text_color=FG,
            font=ctk.CTkFont(size=11, weight="bold"),
            anchor="center",
            wraplength=max(140, folders_w - 24),
        )
        self.cover_track_lbl.pack(fill="x", padx=10)

        self.cover_meta_lbl = ctk.CTkLabel(
            self.cover_card,
            text=tr("cover_empty_sub", self.lang),
            text_color="#64748b",
            font=ctk.CTkFont(size=10),
            anchor="center",
        )
        self.cover_meta_lbl.pack(fill="x", padx=10, pady=(0, 6))

        self.cover_splitter = SplitterBar(
            self.left_col,
            orientation="horizontal",
            thickness=7,
            on_drag_start=self._on_splitter_drag_start,
            on_drag=self._drag_cover_splitter,
            on_release=lambda: self._on_splitter_drag_end("cover_h"),
            on_reset=lambda: self._reset_splitter("cover_h"),
        )
        self.cover_splitter.pack(side="bottom", fill="x", pady=1)

        self.folders_card = ctk.CTkFrame(
            self.left_col,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
        )
        self.folders_card.pack(side="top", fill="both", expand=True)

        f_head = ctk.CTkFrame(self.folders_card, fg_color="transparent")
        f_head.pack(fill="x", padx=12, pady=(10, 4))
        self.folders_card_title = ctk.CTkLabel(
            f_head,
            text=tr("card_folders", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.folders_card_title.pack(side="left")

        self.folders = make_tree(self.folders_card, show="tree", selectmode="browse")
        self.folders.holder.grid_propagate(False)
        self.folders.holder.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.folders.bind("<<TreeviewSelect>>", self._on_folder_select)

        # Вертикальный сплиттер между ПАПКАМИ и средней колонкой ДЕЙСТВИЙ
        self.split_folders_actions = SplitterBar(
            page,
            orientation="vertical",
            thickness=8,
            on_drag_start=self._on_splitter_drag_start,
            on_drag=self._drag_folders_splitter,
            on_release=lambda: self._on_splitter_drag_end("folders_w"),
            on_reset=lambda: self._reset_splitter("folders_w"),
        )
        self.split_folders_actions.pack(side="left", fill="y", padx=1)

        # 2) Средняя вертикальная колонка управления файлами со сплиттерами блоков
        self.actions_col = ctk.CTkFrame(page, fg_color="transparent", width=actions_w)
        self.actions_col.pack(side="left", fill="y")
        self.actions_col.pack_propagate(False)

        self.lib_box = ctk.CTkFrame(
            self.actions_col,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
            height=lib_box_h,
        )
        self.lib_box.pack(fill="x")
        self.lib_box.pack_propagate(False)

        self.act_lib_title = ctk.CTkLabel(
            self.lib_box,
            text=tr("act_sec_library", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=10, weight="bold"),
            anchor="w",
            height=18,
        )
        self.act_lib_title.pack(fill="x", padx=12, pady=(8, 4))

        self._lib_action_btns: list[tuple[AnimatedButton, str]] = []
        lib_specs = (
            ("tb_new_folder", self.new_folder, "tip_new_folder"),
            ("tb_refresh", self.refresh, "tip_refresh_lib"),
            ("tb_root", self.change_root, "tip_change_root"),
        )
        for l_idx, (key, cmd, tip_key) in enumerate(lib_specs):
            if key == "tb_refresh":
                # Кнопка «↻ Обновить» с анимацией нажатия и синими электрическими искорками (скриншот 4)
                btn = BlueRefreshButton(
                    self.lib_box,
                    text=tr(key, self.lang),
                    anchor="w",
                    height=34,
                    corner_radius=8,
                    fg_color=BTN_BG,
                    hover_color="#26334d",
                    border_width=1,
                    border_color=BTN_BORDER,
                    hover_border_color="#3b82f6",
                    text_color=FG,
                    font=ctk.CTkFont(size=12),
                    command=cmd,
                )
            else:
                btn = AnimatedButton(
                    self.lib_box,
                    text=tr(key, self.lang),
                    anchor="w",
                    height=34,
                    corner_radius=8,
                    fg_color=BTN_BG,
                    hover_color=BTN_HOVER,
                    border_width=1,
                    border_color=BTN_BORDER,
                    text_color=FG,
                    font=ctk.CTkFont(size=12),
                    command=cmd,
                )
            btn.pack(fill="x", padx=10, pady=(0, 4 if l_idx == len(lib_specs) - 1 else 5))
            bind_tooltip(btn, lambda tk_k=tip_key: tr(tk_k, self.lang))
            self._lib_action_btns.append((btn, key))

        # Сплиттер между блоком «ПАПКА И БИБЛИОТЕКА» и блоком «ДЕЙСТВИЯ»
        self.split_lib_sel = SplitterBar(
            self.actions_col,
            orientation="horizontal",
            thickness=7,
            on_drag_start=self._on_splitter_drag_start,
            on_drag=self._drag_lib_box_splitter,
            on_release=lambda: self._on_splitter_drag_end("lib_box_h"),
            on_reset=lambda: self._reset_splitter("lib_box_h"),
        )
        self.split_lib_sel.pack(fill="x", pady=1)

        self.sel_actions_box = ctk.CTkFrame(
            self.actions_col,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
            height=sel_box_h,
        )
        self.sel_actions_box.pack(fill="x")
        self.sel_actions_box.pack_propagate(False)

        self.act_sel_title = ctk.CTkLabel(
            self.sel_actions_box,
            text=tr("act_sec_selection", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=10, weight="bold"),
            anchor="w",
            height=18,
        )
        self.act_sel_title.pack(fill="x", padx=12, pady=(8, 2))

        self.act_sel_badge = ctk.CTkLabel(
            self.sel_actions_box,
            text=tr("act_sel_none", self.lang),
            text_color="#64748b",
            font=ctk.CTkFont(size=11),
            anchor="w",
            height=18,
            wraplength=max(110, actions_w - 20),
            justify="left",
        )
        self.act_sel_badge.pack(fill="x", padx=10, pady=(0, 6))

        # Лёгкий вертикальный прокручиваемый блок кнопок с авто-скрываемым скроллбаром
        self._sel_scroll_wrap = tk.Frame(self.sel_actions_box, bg=CARD_BG, highlightthickness=0, bd=0)
        self._sel_scroll_wrap.pack(fill="both", expand=True, padx=4, pady=(0, 6))
        self._sel_scroll_wrap.grid_rowconfigure(0, weight=1)
        self._sel_scroll_wrap.grid_columnconfigure(0, weight=1)

        self._sel_actions_canvas = tk.Canvas(
            self._sel_scroll_wrap,
            bg=CARD_BG,
            highlightthickness=0,
            bd=0,
            yscrollincrement=1,
            takefocus=0,
        )
        self._sel_actions_canvas.grid(row=0, column=0, sticky="nsew")

        self._sel_actions_vsb = ctk.CTkScrollbar(
            self._sel_scroll_wrap,
            orientation="vertical",
            width=10,
            command=self._sel_actions_canvas.yview,
            fg_color="transparent",
            button_color=BTN_BG,
            button_hover_color=BTN_HOVER,
        )
        self._sel_actions_canvas.configure(yscrollcommand=self._sel_actions_vsb.set)

        self._sel_actions_inner = tk.Frame(
            self._sel_actions_canvas,
            bg=CARD_BG,
            highlightthickness=0,
            bd=0,
        )
        self._sel_actions_win_id = self._sel_actions_canvas.create_window(
            (0, 0), window=self._sel_actions_inner, anchor="nw"
        )

        self._sel_action_btns: list[tuple[AnimatedButton, str, bool]] = []
        action_specs = (
            ("act_play", self.play_selected, False, "tip_play_mini"),
            ("act_bpm_key", self.open_bpm_key_dialog, False, "tip_bpm_key_edit"),
            ("tb_move", self.move_dialog, False, "tip_move"),
            ("tb_rename", self.rename_selected, False, "tip_rename"),
            ("tb_delete", lambda: self.delete_selected(tracks_only=False), True, "tip_delete"),
        )
        last_act_idx = len(action_specs) - 1
        for idx, (key, cmd, is_danger, tip_key) in enumerate(action_specs):
            fg = "#261a20" if is_danger else BTN_BG
            hov = "#3b222a" if is_danger else BTN_HOVER
            brd = "#4b2c35" if is_danger else BTN_BORDER
            hbrd = "#f87171" if is_danger else "#64748b"
            tcol = "#fca5a5" if is_danger else FG
            btn = AnimatedButton(
                self._sel_actions_inner,
                text=tr(key, self.lang),
                anchor="w",
                height=34,
                corner_radius=8,
                fg_color=fg,
                hover_color=hov,
                border_width=1,
                border_color=brd,
                hover_border_color=hbrd,
                text_color=tcol,
                font=ctk.CTkFont(size=12, weight="bold" if key == "act_play" else "normal"),
                command=cmd,
            )
            btn.pack(fill="x", padx=6, pady=(0, 2 if idx == last_act_idx else 5))
            bind_tooltip(btn, lambda tk_k=tip_key: tr(tk_k, self.lang))
            self._sel_action_btns.append((btn, key, is_danger))

        self._sel_actions_canvas.bind("<Configure>", self._on_sel_actions_canvas_configure)
        self._sel_actions_inner.bind("<Configure>", lambda _e: self._sync_sel_actions_scroll())
        self.sel_actions_box.bind("<Configure>", lambda _e: self._sync_sel_actions_scroll())
        self._bind_mousewheel_recursive(self.sel_actions_box, self._on_sel_actions_mousewheel)

        # Сплиттер под блоком «ДЕЙСТВИЯ» (нижняя красная линия в средней колонке со скриншота 1)
        self.split_sel_bottom = SplitterBar(
            self.actions_col,
            orientation="horizontal",
            thickness=7,
            on_drag_start=self._on_splitter_drag_start,
            on_drag=self._drag_sel_box_splitter,
            on_release=lambda: self._on_splitter_drag_end("sel_box_h"),
            on_reset=lambda: self._reset_splitter("sel_box_h"),
        )
        self.split_sel_bottom.pack(fill="x", pady=1)

        # Вертикальный сплиттер между средней колонкой ДЕЙСТВИЙ и таблицей ТРЕКИ
        self.split_actions_tracks = SplitterBar(
            page,
            orientation="vertical",
            thickness=8,
            on_drag_start=self._on_splitter_drag_start,
            on_drag=self._drag_actions_splitter,
            on_release=lambda: self._on_splitter_drag_end("actions_w"),
            on_reset=lambda: self._reset_splitter("actions_w"),
        )
        self.split_actions_tracks.pack(side="left", fill="y", padx=1)

        # 3) Правая карточка: ТРЕКИ (с нижним горизонтальным ползунком прокрутки xscroll=True)
        tracks_card = ctk.CTkFrame(
            page,
            fg_color=CARD_BG,
            border_width=1,
            border_color="#2d3448",
            corner_radius=12,
        )
        self.tracks_card = tracks_card
        tracks_card.pack_propagate(False)
        tracks_card.pack(side="left", fill="both", expand=True)

        t_head = ctk.CTkFrame(tracks_card, fg_color="transparent", height=28)
        self.t_head = t_head
        t_head.pack_propagate(False)
        t_head.pack(fill="x", padx=12, pady=(10, 6))
        self.tracks_card_title = ctk.CTkLabel(
            t_head,
            text=tr("card_tracks", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.tracks_card_title.pack(side="left")

        self.track_sel_label = ctk.CTkLabel(
            t_head,
            text="",
            text_color=ACCENT,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.track_clear_sel_btn = ctk.CTkButton(
            t_head,
            text=tr("btn_clear_sel", self.lang),
            width=54,
            height=22,
            corner_radius=6,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            font=ctk.CTkFont(size=11),
            command=lambda: self._clear_checks(self.tracks, self.checked_tracks, self._refresh_track_check_ui),
        )
        bind_tooltip(self.track_clear_sel_btn, lambda: tr("tip_clear_sel", self.lang))

        self.count_label = ctk.CTkLabel(
            t_head,
            text="",
            text_color=MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.count_label.pack(side="right")

        self.track_sort_menu = self._make_sort_menu(
            t_head,
            [p[0] for p in track_sort_presets(self.lang)],
            self._on_track_sort_menu,
        )
        self.track_sort_menu.pack(side="right", padx=(6, 8))
        self.track_sort_lbl = ctk.CTkLabel(
            t_head,
            text=tr("sort_label", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.track_sort_lbl.pack(side="right")

        self.track_search_entry = ctk.CTkEntry(
            t_head,
            width=145,
            height=26,
            corner_radius=7,
            fg_color=INPUT_BG,
            border_width=1,
            border_color=INPUT_BORDER,
            text_color=FG,
            placeholder_text=tr("search_placeholder", self.lang),
            placeholder_text_color="#64748b",
            font=ctk.CTkFont(size=11),
        )
        self.track_search_entry.pack(side="right", padx=(6, 8))
        self.track_search_entry.bind("<KeyRelease>", self._on_track_search)

        # Плашка «Только что скачан»
        self.last_dl_banner = ctk.CTkFrame(
            tracks_card,
            fg_color="#142923",
            border_width=1,
            border_color="#10b981",
            corner_radius=9,
        )
        self.last_dl_label = ctk.CTkLabel(
            self.last_dl_banner,
            text="",
            text_color="#a7f3d0",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        )
        self.last_dl_label.pack(side="left", fill="x", expand=True, padx=(10, 6), pady=6)

        self.last_dl_close_btn = ctk.CTkButton(
            self.last_dl_banner,
            text="✕",
            width=26,
            height=24,
            corner_radius=6,
            fg_color="transparent",
            hover_color="#1f3b33",
            text_color="#a7f3d0",
            font=ctk.CTkFont(size=11),
            command=self._hide_last_dl_banner,
        )
        self.last_dl_close_btn.pack(side="right", padx=(2, 6), pady=4)

        self.last_dl_folder_btn = ctk.CTkButton(
            self.last_dl_banner,
            text=tr("last_dl_folder", self.lang),
            width=94,
            height=24,
            corner_radius=6,
            fg_color="#1a3e34",
            hover_color="#235446",
            border_width=1,
            border_color="#34d399",
            text_color="#6ee7b7",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._open_last_downloaded_in_folder,
        )
        self.last_dl_folder_btn.pack(side="right", padx=(4, 2), pady=4)
        bind_tooltip(self.last_dl_folder_btn, lambda: tr("tip_last_folder", self.lang))

        self.last_dl_play_btn = ctk.CTkButton(
            self.last_dl_banner,
            text=tr("last_dl_play", self.lang),
            width=84,
            height=24,
            corner_radius=6,
            fg_color="#ff5500",
            hover_color="#ff6a1f",
            text_color="#ffffff",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._play_last_downloaded,
        )
        self.last_dl_play_btn.pack(side="right", padx=2, pady=4)
        bind_tooltip(self.last_dl_play_btn, lambda: tr("tip_last_play", self.lang))

        self.tracks = make_tree(
            tracks_card,
            xscroll=True,
            style="Check.Treeview",
            columns=("name", "bpm", "key", "dur", "bitrate", "size", "date"),
            show="tree headings",
            selectmode="extended",
        )
        self.tracks.tag_configure("odd", background=ROW_ODD)
        self.tracks.tag_configure("even", background=ROW_EVEN)
        self.tracks.tag_configure("hover", background=ROW_HOVER)
        self.tracks.tag_configure("checked", background=CHECKED_ROW_BG, foreground="#ffffff")
        self.tracks.tag_configure("just_downloaded", background="#163c32", foreground="#ecfdf5")
        self.tracks.tag_configure(
            "date_group",
            background=GROUP_ROW_BG,
            foreground=GROUP_ROW_FG,
            font=("Segoe UI", 9, "bold"),
        )

        self.tracks.heading(
            "#0",
            image=self._chk_imgs["hdr_off"],
            anchor="center",
            command=self._toggle_all_tracks_check,
        )
        for col, title in track_col_titles(self.lang).items():
            anchor = "w" if col == "name" else ("e" if col == "size" else "center")
            self.tracks.heading(col, text=title, anchor=anchor, command=lambda c=col: self._on_track_heading_click(c))

        self.tracks.column("#0", width=38, minwidth=36, anchor="w", stretch=False)
        self.tracks.column("name", width=265, minwidth=230, anchor="w", stretch=True)
        self.tracks.column("bpm", width=54, minwidth=48, anchor="center", stretch=False)
        self.tracks.column("key", width=68, minwidth=58, anchor="center", stretch=False)
        self.tracks.column("dur", width=58, minwidth=54, anchor="center", stretch=False)
        self.tracks.column("bitrate", width=84, minwidth=76, anchor="center", stretch=False)
        self.tracks.column("size", width=56, minwidth=50, anchor="e", stretch=False)
        self.tracks.column("date", width=128, minwidth=116, anchor="center", stretch=False)
        self.tracks.holder.grid_propagate(False)
        self.tracks.holder.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self.tracks_card.bind("<Configure>", self._on_tracks_card_configure)
        self.tracks.bind("<Configure>", self._on_tracks_tree_configure)
        self.tracks.bind("<Double-1>", self.play_selected)
        self.tracks.bind("<Delete>", lambda _e: self.delete_selected(tracks_only=True))
        self.tracks.bind(
            "<space>",
            lambda _e: self._toggle_check_selected(self.tracks, self.checked_tracks, self._refresh_track_check_ui),
        )
        self.tracks.bind("<<TreeviewSelect>>", self._on_track_tree_select)
        self.tracks.bind("<Motion>", self._on_track_motion)
        self.tracks.bind("<Leave>", self._on_track_leave)

        self.tracks.bind("<Double-Button-1>", self._on_track_fast_check_click, add="+")
        self.tracks.bind("<Triple-Button-1>", self._on_track_fast_check_click, add="+")

        self._enable_drag(self.tracks, self._drop_on_folder)
        self._enable_drag(self.folders, self._drop_on_folder)

        self.tracks.bind("<Button-3>", lambda e: self._popup(e, self.tracks, "track"))
        self.folders.bind("<Button-3>", lambda e: self._popup(e, self.folders, "folder"))

        # Инициализируем виниловую заглушку обложки до первого клика по треку
        self._show_cover_for_track(None)

    def _bind_mousewheel_recursive(self, widget: tk.Misc, handler) -> None:
        """Локально привязывает `<MouseWheel>` ко всем дочерним виджетам области прокрутки."""
        try:
            widget.bind("<MouseWheel>", handler, add="+")
            for ch in widget.winfo_children():
                self._bind_mousewheel_recursive(ch, handler)
        except tk.TclError:
            pass

    def _on_sel_actions_mousewheel(self, e) -> str | None:
        """Прокручивает панель «ДЕЙСТВИЯ» только при наличии вертикального переполнения."""
        canvas = getattr(self, "_sel_actions_canvas", None)
        if canvas is None:
            return None
        try:
            lo, hi = canvas.yview()
            if lo <= 0.0 and hi >= 1.0:
                return None
            delta = int(getattr(e, "delta", 0) or 0)
            if delta == 0:
                return None
            units = -1 if delta > 0 else 1
            steps = max(1, abs(delta) // 120)
            canvas.yview_scroll(units * steps * 20, "units")
            return "break"
        except tk.TclError:
            return None

    def _on_sel_actions_canvas_configure(self, e=None) -> None:
        canvas = getattr(self, "_sel_actions_canvas", None)
        if canvas is None:
            return
        try:
            cw = int(e.width) if e is not None else int(canvas.winfo_width())
            if cw > 4:
                canvas.itemconfigure(self._sel_actions_win_id, width=cw)
        except tk.TclError:
            pass
        self._sync_sel_actions_scroll()

    def _sync_sel_actions_scroll(self) -> None:
        """Обновляет `scrollregion` и авто-скрытие скроллбара панели «ДЕЙСТВИЯ»."""
        canvas = getattr(self, "_sel_actions_canvas", None)
        inner = getattr(self, "_sel_actions_inner", None)
        vsb = getattr(self, "_sel_actions_vsb", None)
        if canvas is None or inner is None or vsb is None:
            return
        try:
            content_h = max(1, int(inner.winfo_reqheight()))
            viewport_h = int(canvas.winfo_height())
            cw = int(canvas.winfo_width())
            if cw > 4:
                canvas.itemconfigure(self._sel_actions_win_id, width=cw)
            canvas.configure(scrollregion=(0, 0, max(1, cw), content_h))
            if viewport_h <= 2:
                return
            need_scroll = content_h > viewport_h + 1
            mapped = bool(vsb.winfo_manager())
            if need_scroll and not mapped:
                vsb.grid(row=0, column=1, sticky="ns", padx=(2, 2), pady=(0, 2))
            elif not need_scroll and mapped:
                vsb.grid_remove()
            if not need_scroll:
                canvas.yview_moveto(0.0)
        except tk.TclError:
            pass

    def _ui_scaling(self) -> float:
        """Возвращает текущий коэффициент DPI-масштабирования CustomTkinter."""
        for target in (getattr(self, "actions_col", None), getattr(self, "main_split", None)):
            if target is not None:
                try:
                    s = float(ctk.ScalingTracker.get_widget_scaling(target))
                    if s > 0:
                        return s
                except Exception:
                    pass
        try:
            s = float(ctk.ScalingTracker.get_window_scaling(self))
            if s > 0:
                return s
        except Exception:
            pass
        return 1.0

    def _logical_size(self, widget: tk.Misc, fallback_w: int, fallback_h: int) -> tuple[int, int]:
        """Возвращает логические размеры виджета CustomTkinter с учётом DPI-масштаба."""
        try:
            pw = int(widget.winfo_width())
            ph = int(widget.winfo_height())
            if pw > 16 and ph > 16:
                s = self._ui_scaling()
                return max(1, int(round(pw / s))), max(1, int(round(ph / s)))
        except Exception:
            pass
        return fallback_w, fallback_h

    def _window_logical_size(self) -> tuple[int, int]:
        """Возвращает текущие логические размеры главного окна."""
        fb_w, fb_h = self._last_size
        try:
            s = self._ui_scaling()
            lw = int(round(fb_w / s))
            lh = int(round(fb_h / s))
            if lw >= 400 and lh >= 300:
                return lw, lh
        except Exception:
            pass
        return self._logical_size(self, 1280, 800)

    def _main_split_logical_w(self) -> int:
        win_w, _ = self._window_logical_size()
        return max(400, win_w - 36)

    def _actions_col_logical_h(self) -> int:
        _, win_h = self._window_logical_size()
        s = self._ui_scaling()
        # Если главное окно и actions_col уже синхронизированы, фиксируем точный системный overhead
        try:
            cur_win_h = int(round(int(self.winfo_height()) / s))
            cur_act_h = int(round(int(self.actions_col.winfo_height()) / s))
            if (
                not self._is_resizing
                and cur_win_h >= 300
                and cur_act_h >= 120
                and abs(cur_win_h - win_h) <= 2
            ):
                self._known_overhead_h = max(120, cur_win_h - cur_act_h)
        except Exception:
            pass

        if self._known_overhead_h is not None:
            return max(200, win_h - self._known_overhead_h)

        # Точная оценка до первого маппинга: 278 (hdr + hero + nav + paddings) + player_bar + splitters
        p_h = (int(self._applied_layout.get("player_h", 58)) + 23) if self.player_visible else 0
        extra_h = (int(self._layout.get("hero_extra", 0)) * 11) // 12
        return max(200, win_h - (278 + p_h + extra_h))

    def _clamp_layout_to_window(self) -> None:
        """
        Динамически ограничивает ширины и высоты панелей под текущий размер окна,
        гарантируя, что `tracks_card >= 220 px`, все сплиттеры и панели остаются видимыми,
        а вертикальные блоки `actions_col` и `left_col` не выталкиваются за границы.
        """
        if self._closing:
            return
        main_w = self._main_split_logical_w()

        # 1) Горизонтальные границы: сохраняем минимум 220 px для tracks_card
        notes_w = max(DJNotesPanel.MIN_WIDTH, min(DJNotesPanel.MAX_WIDTH, int(self._layout.get("notes_w", 328))))
        if self.notes_open:
            max_notes_for_win = max(
                DJNotesPanel.MIN_WIDTH,
                min(
                    DJNotesPanel.MAX_WIDTH,
                    main_w
                    - self.NOTES_SPLITTER_W
                    - (self.MIN_FOLDERS_W + self.MIN_ACTIONS_W + self.MIN_TRACKS_PANEL_W + self.LIB_SPLITTERS_W),
                ),
            )
            notes_w = min(notes_w, max_notes_for_win)
            ws_w = max(
                self.MIN_FOLDERS_W + self.MIN_ACTIONS_W + self.MIN_TRACKS_PANEL_W + self.LIB_SPLITTERS_W,
                main_w - notes_w - self.NOTES_SPLITTER_W,
            )
        else:
            ws_w = main_w

        folders_w = max(self.MIN_FOLDERS_W, min(self.MAX_FOLDERS_W, int(self._layout.get("folders_w", 236))))
        actions_w = max(self.MIN_ACTIONS_W, min(self.MAX_ACTIONS_W, int(self._layout.get("actions_w", 176))))
        max_side_sum = max(
            self.MIN_FOLDERS_W + self.MIN_ACTIONS_W,
            ws_w - self.LIB_SPLITTERS_W - self.MIN_TRACKS_PANEL_W,
        )
        if folders_w + actions_w > max_side_sum:
            excess = (folders_w + actions_w) - max_side_sum
            cut_f = min(excess, folders_w - self.MIN_FOLDERS_W)
            folders_w -= cut_f
            excess -= cut_f
            if excess > 0:
                cut_a = min(excess, actions_w - self.MIN_ACTIONS_W)
                actions_w -= cut_a

        # 2) Вертикальные границы в actions_col и left_col
        avail_h = self._actions_col_logical_h()
        max_lib = max(
            self.MIN_LIB_BOX_H,
            min(self.MAX_LIB_BOX_H, avail_h - self.MIN_SEL_BOX_H - self.ACTIONS_SPLITTERS_H),
        )
        lib_h = max(self.MIN_LIB_BOX_H, min(max_lib, int(self._layout.get("lib_box_h", 172))))
        max_sel = max(
            self.MIN_SEL_BOX_H,
            min(self.MAX_SEL_BOX_H, avail_h - lib_h - self.ACTIONS_SPLITTERS_H),
        )
        sel_h = max(self.MIN_SEL_BOX_H, min(max_sel, int(self._layout.get("sel_box_h", 276))))

        min_cov = self.MIN_COVER_H if avail_h >= self.MIN_COVER_H + 92 else max(120, avail_h - 92)
        max_cov = max(min_cov, min(self.MAX_COVER_H, avail_h - 92))
        cover_h = max(min_cov, min(max_cov, int(self._layout.get("cover_h", 254))))

        try:
            cov_changed = False
            sel_changed = False
            if self.notes_open and self._applied_layout.get("notes_w") != notes_w:
                self._applied_layout["notes_w"] = notes_w
                self.notes_panel.set_panel_width(notes_w, finalize=not self._is_resizing)

            if self._applied_layout.get("folders_w") != folders_w:
                self._applied_layout["folders_w"] = folders_w
                self.left_col.configure(width=folders_w)
                self.cover_track_lbl.configure(wraplength=max(136, folders_w - 22))
                cov_changed = True

            if self._applied_layout.get("actions_w") != actions_w:
                self._applied_layout["actions_w"] = actions_w
                self.actions_col.configure(width=actions_w)
                self.act_sel_badge.configure(wraplength=max(110, actions_w - 20))
                sel_changed = True

            if self._applied_layout.get("lib_box_h") != lib_h:
                self._applied_layout["lib_box_h"] = lib_h
                self.lib_box.configure(height=lib_h)

            if self._applied_layout.get("sel_box_h") != sel_h:
                self._applied_layout["sel_box_h"] = sel_h
                self.sel_actions_box.configure(height=sel_h)
                sel_changed = True

            if self._applied_layout.get("cover_h") != cover_h:
                self._applied_layout["cover_h"] = cover_h
                self.cover_card.configure(height=cover_h)
                cov_changed = True

            if cov_changed:
                self._refresh_cover_image_size(fast=self._is_resizing)
            if sel_changed:
                self._sync_sel_actions_scroll()
        except tk.TclError:
            pass

    def _on_tracks_card_configure(self, e=None) -> None:
        if e is not None and e.widget is not self.tracks_card:
            return
        if self._is_resizing or self._is_dragging_splitter or is_ctk_resize_active():
            if self._t_head_job is None:
                try:
                    self._t_head_job = self.after(32, self._flush_t_head_configure)
                except tk.TclError:
                    self._t_head_job = None
            return
        self._sync_t_head_layout()

    def _flush_t_head_configure(self) -> None:
        self._t_head_job = None
        self._sync_t_head_layout()

    def _sync_t_head_layout(self, avail_w: int | None = None) -> None:
        """
        Адаптирует шапку `t_head` под ширину `tracks_card`, сохраняя все элементы
        (включая `track_sort_lbl`) на обычных окнах (в т.ч. `1280×800`) и гарантируя,
        что ни один видимый дочерний виджет не выходит за границы `t_head` вплоть до `220 px`.
        """
        if self._closing or not hasattr(self, "tracks_card"):
            return
        try:
            if avail_w is None:
                card_w, _ = self._logical_size(self.tracks_card, 640, 400)
            else:
                card_w = int(avail_w)
            if card_w < 80:
                return

            inner_w = max(120, card_w - 24)
            s = self._ui_scaling()
            has_sel = bool(self.checked_tracks)

            title_w = max(36, int(round(self.tracks_card_title.winfo_reqwidth() / s)))
            left_req = title_w
            if has_sel:
                sel_lbl_w = int(round(self.track_sel_label.winfo_reqwidth() / s))
                clr_btn_w = max(54, int(round(self.track_clear_sel_btn.winfo_reqwidth() / s)))
                left_req += sel_lbl_w + 10 + clr_btn_w + 6

            count_w = int(round(self.count_label.winfo_reqwidth() / s))
            sort_lbl_w = int(round(self.track_sort_lbl.winfo_reqwidth() / s))

            pad_x = (6, 8)
            full_req = left_req + count_w + sort_lbl_w + 145 + 142 + 28
            if card_w >= 560 and full_req <= inner_w:
                mode = 0
                search_w, sort_w = 145, 142
                show_count, show_sort_lbl, show_sort_menu = True, True, True
            else:
                pad_x = (4, 6)
                avail_all = inner_w - (left_req + count_w + sort_lbl_w + 22)
                if avail_all >= 196:
                    # Сохраняем все 5 элементов шапки (в т.ч. «Сортировка:» на 1280x800 при ~472 px)
                    mode = 1
                    search_w = min(145, max(96, (avail_all - 4) // 2))
                    sort_w = min(142, max(100, avail_all - search_w))
                    show_count, show_sort_lbl, show_sort_menu = True, True, True
                else:
                    pad_x = (4, 4)
                    show_sort_lbl = False
                    avail_no_lbl = inner_w - (left_req + count_w + 18)
                    if avail_no_lbl >= 188:
                        mode = 2
                        search_w = min(124, max(90, (avail_no_lbl - 4) // 2))
                        sort_w = min(124, max(98, avail_no_lbl - search_w))
                        show_count, show_sort_menu = True, True
                    else:
                        show_count = False
                        avail_min = inner_w - (left_req + 18)
                        if avail_min >= 140:
                            mode = 3
                            search_w = min(110, max(68, (avail_min - 4) // 2))
                            sort_w = min(110, max(68, avail_min - search_w))
                            show_sort_menu = True
                        else:
                            mode = 4
                            show_sort_menu = False
                            search_w = max(56, min(110, inner_w - left_req - 12))
                            sort_w = 68

            state = (self.lang, mode, show_count, show_sort_lbl, show_sort_menu, search_w, sort_w, has_sel, pad_x)
            if state == self._t_head_state:
                return
            self._t_head_state = state
            self._t_head_mode = mode

            self.track_search_entry.configure(width=search_w)
            self.track_sort_menu.configure(width=sort_w)

            for w in (self.count_label, self.track_sort_menu, self.track_sort_lbl, self.track_search_entry):
                w.pack_forget()

            if show_count:
                self.count_label.pack(side="right")
            if show_sort_menu:
                self.track_sort_menu.pack(side="right", padx=pad_x)
            if show_sort_lbl:
                self.track_sort_lbl.pack(side="right")
            self.track_search_entry.pack(side="right", padx=pad_x)
        except tk.TclError:
            pass

    def _on_tracks_tree_configure(self, e) -> None:
        """
        Коалесцированный расчёт ширины колонки «Название»: во время активного ресайза
        или перетаскивания разделителя откладывает пересчёт колонок, исключая каскады.
        """
        avail = int(e.width)
        if avail < 80:
            return
        self._pending_tracks_avail = avail
        if self._is_resizing or self._is_dragging_splitter or is_ctk_resize_active():
            if self._tracks_cfg_job is None:
                try:
                    self._tracks_cfg_job = self.after(35, self._apply_tracks_tree_columns)
                except tk.TclError:
                    self._tracks_cfg_job = None
            return
        self._apply_tracks_tree_columns(force=False)

    def _apply_tracks_tree_columns(self, *, force: bool = False) -> None:
        self._tracks_cfg_job = None
        if self._closing:
            return
        if not force and (self._is_resizing or self._is_dragging_splitter or is_ctk_resize_active()):
            return
        try:
            avail = self._pending_tracks_avail or int(self.tracks.winfo_width())
        except tk.TclError:
            return
        if avail < 80:
            return
        want_narrow = avail < self.TRACKS_MIN_TOTAL_W
        if want_narrow != self._tracks_narrow_mode:
            self._tracks_narrow_mode = want_narrow
            try:
                if want_narrow:
                    self.tracks.column("name", width=230, minwidth=230, stretch=False)
                else:
                    self.tracks.column(
                        "name",
                        width=max(230, avail - self.TRACKS_FIXED_COLS_W - 2),
                        minwidth=230,
                        stretch=True,
                    )
            except tk.TclError:
                pass
        elif not want_narrow:
            try:
                target_w = max(230, avail - self.TRACKS_FIXED_COLS_W - 2)
                if force or abs(int(self.tracks.column("name", "width")) - target_w) > 8:
                    self.tracks.column("name", width=target_w)
            except tk.TclError:
                pass

    def _drag_folders_splitter(self, delta_x: int) -> None:
        main_w = self._main_split_logical_w()
        notes_occ = (
            int(self._applied_layout.get("notes_w", self._layout["notes_w"])) + self.NOTES_SPLITTER_W
            if self.notes_open
            else 0
        )
        ws_w = main_w - notes_occ
        cur_act = int(self._applied_layout.get("actions_w", self._layout["actions_w"]))
        dyn_max = max(
            self.MIN_FOLDERS_W,
            min(self.MAX_FOLDERS_W, ws_w - self.LIB_SPLITTERS_W - cur_act - self.MIN_TRACKS_PANEL_W),
        )
        base_w = int(self._applied_layout.get("folders_w", self._layout["folders_w"]))
        w = max(self.MIN_FOLDERS_W, min(dyn_max, base_w + delta_x))
        self._layout["folders_w"] = w
        self._applied_layout["folders_w"] = w
        self.left_col.configure(width=w)
        self.cover_track_lbl.configure(wraplength=max(136, w - 22))
        self._refresh_cover_image_size(fast=True)

    def _drag_actions_splitter(self, delta_x: int) -> None:
        main_w = self._main_split_logical_w()
        notes_occ = (
            int(self._applied_layout.get("notes_w", self._layout["notes_w"])) + self.NOTES_SPLITTER_W
            if self.notes_open
            else 0
        )
        ws_w = main_w - notes_occ
        cur_fol = int(self._applied_layout.get("folders_w", self._layout["folders_w"]))
        dyn_max = max(
            self.MIN_ACTIONS_W,
            min(self.MAX_ACTIONS_W, ws_w - self.LIB_SPLITTERS_W - cur_fol - self.MIN_TRACKS_PANEL_W),
        )
        base_w = int(self._applied_layout.get("actions_w", self._layout["actions_w"]))
        w = max(self.MIN_ACTIONS_W, min(dyn_max, base_w + delta_x))
        self._layout["actions_w"] = w
        self._applied_layout["actions_w"] = w
        self.actions_col.configure(width=w)
        self.act_sel_badge.configure(wraplength=max(110, w - 20))
        self._sync_sel_actions_scroll()

    def _drag_cover_splitter(self, delta_y: int) -> None:
        avail_h = self._actions_col_logical_h()
        min_cov = self.MIN_COVER_H if avail_h >= self.MIN_COVER_H + 92 else max(120, avail_h - 92)
        dyn_max = max(min_cov, min(self.MAX_COVER_H, avail_h - 92))
        base_h = int(self._applied_layout.get("cover_h", self._layout["cover_h"]))
        h = max(min_cov, min(dyn_max, base_h - delta_y))
        self._layout["cover_h"] = h
        self._applied_layout["cover_h"] = h
        self.cover_card.configure(height=h)
        self._refresh_cover_image_size(fast=True)

    def _drag_lib_box_splitter(self, delta_y: int) -> None:
        avail_h = self._actions_col_logical_h()
        dyn_max = max(
            self.MIN_LIB_BOX_H,
            min(self.MAX_LIB_BOX_H, avail_h - self.MIN_SEL_BOX_H - self.ACTIONS_SPLITTERS_H),
        )
        base_h = int(self._applied_layout.get("lib_box_h", self._layout["lib_box_h"]))
        h = max(self.MIN_LIB_BOX_H, min(dyn_max, base_h + delta_y))
        self._layout["lib_box_h"] = h
        self._applied_layout["lib_box_h"] = h
        self.lib_box.configure(height=h)
        cur_sel = int(self._applied_layout.get("sel_box_h", self._layout["sel_box_h"]))
        max_sel = max(self.MIN_SEL_BOX_H, avail_h - h - self.ACTIONS_SPLITTERS_H)
        if cur_sel > max_sel:
            self._applied_layout["sel_box_h"] = max_sel
            self.sel_actions_box.configure(height=max_sel)
        self._sync_sel_actions_scroll()

    def _drag_sel_box_splitter(self, delta_y: int) -> None:
        avail_h = self._actions_col_logical_h()
        cur_lib = int(self._applied_layout.get("lib_box_h", self._layout["lib_box_h"]))
        dyn_max = max(
            self.MIN_SEL_BOX_H,
            min(self.MAX_SEL_BOX_H, avail_h - cur_lib - self.ACTIONS_SPLITTERS_H),
        )
        base_h = int(self._applied_layout.get("sel_box_h", self._layout["sel_box_h"]))
        h = max(self.MIN_SEL_BOX_H, min(dyn_max, base_h + delta_y))
        self._layout["sel_box_h"] = h
        self._applied_layout["sel_box_h"] = h
        self.sel_actions_box.configure(height=h)
        self._sync_sel_actions_scroll()

    def _cover_target_px(self) -> int:
        col_w = int(self._applied_layout.get("folders_w", self._layout.get("folders_w", 236)))
        card_h = int(self._applied_layout.get("cover_h", self._layout.get("cover_h", 254)))
        # Позволяем растягивать обложку вплоть до крупного квадрата 440×440 пикселей
        return max(72, min(col_w - 22, card_h - 86, 440))

    def _get_cover_master(self, path: Path | None, ext: str = "") -> Image.Image:
        if path is None:
            key = ("__none__", 0)
            master = self._cover_master_cache.get(key)
            if master is None:
                master = icons.prepare_cover_master_pil(None, ext_label="")
                self._cover_master_cache[key] = master
            return master

        try:
            mtime = int(path.stat().st_mtime)
        except OSError:
            mtime = 0
        key = (str(path), mtime)
        master = self._cover_master_cache.get(key)
        if master is None:
            raw_cover = library.extract_cover_bytes(path)
            master = icons.prepare_cover_master_pil(raw_cover, ext_label=ext)
            if len(self._cover_master_cache) > 24:
                self._cover_master_cache.pop(next(iter(self._cover_master_cache)))
            self._cover_master_cache[key] = master
        return master

    def _refresh_cover_image_size(self, *, fast: bool = False) -> None:
        px = self._cover_target_px()
        if fast and abs(px - self._last_cover_px) < 4:
            return
        self._last_cover_px = px
        col_w = int(self._layout.get("folders_w", 236))
        if not fast:
            self.cover_track_lbl.configure(wraplength=max(136, col_w - 22))

        p = self._cover_track_path if (self._cover_track_path and self._cover_track_path.is_file()) else None
        ext = p.suffix.lstrip(".").upper() if p else ""
        master = self._get_cover_master(p, ext=ext)
        if fast:
            img = icons.scale_cover_master(master, px, fast=True)
        else:
            try:
                mtime = int(p.stat().st_mtime) if p else 0
            except OSError:
                mtime = 0
            ckey = (str(p) if p else "__none__", mtime, px)
            img = self._cover_cache.get(ckey)
            if img is None:
                img = icons.scale_cover_master(master, px, fast=False)
                if len(self._cover_cache) > 40:
                    self._cover_cache.pop(next(iter(self._cover_cache)))
                self._cover_cache[ckey] = img
        self.cover_img_lbl.configure(image=img)
        self.cover_img_lbl._ctk_img_ref = img

    def _show_cover_for_track(self, path: Path | None) -> None:
        """Отображает вшитую обложку и метаданные выбранного трека в левой колонке."""
        self._cover_track_path = path if (path is not None and path.is_file()) else None
        px = self._cover_target_px()
        self._last_cover_px = px

        if self._cover_track_path is None:
            master = self._get_cover_master(None)
            img = icons.scale_cover_master(master, px, fast=False)
            self.cover_img_lbl.configure(image=img)
            self.cover_img_lbl._ctk_img_ref = img
            self.cover_ext_badge.configure(text="")
            self.cover_track_lbl.configure(text=tr("cover_empty_title", self.lang))
            self.cover_meta_lbl.configure(text=tr("cover_empty_sub", self.lang), text_color="#64748b")
            return

        p = self._cover_track_path
        td = self._track_dict_for_path(p)
        ext = (td.get("ext") or p.suffix.lstrip(".")).upper()
        try:
            mtime = int(p.stat().st_mtime)
        except OSError:
            mtime = 0

        cache_key = (str(p), mtime, px)
        img = self._cover_cache.get(cache_key)
        if img is None:
            master = self._get_cover_master(p, ext=ext)
            img = icons.scale_cover_master(master, px, fast=False)
            if len(self._cover_cache) > 40:
                self._cover_cache.pop(next(iter(self._cover_cache)))
            self._cover_cache[cache_key] = img

        self.cover_img_lbl.configure(image=img)
        self.cover_img_lbl._ctk_img_ref = img
        self.cover_ext_badge.configure(text=ext)

        disp_name = p.stem
        if len(disp_name) > 48:
            disp_name = disp_name[:47] + "…"
        self.cover_track_lbl.configure(text=disp_name)

        meta_bits: list[str] = []
        if td.get("bpm"):
            meta_bits.append(f"{td['bpm']} BPM")
        if td.get("key"):
            k_fmt = audio_analysis.format_key(str(td["key"]), self.key_notation)
            if k_fmt:
                meta_bits.append(k_fmt)
        if td.get("bitrate_str") and td.get("bitrate_str") != "—":
            meta_bits.append(str(td["bitrate_str"]))
        self.cover_meta_lbl.configure(
            text=" · ".join(meta_bits) if meta_bits else ext,
            text_color="#94a3b8",
        )

    def _on_track_tree_select(self, _e=None) -> None:
        # Запрещаем выделение строк-заголовков временных разделов
        raw_sel = list(self.tracks.selection())
        grp_sel = [i for i in raw_sel if self._is_group_row(i)]
        if grp_sel:
            try:
                self.tracks.selection_remove(*grp_sel)
            except tk.TclError:
                pass
        clean_sel = [i for i in self.tracks.selection() if not self._is_group_row(i)]
        if clean_sel:
            self._show_cover_for_track(Path(clean_sel[0]))
        self._update_action_context()

    def _make_sort_menu(self, parent, values: list[str], command) -> ctk.CTkOptionMenu:
        return ctk.CTkOptionMenu(
            parent,
            values=values,
            width=142,
            height=26,
            corner_radius=8,
            fg_color=BTN_BG,
            button_color=BTN_BORDER,
            button_hover_color=BTN_HOVER,
            dropdown_fg_color=CARD_BG,
            dropdown_hover_color=ROW_SEL,
            dropdown_text_color=FG,
            text_color=FG,
            font=ctk.CTkFont(size=11),
            dropdown_font=ctk.CTkFont(size=11),
            command=command,
        )

    def _build_history(self, page):
        """Вкладка «История» с премиальными чекбоксами, разделами дат и нижним ползунком."""
        card = ctk.CTkFrame(
            page,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
        )
        card.pack(fill="both", expand=True)

        h_head = ctk.CTkFrame(card, fg_color="transparent")
        h_head.pack(fill="x", padx=12, pady=(10, 6))
        self.hist_card_title = ctk.CTkLabel(
            h_head,
            text=tr("card_history", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.hist_card_title.pack(side="left")

        self.hist_sel_label = ctk.CTkLabel(
            h_head,
            text="",
            text_color=ACCENT,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.hist_clear_sel_btn = ctk.CTkButton(
            h_head,
            text=tr("btn_clear_sel", self.lang),
            width=54,
            height=22,
            corner_radius=6,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            font=ctk.CTkFont(size=11),
            command=lambda: self._clear_checks(self.hist, self.checked_hist, self._refresh_hist_check_ui),
        )
        bind_tooltip(self.hist_clear_sel_btn, lambda: tr("tip_clear_sel", self.lang))

        self.hist_count_label = ctk.CTkLabel(
            h_head,
            text="",
            text_color=MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.hist_count_label.pack(side="right")

        self.hist_sort_menu = self._make_sort_menu(
            h_head,
            [p[0] for p in hist_sort_presets(self.lang)],
            self._on_hist_sort_menu,
        )
        self.hist_sort_menu.pack(side="right", padx=(6, 10))
        self.hist_sort_lbl = ctk.CTkLabel(
            h_head,
            text=tr("sort_label", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.hist_sort_lbl.pack(side="right")

        self.hist = make_tree(
            card,
            xscroll=True,
            style="Check.Treeview",
            columns=("title", "artist", "date", "status"),
            show="tree headings",
            selectmode="extended",
        )
        self.hist.heading(
            "#0",
            image=self._chk_imgs["hdr_off"],
            anchor="center",
            command=self._toggle_all_hist_check,
        )
        for col, title in hist_col_titles(self.lang).items():
            anchor = "w" if col in ("title", "artist") else "center"
            self.hist.heading(col, text=title, anchor=anchor, command=lambda c=col: self._on_hist_heading_click(c))

        self.hist.column("#0", width=38, minwidth=36, anchor="w", stretch=False)
        self.hist.column("title", width=340, minwidth=220, anchor="w")
        self.hist.column("artist", width=165, minwidth=120, anchor="w")
        self.hist.column("date", width=132, minwidth=116, anchor="center", stretch=False)
        self.hist.column("status", width=134, minwidth=116, anchor="center", stretch=False)
        self.hist.holder.grid_propagate(False)
        self.hist.holder.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        self.hist.bind("<<TreeviewSelect>>", self._on_hist_select)
        self.hist.bind("<ButtonPress-1>", self._on_hist_press)
        self.hist.bind("<Double-Button-1>", self._on_hist_double_click)
        self.hist.bind("<Triple-Button-1>", self._on_hist_press)
        self.hist.bind("<Delete>", lambda _e: self.delete_history_item())
        self.hist.bind(
            "<space>",
            lambda _e: self._toggle_check_selected(self.hist, self.checked_hist, self._refresh_hist_check_ui),
        )
        self.hist.bind("<Button-3>", lambda e: self._popup(e, self.hist, "hist"))

        for code, color in HISTORY_STATUS_COLORS.items():
            if color:
                self.hist.tag_configure(code, foreground=color)
        self.hist.tag_configure("checked", background=CHECKED_ROW_BG)
        self.hist.tag_configure(
            "date_group",
            background=GROUP_ROW_BG,
            foreground=GROUP_ROW_FG,
            font=("Segoe UI", 9, "bold"),
        )

        self.hist_info = ctk.CTkLabel(
            card,
            text=tr("hist_hint", self.lang),
            anchor="w",
            text_color=MUTED,
            font=ctk.CTkFont(size=11),
            wraplength=760,
            justify="left",
        )
        self.hist_info.pack(fill="x", padx=14, pady=(0, 10))
        self.hist_rows = {}

    def _build_blacklist_page(self, page):
        """Вкладка «Чёрный список» (только в Desktop) для фильтрации подстрок в метаданных."""
        card = ctk.CTkFrame(
            page,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
        )
        card.pack(fill="both", expand=True)

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(14, 4))

        self.bl_title_lbl = ctk.CTkLabel(
            head,
            text=tr("bl_title", self.lang),
            text_color=FG,
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        self.bl_title_lbl.pack(side="left")

        self.bl_clean_folder_btn = AnimatedButton(
            head,
            text=tr("bl_clean_folder_btn", self.lang),
            width=192,
            height=30,
            corner_radius=8,
            fg_color="#1d2436",
            hover_color="#28324b",
            border_width=1,
            border_color="#475569",
            text_color=FG,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.clean_current_folder_with_blacklist,
        )
        self.bl_clean_folder_btn.pack(side="right")
        bind_tooltip(self.bl_clean_folder_btn, lambda: tr("tip_bl_clean_folder", self.lang))

        self.bl_import_btn = AnimatedButton(
            head,
            text=tr("backup_import_btn", self.lang),
            width=136,
            height=30,
            corner_radius=8,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            font=ctk.CTkFont(size=11),
            command=self.import_backup_json,
        )
        self.bl_import_btn.pack(side="right", padx=(0, 6))
        bind_tooltip(self.bl_import_btn, lambda: tr("tip_backup_import", self.lang))

        self.bl_export_btn = AnimatedButton(
            head,
            text=tr("backup_export_btn", self.lang),
            width=136,
            height=30,
            corner_radius=8,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            font=ctk.CTkFont(size=11),
            command=self.export_backup_json,
        )
        self.bl_export_btn.pack(side="right", padx=(0, 6))
        bind_tooltip(self.bl_export_btn, lambda: tr("tip_backup_export", self.lang))

        self.bl_desc_lbl = ctk.CTkLabel(
            card,
            text=tr("bl_desc", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=12),
            anchor="w",
            justify="left",
            wraplength=740,
        )
        self.bl_desc_lbl.pack(fill="x", padx=16, pady=(0, 10))

        add_row = ctk.CTkFrame(card, fg_color="transparent")
        add_row.pack(fill="x", padx=16, pady=(0, 8))

        self.bl_input = ctk.CTkEntry(
            add_row,
            height=36,
            corner_radius=9,
            fg_color=INPUT_BG,
            border_width=1,
            border_color=INPUT_BORDER,
            text_color=FG,
            placeholder_text=tr("bl_input_ph", self.lang),
            placeholder_text_color="#64748b",
            font=ctk.CTkFont(size=12),
        )
        self.bl_input.pack(side="left", fill="x", expand=True)
        self.bl_input.bind("<Return>", lambda _e: self._add_blacklist_phrase())

        self.bl_add_btn = AnimatedButton(
            add_row,
            text=tr("bl_add_btn", self.lang),
            width=112,
            height=36,
            corner_radius=9,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            border_width=1,
            border_color="#ff7733",
            text_color="#ffffff",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._add_blacklist_phrase,
        )
        self.bl_add_btn.pack(side="left", padx=(8, 0))
        bind_tooltip(self.bl_add_btn, lambda: tr("tip_bl_add", self.lang))

        presets_row = ctk.CTkFrame(card, fg_color="transparent")
        presets_row.pack(fill="x", padx=16, pady=(0, 10))
        self.bl_presets_lbl = ctk.CTkLabel(
            presets_row,
            text=tr("bl_presets_lbl", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.bl_presets_lbl.pack(side="left", padx=(0, 8))
        for preset in ("FREE DOWNLOAD", "FREE DL", "OUT NOW", "PREMIERE", "BUY LINK", "ORIGINAL MIX"):
            ctk.CTkButton(
                presets_row,
                text="+ " + preset,
                width=20,
                height=24,
                corner_radius=6,
                fg_color=BTN_BG,
                hover_color=BTN_HOVER,
                border_width=1,
                border_color=BTN_BORDER,
                text_color="#cbd5e1",
                font=ctk.CTkFont(size=10, weight="bold"),
                command=lambda p=preset: self._add_blacklist_phrase(p),
            ).pack(side="left", padx=(0, 6))

        self.bl_active_lbl = ctk.CTkLabel(
            card,
            text="",
            text_color=MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
            anchor="w",
        )
        self.bl_active_lbl.pack(fill="x", padx=16, pady=(0, 4))

        self.bl_list_frame = ctk.CTkScrollableFrame(
            card,
            fg_color=INPUT_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=10,
            height=180,
            scrollbar_button_color=BTN_BG,
            scrollbar_button_hover_color=BTN_HOVER,
        )
        self.bl_list_frame.pack(fill="both", expand=True, padx=16, pady=(0, 10))

        test_box = ctk.CTkFrame(
            card,
            fg_color="#121620",
            border_width=1,
            border_color="#2a3144",
            corner_radius=10,
        )
        test_box.pack(fill="x", padx=16, pady=(0, 14))

        self.bl_test_title_lbl = ctk.CTkLabel(
            test_box,
            text=tr("bl_test_title", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
            anchor="w",
        )
        self.bl_test_title_lbl.pack(fill="x", padx=12, pady=(8, 4))

        self.bl_test_input = ctk.CTkEntry(
            test_box,
            height=32,
            corner_radius=8,
            fg_color=CARD_BG,
            border_width=1,
            border_color=INPUT_BORDER,
            text_color=FG,
            placeholder_text=tr("bl_test_ph", self.lang),
            font=ctk.CTkFont(size=12),
        )
        self.bl_test_input.insert(0, tr("bl_test_sample", self.lang))
        self.bl_test_input.pack(fill="x", padx=12, pady=(0, 6))
        self.bl_test_input.bind("<KeyRelease>", lambda _e: self._update_blacklist_preview())

        self.bl_test_result_lbl = ctk.CTkLabel(
            test_box,
            text="",
            text_color="#6ee7b7",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        )
        self.bl_test_result_lbl.pack(fill="x", padx=12, pady=(0, 10))

        self._refresh_blacklist_list()

    def _build_about_page(self, page):
        """Раздел «О программе»: версия, кнопка обновления с небесными искорками и ссылки на GitHub."""
        card = ctk.CTkFrame(
            page,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
        )
        card.pack(fill="both", expand=True)

        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=24, pady=22)

        top = ctk.CTkFrame(inner, fg_color="transparent")
        top.pack(fill="x", pady=(0, 14))

        if self._logo_ctk is not None:
            ctk.CTkLabel(top, image=self._logo_ctk, text="").pack(side="left", padx=(0, 12))

        title_col = ctk.CTkFrame(top, fg_color="transparent")
        title_col.pack(side="left")

        self.about_title_lbl = ctk.CTkLabel(
            title_col,
            text=f"{tr('about_title', self.lang)}  v{APP_VERSION}",
            text_color=FG,
            font=ctk.CTkFont(size=17, weight="bold"),
            anchor="w",
        )
        self.about_title_lbl.pack(anchor="w")

        self.about_author_lbl = ctk.CTkLabel(
            title_col,
            text=tr("about_author", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=12),
            anchor="w",
        )
        self.about_author_lbl.pack(anchor="w")

        self.about_desc_lbl = ctk.CTkLabel(
            inner,
            text=tr("about_desc", self.lang),
            text_color="#cbd5e1",
            font=ctk.CTkFont(size=13),
            anchor="w",
            justify="left",
            wraplength=700,
        )
        self.about_desc_lbl.pack(fill="x", pady=(0, 18))

        upd_box = ctk.CTkFrame(
            inner,
            fg_color="#12151e",
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=10,
        )
        upd_box.pack(fill="x", pady=(0, 14))

        self.about_update_lbl = ctk.CTkLabel(
            upd_box,
            text=tr("about_update_status_idle", self.lang),
            text_color=MUTED,
            font=ctk.CTkFont(size=12),
            anchor="w",
        )
        self.about_update_lbl.pack(side="left", fill="x", expand=True, padx=14, pady=12)

        self.about_check_btn = SkySparkleButton(
            upd_box,
            text=tr("about_check_btn", self.lang),
            width=172,
            height=32,
            corner_radius=8,
            fg_color=SKY_BTN_FG,
            hover_color=SKY_BTN_HOVER,
            border_color=SKY_BTN_BORDER,
            hover_border_color=SKY_BTN_HOVER_BORDER,
            text_color=SKY_BTN_TEXT,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self.check_updates_async(manual=True),
        )
        self.about_check_btn.pack(side="right", padx=12, pady=10)
        bind_tooltip(self.about_check_btn, lambda: tr("tip_update_btn", self.lang))

        self.about_install_btn = SkySparkleButton(
            upd_box,
            text="",
            width=196,
            height=32,
            corner_radius=8,
            fg_color="#143952",
            hover_color="#1b4b6b",
            border_color="#7dd3fc",
            hover_border_color="#e0f2fe",
            text_color="#e0f2fe",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._start_self_update_async,
        )

        gh_box = ctk.CTkFrame(
            inner,
            fg_color="#12151e",
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=10,
        )
        gh_box.pack(fill="x")

        ctk.CTkLabel(
            gh_box,
            text=config.GITHUB_RELEASES_URL,
            text_color="#64748b",
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).pack(side="left", fill="x", expand=True, padx=14, pady=12)

        self.about_profile_btn = AnimatedButton(
            gh_box,
            text=tr("about_profile_btn", self.lang),
            width=136,
            height=30,
            corner_radius=8,
            fg_color=CARD_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=MUTED,
            font=ctk.CTkFont(size=11),
            command=lambda: webbrowser.open(config.GITHUB_PROFILE_URL),
        )
        self.about_profile_btn.pack(side="right", padx=(6, 12), pady=10)

        self.about_github_btn = AnimatedButton(
            gh_box,
            text=tr("about_github_btn", self.lang),
            width=150,
            height=30,
            corner_radius=8,
            fg_color=BTN_BG,
            hover_color=BTN_HOVER,
            border_width=1,
            border_color=BTN_BORDER,
            text_color=FG,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=lambda: webbrowser.open(config.GITHUB_RELEASES_URL),
        )
        self.about_github_btn.pack(side="right", padx=(0, 4), pady=10)

        self.about_logs_btn = AnimatedButton(
            gh_box,
            text=tr("about_logs_btn", self.lang),
            width=186,
            height=30,
            corner_radius=8,
            fg_color=CARD_BG,
            hover_color="#1d2436",
            border_width=1,
            border_color="#2d3748",
            text_color="#94a3b8",
            font=ctk.CTkFont(size=11),
            command=self.open_logs_section,
        )
        self.about_logs_btn.pack(side="right", padx=(0, 6), pady=10)
        bind_tooltip(self.about_logs_btn, lambda: tr("tip_logs_btn", self.lang))

    def _resolve_track_sources(self, track_path: Path | None) -> tuple[str, str]:
        """Возвращает `(actual_source_url, origin_url)` для файла трека из БД истории или вшитых аудиотегов."""
        if not track_path:
            return ("", "")
        src_u, org_u = db.find_sources_for_file(track_path)
        if not src_u:
            src_u, org_u = library.extract_source_urls(track_path)
        return (src_u, org_u or src_u)

    def _source_menu_entries(
        self,
        source_url: str,
        origin_url: str,
        fallback_cmd,
    ) -> list[dict]:
        """Формирует 1 или 2 пункта ПКМ для открытия фактического источника звука и исходной ссылки."""
        src_u = (source_url or "").strip()
        org_u = (origin_url or "").strip()
        if not src_u:
            return [{"label": tr("ctx_open_source", self.lang), "command": fallback_cmd}]

        prov = library.provider_name_for_url(src_u)
        lbl = (
            tr("ctx_open_source_named", self.lang, provider=prov)
            if prov
            else tr("ctx_open_source", self.lang)
        )
        items = [{"label": lbl, "command": lambda u=src_u: webbrowser.open(u)}]
        if org_u and org_u != src_u:
            org_prov = library.provider_name_for_url(org_u) or "URL"
            items.append({
                "label": tr("ctx_open_origin_named", self.lang, provider=org_prov),
                "command": lambda u=org_u: webbrowser.open(u),
            })
        return items

    def open_selected_track_source(self) -> None:
        """Открывает веб-страницу источника, откуда был скачан выбранный в библиотеке трек."""
        sel = [Path(i) for i in self.tracks.selection() if not self._is_group_row(i)] or self._sel_tracks()
        if not sel:
            return
        src_u, _org_u = self._resolve_track_sources(sel[0])
        if src_u:
            webbrowser.open(src_u)
        else:
            self._set_status(tr("msg_source_not_found", self.lang), error=True)

    def open_history_selected_source(self) -> None:
        """Открывает веб-страницу фактического источника выбранной записи из «Истории»."""
        sel_ids = [i for i in self.hist.selection() if not self._is_group_row(i)] or self._sel_hist()
        if not sel_ids:
            self._set_status(tr("msg_select_hist", self.lang), error=True)
            return
        row = self.hist_rows.get(sel_ids[0])
        src_u, _org_u = db.extract_urls_from_row(row)
        if src_u:
            webbrowser.open(src_u)
        else:
            self._set_status(tr("msg_source_not_found", self.lang), error=True)

    def _context_items_for(self, kind: str) -> list[dict | None]:
        if kind == "folder":
            return [
                {"label": tr("ctx_new_subfolder", self.lang), "command": self.new_folder},
                {"label": tr("ctx_move_to", self.lang), "command": self.move_dialog_folder},
                {"label": tr("ctx_rename", self.lang), "command": self.rename_folder},
                {"label": tr("ctx_delete_folder", self.lang), "command": self.delete_folder},
                None,
                {
                    "label": tr("ctx_open_explorer", self.lang),
                    "command": self.open_in_explorer,
                    "fg": FOLDER_BTN_BG,
                    "hover": FOLDER_BTN_HOVER,
                    "border": FOLDER_BTN_BORDER,
                    "text_color": FOLDER_BTN_TEXT,
                    "bold": True,
                },
            ]
        if kind == "hist":
            h_sel = [i for i in self.hist.selection() if not self._is_group_row(i)] or self._sel_hist()
            h_row = self.hist_rows.get(h_sel[0]) if h_sel else None
            h_src, h_org = db.extract_urls_from_row(h_row)
            return [
                {"label": tr("ctx_play_hist", self.lang), "command": self.play_history_selected, "bold": True},
                {
                    "label": tr("ctx_open_hist_folder", self.lang),
                    "command": self.open_history_selected_folder,
                    "fg": FOLDER_BTN_BG,
                    "hover": FOLDER_BTN_HOVER,
                    "border": FOLDER_BTN_BORDER,
                    "text_color": FOLDER_BTN_TEXT,
                    "bold": True,
                },
                *self._source_menu_entries(h_src, h_org, self.open_history_selected_source),
                None,
                {"label": tr("ctx_redownload", self.lang), "command": self.redownload},
                {"label": tr("ctx_copy_link", self.lang), "command": self.copy_link},
                None,
                {"label": tr("ctx_delete_hist", self.lang), "command": self.delete_history_item},
            ]
        t_sel = [Path(i) for i in self.tracks.selection() if not self._is_group_row(i)] or self._sel_tracks()
        t_src, t_org = self._resolve_track_sources(t_sel[0] if t_sel else None)
        return [
            {"label": tr("ctx_open", self.lang), "command": self.play_selected, "bold": True},
            {"label": tr("ctx_open_ext", self.lang), "command": self.play_selected_external},
            {
                "label": tr("ctx_open_track_folder", self.lang),
                "command": self.open_selected_track_folder,
                "fg": FOLDER_BTN_BG,
                "hover": FOLDER_BTN_HOVER,
                "border": FOLDER_BTN_BORDER,
                "text_color": FOLDER_BTN_TEXT,
                "bold": True,
            },
            *self._source_menu_entries(t_src, t_org, self.open_selected_track_source),
            {"label": tr("ctx_open_cover", self.lang), "command": self.open_selected_track_cover},
            {"label": tr("ctx_bpm_key", self.lang), "command": self.open_bpm_key_dialog},
            {"label": tr("ctx_add_to_note", self.lang), "command": self.add_selected_track_to_notes},
            None,
            {"label": tr("ctx_move_to", self.lang), "command": self.move_dialog},
            {"label": tr("ctx_rename", self.lang), "command": self.rename_selected},
            {"label": tr("ctx_delete", self.lang), "command": lambda: self.delete_selected(tracks_only=True)},
        ]

    def _rebuild_context_menus(self):
        if self._ctx_menu is not None:
            self._ctx_menu.set_items(self._context_items_for(self._ctx_kind))

    def _popup(self, event, tree: ttk.Treeview, menu_kind: str):
        row = tree.identify_row(event.y)
        if row and self._is_group_row(row):
            return
        if row and row not in tree.selection():
            tree.selection_set(row)
        if row or tree is self.folders:
            if self._ctx_menu is None:
                self._ctx_menu = ModernContextMenu(self)
            self._ctx_kind = menu_kind
            self._ctx_menu.set_items(self._context_items_for(menu_kind))
            self._ctx_menu.popup(event.x_root, event.y_root)

    def _on_global_click(self, e) -> None:
        if self._ctx_menu is not None and self._ctx_menu.winfo_viewable():
            if not str(e.widget).startswith(str(self._ctx_menu)):
                self._ctx_menu.hide()

    # ════════════════════════════════════════════════════════════ анимации и ресайз
    def _on_window_configure(self, e) -> None:
        if e.widget is not self:
            return
        cur = (e.width, e.height)
        if cur == self._last_size:
            return
        self._last_size = cur
        self._is_resizing = True
        set_ctk_resize_active(True)
        self._clamp_layout_to_window()
        if self._resize_done_after is not None:
            try:
                self.after_cancel(self._resize_done_after)
            except tk.TclError:
                pass
        self._resize_done_after = self.after(220, self._on_resize_finished)

    def _on_resize_finished(self) -> None:
        self._resize_done_after = None
        self._is_resizing = False
        self._clamp_layout_to_window()
        try:
            ws_w, _ = self._logical_size(self.workspace, 800, 400)
            wrap = max(380, ws_w - 60)
            if getattr(self, "_last_tab_wrap", None) != wrap:
                self._last_tab_wrap = wrap
                self.hist_info.configure(wraplength=wrap)
                self.bl_desc_lbl.configure(wraplength=wrap)
                self.about_desc_lbl.configure(wraplength=wrap)
            if self.notes_open:
                nw = int(self._applied_layout.get("notes_w", self._layout.get("notes_w", 328)))
                self.notes_panel.set_panel_width(nw, finalize=True)
            fol_w = int(self._applied_layout.get("folders_w", self._layout.get("folders_w", 236)))
            act_w = int(self._applied_layout.get("actions_w", self._layout.get("actions_w", 176)))
            self.cover_track_lbl.configure(wraplength=max(136, fol_w - 22))
            self.act_sel_badge.configure(wraplength=max(110, act_w - 20))
            self._refresh_cover_image_size(fast=False)
        except tk.TclError:
            pass
        self._sync_t_head_layout()
        self._sync_sel_actions_scroll()
        self._apply_tracks_tree_columns(force=True)
        try:
            self.tracks._sync_hsb_visibility(force=True)
            self.hist._sync_hsb_visibility(force=True)
        except Exception:
            pass
        set_ctk_resize_active(False)
        flush_ctk_redraw_batch()

    def _start_folder_pulse(self) -> None:
        if self._closing or self._folder_pulse_after is not None:
            return
        self._folder_pulse_tick()

    def _folder_pulse_tick(self) -> None:
        if self._closing:
            self._folder_pulse_after = None
            return
        try:
            iconic = self.state() == "iconic"
        except tk.TclError:
            iconic = True

        if not iconic and not self._is_resizing and not self._is_dragging_splitter:
            if self._folder_boost_ticks > 0:
                self._folder_boost_ticks -= 1
                self._folder_pulse_phase += 0.34
                amp = 0.5 + 0.5 * math.sin(self._folder_pulse_phase)
                brd = lerp_color(FOLDER_BTN_BORDER, "#a7f3d0", amp)
                bg = lerp_color(FOLDER_BTN_BG, "#1d5247", amp * 0.65)
            else:
                self._folder_pulse_phase += 0.13
                amp = 0.5 + 0.5 * math.sin(self._folder_pulse_phase)
                brd = lerp_color("#0c8760", FOLDER_BTN_BORDER_HI, amp * 0.72)
                bg = lerp_color(FOLDER_BTN_BG, "#164138", amp * 0.4)
            try:
                if getattr(self.open_folder_btn, "_anim_t", 0.0) <= 0.05:
                    self.open_folder_btn._paint_fast(bg, brd)
                else:
                    self.open_folder_btn._base_fg = bg
                    self.open_folder_btn._base_border = brd
            except tk.TclError:
                self._folder_pulse_after = None
                return

        self._folder_pulse_after = self.after(55, self._folder_pulse_tick)

    def _boost_folder_pulse(self) -> None:
        self._folder_boost_ticks = 38

    def _sync_wav_btn_highlight(self) -> None:
        url = self.entry.get().strip()
        if url and downloader.is_youtube_url(url):
            self.download_wav_btn.set_palette("#143952", "#1b4b6b", "#7dd3fc", "#bae6fd", "#e0f2fe")
        else:
            self.download_wav_btn.set_palette(WAV_BTN_BG, WAV_BTN_HOVER, WAV_BTN_BORDER, "#7dd3fc", WAV_BTN_TEXT)

    def _update_action_context(self) -> None:
        sel_tracks = self._sel_tracks()
        count = len(sel_tracks)
        if count > 0:
            self.act_sel_badge.configure(text=tr("act_sel_tracks", self.lang, count=count), text_color="#ff9f66")
            self.sel_actions_box.configure(border_color="#465273")
            if not self._sel_had_items:
                self._sel_had_items = True
                for idx, (btn, _k, _d) in enumerate(self._sel_action_btns):
                    btn.float_in(delay_ms=idx * 24, card_bg=CARD_BG)
        else:
            self._sel_had_items = False
            self.act_sel_badge.configure(text=tr("act_sel_none", self.lang), text_color="#64748b")
            self.sel_actions_box.configure(border_color=CARD_BORDER)
        self._sync_sel_actions_scroll()

    # ════════════════════════════════════════════════════════════ обновления и язык
    def check_updates_async(self, manual: bool = False) -> None:
        if self._checking_update:
            return
        self._checking_update = True
        if manual:
            try:
                self.update_btn.configure(text=tr("btn_checking_update", self.lang))
                self.about_check_btn.configure(text=tr("btn_checking_update", self.lang))
            except tk.TclError:
                pass

        def _job():
            res = updater.check_for_updates(APP_VERSION)
            self.events.put(("update_checked", res, manual))

        threading.Thread(target=_job, daemon=True).start()

    def _apply_update_result(self, res: dict, manual: bool) -> None:
        self._checking_update = False
        self._update_info = res or {}
        if res.get("ok") and res.get("has_update"):
            ver = res.get("latest_version") or ""
            self.update_btn.set_palette("#143952", "#1b4b6b", "#7dd3fc", "#e0f2fe", "#e0f2fe")
            self.update_btn.configure(text=tr("btn_update_available", self.lang, ver=ver), width=152)
            self.update_btn.set_ambient_sparkles(True)
            self.update_btn.burst_sparkles(10)

            self.about_update_lbl.configure(
                text=tr("about_update_status_new", self.lang, ver=ver),
                text_color="#bae6fd",
            )
            self.about_install_btn.configure(text=tr("about_install_upd_btn", self.lang, ver=ver))
            self.about_install_btn.set_ambient_sparkles(True)
            if not self.about_install_btn.winfo_manager():
                self.about_install_btn.pack(side="right", padx=(0, 6), pady=10)
            if manual:
                self._set_status(tr("msg_update_available", self.lang, ver=ver), success=True)
        else:
            self.update_btn.set_palette(SKY_BTN_FG, SKY_BTN_HOVER, SKY_BTN_BORDER, SKY_BTN_HOVER_BORDER, SKY_BTN_TEXT)
            self.update_btn.configure(text=tr("btn_check_update", self.lang), width=114)
            self.update_btn.set_ambient_sparkles(False)
            self.about_install_btn.set_ambient_sparkles(False)
            if self.about_install_btn.winfo_manager():
                self.about_install_btn.pack_forget()
            if res.get("ok"):
                self.about_update_lbl.configure(
                    text=tr("about_update_status_ok", self.lang, ver=APP_VERSION),
                    text_color="#34d399",
                )
                if manual:
                    self._set_status(tr("msg_update_latest", self.lang, ver=APP_VERSION), success=True)
            else:
                if manual:
                    self._set_status(
                        tr("msg_update_failed", self.lang, err=res.get("error") or "network error"),
                        error=True,
                    )

        self.about_check_btn.configure(text=tr("about_check_btn", self.lang))

    def _on_update_btn_click(self) -> None:
        if self._update_info.get("has_update"):
            ver = self._update_info.get("latest_version") or ""
            ans = messagebox.askyesnocancel(APP_NAME, tr("ask_self_update", self.lang, ver=ver))
            if ans is True:
                self._start_self_update_async()
            elif ans is False:
                webbrowser.open(self._update_info.get("url") or config.GITHUB_RELEASES_URL)
        else:
            self.check_updates_async(manual=True)

    def _start_self_update_async(self) -> None:
        if self._installing_update:
            return
        self._installing_update = True
        info = dict(self._update_info)

        def _job():
            try:
                staged = updater.download_and_stage_update(
                    info,
                    on_progress=lambda p, t: self.events.put(("progress", p, t)),
                )
                applied = updater.apply_staged_update_and_restart(staged["staged_dir"])
                self.events.put(("self_update_done", {**staged, **applied}))
            except Exception as exc:
                self.events.put(("self_update_err", str(exc) or exc.__class__.__name__))

        threading.Thread(target=_job, name="self-updater", daemon=True).start()

    def _on_lang_segment(self, value: str):
        if self._suppress_lang_cb:
            return
        self.set_language(value.lower())

    def set_language(self, lang: str):
        norm = config.normalize_lang(lang)
        if norm == self.lang and not self._dirty_lang_tabs:
            return
        next_lang = config.set_lang(norm)
        self.lang = next_lang
        self.apply_language()

    def _flush_dirty_tab(self, tab_code: str) -> None:
        """Обновляет локализацию указанной вкладки/панели (вызывается мгновенно при открытии или в простое)."""
        if tab_code not in self._dirty_lang_tabs:
            return
        self._dirty_lang_tabs.discard(tab_code)

        if tab_code == "lib":
            for btn, key in self._lib_action_btns:
                lbl_txt = tr(key, self.lang)
                if hasattr(btn, "set_resting_text"):
                    btn.set_resting_text(lbl_txt)
                else:
                    btn.configure(text=lbl_txt)
            for btn, key, _d in self._sel_action_btns:
                btn.configure(text=tr(key, self.lang))
            self.act_lib_title.configure(text=tr("act_sec_library", self.lang))
            self.act_sel_title.configure(text=tr("act_sec_selection", self.lang))
            self._update_action_context()
            self.folders_card_title.configure(text=tr("card_folders", self.lang))
            self.cover_card_title_lbl.configure(text=tr("cover_card_title", self.lang))
            self._show_cover_for_track(self._cover_track_path)
            self.tracks_card_title.configure(text=tr("card_tracks", self.lang))
            self.track_sort_lbl.configure(text=tr("sort_label", self.lang))
            self.track_search_entry.configure(placeholder_text=tr("search_placeholder", self.lang))
            self.track_clear_sel_btn.configure(text=tr("btn_clear_sel", self.lang))
            self.last_dl_play_btn.configure(text=tr("last_dl_play", self.lang))
            self.last_dl_folder_btn.configure(text=tr("last_dl_folder", self.lang))
            self.track_sort_menu.configure(values=[p[0] for p in track_sort_presets(self.lang)])
            if self.folders.exists(str(self.root_dir)):
                self.folders.item(
                    str(self.root_dir),
                    text="🏠 " + tr("root_suffix", self.lang, name=self.root_dir.name),
                )
            self.load_tracks(reload_disk=False)
            self._sync_t_head_layout()
            self._sync_sel_actions_scroll()
        elif tab_code == "hist":
            for btn, key in self._hist_toolbar_buttons:
                btn.configure(text=tr(key, self.lang))
            self.hist_card_title.configure(text=tr("card_history", self.lang))
            self.hist_sort_lbl.configure(text=tr("sort_label", self.lang))
            self.hist_clear_sel_btn.configure(text=tr("btn_clear_sel", self.lang))
            self.hist_sort_menu.configure(values=[p[0] for p in hist_sort_presets(self.lang)])
            self.load_history(reload_db=False)
            if self._hist_info_is_default:
                self.hist_info.configure(text=tr("hist_hint", self.lang))
        elif tab_code == "blacklist":
            self.bl_title_lbl.configure(text=tr("bl_title", self.lang))
            self.bl_desc_lbl.configure(text=tr("bl_desc", self.lang))
            self.bl_input.configure(placeholder_text=tr("bl_input_ph", self.lang))
            self.bl_add_btn.configure(text=tr("bl_add_btn", self.lang))
            self.bl_presets_lbl.configure(text=tr("bl_presets_lbl", self.lang))
            self.bl_test_title_lbl.configure(text=tr("bl_test_title", self.lang))
            self.bl_test_input.configure(placeholder_text=tr("bl_test_ph", self.lang))
            self.bl_clean_folder_btn.configure(text=tr("bl_clean_folder_btn", self.lang))
            self.bl_export_btn.configure(text=tr("backup_export_btn", self.lang))
            self.bl_import_btn.configure(text=tr("backup_import_btn", self.lang))
            self._refresh_blacklist_list()
        elif tab_code == "guide":
            self.guide_page.apply_language(self.lang, active=True)
        elif tab_code == "about":
            self.about_title_lbl.configure(text=f"{tr('about_title', self.lang)}  v{APP_VERSION}")
            self.about_author_lbl.configure(text=tr("about_author", self.lang))
            self.about_desc_lbl.configure(text=tr("about_desc", self.lang))
            self.about_check_btn.configure(text=tr("about_check_btn", self.lang))
            self.about_github_btn.configure(text=tr("about_github_btn", self.lang))
            self.about_profile_btn.configure(text=tr("about_profile_btn", self.lang))
            self.about_logs_btn.configure(text=tr("about_logs_btn", self.lang))
            self._apply_update_result(self._update_info, manual=False)
        elif tab_code == "logs":
            self.logs_page.apply_language(self.lang)
        elif tab_code == "notes":
            self.notes_panel.apply_language(self.lang)

    def _schedule_dirty_tab_warmup(self) -> None:
        if self._lang_warm_after is not None:
            try:
                self.after_cancel(self._lang_warm_after)
            except tk.TclError:
                pass
            self._lang_warm_after = None
        if self._dirty_lang_tabs and not self._closing:
            self._lang_warm_after = self.after(160, self._warm_one_dirty_tab)

    def _warm_one_dirty_tab(self) -> None:
        self._lang_warm_after = None
        if self._closing or not self._dirty_lang_tabs:
            return
        if self._is_resizing or self._is_dragging_splitter:
            self._schedule_dirty_tab_warmup()
            return
        nxt = next(iter(self._dirty_lang_tabs))
        try:
            self._flush_dirty_tab(nxt)
        except tk.TclError:
            pass
        if self._dirty_lang_tabs:
            self._lang_warm_after = self.after(120, self._warm_one_dirty_tab)

    def apply_language(self):
        """
        Мгновенно и атомарно переключает язык видимого интерфейса без подвисаний:
        обновляет видимую оболочку + активную вкладку внутри `freeze_window_redraw`,
        а неактивные вкладки догревает лениво по одной в фоне (или сразу при клике).
        """
        if self._lang_warm_after is not None:
            try:
                self.after_cancel(self._lang_warm_after)
            except tk.TclError:
                pass
            self._lang_warm_after = None

        with freeze_window_redraw(self):
            self._suppress_lang_cb = True
            try:
                self.lang_seg.set(self.lang.upper())
            finally:
                self._suppress_lang_cb = False

            self.bridge_label.configure(
                text=tr("bridge_online", self.lang, port=BRIDGE_PORT)
                if self.bridge_online
                else tr("bridge_offline", self.lang)
            )
            self.entry.configure(placeholder_text=tr("url_placeholder", self.lang))
            self.paste_btn.configure(text=tr("btn_paste", self.lang))
            self.download_btn.configure(text=tr("btn_download", self.lang))
            self.download_wav_btn.configure(text=tr("btn_download_wav", self.lang))
            self.sync_pick_btn.configure(text=tr("sync_pick_btn", self.lang))
            self._refresh_format_menu()
            self._refresh_bpm_controls()
            self._refresh_key_mode_btn()
            self._refresh_hq_controls()
            self._refresh_sync_controls()
            self._refresh_yt_menu()
            self._update_save_label()
            if self._status_is_default:
                self.status.configure(text=tr("status_ready", self.lang), text_color=MUTED)

            nav_vals = self._nav_values()
            self.nav_seg.configure(values=nav_vals)
            if self._active_tab == "logs":
                self.nav_seg.set("")
            else:
                tab_key = {
                    "lib": "tab_library",
                    "hist": "tab_history",
                    "blacklist": "tab_blacklist",
                    "guide": "tab_guide",
                    "about": "tab_about",
                }.get(self._active_tab, "tab_library")
                self.nav_seg.set(tr(tab_key, self.lang))

            self.subtle_logs_btn.configure(text=tr("logs_btn_subtle", self.lang))
            self.open_folder_btn.configure(text=tr("btn_open_dl_folder", self.lang))
            self._refresh_player_toggle_btn()
            self._refresh_notes_toggle_btn()
            self._apply_update_result(self._update_info, manual=False)
            if self._ctx_menu is not None and self._ctx_menu.winfo_viewable():
                self._rebuild_context_menus()

            self.player_bar.apply_language(self.lang)

            # Все вкладки помечаем для ленивого обновления, но видимые обновляем сразу
            self._dirty_lang_tabs = {"lib", "hist", "blacklist", "guide", "about", "logs", "notes"}
            if self._active_tab != "guide":
                self.guide_page.apply_language(self.lang, active=False)

            if self.notes_open:
                self._flush_dirty_tab("notes")
            self._flush_dirty_tab(self._active_tab)

        self._schedule_dirty_tab_warmup()

    def _bind_clipboard_shortcuts(self):
        url_inner_entry = getattr(self.entry, "_entry", None)

        def on_paste_virtual(e):
            if e.widget is url_inner_entry or not isinstance(e.widget, (tk.Entry, tk.Text)):
                self.paste()
                return "break"
            return None

        def handler(e):
            is_other_text = isinstance(e.widget, (tk.Entry, tk.Text)) and (e.widget is not url_inner_entry)
            is_paste_key = (e.keycode == 86) or (e.keysym.lower() == "v")
            if is_paste_key and not is_other_text:
                self.paste()
                return "break"
            actions = {86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>"}
            if e.keycode in actions and e.keysym.lower() not in ("v", "c", "x"):
                e.widget.event_generate(actions[e.keycode])
                return "break"
            if e.keycode == 65 and e.keysym.lower() != "a" and isinstance(e.widget, tk.Entry):
                e.widget.select_range(0, "end")
                return "break"
            return None

        self.bind_all("<<Paste>>", on_paste_virtual)
        self.bind_all("<Control-KeyPress>", handler)

    # ════════════════════════════════════════════════════════════ чёрный список и бэкап
    def _add_blacklist_phrase(self, phrase: str | None = None, *, skip_confirm: bool = False) -> None:
        val = (phrase if phrase is not None else self.bl_input.get()).strip()
        if not val:
            return
        alnum_len = len(re.sub(r"[\W_]+", "", val))
        if phrase is None and not skip_confirm and (
            alnum_len < 4 or val.lower() in _GENERIC_MUSIC_WORDS
        ):
            if not messagebox.askyesno(APP_NAME, tr("bl_short_warn_ask", self.lang, phrase=val)):
                return
        self.blacklist_items = config.set_metadata_blacklist([*self.blacklist_items, val])
        if phrase is None:
            self.bl_input.delete(0, "end")
        self._refresh_blacklist_list()

    def export_backup_json(self, target_path: Path | None = None) -> Path | None:
        if target_path is None:
            chosen = filedialog.asksaveasfilename(
                title=tr("backup_export_btn", self.lang),
                defaultextension=".json",
                initialfile=f"SCDownloader_Backup_v{APP_VERSION}.json",
                filetypes=[("JSON Backup", "*.json")],
            )
            if not chosen:
                return None
            target_path = Path(chosen)
        try:
            payload = {
                "app": APP_NAME,
                "version": APP_VERSION,
                "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "settings": config.load_settings(),
                "metadata_blacklist": list(self.blacklist_items),
                "dj_notes": self.notes_panel.export_data(),
            }
            target_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self._set_status(tr("backup_export_ok", self.lang, name=target_path.name), success=True)
            return target_path
        except Exception as exc:
            self._set_status(tr("backup_err", self.lang, err=str(exc)), error=True)
            return None

    def import_backup_json(self, source_path: Path | None = None) -> bool:
        if source_path is None:
            chosen = filedialog.askopenfilename(
                title=tr("backup_import_btn", self.lang),
                filetypes=[("JSON Backup", "*.json")],
            )
            if not chosen:
                return False
            source_path = Path(chosen)
        try:
            data = json.loads(source_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Invalid JSON root")

            if isinstance(data.get("settings"), dict):
                cur = config.load_settings()
                imported_settings = dict(data["settings"])
                mr = imported_settings.get("music_root")
                if mr and not Path(mr).exists():
                    imported_settings.pop("music_root", None)
                cur.update(imported_settings)
                config.save_settings(cur)

            if isinstance(data.get("metadata_blacklist"), list):
                self.blacklist_items = config.set_metadata_blacklist(data["metadata_blacklist"])
            else:
                self.blacklist_items = config.get_metadata_blacklist()

            notes_cnt = 0
            if isinstance(data.get("dj_notes"), dict):
                save_notes_data(data["dj_notes"])
                notes_cnt = len(data["dj_notes"].get("notes") or [])

            self.lang = config.get_lang()
            self.sync_mode = config.get_sync_mode()
            self.sync_folder = config.get_sync_folder()
            self.yt_cookies_mode = config.get_yt_cookies_browser()
            self.subscriber_hq = config.get_subscriber_hq()
            self.audio_format = config.get_audio_format()
            self.bpm_key_enabled = config.get_bpm_key_enabled()
            self.key_notation = config.get_key_notation()
            self.notes_panel.reload_from_disk()
            self.apply_language()
            self._set_status(
                tr("backup_import_ok", self.lang, bl=len(self.blacklist_items), notes=notes_cnt),
                success=True,
            )
            return True
        except Exception as exc:
            self._set_status(tr("backup_err", self.lang, err=str(exc)), error=True)
            return False

    def _remove_blacklist_phrase(self, phrase: str) -> None:
        self.blacklist_items = config.set_metadata_blacklist(
            [p for p in self.blacklist_items if p.lower() != phrase.lower()]
        )
        self._refresh_blacklist_list()

    def _refresh_blacklist_list(self) -> None:
        self.bl_active_lbl.configure(
            text=tr("bl_active_lbl", self.lang, count=len(self.blacklist_items))
        )
        for ch in list(self.bl_list_frame.winfo_children()):
            ch.destroy()

        if not self.blacklist_items:
            ctk.CTkLabel(
                self.bl_list_frame,
                text=tr("bl_empty", self.lang),
                text_color="#64748b",
                font=ctk.CTkFont(size=12),
            ).pack(pady=24)
        else:
            for item in self.blacklist_items:
                row = ctk.CTkFrame(
                    self.bl_list_frame,
                    fg_color=CARD_BG,
                    border_width=1,
                    border_color=CARD_BORDER,
                    corner_radius=8,
                )
                row.pack(fill="x", padx=4, pady=3)
                ctk.CTkLabel(
                    row,
                    text=item,
                    text_color=FG,
                    font=ctk.CTkFont(size=12, weight="bold"),
                    anchor="w",
                ).pack(side="left", fill="x", expand=True, padx=10, pady=6)
                ctk.CTkButton(
                    row,
                    text="✕",
                    width=28,
                    height=24,
                    corner_radius=6,
                    fg_color="#2a1c22",
                    hover_color="#42222c",
                    border_width=1,
                    border_color="#f87171",
                    text_color="#fecaca",
                    font=ctk.CTkFont(size=11, weight="bold"),
                    command=lambda p=item: self._remove_blacklist_phrase(p),
                ).pack(side="right", padx=8, pady=4)

        self._update_blacklist_preview()

    def _update_blacklist_preview(self) -> None:
        sample = self.bl_test_input.get()
        cleaned = blacklist.strip_blacklisted(sample, self.blacklist_items)
        self.bl_test_result_lbl.configure(text=tr("bl_test_result", self.lang, result=cleaned))

    def clean_current_folder_with_blacklist(self) -> None:
        self.player_bar.release_if_using(self.current)
        cnt = blacklist.apply_blacklist_to_folder(self.current, self.root_dir, self.blacklist_items)
        self.load_tracks()
        self.load_history()
        self._set_status(tr("bl_cleaned_msg", self.lang, count=cnt), success=(cnt > 0))

    # ════════════════════════════════════════════════════════════ перетаскивание и чекбоксы #0
    def _on_track_motion(self, e) -> None:
        region = self.tracks.identify_region(e.x, e.y)
        row = self.tracks.identify_row(e.y) if region in ("cell", "tree") else ""
        if self._is_group_row(row):
            row = ""
        if row == self._hover_track_iid:
            return
        if self._hover_track_iid and self.tracks.exists(self._hover_track_iid):
            tags = [t for t in self.tracks.item(self._hover_track_iid, "tags") if t != "hover"]
            self.tracks.item(self._hover_track_iid, tags=tuple(tags))
        self._hover_track_iid = row or None
        if row and self.tracks.exists(row):
            tags = list(self.tracks.item(row, "tags"))
            if "hover" not in tags:
                tags.append("hover")
            self.tracks.item(row, tags=tuple(tags))

    def _on_track_leave(self, _e=None) -> None:
        if self._hover_track_iid and self.tracks.exists(self._hover_track_iid):
            tags = [t for t in self.tracks.item(self._hover_track_iid, "tags") if t != "hover"]
            self.tracks.item(self._hover_track_iid, tags=tuple(tags))
        self._hover_track_iid = None

    def _on_track_fast_check_click(self, e):
        if self._is_check_col_event(self.tracks, e):
            row = self.tracks.identify_row(e.y)
            if row and not self._is_group_row(row):
                self._toggle_check_single(self.tracks, self.checked_tracks, row, self._refresh_track_check_ui)
            return "break"
        return None

    def _enable_drag(self, tree: ttk.Treeview, on_drop):
        st = {"items": [], "start": (0, 0), "moved": False, "row": "", "mod": False, "was_multi_hit": False}

        def press(e):
            region = tree.identify_region(e.x, e.y)
            row = tree.identify_row(e.y)
            is_shift = bool(getattr(e, "state", 0) & 0x0001)
            is_ctrl = bool(getattr(e, "state", 0) & 0x0004)
            st.update(items=[], start=(e.x, e.y), moved=False, row=row, mod=(is_shift or is_ctrl), was_multi_hit=False)
            if region in ("heading", "separator"):
                return None
            if row and self._is_group_row(row):
                return "break"
            if tree is self.tracks and self._is_check_col_event(tree, e):
                if row:
                    self._toggle_check_single(self.tracks, self.checked_tracks, row, self._refresh_track_check_ui)
                return "break"
            if not row:
                return None

            sel = [i for i in tree.selection() if not self._is_group_row(i)]

            # Shift+клик и Ctrl+клик для выделения диапазона / нескольких треков в библиотеке
            if tree is self.tracks and (is_shift or is_ctrl):
                data_rows = self._data_children(self.tracks)
                if is_shift and row in data_rows:
                    anchor = self._track_anchor_iid
                    if not anchor or anchor not in data_rows:
                        anchor = sel[0] if (sel and sel[0] in data_rows) else row
                    self._track_anchor_iid = anchor
                    i1, i2 = data_rows.index(anchor), data_rows.index(row)
                    lo, hi = (i1, i2) if i1 <= i2 else (i2, i1)
                    range_rows = data_rows[lo : hi + 1]
                    if is_ctrl:
                        self.tracks.selection_add(*range_rows)
                    else:
                        self.tracks.selection_set(range_rows)
                elif is_ctrl:
                    if row in sel:
                        self.tracks.selection_remove(row)
                    else:
                        self.tracks.selection_add(row)
                    self._track_anchor_iid = row

                self.tracks.focus(row)
                self._show_cover_for_track(Path(row))
                self._update_action_context()
                cur_sel = [i for i in self.tracks.selection() if not self._is_group_row(i)]
                st["items"] = cur_sel
                return "break"

            if tree is self.tracks:
                self._track_anchor_iid = row
                if self.checked_tracks and row in self.checked_tracks:
                    st["items"] = [i for i in self._data_children(tree) if i in self.checked_tracks]
                    st["was_multi_hit"] = True
                    return "break"

            if row in sel and len(sel) > 1:
                st["items"] = list(sel)
                st["was_multi_hit"] = True
                return "break"
            st["items"] = [row]
            return None

        def motion(e):
            if st["items"] and abs(e.x - st["start"][0]) + abs(e.y - st["start"][1]) > 8:
                st["moved"] = True
                tree.configure(cursor="hand2")

        def release(e):
            tree.configure(cursor="")
            items, moved = st["items"], st["moved"]
            was_mod = st["mod"]
            was_multi = st["was_multi_hit"]
            row_hit = st["row"]
            st["items"] = []
            if not items:
                return
            if not moved:
                if not was_mod and row_hit and not self._is_group_row(row_hit):
                    if tree is self.tracks:
                        if was_multi:
                            tree.selection_set(row_hit)
                        self._show_cover_for_track(Path(row_hit))
                    elif was_multi:
                        tree.selection_set(row_hit)
                self._update_action_context()
                return
            if self.winfo_containing(e.x_root, e.y_root) is self.folders:
                target = self.folders.identify_row(e.y_root - self.folders.winfo_rooty())
                if target:
                    on_drop(items, target)

        tree.bind("<ButtonPress-1>", press)
        tree.bind("<B1-Motion>", motion)
        tree.bind("<ButtonRelease-1>", release)

    def _drop_on_folder(self, items: list[str], target: str):
        self._move_paths([Path(i) for i in items if not self._is_group_row(i)], Path(target))

    # ════════════════════════════════════════════════════════════ обновление списков и настройки
    def refresh(self):
        self.root_dir.mkdir(parents=True, exist_ok=True)
        open_ids = {i for i in self._all_folder_ids() if self.folders.item(i, "open")}
        self.folders.delete(*self.folders.get_children())
        self._insert_folder("", self.root_dir, open_ids, is_root=True)
        if not self.current.is_dir():
            self.current = self.root_dir
        self.folders.selection_set(str(self.current))
        self.folders.see(str(self.current))
        self._update_save_label()
        self.load_tracks()
        self.load_history()

    def _all_folder_ids(self, parent=""):
        for i in self.folders.get_children(parent):
            yield i
            yield from self._all_folder_ids(i)

    def _insert_folder(self, parent: str, path: Path, open_ids: set, is_root=False):
        iid = str(path)
        self.folders.insert(
            parent,
            "end",
            iid=iid,
            open=is_root or iid in open_ids,
            text=("🏠 " if is_root else "📁 ") + (tr("root_suffix", self.lang, name=path.name) if is_root else path.name),
        )
        try:
            subs = library.subfolders(path)
        except OSError:
            subs = []
        for s in subs:
            self._insert_folder(iid, s, open_ids)

    def _on_folder_select(self, _event=None):
        sel = self.folders.selection()
        if sel and Path(sel[0]) != self.current:
            self.current = Path(sel[0])
            self.checked_tracks.clear()
            self._update_save_label()
            self.load_tracks()

    def _target_download_dir(self) -> Path:
        if self.sync_mode:
            folder = Path(self.sync_folder) if self.sync_folder else self.current
            folder.mkdir(parents=True, exist_ok=True)
            return folder
        return self.current

    def get_sync_state(self) -> dict:
        folder = Path(self.sync_folder) if self.sync_folder else self.current
        return {
            "sync_mode": bool(self.sync_mode),
            "sync_folder": str(folder),
            "sync_folder_name": folder.name,
        }

    def apply_sync_from_bridge(self, enabled: bool) -> dict:
        en = bool(enabled)
        if en and not self.sync_folder:
            self.sync_folder = config.set_sync_folder(self.current)
        self.sync_mode = config.set_sync_mode(en)
        self.events.put(("sync_toggle", self.sync_mode))
        return self.get_sync_state()

    def _refresh_format_menu(self) -> None:
        pairs = audio_format_labels(self.lang)
        self._suppress_fmt_cb = True
        try:
            self.fmt_menu.configure(values=[lbl for _, lbl in pairs])
            chosen = next((lbl for code, lbl in pairs if code == self.audio_format), pairs[0][1])
            self.fmt_menu.set(chosen)
        finally:
            self._suppress_fmt_cb = False

    def _on_audio_format_change(self, choice: str) -> None:
        if self._suppress_fmt_cb:
            return
        for code, lbl in audio_format_labels(self.lang):
            if lbl == choice:
                self.audio_format = config.set_audio_format(code)
                break

    def _refresh_bpm_controls(self) -> None:
        if self.bpm_key_enabled:
            self.bpm_btn.configure(
                text=tr("bpm_btn_on", self.lang),
                fg_color="#162a35",
                hover_color="#1d3948",
                border_color="#38bdf8",
                text_color="#bae6fd",
            )
        else:
            self.bpm_btn.configure(
                text=tr("bpm_btn_off", self.lang),
                fg_color=BTN_BG,
                hover_color=BTN_HOVER,
                border_color=BTN_BORDER,
                text_color=MUTED,
            )

    def toggle_bpm_key(self) -> None:
        self.bpm_key_enabled = config.set_bpm_key_enabled(not self.bpm_key_enabled)
        self._refresh_bpm_controls()
        self._set_status(
            tr("msg_bpm_enabled" if self.bpm_key_enabled else "msg_bpm_disabled", self.lang),
            success=self.bpm_key_enabled,
        )

    def _refresh_key_mode_btn(self) -> None:
        if self.key_notation == "musical":
            self.key_mode_btn.configure(
                text=tr("key_mode_musical", self.lang),
                fg_color="#122d2a",
                hover_color="#183d39",
                border_color="#14b8a6",
                text_color="#99f6e4",
            )
        else:
            self.key_mode_btn.configure(
                text=tr("key_mode_camelot", self.lang),
                fg_color=BTN_BG,
                hover_color=BTN_HOVER,
                border_color="#475569",
                text_color="#e2e8f0",
            )

    def toggle_key_notation(self) -> None:
        """Мгновенно переключает все тональности в приложении между Камелотом (8A) и нотами (Am / C)."""
        nxt = "musical" if self.key_notation == "camelot" else "camelot"
        self.key_notation = config.set_key_notation(nxt)
        self._refresh_key_mode_btn()
        self.load_tracks(reload_disk=False)
        self.player_bar.refresh_key_notation()
        self._show_cover_for_track(self._cover_track_path)
        self._set_status(
            tr("msg_key_musical" if nxt == "musical" else "msg_key_camelot", self.lang),
            success=True,
        )

    def _refresh_hq_controls(self):
        if self.subscriber_hq:
            self.hq_btn.configure(
                text=tr("hq_btn_on", self.lang),
                fg_color="#232240",
                hover_color="#2e2d54",
                border_color="#8b5cf6",
                text_color="#ddd6fe",
            )
        else:
            self.hq_btn.configure(
                text=tr("hq_btn_off", self.lang),
                fg_color=BTN_BG,
                hover_color=BTN_HOVER,
                border_color=BTN_BORDER,
                text_color=MUTED,
            )

    def toggle_subscriber_hq(self):
        self.subscriber_hq = config.set_subscriber_hq(not self.subscriber_hq)
        self._refresh_hq_controls()
        if self.subscriber_hq:
            self._set_status(tr("msg_hq_enabled", self.lang), success=True)
        else:
            self._set_status(tr("msg_hq_disabled", self.lang))

    def _refresh_sync_controls(self):
        if self.sync_mode:
            self.sync_btn.configure(
                text=tr("sync_btn_on", self.lang),
                fg_color="#2a1d17",
                hover_color="#38251c",
                border_color=ACCENT,
                text_color="#ffb38a",
            )
        else:
            self.sync_btn.configure(
                text=tr("sync_btn_off", self.lang),
                fg_color=BTN_BG,
                hover_color=BTN_HOVER,
                border_color=BTN_BORDER,
                text_color=MUTED,
            )

    def _refresh_yt_menu(self):
        labels = yt_cookies_labels(self.lang)
        self._suppress_yt_cb = True
        try:
            self.yt_auth_menu.configure(values=[lbl for _, lbl in labels])
            chosen = next((lbl for code, lbl in labels if code == self.yt_cookies_mode), labels[0][1])
            self.yt_auth_menu.set(chosen)
        finally:
            self._suppress_yt_cb = False

    def _on_yt_cookies_change(self, choice: str):
        if self._suppress_yt_cb:
            return
        for code, lbl in yt_cookies_labels(self.lang):
            if lbl == choice:
                self.yt_cookies_mode = config.set_yt_cookies_browser(code)
                break

    def toggle_sync_mode(self):
        next_mode = not self.sync_mode
        if next_mode and not self.sync_folder:
            self.sync_folder = config.set_sync_folder(self.current)
        self.sync_mode = config.set_sync_mode(next_mode)
        self._refresh_sync_controls()
        self._update_save_label()
        target = self._target_download_dir()
        if self.sync_mode:
            self._set_status(tr("msg_sync_enabled", self.lang, path=str(target)), success=True)
        else:
            self._set_status(tr("msg_sync_disabled", self.lang))

    def choose_sync_folder(self):
        initial = self.sync_folder or str(self.current)
        d = filedialog.askdirectory(title=tr("dlg_choose_sync_folder", self.lang), initialdir=initial)
        if d:
            self.sync_folder = config.set_sync_folder(Path(d))
            self.sync_mode = config.set_sync_mode(True)
            self._refresh_sync_controls()
            self._update_save_label()
            self._set_status(tr("msg_sync_enabled", self.lang, path=self.sync_folder), success=True)

    def _pulse_download_btn(self, active: bool):
        if active:
            self.download_btn.configure(border_color="#ffb37a", fg_color="#ff661a")
        else:
            self.download_btn.configure(border_color="#ff7733", fg_color=ACCENT)

    def _update_save_label(self):
        if self.sync_mode:
            target = self._target_download_dir()
            self.save_label.configure(text=tr("save_to_sync", self.lang, path=str(target)), text_color="#ffb38a")
            return
        try:
            rel = self.current.relative_to(self.root_dir)
            shown = f"{self.root_dir.name}\\{rel}" if str(rel) != "." else self.root_dir.name
        except ValueError:
            shown = str(self.current)
        self.save_label.configure(text=tr("save_to", self.lang, path=shown), text_color=MUTED)

    # ════════════════════════════════════════════════════════════ галочки, даты и сортировка
    @staticmethod
    def _sort_menu_label(presets: list[tuple[str, str, bool]], col: str, desc: bool, fallback: str) -> str:
        for label, p_col, p_desc in presets:
            if p_col == col and p_desc == desc:
                return label
        return fallback

    def _sync_heading_indicators(self, tree: ttk.Treeview, titles: dict[str, str], active_col: str, desc: bool):
        arrow = " ▼" if desc else " ▲"
        for col, base_title in titles.items():
            tree.heading(col, text=base_title + (arrow if col == active_col else ""))

    def _update_check_badge(self, tree: ttk.Treeview, checked: set[str], sel_label: ctk.CTkLabel, clear_btn: ctk.CTkButton):
        data_ids = self._data_children(tree)
        total = len(data_ids)
        count = len(checked)
        all_checked = total > 0 and count == total
        tree.heading("#0", image=self._chk_imgs["hdr_on" if all_checked else "hdr_off"])
        if count:
            sel_label.configure(text=tr("selected_badge", self.lang, count=count))
            if not sel_label.winfo_manager():
                sel_label.pack(side="left", padx=(10, 0))
            if not clear_btn.winfo_manager():
                clear_btn.pack(side="left", padx=(6, 0))
        else:
            sel_label.configure(text="")
            if clear_btn.winfo_manager():
                clear_btn.pack_forget()
            if sel_label.winfo_manager():
                sel_label.pack_forget()

    def _apply_row_check_visual(self, tree: ttk.Treeview, iid: str, is_checked: bool):
        if self._is_group_row(iid):
            return
        tree.item(iid, image=self._chk_imgs["on" if is_checked else "off"])
        tags = [t for t in tree.item(iid, "tags") if t != "checked"]
        if is_checked:
            tags.append("checked")
        tree.item(iid, tags=tuple(tags))

    def _toggle_check_single(self, tree: ttk.Treeview, checked: set[str], iid: str, refresh_ui_fn):
        if self._is_group_row(iid):
            return
        if iid in checked:
            checked.discard(iid)
        else:
            checked.add(iid)
        self._apply_row_check_visual(tree, iid, iid in checked)
        refresh_ui_fn()

    def _toggle_check_selected(self, tree: ttk.Treeview, checked: set[str], refresh_ui_fn):
        sel = [i for i in tree.selection() if not self._is_group_row(i)]
        if not sel:
            return "break"
        mark = any(i not in checked for i in sel)
        for iid in sel:
            if mark:
                checked.add(iid)
            else:
                checked.discard(iid)
            self._apply_row_check_visual(tree, iid, iid in checked)
        refresh_ui_fn()
        return "break"

    def _toggle_all_checks(self, tree: ttk.Treeview, checked: set[str], refresh_ui_fn):
        children = self._data_children(tree)
        if not children:
            return
        if len(checked) == len(children):
            checked.clear()
        else:
            checked.update(children)
        for iid in children:
            self._apply_row_check_visual(tree, iid, iid in checked)
        refresh_ui_fn()

    def _clear_checks(self, tree: ttk.Treeview, checked: set[str], refresh_ui_fn):
        if not checked:
            return
        checked.clear()
        for iid in self._data_children(tree):
            self._apply_row_check_visual(tree, iid, False)
        refresh_ui_fn()

    def _refresh_track_check_ui(self):
        self._update_check_badge(self.tracks, self.checked_tracks, self.track_sel_label, self.track_clear_sel_btn)
        self._update_action_context()
        self._sync_t_head_layout()

    def _refresh_hist_check_ui(self):
        self._update_check_badge(self.hist, self.checked_hist, self.hist_sel_label, self.hist_clear_sel_btn)

    def _toggle_all_tracks_check(self):
        self._toggle_all_checks(self.tracks, self.checked_tracks, self._refresh_track_check_ui)

    def _toggle_all_hist_check(self):
        self._toggle_all_checks(self.hist, self.checked_hist, self._refresh_hist_check_ui)

    def _on_hist_press(self, e):
        region = self.hist.identify_region(e.x, e.y)
        if region in ("heading", "separator"):
            return None
        row = self.hist.identify_row(e.y)
        if row and self._is_group_row(row):
            return "break"
        if self._is_check_col_event(self.hist, e):
            if row:
                self._toggle_check_single(self.hist, self.checked_hist, row, self._refresh_hist_check_ui)
            return "break"
        if not row:
            return None

        is_shift = bool(getattr(e, "state", 0) & 0x0001)
        is_ctrl = bool(getattr(e, "state", 0) & 0x0004)
        data_rows = self._data_children(self.hist)
        sel = [i for i in self.hist.selection() if not self._is_group_row(i)]
        if is_shift and row in data_rows:
            anchor = self._hist_anchor_iid
            if not anchor or anchor not in data_rows:
                anchor = sel[0] if (sel and sel[0] in data_rows) else row
            self._hist_anchor_iid = anchor
            i1, i2 = data_rows.index(anchor), data_rows.index(row)
            lo, hi = (i1, i2) if i1 <= i2 else (i2, i1)
            range_rows = data_rows[lo : hi + 1]
            if is_ctrl:
                self.hist.selection_add(*range_rows)
            else:
                self.hist.selection_set(range_rows)
            self.hist.focus(row)
            self._on_hist_select()
            return "break"
        if is_ctrl:
            if row in sel:
                self.hist.selection_remove(row)
            else:
                self.hist.selection_add(row)
            self._hist_anchor_iid = row
            self.hist.focus(row)
            self._on_hist_select()
            return "break"

        self._hist_anchor_iid = row
        return None

    def _on_hist_double_click(self, e):
        """Двойной клик по чекбоксу переключает галочку, а по строке трека — запускает его в мини-плеере."""
        row = self.hist.identify_row(e.y)
        if row and self._is_group_row(row):
            return "break"
        if self._is_check_col_event(self.hist, e):
            if row:
                self._toggle_check_single(self.hist, self.checked_hist, row, self._refresh_hist_check_ui)
            return "break"
        region = self.hist.identify_region(e.x, e.y)
        if row and region in ("cell", "tree"):
            self.play_history_selected(e)
            return "break"
        return None

    def _on_track_search(self, _e=None) -> None:
        self._track_search_query = self.track_search_entry.get().strip().lower()
        self.load_tracks(reload_disk=False)

    def _track_sort_key(self, t: dict):
        col = self.track_sort_col
        name_key = t["name"].lower()
        if col == "bpm":
            return (t.get("bpm_int", 0), name_key)
        if col == "key":
            return (audio_analysis.camelot_sort_order(t.get("key", "")), name_key)
        if col == "dur":
            return (t.get("duration_sec", 0), name_key)
        if col == "bitrate":
            return (t.get("bitrate_kbps", 0), name_key)
        if col == "size":
            return (t.get("size_mb", 0.0), name_key)
        if col == "date":
            return (t.get("mtime", 0.0), name_key)
        return (name_key,)

    def _hist_sort_key(self, r):
        col = self.hist_sort_col
        rid = r["id"]
        if col == "title":
            return ((r["title"] or r["url"] or "").lower(), rid)
        if col == "artist":
            return ((r["artist"] or "").lower(), (r["title"] or "").lower(), rid)
        if col == "status":
            st_map = history_status_map(self.lang)
            label = st_map.get(r["status"], st_map["error"])[0]
            if r["status"] == "ok_alt":
                src_col = r["source_url"] if "source_url" in r.keys() else ""
                prov_lbl = library.provider_name_for_url(src_col or "")
                if prov_lbl:
                    orig_lbl = "YT" if downloader.is_youtube_url(r["url"] or "") else "SC"
                    label = f"✓ {orig_lbl} → {prov_lbl}".lower()
            return (label, r["downloaded_at"] or "", rid)
        return (r["downloaded_at"] or "", rid)

    def _on_track_heading_click(self, col: str):
        if self.track_sort_col == col:
            self.track_sort_desc = not self.track_sort_desc
        else:
            self.track_sort_col = col
            self.track_sort_desc = col != "name"
        self.load_tracks(reload_disk=False)

    def _on_track_sort_menu(self, choice: str):
        if self._suppress_sort_cb:
            return
        for label, col, desc in track_sort_presets(self.lang):
            if label == choice:
                self.track_sort_col = col
                self.track_sort_desc = desc
                self.load_tracks(reload_disk=False)
                break

    def _on_hist_heading_click(self, col: str):
        if self.hist_sort_col == col:
            self.hist_sort_desc = not self.hist_sort_desc
        else:
            self.hist_sort_col = col
            self.hist_sort_desc = col == "date"
        self.load_history(reload_db=False)

    def _on_hist_sort_menu(self, choice: str):
        if self._suppress_sort_cb:
            return
        for label, col, desc in hist_sort_presets(self.lang):
            if label == choice:
                self.hist_sort_col = col
                self.hist_sort_desc = desc
                self.load_history(reload_db=False)
                break

    def load_tracks(self, reload_disk: bool = True):
        """
        Загружает список треков папки с отображением тональности в выбранной нотации,
        относительной даты добавления («1 неделю назад»…) и горизонтальных разделов времени.
        """
        if reload_disk:
            try:
                self._tracks_items = library.tracks(self.current)
            except OSError:
                self._tracks_items = []

        existing = {str(t["path"]) for t in self._tracks_items}
        self.checked_tracks &= existing
        self._hover_track_iid = None

        q = self._track_search_query
        items = [t for t in self._tracks_items if not q or q in t["name"].lower()]
        sorted_items = sorted(items, key=self._track_sort_key, reverse=self.track_sort_desc)
        last_str = str(self._last_downloaded_path) if self._last_downloaded_path else ""
        now_ts = time.time()

        # Подсчёт треков в каждом временном диапазоне для заголовков разделов
        bucket_counts: dict[int, int] = {}
        age_meta: list[tuple[str, int, str]] = []
        for t in sorted_items:
            b_key, b_title, rel_lbl = library.relative_age_info(t.get("mtime", now_ts), self.lang, now_ts)
            age_meta.append((rel_lbl, b_key, b_title))
            bucket_counts[b_key] = bucket_counts.get(b_key, 0) + 1

        show_date_groups = self.track_sort_col == "date" and len(sorted_items) > 0
        last_bucket = None

        prev_sel = [i for i in self.tracks.selection() if not self._is_group_row(i)]
        try:
            prev_y = float(self.tracks.yview()[0])
        except Exception:
            prev_y = 0.0

        self.tracks.delete(*self.tracks.get_children())
        for idx, (t, (rel_lbl, b_key, b_title)) in enumerate(zip(sorted_items, age_meta)):
            if show_date_groups and b_key != last_bucket:
                last_bucket = b_key
                grp_iid = f"{_GROUP_PREFIX}tr:{b_key}:{idx}"
                cnt_b = bucket_counts.get(b_key, 0)
                self.tracks.insert(
                    "",
                    "end",
                    iid=grp_iid,
                    tags=("date_group",),
                    values=(f"━━  {b_title.upper()}  ({cnt_b})  ━━", "", "", "", "", "", b_title),
                )

            iid = str(t["path"])
            is_chk = iid in self.checked_tracks
            is_new = bool(last_str and iid == last_str)
            zebra = "even" if idx % 2 else "odd"
            tags = [zebra]
            if is_chk:
                tags.append("checked")
            if is_new:
                tags.append("just_downloaded")
            prefix = "✦ " if is_new else "🎵 "
            raw_key = t.get("key") or ""
            disp_key = audio_analysis.format_key(raw_key, self.key_notation) if raw_key else "—"
            self.tracks.insert(
                "",
                "end",
                iid=iid,
                image=self._chk_imgs["on" if is_chk else "off"],
                tags=tuple(tags),
                values=(
                    prefix + t["name"],
                    t.get("bpm") or "—",
                    disp_key or "—",
                    t["duration"],
                    t["bitrate"],
                    f'{t["size_mb"]:.1f}',
                    rel_lbl,
                ),
            )

        col_titles = track_col_titles(self.lang)
        presets = track_sort_presets(self.lang)
        self.count_label.configure(text=tr("tracks_count", self.lang, count=len(sorted_items)))
        self._sync_heading_indicators(self.tracks, col_titles, self.track_sort_col, self.track_sort_desc)
        self._suppress_sort_cb = True
        try:
            preset_lbl = self._sort_menu_label(
                presets,
                self.track_sort_col,
                self.track_sort_desc,
                f"{col_titles.get(self.track_sort_col, tr('sort_fallback', self.lang))} {'▼' if self.track_sort_desc else '▲'}",
            )
            self.track_sort_menu.set(preset_lbl)
        finally:
            self._suppress_sort_cb = False
        if prev_sel:
            restored = [i for i in prev_sel if self.tracks.exists(i)]
            if restored:
                try:
                    self.tracks.selection_set(restored)
                except tk.TclError:
                    pass
        if prev_y > 0.0:
            try:
                self.tracks.yview_moveto(prev_y)
            except tk.TclError:
                pass
        self._refresh_track_check_ui()

    def load_history(self, reload_db: bool = True):
        if reload_db:
            self._hist_items = db.all_items()

        existing = {str(r["id"]) for r in self._hist_items}
        self.checked_hist &= existing

        sorted_rows = sorted(self._hist_items, key=self._hist_sort_key, reverse=self.hist_sort_desc)
        st_map = history_status_map(self.lang)
        now_ts = time.time()

        bucket_counts: dict[int, int] = {}
        age_meta: list[tuple[str, int, str]] = []
        for r in sorted_rows:
            ts = library.parse_history_timestamp(r["downloaded_at"] or "")
            b_key, b_title, rel_lbl = library.relative_age_info(ts, self.lang, now_ts)
            age_meta.append((rel_lbl, b_key, b_title))
            bucket_counts[b_key] = bucket_counts.get(b_key, 0) + 1

        show_date_groups = self.hist_sort_col == "date" and len(sorted_rows) > 0
        last_bucket = None

        prev_sel = [i for i in self.hist.selection() if not self._is_group_row(i)]
        try:
            prev_y = float(self.hist.yview()[0])
        except Exception:
            prev_y = 0.0

        self.hist.delete(*self.hist.get_children())
        self.hist_rows = {}
        for idx, (r, (rel_lbl, b_key, b_title)) in enumerate(zip(sorted_rows, age_meta)):
            if show_date_groups and b_key != last_bucket:
                last_bucket = b_key
                grp_iid = f"{_GROUP_PREFIX}hi:{b_key}:{idx}"
                cnt_b = bucket_counts.get(b_key, 0)
                self.hist.insert(
                    "",
                    "end",
                    iid=grp_iid,
                    tags=("date_group",),
                    values=(f"━━  {b_title.upper()}  ({cnt_b})  ━━", "", b_title, ""),
                )

            iid = str(r["id"])
            self.hist_rows[iid] = r
            is_chk = iid in self.checked_hist
            label = st_map.get(r["status"], st_map["error"])[0]
            if r["status"] == "ok_alt":
                src_col = r["source_url"] if "source_url" in r.keys() else ""
                prov_lbl = library.provider_name_for_url(src_col or "")
                if prov_lbl:
                    orig_lbl = "YT" if downloader.is_youtube_url(r["url"] or "") else "SC"
                    label = f"✓ {orig_lbl} → {prov_lbl}"
            tags = (r["status"], "checked") if is_chk else (r["status"],)
            self.hist.insert(
                "",
                "end",
                iid=iid,
                image=self._chk_imgs["on" if is_chk else "off"],
                tags=tags,
                values=(
                    r["title"] or r["url"],
                    r["artist"] or "",
                    rel_lbl,
                    label,
                ),
            )

        col_titles = hist_col_titles(self.lang)
        presets = hist_sort_presets(self.lang)
        self.hist_count_label.configure(text=tr("hist_count", self.lang, count=len(sorted_rows)))
        self._sync_heading_indicators(self.hist, col_titles, self.hist_sort_col, self.hist_sort_desc)
        self._suppress_sort_cb = True
        try:
            preset_lbl = self._sort_menu_label(
                presets,
                self.hist_sort_col,
                self.hist_sort_desc,
                f"{col_titles.get(self.hist_sort_col, tr('sort_fallback', self.lang))} {'▼' if self.hist_sort_desc else '▲'}",
            )
            self.hist_sort_menu.set(preset_lbl)
        finally:
            self._suppress_sort_cb = False
        if prev_sel:
            restored = [i for i in prev_sel if self.hist.exists(i)]
            if restored:
                try:
                    self.hist.selection_set(restored)
                except tk.TclError:
                    pass
        if prev_y > 0.0:
            try:
                self.hist.yview_moveto(prev_y)
            except tk.TclError:
                pass
        self._refresh_hist_check_ui()

    def _on_hist_select(self, _e=None):
        raw_sel = list(self.hist.selection())
        grp_sel = [i for i in raw_sel if self._is_group_row(i)]
        if grp_sel:
            try:
                self.hist.selection_remove(*grp_sel)
            except tk.TclError:
                pass
        sel = [i for i in self.hist.selection() if not self._is_group_row(i)]
        if len(sel) == 1:
            r = self.hist_rows.get(sel[0])
            if r:
                self._hist_info_is_default = False
                self.hist_info.configure(text=r["url"] + (f"\n{r['error']}" if r["error"] else ""))

    # ════════════════════════════════════════════════════════════ скачивание и мост
    def _set_entry_text_immediate(self, text: str) -> None:
        if text:
            try:
                self.entry._deactivate_placeholder()
                self.entry._entry.delete(0, "end")
                self.entry._entry.insert(0, text)
                self.entry._entry.icursor("end")
                return
            except Exception:
                pass
            self.entry.delete(0, "end")
            self.entry.insert(0, text)
        else:
            self.entry.delete(0, "end")

    def paste(self):
        raw = _read_clipboard_text(self)
        clean = _extract_best_paste_text(raw)
        if not clean:
            self._set_status(tr("msg_clipboard_empty", self.lang), error=True)
            return
        self._set_entry_text_immediate(clean)
        self._sync_wav_btn_highlight()
        self._set_status(tr("msg_pasted", self.lang))

    def start_download(self, audio_format: str | None = None):
        url = self.entry.get().strip()
        if not url:
            self._set_status(tr("msg_paste_first", self.lang), error=True)
            return
        if not downloader.is_valid_url(url):
            self._set_status(tr("err_invalid_url", self.lang), error=True)
            return
        fmt = config.normalize_audio_format(audio_format or self.audio_format)
        self._set_entry_text_immediate("")
        self._sync_wav_btn_highlight()
        if downloader.is_playlist_url(url):
            self._open_playlist_picker_async(url, fmt)
            return
        self._enqueue(url, audio_format=fmt)

    def start_youtube_wav_download(self):
        url = self.entry.get().strip()
        if not url:
            self._set_status(tr("msg_paste_first", self.lang), error=True)
            return
        if not downloader.is_valid_url(url):
            self._set_status(tr("err_invalid_url", self.lang), error=True)
            return
        self.start_download(audio_format="wav")

    def _open_playlist_picker_async(self, url: str, fmt: str) -> None:
        if self._loading_playlist:
            return
        self._loading_playlist = True
        self._pulse_download_btn(True)
        self._set_status(tr("dl_playlist_loading", self.lang))
        hq = self.subscriber_hq

        def _job():
            try:
                pl_data = downloader.extract_playlist_items(url, subscriber_hq=hq)
                self.events.put(("playlist_loaded", pl_data, fmt))
            except Exception as exc:
                self.events.put(("playlist_error", str(exc) or exc.__class__.__name__))

        threading.Thread(target=_job, name="playlist-fetch", daemon=True).start()

    def _show_playlist_dialog(self, pl_data: dict, fmt: str) -> None:
        self._loading_playlist = False
        self._pulse_download_btn(False)
        dlg = PlaylistPickerDialog(self, pl_data, default_format=fmt, lang=self.lang)
        self.wait_window(dlg)
        if dlg.selected_urls:
            pl_dest: Path | None = None
            if dlg.save_in_subdir:
                pl_name = downloader._safe_stem(str(pl_data.get("title") or "Playlist"), "Playlist")
                pl_dest = self._target_download_dir() / pl_name
            for item_url in dlg.selected_urls:
                self._enqueue(
                    item_url,
                    audio_format=dlg.chosen_format,
                    is_playlist_item=True,
                    dest_dir=pl_dest,
                )
            self._set_status(tr("pl_queued_msg", self.lang, count=len(dlg.selected_urls)), success=True)
        else:
            self._set_status(tr("status_ready", self.lang))

    def _enqueue(
        self,
        url: str,
        audio_format: str | None = None,
        subscriber_hq: bool | None = None,
        sc_oauth_token: str | None = None,
        is_playlist_item: bool = False,
        dest_dir: Path | None = None,
    ):
        fmt = config.normalize_audio_format(audio_format or self.audio_format)
        hq = self.subscriber_hq if subscriber_hq is None else bool(subscriber_hq)
        target_dir = dest_dir if dest_dir is not None else self._target_download_dir()
        self.jobs.put(
            (url, target_dir, None, None, fmt, hq, sc_oauth_token, is_playlist_item)
        )
        self.progress.set(0)
        self._pulse_download_btn(True)
        self._set_status(tr("msg_queued", self.lang, count=self.jobs.qsize()))

    @staticmethod
    def _sanitize_bridge_subdir(raw: str) -> tuple[bool, str]:
        val = str(raw or "").strip()
        if not val:
            return True, ""
        if "\x00" in val or "/" in val or "\\" in val or ":" in val or val in (".", "..") or ".." in val:
            return False, ""
        safe = downloader._safe_stem(val, "")
        if not safe or safe in (".", ".."):
            return False, ""
        return True, safe

    def _resolve_bridge_dest_dir(
        self,
        target_dir: str | None = None,
        playlist_subdir: str | None = None,
        *,
        use_custom_fallback: bool = False,
    ) -> tuple[bool, Path | None, str]:
        t_raw = str(target_dir or "").strip()
        if t_raw:
            if "\x00" in t_raw:
                return False, None, "Invalid target directory"
            p = Path(t_raw)
            if ".." in p.parts or not p.is_absolute():
                return False, None, "Invalid target directory"
            base = p
        elif use_custom_fallback:
            custom = config.get_custom_bridge_folder()
            base = Path(custom) if custom else self._target_download_dir()
        else:
            base = self._target_download_dir()

        s_raw = str(playlist_subdir or "").strip()
        if s_raw:
            ok_sub, safe_sub = self._sanitize_bridge_subdir(s_raw)
            if not ok_sub:
                return False, None, "Invalid playlist_subdir"
            dest = base / safe_sub
            try:
                if not library.is_within(dest.resolve(), base.resolve()):
                    return False, None, "Path traversal denied"
            except OSError:
                return False, None, "Invalid playlist_subdir"
            return True, dest, ""
        return True, base, ""

    def download_from_bridge(
        self,
        url: str,
        audio_format: str = "mp3",
        subscriber_hq: bool | None = None,
        sc_oauth_token: str | None = None,
        target_dir: str | None = None,
        playlist_subdir: str | None = None,
    ) -> dict:
        ok_dir, dest, err_msg = self._resolve_bridge_dest_dir(
            target_dir, playlist_subdir, use_custom_fallback=False
        )
        if not ok_dir or dest is None:
            return {"ok": False, "error": err_msg or "Invalid target directory"}
        done_event = threading.Event()
        result_box: dict = {}
        fmt = config.normalize_audio_format(audio_format)
        hq = self.subscriber_hq if subscriber_hq is None else bool(subscriber_hq)
        self.jobs.put(
            (url, dest, done_event, result_box, fmt, hq, sc_oauth_token, False)
        )
        if not done_event.wait(timeout=120):
            return {"ok": False, "error": tr("msg_bridge_timeout", self.lang)}
        return result_box

    def pick_folder_from_bridge(self) -> dict:
        """Открывает стандартный диалог выбора папки строго в главном потоке Tkinter."""
        done_event = threading.Event()
        result_box: dict = {}
        self.events.put(("bridge_pick_folder", done_event, result_box))
        if not done_event.wait(timeout=120):
            return {"ok": False, "error": tr("msg_bridge_timeout", self.lang)}
        return result_box

    def save_file_from_bridge(
        self,
        body: bytes,
        filename: str,
        target_dir: str = "",
        subdir: str = "",
    ) -> dict:
        """Атомарно сохраняет готовый аудиофайл от браузерного расширения в произвольную папку ПК."""
        if not body:
            return {"ok": False, "status": 400, "error": "Empty file body"}

        raw_name = str(filename or "").strip()
        if not raw_name:
            raw_name = "track.mp3"
        if "\x00" in raw_name or "/" in raw_name or "\\" in raw_name or ":" in raw_name:
            return {"ok": False, "status": 400, "error": "Invalid filename"}
        p_name = Path(raw_name)
        if ".." in p_name.parts or p_name.name in ("", ".", ".."):
            return {"ok": False, "status": 400, "error": "Invalid filename"}

        ext = p_name.suffix.lower()
        if ext not in downloader.ALLOWED_OUTPUT_EXTS:
            ext = ".mp3"
        stem = downloader._safe_stem(p_name.stem, "track")

        ok_dir, dest, err_msg = self._resolve_bridge_dest_dir(
            target_dir, subdir, use_custom_fallback=True
        )
        if not ok_dir or dest is None:
            return {"ok": False, "status": 400, "error": err_msg or "Invalid destination"}

        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "status": 422, "error": str(exc) or "Cannot create folder"}

        tmp_path: Path | None = None
        save_lock = getattr(self, "_bridge_save_lock", None) or _FALLBACK_BRIDGE_SAVE_LOCK
        try:
            fd, tmp_name = tempfile.mkstemp(prefix=".scdl_tmp_", suffix=ext, dir=str(dest))
            tmp_path = Path(tmp_name)
            with os.fdopen(fd, "wb") as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())

            # Атомарно выбираем свободное имя и переносим временный файл под блокировкой (защита от TOCTOU)
            with save_lock:
                candidate = dest / f"{stem}{ext}"
                if candidate.exists():
                    for idx in range(2, 10000):
                        alt = dest / f"{stem} ({idx}){ext}"
                        if not alt.exists():
                            candidate = alt
                            break
                    else:
                        candidate = dest / f"{stem} ({int(time.time() * 1000) % 1000000}){ext}"
                os.replace(tmp_path, candidate)
                tmp_path = None
        except Exception as exc:
            return {"ok": False, "status": 500, "error": str(exc) or "Failed to write file"}
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

        title = candidate.stem
        artist = ""
        if " - " in candidate.stem:
            artist, title = [s.strip() for s in candidate.stem.split(" - ", 1)]
        try:
            mf = MutagenFile(str(candidate))
            tags = getattr(mf, "tags", None)
            if tags:
                t_val = tags.get("TIT2") or tags.get("title")
                a_val = tags.get("TPE1") or tags.get("artist")
                if t_val:
                    t_txt = getattr(t_val, "text", t_val)
                    if isinstance(t_txt, list) and t_txt:
                        title = str(t_txt[0]).strip() or title
                    elif t_txt:
                        title = str(t_txt).strip() or title
                if a_val:
                    a_txt = getattr(a_val, "text", a_val)
                    if isinstance(a_txt, list) and a_txt:
                        artist = str(a_txt[0]).strip() or artist
                    elif a_txt:
                        artist = str(a_txt).strip() or artist
        except Exception:
            pass

        self.events.put(("bridge_file_saved", candidate, title, artist))
        return {
            "ok": True,
            "path": str(candidate),
            "filename": candidate.name,
            "title": title,
            "artist": artist,
        }

    def _sel_hist(self) -> list[str]:
        if self.checked_hist:
            return [iid for iid in self._data_children(self.hist) if iid in self.checked_hist]
        return [iid for iid in self.hist.selection() if not self._is_group_row(iid)]

    def redownload(self):
        sel = self._sel_hist()
        if not sel:
            self._set_status(tr("msg_select_hist", self.lang), error=True)
            return
        for iid in sel:
            row = self.hist_rows.get(iid)
            if row:
                fp_val = row["path"] if ("path" in row.keys() and row["path"]) else ""
                if fp_val:
                    self.player_bar.release_if_using(Path(fp_val))
                self._enqueue(row["url"])

    def copy_link(self):
        sel = self._sel_hist()
        if not sel:
            self._set_status(tr("msg_select_hist", self.lang), error=True)
            return
        self.clipboard_clear()
        self.clipboard_append("\n".join(self.hist_rows[i]["url"] for i in sel if i in self.hist_rows))
        self._set_status(tr("msg_copied_links", self.lang, count=len(sel)))

    def delete_history_item(self):
        sel = self._sel_hist()
        if not sel:
            self._set_status(tr("msg_select_hist", self.lang), error=True)
            return
        if messagebox.askyesno(APP_NAME, tr("ask_del_hist", self.lang, count=len(sel))):
            db.delete_many([int(iid) for iid in sel])
            self.checked_hist.difference_update(sel)
            self.load_history()
            self._set_status(tr("msg_deleted_hist", self.lang, count=len(sel)))

    def clear_history(self):
        total = len(self.hist_rows)
        if not total:
            self._set_status(tr("msg_hist_already_empty", self.lang))
            return
        if messagebox.askyesno(APP_NAME, tr("ask_clear_hist", self.lang, count=total)):
            db.clear_all()
            self.checked_hist.clear()
            self.load_history()
            self._hist_info_is_default = True
            self.hist_info.configure(text=tr("hist_hint", self.lang))
            self._set_status(tr("msg_hist_cleared", self.lang))

    def _worker(self):
        while True:
            job = self.jobs.get()
            if len(job) == 8:
                url, dest, done_event, result_box, audio_format, hq, sc_token, is_pl = job
            else:
                url, dest, done_event, result_box, audio_format, hq, sc_token = job
                is_pl = False
            try:
                res = downloader.download(
                    url,
                    dest,
                    lambda p, t: self.events.put(("progress", p, t)),
                    audio_format=audio_format,
                    subscriber_hq=hq,
                    sc_oauth_token=sc_token,
                )
                self.events.put(("done", url, res))
                if result_box is not None:
                    result_box.update(
                        {
                            "ok": True,
                            "title": res.get("title", ""),
                            "artist": res.get("artist", ""),
                            "path": res.get("path", ""),
                            "source": res.get("source", "soundcloud"),
                            "ext": res.get("ext", audio_format or "mp3"),
                            "bpm": res.get("bpm", ""),
                            "key": res.get("key", ""),
                            "source_stream": res.get("source_stream", ""),
                            "stream_chain": res.get("stream_chain", ""),
                        }
                    )
            except downloader.PlaylistDetectedError as e:
                if done_event is None:
                    self.events.put(("playlist_detected", e.url, audio_format))
                else:
                    result_box.update({"ok": False, "error": str(e)})
            except downloader.TrackUnavailableError as e:
                self.events.put(("unavailable", url, e))
                if result_box is not None:
                    result_box.update({"ok": False, "error": str(e)})
            except Exception as e:
                msg = str(e) or e.__class__.__name__
                self.events.put(("error", url, msg))
                if result_box is not None:
                    result_box.update({"ok": False, "error": msg})
            finally:
                if done_event is not None:
                    done_event.set()
            if is_pl and not self.jobs.empty():
                time.sleep(1.2)

    def _poll(self):
        if self._closing:
            return
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "progress":
                    _, pct, text = ev
                    self.progress.set(pct)
                    self._pulse_download_btn(True)
                    q_cnt = self.jobs.qsize()
                    pending = tr("msg_pending_suffix", self.lang, count=q_cnt) if q_cnt else ""
                    self._set_status(text + pending)
                elif kind == "player_auto_unloaded":
                    self.player_bar.unload_track()
                elif kind == "bpm_batch_step":
                    _, done_n, total_n, stem_n, updated_path = ev
                    self.progress.set(min(0.98, done_n / max(1, total_n)))
                    self._set_status(
                        tr("msg_bpm_batch_progress", self.lang, done=done_n, total=total_n, name=stem_n)
                    )
                    if updated_path is not None:
                        self._refresh_single_track_row(updated_path)
                elif kind == "bpm_batch_done":
                    _, total_n = ev
                    self.progress.set(1.0)
                    self.progress.burst()
                    self.load_tracks(reload_disk=True)
                    self._show_cover_for_track(self._cover_track_path)
                    self._set_status(tr("msg_bpm_batch_done", self.lang, count=total_n), success=True)
                elif kind == "sync_toggle":
                    self._refresh_sync_controls()
                    self._update_save_label()
                elif kind == "bridge_pick_folder":
                    _, done_event, result_box = ev
                    try:
                        initial = config.get_custom_bridge_folder() or str(self._target_download_dir())
                        try:
                            self.lift()
                            self.focus_force()
                        except tk.TclError:
                            pass
                        chosen = filedialog.askdirectory(
                            parent=self,
                            title=tr("dlg_choose_bridge_folder", self.lang),
                            initialdir=initial,
                        )
                        if chosen:
                            saved = config.set_custom_bridge_folder(Path(chosen))
                            result_box.update({
                                "ok": True,
                                "cancelled": False,
                                "path": saved,
                                "name": Path(saved).name,
                            })
                        else:
                            result_box.update({"ok": True, "cancelled": True, "path": "", "name": ""})
                    except Exception as exc:
                        result_box.update({"ok": False, "error": str(exc) or "Folder dialog failed"})
                    finally:
                        done_event.set()
                elif kind == "bridge_file_saved":
                    _, saved_path, b_title, b_artist = ev
                    name = f"{b_artist} — {b_title}" if b_artist else b_title
                    db.save(
                        str(saved_path),
                        "ok",
                        b_title,
                        b_artist,
                        str(saved_path),
                        error="Browser Bridge",
                    )
                    self._set_status(tr("done_sc_shown", self.lang, name=name), success=True)
                    self._boost_folder_pulse()
                    if isinstance(saved_path, Path) and saved_path.exists():
                        self._last_downloaded_path = saved_path
                        self._show_last_dl_banner(saved_path)
                        if library.is_within(saved_path.parent, self.root_dir):
                            self.current = saved_path.parent
                            if self.folders.exists(str(self.current)):
                                self.folders.selection_set(str(self.current))
                                self.folders.see(str(self.current))
                            self._update_save_label()
                    self.load_tracks()
                    self.load_history()
                    if isinstance(saved_path, Path):
                        self._highlight_downloaded_track(saved_path)
                elif kind == "update_checked":
                    self._apply_update_result(ev[1], ev[2])
                elif kind == "self_update_done":
                    self._installing_update = False
                    info = ev[1]
                    self.progress.set(1.0)
                    self._pulse_download_btn(False)
                    if info.get("mode") == "restart":
                        self._on_close(instant=True, hard_exit=True)
                        return
                    self._set_status(
                        tr("msg_self_update_dev", self.lang, ver=info.get("version") or ""),
                        success=True,
                    )
                elif kind == "self_update_err":
                    self._installing_update = False
                    self.progress.set(0)
                    self._pulse_download_btn(False)
                    logger.error(f"Ошибка автоустановки обновления: {ev[1]}")
                    self._set_status(tr("msg_self_update_err", self.lang, err=ev[1]), error=True)
                    webbrowser.open(self._update_info.get("url") or config.GITHUB_RELEASES_URL)
                elif kind == "playlist_detected":
                    _, pl_url, fmt = ev
                    self._open_playlist_picker_async(pl_url, fmt)
                elif kind == "playlist_loaded":
                    _, pl_data, fmt = ev
                    self._show_playlist_dialog(pl_data, fmt)
                elif kind == "playlist_error":
                    self._loading_playlist = False
                    self._pulse_download_btn(False)
                    logger.error(f"Ошибка загрузки плейлиста: {ev[1]}")
                    self._set_status(tr("msg_error_prefix", self.lang, msg=ev[1]), error=True)
                elif kind == "done":
                    self._on_done(ev[1], ev[2])
                    locked = downloader.consume_cookie_lock_warning()
                    if locked and self.subscriber_hq:
                        self._set_status(tr("warn_chromium_cookies", self.lang, browser=locked))
                elif kind == "unavailable":
                    _, url, err = ev
                    downloader.consume_cookie_lock_warning()
                    logger.warn(f"Трек недоступен (DRM/регион): {url} — {err}")
                    db.save(url, "drm", err.title, err.artist, error=str(err))
                    self.progress.set(0)
                    self._pulse_download_btn(False)
                    self._set_status(f"🔒 {str(err)}", error=True)
                    self.load_history()
                elif kind == "error":
                    _, url, msg = ev
                    locked = downloader.consume_cookie_lock_warning()
                    if locked:
                        msg = f"{msg}  ({tr('warn_chromium_cookies', self.lang, browser=locked)})"
                    logger.error(f"Ошибка скачивания ({url}): {msg}")
                    db.save(url, "error", error=msg)
                    self.progress.set(0)
                    self._pulse_download_btn(False)
                    self._set_status(tr("msg_error_prefix", self.lang, msg=msg), error=True)
                    self.load_history()
        except queue.Empty:
            pass
        if self._active_tab == "logs":
            self.logs_page.refresh_if_needed()
        if not self._closing:
            self._poll_after = self.after(100, self._poll)

    def _on_done(self, url: str, res: dict):
        name = f"{res['artist']} — {res['title']}" if res.get("artist") else res.get("title", "")
        src = res.get("source")
        if src == "yt_fallback":
            note = tr(
                "done_yt_fallback_note",
                self.lang,
                reason=res.get("restriction") or tr("restr_unavailable", self.lang),
                url=res.get("yt_url") or "",
                diff=float(res.get("yt_diff") or 0.0),
            )
            status, shown = "ok_yt", tr("done_yt_fallback_shown", self.lang, name=name)
        elif src == "alt_fallback":
            provider = res.get("alt_provider") or "Alt"
            if downloader.is_youtube_url(url):
                note = tr(
                    "done_yt_alt_fallback_note",
                    self.lang,
                    provider=provider,
                    url=res.get("alt_url") or "",
                    diff=float(res.get("alt_diff") or 0.0),
                )
                status, shown = "ok_alt", tr("done_yt_alt_fallback_shown", self.lang, provider=provider, name=name)
            else:
                note = tr(
                    "done_alt_fallback_note",
                    self.lang,
                    reason=res.get("restriction") or tr("restr_unavailable", self.lang),
                    provider=provider,
                    url=res.get("alt_url") or "",
                    diff=float(res.get("alt_diff") or 0.0),
                )
                status, shown = "ok_alt", tr("done_alt_fallback_shown", self.lang, provider=provider, name=name)
        elif src == "youtube":
            note = tr("done_yt_sc_note", self.lang) if res.get("enriched_from_sc") else tr("done_yt_note", self.lang)
            status, shown = "ok_direct_yt", tr("done_yt_shown", self.lang, name=name)
        elif src == "sc_fallback":
            note = tr("done_sc_fb_note", self.lang, url=res.get("sc_url") or "")
            status, shown = "ok_sc_fb", tr("done_sc_fb_shown", self.lang, name=name)
        else:
            note, status, shown = "", "ok", tr("done_sc_shown", self.lang, name=name)

        # Индикация честного исходного битрейта / тракта потока (например: [AAC 256 kbps → AIFF])
        chain = str(res.get("stream_chain") or "").strip()
        if chain:
            shown = shown + tr("stream_quality_badge", self.lang, chain=chain)
            stream_note = tr("hist_stream_prefix", self.lang, chain=chain)
            note = f"{stream_note} · {note}" if note else stream_note

        actual_source_url = str(
            res.get("source_url")
            or res.get("yt_url")
            or res.get("alt_url")
            or res.get("sc_url")
            or url
        ).strip()
        db.save(
            url,
            status,
            res["title"],
            res["artist"],
            res["path"],
            error=note,
            source_url=actual_source_url,
        )
        self.progress.set(1)
        self.progress.burst()
        self._pulse_download_btn(False)
        self._set_status(shown, success=True)
        self._boost_folder_pulse()

        dl_path = Path(res["path"]) if res.get("path") else None
        if dl_path and dl_path.exists():
            self._last_downloaded_path = dl_path
            self._show_last_dl_banner(dl_path)
            if library.is_within(dl_path.parent, self.root_dir):
                self.current = dl_path.parent
                if self.folders.exists(str(self.current)):
                    self.folders.selection_set(str(self.current))
                    self.folders.see(str(self.current))
                self._update_save_label()

        self.load_tracks()
        self.load_history()
        if dl_path:
            self._highlight_downloaded_track(dl_path)

    def _show_last_dl_banner(self, path: Path) -> None:
        self.last_dl_label.configure(text=f"{tr('last_dl_prefix', self.lang)}  {path.name}")
        if not self.last_dl_banner.winfo_manager():
            self.last_dl_banner.pack(fill="x", padx=10, pady=(0, 6), before=self.tracks.holder)

    def _hide_last_dl_banner(self) -> None:
        if self.last_dl_banner.winfo_manager():
            self.last_dl_banner.pack_forget()

    def _track_dict_for_path(self, path: Path) -> dict:
        target = str(path)
        for item in self._tracks_items:
            if str(item.get("path")) == target:
                return {
                    **item,
                    "duration": item.get("duration_sec", 0.0),
                    "bitrate_str": item.get("bitrate", ""),
                }
        ext_norm = "aiff" if path.suffix.lower() == ".aif" else path.suffix.lstrip(".").lower()
        if path.is_file():
            try:
                st = path.stat()
                _dur_s, br_str, sec, _kbps, bpm_s, _bpm_i, key_s = library._audio_info(
                    path, st.st_mtime, st.st_size
                )
                return {
                    "path": path,
                    "name": path.stem,
                    "ext": ext_norm,
                    "duration": float(sec),
                    "bpm": "" if bpm_s == "—" else bpm_s,
                    "key": "" if key_s == "—" else key_s,
                    "bitrate_str": "" if br_str == "—" else br_str,
                }
            except OSError:
                pass
        return {
            "path": path,
            "name": path.stem,
            "ext": ext_norm,
            "duration": 0.0,
            "bpm": "",
            "key": "",
            "bitrate_str": "",
        }

    def _play_last_downloaded(self) -> None:
        if self._last_downloaded_path and self._last_downloaded_path.exists():
            if not self.player_visible:
                self._set_player_visible(True)
            self._show_cover_for_track(self._last_downloaded_path)
            self.player_bar.load_and_play(self._track_dict_for_path(self._last_downloaded_path))

    def _open_last_downloaded_in_folder(self) -> None:
        """Кнопка «📂 В папке» на баннере: гарантированно открывает Проводник с подсвеченным файлом."""
        if self._last_downloaded_path and self._last_downloaded_path.exists():
            self._reveal_in_explorer(self._last_downloaded_path)
            return
        sel = self._sel_tracks()
        if sel and sel[0].exists():
            self._reveal_in_explorer(sel[0])
            return
        self._reveal_in_explorer(self._target_download_dir())

    def _highlight_downloaded_track(self, path: Path) -> None:
        iid = str(path)
        self._show_cover_for_track(path)
        if not self.tracks.exists(iid):
            return
        try:
            self.tracks.selection_set(iid)
            self.tracks.see(iid)
            self._update_action_context()
        except tk.TclError:
            return

        if self._highlight_after is not None:
            try:
                self.after_cancel(self._highlight_after)
            except tk.TclError:
                pass
            self._highlight_after = None

        steps = 14
        st = {"i": 0}

        def _fade() -> None:
            st["i"] += 1
            if not self.tracks.exists(iid):
                self._highlight_after = None
                return
            k = st["i"] / steps
            bg = lerp_color("#184e3f", "#182d2b", k)
            try:
                self.tracks.tag_configure("just_downloaded", background=bg)
            except tk.TclError:
                self._highlight_after = None
                return
            if st["i"] < steps:
                self._highlight_after = self.after(180, _fade)
            else:
                self._highlight_after = None

        self.tracks.tag_configure("just_downloaded", background="#184e3f", foreground="#ecfdf5")
        self._highlight_after = self.after(260, _fade)

    def _set_status(self, text: str, error=False, success=False):
        self._status_is_default = False
        color = "#f87171" if error else ("#34d399" if success else MUTED)
        self.status.configure(text=text, text_color=color)

    # ════════════════════════════════════════════════════════════ операции с файлами
    def _sel_tracks(self) -> list[Path]:
        if self.checked_tracks:
            return [Path(iid) for iid in self._data_children(self.tracks) if iid in self.checked_tracks]
        return [Path(i) for i in self.tracks.selection() if not self._is_group_row(i)]

    def _err(self, e: Exception):
        messagebox.showerror(APP_NAME, str(e))

    def _reveal_in_explorer(self, target: Path) -> bool:
        """Открывает Проводник Windows и выделяет конкретный файл в его папке."""
        return reveal_path_in_explorer(target)

    def open_download_location(self) -> None:
        if self._last_downloaded_path and self._last_downloaded_path.exists():
            self._reveal_in_explorer(self._last_downloaded_path)
            return
        sel = self._sel_tracks()
        if sel and sel[0].exists():
            self._reveal_in_explorer(sel[0])
            return
        self._reveal_in_explorer(self._target_download_dir())

    def open_selected_track_folder(self) -> None:
        sel = self._sel_tracks()
        if sel:
            self._reveal_in_explorer(sel[0])
        else:
            self.open_download_location()

    def open_cover_viewer(self, path: Path | None = None) -> None:
        """Открывает обложку трека крупно поверх окна (лайтбокс в стиле Spotify)."""
        lb = getattr(self, "_cover_lightbox", None)
        if lb is not None and lb.is_open:
            return
        p = path if path is not None else self._cover_track_path
        if p is None or not p.is_file():
            return
        if self._ctx_menu is not None:
            self._ctx_menu.hide()
        ext = p.suffix.lstrip(".").upper()
        cover = load_cover_pil(library.extract_cover_bytes(p), fallback=self._get_cover_master(p, ext=ext))
        if cover is None:
            return

        def _on_closed() -> None:
            self._cover_lightbox = None

        try:
            self._cover_lightbox = CoverLightbox(
                self,
                cover,
                close_text=tr("cover_viewer_close", self.lang),
                on_closed=_on_closed,
            )
        except Exception as exc:
            self._cover_lightbox = None
            logger.error(f"Не удалось открыть обложку: {exc}")

    def open_selected_track_cover(self) -> None:
        sel = self._sel_tracks()
        if sel:
            self._show_cover_for_track(sel[0])
            self.open_cover_viewer(sel[0])

    def _refresh_single_track_row(self, path: Path) -> None:
        """Точечно обновляет метаданные одной строки трека в таблице и карточке обложки без пересборки списка."""
        if not path or not path.is_file():
            return
        try:
            st = path.stat()
            dur, bitrate, sec, kbps, bpm_str, bpm_int, key_str = library._audio_info(path, st.st_mtime, st.st_size)
        except OSError:
            return
        iid = str(path)
        for item in self._tracks_items:
            if str(item.get("path")) == iid:
                item["duration"] = dur
                item["duration_sec"] = sec
                item["bitrate"] = bitrate
                item["bitrate_kbps"] = kbps
                item["bpm"] = bpm_str
                item["bpm_int"] = bpm_int
                item["key"] = key_str
                item["size_mb"] = st.st_size / 1024 / 1024
                break
        if self.tracks.exists(iid):
            try:
                cur_vals = list(self.tracks.item(iid, "values") or ())
                if len(cur_vals) >= 7:
                    disp_key = audio_analysis.format_key(key_str, self.key_notation) if key_str and key_str != "—" else "—"
                    cur_vals[1] = bpm_str or "—"
                    cur_vals[2] = disp_key or "—"
                    cur_vals[5] = f"{st.st_size / 1024 / 1024:.1f}"
                    self.tracks.item(iid, values=tuple(cur_vals))
            except tk.TclError:
                pass
        if self._cover_track_path is not None and str(self._cover_track_path) == iid:
            self._show_cover_for_track(path)

    def open_bpm_key_dialog(self) -> None:
        """Открывает диалог переопределения / пересчёта BPM и тональности для выбранного трека(ов)."""
        sel = [p for p in self._sel_tracks() if p.is_file()]
        if not sel:
            self._set_status(tr("msg_select_one_track", self.lang), error=True)
            return

        init_bpm, init_key = "", ""
        if len(sel) == 1:
            td = self._track_dict_for_path(sel[0])
            init_bpm = str(td.get("bpm") or "")
            init_key = str(td.get("key") or "")

        dlg = BpmKeyDialog(self, sel, initial_bpm=init_bpm, initial_key=init_key, lang=self.lang)
        self.wait_window(dlg)
        res = dlg.result
        if not res:
            return

        if res.get("mode") == "auto_batch":
            self.run_batch_bpm_key_reanalysis(sel)
            return

        raw_bpm = str(res.get("bpm") or "").strip()
        raw_key = str(res.get("key") or "").strip()
        is_batch = len(sel) > 1
        updated = 0
        last_info = ""
        try:
            for p in sel:
                self._unlock_file_for_downloader(p)
                td = self._track_dict_for_path(p)
                target_bpm = raw_bpm if (not is_batch or raw_bpm) else str(td.get("bpm") or "")
                target_key = raw_key if (not is_batch or raw_key) else str(td.get("key") or "")
                bpm_c, key_c = library.update_track_bpm_key(p, target_bpm, target_key)
                self._refresh_single_track_row(p)
                updated += 1
                disp_k = audio_analysis.format_key(key_c, self.key_notation) if key_c else "—"
                last_info = f"{bpm_c or '—'} BPM · {disp_k}"
            self.player_bar.refresh_key_notation()
            if updated == 1:
                self._set_status(tr("msg_bpm_key_saved", self.lang, info=last_info), success=True)
            else:
                self._set_status(tr("msg_bpm_batch_done", self.lang, count=updated), success=True)
        except Exception as exc:
            self._err(exc)

    def run_batch_bpm_key_reanalysis(self, paths: list[Path]) -> None:
        """Пакетно пересчитывает BPM и тональность выбранных треков в фоне новым DSP-движком."""
        items = [p for p in paths if p.is_file()]
        if not items:
            return
        total = len(items)

        def _worker():
            for idx, p in enumerate(items, 1):
                self.events.put(("bpm_batch_step", idx - 1, total, p.stem, None))
                try:
                    self._unlock_file_for_downloader(p)
                    info = audio_analysis.analyze_bpm_and_key(p)
                    if info.get("bpm") or info.get("camelot"):
                        library.update_track_bpm_key(p, info.get("bpm") or "", info.get("camelot") or "")
                except Exception as exc:
                    logger.warn(f"Ошибка пересчёта BPM/Key для {p.name}: {exc}", tag="DSP")
                self.events.put(("bpm_batch_step", idx, total, p.stem, p))
            self.events.put(("bpm_batch_done", total))

        threading.Thread(target=_worker, name="bpm-batch-dsp", daemon=True).start()

    def add_selected_track_to_notes(self) -> None:
        sel = self._sel_tracks()
        if not sel:
            return
        if not self.notes_open:
            self.toggle_notes_panel()
        td = self._track_dict_for_path(sel[0])
        k_str = audio_analysis.format_key(str(td.get("key") or ""), self.key_notation)
        meta_parts = [p for p in (f"{td['bpm']} BPM" if td.get("bpm") else "", k_str) if p]
        meta_line = " · ".join(meta_parts) if meta_parts else ""
        self.notes_panel.add_note(
            text=f"🎵 {sel[0].stem}\nBPM / Key: {meta_line}\n",
            focus_editor=True,
        )

    def new_folder(self):
        name = ctk.CTkInputDialog(
            text=tr("dlg_new_folder_prompt", self.lang, name=self.current.name),
            title=tr("dlg_new_folder_title", self.lang),
        ).get_input()
        if name:
            try:
                new = library.create_folder(self.current, name)
            except (library.LibraryError, OSError) as e:
                return self._err(e)
            self.current = new
            self.refresh()
        return None

    def rename_folder(self):
        if self.current == self.root_dir:
            return self._err(library.LibraryError(tr("lib_cannot_rename_root", self.lang)))
        name = ctk.CTkInputDialog(
            text=tr("dlg_rename_folder_prompt", self.lang),
            title=tr("dlg_rename_title", self.lang),
        ).get_input()
        if name:
            self.player_bar.release_if_using(self.current)
            try:
                new = library.rename(self.current, name)
            except (library.LibraryError, OSError) as e:
                return self._err(e)
            db.update_prefix(str(self.current), str(new))
            self.current = new
            self.refresh()
        return None

    def rename_selected(self):
        sel = self._sel_tracks()
        if len(sel) != 1:
            return self.rename_folder() if not sel else self._set_status(tr("msg_select_one_track", self.lang), error=True)
        name = ctk.CTkInputDialog(
            text=tr("dlg_rename_track_prompt", self.lang),
            title=tr("dlg_rename_title", self.lang),
        ).get_input()
        if name:
            self.player_bar.release_if_using(sel[0])
            try:
                new = library.rename(sel[0], name)
            except (library.LibraryError, OSError) as e:
                return self._err(e)
            db.update_path(str(sel[0]), str(new))
            if self._last_downloaded_path == sel[0]:
                self._last_downloaded_path = new
            if self._cover_track_path == sel[0]:
                self._cover_track_path = new
            self.load_tracks()
            self.load_history()
            self._show_cover_for_track(self._cover_track_path)
        return None

    def delete_folder(self):
        if messagebox.askyesno(
            APP_NAME,
            tr("ask_del_folder", self.lang, name=self.current.name),
        ):
            self.player_bar.release_if_using(self.current)
            try:
                library.delete(self.current, self.root_dir)
            except (library.LibraryError, OSError) as e:
                return self._err(e)
            self.current = self.current.parent
            self.refresh()
        return None

    def delete_selected(self, tracks_only=False):
        sel = self._sel_tracks()
        if not sel:
            return None if tracks_only else self.delete_folder()
        if messagebox.askyesno(APP_NAME, tr("ask_del_tracks", self.lang, count=len(sel))):
            for p in sel:
                self.player_bar.release_if_using(p)
                if self._cover_track_path == p:
                    self._show_cover_for_track(None)
                try:
                    library.delete(p, self.root_dir)
                except (library.LibraryError, OSError) as e:
                    return self._err(e)
            self.checked_tracks.clear()
            self.load_tracks()
            self.load_history()
            self._set_status(tr("msg_deleted_trash", self.lang, count=len(sel)))
        return None

    def _resolve_history_file(self, row) -> Path | None:
        """Находит аудиофайл записи из истории на диске (даже если он был перемещён внутри библиотеки)."""
        if not row:
            return None
        keys = set(row.keys()) if hasattr(row, "keys") else set()
        raw_fp = str(row["path"] or "").strip() if "path" in keys else (
            str(row["file_path"] or "").strip() if "file_path" in keys else ""
        )
        if raw_fp:
            p = Path(raw_fp)
            if p.is_file():
                return p
            target_name = p.name.lower()
            target_stem = p.stem.lower()
        else:
            target_name = ""
            artist_s = str(row["artist"] or "").strip()
            title_s = str(row["title"] or "").strip()
            target_stem = (f"{artist_s} - {title_s}" if artist_s and title_s else title_s).lower()

        if not target_stem and not target_name:
            return None

        search_dirs: list[Path] = [self.current, self._target_download_dir(), self.root_dir]
        seen_dirs: set[str] = set()
        for d in search_dirs:
            d_key = str(d).lower()
            if d_key in seen_dirs or not d.is_dir():
                continue
            seen_dirs.add(d_key)
            try:
                for cand in d.iterdir():
                    if cand.is_file() and cand.suffix.lower() in library.AUDIO_EXT:
                        if (target_name and cand.name.lower() == target_name) or (
                            target_stem and cand.stem.lower() == target_stem
                        ):
                            if raw_fp:
                                db.update_path(raw_fp, str(cand))
                            return cand
            except OSError:
                continue

        # Быстрый обход подпапок первого уровня внутри корня библиотеки
        if self.root_dir.is_dir():
            try:
                for sub in self.root_dir.iterdir():
                    if not sub.is_dir() or str(sub).lower() in seen_dirs:
                        continue
                    for cand in sub.iterdir():
                        if cand.is_file() and cand.suffix.lower() in library.AUDIO_EXT:
                            if (target_name and cand.name.lower() == target_name) or (
                                target_stem and cand.stem.lower() == target_stem
                            ):
                                if raw_fp:
                                    db.update_path(raw_fp, str(cand))
                                return cand
            except OSError:
                pass
        return None

    def play_history_selected(self, _event=None) -> None:
        """Запускает выбранный трек из раздела «История» прямо во встроенном мини-плеере."""
        if _event is not None:
            if self._is_check_col_event(self.hist, _event):
                return
            row_id = self.hist.identify_row(_event.y)
            if not row_id or self._is_group_row(row_id):
                return
            sel_ids = [row_id]
        else:
            sel_ids = [i for i in self.hist.selection() if not self._is_group_row(i)] or self._sel_hist()

        if not sel_ids:
            self._set_status(tr("msg_select_hist", self.lang), error=True)
            return

        row = self.hist_rows.get(sel_ids[0])
        fp = self._resolve_history_file(row)
        if fp is None or not fp.is_file():
            self._set_status(tr("msg_hist_file_missing", self.lang), error=True)
            return

        if not self.player_visible:
            self._set_player_visible(True)
        self._show_cover_for_track(fp)
        self.player_bar.load_and_play(self._track_dict_for_path(fp))

    def open_history_selected_folder(self) -> None:
        """Открывает папку с треком из выбранной записи «Истории» и подсвечивает файл в Проводнике."""
        sel_ids = [i for i in self.hist.selection() if not self._is_group_row(i)] or self._sel_hist()
        if not sel_ids:
            self._set_status(tr("msg_select_hist", self.lang), error=True)
            return
        row = self.hist_rows.get(sel_ids[0])
        fp = self._resolve_history_file(row)
        if fp is not None and fp.is_file():
            self._reveal_in_explorer(fp)
        else:
            self._set_status(tr("msg_hist_file_missing", self.lang), error=True)

    def play_selected(self, _event=None):
        if _event is not None:
            if self._is_check_col_event(self.tracks, _event):
                return
            row = self.tracks.identify_row(_event.y)
            if row and self._is_group_row(row):
                return
            sel = [Path(i) for i in self.tracks.selection() if not self._is_group_row(i)] or self._sel_tracks()
        else:
            sel = self._sel_tracks()
        if sel:
            if not self.player_visible:
                self._set_player_visible(True)
            self._show_cover_for_track(sel[0])
            self.player_bar.load_and_play(self._track_dict_for_path(sel[0]))

    def play_selected_external(self):
        sel = self._sel_tracks()
        if sel and sel[0].exists():
            os.startfile(sel[0])

    def _play_adjacent_track(self, step: int) -> None:
        rows = self._data_children(self.tracks)
        if not rows:
            return
        cur_p = self.player_bar.engine.current_path
        cur_iid = str(cur_p) if cur_p else ""
        if cur_iid in rows:
            nxt_idx = (rows.index(cur_iid) + step) % len(rows)
        else:
            sel = [i for i in self.tracks.selection() if not self._is_group_row(i)]
            nxt_idx = rows.index(sel[0]) if (sel and sel[0] in rows) else 0
        target_iid = rows[nxt_idx]
        self.tracks.selection_set(target_iid)
        self.tracks.see(target_iid)
        target_p = Path(target_iid)
        if not self.player_visible:
            self._set_player_visible(True)
        self._show_cover_for_track(target_p)
        self.player_bar.load_and_play(self._track_dict_for_path(target_p))

    def _play_prev_track(self) -> None:
        self._play_adjacent_track(-1)

    def _play_next_track(self) -> None:
        self._play_adjacent_track(1)

    def open_in_explorer(self):
        os.startfile(self.current)

    def move_dialog(self):
        sel = self._sel_tracks()
        if not sel:
            return self._set_status(tr("msg_select_tracks_move", self.lang), error=True)
        dlg = FolderPicker(self, self.root_dir, tr("picker_move_tracks", self.lang))
        self.wait_window(dlg)
        if dlg.result:
            self._move_paths(sel, dlg.result)
        return None

    def move_dialog_folder(self):
        if self.current == self.root_dir:
            return self._err(library.LibraryError(tr("lib_cannot_move_root", self.lang)))
        dlg = FolderPicker(self, self.root_dir, tr("picker_move_folder", self.lang, name=self.current.name))
        self.wait_window(dlg)
        if dlg.result:
            self._move_paths([self.current], dlg.result)
        return None

    def _move_paths(self, paths: list[Path], dest: Path):
        moved = 0
        for src in paths:
            self.player_bar.release_if_using(src)
            was_file = src.is_file()
            try:
                new = library.move(src, dest, self.root_dir)
            except (library.LibraryError, OSError) as e:
                self._err(e)
                break
            if new != src:
                moved += 1
                if was_file:
                    db.update_path(str(src), str(new))
                    if self._last_downloaded_path == src:
                        self._last_downloaded_path = new
                    if self._cover_track_path == src:
                        self._cover_track_path = new
                else:
                    db.update_prefix(str(src), str(new))
                    if self.current == src:
                        self.current = new
        if moved:
            self.checked_tracks.clear()
            self._set_status(tr("msg_moved", self.lang, count=moved, dest=dest.name))
        self.refresh()

    def change_root(self):
        d = filedialog.askdirectory(title=tr("dlg_choose_root", self.lang), initialdir=str(self.root_dir))
        if d:
            self.root_dir = Path(d)
            config.set_music_root(self.root_dir)
            self.current = self.root_dir
            self.refresh()

    def _finalize_close(self, hard_exit: bool = False):
        try:
            self.quit()
        except Exception:
            pass
        try:
            self.destroy()
        except tk.TclError:
            pass
        icons.clear_image_caches()
        if hard_exit:
            os._exit(0)

    def _on_close(self, instant: bool = False, hard_exit: bool = False):
        if self._closing:
            return
        self._closing = True
        for aid_attr in (
            "_folder_pulse_after",
            "_resize_done_after",
            "_highlight_after",
            "_poll_after",
            "_lang_warm_after",
            "_tracks_cfg_job",
            "_t_head_job",
        ):
            aid = getattr(self, aid_attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except tk.TclError:
                    pass
                setattr(self, aid_attr, None)

        downloader.register_file_unlock_hook(None)
        if hard_exit:
            downloader.shutdown_background_pool()
        lb = getattr(self, "_cover_lightbox", None)
        if lb is not None:
            lb.close(instant=True)
        self.player_bar.shutdown()
        self.progress.stop()
        threading.Thread(target=self.bridge.stop, daemon=True).start()
        if self._ctx_menu is not None:
            self._ctx_menu.hide()
        uninstall_win32_resize_coalescer(self)
        if instant:
            self._finalize_close(hard_exit=hard_exit)
        else:
            play_close_sparkles(self, self._finalize_close)
