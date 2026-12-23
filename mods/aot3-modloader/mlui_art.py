"""Smooth drawing for the Mod Loader window, in plain Python and Tk (no extra package).

Tk draws canvas shapes without anti aliasing, so round things look stepped. This module fills shapes into a small pixel buffer
with 4 sub rows per pixel and exact coverage along each row, then hands Tk a PhotoImage. It draws the rounded corners of the
cards and buttons, the pills, the switches, the round badges and the wings emblem of the window.

Everything a picture needs (its size and colours) is part of its cache key, so each picture is made once per window.
"""
import colorsys
import math
import tkinter as tk

SUB = 4            # sub rows per pixel row


def rgb(h):
    h = str(h)
    if len(h) == 4 and h[0] == "#":
        h = "#" + "".join(ch * 2 for ch in h[1:])
    try:
        return (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16))
    except ValueError:              # a Tk colour name (never one of ours): black is a safe stand in
        return (0, 0, 0)


def hexc(c):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in c)


def mix(a, b, t):
    """The colour t of the way from the hex colour a to the hex colour b."""
    ca, cb = rgb(a), rgb(b)
    return hexc(tuple(x + (y - x) * t for x, y in zip(ca, cb)))


def hue_color(name, light, sat=0.55):
    """A steady colour for a name (the icon tile of a mod): the same name always gets the same hue."""
    h = 0
    for ch in name.lower():
        h = (h * 31 + ord(ch)) & 0xFFFF
    r, g, b = colorsys.hls_to_rgb((h % 360) / 360.0, light, sat)
    return hexc((r * 255, g * 255, b * 255))


# ---------------------------------------------------------------------- shapes as point lists
def circle(cx, cy, r, n=None):
    n = n or max(24, int(r * 2.2))
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def round_rect(x0, y0, x1, y1, r):
    """A rounded rectangle as one point list. r is clipped to half the shorter side, so a large r makes a pill."""
    r = max(0.0, min(r, (x1 - x0) / 2.0, (y1 - y0) / 2.0))
    if r <= 0:
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    pts = []
    steps = max(6, int(r * 1.2))
    for cx, cy, a0 in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
        for i in range(steps + 1):
            a = math.radians(a0 + 90.0 * i / steps)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


class Raster:
    """A small RGB pixel buffer that shapes are filled into, anti aliased, one over the other."""

    def __init__(self, w, h, bg):
        self.w, self.h = max(1, int(w)), max(1, int(h))
        base = rgb(bg)
        self.px = [list(base) for _ in range(self.w * self.h)]

    def fill(self, contours, color, alpha=1.0):
        """Fill a shape given as one or more point lists (a ring is an outer and an inner list), even odd rule."""
        col = rgb(color)
        edges = []
        for pts in contours:
            n = len(pts)
            for i in range(n):
                x0, y0 = pts[i]
                x1, y1 = pts[(i + 1) % n]
                if y0 == y1:
                    continue
                edges.append((x0, y0, x1, y1) if y0 < y1 else (x1, y1, x0, y0))
        if not edges:
            return
        w = self.w
        top = max(0, int(math.floor(min(e[1] for e in edges))))
        bottom = min(self.h, int(math.ceil(max(e[3] for e in edges))))
        share = 1.0 / SUB
        r0, g0, b0 = col
        px = self.px
        for py in range(top, bottom):
            part = [0.0] * (w + 2)        # coverage of the pixels a span only partly covers
            run = [0.0] * (w + 2)         # whole pixels, as steps that a running sum adds up
            for k in range(SUB):
                y = py + (k + 0.5) * share
                xs = sorted([x0 + (y - y0) * (x1 - x0) / (y1 - y0) for x0, y0, x1, y1 in edges if y0 <= y < y1])
                for j in range(0, len(xs) - 1, 2):
                    a, b = max(0.0, xs[j]), min(float(w), xs[j + 1])
                    if b <= a:
                        continue
                    ia, ib = int(a), int(b)
                    if ia == ib:
                        part[ia] += (b - a) * share
                        continue
                    part[ia] += (ia + 1 - a) * share
                    run[ia + 1] += share
                    run[ib] -= share
                    part[ib] += (b - ib) * share
            row = py * w
            acc = 0.0
            for x in range(w):
                acc += run[x]
                c = acc + part[x]
                if c <= 1e-6:
                    continue
                t = (1.0 if c > 1.0 else c) * alpha
                p = px[row + x]
                p[0] += (r0 - p[0]) * t
                p[1] += (g0 - p[1]) * t
                p[2] += (b0 - p[2]) * t

    def photo(self, master):
        img = tk.PhotoImage(master=master, width=self.w, height=self.h)
        w, px = self.w, self.px

        def one(p):
            return "#%02x%02x%02x" % (min(255, max(0, int(p[0] + 0.5))), min(255, max(0, int(p[1] + 0.5))),
                                      min(255, max(0, int(p[2] + 0.5))))
        img.put(" ".join("{" + " ".join(one(px[y * w + x]) for x in range(w)) + "}" for y in range(self.h)))
        return img


# ---------------------------------------------------------------------- the pictures the window uses
class Art:
    """Makes and keeps the pictures of one window (Tk frees a PhotoImage nobody holds)."""

    def __init__(self, root):
        self.root, self.cache = root, {}

    def _get(self, key, make):
        img = self.cache.get(key)
        if img is None:
            img = self.cache[key] = make().photo(self.root)
        return img

    def corner(self, r, which, fill, edge, outer, bw=1):
        """One corner (nw, ne, sw or se) of a rounded box: outer outside the curve, the edge line along it, fill inside."""
        def make():
            ras = Raster(r, r, outer)
            big = 2 * r + 4
            dx = 0 if which[1] == "w" else -(big - r)
            dy = 0 if which[0] == "n" else -(big - r)
            if edge and bw:
                ras.fill([round_rect(dx, dy, dx + big, dy + big, r)], edge)
                ras.fill([round_rect(dx + bw, dy + bw, dx + big - bw, dy + big - bw, max(0, r - bw))], fill)
            else:
                ras.fill([round_rect(dx, dy, dx + big, dy + big, r)], fill)
            return ras
        return self._get(("corner", r, which, fill, edge, outer, bw), make)

    def pill(self, w, h, fill, outer, edge=None):
        """A pill (a rectangle with round ends) w wide. Only a short pill is drawn point by point, the wide one is copied together
        from its two ends and its middle column (a pill per word width would be slow to draw)."""
        key = ("pill", w, h, fill, outer, edge)
        img = self.cache.get(key)
        if img is not None:
            return img
        cw = h + 3
        short = self._get(("pill", cw, h, fill, outer, edge, "short"), lambda: self._pill_raster(cw, h, fill, outer, edge))
        if w <= cw:
            return short
        img = tk.PhotoImage(master=self.root, width=w, height=h)
        half = cw // 2
        img.tk.call(img, "copy", short, "-from", 0, 0, half, h, "-to", 0, 0)
        img.tk.call(img, "copy", short, "-from", half, 0, half + 1, h, "-to", half, 0, w - (cw - half - 1), h)
        img.tk.call(img, "copy", short, "-from", half + 1, 0, cw, h, "-to", w - (cw - half - 1), 0)
        self.cache[key] = img
        return img

    @staticmethod
    def _pill_raster(w, h, fill, outer, edge):
        ras = Raster(w, h, outer)
        if edge:
            ras.fill([round_rect(0, 0, w, h, h / 2.0)], edge)
            ras.fill([round_rect(1, 1, w - 1, h - 1, h / 2.0 - 1)], fill)
        else:
            ras.fill([round_rect(0, 0, w, h, h / 2.0)], fill)
        return ras

    def dot(self, d, color, bg):
        """A small round dot (the status dot of a pill)."""
        def make():
            ras = Raster(d, d, bg)
            ras.fill([circle(d / 2.0, d / 2.0, d / 2.0)], color)
            return ras
        return self._get(("dot", d, color, bg), make)

    def switch(self, w, h, on, track, knob, outer, edge=None):
        """The on and off switch: a pill track and a round knob at its left (off) or right (on) end."""
        def make():
            ras = Raster(w, h, outer)
            if edge:
                ras.fill([round_rect(0, 0, w, h, h / 2.0)], edge)
                ras.fill([round_rect(1.2, 1.2, w - 1.2, h - 1.2, h / 2.0 - 1.2)], track)
            else:
                ras.fill([round_rect(0, 0, w, h, h / 2.0)], track)
            pad = max(2.0, h * 0.16)
            d = h - 2 * pad
            cx = w - pad - d / 2.0 if on else pad + d / 2.0
            ras.fill([circle(cx, h / 2.0, d / 2.0)], knob)
            return ras
        return self._get(("switch", w, h, on, track, knob, outer, edge), make)

    def badge(self, n, fill, ring, outer, shape="circle", ring_w=1.5, radius=None):
        """A round badge (shape circle) or an app icon tile (shape tile, a rounded square)."""
        def make():
            ras = Raster(n, n, outer)
            if shape == "tile":
                r = radius if radius is not None else n * 0.28
                if ring:
                    ras.fill([round_rect(0, 0, n, n, r)], ring)
                    ras.fill([round_rect(ring_w, ring_w, n - ring_w, n - ring_w, max(0, r - ring_w))], fill)
                else:
                    ras.fill([round_rect(0, 0, n, n, r)], fill)
            else:
                c = n / 2.0
                ras.fill([circle(c, c, c - 0.5)], ring or fill)
                if ring:
                    ras.fill([circle(c, c, c - 0.5 - ring_w)], fill)
            return ras
        return self._get(("badge", n, fill, ring, outer, shape, ring_w, radius), make)

    def glow_ring(self, n, tone, fill, outer, width):
        """The big status ring of the Overview: a soft halo, a thick ring in the tone and a tinted middle."""
        def make():
            ras = Raster(n, n, outer)
            c = n / 2.0
            ras.fill([circle(c, c, c - 0.5)], mix(outer, tone, 0.16))
            ras.fill([circle(c, c, c - 0.5 - width * 0.9)], mix(outer, tone, 0.30))
            ras.fill([circle(c, c, c - 0.5 - width * 1.4), circle(c, c, c - 0.5 - width * 2.4)], tone)
            ras.fill([circle(c, c, c - 0.5 - width * 2.4)], fill)
            return ras
        return self._get(("glow", n, tone, fill, outer, width), make)

    def emblem(self, n, outer, shield, shield_edge, wing_a, wing_b, line):
        """The window's emblem: a shield in the Survey Corps green with two crossed wings, one light and one blue, drawn as
        vector shapes (no game art)."""
        def make():
            ras = Raster(n, n, outer)
            s = n / 100.0

            def P(pts):
                return [(x * s, y * s) for x, y in pts]
            body = [(10, 8), (90, 8), (90, 50), (86, 64), (76, 78), (62, 88), (50, 95), (38, 88), (24, 78), (14, 64), (10, 50)]
            ras.fill([P(body)], shield_edge)
            inner = [(15, 13), (85, 13), (85, 50), (81.5, 62.5), (72.5, 75), (60, 84), (50, 89.5), (40, 84), (27.5, 75),
                     (18.5, 62.5), (15, 50)]
            ras.fill([P(inner)], shield)
            # two wings spread from the middle, each three feathers fanned out, the longest on top: the blue one behind
            for side, color in ((1, wing_b), (-1, wing_a)):
                for i, (ang, length, width) in enumerate(((52, 40, 13), (30, 36, 12), (9, 30, 11))):
                    a = math.radians(ang)
                    d = (side * math.cos(a), -math.sin(a))
                    nx, ny = -d[1], d[0]
                    rx, ry = 50 + side * (2 + 1.5 * i), 56 + 6 * i
                    hw = width / 2.0
                    pts = [(rx + nx * hw, ry + ny * hw), (rx + d[0] * length * 0.72 + nx * hw, ry + d[1] * length * 0.72 + ny * hw),
                           (rx + d[0] * length, ry + d[1] * length),
                           (rx + d[0] * length * 0.66 - nx * hw * 0.9, ry + d[1] * length * 0.66 - ny * hw * 0.9),
                           (rx - nx * hw * 0.6, ry - ny * hw * 0.6)]
                    ras.fill([P(pts)], line)              # a dark outline, so the feathers read apart where they overlap
                    cx, cy = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
                    ras.fill([P([(x + (cx - x) * 0.16, y + (cy - y) * 0.16) for x, y in pts])], color)
            return ras
        return self._get(("emblem", n, outer, shield, shield_edge, wing_a, wing_b, line), make)


class Rounded:
    """Four smooth corner pieces placed over the corners of a widget (a Frame or a Label), so it reads as a rounded card. The
    pieces carry the widget's own bind tag, so a click or the pointer on a corner counts as on the widget. paint() changes the
    colours (a hover, a selection), front() puts the pieces back above children packed later."""

    def __init__(self, widget, art, r, fill, edge=None, outer=None, bw=1, corners=("nw", "ne", "sw", "se")):
        self.widget, self.art, self.r, self.bw = widget, art, max(2, int(r)), bw
        self.fill, self.edge, self.outer, self.fills = fill, edge, outer, {}
        self.pieces = {}
        self.keep_text_clear()
        place = {"nw": dict(x=0, y=0, anchor="nw"), "ne": dict(relx=1.0, x=0, y=0, anchor="ne"),
                 "sw": dict(rely=1.0, x=0, y=0, anchor="sw"), "se": dict(relx=1.0, rely=1.0, x=0, y=0, anchor="se")}
        for k in corners:
            lb = tk.Label(widget, bd=0, highlightthickness=0, padx=0, pady=0, cursor=widget.cget("cursor"))
            lb.no_toggle = True                 # a card's click reaches the piece through the card's bind tag, not twice
            lb.corner_piece = True
            lb.bindtags((str(lb), str(widget), "all"))
            lb.place(bordermode="outside", **place[k])
            self.pieces[k] = lb
        self.paint()

    def keep_text_clear(self):
        """A corner piece covers an r by r square, so the text of a Label must start at least r pixels in from each side or its
        first and last letters hide under the pieces (seen 14 Dec: "0.1.6" read "0.1.", "F5" read "F"). The side padding of a text
        Label grows to r plus 2 here, so every rounded tag, pill, keycap and button keeps its whole word."""
        w = self.widget
        try:
            if w.winfo_class() != "Label" or str(w.cget("image")):
                return
            need = self.r + 2
            if int(float(str(w.cget("padx")))) < need:
                w.configure(padx=need)
        except (tk.TclError, ValueError):
            pass

    def paint(self, fill=None, edge=None, outer=None, fills=None):
        """New colours. fills maps a corner to its own inside colour (the bottom of a card with an open drawer)."""
        if fill is not None:
            self.fill = fill
        if edge is not None:
            self.edge = edge or None
        if outer is not None:
            self.outer = outer
        if fills is not None:
            self.fills = fills
        outer = self.outer
        if outer is None:
            try:
                outer = self.widget.master.cget("bg")
            except tk.TclError:
                outer = self.fill
        for k, lb in self.pieces.items():
            img = self.art.corner(self.r, k, self.fills.get(k, self.fill), self.edge, outer, self.bw if self.edge else 0)
            lb.configure(image=img, bg=outer)

    def front(self):
        for lb in self.pieces.values():
            lb.tkraise()
