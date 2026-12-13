"""
fx.py — визуальные эффекты, плавные анимации, всплывающие подсказки и 120-Гц сплиттеры SC Downloader.

Содержит:
  • enable_smooth_window_resize — включает системный флаг Win32 `WS_CLIPCHILDREN` на контейнерах,
    устраняя перерисовку фона под дочерними виджетами и рывки при растягивании окна;
  • AnimatedButton — кнопка с плавным переходом цветов при наведении и эффектом всплывания;
  • SkySparkleButton — кнопка «Обновить» версию приложения в палитре YT .WAV с голубыми искорками;
  • BlueRefreshButton — кнопка «↻ Обновить» библиотеку с пружинящей волной нажатия и синими искорками;
  • SplitterBar — коалесцирующий интерактивный разделитель без потери кадров и рывков;
  • bind_tooltip — компактные подсказки при наведении;
  • play_close_sparkles — рассыпание окна в набор разноцветных искорок при закрытии.
"""
import contextlib
import ctypes
import ctypes.wintypes as wt
import math
import random
import sys
import time
import tkinter as tk
import weakref
from typing import Callable

import customtkinter as ctk

_CLOSE_PALETTE = (
    "#fff3c4",
    "#ffd166",
    "#ff9f43",
    "#ff7a1f",
    "#ff5500",
    "#a5b4fc",
    "#c4b5fd",
    "#e0e7ff",
)

# Палитра кнопки «YT .WAV» / «Обновить версию»
SKY_BTN_FG = "#112838"
SKY_BTN_HOVER = "#17364b"
SKY_BTN_BORDER = "#38bdf8"
SKY_BTN_HOVER_BORDER = "#7dd3fc"
SKY_BTN_TEXT = "#bae6fd"
_SKY_SPARKLE_PALETTE = (
    "#38bdf8",
    "#7dd3fc",
    "#bae6fd",
    "#e0f2fe",
    "#ffffff",
)

# Палитра насыщенных синих искорок и световой волны для кнопки «↻ Обновить» (обновление библиотеки)
_BLUE_SPARKLE_PALETTE = (
    "#2563eb",
    "#3b82f6",
    "#60a5fa",
    "#38bdf8",
    "#93c5fd",
    "#dbeafe",
    "#ffffff",
)

_GWL_STYLE = -16
_GWLP_WNDPROC = -4
_WS_CLIPCHILDREN = 0x02000000
_WS_CLIPSIBLINGS = 0x04000000

_WM_DESTROY = 0x0002
_WM_SETREDRAW = 0x000B
_WM_WINDOWPOSCHANGING = 0x0046
_WM_TIMER = 0x0113
_SWP_NOSIZE = 0x0001
_RDW_INVALIDATE = 0x0001
_RDW_ALLCHILDREN = 0x0080
_RDW_UPDATENOW = 0x0100
_RESIZE_COALESCE_TIMER_ID = 9911
_RESIZE_COALESCE_MS = 20
_WINDOWPOS_FLAGS_OFFSET = 2 * ctypes.sizeof(ctypes.c_void_p) + 16

_WIN32_RESIZE_SUBCLASSES: dict[int, dict] = {}
_TOP_TO_OUTER_HWND: dict[int, int] = {}
_U32_SUBCLASS = None

_CTK_SCHEDULER_INSTALLED = False
_CTK_DIRTY_WIDGETS: weakref.WeakSet = weakref.WeakSet()
_CTK_COLOR_DIRTY_WIDGETS: weakref.WeakSet = weakref.WeakSet()
_CTK_DEFERRED_HIDDEN: weakref.WeakSet = weakref.WeakSet()
_CTK_DEFERRED_COLOR: weakref.WeakSet = weakref.WeakSet()
_CTK_BATCH_FLUSHING = False
_CTK_FLUSH_AFTER_ID: str | None = None
_CTK_FLUSH_HOST: tk.Misc | None = None
_CTK_RESIZE_ACTIVE = False


def _is_ctk_defer_active() -> bool:
    """Возвращает True, пока активен пакетный кадр, ожидание батча или ресайз/перетаскивание."""
    return _CTK_BATCH_FLUSHING or (_CTK_FLUSH_AFTER_ID is not None) or _CTK_RESIZE_ACTIVE


def set_ctk_resize_active(active: bool) -> None:
    """Управляет флагом активного ресайза окна или перетаскивания разделителя."""
    global _CTK_RESIZE_ACTIVE
    _CTK_RESIZE_ACTIVE = bool(active)
    if not _CTK_RESIZE_ACTIVE and _CTK_DIRTY_WIDGETS and _CTK_FLUSH_AFTER_ID is None:
        flush_ctk_redraw_batch()


def is_ctk_resize_active() -> bool:
    """Возвращает текущее состояние флага активного ресайза/перетаскивания."""
    return _CTK_RESIZE_ACTIVE


class _DeferredIdleCanvasProxy:
    """Прокси холста CustomTkinter, подавляющий каскадный `update_idletasks()` во время ресайза и пакетного кадра."""

    __slots__ = ("_c",)

    def __init__(self, canvas: tk.Canvas) -> None:
        self._c = canvas

    def update_idletasks(self) -> None:
        if not _is_ctk_defer_active():
            self._c.update_idletasks()

    def __getattr__(self, name: str):
        return getattr(self._c, name)


def _bind_flush_host(widget: tk.Misc | None) -> tk.Misc | None:
    """Лениво привязывает корневое Tk-окно для планирования `after()` пакетной перерисовки."""
    global _CTK_FLUSH_HOST
    if _CTK_FLUSH_HOST is not None:
        try:
            if _CTK_FLUSH_HOST.winfo_exists():
                return _CTK_FLUSH_HOST
        except Exception:
            pass
        _CTK_FLUSH_HOST = None
    if widget is None:
        return None
    try:
        top = widget.winfo_toplevel()
        if top is not None and top.winfo_exists():
            _CTK_FLUSH_HOST = top
            return top
    except Exception:
        pass
    return None


def _schedule_ctk_batch_flush(widget: tk.Misc | None = None) -> None:
    """Планирует отложенный сброс накопленных перерисовок CustomTkinter (не сбрасывая активный таймер)."""
    global _CTK_FLUSH_AFTER_ID
    if _CTK_FLUSH_AFTER_ID is not None:
        return
    top = _bind_flush_host(widget)
    if top is not None:
        try:
            _CTK_FLUSH_AFTER_ID = top.after(14, flush_ctk_redraw_batch)
            return
        except Exception:
            _CTK_FLUSH_AFTER_ID = None
    flush_ctk_redraw_batch()


def _on_deferred_widget_map(event) -> None:
    """Дорисовывает виджет CustomTkinter, пропустивший перерисовку в скрытом состоянии, при его показе."""
    w = getattr(event, "widget", None)
    if w is None or w not in _CTK_DEFERRED_HIDDEN:
        return
    _CTK_DEFERRED_HIDDEN.discard(w)
    need_color = w in _CTK_DEFERRED_COLOR
    _CTK_DEFERRED_COLOR.discard(w)
    try:
        if not w.winfo_exists() or not w.winfo_ismapped():
            return
        ww = int(w.winfo_width())
        wh = int(w.winfo_height())
        if ww > 1 and wh > 1 and hasattr(w, "_reverse_widget_scaling"):
            w._current_width = w._reverse_widget_scaling(ww)
            w._current_height = w._reverse_widget_scaling(wh)
        w._draw(no_color_updates=not need_color)
    except Exception:
        pass


def _mark_deferred_hidden(widget: tk.Misc, *, need_color: bool = False) -> None:
    """Запоминает скрытый виджет для перерисовки при первом `<Map>` без потери актуального размера."""
    _CTK_DEFERRED_HIDDEN.add(widget)
    if need_color:
        _CTK_DEFERRED_COLOR.add(widget)
    if not getattr(widget, "_fx_map_bound", False):
        try:
            widget._fx_map_bound = True
            tk.Misc.bind(widget, "<Map>", _on_deferred_widget_map, add="+")
        except Exception:
            pass


def flush_ctk_redraw_batch() -> None:
    """Немедленно отрисовывает все накопившиеся за кадр ресайза виджеты CustomTkinter за один проход."""
    global _CTK_BATCH_FLUSHING, _CTK_FLUSH_AFTER_ID
    if _CTK_FLUSH_AFTER_ID is not None and _CTK_FLUSH_HOST is not None:
        try:
            _CTK_FLUSH_HOST.after_cancel(_CTK_FLUSH_AFTER_ID)
        except Exception:
            pass
    _CTK_FLUSH_AFTER_ID = None
    if not _CTK_DIRTY_WIDGETS or _CTK_BATCH_FLUSHING:
        return
    _CTK_BATCH_FLUSHING = True
    try:
        batch = list(_CTK_DIRTY_WIDGETS)
        color_batch = set(_CTK_COLOR_DIRTY_WIDGETS)
        _CTK_DIRTY_WIDGETS.clear()
        _CTK_COLOR_DIRTY_WIDGETS.clear()
        for w in batch:
            need_color = w in color_batch
            try:
                if not w.winfo_exists():
                    continue
                if not w.winfo_ismapped():
                    _mark_deferred_hidden(w, need_color=need_color)
                    continue
                w._draw(no_color_updates=not need_color)
            except Exception:
                pass
    finally:
        _CTK_BATCH_FLUSHING = False


def install_ctk_smooth_resize_scheduler(host: tk.Misc | None = None) -> None:
    """
    Устанавливает пакетное коалесцирование перерисовок CustomTkinter при масштабировании окна и разделов.
    Поддерживает ранний вызов до `super().__init__()` с ленивой привязкой `_CTK_FLUSH_HOST`,
    подавляет каскадные `update_idletasks()` в `CTkScrollbar._draw` и `CTkOptionMenu._draw`
    и включает быстрый пропуск перерисовки для прозрачных `CTkFrame`/`CTkLabel` без рамки.
    """
    global _CTK_SCHEDULER_INSTALLED
    if host is not None:
        _bind_flush_host(host)
    if _CTK_SCHEDULER_INSTALLED:
        return
    _CTK_SCHEDULER_INSTALLED = True

    try:
        from customtkinter.windows.widgets.core_widget_classes.ctk_base_class import CTkBaseClass
    except Exception:
        return

    orig_sb_draw = ctk.CTkScrollbar._draw
    orig_om_draw = ctk.CTkOptionMenu._draw
    orig_frame_draw = ctk.CTkFrame._draw
    orig_label_draw = ctk.CTkLabel._draw

    def _wrapped_sb_draw(self, no_color_updates=False):
        if (
            not _CTK_BATCH_FLUSHING
            and (_CTK_RESIZE_ACTIVE or _CTK_FLUSH_AFTER_ID is not None)
        ):
            try:
                if self.winfo_exists():
                    if self.winfo_ismapped():
                        _CTK_DIRTY_WIDGETS.add(self)
                        if not no_color_updates:
                            _CTK_COLOR_DIRTY_WIDGETS.add(self)
                        _schedule_ctk_batch_flush(self)
                        return
                    _mark_deferred_hidden(self, need_color=not no_color_updates)
                    return
            except Exception:
                pass
        raw_c = self._canvas
        if _is_ctk_defer_active():
            self._canvas = _DeferredIdleCanvasProxy(raw_c)
        try:
            return orig_sb_draw(self, no_color_updates)
        finally:
            self._canvas = raw_c

    def _wrapped_om_draw(self, no_color_updates=False):
        raw_c = self._canvas
        if _is_ctk_defer_active():
            self._canvas = _DeferredIdleCanvasProxy(raw_c)
        try:
            return orig_om_draw(self, no_color_updates)
        finally:
            self._canvas = raw_c

    def _fast_frame_draw(self, no_color_updates=False):
        if (
            no_color_updates
            and getattr(self, "_fg_color", None) == "transparent"
            and not getattr(self, "_border_width", 0)
            and getattr(self, "_background_corner_colors", None) is None
        ):
            return
        return orig_frame_draw(self, no_color_updates)

    def _fast_label_draw(self, no_color_updates=False):
        if (
            no_color_updates
            and getattr(self, "_fg_color", None) == "transparent"
            and not getattr(self, "_border_width", 0)
            and getattr(self, "_background_corner_colors", None) is None
        ):
            return
        return orig_label_draw(self, no_color_updates)

    def _coalesced_update_dimensions_event(self, event):
        _bind_flush_host(getattr(event, "widget", None) or self)
        new_w = self._reverse_widget_scaling(event.width)
        new_h = self._reverse_widget_scaling(event.height)
        if round(self._current_width) != round(new_w) or round(self._current_height) != round(new_h):
            try:
                mapped = bool(self.winfo_ismapped())
            except Exception:
                mapped = True
            if not mapped:
                # Не перезаписываем _current_width/_current_height у скрытого виджета, чтобы не потерять перерисовку при показе
                _mark_deferred_hidden(self, need_color=False)
                return
            self._current_width = new_w
            self._current_height = new_h
            _CTK_DIRTY_WIDGETS.add(self)
            _schedule_ctk_batch_flush(self)

    ctk.CTkScrollbar._draw = _wrapped_sb_draw
    ctk.CTkOptionMenu._draw = _wrapped_om_draw
    ctk.CTkFrame._draw = _fast_frame_draw
    ctk.CTkLabel._draw = _fast_label_draw
    CTkBaseClass._update_dimensions_event = _coalesced_update_dimensions_event


_install_ctk_smooth_resize_scheduler = install_ctk_smooth_resize_scheduler


def _apply_win32_clip_to_hwnd(widget: tk.Misc, *, clip_siblings: bool) -> None:
    """Устанавливает `WS_CLIPCHILDREN` (и опционально `WS_CLIPSIBLINGS`) на Win32 HWND виджета."""
    try:
        hwnd = int(widget.winfo_id())
        if not hwnd:
            return
        u32 = ctypes.windll.user32
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            get_style = u32.GetWindowLongPtrW
            set_style = u32.SetWindowLongPtrW
            get_style.argtypes = [wt.HWND, ctypes.c_int]
            get_style.restype = ctypes.c_ssize_t
            set_style.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
            set_style.restype = ctypes.c_ssize_t
        else:
            get_style = u32.GetWindowLongW
            set_style = u32.SetWindowLongW
            get_style.argtypes = [wt.HWND, ctypes.c_int]
            get_style.restype = ctypes.c_long
            set_style.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
            set_style.restype = ctypes.c_long

        flags = _WS_CLIPCHILDREN | (_WS_CLIPSIBLINGS if clip_siblings else 0)
        cur = get_style(hwnd, _GWL_STYLE)
        if cur and (cur & flags) != flags:
            set_style(hwnd, _GWL_STYLE, cur | flags)
    except Exception:
        pass


def enable_smooth_window_resize(
    widget: tk.Misc,
    *,
    clip_siblings: bool = False,
    include_inner: bool = False,
) -> None:
    """
    Включает стиль окна Windows `WS_CLIPCHILDREN` (и опционально `WS_CLIPSIBLINGS` /
    внутренние холсты при явном указании, строго без `WS_EX_COMPOSITED`) и активирует
    коалесцирующий планировщик отрисовки CustomTkinter.
    """
    install_ctk_smooth_resize_scheduler(widget)
    if sys.platform != "win32":
        return
    try:
        widget.update_idletasks()
        use_siblings = bool(clip_siblings)
        _apply_win32_clip_to_hwnd(widget, clip_siblings=use_siblings)

        if include_inner:
            inner_canvas = getattr(widget, "_canvas", None)
            if isinstance(inner_canvas, tk.Misc):
                _apply_win32_clip_to_hwnd(inner_canvas, clip_siblings=use_siblings)
            for attr in ("_parent_frame", "_parent_canvas"):
                sub = getattr(widget, attr, None)
                if isinstance(sub, tk.Misc):
                    _apply_win32_clip_to_hwnd(sub, clip_siblings=use_siblings)
    except Exception:
        pass


def _get_u32_subclass():
    """Инициализирует и кэширует WinDLL user32 с явными сигнатурами для сабкласса WNDPROC."""
    global _U32_SUBCLASS
    if _U32_SUBCLASS is not None:
        return _U32_SUBCLASS
    u32 = ctypes.WinDLL("user32", use_last_error=False)
    u32.GetParent.argtypes = [wt.HWND]
    u32.GetParent.restype = wt.HWND
    u32.IsWindowVisible.argtypes = [wt.HWND]
    u32.IsWindowVisible.restype = wt.BOOL
    u32.IsIconic.argtypes = [wt.HWND]
    u32.IsIconic.restype = wt.BOOL
    u32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u32.SendMessageW.restype = ctypes.c_ssize_t
    u32.SetTimer.argtypes = [wt.HWND, wt.WPARAM, wt.UINT, ctypes.c_void_p]
    u32.SetTimer.restype = wt.WPARAM
    u32.KillTimer.argtypes = [wt.HWND, wt.WPARAM]
    u32.KillTimer.restype = wt.BOOL
    u32.RedrawWindow.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
    u32.RedrawWindow.restype = wt.BOOL
    u32.CallWindowProcW.argtypes = [ctypes.c_void_p, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u32.CallWindowProcW.restype = ctypes.c_ssize_t
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        u32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
        u32.SetWindowLongPtrW.restype = ctypes.c_void_p
    else:
        u32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
        u32.SetWindowLongW.restype = ctypes.c_void_p
    _U32_SUBCLASS = u32
    return u32


def install_win32_resize_coalescer(top_widget: tk.Misc) -> bool:
    """
    Устанавливает Win32-коалесцирующий сабкласс WNDPROC на внешнее окно-рамку (`GetParent(top_hwnd)`):
    на `WM_WINDOWPOSCHANGING` приостанавливает перерисовку (`WM_SETREDRAW(0)`) и ставит
    таймер `SetTimer(..., 9911, 20, None)`, а по `WM_TIMER` возвращает `WM_SETREDRAW(1)`
    и обновляет кадр одним проходом `RedrawWindow`. Внутри WNDPROC используются только Win32 API.
    """
    if sys.platform != "win32":
        return False
    try:
        top_widget.update_idletasks()
        top_hwnd = int(top_widget.winfo_id())
        if not top_hwnd:
            return False
        u32 = _get_u32_subclass()
        outer_hwnd = int(u32.GetParent(top_hwnd) or 0)
        if not outer_hwnd:
            return False
        if outer_hwnd in _WIN32_RESIZE_SUBCLASSES:
            return True

        set_wndproc = u32.SetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else u32.SetWindowLongW
        wndproc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

        state: dict = {
            "outer_hwnd": outer_hwnd,
            "top_hwnd": top_hwnd,
            "orig_wndproc": None,
            "callback": None,
            "frozen": False,
        }

        def _wndproc(hwnd, msg, wp, lp):
            orig = state["orig_wndproc"]
            if msg == _WM_WINDOWPOSCHANGING and lp:
                flags = ctypes.c_uint.from_address(int(lp) + _WINDOWPOS_FLAGS_OFFSET).value
                if not (flags & _SWP_NOSIZE) and u32.IsWindowVisible(hwnd) and not u32.IsIconic(hwnd):
                    if not state["frozen"]:
                        state["frozen"] = True
                        u32.SendMessageW(top_hwnd, _WM_SETREDRAW, 0, 0)
                        u32.SetTimer(hwnd, _RESIZE_COALESCE_TIMER_ID, _RESIZE_COALESCE_MS, None)
            elif msg == _WM_TIMER and wp == _RESIZE_COALESCE_TIMER_ID:
                u32.KillTimer(hwnd, _RESIZE_COALESCE_TIMER_ID)
                if state["frozen"]:
                    state["frozen"] = False
                    u32.SendMessageW(top_hwnd, _WM_SETREDRAW, 1, 0)
                    u32.RedrawWindow(
                        top_hwnd,
                        None,
                        None,
                        _RDW_INVALIDATE | _RDW_ALLCHILDREN | _RDW_UPDATENOW,
                    )
                return 0
            elif msg == _WM_DESTROY:
                u32.KillTimer(hwnd, _RESIZE_COALESCE_TIMER_ID)
                if state["frozen"]:
                    state["frozen"] = False
                    u32.SendMessageW(top_hwnd, _WM_SETREDRAW, 1, 0)
                if orig:
                    set_wndproc(hwnd, _GWLP_WNDPROC, orig)
                _WIN32_RESIZE_SUBCLASSES.pop(outer_hwnd, None)
                _TOP_TO_OUTER_HWND.pop(top_hwnd, None)
                return u32.CallWindowProcW(orig, hwnd, msg, wp, lp)
            return u32.CallWindowProcW(orig, hwnd, msg, wp, lp)

        cb = wndproc_type(_wndproc)
        cb_ptr = ctypes.cast(cb, ctypes.c_void_p)
        orig_ptr = set_wndproc(outer_hwnd, _GWLP_WNDPROC, cb_ptr)
        if not orig_ptr:
            return False

        state["orig_wndproc"] = orig_ptr
        state["callback"] = cb
        _WIN32_RESIZE_SUBCLASSES[outer_hwnd] = state
        _TOP_TO_OUTER_HWND[top_hwnd] = outer_hwnd
        return True
    except Exception:
        return False


def uninstall_win32_resize_coalescer(top_widget: tk.Misc) -> None:
    """Корректно снимает Win32-коалесцирующий сабкласс WNDPROC и восстанавливает перерисовку окна."""
    if sys.platform != "win32":
        return
    try:
        u32 = _get_u32_subclass()
        top_hwnd = int(top_widget.winfo_id())
        outer_hwnd = _TOP_TO_OUTER_HWND.pop(top_hwnd, 0)
        if not outer_hwnd and top_hwnd:
            outer_hwnd = int(u32.GetParent(top_hwnd) or 0)
        if not outer_hwnd:
            return
        state = _WIN32_RESIZE_SUBCLASSES.pop(outer_hwnd, None)
        if state is None:
            return
        u32.KillTimer(outer_hwnd, _RESIZE_COALESCE_TIMER_ID)
        if state["frozen"]:
            state["frozen"] = False
            u32.SendMessageW(state["top_hwnd"], _WM_SETREDRAW, 1, 0)
            u32.RedrawWindow(
                state["top_hwnd"],
                None,
                None,
                _RDW_INVALIDATE | _RDW_ALLCHILDREN | _RDW_UPDATENOW,
            )
        orig = state.get("orig_wndproc")
        if orig:
            set_wndproc = u32.SetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else u32.SetWindowLongW
            set_wndproc(outer_hwnd, _GWLP_WNDPROC, orig)
    except Exception:
        pass


@contextlib.contextmanager
def freeze_window_redraw(widget: tk.Misc):
    """
    Атомарно приостанавливает промежуточные WM_PAINT при пакетной смене текста/вкладок/панелей
    на Windows (`WM_SETREDRAW = 0` → обновление виджетов → `flush_ctk_redraw_batch()` → `WM_SETREDRAW = 1`
    + `RedrawWindow`), чтобы интерфейс перерисовывался за 1 кадр без волн и мигания.
    Для скрытых (`withdraw()`) окон заморозка не применяется, чтобы не показывать окно преждевременно.
    """
    hwnd = 0
    u32 = None
    if sys.platform == "win32":
        try:
            top = widget.winfo_toplevel()
            if top.winfo_exists() and top.winfo_viewable():
                hwnd = int(top.winfo_id())
                if hwnd:
                    u32 = ctypes.windll.user32
                    u32.SendMessageW(hwnd, 0x000B, 0, 0)  # WM_SETREDRAW = FALSE
        except Exception:
            hwnd = 0
            u32 = None
    try:
        yield
    finally:
        flush_ctk_redraw_batch()
        if hwnd and u32 is not None:
            try:
                u32.SendMessageW(hwnd, 0x000B, 1, 0)  # WM_SETREDRAW = TRUE
                # RDW_INVALIDATE (0x0001) | RDW_ALLCHILDREN (0x0080) | RDW_UPDATENOW (0x0100)
                u32.RedrawWindow(hwnd, None, None, 0x0001 | 0x0080 | 0x0100)
            except Exception:
                pass


def ease_out_cubic(t: float) -> float:
    """Кубическое замедление в диапазоне [0.0..1.0]."""
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) ** 3


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    c = (color or "#000000").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        return (22, 25, 34)
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def lerp_color(c1: str, c2: str, t: float) -> str:
    """Плавная линейная интерполяция между двумя HEX-цветами."""
    k = max(0.0, min(1.0, float(t)))
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    r = int(round(r1 + (r2 - r1) * k))
    g = int(round(g1 + (g2 - g1) * k))
    b = int(round(b1 + (b2 - b1) * k))
    return f"#{r:02x}{g:02x}{b:02x}"


def _star_coords(cx: float, cy: float, r: float) -> list[float]:
    ri = r * 0.36
    return [
        cx, cy - r,
        cx + ri, cy - ri,
        cx + r, cy,
        cx + ri, cy + ri,
        cx, cy + r,
        cx - ri, cy + ri,
        cx - r, cy,
        cx - ri, cy - ri,
    ]


class AnimatedButton(ctk.CTkButton):
    """
    Кнопка с плавным переходом фона и рамки (60 FPS только во время перехода, 0% CPU в покое)
    и методом `float_in()` для мягкого эффекта всплывания.
    """

    def __init__(
        self,
        master,
        *,
        fg_color: str = "#222736",
        hover_color: str = "#2c3347",
        border_color: str = "#30384d",
        hover_border_color: str | None = None,
        **kwargs,
    ):
        self._base_fg = fg_color
        self._hover_fg = hover_color
        self._base_border = border_color
        self._hover_border = hover_border_color or lerp_color(border_color, "#94a3b8", 0.35)
        self._anim_t = 0.0
        self._anim_target = 0.0
        self._anim_after: str | None = None
        self._float_after: str | None = None

        kwargs.pop("hover", None)
        super().__init__(
            master,
            fg_color=fg_color,
            hover_color=hover_color,
            border_color=border_color,
            hover=False,
            **kwargs,
        )
        self.bind("<Enter>", self._handle_anim_enter, add="+")
        self.bind("<Leave>", self._handle_anim_leave, add="+")

    def _paint_fast(self, fg_hex: str, border_hex: str) -> None:
        self._fg_color = fg_hex
        self._border_color = border_hex
        try:
            self._canvas.itemconfig("inner_parts", fill=fg_hex, outline=fg_hex)
            if self._border_width and self._border_width > 0:
                self._canvas.itemconfig("border_parts", fill=border_hex, outline=border_hex)
            if self._text_label is not None:
                self._text_label.configure(bg=fg_hex)
            if self._image_label is not None:
                self._image_label.configure(bg=fg_hex)
        except tk.TclError:
            pass

    def set_palette(
        self,
        fg_color: str,
        hover_color: str,
        border_color: str,
        hover_border_color: str | None = None,
        text_color: str | None = None,
    ) -> None:
        self._base_fg = fg_color
        self._hover_fg = hover_color
        self._base_border = border_color
        self._hover_border = hover_border_color or lerp_color(border_color, "#94a3b8", 0.35)
        cur_fg = lerp_color(self._base_fg, self._hover_fg, self._anim_t)
        cur_brd = lerp_color(self._base_border, self._hover_border, self._anim_t)
        self._paint_fast(cur_fg, cur_brd)
        if text_color is not None:
            try:
                self.configure(text_color=text_color)
            except tk.TclError:
                pass

    def _handle_anim_enter(self, _e=None) -> None:
        if str(self.cget("state")) == "disabled":
            return
        self._start_hover_anim(1.0)

    def _handle_anim_leave(self, _e=None) -> None:
        self._start_hover_anim(0.0)

    def _start_hover_anim(self, target: float) -> None:
        self._anim_target = target
        if self._anim_after is None:
            self._step_hover_anim()

    def _step_hover_anim(self) -> None:
        self._anim_after = None
        step = 0.22
        if abs(self._anim_target - self._anim_t) <= step:
            self._anim_t = self._anim_target
        elif self._anim_target > self._anim_t:
            self._anim_t += step
        else:
            self._anim_t -= step

        eased = ease_out_cubic(self._anim_t)
        self._paint_fast(
            lerp_color(self._base_fg, self._hover_fg, eased),
            lerp_color(self._base_border, self._hover_border, eased),
        )
        if abs(self._anim_target - self._anim_t) > 1e-3:
            try:
                self._anim_after = self.after(16, self._step_hover_anim)
            except tk.TclError:
                self._anim_after = None

    def float_in(self, delay_ms: int = 0, card_bg: str = "#161922") -> None:
        if self._float_after is not None:
            try:
                self.after_cancel(self._float_after)
            except tk.TclError:
                pass
            self._float_after = None

        def _begin() -> None:
            self._float_after = None
            steps = 8
            state = {"i": 0}

            def _tick() -> None:
                state["i"] += 1
                k = ease_out_cubic(state["i"] / steps)
                self._paint_fast(
                    lerp_color(card_bg, self._base_fg, k),
                    lerp_color(card_bg, self._base_border, k),
                )
                if state["i"] < steps:
                    try:
                        self._float_after = self.after(18, _tick)
                    except tk.TclError:
                        self._float_after = None
                else:
                    self._float_after = None

            _tick()

        if delay_ms > 0:
            try:
                self._float_after = self.after(delay_ms, _begin)
            except tk.TclError:
                pass
        else:
            _begin()


class SkySparkleButton(AnimatedButton):
    """
    Кнопка с анимацией небесно-голубых искорок в цветовой гамме кнопки «YT .WAV»
    (поддерживает настраиваемую палитру искр для сапфирово-синих вариаций).
    """

    def __init__(self, master, *, sparkle_palette: tuple[str, ...] = _SKY_SPARKLE_PALETTE, **kwargs):
        kwargs.setdefault("fg_color", SKY_BTN_FG)
        kwargs.setdefault("hover_color", SKY_BTN_HOVER)
        kwargs.setdefault("border_color", SKY_BTN_BORDER)
        kwargs.setdefault("hover_border_color", SKY_BTN_HOVER_BORDER)
        kwargs.setdefault("text_color", SKY_BTN_TEXT)
        kwargs.setdefault("border_width", 1)
        super().__init__(master, **kwargs)

        self._sparkle_palette = sparkle_palette
        self._sparkles: list[dict] = []
        self._sparkle_after: str | None = None
        self._ambient_after: str | None = None
        self._ambient_enabled = False

        self.bind("<Enter>", lambda _e: self.burst_sparkles(9), add="+")
        self.bind("<Button-1>", self._on_click_sparkle, add="+")

    def set_ambient_sparkles(self, enabled: bool) -> None:
        self._ambient_enabled = bool(enabled)
        if self._ambient_enabled and self._ambient_after is None:
            self._schedule_ambient()
        elif not self._ambient_enabled and self._ambient_after is not None:
            try:
                self.after_cancel(self._ambient_after)
            except tk.TclError:
                pass
            self._ambient_after = None

    def _schedule_ambient(self) -> None:
        self._ambient_after = None
        if not self._ambient_enabled:
            return
        try:
            if self.winfo_ismapped():
                self.burst_sparkles(5)
            self._ambient_after = self.after(2600, self._schedule_ambient)
        except tk.TclError:
            self._ambient_after = None

    def _on_click_sparkle(self, e=None) -> None:
        if str(self.cget("state")) == "disabled":
            return
        self.burst_sparkles(12)
        self._spawn_outer_burst()

    def burst_sparkles(self, count: int = 8) -> None:
        try:
            cw = max(48, int(self._canvas.winfo_width()))
            ch = max(22, int(self._canvas.winfo_height()))
        except tk.TclError:
            return

        for _ in range(count):
            px = random.uniform(8, cw - 8)
            py = random.uniform(5, ch - 5)
            col = random.choice(self._sparkle_palette)
            r = random.uniform(2.0, 3.9)
            pts = _star_coords(px, py, r)
            try:
                item_id = self._canvas.create_polygon(
                    pts, fill=col, outline="", state="disabled", tags=("sky_sparkle",)
                )
            except tk.TclError:
                return
            self._sparkles.append(
                {
                    "id": item_id,
                    "x": px,
                    "y": py,
                    "vx": random.uniform(-0.85, 0.85),
                    "vy": random.uniform(-1.15, -0.20),
                    "r0": r,
                    "color": col,
                    "age": 0,
                    "life": random.randint(16, 28),
                }
            )

        if self._sparkle_after is None and self._sparkles:
            self._step_sparkles()

    def _step_sparkles(self) -> None:
        self._sparkle_after = None
        alive: list[dict] = []
        bg = lerp_color(self._base_fg, self._hover_fg, self._anim_t)
        for sp in self._sparkles:
            sp["age"] += 1
            if sp["age"] > sp["life"]:
                try:
                    self._canvas.delete(sp["id"])
                except tk.TclError:
                    pass
                continue
            sp["x"] += sp["vx"]
            sp["y"] += sp["vy"]
            ratio = sp["age"] / sp["life"]
            pulse = math.sin(ratio * math.pi)
            r = max(0.7, sp["r0"] * (0.45 + 0.75 * pulse))
            col = lerp_color(sp["color"], bg, max(0.0, (ratio - 0.5) / 0.5))
            try:
                self._canvas.coords(sp["id"], *_star_coords(sp["x"], sp["y"], r))
                self._canvas.itemconfig(sp["id"], fill=col)
                alive.append(sp)
            except tk.TclError:
                pass

        self._sparkles = alive
        if self._sparkles:
            try:
                self._sparkle_after = self.after(20, self._step_sparkles)
            except tk.TclError:
                self._sparkle_after = None

    def _spawn_outer_burst(self, count: int = 20) -> None:
        try:
            bx = int(self.winfo_rootx())
            by = int(self.winfo_rooty())
            bw = max(40, int(self.winfo_width()))
            bh = max(22, int(self.winfo_height()))
        except tk.TclError:
            return

        pad = 40
        ow, oh = bw + pad * 2, bh + pad * 2
        try:
            ov = tk.Toplevel(self)
            ov.overrideredirect(True)
            ov.geometry(f"{ow}x{oh}+{bx - pad}+{by - pad}")
            ov.attributes("-topmost", True)
            ov.configure(bg="#010101")
            ov.attributes("-transparentcolor", "#010101")
            cv = tk.Canvas(ov, bg="#010101", highlightthickness=0, bd=0)
            cv.pack(fill="both", expand=True)
        except tk.TclError:
            return

        cx, cy = ow * 0.5, oh * 0.5
        parts: list[dict] = []
        for _ in range(count):
            ang = random.uniform(0, math.tau)
            px = cx + math.cos(ang) * random.uniform(bw * 0.16, bw * 0.48)
            py = cy + math.sin(ang) * random.uniform(bh * 0.16, bh * 0.48)
            spd = random.uniform(1.8, 4.8)
            r0 = random.uniform(2.3, 4.4)
            col = random.choice(self._sparkle_palette)
            iid = cv.create_polygon(_star_coords(px, py, r0), fill=col, outline="")
            parts.append(
                {
                    "id": iid,
                    "x": px,
                    "y": py,
                    "vx": math.cos(ang) * spd,
                    "vy": math.sin(ang) * spd - 0.4,
                    "r0": r0,
                    "col": col,
                    "age": 0,
                    "life": random.randint(15, 23),
                }
            )

        def _close() -> None:
            try:
                ov.destroy()
            except tk.TclError:
                pass

        def _tick() -> None:
            alive_n = 0
            for p in parts:
                p["age"] += 1
                if p["age"] > p["life"]:
                    try:
                        cv.itemconfig(p["id"], state="hidden")
                    except tk.TclError:
                        _close()
                        return
                    continue
                alive_n += 1
                p["x"] += p["vx"]
                p["y"] += p["vy"]
                p["vx"] *= 0.93
                p["vy"] *= 0.93
                k = p["age"] / p["life"]
                r = max(0.6, p["r0"] * (1.0 - 0.8 * k))
                col = lerp_color(p["col"], "#010101", max(0.0, (k - 0.4) / 0.6))
                try:
                    cv.coords(p["id"], *_star_coords(p["x"], p["y"], r))
                    cv.itemconfig(p["id"], fill=col)
                except tk.TclError:
                    _close()
                    return
            if alive_n == 0:
                _close()
            else:
                try:
                    ov.after(16, _tick)
                except tk.TclError:
                    _close()

        try:
            ov.after(16, _tick)
            ov.after(520, _close)
        except tk.TclError:
            _close()


class BlueRefreshButton(SkySparkleButton):
    """
    Кнопка «↻ Обновить» для панели «ПАПКА И БИБЛИОТЕКА» (скриншот 4):
    сохраняет графитовую палитру панели в покое, а при нажатии запускает
    сапфирово-синюю световую волну (ripple), импульс рамки, вращение стрелки и разлёт синих искорок.
    """

    def __init__(self, master, **kwargs):
        kwargs.setdefault("fg_color", "#222736")
        kwargs.setdefault("hover_color", "#26334d")
        kwargs.setdefault("border_color", "#30384d")
        kwargs.setdefault("hover_border_color", "#3b82f6")
        kwargs.setdefault("text_color", "#f1f5f9")
        super().__init__(master, sparkle_palette=_BLUE_SPARKLE_PALETTE, **kwargs)
        self._pulse_after: str | None = None
        self._resting_label = str(kwargs.get("text") or "↻ Обновить")

    def set_resting_text(self, label: str) -> None:
        self._resting_label = label
        if self._pulse_after is None:
            self.configure(text=label)

    def _on_click_sparkle(self, e=None) -> None:
        if str(self.cget("state")) == "disabled":
            return
        self.trigger_press_fx(e)

    def trigger_press_fx(self, e=None) -> None:
        """Запускает полный комплекс эффектов нажатия: ripple-кольцо, вспышку рамки, прокрутку ↻ и синие искры."""
        self.burst_sparkles(15)
        self._spawn_outer_burst(count=26)
        self._spawn_canvas_ripple(e)
        self._play_button_pulse()

    def _spawn_canvas_ripple(self, e=None) -> None:
        try:
            cw = max(48, int(self._canvas.winfo_width()))
            ch = max(24, int(self._canvas.winfo_height()))
            rx = float(e.x) if (e is not None and hasattr(e, "x")) else cw * 0.35
            ry = float(e.y) if (e is not None and hasattr(e, "y")) else ch * 0.5
            ring = self._canvas.create_oval(
                rx - 2, ry - 2, rx + 2, ry + 2,
                outline="#60a5fa", width=2, state="disabled",
            )
        except tk.TclError:
            return

        steps = 12
        st = {"i": 0}
        max_r = max(cw, ch) * 0.9

        def _step_ring() -> None:
            st["i"] += 1
            k = ease_out_cubic(st["i"] / steps)
            r = 3.0 + max_r * k
            bg = lerp_color(self._base_fg, self._hover_fg, self._anim_t)
            col = lerp_color("#60a5fa", bg, k)
            try:
                self._canvas.coords(ring, rx - r, ry - r, rx + r, ry + r)
                self._canvas.itemconfig(ring, outline=col)
                if st["i"] < steps:
                    self.after(18, _step_ring)
                else:
                    self._canvas.delete(ring)
            except tk.TclError:
                pass

        self.after(16, _step_ring)

    def _play_button_pulse(self) -> None:
        if self._pulse_after is not None:
            try:
                self.after_cancel(self._pulse_after)
            except tk.TclError:
                pass
            self._pulse_after = None

        base_tail = re.sub(r"^[↻⟳✓✦]\s*", "", self._resting_label).strip()
        spin_frames = ("⟳", "↻", "⟳", "✓", "✓", "↻")
        total = 10
        st = {"i": 0}

        def _tick() -> None:
            st["i"] += 1
            i = st["i"]
            t = i / total
            flash = 1.0 - ease_out_cubic(t)
            fg = lerp_color(self._hover_fg, "#1a3b6e", flash)
            brd = lerp_color(self._hover_border, "#93c5fd", flash)
            self._paint_fast(fg, brd)

            glyph = spin_frames[min(len(spin_frames) - 1, (i * len(spin_frames)) // (total + 1))]
            try:
                self.configure(text=f"{glyph} {base_tail}" if base_tail else glyph)
            except tk.TclError:
                self._pulse_after = None
                return

            if i < total:
                try:
                    self._pulse_after = self.after(24, _tick)
                except tk.TclError:
                    self._pulse_after = None
            else:
                self._pulse_after = None
                try:
                    self.configure(text=self._resting_label)
                except tk.TclError:
                    pass
                cur_fg = lerp_color(self._base_fg, self._hover_fg, self._anim_t)
                cur_brd = lerp_color(self._base_border, self._hover_border, self._anim_t)
                self._paint_fast(cur_fg, cur_brd)

        _tick()


import re  # noqa: E402


class _TooltipManager:
    """Единый лёгкий менеджер всплывающих подсказок для всего приложения."""

    def __init__(self) -> None:
        self._tip_win: tk.Toplevel | None = None
        self._after_id: str | None = None
        self._owner: tk.Misc | None = None

    def schedule(self, widget: tk.Misc, text_fn: Callable[[], str], delay_ms: int) -> None:
        self.hide()
        self._owner = widget
        try:
            self._after_id = widget.after(delay_ms, lambda: self._show(widget, text_fn))
        except tk.TclError:
            self._after_id = None

    def _show(self, widget: tk.Misc, text_fn: Callable[[], str]) -> None:
        self._after_id = None
        if self._owner is not widget:
            return
        try:
            if not widget.winfo_exists() or not widget.winfo_ismapped():
                return
            text = (text_fn() or "").strip()
            if not text:
                return
            px = widget.winfo_pointerx() + 12
            py = widget.winfo_pointery() + 20
            sw = widget.winfo_screenwidth()
            sh = widget.winfo_screenheight()
        except tk.TclError:
            return

        try:
            tw = tk.Toplevel(widget)
            tw.wm_overrideredirect(True)
            tw.attributes("-topmost", True)
            tw.configure(bg="#38bdf8")

            outer = tk.Frame(tw, bg="#161d2b", padx=9, pady=5, highlightthickness=1, highlightbackground="#334155")
            outer.pack(fill="both", expand=True)
            lbl = tk.Label(
                outer,
                text=text,
                bg="#161d2b",
                fg="#e2e8f0",
                font=("Segoe UI", 9),
                justify="left",
                wraplength=300,
            )
            lbl.pack()
            tw.update_idletasks()
            ww = tw.winfo_reqwidth()
            wh = tw.winfo_reqheight()
            x = max(8, min(px, sw - ww - 12))
            y = max(8, min(py, sh - wh - 12))
            if y == sh - wh - 12:
                y = max(8, widget.winfo_rooty() - wh - 6)
            tw.wm_geometry(f"+{x}+{y}")
            self._tip_win = tw
        except tk.TclError:
            self.hide()

    def hide(self, _e=None) -> None:
        if self._after_id is not None and self._owner is not None:
            try:
                self._owner.after_cancel(self._after_id)
            except tk.TclError:
                pass
        self._after_id = None
        self._owner = None
        if self._tip_win is not None:
            try:
                self._tip_win.destroy()
            except tk.TclError:
                pass
            self._tip_win = None


_TOOLTIP_MGR = _TooltipManager()


def bind_tooltip(
    widget: tk.Misc,
    text_or_fn: str | Callable[[], str],
    delay_ms: int = 380,
) -> None:
    """Привязывает краткую всплывающую подсказку при наведении курсора на кнопку или контрол."""
    getter: Callable[[], str] = text_or_fn if callable(text_or_fn) else (lambda: str(text_or_fn))
    widget.bind("<Enter>", lambda _e: _TOOLTIP_MGR.schedule(widget, getter, delay_ms), add="+")
    widget.bind("<Leave>", _TOOLTIP_MGR.hide, add="+")
    widget.bind("<ButtonPress>", _TOOLTIP_MGR.hide, add="+")
    widget.bind("<Destroy>", _TOOLTIP_MGR.hide, add="+")


class SplitterBar(tk.Canvas):
    """
    Сверхплавный интерактивный разделитель секций с leading/coalescing троттлингом (<= 16 мс),
    пересчётом DPI-масштаба и точным выравниванием направляющей линии строго по центру разделителя.
    """

    _DRAG_INTERVAL_S = 0.016  # 16 мс (~60 Гц) для мгновенной синхронизации без голодания таймера

    def __init__(
        self,
        master: tk.Misc,
        *,
        orientation: str = "vertical",
        on_drag: Callable[[int], None],
        on_drag_start: Callable[[], None] | None = None,
        on_release: Callable[[], None] | None = None,
        on_reset: Callable[[], None] | None = None,
        thickness: int = 7,
        bg_color: str = "#0f1117",
    ):
        self._vertical = orientation == "vertical"
        cursor_name = "sb_h_double_arrow" if self._vertical else "sb_v_double_arrow"
        kw = {"width": thickness} if self._vertical else {"height": thickness}
        super().__init__(
            master,
            bg=bg_color,
            highlightthickness=0,
            bd=0,
            cursor=cursor_name,
            **kw,
        )
        self._on_drag = on_drag
        self._on_drag_start = on_drag_start
        self._on_release = on_release
        self._on_reset = on_reset
        self._dragging = False
        self._hovered = False
        self._applied_root_pos = 0
        self._target_root_pos = 0
        self._grab_offset = 0
        self._drag_frac_acc = 0.0
        self._last_drag_ts = 0.0
        self._guide_frame: tk.Frame | None = None
        self._settle_job: str | None = None

        self.bind("<Configure>", self._redraw)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._start_drag)
        self.bind("<B1-Motion>", self._do_drag)
        self.bind("<ButtonRelease-1>", self._end_drag)
        if on_reset is not None:
            self.bind("<Double-Button-1>", lambda _e: on_reset())

    def _widget_scaling(self) -> float:
        """Возвращает коэффициент DPI-масштабирования CustomTkinter для перевода экранных пикселей."""
        try:
            s = float(ctk.ScalingTracker.get_widget_scaling(self))
            if s > 0:
                return s
        except Exception:
            pass
        try:
            top = self.winfo_toplevel()
            rev = getattr(top, "_reverse_widget_scaling", None)
            if callable(rev):
                val = float(rev(1000.0))
                if val > 0:
                    return 1000.0 / val
        except Exception:
            pass
        return 1.0

    def _splitter_center_root(self) -> int:
        """Возвращает фактическую координату центра разделителя на экране в физических пикселях."""
        if self._vertical:
            return int(self.winfo_rootx()) + max(1, int(self.winfo_width())) // 2
        return int(self.winfo_rooty()) + max(1, int(self.winfo_height())) // 2

    def _grip_color(self) -> str:
        if self._dragging:
            return "#38bdf8"
        if self._hovered:
            return "#60a5fa"
        return "#273046"

    def _redraw(self, _e=None) -> None:
        self.delete("grip")
        w = max(4, self.winfo_width())
        h = max(4, self.winfo_height())
        col = self._grip_color()
        if self._vertical:
            cx = w * 0.5
            line_h = min(48, max(16, h * 0.30))
            self.create_line(
                cx, (h - line_h) * 0.5, cx, (h + line_h) * 0.5,
                fill=col, width=2 if (self._hovered or self._dragging) else 1,
                capstyle="round", tags="grip",
            )
        else:
            cy = h * 0.5
            line_w = min(60, max(20, w * 0.14))
            self.create_line(
                (w - line_w) * 0.5, cy, (w + line_w) * 0.5, cy,
                fill=col, width=2 if (self._hovered or self._dragging) else 1,
                capstyle="round", tags="grip",
            )

    def _on_enter(self, _e=None) -> None:
        self._hovered = True
        self._redraw()

    def _on_leave(self, _e=None) -> None:
        self._hovered = False
        if not self._dragging:
            self._redraw()

    def _ensure_guide(self) -> tk.Frame | None:
        """Создаёт лёгкую неоново-голубую направляющую линию поверх окна (в физических пикселях)."""
        try:
            top = self.winfo_toplevel()
            if self._guide_frame is None or not self._guide_frame.winfo_exists():
                self._guide_frame = tk.Frame(
                    top,
                    bg="#38bdf8",
                    highlightthickness=1,
                    highlightbackground="#0284c7",
                    bd=0,
                    cursor="sb_h_double_arrow" if self._vertical else "sb_v_double_arrow",
                )
            return self._guide_frame
        except tk.TclError:
            return None

    def _position_guide_at_splitter(self) -> None:
        """Позиционирует направляющую строго по фактическому центру `SplitterBar` относительно `top`."""
        guide = self._ensure_guide()
        if guide is None:
            return
        try:
            top = self.winfo_toplevel()
            rx = int(self.winfo_rootx()) - int(top.winfo_rootx())
            ry = int(self.winfo_rooty()) - int(top.winfo_rooty())
            w = max(1, int(self.winfo_width()))
            h = max(1, int(self.winfo_height()))
            if self._vertical:
                gx = rx + max(0, w // 2 - 1)
                guide.place(x=gx, y=ry, width=3, height=max(24, h))
            else:
                gy = ry + max(0, h // 2 - 1)
                guide.place(x=rx, y=gy, width=max(24, w), height=3)
            guide.lift()
            guide.update_idletasks()
        except tk.TclError:
            pass

    def _hide_guide(self) -> None:
        if self._guide_frame is not None:
            try:
                self._guide_frame.place_forget()
            except tk.TclError:
                pass

    def _apply_drag_delta(self, delta_px: int, *, sync_guide: bool = True) -> None:
        """Применяет смещение в физических пикселях с учётом DPI, обновляет layout и синхронизирует центр."""
        prev_center = self._splitter_center_root()
        scaling = self._widget_scaling()
        exact_logical = (delta_px / scaling) + self._drag_frac_acc
        logical_delta = int(round(exact_logical))
        self._drag_frac_acc = exact_logical - logical_delta

        if logical_delta != 0:
            self._on_drag(logical_delta)

        try:
            self.winfo_toplevel().update_idletasks()
        except tk.TclError:
            pass
        flush_ctk_redraw_batch()

        actual_center = self._splitter_center_root()
        if logical_delta != 0:
            if actual_center == prev_center:
                # Упор в границу min/max — сбрасываем дробный остаток и якоримся к реальному разделителю
                self._drag_frac_acc = 0.0
            self._applied_root_pos = actual_center + self._grab_offset

        if sync_guide and self._dragging:
            self._position_guide_at_splitter()

    def _start_drag(self, e) -> None:
        _TOOLTIP_MGR.hide()
        self._dragging = True
        set_ctk_resize_active(True)
        pos = int(e.x_root if self._vertical else e.y_root)
        center = self._splitter_center_root()
        self._grab_offset = pos - center
        self._applied_root_pos = pos
        self._target_root_pos = pos
        self._drag_frac_acc = 0.0
        self._last_drag_ts = time.perf_counter()
        if self._on_drag_start is not None:
            self._on_drag_start()
        try:
            self.winfo_toplevel().update_idletasks()
        except tk.TclError:
            pass
        flush_ctk_redraw_batch()
        self._position_guide_at_splitter()
        self._redraw()

    def _do_drag(self, e) -> None:
        """
        Leading/coalescing троттлинг (<= 16 мс) без сброса ожидающего тика:
        направляющая всегда позиционируется строго по фактическому центру `SplitterBar`.
        """
        if not self._dragging:
            return
        pos = int(e.x_root if self._vertical else e.y_root)
        self._target_root_pos = pos

        now = time.perf_counter()
        elapsed = now - self._last_drag_ts
        if elapsed >= self._DRAG_INTERVAL_S:
            if self._settle_job is not None:
                try:
                    self.after_cancel(self._settle_job)
                except tk.TclError:
                    pass
                self._settle_job = None
            self._settle_layout()
        elif self._settle_job is None:
            rem_ms = max(1, min(16, int(math.ceil((self._DRAG_INTERVAL_S - elapsed) * 1000.0))))
            try:
                self._settle_job = self.after(rem_ms, self._settle_layout)
            except tk.TclError:
                self._settle_job = None

    def _settle_layout(self) -> None:
        self._settle_job = None
        if not self._dragging:
            return
        self._last_drag_ts = time.perf_counter()
        delta_px = self._target_root_pos - self._applied_root_pos
        if delta_px != 0:
            self._apply_drag_delta(delta_px, sync_guide=True)
        else:
            self._position_guide_at_splitter()

    def _end_drag(self, _e=None) -> None:
        if not self._dragging:
            return
        if self._settle_job is not None:
            try:
                self.after_cancel(self._settle_job)
            except tk.TclError:
                pass
            self._settle_job = None
        self._hide_guide()
        delta_px = self._target_root_pos - self._applied_root_pos
        if delta_px != 0:
            self._apply_drag_delta(delta_px, sync_guide=False)
        self._dragging = False
        self._drag_frac_acc = 0.0
        self._redraw()
        if self._on_release is not None:
            self._on_release()
        set_ctk_resize_active(False)
        flush_ctk_redraw_batch()


def play_close_sparkles(window: tk.Misc, on_done: Callable[[], None]) -> None:
    """
    При нажатии на «Крестик» превращает окно в набор разноцветных искорок,
    которые разлетаются по всему экрану пользователя и плавно исчезают (~700 мс).
    """
    _TOOLTIP_MGR.hide()
    finished = {"flag": False, "finish_aid": None, "tick_aid": None, "fade_aid": None}
    overlay: tk.Toplevel | None = None

    def _finish() -> None:
        if finished["flag"]:
            return
        finished["flag"] = True
        if overlay is not None:
            for key in ("finish_aid", "tick_aid", "fade_aid"):
                aid = finished.get(key)
                if aid is not None:
                    try:
                        overlay.after_cancel(aid)
                    except tk.TclError:
                        pass
            try:
                overlay.destroy()
            except tk.TclError:
                pass
        on_done()

    try:
        window.update_idletasks()
        wx = int(window.winfo_rootx())
        wy = int(window.winfo_rooty())
        ww = max(240, int(window.winfo_width()))
        wh = max(180, int(window.winfo_height()))
        sw = max(ww + 100, int(window.winfo_screenwidth()))
        sh = max(wh + 100, int(window.winfo_screenheight()))
    except tk.TclError:
        _finish()
        return

    try:
        overlay = tk.Toplevel(window)
        overlay.overrideredirect(True)
        overlay.geometry(f"{sw}x{sh}+0+0")
        overlay.attributes("-topmost", True)
        overlay.configure(bg="#010101")
        overlay.attributes("-transparentcolor", "#010101")
        canvas = tk.Canvas(overlay, bg="#010101", highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        overlay.update_idletasks()
    except tk.TclError:
        _finish()
        return

    try:
        finished["finish_aid"] = overlay.after(960, _finish)
    except tk.TclError:
        _finish()
        return

    def _fade_window(step: int = 0) -> None:
        if finished["flag"]:
            return
        alphas = (0.72, 0.42, 0.16, 0.0)
        try:
            if step < len(alphas):
                window.attributes("-alpha", alphas[step])
                finished["fade_aid"] = overlay.after(20, lambda: _fade_window(step + 1))
            else:
                finished["fade_aid"] = None
                window.withdraw()
        except tk.TclError:
            pass

    _fade_window(0)

    cx = wx + ww * 0.5
    cy = wy + wh * 0.5
    particles: list[dict] = []
    count = 180
    for idx in range(count):
        if idx < 70:
            side = idx % 4
            if side == 0:
                px, py = wx + random.uniform(0, ww), wy + random.uniform(-4, 10)
            elif side == 1:
                px, py = wx + random.uniform(0, ww), wy + wh + random.uniform(-10, 4)
            elif side == 2:
                px, py = wx + random.uniform(-4, 10), wy + random.uniform(0, wh)
            else:
                px, py = wx + ww + random.uniform(-10, 4), wy + random.uniform(0, wh)
        else:
            px = wx + random.uniform(16, max(24, ww - 16))
            py = wy + random.uniform(16, max(24, wh - 16))

        dx = px - cx
        dy = py - cy
        base_angle = math.atan2(dy, dx) if (abs(dx) + abs(dy) > 1.0) else random.uniform(0, math.tau)
        angle = base_angle + random.uniform(-0.55, 0.55)
        speed = random.uniform(7.5, 25.0)
        r0 = random.uniform(2.0, 4.8)
        base_color = random.choice(_CLOSE_PALETTE)
        item_id = canvas.create_oval(px - r0, py - r0, px + r0, py + r0, fill=base_color, outline="")
        particles.append(
            {
                "id": item_id,
                "x": px,
                "y": py,
                "vx": math.cos(angle) * speed,
                "vy": math.sin(angle) * speed - random.uniform(0.5, 3.0),
                "r0": r0,
                "color": base_color,
                "life": random.randint(28, 44),
                "age": 0,
                "phase": random.uniform(0, math.tau),
                "swirl": random.uniform(-0.35, 0.35),
            }
        )

    def _tick() -> None:
        if finished["flag"]:
            return
        alive_cnt = 0
        for p in particles:
            p["age"] += 1
            if p["age"] > p["life"]:
                if not p.get("hidden"):
                    p["hidden"] = True
                    try:
                        canvas.itemconfig(p["id"], state="hidden")
                    except tk.TclError:
                        _finish()
                        return
                continue

            alive_cnt += 1
            p["phase"] += 0.24
            p["x"] += p["vx"] + math.cos(p["phase"]) * p["swirl"] * 2.2
            p["y"] += p["vy"] + math.sin(p["phase"]) * p["swirl"] * 2.2
            p["vx"] *= 0.965
            p["vy"] = p["vy"] * 0.965 - 0.08

            ratio = p["age"] / p["life"]
            r = max(0.5, p["r0"] * (1.0 - 0.85 * (ratio**1.15)))
            fade_t = max(0.0, (ratio - 0.45) / 0.55)
            col = lerp_color(p["color"], "#010101", fade_t) if fade_t > 0 else p["color"]
            try:
                canvas.coords(p["id"], p["x"] - r, p["y"] - r, p["x"] + r, p["y"] + r)
                if fade_t > 0:
                    canvas.itemconfig(p["id"], fill=col)
            except tk.TclError:
                _finish()
                return

        if alive_cnt == 0:
            _finish()
            return
        try:
            finished["tick_aid"] = overlay.after(16, _tick)
        except tk.TclError:
            _finish()

    try:
        finished["tick_aid"] = overlay.after(16, _tick)
    except tk.TclError:
        _finish()
