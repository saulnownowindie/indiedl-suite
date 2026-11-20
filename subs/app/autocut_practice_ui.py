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
from tkinter import filedialog, messagebox

import tkinter as tk

import indie_ui as iu
from autocut import practice, resolve_api


class PracticeApp:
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
        self.botones = []
        self.btn_abrir = self._boton(foot, "Abrir en DaVinci", self._abrir, True)
        self.btn_dup = self._boton(foot, "Duplicar timeline", self._duplicar)
        self.btn_intento = self._boton(foot, "Traer intento", self._traer)
        self.btn_feedback = self._boton(foot, "Aplicar feedback", self._feedback)
        self.btn_resumen = self._boton(foot, "Resumen", self._resumen, kind="chip")
        self.btn_carpeta = self._boton(
            foot, "Abrir carpeta", self._abrir_carpeta, kind="chip"
        )

    def _boton(self, parent, texto, comando, principal=False, kind="dark"):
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
    def _elegir_proyecto(self):
        p = filedialog.askopenfilename(
            title="Proyecto de Resolve (.drp)",
            filetypes=[("DaVinci Resolve", "*.drp"), ("Todos", "*.*")],
        )
        if p:
            self.v_proyecto.set(p)

    def _elegir_raw(self):
        p = filedialog.askopenfilename(
            title="Grabación cruda",
            filetypes=[
                ("Audio o vídeo", "*.wav *.mp4 *.mkv *.mov *.flac *.mp3"),
                ("Todos", "*.*"),
            ],
        )
        if p:
            self.v_raw.set(p)

    def _elegir_guion(self):
        p = filedialog.askopenfilename(
            title="Guion (SRT)", filetypes=[("Subtítulos", "*.srt"), ("Todos", "*.*")]
        )
        if p:
            self.v_guion.set(p)

    def _elegir_ref(self):
        p = filedialog.askopenfilename(
            title="SRT del corte manual",
            filetypes=[("Subtítulos", "*.srt"), ("Todos", "*.*")],
        )
        if p:
            self.v_ref.set(p)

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

    root = tk.Tk()
    iu.init_fonts(root)
    root.withdraw()
    app = PracticeApp(root, dry_run=args.dry_run)
    if args.raiz:
        app.sesion.raiz = Path(args.raiz).expanduser()
        app.sesion.raiz.mkdir(parents=True, exist_ok=True)
    root.protocol("WM_DELETE_WINDOW", app.cerrar)
    root.update_idletasks()
    root.deiconify()
    app._log(
        "1) Abrir en DaVinci  2) Duplicar timeline  3) Traer intento\n"
        "4) Revisá los markers en la copia y completá feedback<N>.md\n"
        "5) Aplicar feedback y repetí desde el paso 3."
    )
    root.mainloop()


if __name__ == "__main__":
    main()
