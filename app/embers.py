"""
embers.py — тёплый прогресс-бар с деликатным эффектом «искорок от костра» для CustomTkinter.

Оптимизирован для плавного изменения размера окна:
  • В состоянии покоя (value == 0) не запускает лишних таймеров;
  • При перерисовке/ресайзе не уничтожает весь Canvas через delete("all"), а обновляет
    координаты полосы и наконечника через coords(), коалесцируя события <Configure> (60 FPS).
"""
import math
import random
import tkinter as tk

import customtkinter as ctk

_PALETTE = ("#ffe2a8", "#ffae47", "#ff7a1f", "#ff5500", "#b83a08", "#572112")


class EmberProgressBar(ctk.CTkFrame):
    """Полоса прогресса с мягкой анимацией тёплых искр на Canvas."""

    def __init__(self, master, bg_color: str = "#161922", track_color: str = "#232838", accent_color: str = "#ff5500"):
        super().__init__(master, fg_color=bg_color, height=28)
        self._bg_color = bg_color
        self._track_color = track_color
        self._accent_color = accent_color
        self._value = 0.0
        self._particles: list[dict] = []
        self._after_id: str | None = None
        self._resize_after: str | None = None
        self._tick_counter = 0

        self.canvas = tk.Canvas(
            self,
            height=28,
            bg=bg_color,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill="both", expand=True)

        # Постоянные примитивы шкалы (переиспользуются без delete('all'))
        self._track_id = self.canvas.create_rectangle(2, 21, 10, 26, fill=self._track_color, outline="")
        self._fill_id = self.canvas.create_rectangle(2, 21, 2, 26, fill=self._accent_color, outline="", state="hidden")
        self._tip_id = self.canvas.create_rectangle(2, 21, 2, 26, fill="#ff8533", outline="", state="hidden")

        self.canvas.bind("<Configure>", self._on_configure)

    def _on_configure(self, _e=None) -> None:
        if self._resize_after is not None:
            return
        self._resize_after = self.after(16, self._flush_resize)

    def _flush_resize(self) -> None:
        self._resize_after = None
        self._redraw_bar()

    def set(self, value: float) -> None:
        """Устанавливает долю прогресса [0.0..1.0]."""
        prev = self._value
        self._value = max(0.0, min(1.0, float(value)))
        if 0.0 < self._value < 1.0 and abs(self._value - prev) > 0.005:
            self._spawn_from_tip(random.randint(1, 2), spread_y=0.9)
        self._redraw_bar()
        if (0.0 < self._value < 1.0 or self._particles) and self._after_id is None:
            self._schedule_tick()

    def burst(self) -> None:
        """Деликатный всплеск искорок вдоль всей шкалы при завершении скачивания."""
        w = max(120, self.canvas.winfo_width() or 600)
        count = random.randint(14, 18)
        for _ in range(count):
            px = random.uniform(12.0, max(24.0, w - 12.0))
            self._add_particle(
                x=px,
                y=23.0,
                vx=random.uniform(-1.35, 1.35),
                vy=random.uniform(-2.1, -0.7),
                life=random.randint(18, 32),
                radius=random.uniform(1.4, 2.8),
            )
        self._redraw_particles()
        if self._after_id is None:
            self._schedule_tick()

    def stop(self) -> None:
        """Останавливает цикл анимации при закрытии окна."""
        for aid_attr in ("_after_id", "_resize_after"):
            aid = getattr(self, aid_attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except tk.TclError:
                    pass
                setattr(self, aid_attr, None)
        for p in self._particles:
            try:
                self.canvas.delete(p["cid"])
            except tk.TclError:
                pass
        self._particles.clear()

    def _add_particle(self, x: float, y: float, vx: float, vy: float, life: int, radius: float) -> None:
        if len(self._particles) >= 48:
            old = self._particles.pop(0)
            try:
                self.canvas.delete(old["cid"])
            except tk.TclError:
                pass
        cid = self.canvas.create_oval(
            x - radius,
            y - radius,
            x + radius,
            y + radius,
            fill=_PALETTE[0],
            outline="",
        )
        self._particles.append({
            "cid": cid,
            "x": x,
            "y": y,
            "vx": vx,
            "vy": vy,
            "age": 0,
            "life": life,
            "r": radius,
            "phase": random.uniform(0.0, math.tau),
        })

    def _spawn_from_tip(self, count: int, spread_y: float = 1.0) -> None:
        w = max(100, self.canvas.winfo_width() or 600)
        tip_x = max(8.0, min(w - 6.0, (w - 4) * self._value + 2))
        for _ in range(count):
            offset_x = random.uniform(-min(36.0, tip_x * 0.35), 3.0)
            self._add_particle(
                x=max(4.0, tip_x + offset_x),
                y=random.uniform(21.5, 25.0),
                vx=random.uniform(-0.85, 0.95),
                vy=random.uniform(-1.55, -0.55) * spread_y,
                life=random.randint(14, 26),
                radius=random.uniform(1.2, 2.5),
            )

    def _schedule_tick(self) -> None:
        self._after_id = self.after(34, self._tick)

    def _tick(self) -> None:
        self._after_id = None
        self._tick_counter += 1

        if 0.0 < self._value < 1.0 and self._tick_counter % random.randint(3, 5) == 0:
            self._spawn_from_tip(1)

        alive = []
        for p in self._particles:
            p["age"] += 1
            if p["age"] >= p["life"]:
                try:
                    self.canvas.delete(p["cid"])
                except tk.TclError:
                    pass
                continue
            p["phase"] += 0.25
            p["x"] += p["vx"] + math.sin(p["phase"]) * 0.25
            p["y"] += p["vy"]
            p["vx"] *= 0.97
            p["vy"] -= 0.015  # лёгкая тяга тепла вверх
            if p["y"] >= 1.0:
                alive.append(p)
            else:
                try:
                    self.canvas.delete(p["cid"])
                except tk.TclError:
                    pass
        self._particles = alive

        self._redraw_bar()
        self._redraw_particles()
        if self._particles or (0.0 < self._value < 1.0):
            self._schedule_tick()

    def _redraw_bar(self) -> None:
        c = self.canvas
        w = c.winfo_width()
        if w <= 4:
            return
        bar_y0, bar_y1 = 21, 26
        c.coords(self._track_id, 2, bar_y0, w - 2, bar_y1)
        if self._value > 0.0:
            fill_x = max(6, int(round(2 + (w - 4) * self._value)))
            tip_start = max(2, fill_x - 14)
            c.coords(self._fill_id, 2, bar_y0, fill_x, bar_y1)
            c.coords(self._tip_id, tip_start, bar_y0, fill_x, bar_y1)
            c.itemconfig(self._fill_id, state="normal")
            c.itemconfig(self._tip_id, state="normal")
        else:
            c.itemconfig(self._fill_id, state="hidden")
            c.itemconfig(self._tip_id, state="hidden")

    def _redraw_particles(self) -> None:
        c = self.canvas
        for p in self._particles:
            ratio = p["age"] / max(1, p["life"])
            idx = min(len(_PALETTE) - 1, int(ratio * len(_PALETTE)))
            color = _PALETTE[idx]
            r = max(0.8, p["r"] * (1.0 - 0.45 * ratio))
            c.coords(p["cid"], p["x"] - r, p["y"] - r, p["x"] + r, p["y"] + r)
            c.itemconfig(p["cid"], fill=color)
