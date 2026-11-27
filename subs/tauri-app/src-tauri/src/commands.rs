//! Capa delgada: DTO + HTTP al bridge. CERO lógica de negocio.
//! El token vive aquí y en el bridge; NUNCA llega al WebView.

use reqwest::Client;
use serde_json::{json, Value};
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;
use tauri::State;

pub struct BridgeState {
    pub port: u16,
    pub token: String,
    pub client: Client,
    /// Si el bridge no arrancó, el chip de la UI lo ve sin ventana en blanco.
    pub startup_error: Option<String>,
    /// Un solo diálogo de selección de guion a la vez (anti doble clic).
    pub dialogo_abierto: AtomicBool,
    /// Y un solo diálogo de carpeta de salida a la vez.
    pub dialogo_destino_abierto: AtomicBool,
}

impl BridgeState {
    pub fn new(port: u16, token: String) -> Self {
        let client = Client::builder()
            .timeout(Duration::from_millis(10_000))
            .build()
            .expect("no se pudo crear el cliente HTTP del bridge");
        Self {
            port,
            token,
            client,
            startup_error: None,
            dialogo_abierto: AtomicBool::new(false),
            dialogo_destino_abierto: AtomicBool::new(false),
        }
    }

    pub fn fallo(mensaje: String) -> Self {
        let client = Client::builder()
            .timeout(Duration::from_millis(1_000))
            .build()
            .expect("no se pudo crear el cliente HTTP del bridge");
        Self {
            port: 0,
            token: String::new(),
            client,
            startup_error: Some(mensaje),
            dialogo_abierto: AtomicBool::new(false),
            dialogo_destino_abierto: AtomicBool::new(false),
        }
    }
}

async fn pedir(
    state: &BridgeState,
    metodo: reqwest::Method,
    path: &str,
    body: Option<&Value>,
) -> Result<Value, String> {
    if let Some(error) = &state.startup_error {
        return Ok(json!({"ok": true, "worker": "down", "resolve": "down", "error": error}));
    }
    let url = format!("http://127.0.0.1:{}{}", state.port, path);
    let mut peticion = state
        .client
        .request(metodo, &url)
        .header("X-Subs-Token", &state.token);
    if let Some(datos) = body {
        peticion = peticion.json(datos);
    }
    let respuesta = peticion
        .send()
        .await
        .map_err(|e| format!("bridge_no_disponible: {e}"))?;
    let estado = respuesta.status();
    let cuerpo: Value = respuesta
        .json()
        .await
        .map_err(|e| format!("respuesta_no_json: {e}"))?;
    if estado.is_success() {
        Ok(cuerpo)
    } else {
        let codigo = cuerpo
            .get("code")
            .and_then(Value::as_str)
            .unwrap_or("error")
            .to_string();
        let mensaje = cuerpo
            .get("message")
            .and_then(Value::as_str)
            .unwrap_or("sin detalle")
            .to_string();
        Err(format!("{codigo}: {mensaje}"))
    }
}

async fn get(state: &BridgeState, path: &str) -> Result<Value, String> {
    pedir(state, reqwest::Method::GET, path, None).await
}

async fn post(state: &BridgeState, path: &str, body: Option<&Value>) -> Result<Value, String> {
    pedir(state, reqwest::Method::POST, path, body).await
}

#[tauri::command(async)]
pub async fn health(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/health").await
}

#[tauri::command(async)]
pub async fn config(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/config").await
}

/// Estado editable de la fase 1: vive en disco propio (opciones.json), nunca en
/// la configuración de la app Python.
#[tauri::command(async)]
pub async fn opciones(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/opciones").await
}

/// Sólo claves de la allowlist del worker; Rust no valida negocio.
#[tauri::command(async)]
pub async fn actualizar_opciones(
    state: State<'_, BridgeState>,
    params: Value,
) -> Result<Value, String> {
    post(&state, "/opciones", Some(&params)).await
}

#[tauri::command(async)]
pub async fn timeline(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/timeline").await
}

#[tauri::command(async)]
pub async fn pistas(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/pistas").await
}

#[tauri::command(async)]
pub async fn plantillas(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/plantillas").await
}

/// Reinicia el worker para volver a enlazar Resolve si se abrió después del arranque.
#[tauri::command(async)]
pub async fn reconectar(state: State<'_, BridgeState>) -> Result<Value, String> {
    post(&state, "/reconectar", None).await
}

/// Inicia la generación. El worker sólo lo permite si el proyecto actual de
/// Resolve es exactamente el de prueba; Rust no conoce esa regla.
#[tauri::command(async)]
pub async fn generar(state: State<'_, BridgeState>) -> Result<Value, String> {
    post(&state, "/generar", None).await
}

#[tauri::command(async)]
pub async fn generar_estado(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/generar_estado").await
}

/// Pide cancelación cooperativa; el worker NO se reinicia ni mata a Resolve.
#[tauri::command(async)]
pub async fn cancelar(state: State<'_, BridgeState>) -> Result<Value, String> {
    post(&state, "/cancelar", None).await
}

/// Abre el diálogo nativo de selección de guion. No acepta rutas desde la WebView:
/// la ruta elegida viaja sóLO al bridge por HTTP local y nunca se devuelve aquí.
#[tauri::command(async)]
pub async fn seleccionar_guion(state: State<'_, BridgeState>) -> Result<Value, String> {
    if state.dialogo_abierto.swap(true, Ordering::SeqCst) {
        return Err("dialogo_en_curso".to_string());
    }
    let resultado = seleccionar_guion_interno(&state).await;
    state.dialogo_abierto.store(false, Ordering::SeqCst);
    resultado
}

async fn seleccionar_guion_interno(state: &BridgeState) -> Result<Value, String> {
    let salida = Command::new("/usr/bin/zenity")
        .arg("--file-selection")
        .arg("--title=Seleccionar guion")
        .arg("--file-filter=Guiones | *.txt *.docx *.odt")
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .stdout(Stdio::piped())
        .output()
        .map_err(|_| "dialogo_no_disponible".to_string())?;
    match salida.status.code() {
        Some(0) => {
            let ruta = String::from_utf8_lossy(&salida.stdout).trim().to_string();
            if ruta.is_empty() {
                return Ok(json!({"cancelado": true}));
            }
            let nombre = Path::new(&ruta)
                .file_name()
                .and_then(|n| n.to_str())
                .unwrap_or("guion")
                .to_string();
            let cuerpo = json!({"kind": "guion", "ruta": ruta});
            let respuesta = post(state, "/archivos", Some(&cuerpo)).await?;
            let handle = respuesta
                .get("result")
                .and_then(|r| r.get("handle"))
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            if handle.is_empty() {
                return Err("handle_no_devuelto".to_string());
            }
            // Sólo el handle y el nombre del archivo: NUNCA la ruta.
            Ok(json!({"handle": handle, "nombre": nombre}))
        }
        Some(1) => Ok(json!({"cancelado": true})),
        _ => Err("dialogo_error".to_string()),
    }
}

/// Elige la carpeta donde se escribirán SRT/TXT. Sólo el handle y el nombre
/// vuelven al WebView; la ruta viaja exclusivamente al bridge local.
#[tauri::command(async)]
pub async fn seleccionar_destino(state: State<'_, BridgeState>) -> Result<Value, String> {
    if state.dialogo_destino_abierto.swap(true, Ordering::SeqCst) {
        return Err("dialogo_en_curso".to_string());
    }
    let resultado = seleccionar_destino_interno(&state).await;
    state
        .dialogo_destino_abierto
        .store(false, Ordering::SeqCst);
    resultado
}

async fn seleccionar_destino_interno(state: &BridgeState) -> Result<Value, String> {
    let salida = Command::new("/usr/bin/zenity")
        .arg("--file-selection")
        .arg("--directory")
        .arg("--title=Seleccionar carpeta de salida")
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .stdout(Stdio::piped())
        .output()
        .map_err(|_| "dialogo_no_disponible".to_string())?;
    match salida.status.code() {
        Some(0) => {
            let ruta = String::from_utf8_lossy(&salida.stdout).trim().to_string();
            if ruta.is_empty() {
                return Ok(json!({"cancelado": true}));
            }
            let cuerpo = json!({"dir": ruta});
            let respuesta = post(state, "/destino", Some(&cuerpo)).await?;
            let resultado = respuesta
                .get("result")
                .cloned()
                .unwrap_or_else(|| json!({}));
            if resultado.get("handle").and_then(Value::as_str).unwrap_or("").is_empty() {
                return Err("handle_no_devuelto".to_string());
            }
            Ok(json!({"seleccionado": resultado}))
        }
        Some(1) => Ok(json!({"cancelado": true})),
        _ => Err("dialogo_error".to_string()),
    }
}
