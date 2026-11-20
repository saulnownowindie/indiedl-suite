# Indie Now Suite — CachyOS / Arch Linux

Esta carpeta instala la suite completa en **CachyOS** (y cualquier Arch Linux
con `pacman`). Usa las versiones **actuales** de cada app y les aplica parches
de compatibilidad en el momento de instalar; los archivos de Windows del repo
no se tocan.

## Instalación

```bash
cd cachyos
./instalar_todo.sh
```

Eso instala, en orden:

| App | Destino | Lanzador |
|---|---|---|
| Indie Now DL | `~/.local/share/IndieDL` | `indiedl` / menú |
| Indie Now Subtítulos | `~/.local/share/Subs-Now` | `subs-now` / menú / Scripts de Resolve |
| MusoSoup | `~/.local/share/MusoSoup` | `musosoup` / menú |
| Copy Pasta V2 | `.../DaVinciResolve/Fusion/Scripts/Utility/Copy Pasta V2` | Scripts de Resolve |

También podés instalar solo una:

```bash
./descargador/instalar.sh
./subs/instalar.sh
./musosoup/instalar.sh
./copypasta/instalar.sh
```

## Qué instala en el sistema

Con `pacman`:

- `python`, `tk`, `ffmpeg`, `xdg-utils`, `xdg-user-dirs`, `desktop-file-utils`
- `fontconfig`, `ttf-liberation`, `ttf-dejavu`, `noto-fonts`
- `wl-clipboard` y `xclip` (portapapeles de Copy Pasta V2: Wayland y X11)
- `kdialog` (diálogos nativos de KDE; opcional)
- `libreoffice-fresh` (solo para MusoSoup, para convertir `.doc` viejos)

Cada app crea su propio `venv` dentro de su carpeta en `~/.local/share`.

## Qué parchea cada app

> Nota de dependencias: cada instalador crea un `venv` propio por app.
> Solo **Subtítulos** instala `torch`/`onnxruntime`/`ctranslate2` (la
> transcripción). El descargador y MusoSoup instalan wheels livianos y nunca
> fallan por falta de wheels de ML. **Copy Pasta V2** solo instala Pillow.

### Descargador (`descargador/parche.py`)

- Rutas XDG (`~/.local/share/IndieDL`, `~/.cache/IndieDL`) en vez de
  `%LOCALAPPDATA%`.
- Protocolo `ytdl://` → `.desktop` + `xdg-mime` en vez del registro de Windows
  (incluye `indiedl.py --register-only`).
- Perfiles de navegador para cookies: Helium, Chrome, Chromium, Brave, Edge,
  Firefox y Zen.
- `os.startfile` → `xdg-open`.
- Fuentes de Windows → Liberation/DejaVu/Noto.
- `DPAPI` (cifrado de cookies de Instagram) → guardado directo con permisos
  del usuario en Linux.
- Diálogos nativos con `kdialog` (KDE) o `zenity` (GTK), con vuelta a Tkinter.
- `tasklist`/`taskkill` → `psutil`/`ps` + `pkill` (cierre de navegador para
  leer cookies de Instagram; siempre con confirmación en la UI).
- Se evita el `os.chdir()` global a nivel de módulo.

### Cookies de YouTube automáticas (`yt_cookies.py`)

El descargador ya no lee las cookies de YouTube en vivo del navegador: usa un
archivo propio (`~/.local/share/IndieDL/youtube_cookies.txt` en Linux,
`%LOCALAPPDATA%\IndieDL\youtube_cookies.txt` en Windows) filtrado a los
dominios de YouTube/Google y sin los tokens rotativos que activan SABR. Eso
elimina el "Sign in to confirm you're not a bot" y el "Requested format is not
available" aunque el navegador esté abierto.

En Linux el módulo es nativo:

- **Zen / Firefox**: lee `cookies.sqlite` directo (sin cifrar).
- **Chromium (Chrome/Chromium/Brave/Edge/Helium/Vivaldi)**: descifra v10 con
  la clave del llavero (Secret Service / KWallet vía `kwallet-query`) o la
  clave fija `peanuts` de Chromium si no hay llavero.

El refresco automático es un **temporizador de systemd --user**
(`indiedl-cookies.timer`), equivalente a la tarea programada de Windows:

- Corre a los 90 segundos de iniciar sesión y todos los días a las 04:00
  (`Persistent=true`: recupera la corrida si la PC estaba apagada).
- Funciona aunque el navegador esté abierto (lee una copia inmutable de la
  base de cookies).
- Comandos útiles:

```bash
systemctl --user status indiedl-cookies.timer     # agenda
journalctl --user -u indiedl-cookies.service      # registro del último refresco
indiedl-cookies                                   # refresco manual
```

### Subtítulos (`subs/parche.py`)

- DPI y barra de título oscura → no-op fuera de Windows.
- Rutas de scripting de Resolve → `/opt/resolve/Developer/Scripting` y
  `/opt/resolve/libs/Fusion/fusionscript.so`.
- `os.startfile` → `xdg-open`.
- Diálogos de buscar/guardar archivos → selector nativo del escritorio
  (`kdialog` en KDE, `zenity` en GTK) en vez del selector genérico de Tk.
- Fuentes → Liberation/DejaVu/Noto.
- CUDA: agrega `lib/` de los paquetes NVIDIA y `LD_LIBRARY_PATH` en Linux.
- Fallback de reportes de verificación a `$XDG_DATA_HOME` en vez de
  `%LOCALAPPDATA%`.
- **`SubsSaul.py`** se sustituye por `SubsSaul.linux.py`: el original busca
  `.exe` / `pythonw.exe` bajo `%LOCALAPPDATA%` y no puede arrancar la app
  desde la consola de scripting de Resolve en Linux. La versión Linux usa el
  `venv` de la instalación y busca `subtitulos.py` en su propia carpeta.
- Los módulos nuevos (`exportar_textplus.py`, `comparar_srt.py`,
  `benchmark_asr.py`) no llevan parche: son stdlib puro y tienen guards por
  plataforma, así que se copian tal cual y se comprueba que compilen.

### MusoSoup (`musosoup/instalar.sh`)

No necesita parche: la versión actual ya es multiplataforma.

- La interfaz usa fuentes con fallback a Liberation/DejaVu/Noto.
- `.doc` antiguos se convierten con `soffice` (LibreOffice).
- `pywin32` está marcado como dependencia solo de Windows.
- Apertura de archivos/audio con `xdg-open` (se corrigió `_play_audio`,
  que llamaba a `os.startfile` directamente y fallaba en Linux).

### Copy Pasta V2 (`copypasta/instalar.sh`)

Es un plugin de DaVinci Resolve (copiar frame al portapapeles y pegar
imágenes en la timeline). La versión original solo trae asistente de
PowerShell para Windows y un Lua con rutas `C:\...`; en Linux no arrancaba.

- `CopyPastaHelper.py` reemplaza a `CopyPastaHelper.ps1` y habla el mismo
  protocolo de archivos petición/respuesta.
- Portapapeles: `wl-clipboard` para Wayland y `xclip` para X11/XWayland
  (Resolve corre en XWayland; KWin sincroniza ambos).
- `parche_copypasta.py` convierte el Lua original: rutas `/`, `xdg-open`,
  `os.execute`, `mkdir -p`, sin PowerShell ni `cmd /c`.
- Pillow va en un `venv` propio del plugin; no toca el venv de Subtítulos.

Se instala en el menú **Workspace → Scripts → Copy Pasta V2** de Resolve.

## Comparar, calibrar y medir (también en Linux)

Los tres módulos nuevos se copian junto a `subtitulos.py` en
`~/.local/share/Subs-Now/`. Usan solo stdlib (más los paquetes ya instalados)
y tienen guards por plataforma, así que funcionan igual que en Windows:

| Módulo | Qué hace | Necesita |
|---|---|---|
| `exportar_textplus.py` | Reconstruye un SRT desde los nodos **Text+** y dibuja el mapa completo de la timeline | Resolve abierto |
| `ExportarTextPlus.py` | Script independiente (menú de Resolve o `exportar-textplus`): exporta los Text+ ya corregidos sin abrir la interfaz | Resolve abierto |
| `comparar_srt.py` | WER / CER, desvíos por palabra, informe HTML, offset por motor y **pack de correcciones** | nada |
| `benchmark_asr.py` | Parakeet vs Whisper: RAM / VRAM, RTF, WER, tirones y score | `ffmpeg` + `ffprobe` |

```bash
cd ~/.local/share/Subs-Now && source venv/bin/activate
python exportar_textplus.py --salida desde_timeline.srt
python comparar_srt.py generado.srt corregido.srt --html informe.html --json metricas.json
python comparar_srt.py generado.srt corregido.srt --aplicar-offset --motor parakeet
python comparar_srt.py generado.srt corregido.srt --pack correcciones.json
python comparar_srt.py generado.srt corregido.srt --aplicar-pack --motor whisper
python benchmark_asr.py --wav voz.wav --referencia corregido.srt --salida ./bench
```

Para sacar los Text+ **con tus correcciones hechas a mano** sin abrir la
interfaz: `exportar-textplus` (en `~/.local/bin`). Deja el SRT, el mapa y
`_ultima_exportacion.txt` en
`$XDG_DATA_HOME/IndieDL/textplus_exportados/` (`~/.local/share/` por defecto).
Pasá ese SRT junto con el que generó la app para cerrar el círculo:
`--pack` arma el glosario de correcciones y `--aplicar-pack` lo vuelca en
`terminos` + `offset_<motor>_s` para la siguiente generación.

`--aplicar-offset` guarda `offset_parakeet_s` / `offset_whisper_s` en
`subtitulos_config.json` (en la misma carpeta); por defecto valen `0.0`.
Si en Linux `onnxruntime` no trae proveedor CUDA, Parakeet corre en CPU: el
benchmark lo detecta y lo advierte en el informe para que «menos VRAM» no se
lea como «más eficiente».

## Verificación obligatoria de los parches

Los tres instaladores comprueban el resultado antes de dar la instalación por
buena: revisan que cada sustitución esperada esté aplicada, que no queden
llamadas exclusivas de Windows y que todos los `.py` compilen. Si el código de
Windows cambia y un patrón deja de coincidir, **la instalación falla con un
mensaje claro** en vez de dejar una app a medias y aparentemente correcta.

| App | Verificador |
|---|---|
| Descargador | `descargador/parche.py` (integrado) |
| Subtítulos | `subs/parche.py` (integrado) |
| MusoSoup | `musosoup/verificar.py` |

Los parches son idempotentes: reinstalar no vuelve a modificar los archivos.

## Notas

- **Migración desde Windows**: si venís de tu instalación de Windows,
  copiá a `~/.local/share/IndieDL/` tu `config.json` (preferencias) y, si ya
  tenés sesión de YouTube guardada, `youtube_cookies.txt` (permisos 600).
  Después de la primera instalación, el temporizador lo mantiene solo.
- **DaVinci Resolve en Linux**: la app de subtítulos necesita Resolve
  instalado en `/opt/resolve` y abierto con un proyecto y una timeline.
  El instalador deja un lanzador de Linux en
  `Workspace → Scripts → Utility → Indie Now - Subtitulos` (el que venía de
  Windows buscaba `%LOCALAPPDATA%` y `pythonw.exe`, por eso decía "no está
  instalado"). También reemplaza cualquier copia vieja del launcher de
  Windows que haya quedado en otras carpetas de scripts (por ejemplo
  `Scripts/Edit/SubsSaul.py`), respaldándola como `.bak-fecha`; si no, ese
  acceso del menú seguía mostrando el mismo error. Reiniciá Resolve después
  de instalar para que refresque el menú Scripts. También podés abrir la app
  sin Resolve con `subs-now`.
- **Python**: CachyOS trae Python reciente (3.13+). **Subtítulos** es la única
  app que necesita paquetes pesados (`torch`, `onnxruntime`, `ctranslate2`);
  si `pip` no encuentra wheels para la versión de Python que trae tu ISO,
  reintentalo con una anterior:
  `rm -rf ~/.local/share/Subs-Now/venv && PYTHON=python3.13 ./subs/instalar.sh`.
  El Descargador y MusoSoup no dependen de eso: el descargador instala en
  segundos (ya no arrastra `torch`, que no usa).
- **Extensión del navegador**: después de instalar el descargador, cargala
  desde `chrome://extensions` → *Modo de desarrollador* → *Cargar
  descomprimida* → `~/.local/share/IndieDL/browser-extension`.

## Desinstalar

```bash
./desinstalar_todo.sh
```

O por app:

```bash
./descargador/desinstalar.sh
./subs/desinstalar.sh
./musosoup/desinstalar.sh
./copypasta/desinstalar.sh
```

## Estructura

```
cachyos/
├─ instalar_todo.sh
├─ desinstalar_todo.sh
├─ common/
│  └─ plat_compat.py      Capa Windows/Linux compartida
├─ descargador/
│  ├─ instalar.sh
│  ├─ desinstalar.sh
│  └─ parche.py
│  (+ yt_cookies.py y refresh_yt_cookies.py vienen dentro de descargador/app/:
│     el instalador arma el temporizador systemd indiedl-cookies)
├─ subs/
│  ├─ instalar.sh
│  ├─ desinstalar.sh
│  ├─ parche.py
│  ├─ SubsSaul.linux.py      Launcher para la consola de Fusion
│  └─ IndieNowSubsResolve.py Launcher del menú Scripts de Resolve
├─ musosoup/
│  ├─ instalar.sh
│  ├─ desinstalar.sh
│  └─ verificar.py         Comprobación de compatibilidad
└─ copypasta/
   ├─ instalar.sh
   ├─ desinstalar.sh
   ├─ CopyPastaHelper.py   Asistente de portapapeles (Linux)
   ├─ parche_copypasta.py  Convierte el Lua original
   └─ vendor/              Copia del plugin original de Windows
```

> Los instaladores usan `pacman` si está disponible y caen a `dnf`/`apt`
> en otras distros.
