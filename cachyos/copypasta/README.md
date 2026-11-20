# Copy Pasta V2 — port Linux (CachyOS / Arch)

Copia un frame de DaVinci Resolve al portapapeles y pega imágenes en la
timeline, sin salir de Resolve. Es el mismo plugin original, adaptado para que
funcione en Linux: reemplaza PowerShell por un asistente en Python y usa
`wl-clipboard`/`xclip` en vez del portapapeles de Windows.

## Instalar

```bash
cd cachyos
./copypasta/instalar.sh
```

El instalador:

- copia `CopyPastaHelper.py` y genera `Copy Paste UI.lua` para Linux;
- instala `wl-clipboard` y `xclip` con `pacman` (Wayland y X11/XWayland);
- crea un `venv` con Pillow dentro de la carpeta del plugin;
- corrige `config.lua` si venía con una ruta `C:\Users\...` de Windows;
- deja todo en
  `~/.local/share/DaVinciResolve/Fusion/Scripts/Utility/Copy Pasta V2/`.

Después, en Resolve:

1. **Workspace → Scripts → Update Scripts** (o reiniciá Resolve).
2. Aparece en **Workspace → Scripts → Copy Pasta V2 → Copy Paste UI**.
3. Asignale un atajo en **DaVinci Resolve → Keyboard Customization →
   Workspace → Scripts**.

Requiere **DaVinci Resolve Studio** (la API de scripting no está en la
versión gratuita).

## Cómo funciona

| Windows | Linux |
|---|---|
| `CopyPastaHelper.ps1` + Windows Forms | `CopyPastaHelper.py` + Pillow |
| Portapapeles de Windows | `wl-clipboard` (Wayland) / `xclip` (X11) |
| `C:\Users\...` | `~/Documents/Davinci Resolve Copy Pasta V2` |
| `cmd /c`, `explorer.exe` | `os.execute`, `xdg-open` |

Resolve corre en **XWayland**, así que el asistente escribe el portapapeles
X11 (`xclip`) y KWin lo sincroniza con Wayland. Las apps nativas de Plasma ven
la imagen igual; al pegar, se leen ambos portapapeles.

El protocolo es el mismo del plugin original: el Lua escribe
`/tmp/CopyPastaV2/req_*.txt` y espera `resp_*.txt` con líneas
`FILE<TAB>ruta<TAB>alpha<TAB>ext<TAB>ancho<TAB>alto`, `OK<TAB>ruta` o
`ERR<TAB>mensaje`.

## Qué se conserva

- `config.lua` (carpeta de destino, color, opciones).
- `Presets/`.
- Las carpetas originales `Windows/` y `Mac/`, por si volvés a Windows.

## Problemas frecuentes

- **"El asistente de imagen no respondió"**: falta `wl-clipboard` o `xclip`, o
  el `venv` no tiene Pillow. Reinstalá:
  `./copypasta/instalar.sh` (o `sudo pacman -S wl-clipboard xclip
  python-pillow`).
- **No aparece en el menú**: `Workspace → Scripts → Update Scripts`, o
  reiniciá Resolve. Verificá que exista
  `~/.local/share/DaVinciResolve/Fusion/Scripts/Utility/Copy Pasta V2/Copy Paste UI.lua`.
- **La imagen se pega transparente o negra**: el plugin repara el alpha roto
  (todo en cero) automáticamente. Si querés aplanarla sobre blanco,
  desactivá **Keep transparency / repair broken alpha**.
- **Resolve no ve el frame copiado**: probá copiar de nuevo; en Wayland puro
  (sin XWayland) el plugin usa `wl-copy` como respaldo.

## Desinstalar

```bash
./copypasta/desinstalar.sh
```

Borra el Lua, el asistente y el `venv`. Deja `config.lua`, `Presets/`,
`Windows/` y `Mac/`.
