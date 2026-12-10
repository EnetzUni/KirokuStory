"""Draw the weather at the table (ambience.WEATHERS, its «fx») into static/clima/: light GIFs that loop without a jump
for what falls or blows (rain, a storm's rain, snow, a blizzard, hail, ash, sand, wind, the shimmer of heat, the stars
of the night), and three still pictures with soft transparency: fog and cloud shadows (they tile; the page makes them
drift) and the frost on the edges of the screen when it is very cold.

    python manage.py gifs_clima            # all of them
    python manage.py gifs_clima lluvia     # only some

Each GIF tiles (what leaves by one side comes in by the other, and whatever moves does it by whole tiles in a loop) and
is drawn on a neutral grey, (128, 128, 128). The page lays it with `mix-blend-mode: hard-light`: the grey changes
nothing, what is darker darkens the page (a raindrop, the rim of a flake) and what is lighter lightens it (a flake, an
ember), with soft edges although a GIF has no soft transparency. All the frames of one GIF share one palette: a ramp
from its dark colour through the grey to its light one. The same seeds give the same files.

The frost is a frame for CSS `border-image` (slice 160): its corners keep their shape and its edges repeat, so the
middle of each edge (192 px) is drawn to tile along it.
"""
import math
import random
from pathlib import Path

import numpy as np
from django.core.management.base import BaseCommand, CommandError
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[2] / "static" / "clima"
TAU = 2 * math.pi
NEUTRAL = 128
_GRIDS = {}


def grid(w, h):
    if (w, h) not in _GRIDS:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        _GRIDS[(w, h)] = (xx, yy)
    return _GRIDS[(w, h)]


class Sheet:
    """One frame: signed amounts in floating point, from -1 (the dark colour) to 1 (the light one), on a tile whose
    sides wrap."""

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.a = np.zeros((h, w), np.float32)
        self.xx, self.yy = grid(w, h)

    def _boxes(self, lo_x, hi_x, lo_y, hi_y):
        """The parts of the tile a box touches, with the shift that brings it there (it may stick out by a side)."""
        for ox in (-self.w, 0, self.w):
            for oy in (-self.h, 0, self.h):
                xa, xb = max(0, math.floor(lo_x + ox)), min(self.w, math.ceil(hi_x + ox) + 1)
                ya, yb = max(0, math.floor(lo_y + oy)), min(self.h, math.ceil(hi_y + oy) + 1)
                if xa < xb and ya < yb:
                    yield ox, oy, slice(ya, yb), slice(xa, xb)

    def blob(self, x, y, rx, ry, k, angle=0.0):
        """A soft spot (a gaussian) at (x, y), with radii rx and ry, turned by `angle`."""
        if not k or rx <= 0.2 or ry <= 0.2:
            return
        x, y = x % self.w, y % self.h
        reach = 3 * max(rx, ry)
        c, s = math.cos(angle), math.sin(angle)
        for ox, oy, ys, xs in self._boxes(x - reach, x + reach, y - reach, y + reach):
            dx = self.xx[ys, xs] - (x + ox)
            dy = self.yy[ys, xs] - (y + oy)
            if angle:
                dx, dy = dx * c + dy * s, -dx * s + dy * c
            self.a[ys, xs] += k * np.exp(-((dx / rx) ** 2 + (dy / ry) ** 2) * 1.6)

    def line(self, x0, y0, x1, y1, width, k, tail=1.0):
        """A soft line from (x0, y0) to (x1, y1), `tail` of its strength at the start and all of it at the end (a
        falling drop: faint above, full at its head)."""
        shift_x, shift_y = math.floor(x0 / self.w) * self.w, math.floor(y0 / self.h) * self.h
        x0, x1, y0, y1 = x0 - shift_x, x1 - shift_x, y0 - shift_y, y1 - shift_y
        vx, vy = x1 - x0, y1 - y0
        length2 = max(vx * vx + vy * vy, 1e-6)
        reach = 3 * width
        for ox, oy, ys, xs in self._boxes(min(x0, x1) - reach, max(x0, x1) + reach,
                                          min(y0, y1) - reach, max(y0, y1) + reach):
            px = self.xx[ys, xs] - (x0 + ox)
            py = self.yy[ys, xs] - (y0 + oy)
            t = np.clip((px * vx + py * vy) / length2, 0, 1)
            dx, dy = px - t * vx, py - t * vy
            self.a[ys, xs] += k * (tail + (1 - tail) * t) * np.exp(-(dx * dx + dy * dy) / (width * width) * 1.6)

    def path(self, points, width, k):
        """A soft line through `points`, even all along (no knots where its pieces meet), fading at both ends."""
        lengths = [math.hypot(x1 - x0, y1 - y0) for (x0, y0), (x1, y1) in zip(points, points[1:])]
        total = sum(lengths)
        spacing = width * 0.6
        count = max(2, int(total / spacing))
        each = k * (total / count) / (1.4 * width)  # gaussians this close add up to k
        for n in range(count + 1):
            along, i = total * n / count, 0
            while i < len(lengths) - 1 and along > lengths[i]:
                along -= lengths[i]
                i += 1
            f = along / lengths[i] if lengths[i] else 0
            (x0, y0), (x1, y1) = points[i], points[i + 1]
            self.blob(x0 + (x1 - x0) * f, y0 + (y1 - y0) * f, width, width, each * math.sin(math.pi * n / count))

    def flake(self, x, y, r, k=1.0, rim=0.42):
        """A light flake with a faint dark rim, so it shows on the light page and on a dark backdrop."""
        self.blob(x, y, r, r, k)
        self.blob(x, y, r * 1.9, r * 1.9, -rim * k)


def ramp(dark, light):
    """The palette: index 127 the neutral grey, down to `dark` at 0 and up to `light` at 254."""
    palette = []
    for i in range(256):
        t = (min(i, 254) - 127) / 127
        end = light if t > 0 else dark
        palette += [round(NEUTRAL + abs(t) * (c - NEUTRAL)) for c in end]
    return palette


DEAD, LEVELS = 0.03, 31  # below this, the grey; and 31 steps each way


def gif(path, sheets, delay, dark, light):
    palette = ramp(dark, light)
    frames = []
    for a in sheets:
        # Next to nothing is the grey itself, and the levels go by steps too small to see: long runs of one colour,
        # which is what keeps a GIF light.
        a = np.where(np.abs(a) < DEAD, 0, np.clip(a, -1, 1))
        index = np.clip(127 + np.rint(a * LEVELS) * (127 // LEVELS), 0, 254).astype(np.uint8)
        frame = Image.fromarray(index, "P")
        frame.putpalette(palette)
        frames.append(frame)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=delay, loop=0, disposal=1)


# ---- What falls ----

def rain(heavy=False):
    """Streaks in two (a storm: three) depths: the far ones short and faint, the near ones long, dark and fast. The
    page leans them with the wind."""
    w, h, frames, delay = 200, 240, 12, 40
    rng = random.Random(7 if heavy else 3)
    layers = [(32, 1, (14, 20), 0.55, -0.34), (14, 2, (28, 38), 0.85, -0.6)]
    if heavy:
        layers = [(44, 1, (16, 22), 0.6, -0.42), (22, 2, (32, 44), 0.9, -0.72), (7, 3, (54, 70), 1.05, -0.82)]
    drops = [(rng.uniform(0, w), rng.uniform(0, h), speed, rng.uniform(*length), width, k * rng.uniform(0.75, 1))
             for count, speed, length, width, k in layers for _ in range(count)]
    sheets = []
    for f in range(frames):
        t, sheet = f / frames, Sheet(w, h)
        for x, y, speed, length, width, k in drops:
            head = y + speed * h * t
            sheet.line(x, head - length, x, head, width, k, tail=0.0)
            if speed > 1:
                sheet.blob(x, head - 1, width * 1.1, width * 1.6, 0.22)  # a glint at its head
        sheets.append(sheet.a)
    return sheets, delay, (36, 58, 96) if not heavy else (26, 38, 70), (255, 255, 255)


def snow():
    """Flakes falling slowly and swaying: small and slow far away, bigger and faster near."""
    w, h, frames, delay = 200, 200, 40, 90
    rng = random.Random(11)
    flakes = []
    for count, speed, (r0, r1), (a0, a1), k in ((46, 1, (0.9, 1.4), (2, 6), 0.85), (16, 2, (1.8, 2.6), (6, 14), 1.0)):
        for _ in range(count):
            flakes.append((rng.uniform(0, w), rng.uniform(0, h), speed, rng.uniform(r0, r1), rng.uniform(a0, a1),
                           rng.choice((1, 1, 2)), rng.uniform(0, TAU), k))
    sheets = []
    for f in range(frames):
        t, sheet = f / frames, Sheet(w, h)
        for x, y, speed, r, amp, sway, phase, k in flakes:
            sheet.flake(x + amp * math.sin(TAU * sway * t + phase), y + speed * h * t, r, k, rim=0.5)
        sheets.append(sheet.a)
    return sheets, delay, (70, 95, 130), (255, 255, 255)


def blizzard():
    """Snow driven sideways by the wind: streaked flakes crossing the screen at a slant, by whole tiles (two across
    for one down), so it needs no turning."""
    w, h, frames, delay = 200, 200, 16, 50
    rng = random.Random(13)
    flakes = [(rng.uniform(0, w), rng.uniform(0, h), speed, rng.uniform(*r), k)
              for count, speed, r, k in ((52, 1, (0.8, 1.2), 0.75), (30, 2, (1.2, 1.7), 0.9), (10, 3, (1.8, 2.4), 1.0))
              for _ in range(count)]
    sheets = []
    for f in range(frames):
        t, sheet = f / frames, Sheet(w, h)
        for x, y, speed, r, k in flakes:
            dx, dy = 2 * w * speed, h * speed  # one loop: two tiles across, one down (times its speed)
            hx, hy = x + dx * t, y + dy * t
            trail = 5 + 5 * speed
            norm = math.hypot(dx, dy)
            tx, ty = hx - dx / norm * trail, hy - dy / norm * trail
            sheet.line(tx, ty, hx, hy, r * 0.8, 0.55 * k, tail=0.0)
            sheet.flake(hx, hy, r, k, rim=0.36)
        sheets.append(sheet.a)
    return sheets, delay, (70, 95, 130), (255, 255, 255)


def hail():
    """Hard white pellets falling fast, with a short trail."""
    w, h, frames, delay = 200, 200, 12, 40
    rng = random.Random(17)
    pellets = [(rng.uniform(0, w), rng.uniform(0, h), speed, rng.uniform(*r))
               for count, speed, r in ((30, 2, (1.0, 1.4)), (14, 3, (1.7, 2.3))) for _ in range(count)]
    sheets = []
    for f in range(frames):
        t, sheet = f / frames, Sheet(w, h)
        for x, y, speed, r in pellets:
            head = y + speed * h * t
            sheet.line(x, head - 10 - 4 * speed, x, head - r, r * 0.6, 0.3, tail=0.0)
            sheet.flake(x, head, r, 0.95, rim=0.55)
        sheets.append(sheet.a)
    return sheets, delay, (60, 80, 110), (255, 255, 255)


def ash():
    """Grey flakes of ash falling and turning slowly, and a few embers rising and flickering."""
    w, h, frames, delay = 220, 220, 40, 100
    rng = random.Random(19)
    flakes = [(rng.uniform(0, w), rng.uniform(0, h), rng.uniform(1.8, 3.0), rng.uniform(0.9, 1.4), rng.uniform(3, 10),
               rng.uniform(0, TAU), rng.choice((1, -1)), -rng.uniform(0.55, 0.78)) for _ in range(40)]
    embers = [(rng.uniform(0, w), rng.uniform(0, h), rng.uniform(0.9, 1.3), rng.uniform(4, 10), rng.uniform(0, TAU),
               rng.choice((2, 3))) for _ in range(10)]
    sheets = []
    for f in range(frames):
        t, sheet = f / frames, Sheet(w, h)
        for x, y, rx, ry, amp, phase, turn, k in flakes:
            sheet.blob(x + amp * math.sin(TAU * t + phase), y + h * t, rx, ry, k, angle=phase + turn * TAU * t)
        for x, y, r, amp, phase, beat in embers:
            glow = 0.55 + 0.45 * math.sin(TAU * beat * t + phase)
            ex, ey = x + amp * math.sin(TAU * t + phase), y - h * t
            sheet.blob(ex, ey, r, r, 0.95 * glow)
            sheet.blob(ex, ey, r * 3.2, r * 3.2, 0.22 * glow)
        sheets.append(sheet.a)
    return sheets, delay, (62, 55, 50), (255, 150, 60)


# ---- What blows ----

def sand():
    """Grains of sand flying across, and long faint streaks of the dust they raise."""
    w, h, frames, delay = 320, 160, 16, 50
    rng = random.Random(23)
    grains = [(rng.uniform(0, w), rng.uniform(0, h), rng.choice((1, 1, 2)), rng.uniform(0.7, 1.25), rng.uniform(2, 8),
               rng.choice((1, 2)), rng.uniform(0, TAU), rng.choice((-0.55, -0.55, -0.45, 0.45))) for _ in range(90)]
    streaks = [(rng.uniform(0, w), rng.uniform(0, h), rng.uniform(60, 140)) for _ in range(10)]
    sheets = []
    for f in range(frames):
        t, sheet = f / frames, Sheet(w, h)
        for x, y, length in streaks:
            head = x + 2 * w * t
            sheet.line(head - length, y, head, y + 3, 0.9, -0.17, tail=0.0)
        for x, y, speed, r, amp, bob, phase, k in grains:
            sheet.blob(x + speed * w * t, y + amp * math.sin(TAU * bob * t + phase), r * 1.6, r, k)
        sheets.append(sheet.a)
    return sheets, delay, (140, 90, 35), (255, 235, 185)


def wind():
    """Gusts (thin light waves) and a few leaves tumbling across."""
    w, h, frames, delay = 360, 220, 20, 60
    rng = random.Random(29)
    gusts = [(rng.uniform(0, w), rng.uniform(0, h), rng.uniform(90, 170), rng.uniform(3, 7), rng.uniform(0, TAU),
              rng.choice((1, 2))) for _ in range(9)]
    leaves = [(rng.uniform(0, w), rng.uniform(0, h), rng.uniform(8, 20), rng.uniform(0, TAU), rng.choice((1, 2)),
               rng.uniform(3.6, 4.8)) for _ in range(7)]
    sheets = []
    for f in range(frames):
        t, sheet = f / frames, Sheet(w, h)
        for x, y, length, amp, phase, speed in gusts:
            start = x + speed * w * t
            points = [(start + length * i / 10, y + amp * math.sin(TAU * i / 10 * 1.3 + phase)) for i in range(11)]
            sheet.path(points, 0.75, 0.42)
        for x, y, amp, phase, spin, size in leaves:
            lx, ly = x + w * t, y + amp * math.sin(TAU * t + phase)
            sheet.blob(lx, ly, size, size * 0.42, -0.8, angle=phase + spin * TAU * t)
        sheets.append(sheet.a)
    return sheets, delay, (55, 70, 35), (255, 255, 255)


def heat():
    """The shimmer of heat: faint warm wisps rising and wavering (the page keeps it to the lower half)."""
    w, h, frames, delay = 240, 200, 24, 140
    rng = random.Random(31)
    wisps = [(rng.uniform(0, w), rng.uniform(0, h), rng.uniform(50, 80), rng.uniform(3, 6), rng.uniform(0, TAU),
              rng.choice((1, 2))) for _ in range(10)]
    sheets = []
    for f in range(frames):
        t, sheet = f / frames, Sheet(w, h)
        for x, y, length, amp, phase, beat in wisps:
            top = y - h * t
            points = [(x + amp * math.sin(TAU * (i / 8 + beat * t) + phase), top + length * i / 8) for i in range(9)]
            sheet.path(points, 3.2, 0.11)
            sheet.path([(px + 4, py) for px, py in points], 2.6, -0.045)
        sheets.append(sheet.a)
    return sheets, delay, (170, 100, 50), (255, 228, 180)


def stars():
    """Stars twinkling (the page keeps them to the top of the screen, in the dark of the night)."""
    w, h, frames, delay = 240, 240, 24, 120
    rng = random.Random(37)
    points = [(rng.uniform(0, w), rng.uniform(0, h), rng.uniform(0.8, 1.3), rng.uniform(0.55, 1.0), rng.choice((1, 2)),
               rng.uniform(0, TAU)) for _ in range(16)]
    sheets = []
    for f in range(frames):
        t, sheet = f / frames, Sheet(w, h)
        for i, (x, y, r, k, beat, phase) in enumerate(points):
            shine = k * (0.6 + 0.4 * math.sin(TAU * beat * t + phase))
            sheet.blob(x, y, r, r, shine)
            sheet.blob(x, y, r * 3.2, r * 3.2, 0.18 * shine)
            if i < 4:  # the brightest: a cross of light
                sheet.blob(x, y, r * 5, 0.45, 0.25 * shine)
                sheet.blob(x, y, 0.45, r * 5, 0.25 * shine)
        sheets.append(sheet.a)
    return sheets, delay, (20, 28, 60), (255, 244, 210)


GIFS = {"lluvia": lambda: rain(), "tormenta": lambda: rain(heavy=True), "nieve": snow, "ventisca": blizzard,
        "granizo": hail, "ceniza": ash, "arena": sand, "viento": wind, "calor": heat, "estrellas": stars}


# ---- Still pictures with soft transparency ----

def periodic_noise(h, w, seed, stretch=1.0, falloff=1.9):
    """Smooth noise from 0 to 1 that tiles both ways (random phases on a spectrum that falls with the frequency);
    `stretch` > 1 makes its shapes wider than tall."""
    rng = np.random.default_rng(seed)
    fy = np.fft.fftfreq(h)[:, None] * h
    fx = np.fft.fftfreq(w)[None, :] * w
    radius = np.sqrt((fx * stretch / max(w / h, 1)) ** 2 + fy ** 2)
    amplitude = 1 / np.maximum(radius, 0.7) ** falloff
    amplitude[0, 0] = 0
    noise = np.real(np.fft.ifft2(amplitude * np.exp(1j * rng.uniform(0, TAU, (h, w)))))
    return (noise - noise.min()) / (noise.max() - noise.min())


def smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def toned_png(path, alpha, base, bright=None, shine=None, steps=64):
    """A PNG of one colour with its transparency (or of two: `bright` where `shine` passes ½), in a palette made by
    hand: each entry the colour at one step of transparency (`steps`; with two colours, 192 and 64). Light, and
    without the bands a quantizer leaves on a soft shape."""
    alpha = np.clip(alpha, 0, 1)
    if bright is None:
        index = np.rint(alpha * (steps - 1)).astype(np.uint8)
        palette, transparency = list(base) * steps, bytes(round(i * 255 / (steps - 1)) for i in range(steps))
    else:
        index = np.where(shine > 0.5, 192 + np.rint(alpha * 63), np.rint(alpha * 191)).astype(np.uint8)
        palette = list(base) * 192 + list(bright) * 64
        transparency = bytes([round(i * 255 / 191) for i in range(192)] + [round(i * 255 / 63) for i in range(64)])
    image = Image.fromarray(index, "P")
    image.putpalette(palette)
    image.save(path, transparency=transparency, optimize=True)


def fog(path):
    """Banks of fog, wider than tall, that tile (the page makes them drift)."""
    big = periodic_noise(256, 512, 41, stretch=2.2)
    fine = periodic_noise(256, 512, 43, stretch=1.6, falloff=1.4)
    toned_png(path, smoothstep(0.38, 0.8, 0.78 * big + 0.22 * fine) * 0.62, (247, 247, 243))


def clouds(path):
    """The shadows of clouds passing over (the page makes them drift)."""
    toned_png(path, smoothstep(0.5, 0.86, periodic_noise(512, 512, 47, stretch=1.3)) * 0.2, (60, 70, 88))


SLICE, PERIOD, SIZE = 160, 192, 512  # the frost frame: its corners, the middle of its edges, the whole picture


def _fern(draw, x, y, angle, length, alpha, depth, rng, period):
    """A feather of frost, drawn at twice the size (and a period to each side, so it tiles): a stem that bends a
    little, with side branches at sixty degrees, shorter towards its tip, and theirs."""
    step, done = 6, 0.0
    bend = rng.uniform(-0.03, 0.03)
    px, py = x, y
    while done < length:
        seg = min(step, length - done)
        nx, ny = px + math.cos(angle) * seg, py + math.sin(angle) * seg
        fill = int(alpha * (1 - 0.6 * done / length))
        for shift in (-period, 0, period):
            draw.line((px + shift, py, nx + shift, ny), fill=fill, width=2 if depth == 2 else 1)
        done += seg
        if depth:
            side = (length - done) * rng.uniform(0.22, 0.42)
            for turn in (-1, 1):
                if side > 4 and rng.random() < 0.7:
                    _fern(draw, nx, ny, angle + turn * (math.pi / 3 + rng.uniform(-0.12, 0.12)), side, alpha * 0.8,
                          depth - 1, rng, period)
        px, py = nx, ny
        angle += bend + rng.uniform(-0.05, 0.05)


def _edge_strip(depth, seed):
    """The frost along one edge: a strip PERIOD long (it tiles along the edge) and SLICE deep, as its soft frost
    and its feathers of ice (0 to 1). Nothing reaches the inner side of the slice."""
    rng = random.Random(seed)
    noise = periodic_noise(SLICE, PERIOD, seed, falloff=1.6)
    d = np.arange(SLICE, dtype=np.float32)[:, None]
    reach = np.minimum(depth * (0.7 + 0.6 * noise), SLICE - 10)  # how far in it gets, irregular
    soft = np.clip(1 - d / reach, 0, 1) ** 1.7 * (0.5 + 0.8 * noise) * 0.72
    canvas = Image.new("L", (PERIOD * 2, SLICE * 2), 0)
    draw = ImageDraw.Draw(canvas)
    for _ in range(7 if depth < 80 else 10):
        _fern(draw, rng.uniform(0, PERIOD * 2), rng.uniform(0, 4), math.pi / 2 + rng.uniform(-0.75, 0.75),
              rng.uniform(0.35, 0.85) * depth * 2, rng.uniform(170, 235), 2, rng, PERIOD * 2)
    ferns = np.asarray(canvas.resize((PERIOD, SLICE), Image.LANCZOS), np.float32) / 255
    ferns *= np.clip(1.1 - d / (depth * 1.05), 0, 1)
    return np.clip(soft, 0, 1), np.clip(ferns, 0, 1)


def frost(path):
    """A frame of frost for `border-image` (slice 160): thin along the top (the page's header), thick at the sides
    and thickest at the bottom, with feathers of ice growing in from each edge and blooms in the corners."""
    depths = {"top": 52, "bottom": 150, "left": 122, "right": 122}
    along = (np.arange(SIZE) - SLICE) % PERIOD  # the middle of each edge is one period: it repeats without a seam
    keep = np.ones((SIZE, SIZE), np.float32)
    ferns = np.zeros((SIZE, SIZE), np.float32)
    for n, (edge, depth) in enumerate(depths.items()):
        soft, lines = _edge_strip(depth, 53 + n)
        soft, lines = soft[:, along], lines[:, along]  # depth × along the edge
        band_soft, band_lines = np.zeros((SIZE, SIZE), np.float32), np.zeros((SIZE, SIZE), np.float32)
        if edge == "top":
            band_soft[:SLICE, :], band_lines[:SLICE, :] = soft, lines
        elif edge == "bottom":
            band_soft[-SLICE:, :], band_lines[-SLICE:, :] = soft[::-1], lines[::-1]
        elif edge == "left":
            band_soft[:, :SLICE], band_lines[:, :SLICE] = soft.T, lines.T
        else:
            band_soft[:, -SLICE:], band_lines[:, -SLICE:] = soft.T[:, ::-1], lines.T[:, ::-1]
        keep *= 1 - band_soft
        ferns = np.maximum(ferns, band_lines)
    frost_alpha = 1 - keep
    # Blooms in the corners, ending before the corner's slice does.
    yy, xx = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32)
    bloom_noise = periodic_noise(SIZE, SIZE, 59, falloff=1.5)
    for cx, cy, radius in ((0, 0, 110), (SIZE, 0, 110), (0, SIZE, 150), (SIZE, SIZE, 150)):
        r = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
        bloom = np.clip(1 - r / radius, 0, 1) ** 1.2 * (0.45 + 0.75 * bloom_noise) * 0.8
        frost_alpha = 1 - (1 - frost_alpha) * (1 - np.clip(bloom, 0, 1))
    alpha = np.clip(1 - (1 - frost_alpha * 0.85) * (1 - ferns * 0.9), 0, 0.92)
    alpha[SLICE:SIZE - SLICE, SLICE:SIZE - SLICE] = 0
    toned_png(path, alpha, (206, 226, 244), bright=(252, 254, 255), shine=ferns * 1.4)


PICTURES = {"niebla": fog, "nubes": clouds, "escarcha": frost}


class Command(BaseCommand):
    help = "Dibuja los GIF del clima de la mesa (lluvia, nieve…) y la niebla, las nubes y la escarcha en static/clima/."

    def add_arguments(self, parser):
        parser.add_argument("nombres", nargs="*", help="Solo estos (por defecto, todos)")

    def handle(self, *args, nombres=(), **options):
        wanted = list(nombres) or [*GIFS, *PICTURES]
        unknown = [n for n in wanted if n not in GIFS and n not in PICTURES]
        if unknown:
            raise CommandError(f"Desconocidos: {', '.join(unknown)}. Hay: {', '.join([*GIFS, *PICTURES])}.")
        OUT.mkdir(parents=True, exist_ok=True)
        for name in wanted:
            if name in GIFS:
                sheets, delay, dark, light = GIFS[name]()
                path = OUT / f"{name}.gif"
                gif(path, sheets, delay, dark, light)
            else:
                path = OUT / f"{name}.png"
                PICTURES[name](path)
            self.stdout.write(f"{path.name}: {path.stat().st_size // 1024} KB")
