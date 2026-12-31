const state = {
  activeTab: "catalog",
  previousTab: "catalog",
  catalogMode: "list",
  searchQuery: "",
  searchMode: "title",
  selectedTypes: "anime-serial,anime",
  translationType: "",
  sort: "updated_at",
  sortManuallyChanged: false,
  groupResults: true,
  nextPage: "",
  items: [],
  catalogPool: [],
  catalogTotal: 0,
  catalogLastMs: 0,
  catalogLoading: false,
  gridCols: 0,
  catalogResizeTimer: null,
  bookmarks: [],
  history: [],
  downloads: [],
  activeDownloadsCount: 0,
  dlSubtab: "queue",
  offlineGroups: [],
  offlineTotalFiles: 0,
  transferPendingRaw: null,
  transferPendingName: "",
  confirmCallback: null,
  settings: {},
  currentCard: null,
  currentTrIndex: 0,
  currentSeasonIndex: 0,
  currentEpisode: null,
  selectedEpisodes: new Set(),
  trFilter: "all",
  trSearch: "",
  hls: null,
  resolvedStream: null,
  activeQuality: "",
  lastStreamEmbedUrl: "",
  historySaveTimer: 0,
  pendingSeekTime: 0,
  catalogAbort: null,
  translationsAbort: null,
  resolveAbort: null,
  prefetchNextTimer: null,
  searchDebounceTimer: null,
  downloadsPollTimer: null,
  pipMode: false,
  desktopMode: false,
  clientHostFails: {},
  clientDeadHosts: {},
};

const $ = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function getPosterCandidates(item) {
  const list = [];
  const raw = Array.isArray(item?.posters) && item.posters.length ? item.posters : [item?.poster];
  for (const u of raw) {
    if (u && typeof u === "string" && !list.includes(u)) {
      list.push(u);
    }
  }
  return list;
}

function isClientHostDead(url) {
  try {
    const h = new URL(url).hostname;
    const until = state.clientDeadHosts[h] || 0;
    if (until && Date.now() < until) return true;
    if (until) {
      delete state.clientDeadHosts[h];
      delete state.clientHostFails[h];
    }
  } catch (_) {}
  return false;
}

function markClientHostFail(url) {
  try {
    const h = new URL(url).hostname;
    const cnt = (state.clientHostFails[h] || 0) + 1;
    state.clientHostFails[h] = cnt;
    if (cnt >= 2) {
      state.clientDeadHosts[h] = Date.now() + 120000;
    }
  } catch (_) {}
}

function imgProxyMultiUrl(candidates) {
  if (!candidates || !candidates.length) return "/api/image?url=";
  return `/api/image?urls=${encodeURIComponent(candidates.slice(0, 5).join("|"))}`;
}

function bindPosterImage(imgEl, wrapEl, item, eager = true) {
  const candidates = getPosterCandidates(item);
  imgEl.referrerPolicy = "no-referrer";
  imgEl.decoding = "async";
  if (!eager) imgEl.loading = "lazy";

  const useProxyOnly = state.settings.network_mode === "proxy";
  const queue = [];

  if (!useProxyOnly && candidates.length) {
    const alive = candidates.filter((u) => !isClientHostDead(u));
    const ordered = alive.length ? alive : candidates;
    for (const u of ordered) queue.push({ url: u, direct: true });
  }
  if (candidates.length) {
    queue.push({ url: imgProxyMultiUrl(candidates), direct: false });
  } else {
    queue.push({ url: "/api/image?url=", direct: false });
  }

  let idx = 0;
  let timer = null;
  let done = false;

  const clearWatch = () => {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
  };

  const markLoaded = () => {
    done = true;
    clearWatch();
    imgEl.classList.add("loaded");
    if (wrapEl) wrapEl.classList.add("loaded");
  };

  imgEl.onload = () => {
    if (imgEl.naturalWidth > 0) {
      markLoaded();
    } else {
      tryNext();
    }
  };

  const tryNext = () => {
    if (done) return;
    clearWatch();
    if (idx > 0 && queue[idx - 1]?.direct) {
      markClientHostFail(queue[idx - 1].url);
    }
    while (idx < queue.length) {
      const next = queue[idx++];
      if (next.direct && isClientHostDead(next.url) && idx < queue.length) {
        continue;
      }
      if (next.direct) {
        timer = setTimeout(() => {
          if (!done && !(imgEl.complete && imgEl.naturalWidth > 0)) {
            tryNext();
          }
        }, 3500);
      }
      imgEl.src = next.url;
      if (imgEl.complete && imgEl.naturalWidth > 0) {
        markLoaded();
      }
      return;
    }
    imgEl.onerror = null;
    imgEl.src = "/api/image?url=";
    markLoaded();
  };

  imgEl.onerror = tryNext;
  tryNext();
}

function formatBytes(bytes) {
  const b = Number(bytes || 0);
  if (b < 1024) return `${b} Б`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} КБ`;
  if (b < 1024 * 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(1)} МБ`;
  return `${(b / (1024 * 1024 * 1024)).toFixed(2)} ГБ`;
}

function formatTime(sec) {
  const s = Math.max(0, Math.floor(Number(sec || 0)));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  return `${m}:${String(r).padStart(2, "0")}`;
}

function formatEta(sec) {
  const s = Math.max(0, Math.floor(Number(sec || 0)));
  if (!s) return "";
  if (s < 60) return `~${s}с`;
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `~${m}м ${r}с`;
}

function toast(msg, kind = "") {
  const box = $("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 3600);
}

function applyTheme(mode) {
  const resolved = mode === "light" ? "light" : "dark";
  if (resolved === "light") {
    document.documentElement.dataset.theme = "light";
  } else {
    delete document.documentElement.dataset.theme;
  }
  try {
    localStorage.setItem("td_theme", resolved);
  } catch (_) {}
  const sel = $("set-theme-mode");
  if (sel && sel.value !== resolved) {
    sel.value = resolved;
  }
}

function openConfirmModal(title, text, onConfirm) {
  state.confirmCallback = onConfirm;
  $("confirm-title").textContent = title;
  $("confirm-text").textContent = text;
  $("confirm-modal").classList.remove("hidden");
}

function closeConfirmModal() {
  state.confirmCallback = null;
  $("confirm-modal").classList.add("hidden");
}

async function apiJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

function pluralDubs(n) {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return `${n} озвучка`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${n} озвучки`;
  return `${n} озвучек`;
}

async function setPipMode(enabled) {
  const target = Boolean(enabled);
  try {
    const res = await apiJson("/api/window/pip", {
      method: "POST",
      body: JSON.stringify({ enabled: target }),
    });
    if (res && res.desktop) {
      state.desktopMode = true;
      if (res.ok) {
        state.pipMode = Boolean(res.pip);
        document.body.classList.toggle("pip-mode", state.pipMode);
        $("btn-pip").classList.toggle("btn-primary", state.pipMode);
        $("btn-pip").classList.toggle("btn-secondary", !state.pipMode);
      }
      return;
    }
  } catch (_) {}
  const v = $("video-player");
  try {
    if (!target) {
      if (document.pictureInPictureElement) await document.exitPictureInPicture();
      state.pipMode = false;
      document.body.classList.remove("pip-mode");
    } else if (v.requestPictureInPicture && v.readyState >= 1) {
      await v.requestPictureInPicture();
    } else {
      toast("Сначала запустите серию", "err");
    }
  } catch (e) {
    toast("Режим PiP недоступен в этом браузере", "err");
  }
}

function togglePipMode() {
  setPipMode(!state.pipMode);
}

async function switchTab(tab) {
  let savePromise = null;
  if (state.activeTab === "detail" && tab !== "detail") {
    if (state.pipMode) {
      await setPipMode(false);
    }
    savePromise = saveCurrentHistory();
    if (state.translationsAbort) {
      state.translationsAbort.abort();
      state.translationsAbort = null;
    }
    destroyPlayer();
  }
  if (tab !== "detail") {
    state.previousTab = tab;
  }
  state.activeTab = tab;
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  const target = $(`view-${tab}`);
  if (target) target.classList.add("active");

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === (tab === "detail" ? state.previousTab : tab));
  });

  if (tab === "history") {
    if (savePromise) await savePromise;
    loadHistory();
  }
  if (tab === "bookmarks") loadBookmarks();
  if (tab === "downloads") {
    refreshDownloads();
    loadOfflineLibrary();
    scheduleDownloadsPoll();
  }
  if (tab === "settings") loadSettings();
  if (tab === "transfer") loadTransferSummary();
  if (tab === "catalog") {
    requestAnimationFrame(() => syncCatalogGridRows());
  }
}

function destroyPlayer() {
  if (state.resolveAbort) {
    state.resolveAbort.abort();
    state.resolveAbort = null;
  }
  if (state.prefetchNextTimer) {
    clearTimeout(state.prefetchNextTimer);
    state.prefetchNextTimer = null;
  }
  if (document.pictureInPictureElement) {
    document.exitPictureInPicture().catch(() => {});
  }
  const video = $("video-player");
  if (state.hls) {
    try {
      state.hls.stopLoad();
      state.hls.detachMedia();
    } catch (_) {}
    state.hls.destroy();
    state.hls = null;
  }
  video.onerror = null;
  video.pause();
  video.removeAttribute("src");
  video.srcObject = null;
  video.load();
  state.resolvedStream = null;
  state.activeQuality = "";
  state.currentEpisode = null;
  $("now-playing-label").textContent = "Не воспроизводится";
  $("pip-ep-label").textContent = "";
  $("btn-dl-current").disabled = true;
  $("btn-ext-player").disabled = true;
  $("btn-copy-m3u8").disabled = true;
  $("btn-prev-ep").disabled = true;
  $("btn-next-ep").disabled = true;
}

function showPlayerOverlay(msg, loading = false, isError = false, resumeLabel = "") {
  $("player-overlay").classList.remove("hidden");
  $("player-message").textContent = msg;
  $("player-spinner").classList.toggle("hidden", !loading);
  $("player-error-actions").classList.toggle("hidden", !isError);
  const resWrap = $("player-resume-actions");
  if (resumeLabel && !loading && !isError) {
    $("btn-resume-saved").textContent = resumeLabel;
    resWrap.classList.remove("hidden");
  } else {
    resWrap.classList.add("hidden");
  }
}

function hidePlayerOverlay() {
  $("player-overlay").classList.add("hidden");
}

function getCurrentTranslation() {
  if (!state.currentCard || !state.currentCard.translations.length) return null;
  return state.currentCard.translations[state.currentTrIndex] || state.currentCard.translations[0];
}

function getCurrentSeason() {
  const tr = getCurrentTranslation();
  if (!tr || !tr.seasons || !tr.seasons.length) return null;
  return tr.seasons[state.currentSeasonIndex] || tr.seasons[0];
}

function getRating(card) {
  const r = card.rating_shiki || card.rating_kp || card.rating_imdb || 0;
  return r ? Number(r).toFixed(1) : "";
}

function renderCardElement(card, index = 0) {
  const el = document.createElement("div");
  el.className = "card";
  const rating = getRating(card);
  const dubsCount = card.translations_count || (card.translations ? card.translations.length : 1);
  const topRightBadge =
    state.groupResults || dubsCount > 1
      ? pluralDubs(dubsCount)
      : (card.translations && card.translations[0] ? card.translations[0].translation_title : "");
  const epText = card.is_serial
    ? (card.max_episodes ? `${card.max_episodes} эп.` : "Сериал")
    : "Фильм";
  const studiosText = (card.translations || [])
    .slice(0, 3)
    .map((t) => t.translation_title)
    .join(" · ");

  el.innerHTML = `
    <div class="card-poster-wrap">
      <img class="card-poster" alt="">
      <div class="card-top-badges">
        <span class="card-badge card-badge-rating">${rating ? `&#9733; ${rating}` : (card.year || "")}</span>
        ${topRightBadge ? `<span class="card-badge card-badge-dubs">${escapeHtml(topRightBadge)}</span>` : ""}
      </div>
      <div class="card-bottom-overlay">
        <span>${escapeHtml(epText)}${card.year && rating ? ` · ${card.year}` : ""}</span>
        <span>${escapeHtml(card.quality || "")}</span>
      </div>
    </div>
    <div class="card-body">
      <div class="card-title" title="${escapeHtml(card.title)}">${escapeHtml(card.title)}</div>
      ${card.title_orig ? `<div class="card-orig" title="${escapeHtml(card.title_orig)}">${escapeHtml(card.title_orig)}</div>` : ""}
      ${studiosText ? `<div class="card-dubs" title="${escapeHtml(studiosText)}">${escapeHtml(studiosText)}</div>` : ""}
    </div>
  `;
  const wrap = el.querySelector(".card-poster-wrap");
  const img = el.querySelector(".card-poster");
  bindPosterImage(img, wrap, card, index < 15);
  el.addEventListener("click", () => openTitleDetail(card));
  return el;
}

function getCatalogItemKey(item) {
  return state.groupResults ? item.group_key : (item.flat_key || item.kodik_id);
}

function getCatalogGridCols() {
  const grid = $("catalog-grid");
  if (!grid) return 1;
  const cs = getComputedStyle(grid);
  const raw = (cs.gridTemplateColumns || "").trim();
  if (raw && raw !== "none" && !raw.includes("repeat(")) {
    const tracks = raw.split(/\s+/).filter((t) => /^\d+(\.\d+)?px$/.test(t));
    if (tracks.length > 0) return tracks.length;
  }
  const w = grid.clientWidth || Math.max(200, (window.innerWidth || 1200) - 268);
  const gap = parseFloat(cs.columnGap || cs.gap) || 16;
  return Math.max(1, Math.floor((w + gap) / (185 + gap)));
}

function getCatalogVisibleCount(cols, allowZero = false) {
  const total = state.catalogPool.length;
  if (!total) return 0;
  if (state.catalogMode !== "list" || !state.nextPage || cols <= 1) {
    return total;
  }
  const aligned = Math.floor(total / cols) * cols;
  if (aligned === 0 && !allowZero) return total;
  return aligned;
}

function updateCatalogStatusText() {
  const statusEl = $("results-status");
  if (!statusEl) return;
  const total = state.catalogTotal || state.items.length;
  const msPart = state.catalogLastMs ? ` · ${state.catalogLastMs} мс` : "";
  statusEl.textContent = state.catalogMode === "search"
    ? `Поиск «${state.searchQuery}»: показано ${state.items.length} (всего: ${total})${msPart}`
    : `Каталог: показано ${state.items.length} из ${total}${msPart}`;
}

function syncCatalogGridRows() {
  if (state.activeTab !== "catalog" || state.catalogMode !== "list") return;
  if (!state.catalogPool.length) return;
  const grid = $("catalog-grid");
  if (!grid || !grid.children.length) return;
  if (!grid.firstElementChild || !grid.firstElementChild.classList.contains("card")) return;

  const cols = getCatalogGridCols();
  if (cols <= 0) return;
  const targetVis = getCatalogVisibleCount(cols, true);
  if (targetVis === 0) {
    if (state.nextPage && !state.catalogLoading) {
      fetchCatalog(true);
    }
    return;
  }

  state.gridCols = cols;
  const curCount = grid.children.length;
  if (curCount === targetVis && state.items.length === targetVis) return;

  state.items = state.catalogPool.slice(0, targetVis);
  if (targetVis > curCount) {
    const frag = document.createDocumentFragment();
    for (let i = curCount; i < targetVis; i++) {
      frag.appendChild(renderCardElement(state.items[i], i));
    }
    grid.appendChild(frag);
  } else if (targetVis < curCount) {
    while (grid.children.length > targetVis && grid.lastElementChild) {
      grid.lastElementChild.remove();
    }
  }
  $("btn-load-more").classList.toggle("hidden", !state.nextPage);
  updateCatalogStatusText();
}

function scheduleCatalogRowSync() {
  if (state.catalogResizeTimer) clearTimeout(state.catalogResizeTimer);
  state.catalogResizeTimer = setTimeout(() => {
    state.catalogResizeTimer = null;
    syncCatalogGridRows();
  }, 60);
}

function renderCatalogGrid(append = false) {
  const grid = $("catalog-grid");
  if (!state.items.length) {
    grid.innerHTML = '<div class="empty-state">Ничего не найдено. Попробуйте изменить запрос или фильтры.</div>';
    $("btn-load-more").classList.add("hidden");
    return;
  }
  const canAppend =
    append &&
    grid.children.length > 0 &&
    grid.firstElementChild &&
    grid.firstElementChild.classList.contains("card") &&
    grid.children.length <= state.items.length;
  if (!canAppend) grid.innerHTML = "";
  const startIdx = canAppend ? grid.children.length : 0;
  const frag = document.createDocumentFragment();
  for (let i = startIdx; i < state.items.length; i++) {
    frag.appendChild(renderCardElement(state.items[i], i));
  }
  grid.appendChild(frag);
  $("btn-load-more").classList.toggle("hidden", !state.nextPage);
  if (state.catalogMode === "list") {
    requestAnimationFrame(() => syncCatalogGridRows());
  }
}

async function fetchCatalogPage(useNextPage, signal) {
  const params = new URLSearchParams();
  params.set("group", state.groupResults ? "1" : "0");
  if (useNextPage && state.nextPage) {
    params.set("next_page", state.nextPage);
  } else {
    if (state.selectedTypes) params.set("types", state.selectedTypes);
    if (state.translationType) params.set("translation_type", state.translationType);
    const effectiveSort =
      state.catalogMode === "search" && !state.sortManuallyChanged
        ? "imdb_rating"
        : state.sort;
    if (effectiveSort) params.set("sort", effectiveSort);
  }
  let endpoint = "/api/catalog";
  if (state.catalogMode === "search" && state.searchQuery) {
    endpoint = "/api/search";
    params.set("q", state.searchQuery);
    params.set("mode", state.searchMode);
  }
  return apiJson(`${endpoint}?${params.toString()}`, { signal });
}

async function fetchCatalog(append = false) {
  if (state.catalogAbort) {
    state.catalogAbort.abort();
  }
  const controller = new AbortController();
  state.catalogAbort = controller;
  state.catalogLoading = true;

  const statusEl = $("results-status");
  const loadMoreBtn = $("btn-load-more");
  const prevVisible = append ? state.items.length : 0;

  if (!append) {
    state.catalogPool = [];
    state.items = [];
    state.nextPage = "";
    state.catalogTotal = 0;
    statusEl.textContent = "Загрузка...";
    $("catalog-grid").innerHTML = '<div class="catalog-loading-box"><img class="catalog-loading-gif" src="/static/rem_card.gif" alt=""><div>Загрузка тайтлов...</div></div>';
  } else if (loadMoreBtn) {
    loadMoreBtn.disabled = true;
    loadMoreBtn.textContent = "Загрузка...";
  }

  const t0 = performance.now();
  try {
    const existing = new Set(append ? state.catalogPool.map(getCatalogItemKey) : []);
    const appendItems = (rawItems) => {
      for (const it of rawItems || []) {
        const k = getCatalogItemKey(it);
        if (!existing.has(k)) {
          state.catalogPool.push(it);
          existing.add(k);
        }
      }
    };

    const data = await fetchCatalogPage(append, controller.signal);
    if (controller.signal.aborted) return;
    appendItems(data.items);
    state.nextPage = data.next_page || "";
    state.catalogTotal = data.total || state.catalogPool.length;

    let cols = getCatalogGridCols();
    let extraFetches = 0;
    while (state.catalogMode === "list" && state.nextPage && extraFetches < 3) {
      const targetCheck = getCatalogVisibleCount(cols, true);
      if (targetCheck > prevVisible) break;
      extraFetches += 1;
      const moreData = await fetchCatalogPage(true, controller.signal);
      if (controller.signal.aborted) return;
      appendItems(moreData.items);
      state.nextPage = moreData.next_page || "";
      if (moreData.total) state.catalogTotal = moreData.total;
      cols = getCatalogGridCols();
    }

    const visCount = getCatalogVisibleCount(cols, false);
    state.gridCols = cols;
    state.items = state.catalogPool.slice(0, visCount);
    state.catalogLastMs = Math.round(performance.now() - t0);
    updateCatalogStatusText();
    renderCatalogGrid(append);
  } catch (e) {
    if (e.name === "AbortError") return;
    statusEl.textContent = `Ошибка: ${e.message}`;
    if (!append) {
      await loadOfflineLibrary();
      const offBtnHtml = state.offlineTotalFiles > 0
        ? `<button id="btn-cat-go-offline" class="btn btn-green btn-sm">Смотреть офлайн (${state.offlineTotalFiles})</button>`
        : "";
      $("catalog-grid").innerHTML = `
        <div class="empty-state" style="grid-column:1/-1;">
          Не удалось загрузить каталог: ${escapeHtml(e.message)}<br><br>
          Проверьте подключение к интернету или настройки сети во вкладке «Настройки».
          <div class="empty-actions">
            <button id="btn-cat-retry" class="btn btn-primary btn-sm">Обновить каталог</button>
            ${offBtnHtml}
          </div>
        </div>`;
      const retryBtn = $("btn-cat-retry");
      if (retryBtn) retryBtn.addEventListener("click", () => fetchCatalog(false));
      const offBtn = $("btn-cat-go-offline");
      if (offBtn) {
        offBtn.addEventListener("click", () => {
          switchDownloadsSubtab("offline");
          switchTab("downloads");
        });
      }
    }
    toast(e.message, "err");
  } finally {
    if (state.catalogAbort === controller) {
      state.catalogLoading = false;
      if (loadMoreBtn) {
        loadMoreBtn.disabled = false;
        loadMoreBtn.textContent = "Загрузить ещё";
      }
    }
  }
}

function getHistoryForCard(card) {
  if (!card || !state.history.length) return null;
  const gk = card.group_key;
  return (
    state.history.find((h) => {
      if (gk && h.group_key === gk) return true;
      if (card.shikimori_id && h.shikimori_id && String(card.shikimori_id) === String(h.shikimori_id)) return true;
      if (card.kinopoisk_id && h.kinopoisk_id && String(card.kinopoisk_id) === String(h.kinopoisk_id)) return true;
      if (card.imdb_id && h.imdb_id && String(card.imdb_id) === String(h.imdb_id)) return true;
      return false;
    }) || null
  );
}

function getSavedEpisodeTime(card, season, episode) {
  const hist = getHistoryForCard(card);
  if (!hist) return 0;
  const epKey = `${Number(season || 0)}:${Number(episode || 1)}`;
  const epRec = hist.episodes_progress && hist.episodes_progress[epKey];
  let t = 0;
  let dur = 0;
  if (epRec) {
    t = Number(epRec.time || 0);
    dur = Number(epRec.duration || 0);
  } else if (Number(hist.season || 0) === Number(season || 0) && Number(hist.episode || 1) === Number(episode || 1)) {
    t = Number(hist.time || 0);
    dur = Number(hist.duration || 0);
  }
  if (t <= 2) return 0;
  if (dur > 30 && t >= dur - 10) return 0;
  return t;
}

function isBookmarked(card) {
  if (!card) return false;
  return state.bookmarks.some((b) => b.group_key === card.group_key);
}

function updateBookmarkButton() {
  const saved = isBookmarked(state.currentCard);
  const btn = $("btn-bookmark");
  btn.innerHTML = saved ? "&#9733; В избранном" : "&#9734; В избранное";
  btn.classList.toggle("btn-primary", saved);
  btn.classList.toggle("btn-secondary", !saved);
}

function prefetchEmbed(embedUrl) {
  if (!embedUrl) return;
  fetch("/api/prefetch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ embed_url: embedUrl }),
  }).catch(() => {});
}

function prefetchDefaultEpisode() {
  const tr = getCurrentTranslation();
  if (!tr) return;
  if (!tr.is_serial) {
    if (tr.link) prefetchEmbed(tr.link);
    return;
  }
  const season = getCurrentSeason();
  if (season && season.episodes && season.episodes.length) {
    prefetchEmbed(season.episodes[0].url);
  }
}

function prefetchNextEpisode() {
  const season = getCurrentSeason();
  if (!season || !state.currentEpisode) return;
  const idx = season.episodes.findIndex((e) => e.episode === state.currentEpisode.episode);
  const next = season.episodes[idx + 1];
  if (next && next.url) prefetchEmbed(next.url);
}

async function openTitleDetail(card, resumeOpts = null) {
  if (state.translationsAbort) state.translationsAbort.abort();
  if (state.resolveAbort) state.resolveAbort.abort();

  destroyPlayer();
  state.currentCard = JSON.parse(JSON.stringify(card));
  state.currentTrIndex = 0;
  state.currentSeasonIndex = 0;
  state.currentEpisode = null;
  state.selectedEpisodes.clear();
  state.trFilter = "all";
  state.trSearch = "";
  $("tr-search-input").value = "";
  document.querySelectorAll("#tr-filter-tabs .mini-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.trFilter === "all");
  });

  const savedHist = getHistoryForCard(card);
  const preferredTrId =
    resumeOpts?.translation_id ||
    (!state.groupResults && card.translations?.[0]?.translation_id) ||
    savedHist?.translation_id ||
    0;
  const preferredKodikId =
    resumeOpts?.kodik_id ||
    (!state.groupResults && card.translations?.[0]?.kodik_id) ||
    savedHist?.kodik_id ||
    "";

  switchTab("detail");
  renderDetailHeader();
  renderTranslationsPanel();
  renderEpisodesPanel();
  showPlayerOverlay("Загрузка серий и озвучек...", true, false);

  const needsLoad =
    !state.currentCard.translations_loaded ||
    (state.currentCard.is_serial && (!state.currentCard.translations[0]?.seasons?.length));

  if (needsLoad && (state.currentCard.shikimori_id || state.currentCard.kinopoisk_id || state.currentCard.imdb_id || state.currentCard.mdl_id || state.currentCard.title)) {
    const controller = new AbortController();
    state.translationsAbort = controller;
    $("translations-loading").classList.remove("hidden");
    try {
      const p = new URLSearchParams();
      if (state.currentCard.shikimori_id) p.set("shikimori_id", state.currentCard.shikimori_id);
      if (state.currentCard.kinopoisk_id) p.set("kinopoisk_id", state.currentCard.kinopoisk_id);
      if (state.currentCard.imdb_id) p.set("imdb_id", state.currentCard.imdb_id);
      if (state.currentCard.mdl_id) p.set("mdl_id", state.currentCard.mdl_id);
      if (state.currentCard.title) p.set("title", state.currentCard.title);
      if (state.currentCard.year) p.set("year", String(state.currentCard.year));
      const full = await apiJson(`/api/translations?${p.toString()}`, { signal: controller.signal });
      if (controller.signal.aborted) return;

      if (full.translations && full.translations.length) {
        if (full.card) {
          state.currentCard = { ...state.currentCard, ...full.card, translations: full.translations, translations_count: full.translations.length, translations_loaded: true };
        } else {
          state.currentCard.translations = full.translations;
          state.currentCard.translations_count = full.translations.length;
          state.currentCard.translations_loaded = true;
        }
        if (preferredTrId || preferredKodikId) {
          const foundIdx = state.currentCard.translations.findIndex(
            (t) => (preferredKodikId && t.kodik_id === preferredKodikId) || (preferredTrId && t.translation_id === preferredTrId)
          );
          if (foundIdx >= 0) state.currentTrIndex = foundIdx;
        }
        renderDetailHeader();
        renderTranslationsPanel();
        renderEpisodesPanel();
      }
    } catch (e) {
      if (e.name === "AbortError") return;
      toast(`Не удалось подгрузить все озвучки: ${e.message}`, "err");
    } finally {
      $("translations-loading").classList.add("hidden");
    }
  }

  const finalHist = getHistoryForCard(state.currentCard);
  if (resumeOpts) {
    playFromResume(resumeOpts);
  } else {
    const tr = getCurrentTranslation();
    if (tr && !tr.is_serial && tr.link) {
      state.pendingSeekTime = getSavedEpisodeTime(state.currentCard, 0, 1);
      playEpisode({ season: 0, episode: 1, url: tr.link, title: state.currentCard.title });
    } else if (tr && finalHist) {
      const sIdx = tr.seasons.findIndex((s) => s.season === finalHist.season);
      if (sIdx >= 0) {
        state.currentSeasonIndex = sIdx;
        renderEpisodesPanel();
      }
      const season = getCurrentSeason();
      const savedEp = season?.episodes?.find((e) => e.episode === finalHist.episode);
      const savedTime = savedEp ? getSavedEpisodeTime(state.currentCard, season.season, savedEp.episode) : 0;
      if (savedEp) {
        prefetchEmbed(savedEp.url);
        const lbl = savedTime > 0
          ? `Продолжить: Серия ${savedEp.episode} (${formatTime(savedTime)})`
          : `Смотреть: Серия ${savedEp.episode}`;
        showPlayerOverlay("Выберите серию справа или продолжите с сохранённого места", false, false, lbl);
      } else {
        showPlayerOverlay("Выберите серию справа для просмотра", false, false);
        prefetchDefaultEpisode();
      }
    } else {
      showPlayerOverlay("Выберите серию справа для просмотра", false, false);
      prefetchDefaultEpisode();
    }
  }
}

function playFromResume(opts) {
  const tr = getCurrentTranslation();
  if (!tr) return;
  if (!tr.is_serial) {
    state.pendingSeekTime = opts.time || 0;
    playEpisode({ season: 0, episode: 1, url: tr.link, title: state.currentCard.title });
    return;
  }
  const sIdx = tr.seasons.findIndex((s) => s.season === opts.season);
  state.currentSeasonIndex = sIdx >= 0 ? sIdx : 0;
  renderEpisodesPanel();
  const season = getCurrentSeason();
  if (!season || !season.episodes.length) return;
  const ep = season.episodes.find((e) => e.episode === opts.episode) || season.episodes[0];
  state.pendingSeekTime = opts.time || 0;
  playEpisode({ season: season.season, episode: ep.episode, url: ep.url, title: ep.title });
}

function renderDetailHeader() {
  const c = state.currentCard;
  if (!c) return;
  const isOffline = Boolean(c.is_offline);
  $("detail-topbar-title").textContent = c.title;
  $("detail-title").textContent = c.title;
  $("detail-subtitle").textContent = [c.title_orig, c.year || ""].filter(Boolean).join(" · ");
  $("detail-offline-badge").classList.toggle("hidden", !isOffline);
  $("btn-bookmark").classList.toggle("hidden", isOffline);
  $("translations-panel").classList.toggle("hidden", isOffline);
  $("player-quality").classList.toggle("hidden", isOffline);
  $("btn-dl-current").classList.toggle("hidden", isOffline);
  $("btn-copy-m3u8").classList.toggle("hidden", isOffline);
  $("btn-ext-player").textContent = isOffline ? "Системный плеер" : "Внешний";
  const dlQWrap = document.querySelector(".dl-quality-wrap");
  if (dlQWrap) dlQWrap.classList.toggle("hidden", isOffline);
  if (isOffline) {
    const dp = $("detail-poster");
    dp.onload = null;
    dp.onerror = null;
    dp.src = "/static/logo.png";
    dp.classList.add("loaded");
  } else {
    bindPosterImage($("detail-poster"), null, c, true);
  }
  $("detail-description").textContent = c.description || (isOffline ? "Локальный просмотр скачанных файлов без интернета." : "Описание отсутствует.");

  const badges = [];
  if (isOffline) badges.push('<span class="meta-chip">Локальные файлы</span>');
  if (c.rating_shiki) badges.push(`<span class="meta-chip meta-chip-gold">Shikimori ${Number(c.rating_shiki).toFixed(2)}</span>`);
  if (c.rating_kp) badges.push(`<span class="meta-chip meta-chip-gold">КП ${Number(c.rating_kp).toFixed(1)}</span>`);
  if (c.rating_imdb) badges.push(`<span class="meta-chip meta-chip-gold">IMDb ${Number(c.rating_imdb).toFixed(1)}</span>`);
  if (c.status) badges.push(`<span class="meta-chip">${escapeHtml(c.status)}</span>`);
  if (c.duration) badges.push(`<span class="meta-chip">${c.duration} мин</span>`);
  if (c.shikimori_id) badges.push(`<span class="meta-chip">Shiki #${escapeHtml(c.shikimori_id)}</span>`);
  if (c.kinopoisk_id) badges.push(`<span class="meta-chip">КП #${escapeHtml(c.kinopoisk_id)}</span>`);
  $("detail-badges").innerHTML = badges.join("");

  const genres = [...(c.genres || []), ...(c.studios || [])];
  $("detail-genres").innerHTML = genres.map((g) => `<span class="meta-chip">${escapeHtml(g)}</span>`).join("");
  if (!isOffline) updateBookmarkButton();
}

function renderTranslationsPanel() {
  const c = state.currentCard;
  const list = $("translations-list");
  list.innerHTML = "";
  if (!c || !c.translations) return;

  $("translations-count-badge").textContent = String(c.translations.length);
  const query = state.trSearch.trim().toLowerCase();

  const indexed = c.translations
    .map((tr, idx) => ({ tr, idx }))
    .filter(({ tr }) => {
      if (state.trFilter === "voice" && tr.translation_type === "subtitles") return false;
      if (state.trFilter === "subtitles" && tr.translation_type !== "subtitles") return false;
      if (query && !tr.translation_title.toLowerCase().includes(query)) return false;
      return true;
    });

  if (!indexed.length) {
    list.innerHTML = '<div class="empty-state" style="padding:18px;">Нет озвучек по фильтру</div>';
    return;
  }

  const frag = document.createDocumentFragment();
  for (const { tr, idx } of indexed) {
    const el = document.createElement("div");
    el.className = `tr-item ${idx === state.currentTrIndex ? "active" : ""}`;
    const isSub = tr.translation_type === "subtitles";
    const epsInfo = tr.is_serial ? `${tr.episodes_count || 0} эп.` : "Фильм";
    el.innerHTML = `
      <div class="tr-name" title="${escapeHtml(tr.translation_title)}">${escapeHtml(tr.translation_title)}</div>
      <div class="tr-meta">
        <span>${escapeHtml(epsInfo)}</span>
        <span class="tr-tag ${isSub ? "tr-tag-sub" : "tr-tag-voice"}">${isSub ? "СУБ" : "ОЗВ"}</span>
      </div>
    `;
    el.addEventListener("click", () => selectTranslation(idx));
    frag.appendChild(el);
  }
  list.appendChild(frag);
}

function selectTranslation(newIdx) {
  if (newIdx === state.currentTrIndex) return;
  const video = $("video-player");
  const wasPlayingEp = state.currentEpisode ? { ...state.currentEpisode } : null;
  const keepTime = video && !isNaN(video.currentTime) && video.currentTime > 2 ? video.currentTime : 0;

  state.currentTrIndex = newIdx;
  state.currentSeasonIndex = 0;
  state.selectedEpisodes.clear();

  const tr = getCurrentTranslation();
  if (tr && wasPlayingEp && tr.is_serial && tr.seasons.length) {
    const sIdx = tr.seasons.findIndex((s) => s.season === wasPlayingEp.season);
    if (sIdx >= 0) state.currentSeasonIndex = sIdx;
  }

  renderTranslationsPanel();
  renderEpisodesPanel();

  if (tr && wasPlayingEp) {
    if (!tr.is_serial && tr.link) {
      state.pendingSeekTime = keepTime;
      playEpisode({ season: 0, episode: 1, url: tr.link, title: state.currentCard.title });
      return;
    }
    const season = getCurrentSeason();
    if (season && season.episodes.length) {
      const sameEp = season.episodes.find((e) => e.episode === wasPlayingEp.episode) || season.episodes[0];
      state.pendingSeekTime = sameEp.episode === wasPlayingEp.episode ? keepTime : 0;
      playEpisode({ season: season.season, episode: sameEp.episode, url: sameEp.url, title: sameEp.title });
    }
  } else {
    prefetchDefaultEpisode();
  }
}

function renderEpisodesPanel() {
  const tr = getCurrentTranslation();
  const seasonsWrap = $("seasons-tabs");
  const epList = $("episodes-list");
  const batchControls = $("batch-controls");
  const movieActions = $("movie-actions");

  epList.innerHTML = "";
  seasonsWrap.innerHTML = "";

  if (!tr) return;

  if (!tr.is_serial) {
    $("episodes-panel-title").textContent = "Фильм / Видео";
    seasonsWrap.classList.add("hidden");
    batchControls.classList.add("hidden");
    movieActions.classList.remove("hidden");
    updatePrevNextButtons();
    return;
  }

  if (!tr.seasons || !tr.seasons.length) {
    $("episodes-panel-title").textContent = "Серии";
    seasonsWrap.classList.add("hidden");
    batchControls.classList.add("hidden");
    movieActions.classList.add("hidden");
    epList.innerHTML = '<div class="empty-state" style="padding:18px;">Загрузка списка серий...</div>';
    updatePrevNextButtons();
    return;
  }

  movieActions.classList.add("hidden");
  const isOffline = Boolean(state.currentCard && state.currentCard.is_offline);
  batchControls.classList.toggle("hidden", isOffline);

  if (tr.seasons.length > 1) {
    seasonsWrap.classList.remove("hidden");
    tr.seasons.forEach((s, idx) => {
      const b = document.createElement("button");
      b.className = `mini-tab ${idx === state.currentSeasonIndex ? "active" : ""}`;
      b.textContent = s.title || `Сезон ${s.season}`;
      b.addEventListener("click", () => {
        state.currentSeasonIndex = idx;
        state.selectedEpisodes.clear();
        renderEpisodesPanel();
      });
      seasonsWrap.appendChild(b);
    });
  } else {
    seasonsWrap.classList.add("hidden");
  }

  const season = getCurrentSeason();
  const eps = season ? season.episodes : [];
  $("episodes-panel-title").textContent = isOffline ? `Скачанные серии (${eps.length})` : `Серии (${eps.length})`;

  const frag = document.createDocumentFragment();
  for (const ep of eps) {
    const key = `${season.season}:${ep.episode}`;
    const isPlaying =
      state.currentEpisode &&
      state.currentEpisode.season === season.season &&
      state.currentEpisode.episode === ep.episode &&
      state.currentEpisode.url === ep.url;

    const row = document.createElement("div");
    row.className = `ep-row ${isPlaying ? "playing" : ""}`;

    if (!isOffline) {
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "ep-check";
      cb.checked = state.selectedEpisodes.has(key);
      cb.addEventListener("change", () => {
        if (cb.checked) state.selectedEpisodes.add(key);
        else state.selectedEpisodes.delete(key);
        updateSelectedButton();
      });
      row.appendChild(cb);
    }

    const main = document.createElement("div");
    main.className = "ep-main";
    const epName = ep.label
      ? ep.label
      : (ep.title ? `Серия ${ep.episode} · ${ep.title}` : `Серия ${ep.episode}`);
    const savedSec = getSavedEpisodeTime(state.currentCard, season.season, ep.episode);
    const hintText = isPlaying ? "Играет" : savedSec > 0 ? formatTime(savedSec) : "Смотреть";
    main.innerHTML = `<span class="ep-label">${escapeHtml(epName)}</span><span class="ep-play-hint">${escapeHtml(hintText)}</span>`;
    main.addEventListener("click", () => {
      state.pendingSeekTime = getSavedEpisodeTime(state.currentCard, season.season, ep.episode);
      playEpisode({ season: season.season, episode: ep.episode, url: ep.url, title: ep.title, label: ep.label });
    });

    row.appendChild(main);

    if (!isOffline) {
      const dlBtn = document.createElement("button");
      dlBtn.className = "btn btn-ghost btn-xs";
      dlBtn.title = "Скачать серию";
      dlBtn.innerHTML = "&#11015;";
      dlBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        enqueueEpisodes([{ season: season.season, episode: ep.episode, url: ep.url }]);
      });
      row.appendChild(dlBtn);
    }
    frag.appendChild(row);
  }
  epList.appendChild(frag);

  updateSelectedButton();
  updatePrevNextButtons();
}

function updateSelectedButton() {
  const count = state.selectedEpisodes.size;
  const btn = $("btn-dl-selected");
  btn.textContent = `Скачать выбранные (${count})`;
  btn.disabled = count === 0;
}

function updatePrevNextButtons() {
  const season = getCurrentSeason();
  const prevBtn = $("btn-prev-ep");
  const nextBtn = $("btn-next-ep");
  const pipPrev = $("btn-pip-prev");
  const pipNext = $("btn-pip-next");
  if (!season || !state.currentEpisode) {
    prevBtn.disabled = true;
    nextBtn.disabled = true;
    pipPrev.disabled = true;
    pipNext.disabled = true;
    return;
  }
  const idx = season.episodes.findIndex((e) => e.episode === state.currentEpisode.episode);
  const noPrev = idx <= 0;
  const noNext = idx < 0 || idx >= season.episodes.length - 1;
  prevBtn.disabled = noPrev;
  nextBtn.disabled = noNext;
  pipPrev.disabled = noPrev;
  pipNext.disabled = noNext;
}

async function playEpisode(epObj, forceRefresh = false) {
  const tr = getCurrentTranslation();
  if (!tr || !epObj.url) return;

  if (state.currentEpisode && state.currentEpisode.url !== epObj.url) {
    saveCurrentHistory();
  }

  if (state.resolveAbort) state.resolveAbort.abort();
  const controller = new AbortController();
  state.resolveAbort = controller;

  state.currentEpisode = epObj;
  state.lastStreamEmbedUrl = epObj.url;
  renderEpisodesPanel();

  if (state.currentCard && state.currentCard.is_offline) {
    const label = `${epObj.label || `Серия ${epObj.episode}`} — Офлайн`;
    $("now-playing-label").textContent = label;
    $("pip-ep-label").textContent = label;
    loadLocalVideoSource(epObj.url, state.pendingSeekTime);
    $("btn-ext-player").disabled = false;
    saveCurrentHistory();
    state.pendingSeekTime = 0;
    return;
  }

  const label = tr.is_serial
    ? `Серия ${epObj.episode} — ${tr.translation_title}`
    : `${state.currentCard.title} — ${tr.translation_title}`;
  $("now-playing-label").textContent = label;
  $("pip-ep-label").textContent = label;
  showPlayerOverlay(`Загрузка потока: ${label}...`, true, false);

  try {
    const info = await apiJson("/api/resolve", {
      method: "POST",
      body: JSON.stringify({ embed_url: epObj.url, force_refresh: forceRefresh }),
      signal: controller.signal,
    });
    if (controller.signal.aborted) return;

    state.resolvedStream = info;
    populateQualitySelector(info.qualities);
    const prefQ = state.activeQuality || state.settings.default_quality || "max";
    const chosen = pickQualityObj(info.qualities, prefQ);
    if (!chosen) throw new Error("Нет доступных потоков");
    loadHlsSource(chosen, state.pendingSeekTime, Boolean(info.direct_allowed));
    $("btn-dl-current").disabled = false;
    $("btn-ext-player").disabled = false;
    $("btn-copy-m3u8").disabled = false;
    saveCurrentHistory();
    state.pendingSeekTime = 0;
    if (state.prefetchNextTimer) clearTimeout(state.prefetchNextTimer);
    state.prefetchNextTimer = setTimeout(() => {
      state.prefetchNextTimer = null;
      prefetchNextEpisode();
    }, 1500);
  } catch (e) {
    if (e.name === "AbortError") return;
    showPlayerOverlay(e.message, false, true);
    toast(e.message, "err");
  }
}

function pickQualityObj(qualities, wanted) {
  if (!qualities || !qualities.length) return null;
  if (!wanted || wanted === "max") return qualities[0];
  const exact = qualities.find((q) => String(q.quality) === String(wanted));
  if (exact) return exact;
  return qualities[0];
}

function populateQualitySelector(qualities) {
  const sel = $("player-quality");
  sel.innerHTML = "";
  for (const q of qualities) {
    const opt = document.createElement("option");
    opt.value = q.quality;
    opt.textContent = q.label;
    sel.appendChild(opt);
  }
}

function loadLocalVideoSource(filePath, seekTo = 0) {
  const video = $("video-player");
  if (state.hls) {
    state.hls.destroy();
    state.hls = null;
  }
  hidePlayerOverlay();
  const rate = Number($("player-speed").value || 1);
  const src = `/api/local-video?path=${encodeURIComponent(filePath)}`;
  video.src = src;
  video.onerror = () => {
    showPlayerOverlay("Не удалось воспроизвести локальный файл (проверьте кодек или откройте в системном плеере)", false, true);
  };
  video.addEventListener(
    "loadedmetadata",
    () => {
      if (seekTo > 1 && (!video.duration || seekTo < video.duration - 2)) {
        video.currentTime = seekTo;
      }
      video.playbackRate = rate;
      video.play().catch(() => {});
    },
    { once: true }
  );
  video.load();
}

function loadHlsSource(qualityObj, seekTo = 0, tryDirect = true) {
  const video = $("video-player");
  video.onerror = null;
  state.activeQuality = qualityObj.quality;
  $("player-quality").value = qualityObj.quality;

  if (state.hls) {
    state.hls.destroy();
    state.hls = null;
  }

  hidePlayerOverlay();
  const src = tryDirect && qualityObj.url ? qualityObj.url : qualityObj.proxy_url;
  const rate = Number($("player-speed").value || 1);

  if (window.Hls && window.Hls.isSupported()) {
    const hls = new window.Hls({
      startFragPrefetch: true,
      maxBufferLength: 15,
      maxMaxBufferLength: 30,
      backBufferLength: 10,
      maxBufferSize: 30 * 1000 * 1000,
      enableWorker: true,
      fragLoadingMaxRetry: 3,
      manifestLoadingMaxRetry: 2,
      fragLoadingTimeOut: 12000,
    });
    state.hls = hls;
    let fellBackToProxy = !tryDirect;
    hls.loadSource(src);
    hls.attachMedia(video);
    hls.on(window.Hls.Events.MANIFEST_PARSED, () => {
      if (seekTo > 1) video.currentTime = seekTo;
      video.playbackRate = rate;
      video.play().catch(() => {});
    });
    hls.on(window.Hls.Events.ERROR, (_, data) => {
      if (data.fatal) {
        if (data.type === window.Hls.ErrorTypes.NETWORK_ERROR && !fellBackToProxy && qualityObj.proxy_url) {
          fellBackToProxy = true;
          const keepT = video.currentTime > 1 ? video.currentTime : seekTo;
          loadHlsSource(qualityObj, keepT, false);
          return;
        }
        if (data.type === window.Hls.ErrorTypes.NETWORK_ERROR) {
          hls.startLoad();
        } else if (data.type === window.Hls.ErrorTypes.MEDIA_ERROR) {
          hls.recoverMediaError();
        } else {
          showPlayerOverlay(`Ошибка плеера (${data.details || "HLS"})`, false, true);
        }
      }
    });
  } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
    video.src = qualityObj.proxy_url;
    video.addEventListener(
      "loadedmetadata",
      () => {
        if (seekTo > 1) video.currentTime = seekTo;
        video.playbackRate = rate;
        video.play().catch(() => {});
      },
      { once: true }
    );
  } else {
    showPlayerOverlay("Браузер не поддерживает HLS-воспроизведение", false, true);
  }
}

async function enqueueEpisodes(epList, overrideQuality = "") {
  const c = state.currentCard;
  const tr = getCurrentTranslation();
  if (!c || !tr || !epList.length) return;
  const quality = overrideQuality || $("batch-quality").value || "max";

  const payload = epList.map((ep) => ({
    title: c.title,
    translation: tr.translation_title,
    embed_url: ep.url,
    quality,
    season: ep.season || 0,
    episode: ep.episode || 0,
    is_serial: tr.is_serial,
    m3u8_url: ep.m3u8_url || "",
    resolved_quality: ep.resolved_quality || "",
  }));

  try {
    await apiJson("/api/downloads", {
      method: "POST",
      body: JSON.stringify({ items: payload }),
    });
    toast(`Добавлено в загрузки: ${payload.length}`, "ok");
    await refreshDownloads();
    scheduleDownloadsPoll();
  } catch (e) {
    toast(`Ошибка добавления: ${e.message}`, "err");
  }
}

async function openExportModal(epList) {
  const tr = getCurrentTranslation();
  const c = state.currentCard;
  if (!c || !tr || !epList.length) return;

  $("export-modal").classList.remove("hidden");
  $("export-status").textContent = `Извлечение ссылок (${epList.length})...`;
  $("export-textarea").value = "";

  try {
    const data = await apiJson("/api/export-links", {
      method: "POST",
      body: JSON.stringify({
        quality: $("batch-quality").value || "max",
        episodes: epList.map((ep) => ({
          title: c.title,
          season: ep.season || 0,
          episode: ep.episode || 0,
          embed_url: ep.url,
        })),
      }),
    });
    const okItems = (data.items || []).filter((x) => x.url);
    const lines = (data.items || []).map((x) => {
      const epTag = tr.is_serial ? `S${String(x.season || 1).padStart(2, "0")}E${String(x.episode || 1).padStart(2, "0")}` : "Movie";
      return x.url ? `# ${x.title} ${epTag} [${x.quality}]\n${x.url}` : `# ${x.title} ${epTag} — ОШИБКА: ${x.error}`;
    });
    $("export-status").textContent = `Готово: ${okItems.length} из ${(data.items || []).length}`;
    $("export-textarea").value = lines.join("\n");
  } catch (e) {
    $("export-status").textContent = `Ошибка: ${e.message}`;
  }
}

function saveCurrentHistory(useBeacon = false) {
  const c = state.currentCard;
  const tr = getCurrentTranslation();
  const ep = state.currentEpisode;
  if (!c || !tr || !ep) return Promise.resolve();
  const video = $("video-player");
  const isOffline = Boolean(c.is_offline);
  const entry = {
    group_key: c.group_key,
    kodik_id: tr.kodik_id,
    title: c.title,
    title_orig: c.title_orig,
    year: c.year,
    poster: c.poster,
    posters: c.posters || (c.poster ? [c.poster] : []),
    shikimori_id: c.shikimori_id,
    kinopoisk_id: c.kinopoisk_id,
    imdb_id: c.imdb_id,
    mdl_id: c.mdl_id,
    is_serial: tr.is_serial,
    is_offline: isOffline,
    offline_path: isOffline ? (ep.url || "") : "",
    translation_id: tr.translation_id,
    translation_title: tr.translation_title,
    season: ep.season || 0,
    episode: ep.episode || 1,
    time: Math.floor(video.currentTime > 1 ? video.currentTime : state.pendingSeekTime || 0),
    duration: Math.floor(video.duration || 0),
    card: isOffline
      ? null
      : {
          ...c,
          translations: [tr],
          translations_loaded: false,
        },
  };
  if (useBeacon && navigator.sendBeacon) {
    const blob = new Blob([JSON.stringify(entry)], { type: "application/json" });
    navigator.sendBeacon("/api/history", blob);
    return Promise.resolve();
  }
  return apiJson("/api/history", { method: "POST", body: JSON.stringify(entry) })
    .then((res) => {
      if (res && Array.isArray(res.items)) {
        state.history = res.items;
      }
    })
    .catch(() => {});
}

async function loadHistory() {
  try {
    const data = await apiJson("/api/history");
    state.history = data.items || [];
    renderHistory();
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderHistory() {
  const list = $("history-list");
  list.innerHTML = "";
  if (!state.history.length) {
    list.innerHTML = '<div class="empty-state">История просмотров пока пуста.</div>';
    return;
  }
  for (const h of state.history) {
    const pct = h.duration > 0 ? Math.min(100, Math.round((h.time / h.duration) * 100)) : 0;
    const epDesc = h.is_serial ? `Серия ${h.episode} · ` : "";
    const timeDesc = h.duration > 0 ? `${formatTime(h.time)} / ${formatTime(h.duration)}` : formatTime(h.time);
    const el = document.createElement("div");
    el.className = "history-card";
    el.innerHTML = `
      <img class="history-poster" alt="">
      <div class="history-info">
        <div class="history-title">${escapeHtml(h.title)}</div>
        <div class="history-sub">${escapeHtml(epDesc)}${escapeHtml(h.translation_title || "")} · ${timeDesc}</div>
        <div class="progress-bar"><div class="progress-fill" style="width:${pct}%"></div></div>
      </div>
      <div class="dl-actions">
        <button class="btn btn-primary btn-sm act-resume">Продолжить</button>
        <button class="btn btn-ghost btn-sm act-del">Удалить</button>
      </div>
    `;
    const imgEl = el.querySelector(".history-poster");
    const isOffHist = Boolean(h.is_offline || String(h.group_key || "").startsWith("offline:"));
    if (isOffHist) {
      imgEl.src = "/static/logo.png";
    } else {
      bindPosterImage(imgEl, null, h, true);
    }
    el.querySelector(".act-resume").addEventListener("click", () => {
      if (isOffHist) {
        resumeOfflineHistory(h);
        return;
      }
      openTitleDetail(h.card || h, {
        translation_id: h.translation_id,
        kodik_id: h.kodik_id,
        season: h.season,
        episode: h.episode,
        time: h.time,
      });
    });
    el.querySelector(".act-del").addEventListener("click", async () => {
      await apiJson("/api/history/remove", { method: "POST", body: JSON.stringify({ key: h.group_key }) });
      loadHistory();
    });
    list.appendChild(el);
  }
}

async function loadBookmarks() {
  try {
    const data = await apiJson("/api/bookmarks");
    state.bookmarks = data.items || [];
    renderBookmarks();
    updateBookmarkButton();
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderBookmarks() {
  const grid = $("bookmarks-grid");
  grid.innerHTML = "";
  if (!state.bookmarks.length) {
    grid.innerHTML = '<div class="empty-state">Список избранного пуст. Откройте тайтл и нажмите «В избранное».</div>';
    return;
  }
  state.bookmarks.forEach((item, idx) => {
    grid.appendChild(renderCardElement(item, idx));
  });
}

const STATUS_LABELS = {
  queued: "В очереди",
  resolving: "Получение ссылки...",
  downloading: "Загрузка",
  muxing: "Сборка MP4...",
  completed: "Готово",
  paused: "Пауза",
  cancelled: "Отменено",
  error: "Ошибка",
};

async function refreshDownloads() {
  try {
    const prevActive = state.activeDownloadsCount;
    const data = await apiJson("/api/downloads");
    state.downloads = data.tasks || [];
    state.activeDownloadsCount = data.active_count || 0;
    const badge = $("nav-dl-badge");
    badge.textContent = String(state.activeDownloadsCount);
    badge.classList.toggle("hidden", state.activeDownloadsCount === 0);
    const qBadge = $("dl-queue-count");
    if (qBadge) {
      qBadge.textContent = String(state.activeDownloadsCount);
      qBadge.classList.toggle("hidden", state.activeDownloadsCount === 0);
    }
    if (prevActive > state.activeDownloadsCount) {
      loadOfflineLibrary();
    }
    if (state.activeTab === "downloads" && state.dlSubtab === "queue") {
      renderDownloads();
    }
  } catch (_) {}
}

function switchDownloadsSubtab(subtab) {
  state.dlSubtab = subtab === "offline" ? "offline" : "queue";
  const isQ = state.dlSubtab === "queue";
  $("tab-dl-queue").classList.toggle("active", isQ);
  $("tab-dl-offline").classList.toggle("active", !isQ);
  $("downloads-list").classList.toggle("hidden", !isQ);
  $("offline-library-list").classList.toggle("hidden", isQ);
  $("btn-dl-clear").classList.toggle("hidden", !isQ);
  $("btn-dl-refresh-offline").classList.toggle("hidden", isQ);
  if (isQ) {
    renderDownloads();
  } else {
    loadOfflineLibrary();
  }
}

async function loadOfflineLibrary() {
  try {
    const data = await apiJson("/api/offline");
    state.offlineGroups = data.groups || [];
    state.offlineTotalFiles = Number(data.total_files || 0);
    const cntEl = $("dl-offline-count");
    if (cntEl) cntEl.textContent = String(state.offlineTotalFiles);
    const dirEl = $("dl-dir-subtitle");
    if (dirEl && data.download_dir) dirEl.textContent = data.download_dir;
    if (state.activeTab === "downloads" && state.dlSubtab === "offline") {
      renderOfflineLibrary();
    }
  } catch (_) {}
}

function renderOfflineLibrary() {
  const box = $("offline-library-list");
  if (!box) return;
  box.innerHTML = "";
  if (!state.offlineGroups.length) {
    box.innerHTML = `
      <div class="empty-state">
        Нет скачанных серий.<br><br>
        Скачайте серии из каталога — они автоматически появятся здесь и будут доступны для просмотра без интернета.
      </div>`;
    return;
  }
  const histByKey = {};
  for (const h of state.history || []) {
    if (h.group_key) histByKey[h.group_key] = h;
  }

  for (const grp of state.offlineGroups) {
    const gKey = `offline:${grp.group_title}`;
    const savedH = histByKey[gKey];
    const progMap = (savedH && savedH.episodes_progress) || {};

    const card = document.createElement("div");
    card.className = "offline-group-card";
    card.innerHTML = `
      <div class="offline-group-head">
        <div>
          <div class="offline-group-title">${escapeHtml(grp.group_title)}</div>
          <div class="offline-group-meta">${grp.count} файл. · ${formatBytes(grp.total_size)}</div>
        </div>
        <div class="dl-actions">
          <button class="btn btn-primary btn-sm act-play-grp">&#9654; Смотреть</button>
          <button class="btn btn-secondary btn-sm act-open-grp-dir">Папка</button>
        </div>
      </div>
      <div class="offline-ep-list"></div>
    `;
    card.querySelector(".act-play-grp").addEventListener("click", () => openOfflinePlayer(grp, null));
    card.querySelector(".act-open-grp-dir").addEventListener("click", () => {
      apiJson("/api/open-folder", { method: "POST", body: JSON.stringify({ path: grp.folder || "" }) });
    });

    const epWrap = card.querySelector(".offline-ep-list");
    for (const f of grp.files || []) {
      const epKey = `${Number(f.season || 0)}:${Number(f.episode || 0)}`;
      const epProg = progMap[epKey];
      const tSec = epProg ? Number(epProg.time || 0) : 0;
      const meta = [formatBytes(f.size)];
      if (f.quality) meta.push(f.quality);
      if (tSec > 5) meta.push(`остановлено на ${formatTime(tSec)}`);

      const row = document.createElement("div");
      row.className = `offline-ep-row ${tSec > 5 ? "has-progress" : ""}`;
      row.innerHTML = `
        <div class="offline-ep-main">
          <div class="offline-ep-name">&#9654; ${escapeHtml(f.ep_label)}</div>
          <div class="offline-ep-meta">${escapeHtml(meta.join(" · "))}</div>
        </div>
        <div class="dl-actions">
          <button class="btn btn-secondary btn-xs act-sys">Файл</button>
          <button class="btn btn-danger btn-xs act-del">Удалить</button>
        </div>
      `;
      row.querySelector(".offline-ep-main").addEventListener("click", () => openOfflinePlayer(grp, f));
      row.querySelector(".act-sys").addEventListener("click", (e) => {
        e.stopPropagation();
        apiJson("/api/open-file", { method: "POST", body: JSON.stringify({ path: f.path }) });
      });
      row.querySelector(".act-del").addEventListener("click", (e) => {
        e.stopPropagation();
        openConfirmModal(
          "Удалить скачанный файл?",
          `${f.ep_label}\n${f.filename} (${formatBytes(f.size)})`,
          async () => {
            try {
              const res = await apiJson("/api/offline/delete", {
                method: "POST",
                body: JSON.stringify({ path: f.path }),
              });
              state.offlineGroups = res.groups || [];
              state.offlineTotalFiles = Number(res.total_files || 0);
              const cntEl = $("dl-offline-count");
              if (cntEl) cntEl.textContent = String(state.offlineTotalFiles);
              renderOfflineLibrary();
              toast("Файл удалён", "ok");
            } catch (err) {
              toast(err.message, "err");
            }
          }
        );
      });
      epWrap.appendChild(row);
    }

    box.appendChild(card);
  }
}

function openOfflinePlayer(group, fileEntry = null, seekOverride = null) {
  const files = (group && group.files) || [];
  if (!files.length) {
    toast("Файлы не найдены", "err");
    return;
  }
  if (state.translationsAbort) state.translationsAbort.abort();
  if (state.resolveAbort) state.resolveAbort.abort();
  destroyPlayer();

  const bySeason = new Map();
  for (const f of files) {
    const s = Number(f.season || 0);
    if (!bySeason.has(s)) bySeason.set(s, []);
    bySeason.get(s).push(f);
  }

  const seasons = [];
  const pathToLoc = new Map();
  const sortedSeasons = Array.from(bySeason.keys()).sort((a, b) => a - b);
  sortedSeasons.forEach((sNum, sIdx) => {
    const used = new Set();
    const sEps = [];
    bySeason.get(sNum).forEach((f, idx) => {
      let epN = Number(f.episode || 0);
      if (epN <= 0 || used.has(epN)) {
        epN = idx + 1;
        while (used.has(epN)) epN += 1;
      }
      used.add(epN);
      const epObj = {
        season: sNum,
        episode: epN,
        url: f.path,
        label: f.ep_label,
        title: f.quality || "",
      };
      sEps.push(epObj);
      pathToLoc.set(String(f.path).toLowerCase(), { sIdx, sNum, epObj });
    });
    seasons.push({
      season: sNum,
      title: sNum > 0 ? `Сезон ${sNum}` : "Скачанные серии",
      episodes: sEps,
    });
  });

  const grpTitle = group.group_title || "Офлайн";
  state.currentCard = {
    group_key: `offline:${grpTitle}`,
    kodik_id: `offline:${grpTitle}`,
    title: grpTitle,
    title_orig: `Офлайн · ${files.length} файл. · ${formatBytes(group.total_size || 0)}`,
    poster: "",
    posters: [],
    year: 0,
    is_serial: true,
    is_offline: true,
    translations_loaded: true,
    translations: [
      {
        kodik_id: `offline:${grpTitle}`,
        translation_id: 0,
        translation_title: "Офлайн",
        translation_type: "voice",
        episodes_count: files.length,
        is_serial: true,
        seasons,
      },
    ],
  };
  state.currentTrIndex = 0;
  state.currentSeasonIndex = 0;
  state.currentEpisode = null;
  state.selectedEpisodes.clear();

  let targetLoc = null;
  if (fileEntry && fileEntry.path) {
    targetLoc = pathToLoc.get(String(fileEntry.path).toLowerCase()) || null;
  }
  if (!targetLoc) {
    const savedH = getHistoryForCard(state.currentCard);
    if (savedH && savedH.offline_path) {
      targetLoc = pathToLoc.get(String(savedH.offline_path).toLowerCase()) || null;
    }
    if (!targetLoc && savedH) {
      seasons.forEach((s, si) => {
        if (!targetLoc && s.season === Number(savedH.season || 0)) {
          const epM = s.episodes.find((x) => x.episode === Number(savedH.episode || 1));
          if (epM) targetLoc = { sIdx: si, sNum: s.season, epObj: epM };
        }
      });
    }
  }
  if (!targetLoc) {
    targetLoc = { sIdx: 0, sNum: seasons[0].season, epObj: seasons[0].episodes[0] };
  }

  state.currentSeasonIndex = targetLoc.sIdx;
  switchTab("detail");
  renderDetailHeader();
  renderEpisodesPanel();

  const seek =
    seekOverride !== null && seekOverride !== undefined
      ? Number(seekOverride || 0)
      : getSavedEpisodeTime(state.currentCard, targetLoc.sNum, targetLoc.epObj.episode);
  state.pendingSeekTime = seek;
  playEpisode(targetLoc.epObj);
}

async function playCompletedDownload(filePath, fallbackTitle) {
  await loadOfflineLibrary();
  const norm = String(filePath || "").toLowerCase();
  for (const grp of state.offlineGroups) {
    for (const f of grp.files || []) {
      if (String(f.path || "").toLowerCase() === norm) {
        openOfflinePlayer(grp, f);
        return;
      }
    }
  }
  openOfflinePlayer(
    {
      group_title: fallbackTitle || "Офлайн",
      count: 1,
      total_size: 0,
      files: [{ path: filePath, filename: fallbackTitle, ep_label: fallbackTitle || "Видео", season: 0, episode: 1, size: 0, quality: "" }],
    },
    { path: filePath }
  );
}

async function resumeOfflineHistory(h) {
  await loadOfflineLibrary();
  const offPath = String(h.offline_path || "").toLowerCase();
  const gTitle = String(h.title || "").trim();
  for (const grp of state.offlineGroups) {
    if (offPath) {
      const m = (grp.files || []).find((f) => String(f.path || "").toLowerCase() === offPath);
      if (m) {
        openOfflinePlayer(grp, m, Number(h.time || 0));
        return;
      }
    }
    if (grp.group_title === gTitle) {
      openOfflinePlayer(grp, null, Number(h.time || 0));
      return;
    }
  }
  toast("Локальный файл больше не найден на диске", "err");
}

function scheduleDownloadsPoll() {
  if (state.downloadsPollTimer) clearTimeout(state.downloadsPollTimer);
  const delay = state.activeDownloadsCount > 0 || state.activeTab === "downloads" ? 1000 : 12000;
  state.downloadsPollTimer = setTimeout(async () => {
    await refreshDownloads();
    scheduleDownloadsPoll();
  }, delay);
}

function renderDownloads() {
  const list = $("downloads-list");
  list.innerHTML = "";
  if (!state.downloads.length) {
    list.innerHTML = '<div class="empty-state">Очередь загрузок пуста. Выберите серию или фильм и нажмите «Скачать MP4».</div>';
    return;
  }

  for (const t of state.downloads) {
    const el = document.createElement("div");
    el.className = "dl-card";
    const epPart = t.is_serial && t.episode ? ` — S${String(t.season || 1).padStart(2, "0")}E${String(t.episode).padStart(2, "0")}` : "";
    const metaParts = [t.translation || "", t.resolved_quality || t.requested_quality];
    if (t.segments_total > 0 && t.status !== "completed") {
      metaParts.push(`${t.segments_done}/${t.segments_total} сегм.`);
    }
    if (t.bytes_downloaded > 0) metaParts.push(formatBytes(t.bytes_downloaded));
    if (t.speed_bps > 0) metaParts.push(`${formatBytes(t.speed_bps)}/с`);
    const eta = formatEta(t.eta_sec);
    if (eta) metaParts.push(eta);

    const fillCls = t.status === "completed" ? "done" : t.status === "error" ? "err" : "";

    let actionsHtml = "";
    if (t.status === "downloading" || t.status === "queued" || t.status === "resolving") {
      actionsHtml += `<button class="btn btn-secondary btn-xs" data-act="pause">Пауза</button>`;
      actionsHtml += `<button class="btn btn-danger btn-xs" data-act="cancel">Отмена</button>`;
    } else if (t.status === "paused") {
      actionsHtml += `<button class="btn btn-primary btn-xs" data-act="resume">Продолжить</button>`;
      actionsHtml += `<button class="btn btn-danger btn-xs" data-act="cancel">Отмена</button>`;
    } else if (t.status === "completed") {
      actionsHtml += `<button class="btn btn-primary btn-xs" data-act="play-offline">Смотреть</button>`;
      actionsHtml += `<button class="btn btn-secondary btn-xs" data-act="open-file">Файл</button>`;
      actionsHtml += `<button class="btn btn-secondary btn-xs" data-act="open-folder">Папка</button>`;
      actionsHtml += `<button class="btn btn-ghost btn-xs" data-act="remove">&times;</button>`;
    } else if (t.status === "error" || t.status === "cancelled") {
      actionsHtml += `<button class="btn btn-primary btn-xs" data-act="retry">Повторить</button>`;
      actionsHtml += `<button class="btn btn-ghost btn-xs" data-act="remove">Удалить</button>`;
    }

    el.innerHTML = `
      <div class="dl-info">
        <div class="dl-top">
          <div class="dl-title" title="${escapeHtml(t.title + epPart)}">${escapeHtml(t.title + epPart)}</div>
          <span class="dl-status ${t.status}">${STATUS_LABELS[t.status] || t.status} · ${t.progress}%</span>
        </div>
        <div class="progress-bar"><div class="progress-fill ${fillCls}" style="width:${t.progress}%"></div></div>
        <div class="dl-sub">${escapeHtml(metaParts.filter(Boolean).join(" · "))}</div>
        ${t.error ? `<div class="dl-error-text">${escapeHtml(t.error)}</div>` : ""}
      </div>
      <div class="dl-actions">${actionsHtml}</div>
    `;

    el.querySelectorAll("[data-act]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const act = btn.dataset.act;
        if (act === "play-offline") {
          playCompletedDownload(t.output_path, t.title + epPart);
        } else if (act === "open-file") {
          await apiJson("/api/open-file", { method: "POST", body: JSON.stringify({ path: t.output_path }) });
        } else if (act === "open-folder") {
          await apiJson("/api/open-folder", { method: "POST", body: JSON.stringify({ path: t.output_path }) });
        } else {
          await apiJson(`/api/downloads/${t.id}/${act}`, { method: "POST" });
          await refreshDownloads();
          scheduleDownloadsPoll();
        }
      });
    });

    list.appendChild(el);
  }
}

async function loadSettings() {
  try {
    const data = await apiJson("/api/settings");
    state.settings = data.settings || {};
    applyTheme(state.settings.theme_mode || "dark");
    $("set-download-dir").value = state.settings.download_dir || "";
    $("set-default-quality").value = state.settings.default_quality || "max";
    $("set-max-downloads").value = state.settings.max_concurrent_downloads || 2;
    $("set-seg-concurrency").value = state.settings.segment_concurrency || 8;
    $("set-remux-mp4").checked = Boolean(state.settings.remux_mp4);
    $("set-create-subfolders").checked = Boolean(state.settings.create_subfolders);
    $("set-auto-next").checked = Boolean(state.settings.auto_next_episode);
    $("set-network-mode").value = state.settings.network_mode || "direct";
    $("set-proxy-url").value = state.settings.proxy_url || "";
    $("set-preferred-mirror").value = state.settings.preferred_mirror || "auto";
    $("set-api-token").value = state.settings.api_token || "";
    $("set-api-token").placeholder = data.has_default_token
      ? "Встроенный токен активен (оставьте пустым)"
      : "Введите API-токен";
    $("batch-quality").value = state.settings.default_quality || "max";
    $("toggle-group").checked = state.settings.group_results !== false;
    state.groupResults = state.settings.group_results !== false;

    const ff = $("ffmpeg-status-pill");
    if (data.ffmpeg_available) {
      ff.textContent = "FFmpeg встроен и готов";
      ff.className = "status-pill ok";
    } else {
      ff.textContent = "FFmpeg не найден (сохранение в .ts)";
      ff.className = "status-pill warn";
    }
    toggleProxyField();
  } catch (e) {
    toast(e.message, "err");
  }
}

function toggleProxyField() {
  $("proxy-url-group").classList.toggle("hidden", $("set-network-mode").value !== "proxy");
}

async function saveSettings() {
  const patch = {
    theme_mode: $("set-theme-mode").value === "light" ? "light" : "dark",
    download_dir: $("set-download-dir").value.trim(),
    default_quality: $("set-default-quality").value,
    max_concurrent_downloads: Number($("set-max-downloads").value || 2),
    segment_concurrency: Number($("set-seg-concurrency").value || 8),
    remux_mp4: $("set-remux-mp4").checked,
    create_subfolders: $("set-create-subfolders").checked,
    auto_next_episode: $("set-auto-next").checked,
    network_mode: $("set-network-mode").value,
    proxy_url: $("set-proxy-url").value.trim(),
    preferred_mirror: $("set-preferred-mirror").value,
    api_token: $("set-api-token").value.trim(),
  };
  try {
    const data = await apiJson("/api/settings", { method: "POST", body: JSON.stringify(patch) });
    state.settings = data.settings;
    state.clientHostFails = {};
    state.clientDeadHosts = {};
    $("batch-quality").value = state.settings.default_quality || "max";
    toast("Настройки сохранены", "ok");
  } catch (e) {
    toast(e.message, "err");
  }
}

function formatTransferTimestamp(ts) {
  const num = Number(ts || 0);
  if (!num) return "";
  try {
    return new Date(num * 1000).toLocaleString("ru-RU");
  } catch (_) {
    return "";
  }
}

async function loadTransferSummary() {
  const el = $("transfer-local-stats");
  if (!el) return;
  try {
    const data = await apiJson("/api/transfer/summary");
    el.innerHTML = `<span>Сейчас на этом устройстве: <strong>${data.history_count || 0}</strong> в истории · <strong>${data.bookmarks_count || 0}</strong> в закладках</span>`;
  } catch (e) {
    el.textContent = `Не удалось получить статистику: ${e.message}`;
  }
}

async function exportTransferFile(quick = false) {
  const incH = $("tr-exp-history").checked;
  const incB = $("tr-exp-bookmarks").checked;
  if (!incH && !incB) {
    toast("Выберите хотя бы историю или закладки", "err");
    return;
  }
  const btn = quick ? $("btn-transfer-export-quick") : $("btn-transfer-export-file");
  const prevText = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Сохранение...";
  const resBox = $("transfer-export-result");
  try {
    const endpoint = quick ? "/api/transfer/export-quick" : "/api/transfer/export-file";
    const res = await apiJson(endpoint, {
      method: "POST",
      body: JSON.stringify({ include_history: incH, include_bookmarks: incB }),
    });
    if (res.cancelled) return;
    resBox.textContent = `Файл сохранён: ${res.filename}\nПуть: ${res.path}\nВыгружено: история — ${res.history_count}, закладки — ${res.bookmarks_count}`;
    resBox.classList.remove("hidden");
    toast(`Экспорт сохранён: ${res.filename}`, "ok");
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = prevText;
  }
}

function clearTransferPending() {
  state.transferPendingRaw = null;
  state.transferPendingName = "";
  $("transfer-preview-box").classList.add("hidden");
  $("transfer-file-input").value = "";
}

async function handleTransferFile(file) {
  try {
    const text = await file.text();
    state.transferPendingRaw = text;
    state.transferPendingName = file.name || "backup.json";
    $("transfer-import-result").classList.add("hidden");
    await refreshTransferPreview();
  } catch (e) {
    clearTransferPending();
    toast(`Не удалось прочитать файл: ${e.message}`, "err");
  }
}

async function refreshTransferPreview() {
  if (state.transferPendingRaw === null) return;
  const incH = $("tr-imp-history").checked;
  const incB = $("tr-imp-bookmarks").checked;
  const preferImp = $("tr-imp-prefer").checked;
  try {
    const res = await apiJson("/api/transfer/preview", {
      method: "POST",
      body: JSON.stringify({
        data: state.transferPendingRaw,
        include_history: incH,
        include_bookmarks: incB,
        prefer_import: preferImp,
      }),
    });
    const p = res.preview || {};
    const dt = formatTransferTimestamp(p.exported_at);
    $("transfer-preview-title").textContent = dt
      ? `Файл: ${state.transferPendingName} (от ${dt})`
      : `Файл: ${state.transferPendingName}`;
    const lines = [];
    if (incH) {
      lines.push(
        `История в файле: ${p.file_history_count} · добавится новых: ${p.history_added}, обновится: ${p.history_updated}, без изменений: ${p.history_unchanged} (итого станет: ${p.total_history_after})`
      );
    } else {
      lines.push(`История в файле: ${p.file_history_count} (пропущена настройкой)`);
    }
    if (incB) {
      lines.push(
        `Закладки в файле: ${p.file_bookmarks_count} · добавится новых: ${p.bookmarks_added}, уже есть: ${p.bookmarks_existing} (итого станет: ${p.total_bookmarks_after})`
      );
    } else {
      lines.push(`Закладки в файле: ${p.file_bookmarks_count} (пропущены настройкой)`);
    }
    $("transfer-preview-details").textContent = lines.join("\n");
    $("btn-transfer-apply").disabled = !incH && !incB;
    $("transfer-preview-box").classList.remove("hidden");
  } catch (e) {
    clearTransferPending();
    toast(e.message, "err");
  }
}

async function applyTransferImport() {
  if (state.transferPendingRaw === null) return;
  const incH = $("tr-imp-history").checked;
  const incB = $("tr-imp-bookmarks").checked;
  const preferImp = $("tr-imp-prefer").checked;
  if (!incH && !incB) {
    toast("Выберите хотя бы историю или закладки", "err");
    return;
  }
  const btn = $("btn-transfer-apply");
  btn.disabled = true;
  btn.textContent = "Применение...";
  try {
    const res = await apiJson("/api/transfer/import", {
      method: "POST",
      body: JSON.stringify({
        data: state.transferPendingRaw,
        include_history: incH,
        include_bookmarks: incB,
        prefer_import: preferImp,
      }),
    });
    const r = res.result || {};
    state.history = res.history || state.history;
    state.bookmarks = res.bookmarks || state.bookmarks;
    const summaryLines = [
      `Перенос успешно применён (${state.transferPendingName}):`,
      incH ? `• История: +${r.history_added} новых, обновлено: ${r.history_updated}, сохранено уникальных: ${r.history_kept}` : "",
      incB ? `• Закладки: +${r.bookmarks_added} новых, уже было: ${r.bookmarks_existing}, сохранено уникальных: ${r.bookmarks_kept}` : "",
    ].filter(Boolean);
    const outBox = $("transfer-import-result");
    outBox.textContent = summaryLines.join("\n");
    outBox.classList.remove("hidden");
    clearTransferPending();
    await loadTransferSummary();
    toast("Перенос данных завершён", "ok");
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Применить перенос";
  }
}

function bindEvents() {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("btn-sidebar-folder").addEventListener("click", () => {
    apiJson("/api/open-folder", { method: "POST", body: JSON.stringify({}) });
  });

  const searchInput = $("search-input");
  const clearBtn = $("btn-clear-search");

  searchInput.addEventListener("input", () => {
    const val = searchInput.value;
    clearBtn.classList.toggle("hidden", !val);
    if (state.searchDebounceTimer) clearTimeout(state.searchDebounceTimer);
    if ($("search-mode").value === "title") {
      if (!val.trim()) {
        state.searchQuery = "";
        state.catalogMode = "list";
        state.sortManuallyChanged = false;
        fetchCatalog(false);
      } else if (val.trim().length >= 3) {
        state.searchDebounceTimer = setTimeout(runSearch, 360);
      }
    }
  });

  searchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      if (state.searchDebounceTimer) clearTimeout(state.searchDebounceTimer);
      runSearch();
    }
  });

  clearBtn.addEventListener("click", () => {
    if (state.searchDebounceTimer) clearTimeout(state.searchDebounceTimer);
    searchInput.value = "";
    clearBtn.classList.add("hidden");
    state.searchQuery = "";
    state.catalogMode = "list";
    state.sortManuallyChanged = false;
    fetchCatalog(false);
  });

  $("btn-search").addEventListener("click", () => {
    if (state.searchDebounceTimer) clearTimeout(state.searchDebounceTimer);
    runSearch();
  });

  $("search-mode").addEventListener("change", () => {
    state.searchMode = $("search-mode").value;
    const hints = {
      title: "Введите название аниме, фильма или сериала...",
      shikimori: "Введите Shikimori ID или ссылку (например 16498)...",
      kinopoisk: "Введите Кинопоиск ID или ссылку (например 301)...",
      imdb: "Введите IMDb ID (например tt0903747)...",
      url: "Вставьте прямую ссылку на плеер (https://...)...",
    };
    searchInput.placeholder = hints[state.searchMode] || hints.title;
  });

  document.querySelectorAll("#type-pills .pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      document.querySelectorAll("#type-pills .pill").forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      state.selectedTypes = pill.dataset.types;
      fetchCatalog(false);
    });
  });

  $("filter-tr-type").addEventListener("change", () => {
    state.translationType = $("filter-tr-type").value;
    fetchCatalog(false);
  });

  $("filter-sort").addEventListener("change", () => {
    state.sort = $("filter-sort").value;
    state.sortManuallyChanged = true;
    fetchCatalog(false);
  });

  $("toggle-group").addEventListener("change", () => {
    state.groupResults = $("toggle-group").checked;
    apiJson("/api/settings", { method: "POST", body: JSON.stringify({ group_results: state.groupResults }) }).catch(() => {});
    fetchCatalog(false);
  });

  $("btn-load-more").addEventListener("click", () => fetchCatalog(true));

  const catalogGridEl = $("catalog-grid");
  if (catalogGridEl && typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(() => scheduleCatalogRowSync());
    ro.observe(catalogGridEl);
  }
  window.addEventListener("resize", () => scheduleCatalogRowSync());

  $("btn-back").addEventListener("click", () => {
    switchTab(state.previousTab || "catalog");
  });

  window.addEventListener("beforeunload", () => {
    if (state.activeTab === "detail") {
      saveCurrentHistory(true);
      destroyPlayer();
    }
  });

  $("btn-bookmark").addEventListener("click", async () => {
    if (!state.currentCard) return;
    const slim = {
      ...state.currentCard,
      translations: (state.currentCard.translations || []).slice(0, 5),
      translations_loaded: false,
    };
    const res = await apiJson("/api/bookmarks/toggle", { method: "POST", body: JSON.stringify(slim) });
    state.bookmarks = res.bookmarks || [];
    updateBookmarkButton();
    toast(res.saved ? "Добавлено в избранное" : "Удалено из избранного", "ok");
  });

  document.querySelectorAll("#tr-filter-tabs .mini-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#tr-filter-tabs .mini-tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.trFilter = btn.dataset.trFilter;
      renderTranslationsPanel();
    });
  });

  $("tr-search-input").addEventListener("input", () => {
    state.trSearch = $("tr-search-input").value;
    renderTranslationsPanel();
  });

  $("player-quality").addEventListener("change", () => {
    if (!state.resolvedStream) return;
    const q = state.resolvedStream.qualities.find((x) => x.quality === $("player-quality").value);
    if (!q) return;
    const video = $("video-player");
    const t = video.currentTime || 0;
    loadHlsSource(q, t, Boolean(state.resolvedStream.direct_allowed));
  });

  $("player-speed").addEventListener("change", () => {
    $("video-player").playbackRate = Number($("player-speed").value || 1);
  });

  $("btn-skip-intro").addEventListener("click", () => {
    const v = $("video-player");
    if (!isNaN(v.duration)) {
      v.currentTime = Math.min(v.duration - 1, v.currentTime + 85);
    }
  });

  $("btn-pip").addEventListener("click", togglePipMode);
  $("btn-pip-exit").addEventListener("click", () => setPipMode(false));
  $("btn-pip-prev").addEventListener("click", () => stepEpisode(-1));
  $("btn-pip-next").addEventListener("click", () => stepEpisode(1));

  $("btn-prev-ep").addEventListener("click", () => stepEpisode(-1));
  $("btn-next-ep").addEventListener("click", () => stepEpisode(1));

  $("btn-dl-current").addEventListener("click", () => {
    if (!state.currentEpisode) return;
    const chosen = state.resolvedStream?.qualities?.find((q) => q.quality === state.activeQuality);
    enqueueEpisodes(
      [
        {
          season: state.currentEpisode.season,
          episode: state.currentEpisode.episode,
          url: state.currentEpisode.url,
          m3u8_url: chosen ? chosen.url : "",
          resolved_quality: chosen ? chosen.label : "",
        },
      ],
      state.activeQuality || "max"
    );
  });

    $("btn-ext-player").addEventListener("click", async () => {
    if (state.currentCard && state.currentCard.is_offline && state.currentEpisode?.url) {
      await apiJson("/api/open-file", {
        method: "POST",
        body: JSON.stringify({ path: state.currentEpisode.url }),
      });
      toast("Файл открыт в системном плеере", "ok");
      return;
    }
    const chosen = state.resolvedStream?.qualities?.find((q) => q.quality === state.activeQuality) || state.resolvedStream?.qualities?.[0];
    if (!chosen) return;
    await apiJson("/api/open-external-player", {
      method: "POST",
      body: JSON.stringify({ url: chosen.url, title: $("now-playing-label").textContent }),
    });
    toast("Поток передан во внешний плеер", "ok");
  });

  $("btn-copy-m3u8").addEventListener("click", async () => {
    const chosen = state.resolvedStream?.qualities?.find((q) => q.quality === state.activeQuality) || state.resolvedStream?.qualities?.[0];
    if (!chosen) return;
    try {
      await navigator.clipboard.writeText(chosen.url);
      toast("Прямая ссылка .m3u8 скопирована", "ok");
    } catch (_) {
      toast(chosen.url);
    }
  });

  $("btn-retry-stream").addEventListener("click", () => {
    if (state.currentEpisode) playEpisode(state.currentEpisode, true);
  });

  $("btn-resume-saved").addEventListener("click", () => {
    const hist = getHistoryForCard(state.currentCard);
    if (!hist) return;
    playFromResume({
      translation_id: hist.translation_id,
      kodik_id: hist.kodik_id,
      season: hist.season,
      episode: hist.episode,
      time: getSavedEpisodeTime(state.currentCard, hist.season, hist.episode),
    });
  });

  $("btn-open-net-settings").addEventListener("click", () => {
    switchTab("settings");
  });

  $("btn-select-all").addEventListener("click", () => {
    const season = getCurrentSeason();
    if (!season) return;
    season.episodes.forEach((ep) => state.selectedEpisodes.add(`${season.season}:${ep.episode}`));
    renderEpisodesPanel();
  });

  $("btn-deselect-all").addEventListener("click", () => {
    state.selectedEpisodes.clear();
    renderEpisodesPanel();
  });

  $("btn-select-range").addEventListener("click", () => {
    const season = getCurrentSeason();
    if (!season) return;
    const from = Number($("range-from").value || 1);
    const to = Number($("range-to").value || 99999);
    season.episodes.forEach((ep) => {
      if (ep.episode >= from && ep.episode <= to) {
        state.selectedEpisodes.add(`${season.season}:${ep.episode}`);
      }
    });
    renderEpisodesPanel();
  });

  $("btn-dl-selected").addEventListener("click", () => {
    const season = getCurrentSeason();
    if (!season) return;
    const eps = season.episodes
      .filter((ep) => state.selectedEpisodes.has(`${season.season}:${ep.episode}`))
      .map((ep) => ({ season: season.season, episode: ep.episode, url: ep.url }));
    enqueueEpisodes(eps);
  });

  $("btn-dl-season").addEventListener("click", () => {
    const season = getCurrentSeason();
    if (!season) return;
    const eps = season.episodes.map((ep) => ({ season: season.season, episode: ep.episode, url: ep.url }));
    enqueueEpisodes(eps);
  });

  $("btn-export-links").addEventListener("click", () => {
    const season = getCurrentSeason();
    if (!season) return;
    const chosen = season.episodes.filter((ep) => state.selectedEpisodes.has(`${season.season}:${ep.episode}`));
    const target = chosen.length ? chosen : season.episodes;
    openExportModal(target.map((ep) => ({ season: season.season, episode: ep.episode, url: ep.url })));
  });

  $("btn-watch-movie").addEventListener("click", () => {
    const tr = getCurrentTranslation();
    if (tr && tr.link) {
      state.pendingSeekTime = getSavedEpisodeTime(state.currentCard, 0, 1);
      playEpisode({ season: 0, episode: 1, url: tr.link, title: state.currentCard.title });
    }
  });

  $("btn-dl-movie").addEventListener("click", () => {
    const tr = getCurrentTranslation();
    if (tr && tr.link) {
      enqueueEpisodes([{ season: 0, episode: 1, url: tr.link }]);
    }
  });

  $("btn-export-movie").addEventListener("click", () => {
    const tr = getCurrentTranslation();
    if (tr && tr.link) {
      openExportModal([{ season: 0, episode: 1, url: tr.link }]);
    }
  });

  $("btn-close-export").addEventListener("click", () => $("export-modal").classList.add("hidden"));
  $("btn-close-export-2").addEventListener("click", () => $("export-modal").classList.add("hidden"));
  $("btn-copy-export").addEventListener("click", async () => {
    const txt = $("export-textarea").value;
    if (!txt) return;
    try {
      await navigator.clipboard.writeText(txt);
      toast("Ссылки скопированы в буфер обмена", "ok");
    } catch (_) {}
  });

  $("btn-clear-history").addEventListener("click", async () => {
    await apiJson("/api/history", { method: "DELETE" });
    loadHistory();
  });

  $("btn-dl-open-dir").addEventListener("click", () => {
    apiJson("/api/open-folder", { method: "POST", body: JSON.stringify({}) });
  });

  $("btn-dl-clear").addEventListener("click", async () => {
    await apiJson("/api/downloads/clear", { method: "POST" });
    refreshDownloads();
  });

  $("btn-dl-refresh-offline").addEventListener("click", () => loadOfflineLibrary());
  document.querySelectorAll(".dl-subtab").forEach((btn) => {
    btn.addEventListener("click", () => switchDownloadsSubtab(btn.dataset.dlSubtab));
  });

  $("btn-confirm-close").addEventListener("click", closeConfirmModal);
  $("btn-confirm-cancel").addEventListener("click", closeConfirmModal);
  $("btn-confirm-ok").addEventListener("click", async () => {
    const cb = state.confirmCallback;
    closeConfirmModal();
    if (cb) await cb();
  });

  $("set-theme-mode").addEventListener("change", () => {
    const mode = $("set-theme-mode").value === "light" ? "light" : "dark";
    applyTheme(mode);
    state.settings.theme_mode = mode;
    apiJson("/api/settings", { method: "POST", body: JSON.stringify({ theme_mode: mode }) }).catch(() => {});
  });

  $("set-network-mode").addEventListener("change", toggleProxyField);
  $("btn-save-settings").addEventListener("click", saveSettings);

  $("btn-transfer-export-file").addEventListener("click", () => exportTransferFile(false));
  $("btn-transfer-export-quick").addEventListener("click", () => exportTransferFile(true));
  $("btn-transfer-pick").addEventListener("click", (e) => {
    e.stopPropagation();
    $("transfer-file-input").value = "";
    $("transfer-file-input").click();
  });
  const dropzone = $("transfer-dropzone");
  dropzone.addEventListener("click", () => {
    $("transfer-file-input").value = "";
    $("transfer-file-input").click();
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("drag-over");
  });
  dropzone.addEventListener("dragleave", () => {
    dropzone.classList.remove("drag-over");
  });
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("drag-over");
    const f = e.dataTransfer?.files?.[0];
    if (f) handleTransferFile(f);
  });
  $("transfer-file-input").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (f) handleTransferFile(f);
  });
  $("tr-imp-history").addEventListener("change", () => {
    if (state.transferPendingRaw !== null) refreshTransferPreview();
  });
  $("tr-imp-bookmarks").addEventListener("change", () => {
    if (state.transferPendingRaw !== null) refreshTransferPreview();
  });
  $("tr-imp-prefer").addEventListener("change", () => {
    if (state.transferPendingRaw !== null) refreshTransferPreview();
  });
  $("btn-transfer-apply").addEventListener("click", applyTransferImport);
  $("btn-transfer-cancel").addEventListener("click", clearTransferPending);

  $("btn-pick-dir").addEventListener("click", async () => {
    const data = await apiJson("/api/pick-folder", { method: "POST" });
    if (data.folder) $("set-download-dir").value = data.folder;
  });

  $("btn-run-diag").addEventListener("click", async () => {
    await saveSettings();
    const box = $("diag-result");
    box.classList.remove("hidden");
    box.textContent = "Проверка соединения с каталогом и видеопотоками...";
    try {
      const r = await apiJson("/api/diagnostics", { method: "POST" });
      const lines = [
        `Режим сети: ${r.network_mode}`,
        `API каталога: ${r.api_ok ? `OK (${r.api_host})` : `ОШИБКА (${r.api_error})`}`,
        `Видеопоток: ${r.stream_ok ? `OK (зеркало ${r.mirror_used})` : `ОШИБКА (${r.stream_error})`}`,
        r.qualities_found?.length ? `Качества: ${r.qualities_found.join(", ")}` : "",
        r.detected_ip ? `Внешний IP: ${r.detected_ip}` : "",
        `Время отклика: ${r.latency_ms} мс`,
      ];
      box.textContent = lines.filter(Boolean).join("\n");
    } catch (e) {
      box.textContent = `Ошибка диагностики: ${e.message}`;
    }
  });

  const video = $("video-player");
  video.addEventListener("timeupdate", () => {
    const now = Date.now();
    if (now - state.historySaveTimer > 5000 && video.currentTime > 3) {
      state.historySaveTimer = now;
      saveCurrentHistory();
    }
  });
  video.addEventListener("pause", () => {
    if (video.currentTime > 3) saveCurrentHistory();
  });
  video.addEventListener("ended", () => {
    saveCurrentHistory();
    if (state.settings.auto_next_episode !== false) {
      stepEpisode(1);
    }
  });

  document.addEventListener("keydown", (e) => {
    if (state.activeTab !== "detail") return;
    const tag = (e.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    if (e.key === "Escape" && state.pipMode) {
      e.preventDefault();
      setPipMode(false);
      return;
    }
    if (e.code === "KeyI") {
      e.preventDefault();
      togglePipMode();
      return;
    }
    const v = $("video-player");
    if (!v.src && !state.hls) return;

    if (e.code === "Space" || e.key === "k" || e.key === "K") {
      e.preventDefault();
      if (v.paused) v.play().catch(() => {});
      else v.pause();
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      v.currentTime = Math.min(v.duration || 0, v.currentTime + 5);
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      v.currentTime = Math.max(0, v.currentTime - 5);
    } else if (e.key === "l" || e.key === "L") {
      v.currentTime = Math.min(v.duration || 0, v.currentTime + 10);
    } else if (e.key === "j" || e.key === "J") {
      v.currentTime = Math.max(0, v.currentTime - 10);
    } else if (e.key === "m" || e.key === "M") {
      v.muted = !v.muted;
    } else if (e.key === "f" || e.key === "F") {
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      else $("player-box").requestFullscreen?.().catch(() => {});
    } else if (e.key === "n" || e.key === "N") {
      stepEpisode(1);
    } else if (e.key === "p" || e.key === "P") {
      stepEpisode(-1);
    }
  });
}

function stepEpisode(delta) {
  const season = getCurrentSeason();
  if (!season || !state.currentEpisode) return;
  const idx = season.episodes.findIndex((e) => e.episode === state.currentEpisode.episode);
  const next = season.episodes[idx + delta];
  if (!next) return;
  state.pendingSeekTime = getSavedEpisodeTime(state.currentCard, season.season, next.episode);
  playEpisode({ season: season.season, episode: next.episode, url: next.url, title: next.title, label: next.label });
}

function runSearch() {
  const q = $("search-input").value.trim();
  state.searchMode = $("search-mode").value;
  if (!q) {
    state.searchQuery = "";
    state.catalogMode = "list";
    state.sortManuallyChanged = false;
    fetchCatalog(false);
    return;
  }
  state.searchQuery = q;
  state.catalogMode = "search";
  fetchCatalog(false);
}

function dismissSplash() {
  const splash = $("startup-splash");
  if (!splash || splash.classList.contains("hidden")) return;
  splash.classList.add("fade-out");
  setTimeout(() => {
    splash.classList.add("hidden");
    const gif = $("splash-gif");
    if (gif) gif.removeAttribute("src");
  }, 440);
}

async function init() {
  const startedAt = performance.now();
  const safetyTimer = setTimeout(dismissSplash, 3800);
  bindEvents();
  await loadSettings();
  apiJson("/api/window/state")
    .then((w) => {
      state.desktopMode = Boolean(w && w.desktop);
    })
    .catch(() => {});
  loadBookmarks();
  loadHistory();
  loadOfflineLibrary();
  await fetchCatalog(false);
  const st = $("splash-status");
  if (st) st.textContent = "Подготовка обложек...";
  const elapsed = performance.now() - startedAt;
  const minDelay = Math.max(0, 1800 - elapsed);
  if (minDelay > 0) {
    await new Promise((r) => setTimeout(r, minDelay));
  }
  clearTimeout(safetyTimer);
  dismissSplash();
  await refreshDownloads();
  scheduleDownloadsPoll();
}

init();
