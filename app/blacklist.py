"""
blacklist.py — очистка названий треков и тегов от нежелательных приписок
(например, 'FREE DOWNLOAD', 'FREE DL', '[𝙁𝙍𝙀𝙀 𝘿𝙇]', 'ꜰʀᴇᴇ ᴅʟ', 'ⒻⓇⒺⒺ ⒹⓁ').

Поддерживает позиционно-сохраняющую Unicode-нормализацию:
  • NFKD + удаление комбинируемых диакритических знаков (Mn, Me, Cf);
  • NFKC (математические курсивы/жирные шрифты 𝙁𝙍𝙀𝙀 𝘿𝙇, полноширинные буквы и т.п.);
  • таблица капители, букв в кружках/квадратах и визуальных омоглифов (кириллица/греческий);
  • вырезание найденных совпадений из исходной строки с сохранением оригинального регистра
    остальной части текста и аккуратным схлопыванием пустых скобок [], (), {}, 【】 и т.д.
"""
import re
import unicodedata
from pathlib import Path

from . import db, library

# Дополнительная таблица символов, которые unicodedata.normalize('NFKC') не сводит к ASCII
_FANCY_CHAR_MAP: dict[str, str] = {
    # Латинская капитель (Small Caps)
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f", "ɢ": "g",
    "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n",
    "ᴏ": "o", "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t", "ᴜ": "u",
    "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z", "ꟺ": "m", "ᴎ": "n", "ᴦ": "g",
    # Кириллические визуальные двойники (применяются только в буфере сопоставления!)
    "а": "a", "в": "b", "е": "e", "ё": "e", "з": "3", "и": "u", "к": "k",
    "м": "m", "н": "h", "о": "o", "р": "p", "с": "c", "т": "t", "у": "y",
    "х": "x", "і": "i", "ї": "i", "ј": "j", "ѕ": "s", "ԁ": "d", "ԛ": "q",
    "ԝ": "w",
    # Греческие визуальные двойники
    "α": "a", "β": "b", "ε": "e", "ζ": "z", "η": "n", "ι": "i", "κ": "k",
    "μ": "m", "ν": "v", "ο": "o", "ρ": "p", "τ": "t", "υ": "u", "χ": "x",
    "Α": "a", "Β": "b", "Ε": "e", "Ζ": "z", "Η": "h", "Ι": "i", "Κ": "k",
    "Μ": "m", "Ν": "n", "Ο": "o", "Ρ": "p", "Τ": "t", "Υ": "y", "Χ": "x",
    # Нестандартные тире и пробелы
    "–": "-", "—": "-", "―": "-", "−": "-", "‐": "-", "‑": "-",
    "\u00a0": " ", "\u200b": "", "\u200c": "", "\u200d": "", "\ufeff": "",
}

# Диапазоны букв в кругах, квадратах и региональных индикаторов
def _fill_ranges() -> None:
    # Ⓐ-Ⓩ (0x24B6..0x24CF), ⓐ-ⓩ (0x24D0..0x24E9)
    for idx in range(26):
        ch = chr(ord("a") + idx)
        _FANCY_CHAR_MAP[chr(0x24B6 + idx)] = ch
        _FANCY_CHAR_MAP[chr(0x24D0 + idx)] = ch
        # Negative Circled Latin Capital 🅐-🅩 (0x1F150..0x1F169)
        _FANCY_CHAR_MAP[chr(0x1F150 + idx)] = ch
        # Squared Latin Capital 🄰-🅉 (0x1F130..0x1F149)
        _FANCY_CHAR_MAP[chr(0x1F130 + idx)] = ch
        # Negative Squared Latin Capital 🅰-🆉 (0x1F170..0x1F189)
        _FANCY_CHAR_MAP[chr(0x1F170 + idx)] = ch
        # Regional Indicator Symbols 🇦-🇿 (0x1F1E6..0x1F1FF)
        _FANCY_CHAR_MAP[chr(0x1F1E6 + idx)] = ch


_fill_ranges()

# Скобки, которые удаляются, если после вырезания шаблона внутри ничего осмысленного не осталось
_EMPTY_BRACKETS_RE = re.compile(
    r"\s*(?:\[\s*[^\w\u0400-\u04FF]*\s*\]|\(\s*[^\w\u0400-\u04FF]*\s*\)|\{\s*[^\w\u0400-\u04FF]*\s*\}|【\s*[^\w\u0400-\u04FF]*\s*】|«\s*[^\w\u0400-\u04FF]*\s*»)"
)
_DANGLING_SEP_RE = re.compile(r"(?:^\s*[-–—|•·/:]+\s*|\s*[-–—|•·/:]+\s*$)")


def _char_to_canonical(ch: str) -> str:
    """Преобразует один исходный символ в канонический вид для поиска (строчный)."""
    if ch in _FANCY_CHAR_MAP:
        return _FANCY_CHAR_MAP[ch]
    # Убираем невидимые/комбинируемые знаки (залго-диакритика, модификаторы)
    if unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return ""
    decomposed = unicodedata.normalize("NFKD", ch)
    stripped = "".join(c for c in decomposed if unicodedata.category(c) not in ("Mn", "Me", "Cf"))
    nfkc = unicodedata.normalize("NFKC", stripped)
    out: list[str] = []
    for c in nfkc.lower():
        if c in _FANCY_CHAR_MAP:
            out.append(_FANCY_CHAR_MAP[c])
        elif unicodedata.category(c) not in ("Mn", "Me", "Cf"):
            out.append(c)
    return "".join(out)


def _normalize_with_map(text: str) -> tuple[str, list[tuple[int, int]]]:
    """
    Возвращает (каноническая_строка, карта_позиций), где карта_позиций[k] = (orig_start, orig_end)
    указывает диапазон в исходной строке `text`, породивший k-й символ канонической строки.
    """
    norm_chars: list[str] = []
    pos_map: list[tuple[int, int]] = []
    for i, ch in enumerate(text):
        canon = _char_to_canonical(ch)
        if not canon:
            continue
        for c in canon:
            norm_chars.append(c)
            pos_map.append((i, i + 1))
    return "".join(norm_chars), pos_map


def normalize_for_match(text: str) -> str:
    """Публичная канонизация текста для предпросмотра и тестов."""
    canon, _ = _normalize_with_map(text or "")
    return re.sub(r"\s+", " ", canon).strip()


def _build_pattern_regex(pattern: str) -> re.Pattern | None:
    """
    Строит регулярное выражение по канонизированному шаблону.
    Защита от ложных срабатываний: буквенно-цифровые края требуют границы слова.
    Для шаблонов из ≥ 4 алфавитно-цифровых символов также допускается разрядка пробелами/точками.
    """
    canon_pat = normalize_for_match(pattern)
    if not canon_pat:
        return None

    parts: list[str] = []
    alnum_count = sum(1 for c in canon_pat if c.isalnum())
    allow_spaced = alnum_count >= 4

    tokens = canon_pat.split(" ")
    for t_idx, tok in enumerate(tokens):
        if t_idx > 0:
            parts.append(r"[\s._\-]*")
        if allow_spaced and tok.isalnum() and len(tok) >= 2:
            parts.append(r"[\s.]*".join(re.escape(c) for c in tok))
        else:
            parts.append(re.escape(tok))

    body = "".join(parts)
    if canon_pat[0].isalnum():
        body = r"(?<![0-9a-zа-яё])" + body
    if canon_pat[-1].isalnum():
        body = body + r"(?![0-9a-zа-яё])"
    return re.compile(body, re.I)


def strip_blacklisted(text: str, patterns: list[str] | None = None) -> str:
    """
    Удаляет из `text` все совпадения из чёрного списка (включая нестандартные Unicode-шрифты),
    схлопывает пустые скобки и лишние разделители, сохраняя исходное написание остального текста.
    """
    if not text or not patterns:
        return (text or "").strip()

    canon, pos_map = _normalize_with_map(text)
    if not canon:
        return text.strip()

    # Сортируем шаблоны по длине (более длинные сначала), чтобы 'FREE DOWNLOAD' срабатывал раньше 'DOWNLOAD'
    compiled: list[re.Pattern] = []
    for p in sorted((str(x).strip() for x in patterns if str(x).strip()), key=len, reverse=True):
        rx = _build_pattern_regex(p)
        if rx is not None:
            compiled.append(rx)

    if not compiled:
        return text.strip()

    cut_ranges: list[tuple[int, int]] = []
    for rx in compiled:
        for m in rx.finditer(canon):
            s_idx, e_idx = m.start(), m.end()
            if s_idx >= e_idx or e_idx > len(pos_map):
                continue
            orig_s = pos_map[s_idx][0]
            orig_e = pos_map[e_idx - 1][1]
            # Захватываем trailing-диакритику, прикреплённую к последнему удалённому символу
            while orig_e < len(text) and unicodedata.category(text[orig_e]) in ("Mn", "Me", "Cf"):
                orig_e += 1
            cut_ranges.append((orig_s, orig_e))

    if not cut_ranges:
        return text.strip()

    # Объединяем пересекающиеся диапазоны
    cut_ranges.sort()
    merged: list[list[int]] = []
    for s, e in cut_ranges:
        if not merged or s > merged[-1][1]:
            merged.append([s, e])
        else:
            merged[-1][1] = max(merged[-1][1], e)

    pieces: list[str] = []
    cursor = 0
    for s, e in merged:
        if cursor < s:
            pieces.append(text[cursor:s])
        cursor = e
    if cursor < len(text):
        pieces.append(text[cursor:])

    result = "".join(pieces)
    # Убираем пустые скобки вроде '[]' после '[𝙁𝙍𝙀𝙀 𝘿𝙇]'
    prev = None
    while prev != result:
        prev = result
        result = _EMPTY_BRACKETS_RE.sub("", result)
    result = re.sub(r"\s{2,}", " ", result).strip()
    result = _DANGLING_SEP_RE.sub("", result).strip()
    return result


def clean_meta_dict(meta: dict, patterns: list[str] | None = None) -> dict:
    """Очищает поля метаданных ('title', 'artist', 'album') от фраз из чёрного списка."""
    if not meta or not patterns:
        return meta
    out = dict(meta)
    orig_title = (out.get("title") or "").strip()
    if orig_title:
        cleaned_title = strip_blacklisted(orig_title, patterns)
        if cleaned_title:
            out["title"] = cleaned_title
    for key in ("artist", "album"):
        val = (out.get(key) or "").strip()
        if val:
            cleaned = strip_blacklisted(val, patterns)
            if cleaned:
                out[key] = cleaned
    return out


def apply_blacklist_to_folder(folder: Path, root: Path, patterns: list[str]) -> int:
    """
    Применяет текущий чёрный список к уже скачанным аудиофайлам в папке `folder`:
    очищает имя файла на диске (через library.rename + db.update_path) и заголовок/артиста в тегах.
    Возвращает количество обновлённых файлов.
    """
    if not patterns or not folder.is_dir():
        return 0
    # Импорт локально во избежание циклических зависимостей при старте
    from mutagen import File as MutagenFile

    updated = 0
    for p in list(folder.iterdir()):
        if not p.is_file() or p.suffix.lower() not in library.AUDIO_EXT:
            continue
        changed = False
        new_stem = strip_blacklisted(p.stem, patterns)
        target_path = p
        if new_stem and new_stem != p.stem:
            try:
                safe_stem = library.clean_name(new_stem)
                if safe_stem != p.stem:
                    cand = library.rename(p, safe_stem)
                    db.update_path(str(p), str(cand))
                    target_path = cand
                    changed = True
            except Exception:
                pass

        # Чистим встроенные теги (MP3 / WAV / AIFF / FLAC)
        ext_low = target_path.suffix.lower()
        if ext_low in (".mp3", ".wav", ".aiff", ".aif"):
            try:
                audio = MutagenFile(str(target_path))
                if audio is not None and getattr(audio, "tags", None):
                    tags = audio.tags
                    tag_changed = False
                    for frame_id in ("TIT2", "TPE1", "TALB"):
                        frame = tags.get(frame_id)
                        if frame and getattr(frame, "text", None):
                            old_txt = str(frame.text[0])
                            new_txt = strip_blacklisted(old_txt, patterns)
                            if new_txt and new_txt != old_txt:
                                frame.text[0] = new_txt
                                tag_changed = True
                    if tag_changed:
                        tags.save(str(target_path), v2_version=3)
                        changed = True
            except Exception:
                pass
        elif ext_low == ".flac":
            try:
                audio = MutagenFile(str(target_path))
                if audio is not None and getattr(audio, "tags", None):
                    tag_changed = False
                    for vkey in ("title", "artist", "album"):
                        vals = audio.tags.get(vkey)
                        if vals:
                            old_txt = str(vals[0])
                            new_txt = strip_blacklisted(old_txt, patterns)
                            if new_txt and new_txt != old_txt:
                                audio.tags[vkey] = [new_txt]
                                tag_changed = True
                    if tag_changed:
                        audio.save()
                        changed = True
            except Exception:
                pass

        if changed:
            updated += 1
    return updated
