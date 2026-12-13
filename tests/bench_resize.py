"""
Воспроизводимый бенчмарк производительности ресайза главного окна (R3).

Скрипт изолирует пользовательские данные (%APPDATA%) во временной директории,
отключает запуск локального HTTP-моста и сетевую проверку обновлений,
прогревает окно приложения и выполняет 2 полных цикла изменения размеров
(14 шагов: сужение до 1050x680 и расширение обратно до 1280x800).

Использование:
    python tests/bench_resize.py
    python tests/bench_resize.py --output path/to/result.json
"""
from __future__ import annotations

import argparse
import gc
import json
import os
from pathlib import Path
import shutil
import statistics
import sys
import tempfile
import threading
import time

# Программно-воспроизводимая серия из 2 циклов по 7 шагов (итого 14 шагов)
RESIZE_CYCLE: list[tuple[int, int]] = [
    (1220, 770),
    (1160, 740),
    (1100, 710),
    (1050, 680),
    (1120, 720),
    (1200, 760),
    (1280, 800),
]
RESIZE_SEQUENCE: list[tuple[int, int]] = RESIZE_CYCLE * 2


def _percentile(sorted_values: list[float], pct: float) -> float:
    """Вычисляет перцентиль методом линейной интерполяции по отсортированному списку."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = (pct / 100.0) * (len(sorted_values) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return float(sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac)


def run_benchmark(timeout_s: float = 30.0, warmup_ms: int = 250) -> dict:
    """Запускает изолированный экземпляр App и замеряет серию из 14 шагов ресайза."""
    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    tmp_appdata = tempfile.mkdtemp(prefix="sc_dl_bench_")
    prev_appdata = os.environ.get("APPDATA")
    os.environ["APPDATA"] = tmp_appdata

    watchdog = threading.Timer(timeout_s, lambda: os._exit(2))
    watchdog.daemon = True
    watchdog.start()

    app = None
    try:
        # Импортируем модули приложения строго после переопределения %APPDATA%
        from app import config
        from app.bridge import BridgeServer
        from app.ui import App

        # Отключаем сетевую проверку обновлений и бинд порта 17891
        BridgeServer.start = lambda self: False
        App.check_updates_async = lambda self, manual=False: None

        app = App()
        app.geometry("1280x800+40+30")
        app.update_idletasks()
        app.update()

        # Прогрев окна: даём отработать отложенным стартовым колбэкам (вкл. 90 мс стили)
        warmup_deadline = time.perf_counter() + max(0.05, warmup_ms / 1000.0)
        while time.perf_counter() < warmup_deadline:
            app.update()
            time.sleep(0.015)

        # Фиксируем стартовый размер 1280x800 перед началом замера
        app.geometry("1280x800")
        app.update()

        steps: list[dict] = []
        durations: list[float] = []
        for idx, (w, h) in enumerate(RESIZE_SEQUENCE, start=1):
            t0 = time.perf_counter()
            app.geometry(f"{w}x{h}")
            app.update()
            dt_ms = (time.perf_counter() - t0) * 1000.0
            durations.append(dt_ms)
            steps.append(
                {
                    "step": idx,
                    "cycle": 1 if idx <= len(RESIZE_CYCLE) else 2,
                    "width": w,
                    "height": h,
                    "duration_ms": round(dt_ms, 3),
                }
            )

        # Короткая докрутка цикла событий после завершения серии ресайзов
        settle_deadline = time.perf_counter() + 0.16
        while time.perf_counter() < settle_deadline:
            app.update()
            time.sleep(0.015)

        sorted_d = sorted(durations)
        summary = {
            "app_version": config.APP_VERSION,
            "platform": sys.platform,
            "python_version": sys.version.split()[0],
            "step_count": len(durations),
            "cycles": 2,
            "mean_ms": round(statistics.mean(durations), 3),
            "median_ms": round(statistics.median(durations), 3),
            "p95_ms": round(_percentile(sorted_d, 95.0), 3),
            "min_ms": round(min(durations), 3),
            "max_ms": round(max(durations), 3),
            "total_ms": round(sum(durations), 3),
            "steps": steps,
        }
        return summary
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


def _print_summary(result: dict) -> None:
    """Печатает таблицу шагов и агрегированные метрики в stdout."""
    print(f"=== Resize Benchmark R3 (v{result['app_version']}, steps={result['step_count']}) ===")
    for s in result["steps"]:
        print(
            f"  Step {s['step']:02d} (cycle {s['cycle']}): "
            f"{s['width']}x{s['height']} -> {s['duration_ms']:.2f} ms"
        )
    print(
        "Summary: "
        f"mean={result['mean_ms']:.2f} ms | "
        f"median={result['median_ms']:.2f} ms | "
        f"p95={result['p95_ms']:.2f} ms | "
        f"min={result['min_ms']:.2f} ms | "
        f"max={result['max_ms']:.2f} ms | "
        f"total={result['total_ms']:.2f} ms"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Бенчмарк производительности ресайза окна SC Downloader (R3)")
    parser.add_argument("--output", type=Path, default=None, help="Путь для сохранения JSON-отчёта")
    parser.add_argument("--timeout", type=float, default=30.0, help="Таймаут watchdog-предохранителя в секундах")
    parser.add_argument("--warmup-ms", type=int, default=250, help="Длительность прогрева окна перед замером (мс)")
    args = parser.parse_args()

    result = run_benchmark(timeout_s=args.timeout, warmup_ms=args.warmup_ms)
    _print_summary(result)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Saved JSON: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
