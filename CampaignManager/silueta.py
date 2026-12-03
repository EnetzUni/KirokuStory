"""The silhouette of a character hidden from the players (game rule 24): its picture turned into a dark scene with the
figure cut out in solid black and a pale rim of light around it, and a white «?» over it (mesa.css). Players can tell
something is there, not who.

The figure is found with OpenCV's GrabCut, started where the card looks: the part of the picture its framing shows
(almacen/encuadre.py, «#encuadre=x,y,zoom»), widened, is where it searches; around the framing point (a face, most often)
and downwards, the figure probably is; outside, the background surely is. What it finds is tidied (small specks out, holes
closed) and only the pieces that touch where the figure was expected stay. If the result is no figure (a speck, or the
whole picture), the silhouette is the scene all dark, without one: the secret is kept anyway.

The result is a PNG of the same proportions as the picture (so the card's framing applies to it as it is), saved in the
image store once (`Character.silhouette`) and made again only when the portrait changes (`silhouette_source`). Without
OpenCV and numpy the turns fall back to the CSS filter (#silueta, turns.html).
"""
import re
import tempfile
import urllib.request
from pathlib import Path

from almacen import encuadre
from almacen.models import Objeto
from almacen.servicios import guardar_archivo, id_de_url

MAX_SIDE = 640
MAX_BYTES = 15 * 1024 * 1024
CARD = 3 / 4  # a card's picture: width / height


def available():
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        return False
    return True


def _picture_bytes(url):
    """The picture's bytes: from the image store, or fetched (a link to another site)."""
    found = id_de_url(url)
    if found is not None:
        objeto = Objeto.objects.filter(pk=found).first()
        return objeto.ruta_absoluta.read_bytes() if objeto and objeto.ruta_absoluta.exists() else None
    plain = url.split("#", 1)[0]
    if not re.match(r"^https?://", plain):
        return None
    request = urllib.request.Request(plain, headers={"User-Agent": "Mozilla/5.0 (Kiroku Story)"})
    with urllib.request.urlopen(request, timeout=8) as response:
        return response.read(MAX_BYTES + 1)[:MAX_BYTES]


def _shown(w, h, fx, fy, zoom):
    """The part of the picture a card shows (x, y, width, height), as the CSS does it: object-fit cover at (fx %, fy %)
    in a 3:4 box, then scaled by `zoom` around that same point."""
    fx, fy = fx / 100, fy / 100
    if w / h > CARD:
        cw, ch, left, top = h * CARD, h, (w - h * CARD) * fx, 0
    else:
        cw, ch, left, top = w, w / CARD, 0, (h - w / CARD) * fy
    px, py = left + cw * fx, top + ch * fy
    vw, vh = cw / zoom, ch / zoom
    return px - vw * fx, py - vh * fy, vw, vh


def draw(data, url):
    """The silhouette's PNG bytes for a picture (its bytes and its URL, for the framing)."""
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Not a picture")
    h0, w0 = img.shape[:2]
    scale = MAX_SIDE / max(h0, w0)
    if scale < 1:
        img = cv2.resize(img, (max(8, int(w0 * scale)), max(8, int(h0 * scale))), interpolation=cv2.INTER_AREA)
    h, w = img.shape[:2]
    fx, fy, zoom = encuadre.leer(url) or encuadre.POR_DEFECTO
    vx, vy, vw, vh = _shown(w, h, fx, fy, zoom)
    # Where it searches: what the card shows, widened, so a zoomed card does not cut the figure with a straight edge.
    x0 = int(min(max(2, vx - vw * 0.25), w * 0.45))
    x1 = int(max(min(w - 3, vx + vw * 1.25), w * 0.55))
    y0 = int(min(max(2, vy - vh * 0.1), h * 0.45))
    y1 = h - 3
    mask = np.full((h, w), cv2.GC_BGD, np.uint8)
    mask[y0:y1, x0:x1] = cv2.GC_PR_BGD
    # The figure, probably: around the framing point (kept off the very edges) and downwards; surely, a small core.
    cx = int(min(max(vx + vw * fx / 100, vx + vw * 0.2), vx + vw * 0.8))
    cy = int(vy + vh * min(max(fy / 100, 0.2), 0.6))
    body = (cx, int(cy + vh * 0.22)), (max(4, int(vw * 0.28)), max(4, int(vh * 0.42)))
    cv2.ellipse(mask, body[0], body[1], 0, 0, 360, cv2.GC_PR_FGD, -1)
    core = (cx, min(h - 2, int(cy + vh * 0.08)))
    cv2.ellipse(mask, core, (max(3, int(vw * 0.06)), max(3, int(vh * 0.08))), 0, 0, 360, cv2.GC_FGD, -1)
    mask[:y0, :] = cv2.GC_BGD
    mask[:, :x0] = cv2.GC_BGD
    mask[:, x1:] = cv2.GC_BGD
    background, foreground = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    cv2.grabCut(img, mask, None, background, foreground, 6, cv2.GC_INIT_WITH_MASK)
    figure = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    round7 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    figure = cv2.morphologyEx(figure, cv2.MORPH_OPEN, round7)
    figure = cv2.morphologyEx(figure, cv2.MORPH_CLOSE, round7, iterations=2)
    # Only the pieces that touch where the figure was expected (not a lump of grass at the side).
    expected = np.zeros_like(figure)
    cv2.ellipse(expected, body[0], body[1], 0, 0, 360, 255, -1)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(figure)
    keep = [i for i in range(1, count) if (expected[labels == i] > 0).any()]
    figure = np.isin(labels, keep).astype(np.uint8) * 255 if keep else np.zeros_like(figure)
    window = figure[int(max(0, vy)):int(min(h, vy + vh)), int(max(0, vx)):int(min(w, vx + vw))]
    share = (window > 0).mean() if window.size else 0
    if not 0.05 <= share <= 0.8:
        figure[:] = 0  # no figure it can trust: the scene, all dark
    # The scene: the picture in grey, almost black, tinted violet. The figure: solid black, with a rim of pale light.
    grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255
    scene = np.dstack([grey * 0.16 + 0.05, grey * 0.10 + 0.03, grey * 0.13 + 0.05])  # BGR
    solid = np.array([0.06, 0.03, 0.05], np.float32)
    inside = cv2.GaussianBlur(figure, (0, 0), 1.5).astype(np.float32)[..., None] / 255
    out = scene * (1 - inside) + solid * inside
    if figure.any():
        rim = cv2.morphologyEx(figure, cv2.MORPH_GRADIENT,
                               cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))).astype(np.float32) / 255
        light = np.clip(cv2.GaussianBlur(rim, (0, 0), 4) * 1.6 + cv2.GaussianBlur(rim, (0, 0), 1.2), 0, 1)
        out = out + light[..., None] * np.array([1.0, 0.78, 0.85], np.float32)
    ok, png = cv2.imencode(".png", (np.clip(out, 0, 1) * 255).astype(np.uint8))
    if not ok:
        raise ValueError("Could not encode")
    return png.tobytes()


def silhouette_of(character):
    """The URL of its silhouette, made now if it has none for this portrait; "" if it cannot be made (no portrait, no
    OpenCV, a picture that will not load): then the CSS filter does it."""
    if not character.portrait:
        return ""
    if character.silhouette and character.silhouette_source == character.portrait:
        return character.silhouette
    if not available():
        return ""
    try:
        data = _picture_bytes(character.portrait)
        if not data:
            return ""
        png = draw(data, character.portrait)
    except Exception:  # a broken picture or link: no silhouette, the filter instead
        return ""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"silueta-{character.pk}.png"
        path.write_bytes(png)
        objeto = guardar_archivo(path)
    # Its framing goes with it: the same part of the picture shows.
    framing = character.portrait.split("#", 1)[1] if "#" in character.portrait else ""
    character.silhouette = objeto.url + (f"#{framing}" if framing else "")
    character.silhouette_source = character.portrait
    type(character).objects.filter(pk=character.pk).update(silhouette=character.silhouette,
                                                          silhouette_source=character.silhouette_source)
    return character.silhouette
