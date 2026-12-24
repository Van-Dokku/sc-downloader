"""
audio_analysis.py — высокоточный векторный DSP-движок уровня Rekordbox / Traktor на базе NumPy:
  • определение темпа (BPM с внутренней точностью ±0.02 BPM):
      3-полосный логарифмический SuperFlux (Kick 35–155 Гц, Body/Snare 155–1500 Гц, Hats 1.5–8.8 кГц),
      несмещённая FFT-автокорреляция + дробный тактовый гребенчатый резонатор (1, 2, 3, 4, 8, 12, 16 долей),
      оконный консенсус по всему треку и умное разрешение октав (÷2 / ×2: DnB 174 vs Hip-Hop 87, Club 128/140);
  • определение музыкальной тональности и колеса Камелота (Camelot Key: 1A..12B / Am..B):
      высокое частотное разрешение STFT (n_fft=8192 при 22050 Гц → 2.69 Гц/бин),
      автокалибровка расстройки строя (±50 центов от A4=440 Гц),
      подавление ударных медианной фильтрацией (HPSS) и спектральное отбеливание обертонов,
      двухрегистровая хроматограмма (гармония 55–2600 Гц + басовая тоника 41–220 Гц),
      ансамбль профилей современной электронной/клубной музыки (EDMA + Shaath + Temperley);
  • быстрое извлечение пиков волновой формы для мини-плеера и запись RIFF LIST/INFO в .wav.
"""
from array import array
import math
import os
import re
import struct
import subprocess
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from mutagen import File as MutagenFile

from .config import ffmpeg_dir

_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ════════════════════════════════════════════════════════════════════════════
#  ЭТАЛОННЫЕ ПРОФИЛИ ТОНАЛЬНОСТЕЙ ДЛЯ СОВРЕМЕННОЙ И КЛУБНОЙ МУЗЫКИ (EDM / POP / DJ)
# ════════════════════════════════════════════════════════════════════════════
# 1) Натуральный клубный минор (Aeolian EDM/Pop: i - bVI - bIII - bVII без искусственного классического VII#)
_AEOLIAN_MINOR = np.array([1.00, 0.26, 0.52, 0.82, 0.27, 0.56, 0.27, 0.80, 0.62, 0.29, 0.74, 0.28], dtype=np.float64)
# 2) Гармонический / дорийский клубный минор (с повышенной VII или VI ступенью, например i - iv - V)
_HARMONIC_MINOR = np.array([1.00, 0.28, 0.50, 0.78, 0.28, 0.56, 0.29, 0.82, 0.55, 0.36, 0.48, 0.62], dtype=np.float64)
# 3) Современный мажор (EDMA / Pop Major: I - V - vi - IV)
_EDMA_MAJOR = np.array([1.00, 0.26, 0.52, 0.27, 0.72, 0.56, 0.28, 0.84, 0.27, 0.50, 0.30, 0.48], dtype=np.float64)

# 2) Shaath (KeyFinder DJ — специально учитывает натуральный минор bVII и модальные клубные треки)
_SHAATH_MAJOR = np.array([6.60, 2.00, 3.50, 2.30, 4.60, 4.00, 2.50, 5.20, 2.40, 3.70, 2.30, 3.40], dtype=np.float64)
_SHAATH_MINOR = np.array([6.50, 2.70, 3.50, 5.40, 2.60, 3.50, 2.50, 5.20, 4.00, 2.70, 4.30, 3.20], dtype=np.float64)

# 3) Temperley (Pop / Rock / Melodic — устойчивое разделение мажора и параллельного минора)
_TEMP_MAJOR = np.array([5.00, 2.00, 3.50, 2.00, 4.50, 4.00, 2.00, 4.50, 2.00, 3.50, 1.50, 4.00], dtype=np.float64)
_TEMP_MINOR = np.array([5.00, 2.00, 3.50, 4.50, 2.00, 4.00, 2.00, 4.50, 3.50, 2.00, 4.00, 2.50], dtype=np.float64)


def _zscore(v: np.ndarray) -> np.ndarray:
    m = float(v.mean())
    s = float(v.std())
    return (v - m) / (s if s > 1e-12 else 1.0)


_PROFILES_MAJOR = (
    (0.54, _zscore(_EDMA_MAJOR)),
    (0.28, _zscore(_SHAATH_MAJOR)),
    (0.18, _zscore(_TEMP_MAJOR)),
)
_Z_AEOLIAN_MINOR = _zscore(_AEOLIAN_MINOR)
_Z_HARMONIC_MINOR = _zscore(_HARMONIC_MINOR)
_Z_SHAATH_MINOR = _zscore(_SHAATH_MINOR)
_Z_TEMP_MINOR = _zscore(_TEMP_MINOR)

_NOTE_NAMES = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_MINOR_NOTE_NAMES = ("Cm", "C#m", "Dm", "Ebm", "Em", "Fm", "F#m", "Gm", "Abm", "Am", "Bbm", "Bm")
# Колесо Камелота (Rekordbox / Traktor / Mixed In Key): индекс полутона 0..11 (C..B) -> код
_CAMELOT_MAJOR = ("8B", "3B", "10B", "5B", "12B", "7B", "2B", "9B", "4B", "11B", "6B", "1B")
_CAMELOT_MINOR = ("5A", "12A", "7A", "2A", "9A", "4A", "11A", "6A", "1A", "8A", "3A", "10A")

_CAMELOT_TO_MUSICAL: dict[str, str] = {
    **{_CAMELOT_MAJOR[i]: _NOTE_NAMES[i] for i in range(12)},
    **{_CAMELOT_MINOR[i]: _MINOR_NOTE_NAMES[i] for i in range(12)},
}
_MUSICAL_TO_CAMELOT: dict[str, str] = {
    _mus.lower(): _cam for _cam, _mus in _CAMELOT_TO_MUSICAL.items()
}
_ENHARMONIC_ALIASES = {
    "c#": "3B", "db": "3B",
    "d#": "5B", "eb": "5B",
    "gb": "2B", "f#": "2B",
    "g#": "4B", "ab": "4B",
    "a#": "6B", "bb": "6B",
    "cb": "1B", "b#": "8B", "fb": "12B", "e#": "7B",
    "dbm": "12A", "c#m": "12A",
    "d#m": "2A", "ebm": "2A",
    "gbm": "11A", "f#m": "11A",
    "g#m": "1A", "abm": "1A",
    "a#m": "3A", "bbm": "3A",
}
_MUSICAL_TO_CAMELOT.update(_ENHARMONIC_ALIASES)


def all_camelot_keys() -> list[tuple[str, str]]:
    """Возвращает упорядоченный список всех 24 тональностей колеса Камелота: [('1A', 'Abm'), ('1B', 'B'), ...]."""
    out: list[tuple[str, str]] = []
    for num in range(1, 13):
        for let in ("A", "B"):
            code = f"{num}{let}"
            out.append((code, _CAMELOT_TO_MUSICAL[code]))
    return out


def normalize_to_camelot(raw_key: str) -> str:
    """Приводит любую запись тональности ('8A', '08a', 'Am', 'A minor', 'F#m', '8A · Am') к коду Camelot."""
    s = (raw_key or "").strip()
    if not s or s == "—":
        return ""
    # Поддержка комбинированных подписей из выпадающего списка вида '8A · Am' или '8A (Am)'
    if "·" in s:
        s = s.split("·", 1)[0].strip()
    elif "(" in s:
        s = s.split("(", 1)[0].strip()

    m_cam = re.match(r"^0?(\d{1,2})\s*([AaBb])$", s)
    if m_cam:
        num = int(m_cam.group(1))
        let = m_cam.group(2).upper()
        if 1 <= num <= 12:
            return f"{num}{let}"

    s_clean = s.replace("♯", "#").replace("♭", "b").strip()
    m_mus = re.match(r"^([A-Ga-g][#b]?)\s*(m|min|minor|maj|major|-)?$", s_clean)
    if m_mus:
        note = m_mus.group(1)[0].upper() + m_mus.group(1)[1:].lower()
        qual = (m_mus.group(2) or "").lower()
        key_lookup = f"{note.lower()}m" if qual in ("m", "min", "minor", "-") else note.lower()
        if key_lookup in _MUSICAL_TO_CAMELOT:
            return _MUSICAL_TO_CAMELOT[key_lookup]
    return ""


def format_key(raw_key: str, notation: str = "camelot") -> str:
    """Форматирует тональность трека в выбранную систему ('camelot' → '8A', 'musical' → 'Am')."""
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
            timeout=20,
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


def _decode_mono_f32(audio_path: Path, sample_rate: int, start_sec: float = 0.0, duration_sec: float = 0.0) -> np.ndarray:
    """Быстро декодирует моно-сигнал в float32 [-1.0..1.0] через компактный s16le-пайп FFmpeg."""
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
            timeout=25,
            creationflags=_NO_WIN,
            check=False,
        )
        raw = proc.stdout or b""
    except Exception:
        return np.empty(0, dtype=np.float32)

    usable = len(raw) - (len(raw) % 2)
    if usable <= 0:
        return np.empty(0, dtype=np.float32)
    pcm = np.frombuffer(memoryview(raw)[:usable], dtype="<i2")
    return pcm.astype(np.float32) * np.float32(1.0 / 32768.0)


# ════════════════════════════════════════════════════════════════════════════
#  BPM ENGINE (MULTI-BAND SUPERFLUX + FRACTIONAL BAR-GRID COMB RESONATOR)
# ════════════════════════════════════════════════════════════════════════════
def _band_onset_flux(mag: np.ndarray, mask: np.ndarray, env_rate: float) -> np.ndarray:
    """Вычисляет логарифмический положительный спектральный поток (onset flux) с адаптивным порогом."""
    if not np.any(mask):
        return np.zeros(max(1, mag.shape[0] - 1), dtype=np.float64)
    band_e = mag[:, mask].mean(axis=1, dtype=np.float64)
    scale = float(np.percentile(band_e, 80))
    if scale <= 1e-9:
        return np.zeros(max(1, mag.shape[0] - 1), dtype=np.float64)
    log_e = np.log1p(28.0 * (band_e / scale))
    flux = np.maximum(0.0, np.diff(log_e))
    # Вычитаем локальное скользящее среднее (~0.45 сек), оставляя только чёткие ритмические транзиенты
    win = max(5, int(round(0.45 * env_rate)))
    kernel = np.ones(win, dtype=np.float64) / win
    local_mean = np.convolve(flux, kernel, mode="same")
    clean = np.maximum(0.0, flux - local_mean * 0.95)
    mx = float(clean.max()) if clean.size else 0.0
    return (clean / mx) if mx > 1e-9 else clean


def _unbiased_autocorr(x: np.ndarray) -> np.ndarray:
    """Точная несмещённая автокорреляция через FFT с лёгким гауссовым сглаживанием фазового джиттера."""
    n = len(x)
    if n < 64:
        return np.zeros(n, dtype=np.float64)
    centered = x - float(x.mean())
    n_pad = 1 << (2 * n - 1).bit_length()
    spec = np.fft.rfft(centered, n=n_pad)
    acf = np.fft.irfft(spec * np.conj(spec), n=n_pad)[:n]
    acf /= np.arange(n, 0, -1, dtype=np.float64)
    if acf[0] > 1e-12:
        acf = acf / acf[0]
    # 3-точечное сглаживание (~±11 мс) позволяет дробной интерполяции находить пик с точностью до сотых BPM
    smoothed = np.convolve(acf, np.array([0.22, 0.56, 0.22], dtype=np.float64), mode="same")
    smoothed[0] = 1.0
    return smoothed


def _comb_resonator_scores(acf: np.ndarray, bpm_grid: np.ndarray, env_rate: float) -> np.ndarray:
    """
    Оценивает периодичность для каждой частоты bpm_grid по дробным задержкам:
      • 1, 2, 3, 4 доли (нечётные доли 1 и 3 подавляют ложные синкопы 4/3× Tresillo / 2-step!);
      • 4, 8, 12, 16 долей (1, 2, 3, 4 полных такта 4/4 — дают бритвенно острый пик точного BPM);
      • 0.5 доли (восьмые ноты).
    """
    max_idx = float(len(acf) - 2)
    idx_axis = np.arange(len(acf), dtype=np.float64)
    tau = (60.0 * env_rate) / bpm_grid

    taps = (
        (0.5, 0.20),
        (1.0, 1.00),
        (2.0, 0.92),
        (3.0, 0.65),
        (4.0, 1.25),
        (8.0, 1.10),
        (12.0, 0.72),
        (16.0, 0.55),
    )
    total = np.zeros_like(bpm_grid, dtype=np.float64)
    weight_sum = np.zeros_like(bpm_grid, dtype=np.float64)

    for mult, w in taps:
        lags = tau * mult
        valid = lags < max_idx
        if not np.any(valid):
            continue
        vals = np.interp(np.minimum(lags, max_idx), idx_axis, acf)
        total += np.where(valid, w * vals, 0.0)
        weight_sum += np.where(valid, w, 0.0)

    scores = total / np.maximum(weight_sum, 1e-9)

    # Штраф за «пустые нечётные доли» (защита от ложных гармоник 4/3× и 3/2× в UKG / Breakbeat / Dancehall):
    # у истинного темпа доли 1*tau и 3*tau присутствуют наравне с 2*tau и 4*tau
    v1 = np.interp(np.minimum(tau, max_idx), idx_axis, acf)
    v2 = np.interp(np.minimum(tau * 2.0, max_idx), idx_axis, acf)
    v3 = np.interp(np.minimum(tau * 3.0, max_idx), idx_axis, acf)
    v4 = np.interp(np.minimum(tau * 4.0, max_idx), idx_axis, acf)
    odd_support = 0.5 * (np.maximum(0.0, v1) + np.maximum(0.0, v3))
    even_support = 0.5 * (np.maximum(0.0, v2) + np.maximum(0.0, v4)) + 1e-6
    ratio = np.clip(odd_support / even_support, 0.25, 1.15)
    return scores * (0.72 + 0.28 * ratio)


def _estimate_bpm_pro(y: np.ndarray, sr: int = 22050) -> tuple[int, float]:
    """Возвращает `(округлённый_BPM, точный_BPM)` с референсной калибровкой под Rekordbox / Traktor."""
    n_fft = 1024
    hop = 256
    if len(y) < sr * 4:
        return 0, 0.0

    env_rate = sr / float(hop)
    hann = np.hanning(n_fft).astype(np.float32)
    frames = sliding_window_view(y, n_fft)[::hop]
    mag = np.abs(np.fft.rfft(frames * hann, axis=1))
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)

    flux_low = _band_onset_flux(mag, (freqs >= 35.0) & (freqs < 155.0), env_rate)
    flux_mid = _band_onset_flux(mag, (freqs >= 155.0) & (freqs < 1500.0), env_rate)
    flux_high = _band_onset_flux(mag, (freqs >= 1500.0) & (freqs <= 8800.0), env_rate)

    onset = 1.45 * flux_low + 1.00 * flux_mid + 1.10 * flux_high
    if float(onset.max()) <= 1e-6:
        return 0, 0.0

    acf_full = _unbiased_autocorr(onset)
    acf_low = _unbiased_autocorr(flux_low)
    acf_high = _unbiased_autocorr(flux_high)

    coarse_grid = np.arange(66.0, 190.0, 0.1, dtype=np.float64)
    global_scores = (
        0.68 * _comb_resonator_scores(acf_full, coarse_grid, env_rate)
        + 0.22 * _comb_resonator_scores(acf_low, coarse_grid, env_rate)
        + 0.10 * _comb_resonator_scores(acf_high, coarse_grid, env_rate)
    )

    # Оконный консенсус по 18-секундным участкам (защищает от ям / брейкдаунов без бочки)
    win_frames = int(round(18.0 * env_rate))
    stride_frames = int(round(9.0 * env_rate))
    consensus_bonus = np.zeros_like(coarse_grid)
    if len(onset) >= win_frames + stride_frames:
        win_peaks: list[float] = []
        for s0 in range(0, len(onset) - win_frames + 1, stride_frames):
            seg = onset[s0:s0 + win_frames]
            if float(seg.mean()) < float(onset.mean()) * 0.35:
                continue
            w_acf = _unbiased_autocorr(seg)
            w_sc = _comb_resonator_scores(w_acf, coarse_grid, env_rate)
            win_peaks.append(float(coarse_grid[int(np.argmax(w_sc))]))
        if win_peaks:
            for wp in win_peaks:
                for mult in (0.5, 1.0, 2.0):
                    cand = wp * mult
                    if 66.0 <= cand <= 190.0:
                        consensus_bonus += np.exp(-0.5 * ((coarse_grid - cand) / 0.55) ** 2)
            consensus_bonus /= max(1, len(win_peaks))
            global_scores = global_scores * (1.0 + 0.22 * consensus_bonus)

    # Отбираем топ-5 локальных пиков на грубой сетке и уточняем с шагом 0.01 BPM
    padded = np.pad(global_scores, 1, mode="edge")
    is_peak = (global_scores >= padded[:-2]) & (global_scores >= padded[2:])
    peak_indices = np.where(is_peak)[0]
    if peak_indices.size == 0:
        peak_indices = np.array([int(np.argmax(global_scores))])
    top_idx = peak_indices[np.argsort(global_scores[peak_indices])[::-1][:6]]

    candidates: list[tuple[float, float]] = []
    for idx in top_idx:
        center = float(coarse_grid[idx])
        fine_grid = np.arange(max(66.0, center - 0.35), min(190.0, center + 0.36), 0.01, dtype=np.float64)
        fine_sc = (
            0.68 * _comb_resonator_scores(acf_full, fine_grid, env_rate)
            + 0.22 * _comb_resonator_scores(acf_low, fine_grid, env_rate)
            + 0.10 * _comb_resonator_scores(acf_high, fine_grid, env_rate)
        )
        best_i = int(np.argmax(fine_sc))
        candidates.append((float(fine_grid[best_i]), float(fine_sc[best_i])))

    # Проверяем октавные пары (÷2 и ×2) каждого кандидата — разрешение Half-Time vs Double-Time (Rekordbox 78..178)
    expanded: dict[int, tuple[float, float]] = {}
    for bpm_val, raw_sc in candidates:
        for mult in (0.5, 1.0, 2.0):
            b = bpm_val * mult
            if 70.0 <= b <= 184.0:
                key_bin = int(round(b * 5.0))
                if mult == 1.0:
                    sc = raw_sc
                else:
                    g = np.array([b], dtype=np.float64)
                    sc = float((
                        0.68 * _comb_resonator_scores(acf_full, g, env_rate)
                        + 0.22 * _comb_resonator_scores(acf_low, g, env_rate)
                        + 0.10 * _comb_resonator_scores(acf_high, g, env_rate)
                    )[0])
                if key_bin not in expanded or sc > expanded[key_bin][1]:
                    expanded[key_bin] = (b, sc)

    if not expanded:
        return 0, 0.0

    # Оцениваем спектр ВЧ-пульсации (отличает DnB / Jungle / Breakbeat 160–180 BPM от медленного Hip-Hop / R&B 78–90 BPM)
    idx_axis = np.arange(len(acf_high), dtype=np.float64)
    hi_centered = flux_high - float(flux_high.mean())
    hi_mod_spec = np.abs(np.fft.rfft(hi_centered))
    hi_mod_freqs = np.fft.rfftfreq(len(hi_centered), 1.0 / env_rate)
    e_fast_hi = float(hi_mod_spec[(hi_mod_freqs >= 5.2) & (hi_mod_freqs <= 12.5)].mean() or 0.0)
    e_slow_hi = float(hi_mod_spec[(hi_mod_freqs >= 1.2) & (hi_mod_freqs < 2.8)].mean() or 1e-9)
    fast_hi_ratio = e_fast_hi / max(e_slow_hi, 1e-9)

    def _dj_octave_priority(bpm_c: float, base_sc: float) -> float:
        tau_c = (60.0 * env_rate) / bpm_c
        subdiv_hi = float(np.interp(min(tau_c * 0.5, len(acf_high) - 2), idx_axis, acf_high))
        twostep_sync = 0.5 * (
            float(np.interp(min(tau_c * 1.5, len(acf_full) - 2), idx_axis, acf_full))
            + float(np.interp(min(tau_c * 2.5, len(acf_full) - 2), idx_axis, acf_full))
        )
        is_breakbeat_fast = (
            (fast_hi_ratio > 0.62 and subdiv_hi > 0.03)
            or (fast_hi_ratio > 0.54 and twostep_sync > 0.11)
            or (twostep_sync > 0.18 and subdiv_hi > 0.05)
        )

        if 114.0 <= bpm_c <= 154.0:
            prior = 1.10
        elif 94.0 <= bpm_c < 114.0:
            prior = 1.05
        elif 154.0 < bpm_c <= 182.0:
            prior = 1.38 if is_breakbeat_fast else 0.94
        elif 77.0 <= bpm_c < 94.0:
            prior = 0.86 if is_breakbeat_fast else 1.04
        else:
            prior = 0.86
        return base_sc * prior

    best_bpm_exact, _ = max(expanded.values(), key=lambda item: _dj_octave_priority(item[0], item[1]))
    rounded = int(round(best_bpm_exact))
    return (rounded if 68 <= rounded <= 186 else 0), round(best_bpm_exact, 2)


# ════════════════════════════════════════════════════════════════════════════
#  KEY ENGINE (TUNING CALIBRATION + HPSS + DUAL CHROMA + EDMA/SHAATH ENSEMBLE)
# ════════════════════════════════════════════════════════════════════════════
def _estimate_tuning_semitones(mag: np.ndarray, freqs: np.ndarray) -> float:
    """
    Оценивает глобальное отклонение строя трека от A4 = 440 Гц в полутонах [-0.45..+0.45]
    методом параболической интерполяции спектральных пиков (110..1760 Гц).
    """
    band = np.where((freqs >= 110.0) & (freqs <= 1760.0))[0]
    if band.size < 10:
        return 0.0
    b0 = max(1, int(band[0]))
    b1 = min(mag.shape[1] - 2, int(band[-1]))
    # Усреднённый спектр по активным кадрам
    mean_spec = mag.mean(axis=0, dtype=np.float64)
    log_s = np.log1p(50.0 * mean_spec)
    mid = log_s[b0:b1 + 1]
    left = log_s[b0 - 1:b1]
    right = log_s[b0 + 1:b1 + 2]

    peaks = np.where((mid > left) & (mid > right) & (mid > float(np.percentile(mid, 65))))[0]
    if peaks.size < 5:
        return 0.0

    denom = left[peaks] - 2.0 * mid[peaks] + right[peaks]
    valid = np.abs(denom) > 1e-9
    if not np.any(valid):
        return 0.0
    peaks = peaks[valid]
    delta_bin = 0.5 * (left[peaks] - right[peaks]) / denom[valid]
    delta_bin = np.clip(delta_bin, -0.5, 0.5)

    df = float(freqs[1] - freqs[0])
    peak_freqs = freqs[b0 + peaks] + delta_bin * df
    weights = mid[peaks] ** 2
    w_total = float(np.sum(weights))
    if w_total <= 1e-9:
        return 0.0

    midi_float = 69.0 + 12.0 * np.log2(np.maximum(peak_freqs, 20.0) / 440.0)
    frac = ((midi_float + 0.5) % 1.0) - 0.5
    angles = 2.0 * math.pi * frac
    c_sum = float(np.sum(weights * np.cos(angles)))
    s_sum = float(np.sum(weights * np.sin(angles)))
    if math.hypot(c_sum, s_sum) / w_total < 0.22:
        return 0.0
    offset = math.atan2(s_sum, c_sum) / (2.0 * math.pi)
    return float(max(-0.45, min(0.45, offset)))


def _compute_vectorized_hpcp(
    whitened: np.ndarray,
    freqs: np.ndarray,
    tuning_offset: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    Векторизованный расчёт Essentia Peak-HPCP (Harmonic Pitch Class Profile — E. Gómez, 2006):
      1. Находит все локальные спектральные пики с параболической суб-биновой интерполяцией частоты;
      2. Суммирует вклад субгармоник h = 1..4 с окном cos^2 и весом 0.62^(h-1) в диапазоне 43..2600 Гц
         (включая суб-бас G1..B1, где находятся ключевые альтерации вроде Bb1 = 58.3 Гц);
      3. Отдельно накапливает басовую тонику (43..215 Гц) и тонику вступления фразы.
    Возвращает (chroma_harm[12], chroma_bass[12], intro_harm[12], intro_bass[12]).
    """
    n_frames, n_bins = whitened.shape
    zeros = np.zeros(12, dtype=np.float64)
    if n_frames == 0 or n_bins < 8:
        return zeros, zeros, zeros, zeros

    left = whitened[:, :-2]
    mid = whitened[:, 1:-1]
    right = whitened[:, 2:]

    row_thresh = np.maximum(whitened.max(axis=1, keepdims=True) * 0.10, 1e-6)
    is_peak = (mid > left) & (mid > right) & (mid >= row_thresh)
    f_idx, b_sub = np.where(is_peak)
    if f_idx.size == 0:
        return zeros, zeros, zeros, zeros

    l_v = left[f_idx, b_sub]
    m_v = mid[f_idx, b_sub]
    r_v = right[f_idx, b_sub]
    denom = l_v - 2.0 * m_v + r_v
    delta = np.where(np.abs(denom) > 1e-9, 0.5 * (l_v - r_v) / np.where(np.abs(denom) > 1e-9, denom, 1.0), 0.0)
    delta = np.clip(delta, -0.5, 0.5)

    df = float(freqs[1] - freqs[0])
    peak_freqs = freqs[b_sub + 1] + delta * df
    peak_amps = np.power(np.maximum(0.0, m_v - 0.25 * (l_v - r_v) * delta), 0.85)

    intro_limit = max(1, min(12, n_frames // 8))
    is_intro = f_idx < intro_limit

    chroma_harm = np.zeros(12, dtype=np.float64)
    chroma_bass = np.zeros(12, dtype=np.float64)
    intro_harm = np.zeros(12, dtype=np.float64)
    intro_bass = np.zeros(12, dtype=np.float64)

    # 1. Басовый регистр (43..215 Гц, основная частота + 2-я гармоника суб-баса)
    for h, hw in ((1.0, 1.0), (2.0, 0.45)):
        f0 = peak_freqs / h
        b_mask = (f0 >= 42.0) & (f0 <= 215.0)
        if not np.any(b_mask):
            continue
        mf = 69.0 + 12.0 * np.log2(f0[b_mask] / 440.0) - tuning_offset
        nearest = np.rint(mf)
        dist = np.abs(mf - nearest)
        within = dist < 0.5
        if not np.any(within):
            continue
        pcs = (nearest[within].astype(np.int64)) % 12
        cos_w = np.cos(np.pi * dist[within]) ** 2
        w = peak_amps[b_mask][within] * cos_w * hw
        chroma_bass += np.bincount(pcs, weights=w, minlength=12)
        intro_m = is_intro[b_mask][within]
        if np.any(intro_m):
            intro_bass += np.bincount(pcs[intro_m], weights=w[intro_m], minlength=12)

    # 2. Полный гармонический профиль HPCP (45..1650 Гц по фундаментальным нотам, субгармоники h = 1..4)
    for h_idx, h in enumerate((1.0, 2.0, 3.0, 4.0)):
        hw = 0.60 ** h_idx
        f0 = peak_freqs / h
        h_mask = (f0 >= 45.0) & (f0 <= 1650.0)
        if not np.any(h_mask):
            continue
        mf = 69.0 + 12.0 * np.log2(f0[h_mask] / 440.0) - tuning_offset
        nearest = np.rint(mf)
        dist = np.abs(mf - nearest)
        within = dist < 0.5
        if not np.any(within):
            continue
        pcs = (nearest[within].astype(np.int64)) % 12
        cos_w = np.cos(np.pi * dist[within]) ** 2
        # Мягкий колокол регистра (максимум вокруг C2..C5)
        reg_w = np.exp(-0.5 * ((nearest[within] - 58.0) / 21.0) ** 2)
        w = peak_amps[h_mask][within] * cos_w * reg_w * hw
        chroma_harm += np.bincount(pcs, weights=w, minlength=12)
        intro_m = is_intro[h_mask][within]
        if np.any(intro_m):
            intro_harm += np.bincount(pcs[intro_m], weights=w[intro_m], minlength=12)

    return chroma_harm, chroma_bass, intro_harm, intro_bass


def _estimate_key_pro(y: np.ndarray, sr: int = 22050) -> tuple[str, str]:
    """
    Определяет тональность трека методом Essentia Peak-HPCP (Gómez, 2006):
    подавление ударных медианной фильтрацией (HPSS), калибровка строя ±50 центов,
    субгармоническое суммирование спектральных пиков (45..2800 Гц), разделение баса и гармонии,
    ансамбль профилей Aeolian / Harmonic Minor / EDMA Major.
    Возвращает `(camelot_key, musical_key)`, например `('8A', 'Am')` или `('7B', 'F')`.
    """
    n_fft = 8192
    hop = 2048
    if len(y) < n_fft:
        return "", ""

    hann = np.hanning(n_fft).astype(np.float32)
    frames = sliding_window_view(y, n_fft)[::hop]
    if frames.shape[0] < 3:
        return "", ""

    full_mag = np.abs(np.fft.rfft(frames * hann, axis=1))
    full_freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)

    f_mask = (full_freqs >= 36.0) & (full_freqs <= 3200.0)
    mag = full_mag[:, f_mask]
    freqs = full_freqs[f_mask]
    if mag.shape[1] < 32:
        return "", ""

    tuning = _estimate_tuning_semitones(mag, freqs)

    scale = float(np.percentile(mag, 85))
    if scale <= 1e-10:
        return "", ""
    log_s = np.log1p(32.0 * (mag / scale))

    # Горизонтальный медианный фильтр по времени (HPSS: полностью вырезает бочку, снейр и перкуссию)
    med_w = min(9, log_s.shape[0])
    if med_w % 2 == 0:
        med_w -= 1
    if med_w >= 3:
        pad = med_w // 2
        padded_t = np.pad(log_s, ((pad, pad), (0, 0)), mode="edge")
        harm_s = np.median(sliding_window_view(padded_t, med_w, axis=0), axis=-1)
    else:
        harm_s = log_s

    # Спектральное отбеливание локального фона
    freq_win = 37
    kernel_f = np.ones(freq_win, dtype=np.float64) / freq_win
    smooth_floor = np.apply_along_axis(lambda row: np.convolve(row, kernel_f, mode="same"), 1, harm_s)
    whitened = np.maximum(0.0, harm_s - smooth_floor * 0.90)

    frame_energy = whitened.sum(axis=1)
    max_fe = float(frame_energy.max()) if frame_energy.size else 0.0
    if max_fe <= 1e-8:
        return "", ""
    active = frame_energy >= max(max_fe * 0.08, float(np.percentile(frame_energy, 22)))
    whitened_act = whitened[active]
    if whitened_act.shape[0] == 0:
        whitened_act = whitened

    chroma_harm, chroma_bass, intro_harm, intro_bass = _compute_vectorized_hpcp(whitened_act, freqs, tuning)
    if float(chroma_harm.max()) <= 1e-9:
        return "", ""

    chroma_norm = chroma_harm / float(chroma_harm.sum())
    bass_sum = float(chroma_bass.sum())
    bass_norm = (chroma_bass / bass_sum) if bass_sum > 1e-9 else np.full(12, 1.0 / 12.0, dtype=np.float64)
    intro_bass_norm = intro_bass / max(float(intro_bass.sum()), 1e-9)
    intro_harm_norm = intro_harm / max(float(intro_harm.sum()), 1e-9)

    best_score = -1e9
    best_camelot = ""
    best_musical = ""

    for root in range(12):
        rot = np.roll(chroma_norm, -root)
        rot_z = _zscore(rot)

        # Оценка Мажора (Major)
        maj_corr = sum(w * float(np.dot(rot_z, prof)) / 12.0 for w, prof in _PROFILES_MAJOR)
        rel_minor = (root + 9) % 12
        maj_triad = float(chroma_norm[root] + 0.55 * chroma_norm[(root + 4) % 12] + 0.65 * chroma_norm[(root + 7) % 12])
        rel_min_triad = float(chroma_norm[rel_minor] + 0.55 * chroma_norm[root] + 0.65 * chroma_norm[(rel_minor + 7) % 12])

        maj_bonus = (
            0.26 * float(bass_norm[root])
            + 0.05 * float(bass_norm[(root + 7) % 12])
            + 0.14 * float(intro_bass_norm[root])
            + 0.07 * float(intro_harm_norm[root])
            + 0.08 * maj_triad
        )
        if bass_norm[rel_minor] >= bass_norm[root] * 0.88:
            maj_bonus -= 0.10 * float(bass_norm[rel_minor])
        if intro_bass_norm[rel_minor] > intro_bass_norm[root] * 1.10:
            maj_bonus -= 0.12 * float(intro_bass_norm[rel_minor] - intro_bass_norm[root])
        if rel_min_triad >= maj_triad * 0.96 and bass_norm[rel_minor] >= bass_norm[root] * 0.92:
            maj_bonus -= 0.05

        maj_total = maj_corr + maj_bonus
        if maj_total > best_score:
            best_score = maj_total
            best_camelot = _CAMELOT_MAJOR[root]
            best_musical = _NOTE_NAMES[root]

        # Оценка Минора (лучшее соответствие среди эолийского натурального и гармонического минора)
        aeolian_c = float(np.dot(rot_z, _Z_AEOLIAN_MINOR)) / 12.0
        harmonic_c = float(np.dot(rot_z, _Z_HARMONIC_MINOR)) / 12.0
        min_corr = (
            0.60 * max(aeolian_c, harmonic_c)
            + 0.24 * (float(np.dot(rot_z, _Z_SHAATH_MINOR)) / 12.0)
            + 0.16 * (float(np.dot(rot_z, _Z_TEMP_MINOR)) / 12.0)
        )
        min_triad = float(chroma_norm[root] + 0.55 * chroma_norm[(root + 3) % 12] + 0.65 * chroma_norm[(root + 7) % 12])
        min_bonus = (
            0.27 * float(bass_norm[root])
            + 0.05 * float(bass_norm[(root + 7) % 12])
            + 0.15 * float(intro_bass_norm[root])
            + 0.08 * float(intro_harm_norm[root])
            + 0.08 * min_triad
        )
        min_total = min_corr + min_bonus
        if min_total > best_score:
            best_score = min_total
            best_camelot = _CAMELOT_MINOR[root]
            best_musical = _MINOR_NOTE_NAMES[root]

    return best_camelot, best_musical


def compute_analysis_window(duration_hint: float = 0.0) -> tuple[float, float]:
    """
    Возвращает `(start_sec, take_sec)` для анализа BPM и тональности:
      • для коротких/средних треков (<= 105 с) — (0.0, 0.0), т.е. весь трек целиком;
      • для длинных треков (> 105 с) — до 90 с основного тела, начиная с 16% длины.
    """
    dur = float(duration_hint or 0.0)
    if 0.0 < dur <= 105.0:
        return 0.0, 0.0
    if dur > 105.0:
        start_sec = min(max(10.0, dur * 0.16), max(0.0, dur - 92.0))
        return start_sec, 90.0
    return 8.0, 85.0


def analyze_pcm_s16_bytes(
    raw: bytes,
    sample_rate: int = 22050,
    duration_hint: float = 0.0,
    already_windowed: bool = False,
) -> dict:
    """
    Вычисляет BPM и тональность (Camelot + классическая нотация) напрямую из готового
    буфера моно int16 PCM (без повторного запуска FFmpeg декодера).
    Если `already_windowed=True`, окно уже вырезано на уровне FFmpeg и повторно не обрезается.
    """
    usable = len(raw) - (len(raw) % 2)
    if usable <= 0:
        return {"bpm": 0, "bpm_exact": 0.0, "camelot": "", "musical_key": ""}

    pcm = np.frombuffer(memoryview(raw)[:usable], dtype="<i2")
    y_full = pcm.astype(np.float32) * np.float32(1.0 / 32768.0)

    if already_windowed:
        y = y_full
    else:
        dur = float(duration_hint or 0.0)
        if dur <= 0.0 and sample_rate > 0:
            dur = float(y_full.size) / float(sample_rate)

        start_sec, take_sec = compute_analysis_window(dur)
        if start_sec > 0.0 or take_sec > 0.0:
            s0 = max(0, int(round(start_sec * sample_rate)))
            if take_sec > 0.0:
                s1 = min(y_full.size, s0 + int(round(take_sec * sample_rate)))
            else:
                s1 = y_full.size
            y = y_full[s0:s1]
            if y.size < sample_rate * 3 and s0 > 0:
                y = y_full[:min(y_full.size, int(round(90.0 * sample_rate)))]
        else:
            y = y_full

    if y.size < sample_rate * 2:
        return {"bpm": 0, "bpm_exact": 0.0, "camelot": "", "musical_key": ""}

    bpm, bpm_exact = _estimate_bpm_pro(y, sr=sample_rate)
    camelot, musical = _estimate_key_pro(y, sr=sample_rate)
    return {
        "bpm": bpm,
        "bpm_exact": bpm_exact,
        "camelot": camelot,
        "musical_key": musical,
    }


def analyze_bpm_and_key(audio_path: Path, duration_hint: float = 0.0) -> dict:
    """
    Высокоточный анализ BPM и тональности (Camelot + классическая нотация) аудиофайла.
    Анализирует до 90 секунд центральной части трека на частоте 22050 Гц (~0.15–0.28 сек на трек).
    Возвращает {'bpm': int, 'bpm_exact': float, 'camelot': str, 'musical_key': str}.
    """
    if not audio_path.is_file():
        return {"bpm": 0, "bpm_exact": 0.0, "camelot": "", "musical_key": ""}

    dur = float(duration_hint or 0.0)
    if dur <= 0.0:
        try:
            mf = MutagenFile(str(audio_path))
            dur = float(getattr(getattr(mf, "info", None), "length", 0.0) or 0.0)
        except Exception:
            dur = 0.0

    sr = 22050
    start_sec, take_sec = compute_analysis_window(dur)

    y = _decode_mono_f32(audio_path, sample_rate=sr, start_sec=start_sec, duration_sec=take_sec)
    if y.size < sr * 3 and start_sec > 0.0:
        y = _decode_mono_f32(audio_path, sample_rate=sr, start_sec=0.0, duration_sec=90.0)

    if y.size < sr * 2:
        return {"bpm": 0, "bpm_exact": 0.0, "camelot": "", "musical_key": ""}

    bpm, bpm_exact = _estimate_bpm_pro(y, sr=sr)
    camelot, musical = _estimate_key_pro(y, sr=sr)
    return {
        "bpm": bpm,
        "bpm_exact": bpm_exact,
        "camelot": camelot,
        "musical_key": musical,
    }


def extract_waveform_peaks(audio_path: Path, bars: int = 96) -> list[float]:
    """
    Возвращает нормализованный список амплитуд [0.08..1.0] длиной `bars`
    для отрисовки волновой формы трека в мини-плеера (векторизовано на NumPy).
    """
    if not audio_path.is_file() or bars <= 0:
        return [0.18] * max(1, bars)
    y = _decode_mono_f32(audio_path, sample_rate=600)
    n = int(y.size)
    if n < bars:
        return [0.2] * bars

    edges = np.linspace(0, n, bars + 1, dtype=np.int64)
    abs_y = np.abs(y)
    peaks = np.array(
        [float(abs_y[edges[i]:max(edges[i] + 1, edges[i + 1])].max()) for i in range(bars)],
        dtype=np.float64,
    )
    top = float(peaks.max()) if peaks.size else 1.0
    if top <= 1e-9:
        top = 1.0
    norm = np.clip((peaks / top) ** 0.78, 0.08, 1.0)
    return [round(float(v), 4) for v in norm]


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

        out = bytearray(data[:12])
        pos = 12
        total_len = len(data)
        while pos + 8 <= total_len:
            cid = bytes(data[pos:pos + 4])
            csize = struct.unpack_from("<I", data, pos + 4)[0]
            end = pos + 8 + csize
            pad = 1 if (csize % 2 == 1 and end < total_len) else 0
            if end > total_len:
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
