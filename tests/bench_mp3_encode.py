"""
bench_mp3_encode.py — воспроизводимый бенчмарк кодирования MP3 320 kbps (R4).

Генерирует детерминированный 60-секундный стерео 44100 Hz аудиосигнал в %TEMP%
(fixture_60s.wav и fixture_60s.m4a), измеряет скорость кодирования в трёх контурах:
  1) Desktop (sc-downloader: FFmpeg libmp3lame 320k + audio_analysis.analyze_bpm_and_key)
     + замер кандидатов -compression_level 0..7;
  2) Chrome WASM (реальный chrome-extension/extension/mp3_worker.js в headless Chrome);
  3) Firefox WASM (текущий алгоритм background.js в режиме baseline или
     firefox-extension/mp3_worker.js в режиме after в headless Firefox).

Все выходные MP3 проверяются через mutagen и ffmpeg на соответствие:
MPEG-1 Layer 3, 320 kbps CBR, 44100 Hz, stereo, длительность ~60s, ID3v2.3 теги.

Использование:
  python bench_mp3_encode.py --mode baseline --out BASELINE_MP3_BENCH.json
  python bench_mp3_encode.py --mode after --out AFTER_MP3_BENCH.json
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import http.server
import json
import os
import pathlib
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

# Добавляем корень sc-downloader в sys.path для импорта app.*
SCRIPT_PATH = pathlib.Path(__file__).resolve()
SC_DOWNLOADER_DIR = SCRIPT_PATH.parent.parent
WORKSPACE_ROOT = SC_DOWNLOADER_DIR.parent
if str(SC_DOWNLOADER_DIR) not in sys.path:
    sys.path.insert(0, str(SC_DOWNLOADER_DIR))

from mutagen.id3 import APIC, ID3, TPE1, TIT2  # noqa: E402
from mutagen.mp3 import BitrateMode, MP3  # noqa: E402

from app import audio_analysis  # noqa: E402

try:
    from app import downloader as app_downloader  # noqa: E402
except Exception:
    app_downloader = None

FFMPEG_EXE = SC_DOWNLOADER_DIR / "bin" / "ffmpeg.exe"
CHROME_EXT_DIR = WORKSPACE_ROOT / "chrome-extension" / "extension"
FIREFOX_EXT_DIR = WORKSPACE_ROOT / "firefox-extension"

_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Детерминированный 1x1 валидный PNG (для проверки APIC-обложки в ID3v2.3)
TEST_COVER_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAADklEQVR4nGNgGAWjAAQAAQAA"
    "AAH/xQAAAABJRU5ErkJggg=="
)
# Корректный 8x8 PNG в base64 (генерируется детерминированно на лету ниже, если нужно)


def _make_test_png_bytes() -> bytes:
    """Создаёт минимальный валидный 8x8 RGB PNG без внешних зависимостей."""
    import zlib

    width, height = 8, 8
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter type 0
        for x in range(width):
            raw.extend((255, (x * 32) & 0xFF, (y * 32) & 0xFF))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), 9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


def _find_browser_exe(candidates: list[str]) -> str | None:
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def find_chrome_exe() -> str | None:
    return _find_browser_exe([
        os.path.join(os.environ.get("ProgramFiles", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LocalAppData", ""), "Google", "Chrome", "Application", "chrome.exe"),
        shutil.which("chrome") or "",
    ])


def find_firefox_exe() -> str | None:
    return _find_browser_exe([
        os.path.join(os.environ.get("ProgramFiles", ""), "Mozilla Firefox", "firefox.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Mozilla Firefox", "firefox.exe"),
        os.path.join(os.environ.get("LocalAppData", ""), "Mozilla Firefox", "firefox.exe"),
        shutil.which("firefox") or "",
    ])


def generate_fixtures(temp_dir: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """
    Детерминированно генерирует 60-секундный стерео 44100 Hz тестовый сигнал:
      - fixture_60s.wav (pcm_s16le, 44100 Hz, 2ch)
      - fixture_60s.m4a (aac 160 kbps, 44100 Hz, 2ch)
    """
    if not FFMPEG_EXE.is_file():
        raise FileNotFoundError(f"FFmpeg не найден: {FFMPEG_EXE}")

    wav_path = temp_dir / "fixture_60s.wav"
    m4a_path = temp_dir / "fixture_60s.m4a"

    # Музыкально-подобный синтез: ритмическая бочка 128 BPM + минорный аккорд Am с модуляцией
    expr_l = (
        "0.35*exp(-16*mod(t,0.46875))*sin(2*PI*55*t)"
        "+0.18*sin(2*PI*110*t)+0.14*sin(2*PI*220*t)"
        "+0.12*sin(2*PI*261.6256*t)+0.10*sin(2*PI*329.6276*t)"
        "+0.06*sin(2*PI*440*t*(1+0.002*sin(2*PI*0.5*t)))"
    )
    expr_r = (
        "0.35*exp(-16*mod(t,0.46875))*sin(2*PI*55*t)"
        "+0.18*sin(2*PI*110*t)+0.14*sin(2*PI*220*t+0.4)"
        "+0.12*sin(2*PI*261.6256*t+0.7)+0.10*sin(2*PI*329.6276*t+1.1)"
        "+0.06*sin(2*PI*391.9954*t*(1+0.002*cos(2*PI*0.5*t)))"
    )
    filter_expr = f"aevalsrc=exprs='{expr_l}|{expr_r}':s=44100:d=60"

    subprocess.run(
        [
            str(FFMPEG_EXE),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            filter_expr,
            "-ar",
            "44100",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(wav_path),
        ],
        check=True,
        creationflags=_NO_WIN,
    )

    subprocess.run(
        [
            str(FFMPEG_EXE),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(wav_path),
            "-vn",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(m4a_path),
        ],
        check=True,
        creationflags=_NO_WIN,
    )

    return wav_path, m4a_path


def validate_mp3_file(
    mp3_path: pathlib.Path,
    *,
    expect_id3: bool = True,
    expected_duration_s: float = 60.0,
) -> dict:
    """Проверяет MP3 через mutagen и ffmpeg decode check."""
    if not mp3_path.is_file():
        raise AssertionError(f"MP3 файл не создан: {mp3_path}")

    audio = MP3(str(mp3_path))
    info = audio.info
    version = getattr(info, "version", None)
    layer = getattr(info, "layer", None)
    bitrate = int(getattr(info, "bitrate", 0) or 0)
    sample_rate = int(getattr(info, "sample_rate", 0) or 0)
    channels = int(getattr(info, "channels", 0) or 0)
    length = float(getattr(info, "length", 0.0) or 0.0)
    bitrate_mode = getattr(info, "bitrate_mode", None)
    bitrate_mode_name = getattr(bitrate_mode, "name", str(bitrate_mode))

    # Проверка отсутствия VBR/XING и реального CBR 320 kbps
    is_cbr = bitrate_mode == BitrateMode.CBR or (
        bitrate == 320000 and bitrate_mode != BitrateMode.VBR
    )
    if version != 1 or layer != 3:
        raise AssertionError(f"Неверный формат MPEG: version={version}, layer={layer}")
    if bitrate != 320000:
        raise AssertionError(f"Ожидался битрейт 320000, получено {bitrate}")
    if not is_cbr:
        raise AssertionError(f"Ожидался CBR, получено bitrate_mode={bitrate_mode_name}")
    if sample_rate != 44100:
        raise AssertionError(f"Ожидался sample_rate 44100, получено {sample_rate}")
    if channels != 2:
        raise AssertionError(f"Ожидалось 2 канала, получено {channels}")
    if abs(length - expected_duration_s) > 0.6:
        raise AssertionError(f"Неожиданная длительность MP3: {length:.3f}s")

    id3_info = {"present": False, "version": None, "frames": []}
    if expect_id3:
        tags = ID3(str(mp3_path))
        id3_info["present"] = True
        id3_info["version"] = ".".join(str(x) for x in tags.version)
        id3_info["frames"] = sorted(set(tags.keys()))
        if tags.version[:2] != (2, 3):
            raise AssertionError(f"Ожидался ID3v2.3, получено {tags.version}")
        if "TIT2" not in tags or "TPE1" not in tags or not any(k.startswith("APIC") for k in tags.keys()):
            raise AssertionError(f"Отсутствуют обязательные ID3-фреймы TIT2/TPE1/APIC: {list(tags.keys())}")

    # Полная проверка декодирования без ошибок через FFmpeg
    dec = subprocess.run(
        [
            str(FFMPEG_EXE),
            "-v",
            "error",
            "-i",
            str(mp3_path),
            "-f",
            "null",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=_NO_WIN,
        check=False,
    )
    if dec.returncode != 0 or dec.stderr.strip():
        raise AssertionError(
            f"FFmpeg обнаружил ошибки в {mp3_path.name}: {dec.stderr.decode(errors='replace')}"
        )

    return {
        "valid": True,
        "size_bytes": mp3_path.stat().st_size,
        "mpeg_version": version,
        "layer": layer,
        "bitrate": bitrate,
        "bitrate_mode": bitrate_mode_name,
        "sample_rate": sample_rate,
        "channels": channels,
        "duration_s": round(length, 3),
        "id3": id3_info,
    }


def _stats_ms(samples: list[float]) -> dict:
    return {
        "runs_ms": [round(x, 2) for x in samples],
        "median_ms": round(statistics.median(samples), 2),
        "mean_ms": round(statistics.mean(samples), 2),
        "min_ms": round(min(samples), 2),
        "max_ms": round(max(samples), 2),
    }


def _write_test_id3_v23(mp3_path: pathlib.Path, png_bytes: bytes) -> None:
    tags = ID3()
    tags.add(TIT2(encoding=1, text="Bench Test Track"))
    tags.add(TPE1(encoding=1, text="Bench Artist"))
    tags.add(APIC(encoding=0, mime="image/png", type=3, desc="", data=png_bytes))
    tags.save(str(mp3_path), v2_version=3)


# ────────────────────────────────────────────────────────────────────────────
#  1. DESKTOP BENCHMARK (sc-downloader)
# ────────────────────────────────────────────────────────────────────────────

def run_desktop_benchmark(
    m4a_path: pathlib.Path,
    temp_dir: pathlib.Path,
    mode: str,
    png_bytes: bytes,
) -> dict:
    encode_runs: list[float] = []
    plus_runs: list[float] = []
    last_analysis = {}
    last_mp3 = temp_dir / "desktop_out.mp3"

    # Смотрим, есть ли оптимизированная функция single-pass в проекте для режима after
    single_pass_fn = None
    if mode == "after" and app_downloader is not None:
        for attr in ("encode_mp3_and_analyze_single_pass", "_encode_mp3_and_analyze_single_pass"):
            fn = getattr(app_downloader, attr, None)
            if callable(fn):
                single_pass_fn = fn
                break

    if mode == "after" and single_pass_fn is not None:
        implementation_name = f"single_pass:{single_pass_fn.__name__}"
        # Прогрев и 3 замеренных прогона для encode_only (с тем же compression_level) и encode_plus_analysis
        comp_level = getattr(app_downloader, "MP3_COMPRESSION_LEVEL", None)
        for idx in range(3):
            out_only = temp_dir / f"desktop_after_only_{idx}.mp3"
            cmd = [
                str(FFMPEG_EXE),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(m4a_path),
                "-vn",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "320k",
            ]
            if comp_level is not None:
                cmd += ["-compression_level", str(comp_level)]
            cmd += ["-f", "mp3", str(out_only)]
            t0 = time.perf_counter()
            subprocess.run(cmd, check=True, creationflags=_NO_WIN)
            encode_runs.append((time.perf_counter() - t0) * 1000.0)

            out_plus = temp_dir / f"desktop_after_plus_{idx}.mp3"
            t1 = time.perf_counter()
            res_info = single_pass_fn(m4a_path, out_plus, duration_hint=60.0)
            plus_runs.append((time.perf_counter() - t1) * 1000.0)
            last_analysis = res_info or {}
            last_mp3 = out_plus
    else:
        implementation_name = (
            "baseline_ffmpeg_plus_separate_analyze"
            if mode == "baseline"
            else "fallback_baseline_ffmpeg_plus_separate_analyze"
        )
        for idx in range(3):
            out_mp3 = temp_dir / f"desktop_{mode}_{idx}.mp3"
            cmd = [
                str(FFMPEG_EXE),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(m4a_path),
                "-vn",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "320k",
                "-f",
                "mp3",
                str(out_mp3),
            ]
            t0 = time.perf_counter()
            subprocess.run(cmd, check=True, creationflags=_NO_WIN)
            t1 = time.perf_counter()
            info = audio_analysis.analyze_bpm_and_key(out_mp3, 60.0)
            t2 = time.perf_counter()

            encode_runs.append((t1 - t0) * 1000.0)
            plus_runs.append((t2 - t0) * 1000.0)
            last_analysis = info
            last_mp3 = out_mp3

    _write_test_id3_v23(last_mp3, png_bytes)
    validation = validate_mp3_file(last_mp3, expect_id3=True, expected_duration_s=60.0)

    # Замер кандидатов -compression_level (0..7) для подбора оптимального на M3
    sweep = {}
    best_level = None
    best_median = float("inf")
    for lvl in range(0, 8):
        lvl_runs: list[float] = []
        lvl_mp3 = temp_dir / f"desktop_lvl_{lvl}.mp3"
        for _ in range(2):
            cmd = [
                str(FFMPEG_EXE),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(m4a_path),
                "-vn",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "320k",
                "-compression_level",
                str(lvl),
                "-f",
                "mp3",
                str(lvl_mp3),
            ]
            t0 = time.perf_counter()
            subprocess.run(cmd, check=True, creationflags=_NO_WIN)
            lvl_runs.append((time.perf_counter() - t0) * 1000.0)
        lvl_val = validate_mp3_file(lvl_mp3, expect_id3=False, expected_duration_s=60.0)
        lvl_stats = _stats_ms(lvl_runs)
        sweep[str(lvl)] = {
            **lvl_stats,
            "bitrate": lvl_val["bitrate"],
            "bitrate_mode": lvl_val["bitrate_mode"],
            "size_bytes": lvl_val["size_bytes"],
        }
        if lvl_stats["median_ms"] < best_median:
            best_median = lvl_stats["median_ms"]
            best_level = lvl

    return {
        "implementation": implementation_name,
        "encode_only_ms": _stats_ms(encode_runs),
        "encode_plus_analysis_ms": _stats_ms(plus_runs),
        "analysis_result": last_analysis,
        "validation": validation,
        "compression_level_sweep": {
            "levels": sweep,
            "recommended_optimal_level": best_level,
            "recommended_median_ms": round(best_median, 2),
        },
    }


# ────────────────────────────────────────────────────────────────────────────
#  2 & 3. BROWSER WASM BENCHMARKS (CHROME & FIREFOX)
# ────────────────────────────────────────────────────────────────────────────

HARNESS_COMMON_JS = r"""
function parseWavStereoF32(arrayBuffer) {
  const view = new DataView(arrayBuffer);
  if (
    view.getUint32(0, false) !== 0x52494646 ||
    view.getUint32(8, false) !== 0x57415645
  ) {
    throw new Error("Invalid WAV header");
  }
  let offset = 12;
  let channels = 2;
  let sampleRate = 44100;
  let bitsPerSample = 16;
  let dataOffset = -1;
  let dataSize = 0;

  while (offset + 8 <= view.byteLength) {
    const id = String.fromCharCode(
      view.getUint8(offset),
      view.getUint8(offset + 1),
      view.getUint8(offset + 2),
      view.getUint8(offset + 3)
    );
    const size = view.getUint32(offset + 4, true);
    if (id === "fmt ") {
      channels = view.getUint16(offset + 10, true);
      sampleRate = view.getUint32(offset + 12, true);
      bitsPerSample = view.getUint16(offset + 22, true);
    } else if (id === "data") {
      dataOffset = offset + 8;
      dataSize = size;
      break;
    }
    offset += 8 + size + (size % 2);
  }
  if (dataOffset < 0 || bitsPerSample !== 16 || channels !== 2) {
    throw new Error(`Unsupported WAV format: ch=${channels}, bits=${bitsPerSample}`);
  }
  const totalSamples = Math.floor(dataSize / 4);
  const left = new Float32Array(totalSamples);
  const right = new Float32Array(totalSamples);
  const pcm = new Int16Array(arrayBuffer, dataOffset, totalSamples * 2);
  const scale = 1.0 / 32768.0;
  for (let i = 0; i < totalSamples; i++) {
    left[i] = pcm[i * 2] * scale;
    right[i] = pcm[i * 2 + 1] * scale;
  }
  return { left, right, channels, sampleRate };
}

function encodeUtf16LeWithBom(text) {
  const str = String(text || "");
  const out = new Uint8Array(2 + str.length * 2);
  out[0] = 0xff;
  out[1] = 0xfe;
  for (let i = 0; i < str.length; i += 1) {
    const code = str.charCodeAt(i);
    out[2 + i * 2] = code & 0xff;
    out[2 + i * 2 + 1] = (code >> 8) & 0xff;
  }
  return out;
}

function encodeAscii(text) {
  const str = String(text || "");
  const out = new Uint8Array(str.length);
  for (let i = 0; i < str.length; i += 1) {
    out[i] = str.charCodeAt(i) & 0x7f;
  }
  return out;
}

function makeId3v23Frame(frameId, payload) {
  const size = payload.length;
  const frame = new Uint8Array(10 + size);
  for (let i = 0; i < 4; i += 1) {
    frame[i] = frameId.charCodeAt(i) & 0xff;
  }
  frame[4] = (size >>> 24) & 0xff;
  frame[5] = (size >>> 16) & 0xff;
  frame[6] = (size >>> 8) & 0xff;
  frame[7] = size & 0xff;
  frame.set(payload, 10);
  return frame;
}

function buildId3v23Tag(title, artist, artworkBytes, artworkMime) {
  const frames = [];
  if (title) {
    const t = encodeUtf16LeWithBom(title);
    const p = new Uint8Array(1 + t.length);
    p[0] = 0x01;
    p.set(t, 1);
    frames.push(makeId3v23Frame("TIT2", p));
  }
  if (artist) {
    const t = encodeUtf16LeWithBom(artist);
    const p = new Uint8Array(1 + t.length);
    p[0] = 0x01;
    p.set(t, 1);
    frames.push(makeId3v23Frame("TPE1", p));
  }
  if (artworkBytes && artworkBytes.length > 0) {
    const m = encodeAscii(artworkMime || "image/png");
    const p = new Uint8Array(1 + m.length + 3 + artworkBytes.length);
    let pos = 0;
    p[pos++] = 0x00;
    p.set(m, pos);
    pos += m.length;
    p[pos++] = 0x00;
    p[pos++] = 0x03;
    p[pos++] = 0x00;
    p.set(artworkBytes, pos);
    frames.push(makeId3v23Frame("APIC", p));
  }
  const bodySize = frames.reduce((s, f) => s + f.length, 0);
  const tag = new Uint8Array(10 + bodySize);
  tag[0] = 0x49; tag[1] = 0x44; tag[2] = 0x33; tag[3] = 0x03;
  tag[6] = (bodySize >>> 21) & 0x7f;
  tag[7] = (bodySize >>> 14) & 0x7f;
  tag[8] = (bodySize >>> 7) & 0x7f;
  tag[9] = bodySize & 0x7f;
  let offset = 10;
  for (const f of frames) {
    tag.set(f, offset);
    offset += f.length;
  }
  return tag;
}
"""


def _build_worker_harness_html(ext_prefix: str, target_name: str, mode: str) -> str:
    return f"""<!doctype html>
<html>
<head><meta charset="utf-8"><title>MP3 Bench {target_name}</title></head>
<body>
<script>
{HARNESS_COMMON_JS}

function runWorkerEncode(worker, wasmUrl, leftSrc, rightSrc, sampleRate, reqId) {{
  return new Promise((resolve, reject) => {{
    const leftCopy = leftSrc.slice();
    const rightCopy = rightSrc.slice();
    const onMessage = (ev) => {{
      const msg = ev.data;
      if (!msg || msg.reqId !== reqId) return;
      if (msg.type === "progress") return;
      if (msg.type === "result") {{
        worker.removeEventListener("message", onMessage);
        worker.removeEventListener("error", onError);
        if (!msg.ok) {{
          reject(new Error(msg.error || msg.code || "Worker failed"));
          return;
        }}
        if (Array.isArray(msg.mp3Buffers)) {{
          resolve(msg.mp3Buffers.map((b) => new Uint8Array(b)));
        }} else if (msg.mp3Buffer) {{
          resolve([new Uint8Array(msg.mp3Buffer)]);
        }} else {{
          reject(new Error("Missing mp3Buffer in worker response"));
        }}
      }}
    }};
    const onError = (err) => {{
      worker.removeEventListener("message", onMessage);
      worker.removeEventListener("error", onError);
      reject(new Error((err && err.message) || "Worker error"));
    }};
    worker.addEventListener("message", onMessage);
    worker.addEventListener("error", onError);
    worker.postMessage(
      {{
        type: "encode",
        reqId,
        jobId: "bench-" + reqId,
        wasmUrl,
        leftBuffer: leftCopy.buffer,
        rightBuffer: rightCopy.buffer,
        channels: 2,
        sampleRate,
        bitrate: 320,
      }},
      [leftCopy.buffer, rightCopy.buffer]
    );
  }});
}}

(async () => {{
  try {{
    const [wavResp, coverResp] = await Promise.all([
      fetch("/fixture_60s.wav"),
      fetch("/cover.png"),
    ]);
    const wavBuf = await wavResp.arrayBuffer();
    const coverBytes = new Uint8Array(await coverResp.arrayBuffer());
    const pcm = parseWavStereoF32(wavBuf);

    const worker = new Worker("/{ext_prefix}/mp3_worker.js");
    const wasmUrl = new URL("/{ext_prefix}/lib/mp3.wasm", location.href).href;

    // 1 прогрев
    await runWorkerEncode(worker, wasmUrl, pcm.left, pcm.right, pcm.sampleRate, 1);

    // 3 замеренных прогона
    const runsMs = [];
    let lastChunks = null;
    for (let i = 0; i < 3; i++) {{
      const t0 = performance.now();
      lastChunks = await runWorkerEncode(worker, wasmUrl, pcm.left, pcm.right, pcm.sampleRate, 10 + i);
      const t1 = performance.now();
      runsMs.push(t1 - t0);
    }}

    const id3 = buildId3v23Tag("Bench Test Track", "Bench Artist", coverBytes, "image/png");
    const mp3Blob = new Blob([id3, ...lastChunks], {{ type: "audio/mpeg" }});
    await fetch("/report-mp3", {{ method: "POST", body: mp3Blob }});
    await fetch("/report-meta", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        ok: true,
        target: "{target_name}",
        mode: "{mode}",
        implementation: "{ext_prefix}/mp3_worker.js",
        sampleRate: pcm.sampleRate,
        samples: pcm.left.length,
        runsMs,
      }}),
    }});
  }} catch (err) {{
    await fetch("/report-meta", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        ok: false,
        target: "{target_name}",
        error: String(err && err.stack || err),
      }}),
    }});
  }}
}})();
</script>
</body>
</html>
"""


def _build_firefox_baseline_harness_html() -> str:
    """Точный алгоритм текущего firefox-extension/background.js (main thread + setTimeout(0) every 16 blocks)."""
    return f"""<!doctype html>
<html>
<head><meta charset="utf-8"><title>MP3 Bench Firefox Baseline</title></head>
<body>
<script src="/ff-ext/lib/WasmMediaEncoder.min.js"></script>
<script>
{HARNESS_COMMON_JS}

const MP3_FRAME_SAMPLES = 1152;
const MP3_BITRATE_KBPS = 320;
let wasmMp3ModulePromise = null;

function getWasmMp3Module() {{
  if (!wasmMp3ModulePromise) {{
    wasmMp3ModulePromise = (async () => {{
      const lib = globalThis.WasmMediaEncoder;
      const resp = await fetch("/ff-ext/lib/mp3.wasm");
      if (!resp.ok) throw new Error("WASM HTTP " + resp.status);
      return WebAssembly.compile(await resp.arrayBuffer());
    }})();
  }}
  return wasmMp3ModulePromise;
}}

async function encodeWithWasmBaseline(left, right, channels, sampleRate) {{
  const wasmModule = await getWasmMp3Module();
  const encoder = await globalThis.WasmMediaEncoder.createEncoder("audio/mpeg", wasmModule);
  encoder.configure({{ sampleRate, channels, bitrate: MP3_BITRATE_KBPS }});

  const chunks = [];
  const block = MP3_FRAME_SAMPLES * 32;
  let blockCount = 0;
  for (let i = 0; i < left.length; i += block) {{
    const l = left.subarray(i, i + block);
    const out = encoder.encode(channels === 2 ? [l, right.subarray(i, i + block)] : [l]);
    if (out.length > 0) {{
      chunks.push(out.slice());
    }}
    blockCount += 1;
    if (blockCount % 16 === 0) {{
      await new Promise((r) => setTimeout(r, 0));
    }}
  }}
  const tail = encoder.finalize();
  if (tail.length > 0) {{
    chunks.push(tail.slice());
  }}
  return chunks;
}}

(async () => {{
  try {{
    const [wavResp, coverResp] = await Promise.all([
      fetch("/fixture_60s.wav"),
      fetch("/cover.png"),
    ]);
    const wavBuf = await wavResp.arrayBuffer();
    const coverBytes = new Uint8Array(await coverResp.arrayBuffer());
    const pcm = parseWavStereoF32(wavBuf);

    // 1 прогрев
    await encodeWithWasmBaseline(pcm.left, pcm.right, pcm.channels, pcm.sampleRate);

    // 3 замеренных прогона
    const runsMs = [];
    let lastChunks = null;
    for (let i = 0; i < 3; i++) {{
      const t0 = performance.now();
      lastChunks = await encodeWithWasmBaseline(pcm.left, pcm.right, pcm.channels, pcm.sampleRate);
      const t1 = performance.now();
      runsMs.push(t1 - t0);
    }}

    const id3 = buildId3v23Tag("Bench Test Track", "Bench Artist", coverBytes, "image/png");
    const mp3Blob = new Blob([id3, ...lastChunks], {{ type: "audio/mpeg" }});
    await fetch("/report-mp3", {{ method: "POST", body: mp3Blob }});
    await fetch("/report-meta", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        ok: true,
        target: "firefox",
        mode: "baseline",
        implementation: "firefox-extension/background.js:encodeWithWasm(main-thread,block=1152*32,setTimeout0/16)",
        sampleRate: pcm.sampleRate,
        samples: pcm.left.length,
        runsMs,
      }}),
    }});
  }} catch (err) {{
    await fetch("/report-meta", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        ok: false,
        target: "firefox",
        error: String(err && err.stack || err),
      }}),
    }});
  }}
}})();
</script>
</body>
</html>
"""


def _kill_proc_tree(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=_NO_WIN,
                    check=False,
                )
            else:
                proc.terminate()
            proc.wait(timeout=5)
    except Exception:
        pass


def run_browser_benchmark(
    *,
    browser_name: str,
    exe_path: str,
    harness_html: str,
    wav_path: pathlib.Path,
    png_bytes: bytes,
    temp_dir: pathlib.Path,
) -> dict:
    done_ev = threading.Event()
    state: dict = {"meta": None, "mp3_bytes": b""}

    ext_dirs = {
        "ext": CHROME_EXT_DIR,
        "ff-ext": FIREFOX_EXT_DIR,
    }

    class BenchHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send_bytes(self, code: int, content_type: str, data: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            req_path = urllib.parse.urlparse(self.path).path
            if req_path == "/harness.html":
                self._send_bytes(200, "text/html; charset=utf-8", harness_html.encode("utf-8"))
                return
            if req_path == "/fixture_60s.wav":
                self._send_bytes(200, "audio/wav", wav_path.read_bytes())
                return
            if req_path == "/cover.png":
                self._send_bytes(200, "image/png", png_bytes)
                return

            parts = req_path.lstrip("/").split("/", 1)
            if len(parts) == 2 and parts[0] in ext_dirs:
                base_dir = ext_dirs[parts[0]].resolve()
                target = (base_dir / parts[1]).resolve()
                try:
                    target.relative_to(base_dir)
                except ValueError:
                    self._send_bytes(403, "text/plain", b"Forbidden")
                    return
                if not target.is_file():
                    self._send_bytes(404, "text/plain", b"Not Found")
                    return
                suf = target.suffix.lower()
                ctype = (
                    "application/javascript; charset=utf-8"
                    if suf == ".js"
                    else "application/wasm"
                    if suf == ".wasm"
                    else "application/octet-stream"
                )
                self._send_bytes(200, ctype, target.read_bytes())
                return

            self._send_bytes(404, "text/plain", b"Not Found")

        def do_POST(self):
            req_path = urllib.parse.urlparse(self.path).path
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length > 0 else b""
            if req_path == "/report-mp3":
                state["mp3_bytes"] = body
                self._send_bytes(200, "text/plain", b"OK")
                return
            if req_path == "/report-meta":
                try:
                    state["meta"] = json.loads(body.decode("utf-8"))
                except Exception as exc:
                    state["meta"] = {"ok": False, "error": f"Invalid JSON: {exc}"}
                self._send_bytes(200, "text/plain", b"OK")
                done_ev.set()
                return
            self._send_bytes(404, "text/plain", b"Not Found")

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), BenchHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    profile_dir = temp_dir / f"{browser_name}_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    url = f"http://127.0.0.1:{port}/harness.html"

    proc: subprocess.Popen | None = None
    try:
        if browser_name == "chrome":
            cmd = [
                exe_path,
                "--headless=new",
                f"--user-data-dir={profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-gpu",
                "--mute-audio",
                url,
            ]
        elif browser_name == "firefox":
            cmd = [
                exe_path,
                "-headless",
                "-no-remote",
                "-profile",
                str(profile_dir),
                url,
            ]
        else:
            raise ValueError(f"Unknown browser: {browser_name}")

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_NO_WIN,
        )
        if not done_ev.wait(timeout=120):
            raise TimeoutError(f"Таймаут ожидания результата от headless {browser_name}")
    finally:
        _kill_proc_tree(proc)
        server.shutdown()
        server.server_close()

    meta = state.get("meta")
    if not meta or not meta.get("ok"):
        raise RuntimeError(f"Ошибка в headless {browser_name}: {meta}")

    mp3_bytes = state.get("mp3_bytes") or b""
    out_mp3 = temp_dir / f"{browser_name}_out.mp3"
    out_mp3.write_bytes(mp3_bytes)
    validation = validate_mp3_file(out_mp3, expect_id3=True, expected_duration_s=60.0)

    runs_ms = [float(x) for x in meta["runsMs"]]
    return {
        "implementation": meta["implementation"],
        "browser_exe": exe_path,
        "warmup_runs": 1,
        "measured_runs": len(runs_ms),
        "pcm_sample_rate": meta["sampleRate"],
        "pcm_samples_per_channel": meta["samples"],
        "encode_ms": _stats_ms(runs_ms),
        "validation": validation,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="MP3 320 kbps encoding benchmark (M0/M4)")
    parser.add_argument(
        "--mode",
        choices=("baseline", "after"),
        default="baseline",
        help="baseline (до оптимизации) или after (после оптимизации)",
    )
    parser.add_argument(
        "--out",
        default="",
        help="Опциональный путь для сохранения JSON-отчёта",
    )
    args = parser.parse_args()

    chrome_exe = find_chrome_exe()
    firefox_exe = find_firefox_exe()
    if not chrome_exe:
        raise FileNotFoundError("Google Chrome не найден в системе")
    if not firefox_exe:
        raise FileNotFoundError("Mozilla Firefox не найден в системе")

    png_bytes = _make_test_png_bytes()

    temp_dir = pathlib.Path(tempfile.mkdtemp(prefix="scdl_mp3_bench_"))
    try:
        wav_path, m4a_path = generate_fixtures(temp_dir)

        desktop_res = run_desktop_benchmark(m4a_path, temp_dir, args.mode, png_bytes)

        chrome_html = _build_worker_harness_html("ext", "chrome", args.mode)
        chrome_res = run_browser_benchmark(
            browser_name="chrome",
            exe_path=chrome_exe,
            harness_html=chrome_html,
            wav_path=wav_path,
            png_bytes=png_bytes,
            temp_dir=temp_dir,
        )

        if args.mode == "baseline":
            ff_html = _build_firefox_baseline_harness_html()
        else:
            ff_worker = FIREFOX_EXT_DIR / "mp3_worker.js"
            if not ff_worker.is_file():
                raise FileNotFoundError(f"Для режима after не найден {ff_worker}")
            ff_html = _build_worker_harness_html("ff-ext", "firefox", args.mode)

        firefox_res = run_browser_benchmark(
            browser_name="firefox",
            exe_path=firefox_exe,
            harness_html=ff_html,
            wav_path=wav_path,
            png_bytes=png_bytes,
            temp_dir=temp_dir,
        )

        report = {
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "mode": args.mode,
            "fixture": {
                "duration_s": 60.0,
                "sample_rate": 44100,
                "channels": 2,
                "wav_bytes": wav_path.stat().st_size,
                "m4a_bytes": m4a_path.stat().st_size,
            },
            "desktop": desktop_res,
            "chrome_wasm": chrome_res,
            "firefox_wasm": firefox_res,
        }
    finally:
        # Гарантируем удаление временных файлов и профилей из %TEMP%
        for _ in range(3):
            try:
                shutil.rmtree(temp_dir, ignore_errors=False)
                break
            except Exception:
                time.sleep(0.3)
        else:
            shutil.rmtree(temp_dir, ignore_errors=True)

    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out_path = pathlib.Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
