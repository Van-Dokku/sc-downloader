"""
icons.py — генератор векторных иконок с 4× суперсэмплингом (Pillow), премиальных чекбоксов,
быстрого масштабирования крупных обложек (до 440×440) и увеличенных инфографик раздела «Гайд».
"""
from io import BytesIO
import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageTk

_CHECKBOX_CACHE: dict[int, dict[str, ImageTk.PhotoImage]] = {}
_GUIDE_BANNERS_CACHE: dict[str, dict[str, ctk.CTkImage]] = {}
_LAST_ROOT_REF: tk.Misc | None = None


def clear_image_caches() -> None:
    """Сбрасывает кэши изображений Tkinter/CTk при смене или закрытии корневого окна."""
    global _LAST_ROOT_REF
    _CHECKBOX_CACHE.clear()
    _GUIDE_BANNERS_CACHE.clear()
    _LAST_ROOT_REF = None


def _ensure_cache_root(master: tk.Misc | None = None) -> None:
    """Автоматически очищает кэши при смене или пересоздании корневого окна Tk."""
    global _LAST_ROOT_REF
    cur_root = getattr(tk, "_default_root", None)
    if cur_root is None and master is not None:
        try:
            cur_root = master.winfo_toplevel()
        except tk.TclError:
            cur_root = None
    if cur_root is not _LAST_ROOT_REF:
        _CHECKBOX_CACHE.clear()
        _GUIDE_BANNERS_CACHE.clear()
        _LAST_ROOT_REF = cur_root


def _load_pil_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        ("segoeuib.ttf", "arialbd.ttf", "calibrib.ttf")
        if bold
        else ("segoeui.ttf", "arial.ttf", "calibri.ttf")
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _supersample_ctk_icon(
    draw_fn,
    display_size: tuple[int, int] = (18, 18),
    canvas_px: int = 72,
) -> ctk.CTkImage:
    img = Image.new("RGBA", (canvas_px, canvas_px), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw_fn(draw, canvas_px)
    smooth = img.resize((display_size[0] * 2, display_size[1] * 2), Image.Resampling.LANCZOS)
    return ctk.CTkImage(light_image=smooth, dark_image=smooth, size=display_size)


def make_plus_icon(display_size: tuple[int, int] = (14, 14)) -> ctk.CTkImage:
    """Чёткий векторный белый знак `+` для оранжевой кнопки добавления в DJ-заметках."""
    white = (255, 255, 255, 255)

    def _draw(d: ImageDraw.ImageDraw, s: int) -> None:
        mid = s // 2
        pad = 13
        thick = 5
        d.rounded_rectangle((mid - thick, pad, mid + thick, s - pad), radius=4, fill=white)
        d.rounded_rectangle((pad, mid - thick, s - pad, mid + thick), radius=4, fill=white)

    return _supersample_ctk_icon(_draw, display_size)


def make_transport_icons() -> dict[str, ctk.CTkImage]:
    """Создаёт набор премиальных векторных иконок для мини-плеера (включая кнопку скрытия `hide`)."""
    fg_light = (232, 240, 252, 255)
    fg_white = (255, 255, 255, 255)
    fg_sky = (125, 211, 252, 255)
    fg_vol = (203, 213, 225, 255)
    fg_mute = (248, 113, 113, 255)
    fg_muted_ui = (148, 163, 184, 255)

    def _draw_prev(d: ImageDraw.ImageDraw, s: int) -> None:
        d.rounded_rectangle((13, 16, 20, s - 16), radius=3, fill=fg_light)
        d.polygon([(22, s // 2), (43, 17), (43, s - 17)], fill=fg_light)
        d.polygon([(39, s // 2), (60, 17), (60, s - 17)], fill=fg_light)

    def _draw_next(d: ImageDraw.ImageDraw, s: int) -> None:
        d.polygon([(12, 17), (33, s // 2), (12, s - 17)], fill=fg_light)
        d.polygon([(29, 17), (50, s // 2), (29, s - 17)], fill=fg_light)
        d.rounded_rectangle((52, 16, 59, s - 16), radius=3, fill=fg_light)

    def _draw_play(d: ImageDraw.ImageDraw, s: int) -> None:
        d.polygon([(22, 13), (58, s // 2), (22, s - 13)], fill=fg_white)

    def _draw_pause(d: ImageDraw.ImageDraw, s: int) -> None:
        d.rounded_rectangle((18, 14, 31, s - 14), radius=4, fill=fg_white)
        d.rounded_rectangle((41, 14, 54, s - 14), radius=4, fill=fg_white)

    def _draw_stop(d: ImageDraw.ImageDraw, s: int) -> None:
        d.rounded_rectangle((18, 18, s - 18, s - 18), radius=6, fill=fg_light)

    def _draw_eject(d: ImageDraw.ImageDraw, s: int) -> None:
        d.polygon([(s // 2, 14), (56, 40), (16, 40)], fill=fg_sky)
        d.rounded_rectangle((16, 48, 56, 57), radius=3, fill=fg_sky)

    def _speaker_body(d: ImageDraw.ImageDraw, s: int, color: tuple[int, int, int, int]) -> None:
        d.polygon(
            [(12, 27), (23, 27), (36, 15), (36, s - 15), (23, s - 27), (12, s - 27)],
            fill=color,
        )

    def _draw_vol_high(d: ImageDraw.ImageDraw, s: int) -> None:
        _speaker_body(d, s, fg_vol)
        d.arc((30, 21, 49, s - 21), start=-52, end=52, fill=fg_vol, width=5)
        d.arc((35, 12, 61, s - 12), start=-55, end=55, fill=fg_vol, width=5)

    def _draw_vol_low(d: ImageDraw.ImageDraw, s: int) -> None:
        _speaker_body(d, s, fg_vol)
        d.arc((31, 20, 51, s - 20), start=-52, end=52, fill=fg_vol, width=5)

    def _draw_vol_mute(d: ImageDraw.ImageDraw, s: int) -> None:
        _speaker_body(d, s, fg_mute)
        d.line((43, 25, 59, s - 25), fill=fg_mute, width=6)
        d.line((59, 25, 43, s - 25), fill=fg_mute, width=6)

    def _draw_hide_down(d: ImageDraw.ImageDraw, s: int) -> None:
        # Аккуратный шеврон вниз для сворачивания панели мини-плеера
        d.line([(16, 25), (s // 2, 46), (s - 16, 25)], fill=fg_muted_ui, width=7, joint="curve")
        d.rounded_rectangle((18, 53, s - 18, 59), radius=3, fill=fg_muted_ui)

    return {
        "prev": _supersample_ctk_icon(_draw_prev, (16, 16)),
        "next": _supersample_ctk_icon(_draw_next, (16, 16)),
        "play": _supersample_ctk_icon(_draw_play, (18, 18)),
        "pause": _supersample_ctk_icon(_draw_pause, (18, 18)),
        "stop": _supersample_ctk_icon(_draw_stop, (16, 16)),
        "eject": _supersample_ctk_icon(_draw_eject, (16, 16)),
        "vol_high": _supersample_ctk_icon(_draw_vol_high, (16, 16)),
        "vol_low": _supersample_ctk_icon(_draw_vol_low, (16, 16)),
        "vol_mute": _supersample_ctk_icon(_draw_vol_mute, (16, 16)),
        "hide": _supersample_ctk_icon(_draw_hide_down, (14, 14)),
    }


def _render_squircle_checkbox(
    checked: bool,
    *,
    header: bool = False,
    out_px: int = 18,
) -> Image.Image:
    s = 72
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = 8 if not header else 10
    radius = 18

    if checked:
        for y in range(pad, s - pad):
            t = (y - pad) / max(1, (s - 2 * pad))
            if header:
                r = int(45 + (14 - 45) * t)
                g = int(178 + (132 - 178) * t)
                b = int(248 + (214 - 248) * t)
            else:
                r = int(255 + (228 - 255) * t)
                g = int(116 + (70 - 116) * t)
                b = int(38 + (8 - 38) * t)
            d.line((pad, y, s - pad, y), fill=(r, g, b, 255))

        mask = Image.new("L", (s, s), 0)
        ImageDraw.Draw(mask).rounded_rectangle((pad, pad, s - pad, s - pad), radius=radius, fill=255)
        clipped = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        clipped.paste(img, (0, 0), mask)
        img = clipped
        d = ImageDraw.Draw(img)

        border_col = (125, 211, 252, 255) if header else (255, 164, 107, 255)
        d.rounded_rectangle((pad, pad, s - pad, s - pad), radius=radius, outline=border_col, width=4)

        pts = [(22, 37), (32, 48), (51, 25)]
        d.line(pts, fill=(255, 255, 255, 255), width=7, joint="curve")
    else:
        fill_col = (20, 26, 39, 235) if not header else (25, 32, 48, 240)
        brd_col = (79, 95, 130, 255) if not header else (100, 116, 139, 255)
        d.rounded_rectangle((pad, pad, s - pad, s - pad), radius=radius, fill=fill_col, outline=brd_col, width=4)
        d.arc((pad + 3, pad + 3, s - pad - 3, s - pad - 3), start=200, end=340, fill=(148, 163, 184, 55), width=2)

    return img.resize((out_px, out_px), Image.Resampling.LANCZOS)


def get_checkbox_images(master: tk.Misc) -> dict[str, ImageTk.PhotoImage]:
    _ensure_cache_root(master)
    top = master.winfo_toplevel()
    key = id(top)
    cached = _CHECKBOX_CACHE.get(key)
    if cached is not None:
        return cached

    imgs = {
        "off": ImageTk.PhotoImage(_render_squircle_checkbox(False, header=False), master=top),
        "on": ImageTk.PhotoImage(_render_squircle_checkbox(True, header=False), master=top),
        "hdr_off": ImageTk.PhotoImage(_render_squircle_checkbox(False, header=True), master=top),
        "hdr_on": ImageTk.PhotoImage(_render_squircle_checkbox(True, header=True), master=top),
    }
    _CHECKBOX_CACHE[key] = imgs
    return imgs


def prepare_cover_master_pil(cover_bytes: bytes | None, ext_label: str = "") -> Image.Image:
    """
    Один раз декодирует и оформляет мастер-изображение обложки 560×560 со скруглёнными углами.
    Далее при растягивании карточки сплиттером используется сверхбыстрое масштабирование из памяти!
    """
    px = 560
    img: Image.Image | None = None
    if cover_bytes:
        try:
            raw = Image.open(BytesIO(cover_bytes)).convert("RGBA")
            img = ImageOps.fit(raw, (px, px), method=Image.Resampling.LANCZOS)
        except Exception:
            img = None

    if img is None:
        img = Image.new("RGBA", (px, px), (18, 22, 33, 255))
        d = ImageDraw.Draw(img)
        cx, cy = px // 2, px // 2
        disc_r = int(px * 0.40)
        d.ellipse((cx - disc_r - 8, cy - disc_r - 8, cx + disc_r + 8, cy + disc_r + 8), fill=(12, 15, 24, 255))
        d.ellipse(
            (cx - disc_r, cy - disc_r, cx + disc_r, cy + disc_r),
            fill=(26, 32, 48, 255),
            outline=(56, 70, 98, 255),
            width=4,
        )
        for frac in (0.31, 0.24, 0.18):
            rr = int(px * frac)
            d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=(42, 51, 74, 200), width=3)
        lbl_r = int(px * 0.115)
        d.ellipse(
            (cx - lbl_r, cy - lbl_r, cx + lbl_r, cy + lbl_r),
            fill=(255, 85, 0, 255),
            outline=(255, 163, 102, 255),
            width=4,
        )
        hole_r = max(5, int(px * 0.025))
        d.ellipse((cx - hole_r, cy - hole_r, cx + hole_r, cy + hole_r), fill=(18, 22, 33, 255))
        if ext_label:
            fnt = _load_pil_font(int(px * 0.075), bold=True)
            tag = ext_label.upper()[:6]
            bbox = d.textbbox((0, 0), tag, font=fnt)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            bx0, by0 = px - tw - 34, px - th - 30
            d.rounded_rectangle(
                (bx0 - 12, by0 - 6, bx0 + tw + 12, by0 + th + 8),
                radius=12,
                fill=(17, 40, 56, 235),
                outline=(56, 189, 248, 220),
                width=3,
            )
            d.text((bx0, by0 - 1), tag, font=fnt, fill=(186, 230, 253, 255))

    radius = int(px * 0.075)
    mask = Image.new("L", (px, px), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, px - 1, px - 1), radius=radius, fill=255)
    rounded = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    rounded.paste(img, (0, 0), mask)
    ImageDraw.Draw(rounded).rounded_rectangle(
        (1, 1, px - 2, px - 2), radius=radius, outline=(255, 255, 255, 46), width=3
    )
    return rounded


def scale_cover_master(master_pil: Image.Image, size: int, *, fast: bool = False) -> ctk.CTkImage:
    """Мгновенно создаёт CTkImage нужного размера (до 440×440) из пред-декодированного буфера."""
    s = max(92, min(460, int(size)))
    if fast:
        # Быстрый билинейный ресемплинг во время живого перетаскивания сплиттера (< 0.4 мс)
        scaled = master_pil.resize((s, s), Image.Resampling.BILINEAR)
        return ctk.CTkImage(light_image=scaled, dark_image=scaled, size=(s, s))
    return ctk.CTkImage(light_image=master_pil, dark_image=master_pil, size=(s, s))


def make_cover_preview(
    cover_bytes: bytes | None,
    size: int = 160,
    ext_label: str = "",
) -> ctk.CTkImage:
    """Удобная обёртка разовой генерации скруглённой обложки."""
    master = prepare_cover_master_pil(cover_bytes, ext_label=ext_label)
    return scale_cover_master(master, size=size, fast=False)


def make_guide_illustrations(lang: str = "ru") -> dict[str, ctk.CTkImage]:
    """Рисует наглядные инфографические баннеры с КРУПНЫМ хорошо читаемым шрифтом для вкладки «Гайд» (с кэшем)."""
    _ensure_cache_root()
    code = "en" if (lang or "ru").lower().startswith("en") else "ru"
    cached = _GUIDE_BANNERS_CACHE.get(code)
    if cached is not None:
        return cached
    is_en = code == "en"

    # 1) Схема конвейера работы приложения (1480×268 → 740×134)
    w, h = 1480, 268
    flow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(flow)
    d.rounded_rectangle((4, 4, w - 4, h - 4), radius=28, fill=(18, 22, 34, 255), outline=(44, 54, 78, 255), width=3)

    f_title = _load_pil_font(31, bold=True)
    f_sub = _load_pil_font(24, bold=False)

    steps = (
        [
            ("1. Source", "SoundCloud / YouTube", (255, 85, 0)),
            ("2. Bridge :17891", "Firefox or Clipboard", (56, 189, 248)),
            ("3. Studio Audio", "MP3 · WAV · FLAC · AIFF", (52, 211, 153)),
            ("4. DJ Library", "BPM · Key · Cover · Notes", (167, 139, 250)),
        ]
        if is_en
        else [
            ("1. Источник", "SoundCloud / YouTube", (255, 85, 0)),
            ("2. Мост :17891", "Firefox или буфер", (56, 189, 248)),
            ("3. Аудио и теги", "MP3 · WAV · FLAC · AIFF", (52, 211, 153)),
            ("4. DJ-медиатека", "BPM · Key · Обложка", (167, 139, 250)),
        ]
    )

    box_w = 318
    gap = 42
    start_x = 40
    for idx, (head, desc, rgb) in enumerate(steps):
        x0 = start_x + idx * (box_w + gap)
        y0, y1 = 30, h - 30
        d.rounded_rectangle(
            (x0, y0, x0 + box_w, y1),
            radius=22,
            fill=(24, 30, 45, 255),
            outline=(*rgb, 215),
            width=3,
        )
        d.rounded_rectangle((x0 + 20, y0 + 18, x0 + 82, y0 + 27), radius=4, fill=(*rgb, 255))
        d.text((x0 + 20, y0 + 44), head, font=f_title, fill=(248, 250, 252, 255))
        d.text((x0 + 20, y0 + 98), desc, font=f_sub, fill=(203, 213, 225, 255))
        if idx < len(steps) - 1:
            ax0 = x0 + box_w + 6
            ax1 = ax0 + gap - 14
            ay = h // 2
            d.line((ax0, ay, ax1, ay), fill=(100, 116, 139, 255), width=5)
            d.polygon([(ax1 + 6, ay), (ax1 - 8, ay - 10), (ax1 - 8, ay + 10)], fill=(148, 163, 184, 255))

    # 2) Диаграмма форматов с УВЕЛИЧЕННЫМ шрифтом (1480×400 → 740×200) — исправление скриншота 3
    fw, fh = 1480, 400
    fmt_img = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fmt_img)
    fd.rounded_rectangle((4, 4, fw - 4, fh - 4), radius=28, fill=(18, 22, 34, 255), outline=(44, 54, 78, 255), width=3)

    rows = (
        [
            ("MP3 320", 0.56, "Compact (~8 MB) · Full ID3 + Cover · Plays everywhere", (255, 122, 31)),
            ("FLAC", 0.80, "Lossless (~24 MB) · Rich tags + Cover · Saves ~40% space", (52, 211, 153)),
            ("WAV", 1.00, "Uncompressed PCM (~40 MB) · Studio & DAW standard", (56, 189, 248)),
            ("AIFF", 1.00, "Uncompressed PCM + Full ID3v2 (Cover, BPM, Key) · Best for CDJ!", (167, 139, 250)),
        ]
        if is_en
        else [
            ("MP3 320", 0.56, "Компактный (~8 МБ) · Полные теги + обложка · Везде играет", (255, 122, 31)),
            ("FLAC", 0.80, "Lossless со сжатием (~24 МБ) · Все теги + обложка", (52, 211, 153)),
            ("WAV", 1.00, "Несжатый PCM (~40 МБ) · Эталон для DAW и сэмплеров", (56, 189, 248)),
            ("AIFF", 1.00, "Несжатый PCM + ID3v2 (обложка, BPM, Key) · Идеал для CDJ!", (167, 139, 250)),
        ]
    )
    f_lbl = _load_pil_font(34, bold=True)
    f_note = _load_pil_font(28, bold=False)
    for idx, (name, ratio, note, rgb) in enumerate(rows):
        ry = 30 + idx * 88
        fd.text((36, ry + 8), name, font=f_lbl, fill=(*rgb, 255))
        bar_x0, bar_x1 = 212, 438
        fd.rounded_rectangle((bar_x0, ry + 18, bar_x1, ry + 46), radius=12, fill=(30, 38, 56, 255))
        fill_w = int((bar_x1 - bar_x0) * ratio)
        fd.rounded_rectangle((bar_x0, ry + 18, bar_x0 + fill_w, ry + 46), radius=12, fill=(*rgb, 240))
        fd.text((464, ry + 11), note, font=f_note, fill=(241, 245, 249, 255))

    res = {
        "workflow": ctk.CTkImage(light_image=flow, dark_image=flow, size=(740, 134)),
        "formats": ctk.CTkImage(light_image=fmt_img, dark_image=fmt_img, size=(740, 200)),
    }
    _GUIDE_BANNERS_CACHE[code] = res
    return res
