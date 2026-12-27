# PDFReader

A fast, lightweight, modern PDF reader for Linux designed for **English learning** and focused reading.  
Ships with **two interchangeable editions** side by side — choose **Pretty** or **Efficient** at launch while sharing the exact same recent files, reading positions, notes, and AI settings.

## Two Editions Included

When you launch `PDFReader`, a clean chooser dialog lets you pick (or press `1` / `2`):

1. **Pretty (WebKit)** — `pretty/`  
   Glassmorphic HTML/CSS UI, PDF.js (bundled offline) for ultra-smooth text selection, and `perfect-freehand` calligraphic ink.
2. **Efficient (Native)** — `efficient/`  
   100% native **GTK4 + Libadwaita + Poppler + Cairo** single-canvas virtualized viewer. Single process, zero browser engine, ~50% less RAM.

### Real-World RAM Benchmark (Ubuntu 24.04, 159-page PDF, measured via `/proc/smaps_rollup`)

| Scenario | Edition | Processes | True RAM (PSS) | Private RAM |
|---|---|---:|---:|---:|
| 1 window | **Pretty (WebKit)** | 8 | 354.5 MB | 266.8 MB |
| 1 window | **Efficient (Native)** | 1 | **184.7 MB** | **178.6 MB** |
| 2 windows | **Pretty (WebKit)** | 14 | 449.3 MB | 303.2 MB |
| 2 windows | **Efficient (Native)** | 1 | **211.0 MB** | **205.5 MB** |

*(Both editions share `~/.config/pdfreader/state.json` and `comments.json`, and can even run side by side.)*

## Features
- **Dual-Window (Multi-Monitor):** Open the same PDF simultaneously in two windows (`2nd` button, `Ctrl+Shift+N`, or `--dual`) — e.g., questions on monitor 1 and answer sheet on monitor 2 — with **independent saved page & zoom** per window.
- **Temporary Pen, Highlighter & Eraser:** Annotations live strictly in memory and vanish on close with **no Save prompt** (your PDF is never modified). Includes:
  - **`Neat`** toggle: RDP jitter removal, straight-line snap for underlines, and corner-preserving Chaikin curve smoothing.
  - **`Ink`** toggle: natural variable-width calligraphic ink (velocity-based for mouse, hardware pressure for stylus).
  - Undo/Redo (`Ctrl+Z` / `Ctrl+Y`), color swatches, stroke width, and clear page.
- **Instant Pronunciation, Read Aloud & Dictionary (No AI):**
  - **Double-click** any word to hear it pronounced immediately.
  - Select any word or phrase for a floating popover with **UK**, **US**, **0.75× slow** playback, **Copy**, **IPA phonetic** + short English definition (Free Dictionary API), and **Persian translation**.
  - **Read Aloud (toolbar `Read` button + dropdown):** Read the **current page** or **all pages (auto-next)** with automatic page scrolling and a configurable pause between pages (default `1.0s`).
  - **Multi-Engine TTS (separate Word & Page engine settings):** Choose `Auto`, **Google TTS** (online), **Edge Neural TTS** (`edge-tts`, online, 1 request per page), **Piper Neural TTS** (100% offline, unlimited), or **espeak-ng** (offline fallback) in the ⚙️ Settings dialog. Missing or failing engines fall back gracefully.
- **On-Demand AI Tutor (Any OpenAI-compatible API):**
  - **No provider or API key is bundled.** Configure any OpenAI-compatible Chat Completions endpoint (e.g. OpenAI, OpenRouter, Gemini, Groq, DeepSeek, or local Ollama at `http://localhost:11434/v1`) from the ⚙️ Settings dialog.
  - Never called automatically. Click **`Explain with AI`** on any selected word/sentence for a plain-English explanation, grammar/nuance tip, and natural Persian translation — with a **`Listen`** button to hear the English explanation aloud.
  - Your API key is stored locally in `~/.config/pdfreader/state.json` with `chmod 600` (or via `PDFREADER_AI_API_KEY` / `OPENAI_API_KEY`). Local `localhost` endpoints do not require an API key.
- **Floating Comment / English Essay Notes + AI Band Review:**
  - Press `C` (or click the comment icon) and click anywhere on a page to place a pin and open a **non-blocking, draggable, resizable** note/essay window — read and scroll the PDF freely while writing.
  - Live word counter (highlights green at ≥150 words). Notes are auto-saved per PDF in `comments.json` (original PDF stays untouched).
  - Select a **Target Band** (`6.0`–`8.0`) and click **`Check & Improve (AI)`** for estimated band, EN/FA feedback, grammar & wording fixes, actionable improvement tips, and an upgraded rewrite (with `Listen` & `Copy`).
- **Study Timer:** Stopwatch and 20 / 40 / 60-minute countdown presets + dedicated reset button.
- **Reading Comfort:** Dark & Light themes, page filters (Normal / Warm / Dark), lazy thumbnail sidebar, drag-and-drop PDF opening, and Fullscreen (`F11`).

## English Vocab Pro

1. Sign in to your own Vocab account. In **Settings → PDFReader**, copy the API URL and generate a key. Each key stays active until individually revoked. The limit is 10 successful additions per account in any 60 seconds.
2. In either PDFReader edition, open **Settings → Vocab**, paste the full URL (including `api.php?action=reader_add`) and key, select **Check key**, then save. Checks do not add words. Checking a key from the previous release enables Show and Copy in your account. Use HTTPS or localhost. Both editions share `~/.config/pdfreader/vocab.json` (mode 600). Clear the URL to disconnect locally or revoke the key on the site.
3. Select a word or short phrase and click **＋ Add to Vocab**. Available translations, definitions, examples and any displayed AI explanation go to **My Custom Vocabulary**. No AI request is triggered by saving. If neither translation nor definition is available, retry or request an explanation first.

## Installation (Ubuntu / Debian)

### Requirements
- Python 3.10+
- GTK4 + Libadwaita (`python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`)
- For **Pretty**: `gir1.2-webkit-6.0`
- For **Efficient**: `gir1.2-poppler-0.18`, `python3-gi-cairo`
- Optional for TTS audio: `ffmpeg` (`ffplay`) and/or `espeak-ng` (offline fallback)
- Optional neural TTS engines (detected automatically if installed):
  - **Edge Neural TTS** (online, natural voice, 1 request per page): `pipx install edge-tts` (or `pip install edge-tts`)
  - **Piper Neural TTS** (100% offline, unlimited): install the `piper` binary in `PATH` (or `~/.local/bin/piper`) and place an `.onnx` voice model (plus its `.onnx.json`) in `~/.local/share/piper/`, or set the path directly in Settings.

```bash
sudo apt update
sudo apt install -y python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-webkit-6.0 gir1.2-poppler-0.18 ffmpeg espeak-ng
```

### Install launcher
```bash
cd PDFReader
chmod +x install.sh
./install.sh
```
Launch **`PDFReader`** from your applications menu, or run from terminal:
```bash
./run.sh                         # Opens the Pretty / Efficient chooser
./run.sh --pretty book.pdf       # Launch Pretty edition directly
./run.sh --efficient book.pdf    # Launch Efficient edition directly
./run.sh --dual book.pdf         # Open book.pdf in 2 windows (with chooser)
```

## Keyboard Shortcuts
| Shortcut | Action |
|---|---|
| `Ctrl+O` | Open PDF |
| `Ctrl+Shift+N` | Open same PDF in a second window |
| `Double-Click` | Pronounce word immediately |
| `S` | Speak selected text |
| `V` / `1` | Select tool |
| `H` / `2` | Temporary highlighter |
| `P` / `3` | Temporary pen |
| `E` / `4` | Stroke eraser |
| `C` / `5` | Comment / essay pin |
| `Ctrl+Z` / `Ctrl+Y` | Undo / Redo stroke |
| `Ctrl+G` | Jump to page |
| `Ctrl++` / `Ctrl+-` / `Ctrl+0` | Zoom in / out / Fit width |
| `←` / `→` | Previous / next page |
| `F11` | Toggle fullscreen |
| `Esc` | Close popover / return to Select |

## Third-Party Libraries (Pretty edition)
- [PDF.js](https://github.com/mozilla/pdf.js) v4.8.69 (Apache-2.0) — bundled in `pretty/web/vendor/pdfjs/`
- [perfect-freehand](https://github.com/steveruizok/perfect-freehand) v1.2.2 (MIT) — bundled in `pretty/web/vendor/perfect-freehand.mjs`

## License
MIT — see [LICENSE](LICENSE).
