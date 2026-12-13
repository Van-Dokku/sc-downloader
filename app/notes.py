"""
notes.py — правая панель DJ-заметок в стиле Sticky Notes для подготовки DJ-сетов.

Возможности v1.6:
  • Хранение заметок и групп в %APPDATA%\\SCDownloader\\dj_notes.json + автоматическая
    синхронизация текстовых файлов (.txt) в %APPDATA%\\SCDownloader\\DJ Notes для быстрого
    открытия всех заметок в Проводнике Windows по одной кнопке «📂»;
  • Виртуализация и ленивый редактор: неактивные карточки используют лёгкий CTkLabel,
    а полноценный CTkTextbox создаётся только на время редактирования выбранного стикера
    (мгновенная отрисовка даже при 50+ заметках);
  • Компактное сворачивание отдельных заметок (▾/▸) и постраничная подгрузка;
  • Дросселирование (60 FPS) горизонтального смахивания (Swipe-to-Delete) без подтормаживаний.
"""
import datetime as dt
import json
import os
import re
import sys
import time
import tkinter as tk
import uuid
from pathlib import Path
from typing import Callable

import customtkinter as ctk

from . import config, icons
from .fx import bind_tooltip, ease_out_cubic, enable_smooth_window_resize, lerp_color
from .i18n import tr

DEFAULT_GROUPS_RU = ["🌅 Warmup", "🔥 Peak Time", "🌙 Deep / Vibe", "⚡ Переходы", "💡 Идеи"]
DEFAULT_GROUPS_EN = ["🌅 Warmup", "🔥 Peak Time", "🌙 Deep / Vibe", "⚡ Transitions", "💡 Ideas"]

# Палитра стикеров: (код: (фон_покоя, фон_наведения, акцентная_полоска_и_рамка))
NOTE_COLORS: dict[str, tuple[str, str, str]] = {
    "amber":  ("#251f16", "#30271b", "#f59e0b"),
    "coral":  ("#27191b", "#332023", "#fb7185"),
    "mint":   ("#152520", "#1b312a", "#34d399"),
    "violet": ("#1e1b2d", "#28233d", "#a78bfa"),
    "sky":    ("#15212b", "#1c2b39", "#38bdf8"),
}
NOTE_COLOR_ORDER = ("amber", "coral", "mint", "violet", "sky")
_BAD_FS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _notes_file() -> Path:
    return config.data_dir() / "dj_notes.json"


def default_groups(lang: str | None = None) -> list[str]:
    code = config.normalize_lang(lang)
    return list(DEFAULT_GROUPS_EN if code == "en" else DEFAULT_GROUPS_RU)


def _safe_file_part(raw: str, fallback: str = "Note", max_len: int = 36) -> str:
    # Оставляем буквы, цифры, пробелы и дефисы для аккуратных имён в Проводнике
    cleaned = _BAD_FS_RE.sub(" ", raw or "")
    cleaned = re.sub(r"[^\w\sа-яА-ЯёЁ\-()+]", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._-")
    return (cleaned[:max_len].strip() or fallback)


def sync_notes_to_explorer_dir(data: dict) -> Path:
    """
    Синхронизирует все сохранённые DJ-заметки в читаемые .txt файлы внутри
    %APPDATA%\\SCDownloader\\DJ Notes (сводный файл сета + отдельные файлы заметок).
    """
    out_dir = config.notes_export_dir()
    notes = [n for n in (data.get("notes") or []) if isinstance(n, dict)]
    groups = [str(g).strip() for g in (data.get("groups") or []) if str(g).strip()]

    expected_names: set[str] = set()

    # 1) Сводный файл всех заметок по группам
    summary_name = "00_Все_DJ_заметки.txt"
    expected_names.add(summary_name)
    lines: list[str] = [
        "═══════════════════════════════════════════════════════════",
        "  SC Downloader — Сводка DJ-заметок для подготовки сета",
        f"  Обновлено: {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"  Всего заметок: {len(notes)}",
        "═══════════════════════════════════════════════════════════",
        "",
    ]

    grouped: dict[str, list[dict]] = {g: [] for g in groups}
    other: list[dict] = []
    for n in notes:
        g = str(n.get("group") or "").strip()
        if g in grouped:
            grouped[g].append(n)
        else:
            other.append(n)

    for g_name, g_items in [*grouped.items(), ("Прочее", other)]:
        if not g_items:
            continue
        lines.append(f"■ {g_name} ({len(g_items)})")
        lines.append("───────────────────────────────────────────────────────────")
        for n in g_items:
            ts = float(n.get("updated_at") or time.time())
            dt_str = dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
            txt = str(n.get("text") or "").strip() or "(пустая заметка)"
            lines.append(f"[{dt_str}] {txt}")
            lines.append("")

    try:
        (out_dir / summary_name).write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass

    # 2) Отдельный .txt файл на каждую заметку
    for idx, n in enumerate(notes, 1):
        nid = _safe_file_part(str(n.get("id") or f"{idx}"), fallback=str(idx), max_len=12)
        grp = _safe_file_part(str(n.get("group") or "Set"), fallback="Set", max_len=18)
        first_line = (str(n.get("text") or "").strip().splitlines() or ["Заметка"])[0]
        snip = _safe_file_part(first_line, fallback="Заметка", max_len=32)
        fname = f"{idx:02d}_{grp}_{snip}_{nid}.txt"
        expected_names.add(fname)
        ts = float(n.get("updated_at") or time.time())
        dt_str = dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
        body = "\n".join([
            f"Группа: {n.get('group') or '—'}",
            f"Цвет:   {n.get('color') or 'amber'}",
            f"Дата:   {dt_str}",
            "────────────────────────────────────────",
            str(n.get("text") or "").strip(),
            "",
        ])
        try:
            (out_dir / fname).write_text(body, encoding="utf-8")
        except OSError:
            pass

    # Удаляем устаревшие автосгенерированные .txt удалённых заметок
    try:
        for existing in out_dir.glob("*.txt"):
            if existing.name not in expected_names:
                existing.unlink(missing_ok=True)
    except OSError:
        pass

    return out_dir


def open_notes_in_explorer(data: dict | None = None) -> Path:
    """Синхронизирует .txt файлы заметок и открывает папку с ними в Проводнике Windows."""
    payload = data if isinstance(data, dict) else load_notes_data()
    folder = sync_notes_to_explorer_dir(payload)
    if sys.platform == "win32":
        try:
            os.startfile(str(folder))
        except OSError:
            pass
    return folder


def load_notes_data(lang: str | None = None) -> dict:
    """Читает dj_notes.json; при отсутствии создаёт стартовые группы и приветственную заметку."""
    p = _notes_file()
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                groups = [str(g).strip() for g in (data.get("groups") or []) if str(g).strip()]
                notes = [n for n in (data.get("notes") or []) if isinstance(n, dict)]
                if not groups:
                    groups = default_groups(lang)
                return {"groups": groups, "notes": notes}
        except (OSError, ValueError):
            pass

    groups = default_groups(lang)
    starter = {
        "id": uuid.uuid4().hex[:10],
        "group": groups[0],
        "color": "amber",
        "text": tr("notes_starter_text", lang),
        "collapsed": False,
        "updated_at": time.time(),
    }
    return {"groups": groups, "notes": [starter]}


def save_notes_data(data: dict) -> None:
    """Атомарно сохраняет заметки в dj_notes.json и синхронизирует папку текстовых заметок."""
    payload = {
        "groups": list(data.get("groups") or []),
        "notes": list(data.get("notes") or []),
    }
    p = _notes_file()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    sync_notes_to_explorer_dir(payload)


class StickyNoteCard(ctk.CTkFrame):
    """
    Стикер заметки с ленивой инициализацией текстового редактора (CTkLabel в покое →
    CTkTextbox по клику), сворачиванием карточки и 60-FPS смахиванием для удаления.
    """

    CARD_H = 144
    COLLAPSED_H = 58
    SWIPE_THRESHOLD = 82

    def __init__(
        self,
        master_slot: ctk.CTkFrame,
        note: dict,
        groups: list[str],
        on_change: Callable[[], None],
        on_swipe_delete: Callable[[dict, "StickyNoteCard"], None],
        lang: str = "ru",
        animate_in: bool = False,
        auto_focus_editor: bool = False,
        wrap_px: int = 256,
    ):
        self.note = note
        self.groups = groups
        self.lang = lang
        self._on_change = on_change
        self._on_swipe_delete = on_swipe_delete
        self._slot = master_slot

        col_key = note.get("color") if note.get("color") in NOTE_COLORS else "amber"
        self.note["color"] = col_key
        bg, hover_bg, accent = NOTE_COLORS[col_key]
        self._bg = bg
        self._hover_bg = hover_bg
        self._accent = accent
        self._collapsed = bool(note.get("collapsed", False))
        cur_h = self.COLLAPSED_H if self._collapsed else self.CARD_H

        super().__init__(
            master_slot,
            fg_color=bg,
            border_width=1,
            border_color=lerp_color("#262b38", accent, 0.35),
            corner_radius=10,
            height=cur_h,
        )
        self.pack_propagate(False)

        self._hover_t = 0.0
        self._hover_target = 0.0
        self._hover_after: str | None = None

        self._drag_start_x = 0
        self._drag_dx = 0
        self._pending_dx = 0
        self._drag_armed = False
        self._dragging = False
        self._drag_frame_job: str | None = None
        self._snap_after: str | None = None
        self.textbox: ctk.CTkTextbox | None = None

        # Верхняя цветная полоска стикера (ручка перетаскивания)
        self.strip = ctk.CTkFrame(self, fg_color=accent, height=4, corner_radius=2)
        self.strip.pack(fill="x", padx=8, pady=(6, 4))

        # Шапка стикера: кнопка сворачивания, группа, ручка ⇄, цветовые точки
        self.head = ctk.CTkFrame(self, fg_color="transparent", height=22)
        self.head.pack(fill="x", padx=8, pady=(0, 3))

        self.collapse_btn = ctk.CTkButton(
            self.head,
            text="▸" if self._collapsed else "▾",
            width=18,
            height=20,
            corner_radius=5,
            fg_color="transparent",
            hover_color=lerp_color(bg, "#ffffff", 0.12),
            text_color="#cbd5e1",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.toggle_collapse,
        )
        self.collapse_btn.pack(side="left", padx=(0, 2))

        cur_grp = note.get("group") or (groups[0] if groups else "💡")
        self.grp_btn = ctk.CTkButton(
            self.head,
            text=f"{cur_grp} ▾",
            width=92,
            height=21,
            corner_radius=6,
            fg_color=lerp_color(bg, "#0f1117", 0.35),
            hover_color=lerp_color(bg, accent, 0.32),
            text_color="#e2e8f0",
            font=ctk.CTkFont(size=10, weight="bold"),
            command=self._open_group_popup,
        )
        self.grp_btn.pack(side="left")

        # Единый лёгкий Canvas для 5 цветовых кружков вместо 5 отдельных CTkButton
        self.dots_canvas = tk.Canvas(
            self.head,
            width=56,
            height=16,
            bg=bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.dots_canvas.pack(side="right", padx=(2, 0))
        self.dots_canvas.bind("<Button-1>", self._on_dots_click)
        self._redraw_dots()

        self.drag_hint = ctk.CTkLabel(
            self.head,
            text="⇄",
            text_color="#64748b",
            font=ctk.CTkFont(size=12, weight="bold"),
            cursor="sb_h_double_arrow",
        )
        self.drag_hint.pack(side="right", padx=(2, 2))

        # Контейнер тела заметки (по умолчанию лёгкий CTkLabel; по клику — CTkTextbox)
        self.body_frame = ctk.CTkFrame(
            self,
            fg_color=lerp_color(bg, "#0f1117", 0.30),
            corner_radius=7,
        )
        self.body_frame.pack_propagate(False)
        if not self._collapsed:
            self.body_frame.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self.preview_lbl = ctk.CTkLabel(
            self.body_frame,
            text=self._display_text(),
            text_color="#f1f5f9" if (note.get("text") or "").strip() else "#64748b",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            justify="left",
            anchor="nw",
            wraplength=max(140, int(wrap_px)),
            cursor="xterm",
        )
        self.preview_lbl.pack(fill="both", expand=True, padx=8, pady=6)
        self.preview_lbl.bind("<Button-1>", lambda _e: self.activate_editor())
        self.body_frame.bind("<Button-1>", lambda _e: self.activate_editor())

        for w in (self, self.strip, self.head, self.drag_hint, self.body_frame, self.preview_lbl):
            w.bind("<Enter>", self._on_enter, add="+")
            w.bind("<Leave>", self._on_leave, add="+")

        for handle in (self, self.strip, self.head, self.drag_hint):
            handle.bind("<ButtonPress-1>", self._on_drag_start, add="+")
            handle.bind("<B1-Motion>", self._on_drag_motion, add="+")
            handle.bind("<ButtonRelease-1>", self._on_drag_end, add="+")

        self.place(x=0, y=0, relwidth=1.0)
        if animate_in:
            self._play_appear()
        if auto_focus_editor and not self._collapsed:
            self.after(40, self.activate_editor)

    def _display_text(self) -> str:
        raw = str(self.note.get("text") or "").strip()
        if not raw:
            return tr("notes_click_to_write", self.lang)
        lines = raw.splitlines()
        if len(lines) > 4:
            return "\n".join(lines[:4]) + "…"
        return raw if len(raw) <= 210 else raw[:208] + "…"

    def apply_language(self, lang: str) -> None:
        """Обновляет язык стикера на месте без пересоздания виджетов."""
        self.lang = lang
        if self.textbox is None and not str(self.note.get("text") or "").strip():
            try:
                self.preview_lbl.configure(text=self._display_text())
            except tk.TclError:
                pass

    def activate_editor(self) -> None:
        """Лениво создаёт CTkTextbox только когда пользователь кликнул для ввода текста."""
        if self._dragging or self.textbox is not None:
            return
        if self._collapsed:
            self.toggle_collapse()
        self.preview_lbl.pack_forget()
        tb = ctk.CTkTextbox(
            self.body_frame,
            fg_color="transparent",
            text_color="#f1f5f9",
            border_width=0,
            corner_radius=6,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            wrap="word",
            height=86,
        )
        tb.pack(fill="both", expand=True, padx=2, pady=2)
        cur_txt = str(self.note.get("text") or "")
        if cur_txt:
            tb.insert("1.0", cur_txt)
        tb.bind("<KeyRelease>", self._on_text_edit)
        tb.bind("<FocusOut>", self._deactivate_editor, add="+")
        self.textbox = tb
        try:
            tb.focus_set()
            tb._textbox.mark_set("insert", "end")
        except Exception:
            pass

    def _deactivate_editor(self, _e=None) -> None:
        if self.textbox is None:
            return
        try:
            self.note["text"] = self.textbox.get("1.0", "end-1c")
            self.textbox.destroy()
        except tk.TclError:
            pass
        self.textbox = None
        has_txt = bool((self.note.get("text") or "").strip())
        try:
            self.preview_lbl.configure(
                text=self._display_text(),
                text_color="#f1f5f9" if has_txt else "#64748b",
            )
            if not self._collapsed:
                self.preview_lbl.pack(fill="both", expand=True, padx=8, pady=6)
        except tk.TclError:
            pass

    def toggle_collapse(self) -> None:
        if self.textbox is not None:
            self._deactivate_editor()
        self._collapsed = not self._collapsed
        self.note["collapsed"] = self._collapsed
        target_h = self.COLLAPSED_H if self._collapsed else self.CARD_H
        self.collapse_btn.configure(text="▸" if self._collapsed else "▾")
        if self._collapsed:
            self.body_frame.pack_forget()
        else:
            self.body_frame.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        try:
            self.configure(height=target_h)
            self._slot.configure(height=target_h)
        except tk.TclError:
            pass
        self._on_change()

    def _play_appear(self) -> None:
        steps = 7
        st = {"i": 0}

        def _tick() -> None:
            st["i"] += 1
            k = ease_out_cubic(st["i"] / steps)
            try:
                self.place(x=int(round((1.0 - k) * 24)), y=0, relwidth=1.0)
                self.configure(fg_color=lerp_color("#161922", self._bg, k))
            except tk.TclError:
                return
            if st["i"] < steps:
                self.after(15, _tick)
            else:
                try:
                    self.place(x=0, y=0, relwidth=1.0)
                except tk.TclError:
                    pass

        _tick()

    def _on_enter(self, _e=None) -> None:
        self._hover_target = 1.0
        if self._hover_after is None:
            self._step_hover()

    def _on_leave(self, _e=None) -> None:
        try:
            px, py = self.winfo_pointerx(), self.winfo_pointery()
            rx, ry = self.winfo_rootx(), self.winfo_rooty()
            rw, rh = self.winfo_width(), self.winfo_height()
            if rx <= px <= rx + rw and ry <= py <= ry + rh:
                return
        except tk.TclError:
            pass
        self._hover_target = 0.0
        if self._hover_after is None:
            self._step_hover()

    def _step_hover(self) -> None:
        self._hover_after = None
        step = 0.25
        if abs(self._hover_target - self._hover_t) <= step:
            self._hover_t = self._hover_target
        elif self._hover_target > self._hover_t:
            self._hover_t += step
        else:
            self._hover_t -= step

        k = ease_out_cubic(self._hover_t)
        base_b = lerp_color("#262b38", self._accent, 0.35)
        hov_b = lerp_color("#262b38", self._accent, 0.85)
        cur_bg = lerp_color(self._bg, self._hover_bg, k)
        try:
            self.configure(
                fg_color=cur_bg,
                border_color=lerp_color(base_b, hov_b, k),
            )
            self.dots_canvas.configure(bg=cur_bg)
        except tk.TclError:
            return
        if abs(self._hover_target - self._hover_t) > 1e-3:
            self._hover_after = self.after(16, self._step_hover)

    def _redraw_dots(self) -> None:
        self.dots_canvas.delete("all")
        active = self.note.get("color") or "amber"
        for i, ck in enumerate(NOTE_COLOR_ORDER):
            _, _, dot_col = NOTE_COLORS[ck]
            cx = 6 + i * 11
            cy = 8
            r = 4.0
            outline = "#ffffff" if ck == active else ""
            width = 1.5 if ck == active else 0
            self.dots_canvas.create_oval(
                cx - r, cy - r, cx + r, cy + r, fill=dot_col, outline=outline, width=width
            )

    def _on_dots_click(self, e) -> None:
        idx = int(max(0, e.x - 1) // 11)
        if 0 <= idx < len(NOTE_COLOR_ORDER):
            self._set_color(NOTE_COLOR_ORDER[idx])

    def _open_group_popup(self) -> None:
        menu = tk.Menu(
            self,
            tearoff=0,
            bg="#161922",
            fg="#f1f5f9",
            activebackground="#283044",
            activeforeground="#ffffff",
            relief="flat",
            bd=1,
            font=("Segoe UI", 9),
        )
        for grp in self.groups:
            menu.add_command(label=grp, command=lambda g=grp: self._on_group_picked(g))
        try:
            menu.tk_popup(self.grp_btn.winfo_rootx(), self.grp_btn.winfo_rooty() + self.grp_btn.winfo_height())
        finally:
            menu.grab_release()

    def _on_group_picked(self, choice: str) -> None:
        self.note["group"] = choice
        self.note["updated_at"] = time.time()
        try:
            self.grp_btn.configure(text=f"{choice} ▾")
        except tk.TclError:
            pass
        self._on_change()

    def _set_color(self, col_key: str) -> None:
        if col_key not in NOTE_COLORS:
            return
        self.note["color"] = col_key
        self.note["updated_at"] = time.time()
        bg, hover_bg, accent = NOTE_COLORS[col_key]
        self._bg, self._hover_bg, self._accent = bg, hover_bg, accent
        try:
            self.configure(fg_color=bg, border_color=lerp_color("#262b38", accent, 0.65))
            self.strip.configure(fg_color=accent)
            self.body_frame.configure(fg_color=lerp_color(bg, "#0f1117", 0.30))
            self.grp_btn.configure(
                fg_color=lerp_color(bg, "#0f1117", 0.35),
                hover_color=lerp_color(bg, accent, 0.32),
            )
            self.dots_canvas.configure(bg=bg)
            self._redraw_dots()
        except tk.TclError:
            pass
        self._on_change()

    def _on_text_edit(self, _e=None) -> None:
        if self.textbox is None:
            return
        try:
            self.note["text"] = self.textbox.get("1.0", "end-1c")
        except tk.TclError:
            return
        self.note["updated_at"] = time.time()
        self._on_change()

    def _on_drag_start(self, e) -> None:
        if self._snap_after is not None:
            try:
                self.after_cancel(self._snap_after)
            except tk.TclError:
                pass
            self._snap_after = None
        self._drag_start_x = e.x_root
        self._drag_dx = 0
        self._pending_dx = 0
        self._drag_armed = True
        self._dragging = False

    def _on_drag_motion(self, e) -> None:
        if not self._drag_armed:
            return
        dx = int(e.x_root - self._drag_start_x)
        if not self._dragging and abs(dx) < 5:
            return
        self._dragging = True
        self._pending_dx = dx
        if self._drag_frame_job is None:
            self._drag_frame_job = self.after(14, self._flush_drag_place)

    def _flush_drag_place(self) -> None:
        self._drag_frame_job = None
        if not self._dragging:
            return
        dx = self._pending_dx
        self._drag_dx = dx
        try:
            self.place(x=dx, y=0, relwidth=1.0)
            if abs(dx) >= self.SWIPE_THRESHOLD:
                self.configure(border_color="#f87171")
            else:
                self.configure(border_color=lerp_color("#262b38", self._accent, 0.75))
        except tk.TclError:
            pass

    def _on_drag_end(self, _e=None) -> None:
        if not self._drag_armed:
            return
        self._drag_armed = False
        if self._drag_frame_job is not None:
            try:
                self.after_cancel(self._drag_frame_job)
            except tk.TclError:
                pass
            self._drag_frame_job = None
        if not self._dragging:
            return
        self._dragging = False
        dx = self._pending_dx
        self._drag_dx = dx
        if abs(dx) >= self.SWIPE_THRESHOLD:
            direction = 1 if dx >= 0 else -1
            self._animate_fly_out(direction)
        else:
            self._animate_snap_back(dx)

    def _animate_snap_back(self, start_dx: int) -> None:
        if abs(start_dx) < 2:
            try:
                self.place(x=0, y=0, relwidth=1.0)
            except tk.TclError:
                pass
            return
        steps = 7
        st = {"i": 0}

        def _tick() -> None:
            st["i"] += 1
            k = ease_out_cubic(st["i"] / steps)
            cur = int(round(start_dx * (1.0 - k)))
            try:
                self.place(x=cur, y=0, relwidth=1.0)
            except tk.TclError:
                return
            if st["i"] < steps:
                self._snap_after = self.after(15, _tick)
            else:
                self._snap_after = None
                try:
                    self.configure(border_color=lerp_color("#262b38", self._accent, 0.35))
                except tk.TclError:
                    pass

        _tick()

    def _animate_fly_out(self, direction: int) -> None:
        start_dx = self._drag_dx
        target_dx = direction * max(320, self.winfo_width() + 40)
        steps = 8
        st = {"i": 0}

        def _tick() -> None:
            st["i"] += 1
            k = ease_out_cubic(st["i"] / steps)
            cur = int(round(start_dx + (target_dx - start_dx) * k))
            try:
                self.place(x=cur, y=0, relwidth=1.0)
            except tk.TclError:
                return
            if st["i"] < steps:
                self.after(15, _tick)
            else:
                self._on_swipe_delete(self.note, self)

        _tick()


class DJNotesPanel(ctk.CTkFrame):
    """
    Правая панель DJ-заметок (Sticky Notes) с виртуализацией редакторов и открытием в Проводнике.
    """

    PAGE_SIZE = 20
    MIN_WIDTH = 254
    MAX_WIDTH = 580

    def __init__(self, master, lang: str = "ru", width: int = 324):
        clamped_w = max(self.MIN_WIDTH, min(self.MAX_WIDTH, int(width)))
        super().__init__(
            master,
            width=clamped_w,
            fg_color="#161922",
            border_width=1,
            border_color="#262b38",
            corner_radius=12,
        )
        self.pack_propagate(False)
        self.lang = lang
        self._panel_width = clamped_w
        self._last_wrap_w = clamped_w
        self._data = load_notes_data(lang)
        self._filter_group = "__all__"
        self._sort_mode = "group"  # 'group' | 'newest' | 'color'
        self._visible_limit = self.PAGE_SIZE
        self._save_timer: str | None = None
        self._undo_note: dict | None = None
        self._undo_timer: str | None = None
        self._last_added_id: str | None = None
        self._focus_added_id: str | None = None
        self._suppress_cb = False
        self._empty_lbl: ctk.CTkLabel | None = None
        self._more_btn: ctk.CTkButton | None = None
        self._more_remaining: int = 0

        # Гарантируем, что папка с .txt заметками сразу актуальна для открытия в Проводнике
        sync_notes_to_explorer_dir(self._data)
        self._build_ui()
        self.render_notes()

    def _build_ui(self) -> None:
        # Шапка: заголовок + «+ Заметка», «💾», «📂» (открыть папку всех заметок в Проводнике)
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=10, pady=(10, 6))

        self.title_lbl = ctk.CTkLabel(
            top,
            text=tr("notes_title", self.lang),
            text_color="#f1f5f9",
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.title_lbl.pack(side="left")

        self.open_dir_btn = ctk.CTkButton(
            top,
            text=tr("notes_open_dir_btn", self.lang),
            width=30,
            height=26,
            corner_radius=7,
            fg_color="#102a2a",
            hover_color="#173d3d",
            border_width=1,
            border_color="#14b8a6",
            text_color="#5eead4",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.open_explorer_folder,
        )
        self.open_dir_btn.pack(side="right", padx=(3, 0))

        self.save_btn = ctk.CTkButton(
            top,
            text=tr("notes_save_btn", self.lang),
            width=64,
            height=26,
            corner_radius=7,
            fg_color="#1e2433",
            hover_color="#283044",
            border_width=1,
            border_color="#343d54",
            text_color="#cbd5e1",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.save_now,
        )
        self.save_btn.pack(side="right", padx=(3, 0))

        # Компактная оранжевая кнопка со значком «+» (исправление скриншота 5 — никогда не сжимается)
        self._plus_icon = icons.make_plus_icon((13, 13))
        self.add_btn = ctk.CTkButton(
            top,
            text="",
            image=self._plus_icon,
            width=28,
            height=26,
            corner_radius=7,
            fg_color="#ff5500",
            hover_color="#ff6a1f",
            border_width=1,
            border_color="#ff8547",
            command=lambda: self.add_note(focus_editor=True),
        )
        self.add_btn.pack(side="right", padx=(3, 0))

        bind_tooltip(self.open_dir_btn, lambda: tr("tip_notes_open_dir", self.lang))
        bind_tooltip(self.save_btn, lambda: tr("tip_notes_save", self.lang))
        bind_tooltip(self.add_btn, lambda: tr("tip_notes_add", self.lang))

        # Фильтр по группам + кнопка новой группы + сортировка
        controls = ctk.CTkFrame(self, fg_color="transparent")
        controls.pack(fill="x", padx=10, pady=(0, 6))

        self.filter_menu = ctk.CTkOptionMenu(
            controls,
            values=self._filter_values(),
            width=96,
            height=26,
            dynamic_resizing=False,
            corner_radius=7,
            fg_color="#222736",
            button_color="#30384d",
            button_hover_color="#2c3347",
            dropdown_fg_color="#161922",
            dropdown_hover_color="#242c40",
            dropdown_text_color="#f1f5f9",
            text_color="#f1f5f9",
            font=ctk.CTkFont(size=11),
            dropdown_font=ctk.CTkFont(size=11),
            command=self._on_filter_change,
        )
        self.filter_menu.set(tr("notes_all_groups", self.lang))
        self.filter_menu.pack(side="left", fill="x", expand=True)

        self.add_group_btn = ctk.CTkButton(
            controls,
            text="+",
            width=26,
            height=26,
            corner_radius=7,
            fg_color="#222736",
            hover_color="#2c3347",
            border_width=1,
            border_color="#30384d",
            text_color="#e2e8f0",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._create_group,
        )
        self.add_group_btn.pack(side="left", padx=(3, 3))
        bind_tooltip(self.add_group_btn, lambda: tr("tip_notes_add_group", self.lang))

        self.sort_menu = ctk.CTkOptionMenu(
            controls,
            values=self._sort_values(),
            width=104,
            height=26,
            dynamic_resizing=False,
            corner_radius=7,
            fg_color="#222736",
            button_color="#30384d",
            button_hover_color="#2c3347",
            dropdown_fg_color="#161922",
            dropdown_hover_color="#242c40",
            dropdown_text_color="#f1f5f9",
            text_color="#cbd5e1",
            font=ctk.CTkFont(size=11),
            dropdown_font=ctk.CTkFont(size=11),
            command=self._on_sort_change,
        )
        self.sort_menu.set(self._sort_values()[0])
        self.sort_menu.pack(side="right")

        # Подсказка про смахивание + кнопка «Отменить»
        sub_row = ctk.CTkFrame(self, fg_color="transparent")
        sub_row.pack(fill="x", padx=10, pady=(0, 6))
        self.hint_lbl = ctk.CTkLabel(
            sub_row,
            text=tr("notes_swipe_hint", self.lang),
            text_color="#64748b",
            font=ctk.CTkFont(size=10),
            anchor="w",
            justify="left",
            wraplength=max(140, self._panel_width - 28),
        )
        self.hint_lbl.pack(side="left", fill="x", expand=True)

        self.undo_btn = ctk.CTkButton(
            sub_row,
            text=tr("notes_undo", self.lang),
            width=82,
            height=20,
            corner_radius=6,
            fg_color="#261d24",
            hover_color="#38252f",
            border_width=1,
            border_color="#fb7185",
            text_color="#fecdd3",
            font=ctk.CTkFont(size=10, weight="bold"),
            command=self._undo_delete,
        )

        self.scroll = ctk.CTkScrollableFrame(
            self,
            fg_color="#11141c",
            corner_radius=10,
            scrollbar_button_color="#222736",
            scrollbar_button_hover_color="#2c3347",
        )
        self.scroll.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.after_idle(self.apply_clip_styles)

    def apply_clip_styles(self) -> None:
        """Включает аппаратное Win32-отсечение на панели заметок и внутренних контейнерах прокрутки."""
        for target in (
            self,
            self.scroll,
            getattr(self.scroll, "_parent_frame", None),
            getattr(self.scroll, "_parent_canvas", None),
        ):
            if target is not None:
                enable_smooth_window_resize(target)

    def _filter_values(self) -> list[str]:
        return [tr("notes_all_groups", self.lang), *self._data["groups"]]

    def _sort_values(self) -> list[str]:
        return [
            tr("notes_sort_group", self.lang),
            tr("notes_sort_newest", self.lang),
            tr("notes_sort_color", self.lang),
        ]

    def export_data(self) -> dict:
        """Возвращает копию заметок и групп для резервного копирования."""
        return {
            "groups": list(self._data.get("groups") or []),
            "notes": [dict(n) for n in (self._data.get("notes") or [])],
        }

    def reload_from_disk(self) -> None:
        """Перечитывает заметки с диска (например, после импорта JSON-бэкапа)."""
        self._data = load_notes_data(self.lang)
        self._filter_group = "__all__"
        self._visible_limit = self.PAGE_SIZE
        sync_notes_to_explorer_dir(self._data)
        self.apply_language(self.lang)
        self.render_notes()

    def open_explorer_folder(self) -> Path:
        """Сбрасывает несохранённые правки и открывает папку всех заметок в Проводнике."""
        if self._save_timer is not None:
            try:
                self.after_cancel(self._save_timer)
            except tk.TclError:
                pass
            self._save_timer = None
        save_notes_data(self._data)
        return open_notes_in_explorer(self._data)

    def apply_language(self, lang: str) -> None:
        """Мгновенно обновляет язык панели заметок in-place без пересоздания карточек (< 0.5 мс)."""
        self.lang = lang
        self._suppress_cb = True
        try:
            self.title_lbl.configure(text=tr("notes_title", lang))
            self.open_dir_btn.configure(text=tr("notes_open_dir_btn", lang))
            self.save_btn.configure(text=tr("notes_save_btn", lang))
            self.hint_lbl.configure(text=tr("notes_swipe_hint", lang))
            self.undo_btn.configure(text=tr("notes_undo", lang))
            fvals = self._filter_values()
            self.filter_menu.configure(values=fvals)
            self.filter_menu.set(
                tr("notes_all_groups", lang) if self._filter_group == "__all__" else self._filter_group
            )
            svals = self._sort_values()
            self.sort_menu.configure(values=svals)
            idx = {"group": 0, "newest": 1, "color": 2}.get(self._sort_mode, 0)
            self.sort_menu.set(svals[idx])
        finally:
            self._suppress_cb = False

        # Обновляем существующие виджеты списка заметок на месте
        if self._empty_lbl is not None:
            try:
                if self._empty_lbl.winfo_exists():
                    self._empty_lbl.configure(text=tr("notes_empty", lang))
                    return
            except tk.TclError:
                self._empty_lbl = None

        drop_txt = tr("notes_drop_delete", lang)
        for child in self.scroll.winfo_children():
            drop_lbl = getattr(child, "_drop_lbl", None)
            if drop_lbl is not None:
                try:
                    drop_lbl.configure(text=drop_txt)
                except tk.TclError:
                    pass
            card = getattr(child, "_note_card", None)
            if card is not None:
                card.apply_language(lang)

        if self._more_btn is not None:
            try:
                if self._more_btn.winfo_exists():
                    self._more_btn.configure(text=tr("notes_show_more", lang, count=self._more_remaining))
            except tk.TclError:
                self._more_btn = None

    def _on_filter_change(self, choice: str) -> None:
        if self._suppress_cb:
            return
        self._filter_group = "__all__" if choice == tr("notes_all_groups", self.lang) else choice
        self._visible_limit = self.PAGE_SIZE
        self.render_notes()

    def _on_sort_change(self, choice: str) -> None:
        if self._suppress_cb:
            return
        svals = self._sort_values()
        if choice == svals[1]:
            self._sort_mode = "newest"
        elif choice == svals[2]:
            self._sort_mode = "color"
        else:
            self._sort_mode = "group"
        self.render_notes()

    def _create_group(self) -> None:
        name = ctk.CTkInputDialog(
            text=tr("notes_new_group_prompt", self.lang),
            title=tr("notes_new_group_title", self.lang),
        ).get_input()
        if not name or not name.strip():
            return
        clean = name.strip()
        if clean not in self._data["groups"]:
            self._data["groups"].append(clean)
            self._schedule_save()
        self._filter_group = clean
        self._suppress_cb = True
        try:
            self.filter_menu.configure(values=self._filter_values())
            self.filter_menu.set(clean)
        finally:
            self._suppress_cb = False
        self.render_notes()

    def _create_note_slot(
        self,
        note: dict,
        *,
        animate_in: bool = False,
        auto_focus_editor: bool = False,
        before_widget: tk.Widget | None = None,
    ) -> ctk.CTkFrame:
        slot_h = StickyNoteCard.COLLAPSED_H if note.get("collapsed") else StickyNoteCard.CARD_H
        slot = ctk.CTkFrame(
            self.scroll,
            fg_color="#1d1418",
            border_width=1,
            border_color="#4c232d",
            corner_radius=10,
            height=slot_h,
        )
        pack_kw: dict = {"fill": "x", "padx": 2, "pady": (0, 8)}
        if before_widget is not None:
            pack_kw["before"] = before_widget
        slot.pack(**pack_kw)
        slot.pack_propagate(False)

        drop_lbl = ctk.CTkLabel(
            slot,
            text=tr("notes_drop_delete", self.lang),
            text_color="#fca5a5",
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        drop_lbl.place(relx=0.5, rely=0.5, anchor="center")
        slot._drop_lbl = drop_lbl

        card = StickyNoteCard(
            slot,
            note=note,
            groups=self._data["groups"],
            on_change=self._schedule_save,
            on_swipe_delete=self._on_swipe_delete,
            lang=self.lang,
            animate_in=animate_in,
            auto_focus_editor=auto_focus_editor,
            wrap_px=max(140, self._panel_width - 84),
        )
        slot._note_card = card
        return slot

    def _sync_hint_wrap(self) -> None:
        """Обновляет ширину переноса подсказки с учётом текущей ширины панели и кнопки «Отменить»."""
        try:
            undo_pad = 112 if self.undo_btn.winfo_manager() else 28
            self.hint_lbl.configure(wraplength=max(140, self._panel_width - undo_pad))
        except tk.TclError:
            pass

    def _sync_scroll_inner_width(self, *, update_region: bool = False) -> None:
        """Синхронизирует ширину внутреннего окна `CTkScrollableFrame` с шириной канваса."""
        try:
            canvas = getattr(self.scroll, "_parent_canvas", None)
            win_id = getattr(self.scroll, "_create_window_id", None)
            if canvas is None or win_id is None:
                return
            cw = int(canvas.winfo_width())
            if cw > 20:
                canvas.itemconfigure(win_id, width=cw)
            if update_region:
                bbox = canvas.bbox("all")
                if bbox is not None:
                    canvas.configure(scrollregion=bbox)
        except tk.TclError:
            pass

    def set_panel_width(self, width: int, *, finalize: bool = False) -> int:
        """
        Плавное изменение ширины правой панели DJ-заметок при перетаскивании сплиттера:
        во время перетаскивания периодически обновляет перенос строк и ширину скролл-канваса,
        а при `finalize=True` финализирует перенос и `scrollregion`.
        """
        clamped = max(self.MIN_WIDTH, min(self.MAX_WIDTH, int(width)))
        self._panel_width = clamped
        self.configure(width=clamped)

        if finalize or abs(clamped - self._last_wrap_w) >= 4:
            self._last_wrap_w = clamped
            self._sync_hint_wrap()
            if self._empty_lbl is not None:
                try:
                    if self._empty_lbl.winfo_exists():
                        self._empty_lbl.configure(wraplength=max(160, clamped - 48))
                except tk.TclError:
                    pass
            wrap_px = max(140, clamped - 84)
            for slot in self.scroll.winfo_children():
                if isinstance(slot, ctk.CTkFrame):
                    for child in slot.winfo_children():
                        if isinstance(child, StickyNoteCard):
                            try:
                                child.preview_lbl.configure(wraplength=wrap_px)
                            except tk.TclError:
                                pass
        self._sync_scroll_inner_width(update_region=finalize)
        return clamped

    def add_note(
        self,
        text: str = "",
        group: str | None = None,
        color: str | None = None,
        focus_editor: bool = False,
    ) -> None:
        """Добавляет новую заметку (инкрементально в начало без пересборки всего списка, если возможно)."""
        groups = self._data["groups"]
        chosen_group = group or (
            self._filter_group if self._filter_group != "__all__" else (groups[0] if groups else "💡")
        )
        chosen_color = color or NOTE_COLOR_ORDER[len(self._data["notes"]) % len(NOTE_COLOR_ORDER)]
        nid = uuid.uuid4().hex[:10]
        note = {
            "id": nid,
            "group": chosen_group,
            "color": chosen_color,
            "text": text,
            "collapsed": False,
            "updated_at": time.time(),
        }
        self._data["notes"].insert(0, note)
        self._schedule_save()

        # Быстрый путь: если новая заметка должна быть первой в списке — вставляем только 1 слот за ~8 мс!
        children = [c for c in self.scroll.winfo_children() if isinstance(c, ctk.CTkFrame)]
        top_grp = groups[0] if groups else chosen_group
        can_prepend = bool(children) and (
            self._filter_group in ("__all__", chosen_group)
            and (self._sort_mode == "newest" or (self._sort_mode == "group" and chosen_group == top_grp))
        )
        if can_prepend:
            self._create_note_slot(
                note,
                animate_in=True,
                auto_focus_editor=focus_editor,
                before_widget=children[0],
            )
            return

        self._last_added_id = nid
        self._focus_added_id = nid if focus_editor else None
        self.render_notes()

    def _schedule_save(self) -> None:
        if self._save_timer is not None:
            try:
                self.after_cancel(self._save_timer)
            except tk.TclError:
                pass
        self._save_timer = self.after(400, self._flush_save)

    def _flush_save(self) -> None:
        self._save_timer = None
        save_notes_data(self._data)

    def save_now(self) -> None:
        """Явное сохранение по кнопке «Сохранить» с тактильной подсветкой."""
        if self._save_timer is not None:
            try:
                self.after_cancel(self._save_timer)
            except tk.TclError:
                pass
            self._save_timer = None
        save_notes_data(self._data)
        try:
            self.save_btn.configure(
                text=tr("notes_saved_btn", self.lang),
                fg_color="#12352e",
                border_color="#10b981",
                text_color="#6ee7b7",
            )
            self.after(1400, self._restore_save_btn)
        except tk.TclError:
            pass

    def _restore_save_btn(self) -> None:
        try:
            self.save_btn.configure(
                text=tr("notes_save_btn", self.lang),
                fg_color="#1e2433",
                border_color="#343d54",
                text_color="#cbd5e1",
            )
        except tk.TclError:
            pass

    def _on_swipe_delete(self, note: dict, card: StickyNoteCard) -> None:
        slot = card._slot
        start_h = StickyNoteCard.COLLAPSED_H if note.get("collapsed") else StickyNoteCard.CARD_H
        self._undo_note = dict(note)
        self._data["notes"] = [n for n in self._data["notes"] if n.get("id") != note.get("id")]
        self._schedule_save()

        if self._undo_timer is not None:
            try:
                self.after_cancel(self._undo_timer)
            except tk.TclError:
                pass
        if not self.undo_btn.winfo_manager():
            self.undo_btn.pack(side="right")
            self._sync_hint_wrap()
        self._undo_timer = self.after(5000, self._hide_undo)

        def _collapse(h: int = start_h) -> None:
            nxt = h - 24
            if nxt > 8:
                try:
                    slot.configure(height=nxt)
                    self.after(15, lambda: _collapse(nxt))
                except tk.TclError:
                    pass
            else:
                try:
                    slot.destroy()
                except tk.TclError:
                    pass
                if not self._filtered_notes():
                    self.render_notes()

        _collapse()

    def _hide_undo(self) -> None:
        self._undo_timer = None
        self._undo_note = None
        try:
            if self.undo_btn.winfo_manager():
                self.undo_btn.pack_forget()
                self._sync_hint_wrap()
        except tk.TclError:
            pass

    def _undo_delete(self) -> None:
        if not self._undo_note:
            return
        restored = self._undo_note
        self._hide_undo()
        restored["updated_at"] = time.time()
        self._data["notes"].insert(0, restored)
        self._last_added_id = restored.get("id")
        self._schedule_save()
        self.render_notes()

    def _filtered_notes(self) -> list[dict]:
        items = list(self._data["notes"])
        if self._filter_group != "__all__":
            items = [n for n in items if n.get("group") == self._filter_group]

        group_order = {g: i for i, g in enumerate(self._data["groups"])}
        color_order = {c: i for i, c in enumerate(NOTE_COLOR_ORDER)}
        if self._sort_mode == "group":
            items.sort(
                key=lambda n: (
                    group_order.get(n.get("group") or "", 999),
                    -(float(n.get("updated_at") or 0)),
                )
            )
        elif self._sort_mode == "color":
            items.sort(
                key=lambda n: (
                    color_order.get(n.get("color") or "", 99),
                    -(float(n.get("updated_at") or 0)),
                )
            )
        else:
            items.sort(key=lambda n: -(float(n.get("updated_at") or 0)))
        return items

    def _load_more(self) -> None:
        self._visible_limit += self.PAGE_SIZE
        self.render_notes()

    def render_notes(self) -> None:
        self._empty_lbl = None
        self._more_btn = None
        self._more_remaining = 0
        for child in list(self.scroll.winfo_children()):
            child.destroy()

        all_items = self._filtered_notes()
        if not all_items:
            self._empty_lbl = ctk.CTkLabel(
                self.scroll,
                text=tr("notes_empty", self.lang),
                text_color="#64748b",
                font=ctk.CTkFont(size=12),
                justify="center",
                wraplength=max(160, self._panel_width - 48),
            )
            self._empty_lbl.pack(pady=36, padx=12)
            return

        animate_id = self._last_added_id
        focus_id = self._focus_added_id
        self._last_added_id = None
        self._focus_added_id = None

        visible = all_items[: self._visible_limit]
        remaining = len(all_items) - len(visible)

        for note in visible:
            self._create_note_slot(
                note,
                animate_in=(note.get("id") == animate_id),
                auto_focus_editor=(note.get("id") == focus_id),
            )

        if remaining > 0:
            self._more_remaining = remaining
            self._more_btn = ctk.CTkButton(
                self.scroll,
                text=tr("notes_show_more", self.lang, count=remaining),
                height=28,
                corner_radius=8,
                fg_color="#1e2433",
                hover_color="#283044",
                text_color="#94a3b8",
                font=ctk.CTkFont(size=11, weight="bold"),
                command=self._load_more,
            )
            self._more_btn.pack(fill="x", padx=4, pady=(2, 6))
