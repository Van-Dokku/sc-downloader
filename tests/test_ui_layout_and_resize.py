"""
Автоматические black-box тесты компоновки, границ панелей и ресайза (R1, R2, R3).

Тесты используют стандартный модуль `unittest`, полностью изолируют `%APPDATA%`
во временную директорию, отключают запуск HTTP-моста и сетевую проверку обновлений,
а также защищены watchdog-таймером от зависания цикла событий Tkinter.
"""
from __future__ import annotations

import ctypes
import gc
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
from types import SimpleNamespace
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _pump(app: tk.Misc, ms: int) -> None:
    """Прокручивает цикл событий Tkinter в течение `ms` миллисекунд."""
    deadline = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < deadline:
        app.update()
        time.sleep(0.012)


def _bbox(widget: tk.Misc) -> tuple[int, int, int, int]:
    """Возвращает экранные координаты (x1, y1, x2, y2) виджета в физических пикселях."""
    x1 = int(widget.winfo_rootx())
    y1 = int(widget.winfo_rooty())
    w = int(widget.winfo_width())
    h = int(widget.winfo_height())
    return (x1, y1, x1 + w, y1 + h)


def _rects_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int], tol: int = 0) -> bool:
    """Проверяет пересечение двух прямоугольников с допуском `tol` пикселей."""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    return (ax1 + tol < bx2) and (ax2 - tol > bx1) and (ay1 + tol < by2) and (ay2 - tol > by1)


class TestUILayoutAndResize(unittest.TestCase):
    """Интеграционные GUI-тесты критериев приёмки R1, R2 и R3."""

    _tmp_appdata: str | None = None
    _prev_appdata: str | None = None
    _watchdog: threading.Timer | None = None
    app = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_appdata = os.environ.get("APPDATA")
        cls._tmp_appdata = tempfile.mkdtemp(prefix="sc_dl_test_")
        os.environ["APPDATA"] = cls._tmp_appdata

        cls._watchdog = threading.Timer(45.0, lambda: os._exit(2))
        cls._watchdog.daemon = True
        cls._watchdog.start()

        # Импорт модулей приложения строго после переопределения %APPDATA%
        from app.bridge import BridgeServer
        from app.ui import App

        BridgeServer.start = lambda self: False
        App.check_updates_async = lambda self, manual=False: None

        cls.app = App()
        cls.app.geometry("1280x800+40+30")
        cls.app.update_idletasks()
        cls.app.update()
        _pump(cls.app, 250)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._watchdog is not None:
            cls._watchdog.cancel()
            cls._watchdog = None
        if cls.app is not None:
            try:
                cls.app._on_close(instant=True, hard_exit=False)
            except Exception:
                pass
            cls.app = None
        gc.collect()
        if cls._prev_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = cls._prev_appdata
        if cls._tmp_appdata:
            shutil.rmtree(cls._tmp_appdata, ignore_errors=True)
            cls._tmp_appdata = None

    def setUp(self) -> None:
        app = self.app
        self.assertIsNotNone(app)
        self._restore_default_layout()

    def _restore_default_layout(self) -> None:
        """Возвращает окно 1280x800 и сбрасывает все разделители к значениям по умолчанию."""
        app = self.app
        for key in ("notes_w", "folders_w", "actions_w", "cover_h", "lib_box_h", "sel_box_h", "hero_extra", "player_h"):
            app._reset_splitter(key)
        app.geometry("1280x800+40+30")
        _pump(app, 260)

    def _assert_children_inside_container(
        self,
        container: tk.Misc,
        name: str,
        *,
        tol: int = 1,
        recursive_frames: bool = False,
        skip_widgets: tuple[tk.Misc, ...] = (),
    ) -> None:
        """Проверяет, что все видимые (mapped) дочерние виджеты не выходят за границы контейнера."""
        if not container.winfo_ismapped():
            return
        px1, py1, px2, py2 = _bbox(container)
        import customtkinter as ctk

        for child in container.winfo_children():
            if child in skip_widgets or not child.winfo_ismapped():
                continue
            # Внутренний холст рисования рамок CustomTkinter совпадает с самим контейнером
            if child is getattr(container, "_canvas", None):
                continue
            cx1, cy1, cx2, cy2 = _bbox(child)
            if cx2 - cx1 <= 0 or cy2 - cy1 <= 0:
                continue
            self.assertGreaterEqual(
                cx1, px1 - tol,
                f"[{name}] дочерний виджет {child} вышел за левую границу ({cx1} < {px1})",
            )
            self.assertLessEqual(
                cx2, px2 + tol,
                f"[{name}] дочерний виджет {child} вышел за правую границу ({cx2} > {px2})",
            )
            self.assertGreaterEqual(
                cy1, py1 - tol,
                f"[{name}] дочерний виджет {child} вышел за верхнюю границу ({cy1} < {py1})",
            )
            self.assertLessEqual(
                cy2, py2 + tol,
                f"[{name}] дочерний виджет {child} вышел за нижнюю границу ({cy2} > {py2})",
            )
            if recursive_frames and isinstance(child, (ctk.CTkFrame, tk.Frame)):
                self._assert_children_inside_container(
                    child,
                    f"{name}.{child.winfo_name()}",
                    tol=tol,
                    recursive_frames=True,
                    skip_widgets=skip_widgets,
                )

    def _assert_all_containers_clean(self) -> None:
        """Проверяет границы основных панелей, вложенных подконтейнеров и отсутствие наложения на сплиттеры."""
        app = self.app
        containers = [
            ("notes_panel", app.notes_panel, False),
            ("left_col", app.left_col, False),
            ("actions_col", app.actions_col, False),
            ("tracks_card", app.tracks_card, False),
            ("player_bar", app.player_bar, True),
            ("hero_card", app.hero_card, True),
            ("sel_actions_box", app.sel_actions_box, False),
            ("lib_box", app.lib_box, False),
            ("cover_card", app.cover_card, True),
            ("folders_card", app.folders_card, False),
            ("t_head", app.t_head, True),
        ]
        for cname, cont, rec in containers:
            self._assert_children_inside_container(cont, cname, tol=1, recursive_frames=rec)

        # Проверяем вложенные подконтейнеры панели DJ-заметок (top и controls) и строки hero_card (meta_row)
        if app.notes_panel.winfo_ismapped():
            nx1, _, nx2, _ = _bbox(app.notes_panel)
            notes_top = app.notes_panel.title_lbl.master
            notes_controls = app.notes_panel.filter_menu.master
            self._assert_children_inside_container(notes_top, "notes_panel.top", tol=1, recursive_frames=True)
            self._assert_children_inside_container(notes_controls, "notes_panel.controls", tol=1, recursive_frames=True)
            for attr in ("hint_lbl", "scroll"):
                w = getattr(app.notes_panel, attr, None)
                if w is not None and w.winfo_ismapped():
                    wx1, _, wx2, _ = _bbox(w)
                    self.assertGreaterEqual(wx1, nx1 - 1, f"notes_panel.{attr} вышел влево")
                    self.assertLessEqual(wx2, nx2 + 1, f"notes_panel.{attr} вышел вправо")

        if app.hero_card.winfo_ismapped():
            meta_row = app.save_label.master
            self._assert_children_inside_container(meta_row, "hero_card.meta_row", tol=1, recursive_frames=True)

        # Проверяем, что панели не перекрывают смежные SplitterBar
        splitter_neighbors = [
            ("notes_splitter", app.notes_splitter, [app.notes_panel, app.workspace, app.tracks_card]),
            ("split_folders_actions", app.split_folders_actions, [app.left_col, app.actions_col]),
            ("split_actions_tracks", app.split_actions_tracks, [app.actions_col, app.tracks_card]),
            ("split_lib_sel", app.split_lib_sel, [app.lib_box, app.sel_actions_box]),
            ("cover_splitter", app.cover_splitter, [app.cover_card, app.folders_card]),
            ("player_splitter", app.player_splitter, [app.main_split, app.player_bar]),
        ]
        for sname, sp, neighbors in splitter_neighbors:
            if not sp.winfo_ismapped():
                continue
            sb = _bbox(sp)
            for nb in neighbors:
                if nb.winfo_ismapped():
                    self.assertFalse(
                        _rects_overlap(sb, _bbox(nb), tol=1),
                        f"Панель {nb} перекрывает разделитель {sname}",
                    )

        # tracks_card и все разделители должны оставаться видимыми и иметь полезную ширину
        self.assertEqual(app.tracks_card.winfo_ismapped(), 1, "tracks_card исчезла с экрана")
        scaling = app._ui_scaling()
        tracks_logical_w = app.tracks_card.winfo_width() / max(0.5, scaling)
        self.assertGreaterEqual(
            tracks_logical_w, 219.0,
            f"tracks_card сжалась ниже минимума 220 px (получено {tracks_logical_w:.1f})",
        )

    def _assert_guide_aligned(self, sp) -> None:
        """Проверяет, что во время перетаскивания центр направляющей совпадает с центром сплиттера (<= 1 px)."""
        self.assertTrue(sp._dragging)
        guide = sp._guide_frame
        self.assertIsNotNone(guide, "Отсутствует _guide_frame при активном перетаскивании")
        self.assertEqual(guide.winfo_ismapped(), 1, "_guide_frame не отображается при перетаскивании")
        if sp._vertical:
            sp_c = sp.winfo_rootx() + sp.winfo_width() // 2
            gd_c = guide.winfo_rootx() + guide.winfo_width() // 2
        else:
            sp_c = sp.winfo_rooty() + sp.winfo_height() // 2
            gd_c = guide.winfo_rooty() + guide.winfo_height() // 2
        self.assertLessEqual(
            abs(gd_c - sp_c), 1,
            f"Направляющая смещена от сплиттера на {abs(gd_c - sp_c)} px (guide={gd_c}, splitter={sp_c})",
        )

    def _drag_splitter_and_check(self, sp, offsets: list[int]) -> None:
        """Симулирует перетаскивание сплиттера по серии относительных сдвигов и проверяет выравнивание."""
        app = self.app
        self.assertEqual(sp.winfo_ismapped(), 1, f"Сплиттер {sp} не отображается перед перетаскиванием")
        x0 = sp.winfo_rootx() + max(1, sp.winfo_width() // 2)
        y0 = sp.winfo_rooty() + max(1, sp.winfo_height() // 2)

        sp._start_drag(SimpleNamespace(x_root=x0, y_root=y0))
        app.update()
        self._assert_guide_aligned(sp)

        for idx, off in enumerate(offsets):
            # Чередуем быстрый и 20-мс шаг, чтобы проверить и троттлинг, и немедленный settle
            if idx % 2 == 0:
                time.sleep(0.020)
            nx = x0 + off if sp._vertical else x0
            ny = y0 + off if not sp._vertical else y0
            sp._do_drag(SimpleNamespace(x_root=nx, y_root=ny))
            app.update()
            self._assert_guide_aligned(sp)

        last_off = offsets[-1] if offsets else 0
        sp._end_drag(SimpleNamespace(x_root=x0 + last_off if sp._vertical else x0, y_root=y0 + last_off if not sp._vertical else y0))
        app.update_idletasks()
        app.update()
        self.assertFalse(sp._dragging)
        if sp._guide_frame is not None:
            self.assertEqual(sp._guide_frame.winfo_ismapped(), 0, "_guide_frame не скрылся после отпускания")

    def test_r1_splitter_guide_alignment_and_no_overflow(self) -> None:
        """R1: направляющая совпадает с разделителем (<= 1 px), переполнения/перекрытий нет на 1280x800 и 1000x620."""
        app = self.app
        splitters_and_paths = [
            ("notes_splitter", app.notes_splitter, [-60, -140, -320, -400, -120, 40, 180, 300, 60]),
            ("split_folders_actions", app.split_folders_actions, [40, 120, 260, 340, 100, -40, -120, -220, -30]),
            ("split_actions_tracks", app.split_actions_tracks, [30, 100, 200, 60, -30, -100, -150, -20]),
            ("split_lib_sel", app.split_lib_sel, [30, 90, 180, 60, -30, -90, -140, -10]),
            ("split_sel_bottom", app.split_sel_bottom, [-40, -140, -240, -80, 40, 140, 220, 30]),
            ("cover_splitter", app.cover_splitter, [-30, -100, -180, -40, 30, 100, 160, 20]),
            ("hero_splitter", app.hero_splitter, [20, 60, 120, 40, -20, -60, -100, -10]),
            ("player_splitter", app.player_splitter, [-20, -70, -140, -40, 20, 70, 120, 10]),
        ]

        for w, h in ((1280, 800), (1000, 620)):
            app.geometry(f"{w}x{h}+40+30")
            _pump(app, 260)
            self._assert_all_containers_clean()

            for sname, sp, path in splitters_and_paths:
                with self.subTest(window=f"{w}x{h}", splitter=sname):
                    self._drag_splitter_and_check(sp, path)
                    self._assert_all_containers_clean()
                    # Сбрасываем разделитель обратно перед проверкой следующего
                    if sp._on_reset is not None:
                        sp._on_reset()
                        _pump(app, 40)

            # Отдельно проверяем отсутствие мёртвой зоны при упоре notes_splitter в min/max
            sp = app.notes_splitter
            x0 = sp.winfo_rootx() + sp.winfo_width() // 2
            y0 = sp.winfo_rooty() + sp.winfo_height() // 2
            sp._start_drag(SimpleNamespace(x_root=x0, y_root=y0))
            time.sleep(0.020)
            # Тянем далеко влево за предел max ширины notes_panel
            sp._do_drag(SimpleNamespace(x_root=x0 - 500, y_root=y0))
            app.update()
            self._assert_guide_aligned(sp)
            max_w = int(app._applied_layout["notes_w"])
            # Сразу двигаем обратно на 40 px вправо — панель должна сразу откликнуться без мёртвой зоны
            time.sleep(0.020)
            cur_center = sp.winfo_rootx() + sp.winfo_width() // 2
            sp._do_drag(SimpleNamespace(x_root=cur_center + 40, y_root=y0))
            app.update()
            self._assert_guide_aligned(sp)
            self.assertLess(
                int(app._applied_layout["notes_w"]), max_w,
                "Обнаружена мёртвая зона при возврате от упора notes_splitter",
            )
            sp._end_drag(SimpleNamespace(x_root=cur_center + 40, y_root=y0))
            self._restore_default_layout()

    def test_r2_actions_buttons_uniform_height_and_scroll(self) -> None:
        """R2: единая высота кнопок панели «ДЕЙСТВИЯ», видимость split_sel_bottom и авто-скролл."""
        app = self.app

        def check_buttons_uniform(label: str) -> None:
            app.update_idletasks()
            app.update()
            sel_heights = [int(btn.winfo_height()) for btn, _k, _d in app._sel_action_btns]
            lib_heights = [int(btn.winfo_height()) for btn, _k in app._lib_action_btns]
            self.assertEqual(len(sel_heights), 5, f"[{label}] ожидается 5 кнопок в панели ДЕЙСТВИЯ")
            for h_val in sel_heights + lib_heights:
                self.assertGreaterEqual(h_val, 32, f"[{label}] кнопка сжата < 32 px: {sel_heights} / {lib_heights}")
            self.assertLessEqual(
                max(sel_heights) - min(sel_heights), 1,
                f"[{label}] разброс высот кнопок ДЕЙСТВИЯ > 1 px: {sel_heights}",
            )
            self.assertLessEqual(
                max(lib_heights) - min(lib_heights), 1,
                f"[{label}] разброс высот кнопок ПАПКА И БИБЛИОТЕКА > 1 px: {lib_heights}",
            )
            self.assertEqual(app.split_sel_bottom.winfo_ismapped(), 1, f"[{label}] split_sel_bottom вытолкнут")
            # Регрессия P2: внутренний контейнер скролла не должен перекрывать нижнюю рамку/скругления sel_actions_box
            bx1, _, bx2, by2 = _bbox(app.sel_actions_box)
            wx1, _, wx2, wy2 = _bbox(app._sel_scroll_wrap)
            self.assertGreaterEqual(wx1 - bx1, 2, f"[{label}] _sel_scroll_wrap прижат к левой рамке sel_actions_box")
            self.assertGreaterEqual(bx2 - wx2, 2, f"[{label}] _sel_scroll_wrap прижат к правой рамке sel_actions_box")
            self.assertGreaterEqual(by2 - wy2, 4, f"[{label}] _sel_scroll_wrap перекрывает нижнюю рамку sel_actions_box")

        # 1. Обычное окно 1280x800
        app.geometry("1280x800+40+30")
        _pump(app, 250)
        check_buttons_uniform("1280x800 default")
        # Регрессия P1: на 1280x800 подпись сортировки в шапке ТРЕКИ должна оставаться видимой
        self.assertEqual(app.track_sort_lbl.winfo_ismapped(), 1, "track_sort_lbl скрыт на обычном окне 1280x800")

        # 2. Минимальное окно 1000x620 + максимальный lib_box_h и минимальный sel_box_h
        app.geometry("1000x620+40+30")
        _pump(app, 260)
        check_buttons_uniform("1000x620 initial")

        # Растягиваем lib_box_h до максимума через split_lib_sel
        self._drag_splitter_and_check(app.split_lib_sel, [80, 160, 260])
        _pump(app, 60)
        check_buttons_uniform("1000x620 max lib_box_h")

        # Сжимаем sel_box_h до минимума через split_sel_bottom
        self._drag_splitter_and_check(app.split_sel_bottom, [-80, -180, -260])
        _pump(app, 80)
        check_buttons_uniform("1000x620 min sel_box_h")

        # Должен появиться вертикальный скроллбар, охватывающий все кнопки до «Удалить»
        vsb = app._sel_actions_vsb
        canvas = app._sel_actions_canvas
        inner = app._sel_actions_inner
        self.assertEqual(vsb.winfo_ismapped(), 1, "Скроллбар не появился при нехватке вертикального места")

        sr = str(canvas.cget("scrollregion")).split()
        self.assertEqual(len(sr), 4)
        sr_h = float(sr[3]) - float(sr[1])
        self.assertGreaterEqual(sr_h + 1.0, float(inner.winfo_reqheight()), "scrollregion не охватывает все кнопки")

        # Прокрутка к низу должна показать кнопку «Удалить» полностью в пределах viewport
        canvas.yview_moveto(1.0)
        _pump(app, 60)
        delete_btn = app._sel_action_btns[-1][0]
        self.assertEqual(app._sel_action_btns[-1][1], "tb_delete")
        vx1, vy1, vx2, vy2 = _bbox(canvas)
        dx1, dy1, dx2, dy2 = _bbox(delete_btn)
        self.assertGreaterEqual(dy1, vy1 - 1, f"Верх кнопки Удалить обрезан после прокрутки ({dy1} < {vy1})")
        self.assertLessEqual(dy2, vy2 + 1, f"Низ кнопки Удалить обрезан после прокрутки ({dy2} > {vy2})")
        self.assertGreaterEqual(dx1, vx1 - 1)
        self.assertLessEqual(dx2, vx2 + 1)

        # 3. Возврат к 1280x800 и сброс сплиттеров: скроллбар скрыт, yview == 0.0
        self._restore_default_layout()
        check_buttons_uniform("1280x800 restored")
        self.assertEqual(vsb.winfo_ismapped(), 0, "Скроллбар не скрылся после расширения окна")
        self.assertAlmostEqual(float(canvas.yview()[0]), 0.0, places=4, msg="Прокрутка не сбросилась в 0.0")

    def test_r3_resize_series_no_errors_and_final_layout(self) -> None:
        """R3: серия ресайзов без WS_EX_COMPOSITED, без TclError и с корректным завершением _on_resize_finished."""
        app = self.app

        # Проверяем отсутствие запрещённого WS_EX_COMPOSITED (0x02000000)
        GWL_EXSTYLE = -20
        WS_EX_COMPOSITED = 0x02000000
        user32 = ctypes.windll.user32
        for hwnd in (int(app.winfo_id()), int(user32.GetAncestor(app.winfo_id(), 2) or app.winfo_id())):
            ex_style = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
            self.assertEqual(ex_style & WS_EX_COMPOSITED, 0, "Обнаружен запрещённый стиль WS_EX_COMPOSITED")

        # Прогоняем серию ресайзов (сужение -> расширение)
        series = [
            (1220, 770),
            (1160, 740),
            (1100, 710),
            (1050, 680),
            (1120, 720),
            (1200, 760),
            (1280, 800),
        ]
        for w, h in series:
            app.geometry(f"{w}x{h}+40+30")
            app.update()

        # Ждём отработки отложенного _on_resize_finished (220 мс)
        _pump(app, 320)

        self.assertFalse(app._is_resizing, "_is_resizing не сбросился после завершения ресайза")
        self.assertIsNone(app._resize_done_after, "_resize_done_after не очистился после _on_resize_finished")

        scaling = app._ui_scaling()
        logical_w = app.winfo_width() / max(0.5, scaling)
        logical_h = app.winfo_height() / max(0.5, scaling)
        self.assertAlmostEqual(logical_w, 1280.0, delta=6.0)
        self.assertAlmostEqual(logical_h, 800.0, delta=6.0)
        self.assertEqual(
            app.track_sort_lbl.winfo_ismapped(), 1,
            "track_sort_lbl не восстановился после серии ресайзов к 1280x800",
        )
        self._assert_all_containers_clean()


if __name__ == "__main__":
    unittest.main(verbosity=2)
