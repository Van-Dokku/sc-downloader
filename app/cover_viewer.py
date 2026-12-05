"""
cover_viewer.py — полноэкранный просмотр обложки трека в стиле Spotify (лайтбокс).

Как работает:
  • поверх окна приложения кладётся один tk.Canvas, на котором рисуется затемнённый «снимок»
    текущего интерфейса (плавное затемнение за ~120 мс) и крупная обложка по центру с мягкой тенью;
  • под обложкой — кнопка-надпись «Закрыть»;
  • закрытие: клик вне обложки, клик по «Закрыть» или клавиша Esc (с плавным обратным затуханием);
  • при изменении размера окна обложка перецентрируется без повторного снимка экрана.

Если снимок экрана недоступен (например, окно перекрыто или сеанс без рабочего стола),
используется однотонный тёмный фон — функциональность остаётся полной.
"""
from io import BytesIO
import tkinter as tk
from typing import Callable

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageTk

try:
    from PIL import ImageGrab
except Exception:  # pragma: no cover - на Windows ImageGrab всегда есть
    ImageGrab = None

_FALLBACK_BG = (11, 13, 19)
_DIM_BRIGHTNESS = 0.2          # насколько затемняется интерфейс под обложкой (как в Spotify)
_FADE_IN_FRAMES = 7
_FADE_OUT_FRAMES = 5
_FRAME_MS = 15


def load_cover_pil(cover_bytes: bytes | None, fallback: Image.Image | None = None) -> Image.Image | None:
    """Декодирует вшитую обложку в полном разрешении; при ошибке возвращает запасную картинку."""
    if cover_bytes:
        try:
            return Image.open(BytesIO(cover_bytes)).convert("RGBA")
        except Exception:
            pass
    return fallback.convert("RGBA") if fallback is not None else None


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


class CoverLightbox:
    """Оверлей просмотра обложки поверх главного окна. Создаётся по клику и уничтожается при закрытии."""

    def __init__(
        self,
        root: tk.Misc,
        cover: Image.Image,
        *,
        close_text: str = "Закрыть",
        on_closed: Callable[[], None] | None = None,
    ) -> None:
        self.root = root
        self._src = cover.convert("RGBA")
        self._close_text = close_text
        self._on_closed = on_closed
        self._closing = False
        self._alive = True
        self._anim_after: str | None = None
        self._photo: ImageTk.PhotoImage | None = None

        root.update_idletasks()
        self._w = max(200, int(root.winfo_width()))
        self._h = max(200, int(root.winfo_height()))

        self._orig_bg = self._grab_window_snapshot()
        self._dark_bg = ImageEnhance.Brightness(self._orig_bg).enhance(_DIM_BRIGHTNESS)
        self._prepare_cover_layers()

        self.canvas = tk.Canvas(root, highlightthickness=0, bd=0, bg="#050608", cursor="arrow")
        try:
            self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
            # У tk.Canvas метод lift() перекрыт подъёмом элементов холста — поднимаем само окно виджета
            tk.Misc.tkraise(self.canvas)
            self._img_item = self.canvas.create_image(0, 0, anchor="nw")
            self._text_item = self.canvas.create_text(
                0, 0,
                text=close_text,
                fill="#ffffff",
                font=("Segoe UI", 11, "bold"),
                state="hidden",
            )

            self.canvas.bind("<ButtonRelease-1>", self._on_click)
            self.canvas.bind("<Escape>", lambda _e: self.close())
            self.canvas.bind("<Configure>", self._on_resize)
            self.canvas.tag_bind(self._text_item, "<Enter>", self._on_text_enter)
            self.canvas.tag_bind(self._text_item, "<Leave>", self._on_text_leave)
            self.canvas.focus_set()

            self._run_fade(fade_in=True)
        except Exception:
            # Никогда не оставляем «зависший» оверлей поверх интерфейса
            self._alive = False
            try:
                self.canvas.destroy()
            except tk.TclError:
                pass
            raise

    # ───────────────────────────────────────────────────────────── подготовка изображений
    def _grab_window_snapshot(self) -> Image.Image:
        """Снимок клиентской области окна (для эффекта затемнения интерфейса под обложкой)."""
        if ImageGrab is not None:
            try:
                rx, ry = int(self.root.winfo_rootx()), int(self.root.winfo_rooty())
                shot = ImageGrab.grab(bbox=(rx, ry, rx + self._w, ry + self._h), all_screens=True)
                shot = shot.convert("RGB")
                if shot.size != (self._w, self._h):
                    shot = shot.resize((self._w, self._h), Image.Resampling.BILINEAR)
                return shot
            except Exception:
                pass
        return Image.new("RGB", (self._w, self._h), _FALLBACK_BG)

    def _cover_side(self) -> int:
        # Как в Spotify: крупный квадрат ~2/3 высоты окна, с запасом по ширине и снизу под «Закрыть»
        return max(160, int(min(self._h * 0.68, self._w * 0.62, 960)))

    def _prepare_cover_layers(self) -> None:
        side = self._cover_side()
        self._side = side
        fitted = ImageOps.fit(self._src, (side, side), method=Image.Resampling.LANCZOS)

        radius = max(4, side // 90)
        mask = Image.new("L", (side, side), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, side - 1, side - 1), radius=radius, fill=255)
        if fitted.mode == "RGBA":
            mask = Image.composite(fitted.getchannel("A"), Image.new("L", (side, side), 0), mask)
        fitted.putalpha(mask)
        self._cover_rgba = fitted

        pad = 44
        shadow = Image.new("RGBA", (side + pad * 2, side + pad * 2), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle(
            (pad, pad + 10, pad + side, pad + side + 10), radius=radius + 6, fill=(0, 0, 0, 190)
        )
        self._shadow = shadow.filter(ImageFilter.GaussianBlur(18))
        self._shadow_pad = pad

    def _cover_rect(self) -> tuple[int, int, int, int]:
        side = self._side
        x0 = (self._w - side) // 2
        y0 = max(12, (self._h - side) // 2 - 18)
        return x0, y0, x0 + side, y0 + side

    def _compose_frame(self, t: float) -> Image.Image:
        """Кадр анимации: смешивание исходного и затемнённого фона + обложка с лёгким «наездом» масштаба."""
        if t >= 1.0:
            frame = self._dark_bg.copy()
        else:
            frame = Image.blend(self._orig_bg, self._dark_bg, t)

        x0, y0, x1, y1 = self._cover_rect()
        cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
        scale = 0.93 + 0.07 * t
        if t >= 1.0:
            cov = self._cover_rgba
            shd = self._shadow
        else:
            cs = max(16, int(self._side * scale))
            cov = self._cover_rgba.resize((cs, cs), Image.Resampling.BILINEAR)
            ss = max(16, int(self._shadow.width * scale))
            shd = self._shadow.resize((ss, ss), Image.Resampling.BILINEAR)
            if t < 1.0:
                # Плавное проявление: тень и обложка набирают непрозрачность вместе с затемнением
                alpha_k = max(0.0, min(1.0, t * 1.4))
                cov = cov.copy()
                cov.putalpha(cov.getchannel("A").point(lambda a, k=alpha_k: int(a * k)))
                shd = shd.copy()
                shd.putalpha(shd.getchannel("A").point(lambda a, k=alpha_k: int(a * k)))

        frame.paste(shd, (cx - shd.width // 2, cy - shd.height // 2 + 4), shd)
        frame.paste(cov, (cx - cov.width // 2, cy - cov.height // 2), cov)
        return frame

    def _show_frame(self, t: float) -> None:
        img = self._compose_frame(t)
        self._photo = ImageTk.PhotoImage(img)
        self.canvas.itemconfigure(self._img_item, image=self._photo)

    def _place_close_text(self, visible: bool) -> None:
        _x0, _y0, _x1, y1 = self._cover_rect()
        ty = min(self._h - 16, y1 + 30)
        self.canvas.coords(self._text_item, self._w // 2, ty)
        self.canvas.itemconfigure(self._text_item, state="normal" if visible else "hidden")
        self.canvas.tag_raise(self._text_item)

    # ───────────────────────────────────────────────────────────── анимация
    def _cancel_anim(self) -> None:
        if self._anim_after is not None:
            try:
                self.root.after_cancel(self._anim_after)
            except tk.TclError:
                pass
            self._anim_after = None

    def _run_fade(self, *, fade_in: bool) -> None:
        self._cancel_anim()
        total = _FADE_IN_FRAMES if fade_in else _FADE_OUT_FRAMES
        st = {"i": 0}

        def _tick() -> None:
            self._anim_after = None
            if not self._alive:
                return
            st["i"] += 1
            k = _ease_out_cubic(st["i"] / total)
            t = k if fade_in else 1.0 - k
            try:
                self._show_frame(t)
                if fade_in and st["i"] == total:
                    self._place_close_text(True)
            except tk.TclError:
                self._destroy()
                return
            if st["i"] < total:
                try:
                    self._anim_after = self.root.after(_FRAME_MS, _tick)
                except tk.TclError:
                    self._destroy()
            elif not fade_in:
                self._destroy()

        if not fade_in:
            self._place_close_text(False)
        _tick()

    # ───────────────────────────────────────────────────────────── события
    def _on_text_enter(self, _e=None) -> None:
        self.canvas.itemconfigure(self._text_item, font=("Segoe UI", 11, "bold underline"))
        self.canvas.configure(cursor="hand2")

    def _on_text_leave(self, _e=None) -> None:
        self.canvas.itemconfigure(self._text_item, font=("Segoe UI", 11, "bold"))
        self.canvas.configure(cursor="arrow")

    def _on_click(self, e) -> None:
        x0, y0, x1, y1 = self._cover_rect()
        # Клик по самой обложке ничего не делает (как в Spotify), клик вне её или по «Закрыть» — закрывает
        if x0 <= e.x <= x1 and y0 <= e.y <= y1:
            return
        self.close()

    def _on_resize(self, e) -> None:
        nw, nh = max(200, int(e.width)), max(200, int(e.height))
        if (nw, nh) == (self._w, self._h) or self._closing:
            return
        self._w, self._h = nw, nh
        # Новый снимок сделать нельзя (оверлей уже перекрывает окно) — растягиваем затемнённый фон
        self._dark_bg = self._dark_bg.resize((nw, nh), Image.Resampling.BILINEAR)
        self._orig_bg = self._orig_bg.resize((nw, nh), Image.Resampling.BILINEAR)
        self._prepare_cover_layers()
        self._cancel_anim()
        try:
            self._show_frame(1.0)
            self._place_close_text(True)
        except tk.TclError:
            pass

    # ───────────────────────────────────────────────────────────── закрытие
    @property
    def is_open(self) -> bool:
        return self._alive and not self._closing

    def close(self, instant: bool = False) -> None:
        if self._closing or not self._alive:
            return
        self._closing = True
        if instant:
            self._destroy()
        else:
            self._run_fade(fade_in=False)

    def _destroy(self) -> None:
        if not self._alive:
            return
        self._alive = False
        self._cancel_anim()
        try:
            self.canvas.destroy()
        except tk.TclError:
            pass
        self._photo = None
        if self._on_closed is not None:
            try:
                self._on_closed()
            except Exception:
                pass
