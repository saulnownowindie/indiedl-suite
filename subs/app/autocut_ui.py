"""Ventana de Auto-corte con la misma interfaz que el resto de Indie Now.

Sin comandos: elegís el crudo, el guion y (opcional) un SRT de referencia,
apretás "HACER CORTES" y la app transcribe, alinea, elige tomas reales y
escribe los cortes en la carpeta de salida.
"""

import json
import queue
import re
import threading
import traceback
from pathlib import Path
from tkinter import messagebox

import tkinter as tk

import indie_ui as iu
import selector_archivos as sel
from autocut import pipeline, transcribir

try:
    import tkinterdnd2 as tkdnd
except Exception:  # el drag&drop es opcional; la ventana sigue funcionando
    tkdnd = None

AUDIO_VIDEO = {".wav", ".mp4", ".mkv", ".mov", ".flac", ".mp3", ".m4a", ".webm"}


class AutoCutApp:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        self.result = None
        root.title("Indie Now · Auto-corte")
        root.geometry("940x720")
        root.minsize(820, 620)
        root.configure(bg=iu.BG)
        iu.apply_window_icon(root)
        self._build()
        self._poll()

    # ── interfaz ───────────────────────────────────────────────
    def _build(self):
        root = self.root
        head = tk.Frame(root, bg=iu.BG)
        head.pack(fill="x", padx=28, pady=(22, 10))
        tk.Label(
            head, text="AUTO-CORTE", bg=iu.BG, fg=iu.YEL, font=(iu.F_BLACK, 22)
        ).pack(side="left")
        tk.Label(
            head,
            text="  ·  el audio manda los tiempos, el guion el texto",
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
            b, text="ARCHIVOS", bg=iu.SURFACE, fg=iu.YEL, font=(iu.F_SEMI, 12)
        ).pack(anchor="w", pady=(0, 10))
        self.v_raw = tk.StringVar()
        self.v_guion = tk.StringVar()
        self.v_ref = tk.StringVar()
        self.v_out = tk.StringVar()
        self._fila(b, "Grabación cruda (wav o vídeo)", self.v_raw, self._elegir_raw)
        self._fila(
            b, "Guion (SRT con el texto final)", self.v_guion, self._elegir_guion
        )
        self._fila(
            b, "SRT de referencia (opcional, para medir)", self.v_ref, self._elegir_ref
        )
        self._fila(b, "Carpeta de salida", self.v_out, self._elegir_salida)

        opts = iu.Rounded(inner, pad=16)
        opts.pack(fill="x", padx=12, pady=10)
        ob = opts.body
        tk.Label(
            ob, text="OPCIONES", bg=iu.SURFACE, fg=iu.YEL, font=(iu.F_SEMI, 12)
        ).pack(anchor="w", pady=(0, 8))
        self.v_calidad = tk.BooleanVar(value=True)
        self.v_reusar = tk.BooleanVar(value=True)
        iu.BrandCheck(
            ob,
            "Elegir la toma real (nivel, ritmo y pausas)",
            self.v_calidad,
            bg=iu.SURFACE,
        ).pack(anchor="w")
        iu.BrandCheck(
            ob, "Reutilizar la transcripción si ya existe", self.v_reusar, bg=iu.SURFACE
        ).pack(anchor="w")

        proc = iu.Rounded(inner, pad=16)
        proc.pack(fill="both", expand=True, padx=12, pady=10)
        pb = proc.body
        tk.Label(
            pb, text="PROCESO", bg=iu.SURFACE, fg=iu.YEL, font=(iu.F_SEMI, 12)
        ).pack(anchor="w", pady=(0, 8))
        self.meter = iu.Meter(pb, bg=iu.SURFACE)
        self.meter.pack(fill="x", pady=(0, 10))
        self.v_status = tk.StringVar(value="Listo para empezar.")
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
        self.btn = iu.BrandButton(
            foot,
            text="HACER CORTES",
            command=self._iniciar,
            height=48,
            font=(iu.F_BLACK, 13),
            bg=iu.BG,
        )
        self.btn.pack(side="left")
        self.btn_open = iu.BrandButton(
            foot,
            text="Abrir carpeta",
            command=self._abrir,
            kind="chip",
            height=48,
            font=(iu.F_SEMI, 12),
            bg=iu.BG,
        )
        self.btn_open.set_enabled(False)
        self.btn_open.pack(side="left", padx=10)
        tk.Label(
            foot,
            text="Genera cortes.srt, cortes.csv, cortes.json e informe.txt",
            bg=iu.BG,
            fg=iu.DIM,
            font=(iu.F_BODY, 10),
        ).pack(side="left", padx=12)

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

    # ── selección de archivos ──────────────────────────────────
    def _cancelado(self):
        self.v_status.set("Cancelado: volvemos al menú, no cambió nada.")
        self._log("Selector cancelado: los archivos quedaron como estaban.")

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
        if not p:
            self._cancelado()
            return
        self.v_raw.set(p)
        if not self.v_out.get():
            self.v_out.set(str(Path(p).with_name(Path(p).stem + "_Cortes-Auto")))

    def _elegir_guion(self):
        p = sel.elegir_archivo(
            "Guion (SRT)",
            [("Subtítulos", "*.srt"), ("Todos", "*.*")],
            self.v_guion.get(),
            self.root,
        )
        if p:
            self.v_guion.set(p)
            if not self.v_out.get():
                self.v_out.set(str(Path(p).with_name(Path(p).stem + "_Cortes-Auto")))
        else:
            self._cancelado()

    def _elegir_ref(self):
        p = sel.elegir_archivo(
            "SRT de referencia",
            [("Subtítulos", "*.srt"), ("Todos", "*.*")],
            self.v_ref.get(),
            self.root,
        )
        if p:
            self.v_ref.set(p)
        else:
            self._cancelado()

    def _elegir_salida(self):
        p = sel.elegir_carpeta("Carpeta de salida", self.v_out.get(), self.root)
        if p:
            self.v_out.set(p)
        else:
            self._cancelado()

    # ── motor ──────────────────────────────────────────────────
    def _iniciar(self):
        if self.busy:
            return
        raw, guion = Path(self.v_raw.get()), Path(self.v_guion.get())
        if not raw.is_file():
            messagebox.showerror(
                "Falta la grabación", "Elegí el archivo crudo (wav o vídeo)."
            )
            return
        if not guion.is_file():
            messagebox.showerror("Falta el guion", "Elegí el SRT con el texto final.")
            return
        salida = Path(self.v_out.get() or raw.with_name(raw.stem + "_Cortes-Auto"))
        salida.mkdir(parents=True, exist_ok=True)
        self.busy = True
        self.btn.set_enabled(False)
        self.btn_open.set_enabled(False)
        self.meter.set(0.05, animate=False)
        self.v_status.set("Transcribiendo...")
        self._log(
            "Iniciando auto-corte. Esto puede tardar unos minutos la primera vez."
        )
        threading.Thread(
            target=self._trabajar,
            args=(
                raw,
                guion,
                salida,
                Path(self.v_ref.get()) if self.v_ref.get() else None,
            ),
            daemon=True,
        ).start()

    def _trabajar(self, raw, guion, salida, ref):
        try:
            salida.mkdir(parents=True, exist_ok=True)
            words_json = salida / "palabras.json"
            if self.v_reusar.get() and words_json.is_file():
                self.q.put(("log", "Usando transcripción guardada en palabras.json"))
            else:
                self.q.put(("status", "Transcribiendo con Whisper (GPU)..."))
                self.q.put(("progress", 0.25))
                words = transcribir.transcribir(str(raw))
                words_json.write_text(
                    json.dumps(words, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                self.q.put(("log", f"Transcripción: {len(words)} palabras"))
            self.q.put(("status", "Alineando guion y eligiendo tomas..."))
            self.q.put(("progress", 0.65))
            resultado = pipeline.run(
                str(raw),
                str(words_json),
                str(guion),
                str(salida),
                ref=str(ref) if ref and ref.is_file() else None,
                usar_calidad=self.v_calidad.get(),
            )
            self.q.put(("progress", 1.0))
            self.q.put(("done", (resultado, salida)))
        except Exception:
            self.q.put(("error", traceback.format_exc()))

    # ── eventos del hilo ───────────────────────────────────────
    def _poll(self):
        try:
            while True:
                tipo, dato = self.q.get_nowait()
                if tipo == "log":
                    self._log(str(dato))
                elif tipo == "status":
                    self.v_status.set(str(dato))
                elif tipo == "progress":
                    self.meter.set(float(dato))
                elif tipo == "error":
                    self._fin()
                    self.v_status.set("Error")
                    self._log(str(dato))
                    messagebox.showerror("Error en el auto-corte", str(dato)[-1200:])
                elif tipo == "done":
                    self._fin()
                    resultado, salida = dato
                    self.v_status.set("Listo")
                    self._log(resultado["informe"])
                    self._log(f"Salida: {salida}")
                    self.btn_open.set_enabled(True)
                    messagebox.showinfo(
                        "Auto-corte listo",
                        f"{resultado['cortes']} cortes generados.\n\n"
                        f"{resultado['informe']}\n\n"
                        f"Carpeta: {salida}",
                    )
        except queue.Empty:
            pass
        self.root.after(120, self._poll)

    def _fin(self):
        self.busy = False
        self.btn.set_enabled(True)

    def _log(self, texto):
        self.log.configure(state="normal")
        self.log.insert("end", str(texto).rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _abrir(self):
        carpeta = self.v_out.get()
        if carpeta and Path(carpeta).is_dir():
            import subprocess

            subprocess.Popen(["xdg-open", carpeta])

    def cerrar(self):
        self.root.destroy()

    # ── arrastrar y soltar ─────────────────────────────────────
    def _soltar(self, datos):
        """Archivos arrastrados: crudo → busca guion y arranca solo."""
        try:
            archivos = list(self.root.tk.splitlist(datos))
        except Exception:
            archivos = [str(datos)]
        archivos = [a for a in archivos if a]
        if not archivos:
            return
        crudo = guion = None
        srts = []
        for a in archivos:
            p = Path(a.strip("{}"))
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext in AUDIO_VIDEO and crudo is None:
                crudo = p
            elif ext == ".srt":
                srts.append(p)
            elif ext == ".json" and p.name == "palabras.json" and not self.v_out.get():
                self.v_out.set(str(p.parent))
        if srts:
            # El guion es el SRT con MENOS cues (frases); el de más cues es el
            # corte manual, que sirve como referencia para medir el WER.
            srts.sort(key=lambda p: (_cues(p), p.name))
            guion = srts[0]
            if len(srts) >= 2:
                self.v_ref.set(str(srts[-1]))
                self._log(f"Referencia detectada: {srts[-1].name}")
        if crudo:
            self.v_raw.set(str(crudo))
            if not self.v_out.get():
                self.v_out.set(str(crudo.with_name(crudo.stem + "_Cortes-Auto")))
            if guion is None:
                guion = self._buscar_guion(crudo)
            if guion:
                self.v_guion.set(str(guion))
                self._log(f"Arrastrado: {crudo.name}  |  Guion detectado: {guion.name}")
                self.root.after(150, self._iniciar)
            else:
                self.v_status.set("Arrastraste el crudo: elegí el SRT del guion.")
                self._log(
                    "No encontré un SRT junto al crudo. Elegí el guion y apretá HACER CORTES."
                )
        elif guion:
            self.v_guion.set(str(guion))
            if not self.v_out.get():
                self.v_out.set(str(guion.with_name(guion.stem + "_Cortes-Auto")))
            self.v_status.set("Guion cargado: arrastrá también la grabación cruda.")
        else:
            self._log(
                "Soltaste archivos que no reconocí. Arrastrá un wav/mp4 o un .srt."
            )

    def _buscar_guion(self, crudo):
        carpeta = crudo.parent
        # Primero los agrupados en frases (_ES), luego cualquier SRT con
        # menos cues: el SRT del mismo nombre suele ser el CORTE MANUAL.
        candidatos = [
            carpeta / f"{crudo.stem}_ES.srt",
            *sorted(carpeta.glob("*_ES.srt")),
            carpeta / f"{crudo.stem}.srt",
            *sorted(carpeta.glob("*.srt")),
        ]
        vistos, validos = set(), []
        for c in candidatos:
            if c.is_file() and c not in vistos:
                vistos.add(c)
                validos.append(c)
        if not validos:
            return None
        return min(validos, key=lambda p: (_cues(p), p.name != f"{crudo.stem}_ES.srt"))


def _cues(path):
    """Cantidad de cues de un SRT (para distinguir guion de corte manual)."""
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


def main():
    root = tkdnd.Tk() if tkdnd else tk.Tk()
    iu.init_fonts(root)
    root.withdraw()
    app = AutoCutApp(root)
    _registrar_dnd(root, app)
    root.protocol("WM_DELETE_WINDOW", app.cerrar)
    root.update_idletasks()
    root.deiconify()
    root.attributes("-alpha", 0.0)
    root.after(60, lambda: root.attributes("-alpha", 1.0))
    app._log(
        "Arrastrá la grabación cruda acá y arranca sola. También podés elegir\n"
        "los archivos a mano y apretar HACER CORTES."
    )
    root.mainloop()


if __name__ == "__main__":
    main()
