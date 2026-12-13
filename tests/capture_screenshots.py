"""
Воспроизводимый скрипт снятия контрольных скриншотов интерфейса (R1, R2, R3).

Захватывает окно приложения (через `PIL.ImageGrab` с надёжным fallback на Win32
`PrintWindow(..., PW_RENDERFULLCONTENT=2)` при заблокированном рабочем столе)
для 6 ключевых состояний из SPEC.md §5.3:
  1. `r3_window_normal.png`
  2. `r1_notes_drag.png`
  3. `r1_narrow_1000x620.png`
  4. `r2_actions_default.png`
  5. `r2_actions_compact_scrolled.png`
  6. `r3_window_after_resize.png`

Использование:
    python tests/capture_screenshots.py --out-dir path/to/screenshots
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import gc
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

from PIL import Image, ImageGrab

REPO_ROOT = Path(__file__).resolve().parent.parent


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


def _get_root_hwnd(app) -> int:
    hwnd = ctypes.windll.user32.GetAncestor(app.winfo_id(), 2)  # GA_ROOT = 2
    return int(hwnd or app.winfo_id())


def _get_window_bbox(app) -> tuple[int, int, int, int]:
    hwnd = _get_root_hwnd(app)
    rect = wt.RECT()
    if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    x = app.winfo_rootx()
    y = app.winfo_rooty()
    return (x, y, x + app.winfo_width(), y + app.winfo_height())


def _grab_window_image(app) -> Image.Image:
    """Захватывает окно через ImageGrab или Win32 PrintWindow(..., PW_RENDERFULLCONTENT=2)."""
    app.update_idletasks()
    app.update()
    bbox = _get_window_bbox(app)
    try:
        return ImageGrab.grab(bbox=bbox)
    except OSError:
        pass

    hwnd = _get_root_hwnd(app)
    left, top, right, bottom = bbox
    w = max(1, right - left)
    h = max(1, bottom - top)

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    hwnd_dc = user32.GetWindowDC(hwnd)
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, w, h)
    old_bmp = gdi32.SelectObject(mem_dc, bmp)
    try:
        ok = user32.PrintWindow(hwnd, mem_dc, 2)  # PW_RENDERFULLCONTENT = 2
        if not ok:
            user32.PrintWindow(hwnd, mem_dc, 0)

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB

        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bmi), 0)
        return Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
    finally:
        gdi32.SelectObject(mem_dc, old_bmp)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


def _crop_widget(win_img: Image.Image, app, widget, pad: int = 8) -> Image.Image:
    wx1, wy1, _, _ = _get_window_bbox(app)
    rx = widget.winfo_rootx() - wx1
    ry = widget.winfo_rooty() - wy1
    rw = widget.winfo_width()
    rh = widget.winfo_height()
    box = (
        max(0, rx - pad),
        max(0, ry - pad),
        min(win_img.width, rx + rw + pad),
        min(win_img.height, ry + rh + pad),
    )
    return win_img.crop(box)


def _pump(app, ms: int) -> None:
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        app.update()
        time.sleep(0.015)


def capture_all(out_dir: Path, timeout_s: float = 35.0) -> list[Path]:
    """Снимает все 6 контрольных скриншотов в изолированной сессии App."""
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_appdata = tempfile.mkdtemp(prefix="sc_dl_shots_")
    prev_appdata = os.environ.get("APPDATA")
    os.environ["APPDATA"] = tmp_appdata

    watchdog = threading.Timer(timeout_s, lambda: os._exit(2))
    watchdog.daemon = True
    watchdog.start()

    app = None
    saved: list[Path] = []
    try:
        from app.bridge import BridgeServer
        from app.ui import App

        BridgeServer.start = lambda self: False
        App.check_updates_async = lambda self, manual=False: None

        app = App()
        app.geometry("1280x800+50+30")
        _pump(app, 320)

        # 1. Обычное окно 1280x800
        img_normal = _grab_window_image(app)
        p1 = out_dir / "r3_window_normal.png"
        img_normal.save(p1)
        saved.append(p1)

        # 2. Панель ДЕЙСТВИЯ на 1280x800
        p2 = out_dir / "r2_actions_default.png"
        _crop_widget(img_normal, app, app.actions_col, pad=8).save(p2)
        saved.append(p2)

        # 3. Активное перетаскивание notes_splitter с видимой направляющей
        sp = app.notes_splitter
        sx0 = sp.winfo_rootx() + sp.winfo_width() // 2
        sy0 = sp.winfo_rooty() + sp.winfo_height() // 2
        sp._start_drag(SimpleNamespace(x_root=sx0, y_root=sy0))
        time.sleep(0.020)
        sp._do_drag(SimpleNamespace(x_root=sx0 - 70, y_root=sy0))
        app.update()
        time.sleep(0.020)
        sp._do_drag(SimpleNamespace(x_root=sx0 - 150, y_root=sy0))
        app.update()
        if sp._guide_frame is not None:
            sp._guide_frame.lift()
            sp._guide_frame.update()
        p3 = out_dir / "r1_notes_drag.png"
        _grab_window_image(app).save(p3)
        saved.append(p3)
        sp._end_drag(SimpleNamespace(x_root=sx0 - 150, y_root=sy0))
        _pump(app, 120)

        # 4. Узкое окно 1000x620 со сдвинутыми разделителями
        sp_fa = app.split_folders_actions
        fx0 = sp_fa.winfo_rootx() + sp_fa.winfo_width() // 2
        fy0 = sp_fa.winfo_rooty() + sp_fa.winfo_height() // 2
        sp_fa._start_drag(SimpleNamespace(x_root=fx0, y_root=fy0))
        time.sleep(0.020)
        sp_fa._do_drag(SimpleNamespace(x_root=fx0 + 70, y_root=fy0))
        sp_fa._end_drag(SimpleNamespace(x_root=fx0 + 70, y_root=fy0))
        app.geometry("1000x620+50+30")
        _pump(app, 260)
        p4 = out_dir / "r1_narrow_1000x620.png"
        _grab_window_image(app).save(p4)
        saved.append(p4)

        # 5. Панель ДЕЙСТВИЯ при малой высоте, прокрученная к кнопке «Удалить»
        sp_ls = app.split_lib_sel
        lx0 = sp_ls.winfo_rootx() + sp_ls.winfo_width() // 2
        ly0 = sp_ls.winfo_rooty() + sp_ls.winfo_height() // 2
        sp_ls._start_drag(SimpleNamespace(x_root=lx0, y_root=ly0))
        time.sleep(0.020)
        sp_ls._do_drag(SimpleNamespace(x_root=lx0, y_root=ly0 + 180))
        sp_ls._end_drag(SimpleNamespace(x_root=lx0, y_root=ly0 + 180))
        _pump(app, 100)
        app._sel_actions_canvas.yview_moveto(1.0)
        _pump(app, 80)
        img_compact = _grab_window_image(app)
        p5 = out_dir / "r2_actions_compact_scrolled.png"
        _crop_widget(img_compact, app, app.actions_col, pad=8).save(p5)
        saved.append(p5)

        # 6. Возврат к 1280x800 после серии ресайзов
        for key in ("notes_w", "folders_w", "actions_w", "lib_box_h", "sel_box_h"):
            app._reset_splitter(key)
        for w, h in [(1120, 720), (1200, 760), (1280, 800)]:
            app.geometry(f"{w}x{h}+50+30")
            app.update()
        _pump(app, 260)
        p6 = out_dir / "r3_window_after_resize.png"
        _grab_window_image(app).save(p6)
        saved.append(p6)

        return saved
    finally:
        watchdog.cancel()
        if app is not None:
            try:
                app._on_close(instant=True, hard_exit=False)
            except Exception:
                pass
        app = None
        gc.collect()
        if prev_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = prev_appdata
        shutil.rmtree(tmp_appdata, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Снятие контрольных скриншотов SC Downloader (R1–R3)")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(tempfile.gettempdir()) / "sc_dl_screenshots",
        help="Каталог для сохранения PNG-скриншотов",
    )
    parser.add_argument("--timeout", type=float, default=35.0, help="Таймаут watchdog-предохранителя (сек)")
    args = parser.parse_args()

    files = capture_all(args.out_dir, timeout_s=args.timeout)
    print(f"Captured {len(files)} screenshots into {args.out_dir}:")
    for p in files:
        print(f"  - {p.name} ({p.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
