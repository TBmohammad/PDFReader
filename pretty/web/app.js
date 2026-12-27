import * as pdfjsLib from '/vendor/pdfjs/pdf.min.mjs';
import { getStroke } from '/vendor/perfect-freehand.mjs';

pdfjsLib.GlobalWorkerOptions.workerSrc = '/vendor/pdfjs/pdf.worker.min.mjs';

const PEN_COLORS = ['#ef4444', '#3b82f6', '#111827', '#10b981', '#a855f7'];
const HIGHLIGHT_COLORS = ['#fde047', '#86efac', '#f9a8d4', '#93c5fd', '#fdba74'];
const FILTERS = ['normal', 'warm', 'dark'];
const FILTER_LABELS = { normal: 'Normal', warm: 'Warm (reading)', dark: 'Dark (night)' };

// ---------- Native bridge (WebKitGTK 6.0) ----------
function postNative(payload) {
  try {
    if (window.webkit?.messageHandlers?.pdfreader) {
      window.webkit.messageHandlers.pdfreader.postMessage(JSON.stringify(payload));
    }
  } catch (_) {}
}

// ---------- App State ----------
const urlParams = new URLSearchParams(window.location.search);
const SLOT = parseInt(urlParams.get('slot') || '1', 10) || 1;
const INITIAL_FILE = urlParams.get('file') || '';

let prefs = {
  theme: 'dark',
  accent: 'en-GB',
  pageFilter: 'normal',
  autoSpeak: false,
};

let currentFile = null; // { id, path, name, url }
let pdfDoc = null;
let numPages = 0;
let basePageDims = []; // [{width, height}] at scale 1 (populated lazily; default page 1)
let pageWrappers = []; // index = pageNum - 1
let pageStates = new Map(); // pageNum -> { renderedScale, renderTask, pdfCanvas, textLayer, drawCanvas }
let currentPage = 1;
let zoomMode = 'fit-width'; // 'fit-width' | 'custom'
let currentScale = 1.25;
let pageObserver = null;
let thumbObserver = null;
let thumbsBuilt = false;
let saveTimer = null;
let resizeTimer = null;
let zoomRenderTimer = null;
let scrollRaf = 0;
let isRestoring = false;

// Temporary drawing state (in-memory only, lost on close)
let activeTool = 'select'; // 'select' | 'highlight' | 'pen' | 'eraser'
let penColor = PEN_COLORS[0];
let highlightColor = HIGHLIGHT_COLORS[0];
let strokeSize = 4;
let neatPen = true;
let inkPen = true;
let strokesByPage = new Map(); // pageNum -> [{ tool, color, width, points: [{x,y}] }]
let undoStack = [];
let redoStack = [];
let isDrawing = false;
let activeStroke = null;
let activeDrawPage = null;

// Comments / Essay notes (persisted per PDF in comments.json)
let comments = []; // [{ id, page, x, y, task, text, targetBand, review, updatedAt }]
let activeCommentId = null;
let commentSaveTimer = null;
let textNotes = []; // [{ id, page, x, y, text, color, size }]
let textSaveTimer = null;

// Popover state
let selectedText = '';
let popRequestSeq = 0;
let vocabConfig = {url: '', hasKey: false};
let aiConfig = { baseUrl: '', model: '', reasoningEffort: '', hasApiKey: false };
let ttsConfig = { wordEngine: 'auto', pageEngine: 'auto', piperModel: '', pagePause: 1.0 };
let ttsStatus = { google: false, edge: false, piper: false, espeak: false };

// Read Aloud state
let readingActive = false;
let readingPaused = false;
let readAllPages = false;
let readingPage = 1;
let readPendingNext = false;
let readPendingSeg = null;
let readCurrentSeg = null; // { pageNum, segments, idx }
let readActiveHl = null; // { pageNum, rects: [{x, y, w, h}] }
const readDoneByPage = new Map(); // pageNum -> [{x, y, w, h}]
let activeReadSeq = 0;
let readPollTimer = null;
let readNextTimer = null;
let readSessionId = 0;

// Timer state
let timerMode = 'stopwatch'; // 'stopwatch' | 'countdown'
let timerSeconds = 0;
let timerInitial = 0;
let timerInterval = null;

// ---------- DOM Refs ----------
const $ = (id) => document.getElementById(id);
const elToolbar = $('toolbar');
const elWelcome = $('welcome');
const elRecentSection = $('recent-section');
const elRecentList = $('recent-list');
const elSidebar = $('sidebar');
const elThumbList = $('thumb-list');
const elViewer = $('viewer-container');
const elPages = $('pages-container');
const elPageInput = $('page-input');
const elPageCount = $('page-count');
const elDrawOptions = $('draw-options');
const elSwatches = $('color-swatches');
const elStrokeSize = $('stroke-size');
const elBtnNeatPen = $('btn-neat-pen');
const elBtnInkPen = $('btn-ink-pen');
const elBtnUndo = $('btn-undo');
const elBtnRedo = $('btn-redo');
const elBtnZoomFit = $('btn-zoom-fit');
const elBtnAccent = $('btn-accent');
const elBtnReadPrev = $('btn-read-prev');
const elBtnRead = $('btn-read');
const elReadLabel = $('read-label');
const elBtnReadNext = $('btn-read-next');
const elBtnReadRestart = $('btn-read-restart');
const elBtnReadMenu = $('btn-read-menu');
const elReadMenu = $('read-menu');
const elBtnFilter = $('btn-filter');
const elBtnSidebar = $('btn-sidebar');
const elBtnTimer = $('btn-timer');
const elTimerDisplay = $('timer-display');
const elTimerMenu = $('timer-menu');
const elPopover = $('pronounce-popover');
const elPopWord = $('pop-word');
const elPopPhonetic = $('pop-phonetic');
const elPopDefWrap = $('pop-def-wrap');
const elPopPos = $('pop-pos');
const elPopDef = $('pop-def');
const elBtnDefSpeak = $('btn-def-speak');
const elPopFa = $('pop-fa');
const elPopAiResult = $('pop-ai-result');
const elPopAiModel = $('pop-ai-model');
const elBtnAiSpeak = $('btn-ai-speak');
const elBtnAiCopy = $('btn-ai-copy');
const elPopAiEn = $('pop-ai-en');
const elPopAiNote = $('pop-ai-note');
const elPopAiFa = $('pop-ai-fa');
const elPopAiBar = $('pop-ai-bar');
const elBtnAiExplain = $('btn-ai-explain');
const elBtnAiLabel = $('btn-ai-label');
const elPopAiError = $('pop-ai-error');
const elSettingsModal = $('settings-modal');
const elAboutModal = $('about-modal');
const elAiKeyInput = $('ai-key-input');
const elAiKeyStatus = $('ai-key-status');
const elBtnClearKey = $('btn-clear-key');
const elAiUrlInput = $('ai-url-input');
const elAiModelInput = $('ai-model-input');
const elAiEffortInput = $('ai-effort-input');
const elTtsWordEngine = $('tts-word-engine');
const elTtsPageEngine = $('tts-page-engine');
const elTtsPiperModel = $('tts-piper-model');
const elTtsPagePause = $('tts-page-pause');
const elTtsStatusLine = $('tts-status-line');
const elCommentModal = $('comment-modal');
const elCommentTitle = $('comment-modal-title');
const elCommentWC = $('comment-word-count');
const elCommentTask = $('comment-task-input');
const elCommentText = $('comment-text-input');
const elCommentBand = $('comment-band-select');
const elBtnCommentReview = $('btn-comment-review');
const elBtnCommentReviewLabel = $('btn-comment-review-label');
const elCommentReviewError = $('comment-review-error');
const elCommentReview = $('comment-review');
const elRevBandBadge = $('rev-band-badge');
const elRevModelBadge = $('rev-model-badge');
const elRevSummaryEn = $('rev-summary-en');
const elRevSummaryFa = $('rev-summary-fa');
const elRevGrammarSec = $('rev-grammar-sec');
const elRevGrammarList = $('rev-grammar-list');
const elRevTipsSec = $('rev-tips-sec');
const elRevTipsTitle = $('rev-tips-title');
const elRevTipsList = $('rev-tips-list');
const elRevTipsFaList = $('rev-tips-fa-list');
const elRevUpgradedSec = $('rev-upgraded-sec');
const elRevUpgradedTitle = $('rev-upgraded-title');
const elRevUpgradedText = $('rev-upgraded-text');
const elBtnRevSpeak = $('btn-rev-speak');
const elCommentSaveHint = $('comment-save-hint');
const elPopUk = $('pop-speak-uk');
const elPopUs = $('pop-speak-us');
const elPopSlow = $('pop-speak-slow');
const elToast = $('toast');

let toastTimer = null;
function showToast(msg, ms = 1800) {
  elToast.textContent = msg;
  elToast.classList.remove('hidden');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => elToast.classList.add('hidden'), ms);
}

// ---------- Preferences ----------
function applyTheme(theme) {
  prefs.theme = theme === 'light' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', prefs.theme);
  postNative({ action: 'set_theme', theme: prefs.theme });
}

function applyAccent(accent) {
  prefs.accent = accent === 'en-US' ? 'en-US' : 'en-GB';
  elBtnAccent.textContent = prefs.accent === 'en-GB' ? 'UK' : 'US';
}

function applyFilter(filter) {
  prefs.pageFilter = FILTERS.includes(filter) ? filter : 'normal';
  elPages.classList.remove('filter-normal', 'filter-warm', 'filter-dark');
  elPages.classList.add(`filter-${prefs.pageFilter}`);
}

function savePrefs() {
  fetch('/api/prefs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(prefs),
  }).catch(() => {});
}

// ---------- Recent Files ----------
function renderRecents(recents) {
  if (!recents || !recents.length) {
    elRecentSection.classList.add('hidden');
    elRecentList.innerHTML = '';
    return;
  }
  elRecentSection.classList.remove('hidden');
  elRecentList.innerHTML = '';

  for (const item of recents) {
    const li = document.createElement('li');
    li.className = 'recent-item';

    const p1 = item.slots?.['1']?.page;
    const p2 = item.slots?.['2']?.page;
    const metaParts = [];
    if (p1) metaParts.push(`Win 1: p. ${p1}`);
    if (p2) metaParts.push(`Win 2: p. ${p2}`);
    const metaText = metaParts.length ? metaParts.join('  •  ') : 'Recently opened';

    const ico = document.createElement('div');
    ico.className = 'recent-ico';
    ico.textContent = 'PDF';

    const info = document.createElement('div');
    info.className = 'recent-info';
    info.innerHTML = `
      <div class="recent-name" title="${escapeHtml(item.path)}">${escapeHtml(item.name)}</div>
      <div class="recent-meta">${escapeHtml(metaText)}</div>
    `;

    const actions = document.createElement('div');
    actions.className = 'recent-actions';

    const dualBtn = document.createElement('button');
    dualBtn.className = 'recent-dual-btn';
    dualBtn.textContent = '2 Windows';
    dualBtn.title = 'Open in two windows (e.g. questions + answers)';
    dualBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      postNative({ action: 'open_dual', path: item.path });
    });

    const delBtn = document.createElement('button');
    delBtn.className = 'recent-del-btn';
    delBtn.title = 'Remove from recent files';
    delBtn.innerHTML = '✕';
    delBtn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const res = await fetch('/api/recent/remove', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: item.path }),
      });
      const data = await res.json();
      renderRecents(data.recent);
    });

    actions.append(dualBtn, delBtn);
    li.append(ico, info, actions);
    li.addEventListener('click', () => openPdf(item.path, SLOT));
    elRecentList.appendChild(li);
  }
}

function escapeHtml(str) {
  return String(str).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

// ---------- State Persistence ----------
function getStatePayload() {
  if (!currentFile) return null;
  const wrapper = pageWrappers[currentPage - 1];
  let scrollRatio = 0;
  if (wrapper && wrapper.offsetHeight > 0) {
    const offset = elViewer.scrollTop - wrapper.offsetTop + 20;
    scrollRatio = Math.max(0, Math.min(1, offset / wrapper.offsetHeight));
  }
  return {
    path: currentFile.path,
    slot: SLOT,
    page: currentPage,
    zoom: zoomMode === 'fit-width' ? 'fit-width' : Number(currentScale.toFixed(3)),
    scrollRatio,
  };
}

function scheduleSaveState() {
  if (!currentFile || isRestoring) return;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    const payload = getStatePayload();
    if (!payload) return;
    fetch('/api/state', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }).catch(() => {});
  }, 400);
}

function flushSaveState() {
  const payload = getStatePayload();
  if (!payload) return;
  try {
    navigator.sendBeacon('/api/state', new Blob([JSON.stringify(payload)], { type: 'application/json' }));
  } catch (_) {}
}

window.addEventListener('pagehide', () => {
  flushSaveState();
  if (readingActive) {
    try { navigator.sendBeacon('/api/tts/stop', '{}'); } catch (_) {}
  }
});
window.addEventListener('beforeunload', flushSaveState);

// ---------- PDF Loading & Virtualized Rendering ----------
function computeFitWidthScale(pageWidth) {
  const avail = Math.max(320, elViewer.clientWidth - 56);
  return Math.max(0.4, Math.min(3.0, avail / pageWidth));
}

function updateZoomLabel() {
  elBtnZoomFit.textContent = zoomMode === 'fit-width'
    ? 'Fit'
    : `${Math.round(currentScale * 100)}%`;
}

async function openPdf(path, slot = SLOT) {
  stopReading(true);
  hidePopover();
  if (currentFile) flushSaveState();

  try {
    const res = await fetch(`/api/file-info?path=${encodeURIComponent(path)}&slot=${slot}`);
    if (!res.ok) {
      showToast('PDF file not found');
      return;
    }
    const info = await res.json();
    currentFile = info;

    // Reset temporary drawings & stacks
    strokesByPage.clear();
    undoStack = [];
    redoStack = [];
    updateUndoRedoButtons();
    comments = [];
    activeCommentId = null;
    loadComments(info.path);
    textNotes = [];
    loadTextNotes(info.path);

    // Update UI chrome
    elWelcome.classList.add('hidden');
    elToolbar.classList.remove('hidden');
    elViewer.classList.remove('hidden');
    elViewer.setAttribute('data-tool', activeTool);

    const subtitle = SLOT > 1 ? `Window ${SLOT} • Temp ink` : 'Temp ink';
    postNative({ action: 'set_title', title: info.name, subtitle, path: info.path });

    // Load PDF via PDF.js (range requests enabled by backend)
    if (pdfDoc) {
      try { await pdfDoc.destroy(); } catch (_) {}
      pdfDoc = null;
    }

    const loadingTask = pdfjsLib.getDocument({
      url: info.url,
      rangeChunkSize: 262144,
      disableAutoFetch: true,
      disableStream: true,
    });
    pdfDoc = await loadingTask.promise;
    numPages = pdfDoc.numPages;
    elPageCount.textContent = String(numPages);
    elPageInput.max = String(numPages);

    // Get first page dims as default placeholder ratio
    const firstPage = await pdfDoc.getPage(1);
    const vp1 = firstPage.getViewport({ scale: 1 });
    basePageDims = Array.from({ length: numPages }, () => ({ width: vp1.width, height: vp1.height }));

    // Determine initial zoom
    const saved = info.state || { page: 1, zoom: 'fit-width', scrollRatio: 0 };
    if (saved.zoom === 'fit-width' || typeof saved.zoom !== 'number') {
      zoomMode = 'fit-width';
      currentScale = computeFitWidthScale(vp1.width);
    } else {
      zoomMode = 'custom';
      currentScale = Math.max(0.4, Math.min(3.5, saved.zoom));
    }
    updateZoomLabel();

    buildPagePlaceholders();
    thumbsBuilt = false;
    elThumbList.innerHTML = '';
    if (!elSidebar.classList.contains('hidden')) {
      buildThumbnails();
    }

    // Restore page position
    isRestoring = true;
    const targetPage = Math.max(1, Math.min(numPages, saved.page || 1));
    scrollToPage(targetPage, saved.scrollRatio || 0, true);
    setTimeout(() => { isRestoring = false; }, 350);

    if (targetPage > 1) {
      showToast(`Resumed at page ${targetPage}`);
    }
  } catch (err) {
    console.error(err);
    showToast('Failed to open PDF file');
  }
}

window.__pdfReaderOpenFile = ({ path, slot }) => openPdf(path, slot || SLOT);

function buildPagePlaceholders() {
  if (pageObserver) pageObserver.disconnect();
  for (const [p, st] of pageStates.entries()) {
    releasePageState(p, st);
  }
  pageStates.clear();
  pageWrappers = [];
  elPages.innerHTML = '';

  const frag = document.createDocumentFragment();
  for (let i = 1; i <= numPages; i++) {
    const dim = basePageDims[i - 1];
    const w = Math.round(dim.width * currentScale);
    const h = Math.round(dim.height * currentScale);

    const wrapper = document.createElement('div');
    wrapper.className = 'page-wrapper';
    wrapper.dataset.page = String(i);
    wrapper.style.width = `${w}px`;
    wrapper.style.height = `${h}px`;
    wrapper.style.setProperty('--scale-factor', String(currentScale));

    const ph = document.createElement('div');
    ph.className = 'page-placeholder-num';
    ph.textContent = String(i);
    wrapper.appendChild(ph);

    pageWrappers.push(wrapper);
    frag.appendChild(wrapper);
  }
  elPages.appendChild(frag);

  pageObserver = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const p = parseInt(entry.target.dataset.page, 10);
        if (entry.isIntersecting) {
          renderPage(p);
        }
      }
      evictDistantPages();
    },
    { root: elViewer, rootMargin: '450px 0px' }
  );
  for (const w of pageWrappers) pageObserver.observe(w);
}

async function renderPage(pageNum) {
  if (!pdfDoc || pageNum < 1 || pageNum > numPages) return;
  const wrapper = pageWrappers[pageNum - 1];
  if (!wrapper) return;

  const scale = currentScale;
  const existing = pageStates.get(pageNum);
  if (existing && Math.abs(existing.renderedScale - scale) < 0.001) return;
  if (existing?.renderTask) {
    try { existing.renderTask.cancel(); } catch (_) {}
  }

  const stateObj = { renderedScale: -1, renderTask: null, pdfCanvas: null, textLayer: null, drawCanvas: null };
  pageStates.set(pageNum, stateObj);

  try {
    const page = await pdfDoc.getPage(pageNum);
    if (pageStates.get(pageNum) !== stateObj) return;

    const baseVp = page.getViewport({ scale: 1 });
    basePageDims[pageNum - 1] = { width: baseVp.width, height: baseVp.height };

    const viewport = page.getViewport({ scale });
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const cssW = Math.round(viewport.width);
    const cssH = Math.round(viewport.height);

    wrapper.style.width = `${cssW}px`;
    wrapper.style.height = `${cssH}px`;
    wrapper.style.setProperty('--scale-factor', String(scale));

    // Render onto a fresh offscreen canvas first to avoid white flicker on zoom/rerender
    const pdfCanvas = document.createElement('canvas');
    pdfCanvas.className = 'pdf-canvas';
    pdfCanvas.width = Math.round(cssW * dpr);
    pdfCanvas.height = Math.round(cssH * dpr);
    const ctx = pdfCanvas.getContext('2d', { alpha: false });
    ctx.scale(dpr, dpr);

    const renderTask = page.render({ canvasContext: ctx, viewport });
    stateObj.renderTask = renderTask;
    await renderTask.promise;
    if (pageStates.get(pageNum) !== stateObj) return;

    const ttsLayerDiv = document.createElement('div');
    ttsLayerDiv.className = 'tts-highlight-layer';

    const textLayerDiv = document.createElement('div');
    textLayerDiv.className = 'textLayer';
    textLayerDiv.style.setProperty('--scale-factor', String(scale));

    const drawCanvas = document.createElement('canvas');
    drawCanvas.className = 'draw-canvas';
    drawCanvas.width = Math.round(cssW * dpr);
    drawCanvas.height = Math.round(cssH * dpr);
    attachDrawListeners(drawCanvas, pageNum);

    const commentsLayer = document.createElement('div');
    commentsLayer.className = 'comments-layer';

    const textsLayer = document.createElement('div');
    textsLayer.className = 'texts-layer';

    // Free previous canvases explicitly so WebKit releases GPU/RAM backing stores immediately
    for (const oldCanvas of wrapper.querySelectorAll('canvas')) {
      oldCanvas.width = 0;
      oldCanvas.height = 0;
    }

    // Swap finished canvas into DOM atomically (zero flicker)
    wrapper.replaceChildren(pdfCanvas, ttsLayerDiv, textLayerDiv, drawCanvas, textsLayer, commentsLayer);
    stateObj.pdfCanvas = pdfCanvas;
    stateObj.ttsLayer = ttsLayerDiv;
    stateObj.textLayer = textLayerDiv;
    stateObj.drawCanvas = drawCanvas;
    stateObj.textsLayer = textsLayer;
    stateObj.commentsLayer = commentsLayer;
    stateObj.renderedScale = scale;
    stateObj.renderTask = null;

    // Draw existing in-memory strokes, persistent text notes, comment pins & live Read Aloud highlights
    redrawPageStrokes(pageNum);
    renderPageTexts(pageNum);
    renderPageComments(pageNum);
    renderPageReadHighlights(pageNum);

    // Build TextLayer slightly deferred so visible page paint isn't blocked
    const textContent = await page.getTextContent();
    if (pageStates.get(pageNum) !== stateObj) return;
    const textLayer = new pdfjsLib.TextLayer({
      textContentSource: textContent,
      container: textLayerDiv,
      viewport,
    });
    await textLayer.render();
  } catch (err) {
    if (err?.name !== 'RenderingCancelledException') {
      console.error(`renderPage(${pageNum})`, err);
    }
  }
}

function releasePageState(p, st) {
  if (st.renderTask) {
    try { st.renderTask.cancel(); } catch (_) {}
  }
  if (st.pdfCanvas) {
    st.pdfCanvas.width = 0;
    st.pdfCanvas.height = 0;
  }
  if (st.drawCanvas) {
    st.drawCanvas.width = 0;
    st.drawCanvas.height = 0;
  }
  const wrapper = pageWrappers[p - 1];
  if (wrapper) {
    wrapper.innerHTML = `<div class="page-placeholder-num">${p}</div>`;
  }
}

function evictDistantPages() {
  if (numPages <= 6) return;
  for (const [p, st] of pageStates.entries()) {
    if (Math.abs(p - currentPage) > 3) {
      releasePageState(p, st);
      pageStates.delete(p);
    }
  }
}

function updateCurrentPageFromScroll() {
  if (!numPages || !pageWrappers.length) return;
  const viewMid = elViewer.scrollTop + elViewer.clientHeight * 0.35;
  let best = currentPage;
  let bestDist = Infinity;

  // Binary search approximate start
  let lo = 0, hi = pageWrappers.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (pageWrappers[mid].offsetTop + pageWrappers[mid].offsetHeight < viewMid) {
      lo = mid + 1;
    } else {
      hi = mid;
    }
  }
  for (let i = Math.max(0, lo - 1); i <= Math.min(pageWrappers.length - 1, lo + 1); i++) {
    const w = pageWrappers[i];
    const center = w.offsetTop + w.offsetHeight / 2;
    const dist = Math.abs(center - viewMid);
    if (dist < bestDist) {
      bestDist = dist;
      best = i + 1;
    }
  }

  if (best !== currentPage) {
    currentPage = best;
    elPageInput.value = String(currentPage);
    highlightActiveThumb();
    evictDistantPages();
  }
  scheduleSaveState();
}

function scrollToPage(pageNum, ratio = 0, instant = false) {
  const p = Math.max(1, Math.min(numPages, pageNum));
  const wrapper = pageWrappers[p - 1];
  if (!wrapper) return;
  currentPage = p;
  elPageInput.value = String(p);
  const top = Math.max(0, wrapper.offsetTop - 16 + wrapper.offsetHeight * ratio);
  elViewer.scrollTo({ top, behavior: instant ? 'auto' : 'smooth' });
  highlightActiveThumb();
  scheduleSaveState();
}

function applyZoom(newScale, mode = 'custom') {
  if (!pdfDoc) return;
  const clamped = Math.max(0.4, Math.min(3.5, newScale));
  if (Math.abs(clamped - currentScale) < 0.005 && mode === zoomMode) return;

  // Preserve current page & relative offset
  const prevPage = currentPage;
  const prevWrap = pageWrappers[prevPage - 1];
  let ratio = 0;
  if (prevWrap && prevWrap.offsetHeight > 0) {
    ratio = Math.max(0, Math.min(1, (elViewer.scrollTop - prevWrap.offsetTop + 16) / prevWrap.offsetHeight));
  }

  zoomMode = mode;
  currentScale = clamped;
  updateZoomLabel();

  for (let i = 0; i < numPages; i++) {
    const dim = basePageDims[i];
    const w = pageWrappers[i];
    w.style.width = `${Math.round(dim.width * currentScale)}px`;
    w.style.height = `${Math.round(dim.height * currentScale)}px`;
    w.style.setProperty('--scale-factor', String(currentScale));
  }

  scrollToPage(prevPage, ratio, true);

  // Debounce crisp re-rendering so rapid Ctrl+Wheel zoom stays silky smooth (CSS scales instantly)
  clearTimeout(zoomRenderTimer);
  zoomRenderTimer = setTimeout(() => {
    for (let p = Math.max(1, currentPage - 2); p <= Math.min(numPages, currentPage + 2); p++) {
      renderPage(p);
    }
  }, 110);
  scheduleSaveState();
}

// ---------- Thumbnails ----------
function buildThumbnails() {
  if (thumbsBuilt || !pdfDoc) return;
  thumbsBuilt = true;
  if (thumbObserver) thumbObserver.disconnect();
  elThumbList.innerHTML = '';
  const frag = document.createDocumentFragment();
  for (let i = 1; i <= numPages; i++) {
    const item = document.createElement('div');
    item.className = 'thumb-item' + (i === currentPage ? ' active' : '');
    item.dataset.page = String(i);
    item.innerHTML = `<div class="thumb-box"></div><div class="thumb-label">${i}</div>`;
    item.addEventListener('click', () => scrollToPage(i, 0, true));
    frag.appendChild(item);
  }
  elThumbList.appendChild(frag);

  thumbObserver = new IntersectionObserver(
    async (entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        const item = entry.target;
        if (item.dataset.rendered === '1') continue;
        item.dataset.rendered = '1';
        const p = parseInt(item.dataset.page, 10);
        try {
          const page = await pdfDoc.getPage(p);
          const vp1 = page.getViewport({ scale: 1 });
          const scale = 132 / vp1.width;
          const vp = page.getViewport({ scale });
          const c = document.createElement('canvas');
          c.width = Math.round(vp.width);
          c.height = Math.round(vp.height);
          const ctx = c.getContext('2d', { alpha: false });
          await page.render({ canvasContext: ctx, viewport: vp }).promise;
          const box = item.querySelector('.thumb-box');
          box.innerHTML = '';
          box.appendChild(c);
        } catch (_) {}
      }
    },
    { root: elThumbList, rootMargin: '250px 0px' }
  );

  for (const child of elThumbList.children) thumbObserver.observe(child);
}

function highlightActiveThumb() {
  const prev = elThumbList.querySelector('.thumb-item.active');
  if (prev) prev.classList.remove('active');
  const next = elThumbList.children[currentPage - 1];
  if (next) {
    next.classList.add('active');
    if (!elSidebar.classList.contains('hidden')) {
      next.scrollIntoView({ block: 'nearest' });
    }
  }
}

// ---------- Temporary Drawing (Pen / Highlighter / Eraser) ----------
function setTool(tool) {
  activeTool = tool;
  elViewer.setAttribute('data-tool', tool);
  document.querySelectorAll('.seg-btn').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.tool === tool);
  });
  if (tool === 'pen' || tool === 'highlight' || tool === 'text') {
    elDrawOptions.classList.remove('hidden');
    const isPen = tool === 'pen';
    elBtnNeatPen.classList.toggle('hidden', !isPen);
    elBtnInkPen.classList.toggle('hidden', !isPen);
    renderSwatches();
    hidePopover();
  } else {
    elDrawOptions.classList.add('hidden');
  }
}

function renderSwatches() {
  const palette = activeTool === 'highlight' ? HIGHLIGHT_COLORS : PEN_COLORS;
  const current = activeTool === 'highlight' ? highlightColor : penColor;
  elSwatches.innerHTML = '';
  for (const color of palette) {
    const b = document.createElement('button');
    b.className = 'swatch' + (color === current ? ' active' : '');
    b.style.background = color;
    b.title = color;
    b.addEventListener('click', () => {
      if (activeTool === 'highlight') highlightColor = color;
      else penColor = color;
      renderSwatches();
    });
    elSwatches.appendChild(b);
  }
}

function updateUndoRedoButtons() {
  elBtnUndo.disabled = undoStack.length === 0;
  elBtnRedo.disabled = redoStack.length === 0;
}

function getNormPoint(canvas, e) {
  const rect = canvas.getBoundingClientRect();
  return {
    x: (e.clientX - rect.left) / rect.width,
    y: (e.clientY - rect.top) / rect.height,
    p: typeof e.pressure === 'number' && e.pressure > 0 ? e.pressure : 0.5,
  };
}

function attachDrawListeners(canvas, pageNum) {
  canvas.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    if (activeTool === 'select') return;
    e.preventDefault();
    const pt = getNormPoint(canvas, e);

    if (activeTool === 'comment') {
      createCommentAt(pageNum, pt.x, pt.y);
      return;
    }

    if (activeTool === 'text') {
      openInlineTextInput(pageNum, pt.x, pt.y);
      return;
    }

    canvas.setPointerCapture(e.pointerId);

    if (activeTool === 'eraser') {
      isDrawing = true;
      activeDrawPage = pageNum;
      eraseAt(pageNum, pt);
      return;
    }

    isDrawing = true;
    activeDrawPage = pageNum;
    activeStroke = {
      tool: activeTool,
      color: activeTool === 'highlight' ? highlightColor : penColor,
      width: strokeSize,
      ink: activeTool === 'pen' && inkPen,
      hasPressure: e.pointerType === 'pen',
      points: [pt],
      complete: false,
    };
    const arr = strokesByPage.get(pageNum) || [];
    arr.push(activeStroke);
    strokesByPage.set(pageNum, arr);
    redrawPageStrokes(pageNum);
  });

  canvas.addEventListener('pointermove', (e) => {
    if (!isDrawing || activeDrawPage !== pageNum) return;
    e.preventDefault();
    const pt = getNormPoint(canvas, e);

    if (activeTool === 'eraser') {
      eraseAt(pageNum, pt);
      return;
    }
    if (!activeStroke) return;
    const last = activeStroke.points[activeStroke.points.length - 1];
    const dx = pt.x - last.x;
    const dy = pt.y - last.y;
    if (dx * dx + dy * dy < 0.0000015) return; // skip tiny jitter
    activeStroke.points.push(pt);
    if (activeStroke.tool === 'pen' && !activeStroke.ink && activeStroke.points.length >= 2) {
      // Incremental segment draw for 120fps uniform pen latency
      drawPenSegment(canvas, activeStroke);
    } else {
      redrawPageStrokes(pageNum);
    }
  });

  const endDraw = (e) => {
    if (!isDrawing || activeDrawPage !== pageNum) return;
    isDrawing = false;
    try { canvas.releasePointerCapture(e.pointerId); } catch (_) {}
    if (activeStroke) {
      activeStroke.complete = true;
      if (activeStroke.points.length === 1) {
        // Make single click draw a visible dot
        const p0 = activeStroke.points[0];
        activeStroke.points.push({ x: p0.x + 0.0005, y: p0.y + 0.0005, p: p0.p ?? 0.5 });
      } else if (activeStroke.tool === 'pen' && neatPen) {
        activeStroke.points = neatenStrokePoints(activeStroke.points);
      }
      if (activeStroke.tool === 'pen' && (neatPen || activeStroke.ink || activeStroke.points.length <= 2)) {
        redrawPageStrokes(pageNum);
      }
      undoStack.push({ type: 'add', pageNum, stroke: activeStroke });
      redoStack = [];
      updateUndoRedoButtons();
      activeStroke = null;
    }
    activeDrawPage = null;
  };
  canvas.addEventListener('pointerup', endDraw);
  canvas.addEventListener('pointercancel', endDraw);
}

function rdpSimplify(pts, epsSq) {
  if (pts.length <= 2) return pts;
  const first = pts[0];
  const last = pts[pts.length - 1];
  let maxDistSq = -1;
  let index = 0;
  for (let i = 1; i < pts.length - 1; i++) {
    const d = distToSegmentSq(pts[i], first, last);
    if (d > maxDistSq) {
      maxDistSq = d;
      index = i;
    }
  }
  if (maxDistSq > epsSq) {
    const left = rdpSimplify(pts.slice(0, index + 1), epsSq);
    const right = rdpSimplify(pts.slice(index), epsSq);
    return left.slice(0, -1).concat(right);
  }
  return [first, last];
}

function neatenStrokePoints(rawPts) {
  if (!rawPts || rawPts.length <= 3) return rawPts;

  // Preserve tiny dots (e.g. 'i', 'j', periods)
  let arcLen = 0;
  for (let i = 1; i < rawPts.length; i++) {
    arcLen += Math.hypot(rawPts[i].x - rawPts[i - 1].x, rawPts[i].y - rawPts[i - 1].y);
  }
  if (arcLen < 0.004) return rawPts;

  // 1. Strip micro-jitter (stair-stepping from mouse/trackpad)
  const eps = 0.0011;
  let pts = rdpSimplify(rawPts, eps * eps);
  if (pts.length <= 2) return pts;

  // 2. Gently straighten nearly-straight strokes (underlines, 't' bars, 'l', 'I')
  const first = pts[0];
  const last = pts[pts.length - 1];
  const chord = Math.hypot(last.x - first.x, last.y - first.y);
  if (chord > 0.012) {
    let maxD = 0;
    for (let i = 1; i < pts.length - 1; i++) {
      const d = Math.sqrt(distToSegmentSq(pts[i], first, last));
      if (d > maxD) maxD = d;
    }
    if (maxD / chord < 0.045) {
      // Blend slightly toward exact straight line so it stays crisp yet natural
      return [
        first,
        {
          x: (first.x + last.x) / 2,
          y: (first.y + last.y) / 2,
        },
        last,
      ];
    }
  }

  // 3. Detect intentional sharp corners (e.g. M, W, V, A, E, L, Z, 7) to keep letters crisp
  const isCorner = (arr, i) => {
    const a = arr[i - 1], b = arr[i], c = arr[i + 1];
    const v1x = b.x - a.x, v1y = b.y - a.y;
    const v2x = c.x - b.x, v2y = c.y - b.y;
    const m1 = Math.hypot(v1x, v1y);
    const m2 = Math.hypot(v2x, v2y);
    if (m1 < 1e-6 || m2 < 1e-6) return false;
    const cos = (v1x * v2x + v1y * v2y) / (m1 * m2);
    return cos < 0.3; // turn sharper than ~72 deg
  };

  const lerpPt = (a, b, t) => ({
    x: a.x * (1 - t) + b.x * t,
    y: a.y * (1 - t) + b.y * t,
    p: (a.p ?? 0.5) * (1 - t) + (b.p ?? 0.5) * t,
  });

  // 4. Two passes of corner-preserving Chaikin curve smoothing
  for (let pass = 0; pass < 2; pass++) {
    const next = [pts[0]];
    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[i];
      const p1 = pts[i + 1];
      const c0 = i > 0 && isCorner(pts, i);
      const c1 = i + 1 < pts.length - 1 && isCorner(pts, i + 1);
      if (c0 && c1) {
        next.push(p1);
      } else if (c0) {
        next.push(lerpPt(p0, p1, 0.8));
      } else if (c1) {
        next.push(lerpPt(p0, p1, 0.2));
        next.push(p1);
      } else {
        next.push(lerpPt(p0, p1, 0.25));
        next.push(lerpPt(p0, p1, 0.75));
      }
    }
    next.push(pts[pts.length - 1]);
    pts = next;
  }

  return pts;
}

function distToSegmentSq(p, v, w) {
  const l2 = (w.x - v.x) ** 2 + (w.y - v.y) ** 2;
  if (l2 === 0) return (p.x - v.x) ** 2 + (p.y - v.y) ** 2;
  let t = ((p.x - v.x) * (w.x - v.x) + (p.y - v.y) * (w.y - v.y)) / l2;
  t = Math.max(0, Math.min(1, t));
  return (p.x - (v.x + t * (w.x - v.x))) ** 2 + (p.y - (v.y + t * (w.y - v.y))) ** 2;
}

function openInlineTextInput(pageNum, nx, ny) {
  openTextNoteEditor({
    id: null,
    page: pageNum,
    x: Math.min(0.9, Math.max(0.02, nx)),
    y: Math.min(0.92, Math.max(0.02, ny)),
    text: '',
    color: prefs.textColor || penColor || '#ef4444',
    size: Number(prefs.textSize || 16),
  });
}

function saveTextDefaults(color, size) {
  const cleanSize = Math.max(10, Math.min(40, Math.round(Number(size) || 16)));
  prefs.textColor = color;
  prefs.textSize = cleanSize;
  fetch('/api/prefs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ textColor: color, textSize: cleanSize }),
  }).catch(() => {});
}

async function loadTextNotes(path) {
  try {
    const res = await fetch(`/api/texts?path=${encodeURIComponent(path)}`);
    const data = await res.json();
    if (currentFile && currentFile.path === path && data.ok && Array.isArray(data.texts)) {
      textNotes = data.texts;
      for (const p of pageStates.keys()) renderPageTexts(p);
    }
  } catch (_) {}
}

function flushSaveTexts() {
  if (!currentFile) return;
  clearTimeout(textSaveTimer);
  fetch('/api/texts', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path: currentFile.path, texts: textNotes }),
  }).catch(() => {});
}

function scheduleSaveTexts() {
  clearTimeout(textSaveTimer);
  textSaveTimer = setTimeout(flushSaveTexts, 300);
}

function renderPageTexts(pageNum) {
  const st = pageStates.get(pageNum);
  if (!st || !st.textsLayer) return;
  st.textsLayer.replaceChildren();
  for (const note of textNotes.filter((n) => n.page === pageNum)) {
    const el = document.createElement('div');
    el.className = 'text-note-box';
    el.dir = 'auto';
    el.textContent = note.text;
    el.style.left = `${(note.x * 100).toFixed(2)}%`;
    el.style.top = `${(note.y * 100).toFixed(2)}%`;
    el.style.color = note.color || '#ef4444';
    el.style.fontSize = `${Math.max(9, Math.round((Number(note.size) || 16) * currentScale))}px`;
    el.title = 'Click to edit · Drag to move';

    let startX = 0, startY = 0, moved = false, origX = note.x, origY = note.y;
    el.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      e.stopPropagation();
      startX = e.clientX;
      startY = e.clientY;
      origX = note.x;
      origY = note.y;
      moved = false;
      const wrapper = pageWrappers[pageNum - 1];
      const wr = wrapper.getBoundingClientRect();
      el.setPointerCapture(e.pointerId);
      const onMove = (me) => {
        const dx = me.clientX - startX;
        const dy = me.clientY - startY;
        if (Math.hypot(dx, dy) > 4) moved = true;
        if (moved) {
          note.x = Math.min(0.95, Math.max(0.01, origX + dx / wr.width));
          note.y = Math.min(0.96, Math.max(0.01, origY + dy / wr.height));
          el.style.left = `${(note.x * 100).toFixed(2)}%`;
          el.style.top = `${(note.y * 100).toFixed(2)}%`;
        }
      };
      const onUp = () => {
        el.removeEventListener('pointermove', onMove);
        el.removeEventListener('pointerup', onUp);
        if (moved) {
          scheduleSaveTexts();
        } else if (activeTool === 'eraser') {
          textNotes = textNotes.filter((t) => t.id !== note.id);
          renderPageTexts(pageNum);
          flushSaveTexts();
        } else {
          openTextNoteEditor(note);
        }
      };
      el.addEventListener('pointermove', onMove);
      el.addEventListener('pointerup', onUp);
    });
    st.textsLayer.appendChild(el);
  }
}

function openTextNoteEditor(note) {
  document.querySelectorAll('.text-editor-pop').forEach((el) => el.remove());
  document.querySelectorAll('.text-note-box.previewing').forEach((el) => el.remove());
  const wrapper = pageWrappers[note.page - 1];
  const st = pageStates.get(note.page);
  if (!wrapper) return;

  let curColor = note.color || prefs.textColor || '#ef4444';
  let curSize = Math.max(10, Math.min(40, Math.round(Number(note.size || prefs.textSize || 16))));

  // Live on-page preview box matching the final rendered appearance
  let previewEl = null;
  const origNoteBox = note.id && st?.textsLayer
    ? Array.from(st.textsLayer.querySelectorAll('.text-note-box')).find((b) => b.textContent === note.text)
    : null;
  if (origNoteBox) origNoteBox.style.visibility = 'hidden';

  const updatePreview = (val) => {
    if (!st?.textsLayer) return;
    if (!val.trim()) {
      if (previewEl) { previewEl.remove(); previewEl = null; }
      return;
    }
    if (!previewEl) {
      previewEl = document.createElement('div');
      previewEl.className = 'text-note-box previewing';
      previewEl.dir = 'auto';
      previewEl.style.left = `${(note.x * 100).toFixed(2)}%`;
      previewEl.style.top = `${(note.y * 100).toFixed(2)}%`;
      previewEl.style.pointerEvents = 'none';
      st.textsLayer.appendChild(previewEl);
    }
    previewEl.textContent = val.trim();
    previewEl.style.color = curColor;
    previewEl.style.fontSize = `${Math.max(9, Math.round(curSize * currentScale))}px`;
  };

  const cleanup = () => {
    if (previewEl) { previewEl.remove(); previewEl = null; }
    if (origNoteBox) origNoteBox.style.visibility = '';
    pop.remove();
  };

  const pop = document.createElement('div');
  pop.className = 'text-editor-pop';
  pop.style.left = `${(Math.min(0.65, Math.max(0.02, note.x)) * 100).toFixed(2)}%`;
  pop.style.top = `${(Math.min(0.82, Math.max(0.02, note.y + 0.05)) * 100).toFixed(2)}%`;

  // Draggable header handle
  const handle = document.createElement('div');
  handle.className = 'text-editor-handle';
  handle.innerHTML = '<span>⠿ Move · Live Preview</span>';
  handle.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const wr = wrapper.getBoundingClientRect();
    const pr = pop.getBoundingClientRect();
    const offX = e.clientX - pr.left;
    const offY = e.clientY - pr.top;
    handle.setPointerCapture(e.pointerId);
    const onMove = (me) => {
      const lx = Math.max(4, Math.min(wr.width - pr.width - 4, me.clientX - wr.left - offX));
      const ly = Math.max(4, Math.min(wr.height - pr.height - 4, me.clientY - wr.top - offY));
      pop.style.left = `${lx}px`;
      pop.style.top = `${ly}px`;
    };
    const onUp = () => {
      handle.removeEventListener('pointermove', onMove);
      handle.removeEventListener('pointerup', onUp);
    };
    handle.addEventListener('pointermove', onMove);
    handle.addEventListener('pointerup', onUp);
  });
  pop.appendChild(handle);

  const ta = document.createElement('textarea');
  ta.dir = 'auto';
  ta.value = note.text || '';
  ta.placeholder = 'Type text… (Enter or Save)';
  ta.style.color = curColor;
  ta.style.fontSize = `${curSize}px`;
  ta.addEventListener('input', () => updatePreview(ta.value));
  pop.appendChild(ta);

  const row1 = document.createElement('div');
  row1.className = 'text-editor-row';
  const swatchWrap = document.createElement('div');
  swatchWrap.className = 'swatches';
  for (const col of PEN_COLORS) {
    const sw = document.createElement('button');
    sw.type = 'button';
    sw.className = 'swatch' + (col.toLowerCase() === curColor.toLowerCase() ? ' active' : '');
    sw.style.background = col;
    sw.addEventListener('click', () => {
      curColor = col;
      ta.style.color = col;
      swatchWrap.querySelectorAll('.swatch').forEach((b) => b.classList.remove('active'));
      sw.classList.add('active');
      saveTextDefaults(curColor, curSize);
      updatePreview(ta.value);
    });
    swatchWrap.appendChild(sw);
  }
  const sizeInput = document.createElement('input');
  sizeInput.type = 'number';
  sizeInput.min = '10';
  sizeInput.max = '40';
  sizeInput.value = String(curSize);
  sizeInput.className = 'text-editor-size';
  sizeInput.title = 'Text size (px)';
  sizeInput.addEventListener('input', () => {
    curSize = Math.max(10, Math.min(40, Math.round(Number(sizeInput.value) || 16)));
    ta.style.fontSize = `${curSize}px`;
    saveTextDefaults(curColor, curSize);
    updatePreview(ta.value);
  });
  sizeInput.addEventListener('change', () => {
    sizeInput.value = String(curSize);
  });
  row1.appendChild(swatchWrap);
  row1.appendChild(sizeInput);
  pop.appendChild(row1);

  const row2 = document.createElement('div');
  row2.className = 'text-editor-row';
  const bDel = document.createElement('button');
  bDel.type = 'button';
  bDel.className = 'ghost-btn small-btn';
  bDel.textContent = note.id ? 'Delete' : 'Cancel';
  const bSave = document.createElement('button');
  bSave.type = 'button';
  bSave.className = 'primary-btn small-btn';
  bSave.textContent = 'Save';
  row2.appendChild(bDel);
  row2.appendChild(bSave);
  pop.appendChild(row2);

  const save = () => {
    const val = ta.value.trim();
    saveTextDefaults(curColor, curSize);
    if (!val) {
      if (note.id) textNotes = textNotes.filter((t) => t.id !== note.id);
    } else if (note.id) {
      note.text = val;
      note.color = curColor;
      note.size = curSize;
    } else {
      textNotes.push({
        id: 't-' + Date.now() + '-' + Math.random().toString(36).slice(2, 6),
        page: note.page,
        x: note.x,
        y: note.y,
        text: val,
        color: curColor,
        size: curSize,
      });
    }
    cleanup();
    renderPageTexts(note.page);
    flushSaveTexts();
  };

  bSave.addEventListener('click', save);
  bDel.addEventListener('click', () => {
    cleanup();
    if (note.id) {
      textNotes = textNotes.filter((t) => t.id !== note.id);
      renderPageTexts(note.page);
      flushSaveTexts();
    }
  });
  pop.addEventListener('pointerdown', (e) => e.stopPropagation());
  ta.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.key === 'Escape') cleanup();
    else if (e.key === 'Enter' && (e.ctrlKey || !e.shiftKey)) {
      e.preventDefault();
      save();
    }
  });

  updatePreview(ta.value);
  wrapper.appendChild(pop);
  setTimeout(() => ta.focus(), 0);
}

function eraseAt(pageNum, pt) {
  const arr = strokesByPage.get(pageNum);
  if (!arr || !arr.length) return;
  const threshSq = 0.014 * 0.014;
  for (let i = arr.length - 1; i >= 0; i--) {
    const s = arr[i];
    if (s.tool === 'text') {
      const dx = pt.x - s.x;
      const dy = pt.y - s.y;
      const hit = (dx >= -0.02 && dx <= Math.max(0.14, (s.text || '').length * 0.011) && dy >= -0.03 && dy <= 0.04);
      if (hit) {
        const [removed] = arr.splice(i, 1);
        undoStack.push({ type: 'remove', pageNum, stroke: removed, index: i });
        redoStack = [];
        updateUndoRedoButtons();
        redrawPageStrokes(pageNum);
        break;
      }
      continue;
    }
    const pts = s.points;
    let hit = false;
    for (let j = 0; j < pts.length - 1; j++) {
      if (distToSegmentSq(pt, pts[j], pts[j + 1]) <= threshSq) {
        hit = true;
        break;
      }
    }
    if (hit) {
      const [removed] = arr.splice(i, 1);
      undoStack.push({ type: 'remove', pageNum, stroke: removed, index: i });
      redoStack = [];
      updateUndoRedoButtons();
      redrawPageStrokes(pageNum);
      break;
    }
  }
}

function drawPenSegment(canvas, stroke) {
  const pts = stroke.points;
  const n = pts.length;
  if (n < 2) return;
  const ctx = canvas.getContext('2d');
  const w = canvas.width;
  const h = canvas.height;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  ctx.save();
  ctx.strokeStyle = stroke.color;
  ctx.globalAlpha = 0.96;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.lineWidth = stroke.width * 0.85 * currentScale * dpr;
  ctx.beginPath();
  if (n === 2) {
    ctx.moveTo(pts[0].x * w, pts[0].y * h);
    ctx.lineTo(pts[1].x * w, pts[1].y * h);
  } else {
    const p0 = pts[n - 3];
    const p1 = pts[n - 2];
    const p2 = pts[n - 1];
    ctx.moveTo(((p0.x + p1.x) / 2) * w, ((p0.y + p1.y) / 2) * h);
    ctx.quadraticCurveTo(p1.x * w, p1.y * h, ((p1.x + p2.x) / 2) * w, ((p1.y + p2.y) / 2) * h);
  }
  ctx.stroke();
  ctx.restore();
}

function drawInkStroke(ctx, stroke, w, h, scaleFactor) {
  const input = stroke.points.map((pt) => [pt.x * w, pt.y * h, pt.p ?? 0.5]);
  const outline = getStroke(input, {
    size: stroke.width * 1.45 * scaleFactor,
    thinning: 0.45,
    smoothing: 0.55,
    streamline: 0.48,
    easing: (t) => t,
    start: { taper: 0, cap: true },
    end: { taper: 0, cap: true },
    simulatePressure: !stroke.hasPressure,
    last: stroke.complete !== false,
  });
  if (!outline.length) return;
  ctx.save();
  ctx.fillStyle = stroke.color;
  ctx.globalAlpha = 0.96;
  ctx.beginPath();
  const n = outline.length;
  const first = outline[0];
  const last = outline[n - 1];
  ctx.moveTo((last[0] + first[0]) / 2, (last[1] + first[1]) / 2);
  for (let i = 0; i < n; i++) {
    const curr = outline[i];
    const next = outline[(i + 1) % n];
    ctx.quadraticCurveTo(curr[0], curr[1], (curr[0] + next[0]) / 2, (curr[1] + next[1]) / 2);
  }
  ctx.closePath();
  ctx.fill();
  ctx.restore();
}

function redrawPageStrokes(pageNum) {
  const st = pageStates.get(pageNum);
  if (!st || !st.drawCanvas) return;
  const canvas = st.drawCanvas;
  const ctx = canvas.getContext('2d');
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  const arr = strokesByPage.get(pageNum);
  if (!arr || !arr.length) return;

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const scaleFactor = currentScale * dpr;

  for (const s of arr) {
    if (s.tool === 'text' && s.text) {
      const basePx = s.width === 2 ? 12 : s.width === 7 ? 20 : 15;
      const px = Math.round(basePx * scaleFactor);
      ctx.save();
      ctx.font = `600 ${px}px "Inter", "Vazirmatn", system-ui, sans-serif`;
      ctx.fillStyle = s.color;
      ctx.textBaseline = 'top';
      ctx.globalAlpha = 0.96;
      const metrics = ctx.measureText(s.text);
      ctx.fillStyle = 'rgba(255,255,255,0.68)';
      ctx.fillRect(s.x * w - 3 * dpr, s.y * h - 2 * dpr, metrics.width + 6 * dpr, px * 1.25 + 4 * dpr);
      ctx.fillStyle = s.color;
      ctx.fillText(s.text, s.x * w, s.y * h);
      ctx.restore();
      continue;
    }
    if (!s.points.length) continue;
    if (s.tool === 'pen' && s.ink) {
      drawInkStroke(ctx, s, w, h, scaleFactor);
      continue;
    }
    ctx.save();
    ctx.beginPath();
    ctx.strokeStyle = s.color;
    ctx.lineJoin = 'round';
    if (s.tool === 'highlight') {
      ctx.globalAlpha = 0.34;
      ctx.lineCap = 'butt';
      ctx.lineWidth = s.width * 4.2 * scaleFactor;
    } else {
      ctx.globalAlpha = 0.96;
      ctx.lineCap = 'round';
      ctx.lineWidth = s.width * 0.85 * scaleFactor;
    }

    const pts = s.points;
    ctx.moveTo(pts[0].x * w, pts[0].y * h);
    if (pts.length === 2) {
      ctx.lineTo(pts[1].x * w, pts[1].y * h);
    } else {
      for (let i = 1; i < pts.length - 1; i++) {
        const mx = ((pts[i].x + pts[i + 1].x) / 2) * w;
        const my = ((pts[i].y + pts[i + 1].y) / 2) * h;
        ctx.quadraticCurveTo(pts[i].x * w, pts[i].y * h, mx, my);
      }
      const last = pts[pts.length - 1];
      ctx.lineTo(last.x * w, last.y * h);
    }
    ctx.stroke();
    ctx.restore();
  }
}

function undo() {
  const act = undoStack.pop();
  if (!act) return;
  const arr = strokesByPage.get(act.pageNum) || [];
  if (act.type === 'add') {
    const idx = arr.indexOf(act.stroke);
    if (idx !== -1) arr.splice(idx, 1);
  } else if (act.type === 'remove') {
    arr.splice(act.index, 0, act.stroke);
  } else if (act.type === 'clear') {
    strokesByPage.set(act.pageNum, act.prevStrokes.slice());
  }
  if (act.type !== 'clear') strokesByPage.set(act.pageNum, arr);
  redoStack.push(act);
  redrawPageStrokes(act.pageNum);
  updateUndoRedoButtons();
}

function redo() {
  const act = redoStack.pop();
  if (!act) return;
  const arr = strokesByPage.get(act.pageNum) || [];
  if (act.type === 'add') {
    arr.push(act.stroke);
  } else if (act.type === 'remove') {
    arr.splice(act.index, 1);
  } else if (act.type === 'clear') {
    strokesByPage.set(act.pageNum, []);
  }
  if (act.type !== 'clear') strokesByPage.set(act.pageNum, arr);
  undoStack.push(act);
  redrawPageStrokes(act.pageNum);
  updateUndoRedoButtons();
}

function clearCurrentPage() {
  const arr = strokesByPage.get(currentPage);
  if (!arr || !arr.length) {
    showToast('No annotations on this page');
    return;
  }
  undoStack.push({ type: 'clear', pageNum: currentPage, prevStrokes: arr.slice() });
  redoStack = [];
  strokesByPage.set(currentPage, []);
  redrawPageStrokes(currentPage);
  updateUndoRedoButtons();
  showToast(`Cleared page ${currentPage}`);
}

// ---------- Comments / English Essay Notes ----------
async function loadComments(path) {
  try {
    const res = await fetch(`/api/comments?path=${encodeURIComponent(path)}`);
    const data = await res.json();
    if (currentFile && currentFile.path === path && data.ok && Array.isArray(data.comments)) {
      comments = data.comments;
      for (const p of pageStates.keys()) renderPageComments(p);
    }
  } catch (_) {}
}

function scheduleSaveComments() {
  if (!currentFile) return;
  elCommentSaveHint.textContent = 'Saving…';
  clearTimeout(commentSaveTimer);
  commentSaveTimer = setTimeout(flushSaveComments, 350);
}

function flushSaveComments() {
  if (!currentFile) return;
  clearTimeout(commentSaveTimer);
  const payload = { path: currentFile.path, comments };
  fetch('/api/comments', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }).then(() => {
    elCommentSaveHint.textContent = 'Saved';
  }).catch(() => {});
}

function renderPageComments(pageNum) {
  const st = pageStates.get(pageNum);
  if (!st || !st.commentsLayer) return;
  st.commentsLayer.innerHTML = '';
  const pageComments = comments.filter((c) => c.page === pageNum);
  for (const c of pageComments) {
    const btn = document.createElement('button');
    btn.className = 'comment-pin' + (c.review ? ' has-review' : '');
    btn.style.left = `${(c.x * 100).toFixed(2)}%`;
    btn.style.top = `${(c.y * 100).toFixed(2)}%`;
    const preview = (c.text || 'Empty note').trim().slice(0, 80);
    btn.title = c.review?.estimatedBand
      ? `[Band ${c.review.estimatedBand}] ${preview}`
      : preview;
    btn.innerHTML = '<svg viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>';
    btn.addEventListener('pointerdown', (e) => e.stopPropagation());
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      openCommentModal(c.id);
    });
    st.commentsLayer.appendChild(btn);
  }
}

function countWords(str) {
  const trimmed = (str || '').trim();
  if (!trimmed) return 0;
  return trimmed.split(/\s+/).length;
}

function updateCommentWordCount() {
  const n = countWords(elCommentText.value);
  elCommentWC.textContent = `${n} word${n === 1 ? '' : 's'}`;
  elCommentWC.classList.toggle('good', n >= 150);
}

function createCommentAt(pageNum, x, y) {
  const id = `c-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  const item = {
    id,
    page: pageNum,
    x: Math.max(0.03, Math.min(0.97, x)),
    y: Math.max(0.05, Math.min(0.97, y)),
    task: '',
    text: '',
    targetBand: '6.5',
    review: null,
    updatedAt: Date.now(),
  };
  comments.push(item);
  renderPageComments(pageNum);
  openCommentModal(id);
}

function renderEssayReview(rev) {
  if (!rev || !rev.ok) {
    elCommentReview.classList.add('hidden');
    return;
  }
  const est = rev.estimatedBand ? `Estimated: ${rev.estimatedBand} → ` : '';
  elRevBandBadge.textContent = `${est}Target: Band ${rev.targetBand || '6.5'}`;
  elRevModelBadge.textContent = rev.model ? `AI · ${rev.model}` : 'AI';
  elRevSummaryEn.textContent = rev.summaryEn || '';
  if (rev.summaryFa) {
    elRevSummaryFa.textContent = rev.summaryFa;
    elRevSummaryFa.classList.remove('hidden');
  } else {
    elRevSummaryFa.classList.add('hidden');
  }

  if (Array.isArray(rev.grammar) && rev.grammar.length) {
    elRevGrammarList.innerHTML = '';
    for (const g of rev.grammar) {
      const li = document.createElement('li');
      li.innerHTML =
        (g.wrong ? `<span class="rev-wrong">${escapeHtml(g.wrong)}</span>` : '') +
        (g.fixed ? `<span class="rev-fixed">${escapeHtml(g.fixed)}</span>` : '') +
        (g.why ? `<span class="rev-why">— ${escapeHtml(g.why)}</span>` : '');
      elRevGrammarList.appendChild(li);
    }
    elRevGrammarSec.classList.remove('hidden');
  } else {
    elRevGrammarSec.classList.add('hidden');
  }

  const hasTips = (rev.improvements && rev.improvements.length) || (rev.improvementsFa && rev.improvementsFa.length);
  if (hasTips) {
    elRevTipsTitle.textContent = `How to reach Band ${rev.targetBand || '6.5'}`;
    elRevTipsList.innerHTML = (rev.improvements || []).map((t) => `<li>${escapeHtml(t)}</li>`).join('');
    if (rev.improvementsFa && rev.improvementsFa.length) {
      elRevTipsFaList.innerHTML = rev.improvementsFa.map((t) => `<li>${escapeHtml(t)}</li>`).join('');
      elRevTipsFaList.classList.remove('hidden');
    } else {
      elRevTipsFaList.classList.add('hidden');
    }
    elRevTipsSec.classList.remove('hidden');
  } else {
    elRevTipsSec.classList.add('hidden');
  }

  if (rev.upgraded) {
    elRevUpgradedTitle.textContent = `Upgraded Version (Band ${rev.targetBand || '6.5'})`;
    elRevUpgradedText.textContent = rev.upgraded;
    elRevUpgradedSec.classList.remove('hidden');
  } else {
    elRevUpgradedSec.classList.add('hidden');
  }

  elCommentReview.classList.remove('hidden');
}

function openCommentModal(id) {
  const c = comments.find((x) => x.id === id);
  if (!c) return;
  if (activeCommentId && activeCommentId !== id) {
    flushSaveComments();
  }
  activeCommentId = id;
  hidePopover();
  elCommentTitle.textContent = `Note / Essay · Page ${c.page}`;
  elCommentTask.value = c.task || '';
  elCommentText.value = c.text || '';
  elCommentBand.value = c.targetBand || '6.5';
  elCommentReviewError.textContent = '';
  elCommentReviewError.classList.add('hidden');
  elBtnCommentReview.disabled = false;
  elBtnCommentReviewLabel.textContent = 'Check & Improve (AI)';
  elCommentSaveHint.textContent = 'Saved';
  updateCommentWordCount();
  renderEssayReview(c.review);
  elCommentModal.classList.remove('hidden');
  // Clamp inside viewport if user resized window
  const r = elCommentModal.getBoundingClientRect();
  if (elCommentModal.style.left) {
    const left = Math.max(8, Math.min(window.innerWidth - r.width - 8, r.left));
    const top = Math.max(54, Math.min(window.innerHeight - r.height - 8, r.top));
    elCommentModal.style.left = `${Math.round(left)}px`;
    elCommentModal.style.top = `${Math.round(top)}px`;
  }
  setTimeout(() => elCommentText.focus(), 20);
}

function closeCommentModal() {
  if (elCommentModal.classList.contains('hidden')) return;
  const c = comments.find((x) => x.id === activeCommentId);
  if (c && !c.text.trim() && !c.task.trim() && !c.review) {
    // Discard completely empty brand-new pin
    comments = comments.filter((x) => x.id !== c.id);
    renderPageComments(c.page);
  }
  flushSaveComments();
  activeCommentId = null;
  elCommentModal.classList.add('hidden');
}

function onCommentFieldEdit() {
  const c = comments.find((x) => x.id === activeCommentId);
  if (!c) return;
  c.task = elCommentTask.value;
  c.text = elCommentText.value;
  c.targetBand = elCommentBand.value;
  c.updatedAt = Date.now();
  updateCommentWordCount();
  renderPageComments(c.page);
  scheduleSaveComments();
}

elCommentTask.addEventListener('input', onCommentFieldEdit);
elCommentText.addEventListener('input', onCommentFieldEdit);
elCommentBand.addEventListener('change', onCommentFieldEdit);
$('btn-close-comment').addEventListener('click', closeCommentModal);
$('btn-done-comment').addEventListener('click', closeCommentModal);

// Make floating comment window draggable by its header
(() => {
  const handle = $('comment-drag-handle');
  let dragging = false, startX = 0, startY = 0, origLeft = 0, origTop = 0;
  handle.addEventListener('pointerdown', (e) => {
    if (e.target.closest('button')) return;
    dragging = true;
    handle.setPointerCapture(e.pointerId);
    const r = elCommentModal.getBoundingClientRect();
    origLeft = r.left;
    origTop = r.top;
    startX = e.clientX;
    startY = e.clientY;
    elCommentModal.style.right = 'auto';
    elCommentModal.style.left = `${Math.round(origLeft)}px`;
    elCommentModal.style.top = `${Math.round(origTop)}px`;
  });
  handle.addEventListener('pointermove', (e) => {
    if (!dragging) return;
    const r = elCommentModal.getBoundingClientRect();
    const nx = Math.max(8, Math.min(window.innerWidth - r.width - 8, origLeft + (e.clientX - startX)));
    const ny = Math.max(54, Math.min(window.innerHeight - 60, origTop + (e.clientY - startY)));
    elCommentModal.style.left = `${Math.round(nx)}px`;
    elCommentModal.style.top = `${Math.round(ny)}px`;
  });
  const stop = (e) => {
    if (!dragging) return;
    dragging = false;
    try { handle.releasePointerCapture(e.pointerId); } catch (_) {}
  };
  handle.addEventListener('pointerup', stop);
  handle.addEventListener('pointercancel', stop);
})();
$('btn-delete-comment').addEventListener('click', () => {
  const c = comments.find((x) => x.id === activeCommentId);
  if (!c) return;
  const page = c.page;
  comments = comments.filter((x) => x.id !== c.id);
  activeCommentId = null;
  elCommentModal.classList.add('hidden');
  renderPageComments(page);
  flushSaveComments();
  showToast('Note deleted', 1100);
});

elBtnCommentReview.addEventListener('click', async () => {
  const c = comments.find((x) => x.id === activeCommentId);
  if (!c) return;
  const text = elCommentText.value.trim();
  if (!text) {
    showToast('Write your text first');
    elCommentText.focus();
    return;
  }
  if (!aiConfig.hasApiKey || !aiConfig.baseUrl || !aiConfig.model) {
    openSettingsModal();
    showToast('Please configure your AI provider in Settings first', 2400);
    return;
  }
  const targetId = c.id;
  elBtnCommentReview.disabled = true;
  elBtnCommentReviewLabel.textContent = 'Reviewing…';
  elCommentReviewError.classList.add('hidden');
  try {
    const res = await fetch('/api/ai-review-essay', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text,
        task: elCommentTask.value.trim(),
        targetBand: elCommentBand.value,
      }),
    });
    const data = await res.json();
    if (!data.ok) {
      if (data.error === 'no-key') {
        aiConfig.hasApiKey = false;
        openSettingsModal();
      } else {
        elCommentReviewError.textContent = data.error || 'Review failed';
        elCommentReviewError.classList.remove('hidden');
      }
      return;
    }
    const target = comments.find((x) => x.id === targetId);
    if (target) {
      target.review = data;
      renderPageComments(target.page);
      flushSaveComments();
    }
    if (activeCommentId === targetId) {
      renderEssayReview(data);
      elCommentReview.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  } catch (_) {
    elCommentReviewError.textContent = 'Network error';
    elCommentReviewError.classList.remove('hidden');
  } finally {
    elBtnCommentReview.disabled = false;
    elBtnCommentReviewLabel.textContent = 'Check & Improve (AI)';
  }
});

elBtnRevSpeak.addEventListener('click', () => {
  const txt = elRevUpgradedText.textContent.trim();
  if (txt) speakText(txt, prefs.accent, false, elBtnRevSpeak, 'page');
});
$('btn-rev-copy').addEventListener('click', async () => {
  const txt = elRevUpgradedText.textContent.trim();
  if (!txt) return;
  try {
    await navigator.clipboard.writeText(txt);
    showToast('Upgraded version copied', 1100);
  } catch (_) {}
});

// ---------- Pronunciation & Read Aloud ----------
const ENGINE_NAMES = { edge: 'Edge TTS', piper: 'Piper', google: 'Google TTS', espeak: 'espeak-ng' };

async function speakText(text, accent = prefs.accent, slow = false, triggerBtn = null, mode = 'word') {
  const clean = (text || '').replace(/\s+/g, ' ').trim();
  if (!clean) return;
  if (readingActive) stopReading(true);
  document.querySelectorAll('.pop-btn.speaking, .ai-mini-btn.speaking').forEach((b) => b.classList.remove('speaking'));
  if (triggerBtn) triggerBtn.classList.add('speaking');
  try {
    const res = await fetch('/api/tts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: clean, accent, slow, mode }),
    });
    const data = await res.json();
    if (!data.ok) {
      showToast('Pronunciation failed');
    } else if (data.fallback) {
      showToast(`Fallback to ${ENGINE_NAMES[data.engine] || data.engine}`, 1600);
    } else if (data.engine === 'espeak') {
      showToast('Offline voice (espeak-ng)', 1200);
    }
  } catch (_) {
    showToast('Pronunciation failed');
  } finally {
    if (triggerBtn) setTimeout(() => triggerBtn.classList.remove('speaking'), 700);
  }
}

function updateReadButton() {
  if (readingActive && readingPaused) {
    elBtnRead.classList.remove('running');
    elBtnRead.classList.add('paused');
    elReadLabel.textContent = 'Resume';
    elBtnRead.title = 'Resume reading from where you paused';
  } else if (readingActive) {
    elBtnRead.classList.remove('paused');
    elBtnRead.classList.add('running');
    elReadLabel.textContent = 'Pause';
    elBtnRead.title = 'Pause reading aloud';
  } else {
    elBtnRead.classList.remove('running', 'paused');
    elReadLabel.textContent = 'Read';
    elBtnRead.title = 'Read from this page onward (click: read/pause/resume | right-click: options)';
  }
}

function renderPageReadHighlights(pageNum) {
  const st = pageStates.get(pageNum);
  const layer = st?.ttsLayer;
  if (!layer) return;
  const frag = document.createDocumentFragment();
  const doneRects = readDoneByPage.get(pageNum) || [];
  for (const r of doneRects) {
    const d = document.createElement('div');
    d.className = 'tts-hl-read';
    d.style.left = `${(r.x * 100).toFixed(3)}%`;
    d.style.top = `${(r.y * 100).toFixed(3)}%`;
    d.style.width = `${(r.w * 100).toFixed(3)}%`;
    d.style.height = `${(r.h * 100).toFixed(3)}%`;
    frag.appendChild(d);
  }
  if (readActiveHl && readActiveHl.pageNum === pageNum) {
    for (const r of readActiveHl.rects) {
      const d = document.createElement('div');
      d.className = 'tts-hl-active';
      d.style.left = `${(r.x * 100).toFixed(3)}%`;
      d.style.top = `${(r.y * 100).toFixed(3)}%`;
      d.style.width = `${(r.w * 100).toFixed(3)}%`;
      d.style.height = `${(r.h * 100).toFixed(3)}%`;
      frag.appendChild(d);
    }
  }
  layer.replaceChildren(frag);
}

function clearReadHighlights() {
  readActiveHl = null;
  readDoneByPage.clear();
  document.querySelectorAll('.tts-highlight-layer').forEach((layer) => layer.replaceChildren());
}

function stopReading(quiet = false) {
  const wasActive = readingActive;
  readingActive = false;
  readingPaused = false;
  readAllPages = false;
  readPendingNext = false;
  readPendingSeg = null;
  readCurrentSeg = null;
  readSessionId++;
  activeReadSeq = 0;
  clearInterval(readPollTimer);
  readPollTimer = null;
  clearTimeout(readNextTimer);
  readNextTimer = null;
  clearReadHighlights();
  updateReadButton();
  if (wasActive) {
    fetch('/api/tts/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
    if (!quiet) showToast('Reading stopped', 1200);
  }
}

function pauseReading() {
  if (!readingActive || readingPaused) return;
  readingPaused = true;
  if (readNextTimer) {
    clearTimeout(readNextTimer);
    readNextTimer = null;
    readPendingNext = true;
  } else {
    fetch('/api/tts/pause', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
  }
  updateReadButton();
  showToast('Reading paused', 1200);
}

function resumeReading() {
  if (!readingActive || !readingPaused) return;
  readingPaused = false;
  updateReadButton();
  showToast('Reading resumed', 1200);
  if (readPendingSeg) {
    const p = readPendingSeg;
    readPendingSeg = null;
    readSegment(p.sid, p.pageNum, p.segments, p.idx);
  } else if (readPendingNext) {
    readPendingNext = false;
    scheduleNextPage(readSessionId, 0.15);
  } else {
    fetch('/api/tts/resume', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
  }
}

function toggleReading() {
  if (!readingActive) startReading(true);
  else if (readingPaused) resumeReading();
  else pauseReading();
}

function skipPrevSegment() {
  if (!readingActive || !pdfDoc) return;
  const cur = readPendingSeg || readCurrentSeg;
  clearInterval(readPollTimer);
  readPollTimer = null;
  clearTimeout(readNextTimer);
  readNextTimer = null;
  readSessionId++;
  readingPaused = false;
  readPendingNext = false;
  readPendingSeg = null;
  fetch('/api/tts/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
  updateReadButton();

  if (cur && cur.idx > 0) {
    readSegment(readSessionId, cur.pageNum, cur.segments, cur.idx - 1);
  } else if (readingPage > 1) {
    readDoneByPage.delete(readingPage);
    renderPageReadHighlights(readingPage);
    readingPage -= 1;
    readDoneByPage.delete(readingPage);
    renderPageReadHighlights(readingPage);
    scrollToPage(readingPage, 0, true);
    readPage(readSessionId, readingPage);
  } else if (cur) {
    readSegment(readSessionId, cur.pageNum, cur.segments, 0);
  }
}

function skipReadPage(delta) {
  if (!pdfDoc) return;
  updateCurrentPageFromScroll();
  const base = readingActive ? readingPage : currentPage;
  const target = base + delta;
  if (target < 1 || target > numPages) {
    showToast(delta < 0 ? 'Already on first page' : 'Already on last page', 1400);
    return;
  }
  const mode = readingActive ? readAllPages : true;
  clearInterval(readPollTimer);
  readPollTimer = null;
  clearTimeout(readNextTimer);
  readNextTimer = null;
  readSessionId++;
  readingActive = true;
  readingPaused = false;
  readPendingNext = false;
  readPendingSeg = null;
  readCurrentSeg = null;
  readAllPages = mode;
  readingPage = target;
  fetch('/api/tts/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
  clearReadHighlights();
  updateReadButton();
  scrollToPage(target, 0, true);
  readPage(readSessionId, target);
}

function skipNextSegment() {
  if (!readingActive || !pdfDoc) return;
  const cur = readPendingSeg || readCurrentSeg;
  clearInterval(readPollTimer);
  readPollTimer = null;
  clearTimeout(readNextTimer);
  readNextTimer = null;
  readSessionId++;
  readingPaused = false;
  readPendingNext = false;
  readPendingSeg = null;
  fetch('/api/tts/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
  updateReadButton();

  if (cur && cur.idx + 1 < cur.segments.length) {
    const done = readDoneByPage.get(cur.pageNum) || [];
    const curRects = cur.segments[cur.idx]?.rects || [];
    if (curRects.length) readDoneByPage.set(cur.pageNum, done.concat(curRects));
    readActiveHl = null;
    readSegment(readSessionId, cur.pageNum, cur.segments, cur.idx + 1);
  } else if (readAllPages && readingPage < numPages) {
    readingPage += 1;
    scrollToPage(readingPage, 0, true);
    readPage(readSessionId, readingPage);
  } else {
    if (readAllPages) showToast('Finished reading document', 2000);
    stopReading(true);
  }
}

function restartReading() {
  if (!pdfDoc) return;
  const mode = readingActive ? readAllPages : true;
  stopReading(true);
  startReading(mode);
}

async function extractPageText(pageNum) {
  if (!pdfDoc || pageNum < 1 || pageNum > numPages) return '';
  try {
    const page = await pdfDoc.getPage(pageNum);
    const tc = await page.getTextContent();
    const raw = tc.items.map((it) => (it.str || '') + (it.hasEOL ? '\n' : ' ')).join('');
    return raw.replace(/-\s*\n\s*/g, '').replace(/\s+/g, ' ').trim();
  } catch (_) {
    return '';
  }
}

function splitTextToSentences(text) {
  const clean = (text || '').replace(/-\s*\n\s*/g, '').replace(/\s+/g, ' ').trim();
  if (!clean) return [];
  const parts = clean.split(/(?<=[.!?]["')\]]*)\s+/);
  const out = [];
  let buf = '';
  for (const part of parts) {
    const cand = buf ? `${buf} ${part}` : part;
    if (cand.length < 25) {
      buf = cand;
    } else if (part.length > 220) {
      if (buf) {
        out.push(buf);
        buf = '';
      }
      let sbuf = '';
      for (const w of part.split(/\s+/)) {
        const sc = sbuf ? `${sbuf} ${w}` : w;
        if (sc.length > 200 && sbuf) {
          out.push(sbuf);
          sbuf = w;
        } else {
          sbuf = sc;
        }
      }
      if (sbuf) out.push(sbuf);
    } else {
      out.push(cand);
      buf = '';
    }
  }
  if (buf) out.push(buf);
  return out;
}

function splitRangeSpans(fullText) {
  const spans = [];
  let start = 0;
  const re = /[.!?]["')\]]*(?:\s+|$)/g;
  let m;
  while ((m = re.exec(fullText)) !== null) {
    const end = m.index + m[0].length;
    if (end - start >= 25 || end === fullText.length) {
      spans.push([start, end]);
      start = end;
    }
  }
  if (start < fullText.length) spans.push([start, fullText.length]);

  const finalSpans = [];
  for (let [s, e] of spans) {
    while (e - s > 240) {
      const win = fullText.slice(s, s + 220);
      let cut = Math.max(win.lastIndexOf('; '), win.lastIndexOf(', '), win.lastIndexOf(' '));
      cut = cut < 40 ? 220 : cut + 1;
      finalSpans.push([s, s + cut]);
      s += cut;
    }
    if (e > s) finalSpans.push([s, e]);
  }
  return finalSpans;
}

function findNodePos(nodes, offset, preferEnd) {
  for (let i = 0; i < nodes.length; i++) {
    const n = nodes[i];
    if (offset >= n.start && offset <= n.end) {
      // Skip synthetic separator positions if looking for a node start/end
      return { node: n.node, off: Math.max(0, Math.min(n.len, offset - n.start)) };
    }
    if (offset < n.start) {
      if (preferEnd && i > 0) {
        const prev = nodes[i - 1];
        return { node: prev.node, off: prev.len };
      }
      return { node: n.node, off: 0 };
    }
  }
  const last = nodes[nodes.length - 1];
  return { node: last.node, off: last.len };
}

function normalizeAndMergeRects(rawRects, wrapperRect) {
  const pw = wrapperRect.width || 1;
  const ph = wrapperRect.height || 1;
  const items = [];
  for (const r of rawRects) {
    if (r.width < 1.0 || r.height < 1.0) continue;
    const x = (r.left - wrapperRect.left) / pw;
    const y = (r.top - wrapperRect.top) / ph;
    const w = r.width / pw;
    const h = r.height / ph;
    if (x + w < 0 || x > 1 || y + h < 0 || y > 1) continue;
    items.push({ x: Math.max(0, x), y: Math.max(0, y), w: Math.min(1 - Math.max(0, x), w), h: Math.min(1 - Math.max(0, y), h) });
  }
  if (!items.length) return [];

  const merged = [];
  let cur = null;
  for (const r of items) {
    if (
      cur &&
      Math.abs(r.y - cur.y) <= 0.008 &&
      r.x >= cur.x - 0.005 &&
      r.x - (cur.x + cur.w) <= 0.035
    ) {
      const nx = Math.min(cur.x, r.x);
      const ny = Math.min(cur.y, r.y);
      const nx2 = Math.max(cur.x + cur.w, r.x + r.w);
      const ny2 = Math.max(cur.y + cur.h, r.y + r.h);
      cur = { x: nx, y: ny, w: nx2 - nx, h: ny2 - ny };
    } else {
      if (cur) merged.push(cur);
      cur = { ...r };
    }
  }
  if (cur) merged.push(cur);
  return merged;
}

async function buildPageReadSegments(pageNum) {
  if (!pdfDoc || pageNum < 1 || pageNum > numPages) return [];
  await renderPage(pageNum);
  let textLayer = null;
  let nodes = [];
  for (let attempt = 0; attempt < 8; attempt++) {
    const st = pageStates.get(pageNum);
    textLayer = st?.textLayer || null;
    if (textLayer) {
      nodes = [];
      const walker = document.createTreeWalker(textLayer, NodeFilter.SHOW_TEXT);
      let curNode;
      while ((curNode = walker.nextNode())) {
        if ((curNode.nodeValue || '').trim().length > 0) {
          nodes.push(curNode);
        }
      }
      if (nodes.length > 0) break;
    }
    await new Promise((r) => setTimeout(r, 100));
  }

  if (!nodes.length || !textLayer) {
    const fallback = await extractPageText(pageNum);
    return splitTextToSentences(fallback).map((text) => ({ text, rects: [] }));
  }

  let fullText = '';
  const nodeTable = [];
  for (const node of nodes) {
    const val = node.nodeValue || '';
    if (fullText.length > 0 && !/\s$/.test(fullText) && !/^\s/.test(val)) {
      fullText += ' ';
    }
    const start = fullText.length;
    fullText += val;
    nodeTable.push({ node, start, end: start + val.length, len: val.length });
  }

  const wrapper = pageWrappers[pageNum - 1];
  const wrapperRect = wrapper ? wrapper.getBoundingClientRect() : null;
  const charSpans = splitRangeSpans(fullText);
  const segments = [];

  for (const [s, e] of charSpans) {
    const cleaned = fullText.slice(s, e).replace(/-\s*\n\s*/g, '').replace(/-\s+/g, '').replace(/\s+/g, ' ').trim();
    if (!cleaned) continue;

    // Trim leading/trailing whitespace so Range bounds sit tightly on visible text
    let ts = s;
    let te = e;
    while (ts < te && /\s/.test(fullText[ts])) ts++;
    while (te > ts && /\s/.test(fullText[te - 1])) te--;

    let rects = [];
    if (wrapperRect && te > ts) {
      try {
        const sp = findNodePos(nodeTable, ts, false);
        const ep = findNodePos(nodeTable, te, true);
        const range = document.createRange();
        range.setStart(sp.node, sp.off);
        range.setEnd(ep.node, ep.off);
        rects = normalizeAndMergeRects(range.getClientRects(), wrapperRect);
      } catch (_) {
        rects = [];
      }
    }
    segments.push({ text: cleaned, rects });
  }
  return segments;
}

function applySegmentHighlights(pageNum, segments, activeIdx) {
  const doneRects = [];
  for (let i = 0; i < activeIdx; i++) {
    if (segments[i]?.rects?.length) doneRects.push(...segments[i].rects);
  }
  const activeRects = segments[activeIdx]?.rects || [];
  readDoneByPage.set(pageNum, doneRects);
  readActiveHl = activeRects.length ? { pageNum, rects: activeRects } : null;
  renderPageReadHighlights(pageNum);

  if (activeRects.length) {
    const wrapper = pageWrappers[pageNum - 1];
    if (wrapper) {
      const minY = Math.min(...activeRects.map((r) => r.y));
      const maxY = Math.max(...activeRects.map((r) => r.y + r.h));
      const topAbs = wrapper.offsetTop + minY * wrapper.offsetHeight;
      const botAbs = wrapper.offsetTop + maxY * wrapper.offsetHeight;
      const vTop = elViewer.scrollTop;
      const vH = elViewer.clientHeight;
      if (vH > 100 && (topAbs < vTop + 36 || botAbs > vTop + vH - 36)) {
        elViewer.scrollTo({ top: Math.max(0, topAbs - vH * 0.35), behavior: 'smooth' });
      }
    }
  }
}

function startReading(readAll = true) {
  if (!pdfDoc) return;
  updateCurrentPageFromScroll();
  clearInterval(readPollTimer);
  readPollTimer = null;
  clearTimeout(readNextTimer);
  readNextTimer = null;
  clearReadHighlights();
  readSessionId++;
  readingActive = true;
  readingPaused = false;
  readPendingNext = false;
  readPendingSeg = null;
  readCurrentSeg = null;
  readAllPages = !!readAll;
  readingPage = currentPage;
  updateReadButton();
  readPage(readSessionId, readingPage);
}

async function readPage(sid, pageNum) {
  if (!readingActive || sid !== readSessionId || !pdfDoc) return;
  readingPage = pageNum;
  const segments = await buildPageReadSegments(pageNum);
  if (!readingActive || sid !== readSessionId) return;

  if (!segments.length) {
    if (readAllPages && pageNum < numPages) {
      scheduleNextPage(sid, 0.3);
    } else {
      showToast('No readable text on this page', 2000);
      stopReading(true);
    }
    return;
  }

  readSegment(sid, pageNum, segments, 0);
}

async function readSegment(sid, pageNum, segments, idx) {
  if (!readingActive || sid !== readSessionId || !pdfDoc) return;
  if (readingPaused) {
    readPendingSeg = { sid, pageNum, segments, idx };
    return;
  }
  const seg = segments[idx];
  if (!seg) return;
  readCurrentSeg = { pageNum, segments, idx };

  applySegmentHighlights(pageNum, segments, idx);

  try {
    const res = await fetch('/api/tts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: seg.text, accent: prefs.accent, slow: false, mode: 'page' }),
    });
    const data = await res.json();
    if (!readingActive || sid !== readSessionId) return;
    if (!data.ok) {
      showToast('No audio backend available', 2000);
      stopReading(true);
      return;
    }
    activeReadSeq = data.seq;
    if (idx === 0 || data.fallback) {
      const engName = ENGINE_NAMES[data.engine] || data.engine;
      showToast(
        data.fallback
          ? `Page ${pageNum} · Fallback to ${engName}`
          : `Reading page ${pageNum} · ${engName}`,
        1800
      );
    }

    clearInterval(readPollTimer);
    readPollTimer = setInterval(async () => {
      if (!readingActive || sid !== readSessionId) {
        clearInterval(readPollTimer);
        readPollTimer = null;
        return;
      }
      try {
        const sr = await fetch('/api/tts/status');
        const st = await sr.json();
        if (!readingActive || sid !== readSessionId) return;
        if (!st.playing && !st.paused && st.doneSeq === activeReadSeq) {
          clearInterval(readPollTimer);
          readPollTimer = null;
          if (seg.rects?.length) {
            const prev = readDoneByPage.get(pageNum) || [];
            readDoneByPage.set(pageNum, prev.concat(seg.rects));
          }
          readActiveHl = null;
          renderPageReadHighlights(pageNum);
          if (idx + 1 < segments.length) {
            if (readingPaused) {
              readPendingSeg = { sid, pageNum, segments, idx: idx + 1 };
            } else {
              readSegment(sid, pageNum, segments, idx + 1);
            }
          } else if (readAllPages && readingPage < numPages) {
            const pauseSec = Math.max(0, Math.min(10, Number(ttsConfig.pagePause ?? 1)));
            if (readingPaused) {
              readPendingNext = true;
            } else {
              scheduleNextPage(sid, pauseSec);
            }
          } else {
            if (readAllPages) showToast('Finished reading document', 2200);
            stopReading(true);
          }
        }
      } catch (_) {}
    }, 250);
  } catch (_) {
    if (sid === readSessionId) {
      showToast('Read aloud failed', 1800);
      stopReading(true);
    }
  }
}

function scheduleNextPage(sid, delaySec) {
  clearTimeout(readNextTimer);
  readNextTimer = setTimeout(() => {
    readNextTimer = null;
    if (!readingActive || readingPaused || sid !== readSessionId || !pdfDoc) return;
    if (readingPage >= numPages) {
      showToast('Finished reading document', 2200);
      stopReading(true);
      return;
    }
    readingPage += 1;
    scrollToPage(readingPage, 0, true);
    readPage(sid, readingPage);
  }, Math.max(100, Math.round(delaySec * 1000)));
}

function showPopoverForSelection(autoSpeak = false) {
  const sel = window.getSelection();
  if (!sel || sel.isCollapsed) {
    hidePopover();
    return;
  }
  const text = sel.toString().replace(/\s+/g, ' ').trim();
  if (!text || text.length < 1) {
    hidePopover();
    return;
  }
  // Ignore selections outside viewer
  if (!elViewer.contains(sel.anchorNode)) {
    hidePopover();
    return;
  }

  selectedText = text.slice(0, 600);
  $('pop-vocab').disabled = false;
  $('pop-vocab').textContent = '＋ Add to Vocab';
  const range = sel.getRangeAt(0);
  const rect = range.getBoundingClientRect();
  if (!rect || (rect.width === 0 && rect.height === 0)) {
    hidePopover();
    return;
  }

  elPopWord.textContent = selectedText.length > 28 ? selectedText.slice(0, 28) + '…' : selectedText;
  elPopWord.title = selectedText;
  elPopPhonetic.textContent = '';
  elPopDefWrap.classList.add('hidden');
  elPopFa.textContent = '';
  elPopFa.classList.add('hidden');
  elPopAiResult.classList.add('hidden');
  elPopAiEn.textContent = '';
  elPopAiNote.textContent = '';
  elPopAiNote.classList.add('hidden');
  elPopAiFa.textContent = '';
  elPopAiFa.classList.add('hidden');
  elPopAiBar.classList.remove('hidden');
  elBtnAiExplain.disabled = false;
  elBtnAiLabel.textContent = 'Explain with AI';
  elPopAiError.textContent = '';
  elPopAiError.classList.add('hidden');
  elPopover.classList.remove('hidden');

  const clampPopoverTop = () => {
    const newRect = elPopover.getBoundingClientRect();
    if (newRect.top < 56) {
      elPopover.style.top = `${Math.round(rect.bottom + 10)}px`;
    } else if (newRect.bottom > window.innerHeight - 10) {
      elPopover.style.top = `${Math.max(56, Math.round(rect.top - newRect.height - 10))}px`;
    }
  };

  // Position popover
  const popRect = elPopover.getBoundingClientRect();
  let left = rect.left + rect.width / 2 - popRect.width / 2;
  left = Math.max(12, Math.min(window.innerWidth - popRect.width - 12, left));
  let top = rect.top - popRect.height - 10;
  if (top < 56) top = rect.bottom + 10;
  elPopover.style.left = `${Math.round(left)}px`;
  elPopover.style.top = `${Math.round(top)}px`;

  if (autoSpeak) {
    const btn = prefs.accent === 'en-GB' ? elPopUk : elPopUs;
    speakText(selectedText, prefs.accent, false, btn);
  }

  const seq = ++popRequestSeq;

  // Fetch phonetic & short English definition for single words
  const isSingleWord = /^[a-zA-Z][a-zA-Z'-]{0,40}$/.test(selectedText.replace(/[.,;:!?()[\]"]/g, ''));
  if (isSingleWord) {
    const cleanWord = selectedText.replace(/[.,;:!?()[\]"]/g, '');
    fetch(`/api/define?word=${encodeURIComponent(cleanWord)}`)
      .then((r) => r.json())
      .then((data) => {
        if (seq !== popRequestSeq || elPopover.classList.contains('hidden')) return;
        if (data.ok) {
          if (data.phonetic) elPopPhonetic.textContent = data.phonetic;
          if (data.definition) {
            elPopPos.textContent = data.partOfSpeech ? `${data.partOfSpeech}` : '';
            elPopDef.textContent = data.definition;
            elPopDefWrap.classList.remove('hidden');
            clampPopoverTop();
          }
        }
      })
      .catch(() => {});
  }

  // Fetch short Persian translation in parallel (works for words & short phrases)
  fetch(`/api/translate?text=${encodeURIComponent(selectedText)}`)
    .then((r) => r.json())
    .then((data) => {
      if (seq !== popRequestSeq || elPopover.classList.contains('hidden')) return;
      if (data.ok && data.fa) {
        elPopFa.textContent = data.fa;
        elPopFa.classList.remove('hidden');
        clampPopoverTop();
      }
    })
    .catch(() => {});
}

function hidePopover() {
  popRequestSeq++;
  elPopover.classList.add('hidden');
}

// ---------- Study Timer ----------
function formatTime(sec) {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
}

function renderTimer() {
  elTimerDisplay.textContent = formatTime(timerSeconds);
  elBtnTimer.classList.toggle('running', !!timerInterval);
  elBtnTimer.classList.toggle('warning', timerMode === 'countdown' && timerSeconds > 0 && timerSeconds <= 120);
}

function toggleTimer() {
  if (timerInterval) {
    clearInterval(timerInterval);
    timerInterval = null;
  } else {
    timerInterval = setInterval(() => {
      if (timerMode === 'stopwatch') {
        timerSeconds++;
      } else {
        timerSeconds--;
        if (timerSeconds <= 0) {
          timerSeconds = 0;
          clearInterval(timerInterval);
          timerInterval = null;
          showToast('Timer finished!', 4000);
        }
      }
      renderTimer();
    }, 1000);
  }
  renderTimer();
}

function setTimerPreset(val) {
  if (timerInterval) {
    clearInterval(timerInterval);
    timerInterval = null;
  }
  if (val === 'stopwatch') {
    timerMode = 'stopwatch';
    timerSeconds = 0;
    timerInitial = 0;
  } else if (val === 'reset') {
    timerSeconds = timerInitial;
  } else {
    const sec = parseInt(val, 10) || 0;
    timerMode = 'countdown';
    timerSeconds = sec;
    timerInitial = sec;
    toggleTimer();
  }
  renderTimer();
}

// ---------- Event Bindings ----------
$('btn-open-welcome').addEventListener('click', () => postNative({ action: 'open_dialog' }));
$('btn-theme-welcome').addEventListener('click', () => {
  applyTheme(prefs.theme === 'dark' ? 'light' : 'dark');
  savePrefs();
});

$('btn-home').addEventListener('click', async () => {
  stopReading(true);
  flushSaveState();
  hidePopover();
  elToolbar.classList.add('hidden');
  elViewer.classList.add('hidden');
  elSidebar.classList.add('hidden');
  elWelcome.classList.remove('hidden');
  postNative({ action: 'set_title', title: 'PDFReader', subtitle: SLOT > 1 ? `Window ${SLOT}` : '' });
  const res = await fetch('/api/init');
  const data = await res.json();
  renderRecents(data.recent);
});

elBtnSidebar.addEventListener('click', () => {
  const willShow = elSidebar.classList.contains('hidden');
  elSidebar.classList.toggle('hidden');
  elBtnSidebar.classList.toggle('active', willShow);
  if (willShow && !thumbsBuilt) buildThumbnails();
  highlightActiveThumb();
});
$('btn-close-sidebar').addEventListener('click', () => {
  elSidebar.classList.add('hidden');
  elBtnSidebar.classList.remove('active');
});

$('btn-prev').addEventListener('click', () => scrollToPage(currentPage - 1, 0, true));
$('btn-next').addEventListener('click', () => scrollToPage(currentPage + 1, 0, true));

elPageInput.addEventListener('change', () => {
  const val = parseInt(elPageInput.value, 10);
  if (!isNaN(val)) scrollToPage(val, 0, true);
  else elPageInput.value = String(currentPage);
});
elPageInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    elPageInput.blur();
  }
});

document.querySelectorAll('.seg-btn').forEach((btn) => {
  btn.addEventListener('click', () => setTool(btn.dataset.tool));
});
elStrokeSize.addEventListener('change', () => {
  strokeSize = parseInt(elStrokeSize.value, 10) || 4;
});
elBtnNeatPen.addEventListener('click', () => {
  neatPen = !neatPen;
  elBtnNeatPen.classList.toggle('active', neatPen);
  showToast(neatPen ? 'Neat smoothing: ON' : 'Neat smoothing: OFF', 1200);
});
elBtnInkPen.addEventListener('click', () => {
  inkPen = !inkPen;
  elBtnInkPen.classList.toggle('active', inkPen);
  showToast(inkPen ? 'Natural ink (perfect-freehand): ON' : 'Natural ink: OFF', 1200);
});

elBtnUndo.addEventListener('click', undo);
elBtnRedo.addEventListener('click', redo);
$('btn-clear-page').addEventListener('click', clearCurrentPage);

$('btn-zoom-out').addEventListener('click', () => applyZoom(currentScale / 1.15, 'custom'));
$('btn-zoom-in').addEventListener('click', () => applyZoom(currentScale * 1.15, 'custom'));
elBtnZoomFit.addEventListener('click', () => {
  const dim = basePageDims[currentPage - 1] || basePageDims[0];
  if (dim) applyZoom(computeFitWidthScale(dim.width), 'fit-width');
});

elBtnAccent.addEventListener('click', () => {
  applyAccent(prefs.accent === 'en-GB' ? 'en-US' : 'en-GB');
  savePrefs();
  showToast(`Default accent: ${prefs.accent === 'en-GB' ? 'British (UK)' : 'American (US)'}`, 1200);
});

elBtnFilter.addEventListener('click', () => {
  const idx = (FILTERS.indexOf(prefs.pageFilter) + 1) % FILTERS.length;
  applyFilter(FILTERS[idx]);
  savePrefs();
  showToast(`Page filter: ${FILTER_LABELS[prefs.pageFilter]}`, 1200);
});

$('btn-theme').addEventListener('click', () => {
  applyTheme(prefs.theme === 'dark' ? 'light' : 'dark');
  savePrefs();
});

const elBtnFs = $('btn-fullscreen');
const elIcoFs = $('ico-fs');
elBtnFs.addEventListener('click', () => postNative({ action: 'toggle_fullscreen' }));
window.__pdfReaderFullscreenChanged = (isFs) => {
  elBtnFs.classList.toggle('active', !!isFs);
  elBtnFs.title = isFs ? 'Exit fullscreen (F11)' : 'Fullscreen (F11)';
  elIcoFs.innerHTML = isFs
    ? '<polyline points="4 14 10 14 10 20"/><polyline points="20 10 14 10 14 4"/><line x1="14" y1="10" x2="21" y2="3"/><line x1="3" y1="21" x2="10" y2="14"/>'
    : '<polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/>';
};

$('btn-new-win').addEventListener('click', () => {
  flushSaveState();
  postNative({ action: 'new_window', path: currentFile?.path });
});

// Timer events
elBtnTimer.addEventListener('click', () => {
  elTimerMenu.classList.add('hidden');
  toggleTimer();
});
$('btn-timer-reset').addEventListener('click', () => {
  elTimerMenu.classList.add('hidden');
  setTimerPreset('reset');
});
elBtnTimer.addEventListener('contextmenu', (e) => {
  e.preventDefault();
  const r = elBtnTimer.getBoundingClientRect();
  elTimerMenu.style.top = `${Math.round(r.bottom + 6)}px`;
  elTimerMenu.style.right = `${Math.max(10, Math.round(window.innerWidth - r.right))}px`;
  elTimerMenu.classList.toggle('hidden');
});
elTimerMenu.querySelectorAll('button').forEach((btn) => {
  btn.addEventListener('click', () => {
    setTimerPreset(btn.dataset.timer);
    elTimerMenu.classList.add('hidden');
  });
});

// Viewer scroll & selection (throttled via requestAnimationFrame)
elViewer.addEventListener('scroll', () => {
  if (!elPopover.classList.contains('hidden')) hidePopover();
  if (scrollRaf) return;
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = 0;
    updateCurrentPageFromScroll();
  });
}, { passive: true });

elViewer.addEventListener('mouseup', (e) => {
  if (activeTool !== 'select') return;
  if (e.detail >= 2) return; // handled by dblclick
  setTimeout(() => showPopoverForSelection(false), 12);
});

elViewer.addEventListener('dblclick', () => {
  if (activeTool !== 'select') return;
  setTimeout(() => showPopoverForSelection(true), 12);
});

// Ctrl + Wheel zoom
elViewer.addEventListener('wheel', (e) => {
  if (!e.ctrlKey || !pdfDoc) return;
  e.preventDefault();
  const factor = e.deltaY < 0 ? 1.12 : 1 / 1.12;
  applyZoom(currentScale * factor, 'custom');
}, { passive: false });

// Popover buttons
elPopUk.addEventListener('click', () => speakText(selectedText, 'en-GB', false, elPopUk));
elPopUs.addEventListener('click', () => speakText(selectedText, 'en-US', false, elPopUs));
elPopSlow.addEventListener('click', () => speakText(selectedText, prefs.accent, true, elPopSlow));
$('pop-copy').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(selectedText);
    showToast('Copied', 1000);
  } catch (_) {}
});

elBtnAiExplain.addEventListener('click', async () => {
  if (!selectedText) return;
  if (!aiConfig.hasApiKey || !aiConfig.baseUrl || !aiConfig.model) {
    openSettingsModal();
    showToast('Please configure your AI provider in Settings first', 2400);
    return;
  }
  const seq = popRequestSeq;
  const textToExplain = selectedText;
  elBtnAiExplain.disabled = true;
  elBtnAiLabel.textContent = 'Thinking…';
  elPopAiError.textContent = '';
  elPopAiError.classList.add('hidden');

  try {
    const res = await fetch('/api/ai-explain', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: textToExplain }),
    });
    const data = await res.json();
    if (seq !== popRequestSeq || elPopover.classList.contains('hidden')) return;
    if (!data.ok) {
      if (data.error === 'no-key') {
        aiConfig.hasApiKey = false;
        openSettingsModal();
      } else {
        elPopAiError.textContent = data.error || 'AI request failed';
        elPopAiError.title = data.error || '';
        elPopAiError.classList.remove('hidden');
      }
      elBtnAiExplain.disabled = false;
      elBtnAiLabel.textContent = 'Explain with AI';
      return;
    }
    elPopAiModel.textContent = data.model ? `AI • ${data.model}` : 'AI';
    elPopAiEn.textContent = data.en || '';
    if (data.note) {
      elPopAiNote.textContent = data.note;
      elPopAiNote.classList.remove('hidden');
    }
    if (data.fa) {
      elPopAiFa.textContent = data.fa;
      elPopAiFa.classList.remove('hidden');
    }
    elBtnAiSpeak.classList.toggle('hidden', !(data.en || data.note));
    elPopAiResult.classList.remove('hidden');
    elPopAiBar.classList.add('hidden');
    // Keep popover inside viewport
    const r = elPopover.getBoundingClientRect();
    if (r.bottom > window.innerHeight - 10) {
      elPopover.style.top = `${Math.max(56, window.innerHeight - r.height - 12)}px`;
    }
  } catch (_) {
    if (seq !== popRequestSeq) return;
    elPopAiError.textContent = 'Network error';
    elPopAiError.classList.remove('hidden');
    elBtnAiExplain.disabled = false;
    elBtnAiLabel.textContent = 'Explain with AI';
  }
});

elBtnDefSpeak.addEventListener('click', () => {
  const txt = elPopDef.textContent.trim();
  if (txt) speakText(txt, prefs.accent, false, elBtnDefSpeak, 'page');
});

elBtnAiSpeak.addEventListener('click', () => {
  const parts = [elPopAiEn.textContent.trim(), elPopAiNote.textContent.trim()].filter(Boolean);
  const full = parts.join(' ');
  if (full) speakText(full, prefs.accent, false, elBtnAiSpeak, 'page');
});

elBtnAiCopy.addEventListener('click', async () => {
  const parts = [
    elPopAiEn.textContent.trim(),
    elPopAiNote.textContent.trim(),
    elPopAiFa.textContent.trim(),
  ].filter(Boolean);
  if (!parts.length) return;
  try {
    await navigator.clipboard.writeText(parts.join('\n'));
    showToast('Explanation copied', 1100);
  } catch (_) {}
});

// Read Aloud toolbar controls
function toggleReadMenu(anchor) {
  const r = anchor.getBoundingClientRect();
  elReadMenu.style.top = `${Math.round(r.bottom + 6)}px`;
  elReadMenu.style.right = `${Math.max(10, Math.round(window.innerWidth - r.right))}px`;
  elReadMenu.classList.toggle('hidden');
}
elBtnReadPrev.addEventListener('click', () => {
  elReadMenu.classList.add('hidden');
  skipPrevSegment();
});
elBtnRead.addEventListener('click', () => {
  elReadMenu.classList.add('hidden');
  toggleReading();
});
elBtnReadNext.addEventListener('click', () => {
  elReadMenu.classList.add('hidden');
  skipNextSegment();
});
elBtnReadRestart.addEventListener('click', () => {
  elReadMenu.classList.add('hidden');
  restartReading();
});
elBtnRead.addEventListener('contextmenu', (e) => {
  e.preventDefault();
  toggleReadMenu(elBtnRead);
});
elBtnReadMenu.addEventListener('click', (e) => {
  e.stopPropagation();
  toggleReadMenu(elBtnReadMenu);
});
elReadMenu.querySelectorAll('button').forEach((btn) => {
  btn.addEventListener('click', () => {
    const act = btn.dataset.read;
    elReadMenu.classList.add('hidden');
    if (act === 'all') startReading(true);
    else if (act === 'page') startReading(false);
    else if (act === 'toggle') toggleReading();
    else if (act === 'prev') skipPrevSegment();
    else if (act === 'next') skipNextSegment();
    else if (act === 'prev-page') skipReadPage(-1);
    else if (act === 'next-page') skipReadPage(1);
    else if (act === 'restart') restartReading();
    else if (act === 'stop') stopReading(false);
    else if (act === 'settings') openSettingsModal();
  });
});

// Settings modal
function renderTtsStatusLine() {
  const m = (ok) => (ok ? '✓' : '✗');
  elTtsStatusLine.textContent =
    `Google ${m(ttsStatus.google)}  ·  edge-tts ${m(ttsStatus.edge)}  ·  Piper ${m(ttsStatus.piper)}  ·  espeak-ng ${m(ttsStatus.espeak)}` +
    ' — Optional: pipx install edge-tts | piper + .onnx in ~/.local/share/piper/';
}

async function vocabPost(action, payload) {
  const response = await fetch('/api/vocab-' + action, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload),
  });
  if (!response.ok) throw new Error('Vocab request failed');
  return response.json();
}

$('pop-vocab').addEventListener('click', async () => {
  const seq = popRequestSeq;
  const button = $('pop-vocab');
  button.disabled = true;
  button.textContent = 'Adding…';
  try {
    const result = await vocabPost('add', {
      text: selectedText, en: elPopAiEn.textContent, fa: elPopAiFa.textContent, note: elPopAiNote.textContent,
    });
    showToast(result.message);
  } catch {
    showToast('Could not add word. Check Vocab Settings.');
  } finally {
    if (seq === popRequestSeq) {
      button.disabled = false;
      button.textContent = '＋ Add to Vocab';
    }
  }
});

let vocabTest = 0;
function resetVocabTest() {
  vocabTest++;
  $('vocab-status').textContent = '';
  $('vocab-check').disabled = false;
}
for (const id of ['vocab-url', 'vocab-key']) $(id).addEventListener('input', resetVocabTest);
$('vocab-check').addEventListener('click', async () => {
  const request = ++vocabTest;
  const status = $('vocab-status');
  const button = $('vocab-check');
  button.disabled = true;
  status.textContent = 'Checking…';
  try {
    const result = await vocabPost('check', {url: $('vocab-url').value, key: $('vocab-key').value});
    if (request === vocabTest) status.textContent = (result.ok ? '✓ ' : '⚠ ') + result.message;
  } catch {
    if (request === vocabTest) status.textContent = 'Could not check the key.';
  } finally {
    if (request === vocabTest) button.disabled = false;
  }
});

function openSettingsModal() {
  resetVocabTest();
  $('vocab-url').value = vocabConfig.url;
  $('vocab-key').value = '';
  $('vocab-key').placeholder = vocabConfig.hasKey ? 'Saved · leave blank to keep' : 'Paste key from Vocab Settings';
  elTtsWordEngine.value = ttsConfig.wordEngine || 'auto';
  elTtsPageEngine.value = ttsConfig.pageEngine || 'auto';
  elTtsPiperModel.value = ttsConfig.piperModel || '';
  elTtsPagePause.value = String(ttsConfig.pagePause ?? 1);
  $('pop-font-size').value = String(prefs.popoverFontSize ?? 13);
  renderTtsStatusLine();

  elAiKeyInput.value = '';
  elAiKeyInput.placeholder = aiConfig.hasApiKey ? '•••••••• (saved — leave blank to keep)' : 'Enter your API key';
  elBtnClearKey.classList.toggle('hidden', !aiConfig.hasApiKey);
  elAiKeyStatus.textContent = aiConfig.hasApiKey
    ? 'API key is saved locally in ~/.config/pdfreader/state.json (chmod 600).'
    : 'Stored locally in ~/.config/pdfreader/state.json (chmod 600).';
  elAiUrlInput.value = aiConfig.baseUrl || '';
  elAiModelInput.value = aiConfig.model || '';
  elAiEffortInput.value = aiConfig.reasoningEffort || '';
  elSettingsModal.classList.remove('hidden');
}

function closeSettingsModal() {
  $('vocab-key').value = '';
  elSettingsModal.classList.add('hidden');
}

function openAboutModal() {
  elAboutModal.classList.remove('hidden');
}

function closeAboutModal() {
  elAboutModal.classList.add('hidden');
}

$('btn-about').addEventListener('click', openAboutModal);
$('btn-close-about').addEventListener('click', closeAboutModal);
$('btn-ok-about').addEventListener('click', closeAboutModal);
elAboutModal.addEventListener('mousedown', (e) => {
  if (e.target === elAboutModal) closeAboutModal();
});
document.querySelectorAll('[data-external-url]').forEach((a) => {
  a.addEventListener('click', (e) => {
    e.preventDefault();
    postNative({ action: 'open_url', url: a.dataset.externalUrl });
  });
});

$('btn-settings').addEventListener('click', openSettingsModal);
$('btn-settings-welcome').addEventListener('click', openSettingsModal);
$('btn-close-settings').addEventListener('click', closeSettingsModal);
$('btn-cancel-settings').addEventListener('click', closeSettingsModal);
elSettingsModal.addEventListener('mousedown', (e) => {
  if (e.target === elSettingsModal) closeSettingsModal();
});

elBtnClearKey.addEventListener('click', async () => {
  const res = await fetch('/api/ai-config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ clearApiKey: true }),
  });
  const data = await res.json();
  if (data.ok && data.ai) {
    aiConfig = data.ai;
    openSettingsModal();
    showToast('API key removed');
  }
});

$('btn-save-settings').addEventListener('click', async () => {
  const url = $('vocab-url').value.trim();
  const key = $('vocab-key').value.trim();
  if (url !== vocabConfig.url || key) {
    try {
      const result = await vocabPost('config', {url, key});
      if (result.error) return showToast(result.error);
      vocabConfig = result.vocab;
    } catch {
      return showToast('Could not save Vocab settings.');
    }
  }
  const popFontSize = Math.max(11, Math.min(26, Math.round(Number($('pop-font-size').value) || 13)));
  prefs.popoverFontSize = popFontSize;
  document.documentElement.style.setProperty('--pop-font-size', `${popFontSize}px`);
  fetch('/api/prefs', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ popoverFontSize: popFontSize }),
  }).catch(() => {});
  const ttsPayload = {
    wordEngine: elTtsWordEngine.value,
    pageEngine: elTtsPageEngine.value,
    piperModel: elTtsPiperModel.value.trim(),
    pagePause: Number(elTtsPagePause.value),
  };
  const aiPayload = {
    baseUrl: elAiUrlInput.value.trim(),
    model: elAiModelInput.value.trim(),
    reasoningEffort: elAiEffortInput.value,
  };
  if (elAiKeyInput.value.trim()) {
    aiPayload.apiKey = elAiKeyInput.value.trim();
  }
  const [ttsRes, aiRes] = await Promise.all([
    fetch('/api/tts-config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(ttsPayload),
    }),
    fetch('/api/ai-config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(aiPayload),
    }),
  ]);
  const ttsData = await ttsRes.json();
  const aiData = await aiRes.json();
  if (ttsData.ok && ttsData.tts) ttsConfig = ttsData.tts;
  if (ttsData.ok && ttsData.ttsStatus) ttsStatus = ttsData.ttsStatus;
  if (aiData.ok && aiData.ai) aiConfig = aiData.ai;
  closeSettingsModal();
  showToast('Settings saved');
});

// Close menus on outside click
document.addEventListener('mousedown', (e) => {
  if (!elTimerMenu.contains(e.target) && !elBtnTimer.contains(e.target)) {
    elTimerMenu.classList.add('hidden');
  }
  if (!elReadMenu.contains(e.target) && !elBtnRead.contains(e.target) && !elBtnReadMenu.contains(e.target)) {
    elReadMenu.classList.add('hidden');
  }
  if (!elPopover.contains(e.target) && !elViewer.contains(e.target)) {
    hidePopover();
  }
});

// Resize refit when in fit-width mode
new ResizeObserver(() => {
  if (!pdfDoc || zoomMode !== 'fit-width') return;
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    const dim = basePageDims[currentPage - 1] || basePageDims[0];
    if (dim) applyZoom(computeFitWidthScale(dim.width), 'fit-width');
  }, 140);
}).observe(elViewer);

// Keyboard shortcuts
document.addEventListener('keydown', (e) => {
  const tag = (e.target?.tagName || '').toLowerCase();
  const inInput = tag === 'input' || tag === 'textarea' || tag === 'select';
  const ctrl = e.ctrlKey || e.metaKey;

  if (ctrl && e.key.toLowerCase() === 'o') {
    e.preventDefault();
    postNative({ action: 'open_dialog' });
    return;
  }
  if (ctrl && e.shiftKey && e.key.toLowerCase() === 'n') {
    e.preventDefault();
    flushSaveState();
    postNative({ action: 'new_window', path: currentFile?.path });
    return;
  }
  if (e.key === 'Escape' && !elSettingsModal.classList.contains('hidden')) {
    closeSettingsModal();
    return;
  }
  if (e.key === 'Escape' && !elCommentModal.classList.contains('hidden') && elCommentModal.contains(document.activeElement)) {
    closeCommentModal();
    return;
  }
  if (!pdfDoc) return;

  if (ctrl && e.key.toLowerCase() === 'g') {
    e.preventDefault();
    elPageInput.focus();
    elPageInput.select();
    return;
  }
  if (ctrl && (e.key === '=' || e.key === '+')) {
    e.preventDefault();
    applyZoom(currentScale * 1.15, 'custom');
    return;
  }
  if (ctrl && e.key === '-') {
    e.preventDefault();
    applyZoom(currentScale / 1.15, 'custom');
    return;
  }
  if (ctrl && e.key === '0') {
    e.preventDefault();
    const dim = basePageDims[currentPage - 1] || basePageDims[0];
    if (dim) applyZoom(computeFitWidthScale(dim.width), 'fit-width');
    return;
  }
  if (ctrl && !e.shiftKey && e.key.toLowerCase() === 'z') {
    e.preventDefault();
    undo();
    return;
  }
  if (ctrl && (e.key.toLowerCase() === 'y' || (e.shiftKey && e.key.toLowerCase() === 'z'))) {
    e.preventDefault();
    redo();
    return;
  }
  if (e.key === 'F11') {
    e.preventDefault();
    postNative({ action: 'toggle_fullscreen' });
    return;
  }

  if (inInput) return;

  const k = e.key.toLowerCase();
  if (k === 'v' || k === '1') setTool('select');
  else if (k === 'h' || k === '2') setTool('highlight');
  else if (k === 'p' || k === '3') setTool('pen');
  else if (k === 'e' || k === '4') setTool('eraser');
  else if (k === 'c' || k === '5') setTool('comment');
  else if (k === 't' || k === '6') setTool('text');
  else if (k === 's') {
    const sel = window.getSelection()?.toString().trim();
    if (sel) speakText(sel, prefs.accent, false);
  } else if (e.key === 'Escape') {
    closeSettingsModal();
    closeAboutModal();
    hidePopover();
    elTimerMenu.classList.add('hidden');
    elReadMenu.classList.add('hidden');
    if (activeTool !== 'select') setTool('select');
  } else if (e.key === 'ArrowLeft') {
    scrollToPage(currentPage - 1, 0, true);
  } else if (e.key === 'ArrowRight') {
    scrollToPage(currentPage + 1, 0, true);
  }
});

// ---------- Boot ----------
async function init() {
  try {
    const res = await fetch('/api/init');
    const data = await res.json();
    prefs = { ...prefs, ...(data.prefs || {}) };
    if (prefs.popoverFontSize) {
      document.documentElement.style.setProperty('--pop-font-size', `${prefs.popoverFontSize}px`);
    }
    if (data.vocab) vocabConfig = data.vocab;
    if (data.ai) aiConfig = { ...aiConfig, ...data.ai };
    if (data.tts) ttsConfig = { ...ttsConfig, ...data.tts };
    if (data.ttsStatus) ttsStatus = { ...ttsStatus, ...data.ttsStatus };
    applyTheme(prefs.theme);
    applyAccent(prefs.accent);
    applyFilter(prefs.pageFilter);
    renderRecents(data.recent || []);
    if (INITIAL_FILE) {
      openPdf(INITIAL_FILE, SLOT);
    }
  } catch (err) {
    console.error('init failed', err);
  }
}

init();
