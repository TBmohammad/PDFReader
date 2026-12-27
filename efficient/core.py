"""Core state persistence, comments storage, TTS, dictionary, translation, and AI services."""

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

APP_ID = "dev.local.PDFReader.efficient"
APP_NAME = "PDFReader"
BASE_DIR = Path(__file__).resolve().parent
CONFIG_DIR = Path.home() / ".config" / "pdfreader"
STATE_FILE = CONFIG_DIR / "state.json"
COMMENTS_FILE = CONFIG_DIR / "comments.json"
TEXTS_FILE = CONFIG_DIR / "texts.json"
TTS_CACHE_DIR = Path(tempfile.gettempdir()) / "pdfreader-tts"

CONFIG_DIR.mkdir(parents=True, exist_ok=True)
TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)

AI_DEFAULTS = {
    "baseUrl": "",
    "apiKey": "",
    "model": "",
    "reasoningEffort": "",
}
VALID_EFFORTS = ("", "none", "minimal", "low", "medium", "high")
TTS_DEFAULTS = {
    "wordEngine": "auto",
    "pageEngine": "auto",
    "piperModel": "",
    "pagePause": 1.0,
}
VALID_TTS_ENGINES = ("auto", "google", "edge", "piper", "espeak")


class StateStore:
    """Thread-safe persistent JSON store compatible with ~/.config/pdfreader/state.json."""

    def __init__(self, path: Path = STATE_FILE, comments_path: Path = COMMENTS_FILE):
        self.path = path
        self.comments_path = comments_path
        self.lock = threading.Lock()
        self.data = self._load()

    @staticmethod
    def _default():
        return {
            "recent": [],
            "files": {},
            "prefs": {
                "theme": "dark",
                "accent": "en-GB",
                "pageFilter": "normal",
                "autoSpeak": False,
                "popoverFontSize": 13,
                "textColor": "#ef4444",
                "textSize": 16,
            },
            "ai": dict(AI_DEFAULTS),
            "tts": dict(TTS_DEFAULTS),
        }

    def _load(self):
        if not self.path.exists():
            return self._default()
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            base = self._default()
            base["recent"] = loaded.get("recent", [])
            base["files"] = loaded.get("files", {})
            base["prefs"].update(loaded.get("prefs", {}))
            base["ai"].update(loaded.get("ai", {}))
            base["tts"].update(loaded.get("tts", {}))
            return base
        except Exception:
            return self._default()

    def _save_unlocked(self):
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except Exception:
                pass
            os.replace(tmp, self.path)
        except Exception as e:
            print(f"[state] save error: {e}", file=sys.stderr)

    def get_prefs(self) -> dict:
        with self.lock:
            return dict(self.data["prefs"])

    def update_prefs(self, **kwargs):
        with self.lock:
            for k, v in kwargs.items():
                if k in ("theme", "accent", "pageFilter", "autoSpeak"):
                    self.data["prefs"][k] = v
                elif k == "popoverFontSize":
                    try:
                        self.data["prefs"][k] = max(11, min(26, int(round(float(v)))))
                    except Exception:
                        pass
                elif k == "textSize":
                    try:
                        self.data["prefs"][k] = max(10, min(40, int(round(float(v)))))
                    except Exception:
                        pass
                elif k == "textColor" and isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v.strip()):
                    self.data["prefs"][k] = v.strip().lower()
            self._save_unlocked()

    def get_recents(self) -> list[dict]:
        with self.lock:
            out = []
            for item in self.data["recent"]:
                p = item.get("path", "")
                if p and os.path.isfile(p):
                    slots = self.data["files"].get(p, {}).get("slots", {})
                    out.append({
                        "path": p,
                        "name": item.get("name") or os.path.basename(p),
                        "lastOpened": item.get("lastOpened", 0),
                        "slots": {k: {"page": v.get("page", 1)} for k, v in slots.items()},
                    })
            return out

    def touch_recent(self, path: str):
        if not path or not os.path.isfile(path):
            return
        abs_p = os.path.abspath(path)
        with self.lock:
            recents = [r for r in self.data["recent"] if r.get("path") != abs_p]
            recents.insert(0, {"path": abs_p, "name": os.path.basename(abs_p), "lastOpened": int(time.time())})
            self.data["recent"] = recents[:15]
            self._save_unlocked()

    def remove_recent(self, path: str):
        with self.lock:
            self.data["recent"] = [r for r in self.data["recent"] if r.get("path") != path]
            self._save_unlocked()

    def get_file_slot(self, path: str, slot: int) -> dict:
        abs_p = os.path.abspath(path)
        with self.lock:
            slots = self.data["files"].get(abs_p, {}).get("slots", {})
            s = slots.get(str(slot))
            if s:
                return dict(s)
            s1 = slots.get("1")
            if s1:
                return {"page": s1.get("page", 1), "zoom": s1.get("zoom", "fit-width"), "scrollRatio": 0.0}
            return {"page": 1, "zoom": "fit-width", "scrollRatio": 0.0}

    def update_file_slot(self, path: str, slot: int, page: int, zoom, scroll_ratio: float = 0.0):
        if not path or not os.path.isfile(path):
            return
        abs_p = os.path.abspath(path)
        with self.lock:
            finfo = self.data["files"].setdefault(abs_p, {"slots": {}})
            finfo["slots"][str(slot)] = {
                "page": max(1, int(page)),
                "zoom": zoom,
                "scrollRatio": float(scroll_ratio or 0.0),
                "updatedAt": int(time.time()),
            }
            self._save_unlocked()

    def get_ai_config(self) -> dict:
        with self.lock:
            ai = dict(self.data.get("ai", {}))
        key = (ai.get("apiKey") or "").strip() or os.environ.get("PDFREADER_AI_API_KEY", "").strip() or os.environ.get("OPENAI_API_KEY", "").strip()
        base_url = (ai.get("baseUrl") or "").strip().rstrip("/")
        model = (ai.get("model") or "").strip()
        effort = (ai.get("reasoningEffort") or "").strip()
        is_local = base_url.startswith(("http://localhost", "http://127.0.0.1"))
        return {
            "baseUrl": base_url,
            "apiKey": key,
            "hasApiKey": bool(key or is_local),
            "isConfigured": bool(base_url and model and (key or is_local)),
            "model": model,
            "reasoningEffort": effort if effort in VALID_EFFORTS else "",
        }

    def update_ai_config(self, base_url=None, model=None, effort=None, api_key=None, clear_key=False):
        with self.lock:
            ai = self.data.setdefault("ai", dict(AI_DEFAULTS))
            if isinstance(base_url, str):
                ai["baseUrl"] = base_url.strip().rstrip("/")
            if isinstance(model, str):
                ai["model"] = model.strip()
            if effort in VALID_EFFORTS:
                ai["reasoningEffort"] = effort
            if clear_key:
                ai["apiKey"] = ""
            elif isinstance(api_key, str) and api_key.strip():
                ai["apiKey"] = api_key.strip()
            self._save_unlocked()

    def get_tts_config(self) -> dict:
        with self.lock:
            t = dict(self.data.get("tts", {}))
        we = t.get("wordEngine") if t.get("wordEngine") in VALID_TTS_ENGINES else "auto"
        pe = t.get("pageEngine") if t.get("pageEngine") in VALID_TTS_ENGINES else "auto"
        try:
            pause = max(0.0, min(10.0, float(t.get("pagePause", 1.0))))
        except Exception:
            pause = 1.0
        return {
            "wordEngine": we,
            "pageEngine": pe,
            "piperModel": str(t.get("piperModel") or "").strip(),
            "pagePause": pause,
        }

    def update_tts_config(self, word_engine=None, page_engine=None, piper_model=None, page_pause=None):
        with self.lock:
            t = self.data.setdefault("tts", dict(TTS_DEFAULTS))
            if word_engine in VALID_TTS_ENGINES:
                t["wordEngine"] = word_engine
            if page_engine in VALID_TTS_ENGINES:
                t["pageEngine"] = page_engine
            if isinstance(piper_model, str):
                t["piperModel"] = piper_model.strip()
            if page_pause is not None:
                try:
                    t["pagePause"] = max(0.0, min(10.0, float(page_pause)))
                except Exception:
                    pass
            self._save_unlocked()

    def load_comments(self, path: str) -> list[dict]:
        if not path or not self.comments_path.is_file():
            return []
        abs_p = os.path.abspath(path)
        with self.lock:
            try:
                all_c = json.loads(self.comments_path.read_text(encoding="utf-8"))
                return list(all_c.get(abs_p, []))
            except Exception:
                return []

    def save_comments(self, path: str, items: list[dict]):
        if not path or not os.path.isfile(path):
            return
        abs_p = os.path.abspath(path)
        with self.lock:
            all_c = {}
            if self.comments_path.is_file():
                try:
                    all_c = json.loads(self.comments_path.read_text(encoding="utf-8"))
                except Exception:
                    all_c = {}
            all_c[abs_p] = items[:300]
            tmp = self.comments_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(all_c, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.comments_path)

    def load_texts(self, path: str) -> list[dict]:
        if not path or not TEXTS_FILE.is_file():
            return []
        abs_p = os.path.abspath(path)
        with self.lock:
            try:
                all_t = json.loads(TEXTS_FILE.read_text(encoding="utf-8"))
                return list(all_t.get(abs_p, []))
            except Exception:
                return []

    def save_texts(self, path: str, items: list[dict]):
        if not path or not os.path.isfile(path):
            return
        abs_p = os.path.abspath(path)
        with self.lock:
            all_t = {}
            if TEXTS_FILE.is_file():
                try:
                    all_t = json.loads(TEXTS_FILE.read_text(encoding="utf-8"))
                except Exception:
                    all_t = {}
            all_t[abs_p] = items[:500]
            tmp = TEXTS_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(all_t, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, TEXTS_FILE)


class Services:
    """Multi-engine TTS (Google, Edge Neural, Piper offline, espeak-ng), dictionary, translate, and AI tutor."""

    def __init__(self):
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.play_seq = 0
        self.playing = False
        self.paused = False
        self._pause_event = threading.Event()
        self._pause_event.set()
        self.done_seq = 0
        self.last_engine = ""
        self.last_fallback = False
        self.ffplay = shutil.which("ffplay")
        self.aplay = shutil.which("aplay")
        self.espeak = shutil.which("espeak-ng") or shutil.which("espeak")
        self.define_cache: dict[str, dict] = {}
        self.translate_cache: dict[str, dict] = {}
        self.ai_cache: dict[str, dict] = {}
        self.essay_cache: dict[str, dict] = {}
        self.cache_lock = threading.Lock()

    @staticmethod
    def _find_edge_cmd() -> list[str] | None:
        for cand in (shutil.which("edge-tts"), str(Path.home() / ".local/bin/edge-tts")):
            if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
                return [cand]
        try:
            __import__("edge_tts")
            return [sys.executable, "-m", "edge_tts"]
        except Exception:
            return None

    @staticmethod
    def _find_piper_bin() -> str | None:
        for cand in (
            shutil.which("piper"),
            shutil.which("piper-tts"),
            str(Path.home() / ".local/bin/piper"),
            str(Path.home() / ".local/bin/piper-tts"),
        ):
            if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
        return None

    @staticmethod
    def _find_piper_model(configured: str = "") -> str:
        if configured:
            p = os.path.expanduser(configured)
            if os.path.isfile(p):
                return p
        for d in (
            Path.home() / ".local/share/piper",
            Path.home() / ".local/share/pdfreader/piper",
            CONFIG_DIR / "piper",
        ):
            if d.is_dir():
                for f in sorted(d.glob("*.onnx")):
                    if f.is_file():
                        return str(f)
        return ""

    def detect_engines(self, tts_cfg: dict | None = None) -> dict:
        cfg = tts_cfg or {}
        edge_ok = self._find_edge_cmd() is not None and bool(self.ffplay)
        piper_bin = self._find_piper_bin()
        piper_model = self._find_piper_model(cfg.get("piperModel", ""))
        piper_ok = bool(piper_bin and piper_model and (self.ffplay or self.aplay))
        return {
            "google": bool(self.ffplay),
            "edge": edge_ok,
            "piper": piper_ok,
            "piperBin": bool(piper_bin),
            "piperModel": piper_model,
            "espeak": bool(self.espeak),
        }

    def _wait_if_paused(self, seq: int) -> bool:
        while not self._pause_event.is_set():
            with self.lock:
                if seq != self.play_seq:
                    return False
            self._pause_event.wait(0.1)
        with self.lock:
            return seq == self.play_seq

    def pause_speech(self) -> bool:
        with self.lock:
            if not self.playing or self.paused:
                return False
            self.paused = True
            self._pause_event.clear()
            proc = self.proc
        if proc and proc.poll() is None:
            try:
                os.kill(proc.pid, signal.SIGSTOP)
            except OSError:
                pass
        return True

    def resume_speech(self) -> bool:
        with self.lock:
            if not self.playing or not self.paused:
                return False
            self.paused = False
            self._pause_event.set()
            proc = self.proc
        if proc and proc.poll() is None:
            try:
                os.kill(proc.pid, signal.SIGCONT)
            except OSError:
                pass
        return True

    def stop_speech(self):
        with self.lock:
            self.play_seq += 1
            self.playing = False
            self.paused = False
            self._pause_event.set()
            proc = self.proc
            self.proc = None
        if proc and proc.poll() is None:
            try:
                os.kill(proc.pid, signal.SIGCONT)
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=0.3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    @staticmethod
    def _chunk_text(text: str, max_len: int = 180) -> list[str]:
        if len(text) <= max_len:
            return [text]
        chunks, buf = [], ""
        for part in re.split(r"(?<=[.!?;:])\s+", text):
            if len(part) <= max_len:
                cand = f"{buf} {part}".strip() if buf else part
                if len(cand) <= max_len:
                    buf = cand
                else:
                    if buf:
                        chunks.append(buf)
                    buf = part
            else:
                if buf:
                    chunks.append(buf)
                    buf = ""
                for w in part.split():
                    cand = f"{buf} {w}".strip() if buf else w
                    if len(cand) <= max_len:
                        buf = cand
                    else:
                        if buf:
                            chunks.append(buf)
                        buf = w[:max_len]
        if buf:
            chunks.append(buf)
        return chunks[:45]

    def _play_cmd_sync(self, cmd: list[str], seq: int):
        if not self._wait_if_paused(seq):
            return
        with self.lock:
            if seq != self.play_seq:
                return
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.proc = proc
        try:
            proc.wait()
        finally:
            with self.lock:
                if self.proc is proc:
                    self.proc = None

    @staticmethod
    def _fetch_google_tts(text: str, accent: str, slow: bool) -> Path | None:
        tl = "en-GB" if accent == "en-GB" else "en-US"
        speed = "0.24" if slow else "1"
        key = hashlib.md5(f"{tl}:{speed}:{text}".encode("utf-8")).hexdigest()
        cached = TTS_CACHE_DIR / f"{key}.mp3"
        if cached.exists() and cached.stat().st_size > 200:
            return cached
        params = urllib.parse.urlencode({
            "ie": "UTF-8", "client": "tw-ob", "tl": tl, "ttsspeed": speed, "q": text[:200],
        })
        req = urllib.request.Request(
            f"https://translate.google.com/translate_tts?{params}",
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://translate.google.com/"},
        )
        try:
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = resp.read()
            if len(data) > 200:
                tmp = cached.with_suffix(".tmp")
                tmp.write_bytes(data)
                os.replace(tmp, cached)
                return cached
        except Exception:
            return None
        return None

    def _synth_edge(self, text: str, accent: str, slow: bool) -> Path | None:
        cmd = self._find_edge_cmd()
        if not cmd:
            return None
        voice = "en-GB-SoniaNeural" if accent == "en-GB" else "en-US-AriaNeural"
        rate = "-20%" if slow else "+0%"
        key = hashlib.md5(f"edge:{voice}:{rate}:{text}".encode("utf-8")).hexdigest()
        cached = TTS_CACHE_DIR / f"{key}.mp3"
        if cached.exists() and cached.stat().st_size > 200:
            return cached
        tmp = cached.with_suffix(".tmp.mp3")
        try:
            r = subprocess.run(
                [*cmd, "--voice", voice, f"--rate={rate}", "--text", text, "--write-media", str(tmp)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
            )
            if r.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 200:
                os.replace(tmp, cached)
                return cached
        except Exception:
            pass
        tmp.unlink(missing_ok=True)
        return None

    def _synth_piper(self, text: str, model_path: str, slow: bool) -> Path | None:
        pbin = self._find_piper_bin()
        if not pbin or not model_path or not os.path.isfile(model_path):
            return None
        length_scale = "1.25" if slow else "1.0"
        key = hashlib.md5(f"piper:{model_path}:{length_scale}:{text}".encode("utf-8")).hexdigest()
        cached = TTS_CACHE_DIR / f"{key}.wav"
        if cached.exists() and cached.stat().st_size > 200:
            return cached
        tmp = cached.with_suffix(".tmp.wav")
        try:
            r = subprocess.run(
                [pbin, "--model", model_path, "--length_scale", length_scale, "--output_file", str(tmp)],
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45,
            )
            if r.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 200:
                os.replace(tmp, cached)
                return cached
        except Exception:
            pass
        tmp.unlink(missing_ok=True)
        return None

    def _play_audio_file(self, path: Path, seq: int) -> bool:
        if self.ffplay:
            self._play_cmd_sync([self.ffplay, "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)], seq)
            return True
        if self.aplay and path.suffix.lower() == ".wav":
            self._play_cmd_sync([self.aplay, "-q", str(path)], seq)
            return True
        return False

    def speak_async(self, text: str, accent: str = "en-GB", slow: bool = False,
                    mode: str = "word", tts_cfg: dict | None = None,
                    on_done=None, on_status=None) -> int:
        clean = re.sub(r"-\s*\n\s*", "", text or "")
        clean = re.sub(r"\s+", " ", clean).strip()[:12000]
        if not clean:
            if on_done:
                on_done(False)
            return self.play_seq

        cfg = tts_cfg or dict(TTS_DEFAULTS)
        pref = cfg.get("pageEngine" if mode == "page" else "wordEngine", "auto")
        if pref == "auto":
            order = ["edge", "piper", "google", "espeak"] if mode == "page" else ["google", "edge", "piper", "espeak"]
        else:
            fallbacks = ["google", "espeak"] if pref != "google" else ["espeak"]
            order = [pref] + [e for e in fallbacks if e != pref]

        piper_model = self._find_piper_model(cfg.get("piperModel", ""))

        self.stop_speech()
        with self.lock:
            seq = self.play_seq
            self.playing = True
            self.paused = False
            self._pause_event.set()
            self.last_engine = ""
            self.last_fallback = False

        def is_alive() -> bool:
            with self.lock:
                return seq == self.play_seq

        def mark_used(eng: str):
            is_fb = (pref != "auto" and eng != pref)
            with self.lock:
                if seq == self.play_seq:
                    self.last_engine = eng
                    self.last_fallback = is_fb
            if on_status:
                on_status(eng, is_fb)

        def worker():
            used = None
            try:
                for eng in order:
                    if not is_alive():
                        return
                    if eng == "edge" and self._find_edge_cmd() and self.ffplay:
                        chunks = self._chunk_text(clean, 2400)
                        first = self._synth_edge(chunks[0], accent, slow)
                        if first:
                            used = "edge"
                            mark_used(used)
                            self._play_audio_file(first, seq)
                            for ch in chunks[1:]:
                                if not self._wait_if_paused(seq):
                                    return
                                mp3 = self._synth_edge(ch, accent, slow)
                                if mp3:
                                    self._play_audio_file(mp3, seq)
                            break
                    elif eng == "piper" and self._find_piper_bin() and piper_model and (self.ffplay or self.aplay):
                        chunks = self._chunk_text(clean, 2400)
                        first = self._synth_piper(chunks[0], piper_model, slow)
                        if first:
                            used = "piper"
                            mark_used(used)
                            self._play_audio_file(first, seq)
                            for ch in chunks[1:]:
                                if not self._wait_if_paused(seq):
                                    return
                                wav = self._synth_piper(ch, piper_model, slow)
                                if wav:
                                    self._play_audio_file(wav, seq)
                            break
                    elif eng == "google" and self.ffplay:
                        chunks = self._chunk_text(clean, 180)
                        first = self._fetch_google_tts(chunks[0], accent, slow)
                        if first:
                            used = "google"
                            mark_used(used)
                            self._play_audio_file(first, seq)
                            for ch in chunks[1:]:
                                if not self._wait_if_paused(seq):
                                    return
                                mp3 = self._fetch_google_tts(ch, accent, slow)
                                if mp3:
                                    self._play_audio_file(mp3, seq)
                                elif self.espeak:
                                    v = "en-gb" if accent == "en-GB" else "en-us"
                                    self._play_cmd_sync([self.espeak, "-v", v, "-s", "120" if slow else "160", ch], seq)
                            break
                    elif eng == "espeak" and self.espeak:
                        used = "espeak"
                        mark_used(used)
                        v = "en-gb" if accent == "en-GB" else "en-us"
                        self._play_cmd_sync([self.espeak, "-v", v, "-s", "120" if slow else "160", clean], seq)
                        break
            finally:
                finished = False
                with self.lock:
                    if seq == self.play_seq:
                        self.playing = False
                        self.paused = False
                        self._pause_event.set()
                        self.done_seq = seq
                        finished = used is not None
                if on_done:
                    on_done(finished)

        threading.Thread(target=worker, daemon=True).start()
        return seq

    def define(self, word: str) -> dict:
        clean = re.sub(r"[^a-zA-Z'-]", "", (word or "").strip()).lower()
        if not clean or len(clean) > 45:
            return {"ok": False}
        with self.cache_lock:
            if clean in self.define_cache:
                return self.define_cache[clean]
        res = {"ok": False}
        try:
            req = urllib.request.Request(
                f"https://api.dictionaryapi.dev/api/v2/entries/en/{urllib.parse.quote(clean)}",
                headers={"User-Agent": "PDFReader/2.0"},
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, list) and data:
                entry = data[0]
                phonetic = entry.get("phonetic") or next(
                    (p.get("text") for p in entry.get("phonetics", []) if p.get("text")), ""
                )
                pos, defn = "", ""
                for m in entry.get("meanings", []):
                    defs = m.get("definitions", [])
                    if defs and defs[0].get("definition"):
                        pos, defn = m.get("partOfSpeech", ""), defs[0]["definition"]
                        break
                res = {"ok": True, "word": entry.get("word", clean), "phonetic": phonetic, "partOfSpeech": pos, "definition": defn,
                       "example": defs[0].get("example", "") if defn else ""}
        except Exception:
            pass
        with self.cache_lock:
            if len(self.define_cache) > 500:
                self.define_cache.clear()
            if res["ok"]:
                self.define_cache[clean] = res
        return res

    def translate_fa(self, text: str) -> dict:
        clean = re.sub(r"\s+", " ", (text or "").strip())
        if not clean or len(clean) > 650:
            return {"ok": False}
        key = clean.lower()
        with self.cache_lock:
            if key in self.translate_cache:
                return self.translate_cache[key]
        res = {"ok": False}
        try:
            q = urllib.parse.urlencode({"client": "gtx", "sl": "en", "tl": "fa", "dt": "t", "q": clean})
            req = urllib.request.Request(
                f"https://translate.googleapis.com/translate_a/single?{q}",
                headers={"User-Agent": "Mozilla/5.0"},
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, list) and data and isinstance(data[0], list):
                fa = "".join(seg[0] for seg in data[0] if isinstance(seg, list) and seg and seg[0]).strip()
                if fa and fa.lower() != key:
                    res = {"ok": True, "fa": fa}
        except Exception:
            pass
        with self.cache_lock:
            if len(self.translate_cache) > 500:
                self.translate_cache.clear()
            if res["ok"]:
                self.translate_cache[key] = res
        return res

    @staticmethod
    def _post_chat(cfg: dict, system_prompt: str, user_prompt: str, max_tokens: int, timeout: int) -> tuple[str | None, str | None]:
        api_key = (cfg.get("apiKey") or "").strip()
        base_url = (cfg.get("baseUrl") or "").strip().rstrip("/")
        model = (cfg.get("model") or "").strip()
        effort = (cfg.get("reasoningEffort") or "").strip()
        is_local = base_url.startswith(("http://localhost", "http://127.0.0.1"))
        if not base_url or not model or (not api_key and not is_local):
            return None, "no-key"
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if effort:
            payload["reasoning_effort"] = effort
        if effort in ("", "none"):
            payload["temperature"] = 0.3
        url = f"{base_url}/chat/completions"
        headers = {"Content-Type": "application/json", "User-Agent": "PDFReader/2.0"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            content = (raw["choices"][0]["message"]["content"] or "").strip()
            return content, None
        except urllib.error.HTTPError as e:
            if e.code == 401:
                return None, "Invalid API key (401)"
            if e.code in (402, 429):
                return None, f"Rate limit or insufficient credit ({e.code})"
            body = ""
            try:
                body = e.read().decode("utf-8", errors="ignore")[:160].strip()
            except Exception:
                pass
            return None, f"API error {e.code}" + (f": {body}" if body else "")
        except Exception as e:
            return None, f"Connection failed: {e}"

    def ai_explain(self, text: str, cfg: dict) -> dict:
        clean = re.sub(r"\s+", " ", (text or "").strip())[:800]
        if not clean:
            return {"ok": False, "error": "Empty selection"}
        model = (cfg.get("model") or "").strip()
        effort = (cfg.get("reasoningEffort") or "").strip()
        key = f"{model}:{effort}:{clean.lower()}"
        with self.cache_lock:
            if key in self.ai_cache:
                return self.ai_cache[key]
        sys_prompt = (
            "You are a concise English tutor. Explain the given English word, phrase, or sentence clearly for an English learner. "
            "Reply ONLY with valid JSON (no markdown fences): "
            '{"en": "short plain-English explanation/paraphrase (1-2 sentences)", '
            '"fa": "clear natural Persian explanation/meaning (1-2 sentences)", '
            '"note": "optional 1-line grammar/nuance/synonym tip in English, or empty string"}.'
        )
        content, err = self._post_chat(cfg, sys_prompt, clean, 400, 25)
        if err:
            return {"ok": False, "error": err}
        fenced = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE | re.DOTALL).strip()
        res = None
        try:
            p = json.loads(fenced)
            if isinstance(p, dict) and (p.get("en") or p.get("fa")):
                res = {"ok": True, "en": str(p.get("en") or "").strip(), "fa": str(p.get("fa") or "").strip(),
                       "note": str(p.get("note") or "").strip(), "model": model}
        except Exception:
            pass
        if not res:
            res = {"ok": True, "en": fenced or content, "fa": "", "note": "", "model": model}
        with self.cache_lock:
            if len(self.ai_cache) > 200:
                self.ai_cache.clear()
            self.ai_cache[key] = res
        return res

    def ai_review_essay(self, text: str, task: str, target_band: str, cfg: dict) -> dict:
        clean = (text or "").strip()[:4000]
        if not clean:
            return {"ok": False, "error": "Write your text first."}
        task_clean = (task or "").strip()[:500]
        band = str(target_band or "6.5")
        if band not in ("6.0", "6.5", "7.0", "7.5", "8.0"):
            band = "6.5"
        model = (cfg.get("model") or "").strip()
        effort = (cfg.get("reasoningEffort") or "").strip()
        ckey = hashlib.sha256(f"{model}:{effort}:{band}:{task_clean}:{clean}".encode("utf-8")).hexdigest()
        with self.cache_lock:
            if ckey in self.essay_cache:
                return self.essay_cache[ckey]
        sys_prompt = (
            "You are an encouraging, precise English writing tutor helping a Persian-speaking learner. "
            "Review the student's text for grammar, vocabulary, coherence, and task response to reach the Target English Band. "
            "Reply ONLY with valid JSON (no markdown fences): "
            '{"estimatedBand": "e.g. 5.5", "summaryEn": "1-2 sentence overall feedback in English", '
            '"summaryFa": "1-2 sentence overall feedback in natural Persian", '
            '"grammar": [{"wrong": "exact flawed phrase", "fixed": "corrected phrase", "why": "short reason in English"}], '
            '"improvements": ["3-5 concrete tips in English on what to add/change to hit the target band"], '
            '"improvementsFa": ["same 3-5 tips summarized concisely in natural Persian"], '
            '"upgraded": "a realistic upgraded rewrite of the student text at the target band (keep student ideas)"}. '
            "Keep grammar list to at most 8 most impactful fixes."
        )
        up = f"Target English Band: {band}\n" + (f"Task / Question: {task_clean}\n" if task_clean else "") + f"Student text:\n{clean}"
        content, err = self._post_chat(cfg, sys_prompt, up, 1100, 45)
        if err:
            return {"ok": False, "error": err}
        fenced = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE | re.DOTALL).strip()
        res = None
        try:
            p = json.loads(fenced)
            if isinstance(p, dict) and (p.get("summaryEn") or p.get("grammar") or p.get("upgraded")):
                grammar = [
                    {"wrong": str(g.get("wrong") or "").strip(), "fixed": str(g.get("fixed") or "").strip(),
                     "why": str(g.get("why") or "").strip()}
                    for g in (p.get("grammar") or [])[:10] if isinstance(g, dict) and (g.get("wrong") or g.get("fixed"))
                ]
                res = {
                    "ok": True, "estimatedBand": str(p.get("estimatedBand") or "").strip(), "targetBand": band,
                    "summaryEn": str(p.get("summaryEn") or "").strip(), "summaryFa": str(p.get("summaryFa") or "").strip(),
                    "grammar": grammar,
                    "improvements": [str(x).strip() for x in (p.get("improvements") or []) if str(x).strip()][:6],
                    "improvementsFa": [str(x).strip() for x in (p.get("improvementsFa") or []) if str(x).strip()][:6],
                    "upgraded": str(p.get("upgraded") or "").strip(), "model": model,
                }
        except Exception:
            pass
        if not res:
            res = {"ok": True, "estimatedBand": "", "targetBand": band, "summaryEn": fenced or content,
                   "summaryFa": "", "grammar": [], "improvements": [], "improvementsFa": [], "upgraded": "", "model": model}
        with self.cache_lock:
            if len(self.essay_cache) > 80:
                self.essay_cache.clear()
            self.essay_cache[ckey] = res
        return res
