/* Kiroku Almacén · el selector de imágenes (almacen/widgets.py, SelectorImagen).
   Elegir, arrastrar o pegar un archivo lo sube TAL CUAL a /almacen/subir/: sin redimensionar, sin
   comprimir y sin pasar por un <canvas>; se envía el File original. Al terminar, su URL queda en el
   campo <input type="url"> del formulario, que es lo único que se guarda.
   La vista previa local (URL.createObjectURL) solo se ve aquí: esa URL «blob:» nunca va al servidor.
   Sin jQuery, para que sirva también en el admin. Los cambios se avisan con eventos que suben por el DOM:
     imagen:previa   {src}  lo que hay que enseñar ya (el archivo local mientras sube, o la imagen guardada)
     imagen:cambiada {url}  la URL nueva del campo ("" si se ha quitado)
   Con data-encuadre ("personaje", "objeto" o "perfil"), al poner una imagen se abre el encuadre: qué parte se ve y con
   qué zoom. Se guarda al final de la URL («#encuadre=x,y,zoom», almacen/encuadre.py) y lo aplica el CSS: el
   archivo original no se recorta nunca. */
(function () {
  "use strict";

  document.documentElement.classList.add("selector-js");

  var TIPOS = ["image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"];
  var script = document.currentScript;
  var NO_DISPONIBLE = script ? script.src.replace(/imagenes\.js(\?.*)?$/, "no-disponible.svg") : "";

  function selectorDe(el) { return el && el.closest ? el.closest("[data-selector-imagen]") : null; }
  function campo(sel) { return sel.querySelector("[data-selector-url]"); }
  function mb(bytes) { return Math.round(bytes / 1048576 * 10) / 10; }

  function csrfToken(sel) {
    var form = sel.closest("form");
    var input = (form && form.querySelector("[name=csrfmiddlewaretoken]")) || document.querySelector("[name=csrfmiddlewaretoken]");
    if (input) { return input.value; }
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  function avisar(sel, nombre, detalle) {
    sel.dispatchEvent(new CustomEvent(nombre, { bubbles: true, detail: detalle }));
  }

  function error(sel, mensaje) {
    var p = sel.querySelector("[data-selector-error]");
    p.textContent = mensaje || "";
    p.hidden = !mensaje;
  }

  // Enseña `src` en la vista del selector (si tiene) y avisa a la página (mapa, ficha, editor...).
  function mostrar(sel, src) {
    var vista = sel.querySelector("[data-selector-vista]");
    if (vista) {
      var img = vista.querySelector("img");
      if (!src) {
        if (img) { img.remove(); }
      } else {
        if (!img) {
          img = document.createElement("img");
          img.alt = "";
          img.referrerPolicy = "no-referrer";
          vista.appendChild(img);
        }
        img.src = src;
        if (sel.hasAttribute("data-encuadre")) { aplicarEncuadre(img, leerEncuadre(src)); }
      }
    }
    avisar(sel, "imagen:previa", { src: src });
  }

  function enviar(sel) {
    var form = sel.closest("form");
    if (!form) { return; }
    var boton = form.querySelector("button[type=submit], button:not([type]), input[type=submit]");
    if (form.requestSubmit) { form.requestSubmit(boton || undefined); } else { form.submit(); }
  }

  // El valor definitivo del campo: la URL guardada, la de un enlace, o "" al quitarla.
  function fijar(sel, url) {
    var input = campo(sel);
    input.value = url;
    sel.setAttribute("data-valor", url);
    mostrar(sel, url);
    var quitar = sel.querySelector("[data-selector-quitar]");
    if (quitar) { quitar.hidden = !url; }
    var encuadrar = sel.querySelector("[data-selector-encuadrar]");
    if (encuadrar) { encuadrar.hidden = !url; }
    var texto = sel.querySelector("[data-selector-texto]");
    if (texto && texto.getAttribute("data-elegir")) {
      texto.textContent = texto.getAttribute(url ? "data-cambiar" : "data-elegir");
    }
    input.dispatchEvent(new Event("change", { bubbles: true })); // los formularios que vigilan cambios lo notan
    avisar(sel, "imagen:cambiada", { url: url });
    if (sel.hasAttribute("data-autoenviar")) { enviar(sel); }
  }

  // Una imagen nueva (subida o enlazada): con encuadre, primero se encuadra; luego queda en el campo.
  function aceptar(sel, url) {
    if (sel.hasAttribute("data-encuadre")) {
      abrirEncuadre(sel, url, true, function (final) { fijar(sel, final); });
    } else {
      fijar(sel, url);
    }
  }

  // ---- Encuadre: qué parte de la imagen se ve y con qué zoom (almacen/encuadre.py) ----
  var PATRON_ENCUADRE = /#encuadre=(\d{1,3}(?:\.\d+)?),(\d{1,3}(?:\.\d+)?),(\d(?:\.\d+)?)$/;
  function limitar(v, min, max) { return Math.min(max, Math.max(min, v)); }
  function leerEncuadre(url) {
    var m = PATRON_ENCUADRE.exec(url || "");
    return m ? { x: limitar(+m[1], 0, 100), y: limitar(+m[2], 0, 100), z: limitar(+m[3], 1, 4) } : null;
  }
  function sinEncuadre(url) { return (url || "").replace(PATRON_ENCUADRE, ""); }
  function conEncuadre(url, e) {
    return sinEncuadre(url) + "#encuadre=" + Math.round(e.x * 10) / 10 + "," + Math.round(e.y * 10) / 10 + "," +
      Math.round(e.z * 100) / 100;
  }
  // Lo mismo que el filtro |encuadre: la caja la recorta (object-fit: cover) por ese punto y con ese zoom.
  function aplicarEncuadre(img, e) {
    img.style.objectPosition = e ? e.x + "% " + e.y + "%" : "";
    img.style.scale = e ? String(e.z) : "";
    img.style.transformOrigin = e ? e.x + "% " + e.y + "%" : "";
  }

  var dialogo = null, abierto = null; // abierto: {sel, url, e, nueva, listo}

  function crearDialogo() {
    var d = document.createElement("dialog");
    d.className = "encuadre-dialogo";
    d.setAttribute("aria-labelledby", "encuadre-titulo");
    d.innerHTML =
      '<form method="dialog" class="encuadre-form">' +
      '<h2 id="encuadre-titulo">Encuadra la imagen</h2>' +
      '<p class="encuadre-ayuda">Arrastra la imagen (o usa las flechas) para elegir qué parte se ve, y acércala con el zoom. ' +
      'El original no se recorta: se guarda entero y solo cambia cómo se enseña.</p>' +
      '<div class="encuadre-cuerpo">' +
      '<div class="encuadre-marco" tabindex="0" aria-label="Encuadre: arrastra la imagen o usa las flechas; + y − para el zoom" data-encuadre-marco>' +
      '<img alt="" draggable="false" referrerpolicy="no-referrer"></div>' +
      '<div class="encuadre-vistas">' +
      '<figure class="solo-personaje"><div class="encuadre-ficha"><img alt="" referrerpolicy="no-referrer">' +
      '<span><b data-encuadre-nombre></b><i></i></span></div><figcaption>Carta de «Turnos»</figcaption></figure>' +
      '<figure class="solo-personaje"><div class="encuadre-banda"><img alt="" referrerpolicy="no-referrer"></div>' +
      '<figcaption>Su carta abierta</figcaption></figure>' +
      '<figure class="solo-personaje"><div class="encuadre-tarjeta"><img alt="" referrerpolicy="no-referrer"><b data-encuadre-nombre></b></div>' +
      '<figcaption>Tarjeta de «Personajes»</figcaption></figure>' +
      '<figure class="solo-personaje"><div class="encuadre-avatar"><img alt="" referrerpolicy="no-referrer"></div><figcaption>Avatar</figcaption></figure>' +
      '<figure class="solo-objeto"><div class="encuadre-miniatura"><img alt="" referrerpolicy="no-referrer"></div>' +
      '<figcaption>En la ficha y el catálogo</figcaption></figure>' +
      '<figure class="solo-perfil"><div class="encuadre-avatar encuadre-perfil"><img alt="" referrerpolicy="no-referrer"></div>' +
      '<figcaption>Tu perfil</figcaption></figure>' +
      '<figure class="solo-perfil"><div class="encuadre-avatar"><img alt="" referrerpolicy="no-referrer"></div>' +
      '<figcaption>El engranaje y las mesas</figcaption></figure>' +
      '</div></div>' +
      '<label class="encuadre-zoom">Zoom <input type="range" min="1" max="4" step="0.05" data-encuadre-zoom></label>' +
      '<div class="encuadre-botones"><button type="button" class="btn" data-encuadre-centrar>Centrar</button>' +
      '<span><button type="submit" value="cancelar" class="btn">Cancelar</button>' +
      '<button type="submit" value="guardar" class="btn btn-principal">Guardar encuadre</button></span></div>' +
      '</form>';
    document.body.appendChild(d);

    var marco = d.querySelector("[data-encuadre-marco]"), zoom = d.querySelector("[data-encuadre-zoom]");
    var inicio = null;
    marco.addEventListener("pointerdown", function (ev) {
      if (!abierto) { return; }
      inicio = { px: ev.clientX, py: ev.clientY, x: abierto.e.x, y: abierto.e.y };
      marco.setPointerCapture(ev.pointerId);
      marco.classList.add("arrastrando");
    });
    marco.addEventListener("pointermove", function (ev) {
      if (!inicio || !abierto) { return; }
      // Lo que sobra de la imagen (ya con el zoom) a cada lado del marco: arrastrar todo eso va de un borde al otro.
      var img = marco.querySelector("img"), W = marco.clientWidth, H = marco.clientHeight;
      var nw = img.naturalWidth || W, nh = img.naturalHeight || H, s = Math.max(W / nw, H / nh) * abierto.e.z;
      var sobraX = nw * s - W, sobraY = nh * s - H;
      if (sobraX > 0.5) { abierto.e.x = limitar(inicio.x - (ev.clientX - inicio.px) / sobraX * 100, 0, 100); }
      if (sobraY > 0.5) { abierto.e.y = limitar(inicio.y - (ev.clientY - inicio.py) / sobraY * 100, 0, 100); }
      pintar();
    });
    function soltar() { inicio = null; marco.classList.remove("arrastrando"); }
    marco.addEventListener("pointerup", soltar);
    marco.addEventListener("pointercancel", soltar);
    marco.addEventListener("wheel", function (ev) {
      if (!abierto) { return; }
      ev.preventDefault();
      abierto.e.z = limitar(abierto.e.z - Math.sign(ev.deltaY) * 0.1, 1, 4);
      pintar();
    }, { passive: false });
    marco.addEventListener("keydown", function (ev) {
      if (!abierto) { return; }
      var e = abierto.e, paso = ev.shiftKey ? 10 : 2;
      var teclas = {
        ArrowLeft: function () { e.x = limitar(e.x - paso, 0, 100); },
        ArrowRight: function () { e.x = limitar(e.x + paso, 0, 100); },
        ArrowUp: function () { e.y = limitar(e.y - paso, 0, 100); },
        ArrowDown: function () { e.y = limitar(e.y + paso, 0, 100); },
        "+": function () { e.z = limitar(e.z + 0.1, 1, 4); },
        "-": function () { e.z = limitar(e.z - 0.1, 1, 4); }
      };
      if (!teclas[ev.key]) { return; }
      ev.preventDefault();
      teclas[ev.key]();
      pintar();
    });
    zoom.addEventListener("input", function () {
      if (abierto) { abierto.e.z = +zoom.value; pintar(); }
    });
    d.querySelector("[data-encuadre-centrar]").addEventListener("click", function () {
      if (abierto) { abierto.e = { x: 50, y: 50, z: 1 }; pintar(); }
    });
    d.addEventListener("close", function () {
      var a = abierto;
      abierto = null;
      if (!a) { return; }
      if (d.returnValue === "guardar") {
        a.listo(conEncuadre(a.url, a.e));
      } else if (a.nueva) {
        a.listo(sinEncuadre(a.url)); // una imagen nueva se queda, sin encuadre
      }
    });
    return d;
  }

  function pintar() {
    Array.prototype.forEach.call(dialogo.querySelectorAll("img"), function (img) { aplicarEncuadre(img, abierto.e); });
    dialogo.querySelector("[data-encuadre-zoom]").value = abierto.e.z;
  }

  function abrirEncuadre(sel, url, nueva, listo) {
    dialogo = dialogo || crearDialogo();
    if (!dialogo.showModal) { listo(url); return; } // un navegador sin <dialog>: se queda como está
    var form = sel.closest("form"), nombreCampo = form && form.querySelector("[name=name]");
    var nombre = sel.getAttribute("data-nombre") || (nombreCampo && nombreCampo.value) || "Tu personaje";
    dialogo.setAttribute("data-forma", sel.getAttribute("data-encuadre"));
    Array.prototype.forEach.call(dialogo.querySelectorAll("[data-encuadre-nombre]"), function (b) { b.textContent = nombre; });
    Array.prototype.forEach.call(dialogo.querySelectorAll("img"), function (img) { img.src = sinEncuadre(url); });
    abierto = { sel: sel, url: url, e: leerEncuadre(url) || { x: 50, y: 20, z: 1 }, nueva: nueva, listo: listo };
    dialogo.returnValue = "";
    pintar();
    dialogo.showModal();
    dialogo.querySelector("[data-encuadre-marco]").focus();
  }

  // Mientras sube, el formulario no se puede enviar (aún no tiene la URL).
  function ocupado(sel, si) {
    sel.setAttribute("data-estado", si ? "subiendo" : "");
    sel.classList.toggle("subiendo", si);
    var form = sel.closest("form");
    if (!form) { return; }
    var botones = form.querySelectorAll("button[type=submit], button:not([type]), input[type=submit]");
    Array.prototype.forEach.call(botones, function (b) {
      if (si) {
        if (!b.disabled) { b.disabled = true; b.setAttribute("data-bloqueado-imagen", ""); }
      } else if (b.hasAttribute("data-bloqueado-imagen")) {
        b.disabled = false;
        b.removeAttribute("data-bloqueado-imagen");
      }
    });
  }

  function mensajeDeEstado(status) {
    if (status === 413) { return "La imagen pesa demasiado."; }
    if (status === 401 || status === 403) { return "Tu sesión ha caducado: vuelve a entrar y prueba otra vez."; }
    if (status === 507) { return "El servidor se ha quedado sin espacio para imágenes."; }
    if (status === 0) { return "No se ha podido conectar con el servidor para subir la imagen."; }
    return "No se ha podido subir la imagen (error " + status + ").";
  }

  function subir(sel, file) {
    if (!sel || !file || sel.getAttribute("data-estado") === "subiendo") { return; }
    error(sel, "");
    if (file.type && TIPOS.indexOf(file.type) < 0) {
      error(sel, "«" + file.name + "» no es una imagen que se pueda subir. Usa JPEG, PNG, WebP, GIF o AVIF.");
      return;
    }
    var max = parseInt(sel.getAttribute("data-max-bytes"), 10);
    if (max && file.size > max) {
      error(sel, "La imagen pesa " + mb(file.size) + " MB y el máximo es " + mb(max) + " MB.");
      return;
    }
    var anterior = campo(sel).value;
    var local = window.URL && URL.createObjectURL ? URL.createObjectURL(file) : "";
    if (local) { mostrar(sel, local); }
    ocupado(sel, true);
    var barra = sel.querySelector("[data-selector-progreso]");
    barra.removeAttribute("value"); // indeterminada hasta saber cuánto lleva
    barra.hidden = false;

    var datos = new FormData();
    datos.append("archivo", file, file.name); // el archivo tal cual, sin tocar
    var xhr = new XMLHttpRequest();
    xhr.open("POST", sel.getAttribute("data-subir"));
    xhr.setRequestHeader("X-CSRFToken", csrfToken(sel));
    xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");
    xhr.upload.onprogress = function (e) {
      if (e.lengthComputable) { barra.value = e.loaded / e.total; }
    };
    function terminar() {
      ocupado(sel, false);
      barra.hidden = true;
      if (local) { setTimeout(function () { URL.revokeObjectURL(local); }, 10000); }
    }
    xhr.onload = function () {
      var json = {};
      try { json = JSON.parse(xhr.responseText); } catch (e) { /* no es JSON */ }
      terminar();
      if (xhr.status === 201 && json.url) {
        aceptar(sel, json.url);
      } else {
        mostrar(sel, anterior);
        error(sel, json.error || mensajeDeEstado(xhr.status));
      }
    };
    xhr.onerror = function () {
      terminar();
      mostrar(sel, anterior);
      error(sel, mensajeDeEstado(0));
    };
    xhr.send(datos);
    var entrada = sel.querySelector("[data-selector-archivo]");
    if (entrada) { entrada.value = ""; } // ya está leído: así se puede volver a elegir el mismo
  }

  // Un enlace pegado: se acepta si el navegador lo abre como imagen.
  function probarEnlace(sel, input) {
    var url = input.value.trim(), antes = sel.getAttribute("data-valor") || "";
    if (url === antes) { return; }
    error(sel, "");
    if (!url) { fijar(sel, ""); return; }
    if (!/^https?:\/\/\S+$/i.test(url)) {
      input.value = antes;
      error(sel, "El enlace tiene que empezar por http:// o https://.");
      return;
    }
    var img = new Image();
    img.referrerPolicy = "no-referrer";
    img.onload = function () { if (input.value.trim() === url) { aceptar(sel, url); } };
    img.onerror = function () {
      if (input.value.trim() !== url) { return; }
      input.value = antes;
      error(sel, "Ese enlace no se abre como imagen. Copia la dirección de la imagen, no la de la página.");
    };
    img.src = url;
  }

  document.addEventListener("change", function (e) {
    var t = e.target;
    if (!t.matches) { return; }
    if (t.matches("[data-selector-archivo]")) {
      subir(selectorDe(t), t.files && t.files[0]);
    } else if (t.matches("[data-selector-url]")) {
      probarEnlace(selectorDe(t), t);
    }
  });

  document.addEventListener("click", function (e) {
    var encuadrar = e.target.closest && e.target.closest("[data-selector-encuadrar]");
    if (encuadrar) {
      var elegido = selectorDe(encuadrar);
      if (elegido.getAttribute("data-estado") !== "subiendo" && campo(elegido).value) {
        abrirEncuadre(elegido, campo(elegido).value, false, function (url) { fijar(elegido, url); });
      }
      return;
    }
    var boton = e.target.closest && e.target.closest("[data-selector-quitar]");
    if (!boton) { return; }
    var sel = selectorDe(boton);
    if (sel.getAttribute("data-estado") === "subiendo") { return; }
    error(sel, "");
    fijar(sel, "");
  });

  // Arrastrar y soltar un archivo encima del selector.
  function conArchivos(e) {
    return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") >= 0;
  }
  document.addEventListener("dragover", function (e) {
    var sel = selectorDe(e.target);
    if (!sel || !conArchivos(e)) { return; }
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    sel.classList.add("arrastrando");
  });
  document.addEventListener("dragleave", function (e) {
    var sel = selectorDe(e.target);
    if (sel && !sel.contains(e.relatedTarget)) { sel.classList.remove("arrastrando"); }
  });
  document.addEventListener("drop", function (e) {
    var sel = selectorDe(e.target);
    if (!sel || !conArchivos(e)) { return; }
    e.preventDefault();
    sel.classList.remove("arrastrando");
    subir(sel, e.dataTransfer.files[0]);
  });

  // Pegar una imagen copiada (Ctrl + V) con el cursor en el campo del enlace.
  document.addEventListener("paste", function (e) {
    var sel = selectorDe(e.target);
    var archivo = sel && e.clipboardData && e.clipboardData.files && e.clipboardData.files[0];
    if (!archivo) { return; }
    e.preventDefault();
    subir(sel, archivo);
  });

  // No se envía un formulario con una imagen a medio subir (en captura: antes que los envíos por AJAX).
  document.addEventListener("submit", function (e) {
    var sel = e.target.querySelector && e.target.querySelector('[data-selector-imagen][data-estado="subiendo"]');
    if (!sel) { return; }
    e.preventDefault();
    e.stopPropagation();
    error(sel, "Espera a que termine de subirse la imagen.");
  }, true);

  // Una imagen de usuario que no carga (un enlace roto, una imagen borrada) enseña «no disponible».
  // Todas las imágenes de usuario llevan referrerpolicy="no-referrer" (para que las webs externas no las bloqueen).
  function noDisponible(img) {
    if (!NO_DISPONIBLE || img.getAttribute("data-no-disponible") !== null) { return; }
    if (!img.getAttribute("src") || /^blob:/.test(img.src)) { return; }
    img.setAttribute("data-no-disponible", "");
    img.src = NO_DISPONIBLE;
  }
  document.addEventListener("error", function (e) {
    var img = e.target;
    if (img && img.tagName === "IMG" && img.getAttribute("referrerpolicy") === "no-referrer") { noDisponible(img); }
  }, true);
  function revisarRotas() {
    Array.prototype.forEach.call(document.querySelectorAll('img[referrerpolicy="no-referrer"]'), function (img) {
      if (img.complete && img.naturalWidth === 0) { noDisponible(img); }
    });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", revisarRotas);
  } else {
    revisarRotas();
  }
})();
