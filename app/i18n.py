"""
i18n.py — локализация десктопного приложения SC Downloader (Русский / English).

Все пользовательские строки интерфейса (ui.py), загрузчика (downloader.py)
и файловой библиотеки (library.py) собраны здесь, чтобы язык переключался мгновенно
без перезапуска программы.
"""
from . import config

STRINGS: dict[str, dict[str, str]] = {
    "ru": {
        # Ошибки библиотеки (library.py)
        "lib_bad_name": 'Название не должно быть пустым и содержать символы  < > : " / \\ | ? *',
        "lib_folder_exists": "Такая папка уже существует",
        "lib_item_exists": "Элемент с таким именем уже существует",
        "lib_cannot_delete_root": "Эту папку удалить нельзя",
        "lib_outside_root": "Нельзя выходить за пределы корневой папки",
        "lib_cannot_move_root": "Корневую папку перемещать нельзя",
        "lib_cannot_move_into_self": "Нельзя переместить папку внутрь самой себя",
        "lib_cannot_rename_root": "Корневую папку переименовать нельзя",

        # Причины ограничений и ошибки загрузчика (downloader.py)
        "restr_geo": "недоступен в вашем регионе",
        "restr_snip": "доступен только как 30-сек превью (SoundCloud Go+)",
        "restr_drm": "защищён DRM",
        "restr_no_streams": "не имеет открытых аудиопотоков",
        "restr_unavailable": "недоступен",
        "err_unavailable_label": " (лейбл: {label})",
        "err_unavailable": (
            "Трек {reason} на SoundCloud{by}, а точное совпадение "
            "на YouTube (по названию и длительности) не найдено."
        ),
        "err_404": "Трек не найден: он удалён, скрыт автором или ссылка неверная.",
        "err_network": "Нет соединения с интернетом или сайт не отвечает. Попробуйте ещё раз.",
        "err_no_open_stream": "Нет открытого аудиопотока",
        "err_playlists_unsupported": "Плейлисты/сеты пока не поддерживаются — вставьте ссылку на один трек",
        "err_yt_playlists_unsupported": "Плейлисты пока не поддерживаются — вставьте ссылку на один ролик",
        "err_not_a_track": "Это ссылка не на трек (например, на профиль). Откройте нужный трек и скопируйте его ссылку",
        "err_invalid_url": "Вставьте ссылку на трек SoundCloud или YouTube",
        "err_yt_signin": (
            "YouTube запросил вход в аккаунт (защита от ботов). Войдите в YouTube в Firefox/Chrome/Edge "
            "и выберите этот браузер в меню «YT cookies» (или режим «Авто»), чтобы программа использовала вашу сессию."
        ),

        # Этапы прогресса загрузчика (downloader.py)
        "dl_downloading": "{prefix}Скачивание…",
        "dl_converting": "{prefix}Конвертация в MP3 {bitrate} kbps…",
        "dl_sc_resolving": "SoundCloud: получаю информацию о треке…",
        "dl_writing_tags": "Запись тегов и обложки…",
        "dl_writing_sc_tags": "Запись тегов и обложки SoundCloud…",
        "dl_searching_yt": "🔒 Трек {reason} → ищу на YouTube: {artist} - {title}…",
        "dl_found_yt": "Найдено на YouTube (разница {diff:.1f} сек) → скачиваю…",
        "dl_searching_alt": "Ищу открытую копию на альтернативных площадках (SoundCloud / Bandcamp / Dailymotion)…",
        "dl_found_alt": "Найдено на {provider} (разница {diff:.1f} сек) → скачиваю…",
        "dl_yt_cookies_retry": "YouTube запросил авторизацию → пробую сессию браузера ({browser})…",
        "dl_yt_resolving": "YouTube: получаю информацию…",
        "dl_yt_to_sc": "Видео недоступно → скачиваю с SoundCloud: {artist} - {title}…",

        # Шапка и карточка ввода (ui.py)
        "bridge_online": "● Мост Firefox :{port}",
        "bridge_offline": "○ Мост выключен",
        "url_placeholder": "Вставьте ссылку на трек SoundCloud или YouTube…",
        "btn_paste": "Вставить",
        "btn_download": "⬇ Скачать",
        "save_to": "Сохранять в:  {path}",
        "save_to_sync": "🔗 Единая папка (Desktop + Firefox):  {path}",
        "sync_btn_off": "🔗 Единая папка: ВЫКЛ",
        "sync_btn_on": "🔗 Единая папка: ВКЛ",
        "sync_pick_btn": "📂 Сменить",
        "dlg_choose_sync_folder": "Выберите единую папку для сохранения треков (Desktop + Firefox)",
        "msg_sync_enabled": "Режим единой папки включён: {path}",
        "msg_sync_disabled": "Режим единой папки выключен (обычное сохранение)",
        "yt_cookies_prefix": "YT: {mode}",
        "yt_mode_auto": "YT: Авто",
        "yt_mode_firefox": "YT: Firefox",
        "yt_mode_chrome": "YT: Chrome",
        "yt_mode_edge": "YT: Edge",
        "yt_mode_brave": "YT: Brave",
        "yt_mode_off": "YT: Без cookies",
        "status_ready": "Готов к работе",

        # Навигация и тулбары
        "tab_library": "Библиотека",
        "tab_history": "История",
        "tb_new_folder": "+ Папка",
        "tb_rename": "Переименовать",
        "tb_move": "Переместить",
        "tb_delete": "Удалить",
        "tb_refresh": "↻ Обновить",
        "tb_explorer": "Проводник",
        "tb_root": "Папка…",
        "tb_redownload": "Скачать повторно",
        "tb_copy_link": "Копировать ссылку",
        "tb_clear_history": "Очистить историю",

        # Карточки и таблицы
        "card_folders": "ПАПКИ",
        "card_tracks": "ТРЕКИ",
        "card_history": "ИСТОРИЯ",
        "sort_label": "Сортировка:",
        "sort_fallback": "Сортировка",
        "btn_clear_sel": "Снять",
        "selected_badge": "✓ Выбрано: {count}",
        "tracks_count": "{count} шт.",
        "hist_count": "{count} зап.",
        "root_suffix": "{name} (корень)",
        "hist_hint": "Повторное скачивание сохраняет трек в папку, выбранную в «Библиотеке».",

        # Колонки таблиц
        "col_track_name": "Название (перетащите на папку)",
        "col_track_dur": "Длит.",
        "col_track_bitrate": "Битрейт",
        "col_track_size": "МБ",
        "col_track_date": "Дата",
        "col_hist_title": "Название",
        "col_hist_artist": "Автор",
        "col_hist_date": "Дата",
        "col_hist_status": "Статус",

        # Пресеты сортировки
        "sort_tr_name_asc": "Имя (А–Я)",
        "sort_tr_name_desc": "Имя (Я–А)",
        "sort_tr_date_desc": "Дата (новые)",
        "sort_tr_date_asc": "Дата (старые)",
        "sort_tr_size_desc": "Размер (большие)",
        "sort_tr_size_asc": "Размер (малые)",
        "sort_tr_dur_desc": "Длительность",
        "sort_tr_bitrate_desc": "Битрейт",
        "sort_hi_date_desc": "Сначала новые",
        "sort_hi_date_asc": "Сначала старые",
        "sort_hi_title_asc": "Название (А–Я)",
        "sort_hi_artist_asc": "Автор (А–Я)",
        "sort_hi_status_asc": "По статусу",

        # Статусы истории
        "st_ok": "✓ SoundCloud",
        "st_ok_yt": "✓ SC → YouTube",
        "st_ok_alt": "✓ SC → Альтерн.",
        "st_ok_direct_yt": "✓ YouTube",
        "st_ok_sc_fb": "✓ YouTube → SC",
        "st_drm": "🔒 Недоступен",
        "st_error": "✗ Ошибка",

        # Контекстные меню
        "ctx_open": "▶ Открыть",
        "ctx_move_to": "📂 Переместить в…",
        "ctx_rename": "✏ Переименовать",
        "ctx_delete": "🗑 Удалить",
        "ctx_new_subfolder": "➕ Новая подпапка",
        "ctx_delete_folder": "🗑 Удалить папку",
        "ctx_open_explorer": "🗁 Открыть в проводнике",
        "ctx_redownload": "⬇ Скачать повторно",
        "ctx_copy_link": "🔗 Копировать ссылку",
        "ctx_delete_hist": "🗑 Удалить из истории",

        # Диалоги и уведомления
        "picker_default_title": "Выберите папку",
        "picker_choose": "Выбрать",
        "picker_cancel": "Отмена",
        "picker_move_tracks": "Переместить в папку",
        "picker_move_folder": "Переместить «{name}» в папку",
        "dlg_new_folder_title": "Новая папка",
        "dlg_new_folder_prompt": "Новая папка внутри «{name}».\nНазвание:",
        "dlg_rename_title": "Переименовать",
        "dlg_rename_folder_prompt": "Новое название папки:",
        "dlg_rename_track_prompt": "Новое название трека:",
        "dlg_choose_root": "Выберите корневую папку для музыки",
        "ask_del_hist": "Удалить выбранные записи ({count} шт.) из истории?\n(Файлы не удаляются)",
        "ask_clear_hist": "Очистить всю историю скачиваний ({count} записей)?\n(Скачанные аудиофайлы на диске не удаляются)",
        "ask_del_folder": "Удалить папку «{name}» со всем содержимым?\nОна будет перемещена в Корзину.",
        "ask_del_tracks": "Удалить треков: {count}?\nОни будут перемещены в Корзину.",
        "msg_paste_first": "Сначала вставьте ссылку на трек",
        "msg_queued": "В очереди: {count} — начинаю…",
        "msg_pending_suffix": "  (ещё в очереди: {count})",
        "msg_bridge_timeout": "Превышено время ожидания загрузки (120 сек)",
        "msg_select_hist": "Выберите запись в истории",
        "msg_copied_links": "Скопировано ссылок: {count}",
        "msg_deleted_hist": "Удалено из истории: {count} шт.",
        "msg_hist_already_empty": "История уже пуста",
        "msg_hist_cleared": "История скачиваний очищена",
        "msg_error_prefix": "✗ Ошибка: {msg}",
        "msg_select_one_track": "Выберите один трек",
        "msg_select_tracks_move": "Выберите трек(и) для перемещения",
        "msg_deleted_trash": "Удалено в Корзину: {count} шт.",
        "msg_moved": "Перемещено: {count} → {dest}",
        "done_yt_fallback_note": (
            "На SoundCloud трек {reason} → звук скачан с YouTube "
            "({url}, разница длительности {diff:.1f} сек), теги и обложка — с SoundCloud"
        ),
        "done_yt_fallback_shown": "✓ Готово (SC → YouTube): {name}",
        "done_alt_fallback_note": (
            "На SoundCloud трек {reason} → звук скачан с {provider} "
            "({url}, разница длительности {diff:.1f} сек), теги и обложка — с SoundCloud"
        ),
        "done_alt_fallback_shown": "✓ Готово (SC → {provider}): {name}",
        "done_yt_sc_note": "Скачано с YouTube, обложка и теги — с SoundCloud",
        "done_yt_note": "Скачано с YouTube",
        "done_yt_shown": "✓ Готово (YouTube): {name}",
        "done_sc_fb_note": "Видео недоступно на YouTube → звук скачан с SoundCloud ({url})",
        "done_sc_fb_shown": "✓ Готово (YouTube → SC): {name}",
        "done_sc_shown": "✓ Готово: {name}",
    },
    "en": {
        # Library errors (library.py)
        "lib_bad_name": 'Name cannot be empty or contain characters  < > : " / \\ | ? *',
        "lib_folder_exists": "A folder with this name already exists",
        "lib_item_exists": "An item with this name already exists",
        "lib_cannot_delete_root": "Cannot delete this folder",
        "lib_outside_root": "Cannot move items outside the library root",
        "lib_cannot_move_root": "Cannot move the library root folder",
        "lib_cannot_move_into_self": "Cannot move a folder into itself",
        "lib_cannot_rename_root": "Cannot rename the library root folder",

        # Restrictions & downloader errors (downloader.py)
        "restr_geo": "not available in your region",
        "restr_snip": "available only as a 30s preview (SoundCloud Go+)",
        "restr_drm": "DRM-protected",
        "restr_no_streams": "missing open audio streams",
        "restr_unavailable": "unavailable",
        "err_unavailable_label": " (label: {label})",
        "err_unavailable": (
            "Track is {reason} on SoundCloud{by}, and no matching copy "
            "(by title and duration) was found on YouTube."
        ),
        "err_404": "Track not found: removed, private, or invalid URL.",
        "err_network": "No internet connection or server is unreachable. Please try again.",
        "err_no_open_stream": "No open audio stream available",
        "err_playlists_unsupported": "Playlists/sets are not supported yet — paste a single track URL",
        "err_yt_playlists_unsupported": "Playlists are not supported yet — paste a single video URL",
        "err_not_a_track": "This URL is not a track (e.g. a profile). Open a track and copy its URL",
        "err_invalid_url": "Paste a SoundCloud or YouTube track URL",
        "err_yt_signin": (
            "YouTube requested sign-in (bot check). Sign in to YouTube in Firefox/Chrome/Edge "
            "and select that browser in the “YT cookies” menu (or keep Auto) so the app uses your browser session."
        ),

        # Downloader progress stages
        "dl_downloading": "{prefix}Downloading…",
        "dl_converting": "{prefix}Converting to MP3 {bitrate} kbps…",
        "dl_sc_resolving": "SoundCloud: fetching track info…",
        "dl_writing_tags": "Writing ID3 tags & cover art…",
        "dl_writing_sc_tags": "Writing SoundCloud ID3 tags & cover art…",
        "dl_searching_yt": "🔒 Track {reason} → searching YouTube: {artist} - {title}…",
        "dl_found_yt": "Found on YouTube ({diff:.1f}s diff) → downloading…",
        "dl_searching_alt": "Searching alternative open sources (SoundCloud / Bandcamp / Dailymotion)…",
        "dl_found_alt": "Found on {provider} ({diff:.1f}s diff) → downloading…",
        "dl_yt_cookies_retry": "YouTube requested sign-in → retrying with {browser} session…",
        "dl_yt_resolving": "YouTube: fetching video info…",
        "dl_yt_to_sc": "Video unavailable → downloading from SoundCloud: {artist} - {title}…",

        # Header & hero card (ui.py)
        "bridge_online": "● Firefox Bridge :{port}",
        "bridge_offline": "○ Bridge offline",
        "url_placeholder": "Paste a SoundCloud or YouTube track URL…",
        "btn_paste": "Paste",
        "btn_download": "⬇ Download",
        "save_to": "Save to:  {path}",
        "save_to_sync": "🔗 Sync folder (Desktop + Firefox):  {path}",
        "sync_btn_off": "🔗 Sync folder: OFF",
        "sync_btn_on": "🔗 Sync folder: ON",
        "sync_pick_btn": "📂 Change",
        "dlg_choose_sync_folder": "Choose shared sync folder for tracks (Desktop + Firefox)",
        "msg_sync_enabled": "Sync folder enabled: {path}",
        "msg_sync_disabled": "Sync folder disabled (standard folders restored)",
        "yt_cookies_prefix": "YT: {mode}",
        "yt_mode_auto": "YT: Auto",
        "yt_mode_firefox": "YT: Firefox",
        "yt_mode_chrome": "YT: Chrome",
        "yt_mode_edge": "YT: Edge",
        "yt_mode_brave": "YT: Brave",
        "yt_mode_off": "YT: No cookies",
        "status_ready": "Ready",

        # Navigation & toolbars
        "tab_library": "Library",
        "tab_history": "History",
        "tb_new_folder": "+ Folder",
        "tb_rename": "Rename",
        "tb_move": "Move",
        "tb_delete": "Delete",
        "tb_refresh": "↻ Refresh",
        "tb_explorer": "Explorer",
        "tb_root": "Root…",
        "tb_redownload": "Redownload",
        "tb_copy_link": "Copy URL",
        "tb_clear_history": "Clear history",

        # Cards & tables
        "card_folders": "FOLDERS",
        "card_tracks": "TRACKS",
        "card_history": "HISTORY",
        "sort_label": "Sort:",
        "sort_fallback": "Sort",
        "btn_clear_sel": "Clear",
        "selected_badge": "✓ Selected: {count}",
        "tracks_count": "{count} tracks",
        "hist_count": "{count} items",
        "root_suffix": "{name} (root)",
        "hist_hint": "Redownloading saves the track into the folder currently selected in Library.",

        # Table columns
        "col_track_name": "Title (drag onto a folder)",
        "col_track_dur": "Dur.",
        "col_track_bitrate": "Bitrate",
        "col_track_size": "MB",
        "col_track_date": "Date",
        "col_hist_title": "Title",
        "col_hist_artist": "Artist",
        "col_hist_date": "Date",
        "col_hist_status": "Status",

        # Sort presets
        "sort_tr_name_asc": "Name (A–Z)",
        "sort_tr_name_desc": "Name (Z–A)",
        "sort_tr_date_desc": "Date (newest)",
        "sort_tr_date_asc": "Date (oldest)",
        "sort_tr_size_desc": "Size (largest)",
        "sort_tr_size_asc": "Size (smallest)",
        "sort_tr_dur_desc": "Duration",
        "sort_tr_bitrate_desc": "Bitrate",
        "sort_hi_date_desc": "Newest first",
        "sort_hi_date_asc": "Oldest first",
        "sort_hi_title_asc": "Title (A–Z)",
        "sort_hi_artist_asc": "Artist (A–Z)",
        "sort_hi_status_asc": "By status",

        # History statuses
        "st_ok": "✓ SoundCloud",
        "st_ok_yt": "✓ SC → YouTube",
        "st_ok_alt": "✓ SC → Alt Source",
        "st_ok_direct_yt": "✓ YouTube",
        "st_ok_sc_fb": "✓ YouTube → SC",
        "st_drm": "🔒 Restricted",
        "st_error": "✗ Error",

        # Context menus
        "ctx_open": "▶ Open",
        "ctx_move_to": "📂 Move to…",
        "ctx_rename": "✏ Rename",
        "ctx_delete": "🗑 Delete",
        "ctx_new_subfolder": "➕ New subfolder",
        "ctx_delete_folder": "🗑 Delete folder",
        "ctx_open_explorer": "🗁 Show in Explorer",
        "ctx_redownload": "⬇ Redownload",
        "ctx_copy_link": "🔗 Copy URL",
        "ctx_delete_hist": "🗑 Remove from history",

        # Dialogs & notifications
        "picker_default_title": "Choose folder",
        "picker_choose": "Select",
        "picker_cancel": "Cancel",
        "picker_move_tracks": "Move to folder",
        "picker_move_folder": 'Move "{name}" to folder',
        "dlg_new_folder_title": "New folder",
        "dlg_new_folder_prompt": 'New folder inside "{name}".\nFolder name:',
        "dlg_rename_title": "Rename",
        "dlg_rename_folder_prompt": "New folder name:",
        "dlg_rename_track_prompt": "New track name:",
        "dlg_choose_root": "Choose music library root folder",
        "ask_del_hist": "Remove selected entries ({count}) from history?\n(Audio files on disk are kept)",
        "ask_clear_hist": "Clear entire download history ({count} entries)?\n(Downloaded audio files on disk are kept)",
        "ask_del_folder": 'Delete folder "{name}" and all its contents?\nIt will be moved to the Recycle Bin.',
        "ask_del_tracks": "Delete {count} track(s)?\nThey will be moved to the Recycle Bin.",
        "msg_paste_first": "Paste a track URL first",
        "msg_queued": "Queued: {count} — starting…",
        "msg_pending_suffix": "  ({count} more in queue)",
        "msg_bridge_timeout": "Download timed out (120s)",
        "msg_select_hist": "Select a history entry",
        "msg_copied_links": "Copied URLs: {count}",
        "msg_deleted_hist": "Removed from history: {count}",
        "msg_hist_already_empty": "History is already empty",
        "msg_hist_cleared": "Download history cleared",
        "msg_error_prefix": "✗ Error: {msg}",
        "msg_select_one_track": "Select a single track",
        "msg_select_tracks_move": "Select track(s) to move",
        "msg_deleted_trash": "Moved to Recycle Bin: {count}",
        "msg_moved": "Moved: {count} → {dest}",
        "done_yt_fallback_note": (
            "Track is {reason} on SoundCloud → audio downloaded from YouTube "
            "({url}, {diff:.1f}s duration diff), ID3 tags & cover art from SoundCloud"
        ),
        "done_yt_fallback_shown": "✓ Done (SC → YouTube): {name}",
        "done_alt_fallback_note": (
            "Track is {reason} on SoundCloud → audio downloaded from {provider} "
            "({url}, {diff:.1f}s duration diff), ID3 tags & cover art from SoundCloud"
        ),
        "done_alt_fallback_shown": "✓ Done (SC → {provider}): {name}",
        "done_yt_sc_note": "Downloaded from YouTube, cover art & ID3 tags from SoundCloud",
        "done_yt_note": "Downloaded from YouTube",
        "done_yt_shown": "✓ Done (YouTube): {name}",
        "done_sc_fb_note": "Video unavailable on YouTube → audio downloaded from SoundCloud ({url})",
        "done_sc_fb_shown": "✓ Done (YouTube → SC): {name}",
        "done_sc_shown": "✓ Done: {name}",
    },
}


def tr(key: str, lang: str | None = None, **kwargs) -> str:
    """Возвращает локализованную строку по ключу для текущего (или переданного) языка."""
    code = config.normalize_lang(lang) if lang else config.get_lang()
    table = STRINGS.get(code) or STRINGS["ru"]
    template = table.get(key) or STRINGS["ru"].get(key) or key
    return template.format(**kwargs) if kwargs else template


def track_sort_presets(lang: str | None = None) -> list[tuple[str, str, bool]]:
    """Локализованные пресеты сортировки таблицы треков."""
    return [
        (tr("sort_tr_name_asc", lang), "name", False),
        (tr("sort_tr_name_desc", lang), "name", True),
        (tr("sort_tr_date_desc", lang), "date", True),
        (tr("sort_tr_date_asc", lang), "date", False),
        (tr("sort_tr_size_desc", lang), "size", True),
        (tr("sort_tr_size_asc", lang), "size", False),
        (tr("sort_tr_dur_desc", lang), "dur", True),
        (tr("sort_tr_bitrate_desc", lang), "bitrate", True),
    ]


def track_col_titles(lang: str | None = None) -> dict[str, str]:
    """Заголовки колонок таблицы треков."""
    return {
        "name": tr("col_track_name", lang),
        "dur": tr("col_track_dur", lang),
        "bitrate": tr("col_track_bitrate", lang),
        "size": tr("col_track_size", lang),
        "date": tr("col_track_date", lang),
    }


def hist_sort_presets(lang: str | None = None) -> list[tuple[str, str, bool]]:
    """Локализованные пресеты сортировки таблицы истории."""
    return [
        (tr("sort_hi_date_desc", lang), "date", True),
        (tr("sort_hi_date_asc", lang), "date", False),
        (tr("sort_hi_title_asc", lang), "title", False),
        (tr("sort_hi_artist_asc", lang), "artist", False),
        (tr("sort_hi_status_asc", lang), "status", False),
    ]


def hist_col_titles(lang: str | None = None) -> dict[str, str]:
    """Заголовки колонок таблицы истории."""
    return {
        "title": tr("col_hist_title", lang),
        "artist": tr("col_hist_artist", lang),
        "date": tr("col_hist_date", lang),
        "status": tr("col_hist_status", lang),
    }


def history_status_map(lang: str | None = None) -> dict[str, tuple[str, str | None]]:
    """Карта статусов истории: код из БД → (отображаемая подпись, цвет строки)."""
    return {
        "ok":           (tr("st_ok", lang), None),
        "ok_yt":        (tr("st_ok_yt", lang), "#60a5fa"),
        "ok_alt":       (tr("st_ok_alt", lang), "#38bdf8"),
        "ok_direct_yt": (tr("st_ok_direct_yt", lang), "#34d399"),
        "ok_sc_fb":     (tr("st_ok_sc_fb", lang), "#60a5fa"),
        "drm":          (tr("st_drm", lang), "#fbbf24"),
        "error":        (tr("st_error", lang), "#f87171"),
    }


def yt_cookies_labels(lang: str | None = None) -> list[tuple[str, str]]:
    """Локализованные варианты настройки cookies для YouTube: [(код, подпись)]."""
    return [
        ("auto", tr("yt_mode_auto", lang)),
        ("firefox", tr("yt_mode_firefox", lang)),
        ("chrome", tr("yt_mode_chrome", lang)),
        ("edge", tr("yt_mode_edge", lang)),
        ("brave", tr("yt_mode_brave", lang)),
        ("off", tr("yt_mode_off", lang)),
    ]
