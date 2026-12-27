"""Ultra-fast, low-RAM virtualized Poppler + Cairo PDF viewer for GTK4.

Uses a single viewport-sized Gtk.DrawingArea + virtual Gtk.Adjustments so even a
1,000-page PDF allocates O(1) widgets and only renders the 1-3 visible pages.
"""

import bisect
from collections import OrderedDict
import math

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Poppler", "0.18")
from gi.repository import Gdk, GLib, Gtk, Poppler

from ink import HIGHLIGHT_COLORS, PEN_COLORS, draw_stroke, erase_hit, neaten_points

PAGE_GAP = 18.0
PAD_Y = 20.0
PAD_X = 24.0


class SurfaceCache:
    """Bounded LRU cache of rendered Cairo ImageSurfaces."""

    def __init__(self, max_items: int = 6):
        self.max_items = max_items
        self._data: OrderedDict[int, tuple[float, str, int, cairo.ImageSurface]] = OrderedDict()

    def get(self, page_num: int):
        item = self._data.get(page_num)
        if item is not None:
            self._data.move_to_end(page_num)
        return item

    def put(self, page_num: int, scale: float, page_filter: str, dpr: int, surface: cairo.ImageSurface):
        old = self._data.pop(page_num, None)
        if old is not None:
            try:
                old[3].finish()
            except Exception:
                pass
        self._data[page_num] = (scale, page_filter, dpr, surface)
        while len(self._data) > self.max_items:
            _, evicted = self._data.popitem(last=False)
            try:
                evicted[3].finish()
            except Exception:
                pass

    def clear(self):
        for _, item in list(self._data.items()):
            try:
                item[3].finish()
            except Exception:
                pass
        self._data.clear()


def render_poppler_surface(page: Poppler.Page, scale: float, page_filter: str, dpr: int) -> cairo.ImageSurface:
    pw, ph = page.get_size()
    w = max(1, int(round(pw * scale * dpr)))
    h = max(1, int(round(ph * scale * dpr)))
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    ctx = cairo.Context(surf)
    ctx.set_source_rgb(1.0, 1.0, 1.0)
    ctx.paint()
    ctx.save()
    ctx.scale(scale * dpr, scale * dpr)
    page.render(ctx)
    ctx.restore()

    if page_filter == "warm":
        ctx.save()
        ctx.set_operator(cairo.OPERATOR_MULTIPLY)
        ctx.set_source_rgb(0.96, 0.91, 0.80)
        ctx.paint()
        ctx.restore()
    elif page_filter == "dark":
        ctx.save()
        ctx.set_operator(cairo.OPERATOR_DIFFERENCE)
        ctx.set_source_rgb(0.91, 0.91, 0.92)
        ctx.paint()
        ctx.restore()
    return surf


def _draw_comment_pin(ctx: cairo.Context, x: float, y: float, has_review: bool):
    r = 12.0
    cy = y - r - 2.0
    ctx.save()
    ctx.set_source_rgba(0, 0, 0, 0.36)
    ctx.arc(x, cy + 2.0, r + 0.5, 0, math.tau)
    ctx.fill()

    if has_review:
        pat = cairo.LinearGradient(x - r, cy - r, x + r, cy + r)
        pat.add_color_stop_rgb(0, 0.39, 0.40, 0.95)
        pat.add_color_stop_rgb(1, 0.02, 0.71, 0.83)
    else:
        pat = cairo.LinearGradient(x - r, cy - r, x + r, cy + r)
        pat.add_color_stop_rgb(0, 0.96, 0.62, 0.04)
        pat.add_color_stop_rgb(1, 0.92, 0.35, 0.05)

    ctx.new_path()
    ctx.arc(x, cy, r, math.radians(135), math.radians(405))
    ctx.line_to(x - r * 0.7, y + 1.0)
    ctx.close_path()
    ctx.set_source(pat)
    ctx.fill_preserve()
    ctx.set_source_rgba(1, 1, 1, 0.92)
    ctx.set_line_width(1.8)
    ctx.stroke()

    ctx.set_source_rgb(1, 1, 1)
    ctx.rectangle(x - 5.0, cy - 3.8, 10.0, 6.2)
    ctx.fill()
    ctx.new_path()
    ctx.move_to(x - 2.8, cy + 2.2)
    ctx.line_to(x - 4.2, cy + 5.0)
    ctx.line_to(x - 0.2, cy + 2.2)
    ctx.close_path()
    ctx.fill()
    ctx.restore()


class ThumbWidget(Gtk.DrawingArea):
    """Lightweight lazy-rendered thumbnail for the sidebar."""

    def __init__(self, viewer: "PDFViewer", page_num: int, scroller: Gtk.ScrolledWindow | None = None):
        super().__init__()
        self.viewer = viewer
        self.page_num = page_num
        self.scroller = scroller
        self._surf = None
        pw, ph = viewer.page_dims[page_num - 1]
        tw = 112
        th = max(40, int(round(tw * ph / max(1.0, pw))))
        self.set_content_width(tw)
        self.set_content_height(th)
        self.add_css_class("thumb-canvas")
        self.set_draw_func(self._on_draw)

    def _on_draw(self, area, ctx, w, h):
        if self._surf is None and self.viewer.doc:
            if self.scroller is not None:
                ok, bounds = self.compute_bounds(self.scroller)
                sh = self.scroller.get_height()
                if ok and sh > 0 and (bounds.get_y() + bounds.get_height() < -200 or bounds.get_y() > sh + 200):
                    return
            page = self.viewer.doc.get_page(self.page_num - 1)
            pw, _ = page.get_size()
            self._surf = render_poppler_surface(page, w / max(1.0, pw), "normal", 1)
        if self._surf is not None:
            ctx.save()
            ctx.scale(w / self._surf.get_width(), h / self._surf.get_height())
            ctx.set_source_surface(self._surf, 0, 0)
            ctx.paint()
            ctx.restore()


class PDFViewer:
    """Single-canvas virtualized Poppler + Cairo PDF viewer."""

    def __init__(self, on_page_change, on_zoom_change, on_undo_change, on_select, on_create_comment, on_open_comment):
        self.on_page_change = on_page_change
        self.on_zoom_change = on_zoom_change
        self.on_undo_change = on_undo_change
        self.on_select = on_select
        self.on_create_comment = on_create_comment
        self.on_open_comment = on_open_comment

        self.doc: Poppler.Document | None = None
        self.num_pages = 0
        self.page_dims: list[tuple[float, float]] = []
        self.page_tops: list[float] = []
        self.page_heights: list[float] = []
        self.page_widths: list[float] = []
        self.total_height = 100.0
        self.max_width = 100.0
        self.cache = SurfaceCache(max_items=6)

        self.current_page = 1
        self.scale = 1.25
        self.zoom_mode = "fit-width"
        self.page_filter = "normal"
        self.zoom_pending = False
        self._zoom_timer = None
        self._resize_timer = None
        self._restoring = False

        # Tool & ink state (temporary, in-memory)
        self.tool = "select"
        self.pen_color = PEN_COLORS[0]
        self.highlight_color = HIGHLIGHT_COLORS[0]
        self.stroke_size = 4.0
        self.neat_pen = True
        self.ink_pen = True
        self.strokes_by_page: dict[int, list[dict]] = {}
        self.undo_stack: list[dict] = []
        self.redo_stack: list[dict] = []

        # Drag state
        self._drag_mode = None
        self._drag_page = 0
        self._drag_start = (0.0, 0.0)
        self._active_stroke = None

        # Selection state
        self.sel_page: int | None = None
        self.sel_region = None
        self.sel_text = ""

        # Read Aloud highlight state (in PDF points)
        self.read_active: tuple[int, list[tuple[float, float, float, float]]] | None = None
        self.read_done_by_page: dict[int, list[tuple[float, float, float, float]]] = {}

        # Comments & persistent text notes
        self.comments: list[dict] = []
        self.text_notes: list[dict] = []
        self._text_preview: dict | None = None
        self.on_texts_change = None
        self.get_text_defaults = lambda: ("#ef4444", 16)
        self.set_text_defaults = lambda _c, _s: None

        # Single viewport-sized DrawingArea + virtual scrollbars
        self.vadj = Gtk.Adjustment(value=0, lower=0, upper=100, step_increment=48, page_increment=500, page_size=100)
        self.hadj = Gtk.Adjustment(value=0, lower=0, upper=100, step_increment=40, page_increment=400, page_size=100)
        self.vadj.connect("value-changed", self._on_scroll)
        self.hadj.connect("value-changed", lambda *_: self.canvas.queue_draw())

        self.canvas = Gtk.DrawingArea()
        self.canvas.set_hexpand(True)
        self.canvas.set_vexpand(True)
        self.canvas.add_css_class("viewer-bg")
        self.canvas.set_draw_func(self._on_draw)
        self.canvas.connect("resize", self._on_resize)

        self.vbar = Gtk.Scrollbar(orientation=Gtk.Orientation.VERTICAL, adjustment=self.vadj)
        self.hbar = Gtk.Scrollbar(orientation=Gtk.Orientation.HORIZONTAL, adjustment=self.hadj)

        self.scrolled = Gtk.Grid()
        self.scrolled.set_hexpand(True)
        self.scrolled.set_vexpand(True)
        self.scrolled.attach(self.canvas, 0, 0, 1, 1)
        self.scrolled.attach(self.vbar, 1, 0, 1, 1)
        self.scrolled.attach(self.hbar, 0, 1, 1, 1)

        # Mouse wheel scroll + Ctrl+Wheel zoom
        scroll_ctrl = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.HORIZONTAL
        )
        scroll_ctrl.connect("scroll", self._on_wheel)
        self.canvas.add_controller(scroll_ctrl)

        # Click (pins + double-click word select)
        click = Gtk.GestureClick.new()
        click.set_button(1)
        click.connect("pressed", self._on_click)
        self.canvas.add_controller(click)

        # Drag (select, pen, highlighter, eraser)
        drag = Gtk.GestureDrag.new()
        drag.set_button(1)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.canvas.add_controller(drag)

    def _recompute_layout(self):
        self.page_tops.clear()
        self.page_heights.clear()
        self.page_widths.clear()
        y = PAD_Y
        mw = 0.0
        for pw, ph in self.page_dims:
            sw = max(1.0, pw * self.scale)
            sh = max(1.0, ph * self.scale)
            self.page_tops.append(y)
            self.page_widths.append(sw)
            self.page_heights.append(sh)
            if sw > mw:
                mw = sw
            y += sh + PAGE_GAP
        self.total_height = max(1.0, y + PAD_Y * 2)
        self.max_width = max(1.0, mw + PAD_X * 2)
        self._sync_adjustments()

    def _sync_adjustments(self):
        vw = max(1, self.canvas.get_width())
        vh = max(1, self.canvas.get_height())
        v_upper = max(float(vh), self.total_height)
        h_upper = max(float(vw), self.max_width)
        self.vadj.configure(
            min(self.vadj.get_value(), v_upper - vh),
            0.0, v_upper, 56.0, max(100.0, vh * 0.85), float(vh),
        )
        self.hadj.configure(
            min(self.hadj.get_value(), h_upper - vw),
            0.0, h_upper, 48.0, max(100.0, vw * 0.85), float(vw),
        )
        self.hbar.set_visible(self.max_width > vw + 1)

    def _page_rect_in_view(self, idx: int) -> tuple[float, float, float, float]:
        vw = max(1.0, float(self.canvas.get_width()))
        pw = self.page_widths[idx]
        ph = self.page_heights[idx]
        if self.max_width <= vw:
            x = (vw - pw) * 0.5
        else:
            x = PAD_X - self.hadj.get_value() + (self.max_width - PAD_X * 2 - pw) * 0.5
        y = self.page_tops[idx] - self.vadj.get_value()
        return x, y, pw, ph

    def _hit_page(self, vx: float, vy: float):
        if not self.page_tops:
            return None
        doc_y = vy + self.vadj.get_value()
        idx = bisect.bisect_right(self.page_tops, doc_y) - 1
        if 0 <= idx < self.num_pages:
            px, py, pw, ph = self._page_rect_in_view(idx)
            if px <= vx <= px + pw and py <= vy <= py + ph:
                return idx + 1, vx - px, vy - py, pw, ph
        return None

    def _hit_pin(self, page_num: int, lx: float, ly: float, pw: float, ph: float):
        for c in reversed(self.comments_for_page(page_num)):
            px, py = c["x"] * pw, c["y"] * ph
            if (lx - px) ** 2 + (ly - (py - 12.0)) ** 2 <= 16.0 ** 2:
                return c
        return None

    def load(self, doc: Poppler.Document, saved_page: int = 1, saved_zoom="fit-width"):
        self.cache.clear()
        self.strokes_by_page.clear()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.clear_selection()
        self.clear_read_highlights()
        self.on_undo_change(False, False)

        self.doc = doc
        self.num_pages = doc.get_n_pages()
        self.page_dims = [doc.get_page(i).get_size() for i in range(self.num_pages)]

        target = max(1, min(self.num_pages, int(saved_page or 1)))
        self.current_page = target

        if saved_zoom == "fit-width" or not isinstance(saved_zoom, (int, float)):
            self.zoom_mode = "fit-width"
            self.scale = self.compute_fit_width()
        else:
            self.zoom_mode = "custom"
            self.scale = max(0.4, min(3.5, float(saved_zoom)))

        self._recompute_layout()
        self.on_zoom_change(self.zoom_mode, self.scale)
        self._restoring = True
        self.scroll_to_page(target)
        GLib.idle_add(self._finish_restore, target)

    def _finish_restore(self, target: int):
        if not self.doc:
            return False
        if self.zoom_mode == "fit-width":
            self.scale = self.compute_fit_width()
            self._recompute_layout()
            self.on_zoom_change(self.zoom_mode, self.scale)
        self.scroll_to_page(target)
        self.canvas.queue_draw()
        GLib.timeout_add(200, self._clear_restoring)
        return False

    def _clear_restoring(self):
        self._restoring = False
        return False

    def _on_resize(self, area, w, h):
        if not self.doc:
            return
        self._sync_adjustments()
        if self.zoom_mode == "fit-width":
            if self._resize_timer:
                GLib.source_remove(self._resize_timer)
            self._resize_timer = GLib.timeout_add(120, self._refit_after_resize)

    def _refit_after_resize(self):
        self._resize_timer = None
        if self.doc and self.zoom_mode == "fit-width":
            self.apply_zoom(self.compute_fit_width(), "fit-width")
        return False

    def compute_fit_width(self) -> float:
        if not self.page_dims:
            return 1.2
        vw = self.canvas.get_width()
        avail = max(360, vw - int(PAD_X * 2) - 8) if vw > 200 else 920
        pw = self.page_dims[self.current_page - 1][0]
        return max(0.4, min(3.0, avail / max(1.0, pw)))

    def apply_zoom(self, new_scale: float, mode: str = "custom", immediate: bool = False):
        if not self.doc:
            return
        clamped = max(0.4, min(3.5, float(new_scale)))
        if abs(clamped - self.scale) < 0.005 and mode == self.zoom_mode:
            return
        ratio = self.vadj.get_value() / max(1.0, self.total_height)
        self.zoom_mode = mode
        self.scale = clamped
        self.clear_selection()
        self._recompute_layout()
        self.vadj.set_value(ratio * self.total_height)
        self.on_zoom_change(self.zoom_mode, self.scale)
        self.canvas.queue_draw()

        if self._zoom_timer:
            GLib.source_remove(self._zoom_timer)
            self._zoom_timer = None
        if immediate:
            self.zoom_pending = False
            self.canvas.queue_draw()
        else:
            self.zoom_pending = True
            self._zoom_timer = GLib.timeout_add(110, self._commit_zoom)

    def _commit_zoom(self):
        self._zoom_timer = None
        self.zoom_pending = False
        self.canvas.queue_draw()
        return False

    def _on_draw(self, area, ctx: cairo.Context, vw: int, vh: int):
        if not self.doc or vw < 2 or vh < 2 or not self.page_tops:
            return
        scroll_y = self.vadj.get_value()
        dpr = max(1, min(2, self.canvas.get_scale_factor()))

        first = max(0, bisect.bisect_right(self.page_tops, scroll_y) - 1)
        for idx in range(first, self.num_pages):
            top = self.page_tops[idx]
            if top > scroll_y + vh + 40:
                break
            ph = self.page_heights[idx]
            if top + ph < scroll_y - 40:
                continue

            page_num = idx + 1
            px, py, pw, _ = self._page_rect_in_view(idx)

            # Soft page shadow
            ctx.save()
            ctx.set_source_rgba(0, 0, 0, 0.32)
            ctx.rectangle(px + 2, py + 4, pw, ph)
            ctx.fill()
            ctx.restore()

            cached = self.cache.get(page_num)
            need_exact = (
                cached is None
                or abs(cached[0] - self.scale) > 0.002
                or cached[1] != self.page_filter
                or cached[2] != dpr
            )
            if need_exact and not self.zoom_pending:
                page = self.doc.get_page(idx)
                surf = render_poppler_surface(page, self.scale, self.page_filter, dpr)
                self.cache.put(page_num, self.scale, self.page_filter, dpr, surf)
                cached = (self.scale, self.page_filter, dpr, surf)

            ctx.save()
            ctx.translate(px, py)
            ctx.rectangle(0, 0, pw, ph)
            ctx.clip()

            if cached is not None:
                surf = cached[3]
                ctx.save()
                ctx.scale(pw / surf.get_width(), ph / surf.get_height())
                ctx.set_source_surface(surf, 0, 0)
                ctx.paint()
                ctx.restore()
            else:
                ctx.set_source_rgb(*(0.09, 0.10, 0.12) if self.page_filter == "dark" else (0.96, 0.96, 0.97))
                ctx.paint()

            # Read Aloud highlights (done = soft green, active = bright amber + underline)
            done_rects = self.read_done_by_page.get(page_num)
            if done_rects:
                ctx.save()
                ctx.set_source_rgba(0.13, 0.77, 0.37, 0.22)
                for x1, y1, x2, y2 in done_rects:
                    ctx.rectangle(x1 * self.scale, y1 * self.scale, (x2 - x1) * self.scale, (y2 - y1) * self.scale)
                ctx.fill()
                ctx.restore()

            if self.read_active and self.read_active[0] == page_num:
                act_rects = self.read_active[1]
                if act_rects:
                    ctx.save()
                    ctx.set_source_rgba(0.98, 0.80, 0.08, 0.38)
                    for x1, y1, x2, y2 in act_rects:
                        ctx.rectangle(x1 * self.scale, y1 * self.scale, (x2 - x1) * self.scale, (y2 - y1) * self.scale)
                    ctx.fill()
                    ctx.set_source_rgba(0.96, 0.62, 0.04, 0.90)
                    for x1, y1, x2, y2 in act_rects:
                        ctx.rectangle(x1 * self.scale, y2 * self.scale - 2.0, (x2 - x1) * self.scale, 2.0)
                    ctx.fill()
                    ctx.restore()

            # Selection highlight
            if self.sel_page == page_num and self.sel_region is not None:
                ctx.save()
                ctx.set_source_rgba(0.39, 0.40, 0.95, 0.32)
                for i in range(self.sel_region.num_rectangles()):
                    r = self.sel_region.get_rectangle(i)
                    ctx.rectangle(r.x, r.y, r.width, r.height)
                ctx.fill()
                ctx.restore()

            # Temporary ink strokes
            strokes = self.strokes_by_page.get(page_num)
            if strokes:
                for s in strokes:
                    draw_stroke(ctx, s, pw, ph, self.scale)

            # Persistent text notes
            for tn in self.text_notes:
                if tn.get("page") == page_num:
                    if self._text_preview and self._text_preview.get("replace") is tn:
                        continue
                    draw_stroke(ctx, {
                        "tool": "text",
                        "text": tn.get("text", ""),
                        "x": tn.get("x", 0.1),
                        "y": tn.get("y", 0.1),
                        "color": tn.get("color", "#ef4444"),
                        "size": tn.get("size", 16),
                    }, pw, ph, self.scale)

            # Live preview while typing/editing text
            if self._text_preview and self._text_preview.get("page") == page_num and self._text_preview.get("text"):
                draw_stroke(ctx, {
                    "tool": "text",
                    "text": self._text_preview["text"],
                    "x": self._text_preview["x"],
                    "y": self._text_preview["y"],
                    "color": self._text_preview["color"],
                    "size": self._text_preview["size"],
                }, pw, ph, self.scale)

            # Comment pins
            for c in self.comments_for_page(page_num):
                _draw_comment_pin(ctx, c["x"] * pw, c["y"] * ph, bool(c.get("review")))

            ctx.restore()

    def _on_wheel(self, ctrl, dx, dy):
        state = ctrl.get_current_event_state()
        if state & Gdk.ModifierType.CONTROL_MASK:
            factor = 1.12 if dy < 0 else (1.0 / 1.12)
            self.apply_zoom(self.scale * factor, "custom")
            return True
        self.vadj.set_value(self.vadj.get_value() + dy * 64.0)
        if dx:
            self.hadj.set_value(self.hadj.get_value() + dx * 48.0)
        return True

    def _on_scroll(self, vadj):
        self.canvas.queue_draw()
        if not self.page_tops:
            return
        mid = vadj.get_value() + vadj.get_page_size() * 0.35
        idx = max(0, min(self.num_pages - 1, bisect.bisect_right(self.page_tops, mid) - 1))
        page = idx + 1
        if page != self.current_page:
            self.current_page = page
            if not self._restoring:
                self.on_page_change(page)

    def scroll_to_page(self, page_num: int):
        if not self.page_tops:
            return
        p = max(1, min(self.num_pages, int(page_num)))
        self.current_page = p
        self.vadj.set_value(max(0.0, self.page_tops[p - 1] - 14.0))
        self.on_page_change(p)

    # ---------- Input ----------
    def _on_click(self, gesture, n_press, vx, vy):
        hit = self._hit_page(vx, vy)
        if not hit:
            return
        page_num, lx, ly, pw, ph = hit
        pin = self._hit_pin(page_num, lx, ly, pw, ph)
        if pin is not None and n_press == 1:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.on_open_comment(pin["id"])
            return
        if n_press == 2 and self.tool == "select" and self.doc:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            page = self.doc.get_page(page_num - 1)
            rect = Poppler.Rectangle()
            rect.x1 = rect.x2 = lx / self.scale
            rect.y1 = rect.y2 = ly / self.scale
            text = (page.get_selected_text(Poppler.SelectionStyle.WORD, rect) or "").strip()
            if text:
                reg = page.get_selected_region(self.scale, Poppler.SelectionStyle.WORD, rect)
                self.set_selection(page_num, reg, text)
                self.on_select(text, self.canvas, vx, vy, True)

    def _on_drag_begin(self, gesture, vx, vy):
        hit = self._hit_page(vx, vy)
        if not hit:
            self._drag_mode = None
            return
        page_num, lx, ly, pw, ph = hit
        if self._hit_pin(page_num, lx, ly, pw, ph) is not None:
            self._drag_mode = None
            return

        self._drag_page = page_num
        self._drag_start = (lx, ly)
        if self.tool == "comment":
            self._drag_mode = None
            self.on_create_comment(page_num, max(0.03, min(0.97, lx / pw)), max(0.05, min(0.97, ly / ph)))
            return
        if self.tool == "text":
            self._drag_mode = None
            nx = max(0.02, min(0.95, lx / pw))
            ny = max(0.03, min(0.96, ly / ph))
            hit = self._find_text_note_at(page_num, nx, ny)
            if hit is not None:
                self.prompt_text_at(page_num, hit["x"], hit["y"], existing=hit)
            else:
                self.prompt_text_at(page_num, nx, ny)
            return
        if self.tool == "select":
            self._drag_mode = "select"
            self.clear_selection()
            return
        if self.tool == "eraser":
            self._drag_mode = "erase"
            self.erase_at(page_num, lx / pw, ly / ph)
            return

        self._drag_mode = "draw"
        dev = gesture.get_device()
        is_stylus = bool(dev and dev.get_source() == Gdk.InputSource.PEN)
        stroke = {
            "tool": self.tool,
            "color": self.highlight_color if self.tool == "highlight" else self.pen_color,
            "width": self.stroke_size,
            "ink": self.tool == "pen" and self.ink_pen,
            "has_pressure": is_stylus,
            "points": [(lx / pw, ly / ph, 0.5)],
        }
        self._active_stroke = stroke
        self.strokes_by_page.setdefault(page_num, []).append(stroke)
        self.canvas.queue_draw()

    def _on_drag_update(self, gesture, ox, oy):
        if not self._drag_mode or not self._drag_page:
            return
        idx = self._drag_page - 1
        pw, ph = self.page_widths[idx], self.page_heights[idx]
        sx, sy = self._drag_start
        lx, ly = max(0.0, min(pw, sx + ox)), max(0.0, min(ph, sy + oy))

        if self._drag_mode == "select" and self.doc:
            if abs(ox) < 3 and abs(oy) < 3:
                return
            page = self.doc.get_page(idx)
            rect = Poppler.Rectangle()
            rect.x1, rect.y1 = sx / self.scale, sy / self.scale
            rect.x2, rect.y2 = lx / self.scale, ly / self.scale
            reg = page.get_selected_region(self.scale, Poppler.SelectionStyle.GLYPH, rect)
            text = (page.get_selected_text(Poppler.SelectionStyle.GLYPH, rect) or "").strip()
            self.set_selection(self._drag_page, reg, text)
        elif self._drag_mode == "erase":
            self.erase_at(self._drag_page, lx / pw, ly / ph)
        elif self._drag_mode == "draw" and self._active_stroke is not None:
            nx, ny = lx / pw, ly / ph
            last = self._active_stroke["points"][-1]
            if (nx - last[0]) ** 2 + (ny - last[1]) ** 2 < 0.0000018:
                return
            self._active_stroke["points"].append((nx, ny, 0.5))
            self.canvas.queue_draw()

    def _on_drag_end(self, gesture, ox, oy):
        mode = self._drag_mode
        page_num = self._drag_page
        self._drag_mode = None
        if mode == "select" and self.sel_text and self.sel_page == page_num and (abs(ox) >= 3 or abs(oy) >= 3):
            px, py, _, _ = self._page_rect_in_view(page_num - 1)
            sx, sy = self._drag_start
            self.on_select(self.sel_text, self.canvas, px + sx + ox * 0.5, py + min(sy, sy + oy), False)
        elif mode == "draw" and self._active_stroke is not None:
            s = self._active_stroke
            self._active_stroke = None
            if len(s["points"]) == 1:
                p0 = s["points"][0]
                s["points"].append((p0[0] + 0.0005, p0[1] + 0.0005, p0[2]))
            elif s["tool"] == "pen" and self.neat_pen:
                s["points"] = neaten_points(s["points"])
            self.push_undo({"type": "add", "page": page_num, "stroke": s})
            self.canvas.queue_draw()

    # ---------- Helpers ----------
    def set_filter(self, page_filter: str):
        self.page_filter = page_filter if page_filter in ("normal", "warm", "dark") else "normal"
        self.cache.clear()
        self.canvas.queue_draw()

    def set_tool(self, tool: str):
        self.tool = tool
        cursors = {"select": "text", "pen": "crosshair", "highlight": "crosshair", "eraser": "cell", "text": "text", "comment": "copy"}
        self.canvas.set_cursor(Gdk.Cursor.new_from_name(cursors.get(tool, "default"), None))
        if tool != "select":
            self.clear_selection()

    def set_selection(self, page_num: int, region, text: str):
        self.sel_page = page_num
        self.sel_region = region
        self.sel_text = text
        self.canvas.queue_draw()

    def clear_selection(self):
        self.sel_page = None
        self.sel_region = None
        self.sel_text = ""
        self.canvas.queue_draw()

    def set_read_highlight(
        self,
        page_num: int,
        active_rects: list[tuple[float, float, float, float]],
        done_rects: list[tuple[float, float, float, float]] | None = None,
    ):
        self.read_active = (page_num, active_rects) if active_rects else None
        if done_rects is not None:
            self.read_done_by_page[page_num] = list(done_rects)
        self.canvas.queue_draw()

        if active_rects and self.page_tops and 1 <= page_num <= len(self.page_tops):
            idx = page_num - 1
            page_top = self.page_tops[idx]
            y1 = page_top + min(r[1] for r in active_rects) * self.scale
            y2 = page_top + max(r[3] for r in active_rects) * self.scale
            cur = self.vadj.get_value()
            vh = self.vadj.get_page_size()
            if vh > 100 and (y1 < cur + 28 or y2 > cur + vh - 28):
                target = max(0.0, min(max(0.0, self.vadj.get_upper() - vh), y1 - vh * 0.35))
                self.vadj.set_value(target)

    def clear_read_highlights(self):
        self.read_active = None
        self.read_done_by_page.clear()
        self.canvas.queue_draw()

    def set_text_notes(self, items: list[dict]):
        self.text_notes = list(items or [])
        self.canvas.queue_draw()

    def _find_text_note_at(self, page_num: int, nx: float, ny: float) -> dict | None:
        for tn in reversed(self.text_notes):
            if tn.get("page") != page_num:
                continue
            dx = nx - float(tn.get("x", 0.0))
            dy = ny - float(tn.get("y", 0.0))
            span = max(0.14, len(str(tn.get("text", ""))) * 0.011)
            if -0.02 <= dx <= span and -0.02 <= dy <= 0.05:
                return tn
        return None

    def prompt_text_at(self, page_num: int, nx: float, ny: float, existing: dict | None = None):
        top = self.canvas.get_root()
        def_color, def_size = self.get_text_defaults()
        cur_color = [existing.get("color", def_color) if existing else def_color]

        dlg = Gtk.Window(
            title="Edit text on page" if existing else "Type on page",
            transient_for=top if isinstance(top, Gtk.Window) else None,
            modal=False,
        )
        dlg.set_default_size(380, 160)
        dlg.set_resizable(False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(14); box.set_margin_bottom(14)
        box.set_margin_start(16); box.set_margin_end(16)
        ent = Gtk.Entry(text=existing.get("text", "") if existing else "", placeholder_text="Type text to place on PDF…")
        box.append(ent)

        opts_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        spin_sz = Gtk.SpinButton.new_with_range(10, 40, 1)
        spin_sz.set_value(float(existing.get("size", def_size) if existing else def_size))

        def refresh_preview(*_):
            self._text_preview = {
                "replace": existing,
                "page": page_num,
                "x": nx,
                "y": ny,
                "text": ent.get_text().strip(),
                "color": cur_color[0],
                "size": int(spin_sz.get_value()),
            }
            self.canvas.queue_draw()

        def clear_preview(*_):
            self._text_preview = None
            self.canvas.queue_draw()

        for col in PEN_COLORS:
            sb = Gtk.Button()
            sb.set_size_request(24, 24)
            sb.set_tooltip_text(col)
            prov = Gtk.CssProvider()
            prov.load_from_string(f"button {{ background: {col}; border-radius: 99px; min-width: 22px; min-height: 22px; padding: 0; }}")
            sb.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            sb.connect("clicked", lambda _b, c=col: (cur_color.__setitem__(0, c), refresh_preview()))
            opts_row.append(sb)
        lbl_sz = Gtk.Label(label="Size:")
        lbl_sz.set_margin_start(8)
        opts_row.append(lbl_sz)
        opts_row.append(spin_sz)
        box.append(opts_row)

        ent.connect("changed", refresh_preview)
        spin_sz.connect("value-changed", refresh_preview)
        dlg.connect("close-request", lambda *_: (clear_preview(), False)[1])
        refresh_preview()

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_halign(Gtk.Align.END)
        b_del = Gtk.Button(label="Delete" if existing else "Cancel")
        b_ok = Gtk.Button(label="Save" if existing else "Place")
        b_ok.add_css_class("suggested-action")
        row.append(b_del); row.append(b_ok)
        box.append(row)
        dlg.set_content(box) if hasattr(dlg, "set_content") else dlg.set_child(box)

        def submit(*_):
            txt = ent.get_text().strip()
            sz = int(spin_sz.get_value())
            col = cur_color[0]
            self.set_text_defaults(col, sz)
            dlg.close()
            if not txt:
                if existing and existing in self.text_notes:
                    self.text_notes.remove(existing)
            elif existing is not None:
                existing["text"] = txt
                existing["color"] = col
                existing["size"] = sz
            else:
                import time as _t
                self.text_notes.append({
                    "id": f"t-{int(_t.time() * 1000)}",
                    "page": page_num,
                    "x": nx,
                    "y": ny,
                    "text": txt,
                    "color": col,
                    "size": sz,
                })
            if self.on_texts_change:
                self.on_texts_change(self.text_notes)
            self.canvas.queue_draw()

        def on_del(*_):
            dlg.close()
            if existing and existing in self.text_notes:
                self.text_notes.remove(existing)
                if self.on_texts_change:
                    self.on_texts_change(self.text_notes)
                self.canvas.queue_draw()

        b_del.connect("clicked", on_del)
        b_ok.connect("clicked", submit)
        ent.connect("activate", submit)
        dlg.present()
        ent.grab_focus()

    def push_undo(self, act: dict):
        self.undo_stack.append(act)
        self.redo_stack.clear()
        self.on_undo_change(True, False)

    def erase_at(self, page_num: int, nx: float, ny: float):
        arr = self.strokes_by_page.get(page_num)
        if not arr:
            return
        hit = erase_hit(arr, nx, ny)
        if hit:
            idx, removed = hit
            self.push_undo({"type": "remove", "page": page_num, "index": idx, "stroke": removed})
            self.canvas.queue_draw()

    def undo(self):
        if not self.undo_stack:
            return
        act = self.undo_stack.pop()
        p = act["page"]
        arr = self.strokes_by_page.setdefault(p, [])
        if act["type"] == "add" and act["stroke"] in arr:
            arr.remove(act["stroke"])
        elif act["type"] == "remove":
            arr.insert(act["index"], act["stroke"])
        elif act["type"] == "clear":
            self.strokes_by_page[p] = list(act["prev"])
        self.redo_stack.append(act)
        self.canvas.queue_draw()
        self.on_undo_change(bool(self.undo_stack), bool(self.redo_stack))

    def redo(self):
        if not self.redo_stack:
            return
        act = self.redo_stack.pop()
        p = act["page"]
        arr = self.strokes_by_page.setdefault(p, [])
        if act["type"] == "add":
            arr.append(act["stroke"])
        elif act["type"] == "remove" and act["index"] < len(arr):
            arr.pop(act["index"])
        elif act["type"] == "clear":
            self.strokes_by_page[p] = []
        self.undo_stack.append(act)
        self.canvas.queue_draw()
        self.on_undo_change(bool(self.undo_stack), bool(self.redo_stack))

    def clear_current_page(self) -> bool:
        arr = self.strokes_by_page.get(self.current_page)
        if not arr:
            return False
        self.push_undo({"type": "clear", "page": self.current_page, "prev": list(arr)})
        self.strokes_by_page[self.current_page] = []
        self.canvas.queue_draw()
        return True

    def set_comments(self, items: list[dict]):
        self.comments = list(items)
        self.canvas.queue_draw()

    def comments_for_page(self, page_num: int) -> list[dict]:
        return [c for c in self.comments if c.get("page") == page_num]

    def redraw_page(self, page_num: int):
        self.canvas.queue_draw()

    def close(self):
        self.cache.clear()
        self.doc = None
        self.num_pages = 0
