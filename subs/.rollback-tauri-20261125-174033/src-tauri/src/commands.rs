//! Capa delgada: DTO + HTTP al bridge. CERO lógica de negocio.
//! El token vive aquí y en el bridge; NUNCA llega al WebView.

use reqwest::blocking::Client;
use serde_json::Value;
use std::time::Duration;
use tauri::State;

pub struct BridgeState {
    pub port: u16,
    pub token: String,
    pub client: Client,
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
        }
    }
}

fn pedir(
    state: &BridgeState,
    metodo: reqwest::Method,
    path: &str,
    body: Option<&Value>,
) -> Result<Value, String> {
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
        .map_err(|e| format!("bridge_no_disponible: {e}"))?;
    let estado = respuesta.status();
    let cuerpo: Value = respuesta
        .json()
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

fn get(state: &BridgeState, path: &str) -> Result<Value, String> {
    pedir(state, reqwest::Method::GET, path, None)
}

fn post(state: &BridgeState, path: &str, body: Option<&Value>) -> Result<Value, String> {
    pedir(state, reqwest::Method::POST, path, body)
}

#[tauri::command(async)]
pub fn health(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/health")
}

#[tauri::command(async)]
pub fn config(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/config")
}

/// Estado editable de la fase 1: vive en memoria del worker, nunca en disco.
#[tauri::command(async)]
pub fn opciones(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/opciones")
}

/// Sólo claves de la allowlist del worker; Rust no valida negocio.
#[tauri::command(async)]
pub fn actualizar_opciones(state: State<'_, BridgeState>, params: Value) -> Result<Value, String> {
    post(&state, "/opciones", Some(&params))
}

#[tauri::command(async)]
pub fn timeline(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/timeline")
}

#[tauri::command(async)]
pub fn pistas(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/pistas")
}

#[tauri::command(async)]
pub fn plantillas(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/plantillas")
}

/// Reinicia el worker para volver a enlazar Resolve si se abrió después del arranque.
#[tauri::command(async)]
pub fn reconectar(state: State<'_, BridgeState>) -> Result<Value, String> {
    post(&state, "/reconectar", None)
}

/// Inicia la generación. El worker sólo lo permite si el proyecto actual de
/// Resolve es exactamente el de prueba; Rust no conoce esa regla.
#[tauri::command(async)]
pub fn generar(state: State<'_, BridgeState>) -> Result<Value, String> {
    post(&state, "/generar", None)
}

#[tauri::command(async)]
pub fn generar_estado(state: State<'_, BridgeState>) -> Result<Value, String> {
    get(&state, "/generar_estado")
}
