//! Capa delgada: DTO + HTTP al bridge. CERO lógica de negocio.
//! El token vive aquí y en el bridge; NUNCA llega al WebView.

use reqwest::Client;
use serde_json::{json, Value};
use std::time::Duration;
use tauri::State;

pub struct BridgeState {
    pub port: u16,
    pub token: String,
    pub client: Client,
    /// Si el bridge no arrancó, el chip de la UI lo ve sin ventana en blanco.
    pub startup_error: Option<String>,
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
