"""
make_icon.py — генерирует фирменный стилизованный логотип из пользовательского исходника
brand_logo_src.png под тёмно-графитовую и оранжевую палитру SC Downloader.

Создаёт сразу все графические ассеты:
  • sc-downloader/icon.ico               (16..256 px для Windows .exe и окна)
  • sc-downloader/logo.png               (128x128 для шапки приложения)
  • firefox-extension/icons/icon-48.png
  • firefox-extension/icons/icon-96.png
  • firefox-extension/icons/icon-128.png
"""
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

TOOLS_DIR = Path(__file__).resolve().parent
APP_ROOT = TOOLS_DIR.parent
REPO_ROOT = APP_ROOT.parent
SRC_LOGO = TOOLS_DIR / "brand_logo_src.png"
EXT_ICONS = REPO_ROOT / "firefox-extension" / "icons"


def _build_master_icon(size: int = 512) -> Image.Image:
    """Рендерит логотип пользователя на тёмно-графитовой плитке с огненно-оранжевым градиентом."""
    base = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    # 1. Тёмно-графитовый фон с плавным вертикальным градиентом (#1a1e2b -> #0d0f16)
    bg_grad = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px_bg = bg_grad.load()
    for y in range(size):
        t = y / max(1, size - 1)
        r = int(28 - 14 * t)
        g = int(32 - 16 * t)
        b = int(46 - 23 * t)
        for x in range(size):
            px_bg[x, y] = (r, g, b, 255)

    mask_round = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask_round)
    pad = max(2, round(size * 0.03))
    radius = round(size * 0.22)
    md.rounded_rectangle((pad, pad, size - pad, size - pad), radius=radius, fill=255)
    base.paste(bg_grad, (0, 0), mask_round)

    # 2. Обработка исходника пользователя (инверсия тёмных штрихов в маску)
    if SRC_LOGO.is_file():
        src = Image.open(SRC_LOGO).convert("RGBA")
        # Приводим к квадрату с сохранением пропорций и отступом
        src_gray = src.convert("L")
        inner = round(size * 0.88)
        src_resized = src_gray.resize((inner, inner), Image.Resampling.LANCZOS)
        canvas_gray = Image.new("L", (size, size), 255)
        off = (size - inner) // 2
        canvas_gray.paste(src_resized, (off, off))

        cx = cy = size / 2.0
        max_r = inner * 0.50

        center_alpha = Image.new("L", (size, size), 0)
        rim_alpha = Image.new("L", (size, size), 0)
        src_px = canvas_gray.load()
        c_px = center_alpha.load()
        r_px = rim_alpha.load()

        for y in range(size):
            dy = y - cy
            for x in range(size):
                dx = x - cx
                dist = math.hypot(dx, dy) / max_r
                # Инвертируем яркость: чёрные штрихи дают максимум плотности
                ink = max(0.0, min(1.0, (235 - src_px[x, y]) / 185.0))
                if ink <= 0.02:
                    continue
                if dist < 0.56:
                    # Усиливаем контраст центральных штрихов для чёткости в мелких иконках
                    boosted = min(1.0, ink ** 0.72 * 1.15)
                    c_px[x, y] = int(round(boosted * 255))
                else:
                    # Гранж-рамка по краю: мягкий оранжевый акцент без визуального шума
                    rim_ink = min(1.0, ink * 0.42)
                    r_px[x, y] = int(round(rim_ink * 255))

        # Маска закруглённой карточки обрезает гранж строго по контуру иконки
        center_alpha = ImageChops.darker(center_alpha, mask_round)
        rim_alpha = ImageChops.darker(rim_alpha, mask_round)

        # Тёплый оранжевый градиент для центральных штрихов (#ff4500 -> #ff731a -> #ffba5a)
        glyph_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        gl_px = glyph_layer.load()
        ca_px = center_alpha.load()
        for y in range(size):
            ty = 1.0 - (y / max(1, size - 1))
            for x in range(size):
                a = ca_px[x, y]
                if a:
                    tx = x / max(1, size - 1)
                    k = max(0.0, min(1.0, 0.55 * ty + 0.45 * tx))
                    rr = 255
                    gg = int(round(68 + 116 * k))
                    bb = int(round(6 + 86 * (k ** 1.6)))
                    gl_px[x, y] = (rr, gg, bb, a)

        # Приглушённая угольно-оранжевая гранж-рамка
        rim_layer = Image.new("RGBA", (size, size), (255, 85, 0, 0))
        rim_layer.putalpha(rim_alpha)

        # Лёгкое внутреннее оранжевое свечение центрального знака
        glow_alpha = center_alpha.filter(ImageFilter.GaussianBlur(radius=max(2, round(size * 0.028))))
        glow_px = glow_alpha.load()
        for y in range(size):
            for x in range(size):
                glow_px[x, y] = int(glow_px[x, y] * 0.38)
        glow_alpha = ImageChops.darker(glow_alpha, mask_round)
        glow_layer = Image.new("RGBA", (size, size), (255, 95, 18, 0))
        glow_layer.putalpha(glow_alpha)

        base = Image.alpha_composite(base, rim_layer)
        base = Image.alpha_composite(base, glow_layer)
        base = Image.alpha_composite(base, glyph_layer)

    # 3. Аккуратная тонкая рамка по краю плитки
    border_draw = ImageDraw.Draw(base)
    border_draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=radius,
        outline=(52, 60, 82, 230),
        width=max(1, round(size * 0.015)),
    )
    return base


def main() -> None:
    master = _build_master_icon(512)

    out_ico = APP_ROOT / "icon.ico"
    master.save(
        out_ico,
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    out_logo = APP_ROOT / "logo.png"
    master.resize((128, 128), Image.Resampling.LANCZOS).save(out_logo, format="PNG")

    EXT_ICONS.mkdir(parents=True, exist_ok=True)
    for px in (48, 96, 128):
        master.resize((px, px), Image.Resampling.LANCZOS).save(EXT_ICONS / f"icon-{px}.png", format="PNG")

    print(f"Иконка и логотип сохранены: {out_ico}, {out_logo}, {EXT_ICONS}")


if __name__ == "__main__":
    main()
