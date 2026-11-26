"""
ui.py — графический интерфейс (CustomTkinter) + интеграция с локальным мостом Firefox.

Окно построено на современной тёмной графитовой палитре. Взаимодействие между фоновым
потоком скачивания, локальным HTTP-мостом и интерфейсом идёт безопасно через очереди:

    [UI / Мост Firefox] ─► jobs ─► [_worker: фоновый поток] ─► events ─► [_poll: обновляет окно]
"""
import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk
from PIL import Image

from . import config, db, downloader, library
from .bridge import BridgeServer
from .config import APP_NAME, APP_VERSION, BRIDGE_PORT
from .embers import EmberProgressBar
from .i18n import (
    hist_col_titles,
    hist_sort_presets,
    history_status_map,
    tr,
    track_col_titles,
    track_sort_presets,
    yt_cookies_labels,
)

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
CHECKED_ROW_BG = "#1d2538"
HEAD_BG = "#1c202c"

# Цвета статусов истории в таблице
HISTORY_STATUS_COLORS = {
    "ok": None,
    "ok_yt": "#60a5fa",
    "ok_alt": "#38bdf8",
    "ok_direct_yt": "#34d399",
    "ok_sc_fb": "#60a5fa",
    "drm": "#fbbf24",
    "error": "#f87171",
}


def set_window_icon(window) -> None:
    """Ставит нашу иконку на окно (если файл icon.ico есть рядом с программой)."""
    ico = config.resource("icon.ico")
    if ico.exists():
        try:
            window.iconbitmap(str(ico))
        except tk.TclError:
            pass


def setup_tree_style() -> None:
    """Перекрашивает таблицы ttk.Treeview под графитовую тему."""
    style = ttk.Style()
    style.theme_use("clam")
    style.configure(
        "Treeview",
        background=CARD_BG,
        fieldbackground=CARD_BG,
        foreground=FG,
        rowheight=34,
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


def make_tree(parent, **kw) -> ttk.Treeview:
    """Создаёт таблицу с полосой прокрутки. Рамку-контейнер кладём в tree.holder."""
    holder = ctk.CTkFrame(parent, fg_color="transparent")
    tree = ttk.Treeview(holder, **kw)
    sb = ctk.CTkScrollbar(
        holder,
        command=tree.yview,
        fg_color="transparent",
        button_color=BTN_BG,
        button_hover_color=BTN_HOVER,
    )
    tree.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y", padx=(2, 0))
    tree.pack(side="left", fill="both", expand=True)
    tree.holder = holder
    return tree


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

        self.tree.bind("<Double-1>", lambda e: self._ok())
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


class App(ctk.CTk):
    """Главное окно приложения."""

    def __init__(self):
        super().__init__(fg_color=WIN_BG)
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title(APP_NAME)
        self.geometry("1080x720")
        self.minsize(880, 560)
        set_window_icon(self)

        db.init()
        downloader.warmup()
        self.lang = config.get_lang()
        self.root_dir = config.get_music_root()
        self.current = self.root_dir
        self.sync_mode = config.get_sync_mode()
        self.sync_folder = config.get_sync_folder()
        self.yt_cookies_mode = config.get_yt_cookies_browser()
        self._logo_ctk = None
        self.jobs: queue.Queue = queue.Queue()
        self.events: queue.Queue = queue.Queue()

        # Состояние вкладок, галочек и сортировки в «Библиотеке» и «Истории»
        self._active_tab = "lib"
        self._status_is_default = True
        self._hist_info_is_default = True
        self._toolbar_buttons: list[tuple[ctk.CTkButton, str]] = []
        self._suppress_lang_cb = False
        self._suppress_yt_cb = False

        self.checked_tracks: set[str] = set()
        self.track_sort_col = "name"
        self.track_sort_desc = False
        self._tracks_items: list[dict] = []

        self.checked_hist: set[str] = set()
        self.hist_sort_col = "date"
        self.hist_sort_desc = True
        self._hist_items: list = []

        self._suppress_sort_cb = False

        setup_tree_style()

        # Запускаем локальный мост для Firefox-расширения
        self.bridge = BridgeServer(
            on_download=self.download_from_bridge,
            get_folder_name=lambda: self._target_download_dir().name,
            get_sync_state=self.get_sync_state,
            on_set_sync=self.apply_sync_from_bridge,
        )
        self.bridge_online = self.bridge.start()

        self._build_header()
        self._build_hero_card()
        self._build_nav_and_workspace()
        self._bind_clipboard_shortcuts()
        self.refresh()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        threading.Thread(target=self._worker, daemon=True).start()
        self.after(100, self._poll)

    # ════════════════════════════════════════════════════════════ сборка интерфейса
    def _build_header(self):
        """Верхняя панель с логотипом, названием, версией, переключателем RU/EN и статусом моста Firefox."""
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=18, pady=(14, 8))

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
            text=tr("bridge_online", port=BRIDGE_PORT) if self.bridge_online else tr("bridge_offline"),
            text_color="#34d399" if self.bridge_online else MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.bridge_label.pack(padx=10, pady=4)

    def _build_hero_card(self):
        """Карточка ввода ссылки, кнопки «Скачать» и прогресса."""
        card = ctk.CTkFrame(
            self,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
        )
        card.pack(fill="x", padx=18, pady=(0, 12))

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(14, 8))

        self.entry = ctk.CTkEntry(
            row,
            height=42,
            corner_radius=10,
            fg_color=INPUT_BG,
            border_width=1,
            border_color=INPUT_BORDER,
            text_color=FG,
            placeholder_text_color="#64748b",
            font=ctk.CTkFont(size=13),
            placeholder_text=tr("url_placeholder"),
        )
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda e: self.start_download())

        self.paste_btn = ctk.CTkButton(
            row,
            text=tr("btn_paste"),
            width=94,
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

        self.download_btn = ctk.CTkButton(
            row,
            text=tr("btn_download"),
            width=132,
            height=42,
            corner_radius=12,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            border_width=1,
            border_color="#ff7733",
            text_color="#ffffff",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.start_download,
        )
        self.download_btn.pack(side="left")

        meta_row = ctk.CTkFrame(card, fg_color="transparent")
        meta_row.pack(fill="x", padx=16, pady=(0, 4))
        self.save_label = ctk.CTkLabel(
            meta_row,
            text="",
            anchor="w",
            text_color=MUTED,
            font=ctk.CTkFont(size=12),
        )
        self.save_label.pack(side="left", fill="x", expand=True)

        # Компактная панель настроек справа от пути сохранения: YT cookies + Единая папка
        controls_right = ctk.CTkFrame(meta_row, fg_color="transparent")
        controls_right.pack(side="right", padx=(8, 0))

        self.yt_auth_menu = ctk.CTkOptionMenu(
            controls_right,
            values=[lbl for _, lbl in yt_cookies_labels(self.lang)],
            width=116,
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
        self.yt_auth_menu.pack(side="left", padx=(0, 6))

        self.sync_btn = ctk.CTkButton(
            controls_right,
            text="",
            width=146,
            height=26,
            corner_radius=8,
            border_width=1,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.toggle_sync_mode,
        )
        self.sync_btn.pack(side="left", padx=(0, 4))

        self.sync_pick_btn = ctk.CTkButton(
            controls_right,
            text=tr("sync_pick_btn"),
            width=82,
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
        self._refresh_sync_controls()
        self._refresh_yt_menu()

        self.progress = EmberProgressBar(
            card,
            bg_color=CARD_BG,
            track_color="#232838",
            accent_color=ACCENT,
        )
        self.progress.set(0)
        self.progress.pack(fill="x", padx=16, pady=(0, 4))

        self.status = ctk.CTkLabel(
            card,
            text=tr("status_ready"),
            anchor="w",
            text_color=MUTED,
            font=ctk.CTkFont(size=12),
        )
        self.status.pack(fill="x", padx=16, pady=(0, 12))

    def _build_nav_and_workspace(self):
        """Панель переключения вкладок + тулбар действий + рабочие карточки."""
        nav = ctk.CTkFrame(self, fg_color="transparent")
        nav.pack(fill="x", padx=18, pady=(0, 10))

        self.nav_seg = ctk.CTkSegmentedButton(
            nav,
            values=[tr("tab_library"), tr("tab_history")],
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
        self.nav_seg.set(tr("tab_library"))
        self.nav_seg.pack(side="left")

        # Тулбар кнопок справа от переключателя вкладок
        self.lib_bar = ctk.CTkFrame(nav, fg_color="transparent")
        self.lib_bar.pack(side="right")
        for key, cmd in [
            ("tb_new_folder", self.new_folder),
            ("tb_rename", self.rename_selected),
            ("tb_move", self.move_dialog),
            ("tb_delete", self.delete_selected),
            ("tb_refresh", self.refresh),
            ("tb_explorer", self.open_in_explorer),
            ("tb_root", self.change_root),
        ]:
            btn = self._toolbar_btn(self.lib_bar, tr(key), cmd)
            btn.pack(side="left", padx=(6, 0))
            self._toolbar_buttons.append((btn, key))

        self.hist_bar = ctk.CTkFrame(nav, fg_color="transparent")
        for key, cmd in [
            ("tb_redownload", self.redownload),
            ("tb_copy_link", self.copy_link),
            ("tb_delete", self.delete_history_item),
            ("tb_clear_history", self.clear_history),
        ]:
            btn = self._toolbar_btn(self.hist_bar, tr(key), cmd)
            btn.pack(side="left", padx=(6, 0))
            self._toolbar_buttons.append((btn, key))

        # Контейнер страниц
        self.workspace = ctk.CTkFrame(self, fg_color="transparent")
        self.workspace.pack(fill="both", expand=True, padx=18, pady=(0, 16))

        self.lib_page = ctk.CTkFrame(self.workspace, fg_color="transparent")
        self.hist_page = ctk.CTkFrame(self.workspace, fg_color="transparent")
        self._build_library(self.lib_page)
        self._build_history(self.hist_page)
        self._rebuild_context_menus()
        self.lib_page.pack(fill="both", expand=True)

    def _toolbar_btn(self, parent, text: str, cmd) -> ctk.CTkButton:
        return ctk.CTkButton(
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
        if value == tr("tab_library"):
            self._active_tab = "lib"
            self.hist_page.pack_forget()
            self.hist_bar.pack_forget()
            self.lib_bar.pack(side="right")
            self.lib_page.pack(fill="both", expand=True)
        else:
            self._active_tab = "hist"
            self.lib_page.pack_forget()
            self.lib_bar.pack_forget()
            self.hist_bar.pack(side="right")
            self.hist_page.pack(fill="both", expand=True)

    def _build_library(self, page):
        """Вкладка «Библиотека»: две отдельные карточки — ПАПКИ и ТРЕКИ."""
        page.grid_columnconfigure(0, weight=1, uniform="lib")
        page.grid_columnconfigure(1, weight=2, uniform="lib")
        page.grid_rowconfigure(0, weight=1)

        # Левая карточка: ПАПКИ
        folders_card = ctk.CTkFrame(
            page,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
        )
        folders_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        f_head = ctk.CTkFrame(folders_card, fg_color="transparent")
        f_head.pack(fill="x", padx=12, pady=(10, 4))
        self.folders_card_title = ctk.CTkLabel(
            f_head,
            text=tr("card_folders"),
            text_color=MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.folders_card_title.pack(side="left")

        self.folders = make_tree(folders_card, show="tree", selectmode="browse")
        self.folders.holder.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.folders.bind("<<TreeviewSelect>>", self._on_folder_select)

        # Правая карточка: ТРЕКИ
        tracks_card = ctk.CTkFrame(
            page,
            fg_color=CARD_BG,
            border_width=1,
            border_color=CARD_BORDER,
            corner_radius=12,
        )
        tracks_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        t_head = ctk.CTkFrame(tracks_card, fg_color="transparent")
        t_head.pack(fill="x", padx=12, pady=(10, 6))
        self.tracks_card_title = ctk.CTkLabel(
            t_head,
            text=tr("card_tracks"),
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
            text=tr("btn_clear_sel"),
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
        self.track_sort_menu.pack(side="right", padx=(6, 10))
        self.track_sort_lbl = ctk.CTkLabel(
            t_head,
            text=tr("sort_label"),
            text_color=MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.track_sort_lbl.pack(side="right")

        self.tracks = make_tree(
            tracks_card,
            columns=("chk", "name", "dur", "bitrate", "size", "date"),
            show="headings",
            selectmode="extended",
        )
        self.tracks.tag_configure("checked", background=CHECKED_ROW_BG, foreground="#ffffff")
        self.tracks.heading("chk", text="☐", anchor="center", command=self._toggle_all_tracks_check)
        for col, title in track_col_titles(self.lang).items():
            anchor = "w" if col == "name" else ("e" if col == "size" else "center")
            self.tracks.heading(col, text=title, anchor=anchor, command=lambda c=col: self._on_track_heading_click(c))

        self.tracks.column("chk", width=38, minwidth=36, anchor="center", stretch=False)
        self.tracks.column("name", width=310, anchor="w")
        self.tracks.column("dur", width=65, anchor="center", stretch=False)
        self.tracks.column("bitrate", width=85, anchor="center", stretch=False)
        self.tracks.column("size", width=65, anchor="e", stretch=False)
        self.tracks.column("date", width=125, anchor="center", stretch=False)
        self.tracks.holder.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.tracks.bind("<Double-1>", self.play_selected)
        self.tracks.bind("<Delete>", lambda e: self.delete_selected(tracks_only=True))
        self.tracks.bind(
            "<space>",
            lambda e: self._toggle_check_selected(self.tracks, self.checked_tracks, self._refresh_track_check_ui),
        )

        self._enable_drag(self.tracks, self._drop_on_folder)
        self._enable_drag(self.folders, self._drop_on_folder)

        self.track_menu = self._menu([])
        self.folder_menu = self._menu([])
        self.tracks.bind("<Button-3>", lambda e: self._popup(e, self.tracks, self.track_menu))
        self.folders.bind("<Button-3>", lambda e: self._popup(e, self.folders, self.folder_menu))

    def _make_sort_menu(self, parent, values: list[str], command) -> ctk.CTkOptionMenu:
        """Создаёт аккуратное выпадающее меню сортировки в шапке карточки."""
        return ctk.CTkOptionMenu(
            parent,
            values=values,
            width=150,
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
        """Вкладка «История»: карточка с шапкой, сортировкой, галочками и деталями строки."""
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
            text=tr("card_history"),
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
            text=tr("btn_clear_sel"),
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
            text=tr("sort_label"),
            text_color=MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.hist_sort_lbl.pack(side="right")

        self.hist = make_tree(
            card,
            columns=("chk", "title", "artist", "date", "status"),
            show="headings",
            selectmode="extended",
        )
        self.hist.heading("chk", text="☐", anchor="center", command=self._toggle_all_hist_check)
        for col, title in hist_col_titles(self.lang).items():
            anchor = "w" if col in ("title", "artist") else "center"
            self.hist.heading(col, text=title, anchor=anchor, command=lambda c=col: self._on_hist_heading_click(c))

        self.hist.column("chk", width=38, minwidth=36, anchor="center", stretch=False)
        self.hist.column("title", width=360, anchor="w")
        self.hist.column("artist", width=175, anchor="w")
        self.hist.column("date", width=130, anchor="center", stretch=False)
        self.hist.column("status", width=135, anchor="center", stretch=False)
        self.hist.holder.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        self.hist.bind("<<TreeviewSelect>>", self._on_hist_select)
        self.hist.bind("<ButtonPress-1>", self._on_hist_press)
        self.hist.bind("<Delete>", lambda e: self.delete_history_item())
        self.hist.bind(
            "<space>",
            lambda e: self._toggle_check_selected(self.hist, self.checked_hist, self._refresh_hist_check_ui),
        )

        self.hist_menu = self._menu([])
        self.hist.bind("<Button-3>", lambda e: self._popup(e, self.hist, self.hist_menu))

        # Цвета статусов + мягкий фон отмеченных галочкой строк (без перезаписи foreground)
        for code, color in HISTORY_STATUS_COLORS.items():
            if color:
                self.hist.tag_configure(code, foreground=color)
        self.hist.tag_configure("checked", background=CHECKED_ROW_BG)

        self.hist_info = ctk.CTkLabel(
            card,
            text=tr("hist_hint"),
            anchor="w",
            text_color=MUTED,
            font=ctk.CTkFont(size=11),
            wraplength=980,
            justify="left",
        )
        self.hist_info.pack(fill="x", padx=14, pady=(0, 10))
        self.hist_rows = {}

    def _rebuild_context_menus(self):
        """Обновляет пункты всех контекстных меню ПКМ под выбранный язык."""
        for menu, items in (
            (
                self.track_menu,
                [
                    (tr("ctx_open"), self.play_selected),
                    (tr("ctx_move_to"), self.move_dialog),
                    (tr("ctx_rename"), self.rename_selected),
                    (tr("ctx_delete"), lambda: self.delete_selected(tracks_only=True)),
                ],
            ),
            (
                self.folder_menu,
                [
                    (tr("ctx_new_subfolder"), self.new_folder),
                    (tr("ctx_move_to"), self.move_dialog_folder),
                    (tr("ctx_rename"), self.rename_folder),
                    (tr("ctx_delete_folder"), self.delete_folder),
                    (tr("ctx_open_explorer"), self.open_in_explorer),
                ],
            ),
            (
                self.hist_menu,
                [
                    (tr("ctx_redownload"), self.redownload),
                    (tr("ctx_copy_link"), self.copy_link),
                    (tr("ctx_delete_hist"), self.delete_history_item),
                ],
            ),
        ):
            menu.delete(0, "end")
            for label, cmd in items:
                menu.add_command(label=label, command=cmd)

    def _on_lang_segment(self, value: str):
        if self._suppress_lang_cb:
            return
        self.set_language(value.lower())

    def set_language(self, lang: str):
        """Сохраняет язык ('ru' / 'en') и мгновенно переводит весь открытый интерфейс."""
        next_lang = config.set_lang(lang)
        self.lang = next_lang
        self.apply_language()

    def apply_language(self):
        """Обновляет все надписи, меню, таблицы и статусы под self.lang без перезапуска окна."""
        self._suppress_lang_cb = True
        try:
            self.lang_seg.set(self.lang.upper())
        finally:
            self._suppress_lang_cb = False

        self.bridge_label.configure(
            text=tr("bridge_online", port=BRIDGE_PORT) if self.bridge_online else tr("bridge_offline")
        )
        self.entry.configure(placeholder_text=tr("url_placeholder"))
        self.paste_btn.configure(text=tr("btn_paste"))
        self.download_btn.configure(text=tr("btn_download"))
        self.sync_pick_btn.configure(text=tr("sync_pick_btn"))
        self._refresh_sync_controls()
        self._refresh_yt_menu()
        self._update_save_label()
        if self._status_is_default:
            self.status.configure(text=tr("status_ready"), text_color=MUTED)

        lib_lbl, hist_lbl = tr("tab_library"), tr("tab_history")
        self.nav_seg.configure(values=[lib_lbl, hist_lbl])
        self.nav_seg.set(lib_lbl if self._active_tab == "lib" else hist_lbl)

        for btn, key in self._toolbar_buttons:
            btn.configure(text=tr(key))

        self.folders_card_title.configure(text=tr("card_folders"))
        self.tracks_card_title.configure(text=tr("card_tracks"))
        self.hist_card_title.configure(text=tr("card_history"))
        self.track_sort_lbl.configure(text=tr("sort_label"))
        self.hist_sort_lbl.configure(text=tr("sort_label"))
        self.track_clear_sel_btn.configure(text=tr("btn_clear_sel"))
        self.hist_clear_sel_btn.configure(text=tr("btn_clear_sel"))

        self.track_sort_menu.configure(values=[p[0] for p in track_sort_presets(self.lang)])
        self.hist_sort_menu.configure(values=[p[0] for p in hist_sort_presets(self.lang)])
        self._rebuild_context_menus()

        if self.folders.exists(str(self.root_dir)):
            self.folders.item(
                str(self.root_dir),
                text="🏠 " + tr("root_suffix", name=self.root_dir.name),
            )

        self.load_tracks(reload_disk=False)
        self.load_history(reload_db=False)
        if self._hist_info_is_default:
            self.hist_info.configure(text=tr("hist_hint"))

    def _menu(self, items) -> tk.Menu:
        m = tk.Menu(
            self,
            tearoff=0,
            bg=CARD_BG,
            fg=FG,
            activebackground=ROW_SEL,
            activeforeground="#ffffff",
            bd=1,
        )
        for label, cmd in items:
            m.add_command(label=label, command=cmd)
        return m

    def _popup(self, event, tree: ttk.Treeview, menu: tk.Menu):
        row = tree.identify_row(event.y)
        if row and row not in tree.selection():
            tree.selection_set(row)
        if row or tree is self.folders:
            menu.tk_popup(event.x_root, event.y_root)

    def _bind_clipboard_shortcuts(self):
        """Ctrl+V/C/X/A не работают при русской раскладке в Tk — чиним по keycode."""
        def handler(e):
            actions = {86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>"}
            if e.keycode in actions and e.keysym.lower() not in ("v", "c", "x"):
                e.widget.event_generate(actions[e.keycode])
            elif e.keycode == 65 and e.keysym.lower() != "a" and isinstance(e.widget, tk.Entry):
                e.widget.select_range(0, "end")
        self.bind_all("<Control-KeyPress>", handler)

    # ════════════════════════════════════════════════════════════ перетаскивание мышью
    def _enable_drag(self, tree: ttk.Treeview, on_drop):
        st = {"items": [], "start": (0, 0), "moved": False, "row": ""}

        def press(e):
            region = tree.identify_region(e.x, e.y)
            row = tree.identify_row(e.y)
            st.update(items=[], start=(e.x, e.y), moved=False, row=row)
            if region in ("heading", "separator"):
                return None
            if tree is self.tracks and region == "cell" and tree.identify_column(e.x) == "#1":
                if row:
                    self._toggle_check_single(self.tracks, self.checked_tracks, row, self._refresh_track_check_ui)
                return "break"
            if not row:
                return None
            if tree is self.tracks and self.checked_tracks and row in self.checked_tracks:
                st["items"] = [i for i in tree.get_children() if i in self.checked_tracks]
                return "break"
            sel = tree.selection()
            if row in sel and len(sel) > 1:
                st["items"] = list(sel)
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
            st["items"] = []
            if not items:
                return
            if not moved:
                if tree is self.tracks and st["row"]:
                    if (self.checked_tracks and st["row"] in self.checked_tracks) or len(tree.selection()) > 1:
                        tree.selection_set(st["row"])
                elif len(tree.selection()) > 1 and st["row"]:
                    tree.selection_set(st["row"])
                return
            if self.winfo_containing(e.x_root, e.y_root) is self.folders:
                target = self.folders.identify_row(e.y_root - self.folders.winfo_rooty())
                if target:
                    on_drop(items, target)

        tree.bind("<ButtonPress-1>", press)
        tree.bind("<B1-Motion>", motion)
        tree.bind("<ButtonRelease-1>", release)

    def _drop_on_folder(self, items: list[str], target: str):
        self._move_paths([Path(i) for i in items], Path(target))

    # ════════════════════════════════════════════════════════════ обновление списков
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
            text=("🏠 " if is_root else "📁 ") + (tr("root_suffix", name=path.name) if is_root else path.name),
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
        """Возвращает единую папку при включённом режиме синхронизации, иначе текущую папку библиотеки."""
        if self.sync_mode:
            folder = Path(self.sync_folder) if self.sync_folder else self.current
            folder.mkdir(parents=True, exist_ok=True)
            return folder
        return self.current

    def get_sync_state(self) -> dict:
        """Текущее состояние режима единой папки для локального HTTP-моста Firefox."""
        folder = Path(self.sync_folder) if self.sync_folder else self.current
        return {
            "sync_mode": bool(self.sync_mode),
            "sync_folder": str(folder),
            "sync_folder_name": folder.name,
        }

    def apply_sync_from_bridge(self, enabled: bool) -> dict:
        """Переключает режим единой папки по запросу из расширения Firefox."""
        en = bool(enabled)
        if en and not self.sync_folder:
            self.sync_folder = config.set_sync_folder(self.current)
        self.sync_mode = config.set_sync_mode(en)
        self.events.put(("sync_toggle", self.sync_mode))
        return self.get_sync_state()

    def _refresh_sync_controls(self):
        if self.sync_mode:
            self.sync_btn.configure(
                text=tr("sync_btn_on"),
                fg_color="#2a1d17",
                hover_color="#38251c",
                border_color=ACCENT,
                text_color="#ffb38a",
            )
        else:
            self.sync_btn.configure(
                text=tr("sync_btn_off"),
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
            self._set_status(tr("msg_sync_enabled", path=str(target)), success=True)
        else:
            self._set_status(tr("msg_sync_disabled"))

    def choose_sync_folder(self):
        initial = self.sync_folder or str(self.current)
        d = filedialog.askdirectory(title=tr("dlg_choose_sync_folder"), initialdir=initial)
        if d:
            self.sync_folder = config.set_sync_folder(Path(d))
            self.sync_mode = config.set_sync_mode(True)
            self._refresh_sync_controls()
            self._update_save_label()
            self._set_status(tr("msg_sync_enabled", path=self.sync_folder), success=True)

    def _pulse_download_btn(self, active: bool):
        if active:
            self.download_btn.configure(border_color="#ffb37a", fg_color="#ff661a")
        else:
            self.download_btn.configure(border_color="#ff7733", fg_color=ACCENT)

    def _update_save_label(self):
        if self.sync_mode:
            target = self._target_download_dir()
            self.save_label.configure(text=tr("save_to_sync", path=str(target)), text_color="#ffb38a")
            return
        try:
            rel = self.current.relative_to(self.root_dir)
            shown = f"{self.root_dir.name}\\{rel}" if str(rel) != "." else self.root_dir.name
        except ValueError:
            shown = str(self.current)
        self.save_label.configure(text=tr("save_to", path=shown), text_color=MUTED)

    # ════════════════════════════════════════════════════════════ галочки и сортировка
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
        total = len(tree.get_children())
        count = len(checked)
        all_checked = total > 0 and count == total
        tree.heading("chk", text="☑" if all_checked else "☐")
        if count:
            sel_label.configure(text=tr("selected_badge", count=count))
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
        vals = list(tree.item(iid, "values"))
        if vals:
            vals[0] = "☑" if is_checked else "☐"
            tree.item(iid, values=vals)
        tags = [t for t in tree.item(iid, "tags") if t != "checked"]
        if is_checked:
            tags.append("checked")
        tree.item(iid, tags=tuple(tags))

    def _toggle_check_single(self, tree: ttk.Treeview, checked: set[str], iid: str, refresh_ui_fn):
        if iid in checked:
            checked.discard(iid)
        else:
            checked.add(iid)
        self._apply_row_check_visual(tree, iid, iid in checked)
        refresh_ui_fn()

    def _toggle_check_selected(self, tree: ttk.Treeview, checked: set[str], refresh_ui_fn):
        sel = tree.selection()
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
        children = tree.get_children()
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
        for iid in tree.get_children():
            self._apply_row_check_visual(tree, iid, False)
        refresh_ui_fn()

    def _refresh_track_check_ui(self):
        self._update_check_badge(self.tracks, self.checked_tracks, self.track_sel_label, self.track_clear_sel_btn)

    def _refresh_hist_check_ui(self):
        self._update_check_badge(self.hist, self.checked_hist, self.hist_sel_label, self.hist_clear_sel_btn)

    def _toggle_all_tracks_check(self):
        self._toggle_all_checks(self.tracks, self.checked_tracks, self._refresh_track_check_ui)

    def _toggle_all_hist_check(self):
        self._toggle_all_checks(self.hist, self.checked_hist, self._refresh_hist_check_ui)

    def _on_hist_press(self, e):
        if self.hist.identify_region(e.x, e.y) == "cell" and self.hist.identify_column(e.x) == "#1":
            row = self.hist.identify_row(e.y)
            if row:
                self._toggle_check_single(self.hist, self.checked_hist, row, self._refresh_hist_check_ui)
            return "break"
        return None

    def _track_sort_key(self, t: dict):
        col = self.track_sort_col
        name_key = t["name"].lower()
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
            label = st_map.get(r["status"], st_map["error"])[0].lower()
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
        if reload_disk:
            try:
                self._tracks_items = library.tracks(self.current)
            except OSError:
                self._tracks_items = []

        existing = {str(t["path"]) for t in self._tracks_items}
        self.checked_tracks &= existing

        sorted_items = sorted(self._tracks_items, key=self._track_sort_key, reverse=self.track_sort_desc)

        self.tracks.delete(*self.tracks.get_children())
        for t in sorted_items:
            iid = str(t["path"])
            is_chk = iid in self.checked_tracks
            self.tracks.insert(
                "",
                "end",
                iid=iid,
                tags=("checked",) if is_chk else (),
                values=(
                    "☑" if is_chk else "☐",
                    "🎵 " + t["name"],
                    t["duration"],
                    t["bitrate"],
                    f'{t["size_mb"]:.1f}',
                    t["date"],
                ),
            )

        col_titles = track_col_titles(self.lang)
        presets = track_sort_presets(self.lang)
        self.count_label.configure(text=tr("tracks_count", count=len(sorted_items)))
        self._sync_heading_indicators(self.tracks, col_titles, self.track_sort_col, self.track_sort_desc)
        self._suppress_sort_cb = True
        try:
            preset_lbl = self._sort_menu_label(
                presets,
                self.track_sort_col,
                self.track_sort_desc,
                f"{col_titles.get(self.track_sort_col, tr('sort_fallback'))} {'▼' if self.track_sort_desc else '▲'}",
            )
            self.track_sort_menu.set(preset_lbl)
        finally:
            self._suppress_sort_cb = False
        self._refresh_track_check_ui()

    def load_history(self, reload_db: bool = True):
        if reload_db:
            self._hist_items = db.all_items()

        existing = {str(r["id"]) for r in self._hist_items}
        self.checked_hist &= existing

        sorted_rows = sorted(self._hist_items, key=self._hist_sort_key, reverse=self.hist_sort_desc)
        st_map = history_status_map(self.lang)

        self.hist.delete(*self.hist.get_children())
        self.hist_rows = {}
        for r in sorted_rows:
            iid = str(r["id"])
            self.hist_rows[iid] = r
            is_chk = iid in self.checked_hist
            label = st_map.get(r["status"], st_map["error"])[0]
            tags = (r["status"], "checked") if is_chk else (r["status"],)
            self.hist.insert(
                "",
                "end",
                iid=iid,
                tags=tags,
                values=(
                    "☑" if is_chk else "☐",
                    r["title"] or r["url"],
                    r["artist"] or "",
                    r["downloaded_at"],
                    label,
                ),
            )

        col_titles = hist_col_titles(self.lang)
        presets = hist_sort_presets(self.lang)
        self.hist_count_label.configure(text=tr("hist_count", count=len(sorted_rows)))
        self._sync_heading_indicators(self.hist, col_titles, self.hist_sort_col, self.hist_sort_desc)
        self._suppress_sort_cb = True
        try:
            preset_lbl = self._sort_menu_label(
                presets,
                self.hist_sort_col,
                self.hist_sort_desc,
                f"{col_titles.get(self.hist_sort_col, tr('sort_fallback'))} {'▼' if self.hist_sort_desc else '▲'}",
            )
            self.hist_sort_menu.set(preset_lbl)
        finally:
            self._suppress_sort_cb = False
        self._refresh_hist_check_ui()

    def _on_hist_select(self, _e=None):
        sel = self.hist.selection()
        if len(sel) == 1:
            r = self.hist_rows.get(sel[0])
            if r:
                self._hist_info_is_default = False
                self.hist_info.configure(text=r["url"] + (f"\n{r['error']}" if r["error"] else ""))

    # ════════════════════════════════════════════════════════════ скачивание и мост
    def paste(self):
        try:
            text = self.clipboard_get().strip()
        except tk.TclError:
            return
        self.entry.delete(0, "end")
        self.entry.insert(0, text)

    def start_download(self):
        url = self.entry.get().strip()
        if not url:
            self._set_status(tr("msg_paste_first"), error=True)
            return
        if not downloader.is_valid_url(url):
            self._set_status(tr("err_invalid_url"), error=True)
            return
        self._enqueue(url)
        self.entry.delete(0, "end")

    def _enqueue(self, url: str):
        self.jobs.put((url, self._target_download_dir(), None, None))
        self.progress.set(0)
        self._pulse_download_btn(True)
        self._set_status(tr("msg_queued", count=self.jobs.qsize()))

    def download_from_bridge(self, url: str) -> dict:
        """Вызывается локальным HTTP-мостом Firefox; ставит загрузку в общую очередь и ждёт результат."""
        done_event = threading.Event()
        result_box: dict = {}
        self.jobs.put((url, self._target_download_dir(), done_event, result_box))
        if not done_event.wait(timeout=120):
            return {"ok": False, "error": tr("msg_bridge_timeout")}
        return result_box

    def _sel_hist(self) -> list[str]:
        """Возвращает отмеченные галочкой записи истории или выделенные строки."""
        if self.checked_hist:
            return [iid for iid in self.hist.get_children() if iid in self.checked_hist]
        return list(self.hist.selection())

    def redownload(self):
        sel = self._sel_hist()
        if not sel:
            self._set_status(tr("msg_select_hist"), error=True)
            return
        for iid in sel:
            self._enqueue(self.hist_rows[iid]["url"])

    def copy_link(self):
        sel = self._sel_hist()
        if not sel:
            self._set_status(tr("msg_select_hist"), error=True)
            return
        self.clipboard_clear()
        self.clipboard_append("\n".join(self.hist_rows[i]["url"] for i in sel))
        self._set_status(tr("msg_copied_links", count=len(sel)))

    def delete_history_item(self):
        sel = self._sel_hist()
        if not sel:
            self._set_status(tr("msg_select_hist"), error=True)
            return
        if messagebox.askyesno(APP_NAME, tr("ask_del_hist", count=len(sel))):
            db.delete_many([int(iid) for iid in sel])
            self.checked_hist.difference_update(sel)
            self.load_history()
            self._set_status(tr("msg_deleted_hist", count=len(sel)))

    def clear_history(self):
        total = len(self.hist_rows)
        if not total:
            self._set_status(tr("msg_hist_already_empty"))
            return
        if messagebox.askyesno(APP_NAME, tr("ask_clear_hist", count=total)):
            db.clear_all()
            self.checked_hist.clear()
            self.load_history()
            self._hist_info_is_default = True
            self.hist_info.configure(text=tr("hist_hint"))
            self._set_status(tr("msg_hist_cleared"))

    def _worker(self):
        """ФОНОВЫЙ ПОТОК: бесконечно берёт ссылки из очереди и скачивает их по одной."""
        while True:
            url, dest, done_event, result_box = self.jobs.get()
            try:
                res = downloader.download(url, dest, lambda p, t: self.events.put(("progress", p, t)))
                self.events.put(("done", url, res))
                if result_box is not None:
                    result_box.update({
                        "ok": True,
                        "title": res.get("title", ""),
                        "artist": res.get("artist", ""),
                        "path": res.get("path", ""),
                        "source": res.get("source", "soundcloud"),
                        "ext": "mp3",
                    })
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

    def _poll(self):
        """ГЛАВНЫЙ ПОТОК: раз в 100 мс забираем события от _worker и обновляем окно."""
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "progress":
                    _, pct, text = ev
                    self.progress.set(pct)
                    self._pulse_download_btn(True)
                    q_cnt = self.jobs.qsize()
                    pending = tr("msg_pending_suffix", count=q_cnt) if q_cnt else ""
                    self._set_status(text + pending)
                elif kind == "sync_toggle":
                    self._refresh_sync_controls()
                    self._update_save_label()
                elif kind == "done":
                    self._on_done(ev[1], ev[2])
                elif kind == "unavailable":
                    _, url, err = ev
                    db.save(url, "drm", err.title, err.artist, error=str(err))
                    self.progress.set(0)
                    self._pulse_download_btn(False)
                    self._set_status(f"🔒 {str(err)}", error=True)
                    self.load_history()
                elif kind == "error":
                    _, url, msg = ev
                    db.save(url, "error", error=msg)
                    self.progress.set(0)
                    self._pulse_download_btn(False)
                    self._set_status(tr("msg_error_prefix", msg=msg), error=True)
                    self.load_history()
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _on_done(self, url: str, res: dict):
        name = f"{res['artist']} — {res['title']}"
        src = res.get("source")
        if src == "yt_fallback":
            note = tr(
                "done_yt_fallback_note",
                reason=res.get("restriction") or tr("restr_unavailable"),
                url=res.get("yt_url") or "",
                diff=float(res.get("yt_diff") or 0.0),
            )
            status, shown = "ok_yt", tr("done_yt_fallback_shown", name=name)
        elif src == "alt_fallback":
            provider = res.get("alt_provider") or "Alt"
            note = tr(
                "done_alt_fallback_note",
                reason=res.get("restriction") or tr("restr_unavailable"),
                provider=provider,
                url=res.get("alt_url") or "",
                diff=float(res.get("alt_diff") or 0.0),
            )
            status, shown = "ok_alt", tr("done_alt_fallback_shown", provider=provider, name=name)
        elif src == "youtube":
            note = tr("done_yt_sc_note") if res.get("enriched_from_sc") else tr("done_yt_note")
            status, shown = "ok_direct_yt", tr("done_yt_shown", name=name)
        elif src == "sc_fallback":
            note = tr("done_sc_fb_note", url=res.get("sc_url") or "")
            status, shown = "ok_sc_fb", tr("done_sc_fb_shown", name=name)
        else:
            note, status, shown = "", "ok", tr("done_sc_shown", name=name)
        db.save(url, status, res["title"], res["artist"], res["path"], error=note)
        self.progress.set(1)
        self.progress.burst()
        self._pulse_download_btn(False)
        self._set_status(shown, success=True)
        self.load_tracks()
        self.load_history()

    def _set_status(self, text: str, error=False, success=False):
        self._status_is_default = False
        color = "#f87171" if error else ("#34d399" if success else MUTED)
        self.status.configure(text=text, text_color=color)

    # ════════════════════════════════════════════════════════════ операции с файлами
    def _sel_tracks(self) -> list[Path]:
        """Возвращает треки, отмеченные галочкой, или выделенные строки таблицы."""
        if self.checked_tracks:
            return [Path(iid) for iid in self.tracks.get_children() if iid in self.checked_tracks]
        return [Path(i) for i in self.tracks.selection()]

    def _err(self, e: Exception):
        messagebox.showerror(APP_NAME, str(e))

    def new_folder(self):
        name = ctk.CTkInputDialog(
            text=tr("dlg_new_folder_prompt", name=self.current.name),
            title=tr("dlg_new_folder_title"),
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
            return self._err(library.LibraryError(tr("lib_cannot_rename_root")))
        name = ctk.CTkInputDialog(text=tr("dlg_rename_folder_prompt"), title=tr("dlg_rename_title")).get_input()
        if name:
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
            return self.rename_folder() if not sel else self._set_status(tr("msg_select_one_track"), error=True)
        name = ctk.CTkInputDialog(text=tr("dlg_rename_track_prompt"), title=tr("dlg_rename_title")).get_input()
        if name:
            try:
                new = library.rename(sel[0], name)
            except (library.LibraryError, OSError) as e:
                return self._err(e)
            db.update_path(str(sel[0]), str(new))
            self.load_tracks()
            self.load_history()
        return None

    def delete_folder(self):
        if messagebox.askyesno(
            APP_NAME,
            tr("ask_del_folder", name=self.current.name),
        ):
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
        if messagebox.askyesno(APP_NAME, tr("ask_del_tracks", count=len(sel))):
            for p in sel:
                try:
                    library.delete(p, self.root_dir)
                except (library.LibraryError, OSError) as e:
                    return self._err(e)
            self.checked_tracks.clear()
            self.load_tracks()
            self.load_history()
            self._set_status(tr("msg_deleted_trash", count=len(sel)))
        return None

    def play_selected(self, _event=None):
        if _event is not None and self.tracks.identify_column(_event.x) == "#1":
            return
        if _event is not None:
            sel = [Path(i) for i in self.tracks.selection()] or self._sel_tracks()
        else:
            sel = self._sel_tracks()
        if sel:
            os.startfile(sel[0])

    def open_in_explorer(self):
        os.startfile(self.current)

    def move_dialog(self):
        sel = self._sel_tracks()
        if not sel:
            return self._set_status(tr("msg_select_tracks_move"), error=True)
        dlg = FolderPicker(self, self.root_dir, tr("picker_move_tracks"))
        self.wait_window(dlg)
        if dlg.result:
            self._move_paths(sel, dlg.result)
        return None

    def move_dialog_folder(self):
        if self.current == self.root_dir:
            return self._err(library.LibraryError(tr("lib_cannot_move_root")))
        dlg = FolderPicker(self, self.root_dir, tr("picker_move_folder", name=self.current.name))
        self.wait_window(dlg)
        if dlg.result:
            self._move_paths([self.current], dlg.result)
        return None

    def _move_paths(self, paths: list[Path], dest: Path):
        moved = 0
        for src in paths:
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
                else:
                    db.update_prefix(str(src), str(new))
                    if self.current == src:
                        self.current = new
        if moved:
            self.checked_tracks.clear()
            self._set_status(tr("msg_moved", count=moved, dest=dest.name))
        self.refresh()

    def change_root(self):
        d = filedialog.askdirectory(title=tr("dlg_choose_root"), initialdir=str(self.root_dir))
        if d:
            self.root_dir = Path(d)
            config.set_music_root(self.root_dir)
            self.current = self.root_dir
            self.refresh()

    def _on_close(self):
        self.progress.stop()
        self.bridge.stop()
        self.destroy()
