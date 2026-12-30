"""Descargador de playlists / canciones para IndieNow.

Interfaz simple para pegar una o varias URLs de YouTube/YouTube Music (u otro
sitio compatible con yt-dlp) y descargar cada canción como archivo MP3 separado.

Usalo solo con contenido que tengas derecho o licencia para descargar/repetir.
El script no comprueba derechos: la responsabilidad es del usuario.
"""

from __future__ import annotations

import argparse
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog as tkfiledialog
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yt_dlp


APP_DIR = Path(__file__).resolve().parent
QUALITY = {
    "alta": 0,       # VBR alto
    "basica": 5,     # ~128 kbps
}
DEFAULT_FOLDER = Path.home() / "Music" / "IndieNow_Playlists"


def log(msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def find_cookie() -> str | None:
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "IndieDL" / "youtube_cookies.txt",
        Path.home() / ".local" / "share" / "IndieDL" / "youtube_cookies.txt",
        APP_DIR / "youtube_cookies.txt",
        APP_DIR.parent / "youtube_cookies.txt",
    ]
    for p in candidates:
        try:
            if p.is_file() and p.stat().st_size > 0:
                return str(p)
        except OSError:
            pass
    return None


def clean_folder_name(name: str) -> str:
    name = (name or "").strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:160] or "Descarga"


def parse_urls(text: str) -> list[str]:
    urls: list[str] = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line not in urls:
            urls.append(line)
    return urls


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Descargar playlists/canciones como MP3 separados.")
    p.add_argument("--urls", help="URLs separadas por salto de línea.")
    p.add_argument("--urls-file", help="Archivo con una URL por línea.")
    p.add_argument("--folder", help="Carpeta raíz de salida.")
    p.add_argument("--quality", choices=["alta", "basica"], default="alta")
    p.add_argument("--max", type=int, default=0, help="Máximo de canciones por playlist (0 = todas).")
    p.add_argument("--force", action="store_true", help="Ignorar el archivo de archivado y sobrescribir.")
    p.add_argument("--list", action="store_true", help="Solo listar las canciones, sin descargar.")
    p.add_argument("--download", action="store_true", help="Descargar (si no se indica, abre la interfaz).")
    return p.parse_args()


def js_runtimes_opts() -> dict[str, Any]:
    """yt-dlp solo habilita deno por defecto; agregamos node/bun si están.

    Sin un runtime de JS, yt-dlp no puede resolver el desafío de YouTube y
    a veces solo ve miniaturas en vez de formatos de audio.
    """
    import shutil
    for name, cmds in (("node", ("node", "/usr/bin/node", "/usr/local/bin/node")),
                      ("bun", ("bun",)), ("deno", ("deno",))):
        for cmd in cmds:
            path = shutil.which(cmd)
            if path:
                return {name: {"path": path}}
    return {}


def make_opts(quality: str, folder: Path, max_songs: int, force: bool,
              cookie: str | None, outtmpl: str) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "outtmpl": outtmpl,
        "paths": {"home": str(folder), "temp": tempfile.gettempdir()},
        "noplaylist": False,
        "ignoreerrors": True,
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": QUALITY.get(quality, 0),
        }],
        "retries": 10,
        "fragment_retries": 10,
        "extractor_retries": 3,
        "concurrent_fragment_downloads": 8,
        "sleep_interval": 2,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "overwrites": bool(force),
    }
    if max_songs and max_songs > 0:
        opts["playlistend"] = max_songs
    if cookie:
        opts["cookiefile"] = cookie
    js = js_runtimes_opts()
    if js:
        opts["js_runtimes"] = js
    if not force:
        opts["download_archive"] = str(folder / f".archive-{quality}.txt")
    return opts


class PrintQueue:
    def put(self, ev) -> None:
        kind = ev[0]
        if kind == "log":
            print(ev[1], flush=True)
        elif kind == "status":
            print(f"  {ev[1]}", flush=True)
        elif kind == "progress":
            pct, idx, total_items = ev[1], ev[2], ev[3]
            if idx and total_items:
                print(f"  cancion {idx}/{total_items} ({pct:.0%})", flush=True)
        elif kind == "done":
            print(ev[1], flush=True)


class GuiLogger:
    def __init__(self, q: queue.Queue, errors: list[str] | None = None) -> None:
        self.q = q
        self.errors = errors if errors is not None else []

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        self.q.put(("log", "Aviso: " + str(msg).strip()))

    def error(self, msg: str) -> None:
        self.errors.append(str(msg))
        self.q.put(("log", "Error: " + str(msg).strip()))


def extract_info(url: str, cookie: str | None, flat: bool) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": bool(flat),
    }
    if cookie:
        opts["cookiefile"] = cookie
    js = js_runtimes_opts()
    if js:
        opts["js_runtimes"] = js
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=False)
    return info or {}


def is_youtube_url(url: str) -> bool:
    host = urlparse(url).netloc.lower().split("@")[-1].split(":")[0]
    return host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")


def list_info(url: str, cookie: str | None) -> dict[str, Any]:
    # YouTube ya trae títulos en el listado plano; otros sitios necesitan
    # la metadata completa para que la lista muestre el nombre de cada canción.
    return extract_info(url, cookie, flat=is_youtube_url(url))


def playlist_parts(info: dict[str, Any]) -> tuple[bool, str, list[dict[str, Any]], int]:
    entries = info.get("entries")
    if entries is not None:
        try:
            entries = list(entries)
        except TypeError:
            entries = []
    is_playlist = bool(entries) or bool(info.get("playlist_id"))
    title = (
        info.get("playlist_title")
        or (entries[0].get("playlist_title") if entries and isinstance(entries[0], dict) else None)
        or info.get("title")
        or "Descarga"
    )
    return is_playlist, str(title), (entries or []), len(entries or []) or (1 if not entries else 0)


def download_one(
    url: str,
    root: Path,
    quality: str,
    max_songs: int,
    force: bool,
    cookie: str | None,
    q: queue.Queue,
) -> tuple[Path, int]:
    q.put(("log", f"Revisando {url}…"))
    info = list_info(url, cookie)
    is_playlist, title, entries, count = playlist_parts(info)
    folder = root / clean_folder_name(title)
    folder.mkdir(parents=True, exist_ok=True)

    if is_playlist:
        q.put(("log", f"«{title}»: {count} canciones. Carpeta: {folder}"))
        if max_songs and max_songs > 0:
            q.put(("log", f"Se descargarán como máximo las {max_songs} primeras."))
    else:
        q.put(("log", f"«{title}»: 1 video. Carpeta: {folder}"))
        q.put(("log", "Aviso: esto no es una playlist; se guarda como un solo archivo. "
                    "Si es una pista continua, no se puede separar en canciones automáticamente."))

    outtmpl = ("%(playlist_index)03d - %(title)s.%(ext)s"
               if is_playlist else "%(title)s.%(ext)s")
    archive = folder / f".archive-{quality}.txt"
    force_eff = force or (not archive.exists() and any(
        p.is_file() and p.suffix.lower() == ".mp3" for p in folder.rglob("*")
    ))
    opts = make_opts(quality, folder, max_songs, force_eff, cookie, outtmpl)
    errors: list[str] = []
    logger = GuiLogger(q, errors)
    opts["logger"] = logger

    def hook(d: dict[str, Any]) -> None:
        if d.get("status") == "downloading":
            info_d = d.get("info_dict") or {}
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            pct = (done / total) if total else 0.0
            idx = info_d.get("playlist_index")
            total_items = info_d.get("playlist_count")
            q.put(("progress", pct, idx, total_items))
        elif d.get("status") == "finished":
            q.put(("log", "Canción descargada/convertida."))

    def pp_hook(d: dict[str, Any]) -> None:
        if d.get("status") != "started":
            return
        name = d.get("postprocessor", "")
        if "ExtractAudio" in name:
            q.put(("log", "Convirtiendo a MP3…"))
        elif "MoveFiles" in name:
            q.put(("log", "Guardando archivo…"))

    opts["progress_hooks"] = [hook]
    opts["postprocessor_hooks"] = [pp_hook]

    q.put(("status", "Descargando…"))
    with yt_dlp.YoutubeDL(opts) as y:
        y.download([url])
    media = [p for p in folder.rglob("*")
             if p.is_file() and p.stat().st_size > 0 and p.suffix.lower() == ".mp3"]
    if not media:
        raise RuntimeError("yt-dlp terminó pero no generó archivos de audio. Revisá el log/cookies.")
    expected = count if not (is_playlist and max_songs > 0) else min(max_songs, count)
    if len(media) >= expected:
        return folder, count

    # Si faltan, separar lo que YouTube no tiene disponible de los verdaderos
    # errores (red, formato, etc.) para no marcar la URL entera como fallida.
    archive_ids: set[str] = set()
    if archive.exists():
        for line in archive.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                archive_ids.add(parts[1])

    if not archive_ids:
        q.put(("log", f"Descargadas {len(media)} de {expected} (sin archivado para detallar faltantes)."))
        return folder, count

    pos_by_id: dict[str, int] = {}
    for n, e in enumerate(entries, 1):
        if isinstance(e, dict) and e.get("id"):
            pos_by_id.setdefault(e["id"], n)

    missing = [e for e in entries if isinstance(e, dict) and e.get("id") not in archive_ids]
    blob = "\n".join(errors)
    unavailable: list[dict] = []
    other: list[dict] = []
    for e in missing:
        eid = e.get("id")
        if eid and eid in blob and "Video unavailable" in blob:
            unavailable.append(e)
        else:
            other.append(e)

    def label(e: dict) -> str:
        eid = e.get("id")
        idx = e.get("playlist_index") or e.get("index") or pos_by_id.get(eid, "?")
        return f"{idx}. {e.get('title') or eid}"

    if unavailable and not other:
        names = "; ".join(label(e) for e in unavailable[:20])
        if len(unavailable) > 20:
            names += f" … y {len(unavailable) - 20} más"
        q.put(("log", f"Descargadas {len(media)} de {expected}. "
                     f"No disponibles en YouTube ({len(unavailable)}): {names}"))
        return folder, count

    q.put(("log", f"Descargadas {len(media)} de {expected}; faltan {len(missing)}."))
    for e in other[:20]:
        q.put(("log", f"Error en {label(e)}"))
    if len(other) > 20:
        q.put(("log", f"… y {len(other) - 20} errores más."))
    raise RuntimeError(
        f"Se esperaban {expected} archivo(s) y solo se generaron {len(media)}. "
        "Revisá el log para ver cuáles fallaron y por qué."
    )


class PlaylistApp:
    def __init__(self) -> None:
        self.q: queue.Queue = queue.Queue()
        self.cookie = find_cookie()
        self.busy = False

        self.root = None
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")
        self.root = ctk.CTk()
        self.root.title("IndieNow · Playlist / canciones")
        self.root.geometry("960x760")
        self.root.minsize(820, 640)

        outer = ctk.CTkFrame(self.root, fg_color="#0A0D10")
        outer.pack(fill="both", expand=True, padx=16, pady=16)

        head = ctk.CTkFrame(outer, fg_color="transparent")
        head.pack(fill="x")
        ctk.CTkLabel(head, text="Descargar playlists / canciones", font=("Segoe UI Black", 22),
                     text_color="#FFF333").pack(anchor="w")
        ctk.CTkLabel(head, text="Cada canción queda como MP3 separado. Usalo solo con contenido autorizado.",
                     font=("Segoe UI", 11), text_color="#AAB4BE").pack(anchor="w", pady=(2, 8))

        card = ctk.CTkFrame(outer, fg_color="#12181E", corner_radius=12)
        card.pack(fill="x", pady=(0, 10))

        ctk.CTkLabel(card, text="Pegá una o varias URLs (una por línea)", font=("Segoe UI", 13, "bold"),
                     text_color="#F4F6F8").pack(anchor="w", padx=14, pady=(12, 4))
        self.urls_text = ctk.CTkTextbox(card, height=9, font=("Segoe UI", 12),
                                         fg_color="#0B0F13", border_color="#2B333C",
                                         text_color="#E6E9EC")
        self.urls_text.pack(fill="both", expand=True, padx=14, pady=(0, 10))

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(0, 12))

        ctk.CTkLabel(row, text="Calidad", font=("Segoe UI", 12, "bold")).grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.calidad = ctk.CTkComboBox(row, values=["Alta MP3", "Básica MP3"], width=150,
                                       font=("Segoe UI", 12))
        self.calidad.set("Alta MP3")
        self.calidad.grid(row=0, column=1, sticky="w", padx=(0, 18))

        ctk.CTkLabel(row, text="Máx. canciones", font=("Segoe UI", 12, "bold")).grid(row=0, column=2, sticky="w", padx=(0, 8))
        self.max_entry = ctk.CTkEntry(row, width=80, font=("Segoe UI", 12), fg_color="#0B0F13",
                                      border_color="#2B333C", text_color="#E6E9EC")
        self.max_entry.insert(0, "0")
        self.max_entry.grid(row=0, column=3, sticky="w", padx=(0, 18))

        self.force = ctk.CTkCheckBox(row, text="Forzar (sobrescribir)", font=("Segoe UI", 11),
                                     text_color="#AAB4BE", fg_color="#1B232B",
                                     border_color="#2B333C", hover_color="#25303A")
        self.force.grid(row=0, column=4, sticky="w")

        folder_row = ctk.CTkFrame(card, fg_color="transparent")
        folder_row.pack(fill="x", padx=14, pady=(0, 12))
        ctk.CTkLabel(folder_row, text="Carpeta", font=("Segoe UI", 12, "bold")).pack(side="left", padx=(0, 8))
        self.folder_var = tk.StringVar(value=str(DEFAULT_FOLDER))
        self.folder_entry = ctk.CTkEntry(folder_row, textvariable=self.folder_var, font=("Segoe UI", 12),
                                         fg_color="#0B0F13", border_color="#2B333C",
                                         text_color="#E6E9EC")
        self.folder_entry.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(folder_row, text="Elegir", width=90, command=self.choose_folder,
                      font=("Segoe UI", 12)).pack(side="left", padx=(10, 0))

        actions = ctk.CTkFrame(outer, fg_color="transparent")
        actions.pack(fill="x", pady=(0, 8))
        self.btn_list = ctk.CTkButton(actions, text="Ver canciones", height=38, width=180,
                                     command=self.verify_list, font=("Segoe UI", 13, "bold"))
        self.btn_list.pack(side="left")
        self.btn_dl = ctk.CTkButton(actions, text="Descargar", height=38, width=180,
                                   command=self.start_download, font=("Segoe UI", 13, "bold"),
                                   fg_color="#FFF333", text_color="#0A0D10", hover_color="#FFE600")
        self.btn_dl.pack(side="left", padx=10)
        ctk.CTkButton(actions, text="Abrir carpeta", height=38, width=150,
                      command=self.open_folder, font=("Segoe UI", 12)).pack(side="left")

        progress_row = ctk.CTkFrame(outer, fg_color="transparent")
        progress_row.pack(fill="x", pady=(0, 6))
        self.progress = ctk.CTkProgressBar(progress_row, height=12)
        self.progress.pack(side="left", fill="x", expand=True)
        self.progress.set(0)
        self.status_var = tk.StringVar(value="Listo.")
        ctk.CTkLabel(progress_row, textvariable=self.status_var, font=("Segoe UI", 11),
                     text_color="#AAB4BE", width=260, anchor="e").pack(side="left", padx=(12, 0))

        self.log_text = ctk.CTkTextbox(outer, height=22, font=("Segoe UI", 11),
                                       fg_color="#0B0F13", border_color="#2B333C",
                                       text_color="#D7DCE1", wrap="word")
        self.log_text.pack(fill="both", expand=True)
        self.log_text.configure(state="disabled")

        self._log("Listo. Pegá las URLs y elegí calidad/carpeta.")
        self.root.after(100, self._poll)

    def _log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{ts}] {msg}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.btn_list.configure(state=state)
        self.btn_dl.configure(state=state)
        if busy:
            self.btn_dl.configure(text="DESCARGANDO…")

    def _poll(self) -> None:
        try:
            while True:
                ev = self.q.get_nowait()
                kind = ev[0]
                if kind == "log":
                    self._log(ev[1])
                elif kind == "status":
                    self.status_var.set(ev[1])
                elif kind == "progress":
                    pct, idx, total_items = ev[1], ev[2], ev[3]
                    try:
                        self.progress.set(max(0.0, min(1.0, float(pct))))
                    except Exception:
                        pass
                    if idx and total_items:
                        self.status_var.set(f"Canción {idx}/{total_items}…")
                elif kind == "done":
                    self._set_busy(False)
                    self.progress.set(1)
                    self.status_var.set("Listo.")
                    self._log(ev[1])
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def choose_folder(self) -> None:
        initial = self.folder_var.get().strip() or str(DEFAULT_FOLDER)
        chosen = tkfiledialog.askdirectory(initialdir=initial, title="Carpeta de salida")
        if chosen:
            self.folder_var.set(chosen)

    def open_folder(self) -> None:
        folder = Path(self.folder_var.get().strip() or DEFAULT_FOLDER)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(folder)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception as e:
            self._log(f"No pude abrir la carpeta: {e}")

    def _read_params(self) -> tuple[list[str], Path, str, int, bool] | None:
        urls = parse_urls(self.urls_text.get("1.0", "end"))
        if not urls:
            self._log("Primero pegá al menos una URL.")
            return None
        try:
            max_songs = int(self.max_entry.get().strip() or "0")
            if max_songs < 0:
                raise ValueError
        except ValueError:
            self._log("El máximo debe ser un número mayor o igual a 0.")
            return None
        folder = Path(self.folder_var.get().strip() or DEFAULT_FOLDER).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            self._log(f"No pude usar la carpeta {folder}: {e}")
            return None
        quality = "alta" if self.calidad.get() == "Alta MP3" else "basica"
        return urls, folder, quality, max_songs, bool(self.force.get())

    def verify_list(self) -> None:
        params = self._read_params()
        if not params:
            return
        urls, root, quality, max_songs, force = params
        self._set_busy(True)
        self.progress.set(0)
        self.status_var.set("Revisando…")
        threading.Thread(target=self._verify_worker, args=(urls, root, max_songs, force), daemon=True).start()

    def _verify_worker(self, urls: list[str], root: Path, max_songs: int, force: bool) -> None:
        total = len(urls)
        try:
            for i, url in enumerate(urls, 1):
                self.q.put(("status", f"Revisando {i}/{total}…"))
                self.q.put(("log", f"URL {i}/{total}: {url}"))
                info = extract_info(url, self.cookie, flat=True)
                is_playlist, title, entries, count = playlist_parts(info)
                self.q.put(("log", f"«{title}»: {count} " + ("canciones" if is_playlist else "video")))
                if is_playlist and max_songs and max_songs > 0:
                    self.q.put(("log", f"Se mostrarán/limitarán a las {max_songs} primeras."))
                limit = len(entries) if entries else 1
                for pos, e in enumerate(entries[: (max_songs if max_songs > 0 else limit)], 1):
                    if isinstance(e, dict):
                        raw = e.get("playlist_index") or e.get("index")
                        idx = pos if raw in (None, "", ".", 0) else raw
                        qtitle = e.get("title") or "-"
                        uploader = e.get("uploader") or e.get("channel") or ""
                        self.q.put(("log", f"  {idx}. {qtitle}" + (f" — {uploader}" if uploader else "")))
                if not entries:
                    self.q.put(("log", "  (un solo video)"))
        except Exception as e:
            self.q.put(("log", f"Error al revisar: {e}"))
        finally:
            self.q.put(("done", "Revisión finalizada."))

    def start_download(self) -> None:
        params = self._read_params()
        if not params:
            return
        urls, root, quality, max_songs, force = params
        self._set_busy(True)
        self.progress.set(0)
        self.status_var.set("Descargando…")
        threading.Thread(target=self._download_worker,
                         args=(urls, root, quality, max_songs, force), daemon=True).start()

    def _download_worker(self, urls: list[str], root: Path, quality: str,
                        max_songs: int, force: bool) -> None:
        total = len(urls)
        ok = 0
        errors = 0
        try:
            for i, url in enumerate(urls, 1):
                self.q.put(("status", f"{i}/{total} preparando…"))
                self.q.put(("log", f"URL {i}/{total}: {url}"))
                try:
                    folder, _ = download_one(url, root, quality, max_songs, force, self.cookie, self.q)
                    ok += 1
                    self.q.put(("log", f"Listo: {folder}"))
                except Exception as e:
                    errors += 1
                    self.q.put(("log", f"Error en {url}: {e}"))
                if i < total:
                    self.q.put(("log", "Pausa de 2 segundos entre URLs."))
                    time.sleep(2)
            self.q.put(("progress", 1.0, None, None))
            self.q.put(("done", f"Finalizado: {ok}/{total} URL(s) procesadas." + (f" {errors} error(es)." if errors else "")))
        except Exception as e:
            self.q.put(("log", f"Error general: {e}"))
            self.q.put(("done", "Terminó con errores."))


def cli_main(args: argparse.Namespace) -> int:
    urls: list[str] = []
    if args.urls:
        urls.extend(parse_urls(args.urls))
    if args.urls_file:
        try:
            urls.extend(parse_urls(Path(args.urls_file).read_text(encoding="utf-8", errors="ignore")))
        except OSError as e:
            log(f"No pude leer el archivo: {e}")
            return 2
    # de-duplicar conservando orden
    seen: set[str] = set()
    urls = [u for u in urls if not (u in seen or seen.add(u))]
    if not urls:
        print("No hay URLs. Abrí la interfaz sin argumentos para usar la ventana gráfica.")
        return 2

    folder = Path(args.folder).expanduser() if args.folder else DEFAULT_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    quality = "alta" if args.quality == "alta" else "basica"
    cookie = find_cookie()
    if not cookie:
        log("Aviso: no encontré youtube_cookies.txt; YouTube puede pedir login/bot.")

    if args.list:
        for i, url in enumerate(urls, 1):
            log(f"URL {i}/{len(urls)}: {url}")
            try:
                info = list_info(url, cookie)
                is_playlist, title, entries, count = playlist_parts(info)
                log(f"«{title}»: {count} " + ("canciones" if is_playlist else "video"))
                for pos, e in enumerate(entries[: (args.max if args.max > 0 else len(entries))], 1):
                    if isinstance(e, dict):
                        raw = e.get("playlist_index") or e.get("index")
                        idx = pos if raw in (None, "", ".", 0) else raw
                        log(f"  {idx}. {e.get('title') or '-'}")
            except Exception as e:
                log(f"Error: {e}")
        return 0

    if not args.download:
        print("Usá --list para revisar o --download para descargar. Sin acción, abre la interfaz gráfica.")
        return 0

    ok = 0
    errors = 0
    for i, url in enumerate(urls, 1):
        log(f"URL {i}/{len(urls)}: {url}")
        try:
            folder_out, _ = download_one(url, folder, quality, args.max, args.force, cookie, PrintQueue())
            ok += 1
            log(f"Listo: {folder_out}")
        except Exception as e:
            errors += 1
            log(f"Error: {e}")
        if i < len(urls):
            time.sleep(2)
    log(f"Finalizado: {ok}/{len(urls)} URL(s) procesadas." + (f" {errors} error(es)." if errors else ""))
    return 0 if errors == 0 else 1


def launch_gui() -> int:
    global ctk
    try:
        import customtkinter as ctk
    except Exception as e:
        print(f"Falta customtkinter. Usá el Python del venv de IndieDL: {e}")
        return 2
    # El global se usa para que la clase resuelva el módulo importado.
    globals()["ctk"] = ctk
    app = PlaylistApp()
    app.root.mainloop()
    return 0


def main() -> int:
    args = parse_args()
    if args.list or args.download or args.urls or args.urls_file:
        return cli_main(args)
    return launch_gui()


if __name__ == "__main__":
    raise SystemExit(main())