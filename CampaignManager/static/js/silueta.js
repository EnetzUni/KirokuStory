/* Kiroku Story · silueta.js: the master traces by hand the figure of a hidden character's silhouette
   (silhouette_editor.html, views_characters.silhouette_editor, silueta.py).

   The figure lives in a canvas of its own (`mask`: opaque white where the figure is), the size the server works at (no
   side over 640 px), so it can always be sent, even when the portrait comes from another site. Over the portrait, a
   layer shows it in violet with a bright edge, or, with «Ver el resultado en grande», the silhouette as the players
   will see it; the card beside it shows that always, framed as in a fight.

   Pincel paints along the pointer; Lazo fills what it goes round. «＋ Figura» adds, «− Fondo» takes away (X switches,
   Alt flips it while held). Undo and redo keep the last 30 steps (just the figure's alpha, to spare memory). It starts
   from the figure the silhouette has now: the one traced last time, or the automatic one. */
(function () {
  "use strict";
  var form = document.querySelector("[data-silueta]");
  if (!form) { return; }
  function one(selector) { return form.querySelector(selector); }

  var foto = one("[data-foto]"), capa = one("[data-capa]"), trazo = one("[data-trazo]"), previa = one("[data-previa]");
  var escenario = one("[data-escenario]"), lienzo = one("[data-lienzo]"), cursor = one("[data-cursor]");
  var aviso = one("[data-aviso]"), estado = one("[data-estado]"), campo = one("[data-figura-campo]");
  var grosor = one("[data-grosor]"), grosorValor = one("[data-grosor-valor]"), zoomValor = one("[data-zoom-valor]");
  var guardar = one("[data-guardar]"), deshacer = one("[data-deshacer]"), rehacer = one("[data-rehacer]");
  var verResultado = one("[data-ver-resultado]");

  var MAX_SIDE = 640, STEPS = 30, ZOOMS = [1, 1.5, 2, 3, 4];
  var mask = document.createElement("canvas"), solid = document.createElement("canvas"), ring = document.createElement("canvas");
  var W = 0, H = 0, zoom = 1, tool = "pincel", mode = "anadir";
  var undo = [], redo = [], drawing = null, changed = false, leaving = false, frame = 0;

  function ctx(canvas) { return canvas.getContext("2d"); }
  function tell(text) { aviso.textContent = text || ""; }
  function say(text) { estado.textContent = text || ""; }
  function brush() { return +grosor.value; }

  // ---- Sizes and zoom ----
  function setUp(width, height) {
    var scale = Math.min(1, MAX_SIDE / Math.max(width, height));
    W = Math.max(8, Math.floor(width * scale));
    H = Math.max(8, Math.floor(height * scale));
    [mask, solid, ring, capa, trazo, previa].forEach(function (canvas) { canvas.width = W; canvas.height = H; });
    fit();
  }
  function fitWidth() {
    var room = lienzo.clientWidth - 24, tall = Math.max(260, Math.min(window.innerHeight * 0.74, lienzo.clientHeight || 9999) - 24);
    return Math.max(120, Math.min(room, tall * W / H));
  }
  function fit(around) {
    if (!W) { return; }
    var before = escenario.getBoundingClientRect();
    var width = fitWidth() * zoom;
    escenario.style.width = width + "px";
    escenario.style.height = (width * H / W) + "px";
    zoomValor.textContent = Math.round(zoom * 100) + "%";
    if (around && before.width) {
      // The point under the pointer stays under it.
      var fx = (around.x - before.left) / before.width, fy = (around.y - before.top) / before.height;
      var after = escenario.getBoundingClientRect();
      lienzo.scrollLeft += (after.left + fx * after.width) - around.x;
      lienzo.scrollTop += (after.top + fy * after.height) - around.y;
    }
    sizeCursor();
  }
  function zoomTo(step, around) {
    var at = ZOOMS.indexOf(zoom);
    zoom = step === 0 ? 1 : ZOOMS[Math.max(0, Math.min(ZOOMS.length - 1, at + step))];
    fit(around);
  }

  // ---- The figure: from a PNG (white on black), and its undo steps (its alpha) ----
  function figureFrom(picture) {
    var scratch = document.createElement("canvas");
    scratch.width = W; scratch.height = H;
    var c = ctx(scratch);
    c.drawImage(picture, 0, 0, W, H);
    var data = c.getImageData(0, 0, W, H), p = data.data;
    for (var i = 0; i < p.length; i += 4) {
      var on = p[i] > 127;
      p[i] = p[i + 1] = p[i + 2] = 255;
      p[i + 3] = on ? 255 : 0;
    }
    return data;
  }
  function alphaOf() {
    var p = ctx(mask).getImageData(0, 0, W, H).data, a = new Uint8Array(W * H);
    for (var i = 0, j = 3; i < a.length; i++, j += 4) { a[i] = p[j]; }
    return a;
  }
  function putAlpha(a) {
    var data = ctx(mask).createImageData(W, H), p = data.data;
    for (var i = 0, j = 0; i < a.length; i++, j += 4) { p[j] = p[j + 1] = p[j + 2] = 255; p[j + 3] = a[i]; }
    ctx(mask).putImageData(data, 0, 0);
  }
  function remember() {
    undo.push(alphaOf());
    if (undo.length > STEPS) { undo.shift(); }
    redo = [];
    buttons();
  }
  function step(from, to) {
    if (!from.length) { return; }
    to.push(alphaOf());
    putAlpha(from.pop());
    touched();
  }
  function buttons() {
    deshacer.disabled = !undo.length;
    rehacer.disabled = !redo.length;
  }
  function touched() {
    changed = true;
    guardar.disabled = false;
    say(form.getAttribute("data-dirty") || "");
    buttons();
    paint();
  }

  // ---- What shows: the figure in violet with a bright edge, or the silhouette as the players will see it ----
  function solidFigure(color) {
    var c = ctx(solid);
    c.globalCompositeOperation = "source-over";
    c.clearRect(0, 0, W, H);
    c.drawImage(mask, 0, 0);
    c.globalCompositeOperation = "source-in";
    c.fillStyle = color;
    c.fillRect(0, 0, W, H);
    c.globalCompositeOperation = "source-over";
    return solid;
  }
  function edge() {
    // The figure grown by a couple of pixels, less the figure: a ring along its edge.
    var c = ctx(ring), d = Math.max(1.5, W / 320);
    c.globalCompositeOperation = "source-over";
    c.clearRect(0, 0, W, H);
    [[-d, 0], [d, 0], [0, -d], [0, d], [-d, -d], [d, d], [-d, d], [d, -d]].forEach(function (o) { c.drawImage(mask, o[0], o[1]); });
    c.globalCompositeOperation = "destination-out";
    c.drawImage(mask, 0, 0);
    c.globalCompositeOperation = "source-in";
    c.fillStyle = "rgba(255,236,255,.95)";
    c.fillRect(0, 0, W, H);
    c.globalCompositeOperation = "source-over";
    return ring;
  }
  function compose(canvas) {
    // As silueta.py draws it: the scene in grey, almost black, tinted violet; the figure solid, with a rim of light.
    var c = ctx(canvas);
    c.save();
    c.clearRect(0, 0, W, H);
    c.filter = "grayscale(1) brightness(.21)";
    c.drawImage(foto, 0, 0, W, H);
    c.filter = "none";
    c.globalCompositeOperation = "multiply";
    c.fillStyle = "rgb(230,165,225)";
    c.fillRect(0, 0, W, H);
    c.globalCompositeOperation = "lighter";
    c.fillStyle = "rgb(12,8,12)";
    c.fillRect(0, 0, W, H);
    c.globalCompositeOperation = "source-over";
    var figure = solidFigure("rgb(14,8,13)");
    c.shadowColor = "rgba(255,206,224,.95)";
    c.shadowBlur = Math.max(4, W / 55);
    c.drawImage(figure, 0, 0);
    c.shadowBlur = Math.max(1.5, W / 200);
    c.drawImage(figure, 0, 0);
    c.restore();
  }
  function paint() {
    if (frame) { return; }
    frame = window.requestAnimationFrame(function () {
      frame = 0;
      var c = ctx(capa);
      if (verResultado.checked) {
        compose(capa);
      } else {
        c.clearRect(0, 0, W, H);
        c.drawImage(solidFigure("rgba(146,72,226,.5)"), 0, 0);
        c.drawImage(edge(), 0, 0);
      }
      if (!drawing) { compose(previa); }
    });
  }

  // ---- Drawing ----
  function point(event) {
    var r = escenario.getBoundingClientRect();
    return { x: (event.clientX - r.left) * W / r.width, y: (event.clientY - r.top) * H / r.height };
  }
  function erasing(event) { return (mode === "quitar") !== !!(event && event.altKey); }
  function stroke(a, b, erase) {
    var c = ctx(mask);
    c.globalCompositeOperation = erase ? "destination-out" : "source-over";
    c.strokeStyle = c.fillStyle = "#FFFFFF";
    c.lineWidth = brush();
    c.lineCap = c.lineJoin = "round";
    c.beginPath();
    if (a.x === b.x && a.y === b.y) {
      c.arc(a.x, a.y, brush() / 2, 0, Math.PI * 2);
      c.fill();
    } else {
      c.moveTo(a.x, a.y);
      c.lineTo(b.x, b.y);
      c.stroke();
    }
    c.globalCompositeOperation = "source-over";
  }
  function lassoPath(c, points) {
    c.beginPath();
    c.moveTo(points[0].x, points[0].y);
    for (var i = 1; i < points.length; i++) { c.lineTo(points[i].x, points[i].y); }
  }
  function showLasso() {
    var c = ctx(trazo), r = escenario.getBoundingClientRect(), px = W / Math.max(1, r.width);
    c.clearRect(0, 0, W, H);
    if (!drawing || drawing.points.length < 2) { return; }
    lassoPath(c, drawing.points);
    c.closePath();
    c.fillStyle = drawing.erase ? "rgba(200,110,60,.22)" : "rgba(146,72,226,.22)";
    c.fill();
    c.lineWidth = 2 * px;
    c.setLineDash([6 * px, 5 * px]);
    c.strokeStyle = "#000000";
    c.stroke();
    c.lineDashOffset = 6 * px;
    c.strokeStyle = "#FFFFFF";
    c.stroke();
  }
  function fillLasso(points, erase) {
    if (points.length < 3) { return; }
    var c = ctx(mask);
    c.globalCompositeOperation = erase ? "destination-out" : "source-over";
    c.fillStyle = "#FFFFFF";
    lassoPath(c, points);
    c.closePath();
    c.fill();
    c.globalCompositeOperation = "source-over";
  }
  function sizeCursor() {
    var r = escenario.getBoundingClientRect(), size = brush() * r.width / Math.max(1, W);
    cursor.style.width = cursor.style.height = size + "px";
  }
  function moveCursor(event) {
    if (event.pointerType !== "mouse" || tool !== "pincel") { cursor.hidden = true; return; }
    var r = escenario.getBoundingClientRect();
    cursor.hidden = false;
    cursor.style.left = (event.clientX - r.left) + "px";
    cursor.style.top = (event.clientY - r.top) + "px";
    cursor.classList.toggle("quitar", erasing(event));
  }

  escenario.addEventListener("pointerdown", function (event) {
    if (!W || (event.pointerType === "mouse" && event.button !== 0)) { return; }
    event.preventDefault();
    escenario.setPointerCapture(event.pointerId);
    remember();
    var p = point(event);
    drawing = { erase: erasing(event), points: [p], last: p };
    if (tool === "pincel") { stroke(p, p, drawing.erase); paint(); }
  });
  escenario.addEventListener("pointermove", function (event) {
    moveCursor(event);
    if (!drawing) { return; }
    var p = point(event);
    if (tool === "pincel") {
      stroke(drawing.last, p, drawing.erase);
      drawing.last = p;
      paint();
    } else {
      drawing.points.push(p);
      showLasso();
    }
  });
  function finish() {
    if (!drawing) { return; }
    if (tool === "lazo") {
      fillLasso(drawing.points, drawing.erase);
      ctx(trazo).clearRect(0, 0, W, H);
    }
    drawing = null;
    touched();
  }
  escenario.addEventListener("pointerup", finish);
  escenario.addEventListener("pointercancel", finish);
  escenario.addEventListener("pointerleave", function () { cursor.hidden = true; });

  // ---- The tools ----
  function choose(selector, attribute, value) {
    form.querySelectorAll(selector).forEach(function (button) {
      button.setAttribute("aria-pressed", String(button.getAttribute(attribute) === value));
    });
  }
  function setTool(value) {
    tool = value;
    choose("[data-herramienta]", "data-herramienta", value);
    escenario.classList.toggle("lazo", value === "lazo");
    one("[data-grosor-caja]").classList.toggle("apagado", value === "lazo");
    if (value === "lazo") { cursor.hidden = true; }
  }
  function setMode(value) {
    mode = value;
    choose("[data-modo]", "data-modo", value);
  }
  function setBrush(value) {
    grosor.value = Math.max(+grosor.min, Math.min(+grosor.max, value));
    grosorValor.textContent = grosor.value;
    sizeCursor();
  }
  form.addEventListener("click", function (event) {
    var button = event.target.closest("button");
    if (!button) { return; }
    if (button.hasAttribute("data-herramienta")) { setTool(button.getAttribute("data-herramienta")); }
    else if (button.hasAttribute("data-modo")) { setMode(button.getAttribute("data-modo")); }
    else if (button.hasAttribute("data-zoom")) { zoomTo(+button.getAttribute("data-zoom")); }
    else if (button.hasAttribute("data-deshacer")) { step(undo, redo); }
    else if (button.hasAttribute("data-rehacer")) { step(redo, undo); }
    else if (button.hasAttribute("data-vaciar")) { remember(); ctx(mask).clearRect(0, 0, W, H); touched(); }
    else if (button.hasAttribute("data-desde-automatica")) { load(true); }
  });
  grosor.addEventListener("input", function () { setBrush(+grosor.value); });
  verResultado.addEventListener("change", paint);
  lienzo.addEventListener("wheel", function (event) {
    if (!event.ctrlKey && !event.metaKey) { return; }
    event.preventDefault();
    zoomTo(event.deltaY < 0 ? 1 : -1, { x: event.clientX, y: event.clientY });
  }, { passive: false });
  document.addEventListener("keydown", function (event) {
    var typing = /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName) && event.target.type !== "range" && event.target.type !== "checkbox";
    if (typing) { return; }
    var key = event.key.toLowerCase(), mod = event.ctrlKey || event.metaKey;
    if (mod && key === "z") { event.preventDefault(); if (event.shiftKey) { step(redo, undo); } else { step(undo, redo); } }
    else if (mod && key === "y") { event.preventDefault(); step(redo, undo); }
    else if (mod) { return; }
    else if (key === "b") { setTool("pincel"); }
    else if (key === "l") { setTool("lazo"); }
    else if (key === "x") { setMode(mode === "anadir" ? "quitar" : "anadir"); }
    else if (key === "[") { setBrush(brush() - Math.max(2, Math.round(brush() * 0.15))); }
    else if (key === "]") { setBrush(brush() + Math.max(2, Math.round(brush() * 0.15))); }
    else { return; }
  });
  window.addEventListener("resize", function () { fit(); });

  // ---- Its figure now (or the automatic one), to start from ----
  function load(automatic) {
    tell(form.getAttribute("data-buscando"));
    var url = form.getAttribute("data-figura") + (automatic ? "?automatica=1" : "");
    window.fetch(url, { credentials: "same-origin", cache: "no-store" }).then(function (response) {
      if (!response.ok) { throw new Error(String(response.status)); }
      var kind = response.headers.get("X-Figura");
      return response.blob().then(function (blob) { return { blob: blob, kind: kind }; });
    }).then(function (got) {
      var picture = new Image();
      picture.onload = function () {
        if (automatic || undo.length || changed) { remember(); }
        ctx(mask).putImageData(figureFrom(picture), 0, 0);
        URL.revokeObjectURL(picture.src);
        tell("");
        say(form.getAttribute(got.kind === "mano" ? "data-de-mano" : "data-de-automatica"));
        if (automatic) { touched(); } else { paint(); }
      };
      picture.src = URL.createObjectURL(got.blob);
    }).catch(function () {
      tell("");
      say(form.getAttribute("data-sin-figura"));
      paint();
    });
  }

  // ---- Saving ----
  form.addEventListener("submit", function (event) {
    var back = event.submitter && event.submitter.hasAttribute("data-automatica");
    if (!back) {
      if (!W) { event.preventDefault(); return; }
      campo.value = mask.toDataURL("image/png");
    }
    leaving = true;
    guardar.disabled = true;
  });
  window.addEventListener("beforeunload", function (event) {
    if (changed && !leaving) { event.preventDefault(); event.returnValue = ""; }
  });

  function start() {
    setUp(foto.naturalWidth, foto.naturalHeight);
    setTool("pincel");
    setMode("anadir");
    setBrush(Math.round(Math.max(W, H) / 22));
    load(false);
  }
  if (foto.complete && foto.naturalWidth) { start(); }
  else {
    foto.addEventListener("load", start);
    foto.addEventListener("error", function () { tell(form.getAttribute("data-sin-foto")); });
  }
})();
