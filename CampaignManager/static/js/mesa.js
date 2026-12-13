/* Kiroku Story · interacción con jQuery.
   Without JavaScript every action still works: forms post and the page reloads.
   With it, forms marked data-ajax are sent with $.post and the server answers
   JSON with the HTML of the part that changed, rendered with the same partial
   template the page uses. */
(function ($) {
  "use strict";

  document.documentElement.classList.add("js");

  function csrfToken() {
    var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : $("input[name=csrfmiddlewaretoken]").first().val();
  }

  // jQuery effects (fadeIn, fadeOut...) are switched off for whoever asks the system for less motion.
  var lessMotion = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  if (lessMotion) { $.fx.off = lessMotion.matches; }

  $.ajaxSetup({
    headers: { "X-Requested-With": "XMLHttpRequest" },
    beforeSend: function (xhr, settings) {
      if (!/^(GET|HEAD|OPTIONS)$/i.test(settings.type)) {
        xhr.setRequestHeader("X-CSRFToken", csrfToken());
      }
    }
  });

  // ---- Menú de teléfonos y tabletas (partials/menu_movil.html) ----
  // A <details>: it opens by itself. Here: the page behind is dimmed while it is open, and it closes on tapping
  // outside it, with Escape, on choosing something in it, and when the screen grows into a computer's (where the
  // menu does not show). Opening it brings the header into view if the page was scrolled a little.
  var menu = document.querySelector("[data-menu-movil]");
  var velo = document.querySelector("[data-menu-velo]");
  if (menu && velo) {
    var closeMenu = function () { menu.open = false; };
    menu.addEventListener("toggle", function () {
      velo.hidden = !menu.open;
      if (menu.open && menu.getBoundingClientRect().top < 0) { window.scrollTo(window.scrollX, 0); }
    });
    velo.addEventListener("click", closeMenu);
    $(document).on("keydown", function (event) {
      if (event.key === "Escape" && menu.open) {
        closeMenu();
        menu.querySelector("summary").focus();
      }
    });
    $(menu).on("click", "a", closeMenu);
    var compact = window.matchMedia ? window.matchMedia("(max-width:1100px),(hover:none) and (pointer:coarse)") : null;
    if (compact) {
      var onChange = function () { if (!compact.matches) { closeMenu(); } };
      if (compact.addEventListener) { compact.addEventListener("change", onChange); } else { compact.addListener(onChange); }
    }
  }

  // ---- Secciones plegables que se recuerdan (menú del Mundo, aventuras terminadas) ----
  // <details data-recordar="key">: the browser keeps whether it was left open. The section
  // being read (data-aqui) always opens. Storage can fail (private mode): then nothing is kept.
  // Without a key (data-recordar alone) it goes by its id, page by page: restoreGroupFolds, further down.
  function remembered(key) {
    try { return window.localStorage.getItem("plegable:" + key); } catch (e) { return null; }
  }
  function remember(key, open) {
    try { window.localStorage.setItem("plegable:" + key, open ? "1" : "0"); } catch (e) { /* not kept */ }
  }
  function restoreFolds(root) {
    $(root).find("details[data-recordar]:not([data-recordar=''])").each(function () {
      var saved = remembered($(this).data("recordar"));
      if (saved !== null && !this.hasAttribute("data-aqui")) {
        this.open = saved === "1";
      }
    });
  }
  restoreFolds(document);
  $(document).on("mesa:actualizado", function (event) { restoreFolds(event.target); });
  $("[data-plegar-todo]").prop("hidden", false);
  // «toggle» does not bubble, so it is caught on its way down (capture), also for parts sent by AJAX.
  document.addEventListener("toggle", function (event) {
    var target = event.target;
    if (target.matches && target.matches("details[data-recordar]:not([data-recordar=''])")) {
      remember(target.getAttribute("data-recordar"), target.open);
    }
  }, true);
  $(document).on("click", "[data-plegar]", function () {
    var open = $(this).data("plegar") === "abrir";
    $(this).closest("nav, section, [data-plegables]").find("details[data-recordar], details.seccion-arbol").each(function () {
      this.open = open;
    });
  });
  // A link to something inside a folded section (#aventura-3, #sesion-12) opens the folds around it.
  function openHashTarget() {
    if (!window.location.hash) return;
    var target = document.getElementById(decodeURIComponent(window.location.hash.slice(1)));
    if (!target) return;
    var folds = $(target).parents("details").addBack("details");
    if (!folds.length) return;
    folds.prop("open", true);
    target.scrollIntoView();
  }
  openHashTarget();
  $(window).on("hashchange", openHashTarget);


  // ---- Formularios por AJAX ----
  // The button that sent the form, so its name/value travels with the data.
  // ":submit" also matches <button> without a type attribute (submit by default);
  // "[type=submit]" only matches the attribute, so it missed most buttons.
  $(document).on("click", "form[data-ajax] :submit", function () {
    $(this).closest("form").data("submitter", this);
  });

  // Buttons that delete something ask first (data-confirmar="the question").
  $(document).on("click", "[data-confirmar]", function (event) {
    if (!window.confirm($(this).data("confirmar"))) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  });

  function valuesOf($root) {
    var out = {};
    $root.find("[data-valor]").each(function () { out[$(this).data("valor")] = $(this).text().trim(); });
    return out;
  }

  function highlightChanges($root, before) {
    $root.find("[data-valor]").each(function () {
      var key = $(this).data("valor");
      if (key in before && before[key] !== $(this).text().trim()) {
        $(this).removeClass("cambio");
        void this.offsetWidth; // restart the animation
        $(this).addClass("cambio");
      }
    });
  }

  // Panels (<details>) that were open stay open when their part is replaced, and the boxes that scroll (.caja-scroll
  // with an id: the sheet's inventory, spells…) stay as far down as they were. A box out of the page does not scroll,
  // so the call returns what puts them back: call it once the new part is in. The page itself never moves either: a
  // press on a card, or a refresh, leaves the screen where it was (also after the next frames, when the cards are
  // packed again).
  function keepOpen($old, $new) {
    var pageX = window.scrollX, pageY = window.scrollY;
    var pageBack = function () { if (window.scrollX !== pageX || window.scrollY !== pageY) { window.scrollTo(pageX, pageY); } };
    $old.find("details[open][id]").each(function () { $new.find("#" + this.id).prop("open", true); });
    // What was typed in a box that must outlive the refresh (the search of «Añadir combatientes»).
    $old.find("input[data-conservar][id]").each(function () {
      var box = $new.find("#" + this.id)[0];
      if (box) { box.value = this.value; }
    });
    var scrolled = [];
    $old.find(".caja-scroll[id]").addBack(".caja-scroll[id]").each(function () {
      if (this.scrollTop || this.scrollLeft) { scrolled.push([this.id, this.scrollTop, this.scrollLeft]); }
    });
    return function () {
      scrolled.forEach(function (s) {
        var box = document.getElementById(s[0]);
        if (box) { box.scrollTop = s[1]; box.scrollLeft = s[2]; }
      });
      markOverflow(document);
      pageBack();
      window.requestAnimationFrame(function () { pageBack(); window.requestAnimationFrame(pageBack); });
    };
  }

  // ---- Boxes that scroll (.caja-scroll) ----
  // Those that hold more than they show get .desborda (the hand cursor). With a mouse, pressing on a part of one that is
  // not a button, a field, a link or a panel's title and dragging moves it, as a finger does on a phone; text in it is
  // not selected meanwhile, and the click that ends a drag does nothing.
  function markOverflow(root) {
    $(root).find(".caja-scroll").addBack(".caja-scroll").each(function () {
      this.classList.toggle("desborda", this.scrollHeight > this.clientHeight + 1 || this.scrollWidth > this.clientWidth + 1);
    });
  }
  var dragging = null;
  document.addEventListener("pointerdown", function (event) {
    if (event.pointerType !== "mouse" || event.button !== 0) { return; }
    if ($(event.target).closest("a, button, input, select, textarea, label, summary, [contenteditable]").length) { return; }
    var box = $(event.target).closest(".caja-scroll.desborda")[0];
    if (!box) { return; }
    dragging = { box: box, x: event.clientX, y: event.clientY, left: box.scrollLeft, top: box.scrollTop, moved: false };
  });
  document.addEventListener("pointermove", function (event) {
    if (!dragging) { return; }
    var dx = event.clientX - dragging.x, dy = event.clientY - dragging.y;
    if (!dragging.moved) {
      if (Math.abs(dx) < 5 && Math.abs(dy) < 5) { return; }
      dragging.moved = true;
      dragging.box.classList.add("arrastrando");
      if (window.getSelection) { window.getSelection().removeAllRanges(); }
    }
    dragging.box.scrollLeft = dragging.left - dx;
    dragging.box.scrollTop = dragging.top - dy;
    event.preventDefault();
  });
  function endDrag() {
    if (!dragging) { return; }
    if (dragging.moved) {
      dragging.box.classList.remove("arrastrando");
      var swallow = function (e) { e.stopPropagation(); e.preventDefault(); };
      document.addEventListener("click", swallow, true);
      setTimeout(function () { document.removeEventListener("click", swallow, true); }, 0);
    }
    dragging = null;
  }
  document.addEventListener("pointerup", endDrag);
  document.addEventListener("pointercancel", endDrag);
  $(document).on("mesa:actualizado", function (event) { markOverflow(event.target); });
  document.addEventListener("toggle", function () { markOverflow(document); }, true);  // toggle does not bubble
  $(window).on("resize load", function () { markOverflow(document); });
  markOverflow(document);

  // A floating message (.mensaje.flotante: «¡Crítico de …!») stays at the foot of what is seen, also when the page is
  // zoomed with the fingers: there position:fixed goes by the whole page, so it is placed on the visual viewport, and
  // scaled back so it keeps its size.
  function placeFloating() {
    var view = window.visualViewport;
    $(".mensaje.flotante").each(function () {
      if (!view || view.scale === 1 && !view.offsetLeft && !view.offsetTop) {
        this.style.left = this.style.top = this.style.bottom = this.style.transform = "";
        return;
      }
      var s = 1 / view.scale;
      this.style.left = "0";
      this.style.top = "0";
      this.style.bottom = "auto";
      this.style.transform = "translate(" + (view.offsetLeft + view.width / 2) + "px," +
        (view.offsetTop + view.height - 16 * s) + "px) scale(" + s + ") translate(-50%,-100%)";
    });
  }
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", placeFloating);
    window.visualViewport.addEventListener("scroll", placeFloating);
  }

  function applyResponse(data, $form) {
    if (data.redirect) { window.location.href = data.redirect; return; }
    var target = data.target || $form.data("target");
    if (target && data.html !== undefined) {
      var $old = $(target);
      var before = valuesOf($old);
      var $new = $(data.html);
      var putBack = keepOpen($old, $new);
      $old.replaceWith($new);
      putBack();
      highlightChanges($new, before);
      $new.trigger("mesa:actualizado");
      putBack(); // again, once the part has laid itself out (the cards of a side, packed): its boxes as far down as they were
      // The sheet: remember what this version shows, so the refresh below knows when it changes.
      if (data.version) { $("#ficha-marco").attr("data-version", data.version); }
    }
    var $msg = $(data.msgTarget || $form.data("msg") || "#mensaje-ajax");
    if ($msg.length) {
      $msg.text(data.msg || "").toggleClass("error", !!data.error);
      if ($msg.hasClass("flotante")) {
        // Effect: the floating message fades in and, 5 s later, fades out (jQuery fadeIn / fadeOut).
        clearTimeout($msg.data("timer"));
        $msg.stop(true, true);
        if (data.msg) {
          $msg.prop("hidden", false).hide().fadeIn(200);
          placeFloating();
          $msg.data("timer", setTimeout(function () {
            $msg.fadeOut(400, function () { $msg.prop("hidden", true).css("display", ""); });
          }, 5000));
        } else {
          $msg.prop("hidden", true).css("display", "");
        }
      } else {
        $msg.prop("hidden", !data.msg);
      }
    }
  }

  $(document).on("submit", "form[data-ajax]", function (event) {
    var $form = $(this);
    $form.trigger("mesa:enviar"); // last chance to fill fields (e.g. where a new note goes)
    var withFiles = $form.find("input[type=file]").filter(function () { return this.files.length; }).length;
    if (withFiles && !$form.is("[data-ajax-archivos]")) {
      return; // file uploads go the normal way
    }
    event.preventDefault();
    if (withFiles) {
      // A form that takes its files along (a message of a scene with pictures): multipart, with FormData.
      var formData = new FormData(this);
      var sender = (event.originalEvent && event.originalEvent.submitter) || $form.data("submitter");
      if (sender && sender.name) { formData.append(sender.name, sender.value); }
      $form.removeData("submitter");
      $form.find(":submit").prop("disabled", true);
      $.ajax({url: $form.attr("action") || window.location.href, type: "POST", data: formData,
              processData: false, contentType: false})
        .done(function (response) { applyResponse(response, $form); })
        .fail(function (xhr) {
          var message = (xhr.responseJSON && xhr.responseJSON.msg) || "No se ha podido enviar. Vuelve a intentarlo.";
          applyResponse({ msg: message, error: true }, $form);
        })
        .always(function () { $form.find(":submit").prop("disabled", false); });
      return;
    }
    var data = $form.serializeArray();
    var submitter = (event.originalEvent && event.originalEvent.submitter) || $form.data("submitter");
    if (submitter && submitter.name) { data.push({ name: submitter.name, value: submitter.value }); }
    $form.removeData("submitter");
    $form.find(":submit").prop("disabled", true);
    $.post($form.attr("action") || window.location.href, $.param(data))
      .done(function (response) { applyResponse(response, $form); })
      .fail(function (xhr) {
        var message = (xhr.responseJSON && xhr.responseJSON.msg) || "No se ha podido guardar. Vuelve a intentarlo.";
        applyResponse({ msg: message, error: true }, $form);
      })
      .always(function () { $form.find(":submit").prop("disabled", false); });
  });

  // Links that load a part of the page (selecting a note on the board).
  $(document).on("click", "a[data-ajax-link]", function (event) {
    var link = this;
    event.preventDefault();
    $.get(link.href).done(function (response) {
      applyResponse(response, $(link));
      if (window.history && history.replaceState) { history.replaceState(history.state, "", link.href); }
    }).fail(function () { window.location.href = link.href; });
  });

  // GET forms that reload a part (the map's session slider).
  $(document).on("submit", "form[data-ajax-get]", function (event) {
    var $form = $(this);
    event.preventDefault();
    var url = ($form.attr("action") || window.location.pathname) + "?" + $form.serialize();
    $.get(url).done(function (response) {
      applyResponse(response, $form);
      if (window.history && history.replaceState) { history.replaceState(history.state, "", url); }
    });
  });
  $(document).on("change", "form[data-ajax-get] input[type=range]", function () {
    $(this).closest("form").trigger("submit");
  });

  // The map's two-handle slider: «desde» never passes «hasta». While dragging, the numbers
  // and the coloured stretch follow; the route reloads when the handle is let go («change»).
  function rangeEnds($box) {
    var $since = $box.find("[data-extremo=desde]"), $until = $box.find("[data-extremo=hasta]");
    return { since: $since, until: $until, max: parseInt($until.attr("max"), 10) };
  }
  function paintRange($box) {
    var ends = rangeEnds($box);
    var since = parseInt(ends.since.val(), 10), until = parseInt(ends.until.val(), 10);
    var pct = function (n) { return ends.max > 1 ? ((n - 1) * 100 / (ends.max - 1)) + "%" : "0%"; };
    $box[0].style.setProperty("--desde", pct(since));
    $box[0].style.setProperty("--hasta", pct(until));
    var $form = $box.closest("form");
    $form.find("[data-rango-desde]").text(since);
    $form.find("[data-rango-hasta]").text(until);
    // When both handles meet, the one that can still move goes on top.
    ends.since.toggleClass("encima", since === until && since > ends.max / 2);
  }
  $(document).on("input", "[data-doble-rango] input[type=range]", function () {
    var $box = $(this).closest("[data-doble-rango]"), ends = rangeEnds($box);
    if (parseInt(ends.since.val(), 10) > parseInt(ends.until.val(), 10)) {
      // Keep the order: the handle being moved stops at the other one.
      $(this).val($(this).is(ends.since) ? ends.until.val() : ends.since.val());
    }
    paintRange($box);
  });
  $("[data-doble-rango]").each(function () { paintRange($(this)); });
  $(document).on("mesa:actualizado", function (event) {
    $(event.target).find("[data-doble-rango]").addBack("[data-doble-rango]").each(function () { paintRange($(this)); });
  });

  // Timeline: show an event's detail without reloading. In full screen the detail is under the line: it comes into view.
  $(document).on("click", "a[data-detalle]", function (event) {
    event.preventDefault();
    var $root = $(this).closest("#linea");
    $root.find(".tl-detalle").prop("hidden", true);
    $root.find(".tl-tarjeta").removeAttr("aria-current");
    $(this).attr("aria-current", "true");
    var detail = $($(this).data("detalle")).prop("hidden", false)[0];
    if (detail && $(this).closest(".zoom-pantalla").length) { detail.scrollIntoView({ block: "nearest" }); }
  });

  // ---- Línea del tiempo: across on every screen, with zoom and full screen ----
  // The line scrolls sideways in its box (the browser's own scrolling, smooth with a finger). Zoom is the CSS zoom of
  // the line, so its text stays sharp: «−» / «+» (and the size between them, which goes back to 100 %), two fingers
  // pinching on a touch screen, Ctrl + wheel or a trackpad's pinch. Whatever is in the middle stays there. The full
  // screen is the map's (enterFullscreen). The zoom and where the line was survive its part being reloaded; the first
  // time, the line opens on the event chosen (the last one), not on the first session.
  var LINE_MIN = 0.25, LINE_MAX = 2.5, LINE_STEP = 1.25;
  var lineState = null; // {z, fx, fy}: the zoom and the point in the middle, as a part of the line

  function initTimeline(root) {
    $(root).find("[data-linea-ventana]").addBack("[data-linea-ventana]").each(function () {
      var win = this;
      if (win.lineaLista) { return; }
      win.lineaLista = true;
      var box = win.querySelector(".tl-marco"), line = box && box.querySelector(".tl");
      if (!line) { return; }
      var z = 1, value = win.querySelector("[data-linea-valor]");
      // Reloaded while in full screen: still in it. («pantalla» is set further down: not yet on the first run.)
      if (pantalla && pantalla.key === win.getAttribute("data-pantalla")) { showFullscreen(win, true); }

      function remember() {
        lineState = { z: z, fx: (box.scrollLeft + box.clientWidth / 2) / box.scrollWidth,
                      fy: (box.scrollTop + box.clientHeight / 2) / Math.max(1, box.scrollHeight) };
      }
      function show() {
        value.textContent = Math.round(z * 100) + " %";
        $(win).find("[data-linea-accion=menos]").prop("disabled", z <= LINE_MIN + 0.001);
        $(win).find("[data-linea-accion=mas]").prop("disabled", z >= LINE_MAX - 0.001);
      }
      // Zoom keeping the point (cx, cy) of the box (the middle, if not given) where it is.
      function zoomTo(next, cx, cy) {
        next = Math.max(LINE_MIN, Math.min(LINE_MAX, next));
        if (cx === undefined) { cx = box.clientWidth / 2; cy = box.clientHeight / 2; }
        var x = (box.scrollLeft + cx) / z, y = (box.scrollTop + cy) / z;
        z = next;
        line.style.zoom = z;
        box.scrollLeft = x * z - cx;
        box.scrollTop = y * z - cy;
        show();
        remember();
      }

      if (lineState) {
        z = lineState.z;
        line.style.zoom = z;
        box.scrollLeft = lineState.fx * box.scrollWidth - box.clientWidth / 2;
        box.scrollTop = lineState.fy * box.scrollHeight - box.clientHeight / 2;
      } else {
        var chosen = line.querySelector(".tl-tarjeta[aria-current]");
        var stretch = line.querySelector(".tl-cabeza[aria-current]");  // a stretch chosen: from its start
        if (chosen) { box.scrollLeft = chosen.offsetLeft + chosen.offsetWidth / 2 - box.clientWidth / 2; }
        else if (stretch) { box.scrollLeft = stretch.offsetLeft - 24; }
      }
      show();
      box.addEventListener("scroll", remember, { passive: true });

      $(win).on("click", "[data-linea-accion]", function () {
        var action = $(this).data("linea-accion");
        if (action === "pantalla") { enterFullscreen(win); return; }
        if (action === "salir") { exitFullscreen(false); return; }
        if (action === "normal") { zoomTo(1); return; }
        zoomTo(action === "mas" ? z * LINE_STEP : z / LINE_STEP);
      });

      // Ctrl + wheel, and a trackpad's pinch (which arrives as wheel + ctrlKey). The plain wheel scrolls as always.
      box.addEventListener("wheel", function (e) {
        if (!e.ctrlKey) { return; }
        e.preventDefault();
        var r = box.getBoundingClientRect();
        // A trackpad sends small steps; a mouse wheel's notch (100) would jump: no more than a button's step each time.
        var step = Math.max(-Math.log(LINE_STEP), Math.min(Math.log(LINE_STEP), -e.deltaY * 0.01));
        zoomTo(z * Math.exp(step), e.clientX - r.left, e.clientY - r.top);
      }, { passive: false });

      // Two fingers: pinch. The box lets the browser scroll with one finger but not zoom the page (touch-action).
      var pinch = null;
      function spread(t) { return Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY); }
      box.addEventListener("touchstart", function (e) {
        if (e.touches.length === 2) { pinch = { d: spread(e.touches), z: z }; }
      }, { passive: true });
      box.addEventListener("touchmove", function (e) {
        if (!pinch || e.touches.length !== 2) { return; }
        if (e.cancelable) { e.preventDefault(); }
        var r = box.getBoundingClientRect();
        zoomTo(pinch.z * spread(e.touches) / pinch.d,
               (e.touches[0].clientX + e.touches[1].clientX) / 2 - r.left, (e.touches[0].clientY + e.touches[1].clientY) / 2 - r.top);
      }, { passive: false });
      box.addEventListener("touchend", function (e) { if (e.touches.length < 2) { pinch = null; } });
      box.addEventListener("touchcancel", function () { pinch = null; });
    });
  }
  initTimeline(document);
  $(document).on("mesa:actualizado", function (e) { initTimeline(e.target); });

  // Inputs that save on change (notes, initiative...).
  $(document).on("change", "form[data-ajax][data-auto] :input", function () {
    $(this).closest("form").trigger("submit");
  });

  // A list that sends its form as soon as an option is chosen (a state on a combat card); the form's
  // other inputs (its rounds) wait for it. Its empty first option sends nothing.
  $(document).on("change", "form[data-ajax] select[data-enviar]", function () {
    if ($(this).val()) { $(this).closest("form").trigger("submit"); }
  });

  // A colour palette (forms.ColorPaletteWidget): choosing a colour in the picker of «Otro» ticks «Otro».
  $(document).on("input change", "[data-color-elegir]", function () {
    $(this).closest(".paleta").find("[data-color-otro]").prop("checked", true);
  });

  // ---- Vista previa de [[enlaces]] ----
  var $preview = $('<div class="vista-previa" role="tooltip" hidden></div>').appendTo("body");
  var previewCache = {};
  var pressTimer = null;

  function showPreview(link) {
    var url = $(link).data("preview");
    if (!url) { return; }
    function draw(data) {
      $preview.empty()
        .append($("<strong>").text(data.title))
        .append($("<span>").text(data.summary || "Página sin resumen."));
      var offset = $(link).offset();
      $preview.css({ left: Math.max(8, Math.min(offset.left, $(window).width() - 336)), top: offset.top + $(link).outerHeight() + 6 })
        .prop("hidden", false);
    }
    if (previewCache[url]) { draw(previewCache[url]); return; }
    $.getJSON(url).done(function (data) { previewCache[url] = data; draw(data); });
  }
  function hidePreview() { $preview.prop("hidden", true); }

  $(document).on("mouseenter focus", "a.wikilink[data-preview]", function () { showPreview(this); });
  $(document).on("mouseleave blur", "a.wikilink[data-preview]", hidePreview);
  $(document).on("touchstart", "a.wikilink[data-preview]", function () {
    var link = this;
    pressTimer = setTimeout(function () { showPreview(link); }, 450);
  });
  $(document).on("touchend touchmove", "a.wikilink[data-preview]", function () { clearTimeout(pressTimer); });

  // ---- Subir la imagen del mapa ----
  // The image picker (almacen/imagenes.js) uploads the chosen file to the image store as it is and
  // then sends the form by itself (the page reloads with the saved image). Meanwhile the map shows it.
  $(document).on("imagen:previa", "form[data-subir-imagen]", function (event) {
    var detail = event.originalEvent && event.originalEvent.detail, src = detail ? detail.src : "";
    var $surface = $($(this).data("subir-imagen")).first();
    if (!$surface.length) { return; }
    var $img = $surface.children("img");
    if (!src) { $img.remove(); return; }
    $surface.find(".vacio").remove();
    if (!$img.length) { $img = $("<img alt='' draggable='false'>").prependTo($surface); }
    $img.attr("src", src);
  });

  // ---- Zoom: mapa y pizarra ----
  // Only inside a zoomable window ([data-zoom]): wheel / trackpad pinch,
  // two-finger pinch, drag to move, double click, the +/− buttons and the keys
  // + − 0 and arrows (with the window focused). Two kinds of layer inside:
  //  - map (.mapa-lienzo with an image): the layer gets its real width and
  //    height in pixels, never a CSS scale. The browser then draws the image
  //    from the original file at exactly the size on screen, so a good PNG
  //    stays sharp up to its own resolution. The image keeps its proportions
  //    (fitted, not stretched) and pins stay in % of the image.
  //  - board ([data-zoom-capa] with data-ancho / data-alto): notes and threads
  //    are placed in board pixels, so the board is scaled with a transform
  //    (without will-change, so the text is redrawn sharp at each zoom level).
  var ZOOM_STEP = 1.6;

  // ---- Pantalla completa (mapa, pizarra y línea del tiempo) ----
  // The whole page goes into the browser's full screen (when there is one: not on
  // iPhone) and the window ([data-zoom] or [data-pantalla]) is stretched over it with a class. So the full screen
  // survives when a click on a pin or a note re-renders the section: the new window
  // gets the class again (initZoom). It closes with «✕ Salir», the button, Esc, or
  // the phone's «back»: entering adds a history entry, and going back closes it.
  var pantalla = { key: null };

  function fullscreenView() {
    return pantalla.key ? document.querySelector('[data-zoom="' + pantalla.key + '"], [data-pantalla="' + pantalla.key + '"]') : null;
  }

  function showFullscreen(view, on) {
    view.classList.toggle("zoom-pantalla", on);
    var $button = $(view).find("[data-zoom-accion=pantalla]");
    var label = $button.data(on ? "etiqueta-cerrar" : "etiqueta-abrir");
    $button.attr({ "aria-pressed": on ? "true" : "false", "aria-label": label, title: label });
  }

  function enterFullscreen(view) {
    if (pantalla.key) { return; }
    pantalla.key = view.getAttribute("data-zoom") || view.getAttribute("data-pantalla");
    document.documentElement.classList.add("pantalla-abierta");
    showFullscreen(view, true);
    var root = document.documentElement;
    if (root.requestFullscreen) {
      var request = root.requestFullscreen({ navigationUI: "hide" });
      if (request && request.catch) { request.catch(function () { /* not allowed: the overlay is enough */ }); }
    }
    try { history.pushState({ mesaPantalla: pantalla.key }, ""); } catch (err) { /* no history: Esc and the button still work */ }
    view.focus({ preventScroll: true }); // so + − 0 and the arrows work straight away
  }

  function exitFullscreen(fromHistory) {
    if (!pantalla.key) { return; }
    var view = fullscreenView();
    pantalla.key = null;
    document.documentElement.classList.remove("pantalla-abierta");
    if (view) { showFullscreen(view, false); }
    if (document.fullscreenElement && document.exitFullscreen) {
      var leave = document.exitFullscreen();
      if (leave && leave.catch) { leave.catch(function () {}); }
    }
    // Take away the history entry added on entering (unless «back» already did).
    if (!fromHistory && history.state && history.state.mesaPantalla) { history.back(); }
  }

  window.addEventListener("popstate", function () { if (pantalla.key) { exitFullscreen(true); } });
  document.addEventListener("fullscreenchange", function () {
    if (!document.fullscreenElement && pantalla.key) { exitFullscreen(false); } // Esc in the browser's full screen
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && pantalla.key) { e.preventDefault(); exitFullscreen(false); } // the overlay (no browser full screen)
  });
  var zoomMemory = {}; // window key -> {z, fx, fy}: survives the AJAX re-render of a section

  function initZoom(view) {
    if (view.zoomListo) { return; }
    var layer = view.querySelector("[data-zoom-capa], .mapa-lienzo");
    if (!layer) { return; }
    var scaled = layer.hasAttribute("data-ancho");
    var img = scaled ? null : layer.querySelector("img");
    if (!scaled && !img) { return; }
    view.zoomListo = true;
    var key = view.getAttribute("data-zoom");
    var $buttons = $(view).children(".zoom-botones");
    if (pantalla.key === key) { showFullscreen(view, true); }
    var s = { z: 1, left: 0, top: 0, bw: 0, bh: 0, max: 4 };
    var ready = false, frame = null;

    function dpr() { return window.devicePixelRatio || 1; }
    // Whole device pixels: no half-pixel offsets that would soften the image.
    function snap(v) { return Math.round(v * dpr()) / dpr(); }
    function natural() {
      return scaled ? { w: +layer.getAttribute("data-ancho"), h: +layer.getAttribute("data-alto") }
                    : { w: img.naturalWidth, h: img.naturalHeight };
    }

    // Size of the whole layer fitted in the window (zoom 1) and the zoom limit.
    function fit() {
      var vw = view.clientWidth, vh = view.clientHeight, n = natural();
      var ratio = n.w && n.h ? n.w / n.h : vw / vh;
      if (ratio > vw / vh) { s.bw = vw; s.bh = vw / ratio; } else { s.bh = vh; s.bw = vh * ratio; }
      if (scaled) {
        s.max = Math.min(16, Math.max(2, 2 * n.w / s.bw)); // up to twice the board's real size
      } else {
        // Up to twice the image's own resolution (one image pixel = 2 screen pixels), never less than x4.
        s.max = Math.min(24, Math.max(4, n.w ? 2 * n.w / (s.bw * dpr()) : 4));
      }
    }

    function clamp() {
      var vw = view.clientWidth, vh = view.clientHeight, w = s.bw * s.z, h = s.bh * s.z;
      s.left = w <= vw ? (vw - w) / 2 : Math.min(0, Math.max(vw - w, s.left));
      s.top = h <= vh ? (vh - h) / 2 : Math.min(0, Math.max(vh - h, s.top));
    }

    function paint() {
      frame = null;
      var st = layer.style;
      if (scaled) {
        st.transform = "translate(" + snap(s.left) + "px," + snap(s.top) + "px) scale(" + (s.bw * s.z / natural().w) + ")";
        return;
      }
      st.right = st.bottom = "auto";
      st.left = snap(s.left) + "px";
      st.top = snap(s.top) + "px";
      st.width = snap(s.bw * s.z) + "px";
      st.height = snap(s.bh * s.z) + "px";
    }

    function draw() {
      clamp();
      if (!frame) { frame = window.requestAnimationFrame(paint); }
      var zoomed = s.z > 1.001;
      view.classList.toggle("ampliado", zoomed);
      $buttons.find("[data-zoom-accion=menos], [data-zoom-accion=entero]").prop("disabled", !zoomed);
      $buttons.find("[data-zoom-accion=mas]").prop("disabled", s.z >= s.max - 0.001);
      zoomMemory[key] = { z: s.z, fx: (view.clientWidth / 2 - s.left) / (s.bw * s.z),
                          fy: (view.clientHeight / 2 - s.top) / (s.bh * s.z) };
    }

    // Zoom keeping the point (px, py) of the window still.
    function zoomAt(z, px, py) {
      z = Math.max(1, Math.min(s.max, z));
      var fx = (px - s.left) / (s.bw * s.z), fy = (py - s.top) / (s.bh * s.z);
      s.z = z;
      s.left = px - fx * s.bw * z;
      s.top = py - fy * s.bh * z;
      draw();
    }

    // Show the point (fx, fy) of the layer (0..1) in the middle of the window.
    function centreOn(z, fx, fy) {
      s.z = Math.max(1, Math.min(s.max, z));
      s.left = view.clientWidth / 2 - fx * s.bw * s.z;
      s.top = view.clientHeight / 2 - fy * s.bh * s.z;
      draw();
    }

    function local(e) {
      var r = view.getBoundingClientRect();
      return { x: e.clientX - r.left - view.clientLeft, y: e.clientY - r.top - view.clientTop };
    }

    // What the window is looking at, in the layer's own units (board pixels or image pixels).
    view.zoomCentro = function () {
      var m = zoomMemory[key] || { fx: 0.5, fy: 0.5 }, n = natural();
      return { x: m.fx * n.w, y: m.fy * n.h };
    };

    function start() {
      if (ready) { return; }
      ready = true;
      fit();
      var saved = zoomMemory[key];
      if (saved) { centreOn(saved.z, saved.fx, saved.fy); } else { centreOn(1, 0.5, 0.5); }
      if (frame) { window.cancelAnimationFrame(frame); }
      paint(); // now, so the layout without JavaScript is never seen
    }
    if (scaled || img.complete) { start(); } else { img.addEventListener("load", start); img.addEventListener("error", start); }

    // Window resized (or the layout changed): same zoom, same point in the middle.
    if (window.ResizeObserver) {
      new ResizeObserver(function () {
        if (!ready) { return; }
        var m = zoomMemory[key];
        fit();
        centreOn(s.z, m.fx, m.fy);
      }).observe(view);
    }

    // Mouse wheel and trackpad pinch (which arrives as wheel + ctrlKey).
    // Fully zoomed out, scrolling down still scrolls the page.
    view.addEventListener("wheel", function (e) {
      var dy = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? view.clientHeight : 1);
      if (!ready || (dy > 0 && s.z <= 1.001)) { return; }
      e.preventDefault();
      var p = local(e);
      zoomAt(s.z * Math.exp(-dy * (e.ctrlKey ? 0.01 : 0.0015)), p.x, p.y);
    }, { passive: false });

    // Drag with one pointer, pinch with two.
    var pointers = {}, startPoint = null, last = null, moved = false;
    function gesture() {
      var ids = Object.keys(pointers), x = 0, y = 0, d = 0;
      ids.forEach(function (id) { x += pointers[id].x; y += pointers[id].y; });
      if (ids.length > 1) { d = Math.hypot(pointers[ids[0]].x - pointers[ids[1]].x, pointers[ids[0]].y - pointers[ids[1]].y); }
      return { n: ids.length, x: x / (ids.length || 1), y: y / (ids.length || 1), d: d };
    }
    view.addEventListener("pointerdown", function (e) {
      if (Object.keys(pointers).length === 0) { moved = false; }
      if (!ready || (e.pointerType === "mouse" && e.button !== 0) || $(e.target).closest(".zoom-botones, .zoom-salir").length) { return; }
      pointers[e.pointerId] = local(e);
      if (!startPoint) { startPoint = pointers[e.pointerId]; }
      last = gesture();
    });
    view.addEventListener("pointermove", function (e) {
      if (!pointers[e.pointerId]) { return; }
      pointers[e.pointerId] = local(e);
      var g = gesture();
      if (!moved) {
        // A click on a pin or a note (or on the surface while placing) is not a drag.
        if (g.n < 2 && Math.hypot(g.x - startPoint.x, g.y - startPoint.y) < 5) { return; }
        moved = true;
        view.classList.add("arrastrando");
        Object.keys(pointers).forEach(function (id) { try { view.setPointerCapture(+id); } catch (err) { /* already gone */ } });
      }
      if (g.n !== last.n) { last = g; return; }
      s.left += g.x - last.x;
      s.top += g.y - last.y;
      if (g.n > 1 && last.d) { zoomAt(s.z * g.d / last.d, g.x, g.y); } else { draw(); }
      last = g;
    });
    function release(e) {
      if (!pointers[e.pointerId]) { return; }
      delete pointers[e.pointerId];
      last = gesture();
      if (!last.n) {
        startPoint = null;
        view.classList.remove("arrastrando");
        // The click that follows a drag comes right after pointerup; later clicks (keyboard too) are normal again.
        if (moved) { setTimeout(function () { moved = false; }, 0); }
      }
    }
    view.addEventListener("pointerup", release);
    view.addEventListener("pointercancel", release);
    // After a drag, the click that follows must not open a pin or a note, or place anything.
    view.addEventListener("click", function (e) {
      if (moved) { e.preventDefault(); e.stopPropagation(); moved = false; }
    }, true);
    // Dragging from a link must move the window, not start the browser's link drag.
    view.addEventListener("dragstart", function (e) { e.preventDefault(); });

    view.addEventListener("dblclick", function (e) {
      if (!ready || view.classList.contains("colocando") || layer.classList.contains("colocando") ||
          $(e.target).closest("a, button").length) { return; }
      var p = local(e);
      zoomAt(s.z * 2, p.x, p.y);
    });

    $(view).on("click", "[data-zoom-accion]", function () {
      var action = $(this).data("zoom-accion");
      if (action === "pantalla") { if (pantalla.key === key) { exitFullscreen(false); } else { enterFullscreen(view); } return; }
      if (action === "salir") { exitFullscreen(false); return; }
      if (action === "entero") { centreOn(1, 0.5, 0.5); return; }
      zoomAt(s.z * (action === "mas" ? ZOOM_STEP : 1 / ZOOM_STEP), view.clientWidth / 2, view.clientHeight / 2);
    });

    view.addEventListener("keydown", function (e) {
      if (e.target !== view || !ready) { return; }
      var cx = view.clientWidth / 2, cy = view.clientHeight / 2, step = 60;
      switch (e.key) {
        case "+": case "=": zoomAt(s.z * ZOOM_STEP, cx, cy); break;
        case "-": case "_": zoomAt(s.z / ZOOM_STEP, cx, cy); break;
        case "0": centreOn(1, 0.5, 0.5); break;
        case "ArrowLeft": s.left += step; draw(); break;
        case "ArrowRight": s.left -= step; draw(); break;
        case "ArrowUp": s.top += step; draw(); break;
        case "ArrowDown": s.top -= step; draw(); break;
        default: return;
      }
      e.preventDefault();
    });
  }

  // ---- Mapa: el camino, a flechas ----
  // Each stretch of the route (a polyline in % of the image) is drawn as small arrows one after
  // another: a short rectangle with a slightly pointed tip, in the stretch's colour. They keep the
  // same size on screen at any zoom, so they are worked out in pixels from the layer's real size,
  // and drawn again when it changes (zoom, window) or when the master moves a point of the way.
  // The last arrow of a stretch ends just before its stop.
  var ARROW = { body: 11, tip: 5, half: 3.5, gap: 7, start: 13, end: 16 }; // px
  var SVG_NS = "http://www.w3.org/2000/svg";

  function pointsOf(line) {
    return line.getAttribute("points").trim().split(/\s+/).map(function (pair) {
      var xy = pair.split(",");
      return [parseFloat(xy[0]), parseFloat(xy[1])];
    });
  }

  // The outline (in % of the image) of the arrows along `pts` (also in %), on a layer of w × h px.
  function arrowsPath(pts, w, h) {
    var px = pts.map(function (p) { return [p[0] * w / 100, p[1] * h / 100]; });
    var at = [0];
    for (var i = 1; i < px.length; i++) {
      at.push(at[i - 1] + Math.hypot(px[i][0] - px[i - 1][0], px[i][1] - px[i - 1][1]));
    }
    var total = at[at.length - 1], size = ARROW.body + ARROW.tip, period = size + ARROW.gap;
    var tips = [];
    if (total - ARROW.start - ARROW.end >= size) {
      for (var tip = total - ARROW.end; tip - size >= ARROW.start - 0.01; tip -= period) { tips.push(tip); }
    } else if (total >= size) {
      tips.push((total + size) / 2); // a short stretch: one arrow in the middle
    }
    function f(v) { return Math.round(v * 1000) / 1000; }
    function pct(x, y) { return f(x / w * 100) + "," + f(y / h * 100); }
    return tips.map(function (tipAt) {
      // The arrow lies along the part of the way under its middle.
      var mid = tipAt - size / 2, k = 1;
      while (k < at.length - 1 && at[k] < mid) { k++; }
      var a = px[k - 1], b = px[k], len = Math.max(at[k] - at[k - 1], 1e-6);
      var ux = (b[0] - a[0]) / len, uy = (b[1] - a[1]) / len, nx = -uy * ARROW.half, ny = ux * ARROW.half;
      var t = (mid - at[k - 1]) / len;
      var bx = a[0] + (b[0] - a[0]) * t - ux * size / 2, by = a[1] + (b[1] - a[1]) * t - uy * size / 2; // the tail
      var sx = bx + ux * ARROW.body, sy = by + uy * ARROW.body; // where the tip starts
      return "M" + pct(bx + nx, by + ny) + "L" + pct(sx + nx, sy + ny) + "L" + pct(bx + ux * size, by + uy * size)
        + "L" + pct(sx - nx, sy - ny) + "L" + pct(bx - nx, by - ny) + "Z";
    }).join("");
  }

  function drawArrows(line) {
    var layer = line.closest(".mapa-lienzo");
    var w = layer && layer.clientWidth, h = layer && layer.clientHeight;
    if (!w || !h) { return; }
    var path = line.arrowPath;
    if (!path) {
      path = line.arrowPath = document.createElementNS(SVG_NS, "path");
      path.setAttribute("class", "ruta-flechas");
      path.setAttribute("vector-effect", "non-scaling-stroke");
      line.parentNode.insertBefore(path, line.nextSibling);
    }
    path.setAttribute("fill", line.getAttribute("stroke"));
    path.setAttribute("d", arrowsPath(pointsOf(line), w, h));
  }

  var arrowSizes = window.ResizeObserver ? new ResizeObserver(function (entries) {
    entries.forEach(function (entry) {
      if (!entry.target.isConnected) { arrowSizes.unobserve(entry.target); return; }
      entry.target.querySelectorAll("polyline.ruta-tramo").forEach(drawArrows);
    });
  }) : null;

  function initRouteArrows(layer) {
    if (layer.rutaFlechas) { return; }
    var lines = layer.querySelectorAll("polyline.ruta-tramo");
    if (!lines.length) { return; }
    layer.rutaFlechas = true;
    layer.classList.add("con-flechas");
    lines.forEach(drawArrows);
    if (arrowSizes) { arrowSizes.observe(layer); }
  }

  // ---- Editor del camino (máster) ----
  // Each stretch of the route (previous stop → waypoints → stop) is one
  // polyline with data-guardar. Its waypoints get handles to drag; halfway
  // along each part there is a "+" that adds a point (click it, or drag it
  // straight away). Double click, right click or Supr on a point removes it.
  // Every change is saved by itself. Points are in % of the image, so they
  // follow the zoom.
  function initRouteEditor(layer) {
    if (layer.rutaLista) { return; }
    var lines = layer.querySelectorAll("polyline[data-guardar]");
    if (!lines.length) { return; }
    layer.rutaLista = true;
    Array.prototype.forEach.call(lines, function (line) { routeStretch(layer, line); });
  }

  function routeStretch(layer, line) {
    var pts = line.getAttribute("points").trim().split(/\s+/).map(function (pair) {
      var xy = pair.split(",");
      return [parseFloat(xy[0]), parseFloat(xy[1])];
    });
    var arrow = layer.querySelector('[data-flecha="' + line.getAttribute("data-tramo") + '"]');
    var handles = [], saveTimer = null;

    function r2(v) { return Math.round(v * 100) / 100; }
    function inside(v) { return Math.max(0, Math.min(100, v)); }
    function place(el, p) { el.style.left = p[0] + "%"; el.style.top = p[1] + "%"; }
    function middle(i) { return [r2((pts[i][0] + pts[i + 1][0]) / 2), r2((pts[i][1] + pts[i + 1][1]) / 2)]; }

    function drawLine() {
      line.setAttribute("points", pts.map(function (p) { return p[0] + "," + p[1]; }).join(" "));
      drawArrows(line);
      if (!arrow) { return; }
      for (var i = pts.length - 1; i > 0; i--) {
        var dx = pts[i][0] - pts[i - 1][0], dy = pts[i][1] - pts[i - 1][1];
        if (Math.abs(dx) > 0.01 || Math.abs(dy) > 0.01) {
          place(arrow, pts[i]);
          arrow.style.setProperty("--dx", r2(dx));
          arrow.style.setProperty("--dy", r2(dy));
          arrow.hidden = false;
          return;
        }
      }
      arrow.hidden = true;
    }

    function positionHandles() {
      handles.forEach(function (h) { place(h.el, h.kind === "punto" ? pts[h.i] : middle(h.i)); });
    }

    function save(delay) {
      clearTimeout(saveTimer);
      saveTimer = setTimeout(function () {
        var inner = pts.slice(1, -1).map(function (p) { return p[0] + "," + p[1]; }).join(" ");
        $.post(line.getAttribute("data-guardar"), { puntos: inner })
          .done(function (response) { applyResponse(response, $(line)); })
          .fail(function (xhr) {
            var message = (xhr.responseJSON && xhr.responseJSON.msg) || "No se ha podido guardar el camino. Vuelve a intentarlo.";
            applyResponse({ msg: message, error: true }, $(line));
          });
      }, delay);
    }

    function pointFor(i) {
      for (var k = 0; k < handles.length; k++) { if (handles[k].kind === "punto" && handles[k].i === i) { return handles[k]; } }
      return null;
    }

    function build(focusIndex) {
      handles.forEach(function (h) { h.el.parentNode.removeChild(h.el); });
      handles = [];
      for (var i = 0; i < pts.length - 1; i++) {
        handles.push(makeHandle("medio", i));
        if (i > 0) { handles.push(makeHandle("punto", i)); }
      }
      positionHandles();
      drawLine();
      var h = focusIndex != null ? pointFor(focusIndex) : null;
      if (h) { h.el.focus(); }
    }

    function removePoint(i) {
      pts.splice(i, 1);
      build(i - 1 >= 1 ? i - 1 : null);
      save(0);
    }

    function addPoint(i) { // after pts[i], halfway to the next one
      pts.splice(i + 1, 0, middle(i));
      build(i + 1);
      return pointFor(i + 1);
    }

    function drag(h, e) {
      var el = h.el;
      try { el.setPointerCapture(e.pointerId); } catch (err) { /* pointer already gone */ }
      el.focus({ preventScroll: true }); // so the keys (arrows, Supr) act on it next
      el.classList.add("activo");
      function move(ev) {
        if (ev.pointerId !== e.pointerId) { return; }
        var r = layer.getBoundingClientRect();
        pts[h.i] = [r2(inside((ev.clientX - r.left) / r.width * 100)), r2(inside((ev.clientY - r.top) / r.height * 100))];
        positionHandles();
        drawLine();
      }
      function up(ev) {
        if (ev.pointerId !== e.pointerId) { return; }
        el.removeEventListener("pointermove", move);
        el.removeEventListener("pointerup", up);
        el.removeEventListener("pointercancel", up);
        el.classList.remove("activo");
        save(0);
      }
      el.addEventListener("pointermove", move);
      el.addEventListener("pointerup", up);
      el.addEventListener("pointercancel", up);
    }

    function makeHandle(kind, i) {
      var el = document.createElement("button");
      var h = { kind: kind, i: i, el: el };
      el.type = "button";
      el.className = kind === "punto" ? "ruta-punto" : "ruta-medio";
      el.style.setProperty("--color", line.getAttribute("stroke")); // the handles take their stretch's colour
      el.setAttribute("aria-label", kind === "punto" ? "Punto del camino: flechas para moverlo, Supr para quitarlo"
                                                      : "Añadir un punto al camino aquí");
      el.title = kind === "punto" ? "Arrastra para moverlo · doble clic para quitarlo" : "Añadir un punto";
      el.addEventListener("pointerdown", function (e) {
        if (e.pointerType === "mouse" && e.button !== 0) { return; }
        // The handle, not the zoom window, gets this pointer.
        e.stopPropagation();
        e.preventDefault();
        drag(kind === "punto" ? h : addPoint(h.i), e);
      });
      el.addEventListener("click", function (e) {
        // Keyboard (Enter / space) on a "+": add the point and focus it.
        if (kind === "medio" && e.detail === 0) { addPoint(h.i); save(0); }
      });
      if (kind === "punto") {
        el.addEventListener("dblclick", function (e) { e.preventDefault(); e.stopPropagation(); removePoint(h.i); });
        el.addEventListener("contextmenu", function (e) { e.preventDefault(); removePoint(h.i); });
        el.addEventListener("keydown", function (e) {
          var step = e.shiftKey ? 1 : 0.2, p = pts[h.i];
          switch (e.key) {
            case "Delete": case "Backspace": removePoint(h.i); e.preventDefault(); return;
            case "ArrowLeft": pts[h.i] = [r2(inside(p[0] - step)), p[1]]; break;
            case "ArrowRight": pts[h.i] = [r2(inside(p[0] + step)), p[1]]; break;
            case "ArrowUp": pts[h.i] = [p[0], r2(inside(p[1] - step))]; break;
            case "ArrowDown": pts[h.i] = [p[0], r2(inside(p[1] + step))]; break;
            default: return;
          }
          e.preventDefault();
          positionHandles();
          drawLine();
          save(500);
        });
      }
      layer.appendChild(el);
      return h;
    }

    build(null);
  }

  // The note added from the board's form appears in the middle of what the window shows.
  $(document).on("mesa:enviar", "form[data-en-vista]", function () {
    var view = $($(this).data("en-vista"))[0];
    if (!view || !view.zoomCentro) { return; }
    var c = view.zoomCentro();
    $(this).find("[name=x]").val(Math.round(c.x - 100));
    $(this).find("[name=y]").val(Math.round(c.y - 60));
  });

  function initWindows(root) {
    $(root).find("[data-zoom]").addBack("[data-zoom]").each(function () { initZoom(this); });
    $(root).find(".mapa-lienzo").each(function () { initRouteArrows(this); initRouteEditor(this); });
  }
  // mesa.js is loaded at the end of <body>: the page is already there, so no need to wait
  // for jQuery's «ready» (which comes a moment later), and a quick first click works.
  initWindows(document);
  $(document).on("mesa:actualizado", function (e) { initWindows(e.target); });

  // ---- Ficha al día ----
  // Every few seconds the sheet asks for itself; the server answers with a fingerprint of
  // what it shows, and the panel is only replaced when it changed (the master took hit
  // points away from Turns, another device spent a use...). Never while someone is typing
  // in it, while another request is going on, or with the tab in the background.
  var $sheetFrame = $("#ficha-marco[data-refrescar]");
  if ($sheetFrame.length) {
    setInterval(function () {
      if (document.hidden || $.active > 0) { return; }
      var $panel = $("#ficha");
      var active = document.activeElement;
      if (active && $panel.has(active).length && $(active).is("input, textarea, select")) { return; }
      var typed = $panel.find("input[type=number], input[type=text], textarea").filter(function () {
        return this.value !== this.defaultValue;
      }).length;
      if (typed) { return; }
      $.ajax({ url: window.location.href, cache: false, dataType: "json" }).done(function (data) {
        if (!data || data.html === undefined || data.version === $sheetFrame.attr("data-version")) { return; }
        var $old = $("#ficha"), before = valuesOf($old), $new = $(data.html);
        var putBack = keepOpen($old, $new);
        $old.replaceWith($new);
        putBack();
        highlightChanges($new, before);
        $new.trigger("mesa:actualizado");
        putBack();
        $sheetFrame.attr("data-version", data.version);
      });
    }, 6000);
  }

  // ---- Objetivos de una aventura ----
  // «Añadir objetivo» (or Enter in the box) turns the «new objective» box into a row
  // of the list, empties it and leaves it ready for the next one, as many times as
  // needed. The box is the last form of the formset: the new row takes its number
  // and the box moves on to the next. Without JavaScript the box is saved with «Guardar».
  function objectiveProgress($form) {
    var total = 0, done = 0;
    $form.find("#objetivos-lista [data-objetivo]").each(function () {
      if ($(this).find("input[name$='-DELETE']").prop("checked")) { return; }
      total += 1;
      if ($(this).find("input[name$='-done']").prop("checked")) { done += 1; }
    });
    $form.find("[data-objetivos-cuenta]").text(done + " / " + total);
    $form.find("[data-objetivos-progreso] .barra > span").css("width", (total ? Math.round(100 * done / total) : 0) + "%");
  }

  function addObjective($form) {
    var $box = $form.find("[data-objetivo-nuevo]");
    var $text = $box.find("input[name$='-text']");
    var text = $.trim($text.val());
    if (!text) { $text.trigger("focus"); return; }
    var $total = $form.find("input[name$='-TOTAL_FORMS']");
    var index = +$total.val() - 1; // the box's number
    var html = $.trim($("#objetivo-plantilla").html().replace(/__prefix__/g, index));
    var $row = $($.parseHTML(html));
    $row.find("input[name$='-text']").val(text);
    $row.find("input[name$='-hidden']").prop("checked", $box.find("input[name$='-hidden']").prop("checked"));
    $form.find("#objetivos-lista").append($row);
    var from = "-" + index + "-", to = "-" + (index + 1) + "-";
    $box.find("[name], [id], label[for]").each(function () {
      var el = this;
      ["name", "id", "for"].forEach(function (attr) {
        var value = el.getAttribute(attr);
        if (value) { el.setAttribute(attr, value.replace(from, to)); }
      });
    });
    $total.val(index + 2);
    $text.val("");
    $box.find("input[name$='-hidden']").prop("checked", false);
    $text.trigger("focus");
    objectiveProgress($form);
  }

  $("[data-anadir-objetivo]").prop("hidden", false);
  $(document).on("click", "[data-anadir-objetivo]", function () { addObjective($(this).closest("form")); });
  $(document).on("keydown", "[data-objetivo-nuevo] input[name$='-text']", function (event) {
    if (event.key === "Enter") { event.preventDefault(); addObjective($(this).closest("form")); }
  });
  $(document).on("change", "form[data-objetivos] #objetivos-lista input[type=checkbox]", function () {
    objectiveProgress($(this).closest("form"));
  });

  // ---- Colocar en el corcho o en el mapa ----
  // A click on the surface fills the x/y fields of the form and sends it.
  $(document).on("click", "[data-colocar]", function (event) {
    var $surface = $(this);
    var $form = $($surface.data("colocar"));
    if (!$form.length || $(event.target).closest("a, button").length) { return; }
    // On the map, positions are relative to the (maybe zoomed) layer that holds the image.
    var rect = ($surface.children(".mapa-lienzo")[0] || this).getBoundingClientRect();
    var mode = $surface.data("unidad"); // "px" (board, data-ancho x data-alto) or "%" (map)
    var boardW = +$surface.data("ancho") || 1100, boardH = +$surface.data("alto") || 640;
    var x, y;
    if (mode === "%") {
      x = ((event.clientX - rect.left) / rect.width) * 100;
      y = ((event.clientY - rect.top) / rect.height) * 100;
      x = Math.round(Math.max(2, Math.min(98, x)) * 10) / 10;
      y = Math.round(Math.max(2, Math.min(98, y)) * 10) / 10;
    } else {
      // The rect is the scaled board on screen, so this works at any zoom. The note's top centre goes there.
      x = Math.round((event.clientX - rect.left) * (boardW / rect.width) - 100);
      y = Math.round((event.clientY - rect.top) * (boardH / rect.height) - 20);
      x = Math.max(8, Math.min(boardW - 208, x));
      y = Math.max(8, Math.min(boardH - 128, y));
    }
    $form.find("[name=x]").val(x);
    $form.find("[name=y]").val(y);
    if ($form.data("enviar")) { $form.trigger("submit"); }
    else { $form.trigger("mesa:colocado"); $form.find("input[type=text]").first().trigger("focus"); }
  });

  // ---- Mapa: capa del tiempo ----
  // «Tiempo real» loads the layer by AJAX (the server caches Open-Meteo for 20 min) and
  // draws it on the map; the browser remembers whether it was on. Without JavaScript the
  // link opens the map with ?tiempo=1 and the server draws it.
  var weatherTimer = null;
  function weatherWanted() {
    try { return window.localStorage.getItem("tiempo:" + window.location.pathname) === "1"; } catch (e) { return false; }
  }
  function rememberWeather(on) {
    try { window.localStorage.setItem("tiempo:" + window.location.pathname, on ? "1" : "0"); } catch (e) { /* not kept */ }
  }
  function loadWeather($toggle) {
    $.get($toggle.data("tiempo")).done(function (data) {
      var $lienzo = $(".mapa .mapa-lienzo").first();
      $lienzo.find(".capa-tiempo").remove();
      $lienzo.children("img, .vacio").first().after(data.layer);
      $("[data-tiempo-pie]").html(data.caption);
    });
  }
  function showWeather($toggle, on) {
    $toggle.attr("aria-pressed", on ? "true" : "false");
    // The party's route (and its controls) hides while the layer is on: see .con-tiempo in mesa.css.
    $("#mapa-seccion").toggleClass("con-tiempo", on);
    clearInterval(weatherTimer);
    if (on) {
      loadWeather($toggle);
      weatherTimer = setInterval(function () { loadWeather($toggle); }, 10 * 60 * 1000);
    } else {
      $(".mapa .capa-tiempo").remove();
      $("[data-tiempo-pie]").empty();
    }
  }
  $(document).on("click", "[data-tiempo]", function (event) {
    event.preventDefault();
    var on = $(this).attr("aria-pressed") !== "true";
    rememberWeather(on);
    showWeather($(this), on);
  });
  function restoreWeather() {
    var $toggle = $("[data-tiempo]");
    // Already drawn by the server (?tiempo=1, or the master editing regions): only keep it fresh.
    if ($toggle.length && weatherWanted() && !$(".mapa .capa-tiempo").length) { showWeather($toggle, true); }
  }
  restoreWeather();
  $(document).on("mesa:actualizado", restoreWeather);

  // ---- Mapa: los nombres de los lugares ----
  // «Nombres» shows or hides every place's name on the map page. With the weather layer on they
  // start hidden, so its zones and badges are seen well; on the plain map they start shown. The
  // browser remembers the choice for each of the two. The map of the home page always shows them.
  function weatherShown() { return $("[data-tiempo]").attr("aria-pressed") === "true"; }
  function namesKey() { return "mapa-nombres:" + (weatherShown() ? "tiempo" : "mapa"); }
  function namesWanted() {
    var saved = null;
    try { saved = window.localStorage.getItem(namesKey()); } catch (e) { /* not kept */ }
    return saved === null ? !weatherShown() : saved === "1";
  }
  function applyNames() {
    var $button = $("[data-nombres]");
    if (!$button.length) { return; }
    var on = namesWanted();
    $("#mapa-seccion .mapa").toggleClass("sin-nombres", !on);
    $button.attr("aria-pressed", on ? "true" : "false").prop("hidden", false);
  }
  $(document).on("click", "[data-nombres]", function () {
    var on = $(this).attr("aria-pressed") !== "true";
    try { window.localStorage.setItem(namesKey(), on ? "1" : "0"); } catch (e) { /* not kept */ }
    applyNames();
  });
  // After «Tiempo real» (its own handler, above, has already changed its state).
  $(document).on("click", "[data-tiempo]", applyNames);
  applyNames();
  $(document).on("mesa:actualizado", applyNames);

  // ---- Mapa: qué lugares se ven ----
  // «Lugares»: every place, only the main ones (capitals, key places) or none. It applies to every
  // map of the page, the home page's too, and the browser remembers it. The place chosen always
  // shows (mesa.css). The list beside the map folds its secondary places while the map hides them.
  var PLACE_MODES = ["todos", "principales", "ninguno"];
  var placesChosen = null; // this page's choice, for a browser that keeps nothing
  function placesWanted() {
    var saved = placesChosen;
    if (saved === null) {
      try { saved = window.localStorage.getItem("mapa-lugares"); } catch (e) { /* not kept */ }
    }
    return PLACE_MODES.indexOf(saved) >= 0 ? saved : "todos";
  }
  function applyPlaces() {
    var mode = placesWanted();
    $(".mapa").toggleClass("solo-principales", mode === "principales").toggleClass("sin-lugares", mode === "ninguno");
    $("[data-lugares]").prop("hidden", false).find("[data-lugares-ver]").each(function () {
      $(this).attr("aria-pressed", $(this).data("lugares-ver") === mode ? "true" : "false");
    });
    // No places, no names to show or hide.
    $("[data-nombres]").prop("disabled", mode === "ninguno");
    $("[data-secundarios]").each(function () {
      if (!$(this).find("[aria-current=true]").length) { this.open = mode === "todos"; }
    });
  }
  $(document).on("click", "[data-lugares-ver]", function () {
    placesChosen = $(this).data("lugares-ver");
    try { window.localStorage.setItem("mapa-lugares", placesChosen); } catch (e) { /* not kept */ }
    applyPlaces();
  });
  applyPlaces();
  $(document).on("mesa:actualizado", applyPlaces);

  // The master draws a region: each click on the map adds a corner (x,y in % of the image).
  function drawingPoints($form) {
    var value = $.trim($form.find("[name=points]").val());
    return value ? value.split(/\s+/) : [];
  }
  function showDrawing($form, points) {
    $form.find("[name=points]").val(points.join(" "));
    $(".mapa [data-dibujo]").attr("points", points.join(" "));
    var text = $form.find("[data-dibujo-cuenta]");
    text.text(points.length ? points.length + (points.length === 1 ? " punto" : " puntos") + (points.length < 3 ? " (mínimo 3)" : "") : "Sin puntos todavía.");
  }
  $(document).on("click", "[data-dibujar]", function (event) {
    var $form = $($(this).data("dibujar"));
    if (!$form.length || $(event.target).closest("a, button").length || $form.find("[name=location]").val()) { return; }
    var rect = $(this).children(".mapa-lienzo")[0].getBoundingClientRect();
    var x = Math.round(Math.max(0, Math.min(100, ((event.clientX - rect.left) / rect.width) * 100)) * 10) / 10;
    var y = Math.round(Math.max(0, Math.min(100, ((event.clientY - rect.top) / rect.height) * 100)) * 10) / 10;
    var points = drawingPoints($form);
    points.push(x + "," + y);
    showDrawing($form, points);
  });
  $(document).on("click", "[data-dibujo-deshacer]", function () {
    var $form = $(this).closest("form"), points = drawingPoints($form);
    points.pop();
    showDrawing($form, points);
  });
  $(document).on("click", "[data-dibujo-borrar]", function () { showDrawing($(this).closest("form"), []); });
  $(document).on("change", "#form-region [name=location]", function () {
    $(this).closest("form").find("[data-dibujo-controles]").toggle(!$(this).val());
  });

  // The real place: suggestions from Open-Meteo's geocoding while the master types.
  var placeTimer = null;
  $(document).on("input", "[data-buscar-lugar]", function () {
    var $input = $(this), $form = $input.closest("form"), $list = $form.find("[data-sugerencias]");
    $form.find("[name=latitude], [name=longitude]").val("");  // typed again: the chosen place no longer applies
    clearTimeout(placeTimer);
    var text = $.trim($input.val());
    if (text.length < 3) { $list.empty(); return; }
    placeTimer = setTimeout(function () {
      $.get($input.data("buscar-lugar"), { q: text }).done(function (data) {
        $list.empty();
        if (data.error) { $("<li class='pequeno error'>").text(data.error).appendTo($list); return; }
        $.each(data.results, function (i, place) {
          $("<button type='button' class='btn btn-texto btn-pequeno'>").text(place.name).data("lugar", place)
            .appendTo($("<li>").appendTo($list));
        });
      });
    }, 400);
  });
  $(document).on("click", "[data-sugerencias] button", function () {
    var place = $(this).data("lugar"), $form = $(this).closest("form");
    $form.find("[data-buscar-lugar]").val(place.name);
    $form.find("[name=latitude]").val(place.latitude);
    $form.find("[name=longitude]").val(place.longitude);
    $(this).closest("[data-sugerencias]").empty();
  });

  // ---- Creador de personajes ----
  // Only the lineages of the chosen race (without JS, all are shown and the server checks them).
  function showLineages() {
    var race = $("input[data-raza]:checked").val();
    $(".linaje-grupo").each(function () {
      var mine = String($(this).data("de-raza")) === race;
      $(this).prop("hidden", !mine);
      if (!mine) { $(this).find("input").prop("checked", false); }
    });
  }
  if ($(".linaje-grupo").length) { showLineages(); }
  $(document).on("change", "input[data-raza]", showLineages);
  // The subclasses of the chosen class (with «Todavía no» checked if none is), and the fields of an «Otra…» card while it
  // is chosen (its name, maybe its speed or magic).
  function showSubclasses() {
    var chosen = $("#creador, #corregir").find("input[name=char_class]:checked").val();
    $(".subclase-grupo").each(function () {
      var mine = chosen !== undefined && String($(this).data("de-clase")) === chosen;
      $(this).prop("hidden", !mine);
      if (!mine) { $(this).find("input").prop("checked", false); }
      else if (!$(this).find("input:checked").length) { $(this).find("input").first().prop("checked", true).trigger("change"); }
    });
  }
  function showOtherFields() {
    $("[data-otra-de]").each(function () {
      var name = this.getAttribute("data-otra-de");
      var open = $(this).closest("form").find("input[name='" + name + "'][value='otra']:checked").length > 0;
      this.toggleAttribute("data-abierta", open || $(this).find(".errorlist").length > 0);
    });
  }
  if ($(".subclase-grupo").length) { showSubclasses(); }
  if ($("[data-otra-de]").length) { showOtherFields(); }
  $(document).on("change", "#creador input[name=char_class], #corregir input[name=char_class]", showSubclasses);
  $(document).on("change", "#creador input[type=radio], #corregir input[type=radio], #subir-nivel input[type=radio]", function () {
    showOtherFields();
    if (this.value === "otra" && this.checked) {
      var box = $("[data-otra-de='" + this.name + "']")[0];
      if (box) { box.scrollIntoView({ block: "nearest" }); }
    }
  });

  // Point buy: points left and modifiers while typing (the server checks them again).
  var POINT_COST = { 8: 0, 9: 1, 10: 2, 11: 3, 12: 4, 13: 5, 14: 7, 15: 9 };
  $(document).on("input", "[data-reparto] input", function () {
    var $box = $(this).closest("[data-reparto]");
    var spent = 0;
    $box.find("input").each(function () {
      var value = parseInt(this.value, 10);
      if (value in POINT_COST) { spent += POINT_COST[value]; }
      var mod = isNaN(value) ? 0 : Math.floor((value - 10) / 2);
      $(this).siblings("[data-mod]").text(mod >= 0 ? "+" + mod : "\u2212" + Math.abs(mod));
    });
    $("[data-puntos]").text(parseInt($box.data("total"), 10) - spent);
  });

  // ---- «Fichas» of a world page: a search over the long list ----
  // Hides the sheets that do not match (ignoring accents); the ticked ones always stay in sight.
  function fold(text) { return String(text).toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, ""); }
  $("[data-buscar-fichas]").each(function () {
    var $search = $(this).prop("hidden", false);
    var $list = $($search.data("buscar-fichas"));
    $search.on("input", function () {
      var query = fold(this.value.trim());
      $list.children().each(function () {
        var $row = $(this);
        $row.prop("hidden", query !== "" && !$row.find("input").prop("checked") && fold($row.text()).indexOf(query) === -1);
      });
    });
  });

  // ---- Editor de páginas del mundo ----
  // The page as it will look, live (its colour, image and title, whether the group sees it); the map place
  // only for places; and «Enlazar»: the words chosen in a text become a link to another page, [[Page|words]]
  // (the button, Ctrl + K, or typing [[). Under each text, its links: one finds it in the text, × unlinks it.
  // Without JavaScript the form is the same and the links are written by hand.
  $("[data-editor-pagina]").each(function () { pageEditor($(this)); });

  function pageEditor($form) {
    var LINK = /\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g;
    var index = [];
    try { index = JSON.parse($("#indice-enlaces").text() || "[]"); } catch (e) { index = []; }
    var byName = {};
    $.each(index, function (i, item) { byName[$.trim(item.t).toLowerCase()] = item; });
    var $finder = $form.find("[data-buscador-enlace]");
    var $search = $finder.find("input[type=search]");
    var $options = $finder.find("[role=listbox]");
    var state = null;    // the text being linked: its field, the textarea, the words chosen and where they are
    var active = 0;
    var dirty = false, sending = false;

    function fill(text, value) { return String(text).replace("%s", value); }
    function plainText(text) { return text.replace(LINK, function (all, name, words) { return words || name; }); }

    // -- The page as it will look --
    var $tile = $form.find("[data-vista-portada]"), $initial = $tile.find("[data-vista-inicial]");
    var $title = $form.find("[name=title]"), $shownTitle = $form.find("[data-vista-titulo]");
    function showTitle() {
      var title = $.trim($title.val());
      $shownTitle.text(title || $shownTitle.data("vacio")).toggleClass("vacio", !title);
      $initial.text(title ? title.charAt(0).toUpperCase() : "");
    }
    $title.on("input", showTitle);
    showTitle();

    var $place = $form.find("[data-solo-lugar]"), $placeSelect = $place.find("select"), placeKept = "";
    function showCategory(first) {
      var $chosen = $form.find("[name=category]:checked"), cat = $chosen.val() || "";
      $tile.attr("class", $.trim(($tile.attr("class") || "").replace(/\bcat-\S+/g, "")) + " cat-" + cat);
      $form.find("[data-intro-categoria]").text($chosen.closest("label").data("intro") || "");
      var place = cat === "lugar";
      if (!first) {
        // A map place is only for places: kept aside while it is something else, back if it is a place again.
        if (!place && $placeSelect.val()) { placeKept = $placeSelect.val(); $placeSelect.val(""); }
        if (place && placeKept && !$placeSelect.val()) { $placeSelect.val(placeKept); }
      }
      $place.prop("hidden", !place && !$placeSelect.val());
    }
    $form.on("change", "[name=category]", function () { showCategory(false); });
    showCategory(true);

    $form.find("[name=revealed]").on("change", function () { $form.find("[data-vista-oculta]").prop("hidden", this.checked); });

    function tileImage(src) {
      var $img = $tile.children("img");
      if (!src) { $img.remove(); return; }
      if (!$img.length) { $img = $("<img alt='' referrerpolicy='no-referrer'>").appendTo($tile); }
      $img.attr("src", src);
    }
    // The image picker (almacen/imagenes.js) says what to show: the file while it uploads, then the saved image.
    $form.on("imagen:previa", "[data-selector-imagen]", function (event) {
      var detail = event.originalEvent && event.originalEvent.detail;
      tileImage(detail ? detail.src : "");
    });

    $form.on("change", ".lista-fichas input", function () {
      $form.find("[data-cuenta-fichas]").text($form.find(".lista-fichas input:checked").length);
    });

    // -- Changes not saved yet: said at the foot, and asked before leaving --
    var $status = $form.find("[data-estado-editor]");
    $form.on("input change", function (e) {
      if ($(e.target).closest("[data-buscador-enlace]").length || dirty) { return; }
      dirty = true;
      $status.text($status.data("sin-guardar") || "");
    });
    $form.on("submit", function () { sending = true; });
    $("#borrar-pagina").on("submit", function () { sending = true; });
    $(window).on("beforeunload", function (e) {
      if (dirty && !sending) { e.preventDefault(); e.originalEvent.returnValue = ""; return ""; }
    });

    // -- The links of each text --
    function showLinks($field) {
      var text = $field.find("textarea").val() || "", seen = {}, match;
      var $list = $field.find("[data-enlaces-lista]").empty();
      LINK.lastIndex = 0;
      while ((match = LINK.exec(text)) !== null) {
        var markup = match[0];
        if (seen[markup]) { continue; }
        seen[markup] = true;
        var name = $.trim(match[1]), words = match[2], item = byName[name.toLowerCase()];
        var label = words && words.toLowerCase() !== name.toLowerCase() ? words + " → " + name : (words || name);
        var $chip = $("<li class='enlace-chip'>").toggleClass("falta", !item);
        $("<button type='button' class='enlace-ir'>").attr("title", item ? $finder.data("buscar") : $finder.data("falta"))
          .data("markup", markup)
          .append($("<i class='punto' aria-hidden='true'>").addClass(item ? "cat-" + item.c : "falta"))
          .append($("<span>").text(label)).appendTo($chip);
        $("<button type='button' class='enlace-quitar'>").text("×").attr("aria-label", fill($finder.data("quitar"), name))
          .data({ markup: markup, words: words || name }).appendTo($chip);
        $chip.appendTo($list);
      }
      $field.find("[data-enlaces]").prop("hidden", !$list.children().length);
    }

    // The words written in place of others, kept in the browser's undo when it can.
    function replaceRange(el, start, end, text) {
      el.focus();
      el.setSelectionRange(start, end);
      var done = false;
      try { done = document.execCommand("insertText", false, text); } catch (e) { done = false; }
      if (!done) {
        el.setRangeText(text, start, end, "end");
        $(el).trigger("input");
      }
    }

    $form.on("click", ".enlace-ir", function () {
      var el = $(this).closest("[data-campo-wiki]").find("textarea")[0], markup = $(this).data("markup");
      var at = el.value.indexOf(markup);
      if (at !== -1) { el.focus(); el.setSelectionRange(at, at + markup.length); }
    });
    $form.on("click", ".enlace-quitar", function () {
      var el = $(this).closest("[data-campo-wiki]").find("textarea")[0];
      var markup = $(this).data("markup"), words = $(this).data("words"), at;
      while ((at = el.value.indexOf(markup)) !== -1) { replaceRange(el, at, at + markup.length, words); }
    });

    // -- The link finder --
    function openFinder($field, start, end, typed) {
      var el = $field.find("textarea")[0];
      if (start === undefined) {
        start = el.selectionStart;
        end = el.selectionEnd;
        // Spaces at the edges of what was chosen stay outside the link.
        while (start < end && /\s/.test(el.value.charAt(start))) { start++; }
        while (end > start && /\s/.test(el.value.charAt(end - 1))) { end--; }
      }
      var words = typed ? "" : plainText(el.value.slice(start, end));
      if (/\n/.test(words)) { words = ""; start = end; }  // a link stays inside one paragraph
      if (state) { closeFinder(false); }
      state = { $field: $field, el: el, start: start, end: end, words: words, typed: !!typed };
      $field.find("[data-enlazar]").attr("aria-expanded", "true");
      $finder.find(".buscador-que").text(words ? fill($finder.data("con"), words) : $finder.data("insertar"));
      $finder.insertAfter($field.children(".campo-wiki-cabeza")).prop("hidden", false);
      $search.val(words);
      render();
      $search.trigger("focus");
      $search[0].select();
    }

    function closeFinder(back) {
      if (!state) { return; }
      var s = state;
      state = null;
      $finder.prop("hidden", true);
      s.$field.find("[data-enlazar]").attr("aria-expanded", "false");
      if (back) {
        s.el.focus();
        s.el.setSelectionRange(s.typed ? s.end : s.start, s.end);
      }
    }

    function render() {
      var raw = $.trim($search.val()), query = fold(raw), found = [];
      $.each(index, function (i, item) {
        var name = fold(item.t), score;
        if (!query) { score = 2; }
        else if (name === query) { score = 0; }
        else if (name.indexOf(query) === 0 || name.indexOf(" " + query) !== -1 || name.indexOf("(" + query) !== -1) { score = 1; }
        else if (name.indexOf(query) !== -1) { score = 2; }
        else { return; }
        found.push({ item: item, score: score });
      });
      // Best match first; at the same, pages before sheets, then by name.
      found.sort(function (a, b) {
        return a.score - b.score || (a.item.c === "ficha") - (b.item.c === "ficha") || a.item.t.localeCompare(b.item.t, "es");
      });
      var shown = $.map(found.slice(0, 8), function (f) { return f.item; });
      if (raw && !(found.length && found[0].score === 0)) { shown.push({ t: raw, c: "", k: "", nueva: true }); }
      $options.empty();
      $.each(shown, function (i, item) {
        var $option = $("<li role='option' aria-selected='false'>").attr("id", "opcion-enlace-" + i).toggleClass("opcion-nueva", !!item.nueva);
        $("<i class='punto' aria-hidden='true'>").addClass(item.nueva ? "falta" : "cat-" + item.c).appendTo($option);
        $("<span class='opcion-titulo'>").text(item.nueva ? fill($finder.data("nueva"), item.t) : item.t).appendTo($option);
        var kind = (item.k || "") + (item.h ? " · " + $finder.data("oculta") : "");
        if (kind) { $("<span class='opcion-tipo'>").text(kind).appendTo($option); }
        $option.data("item", item).appendTo($options);
      });
      choose(0);
    }

    function choose(i) {
      var $all = $options.children();
      if (!$all.length) { $search.removeAttr("aria-activedescendant"); return; }
      active = (i + $all.length) % $all.length;
      $all.attr("aria-selected", "false");
      var one = $all.eq(active).attr("aria-selected", "true")[0], box = $options[0];
      $search.attr("aria-activedescendant", one.id);
      if (one.offsetTop < box.scrollTop) { box.scrollTop = one.offsetTop; }
      else if (one.offsetTop + one.offsetHeight > box.scrollTop + box.clientHeight) { box.scrollTop = one.offsetTop + one.offsetHeight - box.clientHeight; }
    }

    function link(name) {
      var s = state;
      if (!s) { return; }
      var words = s.words, same = !words || words.toLowerCase() === name.toLowerCase();
      closeFinder(false);
      replaceRange(s.el, s.start, s.end, same ? "[[" + (words || name) + "]]" : "[[" + name + "|" + words + "]]");
    }

    $search.on("input", render);
    $search.on("keydown", function (e) {
      if (e.key === "ArrowDown") { e.preventDefault(); choose(active + 1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); choose(active - 1); }
      else if (e.key === "Enter") {
        e.preventDefault();  // not the form's submit
        var item = $options.children().eq(active).data("item");
        if (item) { link(item.t); }
      }
      else if (e.key === "Escape") { e.preventDefault(); closeFinder(true); }
    });
    $options.on("mousedown", "[role=option]", function (e) { e.preventDefault(); });  // the search keeps the focus
    $options.on("click", "[role=option]", function () { link($(this).data("item").t); });
    $finder.on("focusout", function () {
      setTimeout(function () {
        if (state && !$.contains($finder[0], document.activeElement)) { closeFinder(false); }
      }, 0);
    });

    $form.find("[data-campo-wiki]").each(function () {
      var $field = $(this), el = $field.find("textarea")[0];
      if (!el) { return; }
      $field.find("[data-herramientas]").prop("hidden", false);
      showLinks($field);
      $(el).on("input", function (e) {
        showLinks($field);
        var typed = e.originalEvent && e.originalEvent.inputType, at = el.selectionStart;
        if (typed === "insertText" && el.selectionEnd === at && el.value.slice(at - 2, at) === "[[" && el.value.charAt(at - 3) !== "[") {
          openFinder($field, at - 2, at, true);
        }
      });
      $(el).on("keydown", function (e) {
        if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.key === "k" || e.key === "K")) { e.preventDefault(); openFinder($field); }
      });
      $field.find("[data-enlazar]").attr("aria-expanded", "false").on("click", function () {
        if (state && state.el === el) { closeFinder(true); } else { openFinder($field); }
      });
    });
  }

  // «No»: closes the fold it is in (deleting a page), and so does Escape.
  $("[data-cerrar-plegable]").prop("hidden", false);
  $(document).on("click", "[data-cerrar-plegable]", function () {
    var fold = $(this).closest("details")[0];
    if (fold) { fold.open = false; $(fold).children("summary").trigger("focus"); }
  });
  $(document).on("keydown", "details.borrar-pagina", function (e) {
    if (e.key === "Escape" && this.open) { this.open = false; $(this).children("summary").trigger("focus"); }
  });

  // ---- Search as you type: «Catálogo», «Personajes» ----
  // A search box (form[data-filtrar="#where"]) hides, as you type, the items of that part of the page that do not have
  // every word typed. Each item carries its words in data-buscar, without accents or capitals, as the server writes them
  // (catalog_images.name_key). A list ([data-filtro-grupo]) left with nothing shows its [data-filtro-vacio], and the count
  // of a whole list ([data-filtro-cuenta]) hides while filtering. It is applied again when that part reloads. Without
  // JavaScript the form reloads the page with ?q= and the server filters.
  function plainText(text) {
    return (text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/\s+/g, " ").trim();
  }
  function liveFilter(form) {
    var input = form.querySelector("input[type=search]"), box = document.querySelector(form.getAttribute("data-filtrar"));
    if (!input || !box) { return; }
    var words = plainText(input.value).split(" ").filter(Boolean);
    $(box).find("[data-buscar]").each(function () {
      var text = this.getAttribute("data-buscar") || "";
      this.hidden = !words.every(function (word) { return text.indexOf(word) >= 0; });
    });
    $(box).find("[data-filtro-grupo]").addBack("[data-filtro-grupo]").each(function () {
      var $items = $(this).find("[data-buscar]");
      var left = $items.filter(function () { return !this.hidden; }).length;
      $(this).find("[data-filtro-vacio]").prop("hidden", !words.length || left > 0 || !$items.length);
    });
    // A section of a list (the catalog's «Ligeras», «Pesadas»…) hides with its heading when nothing of it is left.
    $(box).find("[data-filtro-seccion]").each(function () {
      var $items = $(this).find("[data-buscar]");
      this.hidden = words.length > 0 && $items.length > 0 && !$items.filter(function () { return !this.hidden; }).length;
    });
    // A folded group («Personajes»: a faction) opens while a search finds something in it, and goes back to how it was
    // when the search is emptied.
    document.documentElement.classList.toggle("filtrando", words.length > 0);
    $(box).find("details[data-filtro-abrir]").each(function () {
      if (words.length) {
        if (!this.hasAttribute("data-antes")) { this.setAttribute("data-antes", this.open ? "1" : "0"); }
        this.open = $(this).find("[data-buscar]").filter(function () { return !this.hidden; }).length > 0;
      } else if (this.hasAttribute("data-antes")) {
        this.open = this.getAttribute("data-antes") === "1";
        this.removeAttribute("data-antes");
      }
    });
    $(box).find("[data-filtro-cuenta]").prop("hidden", words.length > 0);
  }
  // Groups that fold and are remembered (details[data-recordar] with no key and an id: «Personajes»' factions, the groups
  // of «Catálogo»): each device keeps which ones were open, page by page. Not what a search opens or closes by itself.
  function rememberKey(details) { return "kiroku:abierto:" + window.location.pathname + "#" + details.id; }
  function restoreGroupFolds(root) {
    $(root).find("details[data-recordar=''][id]").each(function () {
      var stored = null;
      try { stored = window.localStorage.getItem(rememberKey(this)); } catch (e) { /* no storage: as the page says */ }
      if (stored !== null) { this.open = stored === "1"; }
    });
  }
  document.addEventListener("toggle", function (event) {
    var details = event.target;
    if (!details.matches || !details.matches("details[data-recordar=''][id]")) { return; }
    if (document.documentElement.classList.contains("filtrando") || details.hasAttribute("data-antes")) { return; }
    try { window.localStorage.setItem(rememberKey(details), details.open ? "1" : "0"); } catch (e) { /* no storage */ }
  }, true);
  restoreGroupFolds(document);
  // A part reloaded (a tab of «Catálogo»): its groups as this device left them.
  $(document).on("mesa:actualizado", function (e) { restoreGroupFolds(e.target); });

  // ---- A search for a list to choose from (<select>): the fighters to add in «Turnos» ----
  // input[data-filtrar-opciones="#a, #b"] leaves in those lists only the options with every word typed (by their
  // data-buscar, or their text), hides a group left empty, and chooses the first that is left if the chosen one went.
  // Its [data-sin-resultados] (an id) shows when nothing is left.
  function filterOptions(input) {
    var words = plainText(input.value).split(" ").filter(Boolean), shown = 0;
    $(input.getAttribute("data-filtrar-opciones")).each(function () {
      var select = this, first = null;
      $(select).find("option").each(function () {
        var text = plainText(this.getAttribute("data-buscar") || this.textContent);
        var hit = words.every(function (word) { return text.indexOf(word) >= 0; });
        this.hidden = !hit;
        this.disabled = !hit;  // where a hidden option still shows (old Safari), it cannot be chosen
        if (hit) { shown += 1; first = first || this; }
      });
      $(select).find("optgroup").each(function () {
        this.hidden = !$(this).find("option").filter(function () { return !this.hidden; }).length;
      });
      var chosen = select.options[select.selectedIndex];
      if (first && (!chosen || chosen.hidden)) { select.value = first.value; }
    });
    var none = document.getElementById(input.getAttribute("data-sin-resultados") || "");
    if (none) { none.hidden = !words.length || shown > 0; }
  }
  $(document).on("input", "input[data-filtrar-opciones]", function () { filterOptions(this); });
  $(document).on("keydown", "input[data-filtrar-opciones]", function (event) {
    if (event.key === "Enter") { event.preventDefault(); }  // it only filters
  });
  $(document).on("mesa:actualizado", function (event) {
    $(event.target).find("input[data-filtrar-opciones]").each(function () { if (this.value) { filterOptions(this); } });
  });

  $(document).on("input", "form[data-filtrar] input[type=search]", function () { liveFilter(this.form); });
  $(document).on("submit", "form[data-filtrar]", function (event) { event.preventDefault(); liveFilter(this); });
  $(document).on("mesa:actualizado", function () { $("form[data-filtrar]").each(function () { liveFilter(this); }); });
  $("form[data-filtrar]").each(function () { liveFilter(this); });

  // ---- Catálogo ----
  // A spell's card brings its text when it is opened (its link to the spell's page stays if that fails).
  function loadCatalogCard(card) {
    var body = card.querySelector("[data-cuerpo]");
    if (!body || card.hasAttribute("data-cargada")) { return; }
    card.setAttribute("data-cargada", "");
    body.setAttribute("aria-busy", "true");
    $.get(card.getAttribute("data-ficha")).done(function (data) {
      if (data && data.html !== undefined) { $(body).html(data.html); }
    }).fail(function () { card.removeAttribute("data-cargada"); })
      .always(function () { body.removeAttribute("aria-busy"); });
  }
  document.addEventListener("toggle", function (event) {
    var card = event.target;
    if (card.open && card.matches && card.matches("details[data-ficha]")) { loadCatalogCard(card); }
  }, true);
  $(document).on("mesa:actualizado", function (event) {
    if ($(event.target).is("#catalogo")) {
      $(event.target).find("details[data-ficha][open]").each(function () { loadCatalogCard(this); });
    }
  });
  // GET forms that reload a part when a list changes (the catalog's class of spells).
  $(document).on("change", "form[data-ajax-get] select[data-enviar]", function () {
    $(this).closest("form").trigger("submit");
  });
  // Plain forms that save when a list or a box changes (the master's switches in «Personajes»); their «Guardar»
  // button is only for a browser without JavaScript.
  $(document).on("change", "form:not([data-ajax]):not([data-ajax-get]) [data-enviar]", function () { this.form.submit(); });

  // ---- The forum: a list and the open entry beside it (.foro[data-foro], with an id) ----
  // An entry of the list opens in the panel: its text already in the page (a[data-foro-abre="id"] shows the
  // .foro-detalle with that id), or brought from its own page (a[data-foro-url]: a page of the world, into the panel's
  // .foro-remoto; if that fails, the link goes to the page). The one open is in the address (#key) and remembered for
  // the page on this tab, so a reload, or an action that reloads the part (a rumour published), keeps it open. An
  // address that points inside an entry (#mision-12) opens that entry. On a narrow screen the panel takes the place of
  // the list, with «← Volver a la lista».
  var foroOpen = {};
  function foroKey(foro) { return "kiroku:foro:" + window.location.pathname + "#" + foro.id; }
  function foroItems(foro) { return $(foro).find("[data-foro-abre], [data-foro-url]"); }
  function foroItemKey(item) { return item.getAttribute("data-foro-clave") || item.getAttribute("data-foro-abre"); }
  function foroShow(foro, item, how) {
    how = how || {};
    var $foro = $(foro), panel = $foro.find(".foro-panel")[0], key = foroItemKey(item);
    foroItems(foro).removeClass("on").removeAttr("aria-current");
    $(item).addClass("on").attr("aria-current", "true");
    $foro.find(".foro-detalle").removeClass("on");
    if (item.hasAttribute("data-foro-abre")) {
      $(document.getElementById(item.getAttribute("data-foro-abre"))).addClass("on");
    } else {
      var url = item.getAttribute("data-foro-url"), box = $foro.find(".foro-remoto")[0];
      $(box).addClass("on");
      if (box && box.getAttribute("data-url") !== url) {
        box.setAttribute("data-url", url);
        if (panel) { panel.setAttribute("aria-busy", "true"); }
        $.ajax({ url: url, dataType: "json", headers: { "X-Requested-With": "XMLHttpRequest" } }).done(function (data) {
          if (box.getAttribute("data-url") !== url || !data || data.html === undefined) { return; }
          $(box).html(data.html).trigger("mesa:actualizado");
        }).fail(function () { window.location.href = item.href; })
          .always(function () { if (panel) { panel.removeAttribute("aria-busy"); } });
      }
    }
    foroOpen[foro.id] = key;
    try { window.sessionStorage.setItem(foroKey(foro), key); } catch (e) { /* no storage: only this visit */ }
    if (how.address && window.history && history.replaceState) { history.replaceState(history.state, "", "#" + key); }
    if (how.user) {
      if (panel) { panel.scrollTop = 0; }
      if (window.matchMedia && window.matchMedia("(max-width: 900px)").matches) {
        foro.classList.add("foro-viendo");
        foro.scrollIntoView({ block: "start" });
      }
    }
  }
  function foroStart(root) {
    $(root).find(".foro[data-foro]").addBack(".foro[data-foro]").each(function () {
      var foro = this, $items = foroItems(foro);
      foro.classList.add("foro-js");
      if (!$items.length) { return; }
      var byKey = function (key) { return key ? $items.filter(function () { return foroItemKey(this) === key; })[0] : null; };
      var hash = decodeURIComponent(window.location.hash.slice(1)), stored = foroOpen[foro.id] || null;
      if (!stored) { try { stored = window.sessionStorage.getItem(foroKey(foro)); } catch (e) { /* no storage */ } }
      var wanted = byKey(hash), inside = null;
      if (!wanted && hash) {
        inside = document.getElementById(hash);
        var entry = inside && $(inside).closest(".foro-detalle")[0];
        wanted = entry && $.contains(foro, entry) ? byKey(entry.id) : null;
      }
      wanted = wanted || byKey(stored) || $items.filter(".on, [aria-current]")[0] || $items[0];
      foroShow(foro, wanted);
      if (wanted && inside && $.contains(foro, inside)) { inside.scrollIntoView({ block: "nearest" }); }
    });
  }
  $(document).on("click", ".foro-js [data-foro-abre], .foro-js [data-foro-url]", function (event) {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button) { return; }  // a new tab: the link
    event.preventDefault();
    foroShow($(this).closest(".foro")[0], this, { user: true, address: true });
  });
  $(document).on("click", ".foro [data-foro-volver]", function () {
    var foro = $(this).closest(".foro")[0];
    foro.classList.remove("foro-viendo");
    var open = $(foro).find(".foro-item.on")[0];
    if (open) { open.scrollIntoView({ block: "center" }); }
  });
  $(document).on("mesa:actualizado", function (event) { foroStart(event.target); });
  foroStart(document);

  // ---- Rumores: which ones the master sees, how many are left, and ↑ ↓ along the list ----
  // The master's choice (published or not, how true) goes on .rumores-vista, outside the part AJAX replaces, and the CSS
  // hides the rest; the tab keeps it while open. Only where the choices are there: a player (or the master's player view)
  // never filters by a truth the page does not carry. The count says how many are shown, the search included.
  var RUMOURS_KEY = "rumores:vista";
  function rumoursSaved() {
    var saved = {};
    try { saved = JSON.parse(window.sessionStorage.getItem(RUMOURS_KEY) || "{}") || {}; } catch (e) { /* not kept */ }
    return saved;
  }
  function rumoursCount() {
    var view = document.querySelector(".rumores-vista");
    if (!view) { return; }
    var all = view.querySelectorAll(".foro-entrada"), shown = 0;
    all.forEach(function (entry) { if (!entry.hidden && window.getComputedStyle(entry).display !== "none") { shown++; } });
    var counter = document.querySelector("[data-rumores-cuenta]");
    if (counter) {
      counter.textContent = !all.length ? "" : shown === all.length ? all.length + (all.length === 1 ? " rumor" : " rumores")
        : shown + " de " + all.length;
    }
    var empty = view.querySelector("[data-rumores-vacio]");
    if (empty) { empty.hidden = shown > 0 || !all.length; }
    // A block (published, unpublished) left with nothing by the search or the truth goes, heading and all.
    view.querySelectorAll(".rumores-grupo").forEach(function (group) {
      var entries = group.querySelectorAll(".foro-entrada"), left = 0;
      entries.forEach(function (entry) { if (!entry.hidden && window.getComputedStyle(entry).display !== "none") { left++; } });
      group.hidden = entries.length > 0 && left === 0;
    });
    rumoursSteps();
  }
  function applyRumoursView() {
    var view = document.querySelector(".rumores-vista");
    if (!view) { return; }
    var choosing = document.querySelector("[data-rumores-ver]") !== null;
    var saved = choosing ? rumoursSaved() : {};
    view.setAttribute("data-ver", saved.ver || "");
    view.setAttribute("data-verdad", saved.verdad || "");
    $("[data-rumores-ver]").each(function () { this.setAttribute("aria-pressed", String(this.getAttribute("data-rumores-ver") === (saved.ver || ""))); });
    $("[data-rumores-verdad]").each(function () { this.setAttribute("aria-pressed", String(this.getAttribute("data-rumores-verdad") === (saved.verdad || ""))); });
    rumoursCount();
  }
  $(document).on("click", "[data-rumores-ver], [data-rumores-verdad]", function () {
    var saved = rumoursSaved();
    if (this.hasAttribute("data-rumores-ver")) { saved.ver = this.getAttribute("data-rumores-ver"); }
    else { saved.verdad = this.getAttribute("data-rumores-verdad"); }
    try { window.sessionStorage.setItem(RUMOURS_KEY, JSON.stringify(saved)); } catch (e) { /* only now */ }
    applyRumoursView();
  });
  $(document).on("input", ".rumores-buscar input[type=search]", rumoursCount);
  $(document).on("mesa:actualizado", applyRumoursView);
  applyRumoursView();
  // ‹ › over the one open, and ↑ ↓ on the list, open the one before or after among those in the list now (not those a
  // filter, the search or a folded block leaves out); the list scrolls inside itself to keep it in view. «12 de 45» says
  // where it is.
  function rumoursInList() {
    return $(".foro-compacta .foro-lista .foro-item").filter(function () {
      var entry = $(this).closest(".foro-entrada")[0];
      return !entry.hidden && window.getComputedStyle(entry).display !== "none" && !$(entry).closest("details:not([open]), [hidden]").length;
    }).get();
  }
  function rumoursSteps() {
    var box = document.querySelector("[data-rumores-pasos]");
    if (!box) { return; }
    var items = rumoursInList(), open = document.querySelector(".foro-compacta .foro-item.on"), at = items.indexOf(open);
    box.hidden = !items.length;
    var where = box.querySelector("[data-rumores-posicion]");
    if (where) { where.textContent = (at < 0 ? "–" : at + 1) + " de " + items.length; }
    $(box).find("[data-rumores-paso='-1']").prop("disabled", at === 0);
    $(box).find("[data-rumores-paso='1']").prop("disabled", at === items.length - 1);
  }
  function rumoursGo(step, fromList) {
    var items = rumoursInList(), open = document.querySelector(".foro-compacta .foro-item.on"), at = items.indexOf(open);
    var next = at < 0 ? items[step > 0 ? 0 : items.length - 1] : items[at + step];
    if (!next) { return false; }
    if (fromList) {
      next.focus({ preventScroll: true });
      next.scrollIntoView({ block: "nearest" }); // the list first; the page only if the list itself is not all in view
    } else {
      // From the panel: only the list moves, never the page.
      var list = $(next).closest(".foro-lista")[0], r = next.getBoundingClientRect(), l = list.getBoundingClientRect();
      var head = $(next).closest(".rumores-grupo").children("summary")[0], top = l.top + (head ? head.offsetHeight : 0);
      if (r.top < top) { list.scrollTop -= top - r.top; } else if (r.bottom > l.bottom) { list.scrollTop += r.bottom - l.bottom; }
    }
    next.click();
    return true;
  }
  // On a wide screen the list ends where the window does: no page longer than the window because of it.
  function rumoursFit() {
    $(".foro-js.foro-compacta .foro-lista").each(function () {
      this.style.maxHeight = "";
      if (window.getComputedStyle(this).position !== "sticky") { return; }
      var top = $(this).closest(".foro")[0].getBoundingClientRect().top + window.scrollY; // where it starts, stuck or not
      this.style.maxHeight = Math.max(420, window.innerHeight - top - 16) + "px";
    });
  }
  $(window).on("resize", rumoursFit);
  $(document).on("mesa:actualizado", rumoursFit);
  rumoursFit();
  $(document).on("click", ".foro-compacta [data-foro-abre]", rumoursSteps);
  $(document).on("click", "[data-rumores-paso]", function () { rumoursGo(Number(this.getAttribute("data-rumores-paso")), false); });
  $(document).on("keydown", ".foro-compacta .foro-item, .foro-compacta [data-rumores-paso]", function (event) {
    if ((event.key !== "ArrowDown" && event.key !== "ArrowUp") || event.altKey || event.ctrlKey || event.metaKey) { return; }
    if (rumoursGo(event.key === "ArrowDown" ? 1 : -1, $(this).is(".foro-item"))) { event.preventDefault(); }
  });
  document.addEventListener("toggle", function (event) {
    if (event.target.matches && event.target.matches(".rumores-grupo")) { rumoursSteps(); }
  }, true);
  // The master's categories, a dropdown: it closes with Esc or a click anywhere else.
  $(document).on("click", function (event) {
    $(".rumores-categorias[open]").each(function () { if (!$.contains(this, event.target)) { this.open = false; } });
  });
  $(document).on("keydown", function (event) {
    if (event.key !== "Escape") { return; }
    $(".rumores-categorias[open]").each(function () {
      this.open = false;
      $(this).children("summary").trigger("focus");
    });
  });

  // ---- Turnos: the cards are tiles that unfold (<details>) ----
  // The order strip leads to a fighter's card: it unfolds it. On arriving, the card whose turn it is starts unfolded
  // (only then: afterwards what each one opens or closes stays as it is, keepOpen).
  $(document).on("click", ".pista-turnos a[href^='#combatiente-']", function () {
    var card = document.getElementById(this.getAttribute("href").slice(1));
    if (card && card.tagName === "DETAILS") { card.open = true; }
  });
  $("#turnos").each(function () {
    if (!$(this).find("details.carta[open]").length) { $(this).find("details.carta.actual").first().prop("open", true); }
  });
  // A card that unfolds goes down, under the tiles (packCards); one that folds goes back up among them. The screen does
  // not follow it: it stays where it was, so the master can unfold one tile after another quickly. The page is held at
  // the same place while the grid is laid out again (now, and on the next frames, when the ResizeObserver packs it).
  var holdUntil = 0, heldX = 0, heldY = 0;
  function holdScroll() {
    if (Date.now() < holdUntil && (window.scrollX !== heldX || window.scrollY !== heldY)) { window.scrollTo(heldX, heldY); }
  }
  $(document).on("click", "#turnos summary.carta-retrato", function () {
    var card = this.parentNode;
    heldX = window.scrollX; heldY = window.scrollY; holdUntil = Date.now() + 300;
    setTimeout(function () {
      if (card.parentNode && card.parentNode.classList.contains("cartas")) { packCards(card.parentNode); }
      holdScroll();
      window.requestAnimationFrame(function () { holdScroll(); window.requestAnimationFrame(holdScroll); });
    }, 0);
  });
  window.addEventListener("scroll", holdScroll, { passive: true });

  // The grid packs like a wall: 8 px rows (.cartas.apilado), and each tile or card spans as many as its height needs,
  // so open cards (as tall as their contents) sit among the tiles and the tiles fill the space beside and under them.
  // An open card takes half the width of its side, the left half or the right one, so two open cards fit in a row:
  // the grid gets two tracks for each column of tiles, a tile spans two and an open card half of them. Each one, in
  // the order of the fight, goes to the first place where it fits, from the top (tiles on their columns, open cards on
  // a half); an open card never sits across the middle, where it would leave no room for another. The folded tiles
  // always go first, on top; the unfolded cards under the last row of them. Where half the side
  // is narrower than MIN_HALF_CARD (a phone, a narrow window), an open card takes the whole row.
  // A ResizeObserver lays it out again whenever a card or the grid changes size (opening, refreshing, resizing).
  var CARD_ROW = 8, MIN_HALF_CARD = 240;
  function packCards(grid) {
    var items = $(grid).children().get();
    var scrolled = grid.scrollTop; // the side scrolls inside itself: laying it out again must not move it
    // The columns of tiles as the CSS lays them out («Auto» fits them to the width, «Columnas por bando» fixes them),
    // measured on the plain grid: without the two tracks per column and without spans that would add columns.
    grid.style.gridTemplateColumns = "";
    items.forEach(function (item) { item.style.gridColumn = ""; item.style.gridRow = ""; });
    var style = window.getComputedStyle(grid);
    var columns = style.gridTemplateColumns.split(" ").filter(function (t) { return t && t !== "none"; }).length || 1;
    var colGap = parseFloat(style.columnGap) || 0, rowGap = parseFloat(style.rowGap) || 0;
    var tracks = columns * 2;
    var halves = columns > 1 && (grid.clientWidth - colGap) / 2 >= MIN_HALF_CARD;
    grid.style.gridTemplateColumns = "repeat(" + tracks + ", minmax(0, 1fr))";
    grid.classList.add("apilado");
    // The width of each one (it decides its height) and where it may start: a tile on any column, an open card on
    // either half (or the whole row), anything else (the message of a side with nobody) the whole row.
    var shapes = items.map(function (item) {
      if (item.tagName !== "DETAILS") { return { span: tracks, starts: [0] }; }
      if (!item.open) {
        return { span: 2, starts: Array.apply(null, Array(columns)).map(function (_, c) { return c * 2; }) };
      }
      return halves ? { span: columns, starts: [0, columns] } : { span: tracks, starts: [0] };
    });
    items.forEach(function (item, i) { item.style.gridColumn = "span " + shapes[i].span; });
    // Its height in the layout (offsetHeight): not the one on screen, which a card lifted under the pointer changes.
    shapes.forEach(function (shape, i) {
      shape.rows = Math.max(1, Math.ceil((items[i].offsetHeight + rowGap) / (CARD_ROW + rowGap)));
    });
    // Every folded tile spans the same rows, the tallest one's: tiles differ by a pixel (the card whose turn it is has a
    // thicker border, widths round differently), and a pixel past a row's edge took a row more, so the tile under it
    // sat a step lower than its neighbours.
    var folded = function (i) { return items[i].tagName === "DETAILS" && !items[i].open; };
    var tileRows = Math.max.apply(null, [1].concat(shapes.filter(function (_, i) { return folded(i); })
      .map(function (shape) { return shape.rows; })));
    shapes.forEach(function (shape, i) { if (folded(i)) { shape.rows = tileRows; } });
    // Then each one, in order, at the first free place: the highest row, and in it the leftmost start it may take.
    // The folded tiles first, always on top; the unfolded cards after them, under the last row of tiles (`below`).
    var taken = [];
    function fits(row, start, shape) {
      for (var r = row; r < row + shape.rows; r++) {
        for (var t = start; t < start + shape.span; t++) { if (taken[r] && taken[r][t]) { return false; } }
      }
      return true;
    }
    var unfolded = function (i) { return items[i].tagName === "DETAILS" && items[i].open; };
    var order = shapes.map(function (_, i) { return i; });
    order = order.filter(function (i) { return !unfolded(i); }).concat(order.filter(unfolded));
    var below = 0, tilesDone = false;
    order.forEach(function (i) {
      var shape = shapes[i];
      if (unfolded(i) && !tilesDone) { below = taken.length; tilesDone = true; }
      for (var row = below; ; row++) {
        var start = shape.starts.filter(function (s) { return fits(row, s, shape); })[0];
        if (start === undefined) { continue; }
        for (var r = row; r < row + shape.rows; r++) {
          taken[r] = taken[r] || [];
          for (var t = start; t < start + shape.span; t++) { taken[r][t] = true; }
        }
        items[i].style.gridColumn = (start + 1) + " / span " + shape.span;
        items[i].style.gridRow = (row + 1) + " / span " + shape.rows;
        return;
      }
    });
    grid.scrollTop = scrolled;
  }
  var cardWatcher = window.ResizeObserver ? new ResizeObserver(function (entries) {
    var grids = [];
    entries.forEach(function (entry) {
      var grid = entry.target.classList.contains("cartas") ? entry.target : entry.target.parentNode;
      if (grid && grids.indexOf(grid) < 0) { grids.push(grid); }
    });
    // Next frame: what packing changes is measured again then, never inside this callback.
    window.requestAnimationFrame(function () {
      grids.forEach(function (grid) { if (document.body.contains(grid)) { packCards(grid); } });
    });
  }) : null;
  function watchCards() {
    if (!cardWatcher) { return; } // an old browser: the plain grid (an open card takes its row)
    cardWatcher.disconnect();
    $("#turnos .cartas").each(function () {
      var grid = this;
      cardWatcher.observe(grid);
      $(grid).children().each(function () { cardWatcher.observe(this); });
      packCards(grid);
    });
  }
  $(document).on("mesa:actualizado", function (event) { if ($(event.target).is("#turnos")) { watchCards(); } });
  watchCards();

  // «Columnas por bando»: «Auto» fits the tiles to the width; a number fixes how many a row. Each device keeps its own
  // choice (a phone and a computer want different ones). It goes on <html>, which the refresh of #turnos does not replace.
  var COLUMNS_KEY = "turnos:columnas";
  function cardColumns() {
    var n = null;
    try { n = window.localStorage.getItem(COLUMNS_KEY); } catch (e) { /* not kept */ }
    return /^[2-6]$/.test(n || "") ? n : "auto";
  }
  function applyCardColumns() {
    var n = cardColumns(), root = document.documentElement;
    root.classList.toggle("cartas-columnas", n !== "auto");
    if (n === "auto") { root.style.removeProperty("--columnas-cartas"); } else { root.style.setProperty("--columnas-cartas", n); }
    $("[data-tamano-cartas]").prop("hidden", false).find("[data-columnas]").each(function () {
      $(this).attr("aria-pressed", String(String($(this).data("columnas")) === n));
    });
  }
  $(document).on("click", "[data-columnas]", function () {
    try { window.localStorage.setItem(COLUMNS_KEY, String($(this).data("columnas"))); } catch (e) { /* not kept */ }
    applyCardColumns();
  });
  $(document).on("mesa:actualizado", applyCardColumns);
  applyCardColumns();

  // ---- Ver imagen ----
  // [data-ver-imagen]: the whole picture over the page, without its framing (the URL without #encuadre), with its caption
  // (data-pie). A press outside the picture, ✕ or Escape close it, and the focus goes back where it was.
  var $viewer = null;
  function closeViewer() {
    if (!$viewer || $viewer.prop("hidden")) { return; }
    $viewer.prop("hidden", true).find("img").attr("src", "");
    var opener = $viewer.data("opener");
    if (opener && document.body.contains(opener)) { opener.focus(); }
  }
  function openViewer(src, caption, opener) {
    if (!$viewer) {
      $viewer = $('<div class="visor" role="dialog" aria-modal="true" hidden>' +
                  '<button type="button" class="visor-cerrar" aria-label="Cerrar">✕</button>' +
                  '<figure><img alt="" referrerpolicy="no-referrer"><figcaption></figcaption></figure></div>').appendTo(document.body);
      $viewer.on("click", function (event) { if (!$(event.target).is("img")) { closeViewer(); } });
    }
    $viewer.find("img").attr({ src: String(src).split("#")[0], alt: caption || "" });
    $viewer.find("figcaption").text(caption || "").prop("hidden", !caption);
    $viewer.data("opener", opener).prop("hidden", false);
    $viewer.find(".visor-cerrar").trigger("focus");
  }
  $(document).on("click", "[data-ver-imagen]", function (event) {
    event.preventDefault();
    event.stopPropagation();
    openViewer(this.getAttribute("data-ver-imagen"), this.getAttribute("data-pie"), this);
  });
  $(document).on("keydown", function (event) { if (event.key === "Escape") { closeViewer(); } });

  // ---- Escenas (partials/scene_thread.html) ----
  // The messages start at the bottom, the latest in view; Enter sends (Shift+Enter, a new line); the box grows with what
  // is written. Choosing who to write as puts their picture on the button and closes the list; a press outside closes it.
  function initChat(root) {
    $(root).find("[data-chat-lista]").addBack("[data-chat-lista]").each(function () { this.scrollTop = this.scrollHeight; });
  }
  function growChat(box) {
    box.style.height = "auto";
    box.style.height = Math.min(box.scrollHeight, window.innerHeight * 0.4) + "px";
  }
  $(document).on("keydown", "[data-chat-texto]", function (event) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      var $chatForm = $(this).closest("form");
      var pictures = $chatForm.find("[data-chat-imagenes]").prop("files");
      if ($.trim(this.value) || (pictures && pictures.length)) { $chatForm.trigger("submit"); }
    }
  });
  $(document).on("input", "[data-chat-texto]", function () { growChat(this); });
  // The pictures chosen for a message: small previews over the box, and × to leave them all out.
  $(document).on("change", "[data-chat-imagenes]", function () {
    var input = this, $box = $(input).closest("form").find("[data-chat-adjuntos]").empty();
    $.each(input.files, function (_, file) {
      var url = URL.createObjectURL(file);
      $("<img>", {src: url, alt: file.name, title: file.name}).on("load", function () { URL.revokeObjectURL(url); }).appendTo($box);
    });
    if (input.files.length) {
      $("<button>", {type: "button", "class": "btn btn-pequeno btn-texto", text: "×", title: "Quitar las imágenes",
                     "aria-label": "Quitar las imágenes"})
        .on("click", function () { input.value = ""; $box.empty().prop("hidden", true); }).appendTo($box);
    }
    $box.prop("hidden", !input.files.length);
    $(input).closest("form").find("[data-chat-texto]").trigger("focus");
  });
  $(document).on("change", "[data-hablante] input[name=as_who]", function () {
    var $picker = $(this).closest("[data-hablante]");
    $picker.find("[data-hablante-avatar]").replaceWith(
      $(this).siblings(".avatar").clone().attr("data-hablante-avatar", ""));
    $picker.find("[data-hablante-nombre]").text($(this).data("nombre"));
    $picker.prop("open", false);
    $picker.closest("form").find("[data-chat-texto]").trigger("focus");
  });
  $(document).on("click", function (event) {
    if (!$(event.target).closest("[data-hablante]").length) { $("[data-hablante][open]").prop("open", false); }
  });
  $(document).on("mesa:actualizado", function (event) {
    if (!$(event.target).is("#escena")) { return; }
    initChat(event.target);
    $(event.target).find("[data-chat-texto]").trigger("focus");
  });
  initChat(document);

  // ---- Barra de turnos (turnos_list.html) ----
  // The master presses a picture for its menu (a <details>: give it the turn, move it, see its card), or drags it to
  // another place: within its side (by sides) or anywhere (one by one). A bar marks where it would go; on letting go it is
  // sent as «mover» (before which fighter; none: at the end). A press that does not move is a click: it opens the menu.
  var pistaDrag = null;
  function clearPistaMarks() { $(".pista-ficha").removeClass("destino-antes destino-despues"); }
  $(document).on("pointerdown", "[data-pista-mover] .pista-menu>summary", function (event) {
    if (event.button !== 0) { return; }
    pistaDrag = { item: this.closest(".pista-ficha"), summary: this, x: event.clientX, y: event.clientY, moving: false,
                  pointer: event.pointerId, target: null, before: true };
  });
  document.addEventListener("pointermove", function (event) {
    var d = pistaDrag;
    if (!d || event.pointerId !== d.pointer) { return; }
    if (!d.moving) {
      if (Math.abs(event.clientX - d.x) + Math.abs(event.clientY - d.y) < 8) { return; }
      d.moving = true;
      d.ghost = d.item.querySelector(".avatar").cloneNode(true);
      d.ghost.classList.add("pista-arrastre");
      document.body.appendChild(d.ghost);
      d.item.classList.add("arrastrando");
      document.body.classList.add("arrastrando-pista");
    }
    event.preventDefault();
    d.ghost.style.left = event.clientX + "px";
    d.ghost.style.top = event.clientY + "px";
    var over = document.elementFromPoint(event.clientX, event.clientY);
    var target = over && over.closest(".pista-ficha");
    clearPistaMarks();
    d.target = null;
    if (target && target !== d.item && target.parentNode === d.item.parentNode) {
      var box = target.getBoundingClientRect();
      d.before = event.clientX < box.left + box.width / 2;
      target.classList.add(d.before ? "destino-antes" : "destino-despues");
      d.target = target;
    }
  }, { passive: false });
  function endPistaDrag(event, cancelled) {
    var d = pistaDrag;
    if (!d || (event && event.pointerId !== d.pointer)) { return; }
    pistaDrag = null;
    if (!d.moving) { return; } // a click: the summary opens its menu
    d.ghost.remove();
    d.item.classList.remove("arrastrando");
    document.body.classList.remove("arrastrando-pista");
    clearPistaMarks();
    // The click that follows a drag must not open the menu.
    var stop = function (e) { e.preventDefault(); e.stopPropagation(); d.summary.removeEventListener("click", stop, true); };
    d.summary.addEventListener("click", stop, true);
    setTimeout(function () { d.summary.removeEventListener("click", stop, true); }, 400);
    if (cancelled || !d.target) { return; }
    var before = d.target;
    if (!d.before) {
      before = d.target.nextElementSibling;
      if (before === d.item) { before = before.nextElementSibling; }
    }
    var url = d.item.closest("[data-pista-mover]").getAttribute("data-pista-mover");
    $.post(url, { accion: "mover", combatiente: d.item.getAttribute("data-combatiente"),
                  antes_de: before ? before.getAttribute("data-combatiente") : "" })
      .done(function (response) { applyResponse(response, $()); });
  }
  document.addEventListener("pointerup", function (event) { endPistaDrag(event, false); });
  document.addEventListener("pointercancel", function (event) { endPistaDrag(event, true); });
  // One menu open at a time; a press outside or Escape closes it.
  document.addEventListener("toggle", function (event) {
    var menu = event.target;
    if (menu.classList && menu.classList.contains("pista-menu") && menu.open) {
      $(".pista-menu[open]").not(menu).prop("open", false);
    }
  }, true);
  $(document).on("click", function (event) {
    if (!$(event.target).closest(".pista-menu").length) { $(".pista-menu[open]").prop("open", false); }
  });
  $(document).on("keydown", function (event) {
    if (event.key === "Escape") { $(".pista-menu[open]").prop("open", false); }
  });
  $(document).on("click", ".pista-pop a[href^='#']", function () { $(this).closest(".pista-menu").prop("open", false); });

  // ---- Pifia y crítico (turnos) ----
  // The master's two buttons are on the picture, inside the card's <summary>: pressed, they send their form (out of the
  // summary) without unfolding the card. A fresh flash (data-destello, its id) plays once on each screen: the card gets
  // .juega-pifia or .juega-critico for as long as it lasts; the ids already played are kept for the session.
  var FLASHES_KEY = "turnos:destellos";
  var FLASH_TIME = { pifia: 2700, critico: 2100 };
  // «Más información» of a fight card (combat_card.html): its weapons, attacks and abilities in a box over the fight,
  // the page behind blurred (turns.html, dialog#info-combate). Without the box (or without JavaScript), its own page.
  $(document).on("click", "a[data-info-combate]", function (event) {
    var dialog = document.getElementById("info-combate");
    if (!dialog || typeof dialog.showModal !== "function") { return; }
    event.preventDefault();
    var link = this;
    $.get(link.href).done(function (response) {
      $("#info-combate-cuerpo").replaceWith(response.html);
      if (!dialog.open) { dialog.showModal(); }
      $(dialog).find(".info-cerrar").trigger("focus");
    }).fail(function () { window.location.href = link.href; });
  });
  $(document).on("click", "[data-cerrar-info]", function () { document.getElementById("info-combate").close(); });
  $(document).on("click", "dialog#info-combate", function (event) {
    if (event.target === this) { this.close(); }  // a press on the blurred page behind closes it
  });

  // a[data-alternar="id"]: shows or hides the section with that id where it is, without loading the page again
  // («Fallecidos», beside «El grupo»). Its href does the same without JavaScript.
  $(document).on("click", "[data-alternar]", function (event) {
    var section = document.getElementById(this.getAttribute("data-alternar"));
    if (!section) { return; }
    event.preventDefault();
    section.hidden = !section.hidden;
    this.setAttribute("aria-expanded", String(!section.hidden));
    if (!section.hidden) { section.scrollIntoView({behavior: "smooth", block: "start"}); }
  });

  $(document).on("click", ".destello-boton", function (event) {
    event.preventDefault();
    event.stopPropagation();
    var form = document.getElementById(this.getAttribute("form"));
    if (form) { $(form).data("submitter", this).trigger("submit"); }
  });
  function playedFlashes() {
    try { return JSON.parse(window.sessionStorage.getItem(FLASHES_KEY) || "[]"); } catch (e) { return []; }
  }
  function playFlashes(root) {
    var played = playedFlashes(), changed = false;
    $(root).find("[data-destello]").each(function () {
      var id = this.getAttribute("data-destello"), kind = this.getAttribute("data-tipo");
      if (played.indexOf(id) >= 0) { return; }
      played.push(id);
      changed = true;
      var card = this.closest(".carta");
      if (!card) { return; }
      $(this).find("img").each(function () { var src = this.src; this.src = ""; this.src = src; }); // from its first frame
      card.classList.add("juega-" + kind);
      setTimeout(function () {
        var now = document.getElementById(card.id);
        if (now) { now.classList.remove("juega-" + kind); }
      }, FLASH_TIME[kind] || 2000);
    });
    if (changed) {
      try { window.sessionStorage.setItem(FLASHES_KEY, JSON.stringify(played.slice(-60))); } catch (e) { /* not kept */ }
    }
  }
  $(document).on("mesa:actualizado", function (event) { playFlashes(event.target); });
  playFlashes(document);

  // ---- Colores de bando (turnos) ----
  // A glow of colour behind each side, mixed where two meet (mesa.css .con-colores-bando), soft or intense
  // (.colores-intensos): each device keeps its choice and the colours, on <html>, which the refresh of #turnos does not
  // replace. Kept as { on, tone: "suave" | "intenso", colors }; a choice saved before tones were there is soft.
  var SIDE_COLORS_KEY = "turnos:colores";
  function sideColors() {
    try { return JSON.parse(window.localStorage.getItem(SIDE_COLORS_KEY) || "{}") || {}; } catch (e) { return {}; }
  }
  function keepSideColors(saved) {
    try { window.localStorage.setItem(SIDE_COLORS_KEY, JSON.stringify(saved)); } catch (e) { /* not kept */ }
  }
  function applySideColors() {
    var saved = sideColors(), root = document.documentElement, colors = saved.colors || {};
    var tone = saved.on ? (saved.tone === "intenso" ? "intenso" : "suave") : "";
    root.classList.toggle("con-colores-bando", !!tone);
    root.classList.toggle("colores-intensos", tone === "intenso");
    Object.keys(colors).forEach(function (key) {
      if (/^#[0-9a-f]{6}$/i.test(colors[key])) { root.style.setProperty("--color-" + key, colors[key]); }
    });
    $("[data-colores-tono]").each(function () {
      this.setAttribute("aria-pressed", String(this.getAttribute("data-colores-tono") === tone));
    });
    $("[data-color-bando]").each(function () {
      var key = this.getAttribute("data-color-bando");
      var value = colors[key] || window.getComputedStyle(root).getPropertyValue("--color-" + key).trim();
      if (/^#[0-9a-f]{6}$/i.test(value)) { this.value = value.toLowerCase(); }
    });
  }
  $(document).on("click", "[data-colores-tono]", function () {
    var saved = sideColors(), tone = this.getAttribute("data-colores-tono");
    saved.on = !!tone;
    if (tone) { saved.tone = tone; }
    keepSideColors(saved);
    applySideColors();
  });
  $(document).on("input change", "[data-color-bando]", function () {
    var saved = sideColors();
    saved.colors = saved.colors || {};
    saved.colors[this.getAttribute("data-color-bando")] = this.value;
    keepSideColors(saved);
    applySideColors();
  });
  $(document).on("mesa:actualizado", applySideColors);
  applySideColors();

  // ---- Refresco periódico (turnos) ----
  $("[data-refrescar]").each(function () {
    var $box = $(this);
    var url = $box.data("refrescar");
    var seconds = parseInt($box.data("cada"), 10) || 5;
    setInterval(function () {
      // Not while typing in a field (a pressed tile or button keeps the focus, and that must not stop it).
      if (document.hidden || $box.find("input:focus, select:focus, textarea:focus").length) { return; }
      // Nor while the master has a menu of the order strip open or drags a picture, nor while a flash plays; nor while
      // a card waits to send presses of its − and + or shows what just changed (cartas.js).
      if ($box.find(".pista-menu[open], .juega-pifia, .juega-critico, .golpe").length || pistaDrag ||
          document.body.classList.contains("cambio-pendiente")) { return; }
      $.get(url).done(function (data) {
        if (data.html === undefined) { return; }
        var $current = $("#" + $box.attr("id"));
        var $new = $(data.html);
        // Our CSS or JS changed while the page was open: the new HTML needs them, so load the page again.
        if ($new.attr("data-recursos") && $current.attr("data-recursos") &&
            $new.attr("data-recursos") !== $current.attr("data-recursos")) {
          window.location.reload();
          return;
        }
        var before = valuesOf($current);
        var putBack = keepOpen($current, $new);
        $current.replaceWith($new);
        putBack();
        highlightChanges($new, before);
        $new.trigger("mesa:actualizado");
        putBack(); // again, with the cards of each side packed: each side as far down as it was
        $box = $new;
      });
    }, seconds * 1000);
  });
  // ---- «Banco de gimmicks» in a unique skill's form ----
  // Choosing a gimmick of the bank ([data-banco-gimmicks]) fills the fields of its form ([data-campos-gimmick]): name,
  // the rule it breaks, what it does, its steps, its small print, how to run it at the table and how to beat it. The
  // bank's data is on the page once (#banco-gimmicks-datos, json_script). What was written is replaced only if the
  // master says so.
  $(document).on("change", "[data-banco-gimmicks]", function () {
    var select = this, key = select.value, source = document.getElementById("banco-gimmicks-datos");
    if (!key || !source) { return; }
    var entry = JSON.parse(source.textContent).filter(function (e) { return e.key === key; })[0];
    if (!entry) { return; }
    var $box = $(select).closest("[data-campos-gimmick]"), names = ["name", "rule", "description", "steps", "notes", "table", "counter"];
    var written = names.some(function (name) { return ($box.find("[name=" + name + "]").val() || "").trim(); });
    if (written && !window.confirm("¿Cambiar lo que hay escrito por «" + entry.name + "»?")) { select.value = ""; return; }
    names.forEach(function (name) { $box.find("[name=" + name + "]").val(entry[name] || "").trigger("input"); });
    select.value = "";
    $box.find("[name=name]").trigger("focus");
  });
  // ---- The weather in motion (base.html .clima; the switch in the strip's weather, [data-clima-movimiento]) ----
  // What moves (the GIFs of rain, snow…, the storm's flashes, the fog drifting) follows the system's «reduce motion»,
  // unless the reader chose otherwise in «Configuración» (User.motion, preferences.py): the page comes with
  // «clima-mov-si» (always moving) or «clima-mov-no» and «menos-movimiento» (nothing moves) on <html>. The switch
  // changes that choice on the account ([data-ajustes], views_settings.settings_quick); choosing what the system
  // already says goes back to the system. A choice once kept in this browser only is moved to the account.
  var OLD_MOTION_KEY = "clima:movimiento";
  var systemStill = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  var rootClasses = document.documentElement.classList;
  var motionChoice = rootClasses.contains("clima-mov-si") ? "si" : (rootClasses.contains("clima-mov-no") ? "no" : null);
  function weatherMoves() {
    return motionChoice === "si" || (motionChoice !== "no" && !(systemStill && systemStill.matches));
  }
  function applyMotion() {
    rootClasses.toggle("clima-mov-si", motionChoice === "si");
    rootClasses.toggle("clima-mov-no", motionChoice === "no");
    rootClasses.toggle("menos-movimiento", motionChoice === "no");
    $("[data-clima-movimiento]").attr("aria-pressed", weatherMoves() ? "true" : "false");
  }
  function keepMotion() {
    var url = $("[data-clima-movimiento]").first().data("ajustes");
    if (url) { $.post(url, { ajuste: "movimiento", valor: motionChoice || "" }); }
  }
  (function moveOldChoice() {
    var old = null;
    try { old = window.localStorage.getItem(OLD_MOTION_KEY); window.localStorage.removeItem(OLD_MOTION_KEY); } catch (e) { /* none */ }
    if ((old === "si" || old === "no") && motionChoice === null) { motionChoice = old; keepMotion(); }
  })();
  applyMotion();
  $(document).on("mesa:actualizado", applyMotion);
  $(document).on("click", "[data-clima-movimiento]", function () {
    var moves = !weatherMoves(), systemMoves = !(systemStill && systemStill.matches);
    motionChoice = moves === systemMoves ? null : (moves ? "si" : "no");
    applyMotion();
    keepMotion();
  });
})(jQuery);
