"""Motor de auto-corte: alinea guion con la transcripción y decide los cortes."""

import csv
import gzip
import json
import re
import subprocess
from pathlib import Path

from .align import alinear, norm, sim
from . import srtio

SR = 16000

_VOCAB_ES = None


def _es_palabra_es(p):
    """¿Lo oído es una palabra española real? (mismo criterio que subtitulos.py)."""
    global _VOCAB_ES
    if _VOCAB_ES is None:
        ruta = Path(__file__).resolve().parent.parent / "palabras_es.txt.gz"
        try:
            with gzip.open(ruta, "rt", encoding="utf-8") as f:
                _VOCAB_ES = {norm(linea) for linea in f if linea.strip()}
        except (OSError, EOFError, UnicodeDecodeError):
            _VOCAB_ES = set()
    if _VOCAB_ES:
        return p in _VOCAB_ES
    return p.isalpha() and len(p) >= 3


def _texto_oido(oido, guion_pal):
    """Texto del subtítulo: manda lo oído; el guion solo corrige la FORMA."""
    a, b = norm(oido), norm(guion_pal)
    if not b:
        return oido
    if not a or a == b:
        return guion_pal  # ortografía / tildes
    if b.isdigit() or a.isdigit() or guion_pal[:1].isupper():
        return guion_pal  # números / nombres / siglas
    if _es_palabra_es(a):
        return oido  # palabra real oída, aunque el guion diga otra cosa
    return guion_pal  # garble del ASR: corrige con el guion


def db_por_palabra(wav, words):
    """RMS en dB por palabra; devuelve None si no se puede leer el audio."""
    try:
        buf = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(wav),
                "-ac",
                "1",
                "-ar",
                str(SR),
                "-f",
                "f32le",
                "-",
            ],
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    import numpy as np

    audio = np.frombuffer(buf, dtype="<f4")
    out = []
    for w in words:
        i, j = int(w["s"] * SR), int(w["e"] * SR)
        seg = audio[max(0, i) : min(len(audio), j)]
        rms = float((seg * seg).mean()) ** 0.5 if len(seg) > 32 else 1e-10
        out.append(20 * __import__("math").log10(max(rms, 1e-10)))
    return out


def calidad_palabras(words, dbs):
    """Puntaje de 'toma real' por palabra del ASR.

    Una lectura se delata por tres señales: nivel bajo, ritmo arrastrado
    (o precipitado) y pausas internas. La última toma se usa sólo como
    desempate en ``alinear`` (bonus ``tarde``), no como regla absoluta.
    """
    out, anterior_fin = [], None
    for w, db in zip(words, dbs):
        dur = max(float(w["e"]) - float(w["s"]), 1e-3)
        pausa = (
            max(float(w["s"]) - anterior_fin, 0.0) if anterior_fin is not None else 0.0
        )
        nivel = 0.02 * (db + 60.0)
        ritmo = -1.5 * max(0.0, dur - 0.65) - 2.0 * max(0.0, 0.10 - dur)
        vacilacion = -0.4 * min(max(0.0, pausa - 0.35), 2.5)
        out.append(nivel + ritmo + vacilacion)
        anterior_fin = float(w["e"])
    return out


def ajustar_tomas(
    tokens,
    pg,
    pw,
    emparejados,
    calidad,
    limites=None,
    umbral=0.92,
    raw=None,
    preferir=None,
):
    """Reasigna frases completas a UNA sola toma coherente del crudo.

    La alineación DP puede repartir una frase repetida entre dos ocurrencias.
    Aquí cada frase (palabras hasta .?! ) se reasigna en bloque a la ventana
    contigua del crudo que mejor combine similitud de texto + calidad de
    audio. Así nunca se mezclan dos tomas dentro de la misma frase.

    ``preferir`` es una lista de tramos (ini, fin) en tiempo del CRUDO que el
    editor ya eligió: da un bonus a las ventanas que caen cerca de uno, sin
    borrar palabras (a diferencia de filtrar el JSON de transcripción).
    """
    from difflib import SequenceMatcher

    mapa = {g: r for g, r in emparejados if r is not None}
    if limites is None:
        limites = [0]
        limites += [i + 1 for i, t in enumerate(tokens) if re.search(r"[.?!]$", t)]
        if limites[-1] != len(tokens):
            limites.append(len(tokens))
    else:
        limites = [0] + list(limites)
        if limites[-1] != len(tokens):
            limites.append(len(tokens))
    salida, cursor = {}, 0
    # Unidades = cues del guion. Se fusionan cues consecutivos que en el
    # crudo son contiguos y juntos no superan 14 palabras (una frase), para
    # que una frase partida entre dos tomas se decida como un todo.
    base = list(zip(limites, limites[1:]))
    # El DP puede saltar de una toma a otra DENTRO de un mismo cue (p. ej.
    # raw 93 → raw 102). Si no lo dividimos, el texto del cue ya no coincide
    # con ninguna ventana contigua del crudo y no se puede reasignar.
    trozos = []
    for a, b in base:
        ini = a
        for g in range(a, b - 1):
            r1, r2 = mapa.get(g), mapa.get(g + 1)
            if r1 is not None and r2 is not None and r2 != r1 + 1:
                trozos.append((ini, g + 1))
                ini = g + 1
        trozos.append((ini, b))
    base = trozos
    grupos, i = [], 0
    while i < len(base):
        a, b = base[i]
        while i + 1 < len(base):
            b2 = base[i + 1][1]
            if b2 - a > 14:
                break
            rs = [mapa.get(g) for g in range(a, b2) if mapa.get(g) is not None]
            if not rs or rs != list(range(rs[0], rs[-1] + 1)):
                break
            b, i = b2, i + 1
        grupos.append((a, b))
        i += 1

    def puntuar(inicio_guion, n, j):
        """Puntaje de la ventana [j, j+n) para el texto [inicio_guion, +n)."""
        ratios = [
            3.0
            if pg[g] == pw[j + t]
            else SequenceMatcher(None, pg[g], pw[j + t], autojunk=False).ratio()
            for t, g in enumerate(range(inicio_guion, inicio_guion + n))
        ]
        ratio = sum(ratios) / n
        # Grupos cortos (3-4 palabras) suelen incluir la palabra de enlace
        # siguiente, que no está en esa toma: aflojar el umbral evita que la
        # única ventana que "cierra" sea justo la lectura posterior.
        if ratio < (umbral if n > 4 else 0.75):
            return None
        vals = [calidad[z] for z in range(j, j + n)]
        pts = 0.6 * ratio + 0.4 * (sum(vals) / n) + 0.0008 * j
        # Una toma real arranca tras una pausa; una lectura corrida no tiene
        # pausas ni antes ni después.
        if raw is not None:
            ga = raw[j]["s"] - raw[j - 1]["e"] if j > 0 else 0.0
            gd = raw[j + n]["s"] - raw[j + n - 1]["e"] if j + n < len(raw) else 0.0
            if ga >= 0.5:
                pts += 1.5
            if ga < 0.1 and gd < 0.1:
                pts -= 1.0
        if preferir and raw:
            centro = (raw[j]["s"] + raw[min(j + n - 1, len(raw) - 1)]["e"]) / 2
            for ini, fin in preferir:
                if float(ini) - 2.0 <= centro <= float(fin) + 2.0:
                    pts += 3.0
                    break
        return pts

    for a, b in grupos:
        n = b - a
        ris = [mapa.get(g) for g in range(a, b) if mapa.get(g) is not None]
        origen = ris[len(ris) // 2] if ris else cursor
        mejor = None
        if n >= 3:
            inicio_j = max(cursor, origen - 25)
            fin_j = min(len(pw) - n + 1, origen + 26)
            for j in range(inicio_j, fin_j):
                pts = puntuar(a, n, j)
                if pts is None:
                    continue
                if mejor is None or pts > mejor[0]:
                    mejor = (pts, j)
        if mejor:
            j = mejor[1]
            for t, g in enumerate(range(a, b)):
                salida[g] = j + t
            cursor = j + n
        else:
            for g in range(a, b):
                r = mapa.get(g)
                # Nunca retroceder: eso daba tiempos invertidos.
                salida[g] = r if (r is not None and r >= cursor) else None
    return [(g, salida.get(g)) for g, _ in emparejados]


def cargar_mono(wav):
    """Audio mono f32le a 16 kHz, o None si ffmpeg no puede leerlo."""
    try:
        buf = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(wav),
                "-ac",
                "1",
                "-ar",
                str(SR),
                "-f",
                "f32le",
                "-",
            ],
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    import numpy as np

    return np.frombuffer(buf, dtype="<f4")


def umbral_silencio(audio):
    import numpy as np

    env = envolvente_db(audio)
    # Grabaciones muy bajas: p10+9 podía quedar por debajo del piso y marcar
    # fonemas débiles como silencio. Piso más bajo y margen más conservador.
    return float(min(max(float(np.percentile(env, 10)) + 6, -62), -32))


def envolvente_db(audio, frame=0.01):
    """Nivel RMS en dB por ventana de 10 ms."""
    import numpy as np

    paso = max(1, int(frame * SR))
    n = len(audio) // paso
    if n == 0:
        return np.array([-120.0])
    bloques = audio[: n * paso].reshape(n, paso)
    rms = np.sqrt((bloques * bloques).mean(axis=1))
    return 20 * np.log10(np.maximum(rms, 1e-10))


def recortar_silencios(cortes, audio, max_recorte=0.5):
    """Quita el silencio sobrante antes/después sin comerse ninguna palabra."""
    if audio is None or len(audio) == 0:
        return cortes
    env, umbral, paso = envolvente_db(audio), umbral_silencio(audio), 0.01
    for c in cortes:
        # nunca entrar dentro de la primera/última palabra del corte
        tope_ini = max(0.0, c["w_ini"] - 0.02)
        tope_fin = c["w_fin"] + 0.02
        i = int(c["ini"] / paso)
        while (
            i < len(env)
            and env[i] < umbral
            and i * paso <= tope_ini
            and i * paso - c["ini"] < max_recorte
        ):
            i += 1
        c["ini"] = round(min(i * paso, tope_ini), 3)
        j = int(c["fin"] / paso)
        while (
            j > 0
            and env[min(j, len(env) - 1)] < umbral
            and j * paso >= tope_fin
            and c["fin"] - j * paso < max_recorte
        ):
            j -= 1
        c["fin"] = round(max(j * paso, tope_fin), 3)
    return cortes


def unir_huecos(cortes, max_gap=0.35):
    """Fusiona cortes separados por una respiración (< max_gap) para no
    dejar huecos muertos entre bloques."""
    salida = []
    for c in cortes:
        if salida and c["ini"] - salida[-1]["fin"] < max_gap:
            ant = salida[-1]
            ant["fin"] = c["fin"]
            ant["w_fin"], ant["g_fin"] = c["w_fin"], c["g_fin"]
            ant["texto"] = ant["texto"] + " " + c["texto"]
        else:
            salida.append(dict(c))
    return salida


def validar_cortes(cortes, audio=None):
    """Chequea el CONTENIDO: bordes, gaps, duración y palabras partidas."""
    problemas = []
    umbral = umbral_silencio(audio) if audio is not None else None
    env = envolvente_db(audio) if audio is not None else None
    anterior = None
    for n, c in enumerate(cortes, 1):
        if c["fin"] - c["ini"] < 0.25:
            problemas.append(f"corte {n}: demasiado corto ({c['fin'] - c['ini']:.2f}s)")
        if c["ini"] > c["w_ini"] - 0.02 + 1e-6:
            problemas.append(f"corte {n}: empieza dentro de una palabra")
        if c["fin"] < c["w_fin"] + 0.02 - 1e-6:
            problemas.append(f"corte {n}: termina dentro de una palabra")
        if env is not None:
            # Un solo frame de 10 ms por debajo del umbral suele ser un
            # fonema débil, no silencio. Exigir 0,15 s continuo (≥80% de los
            # frames) para marcarlo, y no marcar pasajes enteramente bajos.
            paso = 0.01
            ventana = 15
            medio = env[min(int((c["ini"] + c["fin"]) / 2 / paso), len(env) - 1)]
            if medio >= umbral:
                i0 = int(c["ini"] / paso)
                borde = env[max(0, i0) : min(len(env), i0 + ventana)]
                if len(borde) and (borde < umbral).mean() >= 0.8:
                    problemas.append(f"corte {n}: silencio antes del inicio")
                j0 = int(c["fin"] / paso) - ventana
                borde = env[max(0, j0) : min(len(env), int(c["fin"] / paso))]
                if len(borde) and (borde < umbral).mean() >= 0.8:
                    problemas.append(f"corte {n}: silencio después del final")
        if anterior is not None:
            gap = c["ini"] - anterior
            if 0 < gap < 0.35:
                problemas.append(f"corte {n}: hueco de {gap:.2f}s con el anterior")
        anterior = c["fin"]
    return problemas


def interpolar(tiempos, n, fallback_end=None):
    """Rellena palabras sin par ASR con tiempos interpolados.

    Los extremos se anclan a la PRIMERA/ÚLTIMA palabra con par: usar 0.0 para
    las palabras iniciales sin par generaba un primer corte desde el segundo
    0 del archivo, aunque la locución arrancara mucho después.
    """
    primera = min(tiempos) if tiempos else None
    ultima = max(tiempos) if tiempos else None
    for g in range(n):
        if g in tiempos:
            continue
        ant = max((x for x in tiempos if x < g), default=None)
        sig = min((x for x in tiempos if x > g), default=None)
        a = (
            tiempos[ant][1]
            if ant is not None
            else (tiempos[primera][0] if primera is not None else 0.0)
        )
        b = (
            tiempos[sig][0]
            if sig is not None
            else (tiempos[ultima][1] if ultima is not None else a + 0.25)
        )
        tiempos[g] = (a, b, None)


def decidir_cortes(tokens, tiempos, gap=0.40, fin_gap=0.12, pre=0.10, post=0.20):
    """Devuelve (cortes, ini_corte, fin_corte)."""
    n = len(tokens)
    cortes, ini, ini_i = [], tiempos[0][0], 0
    ini_corte, fin_corte = [False] * n, [False] * n
    ini_corte[0] = True
    for g in range(n - 1):
        fin = tiempos[g][1]
        salto = tiempos[g + 1][0] - fin
        fin_frase = bool(re.search(r"[.?!]$", tokens[g]))
        if salto > gap or (fin_frase and salto > fin_gap):
            cortes.append(
                {
                    "ini": round(max(0, ini - pre), 3),
                    "fin": round(fin + post, 3),
                    "texto": " ".join(tokens[ini_i : g + 1]),
                    "w_ini": round(tiempos[ini_i][0], 3),
                    "w_fin": round(fin, 3),
                    "g_ini": ini_i,
                    "g_fin": g + 1,
                }
            )
            fin_corte[g] = True
            ini = tiempos[g + 1][0]
            ini_i = g + 1
            ini_corte[g + 1] = True
    cortes.append(
        {
            "ini": round(max(0, ini - pre), 3),
            "fin": round(tiempos[n - 1][1] + post, 3),
            "texto": " ".join(tokens[ini_i:]),
            "w_ini": round(tiempos[ini_i][0], 3),
            "w_fin": round(tiempos[n - 1][1], 3),
            "g_ini": ini_i,
            "g_fin": n,
        }
    )
    fin_corte[n - 1] = True
    return cortes, ini_corte, fin_corte


def clasificar_tomas(cortes, tiempos, n_palabras):
    """Marca 'lectura' cuando no hay pausa ni antes ni después (habla corrida)."""
    for c in cortes:
        gi, gf = c["g_ini"], c["g_fin"]
        antes = tiempos[gi][0] - tiempos[gi - 1][1] if gi > 0 else None
        desp = tiempos[gf][0] - tiempos[gf - 1][1] if gf < n_palabras else None
        c["toma"] = (
            "lectura"
            if antes is not None and desp is not None and antes < 0.10 and desp < 0.10
            else "real"
        )
    return cortes


def run(
    wav,
    words_json,
    guion_srt,
    salida,
    *,
    ref=None,
    pre=0.10,
    post=0.20,
    gap=0.40,
    fin_gap=0.12,
    vol_weight=0.0,
    tarde=0.002,
    usar_calidad=False,
    mapa=None,
    mapa_tol=1.3,
    max_gap=0.35,
):
    """``mapa``: tramos (ini, fin) en tiempo del crudo que el editor eligió.

    Con mapa, se descartan las palabras del crudo que caen fuera de esos
    tramos (con ``mapa_tol`` de margen) y se da un bonus a las tomas que caen
    cerca de uno. Calibrado en `joa`: 17 cortes, 16/17 tramos manuales.
    """
    salida = Path(salida)
    salida.mkdir(parents=True, exist_ok=True)
    raw = json.loads(Path(words_json).read_text(encoding="utf-8"))
    if mapa:
        tolerancia = float(mapa_tol)
        tramos = [(float(s[0]), float(s[1])) for s in mapa]
        filtradas = [
            w
            for w in raw
            if any(
                ini - tolerancia
                <= (float(w["s"]) + float(w["e"])) / 2
                <= fin + tolerancia
                for ini, fin in tramos
            )
        ]
        if filtradas:
            raw = filtradas
    tokens = srtio.palabras(guion_srt)
    pg = [norm(t) for t in tokens]
    pw = [norm(w["w"]) for w in raw]
    dbs = None
    calidad = None
    if usar_calidad and wav:
        dbs = db_por_palabra(wav, raw)
        if dbs is not None:
            calidad = calidad_palabras(raw, dbs)
        else:
            usar_calidad = False
    elif vol_weight and wav:
        dbs = db_por_palabra(wav, raw)

    # El DP decide SOLO por texto: si le metemos el nivel por palabra,
    # el bonus numérico gana a la similitud y rompe la alineación.
    # La elección de TOMA se hace después, por frase completa.
    pares, score = alinear(pg, pw, dbs=None, vol_weight=0.0, tarde=tarde, calidad=None)
    if usar_calidad and calidad is not None:
        pares = ajustar_tomas(
            tokens,
            pg,
            pw,
            pares,
            calidad,
            limites=srtio.limites(guion_srt),
            raw=raw,
            preferir=tramos if mapa else None,
        )
    emparejados = [(g, r) for g, r in pares if r is not None]
    tiempos = {g: (raw[r]["s"], raw[r]["e"], r) for g, r in emparejados}
    interpolar(tiempos, len(pg))

    cortes, ini_corte, fin_corte = decidir_cortes(
        tokens, tiempos, gap=gap, fin_gap=fin_gap, pre=pre, post=post
    )

    # Validación de CONTENIDO, no sólo de transcripción.
    audio = cargar_mono(wav) if wav else None
    if audio is not None:
        recortar_silencios(cortes, audio)
    cortes = unir_huecos(cortes, max_gap=max_gap)
    clasificar_tomas(cortes, tiempos, len(pg))

    # TEXTO DEL SRT: palabras oídas en la toma elegida. El guion sirve para
    # elegir la toma y corregir la FORMA (nombres, números, garble del ASR),
    # pero NUNCA para inventar palabras mudas ni borrar improvisaciones.
    corregido_por_raw = {
        r: _texto_oido(raw[r]["w"], tokens[g]) for g, r in emparejados
    }
    for c in cortes:
        ini, fin = float(c["w_ini"]), float(c["w_fin"])
        indices = [
            k
            for k, w in enumerate(raw)
            if ini - 0.05 <= (float(w["s"]) + float(w["e"])) / 2 <= fin + 0.05
        ]
        c["texto"] = " ".join(
            corregido_por_raw.get(k, raw[k]["w"]) for k in indices
        )

    problemas = validar_cortes(cortes, audio)
    (salida / "validacion.json").write_text(
        json.dumps(
            {"problemas": problemas, "cortes": cortes}, ensure_ascii=False, indent=2
        ),
        encoding="utf-8",
    )

    (salida / "cortes.json").write_text(
        json.dumps(cortes, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (salida / "seleccion.json").write_text(
        json.dumps(
            [
                {"ini": r, "fin": r + 1, "texto_guion": tokens[g]}
                for g, r in emparejados
            ],
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # SRT final: TEXTO OÍDO + TIEMPOS del ASR. Un tramo del guion que no se
    # dijo no genera cue (no existen subtítulos mudos).
    srtio.escribir(
        salida / "cortes.srt",
        [
            {"ini": c["ini"], "fin": c["fin"], "texto": c["texto"]}
            for c in cortes
            if c["texto"].strip()
        ],
    )

    with (salida / "cortes.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["#", "entrada_s", "salida_s", "duracion_s", "texto"])
        for i, c in enumerate(cortes, 1):
            w.writerow(
                [i, c["ini"], c["fin"], round(c["fin"] - c["ini"], 3), c["texto"]]
            )

    informe = [
        f"Guion: {len(pg)} palabras | ASR: {len(pw)} palabras",
        f"Alineadas: {len(emparejados)} | score: {score:.1f}",
        f"Cortes: {len(cortes)}",
        f"Duracion total en crudo: {sum(c['fin'] - c['ini'] for c in cortes):.1f}s",
        f"Tomas: {sum(c['toma'] == 'real' for c in cortes)} reales, "
        f"{sum(c['toma'] == 'lectura' for c in cortes)} lecturas",
        f"Validacion de contenido: {len(problemas)} problema(s)",
        *[f"  - {p}" for p in problemas],
        "",
    ]
    if ref:
        from .verificar import comparar_texto

        ref_txt = " ".join(norm(t) for t in srtio.palabras(ref))
        auto_txt = " ".join(norm(p) for c in cortes for p in c["texto"].split())
        informe.append(comparar_texto(auto_txt, ref_txt))
    (salida / "informe.txt").write_text("\n".join(informe), encoding="utf-8")
    return {
        "cortes": len(cortes),
        "alineadas": len(emparejados),
        "score": score,
        "problemas": problemas,
        "lecturas": sum(c["toma"] == "lectura" for c in cortes),
        "informe": "\n".join(informe),
    }


def pulir_cortes(
    cortes,
    words_json,
    wav,
    guion_srt=None,
    *,
    min_dur=0.35,
    min_voz=0.30,
    s_extra=0.08,
):
    """Pulida final con audio real: descarta intentos y afina bordes.

    Reglas aprendidas del feedback manual:

    * se descarta un clip demasiado corto, sin voz o con una sola palabra;
    * si dos clips comparten un bigrama y el posterior tiene más palabras,
      gana el POSTERIOR (el usuario siempre se queda con la última toma);
    * un fragmento de 1-3 palabras pegado al clip siguiente se fusiona;
    * si la palabra anterior forma un bigrama del guion con la primera del
      clip (p. ej. "para" + "nosotros"), se incluye aunque el ASR la hubiera
      dejado del lado anterior;
    * los bordes se apoyan en palabras del ASR, no en el silencio, y las
      palabras que terminan en S/Z/X reciben ``s_extra`` segundos extra para
      que la sibilante no se corte.
    """
    raw = json.loads(Path(words_json).read_text(encoding="utf-8"))
    raw.sort(key=lambda w: float(w["s"]))
    palabras = [norm(w["w"]) for w in raw]
    audio = cargar_mono(wav)
    env = envolvente_db(audio) if audio is not None else None

    bigrams_guion = set()
    if guion_srt:
        toks = [norm(t) for t in srtio.palabras(guion_srt)]
        bigrams_guion = set(zip(toks, toks[1:]))

    info = []
    for c in cortes:
        ini, fin = float(c["ini"]), float(c["fin"])
        idx = [
            k
            for k, w in enumerate(raw)
            if ini - 0.05 <= (float(w["s"]) + float(w["e"])) / 2 <= fin + 0.05
        ]
        palabras_c = [palabras[k] for k in idx]
        if env is not None and fin > ini:
            seg = env[int(ini * 100) : int(fin * 100)]
            voz = sum(1 for v in seg if v > -45.0) / max(1, len(seg))
        else:
            voz = 1.0
        info.append(
            {
                "origen": c,
                "ini": ini,
                "fin": fin,
                "idx": idx,
                "palabras": palabras_c,
                "bigrams": set(zip(palabras_c, palabras_c[1:])),
                "voz": voz,
            }
        )

    descartar = set()
    for i, x in enumerate(info):
        if (
            x["fin"] - x["ini"] < min_dur
            or x["voz"] < min_voz
            or len(x["palabras"]) == 0
        ):
            descartar.add(i)

    # Un clip de UNA palabra sólo sirve si conecta con el siguiente según el
    # guion (p. ej. "el" + "segundo"). Si no, es un intento fallido suelto.
    for i, x in enumerate(info):
        if i in descartar or len(x["palabras"]) != 1:
            continue
        idx0 = x["idx"][0]
        anterior_ok = idx0 > 0 and (palabras[idx0 - 1], palabras[idx0]) in bigrams_guion
        siguiente = next(
            (info[j] for j in range(i + 1, len(info)) if j not in descartar), None
        )
        posterior_ok = bool(
            siguiente
            and siguiente["palabras"]
            and (x["palabras"][0], siguiente["palabras"][0]) in bigrams_guion
        )
        if not (anterior_ok or posterior_ok):
            descartar.add(i)

    # La última toma gana: bigrama compartido + clip posterior más completo.
    for i in range(len(info)):
        if i in descartar:
            continue
        for j in range(i + 1, len(info)):
            if j in descartar:
                continue
            if info[j]["ini"] - info[i]["ini"] > 30:
                break
            if info[i]["bigrams"] & info[j]["bigrams"] and len(
                info[j]["palabras"]
            ) >= len(info[i]["palabras"]):
                descartar.add(i)
                break

    kept = [i for i in range(len(info)) if i not in descartar]
    # Fragmento pegado a un clip más completo => se descarta el fragmento.
    for a, b in zip(kept, kept[1:]):
        x, y = info[a], info[b]
        if (
            len(x["palabras"]) <= 3
            and len(y["palabras"]) > len(x["palabras"])
            and 0 <= y["ini"] - x["fin"] <= 1.6
        ):
            descartar.add(a)

    salida = []
    for i in kept:
        if i in descartar or not info[i]["idx"]:
            continue
        x = info[i]
        c = dict(x["origen"])
        idx = list(x["idx"])
        # Recuperar palabras anteriores pegadas que forman un bigrama del
        # guion (p. ej. "Este" + "artista", "Para" + "nosotros", "Se"+"llama").
        inicio_original = float(raw[idx[0]]["s"])
        while idx[0] > 0 and inicio_original - float(raw[idx[0] - 1]["s"]) <= 1.2:
            anterior, primera = raw[idx[0] - 1], raw[idx[0]]
            if (palabras[idx[0] - 1], palabras[idx[0]]) not in bigrams_guion:
                break
            if float(primera["s"]) - float(anterior["e"]) > 0.15:
                break
            idx.insert(0, idx[0] - 1)
        primero = idx[0]
        # El ASR puede arrastrar una palabra hacia atrás sobre un silencio
        # ("el" en 216.80 cuando la toma real empieza en 221.83): nunca
        # empezar antes del clip original.
        ini = max(float(raw[primero]["s"]) - 0.10, x["ini"] - 0.10, 0.0)
        ultimo = raw[idx[-1]]
        # El ASR puede alargar una palabra sobre un silencio enorme ("el"
        # hasta el siguiente intento). Nunca pasar del clip original.
        fin = min(float(ultimo["e"]) + 0.12, x["fin"] + 0.20)
        ultima_palabra = norm(ultimo["w"]).rstrip(".,!?;:")
        if ultima_palabra.endswith(("s", "z", "x")):
            fin += s_extra
        if fin <= ini:
            continue
        c["ini"], c["fin"] = round(ini, 3), round(fin, 3)
        c["texto"] = " ".join(palabras[k] for k in idx)
        salida.append(c)
    return salida


def afinar_bordes(cortes, words_json, guion_srt=None, pre=0.02, max_retroceso=2.5):
    """Corrige ONLY bordes que caen a mitad de palabra, sin aggression.

    Reglas (la v6 se pasó de frenada: metía silencios y tomas malas):

    * Si el inicio ya cae en un silencio (no dentro de una palabra), NO se
      toca. Eso evita agregar espacio delante de cada clip.
    * Si cae dentro de una palabra, se lleva al inicio de esa palabra.
    * Como máximo se suma UNA palabra anterior, y sólo si forma bigrama del
      guion (tolerancia fonética: "esta"≈"Este") y está PEGADA (gap ≤ 0.10 s).
    * Tope de 2,5 s: nunca se retrocede más. Si la palabra del ASR está
      estirada sobre un silencio ("el" en 216.9-228.2), se deja el clip como
      estaba en vez de arrastrar 11 s de silencio.
    * La elección de la última toma la hace ``pulir_cortes``; acá no se
      reubica ningún clip.

    Los finales tampoco se modifican: la v5 ya venía bien cortada.
    """
    from difflib import SequenceMatcher

    raw = json.loads(Path(words_json).read_text(encoding="utf-8"))
    palabras = [norm(w["w"]) for w in raw]
    bigrams = set()
    if guion_srt:
        gp = [norm(t) for t in srtio.palabras(guion_srt)]
        bigrams = set(zip(gp, gp[1:]))

    def par_ok(a, b):
        if (a, b) in bigrams:
            return True
        for x, y in bigrams:
            if y == b and SequenceMatcher(None, a, x, autojunk=False).ratio() >= 0.72:
                return True
            if x == a and SequenceMatcher(None, b, y, autojunk=False).ratio() >= 0.72:
                return True
        return False

    salida = []
    for c in cortes:
        ini = float(c["ini"])
        coincidente = None
        for k, w in enumerate(raw):
            s, e = float(w["s"]), float(w["e"])
            if s - 0.02 <= ini <= e + 0.02:
                coincidente = k
                break
        if coincidente is None:
            # El borde ya está en un silencio: no agregar nada.
            salida.append(dict(c))
            continue
        s0 = float(raw[coincidente]["s"])
        # Palabra del ASR larguísima sobre silencio: no retroceder.
        if s0 < ini - max_retroceso:
            salida.append(dict(c))
            continue
        i0 = coincidente
        if i0 > 0:
            anterior = raw[i0 - 1]
            gap = s0 - float(anterior["e"])
            if (
                0 <= gap <= 0.10
                and ini - float(anterior["s"]) <= max_retroceso
                and par_ok(palabras[i0 - 1], palabras[i0])
            ):
                i0 -= 1
        out = dict(c)
        out["ini"] = round(max(0.0, float(raw[i0]["s"]) - pre), 3)
        if out["ini"] > ini:
            out["ini"] = round(ini, 3)
        salida.append(out)
    return salida
