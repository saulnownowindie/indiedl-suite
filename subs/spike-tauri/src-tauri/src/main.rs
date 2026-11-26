//! Carcasa Tauri del spike de Subs-Now.
//! Genera el token, arranca el bridge Python como hijo y expone SOLO lectura.
//! Ningún comando de Rust escribe config, SRT ni la timeline de Resolve.

mod commands;

use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};

use commands::{
    actualizar_opciones, config, generar, generar_estado, health, opciones, pistas, plantillas,
    reconectar, timeline, BridgeState,
};

/// `CARGO_MANIFEST_DIR` es `spike-tauri/src-tauri`; el spike está un nivel arriba.
fn spike_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("src-tauri dentro de spike-tauri/")
        .to_path_buf()
}

fn generar_token() -> String {
    let bytes: [u8; 32] = rand::random();
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// Mata el bridge al salir. El bridge, a su vez, cierra su worker al morir;
/// si muere por SIGKILL, el worker detecta EOF en stdin y termina solo.
struct BridgeChild(Child);

impl Drop for BridgeChild {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let spike = spike_dir();
    let runtime = spike.join("runtime");
    fs::create_dir_all(&runtime)?;

    // El token vive SOLO en memoria y viaja al bridge por stdin.
    // NUNCA se pasa por argv, se escribe en disco ni se expone al WebView.
    let token = generar_token();

    let home = std::env::var("HOME").unwrap_or_default();
    let python = if home.is_empty() {
        PathBuf::from("/usr/bin/python3")
    } else {
        PathBuf::from(home).join(".local/share/Subs-Now/venv/bin/python")
    };

    // BRIDGE_PORT=0: el sistema elige un puerto libre y el bridge lo imprime.
    let mut child = Command::new(&python)
        .arg(spike.join("bridge.py"))
        .env("BRIDGE_PORT", "0")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("no se pudo arrancar el bridge ({:?}): {e}", python))?;

    if let Some(mut entrada) = child.stdin.take() {
        writeln!(entrada, "{token}")?;
        // Al soltar `entrada` se cierra el pipe; el bridge ya leyó el token.
    }

    let salida = child.stdout.take().ok_or("bridge sin stdout")?;
    let mut lector = BufReader::new(salida);
    let mut linea = String::new();
    if lector.read_line(&mut linea)? == 0 {
        let _ = child.kill();
        return Err("el bridge cerró antes de anunciar el puerto".into());
    }
    let puerto: u16 = linea
        .trim()
        .strip_prefix("PORT ")
        .ok_or_else(|| format!("respuesta inesperada del bridge: {linea:?}"))?
        .trim()
        .parse()?;

    let _bridge = BridgeChild(child);

    tauri::Builder::default()
        .manage(BridgeState::new(puerto, token))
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
            generar_estado
        ])
        .run(tauri::generate_context!())
        .expect("error al iniciar Subs Now · Spike");

    Ok(())
}
