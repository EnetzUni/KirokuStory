/* Kiroku Almacén · el selector de imágenes (almacen/widgets.py, SelectorImagen).
   Elegir, arrastrar o pegar un archivo lo sube TAL CUAL a /almacen/subir/: sin redimensionar, sin
   comprimir y sin pasar por un <canvas>; se envía el File original. Al terminar, su URL queda en el
   campo <input type="url"> del formulario, que es lo único que se guarda.
   La vista previa local (URL.createObjectURL) solo se ve aquí: esa URL «blob:» nunca va al servidor.
   Sin jQuery, para que sirva también en el admin. Los cambios se avisan con eventos que suben por el DOM:
     imagen:previa   {src}  lo que hay que enseñar ya (el archivo local mientras sube, o la imagen guardada)
     imagen:cambiada {url}  la URL nueva del campo ("" si se ha quitado) */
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
    var texto = sel.querySelector("[data-selector-texto]");
    if (texto && texto.getAttribute("data-elegir")) {
      texto.textContent = texto.getAttribute(url ? "data-cambiar" : "data-elegir");
    }
    input.dispatchEvent(new Event("change", { bubbles: true })); // los formularios que vigilan cambios lo notan
    avisar(sel, "imagen:cambiada", { url: url });
    if (sel.hasAttribute("data-autoenviar")) { enviar(sel); }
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
        fijar(sel, json.url);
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
    img.onload = function () { if (input.value.trim() === url) { fijar(sel, url); } };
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
