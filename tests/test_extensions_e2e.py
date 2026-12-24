"""
Автоматизированные и браузерные E2E-тесты расширений Chrome и Firefox (R1, R2, R3).

Все браузерные проверки запускаются в реальных headless Google Chrome и headless Mozilla Firefox
в строго изолированных временных профилях (--user-data-dir / -no-remote -profile) с гарантированной
очисткой %TEMP% после завершения.

Покрывает:
  - R1 (пустой путь и выбор произвольной папки):
      * исполнение background.js и popup.js обоих расширений в реальном браузерном контексте;
      * sanitizeSubfolder("") === "", sanitizeSubfolder(undefined/null) === "SoundCloud";
      * сохранение пустого поля в getSettings/saveSettings;
      * отображение корня "Загрузки/" ("Downloads/") вместо "SoundCloud/" в popup.js;
      * наличие UI-кнопок выбора папки (folder_picker.html для Chrome; pickFolderViaBridge + Save As для Firefox);
      * encodeURIComponent при передаче кириллических заголовков на /api/save-file.
  - R2 (плейлисты и кнопка отмены):
      * распознавание URL плейлистов (/user/sets/..., /s-XXXX) в content.js и popup.js;
      * гидратация заглушек треков батчами по 50 с сохранением порядка и нумерацией "01 - ...";
      * отображение #cancel-download-btn в popup и прерывание активного скачивания;
      * кликабельная кнопка отмены в content.js (dataset.scDlState === "loading", disabled === false);
      * реальное прерывание скачивания через cancelDownload (AbortController, scDlCancelled, возврат в idle).
  - R3 (обязательная браузерная E2E-проверка прокрутки на Webi-DOM и комментариях):
      * реальная загрузка content.css и content.js в headless Chrome и headless Firefox;
      * проверка вверху: #sc-dl-hero-overlay виден и расположен рядом с панелью трека;
      * прокрутка далеко вниз, динамическое добавление комментария (MutationObserver):
        #sc-dl-hero-overlay скрыт, и ни в одном комментарии с Reply / More actions нет .sc-dl-btn / .sc-dl-webi-slot;
      * прокрутка обратно вверх: #sc-dl-hero-overlay снова появляется строго на панели трека;
      * проверка появления кнопки на странице плейлиста (/artist/sets/my-set и /n/artist/sets/my-set).
"""
from __future__ import annotations

import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
CHROME_EXT_DIR = WORKSPACE_ROOT / "chrome-extension" / "extension"
FIREFOX_EXT_DIR = WORKSPACE_ROOT / "firefox-extension"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.bench_mp3_encode import find_chrome_exe, find_firefox_exe  # noqa: E402

_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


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


def _make_runtime_mock_js(browser_kind: str) -> str:
    """
    Генерирует лёгкий мок chrome.* / browser.* API и SoundCloud API для исполнения
    реальных i18n.js, background.js, popup.js и content.js в изолированном браузерном окне.
    """
    return rf"""
(function() {{
  const KIND = {json.dumps(browser_kind)};
  const localStore = {{ lang: "ru" }};
  const sessionStore = {{}};
  const storageListeners = [];
  const messageListeners = [];
  const downloadChangeListeners = [];
  const downloadCancelCalls = [];
  const downloadCreateCalls = [];
  const bridgeFetchCalls = [];
  const createdWindows = [];
  let nextDlId = 100;
  let activeMockAbortHook = null;

  // Ускоряем и стабилизируем SoundCloud URL-проверки на локальном E2E-стенде 127.0.0.1
  if (!window.__scdlUrlPatched) {{
    window.__scdlUrlPatched = true;
    const NativeURL = window.URL;
    window.URL = function(input, base) {{
      const u = arguments.length >= 2 ? new NativeURL(input, base) : new NativeURL(input);
      if (u.hostname === "127.0.0.1" || u.hostname === "localhost") {{
        return new NativeURL("https://soundcloud.com" + u.pathname + u.search + u.hash);
      }}
      return u;
    }};
    window.URL.prototype = NativeURL.prototype;
    window.URL.createObjectURL = NativeURL.createObjectURL.bind(NativeURL);
    window.URL.revokeObjectURL = NativeURL.revokeObjectURL.bind(NativeURL);
  }}

  function cloneVal(v) {{
    return v === undefined ? undefined : JSON.parse(JSON.stringify(v));
  }}

  function getFromMap(mapObj, keys) {{
    if (keys === null || keys === undefined) {{
      return cloneVal(mapObj);
    }}
    const out = {{}};
    const arr = Array.isArray(keys) ? keys : typeof keys === "string" ? [keys] : Object.keys(keys);
    for (const k of arr) {{
      if (Object.prototype.hasOwnProperty.call(mapObj, k)) {{
        out[k] = cloneVal(mapObj[k]);
      }} else if (keys && typeof keys === "object" && !Array.isArray(keys) && k in keys) {{
        out[k] = cloneVal(keys[k]);
      }}
    }}
    return out;
  }}

  function setInMap(mapObj, areaName, items) {{
    const changes = {{}};
    for (const [k, v] of Object.entries(items || {{}})) {{
      const oldVal = cloneVal(mapObj[k]);
      mapObj[k] = cloneVal(v);
      changes[k] = {{ oldValue: oldVal, newValue: cloneVal(v) }};
    }}
    for (const fn of storageListeners) {{
      try {{ fn(changes, areaName); }} catch (_) {{}}
    }}
  }}

  const storageApi = {{
    local: {{
      get(keys, cb) {{
        const res = getFromMap(localStore, keys);
        if (typeof cb === "function") {{ cb(res); return; }}
        return Promise.resolve(res);
      }},
      set(items, cb) {{
        setInMap(localStore, "local", items);
        if (typeof cb === "function") {{ cb(); return; }}
        return Promise.resolve();
      }},
      remove(keys, cb) {{
        const arr = Array.isArray(keys) ? keys : [keys];
        for (const k of arr) delete localStore[k];
        if (typeof cb === "function") {{ cb(); return; }}
        return Promise.resolve();
      }},
    }},
    session: {{
      get(keys, cb) {{
        const res = getFromMap(sessionStore, keys);
        if (typeof cb === "function") {{ cb(res); return; }}
        return Promise.resolve(res);
      }},
      set(items, cb) {{
        setInMap(sessionStore, "session", items);
        if (typeof cb === "function") {{ cb(); return; }}
        return Promise.resolve();
      }},
    }},
    onChanged: {{
      addListener(fn) {{ storageListeners.push(fn); }},
    }},
  }};

  function dispatchMessage(payload, sender = {{}}) {{
    // Внутренняя маршрутизация в мок offscreen-документа для Chrome background.js
    if (payload && payload.target === "offscreen") {{
      if (payload.action === "warmupWasm") {{
        return Promise.resolve({{ ok: true }});
      }}
      if (payload.action === "abortJob") {{
        if (typeof activeMockAbortHook === "function") {{
          activeMockAbortHook();
        }}
        return Promise.resolve({{ ok: true }});
      }}
      if (payload.action === "processTrackAudio") {{
        return new Promise((resolve) => {{
          let settled = false;
          const finish = (val) => {{
            if (settled) return;
            settled = true;
            activeMockAbortHook = null;
            resolve(val);
          }};
          activeMockAbortHook = () => finish({{ ok: false, cancelled: true }});
          setTimeout(() => finish({{ ok: true, objectUrl: "blob:mock-mp3", timings: {{ total: 12 }} }}), window.__delayStreamMs || 25);
        }});
      }}
      return Promise.resolve({{ ok: true }});
    }}

    for (const fn of messageListeners) {{
      let asyncFlag = false;
      let resolvedByCb = false;
      const p = new Promise((resolve) => {{
        const sendResponse = (resp) => {{
          resolvedByCb = true;
          resolve(resp);
        }};
        try {{
          const ret = fn(payload, sender, sendResponse);
          if (ret && typeof ret.then === "function") {{
            asyncFlag = true;
            ret.then(resolve, () => resolve(undefined));
          }} else if (ret === true || resolvedByCb) {{
            asyncFlag = true;
          }}
        }} catch (_) {{}}
      }});
      if (asyncFlag) {{
        return p;
      }}
    }}
    return Promise.resolve(undefined);
  }}

  const apiObj = {{
    runtime: {{
      lastError: null,
      id: KIND === "firefox" ? "sc-downloader-amo@dokku.ext" : "scdl-chrome-mock",
      getURL(p) {{ return "/" + KIND + "-ext/" + String(p || "").replace(/^\/+/, ""); }},
      getManifest() {{ return {{ version: KIND === "firefox" ? "1.8.1" : "1.0.1" }}; }},
      sendMessage(payload, cb) {{
        const p = dispatchMessage(payload, {{}});
        if (typeof cb === "function") {{
          p.then((r) => cb(r));
          return;
        }}
        return p;
      }},
      onMessage: {{
        addListener(fn) {{ messageListeners.push(fn); }},
      }},
      onInstalled: {{
        addListener() {{}},
      }},
      onConnect: {{
        addListener() {{}},
      }},
      getContexts() {{
        return Promise.resolve([{{ contextType: "OFFSCREEN_DOCUMENT" }}]);
      }},
    }},
    storage: storageApi,
    tabs: {{
      query(q, cb) {{
        const list = [{{ id: 1, url: "https://soundcloud.com/artist/sets/mock-set" }}];
        if (typeof cb === "function") {{ cb(list); return; }}
        return Promise.resolve(list);
      }},
      sendMessage(tabId, payload, cb) {{
        const p = dispatchMessage(payload, {{ tab: {{ id: tabId }} }});
        if (typeof cb === "function") {{ p.then((r) => cb(r)); return; }}
        return p;
      }},
      create() {{ return Promise.resolve({{ id: 2 }}); }},
    }},
    windows: {{
      create(opts, cb) {{
        createdWindows.push(opts);
        if (typeof cb === "function") cb({{ id: 99 }});
        return Promise.resolve({{ id: 99 }});
      }},
    }},
    permissions: {{
      contains(_q, cb) {{
        if (typeof cb === "function") {{ cb(true); return; }}
        return Promise.resolve(true);
      }},
      request(_q, cb) {{
        if (typeof cb === "function") {{ cb(true); return; }}
        return Promise.resolve(true);
      }},
      remove(_q, cb) {{
        if (typeof cb === "function") {{ cb(true); return; }}
        return Promise.resolve(true);
      }},
    }},
    offscreen: {{
      hasDocument() {{ return Promise.resolve(true); }},
      createDocument() {{ return Promise.resolve(); }},
      closeDocument() {{ return Promise.resolve(); }},
    }},
    downloads: {{
      download(opts, cb) {{
        const id = nextDlId++;
        downloadCreateCalls.push({{ id, ...opts }});
        if (typeof cb === "function") {{ cb(id); return; }}
        return Promise.resolve(id);
      }},
      cancel(id, cb) {{
        downloadCancelCalls.push(id);
        if (typeof cb === "function") {{ cb(); return; }}
        return Promise.resolve();
      }},
      onChanged: {{
        addListener(fn) {{ downloadChangeListeners.push(fn); }},
      }},
    }},
  }};

  window.importScripts = function() {{}};
  window.chrome = apiObj;
  if (KIND === "firefox") {{
    window.browser = apiObj;
  }}

  window.__scdlTestControl = {{
    localStore,
    sessionStore,
    downloadCreateCalls,
    downloadCancelCalls,
    bridgeFetchCalls,
    createdWindows,
    messageListeners,
    dispatchMessage,
    clearDownloads() {{
      downloadCreateCalls.length = 0;
      downloadCancelCalls.length = 0;
      bridgeFetchCalls.length = 0;
    }},
  }};
}})();
"""


def _build_r3_page_html(ext_prefix: str, browser_kind: str, mode: str) -> str:
    """
    Строит тестовую HTML-страницу трека или плейлиста (Webi-DOM + комментарии / классический сет)
    с реальными content.css и content.js.
    """
    if mode == "playlist_classic":
        body_html = """
        <main class="page-root">
          <div class="listenEngagement">
            <h1>Test Playlist / Set (Classic)</h1>
            <div class="soundActions">
              <div class="sc-button-group">
                <button type="button" class="sc-button sc-button-secondary" aria-label="Like">Like</button>
                <button type="button" class="sc-button sc-button-secondary sc-button-repost" aria-label="Repost">Repost</button>
                <button type="button" class="sc-button sc-button-secondary sc-button-share" aria-label="Share">Share</button>
                <button type="button" class="sc-button sc-button-secondary sc-button-more" aria-label="More">More</button>
              </div>
            </div>
          </div>
        </main>
        """
    elif mode == "playlist_webi":
        body_html = """
        <main class="page-root" style="padding: 64px 24px;">
          <div class="webi-playlist-bar">
            <h1>Test Playlist / Set (Webi)</h1>
            <div class="action-row" style="display:flex;align-items:center;gap:8px;width:520px;margin-top:16px;">
              <div style="flex:1"><input type="text" placeholder="Write a comment"></div>
              <div class="bar-controls" style="display:flex;gap:8px;">
                <button type="button" aria-label="Like" style="width:36px;height:36px;border-radius:50%;">♥</button>
                <button type="button" aria-label="Repost" style="width:36px;height:36px;border-radius:50%;">↻</button>
                <button type="button" aria-label="Share" style="width:36px;height:36px;border-radius:50%;">↗</button>
                <button type="button" id="playlist-more-btn" aria-label="More actions" style="width:36px;height:36px;border-radius:50%;">•••</button>
              </div>
            </div>
          </div>
        </main>
        """
    else:
        body_html = """
        <main class="page-root" style="padding: 64px 24px 120px 24px;">
          <section id="track-hero" style="margin-bottom: 24px;">
            <h1>Webi Track Hero</h1>
            <div id="hero-action-row" style="display:flex;align-items:center;gap:10px;width:620px;padding:10px;border:1px solid #333;">
              <div class="comment-input-box" style="flex:1;">
                <input type="text" placeholder="Write a comment" style="width:100%;height:34px;">
              </div>
              <div id="hero-action-bar" style="display:flex;align-items:center;gap:8px;">
                <button type="button" aria-label="Like" style="width:36px;height:36px;border-radius:50%;">♥</button>
                <button type="button" aria-label="Repost" style="width:36px;height:36px;border-radius:50%;">↻</button>
                <button type="button" aria-label="Share" style="width:36px;height:36px;border-radius:50%;">↗</button>
                <button type="button" aria-label="Add to Next up" style="width:36px;height:36px;border-radius:50%;">+</button>
                <button type="button" id="track-more-btn" aria-label="More actions" style="width:36px;height:36px;border-radius:50%;">•••</button>
              </div>
            </div>
          </section>

          <div id="long-spacer" style="height: 2100px; background: linear-gradient(#111, #191919);">
            Waveform &amp; track description spacer
          </div>

          <!-- Комментарии в стиле Webi/React (без legacy-классов .commentsList/.commentItem, но с Like / Reply / More actions) -->
          <section id="comments-section" style="padding: 20px 0 900px 0;">
            <h2>Comments</h2>
            <div class="webi-row" id="comment-1" style="display:flex;justify-content:space-between;padding:12px;border-bottom:1px solid #222;">
              <span>User A: fire track!</span>
              <div class="row-actions" style="display:flex;gap:8px;">
                <button type="button" aria-label="Like">Like</button>
                <button type="button">Reply</button>
                <button type="button" aria-label="More actions">•••</button>
              </div>
            </div>
            <div class="webi-row" id="comment-2" style="display:flex;justify-content:space-between;padding:12px;border-bottom:1px solid #222;">
              <span>User B: huge bassline</span>
              <div class="row-actions" style="display:flex;gap:8px;">
                <button type="button" aria-label="Like">Like</button>
                <button type="button" aria-label="Reply">Ответить</button>
                <button type="button" aria-label="More actions">•••</button>
              </div>
            </div>
          </section>
        </main>
        """

    mock_js = _make_runtime_mock_js(browser_kind)
    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>E2E R3 Check ({browser_kind} - {mode})</title>
  <link rel="stylesheet" href="/{ext_prefix}/content.css">
</head>
<body style="margin:0;background:#121318;color:#f1f5f9;font-family:sans-serif;">
  {body_html}
  <script>
  {mock_js}
  </script>
  <script src="/{ext_prefix}/i18n.js"></script>
  <script src="/{ext_prefix}/content.js"></script>
  <script>
  function waitMs(ms) {{
    return new Promise((r) => setTimeout(r, ms));
  }}

  async function runCheck() {{
    const mode = {json.dumps(mode)};
    await waitMs(220);

    if (mode === "playlist_classic") {{
      const btn = document.querySelector(".listenEngagement .sc-dl-btn");
      const rect = btn ? btn.getBoundingClientRect() : null;
      await fetch("/report", {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify({{
          ok: Boolean(btn && rect && rect.width > 0 && rect.height > 0),
          mode,
          hasBtn: Boolean(btn),
          url: btn ? btn.dataset.scDlUrl : "",
        }}),
      }});
      return;
    }}

    if (mode === "playlist_webi") {{
      const overlay = document.getElementById("sc-dl-hero-overlay");
      const btn = overlay ? overlay.querySelector(".sc-dl-btn") : null;
      const oRect = overlay ? overlay.getBoundingClientRect() : null;
      await fetch("/report", {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify({{
          ok: Boolean(overlay && !overlay.hidden && btn && oRect && oRect.width > 0),
          mode,
          hidden: overlay ? overlay.hidden : null,
          url: btn ? btn.dataset.scDlUrl : "",
        }}),
      }});
      return;
    }}

    // Режим R3 трека: проверка вверху -> скролл далеко вниз + динамический комментарий -> возврат вверх
    const heroMore = document.getElementById("track-more-btn");
    const heroBar = document.getElementById("hero-action-bar");
    const overlay = document.getElementById("sc-dl-hero-overlay");

    const topOverlayHidden = overlay ? overlay.hidden : true;
    const topOverlayRect = overlay ? overlay.getBoundingClientRect().toJSON() : null;
    const topHeroMoreRect = heroMore.getBoundingClientRect().toJSON();
    const topHasSlot = heroBar.classList.contains("sc-dl-webi-slot");

    // 2. Скроллим далеко вниз, чтобы панель трека ушла выше вьюпорта (rect.bottom < 0)
    window.scrollTo(0, 2150);
    window.dispatchEvent(new Event("scroll"));
    await waitMs(200);

    // Динамически добавляем комментарий через DOM (проверяем MutationObserver)
    const commentsSection = document.getElementById("comments-section");
    const dynComment = document.createElement("div");
    dynComment.className = "webi-row";
    dynComment.id = "comment-dynamic";
    dynComment.style.cssText = "display:flex;justify-content:space-between;padding:12px;";
    dynComment.innerHTML =
      '<span>User C: dynamic comment</span>' +
      '<div class="row-actions" style="display:flex;gap:8px;">' +
      '<button type="button" aria-label="Like">Like</button>' +
      '<button type="button">Reply</button>' +
      '<button type="button" aria-label="More actions">•••</button>' +
      '</div>';
    commentsSection.appendChild(dynComment);
    await waitMs(260);

    const downHeroMoreRect = heroMore.getBoundingClientRect().toJSON();
    const downDynRect = dynComment.getBoundingClientRect().toJSON();
    const downOverlayHidden = overlay ? overlay.hidden : null;
    const downOverlayDisplay = overlay ? getComputedStyle(overlay).display : null;
    const commentBtnsCount = commentsSection.querySelectorAll(".sc-dl-btn").length;
    const commentSlotsCount = commentsSection.querySelectorAll(".sc-dl-webi-slot").length;

    // 3. Скроллим обратно вверх
    window.scrollTo(0, 0);
    window.dispatchEvent(new Event("scroll"));
    await waitMs(220);

    const backOverlayHidden = overlay ? overlay.hidden : true;
    const backOverlayRect = overlay ? overlay.getBoundingClientRect().toJSON() : null;
    const backHeroMoreRect = heroMore.getBoundingClientRect().toJSON();
    const backHasSlot = heroBar.classList.contains("sc-dl-webi-slot");

    await fetch("/report", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        ok: true,
        mode,
        topOverlayHidden,
        topOverlayRect,
        topHeroMoreRect,
        topHasSlot,
        downHeroMoreRect,
        downDynRect,
        downOverlayHidden,
        downOverlayDisplay,
        commentBtnsCount,
        commentSlotsCount,
        backOverlayHidden,
        backOverlayRect,
        backHeroMoreRect,
        backHasSlot,
      }}),
    }});
  }}

  runCheck().catch(async (err) => {{
    await fetch("/report", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ ok: false, error: String(err && err.stack || err) }}),
    }});
  }});
  </script>
</body>
</html>
"""


def _build_r1_r2_logic_harness_html(ext_prefix: str, browser_kind: str) -> str:
    """
    Браузерный harness, исполняющий реальные i18n.js + background.js (Chrome или Firefox)
    и проверяющий:
      - R1: sanitizeSubfolder("" / undefined / null), getSettings/saveSettings, encodeURIComponent;
      - R2: плейлист из 55 треков (гидратация батчами 50+5, нумерация "01 - ..."),
            cancelDownload (AbortController, scDlCancelled, очистка состояния).
    """
    mock_js = _make_runtime_mock_js(browser_kind)
    return f"""<!doctype html>
<html>
<head><meta charset="utf-8"><title>R1/R2 Background Harness ({browser_kind})</title></head>
<body>
<script>
{mock_js}

// Мок SoundCloud API + Bridge + AudioContext/Worker для проверки background.js
window.__mockApiCalls = [];
window.__mockSaveFileHeaders = [];
window.__delayStreamMs = 0;

window.AudioContext = function() {{
  return {{
    decodeAudioData() {{
      return Promise.resolve({{
        numberOfChannels: 2,
        length: 4410,
        sampleRate: 44100,
        getChannelData() {{ return new Float32Array(4410); }},
        copyFromChannel(dst) {{ dst.fill(0); }},
      }});
    }},
    close() {{ return Promise.resolve(); }},
  }};
}};

window.Worker = function() {{
  const self = this;
  this.terminated = false;
  this.terminate = () => {{ self.terminated = true; }};
  this.postMessage = (msg) => {{
    if (msg && msg.type === "warmup") {{
      setTimeout(() => {{
        if (!self.terminated && self.onmessage) {{
          self.onmessage({{ data: {{ type: "result", reqId: msg.reqId, ok: true }} }});
        }}
      }}, 5);
      return;
    }}
    if (msg && msg.type === "encode") {{
      setTimeout(() => {{
        if (!self.terminated && self.onmessage) {{
          const fakeMp3 = new Uint8Array([0xff, 0xfb, 0x90, 0x00, 0x01, 0x02]).buffer;
          self.onmessage({{ data: {{ type: "result", reqId: msg.reqId, ok: true, mp3Buffers: [fakeMp3] }} }});
        }}
      }}, 15);
    }}
  }};
}};

const RealFetch = window.fetch.bind(window);
window.fetch = async function(url, opts = {{}}) {{
  const sUrl = String(url);
  if (sUrl.startsWith("/") && !sUrl.startsWith("http")) {{
    return RealFetch(url, opts);
  }}
  if (sUrl.startsWith("http://127.0.0.1:17891/api/save-file")) {{
    window.__mockSaveFileHeaders.push({{ ...(opts.headers || {{}}) }});
    return new Response(JSON.stringify({{ ok: true, path: "C:\\\\Custom\\\\Saved.mp3" }}), {{
      status: 200,
      headers: {{ "Content-Type": "application/json" }},
    }});
  }}
  if (sUrl.startsWith("http://127.0.0.1:17891/api/ping")) {{
    return new Response(JSON.stringify({{ ok: false }}), {{ status: 503 }});
  }}

  // Мок SoundCloud API v2 и ресурсов получения client_id
  const parsed = new URL(sUrl);
  window.__mockApiCalls.push(sUrl);

  if (parsed.hostname === "soundcloud.com") {{
    return new Response(
      '<html><body><script src="https://a-v2.sndcdn.com/assets/app-123456.js"></scr' + 'ipt></body></html>',
      {{ status: 200, headers: {{ "Content-Type": "text/html" }} }}
    );
  }}
  if (parsed.hostname === "a-v2.sndcdn.com") {{
    return new Response('var x={{client_id:"1234567890abcdef1234567890abcdef"}};', {{
      status: 200,
      headers: {{ "Content-Type": "application/javascript" }},
    }});
  }}
  if (parsed.hostname === "on.soundcloud.com") {{
    const r = new Response("", {{ status: 200 }});
    Object.defineProperty(r, "url", {{ value: "https://soundcloud.com/dj/cancel-track" }});
    return r;
  }}

  if (parsed.hostname === "api-v2.soundcloud.com" && parsed.pathname === "/resolve") {{
    const target = parsed.searchParams.get("url") || "";
    if (target.includes("/sets/")) {{
      const tracks = [];
      for (let i = 1; i <= 55; i++) {{
        if (i <= 5) {{
          tracks.push({{
            id: 2000 + i,
            title: "Track " + i,
            permalink_url: "https://soundcloud.com/dj/t-" + i,
            user: {{ username: "DJ Test" }},
            media: {{ transcodings: [{{ url: "https://api-v2.soundcloud.com/media/sc/stream/" + i, preset: "mp3_1_0", format: {{ protocol: "progressive", mime_type: "audio/mpeg" }} }}] }},
          }});
        }} else {{
          tracks.push({{ id: 2000 + i }});
        }}
      }}
      return new Response(JSON.stringify({{
        kind: "playlist",
        id: 777111,
        title: "E2E Test Set",
        secret_token: "s-PlTok",
        permalink_url: "https://soundcloud.com/dj/sets/e2e-set",
        tracks,
      }}), {{ status: 200, headers: {{ "Content-Type": "application/json" }} }});
    }}
    return new Response(JSON.stringify({{
      kind: "track",
      id: 9001,
      title: "Cancelable Track",
      permalink_url: "https://soundcloud.com/dj/cancel-track",
      user: {{ username: "DJ Cancel" }},
      media: {{ transcodings: [{{ url: "https://api-v2.soundcloud.com/media/sc/stream/9001", preset: "mp3_1_0", format: {{ protocol: "progressive", mime_type: "audio/mpeg" }} }}] }},
    }}), {{ status: 200, headers: {{ "Content-Type": "application/json" }} }});
  }}

  if (parsed.hostname === "api-v2.soundcloud.com" && parsed.pathname === "/tracks") {{
    const ids = (parsed.searchParams.get("ids") || "").split(",").filter(Boolean).map(Number);
    const out = ids.slice().reverse().map((tid) => {{
      const num = tid - 2000;
      return {{
        id: tid,
        title: "Hydrated " + num,
        permalink_url: "https://soundcloud.com/dj/t-" + num,
        user: {{ username: "DJ Test" }},
        media: {{ transcodings: [{{ url: "https://api-v2.soundcloud.com/media/sc/stream/" + num, preset: "mp3_1_0", format: {{ protocol: "progressive", mime_type: "audio/mpeg" }} }}] }},
      }};
    }});
    return new Response(JSON.stringify(out), {{ status: 200, headers: {{ "Content-Type": "application/json" }} }});
  }}

  if (parsed.hostname === "api-v2.soundcloud.com" && parsed.pathname.startsWith("/media/sc/stream/")) {{
    return new Response(JSON.stringify({{ url: "https://cf-media.sndcdn.com/audio.mp3" }}), {{
      status: 200,
      headers: {{ "Content-Type": "application/json" }},
    }});
  }}

  if (parsed.hostname === "cf-media.sndcdn.com") {{
    return new Promise((resolve, reject) => {{
      const sig = opts && opts.signal;
      const delay = window.__delayStreamMs || 5;
      const t = setTimeout(() => {{
        const mp3 = new Uint8Array([0x49, 0x44, 0x33, 0x03, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xff, 0xfb, 0x90, 0x00]);
        resolve(new Response(mp3, {{ status: 200, headers: {{ "Content-Type": "audio/mpeg" }} }}));
      }}, delay);
      if (sig) {{
        if (sig.aborted) {{
          clearTimeout(t);
          reject(new DOMException("Aborted", "AbortError"));
          return;
        }}
        sig.addEventListener("abort", () => {{
          clearTimeout(t);
          reject(new DOMException("Aborted", "AbortError"));
        }}, {{ once: true }});
      }}
    }});
  }}

  return new Response("", {{ status: 200 }});
}};
</script>
<script src="/{ext_prefix}/i18n.js"></script>
<script src="/{ext_prefix}/background.js"></script>
<script>
(async () => {{
  const ctrl = window.__scdlTestControl;
  // Предзаполняем clientId, чтобы не ходить на https://soundcloud.com
  await chrome.storage.local.set({{
    clientId: "1234567890abcdef1234567890abcdef",
    updatedAt: Date.now(),
  }});

  // R1 проверки sanitizeSubfolder и getSettings/saveSettings
  const sanEmpty = sanitizeSubfolder("");
  const sanUndef = sanitizeSubfolder(undefined);
  const sanNull = sanitizeSubfolder(null);
  const defaultSettings = await ctrl.dispatchMessage({{ action: "getSettings" }});
  const savedEmpty = await ctrl.dispatchMessage({{ action: "saveSettings", subfolder: "" }});
  const reloadedAfterEmpty = await ctrl.dispatchMessage({{ action: "getSettings" }});

  // Firefox saveBlobToCustomFolder encodeURIComponent проверка
  let ffSaveHeaders = null;
  if (typeof saveBlobToCustomFolder === "function") {{
    const blob = new Blob([new Uint8Array([1, 2, 3])], {{ type: "audio/mpeg" }});
    await saveBlobToCustomFolder(blob, "Артист — Трек.mp3", "D:\\\\Музыка\\\\SC", "Сет №1", "ru");
    ffSaveHeaders = window.__mockSaveFileHeaders[0] || null;
  }}

  // R2: Плейлист из 55 треков (с пустой подпапкой -> сохранение в "<PlaylistDir>/01 - ...")
  ctrl.clearDownloads();
  window.__mockApiCalls.length = 0;
  const plRes = await ctrl.dispatchMessage({{
    action: "downloadTrack",
    url: "https://soundcloud.com/dj/sets/e2e-set/s-PlTok",
  }});

  const batchTrackCalls = window.__mockApiCalls.filter((u) => u.includes("api-v2.soundcloud.com/tracks"));
  const downloadedFilenames = ctrl.downloadCreateCalls.map((d) => d.filename);
  const playlistSaveAsFlags = ctrl.downloadCreateCalls.map((d) => d.saveAs);

  // R2: Реальная отмена активного скачивания (включая короткую ссылку on.soundcloud.com/... после резолва)
  window.__delayStreamMs = 1500;
  const cancelledEvents = [];
  const progressEvents = [];
  chrome.runtime.onMessage.addListener((m) => {{
    if (m && m.type === "scDlCancelled") cancelledEvents.push(m);
    if (m && m.type === "scDlProgress") progressEvents.push(m);
  }});
  const slowDlPromise = ctrl.dispatchMessage({{
    action: "downloadTrack",
    url: "https://soundcloud.com/dj/cancel-track",
  }});
  await new Promise((r) => setTimeout(r, 90));
  const cancelRes = await ctrl.dispatchMessage({{
    action: "cancelDownload",
    key: "https://soundcloud.com/dj/cancel-track",
  }});
  const slowDlRes = await slowDlPromise;
  const activeAfterCancel = await ctrl.dispatchMessage({{ action: "getActiveDownloads" }});

  // Регрессия R2: старт по короткой ссылке on.soundcloud.com/short-cancel -> резолв в канонический URL ->
  // прогресс содержит initialKey/key -> cancelDownload по исходной короткой ссылке реально останавливает задачу
  progressEvents.length = 0;
  const shortUrl = "https://on.soundcloud.com/short-cancel";
  const shortCancelEvents = [];
  const shortDlPromise = ctrl.dispatchMessage({{
    action: "downloadTrack",
    url: shortUrl,
  }});
  await new Promise((r) => setTimeout(r, 120));
  const shortProgressCount = progressEvents.filter(
    (p) => p.key === "https://soundcloud.com/dj/cancel-track" && (!p.initialKey || p.initialKey === shortUrl)
  ).length;
  const shortCancelRes = await ctrl.dispatchMessage({{
    action: "cancelDownload",
    key: shortUrl,
  }});
  const shortDlRes = await shortDlPromise;
  const shortActiveAfter = await ctrl.dispatchMessage({{ action: "getActiveDownloads" }});
  for (const ev of cancelledEvents) {{
    if (ev.key === "https://soundcloud.com/dj/cancel-track" || ev.initialKey === shortUrl || ev.key === shortUrl) {{
      shortCancelEvents.push(ev);
    }}
  }}

  await RealFetch("/report", {{
    method: "POST",
    headers: {{ "Content-Type": "application/json" }},
    body: JSON.stringify({{
      ok: true,
      sanEmpty,
      sanUndef,
      sanNull,
      defaultSubfolder: defaultSettings.subfolder,
      savedEmptySubfolder: savedEmpty.subfolder,
      reloadedSubfolder: reloadedAfterEmpty.subfolder,
      ffSaveHeaders,
      plSuccess: Boolean(plRes && plRes.success),
      plCount: downloadedFilenames.length,
      firstFilename: downloadedFilenames[0] || "",
      lastFilename: downloadedFilenames[downloadedFilenames.length - 1] || "",
      playlistSaveAsAllFalse: playlistSaveAsFlags.every((v) => v === false),
      batchTrackCallsCount: batchTrackCalls.length,
      cancelRes,
      slowDlRes,
      cancelledEventsCount: cancelledEvents.length,
      activeAfterCancelCount: (activeAfterCancel && activeAfterCancel.active || []).length,
      shortProgressCount,
      shortCancelRes,
      shortDlRes,
      shortActiveAfterCount: (shortActiveAfter && shortActiveAfter.active || []).length,
      shortCancelEventsCount: shortCancelEvents.length,
    }}),
  }});
}})().catch(async (err) => {{
  await RealFetch("/report", {{
    method: "POST",
    headers: {{ "Content-Type": "application/json" }},
    body: JSON.stringify({{ ok: false, error: String(err && err.stack || err) }}),
  }});
}});
</script>
</body>
</html>
"""


def _build_popup_e2e_html(ext_prefix: str, browser_kind: str) -> str:
    """
    Оборачивает реальную разметку popup.html + popup.css + i18n.js + popup.js с моком runtime,
    проверяя R1 (корень Загрузки/, кнопки выбора папки) и R2 (#cancel-download-btn).
    """
    popup_html = (CHROME_EXT_DIR if browser_kind == "chrome" else FIREFOX_EXT_DIR) / "popup.html"
    raw_html = popup_html.read_text(encoding="utf-8")
    mock_js = _make_runtime_mock_js(browser_kind)

    test_driver = """
    <script>
    (async () => {
      let reported = false;
      const sendReport = async (payload) => {
        if (reported) return;
        reported = true;
        await fetch("/report", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
      };

      window.addEventListener("error", (ev) => {
        sendReport({
          ok: false,
          error: "window.error: " + String((ev && ev.message) || ev),
        }).catch(() => {});
      });
      window.addEventListener("unhandledrejection", (ev) => {
        const reason = ev && ev.reason;
        sendReport({
          ok: false,
          error: "unhandledrejection: " + String((reason && reason.stack) || reason),
        }).catch(() => {});
      });

      const waitFor = async (condFn, label, timeoutMs = 5000) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (condFn()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timeout waiting for: " + label);
      };

      const ctrl = window.__scdlTestControl;
      // Регистрируем мок-бэкенд сообщений для popup.js
      let cancelTriggered = false;
      let finishSlowDownload = null;

      chrome.runtime.onMessage.addListener((msg) => {
        if (!msg || !msg.action) return undefined;
        if (msg.action === "getSettings") {
          return Promise.resolve({
            success: true,
            subfolder: "",
            lang: "ru",
            syncFolder: false,
            saveMode: "downloads",
            customFolderName: "",
            customFolderPath: "",
            saveAs: false,
            subscriberHq: false,
            bridgePermitted: true,
          });
        }
        if (msg.action === "getHistory") {
          return Promise.resolve({ success: true, history: [] });
        }
        if (msg.action === "getActiveDownloads") {
          return Promise.resolve({ success: true, active: [] });
        }
        if (msg.action === "checkDesktopBridge") {
          return Promise.resolve({ success: true, online: false, permissionGranted: true });
        }
        if (msg.action === "checkUpdate") {
          return Promise.resolve({ ok: true, hasUpdate: false, currentVersion: "1.8.1" });
        }
        if (msg.action === "downloadTrack") {
          return new Promise((resolve) => {
            finishSlowDownload = resolve;
          });
        }
        if (msg.action === "cancelDownload") {
          cancelTriggered = true;
          if (finishSlowDownload) {
            finishSlowDownload({ success: false, cancelled: true });
            finishSlowDownload = null;
          }
          return Promise.resolve({ success: true });
        }
        return Promise.resolve({ success: true });
      });

      // Подключаем реальный popup.js
      await new Promise((resolve, reject) => {
        const s = document.createElement("script");
        s.src = "popup.js";
        s.onload = resolve;
        s.onerror = reject;
        document.body.appendChild(s);
      });

      const summaryEl = document.getElementById("active-path-summary");
      const hasPickFolderBtn = Boolean(document.getElementById("pick-folder-btn"));
      const hasSaveAsBtn = Boolean(document.getElementById("save-as-btn"));
      const cancelBtn = document.getElementById("cancel-download-btn");
      const progressBox = document.getElementById("progress-box");
      const downloadBtn = document.getElementById("download-btn");
      const urlInput = document.getElementById("url-input");

      await waitFor(
        () => Boolean(summaryEl && summaryEl.textContent.trim().length > 0 && !downloadBtn.disabled),
        "popup init summaryText & ready downloadBtn"
      );
      const summaryText = summaryEl.textContent || "";

      // Запускаем скачивание и ждём отображения #progress-box и #cancel-download-btn
      urlInput.value = "https://soundcloud.com/dj/test-track";
      downloadBtn.click();
      await waitFor(() => !progressBox.hidden, "progressBox visible during download");

      const progressVisibleDuringDl = !progressBox.hidden;
      const cancelVisibleDuringDl = Boolean(cancelBtn && cancelBtn.offsetParent !== null);

      // Нажимаем отмену и ждём возврата UI в исходное состояние
      cancelBtn.click();
      await waitFor(
        () => progressBox.hidden && !downloadBtn.disabled,
        "progressBox hidden and downloadBtn enabled after cancel"
      );

      await sendReport({
        ok: true,
        summaryText,
        hasPickFolderBtn,
        hasSaveAsBtn,
        hasCancelBtn: Boolean(cancelBtn),
        progressVisibleDuringDl,
        cancelVisibleDuringDl,
        cancelTriggered,
        progressHiddenAfterCancel: progressBox.hidden,
        downloadBtnDisabledAfterCancel: downloadBtn.disabled,
      });
    })().catch(async (err) => {
      await fetch("/report", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ok: false, error: String(err && err.stack || err) }),
      });
    });
    </script>
    """

    patched = raw_html.replace(
        "<head>",
        f'<head>\n<base href="/{ext_prefix}/">\n<script>{mock_js}</script>',
    )
    patched = patched.replace('<script src="popup.js"></script>', test_driver)
    return patched


def _build_content_cancel_html(ext_prefix: str, browser_kind: str) -> str:
    """Проверяет кликабельность кнопки content.js в состоянии loading и отмену через scDlCancelled."""
    mock_js = _make_runtime_mock_js(browser_kind)
    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="/{ext_prefix}/content.css">
</head>
<body>
  <div class="listenEngagement">
    <div class="soundActions">
      <div class="sc-button-group">
        <button type="button" class="sc-button sc-button-secondary">Share</button>
      </div>
    </div>
  </div>
  <script>{mock_js}</script>
  <script>
  let cancelCalls = 0;
  let resolveDl = null;
  chrome.runtime.onMessage.addListener((msg) => {{
    if (!msg || !msg.action) return undefined;
    if (msg.action === "downloadTrack") {{
      return new Promise((resolve) => {{ resolveDl = resolve; }});
    }}
    if (msg.action === "cancelDownload") {{
      cancelCalls += 1;
      if (resolveDl) {{
        resolveDl({{ success: false, cancelled: true }});
        resolveDl = null;
      }}
      return Promise.resolve({{ success: true }});
    }}
    return Promise.resolve({{ success: true, active: [] }});
  }});
  </script>
  <script src="/{ext_prefix}/i18n.js"></script>
  <script src="/{ext_prefix}/content.js"></script>
  <script>
  (async () => {{
    await new Promise((r) => setTimeout(r, 150));
    const btn = document.querySelector(".listenEngagement .sc-dl-btn");
    const stateBefore = btn ? btn.dataset.scDlState : null;

    // 1-й клик -> loading, кнопка НЕ disabled
    btn.click();
    await new Promise((r) => setTimeout(r, 40));
    const stateLoading = btn.dataset.scDlState;
    const disabledWhileLoading = btn.disabled;

    // 2-й клик -> отмена и возврат в idle
    btn.click();
    await new Promise((r) => setTimeout(r, 60));
    const stateAfterClickCancel = btn.dataset.scDlState;

    // Проверка возврата в idle при внешнем событии scDlCancelled
    btn.click();
    await new Promise((r) => setTimeout(r, 40));
    const stateLoading2 = btn.dataset.scDlState;
    await window.__scdlTestControl.dispatchMessage({{
      type: "scDlCancelled",
      key: btn.dataset.scDlKey,
    }});
    await new Promise((r) => setTimeout(r, 40));
    const stateAfterEventCancel = btn.dataset.scDlState;

    await fetch("/report", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        ok: true,
        stateBefore,
        stateLoading,
        disabledWhileLoading,
        cancelCalls,
        stateAfterClickCancel,
        stateLoading2,
        stateAfterEventCancel,
      }}),
    }});
  }})().catch(async (err) => {{
    await fetch("/report", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ ok: false, error: String(err && err.stack || err) }}),
    }});
  }});
  </script>
</body>
</html>
"""


class TestExtensionsE2E(unittest.TestCase):
    """Изолированные E2E-тесты расширений Chrome и Firefox в реальных headless-браузерах."""

    _chrome_exe: str | None = None
    _firefox_exe: str | None = None
    _temp_dir: Path | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._chrome_exe = find_chrome_exe()
        cls._firefox_exe = find_firefox_exe()
        if not cls._chrome_exe:
            raise unittest.SkipTest("Google Chrome не найден")
        if not cls._firefox_exe:
            raise unittest.SkipTest("Mozilla Firefox не найден")
        cls._temp_dir = Path(tempfile.mkdtemp(prefix="scdl_ext_e2e_"))

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._temp_dir:
            for _ in range(4):
                try:
                    shutil.rmtree(cls._temp_dir, ignore_errors=False)
                    break
                except Exception:
                    time.sleep(0.25)
            else:
                shutil.rmtree(cls._temp_dir, ignore_errors=True)
            cls._temp_dir = None

    def _run_in_headless_browser(
        self,
        *,
        browser_name: str,
        page_path: str,
        page_html: str,
        timeout: float = 40.0,
    ) -> dict:
        done_ev = threading.Event()
        page_requested_ev = threading.Event()
        result_box: dict = {}

        ext_dirs = {
            "chrome-ext": CHROME_EXT_DIR,
            "firefox-ext": FIREFOX_EXT_DIR,
        }

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code: int, ctype: str, data: bytes) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                req_path = urllib.parse.urlparse(self.path).path
                if req_path == page_path:
                    page_requested_ev.set()
                    self._send(200, "text/html; charset=utf-8", page_html.encode("utf-8"))
                    return

                parts = req_path.lstrip("/").split("/", 1)
                if len(parts) == 2 and parts[0] in ext_dirs:
                    base = ext_dirs[parts[0]].resolve()
                    target = (base / parts[1]).resolve()
                    try:
                        target.relative_to(base)
                    except ValueError:
                        self._send(403, "text/plain", b"Forbidden")
                        return
                    if not target.is_file():
                        self._send(404, "text/plain", b"Not Found")
                        return
                    suf = target.suffix.lower()
                    ctype = (
                        "application/javascript; charset=utf-8"
                        if suf == ".js"
                        else "text/css; charset=utf-8"
                        if suf == ".css"
                        else "text/html; charset=utf-8"
                        if suf == ".html"
                        else "image/png"
                        if suf == ".png"
                        else "image/svg+xml"
                        if suf == ".svg"
                        else "application/octet-stream"
                    )
                    self._send(200, ctype, target.read_bytes())
                    return

                self._send(204, "text/plain", b"")

            def do_POST(self):
                req_path = urllib.parse.urlparse(self.path).path
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length > 0 else b""
                if req_path == "/report":
                    try:
                        result_box["data"] = json.loads(body.decode("utf-8"))
                    except Exception as exc:
                        result_box["data"] = {"ok": False, "error": str(exc)}
                    self._send(200, "text/plain", b"OK")
                    done_ev.set()
                    return
                self._send(404, "text/plain", b"Not Found")

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()

        url = f"http://127.0.0.1:{port}{page_path}"
        max_attempts = 3 if browser_name == "firefox" else 1
        finished = False
        try:
            for attempt in range(max_attempts):
                done_ev.clear()
                page_requested_ev.clear()
                result_box.clear()
                profile_dir = Path(tempfile.mkdtemp(prefix=f"{browser_name}_prof_", dir=str(self._temp_dir)))
                proc: subprocess.Popen | None = None
                try:
                    if browser_name == "chrome":
                        cmd = [
                            self._chrome_exe,
                            "--headless=new",
                            f"--user-data-dir={profile_dir}",
                            "--window-size=1280,900",
                            "--no-first-run",
                            "--no-default-browser-check",
                            "--disable-gpu",
                            "--mute-audio",
                            url,
                        ]
                    else:
                        (profile_dir / "user.js").write_text(
                            'user_pref("browser.shell.checkDefaultBrowser", false);\n'
                            'user_pref("toolkit.startup.max_resumed_crashes", -1);\n'
                            'user_pref("datareporting.policy.dataSubmissionEnabled", false);\n'
                            'user_pref("app.update.enabled", false);\n'
                            'user_pref("browser.startup.homepage_override.mstone", "ignore");\n'
                            'user_pref("startup.homepage_welcome_url", "");\n'
                            'user_pref("browser.newtabpage.enabled", false);\n',
                            encoding="utf-8",
                        )
                        cmd = [
                            self._firefox_exe,
                            "-headless",
                            "-no-remote",
                            "-wait-for-browser",
                            "-profile",
                            str(profile_dir),
                            "--window-size=1280,900",
                            url,
                        ]

                    proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=_NO_WIN,
                    )
                    if browser_name == "firefox" and attempt + 1 < max_attempts:
                        # В редких случаях холодный launcher Firefox на Windows не открывает начальный URL (reqs=[]):
                        # если за 10 с страница даже не запрошена, перезапускаем с новым профилем.
                        if not page_requested_ev.wait(timeout=10.0):
                            continue
                        finished = done_ev.wait(timeout=max(10.0, timeout - 10.0))
                    else:
                        finished = done_ev.wait(timeout=timeout)
                    break
                finally:
                    _kill_proc_tree(proc)
                    shutil.rmtree(profile_dir, ignore_errors=True)
            self.assertTrue(finished, f"Таймаут ожидания отчёта от headless {browser_name} ({page_path})")
        finally:
            server.shutdown()
            server.server_close()

        data = result_box.get("data") or {}
        self.assertTrue(data.get("ok"), f"Ошибка в браузере {browser_name}: {data}")
        return data

    # ── R3: Обязательная браузерная E2E-проверка прокрутки на Webi-DOM ───────

    def test_r3_scroll_webi_dom_and_comments_in_chrome_and_firefox(self) -> None:
        """
        В реальном headless Chrome и headless Firefox:
          - вверху #sc-dl-hero-overlay виден рядом с панелью трека;
          - при прокрутке далеко вниз (rect.bottom < 0) + динамическом комментарии:
            #sc-dl-hero-overlay скрыт, а в комментариях с Reply и More actions нет .sc-dl-btn / .sc-dl-webi-slot;
          - при прокрутке обратно вверх: #sc-dl-hero-overlay снова строго на панели трека.
        """
        cases = [
            ("chrome", "chrome-ext", "chrome"),
            ("firefox", "firefox-ext", "firefox"),
        ]
        for browser_name, ext_prefix, kind in cases:
            with self.subTest(browser=browser_name):
                html = _build_r3_page_html(ext_prefix, kind, "track_webi")
                res = self._run_in_headless_browser(
                    browser_name=browser_name,
                    page_path="/n/artist/track-name",
                    page_html=html,
                )

                # 1. Вверху страницы: кнопка видна и привязана к панели трека
                self.assertFalse(res["topOverlayHidden"], f"[{browser_name}] overlay скрыт вверху")
                self.assertTrue(res["topHasSlot"], f"[{browser_name}] нет .sc-dl-webi-slot на панели трека")
                self.assertGreater(res["topOverlayRect"]["width"], 20)
                self.assertGreater(
                    res["topOverlayRect"]["left"],
                    res["topHeroMoreRect"]["right"] - 2,
                    f"[{browser_name}] overlay не справа от More actions панели трека",
                )
                self.assertAlmostEqual(
                    res["topOverlayRect"]["top"],
                    res["topHeroMoreRect"]["top"],
                    delta=6,
                )

                # 2. Далеко внизу: панель трека ушла выше вьюпорта, комментарии видны, overlay скрыт
                self.assertLess(
                    res["downHeroMoreRect"]["bottom"],
                    0,
                    f"[{browser_name}] панель трека не ушла выше вьюпорта после скролла",
                )
                self.assertGreater(res["downDynRect"]["top"], 0)
                self.assertTrue(res["downOverlayHidden"], f"[{browser_name}] overlay НЕ скрылся при прокрутке вниз")
                self.assertEqual(res["downOverlayDisplay"], "none")
                self.assertEqual(
                    res["commentBtnsCount"],
                    0,
                    f"[{browser_name}] кнопка .sc-dl-btn проникла в блок комментариев!",
                )
                self.assertEqual(
                    res["commentSlotsCount"],
                    0,
                    f"[{browser_name}] класс .sc-dl-webi-slot применён к комментарию!",
                )

                # 3. Прокрутка обратно вверх: overlay снова появляется строго на панели трека
                self.assertFalse(res["backOverlayHidden"], f"[{browser_name}] overlay не вернулся после скролла вверх")
                self.assertTrue(res["backHasSlot"])
                self.assertAlmostEqual(
                    res["backOverlayRect"]["top"],
                    res["backHeroMoreRect"]["top"],
                    delta=6,
                )

    def test_r2_playlist_button_appears_in_chrome_and_firefox(self) -> None:
        """На страницах плейлистов (/artist/sets/my-set и /n/artist/sets/my-set) появляется кнопка скачивания."""
        for browser_name, ext_prefix, kind in (("chrome", "chrome-ext", "chrome"), ("firefox", "firefox-ext", "firefox")):
            with self.subTest(browser=browser_name, layout="classic"):
                html = _build_r3_page_html(ext_prefix, kind, "playlist_classic")
                res = self._run_in_headless_browser(
                    browser_name=browser_name,
                    page_path="/artist/sets/my-set",
                    page_html=html,
                )
                self.assertTrue(res["hasBtn"], f"[{browser_name}] кнопка не появилась на /artist/sets/my-set")
                self.assertEqual(res["url"], "https://soundcloud.com/artist/sets/my-set")

            with self.subTest(browser=browser_name, layout="webi"):
                html = _build_r3_page_html(ext_prefix, kind, "playlist_webi")
                res = self._run_in_headless_browser(
                    browser_name=browser_name,
                    page_path="/n/artist/sets/my-set",
                    page_html=html,
                )
                self.assertFalse(res["hidden"], f"[{browser_name}] overlay скрыт на /n/artist/sets/my-set")
                self.assertEqual(res["url"], "https://soundcloud.com/artist/sets/my-set")

    # ── R1 и R2 в background.js (Chrome и Firefox) ───────────────────────────

    def test_r1_r2_background_logic_in_chrome_and_firefox(self) -> None:
        """
        В реальном браузере исполняет background.js (Chrome и Firefox):
          - sanitizeSubfolder("" / undefined / null);
          - getSettings/saveSettings для пустого пути;
          - гидратация плейлиста батчами по 50 и нумерация "01 - ...";
          - прерывание активного скачивания через cancelDownload (AbortController + scDlCancelled);
          - encodeURIComponent заголовков в Firefox /api/save-file и saveAs: false для плейлистов.
        """
        for browser_name, ext_prefix, kind in (("chrome", "chrome-ext", "chrome"), ("firefox", "firefox-ext", "firefox")):
            with self.subTest(browser=browser_name):
                html = _build_r1_r2_logic_harness_html(ext_prefix, kind)
                res = self._run_in_headless_browser(
                    browser_name=browser_name,
                    page_path="/harness_bg.html",
                    page_html=html,
                    timeout=35.0,
                )

                # R1: пустой путь vs undefined/null
                self.assertEqual(res["sanEmpty"], "")
                self.assertEqual(res["sanUndef"], "SoundCloud")
                self.assertEqual(res["sanNull"], "SoundCloud")
                self.assertEqual(res["defaultSubfolder"], "SoundCloud")
                self.assertEqual(res["savedEmptySubfolder"], "")
                self.assertEqual(res["reloadedSubfolder"], "")

                if browser_name == "firefox":
                    hdrs = res["ffSaveHeaders"]
                    self.assertIsNotNone(hdrs)
                    self.assertEqual(
                        hdrs["X-SCDL-Filename"],
                        urllib.parse.quote("Артист — Трек.mp3", safe=""),
                    )
                    self.assertEqual(
                        hdrs["X-SCDL-Subdir"],
                        urllib.parse.quote("Сет №1", safe=""),
                    )
                    self.assertTrue(res["playlistSaveAsAllFalse"])

                # R2: плейлист 55 треков -> 1 батч (50 заглушек) + нумерация без SoundCloud/
                self.assertTrue(res["plSuccess"], res)
                self.assertEqual(res["plCount"], 55)
                self.assertEqual(res["batchTrackCallsCount"], 1)
                self.assertTrue(
                    res["firstFilename"].startswith("E2E Test Set/01 - "),
                    f"Неверный путь первого трека: {res['firstFilename']}",
                )
                self.assertTrue(
                    res["lastFilename"].startswith("E2E Test Set/55 - "),
                    f"Неверный путь последнего трека: {res['lastFilename']}",
                )

                # R2: отмена активной загрузки
                self.assertTrue(res["cancelRes"]["success"])
                self.assertIs(res["slowDlRes"].get("success"), False)
                self.assertIs(res["slowDlRes"].get("cancelled"), True)
                self.assertGreaterEqual(res["cancelledEventsCount"], 1)
                self.assertEqual(res["activeAfterCancelCount"], 0)

                # R2 (регрессия Gate 2): отмена по исходному ключу короткой ссылки on.soundcloud.com/...
                self.assertGreaterEqual(res["shortProgressCount"], 1, res)
                self.assertTrue(res["shortCancelRes"]["success"], res)
                self.assertEqual(res["shortCancelRes"].get("cancelledCount"), 1, res)
                self.assertIs(res["shortDlRes"].get("success"), False, res)
                self.assertIs(res["shortDlRes"].get("cancelled"), True, res)
                self.assertEqual(res["shortActiveAfterCount"], 0, res)
                self.assertGreaterEqual(res["shortCancelEventsCount"], 1, res)

    # ── R1 и R2 в popup.js и content.js (Chrome и Firefox) ──────────────────

    def test_r1_r2_popup_ui_and_content_cancel_in_chrome_and_firefox(self) -> None:
        """Проверяет popup.js (Загрузки/, кнопки выбора папки, #cancel-download-btn) и отмену в content.js."""
        for browser_name, ext_prefix, kind in (("chrome", "chrome-ext", "chrome"), ("firefox", "firefox-ext", "firefox")):
            with self.subTest(browser=browser_name, part="popup"):
                html = _build_popup_e2e_html(ext_prefix, kind)
                res = self._run_in_headless_browser(
                    browser_name=browser_name,
                    page_path="/popup_e2e.html",
                    page_html=html,
                )
                self.assertIn("Загрузки/", res["summaryText"])
                self.assertNotIn("SoundCloud/", res["summaryText"])
                self.assertTrue(res["hasPickFolderBtn"])
                self.assertTrue(res["hasCancelBtn"])
                self.assertTrue(res["progressVisibleDuringDl"])
                self.assertTrue(res["cancelVisibleDuringDl"])
                self.assertTrue(res["cancelTriggered"])
                self.assertTrue(res["progressHiddenAfterCancel"])
                self.assertFalse(res["downloadBtnDisabledAfterCancel"])
                if browser_name == "firefox":
                    self.assertTrue(res["hasSaveAsBtn"])

            with self.subTest(browser=browser_name, part="content_cancel"):
                html = _build_content_cancel_html(ext_prefix, kind)
                res = self._run_in_headless_browser(
                    browser_name=browser_name,
                    page_path="/artist/some-track",
                    page_html=html,
                )
                self.assertEqual(res["stateBefore"], "idle")
                self.assertEqual(res["stateLoading"], "loading")
                self.assertFalse(res["disabledWhileLoading"])
                self.assertEqual(res["cancelCalls"], 1)
                self.assertEqual(res["stateAfterClickCancel"], "idle")
                self.assertEqual(res["stateLoading2"], "loading")
                self.assertEqual(res["stateAfterEventCancel"], "idle")

        # Дополнительно проверяем наличие folder_picker.html/js для Chrome
        self.assertTrue((CHROME_EXT_DIR / "folder_picker.html").is_file())
        picker_js = (CHROME_EXT_DIR / "folder_picker.js").read_text(encoding="utf-8")
        self.assertIn("showDirectoryPicker", picker_js)


if __name__ == "__main__":
    unittest.main(verbosity=2)
