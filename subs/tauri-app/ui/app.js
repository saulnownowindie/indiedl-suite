"use strict";

// El token NUNCA llega aquí: Rust es el único cliente del bridge.
const invocar = (comando, args = {}) =>
  window.__TAURI_INTERNALS__.invoke(comando, args).then((respuesta) => {
    if (!respuesta || !respuesta.ok) {
      const error = respuesta?.error || {};
      throw new Error(`${error.code || "error"}: ${mensajeError(error) || "sin detalle"}`);
    }
    // /health no trae "result": devolvemos el cuerpo completo en ese caso.
    return respuesta.result === undefined ? respuesta : respuesta.result;
  });

const $ = (id) => document.getElementById(id);
const mensajeError = (error) => {
  if (typeof error === "string") return error;
  return error?.message ?? String(error ?? "error desconocido");
};
const texto = (valor, vacio = "—") =>
  valor === null || valor === undefined || valor === "" ? vacio : String(valor);
const numero = (valor, defecto = 0) => {
  const n = Number(valor);
  return Number.isFinite(n) ? n : defecto;
};
// Nunca volcamos el cfg entero al portapapeles: sólo lo que la UI muestra.
const CLAVES_INFORME = [
  "idioma", "usar_parakeet", "palabras_por_cue", "duracion_min_cue_s",
  "cuantizar_frames", "corregir_gramatica", "offset_parakeet_s", "deriva_parakeet_s",
  "offset_whisper_s", "deriva_whisper_s", "write_on_pct", "intercalado_activo",
  "intercalado_delim", "intercalado_font_a", "intercalado_style_a", "intercalado_size_a",
  "intercalado_font_b", "intercalado_style_b", "intercalado_size_b",
  "rango", "plantilla", "plantilla_maquina_escribir", "pistas", "txt", "guion_cargado",
  "destino_cargado",
];
const cfgPublico = (cfg) => Object.fromEntries(
  CLAVES_INFORME.filter((clave) => cfg && Object.hasOwn(cfg, clave)).map((clave) => [clave, cfg[clave]])
);
// Proyección del informe: nunca copiamos DTOs crudos ni rutas del entorno real.
const fuentePublica = (datos) => {
  if (!datos) return null;
  const lineas = Array.isArray(datos.pistas) ? datos.pistas : [];
  return {
    proyecto: texto(datos.timeline?.proyecto),
    timeline: texto(datos.timeline?.nombre),
    fps: datos.timeline?.fps ? numero(datos.timeline.fps) : null,
    pistas: lineas.map((pista) => ({
      n: numero(pista.n),
      label: texto(pista.label),
      clips: numero(pista.clips),
      titulo: texto(pista.titulo, "Sin clips"),
    })),
  };
};

function estado(mensaje, clase = "") {
  const chip = $("estado");
  chip.textContent = mensaje;
  chip.className = `chip ${clase}`.trim();
}

let secuenciaOpciones = 0;
let pistasElegidas = [1];

function notificarCambio(mensaje) {
  const aviso = $("copiado");
  aviso.textContent = mensaje;
  window.clearTimeout(notificarCambio.temporizador);
  notificarCambio.temporizador = window.setTimeout(() => {
    aviso.textContent = "";
  }, 3200);
}

async function guardarOpciones(cambios) {
  if (!cambios || Object.keys(cambios).length === 0) return null;
  const secuencia = ++secuenciaOpciones;
  try {
    const cfg = await invocar("actualizar_opciones", { params: cambios });
    if (secuencia !== secuenciaOpciones) return null;  // respuesta vieja
    pintarConfig(cfg);
    notificarCambio("Opciones aplicadas en esta sesión.");
    return cfg;
  } catch (error) {
    if (secuencia === secuenciaOpciones) {
      notificarCambio(`No se pudo aplicar: ${mensajeError(error)}`);
    }
    return null;
  }
}

function valorLogico(valor) {
  if (typeof valor === "boolean") return valor;
  return ["1", "true", "si", "sí", "on"].includes(String(valor).toLowerCase());
}

function pintarConfig(cfg) {
  if (!cfg) return;
  if (Array.isArray(cfg.pistas) && cfg.pistas.length) {
    pistasElegidas = cfg.pistas.map(Number);
  }
  $("cfg-usar_parakeet").value = valorLogico(cfg.usar_parakeet) ? "true" : "false";
  $("cfg-duracion_min_cue_s").value = texto(cfg.duracion_min_cue_s, "0.6");
  $("cfg-cuantizar_frames").checked = valorLogico(cfg.cuantizar_frames);
  $("cfg-corregir_gramatica").checked = valorLogico(cfg.corregir_gramatica);
  $("cfg-intercalado_activo").checked = valorLogico(cfg.intercalado_activo);
  $("cfg-txt").checked = valorLogico(cfg.txt);
  if ($("guion-nombre") && $("guion-nombre").dataset.guion !== "1") {
    $("guion-nombre").textContent = valorLogico(cfg.guion_cargado)
      ? "Guion cargado en la sesión"
      : "Sin guion";
  }
  if ($("destino-nombre") && $("destino-nombre").dataset.destino !== "1") {
    $("destino-nombre").textContent = valorLogico(cfg.destino_cargado)
      ? "Destino elegido en la sesión"
      : "Carpeta aislada de la app";
  }
  $("cfg-intercalado_delim").value = texto(cfg.intercalado_delim, "*");
  for (const clave of [
    "intercalado_font_a", "intercalado_style_a", "intercalado_size_a",
    "intercalado_font_b", "intercalado_style_b", "intercalado_size_b",
  ]) {
    const entrada = $(`cfg-${clave}`);
    if (entrada) entrada.value = texto(cfg[clave], "");
  }
  $("cfg-write_on_pct").value = texto(cfg.write_on_pct, "0");
  $("idioma").value = texto(cfg.idioma, "es");
  $("plantilla-activa").textContent = texto(cfg.plantilla);

  const modos = { 1: "Una palabra", 2: "Dos palabras", 3: "Tres palabras", 4: "Inteligente" };
  const modo = Number(cfg.palabras_por_cue);
  $("modo").textContent = modos[modo] || texto(cfg.palabras_por_cue);
  $("duracion").textContent = cfg.duracion_min_cue_s
    ? `mínimo ${numero(cfg.duracion_min_cue_s).toFixed(2)} s`
    : "sin mínimo";

  document.querySelectorAll("[data-palabras]").forEach((boton) => {
    const activo = Number(boton.dataset.palabras) === modo;
    boton.classList.toggle("activo", activo);
    boton.setAttribute("aria-pressed", String(activo));
  });
  document.querySelectorAll("[data-rango]").forEach((boton) => {
    const activo = boton.dataset.rango === (cfg.rango === "inout" ? "inout" : "todo");
    boton.classList.toggle("activo", activo);
    boton.setAttribute("aria-pressed", String(activo));
  });

  const parakeet = valorLogico(cfg.usar_parakeet);
  const offset = $("cfg-offset");
  const deriva = $("cfg-deriva");
  offset.dataset.clave = parakeet ? "offset_parakeet_s" : "offset_whisper_s";
  deriva.dataset.clave = parakeet ? "deriva_parakeet_s" : "deriva_whisper_s";
  offset.title = parakeet ? "Offset de Parakeet" : "Offset de Whisper";
  deriva.title = parakeet ? "Deriva de Parakeet" : "Deriva de Whisper";
  offset.value = texto(parakeet ? cfg.offset_parakeet_s : cfg.offset_whisper_s, "0");
  deriva.value = texto(parakeet ? cfg.deriva_parakeet_s : cfg.deriva_whisper_s, "0");

  const selector = $("sel-plantilla");
  if (selector.options.length) selector.value = texto(cfg.plantilla_maquina_escribir, "");
  $("detalles").textContent = JSON.stringify(cfgPublico(cfg), null, 2);
}

async function cargarFuente() {
  estado("Leyendo Resolve…");
  try {
    let salud = await invocar("health");
    for (let intento = 0; intento < 10 && salud?.worker === "cargando"; intento++) {
      await new Promise((resolver) => setTimeout(resolver, 300));
      salud = await invocar("health");
    }
    if (salud?.worker === "down" || (salud?.worker === "up" && salud?.resolve !== "up")) {
      estado("Reconectando…");
      const recon = await invocar("reconectar");
      if (recon?.resolve !== "up") {
        estado("Resolve no disponible", "mal");
        $("pistas").textContent = "Abrí Resolve con el proyecto de prueba y usá «Leer conexión y proyecto».";
        return null;
      }
    }
    if (salud?.resolve !== "up") {
      estado("Resolve no disponible", "mal");
      $("pistas").textContent = "Abrí Resolve con el proyecto de prueba y usá «Leer conexión y proyecto».";
      return null;
    }
    const [timeline, pistas] = await Promise.all([invocar("timeline"), invocar("pistas")]);
    $("proyecto").textContent = texto(timeline?.proyecto);
    $("timeline").textContent = texto(timeline?.nombre);
    $("fps").textContent = timeline?.fps ? `${numero(timeline.fps).toFixed(0)} fps` : "—";

    const contenedor = $("pistas");
    contenedor.replaceChildren();
    if (!Array.isArray(pistas) || pistas.length === 0) {
      const aviso = document.createElement("p");
      aviso.className = "aux";
      aviso.textContent = "No hay pistas de audio en la timeline actual.";
      contenedor.appendChild(aviso);
      estado(`${texto(timeline?.proyecto)} · sin pistas`, "bien");
      return fuentePublica({ timeline, pistas });
    }
    for (const pista of pistas) {
      const fila = document.createElement("label");
      fila.className = "fila";
      const check = document.createElement("input");
      check.type = "checkbox";
      check.checked = pistasElegidas.includes(Number(pista.n));
      check.dataset.pista = String(pista.n);
      check.addEventListener("change", () => {
        const elegidas = Array.from(contenedor.querySelectorAll("input[data-pista]:checked"))
          .map((entrada) => Number(entrada.dataset.pista));
        if (!elegidas.length) {
          check.checked = true;
          notificarCambio("Dejá al menos una pista marcada.");
          return;
        }
        guardarOpciones({ pistas: elegidas });
      });
      const etiqueta = document.createElement("span");
      etiqueta.className = "etiqueta";
      etiqueta.textContent = `${pista.label || `A${pista.n}`} · ${texto(pista.titulo, "Sin clips")}`;
      const detalle = document.createElement("span");
      detalle.className = "detalle";
      detalle.textContent = texto(pista.detalle);
      const derecha = document.createElement("span");
      derecha.className = "derecha";
      derecha.textContent = texto(pista.derecha);
      fila.append(check, etiqueta, detalle, derecha);
      contenedor.appendChild(fila);
    }
    estado(`${texto(timeline?.proyecto)} · ${texto(timeline?.nombre)}`, "bien");
    return fuentePublica({ timeline, pistas });
  } catch (error) {
    estado("Sin conexión", "mal");
    $("pistas").textContent = mensajeError(error);
    return null;
  }
}

async function cargarRevision() {
  try {
    const [cfg, plantillas] = await Promise.all([invocar("opciones"), invocar("plantillas")]);
    const selector = $("sel-plantilla");
    selector.replaceChildren();
    const vacio = document.createElement("option");
    vacio.value = "";
    vacio.textContent = "Ninguna (sin máquina de escribir)";
    selector.appendChild(vacio);
    for (const nombre of Array.isArray(plantillas) ? plantillas : []) {
      const opcion = document.createElement("option");
      opcion.value = nombre;
      opcion.textContent = nombre;
      selector.appendChild(opcion);
    }
    pintarConfig(cfg);
    return { cfg, plantillas };
  } catch (error) {
    $("detalles").textContent = mensajeError(error);
    return null;
  }
}

function copiar(informe) {
  const contenido = JSON.stringify(informe, null, 2);
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(contenido).then(
      () => { $("copiado").textContent = "Resumen copiado al portapapeles."; },
      () => { $("copiado").textContent = "No se pudo copiar; usa el bloque de resumen."; },
    );
  } else {
    $("copiado").textContent = "Portapapeles no disponible; usa el bloque de resumen.";
  }
}

let informe = { fuente: null, revision: null };

$("btn-fuente").addEventListener("click", async () => {
  informe.fuente = await cargarFuente();
});

$("btn-guion").addEventListener("click", async () => {
  const boton = $("btn-guion");
  boton.disabled = true;  // anti doble clic / dos diálogos
  try {
    const elegido = await invocar("seleccionar_guion");
    if (elegido?.cancelado || !elegido?.handle) {
      $("guion-nombre").textContent = "Sin guion";
      delete $("guion-nombre").dataset.guion;
      return;
    }
    const cfg = await guardarOpciones({ guion: elegido.handle });
    if (cfg && valorLogico(cfg.guion_cargado)) {
      // Sólo el nombre del archivo: la ruta nunca llega desde Rust a esta UI.
      $("guion-nombre").textContent = `Guion: ${elegido.nombre || "seleccionado"}`;
      $("guion-nombre").dataset.guion = "1";
    }
  } catch (error) {
    notificarCambio(`No se pudo cargar el guion: ${mensajeError(error)}`);
  } finally {
    boton.disabled = false;
  }
});

let destinoPendiente = null;

$("btn-destino").addEventListener("click", async () => {
  const boton = $("btn-destino");
  boton.disabled = true;
  try {
    const elegido = await invocar("seleccionar_destino");
    if (elegido?.cancelado || !elegido?.seleccionado?.handle) {
      $("destino-nombre").textContent = "Carpeta aislada de la app";
      delete $("destino-nombre").dataset.destino;
      $("destino-confirmacion").hidden = true;
      destinoPendiente = null;
      return;
    }
    const posible = elegido.seleccionado;
    const cfg = await guardarOpciones({ destino: posible.handle });
    if (cfg && valorLogico(cfg.destino_cargado)) {
      // Sólo el nombre de la carpeta: la ruta nunca llega a esta UI.
      $("destino-nombre").textContent = `Destino: ${posible.nombre || "elegida"}`;
      $("destino-nombre").dataset.destino = "1";
      destinoPendiente = posible;
      const archivos = [];
      if (posible.srt_existe) archivos.push(`SRT (${posible.srt_bytes} B)`);
      if (posible.txt_existe) archivos.push(`TXT (${posible.txt_bytes} B)`);
      $("destino-confirmacion-texto").textContent = archivos.length
        ? `Ya hay ${archivos.join(" y ")} en esa carpeta. Confirmá antes de sobrescribir.`
        : "";
      $("destino-confirmacion").hidden = archivos.length === 0;
    }
  } catch (error) {
    notificarCambio(`No se pudo elegir el destino: ${mensajeError(error)}`);
  } finally {
    boton.disabled = false;
  }
});

$("btn-destino-confirmar").addEventListener("click", async () => {
  if (!destinoPendiente?.handle) return;
  const boton = $("btn-destino-confirmar");
  boton.disabled = true;
  try {
    const cfg = await guardarOpciones({
      destino: destinoPendiente.handle,
      destino_confirmar: true,
    });
    if (cfg) {
      $("destino-confirmacion").hidden = true;
      notificarCambio("Sobrescritura confirmada para este destino.");
    }
  } catch (error) {
    notificarCambio(`No se pudo confirmar: ${mensajeError(error)}`);
  } finally {
    boton.disabled = false;
  }
});

$("btn-revision").addEventListener("click", async () => {
  const cambios = {};
  document.querySelectorAll("[data-clave]").forEach((entrada) => {
    const clave = entrada.dataset.clave;
    if (entrada.type === "checkbox") cambios[clave] = entrada.checked;
    else if (entrada.type === "number") cambios[clave] = numero(entrada.value);
    else cambios[clave] = entrada.value.trim();
  });
  const cfg = await guardarOpciones(cambios);
  if (cfg) informe.revision = { cfg: cfgPublico(cfg), plantillas: informe.revision?.plantillas };
});

$("btn-entrega").addEventListener("click", () => copiar(informe));

$("idioma").addEventListener("change", (evento) => guardarOpciones({ idioma: evento.target.value }));
// #sel-plantilla también tiene data-clave: el listener genérico de abajo
// basta; un listener explícito aquí duplicaría el POST.
document.querySelectorAll("[data-clave]").forEach((entrada) => {
  if (entrada.id === "cfg-offset" || entrada.id === "cfg-deriva") return;
  if (entrada.type === "checkbox" || entrada.type === "number") {
    entrada.addEventListener("change", (evento) => {
      const valor = entrada.type === "checkbox" ? entrada.checked : numero(evento.target.value);
      guardarOpciones({ [entrada.dataset.clave]: valor });
    });
  } else {
    entrada.addEventListener("change", (evento) =>
      guardarOpciones({ [entrada.dataset.clave]: evento.target.value.trim() })
    );
  }
});
for (const id of ["cfg-offset", "cfg-deriva"]) {
  $(id).addEventListener("change", (evento) =>
    guardarOpciones({ [evento.target.dataset.clave]: numero(evento.target.value) })
  );
}
document.querySelectorAll("[data-palabras]").forEach((boton) => {
  boton.addEventListener("click", () =>
    guardarOpciones({ palabras_por_cue: Number(boton.dataset.palabras) })
  );
});
document.querySelectorAll("[data-rango]").forEach((boton) => {
  boton.addEventListener("click", () => guardarOpciones({ rango: boton.dataset.rango }));
});

const INTERVALO_POLL = 600;
const LIMITE_POLL = 180000;
let temporizadorGenerar = null;
let jobConTxt = false;
let jobConDestino = false;

function pintarBotones(estadoJob) {
  const ocupado = estadoJob === "corriendo" || estadoJob === "cancelando";
  $("btn-generar").disabled = ocupado;
  $("btn-cancelar").disabled = estadoJob !== "corriendo";
}

function mostrarProgreso(datos) {
  const estadoJob = datos?.estado || "sin_iniciar";
  const pct = Math.max(0, Math.min(100, numero(datos?.progreso)));
  const mensaje = texto(datos?.mensaje, "Sin detalle");
  $("progreso-texto").textContent = `${estadoJob} · ${pct}% · ${mensaje}`;
  const medidor = $("medidor");
  const barra = $("barra");
  medidor.hidden = false;
  barra.style.width = `${pct}%`;
  medidor.setAttribute("role", "progressbar");
  medidor.setAttribute("aria-valuenow", String(pct));
  pintarBotones(estadoJob);
  return estadoJob;
}

function limpiarPoll() {
  if (temporizadorGenerar !== null) {
    clearTimeout(temporizadorGenerar);
    temporizadorGenerar = null;
  }
  $("btn-generar").disabled = false;
  $("btn-cancelar").disabled = true;
}

function liberarGuion() {
  const etiqueta = $("guion-nombre");
  if (!etiqueta) return;
  etiqueta.textContent = "Sin guion (se liberó al terminar)";
  delete etiqueta.dataset.guion;
}

function liberarDestino() {
  const etiqueta = $("destino-nombre");
  if (!etiqueta) return;
  etiqueta.textContent = "Carpeta aislada de la app";
  delete etiqueta.dataset.destino;
  destinoPendiente = null;
  $("destino-confirmacion").hidden = true;
}

function fallarGenerar(mensaje) {
  limpiarPoll();
  liberarGuion();
  liberarDestino();
  $("medidor").hidden = true;
  $("barra").style.width = "0%";
  $("error-generar").textContent = mensaje;
  $("error-generar").hidden = false;
  $("progreso-texto").textContent = "Generación detenida.";
}

async function sondearGenerar(inicioMs) {
  if (Date.now() - inicioMs > LIMITE_POLL) {
    fallarGenerar("La generación superó el límite de 3 minutos. Revisá el registro de esta sesión.");
    return;
  }
  try {
    const datos = await invocar("generar_estado");
    const estadoJob = mostrarProgreso(datos);
    if (estadoJob === "listo") {
      limpiarPoll();
      liberarGuion();
  liberarDestino();
      const donde = jobConDestino ? "en la carpeta elegida" : "en la sesión aislada";
      $("resultado-generar").textContent = jobConTxt
        ? `SRT y transcripción TXT generados ${donde}.`
        : `SRT generado ${donde}.`;
      $("resultado-generar").hidden = false;
      return;
    }
    if (estadoJob === "cancelado") {
      limpiarPoll();
      liberarGuion();
  liberarDestino();
      $("progreso-texto").textContent = "Generación cancelada.";
      $("medidor").hidden = true;
      $("barra").style.width = "0%";
      $("error-generar").hidden = true;
      $("resultado-generar").hidden = true;
      return;
    }
    if (estadoJob === "error") {
      fallarGenerar(datos?.error || "Error desconocido durante la generación.");
      return;
    }
  } catch (error) {
    $("progreso-texto").textContent = `Sondeando… (${mensajeError(error)})`;
  }
  temporizadorGenerar = setTimeout(() => sondearGenerar(inicioMs), INTERVALO_POLL);
}

$("btn-generar").addEventListener("click", async () => {
  $("error-generar").hidden = true;
  $("error-generar").textContent = "";
  $("resultado-generar").hidden = true;
  $("resultado-generar").textContent = "";
  $("btn-generar").disabled = true;
  try {
    const inicio = await invocar("generar");
    jobConTxt = Boolean(inicio?.txt);
    jobConDestino = Boolean(inicio?.destino);
    if (inicio?.ya_corriendo) {
      $("progreso-texto").textContent = `Ya hay un job en curso (${inicio.job}).`;
    } else {
      $("progreso-texto").textContent = `Job ${inicio?.job ?? "?"} iniciado.`;
    }
    $("btn-cancelar").disabled = false;
    sondearGenerar(Date.now());
  } catch (error) {
    fallarGenerar(mensajeError(error));
  }
});

$("btn-cancelar").addEventListener("click", async () => {
  $("btn-cancelar").disabled = true;  // anti doble click
  try {
    await invocar("cancelar");
    $("progreso-texto").textContent = "Cancelando…";
    pintarBotones("cancelando");
  } catch (error) {
    const mensaje = mensajeError(error);
    if (mensaje.includes("job_no_activo")) {
      $("progreso-texto").textContent = "No hay un job en curso para cancelar.";
    } else {
      fallarGenerar(mensaje);
    }
  }
});

window.addEventListener("beforeunload", limpiarPoll);

async function arrancar() {
  const health = await invocar("health").catch(() => {
    estado("Bridge caído", "mal");
    return { worker: "down", resolve: "down" };
  });
  informe.revision = await cargarRevision();
  informe.fuente = await cargarFuente();
  // Sólo estados, nunca el error crudo ni rutas del entorno real.
  informe.health = {
    worker: texto(health?.worker, "down"),
    resolve: texto(health?.resolve, "down"),
  };
}

arrancar();
