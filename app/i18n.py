"""
i18n.py — локализация десктопного приложения SC Downloader (Русский / English).

Все пользовательские строки интерфейса (ui.py), загрузчика (downloader.py),
встроенного плеера (player.py), панели заметок (notes.py) и библиотеки (library.py)
собраны здесь, чтобы язык переключался мгновенно без перезапуска программы.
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
            "Трек {reason} на SoundCloud{by}, а точное совпадение (по названию и длительности) "
            "не найдено ни на YouTube, ни на открытых площадках (Audius / Bandcamp / Hearthis / Dailymotion / Rutube)."
        ),
        "err_404": "Трек не найден: он удалён, скрыт автором или ссылка неверная.",
        "err_network": "Нет соединения с интернетом или сайт не отвечает. Попробуйте ещё раз.",
        "err_no_open_stream": "Нет открытого аудиопотока",
        "err_playlists_unsupported": "Обнаружен плейлист/сет — открываю выбор треков…",
        "err_yt_playlists_unsupported": "Обнаружен плейлист — открываю выбор треков…",
        "err_not_a_track": "Это ссылка не на трек (например, на профиль). Откройте нужный трек и скопируйте его ссылку",
        "err_invalid_url": "Вставьте ссылку на трек или плейлист SoundCloud / YouTube",
        "err_yt_signin": (
            "YouTube запросил вход в аккаунт (защита от ботов). Рекомендуется войти в YouTube в Firefox "
            "и выбрать «YT: Firefox» (или «YT: Авто»), так как Chrome/Edge в Windows блокируют доступ к cookies."
        ),
        "warn_chromium_cookies": (
            "💡 Подсказка: {browser} в Windows шифрует/блокирует БД cookies (App-Bound Encryption). "
            "Для стабильного HQ-режима и обхода проверки YouTube рекомендуется использовать Firefox."
        ),

        # Этапы прогресса загрузчика (downloader.py)
        "dl_downloading": "{prefix}Скачивание…",
        "dl_converting": "{prefix}Конвертация в MP3 {bitrate} kbps…",
        "dl_converting_wav": "{prefix}Конвертация в WAV (PCM без сжатия)…",
        "dl_converting_aiff": "{prefix}Конвертация в AIFF (PCM для CDJ/Rekordbox)…",
        "dl_converting_flac": "{prefix}Конвертация в FLAC (Lossless)…",
        "dl_analyzing_audio": "Анализ BPM и тональности (Camelot Key)…",
        "dl_sc_resolving": "SoundCloud: получаю информацию о треке…",
        "dl_writing_tags": "Запись тегов и обложки…",
        "dl_writing_sc_tags": "Запись тегов и обложки SoundCloud…",
        "dl_searching_yt": "🔒 Трек {reason} → ищу на YouTube: {artist} - {title}…",
        "dl_found_yt": "Найдено на YouTube (разница {diff:.1f} сек) → скачиваю…",
        "dl_searching_alt": "Ищу открытую копию без геоблоков (Audius / SoundCloud / Bandcamp / Hearthis.at / Dailymotion / Rutube)…",
        "dl_found_alt": "Найдено на {provider} (разница {diff:.1f} сек) → скачиваю…",
        "dl_yt_cookies_retry": "YouTube запросил авторизацию → пробую сессию браузера ({browser})…",
        "dl_yt_resolving": "YouTube: получаю информацию…",
        "dl_yt_to_sc": "Видео недоступно → скачиваю с SoundCloud: {artist} - {title}…",
        "dl_playlist_loading": "Загружаю список треков плейлиста/сета…",

        # Шапка, самообновление и карточка ввода (ui.py)
        "bridge_online": "● Мост браузера :{port}",
        "bridge_offline": "○ Мост выключен",
        "btn_check_update": "↻ Обновить",
        "btn_checking_update": "Проверка…",
        "btn_update_available": "✦ Обновить до v{ver}",
        "msg_update_available": "Доступна новая версия v{ver}! Нажмите кнопку обновления для установки в 1 клик.",
        "msg_update_latest": "У вас установлена актуальная версия v{ver}",
        "msg_update_failed": "Не удалось проверить обновления: {err}",
        "ask_self_update": (
            "Доступна новая версия SC Downloader v{ver}!\n\n"
            "• Нажмите «Да», чтобы автоматически скачать, проверить и установить обновление в 1 клик.\n"
            "• Нажмите «Нет», чтобы открыть страницу релиза на GitHub в браузере."
        ),
        "msg_self_update_dev": "Архив v{ver} скачан, проверен и открыт в Проводнике (режим исходного кода).",
        "msg_self_update_err": "Автоустановка не удалась ({err}). Открываю страницу релиза на GitHub…",
        "url_placeholder": "Вставьте ссылку на трек или плейлист SoundCloud / YouTube…",
        "btn_paste": "📋 Вставить",
        "msg_pasted": "Ссылка вставлена из буфера обмена",
        "msg_clipboard_empty": "Буфер обмена пуст — сначала скопируйте ссылку",
        "btn_download": "⬇ Скачать",
        "btn_download_wav": "⬇ YT .WAV",
        "msg_wav_youtube_only": "Кнопка «YT .WAV» предназначена для ссылок YouTube и SoundCloud",
        "fmt_mp3": "MP3 320",
        "fmt_wav": "WAV",
        "fmt_aiff": "AIFF",
        "fmt_flac": "FLAC",
        "bpm_btn_on": "🎵 BPM/Key: ВКЛ",
        "bpm_btn_off": "🎵 BPM/Key: ВЫКЛ",
        "msg_bpm_enabled": "Автоанализ BPM и тональности (Camelot Key) при скачивании включён",
        "msg_bpm_disabled": "Автоанализ BPM и тональности выключен",
        "key_mode_camelot": "🎹 Тон: Камелот",
        "key_mode_musical": "🎹 Тон: Am / C",
        "msg_key_camelot": "Отображение тональностей: колесо Камелота (8A, 12B…)",
        "msg_key_musical": "Отображение тональностей: привычные музыкальные ноты (Am, E, C…)",
        "hq_btn_on": "✦ HQ: ВКЛ",
        "hq_btn_off": "✦ HQ: ВЫКЛ",
        "msg_hq_enabled": "HQ режим включён: сессия браузера (SC Go+ / YT Premium / Яндекс Плюс)",
        "msg_hq_disabled": "HQ режим выключен (стандартное качество)",
        "save_to": "Сохранять в:  {path}",
        "save_to_sync": "🔗 Единая папка (Desktop + Браузер):  {path}",
        "sync_btn_off": "🔗 Единая: ВЫКЛ",
        "sync_btn_on": "🔗 Единая: ВКЛ",
        "sync_pick_btn": "📂 Сменить",
        "dlg_choose_sync_folder": "Выберите единую папку для сохранения треков (Desktop + Браузер)",
        "dlg_choose_bridge_folder": "Выберите папку на ПК для сохранения треков из браузера",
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

        # Навигация, вертикальная панель и кнопка папки
        "tab_library": "Библиотека",
        "tab_history": "История",
        "tab_blacklist": "Чёрный список",
        "tab_guide": "Гайд",
        "tab_about": "О программе",
        "guide_title": "📖 Гайд по использованию SC Downloader (Desktop + Браузер)",
        "guide_title_short": "📖 Гайд SC Downloader",
        "btn_open_dl_folder": "📂 Открыть папку",
        "btn_toggle_notes": "🗒 DJ-заметки",
        "btn_toggle_notes_on": "🗒 DJ-заметки ●",
        "btn_toggle_notes_off": "🗒 DJ-заметки ○",
        "btn_toggle_player_on": "🎧 Плеер ●",
        "btn_toggle_player_off": "🎧 Плеер ○",
        "act_sec_library": "ПАПКА И БИБЛИОТЕКА",
        "act_sec_selection": "ДЕЙСТВИЯ",
        "act_sel_none": "Выберите трек или папку",
        "act_sel_tracks": "Выбрано треков: {count}",
        "act_play": "▶ В мини-плеер",
        "act_bpm_key": "🎵 BPM и тон…",
        "tb_new_folder": "➕ Новая папка",
        "tb_rename": "✏ Переименовать",
        "tb_move": "📂 Переместить",
        "tb_delete": "🗑 Удалить",
        "tb_refresh": "↻ Обновить",
        "tb_explorer": "Проводник",
        "tb_root": "⚙ Корень…",
        "tb_redownload": "Скачать повторно",
        "tb_play_hist": "▶ В плеер",
        "tb_copy_link": "Копировать ссылку",
        "tb_clear_history": "Очистить историю",
        "search_placeholder": "🔍 Поиск в папке…",
        "last_dl_prefix": "✦ Только что скачан:",
        "last_dl_play": "▶ Слушать",
        "last_dl_folder": "📂 В папке",

        # Встроенный мини-плеер (player.py)
        "player_idle_title": "Мини-плеер готов",
        "player_idle_sub": "Двойной клик по треку или «▶ В мини-плеер»",
        "player_released_sub": "Плеер освобождён — файл свободен для любых действий",
        "msg_player_released": "Плеер освобождён — аудиофайл больше не занят",

        # Карточка обложки выбранного трека (левая колонка)
        "cover_card_title": "ОБЛОЖКА ТРЕКА",
        "cover_empty_title": "Нажмите на трек",
        "cover_empty_sub": "Обложка появится здесь",

        # Краткие всплывающие подсказки при наведении (Hover Tooltips)
        "tip_update_btn": "Проверить выход новой версии SC Downloader (или установить обновление в 1 клик)",
        "tip_paste": "Вставить ссылку из буфера обмена сразу без клика в поле ввода",
        "tip_format": "Выбрать формат сохранения аудио: MP3 320, WAV, AIFF или FLAC",
        "tip_download": "Скачать трек или плейлист в выбранном формате",
        "tip_download_wav": "Быстро скачать ссылку сразу в несжатом студийном формате .WAV",
        "tip_bpm_toggle": "Включить или выключить автоопределение темпа (BPM) и тональности при скачивании",
        "tip_key_notation": "Переключить вид тональностей: Камелот (8A, 12B) ⇄ классические ноты (Am, E, C)",
        "tip_hq_toggle": "Повышенное качество для подписчиков SoundCloud Go+, YouTube Premium и Яндекс Плюс через сессию браузера",
        "tip_yt_cookies": "Выбор браузера для авторизации на YouTube (рекомендуется Firefox)",
        "tip_sync_toggle": "Единая папка сохранения для Desktop-приложения и браузерного расширения (Firefox / Chrome)",
        "tip_sync_pick": "Выбрать путь к единой общей папке для треков",
        "tip_open_dl_folder": "Открыть текущую папку скачанных треков в Проводнике Windows",
        "tip_toggle_notes": "Показать или скрыть правую панель стикеров DJ-заметок",
        "tip_new_folder": "Создать новую подпапку внутри выбранной папки библиотеки",
        "tip_refresh_lib": "Пересканировать папки и обновить список треков с диска",
        "tip_change_root": "Изменить главную корневую папку музыкальной библиотеки",
        "tip_play_mini": "Запустить выбранный трек во встроенном мини-плеере снизу",
        "tip_bpm_key_edit": "Пересчитать BPM и тональность новым DSP-движком или задать вручную",
        "tip_move": "Переместить выбранные треки или папку в другую папку библиотеки",
        "tip_rename": "Переименовать выбранный файл трека или папку",
        "tip_delete": "Безопасно удалить выбранные треки или папку в Корзину Windows",
        "tip_last_play": "Прослушать только что скачанный трек в мини-плеере",
        "tip_last_folder": "Открыть папку в Проводнике и сразу подсветить скачанный файл",
        "tip_clear_sel": "Снять выделение со всех отмеченных галочками строк",
        "tip_hist_redownload": "Скачать выбранный трек из истории заново в текущую папку",
        "tip_hist_copy": "Скопировать исходную ссылку трека в буфер обмена",
        "tip_hist_delete": "Удалить выбранные записи из журнала истории (файлы останутся на диске)",
        "tip_hist_clear": "Полностью очистить журнал истории загрузок",
        "tip_bl_add": "Добавить фразу в чёрный список для автоочистки названий и тегов",
        "tip_bl_clean_folder": "Очистить имена файлов и теги уже скачанных треков в текущей папке",
        "tip_backup_export": "Сохранить настройки, чёрный список и DJ-заметки в JSON-файл",
        "tip_backup_import": "Восстановить настройки, фильтры и DJ-заметки из файла резервной копии",
        "tip_player_prev": "Предыдущий трек в текущей папке",
        "tip_player_play": "Воспроизведение / Пауза",
        "tip_player_next": "Следующий трек в текущей папке",
        "tip_player_stop": "Остановить воспроизведение и вернуться в начало трека",
        "tip_player_eject": "Освободить плеер: выгрузить трек и снять блокировку файла в Windows",
        "tip_player_mute": "Включить или выключить звук мини-плеера",
        "tip_player_volume": "Плавная регулировка громкости мини-плеера",
        "tip_notes_add": "Создать новый стикер заметки для DJ-сета",
        "tip_notes_save": "Принудительно сохранить все заметки и обновить .txt файлы",
        "tip_notes_open_dir": "Открыть папку со всеми сохранёнными .txt заметками в Проводнике",
        "tip_notes_add_group": "Создать новую группу (рубрику) для заметок",
        "tip_toggle_player": "Показать или скрыть нижнюю панель встроенного мини-плеера",
        "tip_player_hide": "Скрыть панель мини-плеера (вернуть можно кнопкой «🎧 Плеер» или двойным кликом по треку)",
        "tip_hist_play": "Запустить выбранный трек из истории во встроенном мини-плеере",
        "tip_cover_open": "Открыть обложку крупно (Esc или клик вне обложки — закрыть)",
        "cover_viewer_close": "Закрыть",
        "ctx_open_cover": "🖼 Открыть обложку",
        "ctx_open_source": "🌐 Открыть источник трека ↗",
        "ctx_open_source_named": "🌐 Открыть источник ({provider}) ↗",
        "ctx_open_origin_named": "🔗 Исходная ссылка ({provider}) ↗",
        "msg_source_not_found": "Ссылка на источник для этого файла не найдена в истории или тегах",
        "tip_logs_btn": "Открыть диагностический журнал работы приложения (Логи)",
        "tip_logs_back": "Вернуться назад",
        "msg_hist_file_missing": "Аудиофайл не найден на диске — нажмите «Скачать повторно»",
        "stream_quality_badge": "  [{chain}]",
        "hist_stream_prefix": "Тракт потока: {chain}",
        "logs_btn_subtle": "📋 Логи",
        "about_logs_btn": "📋 Журнал работы (Логи)",
        "logs_title": "📋 Журнал работы приложения (фоновая диагностика)",
        "logs_filter_all": "Все события",
        "logs_filter_err": "Ошибки и предупреждения",
        "logs_copy_btn": "📋 Копировать",
        "logs_copied_btn": "✓ Скопировано",
        "logs_open_dir_btn": "📂 Папка логов",
        "logs_clear_btn": "Очистить",
        "logs_file_prefix": "Файл журнала (авторотация 1 МБ):",
        "logs_empty": "В текущем сеансе пока нет записей выбранного уровня.",

        # Окно выбора треков плейлиста (PlaylistPickerDialog)
        "pl_dlg_title": "Плейлист / Сет: {title}",
        "pl_select_all": "☑ Выбрать все",
        "pl_select_none": "☐ Снять все",
        "pl_download_btn": "⬇ Скачать выбранные ({count})",
        "pl_col_num": "№",
        "pl_col_title": "Артист — Название",
        "pl_col_dur": "Длит.",
        "pl_subdir_chk": "Сохранять в подпапку с названием плейлиста",
        "pl_queued_msg": "Добавлено треков из плейлиста в очередь: {count}",

        # Контекстное меню ПКМ
        "ctx_open": "▶ Слушать в мини-плеере",
        "ctx_open_ext": "↗ Открыть во внешнем плеере",
        "ctx_open_track_folder": "📂 Открыть папку с треком",
        "ctx_add_to_note": "🗒 В DJ-заметки",
        "ctx_bpm_key": "🎵 BPM и тональность…",
        "bpm_dlg_title": "Анализ и правка BPM / Тональности",
        "bpm_dlg_batch_sub": "Выбрано треков: {count}",
        "bpm_dlg_auto_btn": "⚡ Пересчитать авто (DSP-движок)",
        "bpm_dlg_auto_batch_btn": "⚡ Авто-пересчёт для всех ({count} шт.)",
        "bpm_dlg_analyzing": "⏳ Анализ аудио…",
        "bpm_dlg_exact_hint": "Точный темп DSP: {bpm:.2f} BPM  ·  Тон: {cam} ({mus})",
        "bpm_dlg_lbl_bpm": "Темп (BPM):",
        "bpm_dlg_lbl_key": "Тональность (Камелот · Нота):",
        "bpm_dlg_batch_hint": "Для пакетной ручной замены заполните нужное поле (пустое поле не перезаписывается).",
        "bpm_dlg_save": "💾 Сохранить в теги",
        "bpm_invalid_value": "Введите корректный BPM от 30 до 300",
        "msg_bpm_key_saved": "✓ Обновлены BPM/Key: {info}",
        "msg_bpm_batch_progress": "🎵 Анализ BPM/Key ({done}/{total}): {name}…",
        "msg_bpm_batch_done": "✓ Пересчитаны BPM и тональность для треков: {count}",
        "ctx_move_to": "📂 Переместить в…",
        "ctx_rename": "✏ Переименовать",
        "ctx_delete": "🗑 Удалить в корзину",
        "ctx_new_subfolder": "➕ Новая подпапка",
        "ctx_delete_folder": "🗑 Удалить папку",
        "ctx_open_explorer": "📂 Открыть в проводнике",
        "ctx_redownload": "⬇ Скачать повторно",
        "ctx_play_hist": "▶ Слушать в мини-плеере",
        "ctx_open_hist_folder": "📂 Показать в папке",
        "ctx_copy_link": "🔗 Копировать ссылку",
        "ctx_delete_hist": "🗑 Удалить из истории",

        # Раздел «Чёрный список метаданных» и Резервное копирование
        "bl_title": "Чёрный список метаданных и Бэкап (только Desktop)",
        "bl_desc": (
            "Фразы из списка автоматически вырезаются из названий файлов и тегов (.mp3, .wav, .aiff, .flac) при скачивании. "
            "Распознаются также нестандартные Unicode-шрифты (например, [𝙁𝙍𝙀𝙀 𝘿𝙇], капитель ꜰʀᴇᴇ ᴅʟ и омоглифы)."
        ),
        "bl_input_ph": "Введите фразу для удаления (например: FREE DOWNLOAD, OUT NOW)…",
        "bl_add_btn": "+ Добавить",
        "bl_short_warn_ask": (
            "Фраза «{phrase}» очень короткая или часто встречается в обычных названиях треков "
            "(например, Mix / Edit / VIP / Live).\n\n"
            "Её добавление может случайно обрезать настоящие названия песен.\n"
            "Всё равно добавить фильтр?"
        ),
        "bl_presets_lbl": "Быстрые шаблоны:",
        "bl_active_lbl": "Активные фильтры ({count}):",
        "bl_empty": "Список фильтров пуст. Добавьте фразу выше.",
        "bl_test_title": "Проверка распознавания нестандартных символов",
        "bl_test_ph": "Вставьте пример названия (например: Artist - Track [𝙁𝙍𝙀𝙀 𝘿𝙇])…",
        "bl_test_sample": "Paulskye - Moi... Lolita (PAULSKYE Remix) [𝙁𝙍𝙀𝙀 𝘿𝙇]",
        "bl_test_result": "После очистки:  {result}",
        "bl_clean_folder_btn": "✨ Очистить файлы в папке",
        "bl_cleaned_msg": "Очищено файлов и тегов в папке: {count}",
        "backup_export_btn": "📤 Экспорт бэкапа",
        "backup_import_btn": "📥 Импорт бэкапа",
        "backup_export_ok": "Резервная копия настроек, фильтров и DJ-заметок сохранена: {name}",
        "backup_import_ok": "Бэкап успешно восстановлен (фильтров: {bl}, заметок: {notes})",
        "backup_err": "Не удалось обработать файл бэкапа: {err}",

        # Раздел «О программе» и GitHub
        "about_title": "О программе SC Downloader",
        "about_desc": (
            "Современное приложение для скачивания треков и плейлистов SoundCloud и YouTube "
            "в форматах MP3 320 kbps, WAV, AIFF и FLAC с автоопределением BPM и Camelot Key, "
            "встроенным мини-плеером со звуковой волной, DJ-заметками и мостом для браузеров (Firefox / Chrome)."
        ),
        "about_author": "Автор: Van-Dokku",
        "about_github_btn": "GitHub Releases ↗",
        "about_profile_btn": "Профиль GitHub ↗",
        "about_install_upd_btn": "⚡ Скачать и установить v{ver}",
        "about_update_status_ok": "Версия актуальна (v{ver})",
        "about_update_status_new": "Доступно обновление: v{ver} — доступна автоустановка в 1 клик!",
        "about_update_status_idle": "Нажмите «Проверить обновления», чтобы узнать о новых версиях",
        "about_check_btn": "↻ Проверить обновления",

        # Панель DJ-заметок (notes.py)
        "notes_title": "🗒 DJ-заметки",
        "notes_open_dir_btn": "📂",
        "notes_add_btn": "+ Заметка",
        "notes_save_btn": "💾 Сохр.",
        "notes_saved_btn": "✓ Сохр.",
        "notes_all_groups": "Все группы",
        "notes_sort_group": "По группам",
        "notes_sort_newest": "Сначала новые",
        "notes_sort_color": "По цвету",
        "notes_swipe_hint": "Смахните шапку заметки вбок для удаления · 📂 — все в Проводнике",
        "notes_drop_delete": "🗑 Отпустите, чтобы удалить",
        "notes_undo": "↶ Отменить",
        "notes_click_to_write": "Нажмите, чтобы написать заметку для сета…",
        "notes_show_more": "Показать ещё ({count})…",
        "notes_empty": "Пока нет заметок для DJ-сета.\nНажмите «+ Заметка» или ПКМ по треку → «В DJ-заметки».",
        "notes_new_group_title": "Новая группа заметок",
        "notes_new_group_prompt": "Название группы (например: 🎛 Intro / Outro):",
        "notes_starter_text": "Идея сета: начать с атмосферного интро 124 BPM (8A), затем плавно поднять энергию к пику.",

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
        "col_track_bpm": "BPM",
        "col_track_key": "Key",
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
        "sort_tr_bpm_asc": "BPM (возр.)",
        "sort_tr_bpm_desc": "BPM (убыв.)",
        "sort_tr_key_asc": "Тональность (Key)",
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
        "msg_paste_first": "Сначала вставьте ссылку на трек или плейлист",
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
        "done_yt_alt_fallback_note": (
            "Видео недоступно на YouTube → звук скачан с {provider} "
            "({url}, разница длительности {diff:.1f} сек)"
        ),
        "done_yt_alt_fallback_shown": "✓ Готово (YT → {provider}): {name}",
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
            "Track is {reason} on SoundCloud{by}, and no matching copy (by title and duration) "
            "was found on YouTube or open sources (Audius / Bandcamp / Hearthis / Dailymotion / Rutube)."
        ),
        "err_404": "Track not found: removed, private, or invalid URL.",
        "err_network": "No internet connection or server is unreachable. Please try again.",
        "err_no_open_stream": "No open audio stream available",
        "err_playlists_unsupported": "Playlist/set detected — opening track selector…",
        "err_yt_playlists_unsupported": "Playlist detected — opening track selector…",
        "err_not_a_track": "This URL is not a track (e.g. a profile). Open a track and copy its URL",
        "err_invalid_url": "Paste a SoundCloud or YouTube track/playlist URL",
        "err_yt_signin": (
            "YouTube requested sign-in (bot check). Using Firefox (“YT: Firefox” or “YT: Auto”) is recommended "
            "because Chrome/Edge lock cookies on Windows."
        ),
        "warn_chromium_cookies": (
            "💡 Tip: {browser} on Windows locks/encrypts cookies via App-Bound Encryption. "
            "Use Firefox for reliable HQ subscriber streams and YouTube authentication."
        ),

        # Downloader progress stages
        "dl_downloading": "{prefix}Downloading…",
        "dl_converting": "{prefix}Converting to MP3 {bitrate} kbps…",
        "dl_converting_wav": "{prefix}Converting to uncompressed WAV…",
        "dl_converting_aiff": "{prefix}Converting to AIFF (CDJ/Rekordbox PCM)…",
        "dl_converting_flac": "{prefix}Converting to FLAC (Lossless)…",
        "dl_analyzing_audio": "Analyzing BPM & Camelot Key…",
        "dl_sc_resolving": "SoundCloud: fetching track info…",
        "dl_writing_tags": "Writing tags & cover art…",
        "dl_writing_sc_tags": "Writing SoundCloud tags & cover art…",
        "dl_searching_yt": "🔒 Track {reason} → searching YouTube: {artist} - {title}…",
        "dl_found_yt": "Found on YouTube ({diff:.1f}s diff) → downloading…",
        "dl_searching_alt": "Searching geo-free open sources (Audius / SoundCloud / Bandcamp / Hearthis.at / Dailymotion / Rutube)…",
        "dl_found_alt": "Found on {provider} ({diff:.1f}s diff) → downloading…",
        "dl_yt_cookies_retry": "YouTube requested sign-in → retrying with {browser} session…",
        "dl_yt_resolving": "YouTube: fetching video info…",
        "dl_yt_to_sc": "Video unavailable → downloading from SoundCloud: {artist} - {title}…",
        "dl_playlist_loading": "Fetching playlist / set tracks…",

        # Header, self-updater & hero card (ui.py)
        "bridge_online": "● Browser Bridge :{port}",
        "bridge_offline": "○ Bridge offline",
        "btn_check_update": "↻ Update",
        "btn_checking_update": "Checking…",
        "btn_update_available": "✦ Update to v{ver}",
        "msg_update_available": "New version v{ver} is available! Click update for 1-click install.",
        "msg_update_latest": "You are running the latest version v{ver}",
        "msg_update_failed": "Update check failed: {err}",
        "ask_self_update": (
            "SC Downloader v{ver} is available!\n\n"
            "• Click “Yes” to automatically download, verify, and install the update in 1 click.\n"
            "• Click “No” to open the GitHub Releases page in your browser."
        ),
        "msg_self_update_dev": "Release v{ver} downloaded, verified, and opened in Explorer (source mode).",
        "msg_self_update_err": "Auto-install failed ({err}). Opening GitHub Releases…",
        "url_placeholder": "Paste a SoundCloud or YouTube track or playlist URL…",
        "btn_paste": "📋 Paste",
        "msg_pasted": "URL pasted from clipboard",
        "msg_clipboard_empty": "Clipboard is empty — copy a URL first",
        "btn_download": "⬇ Download",
        "btn_download_wav": "⬇ YT .WAV",
        "msg_wav_youtube_only": "“YT .WAV” button works with YouTube and SoundCloud links",
        "fmt_mp3": "MP3 320",
        "fmt_wav": "WAV",
        "fmt_aiff": "AIFF",
        "fmt_flac": "FLAC",
        "bpm_btn_on": "🎵 BPM/Key: ON",
        "bpm_btn_off": "🎵 BPM/Key: OFF",
        "msg_bpm_enabled": "Automatic BPM & Camelot Key analysis enabled",
        "msg_bpm_disabled": "Automatic BPM & Camelot Key analysis disabled",
        "key_mode_camelot": "🎹 Key: Camelot",
        "key_mode_musical": "🎹 Key: Am / C",
        "msg_key_camelot": "Key display mode: Camelot Wheel (8A, 12B…)",
        "msg_key_musical": "Key display mode: Standard Musical Keys (Am, E, C…)",
        "hq_btn_on": "✦ HQ: ON",
        "hq_btn_off": "✦ HQ: OFF",
        "msg_hq_enabled": "HQ mode enabled: using browser session (SC Go+ / YT Premium / Yandex Plus)",
        "msg_hq_disabled": "HQ mode disabled (standard quality)",
        "save_to": "Save to:  {path}",
        "save_to_sync": "🔗 Sync folder (Desktop + Browser):  {path}",
        "sync_btn_off": "🔗 Sync: OFF",
        "sync_btn_on": "🔗 Sync: ON",
        "sync_pick_btn": "📂 Change",
        "dlg_choose_sync_folder": "Choose shared sync folder for tracks (Desktop + Browser)",
        "dlg_choose_bridge_folder": "Choose PC folder for saving tracks from browser",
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
        "tab_blacklist": "Blacklist",
        "tab_guide": "Guide",
        "tab_about": "About",
        "guide_title": "📖 SC Downloader User Guide (Desktop + Browser)",
        "guide_title_short": "📖 SC Downloader Guide",
        "btn_open_dl_folder": "📂 Open Folder",
        "btn_toggle_notes": "🗒 DJ Notes",
        "btn_toggle_notes_on": "🗒 DJ Notes ●",
        "btn_toggle_notes_off": "🗒 DJ Notes ○",
        "btn_toggle_player_on": "🎧 Player ●",
        "btn_toggle_player_off": "🎧 Player ○",
        "act_sec_library": "FOLDER & LIBRARY",
        "act_sec_selection": "ACTIONS",
        "act_sel_none": "Select a track or folder",
        "act_sel_tracks": "Selected tracks: {count}",
        "act_play": "▶ Mini-Player",
        "act_bpm_key": "🎵 BPM & Key…",
        "tb_new_folder": "➕ New folder",
        "tb_rename": "✏ Rename",
        "tb_move": "📂 Move",
        "tb_delete": "🗑 Delete",
        "tb_refresh": "↻ Refresh",
        "tb_explorer": "Explorer",
        "tb_root": "⚙ Root…",
        "tb_redownload": "Redownload",
        "tb_play_hist": "▶ Play",
        "tb_copy_link": "Copy URL",
        "tb_clear_history": "Clear history",
        "search_placeholder": "🔍 Filter in folder…",
        "last_dl_prefix": "✦ Just downloaded:",
        "last_dl_play": "▶ Play",
        "last_dl_folder": "📂 Show in folder",

        # Built-in Mini-Player (player.py)
        "player_idle_title": "Mini-Player ready",
        "player_idle_sub": "Double-click a track or click “▶ Mini-Player”",
        "player_released_sub": "Player unloaded — audio file handle released",
        "msg_player_released": "Player unloaded — audio file is now unlocked",

        # Cover Art preview card (left column)
        "cover_card_title": "TRACK COVER",
        "cover_empty_title": "Click a track",
        "cover_empty_sub": "Cover art appears here",

        # Hover Tooltips
        "tip_update_btn": "Check for a newer SC Downloader release (or run 1-click self-update)",
        "tip_paste": "Paste URL from clipboard immediately without clicking the input box",
        "tip_format": "Select output audio format: MP3 320, WAV, AIFF, or FLAC",
        "tip_download": "Download track or playlist in the selected format",
        "tip_download_wav": "One-click download directly as uncompressed studio .WAV",
        "tip_bpm_toggle": "Toggle automatic BPM & musical key detection on download",
        "tip_key_notation": "Switch key display between Camelot Wheel (8A, 12B) and standard musical keys (Am, E, C)",
        "tip_hq_toggle": "Subscriber High Quality mode (SC Go+ / YT Premium / Yandex Plus) using browser session",
        "tip_yt_cookies": "Select browser cookies source for YouTube authentication (Firefox recommended)",
        "tip_sync_toggle": "Use one shared download folder for Desktop app and browser extension (Firefox / Chrome)",
        "tip_sync_pick": "Choose the shared sync folder path",
        "tip_open_dl_folder": "Open the current download folder in Windows Explorer",
        "tip_toggle_notes": "Show or hide the DJ Sticky Notes right panel",
        "tip_new_folder": "Create a new subfolder inside the selected library folder",
        "tip_refresh_lib": "Rescan library folders and refresh the track list from disk",
        "tip_change_root": "Change the root music library directory",
        "tip_play_mini": "Load and play the selected track in the bottom Mini-Player",
        "tip_bpm_key_edit": "Re-analyze BPM & Key with the pro DSP engine or override manually",
        "tip_move": "Move selected track(s) or folder into another library folder",
        "tip_rename": "Rename the selected track file or folder",
        "tip_delete": "Move selected track(s) or folder safely to the Recycle Bin",
        "tip_last_play": "Play the newly downloaded track in the Mini-Player",
        "tip_last_folder": "Open Windows Explorer with the downloaded file highlighted",
        "tip_clear_sel": "Uncheck all selected items in the list",
        "tip_hist_redownload": "Redownload selected history entry into the active folder",
        "tip_hist_copy": "Copy original track URL to clipboard",
        "tip_hist_delete": "Remove selected entries from history (files on disk are kept)",
        "tip_hist_clear": "Clear the entire download history log",
        "tip_bl_add": "Add phrase to metadata blacklist for automatic title & tag cleaning",
        "tip_bl_clean_folder": "Clean filenames and tags of existing tracks in the current folder",
        "tip_backup_export": "Export settings, blacklist, and DJ Notes to a JSON backup file",
        "tip_backup_import": "Import settings, blacklist, and DJ Notes from a JSON backup file",
        "tip_player_prev": "Previous track in current folder",
        "tip_player_play": "Play / Pause",
        "tip_player_next": "Next track in current folder",
        "tip_player_stop": "Stop playback and rewind to start",
        "tip_player_eject": "Release player: unload track and free the file lock in Windows",
        "tip_player_mute": "Mute / Unmute Mini-Player",
        "tip_player_volume": "Smooth real-time Mini-Player volume control",
        "tip_notes_add": "Create a new sticky note for your DJ set",
        "tip_notes_save": "Save all notes immediately and sync .txt files",
        "tip_notes_open_dir": "Open folder containing all exported .txt notes in Explorer",
        "tip_notes_add_group": "Create a new note group / category",
        "tip_toggle_player": "Show or hide the bottom built-in Mini-Player bar",
        "tip_player_hide": "Hide Mini-Player bar (restore via “🎧 Player” button or double-clicking a track)",
        "tip_hist_play": "Play selected history track in the built-in Mini-Player",
        "tip_cover_open": "Open large cover art (Esc or click outside to close)",
        "cover_viewer_close": "Close",
        "ctx_open_cover": "🖼 Open cover art",
        "ctx_open_source": "🌐 Open track source ↗",
        "ctx_open_source_named": "🌐 Open source ({provider}) ↗",
        "ctx_open_origin_named": "🔗 Original link ({provider}) ↗",
        "msg_source_not_found": "Source URL was not found for this file in history or tags",
        "tip_logs_btn": "Open background application activity log",
        "tip_logs_back": "Go back",
        "msg_hist_file_missing": "Audio file not found on disk — click “Redownload”",
        "stream_quality_badge": "  [{chain}]",
        "hist_stream_prefix": "Stream path: {chain}",
        "logs_btn_subtle": "📋 Logs",
        "about_logs_btn": "📋 Activity Log",
        "logs_title": "📋 Application Activity Log (background diagnostics)",
        "logs_filter_all": "All events",
        "logs_filter_err": "Warnings & Errors",
        "logs_copy_btn": "📋 Copy",
        "logs_copied_btn": "✓ Copied",
        "logs_open_dir_btn": "📂 Logs folder",
        "logs_clear_btn": "Clear",
        "logs_file_prefix": "Log file (1 MB auto-rotation):",
        "logs_empty": "No log entries matching the selected filter in this session.",

        # Playlist Picker Dialog
        "pl_dlg_title": "Playlist / Set: {title}",
        "pl_select_all": "☑ Select all",
        "pl_select_none": "☐ Select none",
        "pl_download_btn": "⬇ Download selected ({count})",
        "pl_col_num": "#",
        "pl_col_title": "Artist — Title",
        "pl_col_dur": "Dur.",
        "pl_subdir_chk": "Save into a subfolder named after the playlist",
        "pl_queued_msg": "Queued {count} playlist tracks for download",

        # Context menus
        "ctx_open": "▶ Play in Mini-Player",
        "ctx_open_ext": "↗ Open in external player",
        "ctx_open_track_folder": "📂 Open track folder",
        "ctx_add_to_note": "🗒 Add to DJ Notes",
        "ctx_bpm_key": "🎵 BPM & Key…",
        "bpm_dlg_title": "BPM & Key Analyzer / Override",
        "bpm_dlg_batch_sub": "Selected tracks: {count}",
        "bpm_dlg_auto_btn": "⚡ Auto Re-Analyze (DSP Engine)",
        "bpm_dlg_auto_batch_btn": "⚡ Auto Re-Analyze All ({count})",
        "bpm_dlg_analyzing": "⏳ Analyzing audio…",
        "bpm_dlg_exact_hint": "Exact DSP tempo: {bpm:.2f} BPM  ·  Key: {cam} ({mus})",
        "bpm_dlg_lbl_bpm": "Tempo (BPM):",
        "bpm_dlg_lbl_key": "Musical Key (Camelot · Note):",
        "bpm_dlg_batch_hint": "For manual batch override, fill in a field (blank fields are kept unchanged).",
        "bpm_dlg_save": "💾 Save to Tags",
        "bpm_invalid_value": "Enter a valid BPM between 30 and 300",
        "msg_bpm_key_saved": "✓ Updated BPM/Key: {info}",
        "msg_bpm_batch_progress": "🎵 Analyzing BPM/Key ({done}/{total}): {name}…",
        "msg_bpm_batch_done": "✓ Re-analyzed BPM & Key for {count} track(s)",
        "ctx_move_to": "📂 Move to…",
        "ctx_rename": "✏ Rename",
        "ctx_delete": "🗑 Move to Recycle Bin",
        "ctx_new_subfolder": "➕ New subfolder",
        "ctx_delete_folder": "🗑 Delete folder",
        "ctx_open_explorer": "📂 Show in Explorer",
        "ctx_redownload": "⬇ Redownload",
        "ctx_play_hist": "▶ Play in Mini-Player",
        "ctx_open_hist_folder": "📂 Show in folder",
        "ctx_copy_link": "🔗 Copy URL",
        "ctx_delete_hist": "🗑 Remove from history",

        # Metadata Blacklist & Backup tab
        "bl_title": "Metadata Blacklist & Backup (Desktop only)",
        "bl_desc": (
            "Listed phrases are automatically stripped from track filenames and tags (.mp3, .wav, .aiff, .flac) on download. "
            "Also detects fancy Unicode fonts (e.g. [𝙁𝙍𝙀𝙀 𝘿𝙇], small caps ꜰʀᴇᴇ ᴅʟ, and homoglyphs)."
        ),
        "bl_input_ph": "Enter phrase to strip (e.g. FREE DOWNLOAD, OUT NOW)…",
        "bl_add_btn": "+ Add",
        "bl_short_warn_ask": (
            "The phrase “{phrase}” is very short or is a common music term (e.g. Mix / Edit / VIP / Live).\n\n"
            "Adding it may accidentally strip parts of legitimate track titles.\n"
            "Add this filter anyway?"
        ),
        "bl_presets_lbl": "Quick presets:",
        "bl_active_lbl": "Active filters ({count}):",
        "bl_empty": "Filter list is empty. Add a phrase above.",
        "bl_test_title": "Test non-standard Unicode character detection",
        "bl_test_ph": "Paste sample title (e.g. Artist - Track [𝙁𝙍𝙀𝙀 𝘿𝙇])…",
        "bl_test_sample": "Paulskye - Moi... Lolita (PAULSKYE Remix) [𝙁𝙍𝙀𝙀 𝘿𝙇]",
        "bl_test_result": "Cleaned result:  {result}",
        "bl_clean_folder_btn": "✨ Clean folder files",
        "bl_cleaned_msg": "Cleaned files & tags in folder: {count}",
        "backup_export_btn": "📤 Export backup",
        "backup_import_btn": "📥 Import backup",
        "backup_export_ok": "Settings, filters & DJ Notes backup saved: {name}",
        "backup_import_ok": "Backup restored (filters: {bl}, notes: {notes})",
        "backup_err": "Backup file error: {err}",

        # About & GitHub tab
        "about_title": "About SC Downloader",
        "about_desc": (
            "Modern SoundCloud & YouTube track and playlist downloader supporting "
            "MP3 320 kbps, WAV, AIFF & FLAC with automatic BPM & Camelot Key detection, "
            "built-in waveform Mini-Player, DJ Sticky Notes, and browser bridge (Firefox / Chrome)."
        ),
        "about_author": "Author: Van-Dokku",
        "about_github_btn": "GitHub Releases ↗",
        "about_profile_btn": "GitHub Profile ↗",
        "about_install_upd_btn": "⚡ Download & Install v{ver}",
        "about_update_status_ok": "Up to date (v{ver})",
        "about_update_status_new": "Update available: v{ver} — 1-click auto-install ready!",
        "about_update_status_idle": "Click “Check for updates” to check GitHub Releases",
        "about_check_btn": "↻ Check for updates",

        # DJ Notes panel (notes.py)
        "notes_title": "🗒 DJ Notes",
        "notes_open_dir_btn": "📂",
        "notes_add_btn": "+ Note",
        "notes_save_btn": "💾 Save",
        "notes_saved_btn": "✓ Saved",
        "notes_all_groups": "All groups",
        "notes_sort_group": "By group",
        "notes_sort_newest": "Newest first",
        "notes_sort_color": "By color",
        "notes_swipe_hint": "Swipe header sideways to delete · 📂 opens all in Explorer",
        "notes_drop_delete": "🗑 Release to delete",
        "notes_undo": "↶ Undo",
        "notes_click_to_write": "Click to write a DJ set note…",
        "notes_show_more": "Show more ({count})…",
        "notes_empty": "No DJ set notes yet.\nClick “+ Note” or right-click a track → “Add to DJ Notes”.",
        "notes_new_group_title": "New note group",
        "notes_new_group_prompt": "Group name (e.g. 🎛 Intro / Outro):",
        "notes_starter_text": "Set idea: open with an atmospheric 124 BPM (8A) intro, then build energy toward peak time.",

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
        "col_track_bpm": "BPM",
        "col_track_key": "Key",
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
        "sort_tr_bpm_asc": "BPM (low–high)",
        "sort_tr_bpm_desc": "BPM (high–low)",
        "sort_tr_key_asc": "Musical Key",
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
        "msg_paste_first": "Paste a track or playlist URL first",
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
        "done_yt_alt_fallback_note": (
            "Video unavailable on YouTube → audio downloaded from {provider} "
            "({url}, {diff:.1f}s duration diff)"
        ),
        "done_yt_alt_fallback_shown": "✓ Done (YT → {provider}): {name}",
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


def audio_format_labels(lang: str | None = None) -> list[tuple[str, str]]:
    """Локализованные названия выходных аудиоформатов: [(код, подпись)]."""
    return [
        ("mp3", tr("fmt_mp3", lang)),
        ("wav", tr("fmt_wav", lang)),
        ("aiff", tr("fmt_aiff", lang)),
        ("flac", tr("fmt_flac", lang)),
    ]


def track_sort_presets(lang: str | None = None) -> list[tuple[str, str, bool]]:
    """Локализованные пресеты сортировки таблицы треков."""
    return [
        (tr("sort_tr_name_asc", lang), "name", False),
        (tr("sort_tr_name_desc", lang), "name", True),
        (tr("sort_tr_date_desc", lang), "date", True),
        (tr("sort_tr_date_asc", lang), "date", False),
        (tr("sort_tr_bpm_asc", lang), "bpm", False),
        (tr("sort_tr_bpm_desc", lang), "bpm", True),
        (tr("sort_tr_key_asc", lang), "key", False),
        (tr("sort_tr_size_desc", lang), "size", True),
        (tr("sort_tr_size_asc", lang), "size", False),
        (tr("sort_tr_dur_desc", lang), "dur", True),
        (tr("sort_tr_bitrate_desc", lang), "bitrate", True),
    ]


def track_col_titles(lang: str | None = None) -> dict[str, str]:
    """Заголовки колонок таблицы треков."""
    return {
        "name": tr("col_track_name", lang),
        "bpm": tr("col_track_bpm", lang),
        "key": tr("col_track_key", lang),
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
