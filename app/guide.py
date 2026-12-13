"""
guide.py — интерактивный иллюстрированный раздел «Гайд» для SC Downloader (Desktop + Firefox).

Особенности v1.8:
  • Адаптивные кнопки подразделов: при достаточной ширине показывают значок + название,
    а при открытой панели DJ-заметок или узком окне автоматически переходят в компактный
    режим значков (`⚡` | `🦊` | `💿` | `🎛`) с всплывающими подсказками — без обрезки букв;
  • Увеличенные хорошо читаемые шрифты карточек и инфографик.
"""
import tkinter as tk
import customtkinter as ctk

from . import icons
from .fx import AnimatedButton, bind_tooltip
from .i18n import tr

_SECTIONS = ("start", "firefox", "formats", "dj")


class GuidePage(ctk.CTkFrame):
    """Полноценная адаптивная вкладка руководства пользователя по Desktop и расширению Firefox."""

    # Порог в логических (не зависящих от DPI Windows) пикселях:
    # полный заголовок (~465 px) + 4 вкладки с текстом (4×132 = 528 px) + отступы (~46 px) ≈ 1040 px.
    COMPACT_WIDTH_THRESHOLD = 1040

    def __init__(self, master, lang: str = "ru"):
        super().__init__(
            master,
            fg_color="#161922",
            border_width=1,
            border_color="#262b38",
            corner_radius=12,
        )
        self.lang = lang
        self._section = "start"
        self._compact_tabs: bool | None = None
        self._last_raw_w: int = 0
        self._body_labels: list[ctk.CTkLabel] = []
        self._wrap_after: str | None = None
        self._dirty_lang: bool = False
        self._banners = icons.make_guide_illustrations(lang)
        self._build_shell()
        self._render_section()
        self.bind("<Configure>", self._on_configure)

    def _section_specs(self) -> list[tuple[str, str, str]]:
        """Возвращает [(код, значок, полное_название)]."""
        if self.lang == "en":
            return [
                ("start", "⚡", "⚡ Quick Start"),
                ("firefox", "🦊", "🦊 Firefox Add-on"),
                ("formats", "💿", "💿 Formats & AIFF"),
                ("dj", "🎛", "🎛 Splitters & DJ"),
            ]
        return [
            ("start", "⚡", "⚡ Быстрый старт"),
            ("firefox", "🦊", "🦊 Расширение Firefox"),
            ("formats", "💿", "💿 Форматы и AIFF"),
            ("dj", "🎛", "🎛 Сплиттеры и DJ"),
        ]

    def _full_title_for(self, code: str) -> str:
        for c, _ico, full in self._section_specs():
            if c == code:
                return full
        return code

    def _build_shell(self) -> None:
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=18, pady=(14, 8))

        self.title_lbl = ctk.CTkLabel(
            head,
            text=tr("guide_title", self.lang),
            text_color="#f1f5f9",
            font=ctk.CTkFont(size=15, weight="bold"),
            anchor="w",
        )
        self.title_lbl.pack(side="left", fill="x", expand=True)

        self.tabs_box = ctk.CTkFrame(
            head,
            fg_color="#11141c",
            border_width=1,
            border_color="#242b3d",
            corner_radius=10,
        )
        self.tabs_box.pack(side="right", padx=(10, 0))

        self._tab_btns: dict[str, AnimatedButton] = {}
        for code, _ico, full in self._section_specs():
            btn = AnimatedButton(
                self.tabs_box,
                text=full,
                width=118,
                height=30,
                corner_radius=8,
                border_width=1,
                fg_color="#11141c",
                hover_color="#1d2436",
                border_color="#11141c",
                text_color="#cbd5e1",
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda c=code: self._select_section(c),
            )
            btn.pack(side="left", padx=2, pady=2)
            bind_tooltip(btn, lambda c=code: self._full_title_for(c))
            self._tab_btns[code] = btn

        self.scroll = ctk.CTkScrollableFrame(
            self,
            fg_color="#11141c",
            corner_radius=10,
            scrollbar_button_color="#222736",
            scrollbar_button_hover_color="#2c3347",
        )
        self.scroll.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self._sync_tab_buttons(compact=False)

    def _logical_width(self, raw_px: int | None = None) -> int:
        """Переводит физические пиксели Tk `<Configure>` в логические единицы CustomTkinter с учётом DPI."""
        px = int(raw_px if raw_px is not None else self.winfo_width())
        try:
            return int(self._reverse_widget_scaling(px))
        except Exception:
            return px

    def _on_configure(self, e) -> None:
        if e.widget not in (self, getattr(self, "_canvas", None)):
            return
        raw_w = int(self.winfo_width() or e.width)
        if raw_w < 120 or raw_w == self._last_raw_w:
            return
        self._last_raw_w = raw_w
        log_w = self._logical_width(raw_w)
        want_compact = log_w < self.COMPACT_WIDTH_THRESHOLD
        if want_compact != self._compact_tabs:
            self._sync_tab_buttons(compact=want_compact)

        if self._wrap_after is not None:
            try:
                self.after_cancel(self._wrap_after)
            except tk.TclError:
                pass
        self._wrap_after = self.after(90, lambda width=log_w: self._apply_wrap(width))

    def _apply_wrap(self, logical_width: int) -> None:
        self._wrap_after = None
        wrap = max(380, int(logical_width) - 84)
        for lbl in self._body_labels:
            try:
                lbl.configure(wraplength=wrap)
            except tk.TclError:
                pass

    def _sync_tab_buttons(self, compact: bool) -> None:
        self._compact_tabs = compact
        short_hdr = tr("guide_title_short", self.lang) if compact else tr("guide_title", self.lang)
        self.title_lbl.configure(text=short_hdr)
        for code, ico, full in self._section_specs():
            btn = self._tab_btns[code]
            active = code == self._section
            btn.configure(
                text=ico if compact else full,
                width=40 if compact else 132,
            )
            if active:
                btn.set_palette("#25304a", "#2f3d5e", "#38bdf8", "#7dd3fc", "#ffffff")
            else:
                btn.set_palette("#11141c", "#1d2436", "#11141c", "#2d374f", "#cbd5e1")

    def _select_section(self, code: str) -> None:
        if code == self._section:
            return
        self._section = code
        self._sync_tab_buttons(compact=bool(self._compact_tabs))
        self._render_section()

    def apply_language(self, lang: str, *, active: bool = True) -> None:
        """Обновляет язык Гайда: если вкладка скрыта (`active=False`), откладывает перерисовку до открытия."""
        if self.lang == lang and not self._dirty_lang:
            return
        self.lang = lang
        if not active:
            self._dirty_lang = True
            return
        self._dirty_lang = False
        self._banners = icons.make_guide_illustrations(lang)
        self._sync_tab_buttons(compact=bool(self._compact_tabs))
        self._render_section()

    def ensure_language_ready(self) -> None:
        """Дорисовывает отложенную смену языка при переходе пользователя во вкладку «Гайд»."""
        if not self._dirty_lang:
            return
        self._dirty_lang = False
        self._banners = icons.make_guide_illustrations(self.lang)
        self._sync_tab_buttons(compact=bool(self._compact_tabs))
        self._render_section()

    def _make_card(
        self,
        parent,
        title: str,
        body: str,
        *,
        badge: str = "",
        badge_fg: str = "#222736",
        badge_border: str = "#38bdf8",
        badge_text: str = "#bae6fd",
        accent_border: str = "#262e42",
    ) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            parent,
            fg_color="#161b26",
            border_width=1,
            border_color=accent_border,
            corner_radius=10,
        )
        card.pack(fill="x", padx=8, pady=6)

        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(12, 5))

        if badge:
            pill = ctk.CTkFrame(
                top,
                fg_color=badge_fg,
                border_width=1,
                border_color=badge_border,
                corner_radius=7,
            )
            pill.pack(side="left", padx=(0, 10))
            ctk.CTkLabel(
                pill,
                text=badge,
                text_color=badge_text,
                font=ctk.CTkFont(size=11, weight="bold"),
            ).pack(padx=9, pady=2)

        ctk.CTkLabel(
            top,
            text=title,
            text_color="#f8fafc",
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        cur_w = max(420, self._logical_width() - 84)
        lbl = ctk.CTkLabel(
            card,
            text=body,
            text_color="#d8e1ee",
            font=ctk.CTkFont(size=13),
            justify="left",
            anchor="w",
            wraplength=cur_w,
        )
        lbl.pack(fill="x", padx=14, pady=(0, 13))
        self._body_labels.append(lbl)
        return card

    def _render_section(self) -> None:
        self._body_labels.clear()
        for ch in list(self.scroll.winfo_children()):
            ch.destroy()

        en = self.lang == "en"
        if self._section == "start":
            ctk.CTkLabel(self.scroll, text="", image=self._banners["workflow"]).pack(pady=(8, 8))
            if en:
                self._make_card(
                    self.scroll,
                    "1. Instant Paste & Download + True Source Bitrate",
                    "Copy any SoundCloud or YouTube track, set, or playlist URL and click “📋 Paste” — no need to click the text box first. "
                    "Pick MP3 320, WAV, AIFF, or FLAC and hit “⬇ Download” (or “⬇ YT .WAV”). After completion, the status bar and History show the exact source stream chain (e.g. [AAC 256 kbps → AIFF]).",
                    badge="📋 Paste  +  ⬇ Download",
                    badge_fg="#3a1c0d",
                    badge_border="#ff5500",
                    badge_text="#ffd7ba",
                )
                self._make_card(
                    self.scroll,
                    "2. Subscriber High Quality (SC Go+ / YouTube Premium / Yandex Plus)",
                    "Enable “✦ HQ: ON” if you have an active SoundCloud Go+, YouTube Music Premium, or Yandex Plus subscription in your browser (Firefox is recommended on Windows). "
                    "SC Downloader will prioritize official 256–320 kbps high-bitrate streams.",
                    badge="✦ HQ: ON",
                    badge_fg="#20193a",
                    badge_border="#8b5cf6",
                    badge_text="#ddd6fe",
                )
                self._make_card(
                    self.scroll,
                    "3. Multi-Platform Anti-Geoblock Cascade (DRM / Regional Locks)",
                    "If a track is DRM-locked or geo-restricted on SoundCloud and unavailable on YouTube in your country, SC Downloader automatically enriches official ISRC via Deezer and searches open sources with strict ≤ 4s duration verification: Audius (320 kbps) → SoundCloud → Bandcamp → Hearthis.at → Dailymotion → Rutube. Right-click any track → “🌐 Open source” to view where it came from.",
                    badge="🌐 Anti-Geoblock Cascade",
                    badge_fg="#10253b",
                    badge_border="#38bdf8",
                    badge_text="#bae6fd",
                )
                self._make_card(
                    self.scroll,
                    "4. BPM & Musical Keys: Camelot (8A) ⇄ Classical (Am / C)",
                    "With “🎵 BPM/Key: ON”, every downloaded file is analyzed for tempo and harmonic key. "
                    "Click “🎹 Key” in the top bar anytime to switch all tables, Cover Art card, and Mini-Player between DJ Camelot notation (8A, 12B) and standard musical keys (Am, E, C).",
                    badge="🎹 Key: 8A ⇄ Am",
                    badge_fg="#0f292a",
                    badge_border="#14b8a6",
                    badge_text="#99f6e4",
                )
                self._make_card(
                    self.scroll,
                    "5. Hideable Mini-Player & Instant File Unlock (⏏)",
                    "Play tracks from both Library and History! Click “⏏” to release any file lock manually (also unlocked automatically on overwrite/rename/delete), or click “🎧 Player” / “▾” to hide the Mini-Player bar whenever you want extra vertical space.",
                    badge="⏏ Release  ·  🎧 Hide",
                    badge_fg="#112838",
                    badge_border="#38bdf8",
                    badge_text="#bae6fd",
                )
            else:
                self._make_card(
                    self.scroll,
                    "1. Мгновенная вставка, скачивание и «честный битрейт» источника",
                    "Скопируйте ссылку на трек или плейлист SoundCloud / YouTube и сразу нажмите «📋 Вставить». "
                    "Выберите формат (MP3 320, WAV, AIFF, FLAC) и нажмите «⬇ Скачать» либо «⬇ YT .WAV». По завершении программа показывает реальный исходный поток площадки (например: [AAC 256 kbps → AIFF]).",
                    badge="📋 Вставить  +  ⬇ Скачать",
                    badge_fg="#3a1c0d",
                    badge_border="#ff5500",
                    badge_text="#ffd7ba",
                )
                self._make_card(
                    self.scroll,
                    "2. Повышенное качество для подписчиков (SC Go+ / YouTube Premium / Яндекс Плюс)",
                    "Включите переключатель «✦ HQ: ВКЛ», если в вашем браузере оформлена подписка SoundCloud Go+, YouTube Premium или Яндекс Плюс (на Windows рекомендуется «YT: Firefox»). "
                    "Приложение автоматически запросит потоки повышенного битрейта (256–320 kbps).",
                    badge="✦ HQ: ВКЛ",
                    badge_fg="#20193a",
                    badge_border="#8b5cf6",
                    badge_text="#ddd6fe",
                )
                self._make_card(
                    self.scroll,
                    "3. Каскад обхода региональных ограничений (Deezer ISRC + 6 открытых площадок)",
                    "Если трек на SoundCloud закрыт DRM или геоблоком, а на YouTube недоступен в вашей стране, программа автоматически определяет официальный ISRC через Deezer и ищет студийную копию (с проверкой длительности ≤ 4 сек): Audius (320 kbps) → SoundCloud → Bandcamp → Hearthis.at → Dailymotion → Rutube. Пункт ПКМ «🌐 Открыть источник» покажет площадку, откуда скачан трек.",
                    badge="🌐 Анти-геоблок каскад",
                    badge_fg="#10253b",
                    badge_border="#38bdf8",
                    badge_text="#bae6fd",
                )
                self._make_card(
                    self.scroll,
                    "4. Переключение тональностей: Камелот (8A) ⇄ Привычные ноты (Am / C)",
                    "При активном «🎵 BPM/Key: ВКЛ» программа определяет темп и тональность трека. "
                    "Кнопка «🎹 Тон: Камелот / Am·C» мгновенно переключает отображение тональностей в таблице треков, карточке обложки и мини-плеере между колесом Камелота (8A, 10B) и классическими аккордами (Am, D, F#m).",
                    badge="🎹 Тон: 8A ⇄ Am",
                    badge_fg="#0f292a",
                    badge_border="#14b8a6",
                    badge_text="#99f6e4",
                )
                self._make_card(
                    self.scroll,
                    "5. Скрываемый мини-плеер, прослушивание из «Истории» и кнопка «⏏»",
                    "Включайте треки двойным кликом как в «Библиотеке», так и прямо во вкладке «История»! "
                    "Кнопка «⏏» освобождает занятый файл (и это происходит автоматически при перезаписи/переименовании), а кнопка «🎧 Плеер» сверху или «▾» справа на плеере позволяет полностью скрывать мини-плеер.",
                    badge="⏏ Освободить  ·  🎧 Скрыть",
                    badge_fg="#112838",
                    badge_border="#38bdf8",
                    badge_text="#bae6fd",
                )

        elif self._section == "firefox":
            if en:
                self._make_card(
                    self.scroll,
                    "1. Seamless Desktop Bridge (:17891)",
                    "Keep SC Downloader Desktop open in the background — the green “● Firefox Bridge :17891” badge confirms connection. "
                    "In Firefox, inline download buttons appear directly on SoundCloud track cards.",
                    badge="● Firefox Bridge :17891",
                    badge_fg="#0f2d20",
                    badge_border="#22c55e",
                    badge_text="#86efac",
                )
                self._make_card(
                    self.scroll,
                    "2. Clean 4-Section Extension Popup",
                    "Click the SC Downloader icon in Firefox to access 4 organized tabs:\n"
                    "• ⬇ Download — track URL input, active save path, and live download progress;\n"
                    "• 🕘 History — quick access to your downloaded tracks and re-downloads;\n"
                    "• ⚙ Settings — subfolder, shared Desktop sync, Subscriber HQ toggle, and updates;\n"
                    "• 📖 Guide — built-in reference right inside Firefox.",
                    badge="Download · History · Settings · Guide",
                    badge_fg="#112838",
                    badge_border="#38bdf8",
                    badge_text="#bae6fd",
                )
                self._make_card(
                    self.scroll,
                    "3. Shared Sync Folder (Desktop + Firefox)",
                    "Turn on “🔗 Sync: ON” in Desktop to route both Desktop downloads and Firefox Extension downloads into one unified music library folder.",
                    badge="🔗 Sync: ON",
                    badge_fg="#3a1c0d",
                    badge_border="#ff5500",
                    badge_text="#ffd7ba",
                )
            else:
                self._make_card(
                    self.scroll,
                    "1. Локальный мост Desktop ⇄ Firefox (:17891)",
                    "Когда десктопное приложение запущено, горит зелёный индикатор «● Мост Firefox :17891». "
                    "Расширение автоматически обнаруживает мост и передаёт закрытые треки (Go+, DRM, геоблок) в Desktop-движок с автопоиском на YouTube, анализом BPM/Key и очисткой метаданных.",
                    badge="● Мост Firefox :17891",
                    badge_fg="#0f2d20",
                    badge_border="#22c55e",
                    badge_text="#86efac",
                )
                self._make_card(
                    self.scroll,
                    "2. Удобный порядок разделов внутри расширения Firefox",
                    "Окно расширения разделено на 4 вкладки по частоте использования:\n"
                    "• «⬇ Скачать» — быстрая загрузка по ссылке и индикатор прогресса;\n"
                    "• «🕘 История» — список скачанных треков под рукой с повторной загрузкой;\n"
                    "• «⚙ Настройки» — папка, единая синхронизация, HQ по подписке и обновления;\n"
                    "• «📖 Гайд» — встроенная памятка прямо в браузере.",
                    badge="Скачать · История · Настройки · Гайд",
                    badge_fg="#112838",
                    badge_border="#38bdf8",
                    badge_text="#bae6fd",
                )
                self._make_card(
                    self.scroll,
                    "3. Режим единой папки (Desktop + Firefox)",
                    "Нажмите «🔗 Единая: ВКЛ» на верхней панели, чтобы и десктопная программа, и расширение Firefox сохраняли музыку в одну общую папку вашей DJ-медиатеки.",
                    badge="🔗 Единая: ВКЛ",
                    badge_fg="#3a1c0d",
                    badge_border="#ff5500",
                    badge_text="#ffd7ba",
                )

        elif self._section == "formats":
            ctk.CTkLabel(self.scroll, text="", image=self._banners["formats"]).pack(pady=(8, 8))
            if en:
                self._make_card(
                    self.scroll,
                    "Why does AIFF exist and what are its advantages over WAV?",
                    "AIFF (Audio Interchange File Format by Apple) is the #1 lossless choice for club DJs:\n"
                    "1) 100% Identical Uncompressed Studio Audio as WAV: pure PCM audio (16-bit / 44.1 kHz, 1411 kbps) with zero quality loss.\n"
                    "2) Full ID3v2 Tags & High-Res Cover Art: unlike WAV (where players and older CDJs often lose cover art, BPM, or Key), AIFF embeds a standard ID3v2 chunk inside the file.\n"
                    "3) Universal Club Hardware Support (Pioneer CDJ / XDJ): every Pioneer DJ deck, Rekordbox, Serato, Traktor, and DAW natively plays AIFF off a USB stick.",
                    badge="★ AIFF = WAV Audio + Full MP3 Tags",
                    badge_fg="#23193d",
                    badge_border="#a78bfa",
                    badge_text="#ddd6fe",
                    accent_border="#6d28d9",
                )
                self._make_card(
                    self.scroll,
                    "Strict 4-Format Guarantee (MP3 · WAV · FLAC · AIFF)",
                    "SC Downloader strictly outputs only the 4 formats shown in the selector — raw web containers (.webm, .m4a, .opus) are automatically converted via FFmpeg and deleted.",
                    badge="MP3 · WAV · FLAC · AIFF",
                    badge_fg="#112838",
                    badge_border="#38bdf8",
                    badge_text="#bae6fd",
                )
            else:
                self._make_card(
                    self.scroll,
                    "Зачем нужен формат AIFF и в чём его главные преимущества перед WAV?",
                    "AIFF (Audio Interchange File Format от Apple) — это «золотой стандарт» несжатого аудио для диджеев:\n"
                    "1) Звук 1-в-1 как у студийного WAV (без потерь): внутри AIFF хранится чистый несжатый поток PCM (16 бит / 44.1 кГц, 1411 kbps) без какого-либо сжатия.\n"
                    "2) Полноценная обложка и теги ID3v2 (главный плюс над WAV!): у обычного WAV слабая поддержка тегов — многие плееры и деки теряют обложку, BPM и Key. В AIFF встроен полноценный контейнер ID3v2: обложка 500×500, артист, BPM и тональность намертво вшиты в файл!\n"
                    "3) 100% совместимость с Pioneer CDJ / XDJ, Rekordbox, Serato и Traktor: любые клубные проигрыватели читают AIFF с флешки (даже старые CDJ без поддержки FLAC), сразу показывая обложку на экране деки.",
                    badge="★ AIFF = Звук WAV + Теги и Обложка",
                    badge_fg="#23193d",
                    badge_border="#a78bfa",
                    badge_text="#ddd6fe",
                    accent_border="#6d28d9",
                )
                self._make_card(
                    self.scroll,
                    "Строгий контроль 4 форматов (MP3 · WAV · FLAC · AIFF)",
                    "Приложение скачивает и отображает строго 4 студийных формата интерфейса, автоматически конвертируя и удаляя промежуточные веб-контейнеры (.webm / .m4a / .opus).",
                    badge="MP3 · WAV · FLAC · AIFF",
                    badge_fg="#112838",
                    badge_border="#38bdf8",
                    badge_text="#bae6fd",
                )

        else:
            if en:
                self._make_card(
                    self.scroll,
                    "1. Smooth 120 Hz Splitters & Large Cover Art Preview",
                    "Drag any border between Folders, Cover Art, Actions, Tracks, DJ Notes, Top panel, or Mini-Player for butter-smooth resizing (double-click to reset). "
                    "You can stretch the bottom-left Cover Art panel up to a large 440×440 artwork showcase!",
                    badge="⇔ Smooth Splitters + Large Cover",
                    badge_fg="#112838",
                    badge_border="#38bdf8",
                    badge_text="#bae6fd",
                )
                self._make_card(
                    self.scroll,
                    "2. Background Activity Log & Diagnostics",
                    "Need technical details or diagnostics? Open “About → 📋 Activity Log” (kept quietly in the background) to inspect stream bitrates, timings, or open %APPDATA%\\SCDownloader\\logs\\app.log.",
                    badge="📋 Background Log",
                    badge_fg="#1e2433",
                    badge_border="#475569",
                    badge_text="#cbd5e1",
                )
            else:
                self._make_card(
                    self.scroll,
                    "1. Плавное растягивание разделов (120 Гц) и крупная обложка трека",
                    "Тяните любую границу между «Папками», «Обложкой», «Действиями», «Треками», «DJ-заметками» и «Мини-плеером» — сплиттеры работают плавно без рывков (двойной клик сбрасывает размер). "
                    "Область обложки слева можно растянуть вплоть до крупной витрины 440×440 пикселей!",
                    badge="⇔ Плавные сплиттеры + Крупная обложка",
                    badge_fg="#112838",
                    badge_border="#38bdf8",
                    badge_text="#bae6fd",
                )
                self._make_card(
                    self.scroll,
                    "2. Ненавязчивый фоновый журнал работы (Логи)",
                    "Все этапы скачивания, реальный битрейт потока и редкие ошибки аккуратно пишутся в фоновый лог (%APPDATA%\\SCDownloader\\logs\\app.log). Открыть просмотрщик логов можно из раздела «О программе → 📋 Журнал работы».",
                    badge="📋 Фоновый лог",
                    badge_fg="#1e2433",
                    badge_border="#475569",
                    badge_text="#cbd5e1",
                )
