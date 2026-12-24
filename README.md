**English** | [Русский](README.ru.md)

# SC Downloader (Desktop v1.9.1)

A Windows desktop application for downloading **SoundCloud** and **YouTube** tracks and full playlists/sets in **MP3 320 kbps CBR**, **WAV**, **FLAC**, or **AIFF**, complete with cover art, automatic **BPM & Key** detection (**Camelot Wheel** `8A` ⇄ **Standard Musical Keys** `Am / C`), and transparent source bitrate badges. Includes a resizable library workspace with 120 Hz splitters, a cover-art showcase (up to 440×440 px + lightbox), a built-in waveform Mini-Player, **DJ Sticky Notes**, a Unicode-aware Metadata Blacklist, an illustrated User Guide, background diagnostics logging, instant **English / Russian** UI switching, and a local HTTP bridge (`127.0.0.1:17891`) for **Chrome** and **Firefox** browser extensions.

> [!TIP]
> **Download ready-to-run build (Windows):** visit [**Releases**](https://github.com/Van-Dokku/sc-downloader/releases), download **`SCDownloader_v1.9.1.zip`**, extract it, and run `SCDownloader.exe` (no Python or FFmpeg installation required).

---

## Features

- **SoundCloud & YouTube → MP3 320 kbps CBR / WAV / FLAC / AIFF:** fast multi-threaded HLS downloads with single-pass MP3 320 kbps CBR encoding and simultaneous DSP BPM/Key analysis (no redundant FFmpeg re-decoding). Writes ID3v2.3 tags (`TIT2`, `TPE1`, `TALB`, `TCON`, `TPUB`, `TSRC`, `TDRC`, `TBPM`, `TKEY`), RIFF `LIST/INFO` chunks for WAV, Vorbis Comments for FLAC, and 500×500 cover art.
- **Full Playlists & Sets:** fast batch track resolution for SoundCloud sets and YouTube playlists (up to 200 items), interactive track selection dialog with per-batch format selection, and a toggleable *"Save into a subfolder named after the playlist"* option.
- **Restricted Tracks & Geo-Unblock Fallback:** when a SoundCloud track is DRM-protected, geo-blocked, or restricted to a 30s Go+ preview, SC Downloader enriches ISRC/album metadata via the public **Deezer API**, searches up to 4 studio candidates on **YouTube** (`Topic` / `Official Audio`), optionally checks **Yandex Music** in `✦ HQ: ON` mode via browser cookies, and falls back to an open geo-free cascade (**Audius 320 kbps → Open SoundCloud → Bandcamp → Hearthis.at → Dailymotion → Rutube**) with strict duration matching and live/cover filtering.
- **YouTube → Audio:** automatically searches SoundCloud in parallel to enrich 500×500 square cover art and clean release tags.
- **Browser Bridge for Chrome & Firefox (`127.0.0.1:17891`):** while the desktop app is running, browser extensions automatically connect to offload restricted tracks, share a single **"Sync Folder"**, and pick/save directly to any custom PC folder (`/api/pick-folder`, `/api/save-file`).
- **DJ Library, Mini-Player & Notes:** nested folders, drag-and-drop file organization, multi-select checkboxes (`☐`/`☑`), column sorting & date grouping, waveform Mini-Player with auto file-unlock on overwrite, swipeable DJ Sticky Notes, Metadata Blacklist with Unicode homoglyph normalization, and live **EN / RU** UI language switching.

> [!IMPORTANT]
> **About Audio Quality.** Output MP3 files are always encoded at 320 kbps CBR for maximum compatibility with Rekordbox, Serato, and Traktor. Actual audio fidelity cannot exceed the original source stream. For club/commercial sets, always consider purchasing lossless releases on Bandcamp or Beatport.

---

## Project Structure

```text
sc-downloader/
├── main.py              ← entry point: launches the desktop window
├── app/
│   ├── ui.py             ← CustomTkinter GUI, 120 Hz splitters, playlist picker, bridge handlers
│   ├── downloader.py     ← download engine: SC / YT → MP3 / WAV / FLAC / AIFF + single-pass MP3
│   ├── player.py         ← collapsible Mini-Player (MCI), waveform bar, auto file-unlock
│   ├── audio_analysis.py ← NumPy DSP engine for BPM & Camelot / Musical Key detection
│   ├── guide.py          ← adaptive illustrated User Guide
│   ├── logger.py         ← rotating 1 MB background logger & log viewer
│   ├── bridge.py         ← local HTTP bridge for Chrome / Firefox extensions (127.0.0.1:17891)
│   ├── blacklist.py      ← metadata blacklist with Unicode normalization
│   ├── notes.py          ← DJ Sticky Notes panel
│   ├── updater.py        ← 1-click self-updater via GitHub Releases
│   ├── fx.py             ← smooth splitters, sparkle buttons, tooltips
│   ├── icons.py          ← high-DPI vector icons & cover art cache
│   ├── library.py        ← library folder/track operations & date grouping
│   ├── db.py             ← download history (SQLite)
│   ├── i18n.py           ← UI localization (English / Russian)
│   ├── embers.py         ← animated ember progress bar
│   └── config.py         ← paths & user settings (%APPDATA%\SCDownloader)
├── tools/
│   ├── make_icon.py      ← generates icon.ico, logo.png, and extension icons
│   ├── make_release.py   ← builds portable archive release/SCDownloader_v*.zip
│   └── release_files/    ← desktop shortcut helper and user readme
├── requirements.txt      ← Python dependencies
├── setup_dev.bat         ← one-time dev setup (.venv + ffmpeg)
├── run.bat               ← run from source
└── build.bat             ← build .exe and release zip
```

---

## Setup from Source & Building

1. Install [Python 3.10+](https://www.python.org/downloads/) (check **Add python.exe to PATH**).
2. Run **`setup_dev.bat`** once — creates `.venv`, installs dependencies, and downloads `ffmpeg.exe` into `bin/`.
3. Run **`run.bat`** to start the app from source.
4. Run **`build.bat`** to package `dist\SCDownloader\SCDownloader.exe` and `release\SCDownloader_v*.zip`.

---

## License

This project is licensed under the [MIT License](LICENSE). Use this software only for content you have the right to download.
