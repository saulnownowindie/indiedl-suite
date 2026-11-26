//! Carcasa Tauri del spike de Subs-Now.
//! Genera el token, arranca el bridge Python como hijo y expone SOLO lectura.
//! Ningún comando de Rust escribe config, SRT ni la timeline de Resolve.

mod commands;

use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};

use tauri::Manager;

use commands::{
    actualizar_opciones, cancelar, config, generar, generar_estado, health, opciones, pistas,
    plantillas, reconectar, timeline, BridgeState,
};

/// Mata el bridge al salir. El bridge, a su vez, cierra su worker al morir;
/// si muere por SIGKILL, el worker detecta EOF en stdin y termina solo.
struct BridgeChild(Child);

impl Drop for BridgeChild {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn elegir_python() -> PathBuf {
    if let Ok(ruta) = std::env::var("SUBS_SPIKE_PYTHON") {
        if !ruta.trim().is_empty() {
            return PathBuf::from(ruta);
        }
    }
    let home = std::env::var("HOME").unwrap_or_default();
    if !home.is_empty() {
        let instalado = Path::new(&home).join(".local/share/Subs-Now/venv/bin/python");
        if instalado.is_file() {
            return instalado;
        }
    }
    PathBuf::from("python3")
}

fn motor_prefix(python: &Path) -> PathBuf {
    if let Ok(ruta) = std::env::var("SUBS_SPIKE_MOTOR_PREFIX") {
        if !ruta.trim().is_empty() {
            return PathBuf::from(ruta);
        }
    }
    // .../Subs-Now/venv/bin/python -> .../Subs-Now
    if let Some(prefix) = python
        .parent()
        .and_then(Path::parent)
        .and_then(Path::parent)
    {
        if prefix.is_dir() {
            return prefix.to_path_buf();
        }
    }
    let home = std::env::var("HOME").unwrap_or_default();
    Path::new(&home).join(".local/share/Subs-Now")
}

fn generar_token() -> String {
    let bytes: [u8; 32] = rand::random();
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn preparar_dirs(app: &tauri::App) -> Result<(PathBuf, PathBuf, PathBuf, PathBuf, PathBuf, PathBuf), String> {
    let config = app
        .path()
        .app_config_dir()
        .map_err(|e| format!("sin directorio de configuración: {e}"))?;
    let state = app
        .path()
        .app_local_data_dir()
        .map_err(|e| format!("sin directorio de estado: {e}"))?;
    let cache = app
        .path()
        .app_cache_dir()
        .unwrap_or_else(|_| state.join("cache"));
    let runtime = app
        .path()
        .runtime_dir()
        .unwrap_or_else(|_| state.join("runtime"));
    let lock = runtime.clone();
    let salida = state.join("salida");
    for directorio in [&config, &state, &cache, &runtime, &lock, &salida] {
        fs::create_dir_all(directorio)
            .map_err(|e| format!("no se pudo crear {}: {e}", directorio.display()))?;
    }
    Ok((config, state, cache, runtime, lock, salida))
}

fn script_recurso(app: &tauri::App) -> PathBuf {
    let recursos = app.path().resource_dir().unwrap_or_default();
    let candidato = recursos.join("bridge.py");
    if candidato.is_file() {
        return candidato;
    }
    // Sólo en `tauri dev`: los scripts siguen en el árbol fuente.
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("src-tauri dentro de tauri-app/")
        .join("bridge.py")
}

fn arrancar_bridge(
    app: &tauri::App,
    token: &str,
) -> Result<(u16, Child), String> {
    let (config, state, cache, runtime, lock, salida) = preparar_dirs(app)?;
    let python = elegir_python();
    let prefix = motor_prefix(&python);
    let script = script_recurso(app);

    // BRIDGE_PORT=0: el sistema elige un puerto libre y el bridge lo imprime.
    let mut cmd = Command::new(&python);
    cmd.arg(&script)
        .env("BRIDGE_PORT", "0")
        .env("SUBS_SPIKE_CONFIG_DIR", &config)
        .env("SUBS_SPIKE_STATE_DIR", &state)
        .env("SUBS_SPIKE_CACHE_DIR", &cache)
        .env("SUBS_SPIKE_RUNTIME_DIR", &runtime)
        .env("SUBS_SPIKE_LOCK_DIR", &lock)
        .env("SUBS_SPIKE_SALIDA_DIR", &salida)
        .env("SUBS_SPIKE_MOTOR_PREFIX", &prefix)
        .env("WAYLAND_DISPLAY", "")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    // C1 es política efímera: sólo se propaga si el lanzador la puso.
    // Nunca se lee ni se escribe desde el WebView.
    if let Ok(c1) = std::env::var("SUBS_SPIKE_C1_ALLOW") {
        if !c1.is_empty() {
            cmd.env("SUBS_SPIKE_C1_ALLOW", c1);
        }
    }
    let mut child = cmd
        .spawn()
        .map_err(|e| format!("no se pudo arrancar el bridge ({:?}): {e}", python))?;

    if let Some(mut entrada) = child.stdin.take() {
        writeln!(entrada, "{token}")
            .map_err(|e| format!("no se pudo enviar el token al bridge: {e}"))?;
        // Al soltar `entrada` se cierra el pipe; el bridge ya leyó el token.
    }

    let salida_bridge = child.stdout.take().ok_or("bridge sin stdout")?;
    let mut lector = BufReader::new(salida_bridge);
    let mut linea = String::new();
    if lector
        .read_line(&mut linea)
        .map_err(|e| format!("no se pudo leer el puerto del bridge: {e}"))?
        == 0
    {
        let _ = child.kill();
        return Err("el bridge cerró antes de anunciar el puerto".into());
    }
    let texto = linea.trim();
    let puerto: u16 = texto
        .strip_prefix("PORT ")
        .ok_or_else(|| format!("respuesta inesperada del bridge: {linea:?}"))?
        .trim()
        .parse()
        .map_err(|e| format!("puerto del bridge inválido ({texto:?}): {e}"))?;

    Ok((puerto, child))
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let token = generar_token();

    tauri::Builder::default()
        .setup(move |app| {
            match arrancar_bridge(app, &token) {
                Ok((puerto, child)) => {
                    app.manage(BridgeChild(child));
                    app.manage(BridgeState::new(puerto, token.clone()));
                }
                Err(error) => {
                    // La ventana abre igual y el chip muestra el motivo: nunca
                    // una ventana en blanco sin explicación.
                    app.manage(BridgeState::fallo(error));
                }
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            health,
            config,
            opciones,
            actualizar_opciones,
            timeline,
            pistas,
            plantillas,
            reconectar,
            generar,
            generar_estado,
            cancelar
        ])
        .run(tauri::generate_context!())
        .expect("error al iniciar Subs Now · Spike");

    Ok(())
}
