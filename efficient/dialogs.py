"""Native GTK4 dialogs and popovers: Pronunciation/AI popover, floating Comment/Essay window, AI Settings."""

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))
import vocab_client

import html
import re
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from core import VALID_EFFORTS, VALID_TTS_ENGINES


def _copy_clipboard(widget: Gtk.Widget, text: str):
    disp = widget.get_display()
    if disp:
        disp.get_clipboard().set(text)


def _make_label(text: str = "", css: list[str] | None = None, wrap: bool = True, xalign: float = 0.0, selectable: bool = False) -> Gtk.Label:
    lbl = Gtk.Label(label=text)
    lbl.set_wrap(wrap)
    lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    lbl.set_xalign(xalign)
    lbl.set_selectable(selectable)
    if css:
        for c in css:
            lbl.add_css_class(c)
    return lbl


class PronouncePopover(Gtk.Popover):
    """Floating native popover for UK/US pronunciation, dictionary, Persian translation, and on-demand AI."""

    def __init__(self, state, services, get_accent, on_open_settings, on_toast):
        super().__init__()
        self.state = state
        self.services = services
        self.get_accent = get_accent
        self.on_open_settings = on_open_settings
        self.on_toast = on_toast
        self.text = ""
        self.seq = 0
        self.ai_en_text = ""
        self.ai_note_text = ""
        self.ai_fa_text = ""

        self.add_css_class("pronounce-pop")
        self.set_has_arrow(True)
        self.set_autohide(True)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(380)
        scroll.set_min_content_width(300)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        root.set_size_request(330, -1)
        root.set_margin_top(6)
        root.set_margin_bottom(6)
        root.set_margin_start(6)
        root.set_margin_end(6)
        scroll.set_child(root)
        self.set_child(scroll)

        # Header row: word + controls
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        word_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        word_box.set_hexpand(True)
        self.lbl_word = _make_label("", ["pop-word"], wrap=False)
        self.lbl_word.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_word.set_max_width_chars(24)
        self.lbl_phonetic = _make_label("", ["pop-phonetic"], wrap=False)
        self.lbl_phonetic.set_visible(False)
        word_box.append(self.lbl_word)
        word_box.append(self.lbl_phonetic)
        top.append(word_box)

        self.btn_uk = Gtk.Button(label="UK")
        self.btn_uk.add_css_class("accent-pill")
        self.btn_uk.set_tooltip_text("British pronunciation (UK)")
        self.btn_uk.connect("clicked", lambda *_: self.services.speak_async(self.text, "en-GB", False, mode="word", tts_cfg=self.state.get_tts_config()))

        self.btn_us = Gtk.Button(label="US")
        self.btn_us.add_css_class("accent-pill")
        self.btn_us.set_tooltip_text("American pronunciation (US)")
        self.btn_us.connect("clicked", lambda *_: self.services.speak_async(self.text, "en-US", False, mode="word", tts_cfg=self.state.get_tts_config()))

        self.btn_slow = Gtk.Button(label="0.75×")
        self.btn_slow.add_css_class("flat-pill")
        self.btn_slow.set_tooltip_text("Slow pronunciation")
        self.btn_slow.connect("clicked", lambda *_: self.services.speak_async(self.text, self.get_accent(), True, mode="word", tts_cfg=self.state.get_tts_config()))

        btn_copy = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
        btn_copy.add_css_class("flat-pill")
        btn_copy.set_tooltip_text("Copy text")
        btn_copy.connect("clicked", self._on_copy)

        for b in (self.btn_uk, self.btn_us, self.btn_slow, btn_copy):
            b.set_valign(Gtk.Align.CENTER)
            top.append(b)
        root.append(top)

        # English dictionary definition + audio playback
        self._def_raw_text = ""
        self.def_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.lbl_def = _make_label("", ["pop-def"], selectable=True)
        self.lbl_def.set_max_width_chars(44)
        self.lbl_def.set_hexpand(True)
        self.btn_def_listen = Gtk.Button.new_from_icon_name("audio-volume-high-symbolic")
        self.btn_def_listen.add_css_class("mini-pill")
        self.btn_def_listen.set_valign(Gtk.Align.START)
        self.btn_def_listen.set_tooltip_text("Listen to English definition")
        self.btn_def_listen.connect("clicked", self._on_def_listen)
        self.def_row.append(self.lbl_def)
        self.def_row.append(self.btn_def_listen)
        self.def_row.set_visible(False)
        root.append(self.def_row)

        self._pop_font_provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self._pop_font_provider, Gtk.STYLE_PROVIDER_PRIORITY_USER
        )
        self.apply_popover_font_size(self.state.get_prefs().get("popoverFontSize", 13))

        # Persian translation
        self.lbl_fa = _make_label("", ["pop-fa"], xalign=1.0, selectable=True)
        self.lbl_fa.set_direction(Gtk.TextDirection.RTL)
        self.lbl_fa.set_max_width_chars(44)
        self.lbl_fa.set_visible(False)
        root.append(self.lbl_fa)

        self.add_word = Gtk.Button(label="＋ Add to Vocab")
        self.add_word.connect("clicked", self._add_word)
        root.append(self.add_word)

        # AI result card
        self.ai_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.ai_card.add_css_class("ai-card")
        self.ai_card.set_visible(False)
        ai_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.lbl_ai_model = _make_label("AI", ["ai-badge"], wrap=False)
        self.lbl_ai_model.set_hexpand(True)
        ai_head.append(self.lbl_ai_model)

        self.btn_ai_listen = Gtk.Button(label="Listen")
        self.btn_ai_listen.add_css_class("mini-pill")
        self.btn_ai_listen.set_tooltip_text("Listen to English explanation")
        self.btn_ai_listen.connect("clicked", self._on_ai_listen)
        btn_ai_copy = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
        btn_ai_copy.add_css_class("mini-pill")
        btn_ai_copy.set_tooltip_text("Copy explanation")
        btn_ai_copy.connect("clicked", self._on_ai_copy)
        ai_head.append(self.btn_ai_listen)
        ai_head.append(btn_ai_copy)
        self.ai_card.append(ai_head)

        self.lbl_ai_en = _make_label("", ["pop-def"], selectable=True)
        self.lbl_ai_en.set_max_width_chars(44)
        self.lbl_ai_note = _make_label("", ["ai-note"], selectable=True)
        self.lbl_ai_note.set_max_width_chars(44)
        self.lbl_ai_note.set_visible(False)
        self.lbl_ai_fa = _make_label("", ["pop-fa"], xalign=1.0, selectable=True)
        self.lbl_ai_fa.set_direction(Gtk.TextDirection.RTL)
        self.lbl_ai_fa.set_max_width_chars(42)
        self.lbl_ai_fa.set_visible(False)
        for w in (self.lbl_ai_en, self.lbl_ai_note, self.lbl_ai_fa):
            self.ai_card.append(w)
        root.append(self.ai_card)

        # On-demand AI button bar
        self.ai_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_ai = Gtk.Button(label="✦ Explain with AI")
        self.btn_ai.add_css_class("ai-trigger")
        self.btn_ai.connect("clicked", self._on_ai_explain)
        self.lbl_ai_err = _make_label("", ["err-text"], wrap=True)
        self.lbl_ai_err.set_visible(False)
        self.ai_bar.append(self.btn_ai)
        self.ai_bar.append(self.lbl_ai_err)
        root.append(self.ai_bar)

    def _on_copy(self, *_):
        _copy_clipboard(self, self.text)
        self.on_toast("Copied")

    def apply_popover_font_size(self, size):
        try:
            px = max(11, min(26, int(round(float(size)))))
        except Exception:
            px = 13
        css = f".pop-def {{ font-size: {px}px; }} .pop-fa {{ font-size: {px + 0.5:.1f}px; }}"
        self._pop_font_provider.load_from_string(css)

    def _on_def_listen(self, *_):
        if self._def_raw_text:
            self.services.speak_async(self._def_raw_text, self.get_accent(), False, mode="page", tts_cfg=self.state.get_tts_config())

    def _on_ai_listen(self, *_):
        txt = " ".join(x for x in (self.ai_en_text, self.ai_note_text) if x)
        if txt:
            self.services.speak_async(txt, self.get_accent(), False, mode="page", tts_cfg=self.state.get_tts_config())

    def _on_ai_copy(self, *_):
        txt = "\n".join(x for x in (self.ai_en_text, self.ai_note_text, self.ai_fa_text) if x)
        if txt:
            _copy_clipboard(self, txt)
            self.on_toast("Explanation copied")

    def _add_word(self, button):
        args = (self.services, self.text, self.ai_en_text, self.ai_fa_text, self.ai_note_text)
        seq = self.seq
        button.set_sensitive(False)
        button.set_label("Adding…")

        def done(message):
            if seq == self.seq:
                button.set_sensitive(True)
                button.set_label("＋ Add to Vocab")
            self.on_toast(message)
            return False

        def send():
            GLib.idle_add(done, vocab_client.add(*args))

        threading.Thread(target=send, daemon=True).start()

    def show_for(self, text: str, parent_widget: Gtk.Widget, x: float, y: float, auto_speak: bool = False):
        clean = re.sub(r"\s+", " ", (text or "").strip())[:600]
        if not clean:
            return
        self.seq += 1
        seq = self.seq
        self.text = clean
        self.add_word.set_sensitive(True)
        self.add_word.set_label("＋ Add to Vocab")
        self._def_raw_text = ""
        self.def_row.set_visible(False)
        self.ai_en_text = self.ai_note_text = self.ai_fa_text = ""

        self.lbl_word.set_text(clean)
        self.lbl_phonetic.set_visible(False)
        self.lbl_def.set_visible(False)
        self.lbl_fa.set_visible(False)
        self.ai_card.set_visible(False)
        self.ai_bar.set_visible(True)
        self.btn_ai.set_sensitive(True)
        self.btn_ai.set_label("✦ Explain with AI")
        self.lbl_ai_err.set_visible(False)

        if self.get_parent() is not parent_widget:
            if self.get_parent() is not None:
                self.unparent()
            self.set_parent(parent_widget)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self.set_pointing_to(rect)
        self.popup()

        if auto_speak:
            self.services.speak_async(clean, self.get_accent(), False, mode="word", tts_cfg=self.state.get_tts_config())

        stripped = re.sub(r'[.,;:!?()\[\]"]', "", clean)
        if re.match(r"^[a-zA-Z][a-zA-Z'-]{0,40}$", stripped):
            def run_def():
                d = self.services.define(stripped)
                GLib.idle_add(self._apply_def, seq, d)
            threading.Thread(target=run_def, daemon=True).start()

        def run_fa():
            t = self.services.translate_fa(clean)
            GLib.idle_add(self._apply_fa, seq, t)
        threading.Thread(target=run_fa, daemon=True).start()

    def _apply_def(self, seq: int, d: dict):
        if seq != self.seq or not d.get("ok"):
            return False
        if d.get("phonetic"):
            self.lbl_phonetic.set_text(d["phonetic"])
            self.lbl_phonetic.set_visible(True)
        if d.get("definition"):
            self._def_raw_text = d["definition"]
            pos = f"<i>{html.escape(d['partOfSpeech'])}</i>  " if d.get("partOfSpeech") else ""
            self.lbl_def.set_markup(pos + html.escape(d["definition"]))
            self.def_row.set_visible(True)
        return False

    def _apply_fa(self, seq: int, t: dict):
        if seq != self.seq or not t.get("ok") or not t.get("fa"):
            return False
        self.lbl_fa.set_text(t["fa"])
        self.lbl_fa.set_visible(True)
        return False

    def _on_ai_explain(self, *_):
        cfg = self.state.get_ai_config()
        if not cfg.get("isConfigured"):
            self.popdown()
            self.on_open_settings()
            self.on_toast("Please configure your AI provider in Settings first")
            return
        seq = self.seq
        text = self.text
        self.btn_ai.set_sensitive(False)
        self.btn_ai.set_label("Thinking…")
        self.lbl_ai_err.set_visible(False)

        def worker():
            res = self.services.ai_explain(text, cfg)
            GLib.idle_add(self._apply_ai, seq, res)
        threading.Thread(target=worker, daemon=True).start()

    def _apply_ai(self, seq: int, res: dict):
        if seq != self.seq:
            return False
        if not res.get("ok"):
            err = res.get("error") or "AI request failed"
            if err == "no-key":
                self.popdown()
                self.on_open_settings()
            else:
                self.lbl_ai_err.set_text(err)
                self.lbl_ai_err.set_visible(True)
            self.btn_ai.set_sensitive(True)
            self.btn_ai.set_label("✦ Explain with AI")
            return False

        self.ai_en_text = res.get("en") or ""
        self.ai_note_text = res.get("note") or ""
        self.ai_fa_text = res.get("fa") or ""
        self.lbl_ai_model.set_text(f"✦ AI · {res.get('model') or 'AI'}")
        self.lbl_ai_en.set_text(self.ai_en_text)
        self.lbl_ai_en.set_visible(bool(self.ai_en_text))
        self.lbl_ai_note.set_text(self.ai_note_text)
        self.lbl_ai_note.set_visible(bool(self.ai_note_text))
        self.lbl_ai_fa.set_text(self.ai_fa_text)
        self.lbl_ai_fa.set_visible(bool(self.ai_fa_text))
        self.btn_ai_listen.set_visible(bool(self.ai_en_text or self.ai_note_text))
        self.ai_card.set_visible(True)
        self.ai_bar.set_visible(False)
        return False


class CommentWindow(Adw.Window):
    """Floating, non-blocking, draggable & resizable Note / English Essay editor window."""

    def __init__(self, parent: Gtk.Window, state, services, get_accent, on_open_settings, on_save, on_delete, on_toast):
        super().__init__(transient_for=parent, modal=False)
        self.state = state
        self.services = services
        self.get_accent = get_accent
        self.on_open_settings = on_open_settings
        self.on_save = on_save
        self.on_delete = on_delete
        self.on_toast = on_toast
        self.comment: dict | None = None
        self._loading = False
        self._upgraded_text = ""

        self.set_default_size(490, 580)
        self.set_hide_on_close(True)
        self.connect("close-request", self._on_close)

        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        self.title_widget = Adw.WindowTitle(title="Note / Essay", subtitle="0 words")
        hb.set_title_widget(self.title_widget)
        self.lbl_wc = _make_label("0 words", ["wc-pill"], wrap=False)
        hb.pack_start(self.lbl_wc)
        tv.add_top_bar(hb)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        body.set_margin_top(12)
        body.set_margin_bottom(12)
        body.set_margin_start(14)
        body.set_margin_end(14)

        self.entry_task = Gtk.Entry()
        self.entry_task.set_placeholder_text("Optional: paste the essay question / prompt here…")
        self.entry_task.connect("changed", self._on_edited)
        body.append(self.entry_task)

        txt_scroll = Gtk.ScrolledWindow()
        txt_scroll.set_min_content_height(170)
        txt_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        txt_scroll.add_css_class("card-box")
        self.text_view = Gtk.TextView()
        self.text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.text_view.set_top_margin(10)
        self.text_view.set_bottom_margin(10)
        self.text_view.set_left_margin(12)
        self.text_view.set_right_margin(12)
        self.text_buf = self.text_view.get_buffer()
        self.text_buf.connect("changed", self._on_edited)
        txt_scroll.set_child(self.text_view)
        body.append(txt_scroll)

        # AI controls row
        ai_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ai_row.append(_make_label("Target:", ["dim-label"], wrap=False))
        self.bands = ["6.0", "6.5", "7.0", "7.5", "8.0"]
        self.dd_band = Gtk.DropDown.new_from_strings([f"Band {b}" for b in self.bands])
        self.dd_band.set_selected(1)
        self.dd_band.connect("notify::selected", self._on_edited)
        ai_row.append(self.dd_band)

        self.btn_review = Gtk.Button(label="✦ Check & Improve (AI)")
        self.btn_review.add_css_class("ai-trigger")
        self.btn_review.connect("clicked", self._on_review)
        ai_row.append(self.btn_review)
        body.append(ai_row)

        self.lbl_err = _make_label("", ["err-text"])
        self.lbl_err.set_visible(False)
        body.append(self.lbl_err)

        # Review output container
        self.review_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.review_box.add_css_class("ai-card")
        self.review_box.set_visible(False)
        body.append(self.review_box)

        scroll.set_child(body)
        tv.set_content(scroll)

        # Bottom action bar
        foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        foot.set_margin_top(8)
        foot.set_margin_bottom(10)
        foot.set_margin_start(14)
        foot.set_margin_end(14)
        btn_del = Gtk.Button(label="Delete")
        btn_del.add_css_class("destructive-action")
        btn_del.connect("clicked", self._on_delete)
        foot.append(btn_del)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        foot.append(spacer)
        self.lbl_saved = _make_label("Saved", ["dim-label"], wrap=False)
        foot.append(self.lbl_saved)
        btn_done = Gtk.Button(label="Done")
        btn_done.add_css_class("suggested-action")
        btn_done.connect("clicked", lambda *_: self.close())
        foot.append(btn_done)
        tv.add_bottom_bar(foot)
        self.set_content(tv)

    def _get_text(self) -> str:
        s, e = self.text_buf.get_bounds()
        return self.text_buf.get_text(s, e, False)

    def _update_wc(self):
        words = len(self._get_text().split())
        txt = f"{words} word" + ("" if words == 1 else "s")
        self.lbl_wc.set_text(txt)
        if words >= 150:
            self.lbl_wc.add_css_class("good")
        else:
            self.lbl_wc.remove_css_class("good")

    def open_comment(self, comment: dict):
        if self.comment is not None:
            self._flush()
        self._loading = True
        self.comment = comment
        self.title_widget.set_title(f"Note / Essay · Page {comment.get('page', 1)}")
        self.title_widget.set_subtitle("Drag freely to read PDF underneath")
        self.entry_task.set_text(comment.get("task") or "")
        self.text_buf.set_text(comment.get("text") or "")
        band = str(comment.get("targetBand") or "6.5")
        self.dd_band.set_selected(self.bands.index(band) if band in self.bands else 1)
        self.lbl_err.set_visible(False)
        self.btn_review.set_sensitive(True)
        self.btn_review.set_label("✦ Check & Improve (AI)")
        self.lbl_saved.set_text("Saved")
        self._update_wc()
        self._render_review(comment.get("review"))
        self._loading = False
        self.present()
        self.text_view.grab_focus()

    def _on_edited(self, *_):
        if self._loading or self.comment is None:
            return
        self.comment["task"] = self.entry_task.get_text()
        self.comment["text"] = self._get_text()
        self.comment["targetBand"] = self.bands[self.dd_band.get_selected()]
        self._update_wc()
        self.lbl_saved.set_text("Saved")
        self.on_save(self.comment, False)

    def _flush(self):
        if self.comment is None:
            return
        self.comment["task"] = self.entry_task.get_text()
        self.comment["text"] = self._get_text()
        self.comment["targetBand"] = self.bands[self.dd_band.get_selected()]
        self.on_save(self.comment, True)

    def _on_close(self, *_):
        if self.comment is not None:
            c = self.comment
            self._flush()
            if not (c.get("text") or "").strip() and not (c.get("task") or "").strip() and not c.get("review"):
                self.on_delete(c["id"])
            self.comment = None
        return False

    def _on_delete(self, *_):
        if self.comment is not None:
            cid = self.comment["id"]
            self.comment = None
            self.on_delete(cid)
            self.on_toast("Note deleted")
        self.set_visible(False)

    def _on_review(self, *_):
        if self.comment is None:
            return
        text = self._get_text().strip()
        if not text:
            self.on_toast("Write your text first")
            return
        cfg = self.state.get_ai_config()
        if not cfg.get("isConfigured"):
            self.on_open_settings()
            self.on_toast("Please configure your AI provider in Settings first")
            return
        cid = self.comment["id"]
        task = self.entry_task.get_text().strip()
        band = self.bands[self.dd_band.get_selected()]
        self.btn_review.set_sensitive(False)
        self.btn_review.set_label("Reviewing…")
        self.lbl_err.set_visible(False)

        def worker():
            res = self.services.ai_review_essay(text, task, band, cfg)
            GLib.idle_add(self._apply_review, cid, res)
        threading.Thread(target=worker, daemon=True).start()

    def _apply_review(self, cid: str, res: dict):
        self.btn_review.set_sensitive(True)
        self.btn_review.set_label("✦ Check & Improve (AI)")
        if not res.get("ok"):
            err = res.get("error") or "Review failed"
            if err == "no-key":
                self.on_open_settings()
            else:
                self.lbl_err.set_text(err)
                self.lbl_err.set_visible(True)
            return False
        if self.comment and self.comment["id"] == cid:
            self.comment["review"] = res
            self._render_review(res)
            self.on_save(self.comment, True)
        return False

    def _render_review(self, rev: dict | None):
        child = self.review_box.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.review_box.remove(child)
            child = nxt
        if not rev or not rev.get("ok"):
            self.review_box.set_visible(False)
            return

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        est = f"Estimated: {rev['estimatedBand']} → " if rev.get("estimatedBand") else ""
        badge = _make_label(f"{est}Target: Band {rev.get('targetBand', '6.5')}", ["band-badge"], wrap=False)
        mdl = _make_label(f"AI · {rev.get('model') or 'AI'}", ["dim-label"], wrap=False, xalign=1.0)
        mdl.set_hexpand(True)
        top.append(badge)
        top.append(mdl)
        self.review_box.append(top)

        if rev.get("summaryEn"):
            self.review_box.append(_make_label(rev["summaryEn"], ["pop-def"], selectable=True))
        if rev.get("summaryFa"):
            fa = _make_label(rev["summaryFa"], ["pop-fa"], xalign=1.0, selectable=True)
            fa.set_direction(Gtk.TextDirection.RTL)
            self.review_box.append(fa)

        grammar = rev.get("grammar") or []
        if grammar:
            self.review_box.append(Gtk.Separator())
            self.review_box.append(_make_label("GRAMMAR & WORDING FIXES", ["ai-badge"]))
            for g in grammar:
                parts = []
                if g.get("wrong"):
                    parts.append(f'<span foreground="#f87171"><s>{html.escape(g["wrong"])}</s></span>')
                if g.get("fixed"):
                    parts.append(f'<span foreground="#22c55e"><b>{html.escape(g["fixed"])}</b></span>')
                if g.get("why"):
                    parts.append(f'<span alpha="75%">— {html.escape(g["why"])}</span>')
                lbl = _make_label("", ["grammar-row"], selectable=True)
                lbl.set_markup("  ".join(parts))
                self.review_box.append(lbl)

        tips = rev.get("improvements") or []
        tips_fa = rev.get("improvementsFa") or []
        if tips or tips_fa:
            self.review_box.append(Gtk.Separator())
            self.review_box.append(_make_label(f"HOW TO REACH BAND {rev.get('targetBand', '6.5')}", ["ai-badge"]))
            for t in tips:
                self.review_box.append(_make_label(f"• {t}", ["pop-def"], selectable=True))
            for t in tips_fa:
                fa = _make_label(f"• {t}", ["pop-fa"], xalign=1.0, selectable=True)
                fa.set_direction(Gtk.TextDirection.RTL)
                self.review_box.append(fa)

        if rev.get("upgraded"):
            self._upgraded_text = rev["upgraded"]
            self.review_box.append(Gtk.Separator())
            uh = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            ul = _make_label(f"UPGRADED VERSION (BAND {rev.get('targetBand', '6.5')})", ["ai-badge"], wrap=False)
            ul.set_hexpand(True)
            uh.append(ul)
            b_listen = Gtk.Button(label="Listen")
            b_listen.add_css_class("mini-pill")
            b_listen.connect("clicked", lambda *_: self.services.speak_async(self._upgraded_text, self.get_accent(), False, mode="page", tts_cfg=self.state.get_tts_config()))
            b_copy = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
            b_copy.add_css_class("mini-pill")
            b_copy.connect("clicked", lambda *_: (_copy_clipboard(self, self._upgraded_text), self.on_toast("Upgraded version copied")))
            uh.append(b_listen)
            uh.append(b_copy)
            self.review_box.append(uh)
            self.review_box.append(_make_label(self._upgraded_text, ["upgraded-box"], selectable=True))

        self.review_box.set_visible(True)


class AISettingsDialog(Adw.Window):
    """Modal dialog for configuring Voice (TTS) engines and any OpenAI-compatible AI provider."""

    _WORD_ENGINE_OPTS = [
        ("auto", "Auto (Google → Edge → Piper → Offline)"),
        ("google", "Google TTS (online)"),
        ("edge", "Edge Neural TTS (online)"),
        ("piper", "Piper Neural TTS (offline)"),
        ("espeak", "espeak-ng (offline)"),
    ]
    _PAGE_ENGINE_OPTS = [
        ("auto", "Auto (Edge → Piper → Google → Offline)"),
        ("edge", "Edge Neural TTS (online)"),
        ("piper", "Piper Neural TTS (offline)"),
        ("google", "Google TTS (online)"),
        ("espeak", "espeak-ng (offline)"),
    ]

    def __init__(self, parent: Gtk.Window, state, services, on_toast):
        super().__init__(transient_for=parent, modal=True)
        self.state = state
        self.services = services
        self.on_toast = on_toast
        self.set_default_size(460, 620)
        self.set_resizable(True)

        cfg = state.get_ai_config()
        tts_cfg = state.get_tts_config()
        status = services.detect_engines(tts_cfg)

        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        hb.set_title_widget(Adw.WindowTitle(title="Settings", subtitle="Voice, Vocab & AI"))
        tv.add_top_bar(hb)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        body.set_margin_top(14)
        body.set_margin_bottom(14)
        body.set_margin_start(16)
        body.set_margin_end(16)

        # ---- Voice / Read Aloud (TTS) ----
        body.append(_make_label("VOICE / READ ALOUD (TTS)", ["ai-badge"]))

        body.append(_make_label("Word pronunciation engine", ["field-lbl"]))
        word_keys = [k for k, _ in self._WORD_ENGINE_OPTS]
        self.dd_word_eng = Gtk.DropDown.new_from_strings([lbl for _, lbl in self._WORD_ENGINE_OPTS])
        self.dd_word_eng.set_selected(word_keys.index(tts_cfg["wordEngine"]) if tts_cfg["wordEngine"] in word_keys else 0)
        body.append(self.dd_word_eng)

        body.append(_make_label("Page / Book reading engine", ["field-lbl"]))
        page_keys = [k for k, _ in self._PAGE_ENGINE_OPTS]
        self.dd_page_eng = Gtk.DropDown.new_from_strings([lbl for _, lbl in self._PAGE_ENGINE_OPTS])
        self.dd_page_eng.set_selected(page_keys.index(tts_cfg["pageEngine"]) if tts_cfg["pageEngine"] in page_keys else 0)
        body.append(self.dd_page_eng)

        pause_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        pause_lbl = _make_label("Pause between pages (sec)", ["field-lbl"], wrap=False)
        pause_lbl.set_hexpand(True)
        pause_row.append(pause_lbl)
        self.spin_pause = Gtk.SpinButton.new_with_range(0.0, 10.0, 0.5)
        self.spin_pause.set_digits(1)
        self.spin_pause.set_value(tts_cfg["pagePause"])
        pause_row.append(self.spin_pause)
        body.append(pause_row)

        fsize_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        fsize_lbl = _make_label("Translation popup text size (px)", ["field-lbl"], wrap=False)
        fsize_lbl.set_hexpand(True)
        fsize_row.append(fsize_lbl)
        self.spin_pop_font = Gtk.SpinButton.new_with_range(11, 26, 1)
        self.spin_pop_font.set_value(float(state.get_prefs().get("popoverFontSize", 13)))
        fsize_row.append(self.spin_pop_font)
        body.append(fsize_row)

        body.append(_make_label("Piper model (.onnx path, optional)", ["field-lbl"]))
        self.ent_piper = Gtk.Entry(text=tts_cfg["piperModel"])
        self.ent_piper.set_placeholder_text("Auto-detects ~/.local/share/piper/*.onnx")
        body.append(self.ent_piper)

        def _mark(ok: bool) -> str:
            return "✓" if ok else "✗"

        status_txt = (
            f"Google {_mark(status['google'])}  ·  "
            f"edge-tts {_mark(status['edge'])}  ·  "
            f"Piper {_mark(status['piper'])}  ·  "
            f"espeak-ng {_mark(status['espeak'])}"
        )
        body.append(_make_label(status_txt, ["field-lbl"]))
        body.append(_make_label(
            "Optional: pipx install edge-tts  |  piper binary + .onnx model in ~/.local/share/piper/",
            ["dim-label"],
        ))

        sep = Gtk.Separator()
        sep.set_margin_top(6)
        sep.set_margin_bottom(4)
        body.append(sep)

        self.vocab = vocab_client.settings()
        body.append(_make_label("VOCAB · API URL", ["ai-badge"]))
        self.v_url = Gtk.Entry(text=self.vocab["url"], placeholder_text="https://…/api.php?action=reader_add")
        body.append(self.v_url)
        body.append(_make_label("Vocab API key · Clear URL to disconnect", ["field-lbl"]))
        self.v_key = Gtk.PasswordEntry()
        self.v_key.set_property("placeholder-text", "Saved · leave blank to keep" if self.vocab["hasKey"] else "Paste key from Vocab Settings")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.v_key.set_hexpand(True)
        row.append(self.v_key)
        self.v_check = Gtk.Button(label="Check key")
        self.v_check.connect("clicked", self._check_vocab)
        row.append(self.v_check)
        body.append(row)
        self.v_status = _make_label("", ["dim-label"])
        self.v_status.set_max_width_chars(44)
        body.append(self.v_status)
        self.v_seq = 0
        for field in (self.v_url, self.v_key):
            field.connect("changed", self._reset_vocab)

        # ---- AI Settings ----
        body.append(_make_label("AI TUTOR (OPENAI-COMPATIBLE)", ["ai-badge"]))

        body.append(_make_label("API Key", ["field-lbl"]))
        krow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.ent_key = Gtk.PasswordEntry()
        self.ent_key.set_show_peek_icon(True)
        self.ent_key.set_hexpand(True)
        self.ent_key.set_property("placeholder-text", "•••••••• (saved — leave blank to keep)" if cfg["hasApiKey"] else "Enter your API key")
        krow.append(self.ent_key)
        if cfg["hasApiKey"]:
            b_clr = Gtk.Button(label="Clear")
            b_clr.connect("clicked", self._on_clear)
            krow.append(b_clr)
        body.append(krow)
        body.append(_make_label("Saved locally in ~/.config/pdfreader/state.json (chmod 600).", ["dim-label"]))

        body.append(_make_label("Base URL (OpenAI-compatible)", ["field-lbl"]))
        self.ent_url = Gtk.Entry(text=cfg["baseUrl"])
        self.ent_url.set_placeholder_text("e.g. https://api.openai.com/v1 or http://localhost:11434/v1")
        body.append(self.ent_url)

        body.append(_make_label("Model", ["field-lbl"]))
        self.ent_model = Gtk.Entry(text=cfg["model"])
        self.ent_model.set_placeholder_text("Enter any model name supported by your provider")
        body.append(self.ent_model)

        body.append(_make_label("Reasoning Effort (optional)", ["field-lbl"]))
        effort_labels = ["default (omit)" if e == "" else e for e in VALID_EFFORTS]
        self.dd_effort = Gtk.DropDown.new_from_strings(effort_labels)
        self.dd_effort.set_selected(VALID_EFFORTS.index(cfg["reasoningEffort"]) if cfg["reasoningEffort"] in VALID_EFFORTS else 0)
        body.append(self.dd_effort)

        body.append(_make_label("AI is only called when you click Explain or Check & Improve.", ["dim-label"]))

        scroll.set_child(body)
        tv.set_content(scroll)

        foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        foot.set_halign(Gtk.Align.END)
        foot.set_margin_top(8)
        foot.set_margin_bottom(10)
        foot.set_margin_start(16)
        foot.set_margin_end(16)
        b_cancel = Gtk.Button(label="Cancel")
        b_cancel.connect("clicked", lambda *_: self.close())
        b_save = Gtk.Button(label="Save")
        b_save.add_css_class("suggested-action")
        b_save.connect("clicked", self._on_save)
        foot.append(b_cancel)
        foot.append(b_save)
        tv.add_bottom_bar(foot)

        self.set_content(tv)

    def _reset_vocab(self, *_):
        self.v_seq += 1
        self.v_status.set_text("")
        self.v_check.set_sensitive(True)

    def _check_vocab(self, button):
        url, key = self.v_url.get_text(), self.v_key.get_text()
        seq = self.v_seq
        button.set_sensitive(False)
        self.v_status.set_text("Checking…")

        def done(result):
            if seq == self.v_seq:
                button.set_sensitive(True)
                self.v_status.set_text(("✓ " if result["ok"] else "⚠ ") + result["message"])
            return False

        def test():
            GLib.idle_add(done, vocab_client.check(url, key))

        threading.Thread(target=test, daemon=True).start()

    def _on_clear(self, *_):
        self.state.update_ai_config(clear_key=True)
        self.on_toast("API key removed")
        self.close()

    def _on_save(self, *_):
        if self.v_url.get_text() != self.vocab["url"] or self.v_key.get_text():
            error = vocab_client.configure(self.v_url.get_text(), self.v_key.get_text())
            if error:
                self.v_url.grab_focus()
                self.on_toast(error)
                self.v_status.set_text(error)
                return
        word_keys = [k for k, _ in self._WORD_ENGINE_OPTS]
        page_keys = [k for k, _ in self._PAGE_ENGINE_OPTS]
        self.state.update_prefs(popoverFontSize=int(self.spin_pop_font.get_value()))
        parent = self.get_transient_for()
        if parent is not None and hasattr(parent, "popover"):
            parent.popover.apply_popover_font_size(int(self.spin_pop_font.get_value()))
        self.state.update_tts_config(
            word_engine=word_keys[self.dd_word_eng.get_selected()],
            page_engine=page_keys[self.dd_page_eng.get_selected()],
            piper_model=self.ent_piper.get_text(),
            page_pause=self.spin_pause.get_value(),
        )
        self.state.update_ai_config(
            base_url=self.ent_url.get_text(),
            model=self.ent_model.get_text(),
            effort=VALID_EFFORTS[self.dd_effort.get_selected()],
            api_key=self.ent_key.get_text() or None,
        )
        self.on_toast("Settings saved")
        self.close()
