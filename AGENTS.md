# Reglas para Indie Now Suite

## Qué es este repo
Suite de herramientas de escritorio para preparar material audiovisual. CachyOS/Arch
con KDE Wayland: rutas XDG, `xdg-open`, `wl-clipboard`. Detalle en `README.md` y
`cachyos/README.md`.

- `descargador/` — Indie Now DL: descarga de video/audio/imagen, extensión `ytdl://`.
- `subs/` — Indie Now Subtítulos: Whisper/Parakeet y DaVinci Resolve (`/opt/resolve`).
- `musosoup/` — MusoSoup Guiones: ZIP y documentos del día → Word.
- `cachyos/` — instaladores y parches con verificación; si un parche deja de coincidir,
  la instalación falla a propósito. No relajar la verificación para que "pase".

## Datos que no se tocan sin permiso
`config.json`, `*_config.json`, cookies (`*cookies*`, `*.bin`), `browser-profile*`,
`ig-profile/`, SRT y Word corregidos a mano, `.env`, `.git/`.
Generados y no versionados: SRT/Word generados, logs, cachés, `.venv/`, `__pycache__/`.

## Reglas de trabajo
- Responder siempre en español. Antes de mover o borrar: plan + confirmación; `mv -n`, nunca `rm -rf`.
- Descargar, enviar a MusoSoup o publicar son puertas de una vía: confirmar con Saúl antes de ejecutar.
- Verificar con un comando real y mostrar el resultado; no dar por buena una app porque "debería" andar.
- En esta máquina los instaladores usan `pacman`; no sustituir por `dnf`/`apt`.
- Las apps comparten entorno (`~/.local/share/IndieDL`, `~/.local/share/Subs-Now`):
  probar un cambio sin romper las otras.
- Ejecutar con evidencia: `python ... --help` o un test antes de dar por terminado.

## Skills y subagentes
- SRT/ASR/Text+: skill `subtitles-video`. Estilo visual de edición: `edicion-video`. SFX: `earshot-sfx`.
- UI nueva: skill `design-taste-frontend`; primero diseño sin animaciones, después animaciones; verificar en navegador real.
- Tarea no trivial: mínimo 3 subagentes en paralelo (`explorador`, evidencia, especialista). Decisión con impacto: 5 lentes.
- Rutas y convenciones del equipo: skill `mi-entorno`.
