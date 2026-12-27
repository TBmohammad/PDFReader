"""Lightweight temporary ink engine for Cairo: Neat smoothing + natural variable-width Ink."""

import math
import cairo

PEN_COLORS = ["#ef4444", "#3b82f6", "#111827", "#10b981", "#a855f7"]
HIGHLIGHT_COLORS = ["#fde047", "#86efac", "#f9a8d4", "#93c5fd", "#fdba74"]


def hex_to_rgb(color: str) -> tuple[float, float, float]:
    c = (color or "#ef4444").lstrip("#")
    if len(c) != 6:
        return (0.94, 0.27, 0.27)
    return (int(c[0:2], 16) / 255.0, int(c[2:4], 16) / 255.0, int(c[4:6], 16) / 255.0)


def dist_to_seg_sq(px, py, vx, vy, wx, wy) -> float:
    dx, dy = wx - vx, wy - vy
    l2 = dx * dx + dy * dy
    if l2 == 0.0:
        return (px - vx) ** 2 + (py - vy) ** 2
    t = max(0.0, min(1.0, ((px - vx) * dx + (py - vy) * dy) / l2))
    return (px - (vx + t * dx)) ** 2 + (py - (vy + t * dy)) ** 2


def _rdp(pts: list[tuple[float, float, float]], eps_sq: float) -> list[tuple[float, float, float]]:
    if len(pts) <= 2:
        return pts
    fx, fy, _ = pts[0]
    lx, ly, _ = pts[-1]
    max_d, idx = -1.0, 0
    for i in range(1, len(pts) - 1):
        d = dist_to_seg_sq(pts[i][0], pts[i][1], fx, fy, lx, ly)
        if d > max_d:
            max_d, idx = d, i
    if max_d > eps_sq:
        left = _rdp(pts[: idx + 1], eps_sq)
        right = _rdp(pts[idx:], eps_sq)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def neaten_points(raw: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    """Strip micro-jitter, straighten nearly-straight strokes, and smooth curves while keeping sharp corners."""
    if len(raw) <= 3:
        return raw
    arc = sum(math.hypot(raw[i][0] - raw[i - 1][0], raw[i][1] - raw[i - 1][1]) for i in range(1, len(raw)))
    if arc < 0.004:
        return raw

    eps = 0.0011
    pts = _rdp(raw, eps * eps)
    if len(pts) <= 2:
        return pts

    first, last = pts[0], pts[-1]
    chord = math.hypot(last[0] - first[0], last[1] - first[1])
    if chord > 0.012:
        max_d = max(math.sqrt(dist_to_seg_sq(p[0], p[1], first[0], first[1], last[0], last[1])) for p in pts[1:-1])
        if max_d / chord < 0.045:
            mid = ((first[0] + last[0]) * 0.5, (first[1] + last[1]) * 0.5, (first[2] + last[2]) * 0.5)
            return [first, mid, last]

    def is_corner(arr, i):
        a, b, c = arr[i - 1], arr[i], arr[i + 1]
        v1x, v1y = b[0] - a[0], b[1] - a[1]
        v2x, v2y = c[0] - b[0], c[1] - b[1]
        m1, m2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
        if m1 < 1e-6 or m2 < 1e-6:
            return False
        return (v1x * v2x + v1y * v2y) / (m1 * m2) < 0.3

    def lerp(a, b, t):
        return (a[0] * (1 - t) + b[0] * t, a[1] * (1 - t) + b[1] * t, a[2] * (1 - t) + b[2] * t)

    for _ in range(2):
        nxt = [pts[0]]
        n = len(pts)
        for i in range(n - 1):
            p0, p1 = pts[i], pts[i + 1]
            c0 = i > 0 and is_corner(pts, i)
            c1 = i + 1 < n - 1 and is_corner(pts, i + 1)
            if c0 and c1:
                nxt.append(p1)
            elif c0:
                nxt.append(lerp(p0, p1, 0.8))
            elif c1:
                nxt.append(lerp(p0, p1, 0.2))
                nxt.append(p1)
            else:
                nxt.append(lerp(p0, p1, 0.25))
                nxt.append(lerp(p0, p1, 0.75))
        nxt.append(pts[-1])
        pts = nxt
    return pts


def _draw_variable_ink(ctx: cairo.Context, stroke: dict, w: float, h: float, scale: float):
    """Natural variable-width calligraphic ink (velocity-based thinning like perfect-freehand)."""
    pts = stroke["points"]
    n = len(pts)
    base_size = stroke["width"] * 0.72 * scale
    if n <= 2:
        ctx.arc(pts[0][0] * w, pts[0][1] * h, max(0.8, base_size * 0.65), 0, math.tau)
        ctx.fill()
        return

    use_hw_p = stroke.get("has_pressure", False)
    left_pts = []
    right_pts = []
    prev_p = 0.5
    thinning = 0.45

    for i in range(n):
        x, y, p = pts[i][0] * w, pts[i][1] * h, pts[i][2]
        if i == 0:
            nx, ny = pts[1][0] * w - x, pts[1][1] * h - y
            dist = math.hypot(nx, ny)
        elif i == n - 1:
            nx, ny = x - pts[i - 1][0] * w, y - pts[i - 1][1] * h
            dist = math.hypot(nx, ny)
        else:
            nx, ny = pts[i + 1][0] * w - pts[i - 1][0] * w, pts[i + 1][1] * h - pts[i - 1][1] * h
            dist = math.hypot(x - pts[i - 1][0] * w, y - pts[i - 1][1] * h)

        if not use_hw_p:
            # Faster movement -> slightly thinner, slower -> fuller
            sp = min(1.0, dist / max(1.0, base_size * 3.2))
            rp = max(0.15, min(1.0, 1.0 - sp * 0.85))
            p = prev_p + (rp - prev_p) * 0.32
        prev_p = p

        r = max(0.45, base_size * (1.0 - thinning * (0.5 - p)))
        length = math.hypot(nx, ny) or 1.0
        px, py = -ny / length * r, nx / length * r
        left_pts.append((x + px, y + py))
        right_pts.append((x - px, y - py))

    outline = left_pts + list(reversed(right_pts))
    ctx.new_path()
    last = outline[-1]
    first = outline[0]
    ctx.move_to((last[0] + first[0]) * 0.5, (last[1] + first[1]) * 0.5)
    m = len(outline)
    for i in range(m):
        cx, cy = outline[i]
        nx, ny = outline[(i + 1) % m]
        ctx.curve_to(cx, cy, cx, cy, (cx + nx) * 0.5, (cy + ny) * 0.5)
    ctx.close_path()
    ctx.fill()


def draw_stroke(ctx: cairo.Context, stroke: dict, w: float, h: float, scale: float):
    if stroke.get("tool") == "text":
        text = str(stroke.get("text") or "").strip()
        if not text:
            return
        r, g, b = hex_to_rgb(stroke["color"])
        if "size" in stroke:
            base_px = float(stroke["size"])
        else:
            sw = stroke.get("width", 4)
            base_px = 12.0 if sw <= 2 else (20.0 if sw >= 7 else 15.0)
        font_px = max(10.0, base_px * scale)
        x = stroke["x"] * w
        y = stroke["y"] * h
        ctx.save()
        ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(font_px)
        ext = ctx.text_extents(text)
        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.72)
        ctx.rectangle(x - 3.0, y - 2.0, ext.width + 6.0, font_px * 1.25 + 4.0)
        ctx.fill()
        ctx.set_source_rgba(r, g, b, 0.96)
        ctx.move_to(x, y + font_px * 0.95)
        ctx.show_text(text)
        ctx.restore()
        return

    pts = stroke.get("points")
    if not pts:
        return
    r, g, b = hex_to_rgb(stroke["color"])
    ctx.save()
    if stroke["tool"] == "highlight":
        ctx.set_source_rgba(r, g, b, 0.34)
        ctx.set_line_cap(cairo.LINE_CAP_BUTT)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.set_line_width(stroke["width"] * 4.0 * scale)
    elif stroke.get("ink"):
        ctx.set_source_rgba(r, g, b, 0.96)
        _draw_variable_ink(ctx, stroke, w, h, scale)
        ctx.restore()
        return
    else:
        ctx.set_source_rgba(r, g, b, 0.96)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.set_line_width(stroke["width"] * 0.85 * scale)

    ctx.new_path()
    ctx.move_to(pts[0][0] * w, pts[0][1] * h)
    n = len(pts)
    if n == 2:
        ctx.line_to(pts[1][0] * w, pts[1][1] * h)
    else:
        for i in range(1, n - 1):
            cx, cy = pts[i][0] * w, pts[i][1] * h
            nx, ny = (pts[i][0] + pts[i + 1][0]) * 0.5 * w, (pts[i][1] + pts[i + 1][1]) * 0.5 * h
            ctx.curve_to(cx, cy, cx, cy, nx, ny)
        ctx.line_to(pts[-1][0] * w, pts[-1][1] * h)
    ctx.stroke()
    ctx.restore()


def erase_hit(strokes: list[dict], nx: float, ny: float) -> tuple[int, dict] | None:
    thresh_sq = 0.015 * 0.015
    for i in range(len(strokes) - 1, -1, -1):
        s = strokes[i]
        if s.get("tool") == "text":
            dx = nx - s.get("x", 0.0)
            dy = ny - s.get("y", 0.0)
            if -0.02 <= dx <= max(0.14, len(s.get("text", "")) * 0.011) and -0.03 <= dy <= 0.04:
                return i, strokes.pop(i)
            continue
        pts = s["points"]
        for j in range(len(pts) - 1):
            if dist_to_seg_sq(nx, ny, pts[j][0], pts[j][1], pts[j + 1][0], pts[j + 1][1]) <= thresh_sq:
                return i, strokes.pop(i)
    return None
