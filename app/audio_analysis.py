"""
audio_analysis.py — лёгкий и быстрый DSP-анализатор аудио без тяжёлых зависимостей:
  • определение темпа (BPM) по автокорреляции огибающей атак (onset flux);
  • определение музыкальной тональности и кода колеса Камелота (Camelot Key: 1A..12B)
    методом банка фильтров Гёрцеля и профилей Крумхансл–Кесслер;
  • извлечение пиков амплитуды для отрисовки интерактивной волны в мини-плеере;
  • запись блока RIFF LIST/INFO в .wav файлы для отображения тегов в Проводнике Windows.
"""
from array import array
import math
import os
import struct
import subprocess
from pathlib import Path

from .config import ffmpeg_dir

_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Профили Крумхансл–Кесслер для 12 полутонов (C, C#, D, D#, E, F, F#, G, G#, A, A#, B)
_MAJOR_PROFILE = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
_MINOR_PROFILE = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)

import re

_NOTE_NAMES = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_MINOR_NOTE_NAMES = ("Cm", "C#m", "Dm", "Ebm", "Em", "Fm", "F#m", "Gm", "Abm", "Am", "Bbm", "Bm")
# Колесо Камелота для диджеев (Rekordbox / Mixed In Key): индекс полутона 0..11 -> код
_CAMELOT_MAJOR = ("8B", "3B", "10B", "5B", "12B", "7B", "2B", "9B", "4B", "11B", "6B", "1B")
_CAMELOT_MINOR = ("5A", "12A", "7A", "2A", "9A", "4A", "11A", "6A", "1A", "8A", "3A", "10A")

# Двусторонние таблицы перевода между Camelot (8A) и классическими тональностями (Am / C)
_CAMELOT_TO_MUSICAL: dict[str, str] = {
    **{_CAMELOT_MAJOR[i]: _NOTE_NAMES[i] for i in range(12)},
    **{_CAMELOT_MINOR[i]: _MINOR_NOTE_NAMES[i] for i in range(12)},
}
_MUSICAL_TO_CAMELOT: dict[str, str] = {}
for _cam, _mus in _CAMELOT_TO_MUSICAL.items():
    _MUSICAL_TO_CAMELOT[_mus.lower()] = _cam
# Энгармонические синонимы (диезные/бемольные и текстовые формы maj/min)
_ENHARMONIC_ALIASES = {
    "c#": "3B", "db": "3B",
    "d#": "5B", "eb": "5B",
    "gb": "2B", "f#": "2B",
    "g#": "4B", "ab": "4B",
    "a#": "6B", "bb": "6B",
    "cb": "1B",
    "dbm": "12A", "c#m": "12A",
    "d#m": "2A", "ebm": "2A",
    "gbm": "11A", "f#m": "11A",
    "g#m": "1A", "abm": "1A",
    "a#m": "3A", "bbm": "3A",
}
_MUSICAL_TO_CAMELOT.update(_ENHARMONIC_ALIASES)


def normalize_to_camelot(raw_key: str) -> str:
    """Приводит любую запись тональности ('8A', 'Am', 'A minor', 'F#m') к коду Camelot, если распознано."""
    s = (raw_key or "").strip()
    if not s or s == "—":
        return ""
    m_cam = re.match(r"^(\d{1,2})\s*([AaBb])$", s)
    if m_cam:
        num = int(m_cam.group(1))
        let = m_cam.group(2).upper()
        if 1 <= num <= 12:
            return f"{num}{let}"
    # Обработка форм вида 'A min', 'A minor', 'C maj', 'F#m'
    s_clean = s.replace("♯", "#").replace("♭", "b")
    m_mus = re.match(r"^([A-Ga-g][#b]?)\s*(m|min|minor|maj|major)?$", s_clean)
    if m_mus:
        note = m_mus.group(1)[0].upper() + m_mus.group(1)[1:].lower()
        qual = (m_mus.group(2) or "").lower()
        key_lookup = f"{note.lower()}m" if qual in ("m", "min", "minor") else note.lower()
        if key_lookup in _MUSICAL_TO_CAMELOT:
            return _MUSICAL_TO_CAMELOT[key_lookup]
    return ""


def format_key(raw_key: str, notation: str = "camelot") -> str:
    """
    Форматирует тональность трека в выбранную пользователем систему:
      • notation='camelot' → '8A', '11B' (колесо Камелота для DJ);
      • notation='musical' → 'Am', 'A', 'F#m' (привычная музыкальная нотация).
    """
    s = (raw_key or "").strip()
    if not s or s == "—":
        return ""
    cam = normalize_to_camelot(s)
    if not cam:
        return s
    if (notation or "camelot").lower() == "musical":
        return _CAMELOT_TO_MUSICAL.get(cam, s)
    return cam


def camelot_sort_order(raw_key: str) -> tuple[int, str]:
    """Ключ сортировки по гармоническому колесу (1A, 1B .. 12B) независимо от режима отображения."""
    cam = normalize_to_camelot(raw_key)
    if cam:
        return (int(cam[:-1]), cam[-1])
    s = (raw_key or "").strip()
    if not s or s == "—":
        return (999, "Z")
    return (500, s.lower())


def ffmpeg_exe() -> str:
    """Путь к встроенному ffmpeg.exe (или системному 'ffmpeg' как запасному варианту)."""
    cand = ffmpeg_dir() / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    return str(cand) if cand.is_file() else "ffmpeg"


def _decode_mono_s16(audio_path: Path, sample_rate: int, start_sec: float = 0.0, duration_sec: float = 0.0) -> array:
    """Декодирует участок аудиофайла в моно int16 PCM через встроенный ffmpeg."""
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error"]
    if start_sec > 0.1:
        cmd += ["-ss", f"{start_sec:.2f}"]
    cmd += ["-i", str(audio_path)]
    if duration_sec > 0.1:
        cmd += ["-t", f"{duration_sec:.2f}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "-"]

    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
            creationflags=_NO_WIN,
            check=False,
        )
        raw = proc.stdout or b""
    except Exception:
        return array("h")

    usable = len(raw) - (len(raw) % 2)
    if usable <= 0:
        return array("h")
    samples = array("h")
    samples.frombytes(raw[:usable])
    return samples


def _estimate_bpm(samples: array, sr: int) -> int:
    """Оценивает темп трека (BPM в диапазоне 72..178) по огибающей атак."""
    hop = 80  # при sr=8000 даёт 100 кадров огибающей в секунду
    env_rate = sr / hop
    n_frames = len(samples) // hop
    if n_frames < 250:
        return 0

    # 1. Энергия по коротким окнам + положительная производная (onset flux)
    onset: list[float] = []
    prev_e = 0.0
    for i in range(n_frames):
        base = i * hop
        chunk = samples[base:base + hop]
        # Быстрая сумма модулей амплитуд
        energy = sum(abs(x) for x in chunk) / hop
        diff = energy - prev_e
        prev_e = energy
        onset.append(diff if diff > 0.0 else 0.0)

    # Убираем постоянную составляющую
    mean_o = sum(onset) / len(onset)
    onset = [max(0.0, v - mean_o * 0.6) for v in onset]
    if max(onset, default=0.0) <= 1e-3:
        return 0

    # 2. Автокорреляция по лагам, соответствующим 72..178 BPM
    min_lag = max(1, int(round(env_rate * 60.0 / 178.0)))
    max_lag = min(len(onset) // 2, int(round(env_rate * 60.0 / 72.0)))
    if min_lag >= max_lag:
        return 0

    raw_scores: dict[int, float] = {}
    limit = len(onset)
    for lag in range(min_lag, max_lag + 1):
        s = 0.0
        # Шаг 2 ускоряет расчёт вдвое без потери точности BPM
        for j in range(0, limit - lag, 2):
            s += onset[j] * onset[j + lag]
        raw_scores[lag] = s

    best_bpm = 0
    best_val = -1.0
    for lag, val in raw_scores.items():
        bpm = 60.0 * env_rate / lag
        # Усиливаем совпадение с кратными долями и клубным диапазоном 116..145 BPM
        double_lag = lag * 2
        if double_lag in raw_scores:
            val += 0.35 * raw_scores[double_lag]
        prior = math.exp(-0.5 * ((bpm - 128.0) / 34.0) ** 2)
        weighted = val * (0.72 + 0.28 * prior)
        if weighted > best_val:
            best_val = weighted
            best_bpm = int(round(bpm))

    return best_bpm if 70 <= best_bpm <= 185 else 0


def _goertzel_power(window_samples: list[float], target_freq: float, sr: int) -> float:
    """Мощность одной частоты на окне отсчётов методом Гёрцеля."""
    n = len(window_samples)
    if n <= 0 or target_freq >= sr * 0.48:
        return 0.0
    k = int(0.5 + (n * target_freq) / sr)
    omega = (2.0 * math.pi * k) / n
    coeff = 2.0 * math.cos(omega)
    s0 = s1 = s2 = 0.0
    for x in window_samples:
        s0 = x + coeff * s1 - s2
        s2 = s1
        s1 = s0
    return max(0.0, s1 * s1 + s2 * s2 - coeff * s1 * s2)


def _corr(a: list[float], b: tuple[float, ...]) -> float:
    ma = sum(a) / 12.0
    mb = sum(b) / 12.0
    num = sum((a[i] - ma) * (b[i] - mb) for i in range(12))
    da = math.sqrt(sum((a[i] - ma) ** 2 for i in range(12)))
    db = math.sqrt(sum((b[i] - mb) ** 2 for i in range(12)))
    return num / (da * db) if (da > 1e-9 and db > 1e-9) else -1.0


def _estimate_key(samples: array, sr: int) -> tuple[str, str]:
    """
    Оценивает музыкальную тональность и возвращает (camelot_key, standard_key),
    например ('8A', 'Am') или ('11B', 'A').
    """
    win = 2048
    step = 4096
    if len(samples) < win:
        return "", ""

    # Предвычисляем окно Ханна
    hann = [0.5 * (1.0 - math.cos(2.0 * math.pi * i / (win - 1))) for i in range(win)]
    chroma = [0.0] * 12

    # Частоты 3 октав: C2 (midi 36) .. B4 (midi 71)
    pitch_freqs: list[tuple[int, float]] = []
    for midi in range(36, 72):
        pc = midi % 12  # 0 = C, 9 = A
        freq = 440.0 * (2.0 ** ((midi - 69) / 12.0))
        pitch_freqs.append((pc, freq))

    windows_used = 0
    for start in range(0, len(samples) - win, step):
        seg = [samples[start + i] * hann[i] / 32768.0 for i in range(win)]
        # Пропускаем почти тихие участки
        if sum(abs(v) for v in seg) / win < 0.008:
            continue
        for pc, freq in pitch_freqs:
            chroma[pc] += math.sqrt(_goertzel_power(seg, freq, sr))
        windows_used += 1
        if windows_used >= 24:
            break

    if windows_used == 0 or max(chroma) <= 1e-6:
        return "", ""

    best_corr = -2.0
    best_camelot = ""
    best_musical = ""
    for root in range(12):
        rotated = [chroma[(root + i) % 12] for i in range(12)]
        c_maj = _corr(rotated, _MAJOR_PROFILE)
        if c_maj > best_corr:
            best_corr = c_maj
            best_camelot = _CAMELOT_MAJOR[root]
            best_musical = _NOTE_NAMES[root]

        c_min = _corr(rotated, _MINOR_PROFILE)
        if c_min > best_corr:
            best_corr = c_min
            best_camelot = _CAMELOT_MINOR[root]
            best_musical = _MINOR_NOTE_NAMES[root]

    return best_camelot, best_musical


def analyze_bpm_and_key(audio_path: Path, duration_hint: float = 0.0) -> dict:
    """
    Быстро определяет BPM и тональность (Camelot Key) аудиофайла.
    Возвращает {'bpm': int, 'camelot': str, 'musical_key': str}.
    """
    if not audio_path.is_file():
        return {"bpm": 0, "camelot": "", "musical_key": ""}

    # Берём наиболее информативную центральную часть трека (минуя тихое интро/аутро)
    start = max(0.0, duration_hint * 0.28) if duration_hint > 45.0 else 8.0
    samples = _decode_mono_s16(audio_path, sample_rate=8000, start_sec=start, duration_sec=26.0)
    if len(samples) < 8000 * 3 and start > 0:
        samples = _decode_mono_s16(audio_path, sample_rate=8000, start_sec=0.0, duration_sec=26.0)

    if len(samples) < 8000 * 2:
        return {"bpm": 0, "camelot": "", "musical_key": ""}

    bpm = _estimate_bpm(samples, 8000)
    camelot, musical = _estimate_key(samples, 8000)
    return {"bpm": bpm, "camelot": camelot, "musical_key": musical}


def extract_waveform_peaks(audio_path: Path, bars: int = 96) -> list[float]:
    """
    Возвращает нормализованный список амплитуд [0.08..1.0] длиной `bars`
    для отрисовки волновой формы трека в мини-плеере.
    """
    if not audio_path.is_file() or bars <= 0:
        return [0.18] * max(1, bars)
    samples = _decode_mono_s16(audio_path, sample_rate=600)
    n = len(samples)
    if n < bars:
        return [0.2] * bars

    peaks: list[float] = []
    step = n / bars
    for i in range(bars):
        s0 = int(i * step)
        s1 = max(s0 + 1, int((i + 1) * step))
        chunk = samples[s0:s1]
        # Среднеквадратичная/пиковая гибридная амплитуда даёт живую читаемую волну
        peak = max((abs(x) for x in chunk), default=0) / 32768.0
        peaks.append(peak)

    top = max(peaks, default=1.0) or 1.0
    return [max(0.08, min(1.0, (p / top) ** 0.78)) for p in peaks]


def write_wav_riff_info(wav_path: Path, meta: dict) -> None:
    """
    Записывает (или обновляет) стандартный блок RIFF LIST/INFO в конец .wav файла,
    чтобы Проводник Windows отображал название, исполнителя, альбом, жанр и год.
    """
    if not wav_path.is_file() or wav_path.suffix.lower() != ".wav":
        return

    fields = [
        (b"INAM", meta.get("title") or ""),
        (b"IART", meta.get("artist") or ""),
        (b"IPRD", meta.get("album") or ""),
        (b"IGNR", meta.get("genre") or ""),
        (b"ICRD", meta.get("year") or ""),
    ]
    subchunks = bytearray()
    for tag_id, val in fields:
        txt = str(val).strip()
        if not txt:
            continue
        raw = txt.encode("utf-8") + b"\x00"
        if len(raw) % 2 == 1:
            raw += b"\x00"
        subchunks += tag_id + struct.pack("<I", len(raw)) + raw

    if not subchunks:
        return

    list_body = b"INFO" + bytes(subchunks)
    list_chunk = b"LIST" + struct.pack("<I", len(list_body)) + list_body

    try:
        data = bytearray(wav_path.read_bytes())
        if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
            return

        # Проходим существующие RIFF-чанки и убираем старый LIST/INFO, если он уже был
        out = bytearray(data[:12])
        pos = 12
        total_len = len(data)
        while pos + 8 <= total_len:
            cid = bytes(data[pos:pos + 4])
            csize = struct.unpack_from("<I", data, pos + 4)[0]
            end = pos + 8 + csize
            pad = 1 if (csize % 2 == 1 and end < total_len) else 0
            if end > total_len:
                # Остаток файла нестандартный — не трогаем во избежание порчи
                return
            is_list_info = cid == b"LIST" and csize >= 4 and data[pos + 8:pos + 12] == b"INFO"
            if not is_list_info:
                out += data[pos:end + pad]
            pos = end + pad

        out += list_chunk
        struct.pack_into("<I", out, 4, len(out) - 8)
        wav_path.write_bytes(bytes(out))
    except Exception:
        pass
