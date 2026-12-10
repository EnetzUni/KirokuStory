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

When the automatic figure misses (a figure on a busy background, two people, a cut-off arm), the master traces it by
hand over the portrait (views_characters.silhouette_editor, silueta.js): `trace()` draws the silhouette from that figure.
The traced figure travels in the silhouette itself, so it can be traced again from where it was left: in its alpha,
254 under the figure and 255 elsewhere (invisible), with no field nor file of its own. `silhouette_source` says it was
traced («mano:» and the picture, without its framing): reframing the portrait keeps it; another picture, or «Volver a
la automática» (`automatic()`), makes the automatic one again.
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
TRACED = "mano:"  # how `silhouette_source` starts when its figure was traced by hand
TRACED_ALPHA = 254  # its alpha under a figure traced by hand: the figure, kept in the picture itself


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


def _picture(data):
    """The picture (BGR), no side over MAX_SIDE: the size silhouettes are worked at."""
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Not a picture")
    h0, w0 = img.shape[:2]
    scale = MAX_SIDE / max(h0, w0)
    if scale < 1:
        img = cv2.resize(img, (max(8, int(w0 * scale)), max(8, int(h0 * scale))), interpolation=cv2.INTER_AREA)
    return img


def find_figure(img, url):
    """Where the figure is (255) and is not (0), found by GrabCut around where the card looks (its framing, in `url`)."""
    import cv2
    import numpy as np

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
    return figure


def render(img, figure, traced=False):
    """The silhouette's PNG bytes: the scene in grey, almost black, tinted violet; the figure in solid black with a rim
    of pale light. Traced by hand, the figure goes in its alpha too (TRACED_ALPHA), to trace it again from there."""
    import cv2
    import numpy as np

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
    out = (np.clip(out, 0, 1) * 255).astype(np.uint8)
    if traced:
        alpha = np.where(figure > 127, TRACED_ALPHA, 255).astype(np.uint8)
        out = np.dstack([out, alpha])
    ok, png = cv2.imencode(".png", out)
    if not ok:
        raise ValueError("Could not encode")
    return png.tobytes()


def draw(data, url):
    """The silhouette's PNG bytes for a picture (its bytes and its URL, for the framing)."""
    img = _picture(data)
    return render(img, find_figure(img, url))


def _plain(url):
    """A picture's URL without its framing (#encuadre=…)."""
    return (url or "").split("#", 1)[0]


def _framed_like(url, portrait):
    """`url` with the framing of the portrait: the card shows the same part of the silhouette as of the picture."""
    framing = portrait.split("#", 1)[1] if "#" in portrait else ""
    return _plain(url) + (f"#{framing}" if framing else "")


def is_traced(character):
    """Whether its silhouette was traced by hand, on the picture it has now."""
    source = character.silhouette_source or ""
    return bool(character.silhouette) and source.startswith(TRACED) and source[len(TRACED):] == _plain(character.portrait)


def _keep(character, png, source):
    """Saves the silhouette's PNG in the image store as its silhouette, framed as its portrait."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"silueta-{character.pk}.png"
        path.write_bytes(png)
        objeto = guardar_archivo(path)
    character.silhouette = _framed_like(objeto.url, character.portrait)
    character.silhouette_source = source
    type(character).objects.filter(pk=character.pk).update(silhouette=character.silhouette,
                                                          silhouette_source=character.silhouette_source)
    return character.silhouette


def silhouette_of(character):
    """The URL of its silhouette, made now if it has none for this portrait; "" if it cannot be made (no portrait, no
    OpenCV, a picture that will not load): then the CSS filter does it. One traced by hand stays while the picture is
    the same, framed as the portrait is now."""
    if not character.portrait:
        return ""
    if character.silhouette and character.silhouette_source == character.portrait:
        return character.silhouette
    if is_traced(character):
        framed = _framed_like(character.silhouette, character.portrait)
        if framed != character.silhouette:
            character.silhouette = framed
            type(character).objects.filter(pk=character.pk).update(silhouette=framed)
        return framed
    if not available():
        return ""
    try:
        data = _picture_bytes(character.portrait)
        if not data:
            return ""
        png = draw(data, character.portrait)
    except Exception:  # a broken picture or link: no silhouette, the filter instead
        return ""
    return _keep(character, png, character.portrait)


def _figure_from(png, shape):
    """A figure (255 where it is) from a PNG traced by hand: where it is opaque, or white; the size of the picture."""
    import cv2
    import numpy as np

    mask = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
    if mask is None:
        raise ValueError("La figura no es una imagen.")
    if mask.ndim == 3 and mask.shape[2] == 4:
        mask = mask[..., 3]
    elif mask.ndim == 3:
        mask = cv2.cvtColor(mask, cv2.COLOR_BGR2GRAY)
    h, w = shape
    if mask.shape[:2] != (h, w):
        mask = cv2.resize(mask, (w, h), interpolation=cv2.INTER_LINEAR)
    return np.where(mask > 127, 255, 0).astype(np.uint8)


def trace(character, figure_png):
    """Its silhouette from a figure traced by hand over its portrait (a PNG, opaque or white where the figure is)."""
    if not character.portrait:
        raise ValueError("No tiene retrato: no hay silueta que trazar.")
    if not available():
        raise ValueError("Falta OpenCV en el servidor: no se pueden dibujar siluetas.")
    data = _picture_bytes(character.portrait)
    if not data:
        raise ValueError("No se puede leer su retrato.")
    img = _picture(data)
    png = render(img, _figure_from(figure_png, img.shape[:2]), traced=True)
    source = TRACED + _plain(character.portrait)
    return _keep(character, png, source if len(source) <= 1000 else character.portrait)


def automatic(character):
    """Back to the automatic silhouette: made again from its portrait, forgetting the one traced by hand."""
    character.silhouette_source = ""
    type(character).objects.filter(pk=character.pk).update(silhouette_source="")
    return silhouette_of(character)


def figure_png(character, automatic=False):
    """The figure its silhouette cuts out now, as a PNG (white on black) of the size silhouettes are worked at, and
    whether it was traced by hand: the one traced, if it has one (and `automatic` does not ask for the automatic one);
    else the automatic one. For the editor to start from it."""
    import cv2
    import numpy as np

    data = _picture_bytes(character.portrait) if character.portrait else None
    if not data or not available():
        raise ValueError("Sin retrato que leer.")
    img = _picture(data)
    figure = None
    if is_traced(character) and not automatic:
        stored = _picture_bytes(character.silhouette)
        drawn = cv2.imdecode(np.frombuffer(stored, np.uint8), cv2.IMREAD_UNCHANGED) if stored else None
        if drawn is not None and drawn.ndim == 3 and drawn.shape[2] == 4:
            figure = np.where(drawn[..., 3] == TRACED_ALPHA, 255, 0).astype(np.uint8)
            if figure.shape[:2] != img.shape[:2]:
                figure = cv2.resize(figure, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_NEAREST)
    traced = figure is not None
    if figure is None:
        figure = find_figure(img, character.portrait)
    ok, png = cv2.imencode(".png", figure)
    if not ok:
        raise ValueError("Could not encode")
    return png.tobytes(), traced
