#!/usr/bin/env python3
"""Convierte el Lua original de Copy Pasta V2 (Windows) a Linux/CachyOS.

El plugin usa rutas con ``\\``, PowerShell, ``cmd /c`` y ``%APPDATA%``. Este
script aplica reemplazos exactos y falla si el archivo de entrada cambió (para
no generar un Lua a medias). La salida se instala como
``Copy Pasta V2/Copy Paste UI.lua``.

Marcador: copypasta-linux-port-v1
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

MARCADOR = "copypasta-linux-port-v1"


def aplicar(texto: str, cambios: list[tuple[str, str]]) -> str:
    for i, (viejo, nuevo) in enumerate(cambios, 1):
        n = texto.count(viejo)
        if n != 1:
            raise SystemExit(
                "ERROR: el bloque %d aparece %d veces (se esperaba 1).\n"
                "El Lua original cambió; revisá parche_copypasta.py.\n"
                "Primeras líneas del bloque:\n%s"
                % (i, n, "\n".join(viejo.splitlines()[:4]))
            )
        texto = texto.replace(viejo, nuevo, 1)
    return texto


CABECERA_VIEJA = r'''local appdata = os.getenv("APPDATA")
if not appdata then
    print("Copy Pasta V2 Error: This script is only supported on Windows.")
    return
end

local userProfile = os.getenv("USERPROFILE")
local baseDir = appdata .. "\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion\\Scripts\\Utility\\"'''

CABECERA_NUEVA = r'''-- Linux port (CachyOS/Arch) · copypasta-linux-port-v1
-- La carpeta del plugin se deduce del propio archivo; si el runtime de
-- Fusion no expone debug.getinfo, se usa la ruta estándar de Resolve.
local home = os.getenv("HOME") or "/tmp"
local userProfile = home
local dataHome = os.getenv("XDG_DATA_HOME")
if not dataHome or dataHome == "" then
    dataHome = home .. "/.local/share"
end
local function _dirDeEsteArchivo()
    local fallback = dataHome .. "/DaVinciResolve/Fusion/Scripts/Utility/Copy Pasta V2"
    if type(debug) ~= "table" or type(debug.getinfo) ~= "function" then
        return fallback
    end
    local ok, info = pcall(debug.getinfo, 1, "S")
    if ok and type(info) == "table" and type(info.source) == "string" then
        local src = info.source:gsub("^@", "")
        local dir = src:match("^(.*)/[^/]*$")
        if dir and dir ~= "" then return dir end
    end
    return fallback
end
local _pluginDir = _dirDeEsteArchivo()'''


NORMALIZAR_VIEJO = r'''local function normalizePath(p)
    if not p then return p end
    p = tostring(p):gsub("/", "\\")
    p = p:gsub("\\\\+", "\\")
    p = p:gsub("\\+$", "")
    return p
end'''

NORMALIZAR_NUEVO = r'''local function normalizePath(p)
    if not p then return p end
    p = tostring(p):gsub("\\", "/")
    p = p:gsub("/+", "/")
    p = p:gsub("/+$", "")
    return p
end'''

ENSURE_VIEJO = r'''local function ensureDir(path)
    if not path or path == "" then return false end
    path = normalizePath(path)
    local probe = path .. "\\.cp_write_test"
    local f = io.open(probe, "wb")
    if f then f:close(); os.remove(probe); return true end

    if bmd and type(bmd.createdir) == "function" then
        local drive, rest = path:match("^([A-Za-z]:)\\(.*)$")
        if drive then
            local acc = drive .. "\\"
            for part in rest:gmatch("[^\\]+") do
                acc = acc .. part .. "\\"
                pcall(bmd.createdir, acc)
            end
        else
            pcall(bmd.createdir, path)
        end
        f = io.open(probe, "wb")
        if f then f:close(); os.remove(probe); return true end
    end

    launchHidden('cmd /c mkdir "' .. path .. '" 2>nul')
    f = io.open(probe, "wb")
    if f then f:close(); os.remove(probe); return true end
    return false
end'''

ENSURE_NUEVO = r'''local function ensureDir(path)
    if not path or path == "" then return false end
    path = normalizePath(path)
    local probe = path .. "/.cp_write_test"
    local f = io.open(probe, "wb")
    if f then f:close(); os.remove(probe); return true end

    if bmd and type(bmd.createdir) == "function" then
        pcall(bmd.createdir, path)
        f = io.open(probe, "wb")
        if f then f:close(); os.remove(probe); return true end
    end

    os.execute('mkdir -p "' .. path:gsub('"', '\\"') .. '" >/dev/null 2>&1')
    f = io.open(probe, "wb")
    if f then f:close(); os.remove(probe); return true end
    return false
end'''

RUNHELPER_TEMP_VIEJO = r'''    local tempRoot = os.getenv("TEMP") or os.getenv("TMP")
    if not tempRoot then return nil, "No hay carpeta TEMP disponible." end
    local workDir = tempRoot .. "\\CopyPastaV2"'''

RUNHELPER_TEMP_NUEVO = r'''    local tempRoot = os.getenv("TMPDIR") or "/tmp"
    local workDir = tempRoot .. "/CopyPastaV2"'''

RUNHELPER_PATHS_VIEJO = r'''    local reqPath = workDir .. "\\req_" .. id .. ".txt"
    local respPath = workDir .. "\\resp_" .. id .. ".txt"'''

RUNHELPER_PATHS_NUEVO = r'''    local reqPath = workDir .. "/req_" .. id .. ".txt"
    local respPath = workDir .. "/resp_" .. id .. ".txt"'''

RUNHELPER_PS_VIEJO = r'''    local helper = scriptDir .. "CopyPastaHelper.ps1"
    if not fileExists(helper) then
        os.remove(reqPath)
        return nil, "Falta CopyPastaHelper.ps1 en la carpeta del plugin."
    end

    local sysroot = os.getenv("SystemRoot") or "C:\\Windows"
    local ps = sysroot .. "\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
    if not fileExists(ps) then ps = "powershell.exe" end

    local command = '"' .. ps .. '" -NoProfile -NonInteractive -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "' .. helper .. '" -Request "' .. reqPath .. '" -Response "' .. respPath .. '"'
    launchHidden(command)'''

RUNHELPER_PS_NUEVO = r'''    local helper = scriptDir .. "CopyPastaHelper.py"
    if not fileExists(helper) then
        os.remove(reqPath)
        return nil, "Falta CopyPastaHelper.py en la carpeta del plugin."
    end

    -- Preferimos el venv del plugin (tiene Pillow); si no, python3 del sistema.
    local py = scriptDir .. "venv/bin/python"
    if not fileExists(py) then py = "python3" end

    local command = '"' .. py .. '" "' .. helper .. '" --request "' .. reqPath .. '" --response "' .. respPath .. '"'
    launchHidden(command)'''

RUNHELPER_ERR_VIEJO = r'''        return nil, "El asistente de imagen no respondio. Revisa que PowerShell no este bloqueado."'''

RUNHELPER_ERR_NUEVO = r'''        return nil, "El asistente de imagen no respondio. Revisa que Python y wl-clipboard/xclip esten instalados."'''

OPENEXTERNAL_VIEJO = r'''    if target:match("^https?://") then
        launchHidden('cmd /c start "" "' .. target .. '"')
    else
        launchHidden('explorer.exe "' .. target .. '"')
    end'''

OPENEXTERNAL_NUEVO = r'''    launchHidden('xdg-open "' .. target:gsub('"', '') .. '" >/dev/null 2>&1')'''

LAUNCHHIDDEN_VIEJO = r'''    if type(os.execute) == "function" then
        os.execute(command)
    elseif type(io.popen) == "function" then
        local handle = io.popen(command .. " 2>nul")
        if handle then handle:close() end
    end'''

LAUNCHHIDDEN_NUEVO = r'''    if type(os.execute) == "function" then
        -- En Linux tiene que volver enseguida: el helper se espera por su
        -- archivo de respuesta, no por el proceso.
        os.execute(command .. " >/dev/null 2>&1 &")
    elseif type(io.popen) == "function" then
        local handle = io.popen(command .. " >/dev/null 2>&1 &")
        if handle then handle:close() end
    end'''

PRESET_DIR_VIEJO = r'''local presetDir = scriptDir .. "Presets\\"'''

PRESET_DIR_NUEVO = r'''local presetDir = scriptDir .. "Presets/"'''

PRESET_LIST_VIEJO = r'''        local handle = io.popen('dir /b "' .. presetDir .. '*.lua" 2>nul')
        if handle then
            for line in handle:lines() do
                local name = line:match("(.+)%.lua$")
                if name then table.insert(presets, name) end
            end
            handle:close()
        end'''

PRESET_LIST_NUEVO = r'''        local handle = io.popen('ls -1 "' .. presetDir .. '"*.lua 2>/dev/null')
        if handle then
            for line in handle:lines() do
                local name = line:match("([^/]+)%.lua$")
                if name then table.insert(presets, name) end
            end
            handle:close()
        end'''

SANITIZE_VIEJO = r'''local function sanitizeUserPath(path)
    if not path then return nil end
    local userProfile = os.getenv("USERPROFILE")
    if not userProfile then return path end
    if path:match("^[a-zA-Z]:\\[Uu]sers\\[^\\]+") then
        local safeProfile = userProfile:gsub("%%", "%%%%")
        path = path:gsub("^[a-zA-Z]:\\[Uu]sers\\[^\\]+", safeProfile)
    end
    return path
end'''

SANITIZE_NUEVO = r'''local function sanitizeUserPath(path)
    if not path then return nil end
    -- Un config.lua copiado de Windows apunta a C:\Users\...: no sirve acá.
    if path:match("^[a-zA-Z]:[\\/]") then return nil end
    return path
end'''

CAMBIOS = [
    (CABECERA_VIEJA, CABECERA_NUEVA),
    (r'''_G.COPY_PASTA_BASE_DIR = baseDir .. "Copy Pasta V2"''',
     r'''_G.COPY_PASTA_BASE_DIR = _pluginDir'''),
    (r'''local scriptDir = _G.COPY_PASTA_BASE_DIR .. "\\"''',
     r'''local scriptDir = _G.COPY_PASTA_BASE_DIR .. "/"'''),
    (r'''local defaultPath = userProfile .. "\\Documents\\Davinci Resolve Copy Pasta V2"''',
     r'''local defaultPath = userProfile .. "/Documents/Davinci Resolve Copy Pasta V2"'''),
    (NORMALIZAR_VIEJO, NORMALIZAR_NUEVO),
    (ENSURE_VIEJO, ENSURE_NUEVO),
    (r'''                    local p = dir .. "\\" .. tostring(name)''',
     r'''                    local p = dir .. "/" .. tostring(name)'''),
    (RUNHELPER_TEMP_VIEJO, RUNHELPER_TEMP_NUEVO),
    (RUNHELPER_PATHS_VIEJO, RUNHELPER_PATHS_NUEVO),
    (RUNHELPER_PS_VIEJO, RUNHELPER_PS_NUEVO),
    (RUNHELPER_ERR_VIEJO, RUNHELPER_ERR_NUEVO),
    (OPENEXTERNAL_VIEJO, OPENEXTERNAL_NUEVO),
    (LAUNCHHIDDEN_VIEJO, LAUNCHHIDDEN_NUEVO),
    (PRESET_DIR_VIEJO, PRESET_DIR_NUEVO),
    (PRESET_LIST_VIEJO, PRESET_LIST_NUEVO),
    (SANITIZE_VIEJO, SANITIZE_NUEVO),
    (r'''    local tempRoot = os.getenv("TEMP") or "C:\\Windows\\Temp"''',
     r'''    local tempRoot = os.getenv("TMPDIR") or "/tmp"'''),
    (r'''    local captureDir = tempRoot .. "\\dvr_copypasta_preview\\cap_" .. tostring(os.time()) .. "_" .. tostring(math.random(1000, 9999))''',
     r'''    local captureDir = tempRoot .. "/dvr_copypasta_preview/cap_" .. tostring(os.time()) .. "_" .. tostring(math.random(1000, 9999))'''),
    (r'''        local baseClip = captureDir .. "\\frame.png"''',
     r'''        local baseClip = captureDir .. "/frame.png"'''),
    (r'''        local frameCandidate = captureDir .. "\\frame.png"''',
     r'''        local frameCandidate = captureDir .. "/frame.png"'''),
    (r'''                        framePath = findRenderedFile(captureDir, captureDir .. "\\" .. prefix)''',
     r'''                        framePath = findRenderedFile(captureDir, captureDir .. "/" .. prefix)'''),
    (r'''    local saveDir = baseDir .. "\\" .. cleanFilename(projectName) .. "\\" .. cleanFilename(timelineName) .. "\\You copied"''',
     r'''    local saveDir = baseDir .. "/" .. cleanFilename(projectName) .. "/" .. cleanFilename(timelineName) .. "/You copied"'''),
    (r'''        finalPath = saveDir .. "\\copied_frame_" .. os.date("%Y%m%d_%H%M%S") .. "_img" .. ext''',
     r'''        finalPath = saveDir .. "/copied_frame_" .. os.date("%Y%m%d_%H%M%S") .. "_img" .. ext'''),
    (r'''    local saveDir = baseDir .. "\\" .. cleanFilename(projectName) .. "\\" .. cleanFilename(timelineName) .. "\\" .. cleanFilename(pageName)''',
     r'''    local saveDir = baseDir .. "/" .. cleanFilename(projectName) .. "/" .. cleanFilename(timelineName) .. "/" .. cleanFilename(pageName)'''),
    (r'''        ui_log("📂 Opened folder in Windows Explorer.")''',
     r'''        ui_log("📂 Carpeta abierta en el gestor de archivos.")'''),
]

PROHIBIDOS = [
    'os.getenv("APPDATA")',
    'os.getenv("USERPROFILE")',
    'os.getenv("TEMP")',
    "C:\\\\Windows",
    "powershell",
    "cmd /c",
    "explorer.exe",
    "dir /b",
    "2>nul",
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    origen = Path(args.source)
    destino = Path(args.output)
    texto = origen.read_text(encoding="utf-8")
    texto = aplicar(texto, CAMBIOS)

    for prohibido in PROHIBIDOS:
        if prohibido in texto:
            raise SystemExit("ERROR: quedó un patrón de Windows en el Lua: %r" % prohibido)

    # No debe quedar ninguna concatenación de rutas con "\\".
    if re.search(r'\.\.\s*"\\\\"', texto):
        raise SystemExit('ERROR: quedó una concatenación de rutas con "\\\\".')

    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto, encoding="utf-8")
    print("  ok %s → %s (%d parches)" % (origen, destino, len(CAMBIOS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
