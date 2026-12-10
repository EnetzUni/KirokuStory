/* Kiroku Story · the cards of a fight (turns.html, partials/combat_card.html, cartas.css).

   - The dials: − and + of hit points and AP count at once on the card; held down, they repeat faster and faster. When the
     presses stop, they are sent together (one request: «pasos»), and the fight comes back as it is.
   - What changed between two versions of the fight (an action of ours, or the refresh every few seconds with someone
     else's): a number flies off the picture, the card shakes or glows, the bar keeps a yellow trail of what was lost, the
     stamp of «Fuera de combate» falls, a new state pops in. Players, who do not see an enemy's numbers, see it shake
     when its wound grows.
   - The states: pressing a tag opens a box with what it does and, for whoever can touch the card, its rounds and its
     intensity (− and +) and «Quitar». «＋ Estado» opens the states to put on it, with their icons.
   - A folded card tilts towards the pointer, with a sheen; an unfolding one slides its body in.
   Everything is sent through a form[data-ajax] (mesa.js): its answer replaces #turnos and says its message. */
(function ($) {
  "use strict";
  if (!document.getElementById("turnos")) { return; }
  var REDUCED = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var MINUS = "−";

  function num(value) {
    if (value === null || value === undefined || value === "") { return null; }
    var n = Number(value);
    return isNaN(n) ? null : n;
  }
  function signed(n) { return (n > 0 ? "+" : MINUS) + Math.abs(n); }
  function pct(value, max) { return max > 0 ? Math.max(0, Math.min(100, Math.round(100 * value / max))) : 0; }
  function later(fn, ms) { return window.setTimeout(fn, ms); }

  // ---- Sending: a form of a moment through mesa.js, so the answer goes where all the others go ----
  function csrf() { return $("#turnos input[name=csrfmiddlewaretoken]").first().val() || $("input[name=csrfmiddlewaretoken]").first().val() || ""; }
  function send(url, fields, leaving) {
    if (leaving && navigator.sendBeacon) {
      // The page is going away: what was pressed still arrives (its answer, nobody waits for).
      var data = new FormData();
      fields.csrfmiddlewaretoken = csrf();
      $.each(fields, function (name, value) { if (value !== undefined && value !== null) { data.append(name, value); } });
      navigator.sendBeacon(url, data);
      return;
    }
    var $form = $('<form method="post" data-ajax data-target="#turnos" hidden></form>').attr("action", url);
    fields.csrfmiddlewaretoken = csrf();
    $.each(fields, function (name, value) {
      if (value !== undefined && value !== null) { $('<input type="hidden">').attr({ name: name, value: value }).appendTo($form); }
    });
    $form.appendTo(document.body).trigger("submit");
    $form.remove();
  }
  function actionOf(card) { return $(card).find("form[action]").first().attr("action"); }
  function cardById(id) { return document.getElementById("combatiente-" + id); }

  // ---- What each card showed: to see what changed ----
  var seen = {};
  var barFrom = {}; // "id:kind" → the value its bar was drawn at here (pressed on this screen), to start from there
  function snapshot(card) {
    return { vida: num(card.getAttribute("data-vida")), ap: num(card.getAttribute("data-ap")),
             herida: num(card.getAttribute("data-herida")) || 0, fuera: card.getAttribute("data-fuera") || "",
             estados: (card.getAttribute("data-estados") || "").split(/\s+/).filter(Boolean) };
  }
  function look(root, quiet) {
    $(root).find("details.carta[data-c]").each(function () {
      var id = this.getAttribute("data-c"), now = snapshot(this), before = seen[id];
      seen[id] = now;
      if (!quiet && before) { react(this, id, before, now); }
    });
  }
  function react(card, id, before, now) {
    var picture = card.querySelector(".carta-retrato");
    var hit = false, healed = false;
    // A hit sent from this card that its AP stopped whole: nothing changed but the shield held.
    if (lastHit && lastHit.id === id && Date.now() - lastHit.at < 4000 && now.vida !== null && now.vida === before.vida) {
      fly(picture, 0, "ap");
    }
    if (lastHit && lastHit.id === id) { lastHit = null; }
    ["vida", "ap"].forEach(function (kind) {
      if (now[kind] === null || before[kind] === null || now[kind] === before[kind]) { return; }
      var change = now[kind] - before[kind];
      fly(picture, change, kind);
      if (kind === "vida") { if (change < 0) { hit = true; } else { healed = true; } }
      var from = barFrom[id + ":" + kind];
      delete barFrom[id + ":" + kind];
      slideBar(card, kind, from === undefined ? before[kind] : from, now[kind]);
    });
    // Those who do not see its numbers see the wound grow.
    if (now.vida === null && now.herida > before.herida) { hit = true; }
    if (hit) { shake(card, picture); } else if (healed) { glow(card, picture); }
    if (now.fuera && now.fuera !== before.fuera) { $(card).find(".carta-sello").addClass("cae"); }
    now.estados.forEach(function (pk) {
      if (before.estados.indexOf(pk) < 0) { $(card).find("[data-estado='" + pk + "']").addClass("nuevo"); }
    });
  }
  function fly(picture, change, kind) {
    if (!picture) { return; }
    var $n = $('<span class="golpe" aria-hidden="true"></span>').text(change ? signed(change) : "0")
      .toggleClass("cura", change > 0).toggleClass("ap", kind === "ap").toggleClass("parado", !change).appendTo(picture);
    later(function () { $n.remove(); }, 1400);
  }
  function shake(card, picture) {
    if (picture) {
      var $f = $('<span class="golpe-flash" aria-hidden="true"></span>').appendTo(picture);
      later(function () { $f.remove(); }, 500);
    }
    if (REDUCED) { return; }
    card.classList.remove("sacudida");
    void card.offsetWidth;
    card.classList.add("sacudida");
    later(function () { card.classList.remove("sacudida"); }, 450);
  }
  function glow(card, picture) {
    if (picture) {
      var $f = $('<span class="golpe-flash cura" aria-hidden="true"></span>').appendTo(picture);
      later(function () { $f.remove(); }, 850);
    }
    card.classList.add("curada");
    later(function () { card.classList.remove("curada"); }, 700);
  }
  // The bars (the dial's and the tile's) start where they were and go where they are: the fill at once, the trail after.
  function slideBar(card, kind, from, to) {
    var dial = card.querySelector("[data-dial='" + kind + "']");
    var max = dial ? num(dial.getAttribute("data-max")) : null;
    var bars = [];
    if (dial && max) { bars = bars.concat($(dial).find(".dial-rastro, .dial-relleno").get()); }
    if (kind === "vida" && max) { bars = bars.concat($(card).find(".carta-gemas .barra>span").get()); }
    if (!bars.length || REDUCED) { return; }
    bars.forEach(function (bar) { bar.style.transition = "none"; bar.style.width = pct(from, max) + "%"; });
    void card.offsetWidth;
    bars.forEach(function (bar) { bar.style.transition = ""; bar.style.width = pct(to, max) + "%"; });
  }

  // ---- The dials: press, hold, and the presses go together ----
  var pending = {}; // "id:kind" → {base, delta, url, timer}
  var SEND_AFTER = 850;
  function dialValue(card, kind) { return num(card.getAttribute("data-" + kind)); }
  function paintDial(card, kind, p) {
    var dial = card && card.querySelector("[data-dial='" + kind + "']");
    if (!dial) { return; }
    var value = p.base + p.delta, max = num(dial.getAttribute("data-max"));
    var $cifra = $(dial).find(".dial-cifra");
    $cifra.find("[data-dial-valor]").text(value);
    if (!REDUCED) { $cifra.removeClass("bota"); void dial.offsetWidth; $cifra.addClass("bota"); }
    if (max) { $(dial).find(".dial-rastro, .dial-relleno").css("width", pct(value, max) + "%"); }
    $(dial).toggleClass("baja", kind === "vida" && !!max && value > 0 && value * 4 <= max);
    var $sum = $(dial).find(".dial-suma");
    if (p.delta) {
      if (!$sum.length) { $sum = $('<span class="dial-suma" aria-hidden="true"></span>').appendTo(dial); }
      $sum.text(signed(p.delta)).toggleClass("sube", p.delta > 0);
    } else {
      $sum.remove();
    }
    $(dial).toggleClass("pendiente", !!p.delta);
  }
  function refuse(dial) {
    $(dial).removeClass("no");
    void dial.offsetWidth;
    $(dial).addClass("no");
    later(function () { $(dial).removeClass("no"); }, 320);
  }
  function step(button) {
    var dial = button.closest(".dial"), card = button.closest(".carta");
    if (!dial || !card) { return false; }
    var id = card.getAttribute("data-c"), kind = dial.getAttribute("data-dial"), key = id + ":" + kind;
    var p = pending[key];
    if (!p) {
      var base = dialValue(card, kind);
      if (base === null) { return false; }
      p = pending[key] = { base: base, delta: 0, url: $(button).closest("form").attr("action") };
    }
    var sign = button.classList.contains("menos") ? -1 : 1;
    var next = p.base + p.delta + sign, max = num(dial.getAttribute("data-max"));
    // Not over its maximum; AP not under 0 (hit points may: the server says where a character falls or dies).
    if ((max !== null && next > max) || (kind === "ap" && next < 0)) { refuse(dial); return false; }
    p.delta += sign;
    paintDial(card, kind, p);
    window.clearTimeout(p.timer);
    p.timer = later(function () { commit(key); }, SEND_AFTER);
    document.body.classList.add("cambio-pendiente");
    return true;
  }
  function commit(key, leaving) {
    var p = pending[key];
    delete pending[key];
    if (!Object.keys(pending).length) { document.body.classList.remove("cambio-pendiente"); }
    if (!p || !p.delta) {
      var parts0 = key.split(":"), card0 = cardById(parts0[0]);
      if (card0 && p) { paintDial(card0, parts0[1], p); }
      return;
    }
    var parts = key.split(":"), id = parts[0], kind = parts[1];
    barFrom[key] = p.base + p.delta; // its bar is already there
    send(p.url, { combatiente: id, accion: kind + (p.delta < 0 ? "_menos" : "_mas"), pasos: Math.abs(p.delta) }, leaving);
  }
  // The fight came back while presses were waiting: show them again on the new card.
  function repaintPending() {
    Object.keys(pending).forEach(function (key) {
      var parts = key.split(":"), card = cardById(parts[0]);
      if (card) { paintDial(card, parts[1], pending[key]); }
    });
  }
  var holding = null;
  function stopHold() {
    if (!holding) { return; }
    window.clearTimeout(holding.timer);
    holding.button.classList.remove("pulsado");
    holding = null;
  }
  $(document).on("pointerdown", "#turnos [data-diales] .dial-btn", function (event) {
    if (event.button !== 0) { return; }
    event.preventDefault(); // no focus ring, no text chosen, no long-press menu
    stopHold();
    var button = this, wait = 420;
    button.classList.add("pulsado");
    if (!step(button)) { button.classList.remove("pulsado"); return; }
    holding = { button: button, timer: null };
    var again = function () {
      if (!holding || holding.button !== button) { return; }
      if (!step(button)) { stopHold(); return; }
      wait = Math.max(45, wait * 0.78);
      holding.timer = later(again, wait);
    };
    holding.timer = later(again, wait);
  });
  $(document).on("pointerup pointercancel", stopHold);
  $(document).on("pointerleave", "#turnos [data-diales] .dial-btn", stopHold);
  $(window).on("blur", stopHold);
  // The click that follows a press does nothing more; one from the keyboard (Enter, space) is one press.
  $(document).on("click", "#turnos [data-diales] .dial-btn", function (event) {
    event.preventDefault();
    if (event.detail === 0) { step(this); }
  });
  // The arrows over a dial's button: up adds one, down takes one.
  $(document).on("keydown", "#turnos [data-diales] .dial-btn", function (event) {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") { return; }
    event.preventDefault();
    var other = $(this).closest(".dial").find(event.key === "ArrowUp" ? ".dial-btn.mas" : ".dial-btn.menos")[0];
    if (other) { step(other); }
  });

  // ---- Damage: Shift + Enter heals; after a hit from the keyboard, the box is ready for the next one ----
  var refocus = null, lastHit = null;
  $(document).on("click", "#turnos .carta-dano [value=dano]", function () {
    lastHit = { id: this.closest(".carta").getAttribute("data-c"), at: Date.now() };
  });
  $(document).on("keydown", "#turnos .carta-dano input[name=cantidad]", function (event) {
    if (event.key === "Enter" && event.shiftKey) {
      event.preventDefault();
      $(this).closest("form").find("[data-curar]").trigger("click");
    }
  });
  $(document).on("submit", "#turnos .carta-dano", function () {
    var box = this.querySelector("input[name=cantidad]");
    refocus = box && document.activeElement === box ? box.id : null;
    // Enter in the box is «Daño» (its first button); «Curar» says so with its click, which comes first.
    var sender = $(this).data("submitter");
    if (!sender || sender.value === "dano") { lastHit = { id: this.closest(".carta").getAttribute("data-c"), at: Date.now() }; }
  });

  // ---- The box over a card ----
  var $pop = null, $veil = null, popFor = null, popWhat = null, popPending = null;
  function popBox() {
    if ($pop) { return $pop; }
    $veil = $('<div class="carta-pop-velo" hidden></div>').appendTo(document.body);
    $pop = $('<div class="carta-pop" role="dialog" aria-modal="false" hidden>' +
             '<div class="carta-pop-cabeza"><span class="carta-pop-signo"></span><b class="carta-pop-titulo" id="carta-pop-titulo"></b>' +
             '<button type="button" class="carta-pop-cerrar" aria-label="Cerrar">✕</button></div>' +
             '<div class="carta-pop-cuerpo"></div></div>').attr("aria-labelledby", "carta-pop-titulo").appendTo(document.body);
    $pop.on("click", ".carta-pop-cerrar", function () { closePop(true); });
    $veil.on("click", function () { closePop(true); });
    return $pop;
  }
  function placePop(anchor) {
    var box = $pop[0];
    if (window.matchMedia("(max-width: 600px)").matches) { $veil.prop("hidden", false); return; }
    $veil.prop("hidden", true);
    var r = anchor.getBoundingClientRect(), w = box.offsetWidth, h = box.offsetHeight;
    var left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), document.documentElement.clientWidth - w - 8);
    var top = r.bottom + 8;
    if (top + h > window.innerHeight - 8 && r.top - h - 8 > 8) { top = r.top - h - 8; }
    box.style.left = (left + window.scrollX) + "px";
    box.style.top = (top + window.scrollY) + "px";
  }
  function openPop(anchor, what, title, sign, body) {
    popBox();
    popWhat = what; // how to find its anchor in a new version of the fight
    $pop.find(".carta-pop-titulo").empty().append(title);
    $pop.find(".carta-pop-signo").empty().append(sign || "");
    $pop.find(".carta-pop-cuerpo").empty().append(body);
    $pop.prop("hidden", false);
    placePop(anchor);
    popFor = anchor;
    $(".estado-nuevo[aria-expanded=true]").attr("aria-expanded", "false");
    if ($(anchor).is(".estado-nuevo")) { $(anchor).attr("aria-expanded", "true"); }
    var first = $pop.find(".carta-pop-cuerpo button, .carta-pop-cuerpo input").first();
    (first.length ? first : $pop.find(".carta-pop-cerrar")).trigger("focus");
  }
  function closePop(returnFocus) {
    if (!$pop || $pop.prop("hidden")) { return; }
    if (popPending) { popPending.flush(); }
    $pop.prop("hidden", true);
    $veil.prop("hidden", true);
    $(".estado-nuevo[aria-expanded=true]").attr("aria-expanded", "false");
    var back = popFor;
    popFor = null;
    if (returnFocus && back && document.body.contains(back)) { back.focus(); }
  }
  $(document).on("keydown", function (event) { if (event.key === "Escape") { closePop(true); } });
  $(document).on("pointerdown", function (event) {
    if (!$pop || $pop.prop("hidden")) { return; }
    if ($(event.target).closest(".carta-pop, [data-estado-abrir], [data-poner-estado]").length) { return; }
    closePop(false);
  });
  // A small dial for the box: − value +, within lo and hi; with `empty`, under lo it is none («−»).
  function stepper(label, value, lo, hi, onChange, empty) {
    var $row = $('<div class="carta-pop-fila"><span></span><span class="paso"><button type="button" class="menos">' + MINUS +
                 '</button><output></output><button type="button" class="mas">+</button></span></div>');
    $row.children("span").first().text(label);
    var $out = $row.find("output");
    function paint() {
      $out.text(value === null ? MINUS : value);
      $row.find(".menos").prop("disabled", value === null || (value <= lo && !empty));
      $row.find(".mas").prop("disabled", value !== null && value >= hi);
    }
    $row.on("click", "button", function () {
      var up = $(this).hasClass("mas");
      if (up) { value = value === null ? lo : Math.min(hi, value + 1); }
      else if (value === null) { return; }
      else { value = empty && value <= lo ? null : Math.max(lo, value - 1); }
      paint();
      onChange(value);
    });
    $row.find(".menos").attr("aria-label", label + ": uno menos");
    $row.find(".mas").attr("aria-label", label + ": uno más");
    paint();
    return $row;
  }

  // ---- A state's tag, pressed: what it does, its rounds and its intensity ----
  $(document).on("click", "#turnos [data-estado-abrir]", function () {
    var button = this, tag = button.closest("[data-estado]"), card = button.closest(".carta");
    if (popFor === button && !$pop.prop("hidden")) { closePop(true); return; }
    var pk = tag.getAttribute("data-estado"), can = tag.hasAttribute("data-tocar");
    var rounds = num(tag.getAttribute("data-rondas")), strength = num(tag.getAttribute("data-intensidad"));
    var levels = tag.hasAttribute("data-niveles");
    var $title = $("<span></span>").text(button.getAttribute("data-nombre"))
      .append($("<small></small>").text(button.getAttribute("data-quien")));
    var $sign = $('<span class="estado-signo" aria-hidden="true"></span>').text(button.getAttribute("data-icono"))
      .css("--tono", window.getComputedStyle(tag).getPropertyValue("--tono"));
    var $body = $("<div></div>").css({ display: "contents" });
    var text = button.getAttribute("title") || "";
    if (text) { $('<p class="carta-pop-texto"></p>').text(text).appendTo($body); }
    if (can) {
      var url = actionOf(card), changes = {}, timer = null;
      popPending = {
        flush: function (leaving) {
          window.clearTimeout(timer);
          if (!Object.keys(changes).length) { return; }
          var fields = $.extend({ combatiente: card.getAttribute("data-c"), accion: "estado_cambiar", estado: pk }, changes);
          changes = {};
          document.body.classList.remove("cambio-pendiente");
          send(url, fields, leaving);
        }
      };
      var queue = function (name, value) {
        changes[name] = value === null ? "" : value;
        document.body.classList.add("cambio-pendiente");
        window.clearTimeout(timer);
        timer = later(function () { if (popPending) { popPending.flush(); } }, 700);
      };
      if (rounds !== null) { $body.append(stepper("Rondas", rounds, 1, 99, function (v) { queue("rondas", v); })); }
      if (strength !== null || levels) {
        $body.append(stepper(levels ? "Nivel" : "Intensidad", strength, 1, levels ? 6 : 99,
                             function (v) { queue("intensidad", v); }, !levels));
      } else {
        $body.append(stepper("Intensidad", null, 1, 99, function (v) { queue("intensidad", v); }, true));
      }
      $('<button type="button" class="btn btn-pequeno btn-texto carta-pop-quitar"></button>').text("Quitar " + button.getAttribute("data-nombre"))
        .on("click", function () {
          popPending = null;
          window.clearTimeout(timer);
          document.body.classList.remove("cambio-pendiente");
          closePop(false);
          send(url, { combatiente: card.getAttribute("data-c"), accion: "estado_quitar", estado: pk });
        }).appendTo($body);
    } else {
      popPending = null;
    }
    openPop(button, "#combatiente-" + card.getAttribute("data-c") + " [data-estado='" + pk + "'] [data-estado-abrir]", $title, $sign, $body);
  });

  // ---- «＋ Estado»: the states to put on, with their icons ----
  var lastRounds = 1;
  function statesData() {
    var source = document.getElementById("estados-datos");
    try { return source ? JSON.parse(source.textContent) : []; } catch (e) { return []; }
  }
  $(document).on("click", "#turnos [data-poner-estado]", function () {
    var button = this, card = button.closest(".carta"), url = actionOf(card);
    if (popFor === button && !$pop.prop("hidden")) { closePop(true); return; }
    popPending = null;
    var has = {};
    $(card).find(".estado-abrir").each(function () { has[this.getAttribute("data-nombre")] = true; });
    var rounds = lastRounds, strength = null;
    var $body = $("<div></div>").css({ display: "contents" });
    $body.append(stepper("Rondas", rounds, 1, 99, function (v) { rounds = lastRounds = v; }));
    $body.append(stepper("Intensidad", strength, 1, 99, function (v) { strength = v; }, true));
    var all = statesData();
    var $grid = $('<div class="paleta-estados" role="group"></div>').attr("aria-label", "Estados");
    if (all.length > 12) {
      var $search = $('<input type="search" class="entrada paleta-buscar" autocomplete="off" placeholder="Buscar un estado…">')
        .attr("aria-label", "Buscar un estado");
      $search.on("input", function () {
        var q = this.value.trim().toLowerCase();
        $grid.children().each(function () { this.hidden = !!q && this.getAttribute("data-nombre").toLowerCase().indexOf(q) < 0; });
      });
      $search.on("keydown", function (event) {
        if (event.key === "Enter") { event.preventDefault(); $grid.children(":not([hidden])").first().trigger("click"); }
      });
      $body.append($search);
    }
    all.forEach(function (s) {
      $('<button type="button" class="paleta-estado"></button>').addClass("tono-" + (s.kind || "otro")).toggleClass("ya", !!has[s.name])
        .attr({ "data-nombre": s.name, title: has[s.name] ? "Ya lo tiene: dura lo más largo de los dos" : s.name })
        .append($('<span class="estado-signo" aria-hidden="true"></span>').text(s.icon || s.name.charAt(0).toUpperCase()))
        .append($("<span></span>").text(s.name))
        .on("click", function () {
          closePop(false);
          send(url, { combatiente: card.getAttribute("data-c"), accion: "estado_anadir", efecto: s.pk, rondas: rounds,
                      intensidad: strength === null ? "" : strength });
        }).appendTo($grid);
    });
    $body.append($grid);
    var $title = $("<span></span>").text("Poner un estado").append($("<small></small>").text(button.getAttribute("data-quien")));
    openPop(button, "[data-poner-estado='" + card.getAttribute("data-c") + "']", $title, null, $body);
    // With a mouse, straight to the search; on a phone the keyboard would cover the box.
    if ($search && window.matchMedia("(pointer: fine)").matches) { $search.trigger("focus"); }
  });

  // ---- On a touch screen, a long press on a card shows its whole picture (without folding or unfolding it) ----
  var longPress = null, swallowUntil = 0;
  function cancelLongPress() {
    if (longPress) { window.clearTimeout(longPress.timer); longPress.summary.classList.remove("apretando"); longPress = null; }
  }
  $(document).on("pointerdown", "#turnos details.carta > summary", function (event) {
    if (event.pointerType === "mouse" || $(event.target).closest("button").length) { return; }
    var summary = this, view = summary.querySelector(".carta-ver");
    if (!view) { return; }
    cancelLongPress();
    summary.classList.add("apretando");
    longPress = { summary: summary, x: event.clientX, y: event.clientY, timer: later(function () {
      cancelLongPress();
      swallowUntil = Date.now() + 700; // the lift of the finger must not fold the card nor close the picture
      if (navigator.vibrate) { navigator.vibrate(12); }
      $(view).trigger("click");
    }, 520) };
  });
  document.addEventListener("pointermove", function (event) {
    if (longPress && Math.abs(event.clientX - longPress.x) + Math.abs(event.clientY - longPress.y) > 10) { cancelLongPress(); }
  }, { passive: true });
  document.addEventListener("pointerup", cancelLongPress);
  document.addEventListener("pointercancel", cancelLongPress);
  window.addEventListener("click", function (event) {
    if (Date.now() < swallowUntil) { event.preventDefault(); event.stopPropagation(); swallowUntil = 0; }
  }, true);
  $(document).on("contextmenu", "#turnos details.carta > summary", function (event) {
    if (longPress || Date.now() < swallowUntil) { event.preventDefault(); }
  });

  // ---- A folded card tilts towards the pointer, with its sheen ----
  $(document).on("pointermove", "#turnos details.carta:not([open]) > summary", function (event) {
    if (event.pointerType !== "mouse" || REDUCED) { return; }
    var r = this.getBoundingClientRect(), x = (event.clientX - r.left) / r.width, y = (event.clientY - r.top) / r.height;
    var style = this.parentNode.style;
    style.setProperty("--ry", ((x - 0.5) * 12).toFixed(2) + "deg");
    style.setProperty("--rx", ((0.5 - y) * 10).toFixed(2) + "deg");
    this.style.setProperty("--gx", (x * 100).toFixed(1) + "%");
    this.style.setProperty("--gy", (y * 100).toFixed(1) + "%");
  });
  $(document).on("pointerleave", "#turnos details.carta > summary", function () {
    this.parentNode.style.removeProperty("--rx");
    this.parentNode.style.removeProperty("--ry");
  });
  // Unfolding: its body slides in (only when someone opens it, not when the fight refreshes with it open).
  $(document).on("click", "#turnos summary.carta-retrato", function (event) {
    if ($(event.target).closest("button").length) { return; }
    var card = this.parentNode;
    if (!card.open) {
      card.classList.add("abriendo");
      later(function () { card.classList.remove("abriendo"); }, 320);
    }
  });

  // Leaving the page with presses still waiting: they go now.
  window.addEventListener("pagehide", function () {
    Object.keys(pending).forEach(function (key) { window.clearTimeout(pending[key].timer); commit(key, true); });
    if (popPending) { popPending.flush(true); }
  });

  // ---- Every new version of the fight ----
  $(document).on("mesa:actualizado", function (event) {
    if (!$(event.target).is("#turnos")) { return; }
    look(event.target, false);
    repaintPending();
    if (popFor && !document.body.contains(popFor)) {
      // Its card was drawn again: the box stays, now for the new one; it closes if what it was about is gone.
      var again = popWhat ? $("#turnos").find(popWhat)[0] : null;
      if (again) { popFor = again; } else { popPending = null; closePop(false); }
    }
    if (refocus) {
      var box = document.getElementById(refocus);
      refocus = null;
      if (box && box.offsetParent) { box.focus(); }
    }
  });
  look(document, true);
})(jQuery);
