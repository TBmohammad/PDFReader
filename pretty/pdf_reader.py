#!/usr/bin/env python3
"""
PDFReader — Fast, modern, lightweight PDF reader for English learning.
Built with GTK4 + Libadwaita + WebKitGTK 6.0 + locally bundled PDF.js.
"""

import hashlib
import http.server
import json
import mimetypes
import os
import re
import shutil
import signal
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("WebKit", "6.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, WebKit

APP_ID = "dev.local.PDFReader.pretty"
APP_NAME = "PDFReader"
BASE_DIR = Path(__file__).resolve().parent
sys.path.append(str(BASE_DIR.parent))
import vocab_client
WEB_DIR = BASE_DIR / "web"
CONFIG_DIR = Path.home() / ".config" / "pdfreader"
STATE_FILE = CONFIG_DIR / "state.json"
TTS_CACHE_DIR = Path(tempfile.gettempdir()) / "pdfreader-tts"

CONFIG_DIR.mkdir(parents=True, exist_ok=True)
TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)

TTS_DEFAULTS = {
    "wordEngine": "auto",
    "pageEngine": "auto",
    "piperModel": "",
    "pagePause": 1.0,
}
VALID_TTS_ENGINES = ("auto", "google", "edge", "piper", "espeak")

mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("application/wasm", ".wasm")


class StateStore:
    """Thread-safe persistent JSON store for reading positions, recents, and preferences."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.data = self._load()

    def _default(self):
        return {
            "recent": [],
            "files": {},
            "prefs": {
                "theme": "dark",
                "accent": "en-GB",
                "pageFilter": "normal",
                "autoSpeak": False,
            },
            "ai": {
                "baseUrl": "",
                "apiKey": "",
                "model": "",
                "reasoningEffort": "",
            },
            "tts": dict(TTS_DEFAULTS),
        }

    def _load(self):
        if not self.path.exists():
            return self._default()
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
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
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            try:
                os.chmod(tmp, 0o600)
            except Exception:
                pass
            os.replace(tmp, self.path)
        except Exception as e:
            print(f"[state] save error: {e}", file=sys.stderr)

    def get_snapshot(self):
        with self.lock:
            # Clean out non-existent recent files for display
            recents = []
            for item in self.data["recent"]:
                p = item.get("path", "")
                if p and os.path.isfile(p):
                    finfo = self.data["files"].get(p, {})
                    slots = finfo.get("slots", {})
                    recents.append({
                        "path": p,
                        "name": item.get("name") or os.path.basename(p),
                        "lastOpened": item.get("lastOpened", 0),
                        "slots": {k: {"page": v.get("page", 1)} for k, v in slots.items()},
                    })
            ai = self.data.get("ai", {})
            key = (ai.get("apiKey") or "").strip() or os.environ.get("PDFREADER_AI_API_KEY", "").strip() or os.environ.get("OPENAI_API_KEY", "").strip()
            base_url = (ai.get("baseUrl") or "").strip()
            is_local = base_url.startswith(("http://localhost", "http://127.0.0.1"))
            has_key = bool(key or is_local)
            return {
                "recent": recents,
                "prefs": dict(self.data["prefs"]),
                "ai": {
                    "baseUrl": base_url,
                    "model": (ai.get("model") or "").strip(),
                    "reasoningEffort": (ai.get("reasoningEffort") or "").strip(),
                    "hasApiKey": has_key,
                },
                "tts": self._tts_config_unlocked(),
            }

    def _tts_config_unlocked(self) -> dict:
        t = self.data.get("tts", {})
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

    def get_tts_config(self) -> dict:
        with self.lock:
            return self._tts_config_unlocked()

    def update_tts_config(self, cfg: dict):
        with self.lock:
            t = self.data.setdefault("tts", dict(TTS_DEFAULTS))
            if cfg.get("wordEngine") in VALID_TTS_ENGINES:
                t["wordEngine"] = cfg["wordEngine"]
            if cfg.get("pageEngine") in VALID_TTS_ENGINES:
                t["pageEngine"] = cfg["pageEngine"]
            if "piperModel" in cfg and isinstance(cfg["piperModel"], str):
                t["piperModel"] = cfg["piperModel"].strip()
            if "pagePause" in cfg:
                try:
                    t["pagePause"] = max(0.0, min(10.0, float(cfg["pagePause"])))
                except Exception:
                    pass
            self._save_unlocked()

    def get_file_slot(self, path: str, slot: int):
        with self.lock:
            finfo = self.data["files"].get(path, {})
            slots = finfo.get("slots", {})
            s = slots.get(str(slot))
            if s:
                return dict(s)
            # Fallback to slot 1 zoom if opening slot 2 for the first time
            s1 = slots.get("1")
            if s1:
                return {"page": s1.get("page", 1), "zoom": s1.get("zoom", "fit-width"), "scrollRatio": 0}
            return {"page": 1, "zoom": "fit-width", "scrollRatio": 0}

    def update_file_slot(self, path: str, slot: int, page: int, zoom, scroll_ratio: float = 0.0):
        if not path or not os.path.isfile(path):
            return
        with self.lock:
            files = self.data["files"]
            finfo = files.setdefault(path, {"slots": {}})
            finfo["slots"][str(slot)] = {
                "page": max(1, int(page)),
                "zoom": zoom,
                "scrollRatio": float(scroll_ratio or 0.0),
                "updatedAt": int(time.time()),
            }
            self._save_unlocked()

    def touch_recent(self, path: str):
        if not path or not os.path.isfile(path):
            return
        with self.lock:
            recents = [r for r in self.data["recent"] if r.get("path") != path]
            recents.insert(0, {
                "path": path,
                "name": os.path.basename(path),
                "lastOpened": int(time.time()),
            })
            self.data["recent"] = recents[:15]
            self._save_unlocked()

    def remove_recent(self, path: str):
        with self.lock:
            self.data["recent"] = [r for r in self.data["recent"] if r.get("path") != path]
            self._save_unlocked()

    def update_prefs(self, prefs: dict):
        with self.lock:
            for k in ("theme", "accent", "pageFilter", "autoSpeak"):
                if k in prefs:
                    self.data["prefs"][k] = prefs[k]
            if "popoverFontSize" in prefs:
                try:
                    self.data["prefs"]["popoverFontSize"] = max(11, min(26, int(round(float(prefs["popoverFontSize"])))))
                except Exception:
                    pass
            if "textSize" in prefs:
                try:
                    self.data["prefs"]["textSize"] = max(10, min(40, int(round(float(prefs["textSize"])))))
                except Exception:
                    pass
            if "textColor" in prefs and isinstance(prefs["textColor"], str) and re.fullmatch(r"#[0-9a-fA-F]{6}", prefs["textColor"].strip()):
                self.data["prefs"]["textColor"] = prefs["textColor"].strip().lower()
            self._save_unlocked()

    def get_ai_config(self) -> dict:
        with self.lock:
            ai = dict(self.data.get("ai", {}))
        if not (ai.get("apiKey") or "").strip():
            ai["apiKey"] = os.environ.get("PDFREADER_AI_API_KEY", "").strip() or os.environ.get("OPENAI_API_KEY", "").strip()
        return {
            "baseUrl": (ai.get("baseUrl") or "").strip().rstrip("/"),
            "apiKey": (ai.get("apiKey") or "").strip(),
            "model": (ai.get("model") or "").strip(),
            "reasoningEffort": (ai.get("reasoningEffort") or "").strip(),
        }

    def update_ai_config(self, cfg: dict):
        with self.lock:
            ai = self.data.setdefault("ai", {})
            if "baseUrl" in cfg and isinstance(cfg["baseUrl"], str):
                ai["baseUrl"] = cfg["baseUrl"].strip().rstrip("/")
            if "model" in cfg and isinstance(cfg["model"], str):
                ai["model"] = cfg["model"].strip()
            if "reasoningEffort" in cfg and cfg["reasoningEffort"] in ("", "none", "minimal", "low", "medium", "high"):
                ai["reasoningEffort"] = cfg["reasoningEffort"]
            if cfg.get("clearApiKey"):
                ai["apiKey"] = ""
            elif "apiKey" in cfg and isinstance(cfg["apiKey"], str) and cfg["apiKey"].strip():
                ai["apiKey"] = cfg["apiKey"].strip()
            self._save_unlocked()


class FileRegistry:
    """Maps opaque tokens to allowed local PDF paths."""

    def __init__(self):
        self.lock = threading.Lock()
        self.id_to_path: dict[str, str] = {}
        self.path_to_id: dict[str, str] = {}

    def register(self, path: str) -> str:
        abs_path = os.path.abspath(path)
        with self.lock:
            if abs_path in self.path_to_id:
                return self.path_to_id[abs_path]
            fid = hashlib.sha256(abs_path.encode("utf-8")).hexdigest()[:16]
            while fid in self.id_to_path and self.id_to_path[fid] != abs_path:
                fid = uuid.uuid4().hex[:16]
            self.id_to_path[fid] = abs_path
            self.path_to_id[abs_path] = fid
            return fid

    def resolve(self, fid: str) -> str | None:
        with self.lock:
            return self.id_to_path.get(fid)


class TTSEngine:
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
        self.define_lock = threading.Lock()
        self.translate_cache: dict[str, dict] = {}
        self.translate_lock = threading.Lock()
        self.ai_cache: dict[str, dict] = {}
        self.ai_lock = threading.Lock()
        self.essay_cache: dict[str, dict] = {}
        self.essay_lock = threading.Lock()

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

    def get_status(self) -> dict:
        with self.lock:
            return {
                "playing": self.playing,
                "paused": self.paused,
                "seq": self.play_seq,
                "doneSeq": self.done_seq,
                "engine": self.last_engine,
                "fallback": self.last_fallback,
            }

    def _wait_if_paused(self, seq: int) -> bool:
        while not self._pause_event.is_set():
            with self.lock:
                if seq != self.play_seq:
                    return False
            self._pause_event.wait(0.1)
        with self.lock:
            return seq == self.play_seq

    def pause(self) -> bool:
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

    def resume(self) -> bool:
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

    def stop(self):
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
        chunks = []
        # Split gently on sentence boundaries first, then words
        parts = re.split(r"(?<=[.!?;:])\s+", text)
        buf = ""
        for part in parts:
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
                words = part.split()
                for w in words:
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

    def _fetch_google_tts(self, text: str, accent: str, slow: bool) -> Path | None:
        tl = "en-GB" if accent == "en-GB" else "en-US"
        speed = "0.24" if slow else "1"
        key = hashlib.md5(f"{tl}:{speed}:{text}".encode("utf-8")).hexdigest()
        cached = TTS_CACHE_DIR / f"{key}.mp3"
        if cached.exists() and cached.stat().st_size > 200:
            return cached
        params = urllib.parse.urlencode({
            "ie": "UTF-8",
            "client": "tw-ob",
            "tl": tl,
            "ttsspeed": speed,
            "q": text[:200],
        })
        url = f"https://translate.google.com/translate_tts?{params}"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                "Referer": "https://translate.google.com/",
            },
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

    def speak(self, text: str, accent: str = "en-GB", slow: bool = False,
              mode: str = "word", tts_cfg: dict | None = None) -> dict:
        clean = re.sub(r"-\s*\n\s*", "", text or "")
        clean = re.sub(r"\s+", " ", clean).strip()[:12000]
        if not clean:
            return {"ok": False, "error": "empty"}

        cfg = tts_cfg or dict(TTS_DEFAULTS)
        pref = cfg.get("pageEngine" if mode == "page" else "wordEngine", "auto")
        if pref == "auto":
            order = ["edge", "piper", "google", "espeak"] if mode == "page" else ["google", "edge", "piper", "espeak"]
        else:
            fallbacks = ["google", "espeak"] if pref != "google" else ["espeak"]
            order = [pref] + [e for e in fallbacks if e != pref]

        piper_model = self._find_piper_model(cfg.get("piperModel", ""))

        # Check we have at least one usable backend before spawning
        avail = {
            "edge": bool(self._find_edge_cmd() and self.ffplay),
            "piper": bool(self._find_piper_bin() and piper_model and (self.ffplay or self.aplay)),
            "google": bool(self.ffplay),
            "espeak": bool(self.espeak),
        }
        chosen_order = [e for e in order if avail.get(e)]
        if not chosen_order:
            return {"ok": False, "error": "no-audio-backend"}

        self.stop()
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

        def worker():
            used = None
            try:
                for eng in chosen_order:
                    if not is_alive():
                        return
                    if eng == "edge":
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
                    elif eng == "piper":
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
                    elif eng == "google":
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
                    elif eng == "espeak":
                        used = "espeak"
                        mark_used(used)
                        v = "en-gb" if accent == "en-GB" else "en-us"
                        self._play_cmd_sync([self.espeak, "-v", v, "-s", "120" if slow else "160", clean], seq)
                        break
            finally:
                with self.lock:
                    if seq == self.play_seq:
                        self.playing = False
                        self.paused = False
                        self._pause_event.set()
                        self.done_seq = seq

        first_eng = chosen_order[0]
        is_fb_first = (pref != "auto" and first_eng != pref)
        threading.Thread(target=worker, daemon=True).start()
        return {
            "ok": True,
            "seq": seq,
            "engine": first_eng,
            "fallback": is_fb_first,
            "source": "offline" if first_eng in ("piper", "espeak") else "online",
            "accent": accent,
        }

    def define(self, word: str) -> dict:
        clean = re.sub(r"[^a-zA-Z'-]", "", (word or "").strip()).lower()
        if not clean or len(clean) > 45:
            return {"ok": False}
        with self.define_lock:
            if clean in self.define_cache:
                return self.define_cache[clean]
        url = f"https://api.dictionaryapi.dev/api/v2/entries/en/{urllib.parse.quote(clean)}"
        req = urllib.request.Request(url, headers={"User-Agent": "PDFReader/1.0"})
        result = {"ok": False}
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, list) and data:
                entry = data[0]
                phonetic = entry.get("phonetic") or ""
                if not phonetic:
                    for ph in entry.get("phonetics", []):
                        if ph.get("text"):
                            phonetic = ph["text"]
                            break
                part_of_speech = ""
                definition = ""
                for m in entry.get("meanings", []):
                    defs = m.get("definitions", [])
                    if defs and defs[0].get("definition"):
                        part_of_speech = m.get("partOfSpeech", "")
                        definition = defs[0]["definition"]
                        break
                result = {
                    "ok": True,
                    "word": entry.get("word", clean),
                    "phonetic": phonetic,
                    "partOfSpeech": part_of_speech,
                    "definition": definition,
                    "example": defs[0].get("example", "") if definition else "",
                }
        except Exception:
            result = {"ok": False}
        with self.define_lock:
            if len(self.define_cache) > 500:
                self.define_cache.clear()
            if result["ok"]:
                self.define_cache[clean] = result
        return result

    def translate_fa(self, text: str) -> dict:
        clean = re.sub(r"\s+", " ", (text or "").strip())
        if not clean or len(clean) > 650:
            return {"ok": False}
        key = clean.lower()
        with self.translate_lock:
            if key in self.translate_cache:
                return self.translate_cache[key]
        params = urllib.parse.urlencode({
            "client": "gtx",
            "sl": "en",
            "tl": "fa",
            "dt": "t",
            "q": clean,
        })
        url = f"https://translate.googleapis.com/translate_a/single?{params}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        result = {"ok": False}
        try:
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, list) and data and isinstance(data[0], list):
                translated = "".join(seg[0] for seg in data[0] if isinstance(seg, list) and seg and seg[0]).strip()
                if translated and translated.lower() != key:
                    result = {"ok": True, "fa": translated}
        except Exception:
            result = {"ok": False}
        with self.translate_lock:
            if len(self.translate_cache) > 500:
                self.translate_cache.clear()
            if result["ok"]:
                self.translate_cache[key] = result
        return result

    def ai_explain(self, text: str, cfg: dict) -> dict:
        clean = re.sub(r"\s+", " ", (text or "").strip())
        if not clean:
            return {"ok": False, "error": "Empty selection"}
        clean = clean[:800]
        api_key = cfg.get("apiKey", "")
        base_url = (cfg.get("baseUrl") or "").strip()
        model = (cfg.get("model") or "").strip()
        effort = (cfg.get("reasoningEffort") or "").strip()
        is_local = base_url.startswith(("http://localhost", "http://127.0.0.1"))
        if not base_url or not model or (not api_key and not is_local):
            return {"ok": False, "error": "no-key"}

        cache_key = f"{model}:{effort}:{clean.lower()}"
        with self.ai_lock:
            if cache_key in self.ai_cache:
                return self.ai_cache[cache_key]

        payload: dict = {
            "model": model,
            "max_tokens": 400,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a concise English tutor. Explain the given English word, phrase, or sentence clearly for an English learner. "
                        "Reply ONLY with valid JSON (no markdown fences): "
                        '{"en": "short plain-English explanation/paraphrase (1-2 sentences)", '
                        '"fa": "clear natural Persian explanation/meaning (1-2 sentences)", '
                        '"note": "optional 1-line grammar/nuance/synonym tip in English, or empty string"}.'
                    ),
                },
                {"role": "user", "content": clean},
            ],
        }
        if effort:
            payload["reasoning_effort"] = effort
        if effort in ("", "none"):
            payload["temperature"] = 0.3

        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json", "User-Agent": "PDFReader/1.0"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 401:
                return {"ok": False, "error": "Invalid API key (401)"}
            if e.code in (402, 429):
                return {"ok": False, "error": f"Rate limit or insufficient credit ({e.code})"}
            try:
                err_body = e.read().decode("utf-8", errors="ignore")[:180]
            except Exception:
                err_body = ""
            return {"ok": False, "error": f"API error {e.code}: {err_body}".strip()}
        except Exception as e:
            return {"ok": False, "error": f"Connection failed: {e}"}

        try:
            content = (raw["choices"][0]["message"]["content"] or "").strip()
        except Exception:
            return {"ok": False, "error": "Unexpected API response"}

        # Strip optional markdown code fences
        fenced = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE | re.DOTALL).strip()
        result = None
        try:
            parsed = json.loads(fenced)
            if isinstance(parsed, dict) and (parsed.get("en") or parsed.get("fa")):
                result = {
                    "ok": True,
                    "en": str(parsed.get("en") or "").strip(),
                    "fa": str(parsed.get("fa") or "").strip(),
                    "note": str(parsed.get("note") or "").strip(),
                    "model": model,
                }
        except Exception:
            pass

        if not result:
            result = {"ok": True, "en": fenced or content, "fa": "", "note": "", "model": model}

        with self.ai_lock:
            if len(self.ai_cache) > 200:
                self.ai_cache.clear()
            self.ai_cache[cache_key] = result
        return result

    def ai_review_essay(self, text: str, task: str, target_band: str, cfg: dict) -> dict:
        clean = (text or "").strip()
        if not clean:
            return {"ok": False, "error": "Write your text or essay first."}
        clean = clean[:4000]
        task_clean = (task or "").strip()[:500]
        band = str(target_band or "6.5").strip()
        if band not in ("6.0", "6.5", "7.0", "7.5", "8.0"):
            band = "6.5"

        api_key = cfg.get("apiKey", "")
        base_url = (cfg.get("baseUrl") or "").strip()
        model = (cfg.get("model") or "").strip()
        effort = (cfg.get("reasoningEffort") or "").strip()
        is_local = base_url.startswith(("http://localhost", "http://127.0.0.1"))
        if not base_url or not model or (not api_key and not is_local):
            return {"ok": False, "error": "no-key"}

        cache_key = hashlib.sha256(f"{model}:{effort}:{band}:{task_clean}:{clean}".encode("utf-8")).hexdigest()
        with self.essay_lock:
            if cache_key in self.essay_cache:
                return self.essay_cache[cache_key]

        user_prompt = f"Target English Band: {band}\n"
        if task_clean:
            user_prompt += f"Task / Question: {task_clean}\n"
        user_prompt += f"Student text:\n{clean}"

        payload: dict = {
            "model": model,
            "max_tokens": 1100,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are an encouraging, precise English writing tutor helping a Persian-speaking learner. "
                        "Review the student's text (short answer, note, or essay) for grammar, vocabulary, coherence, and task response, "
                        "focusing on practical steps to reach the Target English Band. "
                        "Reply ONLY with valid JSON (no markdown fences): "
                        '{"estimatedBand": "e.g. 5.5", '
                        '"summaryEn": "1-2 sentence overall feedback in English", '
                        '"summaryFa": "1-2 sentence overall feedback in natural Persian", '
                        '"grammar": [{"wrong": "exact flawed phrase", "fixed": "corrected phrase", "why": "short reason in English"}], '
                        '"improvements": ["3-5 concrete, actionable tips in English on what to add/change to hit the target band"], '
                        '"improvementsFa": ["same 3-5 tips summarized concisely in natural Persian"], '
                        '"upgraded": "a realistic upgraded rewrite of the student text at the target band (keep the student ideas)"}. '
                        "Keep grammar list to at most 8 most impactful fixes."
                    ),
                },
                {"role": "user", "content": user_prompt},
            ],
        }
        if effort:
            payload["reasoning_effort"] = effort
        if effort in ("", "none"):
            payload["temperature"] = 0.3

        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json", "User-Agent": "PDFReader/1.0"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 401:
                return {"ok": False, "error": "Invalid API key (401)"}
            if e.code in (402, 429):
                return {"ok": False, "error": f"Rate limit or insufficient credit ({e.code})"}
            try:
                err_body = e.read().decode("utf-8", errors="ignore")[:180]
            except Exception:
                err_body = ""
            return {"ok": False, "error": f"API error {e.code}: {err_body}".strip()}
        except Exception as e:
            return {"ok": False, "error": f"Connection failed: {e}"}

        try:
            content = (raw["choices"][0]["message"]["content"] or "").strip()
        except Exception:
            return {"ok": False, "error": "Unexpected API response"}

        fenced = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE | re.DOTALL).strip()
        result = None
        try:
            parsed = json.loads(fenced)
            if isinstance(parsed, dict) and (parsed.get("summaryEn") or parsed.get("grammar") or parsed.get("upgraded")):
                grammar = []
                for g in (parsed.get("grammar") or [])[:10]:
                    if isinstance(g, dict) and (g.get("wrong") or g.get("fixed")):
                        grammar.append({
                            "wrong": str(g.get("wrong") or "").strip(),
                            "fixed": str(g.get("fixed") or "").strip(),
                            "why": str(g.get("why") or "").strip(),
                        })
                result = {
                    "ok": True,
                    "estimatedBand": str(parsed.get("estimatedBand") or "").strip(),
                    "targetBand": band,
                    "summaryEn": str(parsed.get("summaryEn") or "").strip(),
                    "summaryFa": str(parsed.get("summaryFa") or "").strip(),
                    "grammar": grammar,
                    "improvements": [str(x).strip() for x in (parsed.get("improvements") or []) if str(x).strip()][:6],
                    "improvementsFa": [str(x).strip() for x in (parsed.get("improvementsFa") or []) if str(x).strip()][:6],
                    "upgraded": str(parsed.get("upgraded") or "").strip(),
                    "model": model,
                }
        except Exception:
            pass

        if not result:
            result = {
                "ok": True,
                "estimatedBand": "",
                "targetBand": band,
                "summaryEn": fenced or content,
                "summaryFa": "",
                "grammar": [],
                "improvements": [],
                "improvementsFa": [],
                "upgraded": "",
                "model": model,
            }

        with self.essay_lock:
            if len(self.essay_cache) > 80:
                self.essay_cache.clear()
            self.essay_cache[cache_key] = result
        return result


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_handler(app_ref, state: StateStore, registry: FileRegistry, tts: TTSEngine):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            # Quiet local server logs
            pass

        def _send_json(self, obj, status=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except BrokenPipeError:
                pass

        def _read_json(self):
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 1024 * 1024))
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def _serve_static(self, rel_path: str):
            if rel_path in ("", "/"):
                rel_path = "index.html"
            rel_path = rel_path.lstrip("/")
            full = (WEB_DIR / rel_path).resolve()
            try:
                full.relative_to(WEB_DIR.resolve())
            except ValueError:
                self.send_error(403)
                return
            if not full.is_file():
                self.send_error(404)
                return
            ctype, _ = mimetypes.guess_type(str(full))
            if not ctype:
                ctype = "application/octet-stream"
            data = full.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            if rel_path.startswith("vendor/"):
                self.send_header("Cache-Control", "public, max-age=86400, immutable")
            else:
                self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                self.wfile.write(data)
            except BrokenPipeError:
                pass

        def _serve_pdf(self, fid: str, head_only: bool = False):
            path = registry.resolve(fid)
            if not path or not os.path.isfile(path) or Path(path).resolve().is_relative_to(CONFIG_DIR.resolve()):
                self.send_error(404)
                return
            size = os.path.getsize(path)
            range_header = self.headers.get("Range")
            start = 0
            end = size - 1
            status = 200

            if range_header:
                m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
                if m:
                    if m.group(1):
                        start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                    if start > end or start >= size:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    status = 206

            length = end - start + 1
            self.send_response(status)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()

            if head_only:
                return

            try:
                with open(path, "rb") as f:
                    f.seek(start)
                    remaining = length
                    chunk_size = 256 * 1024
                    while remaining > 0:
                        chunk = f.read(min(chunk_size, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_HEAD(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path.startswith("/api/pdf/"):
                fid = parsed.path[len("/api/pdf/"):]
                self._serve_pdf(fid, head_only=True)
            else:
                self.send_error(404)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            p = parsed.path

            if p == "/api/init":
                snap = state.get_snapshot()
                snap["vocab"] = vocab_client.settings()
                snap["ttsStatus"] = tts.detect_engines(snap.get("tts"))
                self._send_json(snap)
            elif p.startswith("/api/pdf/"):
                fid = p[len("/api/pdf/"):]
                self._serve_pdf(fid, head_only=False)
            elif p == "/api/file-info":
                path = qs.get("path", [""])[0]
                slot = int(qs.get("slot", ["1"])[0] or 1)
                if not path or not os.path.isfile(path) or Path(path).resolve().is_relative_to(CONFIG_DIR.resolve()):
                    self._send_json({"ok": False, "error": "not-found"}, 404)
                    return
                fid = registry.register(path)
                state.touch_recent(path)
                slot_state = state.get_file_slot(path, slot)
                self._send_json({
                    "ok": True,
                    "id": fid,
                    "path": os.path.abspath(path),
                    "name": os.path.basename(path),
                    "slot": slot,
                    "state": slot_state,
                    "url": f"/api/pdf/{fid}",
                })
            elif p == "/api/tts":
                text = qs.get("text", [""])[0]
                accent = qs.get("accent", ["en-GB"])[0]
                slow = qs.get("slow", ["0"])[0] in ("1", "true", "yes")
                mode = qs.get("mode", ["word"])[0]
                res = tts.speak(text, accent=accent, slow=slow, mode=mode, tts_cfg=state.get_tts_config())
                self._send_json(res)
            elif p == "/api/tts/status":
                self._send_json(tts.get_status())
            elif p == "/api/define":
                word = qs.get("word", [""])[0]
                res = tts.define(word)
                self._send_json(res)
            elif p == "/api/translate":
                text = qs.get("text", [""])[0]
                res = tts.translate_fa(text)
                self._send_json(res)
            elif p == "/api/comments":
                path = qs.get("path", [""])[0]
                items = []
                cfile = CONFIG_DIR / "comments.json"
                if path and cfile.is_file():
                    with state.lock:
                        try:
                            all_c = json.loads(cfile.read_text(encoding="utf-8"))
                            items = all_c.get(os.path.abspath(path), [])
                        except Exception:
                            items = []
                self._send_json({"ok": True, "comments": items})
            elif p == "/api/texts":
                path = qs.get("path", [""])[0]
                items = []
                tfile = CONFIG_DIR / "texts.json"
                if path and tfile.is_file():
                    with state.lock:
                        try:
                            all_t = json.loads(tfile.read_text(encoding="utf-8"))
                            items = all_t.get(os.path.abspath(path), [])
                        except Exception:
                            items = []
                self._send_json({"ok": True, "texts": items})
            else:
                self._serve_static(p)

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            p = parsed.path
            body = self._read_json()

            if p in ("/api/vocab-config", "/api/vocab-add", "/api/vocab-check"):
                host = f"127.0.0.1:{self.server.server_port}"
                if self.headers.get("Host") != host or self.headers.get("Origin") != "http://" + host:
                    return self._send_json({"ok": False}, 403)
                if p == "/api/vocab-check":
                    self._send_json(vocab_client.check(body.get("url", ""), body.get("key", "")))
                elif p == "/api/vocab-config":
                    error = vocab_client.configure(body.get("url", ""), body.get("key", ""))
                    self._send_json({"error": error, "vocab": vocab_client.settings()})
                else:
                    message = vocab_client.add(tts, body.get("text", ""), body.get("en", ""),
                                               body.get("fa", ""), body.get("note", ""))
                    self._send_json({"message": message})
            elif p == "/api/state":
                path = body.get("path", "")
                slot = int(body.get("slot", 1) or 1)
                page = int(body.get("page", 1) or 1)
                zoom = body.get("zoom", "fit-width")
                scroll_ratio = float(body.get("scrollRatio", 0.0) or 0.0)
                state.update_file_slot(path, slot, page, zoom, scroll_ratio)
                self._send_json({"ok": True})
            elif p == "/api/prefs":
                state.update_prefs(body)
                self._send_json({"ok": True})
            elif p == "/api/ai-config":
                state.update_ai_config(body)
                self._send_json({"ok": True, "ai": state.get_snapshot()["ai"]})
            elif p == "/api/ai-explain":
                text = body.get("text", "")
                res = tts.ai_explain(text, state.get_ai_config())
                self._send_json(res)
            elif p == "/api/ai-review-essay":
                res = tts.ai_review_essay(
                    body.get("text", ""),
                    body.get("task", ""),
                    body.get("targetBand", "6.5"),
                    state.get_ai_config(),
                )
                self._send_json(res)
            elif p == "/api/comments":
                path = body.get("path", "")
                comments = body.get("comments", [])
                if path and os.path.isfile(path) and isinstance(comments, list):
                    cfile = CONFIG_DIR / "comments.json"
                    with state.lock:
                        all_c = {}
                        if cfile.is_file():
                            try:
                                all_c = json.loads(cfile.read_text(encoding="utf-8"))
                            except Exception:
                                all_c = {}
                        all_c[os.path.abspath(path)] = comments[:300]
                        tmp = cfile.with_suffix(".tmp")
                        tmp.write_text(json.dumps(all_c, ensure_ascii=False), encoding="utf-8")
                        os.replace(tmp, cfile)
                self._send_json({"ok": True})
            elif p == "/api/texts":
                path = body.get("path", "")
                texts = body.get("texts", [])
                if path and os.path.isfile(path) and isinstance(texts, list):
                    tfile = CONFIG_DIR / "texts.json"
                    with state.lock:
                        all_t = {}
                        if tfile.is_file():
                            try:
                                all_t = json.loads(tfile.read_text(encoding="utf-8"))
                            except Exception:
                                all_t = {}
                        all_t[os.path.abspath(path)] = texts[:500]
                        tmp = tfile.with_suffix(".tmp")
                        tmp.write_text(json.dumps(all_t, ensure_ascii=False), encoding="utf-8")
                        os.replace(tmp, tfile)
                self._send_json({"ok": True})
            elif p == "/api/recent/remove":
                path = body.get("path", "")
                state.remove_recent(path)
                self._send_json(state.get_snapshot())
            elif p == "/api/tts":
                text = body.get("text", "")
                accent = body.get("accent", "en-GB")
                slow = bool(body.get("slow", False))
                mode = body.get("mode", "word")
                res = tts.speak(text, accent=accent, slow=slow, mode=mode, tts_cfg=state.get_tts_config())
                self._send_json(res)
            elif p == "/api/tts-config":
                state.update_tts_config(body)
                tcfg = state.get_tts_config()
                self._send_json({"ok": True, "tts": tcfg, "ttsStatus": tts.detect_engines(tcfg)})
            elif p == "/api/tts/pause":
                ok = tts.pause()
                self._send_json({"ok": ok, "paused": tts.paused})
            elif p == "/api/tts/resume":
                ok = tts.resume()
                self._send_json({"ok": ok, "paused": tts.paused})
            elif p == "/api/tts/stop":
                tts.stop()
                self._send_json({"ok": True})
            else:
                self._send_json({"ok": False}, 404)

    return Handler


class ReaderWindow(Adw.ApplicationWindow):
    """Native GTK4/Libadwaita window hosting a WebKitGTK 6.0 PDF reader view."""

    def __init__(self, app: "PDFReaderApp", slot: int = 1, initial_file: str | None = None):
        super().__init__(application=app)
        self.app_ref = app
        self.slot = slot
        self.current_file = os.path.abspath(initial_file) if initial_file else None

        self.set_title(APP_NAME)
        self.set_default_size(1160, 860)

        # WebKit UserContentManager for JS -> Python actions
        ucm = WebKit.UserContentManager()
        ucm.register_script_message_handler("pdfreader")
        ucm.connect("script-message-received::pdfreader", self._on_js_message)

        self.webview = WebKit.WebView(
            web_context=app.web_context,
            network_session=app.network_session,
            user_content_manager=ucm,
        )
        settings = self.webview.get_settings()
        settings.set_enable_javascript(True)
        settings.set_enable_developer_extras(False)
        settings.set_enable_smooth_scrolling(True)
        settings.set_enable_page_cache(False)
        settings.set_enable_webgl(False)
        settings.set_enable_webaudio(False)
        settings.set_enable_media(False)
        settings.set_enable_site_specific_quirks(False)
        settings.set_hardware_acceleration_policy(WebKit.HardwareAccelerationPolicy.ALWAYS)
        self.webview.set_hexpand(True)
        self.webview.set_vexpand(True)

        # Dark background while loading to avoid white flash
        rgba = Gdk.RGBA()
        rgba.parse("#0f1115")
        self.webview.set_background_color(rgba)

        # Drag and drop PDF files onto window
        drop_target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop_target.connect("drop", self._on_drop)
        self.add_controller(drop_target)

        # Native sleek Libadwaita header bar (allows dragging between monitors & window controls)
        self.header_title = Adw.WindowTitle(title=APP_NAME, subtitle=f"Window {self.slot}" if self.slot > 1 else "")
        header = Adw.HeaderBar()
        header.set_title_widget(self.header_title)
        header.add_css_class("flat")

        # Quick open & new-window buttons right in header for instant access
        btn_open = Gtk.Button.new_from_icon_name("document-open-symbolic")
        btn_open.set_tooltip_text("Open PDF (Ctrl+O)")
        btn_open.connect("clicked", lambda *_: self._show_open_dialog())
        header.pack_start(btn_open)

        btn_dup = Gtk.Button.new_from_icon_name("window-new-symbolic")
        btn_dup.set_tooltip_text("Open same PDF in new window (Ctrl+Shift+N)")
        btn_dup.connect("clicked", lambda *_: self.app_ref.open_window(path=self.current_file))
        header.pack_end(btn_dup)

        self.toolbar_view = Adw.ToolbarView()
        self.toolbar_view.add_top_bar(header)
        self.toolbar_view.set_content(self.webview)
        self.set_content(self.toolbar_view)

        self.connect("notify::fullscreened", self._on_fullscreen_changed)

        self.connect("close-request", self._on_close_request)

        # Build URL
        params = {"slot": str(self.slot)}
        if self.current_file and os.path.isfile(self.current_file):
            params["file"] = self.current_file
        url = f"http://127.0.0.1:{app.port}/?{urllib.parse.urlencode(params)}"
        self.webview.load_uri(url)

    def _on_drop(self, target, value, x, y):
        try:
            files = value.get_files()
            for gfile in files:
                p = gfile.get_path()
                if p and p.lower().endswith(".pdf") and os.path.isfile(p):
                    self.open_pdf(p)
                    return True
        except Exception:
            pass
        return False

    def open_pdf(self, path: str):
        abs_path = os.path.abspath(path)
        self.current_file = abs_path
        payload = json.dumps({"path": abs_path, "slot": self.slot})
        self.webview.evaluate_javascript(f"window.__pdfReaderOpenFile && window.__pdfReaderOpenFile({payload});", -1, None, None, None, None, None)

    def _on_js_message(self, ucm, js_result):
        try:
            raw = js_result.to_string()
            msg = json.loads(raw)
        except Exception:
            return
        action = msg.get("action")
        if action == "open_dialog":
            self._show_open_dialog()
        elif action == "open_url":
            url = msg.get("url", "")
            if isinstance(url, str) and (url.startswith("https://") or url.startswith("http://")):
                try:
                    Gio.AppInfo.launch_default_for_uri(url, None)
                except Exception:
                    pass
        elif action == "new_window":
            path = msg.get("path") or self.current_file
            self.app_ref.open_window(path=path)
        elif action == "open_dual":
            path = msg.get("path")
            if path and os.path.isfile(path):
                self.open_pdf(path)
                self.app_ref.open_window(path=path, force_slot=2)
        elif action == "set_title":
            title = msg.get("title") or APP_NAME
            subtitle = msg.get("subtitle") or ""
            self.set_title(title)
            self.header_title.set_title(title)
            self.header_title.set_subtitle(subtitle)
            if msg.get("path"):
                self.current_file = msg.get("path")
        elif action == "set_theme":
            theme = msg.get("theme", "dark")
            sm = Adw.StyleManager.get_default()
            if theme == "light":
                sm.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
                bg = "#e9ecf2"
            else:
                sm.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
                bg = "#0b0d12"
            for win in self.app_ref.get_windows():
                if isinstance(win, ReaderWindow):
                    rgba = Gdk.RGBA()
                    if rgba.parse(bg):
                        win.webview.set_background_color(rgba)
        elif action == "toggle_fullscreen":
            if self.is_fullscreen():
                self.unfullscreen()
            else:
                self.fullscreen()

    def _show_open_dialog(self):
        dialog = Gtk.FileDialog()
        dialog.set_title("Open PDF")
        ff = Gtk.FileFilter()
        ff.set_name("PDF Documents")
        ff.add_mime_type("application/pdf")
        ff.add_pattern("*.pdf")
        ff.add_pattern("*.PDF")
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(ff)
        dialog.set_filters(store)

        if self.current_file:
            folder = Gio.File.new_for_path(os.path.dirname(self.current_file))
            dialog.set_initial_folder(folder)

        def on_response(dlg, res):
            try:
                gfile = dlg.open_finish(res)
                if gfile:
                    p = gfile.get_path()
                    if p:
                        self.open_pdf(p)
            except GLib.Error:
                pass

        dialog.open(self, None, on_response)

    def _on_fullscreen_changed(self, win, pspec):
        fs = self.is_fullscreen()
        self.toolbar_view.set_reveal_top_bars(not fs)
        self.webview.evaluate_javascript(
            f"window.__pdfReaderFullscreenChanged && window.__pdfReaderFullscreenChanged({'true' if fs else 'false'});",
            -1, None, None, None, None, None,
        )

    def _on_close_request(self, win):
        self.app_ref.tts.stop()
        # Allow immediate close (annotations are intentionally temporary)
        return False


class PDFReaderApp(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
        )
        self.state = StateStore(STATE_FILE)
        self.registry = FileRegistry()
        self.tts = TTSEngine()
        self.server: ThreadingHTTPServer | None = None
        self.port: int = 0
        self.connect("startup", self._on_startup)
        self.connect("activate", self._on_activate)
        self.connect("command-line", self._on_command_line)
        self.connect("shutdown", self._on_shutdown)

    def _start_server(self):
        handler_cls = make_handler(self, self.state, self.registry, self.tts)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.port = self.server.server_address[1]
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()

    def _on_startup(self, app):
        self._start_server()
        # Shared lightweight WebKit context optimized for document viewing (low RAM)
        self.web_context = WebKit.WebContext.get_default()
        self.web_context.set_cache_model(WebKit.CacheModel.DOCUMENT_VIEWER)
        self.network_session = WebKit.NetworkSession.new_ephemeral()
        # Apply Libadwaita dark/light scheme (FORCE so native WebKitGTK widgets match)
        sm = Adw.StyleManager.get_default()
        theme = self.state.data.get("prefs", {}).get("theme", "dark")
        if theme == "dark":
            sm.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        else:
            sm.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)

    def _next_slot_for(self, path: str | None) -> int:
        used = set()
        for win in self.get_windows():
            if isinstance(win, ReaderWindow):
                if path and win.current_file == os.path.abspath(path):
                    used.add(win.slot)
                elif not path:
                    used.add(win.slot)
        slot = 1
        while slot in used:
            slot += 1
        return slot

    def open_window(self, path: str | None = None, force_slot: int | None = None):
        abs_path = os.path.abspath(path) if path and os.path.isfile(path) else None
        slot = force_slot if force_slot is not None else self._next_slot_for(abs_path)
        win = ReaderWindow(self, slot=slot, initial_file=abs_path)
        win.present()
        return win

    def _on_activate(self, app):
        if not self.get_windows():
            self.open_window()
        else:
            self.get_windows()[0].present()

    def _on_command_line(self, app, command_line):
        args = command_line.get_arguments()[1:]
        dual = False
        files = []
        for a in args:
            if a in ("--dual", "-d"):
                dual = True
            elif a.startswith("-"):
                continue
            else:
                p = os.path.expanduser(a)
                if not os.path.isabs(p):
                    p = os.path.join(command_line.get_cwd(), p)
                if os.path.isfile(p):
                    files.append(os.path.abspath(p))

        if files:
            for f in files:
                self.open_window(path=f, force_slot=1 if dual else None)
                if dual:
                    self.open_window(path=f, force_slot=2)
        else:
            self.open_window()
        return 0

    def _on_shutdown(self, app):
        self.tts.stop()
        if self.server:
            try:
                self.server.shutdown()
            except Exception:
                pass


def main():
    app = PDFReaderApp()
    sys.exit(app.run(sys.argv))


if __name__ == "__main__":
    main()
