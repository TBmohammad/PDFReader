"""Private, add-only vocabulary connection shared by both readers."""
import json
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CONFIG = Path.home() / ".config/pdfreader/vocab.json"


def _read():
    try:
        data = json.loads(CONFIG.read_text())
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def settings():
    data = _read()
    return {"url": data.get("url", ""), "hasKey": bool(data.get("key"))}


def _credentials(url, key):
    url, key = url.strip(), key.strip()
    target = urllib.parse.urlsplit(url)
    local = target.hostname in ("localhost", "127.0.0.1", "::1")
    if (not target.hostname or target.username is not None or target.fragment
            or target.scheme not in (("http", "https") if local else ("https",))
            or target.port == 0 or re.search(r'[\s\\]', url)):
        raise ValueError("Use the HTTPS API URL from Vocab Settings (HTTP only on localhost).")
    if not key:
        old = _read()
        if url == old.get("url"):
            key = old.get("key", "")
    if not re.fullmatch(r"pdf_[0-9a-f]{64}", key):
        raise ValueError("Enter the Vocab API key for this URL.")
    return {"url": url, "key": key}


def configure(url, key):
    try:
        if not url.strip() and not key.strip():
            CONFIG.unlink(missing_ok=True)
            return ""
        cfg = _credentials(url, key)
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=CONFIG.parent, mode="w", delete=False) as f:
            json.dump(cfg, f)
        os.replace(f.name, CONFIG)
        return ""
    except ValueError as exc:
        return str(exc)
    except OSError:
        return "Could not save Vocab settings. Check the API URL."


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _request(cfg, payload):
    req = urllib.request.Request(cfg["url"], json.dumps(payload).encode(), {
        "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": "PDFReader/2.1", "X-API-Key": cfg["key"],
    })
    try:
        response = urllib.request.build_opener(_NoRedirect()).open(req, timeout=10)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        raw = response.read(16384)
        status = response.status
        retry = response.headers.get("Retry-After", "")
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if status == 403 and b"1010" in raw:
        return False, "Cloudflare blocked PDFReader (403 / 1010)."
    if 300 <= status < 400:
        return False, "The server redirected the request. Copy the final API URL from Vocab."
    if not isinstance(data, dict):
        return False, f"Expected a Vocab API response (HTTP {status}). Check the URL and host."
    if status == 401:
        return False, "Invalid or revoked key. Check your Vocab account."
    if status == 403:
        return False, "Access denied by the server (403). Check host settings."
    if status == 429:
        delay = f" in {retry} seconds" if retry.isdigit() else " shortly"
        return False, "10 words per minute. Retry" + delay + "."
    if payload.get("check_only"):
        if status == 200 and data.get("valid") is True and data.get("ok"):
            if data.get("storage") is False:
                return True, "Key verified. To enable Show, check data/ permissions and PHP OpenSSL."
            return True, "Key verified · " + str(data.get("username", "Vocab"))
        # Version 1 authenticates before rejecting an empty word.
        if status == 400 and data.get("error") == "Please enter the English word or phrase.":
            return True, "Key verified · update Vocab for key management and rate limits."
    else:
        word = payload["word"]
        if status == 409:
            return False, f"“{word}” is already in your vocabulary."
        if status == 200 and data.get("ok") and data.get("word_id"):
            return True, f"Added “{word}” to My Custom Vocabulary."
    return False, f"Unexpected response (HTTP {status}). Check your Vocab API URL."


def check(url, key):
    try:
        cfg = _credentials(url, key)
    except ValueError as exc:
        return {"ok": False, "message": str(exc)}
    try:
        ok, message = _request(cfg, {"check_only": True})
        return {"ok": ok, "message": message}
    except (OSError, ValueError, urllib.error.URLError):
        return {"ok": False, "message": "Cannot reach Vocab. Check your connection and API URL."}


def add(services, text, en="", fa="", note=""):
    cfg = _read()
    if not cfg.get("key"):
        return "Set the Vocab API URL and key in Settings first."
    word = " ".join(text.split()).strip(' .,;:!?()[]"“”')
    if not word or len(word) > 191:
        return "Select a word or phrase of up to 191 characters."
    try:
        entry = services.define(word) if re.fullmatch(r"[a-zA-Z'-]+", word) else {}
        meaning = services.translate_fa(word).get("fa", "")
        definition = "\n".join(filter(None, (entry.get("definition"), en, note)))
        if not (meaning or definition or fa):
            return "No meaning found. Retry or use Explain with AI first."
        payload = dict(word=word, part_of_speech=entry.get("partOfSpeech", ""),
                       fa_meaning=meaning or fa, en_definition=definition,
                       fa_definition=fa if meaning else "", examples=entry.get("example", ""))
        return _request(cfg, payload)[1]
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        pass
    return "Could not add word. Check the Vocab API URL and connection."
