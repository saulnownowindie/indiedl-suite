"""Ventana del MODO PRÁCTICA del auto-corte.

Misma interfaz que el resto de Indie Now (``indie_ui``). El flujo es:
abrir el proyecto ya editado en DaVinci → duplicar la timeline → traer el
intento del algoritmo → revisar con markers → escribir el feedback → aplicar
los ajustes y volver a intentar. Sin Resolve la ventana sigue abriendo y
avisa por el log; nunca se edita la timeline original.
"""

import argparse
import queue
import subprocess
import threading
import traceback
from pathlib import Path
from tkinter import messagebox

import tkinter as tk

import indie_ui as iu
import selector_archivos as sel
from autocut import practice, resolve_api

try:
    import tkinterdnd2 as tkdnd
except Exception:  # el drag&drop es opcional; la ventana sigue funcionando
    tkdnd = None

AUDIO_VIDEO = {".wav", ".mp4", ".mkv", ".mov", ".flac", ".mp3", ".m4a", ".webm"}


def _cues(path):
    """Cantidad de cues de un SRT: el guion suele tener menos que el corte manual."""
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace").count("-->")
    except OSError:
        return 10**9


def _registrar_dnd(root, app):
    """Registra arrastrar-y-soltar en la ventana y en todos sus controles."""
    if not tkdnd:
        return
    pendientes, vistos = [root], set()
    while pendientes:
        widget = pendientes.pop()
        if str(widget) in vistos:
            continue
        vistos.add(str(widget))
        try:
            widget.drop_target_register(tkdnd.DND_FILES)
            widget.dnd_bind("<<Drop>>", lambda ev: app._soltar(ev.data))
        except Exception:
            pass
        try:
            pendientes.extend(widget.winfo_children())
        except Exception:
            pass


class PracticeApp:
    _HINT_DEFAULT = "Poné el mouse sobre cada botón para ver qué hace."

    def __init__(self, root, dry_run=False):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        self.resolve_ok = None
        self.sesion = practice.PracticeSession(
            dry_run=dry_run, registrar=lambda msg: self.q.put(("log", str(msg)))
        )
        root.title("Indie Now · Auto-corte · Modo práctica")
        root.geometry("900x700")
        root.minsize(800, 600)
        root.configure(bg=iu.BG)
        iu.apply_window_icon(root)
        self._build()
        self._poll()
        threading.Thread(target=self._probe_resolve, daemon=True).start()

    # ── interfaz ───────────────────────────────────────────────
    def _build(self):
        root = self.root
        head = tk.Frame(root, bg=iu.BG)
        head.pack(fill="x", padx=28, pady=(22, 10))
        tk.Label(
            head, text="MODO PRÁCTICA", bg=iu.BG, fg=iu.YEL, font=(iu.F_BLACK, 22)
        ).pack(side="left")
        tk.Label(
            head,
            text="  ·  el algoritmo aprende de tu revisión en Resolve",
            bg=iu.BG,
            fg=iu.MUTED,
            font=(iu.F_BODY, 11),
        ).pack(side="left", pady=(8, 0))

        ayuda = iu.Rounded(root, pad=14)
        ayuda.pack(fill="x", padx=(16, 4), pady=(0, 8))
        tk.Label(
            ayuda.body,
            text=(
                "CÓMO SE USA  ·  1) Abrí el proyecto en Resolve  →  "
                "2) Duplicá la timeline (la original nunca se toca)  →  "
                "3) Traé el intento del algoritmo  →  4) Revisá los markers y "
                "completá feedback<N>.md  →  5) Aplicá feedback y repetí desde 3."
            ),
            bg=iu.SURFACE,
            fg=iu.MUTED,
            font=(iu.F_BODY, 10),
            wraplength=820,
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=4, pady=4)

        scroll = iu.ScrollArea(root)
        scroll.pack(fill="both", expand=True, padx=(16, 4))
        inner = scroll.inner

        files = iu.Rounded(inner, pad=16)
        files.pack(fill="x", padx=12, pady=(8, 10))
        b = files.body
        tk.Label(
            b,
            text="PROYECTO Y ARCHIVOS",
            bg=iu.SURFACE,
            fg=iu.YEL,
            font=(iu.F_SEMI, 12),
        ).pack(anchor="w", pady=(0, 10))
        self.v_proyecto = tk.StringVar()
        self.v_raw = tk.StringVar()
        self.v_guion = tk.StringVar()
        self.v_ref = tk.StringVar()
        self._fila(
            b,
            "Proyecto .drp (vacío = el abierto en Resolve)",
            self.v_proyecto,
            self._elegir_proyecto,
        )
        self._fila(b, "Grabación cruda (wav o vídeo)", self.v_raw, self._elegir_raw)
        self._fila(
            b, "Guion (SRT con el texto final)", self.v_guion, self._elegir_guion
        )
        self._fila(b, "SRT del corte manual (opcional)", self.v_ref, self._elegir_ref)

        proc = iu.Rounded(inner, pad=16)
        proc.pack(fill="both", expand=True, padx=12, pady=10)
        pb = proc.body
        tk.Label(
            pb, text="PROCESO", bg=iu.SURFACE, fg=iu.YEL, font=(iu.F_SEMI, 12)
        ).pack(anchor="w", pady=(0, 8))
        self.v_status = tk.StringVar(value="Listo. Abrí el proyecto ya editado.")
        tk.Label(
            pb,
            textvariable=self.v_status,
            bg=iu.SURFACE,
            fg=iu.MUTED,
            font=(iu.F_BODY, 11),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))
        self.log = tk.Text(
            pb,
            height=10,
            bg=iu.FIELD,
            fg=iu.TEXT,
            bd=0,
            highlightthickness=0,
            wrap="word",
            font=(iu.F_MONO, 10),
            padx=10,
            pady=8,
        )
        self.log.pack(fill="both", expand=True)
        self.log.configure(state="disabled")

        foot = tk.Frame(root, bg=iu.BG)
        foot.pack(fill="x", padx=28, pady=(4, 20))
        self.v_hint = tk.StringVar(value=self._HINT_DEFAULT)
        tk.Label(
            foot,
            textvariable=self.v_hint,
            bg=iu.BG,
            fg=iu.DIM,
            font=(iu.F_BODY, 9),
            anchor="w",
        ).pack(side="bottom", fill="x", pady=(6, 0))
        self.botones = []
        self.btn_abrir = self._boton(
            foot,
            "1 · Abrir en DaVinci",
            self._abrir,
            True,
            ayuda="Abre el proyecto .drp en Resolve (o usa el que ya esté abierto). "
            "NO modifica la timeline original.",
        )
        self.btn_dup = self._boton(
            foot,
            "2 · Duplicar timeline",
            self._duplicar,
            ayuda="Crea una copia de la timeline para trabajar. La original queda intacta.",
        )
        self.btn_intento = self._boton(
            foot,
            "3 · Traer intento",
            self._traer,
            ayuda="Corre el auto-corte y pone markers de ENTRADA/SALIDA en la copia.",
        )
        self.btn_feedback = self._boton(
            foot,
            "4 · Aplicar feedback",
            self._feedback,
            ayuda="Lee feedback<N>.md (lo que completaste revisando los markers) y "
            "ajusta los parámetros. Después volvé al paso 2.",
        )
        self.btn_resumen = self._boton(
            foot,
            "Resumen",
            self._resumen,
            kind="chip",
            ayuda="Muestra el historial de intentos y cómo quedaron los parámetros.",
        )
        self.btn_carpeta = self._boton(
            foot,
            "Abrir carpeta",
            self._abrir_carpeta,
            kind="chip",
            ayuda="Abre la carpeta de la práctica con los feedback<N>.md y los intentos.",
        )

    def _boton(self, parent, texto, comando, principal=False, kind="dark", ayuda=""):
        btn = iu.BrandButton(
            parent,
            text=texto,
            command=comando,
            height=44,
            font=(iu.F_BLACK if principal else iu.F_SEMI, 11),
            bg=iu.BG,
            kind=kind,
            padx=12,
        )
        btn.pack(side="left", padx=(0, 6), pady=2)
        self.botones.append(btn)
        if ayuda:
            btn.bind("<Enter>", lambda _e, t=ayuda: self.v_hint.set(t))
            btn.bind("<Leave>", lambda _e: self.v_hint.set(self._HINT_DEFAULT))
        return btn

    def _fila(self, parent, etiqueta, variable, comando):
        fila = tk.Frame(parent, bg=iu.SURFACE)
        fila.pack(fill="x", pady=3)
        tk.Label(
            fila,
            text=etiqueta,
            bg=iu.SURFACE,
            fg=iu.MUTED,
            font=(iu.F_BODY, 10),
            anchor="w",
        ).pack(fill="x")
        caja = tk.Frame(fila, bg=iu.SURFACE)
        caja.pack(fill="x")
        tk.Entry(
            caja,
            textvariable=variable,
            bg=iu.FIELD,
            fg=iu.TEXT,
            bd=0,
            insertbackground=iu.YEL,
            font=(iu.F_BODY, 11),
            highlightthickness=0,
        ).pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))
        iu.BrandButton(
            caja,
            text="...",
            command=comando,
            kind="dark",
            height=32,
            radius=8,
            font=(iu.F_BODY, 11),
            bg=iu.SURFACE,
            padx=14,
        ).pack(side="right")

    # ── archivos ───────────────────────────────────────────────
    def _cancelado(self):
        self.v_status.set("Cancelado: volvemos al menú, no cambió nada.")
        self._log("Selector cancelado: los archivos quedaron como estaban.")

    def _elegir_proyecto(self):
        p = sel.elegir_archivo(
            "Proyecto de Resolve (.drp)",
            [("DaVinci Resolve", "*.drp"), ("Todos", "*.*")],
            self.v_proyecto.get(),
            self.root,
        )
        if p:
            self.v_proyecto.set(p)
        else:
            self._cancelado()

    def _elegir_raw(self):
        p = sel.elegir_archivo(
            "Grabación cruda",
            [
                ("Audio o vídeo", "*.wav *.mp4 *.mkv *.mov *.flac *.mp3"),
                ("Todos", "*.*"),
            ],
            self.v_raw.get(),
            self.root,
        )
        if p:
            self.v_raw.set(p)
        else:
            self._cancelado()

    def _elegir_guion(self):
        p = sel.elegir_archivo(
            "Guion (SRT)",
            [("Subtítulos", "*.srt"), ("Todos", "*.*")],
            self.v_guion.get(),
            self.root,
        )
        if p:
            self.v_guion.set(p)
        else:
            self._cancelado()

    def _elegir_ref(self):
        p = sel.elegir_archivo(
            "SRT del corte manual",
            [("Subtítulos", "*.srt"), ("Todos", "*.*")],
            self.v_ref.get(),
            self.root,
        )
        if p:
            self.v_ref.set(p)
        else:
            self._cancelado()

    def _soltar(self, datos):
        """Arrastrar y soltar: reparte .drp / crudo / SRT en cada campo."""
        try:
            archivos = list(self.root.tk.splitlist(datos))
        except Exception:
            archivos = [str(datos)]
        proyectos, crudos, srts = [], [], []
        for dato in archivos:
            p = Path(str(dato).strip().strip("{}").strip('"'))
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext == ".drp":
                proyectos.append(p)
            elif ext in AUDIO_VIDEO:
                crudos.append(p)
            elif ext == ".srt":
                srts.append(p)

        if not (proyectos or crudos or srts):
            self._log(
                "Soltaste archivos que no reconocí. Arrastrá un .drp, "
                "un wav/mp4 o un .srt a los campos correspondientes."
            )
            return

        cargados = []
        if proyectos:
            self.v_proyecto.set(str(proyectos[0]))
            cargados.append(f"proyecto: {proyectos[0].name}")
        if crudos:
            self.v_raw.set(str(crudos[0]))
            cargados.append(f"crudo: {crudos[0].name}")
        if srts:
            # El guion es el SRT con menos cues; si hay otro, es el corte manual.
            srts.sort(key=lambda p: (_cues(p), p.name))
            self.v_guion.set(str(srts[0]))
            cargados.append(f"guion: {srts[0].name}")
            if len(srts) >= 2:
                self.v_ref.set(str(srts[-1]))
                cargados.append(f"referencia: {srts[-1].name}")
        self.v_status.set("Archivos cargados por arrastre.")
        self._log("Arrastraste: " + "  |  ".join(cargados))

    # ── resolve / hilos ────────────────────────────────────────
    def _probe_resolve(self):
        if self.sesion.dry_run:
            self.q.put(("log", "[dry-run] No se usa Resolve: cortes de ejemplo."))
            return
        try:
            app = resolve_api.conectar(intentos=1, espera=0, registrar=lambda _m: None)
            self.q.put(("resolve", bool(app)))
        except Exception as exc:
            self.q.put(("sin_resolve", str(exc)))

    def _requiere_resolve(self):
        if self.sesion.dry_run:
            self._log("Aviso: estás en --dry-run, esta acción no usa Resolve.")
            return False
        if self.resolve_ok is False:
            self._log(
                "Sin Resolve: abrí DaVinci con un proyecto y una timeline. "
                "El resto del flujo (feedback y archivos) sigue disponible."
            )
            return False
        return True

    def _run(self, funcion, *args):
        if self.busy:
            return
        self.busy = True
        for btn in self.botones:
            btn.set_enabled(False)
        threading.Thread(
            target=self._trabajar, args=(funcion, args), daemon=True
        ).start()

    def _trabajar(self, funcion, args):
        try:
            funcion(*args)
        except Exception:
            self.q.put(("error", traceback.format_exc()))
        finally:
            self.q.put(("fin", None))

    # ── acciones ───────────────────────────────────────────────
    def _abrir(self):
        if not self._requiere_resolve():
            return
        self.v_status.set("Abriendo proyecto en DaVinci…")
        self._run(self.sesion.iniciar, self.v_proyecto.get() or None)

    def _duplicar(self):
        if not self._requiere_resolve():
            return
        if not self.sesion._estado:
            self._log("Primero apretá 'Abrir en DaVinci'.")
            return
        self.v_status.set("Duplicando timeline (la original no se toca)…")
        self._run(self.sesion.duplicar_timeline)

    def _traer(self):
        raw, guion = Path(self.v_raw.get()), Path(self.v_guion.get())
        if not raw.is_file() or not guion.is_file():
            messagebox.showerror(
                "Faltan archivos", "Elegí la grabación cruda y el SRT del guion."
            )
            return
        if self.sesion.dry_run or self._requiere_resolve():
            self.v_status.set("Trayendo intento del algoritmo…")
            self._run(self._traer_trabajo, raw, guion)

    def _traer_trabajo(self, raw, guion):
        self.sesion.establecer_referencia(self.v_ref.get() or None)
        cortes = self.sesion.traer_intento(str(raw), str(guion))
        self.sesion.marcar_en_timeline(cortes)
        numero = getattr(self.sesion, "_numero", 0) or self.sesion._siguiente_numero()
        guardado = self.sesion.guardar_intento(cortes, numero)
        self.q.put(("status", f"Intento {guardado['numero']} guardado"))
        self.q.put(
            (
                "log",
                f"Revisá feedback{guardado['numero']}.md en {self.sesion.carpeta}.\n"
                "Escribí tus respuestas ahí y apretá 'Aplicar feedback'.",
            )
        )

    def _feedback(self):
        numero = getattr(self.sesion, "_numero", 0) or self.sesion._siguiente_numero()
        self.v_status.set(f"Leyendo feedback del intento {numero}…")
        self._run(self._feedback_trabajo, numero)

    def _feedback_trabajo(self, numero):
        parametros = self.sesion.aplicar_feedback(numero)
        self.q.put(("status", "Parámetros actualizados"))
        self.q.put(
            (
                "log",
                "Parámetros para el próximo intento:\n"
                + "\n".join(f"  {k}: {v}" for k, v in parametros.items())
                + "\nAhora apretá 'Duplicar timeline' y 'Traer intento' otra vez.",
            )
        )

    def _resumen(self):
        self._run(self.sesion.resumen)

    def _abrir_carpeta(self):
        try:
            subprocess.Popen(["xdg-open", str(self.sesion.carpeta)])
        except OSError as exc:
            self._log(f"No pude abrir la carpeta: {exc}")

    # ── eventos del hilo / log ─────────────────────────────────
    def _poll(self):
        try:
            while True:
                tipo, dato = self.q.get_nowait()
                if tipo == "log":
                    self._log(str(dato))
                elif tipo == "status":
                    self.v_status.set(str(dato))
                elif tipo == "resolve":
                    self.resolve_ok = bool(dato)
                    self._log(
                        "Resolve detectado y listo para scripting."
                        if dato
                        else "Resolve no responde; modo sólo archivos."
                    )
                elif tipo == "sin_resolve":
                    self.resolve_ok = False
                    self._log("Sin Resolve: " + str(dato))
                elif tipo == "error":
                    self._fin()
                    self.v_status.set("Error")
                    self._log(str(dato))
                    messagebox.showerror("Error en el modo práctica", str(dato)[-1200:])
                elif tipo == "fin":
                    self._fin()
        except queue.Empty:
            pass
        self.root.after(120, self._poll)

    def _fin(self):
        self.busy = False
        for btn in self.botones:
            btn.set_enabled(True)

    def _log(self, texto):
        self.log.configure(state="normal")
        self.log.insert("end", str(texto).rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def cerrar(self):
        self.root.destroy()


def main(argv=None):
    p = argparse.ArgumentParser(description="Modo práctica del auto-corte")
    p.add_argument("--dry-run", action="store_true", help="sin Resolve")
    p.add_argument("--raiz", help="carpeta base de la práctica")
    args = p.parse_args(argv)

    root = tkdnd.Tk() if tkdnd else tk.Tk()
    iu.init_fonts(root)
    root.withdraw()
    app = PracticeApp(root, dry_run=args.dry_run)
    if args.raiz:
        app.sesion.raiz = Path(args.raiz).expanduser()
        app.sesion.raiz.mkdir(parents=True, exist_ok=True)
    _registrar_dnd(root, app)
    root.protocol("WM_DELETE_WINDOW", app.cerrar)
    root.update_idletasks()
    root.deiconify()
    app._log(
        "Arrastrá el .drp, la grabación y el SRT a sus campos, o usá los botones '...'.\n"
        "Después: 1) Abrir en DaVinci  2) Duplicar timeline  3) Traer intento\n"
        "4) Revisá los markers en la copia y completá feedback<N>.md\n"
        "5) Aplicar feedback y repetí desde el paso 3."
    )
    root.mainloop()


if __name__ == "__main__":
    main()
