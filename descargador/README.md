# Indie Now DL — descargador

Descarga videos, audios e imágenes de YouTube, Instagram, TikTok, X/Twitter y
Pinterest, y los deja listos para editar (incluye opción PCM para Resolve).

## Instalar (Windows)

```bat
INSTALAR.bat
```

El instalador crea `%LOCALAPPDATA%\IndieDL\venv`, instala `requirements.txt`,
copia la app y la extensión, registra el protocolo `ytdl://`, crea los
accesos directos y agenda la tarea programada de refresco de cookies.

## Cookies de YouTube automáticas

La app no lee las cookies de YouTube en vivo del navegador: usa un archivo
propio (`app/yt_cookies.py`), filtrado a los dominios de YouTube/Google y sin
los tokens rotativos (`PSIDTS`) que activan SABR. Esto evita "Sign in to
confirm you're not a bot" y "Requested format is not available" aunque el
navegador esté abierto.

- `app/refresh_yt_cookies.py`: refresco silencioso (lo llama la tarea).
- `instalar_tarea.bat` + `refresh_yt_cookies.task.xml`: tarea programada que
  refresca a las 04:00 y al iniciar sesión. El instalador la registra solo;
  si falta, ejecutá este .bat como administrador.
- Estado manual: `python yt_cookies.py` (en la carpeta de la app).
- En Linux el mismo módulo funciona nativo (llavero/KWallet para Chromium,
  sqlite plano para Zen/Firefox) y la tarea equivale al temporizador systemd
  `indiedl-cookies.timer` de la carpeta `cachyos/`.

## Ejecutar

- **Iniciar IndieDL.bat**, o
- el acceso directo **Indie Now DL** del Escritorio.

## Extensión de navegador

Después de instalar:

1. Abrí `chrome://extensions` (o `edge://extensions`).
2. Activá **Modo de desarrollador**.
3. **Cargar descomprimida** → `%LOCALAPPDATA%\IndieDL\browser-extension`.

La extensión agrega una barra en YouTube, Instagram, TikTok, X y Pinterest y
manda las descargas a la app por `ytdl://`.

## Archivos

| Archivo | Para qué sirve |
|---|---|
| `app/indiedl.py` | Punto de entrada |
| `app/indiedl_core.py` | Configuración, cookies, descarga y utilidades |
| `app/indiedl_ui.py` | Interfaz CustomTkinter |
| `app/launcher.pyw` | Lanzador (corrige la etiqueta de integridad de Windows) |
| `app/analizar_media.py` | Diagnóstico de un video para Resolve |
| `app/yt_cookies.py` | Cookies de YouTube: archivo propio multiplataforma |
| `app/refresh_yt_cookies.py` | Refresco silencioso para la tarea programada |
| `installer/instalar.ps1` | Instalador automático |
| `browser-extension/` | Extensión Chrome/Edge |

## Datos locales

`config.json`, los cookies y los logs **no** se versionan. La app los crea en
`%LOCALAPPDATA%\IndieDL`. Hay un `config.example.json` como referencia.
