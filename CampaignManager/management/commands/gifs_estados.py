"""Draw the GIFs of the states and of the master's «Pifia» and «Crítico» (CampaignManager/fx.py) into static/fx/.

    python manage.py gifs_estados            # all of them
    python manage.py gifs_estados quemado    # only some

Every GIF is 180 × 240 (the 3:4 of a card's picture) and loops without a jump: whatever moves does it on a phase that
comes back to its start after the last frame. A GIF has no soft transparency, so what glows is drawn over black (the
browser blends it with `screen`) and what stains over white (`multiply`): see fx.py. The same seeds give the same GIFs.
Glows are gaussian blobs added up in floating point (numpy); sharp shapes (drops, ropes, cracks, flakes, letters) are
drawn at twice the size and scaled down, so their edges are smooth.
"""
import math
import random
from pathlib import Path

import numpy as np
from django.core.management.base import BaseCommand, CommandError
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from CampaignManager import fx

W, H, S = 180, 240, 2  # size, and the supersampling of sharp shapes
OUT = Path(__file__).resolve().parents[2] / "static" / "fx"
TAU = 2 * math.pi
YY, XX = np.mgrid[0:H, 0:W].astype(np.float32)


# ---- Helpers ----

def canvas(color=(0, 0, 0)):
    """A sharp layer at twice the size."""
    return Image.new("RGB", (W * S, H * S), color)


def down(img):
    return img.resize((W, H), Image.LANCZOS)


def acc():
    """A glow layer: light added up, in floating point."""
    return np.zeros((H, W, 3), np.float32)


def blob(a, x, y, rx, ry, color, k=1.0):
    """A gaussian spot of light added to `a`, at (x, y) with radii (rx, ry)."""
    if rx <= 0.3 or ry <= 0.3 or k <= 0:
        return
    x0, x1 = int(max(0, x - 3 * rx)), int(min(W, x + 3 * rx + 1))
    y0, y1 = int(max(0, y - 3 * ry)), int(min(H, y + 3 * ry + 1))
    if x0 >= x1 or y0 >= y1:
        return
    dx = (XX[y0:y1, x0:x1] - x) / rx
    dy = (YY[y0:y1, x0:x1] - y) / ry
    g = np.exp(-(dx * dx + dy * dy) * 1.6) * k
    a[y0:y1, x0:x1] += g[..., None] * np.asarray(color, np.float32)


def to_img(a):
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "RGB")


def add(*images):
    out = images[0]
    for img in images[1:]:
        out = ImageChops.add(out, img)
    return out


def glow_of(sharp, radius, strength=1.0):
    """A sharp light layer with its halo: blurred copies added under it."""
    halo = sharp.filter(ImageFilter.GaussianBlur(radius))
    if strength != 1.0:
        halo = Image.eval(halo, lambda v: min(255, int(v * strength)))
    return add(halo, halo, sharp)


def mix(c1, c2, t):
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))


def ramp(stops, t):
    """A colour along stops [(t, (r, g, b)), …]."""
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        if t <= t1:
            return mix(c0, c1, (t - t0) / (t1 - t0) if t1 > t0 else 0)
    return stops[-1][1]


def phase(f, n, offset):
    return (f / n + offset) % 1.0


def star_points(cx, cy, r_out, r_in, points=5, turn=-math.pi / 2):
    pts = []
    for i in range(points * 2):
        r = r_out if i % 2 == 0 else r_in
        a = turn + i * math.pi / points
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def font(size):
    for name in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def edge_mask(width):
    """1 at the borders of the picture, 0 inside, in `width` pixels."""
    d = np.minimum(np.minimum(XX, W - 1 - XX), np.minimum(YY, H - 1 - YY))
    return np.clip(1 - d / width, 0, 1)


def noise(seed, scale):
    """Smooth value noise in [0, 1]: random cells, scaled up with bicubic."""
    rng = np.random.default_rng(seed)
    small = rng.random((max(2, H // scale + 2), max(2, W // scale + 2))).astype(np.float32)
    img = Image.fromarray((small * 255).astype(np.uint8), "L").resize((W, H), Image.BICUBIC)
    return np.asarray(img, np.float32) / 255


def lightning(rng, a, b, roughness, depth=6):
    """A jagged line from a to b: midpoints pushed sideways, again and again."""
    pts = [a, b]
    spread = roughness
    for _ in range(depth):
        out = [pts[0]]
        for p, q in zip(pts, pts[1:]):
            mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
            dx, dy = q[0] - p[0], q[1] - p[1]
            length = math.hypot(dx, dy) or 1
            off = rng.uniform(-spread, spread)
            out += [(mx - dy / length * off, my + dx / length * off), q]
        pts = out
        spread *= 0.55
    return pts


# ---- The states ----

def sangrado():
    """Blood: a dark stain along the top that drips, drops that swell and fall, and runs that slide down."""
    n, rng = 26, random.Random(7)

    def band(x):
        return (11 + 4 * math.sin(x / 19) + 3 * math.sin(x / 7 + 1.3)) * S

    sources = [(0.07, 0.00, 1.0), (0.24, 0.45, 0.8), (0.41, 0.15, 1.15), (0.58, 0.70, 0.9), (0.76, 0.30, 1.05),
               (0.92, 0.58, 0.85)]
    runs = [(0.15, 0.30), (0.50, 0.22), (0.84, 0.36), (0.33, 0.14)]
    frames = []
    for f in range(n):
        img = canvas((255, 255, 255))
        d = ImageDraw.Draw(img)
        edge = [(x * S, band(x)) for x in range(0, W + 1, 2)]
        d.polygon([(0, 0), (W * S, 0)] + edge[::-1], fill=(112, 6, 16))
        d.line([(x, y - 3 * S) for x, y in edge], fill=(150, 14, 26), width=3 * S)
        for rx, length in runs:  # still runs down from the stain, thicker at the top
            x = rx * W * S
            top, bottom = band(rx * W), length * H * S
            d.polygon([(x - 3.2 * S, top - 2), (x + 3.2 * S, top - 2), (x + 1.6 * S, bottom), (x - 1.6 * S, bottom)],
                      fill=(118, 8, 18))
            d.ellipse((x - 2.6 * S, bottom - 2.6 * S, x + 2.6 * S, bottom + 3 * S), fill=(118, 8, 18))
        for sx, offset, size in sources:
            p = phase(f, n, offset)
            x = sx * W * S
            y0 = band(sx * W)
            if p < 0.42:  # it swells at the edge of the stain
                g = p / 0.42
                r = (2 + 4.5 * g) * size * S
                cy = y0 + r * (0.6 + 0.9 * g)
                d.polygon([(x - r * 0.55, y0 - 2), (x + r * 0.55, y0 - 2), (x + r * 0.9, cy), (x - r * 0.9, cy)],
                          fill=(118, 8, 18))
                d.ellipse((x - r, cy - r, x + r, cy + r * 1.15), fill=(118, 8, 18))
                d.ellipse((x - r * 0.45, cy - r * 0.5, x - r * 0.05, cy - r * 0.05), fill=(205, 120, 125))
            else:  # it falls, faster and faster, with a thin thread at first
                q = (p - 0.42) / 0.58
                r = 6.2 * size * S
                y = y0 + 9 * S + (H * S + 20 * S) * q ** 1.7
                if q < 0.22:
                    d.line([(x, y0), (x, y - 2.2 * r)], fill=(118, 8, 18), width=max(1, int((1 - q / 0.22) * 3 * S)))
                d.polygon([(x, y - 2.7 * r), (x - r * 0.93, y - r * 0.35), (x + r * 0.93, y - r * 0.35)], fill=(128, 9, 20))
                d.ellipse((x - r, y - r, x + r, y + r), fill=(128, 9, 20))
                d.ellipse((x - r * 0.55, y - r * 0.6, x - r * 0.1, y - r * 0.1), fill=(214, 140, 145))
        frames.append(down(img))
    return frames, 70


def quemado():
    """Fire: tongues of flame that sway and leap from the bottom (light added up: white-yellow at the root, red at the
    tips), flickering sparks among them and embers that fly up."""
    n, rng = 22, random.Random(3)
    stops = [(0, (255, 250, 220)), (0.12, (255, 214, 90)), (0.34, (255, 128, 18)), (0.6, (210, 46, 6)), (1, (60, 6, 0))]
    tongues = [dict(x=(i + rng.uniform(-0.3, 0.3)) / 6.5, height=rng.uniform(0.38, 0.62), width=rng.uniform(15, 22),
                    sway=rng.random(), cycles=rng.choice([1, 2])) for i in range(-0, 8)]
    flames = [dict(x=rng.uniform(-0.08, 1.08), off=rng.random(), reach=rng.uniform(0.35, 0.75), r=rng.uniform(6, 12),
                   sway=rng.random(), amp=rng.uniform(2, 7)) for _ in range(110)]
    embers = [dict(x=rng.uniform(0.05, 0.95), off=rng.random(), reach=rng.uniform(0.75, 1.0), sway=rng.random())
              for _ in range(18)]
    frames = []
    for f in range(n):
        a = acc()
        beat = 0.85 + 0.15 * math.sin(TAU * f / n)
        blob(a, W / 2, H + 12, W * 0.8, 56 * beat, (255, 100, 12), 1.1)  # the glow of the embers along the bottom
        for tg in tongues:  # each tongue: blobs up a swaying line, thinner and redder to its tip
            lick = 0.82 + 0.18 * math.sin(TAU * (f / n * tg["cycles"] + tg["sway"]))
            top = H * (1 - tg["height"] * lick)
            for k in range(14):
                u = k / 13
                y = H + 6 - (H + 6 - top) * u
                x = tg["x"] * W + math.sin(TAU * (f / n * tg["cycles"] + tg["sway"] + u * 0.6)) * 9 * u
                r = tg["width"] * (1 - u) ** 0.9 + 2
                blob(a, x, y, r * 0.62, r * 1.1, ramp(stops, u), 0.42)
        for p in flames:
            t = phase(f, n, p["off"])
            y = H * (1.04 - t * p["reach"])
            x = p["x"] * W + math.sin(TAU * (t * 2 + p["sway"])) * p["amp"]
            r = p["r"] * (1 - t) ** 0.75
            blob(a, x, y, r * 0.6, r * 1.3, ramp(stops, min(1, t * 1.2)), 0.5 * (1 - t) ** 0.35)
        for e in embers:
            t = phase(f, n, e["off"])
            x = e["x"] * W + math.sin(TAU * (t + e["sway"])) * 10
            y = H * (1.02 - t * e["reach"])
            twinkle = 0.6 + 0.4 * math.sin(TAU * (t * 6 + e["sway"]))
            blob(a, x, y, 1.6, 1.6, (255, 225, 130), 2.0 * (1 - t) * twinkle)
        frames.append(to_img(a))
    return frames, 60


def helado():
    """Ice that glows: frost growing in from the borders, cracks, snowflakes that drift down and sparkles."""
    n, rng = 24, random.Random(11)
    frost = edge_mask(26) ** 2.2 * (0.45 + 0.55 * noise(5, 9)) * (0.55 + 0.45 * noise(6, 3))
    base = np.zeros((H, W, 3), np.float32)
    base += frost[..., None] * np.array([150, 205, 255], np.float32)
    needles = canvas()
    d = ImageDraw.Draw(needles)
    for _ in range(110):  # crystals: short needles near the borders, pointing inwards
        side = rng.randrange(4)
        depth = rng.random() ** 3 * 22
        along = rng.uniform(0, 1)
        x, y = [(along * W, depth), (W - depth, along * H), (along * W, H - depth), (depth, along * H)][side]
        angle = [math.pi / 2, math.pi, -math.pi / 2, 0][side] + rng.uniform(-0.9, 0.9)
        length = rng.uniform(3, 10) * (1 - depth / 40)
        x2, y2 = x + math.cos(angle) * length, y + math.sin(angle) * length
        d.line([(x * S, y * S), (x2 * S, y2 * S)], fill=(150, 195, 230), width=S)
    cracks = canvas()
    d = ImageDraw.Draw(cracks)
    for a_pt, b_pt in [((0, 0.12), (0.42, 0.34)), ((1, 0.78), (0.6, 0.6)), ((0.18, 1), (0.36, 0.72)), ((1, 0.2), (0.78, 0.36))]:
        pts = lightning(rng, (a_pt[0] * W * S, a_pt[1] * H * S), (b_pt[0] * W * S, b_pt[1] * H * S), 18 * S, 5)
        d.line(pts, fill=(175, 215, 245), width=S)
        mid = pts[len(pts) // 2]
        twig = lightning(rng, mid, (mid[0] + rng.uniform(-40, 40) * S, mid[1] + rng.uniform(-30, 30) * S), 8 * S, 3)
        d.line(twig, fill=(130, 180, 225), width=S)
    still = add(to_img(base), down(glow_of(add(needles, cracks), 3 * S, 0.45)))
    flakes = [dict(x=rng.uniform(0, 1), off=rng.random(), size=rng.uniform(2.5, 5.5), sway=rng.random(),
                   spin=rng.choice([-1, 1])) for _ in range(20)]
    sparkles = [dict(x=rng.uniform(0.08, 0.92), y=rng.uniform(0.08, 0.92), off=rng.random()) for _ in range(9)]
    frames = []
    for f in range(n):
        layer = canvas()
        d = ImageDraw.Draw(layer)
        for fl in flakes:
            t = phase(f, n, fl["off"])
            x = (fl["x"] * W + math.sin(TAU * (t + fl["sway"])) * 9) * S
            y = (-8 + t * (H + 16)) * S
            r = fl["size"] * S
            turn = fl["spin"] * TAU * t / 3
            for k in range(3):
                ang = turn + k * math.pi / 3
                dx, dy = math.cos(ang) * r, math.sin(ang) * r
                d.line([(x - dx, y - dy), (x + dx, y + dy)], fill=(240, 250, 255), width=S)
            d.ellipse((x - S, y - S, x + S, y + S), fill=(255, 255, 255))
        for sp in sparkles:
            t = phase(f, n, sp["off"])
            k = max(0.0, math.sin(TAU * t)) ** 3
            if k > 0.05:
                x, y, r = sp["x"] * W * S, sp["y"] * H * S, 7 * S * k
                d.line([(x - r, y), (x + r, y)], fill=(255, 255, 255), width=S)
                d.line([(x, y - r), (x, y + r)], fill=(255, 255, 255), width=S)
        frames.append(add(still, down(glow_of(layer, 2 * S, 0.7))))
    return frames, 80


def helado_tinte():
    """Under the ice: a cold blue that tints the picture, deeper at the borders."""
    tint = 1 - edge_mask(60) * 0.45 - (1 - edge_mask(60)) * 0.12
    shade = np.stack([tint * 0.72 + 0.12, tint * 0.86 + 0.1, np.full_like(tint, 1.0)], -1) * 255
    return [to_img(shade)], 1000


def veneno_tinte():
    """Poison, the stain: a purple haze that climbs from the bottom and swirls."""
    n, rng = 24, random.Random(21)
    clouds = [dict(x=rng.uniform(-0.1, 1.1), off=rng.random(), r=rng.uniform(26, 48)) for _ in range(16)]
    frames = []
    for f in range(n):
        a = acc()
        for c in clouds:
            t = phase(f, n, c["off"])
            x = c["x"] * W + math.sin(TAU * (t + c["off"])) * 12
            y = H * (1.15 - t * 0.95)
            blob(a, x, y, c["r"], c["r"] * 0.8, (60, 95, 30), 0.55 * math.sin(math.pi * t))
        bottom = np.clip((YY - H * 0.35) / (H * 0.65), 0, 1) ** 1.3
        a += bottom[..., None] * np.array([55, 90, 30], np.float32)
        a = np.minimum(a, np.array([95, 150, 60], np.float32))
        frames.append(to_img(255 - a))  # white minus green: purple, that multiplies over the picture
    return frames, 80


def veneno():
    """Poison, the glow: neon purple bubbles that rise, swell and burst, and toxic motes."""
    n, rng = 24, random.Random(22)
    bubbles = [dict(x=rng.uniform(0.06, 0.94), off=rng.random(), r=rng.uniform(4, 10), reach=rng.uniform(0.5, 0.95))
               for _ in range(14)]
    motes = [dict(x=rng.uniform(0, 1), off=rng.random()) for _ in range(22)]
    frames = []
    for f in range(n):
        layer = canvas()
        d = ImageDraw.Draw(layer)
        a = acc()
        for b in bubbles:
            t = phase(f, n, b["off"])
            x = (b["x"] * W + math.sin(TAU * (t * 2 + b["off"])) * 4) * S
            y = H * (1.04 - t * b["reach"]) * S
            if t < 0.86:
                r = b["r"] * (0.6 + 0.5 * t) * S
                d.ellipse((x - r, y - r, x + r, y + r), outline=(205, 95, 255), width=S + 1)
                d.ellipse((x - r * 0.55, y - r * 0.6, x - r * 0.15, y - r * 0.2), fill=(245, 210, 255))
            else:  # it bursts: a ring that opens and fades
                g = (t - 0.86) / 0.14
                r = b["r"] * (1.1 + 1.4 * g) * S
                tone = int(200 * (1 - g))
                d.ellipse((x - r, y - r, x + r, y + r), outline=(tone, tone // 2, tone), width=S)
        for m in motes:
            t = phase(f, n, m["off"])
            x = m["x"] * W + math.sin(TAU * (t + m["off"])) * 6
            y = H * (1.0 - t * 0.8)
            blob(a, x, y, 2.2, 2.2, (170, 60, 230), 1.4 * math.sin(math.pi * t))
        blob(a, W / 2, H + 6, W * 0.8, 50, (120, 30, 170), 0.8)
        frames.append(add(to_img(a), down(glow_of(layer, 3 * S, 0.9))))
    return frames, 70


def paralizado():
    """Paralysis: yellow twitch marks that flicker on both sides (the body fighting itself) and small sparks."""
    n, rng = 10, random.Random(31)
    frames = []
    for f in range(n):
        layer = canvas()
        d = ImageDraw.Draw(layer)
        frame_rng = random.Random(100 + f)
        for side in (0, 1):
            for _ in range(4):
                y = frame_rng.uniform(0.15, 0.85) * H * S
                x = (frame_rng.uniform(0.04, 0.2) if side == 0 else frame_rng.uniform(0.8, 0.96)) * W * S
                sign = -1 if side == 0 else 1
                for k in range(2):  # the two strokes of a comic twitch
                    dy = (k * 9 - 4.5) * S
                    zig = [(x, y + dy), (x + sign * 7 * S, y + dy - 6 * S), (x + sign * 13 * S, y + dy + 3 * S),
                           (x + sign * 20 * S, y + dy - 4 * S)]
                    d.line(zig, fill=(255, 235, 110), width=2 * S, joint="curve")
        for _ in range(5):
            x, y = frame_rng.uniform(0.1, 0.9) * W * S, frame_rng.uniform(0.15, 0.9) * H * S
            r = frame_rng.uniform(2, 5) * S
            for ang in (0, math.pi / 2, math.pi / 4, -math.pi / 4):
                d.line([(x - math.cos(ang) * r, y - math.sin(ang) * r), (x + math.cos(ang) * r, y + math.sin(ang) * r)],
                       fill=(255, 250, 200), width=S)
        a = acc()
        flicker = 0.55 + 0.45 * (f % 2)
        a += edge_mask(22)[..., None] * np.array([120, 100, 10], np.float32) * flicker
        frames.append(add(to_img(a), down(glow_of(layer, 2 * S, 0.8))))
    return frames, 70


def _halo(n, rng, extra=None):
    """A golden ring over the head with stars going round it (the ones behind, smaller and dimmer)."""
    cx, cy, rx, ry = W / 2, H * 0.15, W * 0.3, W * 0.075
    frames = []
    for f in range(n):
        layer = canvas()
        d = ImageDraw.Draw(layer)
        d.ellipse(((cx - rx) * S, (cy - ry) * S, (cx + rx) * S, (cy + ry) * S), outline=(190, 150, 50), width=S + 1)
        items = [("star", k / 4) for k in range(4)] if extra is None else extra
        drawn = []
        for kind, offset in items:
            ang = TAU * phase(f, n, offset)
            depth = math.sin(ang)  # -1 behind the head, 1 in front
            x, y = cx + rx * math.cos(ang), cy + ry * depth
            scale = 0.75 + 0.35 * (depth + 1) / 2
            light = 0.55 + 0.45 * (depth + 1) / 2
            drawn.append((depth, kind, x, y, scale, light))
        for depth, kind, x, y, scale, light in sorted(drawn):
            if kind == "star":
                r = 12 * scale * S
                spin = TAU * phase(f, n, 0) * 0.5
                d.polygon(star_points(x * S, y * S, r, r * 0.45, turn=spin - math.pi / 2),
                          fill=mix((0, 0, 0), (255, 222, 70), light))
                d.polygon(star_points(x * S, y * S, r * 0.45, r * 0.2, turn=spin - math.pi / 2),
                          fill=mix((0, 0, 0), (255, 252, 220), light))
            else:
                d.text((x * S, y * S), "?", font=font(int(30 * scale * S)), anchor="mm",
                       fill=mix((0, 0, 0), (150, 220, 255), light))
        frames.append(down(glow_of(layer, 3 * S, 0.9)))
    return frames


def aturdido():
    return _halo(24, random.Random(41)), 60


def confundido():
    items = [("star", 0.0), ("?", 0.2), ("star", 0.4), ("?", 0.6), ("star", 0.8)]
    return _halo(24, random.Random(42), items), 60


def electrificado():
    """Electricity: bolts that crackle across the picture (a white core in a blue glow), new ones each frame."""
    n = 12
    frames = []
    for f in range(n):
        rng = random.Random(500 + f)
        layer = canvas()
        d = ImageDraw.Draw(layer)
        bolts = 2 + (f % 3 == 0)
        for _ in range(bolts):
            sides = rng.sample(range(4), 2)

            def point(side):
                t = rng.uniform(0.1, 0.9)
                return [(t * W, 0), (W, t * H), (t * W, H), (0, t * H)][side]

            a_pt, b_pt = point(sides[0]), point(sides[1])
            pts = lightning(rng, (a_pt[0] * S, a_pt[1] * S), (b_pt[0] * S, b_pt[1] * S), 34 * S, 6)
            d.line(pts, fill=(235, 245, 255), width=2 * S, joint="curve")
            fork = rng.randrange(len(pts) // 3, len(pts) * 2 // 3)
            end = (pts[fork][0] + rng.uniform(-60, 60) * S, pts[fork][1] + rng.uniform(-60, 60) * S)
            d.line(lightning(rng, pts[fork], end, 14 * S, 4), fill=(200, 225, 255), width=S, joint="curve")
        glow = layer.filter(ImageFilter.GaussianBlur(6 * S))
        glow = Image.merge("RGB", [Image.eval(c, lambda v, m=m: min(255, int(v * m))) for c, m in zip(glow.split(), (0.6, 1.1, 2.4))])
        a = acc()
        a += edge_mask(26)[..., None] * np.array([30, 70, 160], np.float32) * (0.5 + 0.5 * (f % 2))
        frames.append(add(to_img(a), down(add(glow, glow, layer))))
    return frames, 70


def cegado():
    """Blindness: a dark band over the eyes and a darkness that closes in, breathing."""
    n = 18
    frames = []
    for f in range(n):
        beat = 0.5 + 0.5 * math.sin(TAU * f / n)
        r = np.sqrt(((XX - W / 2) / (W * 0.55)) ** 2 + ((YY - H * 0.34) / (H * 0.6)) ** 2)
        dark = np.clip((r - 0.35) / 0.8, 0, 1) ** 1.2 * (0.55 + 0.2 * beat)
        img = to_img(np.repeat((255 * (1 - dark))[..., None], 3, -1))
        band = canvas((255, 255, 255))
        d = ImageDraw.Draw(band)
        y = H * 0.27 * S
        wave = [(x * S, y + math.sin(x / 13 + f / n * TAU) * 2 * S) for x in range(0, W + 1, 3)]
        d.polygon(wave + [(x, yy + 22 * S) for x, yy in wave[::-1]], fill=(38, 34, 40))
        d.line([(x, yy + 4 * S) for x, yy in wave], fill=(70, 64, 74), width=S)
        frames.append(ImageChops.multiply(img, down(band)))
    return frames, 80


def aterrado():
    """Terror: gloom lines falling from the top, as in a comic, and a purple dark that throbs."""
    n, rng = 16, random.Random(51)
    lines = [dict(x=i / 26 + rng.uniform(-0.01, 0.01), length=rng.uniform(0.18, 0.5), off=rng.random()) for i in range(27)]
    frames = []
    for f in range(n):
        beat = 0.5 + 0.5 * math.sin(TAU * f / n)
        r = np.sqrt(((XX - W / 2) / (W * 0.6)) ** 2 + ((YY - H / 2) / (H * 0.6)) ** 2)
        dark = np.clip((r - 0.45) / 0.7, 0, 1) * (0.45 + 0.25 * beat)
        shade = np.stack([1 - dark * 0.75, 1 - dark, 1 - dark * 0.55], -1) * 255
        img = canvas((255, 255, 255))
        d = ImageDraw.Draw(img)
        for ln in lines:
            t = phase(f, n, ln["off"])
            length = ln["length"] * (0.75 + 0.25 * math.sin(TAU * t)) * H * S
            x = ln["x"] * W * S + math.sin(TAU * t) * S
            d.line([(x, 0), (x, length)], fill=(70, 50, 95), width=S)
        frames.append(ImageChops.multiply(to_img(shade), down(img)))
    return frames, 80


def atado():
    """Ropes across the body: twisted strands that tighten a little."""
    n = 16
    frames = []
    for f in range(n):
        img = canvas((255, 255, 255))
        d = ImageDraw.Draw(img)
        pull = 1 + 0.08 * math.sin(TAU * f / n)
        for (y0, y1) in [(0.44, 0.62), (0.66, 0.48), (0.55, 0.55)]:
            a_pt, b_pt = (-10 * S, y0 * H * S), ((W + 10) * S, y1 * H * S)
            width = 9 * S * pull
            d.line([a_pt, b_pt], fill=(120, 84, 42), width=int(width))
            length = math.hypot(b_pt[0] - a_pt[0], b_pt[1] - a_pt[1])
            ux, uy = (b_pt[0] - a_pt[0]) / length, (b_pt[1] - a_pt[1]) / length
            step = 7 * S
            for k in range(int(length / step) + 1):  # the twist: dark slants along the rope
                cx, cy = a_pt[0] + ux * k * step, a_pt[1] + uy * k * step
                d.line([(cx - uy * width * 0.45 - ux * 3 * S, cy + ux * width * 0.45 - uy * 3 * S),
                        (cx + uy * width * 0.45 + ux * 3 * S, cy - ux * width * 0.45 + uy * 3 * S)],
                       fill=(78, 52, 24), width=2 * S)
            d.line([(a_pt[0] - uy * width * 0.3, a_pt[1] + ux * width * 0.3), (b_pt[0] - uy * width * 0.3, b_pt[1] + ux * width * 0.3)],
                   fill=(176, 136, 86), width=S)
        frames.append(down(img))
    return frames, 90


def suspendido():
    """Held in the air: violet threads from the top that sway, and motes rising under."""
    n, rng = 20, random.Random(61)
    threads = [dict(x=rng.uniform(0.15, 0.85), end=rng.uniform(0.32, 0.6), off=rng.random()) for _ in range(6)]
    motes = [dict(x=rng.uniform(0.1, 0.9), off=rng.random()) for _ in range(14)]
    frames = []
    for f in range(n):
        layer = canvas()
        d = ImageDraw.Draw(layer)
        for th in threads:
            sway = math.sin(TAU * phase(f, n, th["off"])) * 6 * S
            top = (th["x"] * W * S + sway * 0.3, 0)
            end = (th["x"] * W * S + sway, th["end"] * H * S)
            d.line([top, end], fill=(215, 180, 255), width=S)
            d.ellipse((end[0] - 2 * S, end[1] - 2 * S, end[0] + 2 * S, end[1] + 2 * S), fill=(240, 220, 255))
        a = acc()
        for m in motes:
            t = phase(f, n, m["off"])
            blob(a, m["x"] * W, H * (1 - t * 0.6), 2, 2, (180, 120, 255), 1.3 * math.sin(math.pi * t))
        blob(a, W / 2, H * 0.72, W * 0.55, 40, (90, 50, 160), 0.7)
        frames.append(add(to_img(a), down(glow_of(layer, 3 * S, 0.8))))
    return frames, 70


def hechizado():
    """Charmed: pink hearts that rise around the head and a soft pink glow that beats."""
    n, rng = 24, random.Random(71)
    hearts = [dict(x=rng.uniform(0.12, 0.88), off=rng.random(), size=rng.uniform(6, 11)) for _ in range(7)]
    frames = []
    for f in range(n):
        layer = canvas()
        d = ImageDraw.Draw(layer)
        for h in hearts:
            t = phase(f, n, h["off"])
            x = (h["x"] * W + math.sin(TAU * (t + h["off"])) * 8) * S
            y = H * (0.95 - t * 0.85) * S
            r = h["size"] * (0.7 + 0.5 * t) * S
            tone = mix((0, 0, 0), (255, 120, 200), math.sin(math.pi * t))
            d.ellipse((x - r, y - r * 0.9, x, y + r * 0.1), fill=tone)
            d.ellipse((x, y - r * 0.9, x + r, y + r * 0.1), fill=tone)
            d.polygon([(x - r, y - r * 0.35), (x + r, y - r * 0.35), (x, y + r * 0.95)], fill=tone)
        a = acc()
        beat = 0.5 + 0.5 * math.sin(TAU * f / n)
        a += edge_mask(40)[..., None] * np.array([120, 30, 80], np.float32) * (0.5 + 0.5 * beat)
        frames.append(add(to_img(a), down(glow_of(layer, 2 * S, 0.7))))
    return frames, 70


def dormido():
    """Asleep: «Z» that float away from the head, growing and fading."""
    n = 24
    frames = []
    for f in range(n):
        layer = canvas()
        d = ImageDraw.Draw(layer)
        for k in range(3):
            t = phase(f, n, k / 3)
            x = (W * 0.55 + t * W * 0.3) * S
            y = (H * 0.38 - t * H * 0.3) * S
            size = int((16 + 20 * t) * S)
            tone = mix((0, 0, 0), (225, 235, 255), math.sin(math.pi * t))
            d.text((x, y), "Z", font=font(size), anchor="mm", fill=tone)
        frames.append(down(glow_of(layer, 2 * S, 0.6)))
    return frames, 80


def invisible():
    """Invisible: a shimmer of light that runs down the picture, as a mirage."""
    n, rng = 16, random.Random(81)
    frames = []
    for f in range(n):
        a = acc()
        t = f / n
        bands = np.sin((YY / H * 3 + XX / W * 0.6 - t) * TAU) * 0.5 + 0.5
        a += (bands ** 6)[..., None] * np.array([70, 90, 110], np.float32)
        for k in range(5):
            p = phase(f, n, k / 5)
            blob(a, (0.15 + 0.7 * ((k * 0.37) % 1)) * W, p * H, 3, 3, (200, 230, 255), math.sin(math.pi * p))
        frames.append(to_img(a))
    return frames, 80


def petrificado():
    """Stone: a grey grain with cracks (still: stone does not move)."""
    rng = random.Random(91)
    grain = 0.78 + 0.12 * noise(91, 6) + 0.1 * noise(92, 2)
    img = to_img(np.repeat((grain * 255)[..., None], 3, -1) * np.array([1.0, 0.98, 0.93], np.float32))
    cracks = canvas((255, 255, 255))
    d = ImageDraw.Draw(cracks)
    for a_pt, b_pt in [((0.1, 0.0), (0.45, 0.55)), ((0.9, 0.15), (0.6, 0.7)), ((0.3, 1), (0.55, 0.62)), ((0, 0.7), (0.3, 0.5))]:
        pts = lightning(rng, (a_pt[0] * W * S, a_pt[1] * H * S), (b_pt[0] * W * S, b_pt[1] * H * S), 16 * S, 5)
        d.line(pts, fill=(60, 58, 54), width=2 * S, joint="curve")
        d.line([(x + S, y + S) for x, y in pts], fill=(225, 222, 214), width=S)
    return [ImageChops.multiply(img, down(cracks))], 1000


def ralentizado():
    """Slowed: time grown thick. Slow rings that spread from the middle, a glowing hourglass whose sand trickles, and
    motes of light that drift down very slowly (long frames: everything goes at half speed)."""
    n, rng = 24, random.Random(121)
    motes = [dict(x=rng.uniform(0.05, 0.95), off=rng.random(), sway=rng.random(), r=rng.uniform(1.6, 2.6))
             for _ in range(16)]
    dist = np.hypot((XX - W / 2) / W, (YY - H * 0.5) / H)
    hx, hy, hw, hh = W * 0.8, H * 0.13, 15, 22  # the hourglass, top right
    grains = [rng.random() for _ in range(5)]
    frames = []
    for f in range(n):
        t = f / n
        a = acc()
        for k in range(3):  # the rings: each one spreads and fades, the next takes its place
            p = (t + k / 3) % 1.0
            ring = np.exp(-((dist - p * 0.75) / 0.022) ** 2) * (1 - p) ** 1.5
            a += ring[..., None] * np.array([70, 170, 200], np.float32) * 0.7
        a += edge_mask(30)[..., None] * np.array([20, 60, 90], np.float32) * (0.75 + 0.25 * math.sin(TAU * t))
        for m in motes:
            p = phase(f, n, m["off"])
            x = m["x"] * W + math.sin(TAU * (p + m["sway"])) * 5
            y = H * (-0.05 + p * 1.1)
            blob(a, x, y, m["r"], m["r"] * 1.8, (150, 225, 240), 1.1 * math.sin(math.pi * p))
        blob(a, hx, hy, 26, 30, (110, 80, 20), 0.6)  # the warm halo of the hourglass
        layer = canvas()
        d = ImageDraw.Draw(layer)
        cx, cy = hx * S, hy * S
        w, h = hw * S, hh * S
        frame = (235, 200, 120)
        d.line([(cx - w - 3 * S, cy - h), (cx + w + 3 * S, cy - h)], fill=frame, width=2 * S)
        d.line([(cx - w - 3 * S, cy + h), (cx + w + 3 * S, cy + h)], fill=frame, width=2 * S)
        glass = [(cx - w, cy - h), (cx + w, cy - h), (cx + 2 * S, cy), (cx + w, cy + h), (cx - w, cy + h),
                 (cx - 2 * S, cy)]
        d.polygon(glass, outline=(170, 210, 230), width=S)
        top = 0.75 - 0.35 * (0.5 - 0.5 * math.cos(TAU * t))  # the sand: it ebbs and comes back, without a jump
        sand = (255, 205, 90)
        ty = cy - h * top
        d.polygon([(cx - w * top, ty), (cx + w * top, ty), (cx, cy - S)], fill=sand)
        bottom = 1 - top + 0.25
        by = cy + h * (1 - bottom)
        d.polygon([(cx, by), (cx + w * bottom * 0.95, cy + h - S), (cx - w * bottom * 0.95, cy + h - S)], fill=sand)
        d.line([(cx, cy), (cx, by)], fill=sand, width=S)
        for g in grains:
            p = (t * 2 + g) % 1.0
            y = cy + (by - cy) * p
            d.ellipse((cx - S, y - S, cx + S, y + S), fill=(255, 235, 160))
        frames.append(add(to_img(a), down(glow_of(layer, 3 * S, 0.8))))
    return frames, 120


def drenado():
    """Magic drained: a broken arcane circle around the body that flickers as it dies out, and motes of blue magic that
    leave the body and are pulled away up and out, fading."""
    n, rng = 24, random.Random(131)
    cx, cy, rx, ry = W / 2, H * 0.55, W * 0.42, H * 0.16
    gaps = [(0.08, 0.17), (0.41, 0.47), (0.66, 0.78)]  # where the circle is broken, as parts of a turn
    motes = [dict(a=rng.uniform(0, TAU), off=rng.random(), spin=rng.choice([-1, 1]), r=rng.uniform(2.2, 3.6))
             for _ in range(30)]
    runes = [dict(x=rng.uniform(0.15, 0.85), off=rng.random(), kind=rng.randrange(4)) for _ in range(5)]
    frames = []
    for f in range(n):
        t = f / n
        rng_f = random.Random(900 + f)
        flicker = 0.55 + 0.45 * abs(math.sin(TAU * t * 3)) * (0.6 + 0.4 * rng_f.random())
        layer = canvas()
        d = ImageDraw.Draw(layer)
        steps = 120
        for k in range(steps):  # the circle, in short arcs; none in its gaps (they widen and narrow a little)
            u = k / steps
            if any(g0 - 0.02 * math.sin(TAU * t) <= u <= g1 + 0.02 * math.sin(TAU * t) for g0, g1 in gaps):
                continue
            a0, a1 = TAU * u, TAU * (u + 1 / steps)
            p0 = ((cx + rx * math.cos(a0)) * S, (cy + ry * math.sin(a0)) * S)
            p1 = ((cx + rx * math.cos(a1)) * S, (cy + ry * math.sin(a1)) * S)
            d.line([p0, p1], fill=mix((0, 0, 0), (130, 180, 255), flicker), width=2 * S)
            if k % 10 == 0:  # its marks
                ox, oy = math.cos(a0), math.sin(a0) * ry / rx
                d.line([p0, (p0[0] + ox * 5 * S, p0[1] + oy * 5 * S)], fill=mix((0, 0, 0), (170, 200, 255), flicker),
                       width=S)
        for r in runes:  # glyphs that come loose and float up, fading
            p = phase(f, n, r["off"])
            x, y = r["x"] * W * S, H * (0.62 - p * 0.55) * S
            tone = mix((0, 0, 0), (190, 160, 255), math.sin(math.pi * p) * 0.9)
            s = 6 * S
            shapes = [[(x - s, y + s), (x, y - s), (x + s, y + s)], [(x - s, y - s), (x + s, y + s), (x - s, y + s)],
                      [(x, y - s), (x, y + s), (x + s, y)], [(x - s, y), (x + s, y), (x, y - s), (x, y + s)]]
            d.line(shapes[r["kind"]], fill=tone, width=S + 1)
        a = acc()
        for m in motes:  # from the body outwards, turning, sucked away
            p = phase(f, n, m["off"])
            ang = m["a"] + m["spin"] * p * 1.6
            reach = p ** 1.3
            x = cx + math.cos(ang) * (8 + reach * W * 0.7)
            y = cy - p * H * 0.45 + math.sin(ang) * (6 + reach * H * 0.3)
            blob(a, x, y, m["r"], m["r"], (110, 165, 255), 2.6 * (1 - p) ** 0.8)
        blob(a, cx, cy, W * 0.35, H * 0.2, (50, 75, 170), 0.5 * flicker)
        frames.append(add(to_img(a), down(glow_of(layer, 3 * S, 0.9))))
    return frames, 70


# Where the sweat drops of Cansancio go, one more for each level: around the head, by the temples and the cheeks.
SWEAT = [(0.79, 0.15, 12, 0.0), (0.21, 0.18, 11, 0.35), (0.88, 0.33, 10, 0.6), (0.12, 0.36, 10, 0.15),
         (0.36, 0.04, 9, 0.8)]


def cansancio(level):
    """Exhaustion, at one level: as many cartoon sweat drops by the head as levels, each bobbing and shining."""
    n = 20
    frames = []
    for f in range(n):
        layer = canvas()
        d = ImageDraw.Draw(layer)
        for x, y, r, off in SWEAT[:level]:
            p = phase(f, n, off)
            x, y, r = x * W * S, (y * H + math.sin(TAU * p) * 2.5 + 2.4 * r) * S, r * S
            r *= 1 + 0.06 * math.sin(TAU * p)
            d.polygon([(x, y - 2.4 * r), (x - r * 0.92, y - r * 0.3), (x + r * 0.92, y - r * 0.3)], fill=(110, 185, 255))
            d.ellipse((x - r, y - r, x + r, y + r), fill=(110, 185, 255))
            d.ellipse((x - r * 0.55, y - r * 0.65, x - r * 0.05, y - r * 0.1), fill=(235, 248, 255))
            shine = max(0.0, math.sin(TAU * (p + 0.25))) ** 6
            if shine > 0.05:
                s = 6 * S * shine
                sx, sy = x + r * 0.55, y - r * 1.2
                d.line([(sx - s, sy), (sx + s, sy)], fill=(255, 255, 255), width=S)
                d.line([(sx, sy - s), (sx, sy + s)], fill=(255, 255, 255), width=S)
        frames.append(down(glow_of(layer, 2 * S, 0.5)))
    return frames, 70


# ---- The master's two buttons ----

def sudor():
    """«Pifia»: cartoon sweat drops by the head that bob, and little ones that slide down."""
    n, rng = 20, random.Random(101)
    big = [(0.8, 0.12, 13, 0.0), (0.2, 0.18, 10, 0.4), (0.9, 0.3, 8, 0.7)]
    small = [dict(x=rng.uniform(0.15, 0.85), off=rng.random()) for _ in range(6)]
    frames = []
    for f in range(n):
        layer = canvas()
        d = ImageDraw.Draw(layer)

        def drop(x, y, r):
            d.polygon([(x, y - 2.4 * r), (x - r * 0.92, y - r * 0.3), (x + r * 0.92, y - r * 0.3)], fill=(110, 185, 255))
            d.ellipse((x - r, y - r, x + r, y + r), fill=(110, 185, 255))
            d.ellipse((x - r * 0.55, y - r * 0.65, x - r * 0.05, y - r * 0.1), fill=(235, 248, 255))

        for x, y, r, off in big:
            bob = math.sin(TAU * phase(f, n, off)) * 3
            drop(x * W * S, (y * H + bob) * S, r * S)
        for s in small:
            t = phase(f, n, s["off"])
            drop(s["x"] * W * S, (H * 0.3 + t * H * 0.7) * S, 4 * S)
        frames.append(down(glow_of(layer, 2 * S, 0.5)))
    return frames, 60


def critico():
    """«Crítico»: golden rays that burst from the middle and turn, with a bright core and sparkles."""
    n, rng = 16, random.Random(111)
    angle = np.arctan2(YY - H / 2, XX - W / 2)
    dist = np.hypot(XX - W / 2, YY - H / 2) / (H * 0.6)
    sparkles = [dict(a=rng.uniform(0, TAU), off=rng.random()) for _ in range(12)]
    frames = []
    for f in range(n):
        t = f / n
        rays = (np.cos(angle * 12 + TAU * t / 2) * 0.5 + 0.5) ** 8
        rays2 = (np.cos(angle * 7 - TAU * t / 3) * 0.5 + 0.5) ** 12
        fall = np.clip(1.1 - dist, 0, 1)
        light = (rays * 0.9 + rays2 * 0.6) * fall ** 0.8
        a = light[..., None] * np.array([255, 205, 80], np.float32)
        blob(a, W / 2, H / 2, 34, 34, (255, 240, 180), 1.4)
        for sp in sparkles:
            p = phase(f, n, sp["off"])
            r = p * H * 0.55
            blob(a, W / 2 + math.cos(sp["a"]) * r, H / 2 + math.sin(sp["a"]) * r, 2.2, 2.2, (255, 250, 210), 2 * (1 - p))
        frames.append(to_img(a))
    return frames, 60


DRAW = {
    "sangrado": sangrado, "quemado": quemado, "helado": helado, "helado-tinte": helado_tinte, "veneno": veneno,
    "veneno-tinte": veneno_tinte, "paralizado": paralizado, "aturdido": aturdido, "confundido": confundido,
    "electrificado": electrificado, "cegado": cegado, "aterrado": aterrado, "atado": atado, "suspendido": suspendido,
    "hechizado": hechizado, "dormido": dormido, "invisible": invisible, "petrificado": petrificado, "sudor": sudor,
    "critico": critico, "ralentizado": ralentizado, "drenado": drenado,
    **{f"cansancio-{level}": (lambda level=level: cansancio(level)) for level in range(1, fx.LEVELS["cansancio"] + 1)},
}


def save(name, frames, ms):
    """The frames as a looping GIF, each with its own palette (dithered: the glows keep their gradients)."""
    images = [frame.convert("RGB").quantize(colors=255, method=Image.Quantize.MEDIANCUT,
                                             dither=Image.Dither.FLOYDSTEINBERG) for frame in frames]
    path = OUT / f"{name}.gif"
    if len(images) == 1:
        images[0].save(path)
    else:
        images[0].save(path, save_all=True, append_images=images[1:], duration=ms, loop=0, disposal=1, optimize=False)
    return path


class Command(BaseCommand):
    help = "Dibuja los GIF de los estados y de la Pifia y el Crítico en static/fx/."

    def add_arguments(self, parser):
        parser.add_argument("nombres", nargs="*", help="Solo estos (por defecto, todos)")

    def handle(self, *args, **options):
        needed = dict(fx.all_files())
        missing = set(needed) - set(DRAW)
        if missing:
            raise CommandError(f"Faltan dibujos para: {', '.join(sorted(missing))}.")
        names = options["nombres"] or list(needed)
        unknown = [name for name in names if name not in DRAW]
        if unknown:
            raise CommandError(f"No hay GIF con ese nombre: {', '.join(unknown)}.")
        OUT.mkdir(parents=True, exist_ok=True)
        for name in names:
            frames, ms = DRAW[name]()
            path = save(name, frames, ms)
            self.stdout.write(f"{path.name}: {len(frames)} fotogramas, {path.stat().st_size // 1024} KB")
