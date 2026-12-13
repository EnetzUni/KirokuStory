/* Kiroku Story · los creadores y editores (editores.css): numbers with − and +, texts that grow as they are written,
   what is not saved yet (and Ctrl + S to save it), rows to add several at once, a search over a list of cards, the
   live previews of a campaign and of a character, the characteristics of the creator and the bestiary of a fight.
   Without JavaScript every form is the same and works: this only makes it quicker to fill and easier to read. */
(function ($) {
  "use strict";

  function fold(text) {
    return String(text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/\s+/g, " ").trim();
  }
  function signed(n) { return n >= 0 ? "+" + n : "−" + Math.abs(n); }
  function modifier(score) { return Math.floor((score - 10) / 2); }
  function flash(el) {
    if (!el) { return; }
    el.classList.remove("cambio-vivo");
    void el.offsetWidth; // restart the animation
    el.classList.add("cambio-vivo");
  }

  // ---- Numbers with − and + ----
  // Every input[type=number] of a form[data-editor] or a [data-numeros] gets a − and a + (within its min and max, by its
  // step). Typing still works; the buttons are not in the tab order, the arrow keys already do the same.
  function stepper(input) {
    if (input.closest(".num") || input.hasAttribute("data-sin-botones")) { return; }
    var $input = $(input);
    var label = input.getAttribute("aria-label") || $("label[for='" + input.id + "']").first().text().trim() || "";
    var $box = $("<span class='num'></span>");
    var $less = $("<button type='button' tabindex='-1' data-paso='-1'>−</button>").attr("aria-label", ("− " + label).trim());
    var $more = $("<button type='button' tabindex='-1' data-paso='1'>+</button>").attr("aria-label", ("+ " + label).trim());
    $input.before($box);
    $box.append($less, input, $more);
    limits(input);
  }
  function limits(input) {
    var value = parseFloat(input.value), min = parseFloat(input.min), max = parseFloat(input.max);
    var $box = $(input).closest(".num");
    $box.find("[data-paso='-1']").prop("disabled", !isNaN(min) && !isNaN(value) && value <= min);
    $box.find("[data-paso='1']").prop("disabled", !isNaN(max) && !isNaN(value) && value >= max);
  }
  function step(input, direction, big) {
    var by = parseFloat(input.step) || 1;
    if (big) { by *= 10; }
    var value = parseFloat(input.value);
    if (isNaN(value)) { value = parseFloat(input.placeholder) || parseFloat(input.min) || 0; value -= direction * by; }
    value += direction * by;
    var min = parseFloat(input.min), max = parseFloat(input.max);
    if (!isNaN(min)) { value = Math.max(min, value); }
    if (!isNaN(max)) { value = Math.min(max, value); }
    input.value = Math.round(value * 1000) / 1000;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    limits(input);
  }
  // Shift and the button: ten at a time (hit points of a boss).
  $(document).on("click", ".num button[data-paso]", function (event) {
    step($(this).siblings("input")[0], parseInt(this.getAttribute("data-paso"), 10), event.shiftKey);
  });
  $(document).on("input", ".num input", function () { limits(this); });
  function steppers(root) {
    $(root).find("form[data-editor] input[type=number], [data-numeros] input[type=number]").each(function () { stepper(this); });
  }

  // ---- Texts that grow as they are written ----
  function grow(area) {
    if (area.hasAttribute("data-fijo")) { return; }
    area.style.height = "auto";
    var styles = window.getComputedStyle(area);
    var border = parseFloat(styles.borderTopWidth) + parseFloat(styles.borderBottomWidth);
    area.style.height = Math.min(Math.max(area.scrollHeight + border, 0), Math.round(window.innerHeight * 0.75)) + "px";
  }
  $(document).on("input", "form[data-editor] textarea", function () { grow(this); });
  function growAll(root) {
    $(root).find("form[data-editor] textarea").each(function () { if (this.offsetParent !== null) { grow(this); } });
  }
  // A text inside a fold that opens.
  document.addEventListener("toggle", function (event) {
    if (event.target.tagName === "DETAILS") { $(event.target).find("form[data-editor] textarea, textarea").filter(function () {
      return $(this).closest("form[data-editor]").length; }).each(function () { grow(this); }); }
  }, true);

  // ---- What is not saved yet ----
  // A form[data-editor] says at its foot ([data-estado-cambios]) when something changed, asks before leaving the page
  // with it unsaved, and saves with Ctrl + S (or ⌘ + S): its button [data-guardar].
  $("form[data-editor]").each(function () {
    var form = this, $form = $(form), dirty = false, sending = false;
    var $status = $form.find("[data-estado-cambios]");
    var saved = $status.text();
    $form.on("input change", function (event) {
      if ($(event.target).is("[data-no-cuenta]") || $(event.target).closest("[data-no-cuenta]").length) { return; }
      if (!dirty) {
        dirty = true;
        $status.addClass("sucio").text($status.data("sin-guardar") || saved);
      }
    });
    $form.on("submit", function () { sending = true; });
    // Buttons of the form that live outside it (the guide's steps, form="…") send it too.
    $(document).on("click", "[form='" + form.id + "']", function () { sending = true; });
    $(window).on("beforeunload", function (event) {
      if (dirty && !sending) { event.preventDefault(); event.originalEvent.returnValue = ""; return ""; }
    });
    $(document).on("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && (event.key === "s" || event.key === "S")) {
        var button = $form.find("[data-guardar]")[0];
        if (!button || button.disabled) { return; }
        event.preventDefault();
        sending = true;
        if (form.requestSubmit) { form.requestSubmit(button); } else { button.click(); }
      }
    });
  });

  // ---- One role or none: a person is the master or a player, not both ----
  $(document).on("change", ".rol-mesa input", function () {
    if (this.checked) { $(this).closest(".rol-mesa").find("input").not(this).prop("checked", false); }
  });

  // ---- A search over a list of cards ----
  // input[data-filtrar-en="#list"] hides, as it is typed, the items ([data-buscar], or their text) without every word.
  // Its [data-sin-resultados] (an id) shows when nothing is left; a group ([data-grupo-filtro]) left empty hides.
  function filterCards(input) {
    var words = fold(input.value).split(" ").filter(Boolean), shown = 0;
    var $box = $(input.getAttribute("data-filtrar-en"));
    $box.find("[data-buscar]").each(function () {
      var text = fold(this.getAttribute("data-buscar") || this.textContent);
      var hit = words.every(function (word) { return text.indexOf(word) >= 0; });
      this.hidden = !hit;
      if (hit) { shown += 1; }
    });
    $box.find("[data-grupo-filtro]").each(function () {
      var hits = $(this).find("[data-buscar]").filter(function () { return !this.hidden; }).length;
      this.hidden = words.length > 0 && !hits;
      // A folded group opens while the search finds something in it.
      if (this.tagName === "DETAILS" && words.length && hits) { this.open = true; }
    });
    var none = document.getElementById(input.getAttribute("data-sin-resultados") || "");
    if (none) { none.hidden = !words.length || shown > 0; }
  }
  $(document).on("input", "input[data-filtrar-en]", function () { filterCards(this); });
  $(document).on("keydown", "input[data-filtrar-en]", function (event) { if (event.key === "Enter") { event.preventDefault(); } });

  // ---- Rows to add several at once ([data-filas-nuevas]: the assistant's places, factions, NPCs, plots…) ----
  // The empty rows after the first wait hidden; «Añadir otra» shows the next one, and when none is left it makes one
  // from its <template> (the formset's empty form), counting it in TOTAL_FORMS.
  function rowIsEmpty(row) {
    if ($(row).find(".errorlist").length) { return false; }
    var empty = true;
    $(row).find("input[type=text], input:not([type]), textarea").each(function () { if ($.trim(this.value)) { empty = false; } });
    return empty;
  }
  $("[data-filas-nuevas]").each(function () {
    var $box = $(this), $rows = $box.find(".fila-nueva");
    var $total = $box.find("input[name$='-TOTAL_FORMS']");
    var template = $box.find("template[data-fila-plantilla]")[0];
    var $add = $box.find("[data-otra-fila]").prop("hidden", false);
    $rows.each(function (i) { if (i > 0 && rowIsEmpty(this)) { $(this).addClass("vacia-oculta"); } });
    $add.on("click", function () {
      var $next = $box.find(".fila-nueva.vacia-oculta").first();
      if (!$next.length && template && $total.length) {
        var index = parseInt($total.val(), 10) || 0;
        $next = $($.parseHTML(template.innerHTML.replace(/__prefix__/g, index).replace(/__num__/g, index + 1), document, false));
        $next.insertBefore($add.closest("[data-otra-fila-sitio]").length ? $add.closest("[data-otra-fila-sitio]") : $add);
        $total.val(index + 1);
        steppers($next.parent());
      }
      $next.removeClass("vacia-oculta");
      $next.find("input[type=text], input:not([type])").first().trigger("focus");
    });
  });

  // ---- The guide of steps: on a narrow screen it scrolls sideways; the step being written stays in sight ----
  $(".guia [aria-current='step']").each(function () {
    var list = $(this).closest("ol")[0];
    if (list && list.scrollWidth > list.clientWidth) { list.scrollLeft = this.parentNode.offsetLeft - 16; }
  });

  // ---- The campaign as it will look (the assistant's first tab) ----
  $("[data-vista-campana]").each(function () {
    var $view = $(this), $form = $view.closest("form");
    function text(name) { return $.trim($form.find("[name='" + name + "']").val() || ""); }
    function chosen(name) { return $.trim($form.find("[name='" + name + "']:checked").closest("label").find("[data-nombre-opcion]").text() ||
                                      $form.find("[name='" + name + "']:checked").closest("label").text()); }
    function show() {
      var name = text("name");
      $view.find("[data-vivo='nombre']").text(name || $view.find("[data-vivo='nombre']").data("vacio")).toggleClass("vacio", !name);
      var premise = text("description");
      $view.find("[data-vivo='premisa']").text(premise.length > 220 ? premise.slice(0, 217) + "…" : premise)
        .prop("hidden", !premise);
      $view.find("[data-vivo='reglamento']").text(chosen("ruleset"));
      $view.find("[data-vivo='estado']").text(chosen("status"));
    }
    $form.on("input change", show);
    show();
  });

  // ---- Lineages: a race that has them shows them under the races (mesa.js); the page goes down to them ----
  $(document).on("change", "input[data-raza]", function () {
    window.setTimeout(function () {
      var group = $(".linaje-grupo").filter(function () { return !this.hidden; })[0];
      if (group) {
        var still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        group.scrollIntoView({ block: "nearest", behavior: still ? "auto" : "smooth" });
      }
    }, 30);
  });

  // ---- The character as it will look (the creator) ----
  // The card beside the steps ([data-vista-personaje]) follows what is chosen in this step: the race, the class, the
  // characteristics (and the hit points and AC that come from them), the name and the portrait. The rest, the server.
  var $hero = $("[data-vista-personaje]");
  function heroSet(key, value) {
    var el = $hero.find("[data-vivo='" + key + "']")[0];
    if (!el || el.textContent === String(value)) { return; }
    el.textContent = value;
    flash(el);
  }
  if ($hero.length) {
    var $creator = $("#creador");
    var hitDie = parseInt($hero.data("dado"), 10) || 0, npcHp = $hero.data("vida-pnj") !== undefined;
    $creator.on("change", "input[name=race]", function () {
      var name = $(this).closest("label").find("strong").first().text();
      heroSet("raza", name);
      heroSet("linaje", "");
    });
    $creator.on("change", "input[name=subrace]", function () {
      heroSet("linaje", " (" + $(this).closest("label").find("strong").first().text() + ")");
    });
    $creator.on("change", "input[name=char_class]", function () {
      var $label = $(this).closest("label");
      heroSet("clase", $label.find("strong").first().clone().children().remove().end().text().trim());
      hitDie = parseInt($label.data("dado"), 10) || 0;
      if (!npcHp) { heroVida(); }
    });
    // A subclass, and the names written for «Otra…» while they are typed.
    $creator.on("change", "input[name=subclass]", function () {
      heroSet("subclase", this.value ? " (" + $(this).closest("label").find("strong").first().text() + ")" : "");
    });
    $creator.on("input", "input[name=race_name]", function () { heroSet("raza", $.trim(this.value) || "Otra raza"); });
    $creator.on("input", "input[name=subrace_name]", function () { heroSet("linaje", " (" + ($.trim(this.value) || "Otro linaje") + ")"); });
    $creator.on("input", "input[name=class_name]", function () { heroSet("clase", $.trim(this.value) || "Otra clase"); });
    $creator.on("input", "input[name=subclass_name]", function () { heroSet("subclase", " (" + ($.trim(this.value) || "Otra subclase") + ")"); });
    $creator.on("input", "input[name=name]", function () {
      var name = $.trim(this.value);
      heroSet("nombre", name || $hero.find("[data-vivo='nombre']").data("vacio"));
      $hero.find("[data-vivo='nombre']").toggleClass("vacio", !name);
      if (!$hero.find(".carta-viva-retrato img").length) { $hero.find("[data-vivo='inicial']").text(name ? name.charAt(0).toUpperCase() : "?"); }
    });
    $creator.on("imagen:previa", "[data-selector-imagen]", function (event) {
      var detail = event.originalEvent && event.originalEvent.detail, $tile = $hero.find(".carta-viva-retrato");
      var $img = $tile.find("img");
      if (!detail || !detail.src) { $img.remove(); return; }
      if (!$img.length) { $img = $("<img alt='' referrerpolicy='no-referrer'>").appendTo($tile); }
      $img.attr("src", detail.src);
    });
    function heroNumbers() {
      if (this.name === "level") { heroSet("nivel", this.value || "1"); }
      if (this.name === "hp" && this.value) { heroSet("vida", this.value); }
      if (this.name === "ac" && this.value) { heroSet("ca", this.value); }
    }
    $creator.on("input change", "input[name=level], input[name=hp], input[name=ac]", heroNumbers);
    // The NPC's numbers as the step starts them (its tier's typical ones), on the card from the start.
    $creator.find("input[name=level], input[name=hp], input[name=ac]").each(heroNumbers);
  }
  function heroVida() {
    var con = parseInt($("#creador [name=constitution]").val() || $hero.find("[data-stat='constitution'] b").text(), 10);
    if (hitDie && !isNaN(con)) { heroSet("vida", Math.max(1, hitDie + modifier(con))); }
  }

  // ---- Characteristics (the creator's third step) ----
  // The method chosen shows its help ([data-metodo] on the box); each block shows its modifier and, in a point buy,
  // what it costs; the bar says the points left; the standard array crosses out the values used.
  var POINT_COST = { 8: 0, 9: 1, 10: 2, 11: 3, 12: 4, 13: 5, 14: 7, 15: 9 };
  $("[data-reparto-caja]").each(function () {
    var $box = $(this), total = parseInt($box.data("total"), 10) || 27;
    var standard = String($box.data("estandar") || "15,14,13,12,10,8").split(",").map(Number);
    // The method chosen; a box without a choice (the sheet's editor) keeps the one it says.
    function method() { return $box.find("input[name=method]:checked").val() || $box.attr("data-metodo") || "puntos"; }
    function update() {
      var how = method(), spent = 0, values = [];
      $box.attr("data-metodo", how);
      $box.find(".stat-bloque").each(function () {
        var input = $(this).find("input[type=number]")[0], value = parseInt(input.value, 10);
        values.push(value);
        var mod = isNaN(value) ? 0 : modifier(value);
        $(this).find("[data-mod]").text(signed(mod)).toggleClass("alto", mod >= 2).toggleClass("bajo", mod < 0);
        var cost = POINT_COST[value];
        if (how === "puntos") {
          if (cost !== undefined) { spent += cost; }
          $(this).find("[data-coste]").text(cost === undefined ? $box.data("fuera") : $box.data("coste").replace("%s", cost));
        }
        $hero.find("[data-stat='" + input.name + "'] b").text(isNaN(value) ? "—" : value);
        $hero.find("[data-stat='" + input.name + "'] span").text(signed(mod));
        if (how === "puntos") { input.min = 8; input.max = 15; } else if (how === "estandar") { input.min = 8; input.max = 15; }
        else { input.min = $box.data("min") || 1; input.max = $box.data("max") || 30; }
        limits(input);
      });
      var left = total - spent;
      $box.find("[data-puntos]").text(left);
      $box.find(".puntos-barra").toggleClass("pasado", left < 0)
        .find(".barra>span").css("width", Math.max(0, Math.min(100, spent * 100 / total)) + "%");
      // The standard array: each value used once.
      var pool = values.slice();
      $box.find(".valores-estandar span[data-valor-estandar]").each(function () {
        var v = parseInt(this.getAttribute("data-valor-estandar"), 10), at = pool.indexOf(v);
        $(this).toggleClass("usado", at >= 0);
        if (at >= 0) { pool[at] = null; }
      });
      if ($hero.length) { heroVida(); }
    }
    $box.on("input change", update);
    // «Repartir»: the standard array in the order of the class's main characteristic first, or as typed.
    $box.on("click", "[data-poner-estandar]", function () {
      var order = String($(this).data("orden") || "").split(",").filter(Boolean);
      var $inputs = $box.find(".stat-bloque input[type=number]");
      var names = order.length ? order : $inputs.map(function () { return this.name; }).get();
      names.forEach(function (name, i) { $inputs.filter("[name='" + name + "']").val(standard[i]); });
      $inputs.each(function () { this.dispatchEvent(new Event("input", { bubbles: true })); });
    });
    $box.on("click", "[data-poner-valores]", function () {
      var values = $(this).data("poner-valores") || {};
      $box.find(".stat-bloque input[type=number]").each(function () {
        if (values[this.name] !== undefined) { this.value = values[this.name]; }
        this.dispatchEvent(new Event("input", { bubbles: true }));
      });
    });
    update();
  });

  // ---- A lineage or a subclass: only those of the race or class chosen (select[data-segun], in <optgroup>s) ----
  function narrow(select) {
    var by = select.form && select.form.elements[select.getAttribute("data-segun")];
    if (!by || !by.options) { return; }
    var chosen = by.value ? by.options[by.selectedIndex].text : "", any = false;
    $(select).find("optgroup").each(function () {
      var mine = this.label === chosen;
      this.hidden = !mine;
      this.disabled = !mine;
      if (mine) { any = true; }
    });
    var option = select.options[select.selectedIndex];
    if (option && option.parentNode.tagName === "OPTGROUP" && option.parentNode.hidden) { select.value = ""; }
    // Without lineages (or subclasses) to choose, the field says so instead of offering an empty list.
    var $box = $(select).closest("[data-segun-caja]");
    $box.toggleClass("sin-opciones", !any);
    select.disabled = !any;
  }
  $("select[data-segun]").each(function () {
    var select = this, by = select.form && select.form.elements[select.getAttribute("data-segun")];
    if (by) { $(by).on("change", function () { narrow(select); }); }
    narrow(select);
  });

  // ---- The sheet's editor (character_edit.html) ----
  // Its header follows the form: name, portrait, race, class, level, life and AP with their bars, the AC and the
  // marks of the sheet. The index beside the parts shows where one is and which parts have errors.
  var $head = $("[data-cabeza-ficha]");
  if ($head.length) {
    var $sheet = $("#editor-ficha");
    var field = function (name) { return $sheet.find("[name='" + name + "']"); };
    var number = function (name) { var n = parseInt(field(name).val(), 10); return isNaN(n) ? null : n; };
    var chosenText = function (name) {
      var select = field(name)[0];
      return select && select.value && !select.disabled ? select.options[select.selectedIndex].text : "";
    };
    var headSet = function (key, value) {
      var el = $head.find("[data-vivo='" + key + "']")[0];
      if (!el || el.textContent === String(value)) { return; }
      el.textContent = value;
      flash(el);
    };
    var bar = function (key, part, whole) {
      $head.find("[data-barra='" + key + "']").css("width", (whole > 0 ? Math.max(0, Math.min(100, Math.round(100 * (part || 0) / whole))) : 0) + "%");
    };
    var maxAp = function () {
      var armor = $.trim(field("armor_name").val() || "") ? number("armor_ap") : (field("worn_ap").length ? number("worn_ap") : parseInt($head.data("ap-armadura"), 10));
      return Math.max(0, (armor || 0) + (number("ap_bonus") || 0));
    };
    var showHead = function () {
      var name = $.trim(field("name").val() || "");
      headSet("nombre", name || $head.find("[data-vivo='nombre']").data("vacio"));
      $head.find("[data-vivo='inicial']").text(name ? name.charAt(0).toUpperCase() : "?");
      var newRace = $.trim(field("new_race").val() || ""), newClass = $.trim(field("new_class").val() || "");
      var lineage = newRace ? "" : chosenText("subrace"), subclass = newClass ? "" : chosenText("subclass");
      headSet("raza", newRace || chosenText("race") || "—");
      headSet("linaje", lineage ? " (" + lineage + ")" : "");
      headSet("clase", newClass || chosenText("char_class") || "—");
      headSet("subclase", subclass ? " (" + subclass + ")" : "");
      headSet("nivel", field("level").val() || "1");
      var hp = number("hp"), life = number("temp_hp"), top = maxAp(), ap = number("temp_ap");
      headSet("vida", (life === null ? "–" : life) + "/" + (hp === null ? "–" : hp));
      bar("vida", life, hp);
      headSet("ap", (ap === null ? "–" : ap) + "/" + top);
      bar("ap", ap, top);
      headSet("ca", field("ac").val() || "–");
      $head.find("[data-marca]").each(function () {
        var $input = field(this.getAttribute("data-marca")), on;
        if (!$input.length) { return; }
        if ($input.is(":checkbox")) { on = $input.prop("checked"); }
        else {
          var value = $input.filter(":checked").val() || $input.filter("select").val() || "";
          on = this.hasAttribute("data-si") ? value === this.getAttribute("data-si") : !!value;
        }
        this.hidden = !on;
      });
    };
    $sheet.on("input change", showHead);
    $sheet.on("imagen:previa", "[data-selector-imagen]", function (event) {
      if (!$(this).find("[name=portrait]").length) { return; }
      var detail = event.originalEvent && event.originalEvent.detail, $tile = $head.find("[data-vivo='retrato']");
      var $img = $tile.find("img");
      if (!detail || !detail.src) { $img.remove(); $tile.find("[data-vivo='inicial']").prop("hidden", false); return; }
      if (!$img.length) { $img = $("<img alt='' referrerpolicy='no-referrer'>").prependTo($tile); }
      $img.attr("src", detail.src).attr("style", "");
      $tile.find("[data-vivo='inicial']").prop("hidden", true);
    });
    // «Curar del todo», «AP a tope»: the current value up to its maximum.
    $sheet.on("click", "[data-a-tope]", function () {
      var target = field(this.getAttribute("data-a-tope"))[0], from = this.getAttribute("data-de");
      var top = from === "ap-max" ? maxAp() : number(from);
      if (!target || top === null) { return; }
      target.value = top;
      target.dispatchEvent(new Event("input", { bubbles: true }));
      target.dispatchEvent(new Event("change", { bubbles: true }));
      limits(target);
      flash(target.closest(".num") || target);
    });
    showHead();

    // The index: the part in sight is marked; a part with errors carries a dot, and the page opens on the first one.
    var $links = $(".indice-ficha a[data-parte]");
    $links.each(function () {
      var part = document.getElementById("parte-" + this.getAttribute("data-parte"));
      if (!part) { this.hidden = true; return; }
      if ($(part).find(".errorlist").length) {
        $(this).addClass("con-error");
        $(part).find("details").filter(function () { return $(this).find(".errorlist").length; }).prop("open", true);
      }
    });
    var firstError = $sheet.find(".errorlist").first().closest(".parte-ficha")[0];
    if (firstError && firstError.scrollIntoView) { firstError.scrollIntoView({ block: "start" }); }
    if ("IntersectionObserver" in window) {
      var seen = {};
      var observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) { seen[entry.target.id] = entry.isIntersecting ? entry.intersectionRatio : 0; });
        var best = null;
        $(".parte-ficha").each(function () { if (seen[this.id] > 0 && best === null) { best = this.id; } });
        if (best) {
          $links.removeAttr("aria-current").filter("[href='#" + best + "']").attr("aria-current", "true");
        }
      }, { rootMargin: "-80px 0px -45% 0px", threshold: [0, 0.01, 0.25] });
      $(".parte-ficha").each(function () { observer.observe(this); });
    }
  }

  // ---- The world's page editor (world_edit.html), on top of what mesa.js gives it (preview, links, unsaved) ----
  // Ctrl + S saves; the texts grow as they are written and count their words; an empty page offers the questions its
  // kind usually answers; and what is written is kept in this browser until it is saved, to get it back.
  $("form[data-editor-pagina]").each(function () {
    var form = this, $form = $(this);
    var $body = $form.find("textarea[name=body]"), $secret = $form.find("textarea[name=secret]");
    $(document).on("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && (event.key === "s" || event.key === "S")) {
        var button = $form.find("[data-guardar]")[0];
        if (!button) { return; }
        event.preventDefault();
        if (form.requestSubmit) { form.requestSubmit(button); } else { button.click(); }
      }
    });
    $form.find("textarea").each(function () { grow(this); }).on("input", function () { grow(this); });

    // Words of each text (what a link shows counts, not its brackets).
    function words(text) {
      var plain = $.trim(String(text || "").replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, function (all, name, shown) { return shown || name; }));
      return plain ? plain.split(/\s+/).length : 0;
    }
    $form.find("[data-campo-wiki] textarea").each(function () {
      var area = this, $count = $("<span class='contador-palabras'></span>").insertAfter(area);
      function show() {
        var n = words(area.value);
        $count.text(n === 1 ? $form.data("palabra") : String($form.data("palabras")).replace("%s", n));
      }
      $(area).on("input", show);
      show();
    });

    // A start for an empty page, by its kind.
    var outlines = {};
    try { outlines = JSON.parse($("#guiones-pagina").text() || "{}"); } catch (e) { outlines = {}; }
    var $start = $form.find("[data-plantillas]");
    function kind() {
      var $radios = $form.find("input[type=radio][name=category]");
      return $radios.length ? ($radios.filter(":checked").val() || "") : ($form.find("[name=category]").val() || "");
    }
    function showStart() {
      var outline = outlines[kind()];
      var empty = !$.trim($body.val() || "") && !$.trim($secret.val() || "");
      $start.prop("hidden", !outline || !empty);
      if (outline) {
        $start.find("[data-guion-vista]").text(outline.body.split(/\n\n/).map(function (line) { return $.trim(line).replace(/:$/, ""); }).join(" · "));
      }
    }
    $form.on("input change", showStart);
    showStart();
    $start.on("click", "[data-poner-guion]", function () {
      var outline = outlines[kind()];
      if (!outline) { return; }
      if (!$.trim($body.val() || "")) { $body.val(outline.body); }
      if ($secret.length && !$.trim($secret.val() || "") && outline.secret) { $secret.val(outline.secret); }
      $body.add($secret).each(function () { this.dispatchEvent(new Event("input", { bubbles: true })); });
      var at = $body.val().indexOf(":") + 2;
      $body[0].focus();
      $body[0].setSelectionRange(at, at);
    });

    // The draft: kept in this browser while it is written, forgotten when it is sent.
    var key = "kiroku:borrador:" + ($form.attr("data-borrador") || window.location.pathname);
    var names = ["title", "body", "secret", "summary"];
    function current() {
      var values = {};
      names.forEach(function (name) { values[name] = $form.find("[name=" + name + "]").val() || ""; });
      return values;
    }
    function differs(values, from) { return names.some(function (name) { return (values[name] || "") !== (from[name] || ""); }); }
    var initial = current(), timer = null;
    function store() {
      try {
        var values = current();
        if (!differs(values, initial)) { window.localStorage.removeItem(key); return; }
        values.t = Date.now();
        window.localStorage.setItem(key, JSON.stringify(values));
      } catch (e) { /* no storage: nothing kept */ }
    }
    $form.on("input change", function (event) {
      if ($(event.target).closest("[data-buscador-enlace]").length) { return; }
      window.clearTimeout(timer);
      timer = window.setTimeout(store, 700);
    });
    $form.on("submit", function () {
      window.clearTimeout(timer);
      try { window.localStorage.removeItem(key); } catch (e) { /* nothing */ }
    });
    var saved = null;
    try { saved = JSON.parse(window.localStorage.getItem(key) || "null"); } catch (e) { saved = null; }
    var MONTH = 30 * 24 * 3600 * 1000;
    if (saved && (!saved.t || Date.now() - saved.t > MONTH)) {
      try { window.localStorage.removeItem(key); } catch (e) { /* nothing */ }
      saved = null;
    }
    var $notice = $form.find("[data-borrador-aviso]");
    if (saved && differs(saved, initial)) {
      var when = new Date(saved.t);
      var whenText = when.toLocaleString ? when.toLocaleString(document.documentElement.lang || undefined, { dateStyle: "short", timeStyle: "short" }) : String(when);
      var $text = $notice.find("[data-borrador-texto]");
      $text.text(String($text.data("plantilla")).replace("%s", whenText));
      $notice.prop("hidden", false);
    }
    $notice.on("click", "[data-borrador-recuperar]", function () {
      names.forEach(function (name) {
        var field = $form.find("[name=" + name + "]")[0];
        if (field && saved[name] !== undefined) {
          field.value = saved[name];
          field.dispatchEvent(new Event("input", { bubbles: true }));
        }
      });
      $notice.prop("hidden", true);
    });
    $notice.on("click", "[data-borrador-descartar]", function () {
      try { window.localStorage.removeItem(key); } catch (e) { /* nothing */ }
      $notice.prop("hidden", true);
    });
  });

  // ---- The bestiary of a fight (partials/turns_list.html) ----
  // Which side the fighters added go to, chosen once on top of the cards ([data-bando-bestiario]) and kept while the
  // fight refreshes; each card's form takes it along when it is sent.
  var bestiarySide = "";
  $(document).on("change", "[data-bando-bestiario] input", function () { bestiarySide = this.value; });
  $(document).on("mesa:enviar", "form[data-con-bando]", function () {
    var $field = $(this).find("input[name=bando]");
    if ($field.length) { $field.val(bestiarySide); }
  });
  function restoreSide(root) {
    $(root).find("[data-bando-bestiario] input").each(function () { this.checked = this.value === bestiarySide; });
  }
  // A card just added flashes, so it is seen to have gone in.
  $(document).on("click", ".bestia button[name]", function () { $(this).closest(".bestia").addClass("recien"); });
  // Enter in a card's «how many» adds that one (not the first card of the form).
  $(document).on("keydown", ".bestia input[type=number]", function (event) {
    if (event.key !== "Enter") { return; }
    event.preventDefault();
    $(this).closest(".bestia").find("button[name]").first().trigger("click");
  });

  // A long list in a scroll box opens showing the choice already made, not its top.
  function showChosen(root) {
    $(root).find(".caja-elecciones").each(function () {
      var chosen = $(this).find("input:checked").first().closest(".eleccion")[0];
      if (chosen && this.scrollHeight > this.clientHeight) {
        this.scrollTop += chosen.getBoundingClientRect().top - this.getBoundingClientRect().top - this.clientHeight / 3;
      }
    });
  }

  // ---- Start, and again when a part of the page is replaced (the fight refreshes every few seconds) ----
  steppers(document);
  growAll(document);
  showChosen(document);
  $(document).on("mesa:actualizado", function (event) {
    steppers(event.target);
    restoreSide(event.target);
    $(event.target).find("input[data-filtrar-en]").each(function () { if (this.value) { filterCards(this); } });
  });
  $(window).on("load", function () { growAll(document); });
})(jQuery);
