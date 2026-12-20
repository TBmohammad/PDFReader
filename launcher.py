#!/usr/bin/env python3
"""Sleek GTK4/Libadwaita version chooser for PDFReader (Pretty vs Efficient)."""

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def exec_edition(edition: str, forward_args: list[str]):
    target = BASE_DIR / edition / "pdf_reader.py"
    if not target.is_file():
        print(f"Error: {target} not found", file=sys.stderr)
        sys.exit(1)
    os.execv(sys.executable, [sys.executable, "-B", "-u", str(target), *forward_args])


def main():
    args = sys.argv[1:]
    forward = []
    forced = None
    for a in args:
        if a in ("--pretty", "--webkit"):
            forced = "pretty"
        elif a in ("--efficient", "--native"):
            forced = "efficient"
        else:
            forward.append(a)

    if forced:
        exec_edition(forced, forward)

    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Adw, Gdk, Gtk

    chosen = {"edition": None}

    css = """
    window, .background {
      background-color: #0b0d12;
      background-image:
        radial-gradient(ellipse 460px 260px at 50% 10%, rgba(99, 102, 241, 0.16), transparent 70%),
        radial-gradient(ellipse 360px 220px at 85% 90%, rgba(6, 182, 212, 0.10), transparent 70%);
      color: #f1f4f9;
      font-family: "Inter", "Cantarell", "Ubuntu", sans-serif;
    }
    headerbar {
      background: transparent;
      box-shadow: none;
      border: none;
      min-height: 32px;
    }
    .chooser-title {
      font-size: 22px;
      font-weight: 800;
      letter-spacing: -0.4px;
    }
    .chooser-sub {
      font-size: 13px;
      color: #94a0b8;
    }
    button.edition-card {
      background-color: #13161e;
      border: 1px solid rgba(255, 255, 255, 0.10);
      border-radius: 14px;
      padding: 16px 18px;
      color: #f1f4f9;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.05);
    }
    button.edition-card:hover {
      background-color: #1a1f2b;
      border-color: rgba(99, 102, 241, 0.65);
      box-shadow: 0 10px 28px rgba(99, 102, 241, 0.22);
    }
    button.edition-card.featured {
      border-color: rgba(99, 102, 241, 0.42);
      background-image: linear-gradient(135deg, rgba(99, 102, 241, 0.13), rgba(6, 182, 212, 0.05));
    }
    button.edition-card.featured:hover {
      border-color: #6366f1;
      background-image: linear-gradient(135deg, rgba(99, 102, 241, 0.22), rgba(6, 182, 212, 0.09));
    }
    .ed-name {
      font-size: 15.5px;
      font-weight: 700;
    }
    .ed-desc {
      font-size: 12px;
      color: #94a0b8;
    }
    .ed-badge {
      font-size: 10.5px;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 999px;
      background-color: rgba(99, 102, 241, 0.22);
      color: #a5b4fc;
    }
    .ed-badge.green {
      background-color: rgba(34, 197, 94, 0.18);
      color: #4ade80;
    }
    .ed-hint {
      font-size: 11px;
      color: #64748b;
    }
    """

    class ChooserApp(Adw.Application):
        def __init__(self):
            super().__init__(application_id="dev.local.PDFReader.launcher")
            self.connect("activate", self._on_activate)

        def _on_activate(self, _app):
            Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            prov = Gtk.CssProvider()
            prov.load_from_string(css)
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

            win = Adw.ApplicationWindow(application=self)
            win.set_title("PDFReader")
            win.set_default_size(450, -1)
            win.set_resizable(False)

            tv = Adw.ToolbarView()
            hb = Adw.HeaderBar()
            hb.set_show_title(False)
            tv.add_top_bar(hb)

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            box.set_margin_top(4)
            box.set_margin_bottom(24)
            box.set_margin_start(24)
            box.set_margin_end(24)

            head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
            head.set_halign(Gtk.Align.CENTER)
            logo = Gtk.Image.new_from_file(str(BASE_DIR / "icon.svg"))
            logo.set_pixel_size(46)
            head.append(logo)
            tbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            t = Gtk.Label(label="PDFReader"); t.add_css_class("chooser-title"); t.set_xalign(0)
            s = Gtk.Label(label="Choose which edition to launch"); s.add_css_class("chooser-sub"); s.set_xalign(0)
            tbox.append(t); tbox.append(s)
            head.append(tbox)
            box.append(head)

            def pick(edition):
                chosen["edition"] = edition
                self.quit()

            def make_card(edition, title, badge_text, badge_cls, desc, featured=False):
                btn = Gtk.Button()
                btn.add_css_class("edition-card")
                if featured:
                    btn.add_css_class("featured")
                inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
                top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                nm = Gtk.Label(label=title); nm.add_css_class("ed-name"); nm.set_xalign(0); nm.set_hexpand(True)
                bg = Gtk.Label(label=badge_text); bg.add_css_class("ed-badge")
                if badge_cls:
                    bg.add_css_class(badge_cls)
                bg.set_valign(Gtk.Align.CENTER)
                top.append(nm); top.append(bg)
                ds = Gtk.Label(label=desc); ds.add_css_class("ed-desc"); ds.set_xalign(0); ds.set_wrap(True)
                inner.append(top); inner.append(ds)
                btn.set_child(inner)
                btn.connect("clicked", lambda *_: pick(edition))
                return btn

            box.append(make_card(
                "pretty",
                "1. Pretty (WebKit)",
                "~355 MB RAM",
                "",
                "Glassmorphic UI, ultra-smooth PDF.js text selection, and perfect-freehand ink.",
                featured=True,
            ))
            box.append(make_card(
                "efficient",
                "2. Efficient (Native)",
                "~185 MB RAM · 1 proc",
                "green",
                "Native GTK4 + Poppler + Cairo. ~50% less RAM, instant rendering, single process.",
                featured=False,
            ))

            hint = Gtk.Label(label="Both editions share your recent files, saved pages, notes & AI settings.  (Keys: 1 / 2 / Esc)")
            hint.add_css_class("ed-hint")
            hint.set_justify(Gtk.Justification.CENTER)
            hint.set_wrap(True)
            hint.set_margin_top(2)
            box.append(hint)

            credit = Gtk.Label()
            credit.set_markup(
                'Built by <a href="https://github.com/TBmohammad">github.com/TBmohammad</a>'
                '  ·  <a href="https://github.com/TBmohammad/PDFReader">GitHub Repository</a>'
            )
            credit.add_css_class("ed-hint")
            credit.set_justify(Gtk.Justification.CENTER)
            credit.set_wrap(True)
            box.append(credit)

            kc = Gtk.EventControllerKey.new()
            def on_key(_c, keyval, _code, _state):
                k = (Gdk.keyval_name(keyval) or "").lower()
                if k in ("1", "kp_1", "return", "kp_enter"):
                    pick("pretty"); return True
                if k in ("2", "kp_2"):
                    pick("efficient"); return True
                if k == "escape":
                    self.quit(); return True
                return False
            kc.connect("key-pressed", on_key)
            win.add_controller(kc)

            tv.set_content(box)
            win.set_content(tv)
            win.present()

    ChooserApp().run(["PDFReader"])
    if chosen["edition"]:
        exec_edition(chosen["edition"], forward)


if __name__ == "__main__":
    main()
