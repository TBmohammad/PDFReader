#!/usr/bin/env python3
"""
PDFReader — 100% Native GTK4 + Libadwaita + Poppler + Cairo PDF reader for English.
Ultra-fast, ~40-60 MB RAM, zero WebKit/Electron, zero external PDF.js.
"""

import os
import re
import sys
import time
import uuid
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Poppler", "0.18")
gi.require_version("Pango", "1.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango, Poppler

from core import APP_ID, APP_NAME, BASE_DIR, Services, StateStore
from dialogs import AISettingsDialog, CommentWindow, PronouncePopover
from ink import HIGHLIGHT_COLORS, PEN_COLORS
from pdf_view import PDFViewer, ThumbWidget

FILTERS = ("normal", "warm", "dark")
FILTER_LABELS = {"normal": "Normal", "warm": "Warm (reading)", "dark": "Dark (night)"}

DARK_TOKENS = """
@define-color accent_bg_color #6366f1;
@define-color accent_color #818cf8;
@define-color accent_fg_color #ffffff;
@define-color window_bg_color #0b0d12;
@define-color window_fg_color #f1f4f9;
@define-color view_bg_color #13161e;
@define-color view_fg_color #f1f4f9;
@define-color headerbar_bg_color #13161e;
@define-color headerbar_fg_color #f1f4f9;
@define-color headerbar_border_color rgba(255, 255, 255, 0.07);
@define-color card_bg_color #13161e;
@define-color card_fg_color #f1f4f9;
@define-color dialog_bg_color #13161e;
@define-color dialog_fg_color #f1f4f9;
@define-color popover_bg_color #161a24;
@define-color popover_fg_color #f1f4f9;
@define-color pr_elev2 #1b202b;
@define-color pr_elev3 #232938;
@define-color pr_muted #94a0b8;
@define-color pr_border rgba(255, 255, 255, 0.085);
@define-color pr_border_strong rgba(255, 255, 255, 0.16);
@define-color pr_highlight rgba(255, 255, 255, 0.06);
"""

LIGHT_TOKENS = """
@define-color accent_bg_color #4f46e5;
@define-color accent_color #4f46e5;
@define-color accent_fg_color #ffffff;
@define-color window_bg_color #e9ecf2;
@define-color window_fg_color #0f172a;
@define-color view_bg_color #ffffff;
@define-color view_fg_color #0f172a;
@define-color headerbar_bg_color #ffffff;
@define-color headerbar_fg_color #0f172a;
@define-color headerbar_border_color rgba(15, 23, 42, 0.08);
@define-color card_bg_color #ffffff;
@define-color card_fg_color #0f172a;
@define-color dialog_bg_color #ffffff;
@define-color dialog_fg_color #0f172a;
@define-color popover_bg_color #ffffff;
@define-color popover_fg_color #0f172a;
@define-color pr_elev2 #f1f3f8;
@define-color pr_elev3 #e6e9f2;
@define-color pr_muted #64748b;
@define-color pr_border rgba(15, 23, 42, 0.09);
@define-color pr_border_strong rgba(15, 23, 42, 0.18);
@define-color pr_highlight rgba(255, 255, 255, 0.9);
"""

APP_CSS = """
window, .background {
  background-color: @window_bg_color;
  color: @window_fg_color;
  font-family: "Inter", "Vazirmatn", "Cantarell", "Ubuntu", sans-serif;
}
headerbar {
  background-color: @headerbar_bg_color;
  border-bottom: 1px solid @pr_border;
  min-height: 40px;
  padding: 0 8px;
  box-shadow: none;
}
.dim-label {
  color: @pr_muted;
  opacity: 1;
}
.viewer-bg {
  background-color: @window_bg_color;
}
.welcome-bg {
  background-color: @window_bg_color;
  background-image:
    radial-gradient(ellipse 620px 360px at 50% 18%, rgba(99, 102, 241, 0.14), transparent 70%),
    radial-gradient(ellipse 460px 280px at 78% 74%, rgba(6, 182, 212, 0.09), transparent 70%);
}
.reader-toolbar {
  padding: 6px 14px;
  min-height: 48px;
  border-bottom: 1px solid @pr_border;
  background-color: @headerbar_bg_color;
  box-shadow: inset 0 1px 0 @pr_highlight;
}
.tool-bar-btn {
  min-width: 30px;
  min-height: 28px;
  padding: 2px 7px;
  border-radius: 8px;
  color: @pr_muted;
}
.tool-bar-btn:hover {
  background-color: @pr_elev2;
  color: @window_fg_color;
}
.tool-bar-btn:checked {
  background-color: alpha(@accent_bg_color, 0.18);
  color: @accent_color;
}
.seg-capsule {
  background-color: @pr_elev2;
  border: 1px solid @pr_border;
  border-radius: 9px;
  padding: 2px;
}
.seg-capsule togglebutton {
  min-width: 30px;
  min-height: 26px;
  padding: 0 6px;
  border-radius: 7px;
  border: none;
  background: transparent;
  color: @pr_muted;
  box-shadow: none;
}
.seg-capsule togglebutton:hover {
  color: @window_fg_color;
}
.seg-capsule togglebutton:checked {
  background-image: linear-gradient(135deg, #6366f1, #4f46e5);
  color: #ffffff;
  box-shadow: 0 2px 8px rgba(99, 102, 241, 0.38);
}
.capsule {
  background-color: @pr_elev2;
  border: 1px solid @pr_border;
  border-radius: 8px;
  padding: 0 7px;
  min-height: 28px;
}
.capsule entry {
  background: transparent;
  border: none;
  box-shadow: none;
  outline: none;
  min-height: 24px;
  padding: 0;
}
.capsule dropdown > button {
  background: transparent;
  border: none;
  box-shadow: none;
  min-height: 24px;
  padding: 0 4px;
  font-size: 11.5px;
  font-weight: 600;
}
.swatch-btn {
  min-width: 16px;
  min-height: 16px;
  padding: 0;
  border-radius: 999px;
  border: 2px solid transparent;
  box-shadow: none;
}
.swatch-btn.active {
  border-color: @window_fg_color;
}
.welcome-card {
  background-color: @card_bg_color;
  border: 1px solid @pr_border;
  border-radius: 20px;
  padding: 36px 38px;
  box-shadow: 0 20px 52px rgba(0, 0, 0, 0.38), inset 0 1px 0 @pr_highlight;
}
.brand-title {
  font-size: 26px;
  font-weight: 800;
  letter-spacing: -0.5px;
}
.brand-sub {
  font-size: 13.5px;
  color: @pr_muted;
}
.feature-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 3px 9px;
  border-radius: 999px;
  background-color: rgba(99, 102, 241, 0.14);
  border: 1px solid rgba(99, 102, 241, 0.24);
  color: @accent_color;
}
.primary-cta {
  background-image: linear-gradient(135deg, #6366f1, #4f46e5);
  color: #ffffff;
  font-weight: 600;
  font-size: 13.5px;
  border-radius: 11px;
  padding: 9px 20px;
  border: none;
  box-shadow: 0 3px 14px rgba(99, 102, 241, 0.38);
}
.primary-cta:hover {
  background-image: linear-gradient(135deg, #7578f7, #6366f1);
}
.ghost-cta {
  background-color: @pr_elev2;
  border: 1px solid @pr_border;
  color: @pr_muted;
  font-weight: 500;
  font-size: 13px;
  border-radius: 11px;
  padding: 9px 16px;
  box-shadow: none;
}
.ghost-cta:hover {
  color: @window_fg_color;
  border-color: @pr_border_strong;
  background-color: @pr_elev3;
}
.kbd-pill {
  font-family: monospace;
  font-size: 10.5px;
  font-weight: 600;
  padding: 2px 6px;
  border-radius: 5px;
  background-color: @pr_elev2;
  border: 1px solid @pr_border_strong;
  color: @window_fg_color;
}
.kbd-desc {
  font-size: 11.5px;
  color: @pr_muted;
  margin-right: 10px;
}
.recent-row {
  background-color: @pr_elev2;
  border: 1px solid @pr_border;
  border-radius: 11px;
  padding: 9px 13px;
}
.recent-row:hover {
  border-color: @pr_border_strong;
  background-color: @pr_elev3;
}
.pdf-badge {
  font-size: 10px;
  font-weight: 800;
  padding: 7px 8px;
  border-radius: 8px;
  background-color: rgba(99, 102, 241, 0.16);
  color: @accent_color;
}
.recent-name {
  font-weight: 600;
  font-size: 13.5px;
}
.sidebar-box {
  background-color: @headerbar_bg_color;
  border-right: 1px solid @pr_border;
}
.thumb-canvas {
  border-radius: 5px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.32);
}
.thumb-btn {
  padding: 5px;
  border-radius: 8px;
  border: 2px solid transparent;
}
.thumb-btn.active {
  background-color: rgba(99, 102, 241, 0.16);
  border-color: @accent_bg_color;
}
popover.pronounce-pop > contents {
  background-color: @popover_bg_color;
  border: 1px solid @pr_border_strong;
  border-radius: 14px;
  padding: 8px 10px;
  box-shadow: 0 18px 46px rgba(0, 0, 0, 0.5);
}
.pop-word {
  font-size: 14px;
  font-weight: 700;
}
.pop-phonetic {
  font-size: 11.5px;
  color: @accent_color;
  font-family: monospace;
}
.pop-def {
  font-size: 12.6px;
}
.pop-fa {
  font-size: 12.8px;
  color: @pr_muted;
  padding-top: 4px;
  border-top: 1px dashed @pr_border;
}
.ai-card {
  background-image: linear-gradient(180deg, rgba(99, 102, 241, 0.14), rgba(99, 102, 241, 0.06));
  border: 1px solid rgba(99, 102, 241, 0.30);
  border-radius: 11px;
  padding: 10px 12px;
}
.ai-badge {
  font-size: 10.5px;
  font-weight: 700;
  color: @accent_color;
  letter-spacing: 0.4px;
}
.ai-note {
  font-size: 11.6px;
  font-style: italic;
  color: @accent_color;
}
.ai-trigger {
  font-size: 11.8px;
  font-weight: 600;
  min-height: 27px;
  padding: 0 11px;
  border-radius: 8px;
  background-color: rgba(99, 102, 241, 0.16);
  color: @accent_color;
  border: 1px solid rgba(99, 102, 241, 0.22);
  box-shadow: none;
}
.ai-trigger:hover {
  background-color: @accent_bg_color;
  color: #ffffff;
}
.accent-pill {
  font-size: 11.5px;
  font-weight: 700;
  min-height: 26px;
  padding: 0 9px;
  border-radius: 7px;
  background-image: linear-gradient(135deg, #6366f1, #4f46e5);
  color: #ffffff;
  border: none;
  box-shadow: 0 2px 8px rgba(99, 102, 241, 0.32);
}
.accent-pill:hover {
  background-image: linear-gradient(135deg, #7578f7, #6366f1);
}
.flat-pill {
  font-size: 12px;
  font-weight: 600;
  min-height: 28px;
  padding: 0 9px;
  border-radius: 8px;
  background-color: @pr_elev2;
  border: 1px solid @pr_border;
  color: @pr_muted;
  box-shadow: none;
}
.flat-pill:hover {
  color: @window_fg_color;
  border-color: @pr_border_strong;
  background-color: @pr_elev3;
}
.mini-pill {
  font-size: 11px;
  font-weight: 600;
  min-height: 22px;
  padding: 0 7px;
  border-radius: 6px;
  background-color: transparent;
  color: @pr_muted;
  border: 1px solid transparent;
  box-shadow: none;
}
.mini-pill:hover {
  color: @window_fg_color;
  background-color: @pr_elev3;
}
.mini-pill:checked {
  background-color: rgba(99, 102, 241, 0.18);
  color: @accent_color;
  border-color: rgba(99, 102, 241, 0.25);
}
.dual-pill {
  font-size: 11.5px;
  font-weight: 600;
  min-height: 26px;
  padding: 0 10px;
  border-radius: 7px;
  background-color: rgba(99, 102, 241, 0.16);
  color: @accent_color;
  border: none;
  box-shadow: none;
}
.dual-pill:hover {
  background-color: @accent_bg_color;
  color: #ffffff;
}
.err-text {
  font-size: 11.5px;
  color: #f87171;
}
.field-lbl {
  font-size: 12px;
  font-weight: 600;
  color: @pr_muted;
}
.wc-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 9px;
  border-radius: 999px;
  background-color: @pr_elev2;
  border: 1px solid @pr_border;
  color: @pr_muted;
}
.wc-pill.good {
  background-color: rgba(34, 197, 94, 0.14);
  border-color: rgba(34, 197, 94, 0.35);
  color: #22c55e;
}
.band-badge {
  font-size: 11.5px;
  font-weight: 800;
  padding: 3px 10px;
  border-radius: 999px;
  background-image: linear-gradient(135deg, #6366f1, #4f46e5);
  color: #ffffff;
}
.grammar-row {
  font-size: 12.2px;
  padding: 5px 8px;
  border-radius: 7px;
  background-color: @card_bg_color;
  border: 1px solid @pr_border;
}
.upgraded-box {
  font-size: 12.6px;
  padding: 9px 11px;
  border-radius: 9px;
  background-color: @card_bg_color;
  border: 1px solid @pr_border;
}
.card-box {
  border: 1px solid @pr_border;
  border-radius: 10px;
  background-color: @pr_elev2;
}
textview, textview text {
  background-color: @pr_elev2;
  color: @window_fg_color;
}
entry {
  background-color: @pr_elev2;
  border: 1px solid @pr_border;
  border-radius: 8px;
  color: @window_fg_color;
}
entry:focus-within {
  border-color: @accent_bg_color;
}
.timer-running {
  color: #22c55e;
  border-color: rgba(34, 197, 94, 0.38);
}
.timer-warn {
  color: #f87171;
  border-color: rgba(248, 113, 113, 0.45);
}
.read-paused {
  color: #f59e0b;
  border-color: rgba(245, 158, 11, 0.45);
}
.page-entry {
  font-size: 12.5px;
  font-weight: 600;
}
scrollbar slider {
  min-width: 6px;
  min-height: 6px;
  border-radius: 999px;
  background-color: rgba(148, 160, 184, 0.30);
}
scrollbar slider:hover {
  background-color: rgba(148, 160, 184, 0.52);
}
"""


def _make_swatch_css(color: str) -> Gtk.CssProvider:
    prov = Gtk.CssProvider()
    prov.load_from_string(f"button.swatch-btn {{ background-color: {color}; }}")
    return prov


class ReaderWindow(Adw.ApplicationWindow):
    """Native GTK4/Libadwaita window for PDFReader."""

    def __init__(self, app: "PDFReaderApp", slot: int = 1, initial_file: str | None = None):
        super().__init__(application=app)
        self.app_ref = app
        self.state = app.state
        self.services = app.services
        self.slot = slot
        self.current_file: str | None = None
        self._save_timer = None
        self._comment_save_timer = None
        self._thumbs_built = False
        self._thumb_btns: list[Gtk.Button] = []
        self._comment_win: CommentWindow | None = None

        # Timer state
        self._timer_mode = "stopwatch"
        self._timer_sec = 0
        self._timer_init = 0
        self._timer_src = None

        # Read Aloud state
        self._reading_active = False
        self._reading_paused = False
        self._read_all = False
        self._reading_page = 1
        self._read_pending_next = False
        self._read_pending_seg = None
        self._read_current_seg = None
        self._read_next_timer = None
        self._read_session_id = 0

        prefs = self.state.get_prefs()
        self.accent = prefs.get("accent", "en-GB")
        self.page_filter = prefs.get("pageFilter", "normal")

        self.set_title(APP_NAME)
        self.set_default_size(1160, 860)

        # Toast overlay wraps everything
        self.toast_overlay = Adw.ToastOverlay()
        self.toolbar_view = Adw.ToolbarView()
        self.toast_overlay.set_child(self.toolbar_view)
        self.set_content(self.toast_overlay)

        # Native HeaderBar
        self.header_title = Adw.WindowTitle(title=APP_NAME, subtitle=f"Window {self.slot}" if self.slot > 1 else "")
        header = Adw.HeaderBar()
        header.set_title_widget(self.header_title)
        header.add_css_class("flat")

        b_open = Gtk.Button.new_from_icon_name("document-open-symbolic")
        b_open.set_tooltip_text("Open PDF (Ctrl+O)")
        b_open.connect("clicked", lambda *_: self.show_open_dialog())
        header.pack_start(b_open)

        b_dup = Gtk.Button.new_from_icon_name("window-new-symbolic")
        b_dup.set_tooltip_text("Open same PDF in new window (Ctrl+Shift+N)")
        b_dup.connect("clicked", lambda *_: self._open_second_window())
        header.pack_end(b_dup)
        self.toolbar_view.add_top_bar(header)

        # Stack: welcome | reader
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        self.toolbar_view.set_content(self.stack)

        self._build_welcome()
        self._build_reader()

        # Drag & drop PDF files
        dt = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        dt.connect("drop", self._on_drop)
        self.add_controller(dt)

        # Keyboard shortcuts
        kc = Gtk.EventControllerKey.new()
        kc.connect("key-pressed", self._on_key)
        self.add_controller(kc)

        # Fullscreen hides headerbar
        self.connect("notify::fullscreened", self._on_fullscreen_changed)
        self.connect("close-request", self._on_close_request)

        # Pronunciation popover
        self.popover = PronouncePopover(
            self.state, self.services, lambda: self.accent, self.open_settings, self.toast
        )

        self._refresh_recents()
        if initial_file and os.path.isfile(initial_file):
            GLib.idle_add(self.open_pdf, initial_file)

    def toast(self, msg: str, timeout: int = 2):
        t = Adw.Toast.new(msg)
        t.set_timeout(timeout)
        self.toast_overlay.add_toast(t)

    # ---------- Welcome Screen ----------
    def _build_welcome(self):
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add_css_class("welcome-bg")
        clamp = Adw.Clamp()
        clamp.set_maximum_size(680)
        clamp.set_margin_top(42)
        clamp.set_margin_bottom(42)
        clamp.set_margin_start(24)
        clamp.set_margin_end(24)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        card.add_css_class("welcome-card")
        card.set_valign(Gtk.Align.CENTER)

        brand_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        brand_row.set_valign(Gtk.Align.START)
        logo = Gtk.Image.new_from_file(str(BASE_DIR / "icon.svg"))
        logo.set_pixel_size(56)
        logo.set_valign(Gtk.Align.START)
        brand_row.append(logo)

        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        lbl_t = Gtk.Label(label="PDFReader")
        lbl_t.add_css_class("brand-title")
        lbl_t.set_xalign(0)
        lbl_sub = Gtk.Label(label="Fast, distraction-free PDF reader built for English study")
        lbl_sub.add_css_class("brand-sub")
        lbl_sub.set_xalign(0)
        lbl_sub.set_wrap(True)
        pills = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        pills.set_margin_top(6)
        for text in ("Dual Monitor", "Temp Ink", "UK / US Voice", "AI Tutor"):
            p = Gtk.Label(label=text)
            p.add_css_class("feature-pill")
            pills.append(p)
        head.append(lbl_t)
        head.append(lbl_sub)
        head.append(pills)
        brand_row.append(head)
        card.append(brand_row)

        acts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        b_open = Gtk.Button(label="Open PDF")
        b_open.add_css_class("primary-cta")
        b_open.connect("clicked", lambda *_: self.show_open_dialog())
        b_theme = Gtk.Button(label="Toggle theme")
        b_theme.add_css_class("ghost-cta")
        b_theme.connect("clicked", lambda *_: self.toggle_theme())
        b_ai = Gtk.Button(label="Settings")
        b_ai.add_css_class("ghost-cta")
        b_ai.connect("clicked", lambda *_: self.open_settings())
        for b in (b_open, b_theme, b_ai):
            acts.append(b)
        card.append(acts)

        hint = Gtk.Label(label="Or drag and drop a PDF anywhere onto this window. Pen & highlights are temporary and never modify your original file.")
        hint.add_css_class("dim-label")
        hint.set_xalign(0)
        hint.set_wrap(True)
        card.append(hint)

        self.recent_header = Gtk.Label(label="Recent Files")
        self.recent_header.add_css_class("field-lbl")
        self.recent_header.set_xalign(0)
        self.recent_header.set_margin_top(6)
        self.recent_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.append(self.recent_header)
        card.append(self.recent_list)

        sc_box = Gtk.FlowBox()
        sc_box.set_selection_mode(Gtk.SelectionMode.NONE)
        sc_box.set_halign(Gtk.Align.CENTER)
        sc_box.set_row_spacing(6)
        sc_box.set_column_spacing(4)
        sc_box.set_margin_top(6)
        for key, desc in (
            ("Double-Click", "Pronounce"),
            ("S", "Speak"),
            ("H", "Highlight"),
            ("P", "Pen"),
            ("E", "Eraser"),
            ("C", "Comment"),
            ("Ctrl+Shift+N", "2nd window"),
        ):
            pair = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            k = Gtk.Label(label=key); k.add_css_class("kbd-pill")
            d = Gtk.Label(label=desc); d.add_css_class("kbd-desc")
            pair.append(k); pair.append(d)
            sc_box.append(pair)
        card.append(sc_box)

        clamp.set_child(card)
        scroll.set_child(clamp)
        self.stack.add_named(scroll, "welcome")

    def _refresh_recents(self):
        child = self.recent_list.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.recent_list.remove(child)
            child = nxt
        recents = self.state.get_recents()
        self.recent_header.set_visible(bool(recents))
        for item in recents:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.add_css_class("recent-row")
            badge = Gtk.Label(label="PDF")
            badge.add_css_class("pdf-badge")
            badge.set_valign(Gtk.Align.CENTER)
            row.append(badge)

            info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            info.set_hexpand(True)
            nm = Gtk.Label(label=item["name"])
            nm.add_css_class("recent-name")
            nm.set_xalign(0)
            nm.set_ellipsize(Pango.EllipsizeMode.END)
            nm.set_tooltip_text(item["path"])
            slots = item.get("slots") or {}
            parts = []
            if "1" in slots:
                parts.append(f"Win 1: p. {slots['1']['page']}")
            if "2" in slots:
                parts.append(f"Win 2: p. {slots['2']['page']}")
            meta = Gtk.Label(label="  ·  ".join(parts) if parts else "Recently opened")
            meta.add_css_class("dim-label")
            meta.set_xalign(0)
            info.append(nm)
            info.append(meta)

            # Clicking info opens PDF
            click = Gtk.GestureClick.new()
            p = item["path"]
            click.connect("pressed", lambda *_, path=p: self.open_pdf(path))
            info.add_controller(click)
            row.append(info)

            b_dual = Gtk.Button(label="2 Windows")
            b_dual.add_css_class("dual-pill")
            b_dual.set_valign(Gtk.Align.CENTER)
            b_dual.set_tooltip_text("Open simultaneously in two windows (e.g. questions + answers)")
            b_dual.connect("clicked", lambda *_, path=p: self.open_dual(path))
            row.append(b_dual)

            b_rm = Gtk.Button.new_from_icon_name("window-close-symbolic")
            b_rm.add_css_class("flat")
            b_rm.set_valign(Gtk.Align.CENTER)
            b_rm.set_tooltip_text("Remove from recent files")
            b_rm.connect("clicked", lambda *_, path=p: (self.state.remove_recent(path), self._refresh_recents()))
            row.append(b_rm)

            self.recent_list.append(row)

    # ---------- Reader View ----------
    def _build_reader(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # Toolbar
        tb_scroll = Gtk.ScrolledWindow()
        tb_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        tb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        tb.add_css_class("reader-toolbar")
        tb_scroll.set_child(tb)
        outer.append(tb_scroll)

        def icon_btn(icon, tip, cb):
            b = Gtk.Button.new_from_icon_name(icon)
            b.add_css_class("flat")
            b.add_css_class("tool-bar-btn")
            b.set_tooltip_text(tip)
            b.connect("clicked", cb)
            return b

        def sep():
            s = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
            s.set_margin_start(3)
            s.set_margin_end(3)
            return s

        tb.append(icon_btn("go-home-symbolic", "Recent files", lambda *_: self.go_home()))
        self.btn_sidebar = Gtk.ToggleButton()
        self.btn_sidebar.set_icon_name("sidebar-show-symbolic")
        self.btn_sidebar.add_css_class("flat")
        self.btn_sidebar.add_css_class("tool-bar-btn")
        self.btn_sidebar.set_tooltip_text("Toggle page thumbnails")
        self.btn_sidebar.connect("toggled", self._on_toggle_sidebar)
        tb.append(self.btn_sidebar)
        tb.append(sep())

        tb.append(icon_btn("go-previous-symbolic", "Previous page (←)", lambda *_: self.viewer.scroll_to_page(self.viewer.current_page - 1)))
        pj = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
        pj.add_css_class("capsule")
        pj.set_valign(Gtk.Align.CENTER)
        self.ent_page = Gtk.Entry(text="1")
        self.ent_page.set_width_chars(3)
        self.ent_page.set_alignment(0.5)
        self.ent_page.add_css_class("page-entry")
        self.ent_page.set_tooltip_text("Go to page (Ctrl+G)")
        self.ent_page.connect("activate", self._on_page_jump)
        pj.append(self.ent_page)
        self.lbl_pages = Gtk.Label(label="/ 0")
        self.lbl_pages.add_css_class("dim-label")
        pj.append(self.lbl_pages)
        tb.append(pj)
        tb.append(icon_btn("go-next-symbolic", "Next page (→)", lambda *_: self.viewer.scroll_to_page(self.viewer.current_page + 1)))

        sp1 = Gtk.Box()
        sp1.set_hexpand(True)
        tb.append(sp1)

        # Tool segmented capsule
        tools_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        tools_box.add_css_class("seg-capsule")
        tools_box.set_valign(Gtk.Align.CENTER)
        self.tool_btns: dict[str, Gtk.ToggleButton] = {}
        first_btn = None
        for tid, icon, tip in (
            ("select", "edit-select-all-symbolic", "Select text to pronounce (V / 1)"),
            ("highlight", "format-text-highlight-symbolic", "Temporary highlighter (H / 2)"),
            ("pen", "document-edit-symbolic", "Temporary pen (P / 3)"),
            ("eraser", "edit-clear-symbolic", "Stroke eraser (E / 4)"),
            ("text", "insert-text-symbolic", "Type text on page (T / 6)"),
            ("comment", "mail-unread-symbolic", "Add comment / English essay note (C / 5)"),
        ):
            b = Gtk.ToggleButton()
            b.set_icon_name(icon)
            b.set_tooltip_text(tip)
            b.add_css_class("tool-bar-btn")
            if first_btn is None:
                first_btn = b
                b.set_active(True)
            else:
                b.set_group(first_btn)
            b.connect("toggled", self._on_tool_toggled, tid)
            self.tool_btns[tid] = b
            tools_box.append(b)
        tb.append(tools_box)

        # Contextual draw options capsule (swatches + size + Neat + Ink)
        self.draw_opts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.draw_opts.add_css_class("capsule")
        self.draw_opts.set_valign(Gtk.Align.CENTER)
        self.draw_opts.set_margin_start(4)
        self.draw_opts.set_visible(False)
        self.swatch_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.draw_opts.append(self.swatch_box)

        self.dd_size = Gtk.DropDown.new_from_strings(["Thin", "Med", "Thick"])
        self.dd_size.set_selected(1)
        self.dd_size.set_tooltip_text("Stroke width")
        self.dd_size.connect("notify::selected", self._on_size_changed)
        self.draw_opts.append(self.dd_size)

        self.btn_neat = Gtk.ToggleButton(label="Neat")
        self.btn_neat.set_active(True)
        self.btn_neat.add_css_class("mini-pill")
        self.btn_neat.set_tooltip_text("Smooth jitter & keep sharp corners")
        self.btn_neat.connect("toggled", lambda b: self._set_neat(b.get_active()))
        self.draw_opts.append(self.btn_neat)

        self.btn_ink = Gtk.ToggleButton(label="Ink")
        self.btn_ink.set_active(True)
        self.btn_ink.add_css_class("mini-pill")
        self.btn_ink.set_tooltip_text("Natural variable-width ink")
        self.btn_ink.connect("toggled", lambda b: self._set_ink(b.get_active()))
        self.draw_opts.append(self.btn_ink)
        tb.append(self.draw_opts)

        tb.append(sep())
        self.btn_undo = icon_btn("edit-undo-symbolic", "Undo (Ctrl+Z)", lambda *_: self.viewer.undo())
        self.btn_undo.set_sensitive(False)
        self.btn_redo = icon_btn("edit-redo-symbolic", "Redo (Ctrl+Y)", lambda *_: self.viewer.redo())
        self.btn_redo.set_sensitive(False)
        tb.append(self.btn_undo)
        tb.append(self.btn_redo)
        tb.append(icon_btn("user-trash-symbolic", "Clear annotations on this page", self._on_clear_page))

        sp2 = Gtk.Box()
        sp2.set_hexpand(True)
        tb.append(sp2)

        # Zoom
        tb.append(icon_btn("zoom-out-symbolic", "Zoom out (Ctrl+-)", lambda *_: self.viewer.apply_zoom(self.viewer.scale / 1.15, "custom")))
        self.btn_fit = Gtk.Button(label="Fit")
        self.btn_fit.add_css_class("flat-pill")
        self.btn_fit.set_tooltip_text("Fit to width (Ctrl+0)")
        self.btn_fit.connect("clicked", lambda *_: self.viewer.apply_zoom(self.viewer.compute_fit_width(), "fit-width"))
        tb.append(self.btn_fit)
        tb.append(icon_btn("zoom-in-symbolic", "Zoom in (Ctrl++)", lambda *_: self.viewer.apply_zoom(self.viewer.scale * 1.15, "custom")))
        tb.append(sep())

        # Timer + menu + reset
        self.btn_timer = Gtk.Button(label="00:00")
        self.btn_timer.add_css_class("flat-pill")
        self.btn_timer.set_tooltip_text("Study Timer (click: start/pause)")
        self.btn_timer.connect("clicked", lambda *_: self.toggle_timer())
        tb.append(self.btn_timer)

        t_menu = Gio.Menu()
        for label, val in (
            ("Stopwatch (count up)", "stopwatch"),
            ("20 min (Reading / Task 1)", "1200"),
            ("40 min (Writing Task 2)", "2400"),
            ("60 min (Full section)", "3600"),
        ):
            t_menu.append(label, f"win.timer-preset('{val}')")
        mb_timer = Gtk.MenuButton()
        mb_timer.set_icon_name("pan-down-symbolic")
        mb_timer.add_css_class("flat")
        mb_timer.set_tooltip_text("Timer presets")
        mb_timer.set_menu_model(t_menu)
        tb.append(mb_timer)

        act_tp = Gio.SimpleAction.new("timer-preset", GLib.VariantType.new("s"))
        act_tp.connect("activate", lambda a, param: self.set_timer_preset(param.get_string()))
        self.add_action(act_tp)

        tb.append(icon_btn("view-refresh-symbolic", "Reset timer", lambda *_: self.set_timer_preset("reset")))
        tb.append(sep())

        self.btn_accent = Gtk.Button(label="UK" if self.accent == "en-GB" else "US")
        self.btn_accent.add_css_class("flat-pill")
        self.btn_accent.set_tooltip_text("Default pronunciation accent (click to switch)")
        self.btn_accent.connect("clicked", self._on_toggle_accent)
        tb.append(self.btn_accent)

        self.btn_read_prev = icon_btn(
            "media-skip-backward-symbolic",
            "Previous sentence",
            lambda *_: self.skip_prev_segment(),
        )
        tb.append(self.btn_read_prev)

        self.btn_read = Gtk.Button(label="Read")
        self.btn_read.add_css_class("flat-pill")
        self.btn_read.set_tooltip_text("Read from current page onward (click: read / pause / resume)")
        self.btn_read.connect("clicked", lambda *_: self.toggle_reading())
        tb.append(self.btn_read)

        self.btn_read_next = icon_btn(
            "media-skip-forward-symbolic",
            "Next sentence",
            lambda *_: self.skip_next_segment(),
        )
        tb.append(self.btn_read_next)

        self.btn_read_restart = icon_btn(
            "view-refresh-symbolic",
            "Restart reading from this page",
            lambda *_: self.restart_reading(),
        )
        tb.append(self.btn_read_restart)

        r_menu = Gio.Menu()
        r_menu.append("Read from this page (onward)", "win.read-action('all')")
        r_menu.append("Read this page only", "win.read-action('page')")
        r_menu.append("Pause / Resume", "win.read-action('toggle')")
        r_menu.append("Previous sentence", "win.read-action('prev')")
        r_menu.append("Next sentence", "win.read-action('next')")
        r_menu.append("Previous page", "win.read-action('prev-page')")
        r_menu.append("Next page", "win.read-action('next-page')")
        r_menu.append("Restart from this page", "win.read-action('restart')")
        r_menu.append("Stop reading", "win.read-action('stop')")
        r_menu.append("Voice & AI settings…", "win.read-action('settings')")
        mb_read = Gtk.MenuButton()
        mb_read.set_icon_name("pan-down-symbolic")
        mb_read.add_css_class("flat")
        mb_read.set_tooltip_text("Read Aloud options")
        mb_read.set_menu_model(r_menu)
        tb.append(mb_read)

        act_ra = Gio.SimpleAction.new("read-action", GLib.VariantType.new("s"))
        act_ra.connect("activate", self._on_read_action)
        self.add_action(act_ra)

        tb.append(icon_btn("night-light-symbolic", "Page filter (Normal / Warm / Dark)", self._on_cycle_filter))
        tb.append(icon_btn("weather-clear-night-symbolic", "Toggle light / dark theme", lambda *_: self.toggle_theme()))
        self.btn_fs = icon_btn("view-fullscreen-symbolic", "Fullscreen (F11)", lambda *_: self.toggle_fullscreen())
        tb.append(self.btn_fs)
        tb.append(icon_btn("emblem-system-symbolic", "Settings (Voice & AI)", lambda *_: self.open_settings()))
        tb.append(icon_btn("help-about-symbolic", "About PDFReader", lambda *_: self.open_about()))

        b_2nd = Gtk.Button(label="2nd")
        b_2nd.add_css_class("accent-pill")
        b_2nd.set_valign(Gtk.Align.CENTER)
        b_2nd.set_tooltip_text("Open same PDF in second window (Ctrl+Shift+N)")
        b_2nd.connect("clicked", lambda *_: self._open_second_window())
        tb.append(b_2nd)

        # Workspace: Sidebar + Viewer
        ws = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        ws.set_vexpand(True)

        self.sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.sidebar.add_css_class("sidebar-box")
        self.sidebar.set_size_request(156, -1)
        self.sidebar.set_visible(False)
        self.sb_scroll = Gtk.ScrolledWindow()
        self.sb_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.sb_scroll.set_vexpand(True)
        self.sb_scroll.get_vadjustment().connect("value-changed", lambda *_: self.thumb_box.queue_draw())
        self.thumb_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.thumb_box.set_margin_top(10)
        self.thumb_box.set_margin_bottom(10)
        self.thumb_box.set_margin_start(10)
        self.thumb_box.set_margin_end(10)
        self.thumb_box.set_halign(Gtk.Align.CENTER)
        self.sb_scroll.set_child(self.thumb_box)
        self.sidebar.append(self.sb_scroll)
        ws.append(self.sidebar)

        self.viewer = PDFViewer(
            on_page_change=self._on_page_change,
            on_zoom_change=self._on_zoom_change,
            on_undo_change=self._on_undo_change,
            on_select=self._on_select_text,
            on_create_comment=self._on_create_comment,
            on_open_comment=self._on_open_comment,
        )
        self.viewer.set_filter(self.page_filter)
        self.viewer.set_tool("select")
        ws.append(self.viewer.scrolled)

        outer.append(ws)
        self.stack.add_named(outer, "reader")

    # ---------- File Operations ----------
    def show_open_dialog(self):
        dlg = Gtk.FileDialog()
        dlg.set_title("Open PDF")
        ff = Gtk.FileFilter()
        ff.set_name("PDF Documents")
        ff.add_mime_type("application/pdf")
        ff.add_pattern("*.pdf")
        ff.add_pattern("*.PDF")
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(ff)
        dlg.set_filters(store)
        if self.current_file:
            dlg.set_initial_folder(Gio.File.new_for_path(os.path.dirname(self.current_file)))

        def on_res(d, res):
            try:
                gf = d.open_finish(res)
                if gf and gf.get_path():
                    self.open_pdf(gf.get_path())
            except GLib.Error:
                pass
        dlg.open(self, None, on_res)

    def _on_drop(self, target, value, x, y):
        try:
            for gf in value.get_files():
                p = gf.get_path()
                if p and p.lower().endswith(".pdf") and os.path.isfile(p):
                    self.open_pdf(p)
                    return True
        except Exception:
            pass
        return False

    def open_pdf(self, path: str):
        self.stop_reading(quiet=True)
        abs_p = os.path.abspath(path)
        if not os.path.isfile(abs_p):
            self.toast("PDF file not found")
            return False
        if self.current_file:
            self._save_state_now()
        try:
            doc = Poppler.Document.new_from_gfile(Gio.File.new_for_path(abs_p), None, None)
        except Exception as e:
            self.toast(f"Failed to open PDF: {e}")
            return False

        self.current_file = abs_p
        self.state.touch_recent(abs_p)
        saved = self.state.get_file_slot(abs_p, self.slot)
        self.stack.set_visible_child_name("reader")

        name = os.path.basename(abs_p)
        sub = f"Window {self.slot} · Temp ink" if self.slot > 1 else "Temp ink"
        self.set_title(name)
        self.header_title.set_title(name)
        self.header_title.set_subtitle(sub)

        self.viewer.load(doc, saved.get("page", 1), saved.get("zoom", "fit-width"))
        self.lbl_pages.set_text(f"/ {doc.get_n_pages()}")
        self.ent_page.set_text(str(max(1, min(doc.get_n_pages(), int(saved.get("page", 1))))))

        # Load persisted comments & text notes
        self.viewer.on_texts_change = lambda items: self.state.save_texts(self.current_file, items) if self.current_file else None
        self.viewer.get_text_defaults = lambda: (
            self.state.get_prefs().get("textColor", "#ef4444"),
            int(self.state.get_prefs().get("textSize", 16)),
        )
        self.viewer.set_text_defaults = lambda c, s: self.state.update_prefs(textColor=c, textSize=s)
        self.viewer.set_comments(self.state.load_comments(abs_p))
        self.viewer.set_text_notes(self.state.load_texts(abs_p))

        # Reset lazy thumbs
        self._thumbs_built = False
        self._thumb_btns.clear()
        child = self.thumb_box.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.thumb_box.remove(child)
            child = nxt
        if self.sidebar.get_visible():
            self._build_thumbs()

        if saved.get("page", 1) > 1:
            self.toast(f"Resumed at page {saved['page']}")
        return False

    def open_dual(self, path: str):
        self.open_pdf(path)
        self.app_ref.open_window(path=path, force_slot=2)

    def _open_second_window(self):
        self._save_state_now()
        self.app_ref.open_window(path=self.current_file)

    def go_home(self):
        self.stop_reading(quiet=True)
        self._save_state_now()
        if self._comment_win:
            self._comment_win.close()
        self.stack.set_visible_child_name("welcome")
        self.set_title(APP_NAME)
        self.header_title.set_title(APP_NAME)
        self.header_title.set_subtitle(f"Window {self.slot}" if self.slot > 1 else "")
        self._refresh_recents()

    # ---------- Persistence ----------
    def _schedule_save_state(self):
        if not self.current_file:
            return
        if self._save_timer:
            GLib.source_remove(self._save_timer)
        self._save_timer = GLib.timeout_add(350, self._save_state_now)

    def _save_state_now(self):
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._save_timer = None
        if self.current_file and self.viewer.doc:
            z = "fit-width" if self.viewer.zoom_mode == "fit-width" else round(self.viewer.scale, 3)
            self.state.update_file_slot(self.current_file, self.slot, self.viewer.current_page, z)
        return False

    # ---------- Callbacks ----------
    def _on_page_change(self, page: int):
        self.ent_page.set_text(str(page))
        for i, b in enumerate(self._thumb_btns):
            if i + 1 == page:
                b.add_css_class("active")
            else:
                b.remove_css_class("active")
        self._schedule_save_state()

    def _on_zoom_change(self, mode: str, scale: float):
        self.btn_fit.set_label("Fit" if mode == "fit-width" else f"{int(round(scale * 100))}%")
        self._schedule_save_state()

    def _on_undo_change(self, can_undo: bool, can_redo: bool):
        self.btn_undo.set_sensitive(can_undo)
        self.btn_redo.set_sensitive(can_redo)

    def _on_page_jump(self, entry):
        try:
            self.viewer.scroll_to_page(int(entry.get_text().strip()))
        except ValueError:
            entry.set_text(str(self.viewer.current_page))

    def _on_toggle_sidebar(self, btn):
        vis = btn.get_active()
        self.sidebar.set_visible(vis)
        if vis and not self._thumbs_built:
            self._build_thumbs()

    def _build_thumbs(self):
        if not self.viewer.doc or self._thumbs_built:
            return
        self._thumbs_built = True
        for i in range(1, self.viewer.num_pages + 1):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            box.set_halign(Gtk.Align.CENTER)
            box.append(ThumbWidget(self.viewer, i, self.sb_scroll))
            lbl = Gtk.Label(label=str(i))
            lbl.add_css_class("dim-label")
            box.append(lbl)
            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.add_css_class("thumb-btn")
            if i == self.viewer.current_page:
                btn.add_css_class("active")
            btn.set_child(box)
            btn.connect("clicked", lambda *_, p=i: self.viewer.scroll_to_page(p))
            self._thumb_btns.append(btn)
            self.thumb_box.append(btn)

    def _set_tool(self, tid: str):
        if tid in self.tool_btns and not self.tool_btns[tid].get_active():
            self.tool_btns[tid].set_active(True)
        self.viewer.set_tool(tid)
        is_draw = tid in ("pen", "highlight")
        self.draw_opts.set_visible(is_draw)
        self.btn_neat.set_visible(tid == "pen")
        self.btn_ink.set_visible(tid == "pen")
        if is_draw:
            self._render_swatches()

    def _on_tool_toggled(self, btn, tid):
        if btn.get_active():
            self._set_tool(tid)

    def _render_swatches(self):
        child = self.swatch_box.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.swatch_box.remove(child)
            child = nxt
        is_hl = self.viewer.tool == "highlight"
        palette = HIGHLIGHT_COLORS if is_hl else PEN_COLORS
        cur = self.viewer.highlight_color if is_hl else self.viewer.pen_color
        for color in palette:
            b = Gtk.Button()
            b.add_css_class("swatch-btn")
            if color == cur:
                b.add_css_class("active")
            b.get_style_context().add_provider(_make_swatch_css(color), Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            b.set_valign(Gtk.Align.CENTER)
            b.connect("clicked", lambda *_, c=color: self._pick_color(c))
            self.swatch_box.append(b)

    def _pick_color(self, color: str):
        if self.viewer.tool == "highlight":
            self.viewer.highlight_color = color
        else:
            self.viewer.pen_color = color
        self._render_swatches()

    def _on_size_changed(self, dd, _pspec):
        sizes = (2.0, 4.0, 7.0)
        self.viewer.stroke_size = sizes[dd.get_selected()]

    def _set_neat(self, val: bool):
        self.viewer.neat_pen = val
        self.toast("Neat smoothing: ON" if val else "Neat smoothing: OFF", 1)

    def _set_ink(self, val: bool):
        self.viewer.ink_pen = val
        self.toast("Natural ink: ON" if val else "Natural ink: OFF", 1)

    def _on_clear_page(self, *_):
        if self.viewer.clear_current_page():
            self.toast(f"Cleared page {self.viewer.current_page}", 1)
        else:
            self.toast("No annotations on this page", 1)

    def _on_toggle_accent(self, *_):
        self.accent = "en-US" if self.accent == "en-GB" else "en-GB"
        self.btn_accent.set_label("UK" if self.accent == "en-GB" else "US")
        self.state.update_prefs(accent=self.accent)
        self.toast(f"Default accent: {'British (UK)' if self.accent == 'en-GB' else 'American (US)'}", 1)

    def _on_cycle_filter(self, *_):
        idx = (FILTERS.index(self.page_filter) + 1) % len(FILTERS)
        self.page_filter = FILTERS[idx]
        self.viewer.set_filter(self.page_filter)
        self.state.update_prefs(pageFilter=self.page_filter)
        self.toast(f"Page filter: {FILTER_LABELS[self.page_filter]}", 1)

    def toggle_theme(self):
        cur = self.state.get_prefs().get("theme", "dark")
        nxt = "light" if cur == "dark" else "dark"
        self.state.update_prefs(theme=nxt)
        self.app_ref.apply_theme(nxt)

    def toggle_fullscreen(self):
        if self.is_fullscreen():
            self.unfullscreen()
        else:
            self.fullscreen()

    def _on_fullscreen_changed(self, *_):
        fs = self.is_fullscreen()
        self.toolbar_view.set_reveal_top_bars(not fs)
        self.btn_fs.set_icon_name("view-restore-symbolic" if fs else "view-fullscreen-symbolic")

    # ---------- Selection & Comments ----------
    def _on_select_text(self, text: str, page_widget, x: float, y: float, auto_speak: bool):
        self.popover.show_for(text, page_widget, x, y, auto_speak=auto_speak)

    def _ensure_comment_win(self) -> CommentWindow:
        if self._comment_win is None:
            self._comment_win = CommentWindow(
                self, self.state, self.services, lambda: self.accent,
                self.open_settings, self._on_save_comment, self._on_delete_comment, self.toast
            )
        return self._comment_win

    def _on_create_comment(self, page_num: int, nx: float, ny: float):
        item = {
            "id": f"c-{uuid.uuid4().hex[:8]}",
            "page": page_num,
            "x": nx,
            "y": ny,
            "task": "",
            "text": "",
            "targetBand": "6.5",
            "review": None,
            "updatedAt": int(time.time() * 1000),
        }
        self.viewer.comments.append(item)
        self.viewer.redraw_page(page_num)
        self._ensure_comment_win().open_comment(item)

    def _on_open_comment(self, cid: str):
        for c in self.viewer.comments:
            if c.get("id") == cid:
                self._ensure_comment_win().open_comment(c)
                return

    def _on_save_comment(self, comment: dict, immediate: bool):
        self.viewer.redraw_page(comment.get("page", 1))
        if not self.current_file:
            return
        if immediate:
            if self._comment_save_timer:
                GLib.source_remove(self._comment_save_timer)
                self._comment_save_timer = None
            self.state.save_comments(self.current_file, self.viewer.comments)
        else:
            if self._comment_save_timer:
                GLib.source_remove(self._comment_save_timer)
            self._comment_save_timer = GLib.timeout_add(350, self._flush_comments)

    def _flush_comments(self):
        self._comment_save_timer = None
        if self.current_file:
            self.state.save_comments(self.current_file, self.viewer.comments)
        return False

    def _on_delete_comment(self, cid: str):
        page = None
        for c in self.viewer.comments:
            if c.get("id") == cid:
                page = c.get("page")
                break
        self.viewer.comments = [c for c in self.viewer.comments if c.get("id") != cid]
        if page:
            self.viewer.redraw_page(page)
        if self.current_file:
            self.state.save_comments(self.current_file, self.viewer.comments)

    def open_settings(self):
        AISettingsDialog(self, self.state, self.services, self.toast).present()

    def open_about(self):
        dlg = Adw.AboutDialog(
            application_name=APP_NAME,
            version="2.0",
            developer_name="TBmohammad",
            comments="Modern Linux PDF reader for English study.\nBuilt by https://github.com/TBmohammad",
            website="https://github.com/TBmohammad/PDFReader",
            issue_url="https://github.com/TBmohammad/PDFReader/issues",
            license_type=Gtk.License.MIT_X11,
        )
        dlg.add_link("Author GitHub", "https://github.com/TBmohammad")
        dlg.present(self)

    # ---------- Read Aloud ----------
    def _on_read_action(self, _action, param):
        val = param.get_string()
        if val == "all":
            self.start_reading(True)
        elif val == "page":
            self.start_reading(False)
        elif val == "toggle":
            self.toggle_reading()
        elif val == "prev":
            self.skip_prev_segment()
        elif val == "next":
            self.skip_next_segment()
        elif val == "prev-page":
            self.skip_read_page(-1)
        elif val == "next-page":
            self.skip_read_page(1)
        elif val == "restart":
            self.restart_reading()
        elif val == "stop":
            self.stop_reading()
        elif val == "settings":
            self.open_settings()

    def _update_read_btn(self):
        if self._reading_active and self._reading_paused:
            self.btn_read.set_label("Resume")
            self.btn_read.remove_css_class("timer-running")
            self.btn_read.add_css_class("read-paused")
            self.btn_read.set_tooltip_text("Resume reading from where you paused")
        elif self._reading_active:
            self.btn_read.set_label("Pause")
            self.btn_read.remove_css_class("read-paused")
            self.btn_read.add_css_class("timer-running")
            self.btn_read.set_tooltip_text("Pause reading aloud")
        else:
            self.btn_read.set_label("Read")
            self.btn_read.remove_css_class("timer-running")
            self.btn_read.remove_css_class("read-paused")
            self.btn_read.set_tooltip_text("Read from current page onward (click: read / pause / resume)")

    def stop_reading(self, quiet: bool = False):
        was_active = self._reading_active
        self._reading_active = False
        self._reading_paused = False
        self._read_all = False
        self._read_pending_next = False
        self._read_pending_seg = None
        self._read_current_seg = None
        self._read_session_id += 1
        if self._read_next_timer:
            GLib.source_remove(self._read_next_timer)
            self._read_next_timer = None
        self.services.stop_speech()
        self.viewer.clear_read_highlights()
        self._update_read_btn()
        if was_active and not quiet:
            self.toast("Reading stopped", 1)

    def pause_reading(self):
        if not self._reading_active or self._reading_paused:
            return
        self._reading_paused = True
        if self._read_next_timer:
            GLib.source_remove(self._read_next_timer)
            self._read_next_timer = None
            self._read_pending_next = True
        else:
            self.services.pause_speech()
        self._update_read_btn()
        self.toast("Reading paused", 1)

    def resume_reading(self):
        if not self._reading_active or not self._reading_paused:
            return
        self._reading_paused = False
        self._update_read_btn()
        self.toast("Reading resumed", 1)
        if self._read_pending_seg:
            sid, page_num, segments, idx = self._read_pending_seg
            self._read_pending_seg = None
            self._read_segment(sid, page_num, segments, idx)
        elif self._read_pending_next:
            self._read_pending_next = False
            self._schedule_next_page(self._read_session_id, 0.15)
        else:
            self.services.resume_speech()

    def toggle_reading(self):
        if not self._reading_active:
            self.start_reading(True)
        elif self._reading_paused:
            self.resume_reading()
        else:
            self.pause_reading()

    def skip_prev_segment(self):
        if not self._reading_active or not self.viewer.doc:
            return
        if self._read_pending_seg:
            cur = (self._read_pending_seg[1], self._read_pending_seg[2], self._read_pending_seg[3])
        else:
            cur = self._read_current_seg
        if self._read_next_timer:
            GLib.source_remove(self._read_next_timer)
            self._read_next_timer = None
        self._read_session_id += 1
        self._reading_paused = False
        self._read_pending_next = False
        self._read_pending_seg = None
        self.services.stop_speech()
        self._update_read_btn()

        if cur and cur[2] > 0:
            page_num, segments, idx = cur
            self._read_segment(self._read_session_id, page_num, segments, idx - 1)
        elif self._reading_page > 1:
            self.viewer.read_done_by_page.pop(self._reading_page, None)
            self._reading_page -= 1
            self.viewer.read_done_by_page.pop(self._reading_page, None)
            self.viewer.scroll_to_page(self._reading_page)
            self._read_page(self._read_session_id, self._reading_page)
        elif cur:
            page_num, segments, _ = cur
            self._read_segment(self._read_session_id, page_num, segments, 0)

    def skip_read_page(self, delta: int):
        if not self.viewer.doc:
            return
        base = self._reading_page if self._reading_active else self.viewer.current_page
        target = base + delta
        if target < 1 or target > self.viewer.num_pages:
            self.toast("Already on first page" if delta < 0 else "Already on last page", 1)
            return
        mode = self._read_all if self._reading_active else True
        if self._read_next_timer:
            GLib.source_remove(self._read_next_timer)
            self._read_next_timer = None
        self._read_session_id += 1
        self._reading_active = True
        self._reading_paused = False
        self._read_pending_next = False
        self._read_pending_seg = None
        self._read_current_seg = None
        self._read_all = mode
        self._reading_page = target
        self.services.stop_speech()
        self.viewer.clear_read_highlights()
        self._update_read_btn()
        self.viewer.scroll_to_page(target)
        self._read_page(self._read_session_id, target)

    def skip_next_segment(self):
        if not self._reading_active or not self.viewer.doc:
            return
        if self._read_pending_seg:
            cur = (self._read_pending_seg[1], self._read_pending_seg[2], self._read_pending_seg[3])
        else:
            cur = self._read_current_seg
        if self._read_next_timer:
            GLib.source_remove(self._read_next_timer)
            self._read_next_timer = None
        self._read_session_id += 1
        self._reading_paused = False
        self._read_pending_next = False
        self._read_pending_seg = None
        self.services.stop_speech()
        self._update_read_btn()

        if cur and cur[2] + 1 < len(cur[1]):
            page_num, segments, idx = cur
            self._read_segment(self._read_session_id, page_num, segments, idx + 1)
        elif self._read_all and self._reading_page < self.viewer.num_pages:
            nxt = self._reading_page + 1
            self._reading_page = nxt
            self.viewer.scroll_to_page(nxt)
            self._read_page(self._read_session_id, nxt)
        else:
            if self._read_all:
                self.toast("Finished reading document", 2)
            self.stop_reading(quiet=True)

    def restart_reading(self):
        if not self.viewer.doc:
            return
        mode = self._read_all if self._reading_active else True
        self.stop_reading(quiet=True)
        self.start_reading(mode)

    def start_reading(self, read_all: bool = True):
        if not self.viewer.doc:
            return
        if self._read_next_timer:
            GLib.source_remove(self._read_next_timer)
            self._read_next_timer = None
        self._read_session_id += 1
        self._reading_active = True
        self._reading_paused = False
        self._read_pending_next = False
        self._read_pending_seg = None
        self._read_current_seg = None
        self._read_all = bool(read_all)
        self._reading_page = self.viewer.current_page
        self.viewer.clear_read_highlights()
        self._update_read_btn()
        self._read_page(self._read_session_id, self._reading_page)

    @staticmethod
    def _extract_page_segments(page) -> list[tuple[str, list[tuple[float, float, float, float]]]]:
        try:
            raw = page.get_text() or ""
        except Exception:
            return []
        if not raw.strip():
            return []
        char_rects = None
        try:
            ok, rects = page.get_text_layout()
            if ok and rects:
                char_rects = rects
        except Exception:
            char_rects = None

        # Split raw text into sentence spans (preserving indices into char_rects)
        spans: list[tuple[int, int]] = []
        start = 0
        for m in re.finditer(r"[.!?][\"')\]]*(?:\s+|$)", raw):
            end = m.end()
            seg_len = end - start
            if seg_len >= 25 or m.end() == len(raw):
                spans.append((start, end))
                start = end
        if start < len(raw):
            spans.append((start, len(raw)))

        # Break overly long spans (> 240 chars) at natural boundaries
        final_spans: list[tuple[int, int]] = []
        for s, e in spans:
            while e - s > 240:
                window = raw[s:s + 220]
                cut = max(window.rfind("; "), window.rfind(", "), window.rfind(" "))
                if cut < 40:
                    cut = 220
                else:
                    cut += 1
                final_spans.append((s, s + cut))
                s += cut
            if e > s:
                final_spans.append((s, e))

        segments: list[tuple[str, list[tuple[float, float, float, float]]]] = []
        for s, e in final_spans:
            clean = re.sub(r"-\s*\n\s*", "", raw[s:e])
            clean = re.sub(r"\s+", " ", clean).strip()
            if not clean:
                continue
            merged: list[tuple[float, float, float, float]] = []
            if char_rects is not None:
                cur = None
                limit = min(e, len(char_rects))
                for i in range(s, limit):
                    if raw[i].isspace():
                        continue
                    r = char_rects[i]
                    if r.x2 <= r.x1 or r.y2 <= r.y1:
                        continue
                    if cur is not None and abs(r.y1 - cur[1]) <= 4.0 and r.x1 >= cur[0] - 4.0 and (r.x1 - cur[2]) <= 24.0:
                        cur = (min(cur[0], r.x1), min(cur[1], r.y1), max(cur[2], r.x2), max(cur[3], r.y2))
                    else:
                        if cur is not None:
                            merged.append(cur)
                        cur = (r.x1, r.y1, r.x2, r.y2)
                if cur is not None:
                    merged.append(cur)
            segments.append((clean, merged))
        return segments

    def _read_page(self, sid: int, page_num: int):
        if not self._reading_active or sid != self._read_session_id or not self.viewer.doc:
            return
        self._reading_page = page_num
        try:
            segments = self._extract_page_segments(self.viewer.doc.get_page(page_num - 1))
        except Exception:
            segments = []

        if not segments:
            if self._read_all and page_num < self.viewer.num_pages:
                self._schedule_next_page(sid, 0.3)
            else:
                self.toast("No readable text on this page", 2)
                self.stop_reading(quiet=True)
            return

        self._read_segment(sid, page_num, segments, 0)

    def _read_segment(
        self,
        sid: int,
        page_num: int,
        segments: list[tuple[str, list[tuple[float, float, float, float]]]],
        idx: int,
    ):
        if not self._reading_active or sid != self._read_session_id or not self.viewer.doc:
            return
        if self._reading_paused:
            self._read_pending_seg = (sid, page_num, segments, idx)
            return

        self._read_current_seg = (page_num, segments, idx)
        text, active_rects = segments[idx]
        done_rects: list[tuple[float, float, float, float]] = []
        for j in range(idx):
            done_rects.extend(segments[j][1])
        self.viewer.set_read_highlight(page_num, active_rects, done_rects)

        tts_cfg = self.state.get_tts_config()
        pref = tts_cfg.get("pageEngine", "auto")

        def on_status(eng: str, is_fb: bool):
            if idx > 0 and not is_fb:
                return
            def _show():
                if not self._reading_active or sid != self._read_session_id:
                    return False
                names = {"edge": "Edge TTS", "piper": "Piper", "google": "Google TTS", "espeak": "espeak-ng"}
                label = names.get(eng, eng)
                if is_fb:
                    self.toast(f"Fallback to {label} ({pref} unavailable)", 2)
                else:
                    self.toast(f"Reading page {page_num} · {label}", 2)
                return False
            GLib.idle_add(_show)

        def on_done(finished: bool):
            def _after():
                if not self._reading_active or sid != self._read_session_id:
                    return False
                if not finished:
                    self.stop_reading(quiet=True)
                    return False
                completed_done = done_rects + active_rects
                self.viewer.set_read_highlight(page_num, [], completed_done)
                if idx + 1 < len(segments):
                    if self._reading_paused:
                        self._read_pending_seg = (sid, page_num, segments, idx + 1)
                    else:
                        self._read_segment(sid, page_num, segments, idx + 1)
                elif self._read_all and self._reading_page < self.viewer.num_pages:
                    pause_sec = self.state.get_tts_config().get("pagePause", 1.0)
                    if self._reading_paused:
                        self._read_pending_next = True
                    else:
                        self._schedule_next_page(sid, pause_sec)
                else:
                    if self._read_all:
                        self.toast("Finished reading document", 2)
                    self.stop_reading(quiet=True)
                return False
            GLib.idle_add(_after)

        self.services.speak_async(
            text, self.accent, False, mode="page", tts_cfg=tts_cfg,
            on_done=on_done, on_status=on_status,
        )

    def _schedule_next_page(self, sid: int, delay_sec: float):
        if self._read_next_timer:
            GLib.source_remove(self._read_next_timer)
        ms = max(100, int(round(max(0.0, delay_sec) * 1000)))

        def _advance():
            self._read_next_timer = None
            if not self._reading_active or self._reading_paused or sid != self._read_session_id or not self.viewer.doc:
                return False
            nxt = self._reading_page + 1
            if nxt > self.viewer.num_pages:
                self.toast("Finished reading document", 2)
                self.stop_reading(quiet=True)
                return False
            self._reading_page = nxt
            self.viewer.scroll_to_page(nxt)
            self._read_page(sid, nxt)
            return False

        self._read_next_timer = GLib.timeout_add(ms, _advance)

    # ---------- Timer ----------
    def _render_timer(self):
        s = max(0, int(self._timer_sec))
        self.btn_timer.set_label(f"{s // 60:02d}:{s % 60:02d}")
        if self._timer_src:
            self.btn_timer.add_css_class("timer-running")
        else:
            self.btn_timer.remove_css_class("timer-running")
        if self._timer_mode == "countdown" and 0 < s <= 120:
            self.btn_timer.add_css_class("timer-warn")
        else:
            self.btn_timer.remove_css_class("timer-warn")

    def toggle_timer(self):
        if self._timer_src:
            GLib.source_remove(self._timer_src)
            self._timer_src = None
        else:
            self._timer_src = GLib.timeout_add_seconds(1, self._tick_timer)
        self._render_timer()

    def _tick_timer(self):
        if self._timer_mode == "stopwatch":
            self._timer_sec += 1
        else:
            self._timer_sec -= 1
            if self._timer_sec <= 0:
                self._timer_sec = 0
                self._timer_src = None
                self._render_timer()
                self.toast("Timer finished!", 4)
                return False
        self._render_timer()
        return True

    def set_timer_preset(self, val: str):
        if self._timer_src:
            GLib.source_remove(self._timer_src)
            self._timer_src = None
        if val == "stopwatch":
            self._timer_mode, self._timer_sec, self._timer_init = "stopwatch", 0, 0
        elif val == "reset":
            self._timer_sec = self._timer_init
        else:
            sec = int(val)
            self._timer_mode, self._timer_sec, self._timer_init = "countdown", sec, sec
            self.toggle_timer()
        self._render_timer()

    # ---------- Shortcuts ----------
    def _on_key(self, ctrl, keyval, keycode, state):
        ctrl_mod = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift_mod = bool(state & Gdk.ModifierType.SHIFT_MASK)
        name = (Gdk.keyval_name(keyval) or "").lower()

        if ctrl_mod and name == "o":
            self.show_open_dialog()
            return True
        if ctrl_mod and shift_mod and name == "n":
            self._open_second_window()
            return True
        if name == "f11":
            self.toggle_fullscreen()
            return True
        if not self.viewer.doc or self.stack.get_visible_child_name() != "reader":
            return False

        if ctrl_mod and name == "g":
            self.ent_page.grab_focus()
            self.ent_page.select_region(0, -1)
            return True
        if ctrl_mod and name in ("plus", "equal", "kp_add"):
            self.viewer.apply_zoom(self.viewer.scale * 1.15, "custom")
            return True
        if ctrl_mod and name in ("minus", "kp_subtract"):
            self.viewer.apply_zoom(self.viewer.scale / 1.15, "custom")
            return True
        if ctrl_mod and name in ("0", "kp_0"):
            self.viewer.apply_zoom(self.viewer.compute_fit_width(), "fit-width")
            return True
        if ctrl_mod and not shift_mod and name == "z":
            self.viewer.undo()
            return True
        if ctrl_mod and (name == "y" or (shift_mod and name == "z")):
            self.viewer.redo()
            return True

        focus = self.get_focus()
        if isinstance(focus, (Gtk.Entry, Gtk.TextView, Gtk.Text)):
            return False

        if name in ("v", "1"):
            self._set_tool("select"); return True
        if name in ("h", "2"):
            self._set_tool("highlight"); return True
        if name in ("p", "3"):
            self._set_tool("pen"); return True
        if name in ("e", "4"):
            self._set_tool("eraser"); return True
        if name in ("c", "5"):
            self._set_tool("comment"); return True
        if name in ("t", "6"):
            self._set_tool("text"); return True
        if name == "s" and self.viewer.sel_text:
            if self._reading_active:
                self.stop_reading(quiet=True)
            self.services.speak_async(self.viewer.sel_text, self.accent, False, mode="word", tts_cfg=self.state.get_tts_config()); return True
        if name == "escape":
            self.popover.popdown()
            if self.viewer.tool != "select":
                self._set_tool("select")
            return True
        if name == "left":
            self.viewer.scroll_to_page(self.viewer.current_page - 1); return True
        if name == "right":
            self.viewer.scroll_to_page(self.viewer.current_page + 1); return True
        return False

    def _on_close_request(self, *_):
        self.stop_reading(quiet=True)
        self._save_state_now()
        self._flush_comments()
        self.services.stop_speech()
        if self._comment_win:
            self._comment_win.destroy()
            self._comment_win = None
        if self.popover.get_parent() is not None:
            self.popover.unparent()
        self.viewer.close()
        return False


class PDFReaderApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.state = StateStore()
        self.services = Services()
        self._css_provider: Gtk.CssProvider | None = None
        self.connect("startup", self._on_startup)
        self.connect("activate", self._on_activate)
        self.connect("command-line", self._on_command_line)
        self.connect("shutdown", lambda *_: self.services.stop_speech())

    def apply_theme(self, theme: str):
        is_light = theme == "light"
        sm = Adw.StyleManager.get_default()
        sm.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT if is_light else Adw.ColorScheme.FORCE_DARK)
        if self._css_provider is not None:
            self._css_provider.load_from_string((LIGHT_TOKENS if is_light else DARK_TOKENS) + APP_CSS)

    def _on_startup(self, *_):
        self._css_provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self._css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self.apply_theme(self.state.get_prefs().get("theme", "dark"))

    def _next_slot_for(self, path: str | None) -> int:
        used = {w.slot for w in self.get_windows() if isinstance(w, ReaderWindow) and (not path or w.current_file == path)}
        slot = 1
        while slot in used:
            slot += 1
        return slot

    def open_window(self, path: str | None = None, force_slot: int | None = None):
        abs_p = os.path.abspath(path) if path and os.path.isfile(path) else None
        slot = force_slot if force_slot is not None else self._next_slot_for(abs_p)
        win = ReaderWindow(self, slot=slot, initial_file=abs_p)
        win.present()
        return win

    def _on_activate(self, *_):
        wins = [w for w in self.get_windows() if isinstance(w, ReaderWindow)]
        if wins:
            wins[0].present()
        else:
            self.open_window()

    def _on_command_line(self, app, cl):
        args = cl.get_arguments()[1:]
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
                    p = os.path.join(cl.get_cwd(), p)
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


def main():
    sys.exit(PDFReaderApp().run(sys.argv))


if __name__ == "__main__":
    main()
