-- Copy Paste UI.lua
local resolve = Resolve()
local fusion = resolve:Fusion()
local ui = fusion.UIManager
local dispatcher = bmd.UIDispatcher(ui)

local appdata = os.getenv("APPDATA")
if not appdata then
    print("Copy Pasta V2 Error: This script is only supported on Windows.")
    return
end

local userProfile = os.getenv("USERPROFILE")
local baseDir = appdata .. "\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion\\Scripts\\Utility\\"

_G.COPY_PASTA_BASE_DIR = baseDir .. "Copy Pasta V2"

-- Load stored paths and colors

local scriptDir = _G.COPY_PASTA_BASE_DIR .. "\\"

local configPath = scriptDir .. "config.lua"
local defaultPath = userProfile .. "\\Documents\\Davinci Resolve Copy Pasta V2"

math.randomseed(os.time())

-- ---------------------------------------------------------------------------
-- Helpers de sistema. Intentan lanzar procesos SIN ventana de consola.
-- Prioridad: eyeon.executebg (nativo de Fusion) -> FFI + ShellExecute(SW_HIDE)
-- -> os.execute (último recurso, puede mostrar un CMD por una fracción de seg).
-- ---------------------------------------------------------------------------
local ffi_lib, ffi_shell, ffi_ok = nil, nil, false
pcall(function()
    ffi_lib = require("ffi")
    pcall(function()
        ffi_lib.cdef[[
            void* ShellExecuteA(void* hwnd, const char* op, const char* file, const char* params, const char* dir, int show);
        ]]
    end)
    local ok, lib = pcall(ffi_lib.load, "shell32")
    if ok then ffi_shell = lib end
    ffi_ok = (ffi_shell ~= nil)
end)

local function launchHidden(command)
    -- 1) Fusion nativo: crea el proceso sin consola (bmd.executebg).
    if bmd and type(bmd.executebg) == "function" then
        local ok, res = pcall(bmd.executebg, command, true)
        if ok and res ~= false then return true, "bmd" end
    end
    if type(eyeon) == "table" and type(eyeon.executebg) == "function" then
        local ok, res = pcall(eyeon.executebg, command, true)
        if ok and res ~= false then return true, "eyeon" end
    end
    if ffi_ok then
        local exe, params = command:match('^"([^"]+)"%s*(.*)$')
        if not exe then exe, params = command:match('^(%S+)%s*(.*)$') end
        if exe and exe ~= "" then
            local ok = pcall(function()
                local rc = ffi_shell.ShellExecuteA(nil, "open", exe, params or "", nil, 0)
                local code = tonumber(ffi_lib.cast("intptr_t", rc)) or 0
                if code <= 32 then
                    error("ShellExecuteA fallo: " .. tostring(code))
                end
            end)
            if ok then return true, "ffi" end
        end
    end
    if type(os.execute) == "function" then
        os.execute(command)
    elseif type(io.popen) == "function" then
        local handle = io.popen(command .. " 2>nul")
        if handle then handle:close() end
    end
    return true, "os"
end

local function normalizePath(p)
    if not p then return p end
    p = tostring(p):gsub("/", "\\")
    p = p:gsub("\\\\+", "\\")
    p = p:gsub("\\+$", "")
    return p
end

local function fileExists(p)
    if not p or p == "" then return false end
    local f = io.open(p, "rb")
    if f then f:close(); return true end
    return false
end

local function fileHasBytes(p)
    if not p or p == "" then return false end
    local f = io.open(p, "rb")
    if not f then return false end
    local size = f:seek("end")
    f:close()
    return (size or 0) > 0
end

local function readAll(p)
    local f = io.open(p, "rb")
    if not f then return nil end
    local d = f:read("*a")
    f:close()
    return d
end

local function writeAll(p, data)
    local f = io.open(p, "wb")
    if not f then return false end
    f:write(data)
    f:close()
    return true
end

local function copyFileBytes(src, dst)
    local d = readAll(src)
    if not d then return false end
    return writeAll(dst, d)
end

local function sleep(seconds)
    if bmd and type(bmd.wait) == "function" then
        bmd.wait(seconds)
        return
    end
    local target = os.clock() + (seconds or 0.1)
    while os.clock() < target do end
end

local function ensureDir(path)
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
end

local function cleanFilename(name)
    if not name then return "Sin nombre" end
    local cleaned = tostring(name):gsub('[<>:"/\\|?*]', '_')
    return cleaned:gsub("^%s*(.-)%s*$", "%1")
end

local function findRenderedFile(dir, preferred)
    if preferred and fileHasBytes(preferred) then return preferred end
    if bmd and type(bmd.readdir) == "function" then
        local pattern = dir:gsub("\\", "/") .. "/*.png"
        local ok, entries = pcall(bmd.readdir, pattern)
        if ok and type(entries) == "table" then
            for _, e in ipairs(entries) do
                local name = type(e) == "table" and (e.Name or e.name) or e
                if name then
                    local p = dir .. "\\" .. tostring(name)
                    if fileHasBytes(p) then return p end
                end
            end
        end
    end
    return nil
end

local function waitForFile(path, seconds)
    local waited = 0
    while waited < (seconds or 20) do
        if fileExists(path) then return true end
        sleep(0.1)
        waited = waited + 0.1
    end
    return fileExists(path)
end

local function runHelper(req)
    local tempRoot = os.getenv("TEMP") or os.getenv("TMP")
    if not tempRoot then return nil, "No hay carpeta TEMP disponible." end
    local workDir = tempRoot .. "\\CopyPastaV2"
    if not ensureDir(workDir) then return nil, "No se pudo crear la carpeta temporal." end

    local id = tostring(os.time()) .. "_" .. tostring(math.random(100000, 999999))
    local reqPath = workDir .. "\\req_" .. id .. ".txt"
    local respPath = workDir .. "\\resp_" .. id .. ".txt"
    os.remove(respPath)

    local lines = {}
    for k, v in pairs(req) do
        table.insert(lines, tostring(k) .. "=" .. tostring(v))
    end
    if not writeAll(reqPath, table.concat(lines, "\n") .. "\n") then
        return nil, "No se pudo escribir la peticion del portapapeles."
    end

    local helper = scriptDir .. "CopyPastaHelper.ps1"
    if not fileExists(helper) then
        os.remove(reqPath)
        return nil, "Falta CopyPastaHelper.ps1 en la carpeta del plugin."
    end

    local sysroot = os.getenv("SystemRoot") or "C:\\Windows"
    local ps = sysroot .. "\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
    if not fileExists(ps) then ps = "powershell.exe" end

    local command = '"' .. ps .. '" -NoProfile -NonInteractive -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "' .. helper .. '" -Request "' .. reqPath .. '" -Response "' .. respPath .. '"'
    launchHidden(command)

    if not waitForFile(respPath, 30) then
        os.remove(reqPath)
        return nil, "El asistente de imagen no respondio. Revisa que PowerShell no este bloqueado."
    end

    local data = readAll(respPath) or ""
    os.remove(reqPath)
    os.remove(respPath)

    local files, errors = {}, {}
    for line in data:gmatch("[^\r\n]+") do
        local kind, rest = line:match("^(%u+)\t(.*)$")
        if kind == "FILE" then
            local p, alpha, ext, w, h = rest:match("^(.-)\t(%d)\t(.-)\t(%d+)\t(%d+)$")
            if not p then p, alpha, ext = rest:match("^(.-)\t(%d)\t(.*)$") end
            if p and p ~= "" then
                table.insert(files, {
                    path = p,
                    hasAlpha = tostring(alpha) == "1",
                    ext = ext or "",
                    width = tonumber(w),
                    height = tonumber(h),
                })
            end
        elseif kind == "ERR" then
            table.insert(errors, rest)
        elseif kind == "OK" then
            table.insert(files, { path = rest, hasAlpha = false, ext = "", width = nil, height = nil })
        end
    end

    if #files == 0 then
        local msg = "No hay ninguna imagen compatible en el portapapeles."
        if #errors > 0 then msg = table.concat(errors, " | ") end
        return nil, msg
    end
    return files, nil, errors
end

local function openExternal(target)
    if not target or target == "" then return end
    target = tostring(target):gsub('"', '')
    if target:match("^https?://") then
        launchHidden('cmd /c start "" "' .. target .. '"')
    else
        launchHidden('explorer.exe "' .. target .. '"')
    end
end

local function verifyDir(path)
    return ensureDir(path)
end

local presetDir = scriptDir .. "Presets\\"
local safePresetDir = presetDir:sub(1, -2)
ensureDir(safePresetDir)

local defaultColor = "Blue"

local function sanitizeUserPath(path)
    if not path then return nil end
    local userProfile = os.getenv("USERPROFILE")
    if not userProfile then return path end
    if path:match("^[a-zA-Z]:\\[Uu]sers\\[^\\]+") then
        local safeProfile = userProfile:gsub("%%", "%%%%")
        path = path:gsub("^[a-zA-Z]:\\[Uu]sers\\[^\\]+", safeProfile)
    end
    return path
end

local function parseBool(content, key, default)
    local v = content:match(key .. "%s*=%s*(%a+)")
    if v == "true" then return true end
    if v == "false" then return false end
    return default
end

local function formatValue(formatText)
    local t = tostring(formatText or ""):lower()
    if t:find("png", 1, true) then return "png" end
    if t:find("jpeg", 1, true) or t:find("jpg", 1, true) then return "jpeg" end
    return "auto"
end

local function LoadConfig()
    local f = io.open(configPath, "r")
    local cPath = defaultPath
    local cColor = defaultColor
    local cPreset = "--- Custom ---"
    local cKeepOriginal = true
    local cKeepAlpha = true
    local cFormat = "Auto (recomendado)"
    local cCopyAlpha = false

    if f then
        local content = f:read("*a")
        f:close()
        local path = content:match('saveDir%s*=%s*%[%[(.-)%]%]') or content:match('return%s+"(.-)"')
        path = sanitizeUserPath(path)
        if path and verifyDir(path) then cPath = normalizePath(path) end

        local color = content:match('pasteColor%s*=%s*["\'](.-)["\']')
        if color then cColor = color end

        local preset = content:match('lastPreset%s*=%s*["\'](.-)["\']')
        if preset then cPreset = preset end

        cKeepOriginal = parseBool(content, "keepOriginal", true)
        cKeepAlpha = parseBool(content, "keepAlpha", true)
        cCopyAlpha = parseBool(content, "copyAlpha", false)

        local fmt = content:match('imageFormat%s*=%s*["\'](.-)["\']')
        if fmt == "png" then cFormat = "PNG (sin pérdida)"
        elseif fmt == "jpeg" then cFormat = "JPEG (más liviano)"
        elseif fmt == "auto" then cFormat = "Auto (recomendado)" end
    else
        local fw = io.open(configPath, "w")
        if fw then
            fw:write('return {\n  saveDir = [[' .. cPath .. ']],\n  pasteColor = "' .. cColor .. '",\n  lastPreset = "' .. cPreset .. '",\n  keepOriginal = true,\n  keepAlpha = true,\n  imageFormat = "auto",\n  copyAlpha = false\n}')
            fw:close()
        end
    end
    return cPath, cColor, cPreset, cKeepOriginal, cKeepAlpha, cFormat, cCopyAlpha
end

local function SaveConfig(path, color, presetName, keepOriginal, keepAlpha, imageFormat, copyAlpha)
    local f = io.open(configPath, "w")
    if f then
        f:write('return {\n  saveDir = [[' .. tostring(path) .. ']],\n  pasteColor = "' .. tostring(color) .. '",\n  lastPreset = "' .. tostring(presetName) .. '",\n  keepOriginal = ' .. tostring(keepOriginal ~= false) .. ',\n  keepAlpha = ' .. tostring(keepAlpha ~= false) .. ',\n  imageFormat = "' .. formatValue(imageFormat) .. '",\n  copyAlpha = ' .. tostring(copyAlpha == true) .. '\n}')
        f:close()
    end
end

local function SavePreset(name, path, color)
    ensureDir(safePresetDir)
    local filePath = presetDir .. name .. ".lua"
    local f, err = io.open(filePath, "w")
    if f then
        f:write('return {\n  saveDir = [[' .. path .. ']],\n  pasteColor = "' .. color .. '"\n}')
        f:close()
        return true
    else
        if ui_log then ui_log("No se pudo guardar el preset: " .. tostring(err)) end
        return false
    end
end

local function LoadPreset(name)
    local f = io.open(presetDir .. name .. ".lua", "r")
    if f then
        local content = f:read("*a")
        f:close()
        local path = content:match('saveDir%s*=%s*%[%[(.-)%]%]')
        path = sanitizeUserPath(path)
        if path then path = normalizePath(path) end
        local color = content:match('pasteColor%s*=%s*["\'](.-)["\']')
        return path, color
    end
    return nil, nil
end

local function GetPresetList()
    local presets = {}
    local usedBmd = false
    if bmd and type(bmd.readdir) == "function" then
        local pattern = presetDir:gsub("\\", "/") .. "*.lua"
        local ok, entries = pcall(bmd.readdir, pattern)
        if ok then
            usedBmd = true
            if type(entries) == "table" then
                for _, e in ipairs(entries) do
                    local name = type(e) == "table" and (e.Name or e.name) or e
                    if name then
                        local base = tostring(name):match("(.+)%.lua$")
                        if base then table.insert(presets, base) end
                    end
                end
            end
        end
    end
    if not usedBmd then
        local handle = io.popen('dir /b "' .. presetDir .. '*.lua" 2>nul')
        if handle then
            for line in handle:lines() do
                local name = line:match("(.+)%.lua$")
                if name then table.insert(presets, name) end
            end
            handle:close()
        end
    end
    table.sort(presets)
    return presets
end

local loadedPath, loadedColor, loadedPreset, loadedKeepOriginal, loadedKeepAlpha, loadedFormat, loadedCopyAlpha = LoadConfig()
local WIN_W, WIN_H = 640, 660

-- Create the window
local window = dispatcher:AddWindow({
    ID          = "CopyPastaUIAA",
    WindowTitle = "Copy Pasta V2",
    Geometry    = { 400, 200, 640, 660 },
    Spacing     = 0,

    ui:VGroup{
        StyleSheet = "background:#161626;",
        Spacing = 0,
        
        -- ── HEADER (THE WATERMARK LIKE BEFORE) ──
        ui:HGroup{
            Weight = 0,
            StyleSheet = "background:#161626; padding: 9px 12px 7px 12px;",
            ui:Label{
                Text = "COPY PASTA V2",
                Weight = 0,
                StyleSheet = [[
                    font-family: 'Segoe UI', Arial, sans-serif;
                    font-size: 12px; font-weight: 700;
                    letter-spacing: 3px; color: #FFD166;
                    background: #1A1A2E;
                    padding: 4px 12px;
                    border-radius: 4px;
                ]],
            },
            ui:HGap(0, 1),
            ui:Button{
                ID = "BtnYouTube",
                Text = "ALOK VIDEO EDITOR",
                Weight = 0,
                StyleSheet = [[
                    QPushButton { background: transparent; border: none; padding: 0px; font-family: 'Segoe UI', Arial, sans-serif; font-size: 12px; font-weight: 700; letter-spacing: 3px; color: #FFD166; }
                    QPushButton:hover { color: #FFFFFF; }
                ]],
            },
        },
        ui:Label{
            Text = "",
            Weight = 0,
            StyleSheet = "background:#FFD166; min-height:2px; max-height:2px;",
        },

        -- ── SIDE-BY-SIDE CONTENT ──
        ui:HGroup{
            Spacing = 0,
            Weight = 1,

            -- ── LEFT COLUMN: MAIN WORKFLOW ──
            ui:VGroup{
                MinimumSize = { 320, 0 },
                MaximumSize = { 320, 99999 },
                Weight = 0,
                StyleSheet = "background:#161626; padding: 25px;",
                Spacing = 20,
                
                -- Main Buttons
                ui:Button{
                    ID   = "BtnCopy",
                    Text = "📷  Copy Frame to Clipboard",
                    Weight = 0,
                    MinimumSize = { 0, 50 },
                    StyleSheet = [[
                        QPushButton { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #2A2A3C, stop:1 #35354D); color:#E0E0E0; font-weight:700; letter-spacing:1px; border:1px solid #40405A; border-radius:6px; font-size:14px; }
                        QPushButton:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #35354D, stop:1 #4A4A6A); border:1px solid #555577; color:#FFFFFF; }
                    ]],
                },
                ui:Button{
                    ID   = "BtnPaste",
                    Text = "📥  Paste Image to Timeline",
                    Weight = 0,
                    MinimumSize = { 0, 50 },
                    StyleSheet = [[
                        QPushButton { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #FFD166, stop:1 #F4A261); color:#111120; font-weight:700; letter-spacing:1px; border:none; border-radius:6px; font-size:14px; }
                        QPushButton:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #FFE088, stop:1 #F6B880); }
                    ]],
                },
                
                -- Preview Area
                ui:VGroup{
                    Weight = 1,
                    StyleSheet = "background:#0A0A14; border: 1px dashed #2A2A3C; border-radius: 6px;",
                    ui:Label{
                        ID = "PreviewLabel",
                        Weight = 1,
                        Text = "No Frame Copied Yet",
                        Alignment = { AlignHCenter = true, AlignVCenter = true },
                        StyleSheet = "color:#445566; font-size:11px; border: none; background: transparent;",
                    },
                },
            },
            
            -- ── DIVIDER ──
            ui:Label{
                Text = "",
                Weight = 0,
                MinimumSize = { 1, 0 },
                MaximumSize = { 1, 99999 },
                StyleSheet = "background:#2A2A3C;",
            },

            -- ── RIGHT COLUMN: SETTINGS ──
            ui:VGroup{
                ID = "RightSettingsPanel",
                MinimumSize = { 270, 0 },
                Weight = 1.2,
                StyleSheet = "background:#1A1A2E;",
                Spacing = 0,
                
                -- Settings Header
                ui:HGroup{
                    StyleSheet = "background:#1A1A2E; padding: 15px 20px 5px 20px;",
                    Weight = 0,
                    ui:Label{
                        Text = "SETTINGS & PREFERENCES",
                        Weight = 1,
                        StyleSheet = "color:#8899AA; font-size:11px; font-weight:bold; letter-spacing:1.5px; background: transparent;",
                    },
                },
                
                -- Settings Body
                ui:VGroup{
                    StyleSheet = "padding: 10px 20px; background: transparent;",
                    Spacing = 15,
                    Weight = 0,
                    
                    -- Export Path
                    ui:VGroup{
                        Spacing = 5,
                        Weight = 0,
                        ui:Label{
                            Text = "FILE EXPORT PATH",
                            Weight = 0,
                            StyleSheet = "color:#667788; font-size:10px; font-weight:bold; letter-spacing:1px; background: transparent;",
                        },
                        ui:HGroup{
                            Spacing = 5,
                            Weight = 0,
                            ui:LineEdit{
                                ID = "SavePathEdit",
                                Text = loadedPath,
                                ReadOnly = true,
                                StyleSheet = "background:#0A0A14; color:#AABBCC; border:1px solid #2A2A3C; padding:6px; border-radius: 4px;",
                            },
                            ui:Button{
                                ID = "BtnBrowse",
                                Text = "Browse...",
                                StyleSheet = "QPushButton { background:#2A2A3C; color:#E0E0E0; border:1px solid #40405A; padding:6px 12px; border-radius: 4px; } QPushButton:hover { background:#40405A; color:#FFFFFF; }",
                            },
                            ui:Button{
                                ID = "BtnOpenFolder",
                                Text = "Open",
                                ToolTip = "Open in Explorer",
                                StyleSheet = "QPushButton { background:#2A2A3C; color:#55EEBB; border:1px solid #40405A; padding:6px 12px; border-radius: 4px; } QPushButton:hover { background:#40405A; color:#FFFFFF; }",
                            },
                        },
                        ui:CheckBox{
                            ID = "ChkAutoExplore",
                            Text = "Auto-Save Copied Frame to Export Folder",
                            Checked = false,
                            StyleSheet = "color:#AABBCC; font-size:11px; padding-top: 5px; background: transparent;",
                        },
                    },

                    -- Image quality
                    ui:VGroup{
                        Spacing = 6,
                        Weight = 0,
                        ui:Label{
                            Text = "IMAGE QUALITY",
                            Weight = 0,
                            StyleSheet = "color:#667788; font-size:10px; font-weight:bold; letter-spacing:1px; background: transparent;",
                        },
                        ui:HGroup{
                            Spacing = 8,
                            Weight = 0,
                            ui:Label{
                                Text = "FORMAT:",
                                Weight = 0,
                                StyleSheet = "color:#8899AA; font-size:10px; font-weight: bold; background: transparent;",
                            },
                            ui:ComboBox{
                                ID = "FormatCombo",
                                Weight = 1,
                                StyleSheet = "background:#0A0A14; color:#E0E0E0; border:1px solid #2A2A3C; padding:5px; border-radius: 4px;",
                            },
                        },
                        ui:CheckBox{
                            ID = "ChkKeepOriginal",
                            Text = "Preserve original format (no re-encode)",
                            Checked = loadedKeepOriginal,
                            StyleSheet = "color:#AABBCC; font-size:11px; padding-top: 4px; background: transparent;",
                        },
                        ui:CheckBox{
                            ID = "ChkKeepAlpha",
                            Text = "Keep transparency / repair broken alpha",
                            Checked = loadedKeepAlpha,
                            StyleSheet = "color:#AABBCC; font-size:11px; padding-top: 2px; background: transparent;",
                        },
                        ui:CheckBox{
                            ID = "ChkCopyAlpha",
                            Text = "Copy frames with alpha",
                            Checked = loadedCopyAlpha,
                            StyleSheet = "color:#AABBCC; font-size:11px; padding-top: 2px; background: transparent;",
                        },
                    },
                    
                    -- Presets & Colors
                    ui:VGroup{
                        Spacing = 5,
                        Weight = 0,
                        ui:Label{
                            Text = "PRESETS & COLORS",
                            Weight = 0,
                            StyleSheet = "color:#667788; font-size:10px; font-weight:bold; letter-spacing:1px; background: transparent;",
                        },
                        ui:HGroup{
                            Spacing = 8,
                            Weight = 0,
                            ui:Label{
                                Text = "CLIP COLOR:",
                                Weight = 0,
                                StyleSheet = "color:#8899AA; font-size:10px; font-weight: bold; background: transparent;",
                            },
                            ui:Label{
                                ID = "ColorPreview",
                                Text = "    ",
                                StyleSheet = "background: transparent; border: 1px dashed #556677; border-radius: 6px; min-width: 16px; min-height: 16px; max-width: 16px; max-height: 16px; margin-top: 1px;",
                            },
                            ui:ComboBox{
                                ID = "ColorCombo",
                                Weight = 1,
                                StyleSheet = "background:#0A0A14; color:#E0E0E0; border:1px solid #2A2A3C; padding:5px; border-radius: 4px;",
                            },
                        },
                        ui:HGroup{
                            Spacing = 8,
                            Weight = 0,
                            ui:ComboBox{
                                ID = "PresetCombo",
                                Weight = 1,
                                StyleSheet = "background:#0A0A14; color:#E0E0E0; border:1px solid #2A2A3C; padding:5px; border-radius: 4px;",
                            },
                            ui:Button{
                                ID = "BtnShowDelete",
                                Text = "🗑️",
                                Weight = 0,
                                StyleSheet = "QPushButton { background:#2A2A3C; color:#F4A261; border:1px solid #40405A; border-radius:4px; padding: 5px; min-width:28px; max-width:28px; } QPushButton:hover { background:#40405A; }",
                            },
                            ui:Button{
                                ID = "BtnSavePreset",
                                Text = "💾  Save Preset",
                                Weight = 0,
                                StyleSheet = "QPushButton { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #253A2A, stop:1 #35503D); color:#55EEBB; font-weight: bold; font-size:11px; border:1px solid #3A5A4A; border-radius:4px; padding: 5px 15px; } QPushButton:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #35503D, stop:1 #45654D); border:1px solid #55EEBB; }",
                            },
                        },
                    },
                },
                
                -- Divider
                ui:Label{
                    Text = "",
                    Weight = 0,
                    MinimumSize = { 0, 1 },
                    MaximumSize = { 99999, 1 },
                    StyleSheet = "background:#25253A;",
                },
                
                -- Log Area
                ui:TextEdit{
                    ID       = "Log",
                    ReadOnly = true,
                    Weight   = 1,
                    StyleSheet = [[
                        background:#1A1A2E;
                        color:#55EEBB;
                        font-family: Consolas, monospace;
                        font-size: 11px;
                        border: none;
                        padding: 10px 20px;
                    ]],
                },
                
                -- Log Footer
                ui:HGroup{
                    Weight = 0,
                    MinimumSize = { 0, 40 },
                    MaximumSize = { 99999, 40 },
                    StyleSheet = "background:#161626; padding: 10px 20px;",
                    ui:Button{
                        ID   = "BtnClear",
                        Text = "Clear Log",
                        Weight = 0,
                        StyleSheet = [[
                            QPushButton { background:#1C1C2E; color:#667788; border:1px solid #2A2A3C; padding: 5px 15px; border-radius:4px; font-size:10px; }
                            QPushButton:hover { background:#2A2A3C; color:#AABBCC; border:1px solid #40405A; }
                        ]],
                    },
                    ui:HGap(0, 1),
                },
            },
        },
    },
})


local saveWin = dispatcher:AddWindow({
    ID = "SavePresetWin_v2",
    WindowTitle = "Name Your Preset",
    Geometry = { 450, 300, 300, 160 },
    Spacing = 10,
    ui:VGroup{
        StyleSheet = "background:#161626; padding: 15px;",
        ui:Label{
            Text = "Enter Preset Name:",
            StyleSheet = "color:#E0E0E0; font-size:11px; font-weight:bold;",
        },
        ui:LineEdit{
            ID = "PresetNameEdit",
            PlaceholderText = "e.g., Client Vlogs",
            StyleSheet = "background:#0A0A14; color:#FFF; border:1px solid #40405A; padding:5px;",
        },
        ui:VGap(10, 1),
        ui:HGroup{
            Weight = 0,
            ui:HGap(1, 1),
            ui:Button{
                ID = "BtnCancelSave",
                Text = "Cancel",
                StyleSheet = "QPushButton { background:#2A2A3C; color:#FFF; padding:5px 15px; border-radius:3px; } QPushButton:hover { background:#40405A; }",
            },
            ui:Button{
                ID = "BtnConfirmSave",
                Text = "Save",
                StyleSheet = "QPushButton { background:#35503D; color:#55EEBB; padding:5px 15px; border-radius:3px; font-weight:bold; } QPushButton:hover { background:#45654D; color:#FFFFFF; }",
            },
        }
    }
})

local itm = window:GetItems()
local saveItm = saveWin:GetItems()
pcall(function() itm.SavePathEdit.CursorPosition = 0 end)

local delWin = dispatcher:AddWindow({
    ID = "DeletePresetWin_v2",
    WindowTitle = "Delete Preset",
    Geometry = { 450, 300, 300, 160 },
    Spacing = 10,
    ui:VGroup{
        StyleSheet = "background:#161626; padding: 15px;",
        ui:Label{
            Text = "Select Preset to Delete:",
            StyleSheet = "color:#E0E0E0; font-size:11px; font-weight:bold;",
        },
        ui:ComboBox{
            ID = "DelPresetCombo",
            StyleSheet = "background:#0A0A14; color:#FFF; border:1px solid #40405A; padding:5px;",
        },
        ui:VGap(10, 1),
        ui:HGroup{
            Weight = 0,
            ui:HGap(1, 1),
            ui:Button{
                ID = "BtnCancelDel",
                Text = "Cancel",
                StyleSheet = "QPushButton { background:#2A2A3C; color:#FFF; padding:5px 15px; border-radius:3px; } QPushButton:hover { background:#40405A; }",
            },
            ui:Button{
                ID = "BtnConfirmDel",
                Text = "Delete",
                StyleSheet = "QPushButton { background:#502A2A; color:#FF5555; padding:5px 15px; border-radius:3px; font-weight:bold; } QPushButton:hover { background:#703A3A; color:#FFAAAA; }",
            },
        }
    }
})

local delItm = delWin:GetItems()

-- Populate image format combo
local formatItems = { "Auto (recomendado)", "PNG (sin pérdida)", "JPEG (más liviano)" }
for _, f in ipairs(formatItems) do
    itm.FormatCombo:AddItem(f)
end
for i = 0, #formatItems - 1 do
    if formatItems[i + 1] == loadedFormat then
        itm.FormatCombo.CurrentIndex = i
    end
end

-- Populate colors
local colorData = {
    {"Default Color", "transparent"},
    {"Orange", "#EB7D34"},
    {"Apricot", "#F2A93B"},
    {"Yellow", "#E8D23A"},
    {"Lime", "#94C440"},
    {"Olive", "#6B7B36"},
    {"Green", "#4FA853"},
    {"Teal", "#33A1A6"},
    {"Navy", "#2A5675"},
    {"Blue", "#3878BF"},
    {"Purple", "#8A4F9E"},
    {"Violet", "#B35E99"},
    {"Pink", "#E8668E"},
    {"Tan", "#C7AB8F"},
    {"Beige", "#AB9175"},
    {"Brown", "#755130"},
    {"Chocolate", "#4D3220"}
}

local function UpdateColorPreview(colorName)
    local hex = "transparent"
    for _, c in ipairs(colorData) do
        if c[1] == colorName then hex = c[2]; break end
    end
    if hex == "transparent" then
        itm.ColorPreview.StyleSheet = "background: transparent; border: 1px dashed #556677; border-radius: 6px; min-width: 12px; min-height: 12px; max-width: 12px; max-height: 12px; margin-top: 1px;"
    else
        itm.ColorPreview.StyleSheet = "background: " .. hex .. "; border: 1px solid " .. hex .. "; border-radius: 6px; min-width: 12px; min-height: 12px; max-width: 12px; max-height: 12px; margin-top: 1px;"
    end
end

for _, c in ipairs(colorData) do
    itm.ColorCombo:AddItem(c[1])
end

-- Set the initial combo box to the loaded color
for i=0, #colorData-1 do
    if colorData[i+1][1] == loadedColor then
        itm.ColorCombo.CurrentIndex = i
        UpdateColorPreview(loadedColor)
        break
    end
end

local sessionLog = ""
local uiReady = false
local lastColorLogged = loadedColor
local lastFormatLogged = loadedFormat
local function ui_log(msg)
    local timeStr = os.date("%H:%M:%S")
    local logLine = "[" .. timeStr .. "] " .. msg
    if sessionLog == "" then
        sessionLog = logLine
    else
        sessionLog = logLine .. "\n" .. sessionLog
    end
    
    local logBox = window:GetItems().Log
    if logBox then
        logBox.Text = sessionLog
    end
end

local function PersistSettings()
    SaveConfig(
        itm.SavePathEdit.Text,
        itm.ColorCombo.CurrentText,
        itm.PresetCombo.CurrentText,
        itm.ChkKeepOriginal.Checked,
        itm.ChkKeepAlpha.Checked,
        itm.FormatCombo.CurrentText,
        itm.ChkCopyAlpha.Checked
    )
end

local function ExecuteCopyFrame(auto_save_enabled)
    _G.DVR_COPYPASTA_SAVE_DIR = itm.SavePathEdit.Text
    _G.DVR_COPYPASTA_PASTE_COLOR = itm.ColorCombo.CurrentText

    local function ShowError(message)
        ui_log("❌ " .. message)
    end

    local projectManager = resolve:GetProjectManager()
    local project = projectManager and projectManager:GetCurrentProject() or nil
    if not project then
        ShowError("No hay un proyecto activo.")
        return nil
    end

    local timeline = project:GetCurrentTimeline()
    local tempRoot = os.getenv("TEMP") or "C:\\Windows\\Temp"
    local captureDir = tempRoot .. "\\dvr_copypasta_preview\\cap_" .. tostring(os.time()) .. "_" .. tostring(math.random(1000, 9999))
    if not ensureDir(captureDir) then
        ShowError("No se pudo crear la carpeta temporal.")
        return nil
    end

    local page = resolve:GetCurrentPage()
    local framePath = nil
    local copyAlpha = itm.ChkCopyAlpha and itm.ChkCopyAlpha.Checked
    if copyAlpha == nil then copyAlpha = false end

    if page == "fusion" then
        local comp = fusion:GetCurrentComp()
        if not comp then
            ShowError("No se encontró la composición Fusion activa.")
            return nil
        end
        local tool = comp.ActiveTool
        if not tool then
            ShowError("Selecciona un nodo para copiar.")
            return nil
        end

        local saver = comp:AddTool("Saver", -32768, -32768)
        if not saver then
            ShowError("No se pudo crear el nodo Saver.")
            return nil
        end

        local baseClip = captureDir .. "\\frame.png"
        saver.Clip = baseClip
        saver.OutputFormat = "PNGFormat"
        -- Guardamos siempre el alpha del render: si el usuario no lo quiere,
        -- el helper lo aplana sobre blanco (mejor que un fondo negro).
        pcall(function() saver:SetInput("SaveAlpha", 1) end)
        pcall(function() saver:SetInput("PNGFormat.SaveAlpha", 1) end)

        local out = tool:FindMainOutput(1)
        if not out then
            ShowError("El nodo seleccionado no tiene una salida válida.")
            pcall(function() saver:Delete() end)
            return nil
        end
        saver:ConnectInput("Input", out)

        local attrs = comp:GetAttrs()
        local oldStart = attrs.COMPN_RenderStart
        local oldEnd = attrs.COMPN_RenderEnd
        local t = comp.CurrentTime
        local ok, err = pcall(function()
            comp:Render({ Start = t, End = t, Wait = true, Tool = saver })
        end)
        if oldStart and oldEnd then
            pcall(function() comp:SetAttrs({ COMPN_RenderStart = oldStart, COMPN_RenderEnd = oldEnd }) end)
        end
        pcall(function() saver:Delete() end)

        if not ok then
            ShowError("Fusion no pudo renderizar el frame: " .. tostring(err))
            return nil
        end

        framePath = findRenderedFile(captureDir, baseClip)
        if not framePath then
            ShowError("Fusion no generó el PNG del frame.")
            return nil
        end
    else
        if not timeline then
            ShowError("No hay una timeline activa.")
            return nil
        end

        local frameCandidate = captureDir .. "\\frame.png"
        local okApi, apiRes = pcall(function() return timeline:ExportCurrentFrameAsStill(frameCandidate) end)
        local exported = (okApi and apiRes) and true or false

        if exported then
            local waited = 0
            while waited < 5 and not fileHasBytes(frameCandidate) do
                sleep(0.1)
                waited = waited + 0.1
            end
            if fileHasBytes(frameCandidate) then
                framePath = frameCandidate
            end
        end

        if not framePath then
            local gallery = project:GetGallery()
            local album = gallery and gallery:GetCurrentStillAlbum() or nil
            if album then
                local still = timeline:GrabStill()
                if resolve:GetCurrentPage() ~= page then
                    pcall(function() resolve:OpenPage(page) end)
                end
                if still then
                    local prefix = "dvr_frame_"
                    local exportedStills = album:ExportStills({ still }, captureDir, prefix, "png")
                    if exportedStills then
                        framePath = findRenderedFile(captureDir, captureDir .. "\\" .. prefix)
                    end
                    pcall(function() album:DeleteStills({ still }) end)
                end
            end
        end

        if not framePath then
            ShowError("No se pudo exportar el frame. Coloca el cursor sobre un clip.")
            return nil
        end
    end

    local baseDir = normalizePath(_G.DVR_COPYPASTA_SAVE_DIR or "")
    if baseDir == "" then baseDir = defaultPath end
    if not ensureDir(baseDir) then
        baseDir = defaultPath
        ensureDir(baseDir)
    end

    local projectName = project:GetName() or "Proyecto"
    local timelineName = (timeline and timeline:GetName()) or "Sin timeline"
    local saveDir = baseDir .. "\\" .. cleanFilename(projectName) .. "\\" .. cleanFilename(timelineName) .. "\\You copied"

    local finalPath = framePath
    if auto_save_enabled then
        if not ensureDir(saveDir) then
            ShowError("No se pudo crear la carpeta de destino.")
            return nil
        end
        local ext = framePath:match("^.+(%..+)$") or ".png"
        finalPath = saveDir .. "\\copied_frame_" .. os.date("%Y%m%d_%H%M%S") .. "_img" .. ext
        if not copyFileBytes(framePath, finalPath) then
            ShowError("No se pudo guardar el frame copiado.")
            return nil
        end
        _G.LAST_COPIED_DIR = saveDir
    end

    _G.LAST_COPIED_FRAME = finalPath

    local copied, copyErr = runHelper({
        mode = "copy",
        filePath = finalPath,
        keepAlpha = copyAlpha and "1" or "0",
        flatten = copyAlpha and "0" or "1",
    })
    if not copied then
        ShowError(copyErr or "No se pudo poner la imagen en el portapapeles.")
    else
        if copied[1] and copied[1].path then
            _G.LAST_COPIED_FRAME = copied[1].path
        end
        ui_log("✅ Frame copiado al portapapeles" .. (copyAlpha and " (con alpha)" or ""))
    end
end

local function ExecutePasteImage()
    _G.DVR_COPYPASTA_SAVE_DIR = itm.SavePathEdit.Text
    _G.DVR_COPYPASTA_PASTE_COLOR = itm.ColorCombo.CurrentText

    local function ShowError(message)
        ui_log("❌ " .. message)
    end

    local projectManager = resolve:GetProjectManager()
    local project = projectManager and projectManager:GetCurrentProject() or nil
    if not project then
        ShowError("No hay un proyecto activo.")
        return nil
    end

    local mediaPool = project:GetMediaPool()
    local timeline = project:GetCurrentTimeline()

    local baseDir = normalizePath(_G.DVR_COPYPASTA_SAVE_DIR or "")
    if baseDir == "" then
        local cfg = readAll(configPath)
        if cfg then
            local p = cfg:match('saveDir%s*=%s*%[%[(.-)%]%]') or cfg:match('return%s+"(.-)"')
            baseDir = normalizePath(sanitizeUserPath(p) or "")
        end
    end
    if baseDir == "" or not ensureDir(baseDir) then
        baseDir = defaultPath
        ensureDir(baseDir)
    end

    local projectName = project:GetName() or "Proyecto"
    local timelineName = (timeline and timeline:GetName()) or "Sin timeline"
    local page = resolve:GetCurrentPage()
    local pageNames = {
        media = "Media Page",
        cut = "Cut Page",
        edit = "Edit Page",
        fusion = "Fusion Page",
        color = "Color Page",
        fairlight = "Fairlight Page",
        deliver = "Deliver Page"
    }
    local pageName = pageNames[page] or "Unknown Page"

    local saveDir = baseDir .. "\\" .. cleanFilename(projectName) .. "\\" .. cleanFilename(timelineName) .. "\\" .. cleanFilename(pageName)

    local keepOriginal = itm.ChkKeepOriginal and itm.ChkKeepOriginal.Checked
    if keepOriginal == nil then keepOriginal = true end
    local keepAlpha = itm.ChkKeepAlpha and itm.ChkKeepAlpha.Checked
    if keepAlpha == nil then keepAlpha = true end
    local formatText = itm.FormatCombo and itm.FormatCombo.CurrentText or "Auto (recomendado)"

    local files, helperErr = runHelper({
        mode = "paste",
        saveDir = saveDir,
        keepOriginal = keepOriginal and "1" or "0",
        keepAlpha = keepAlpha and "1" or "0",
        flatten = (not keepAlpha) and "1" or "0",
        format = formatValue(formatText),
    })
    if not files then
        ShowError(helperErr or "No hay ninguna imagen en el portapapeles.")
        return nil
    end

    local filepaths = {}
    for _, f in ipairs(files) do
        table.insert(filepaths, f.path)
    end

    local function getOrCreateBin(parentFolder, name)
        if not parentFolder then return nil end
        local subFolders = parentFolder:GetSubFolderList()
        if subFolders then
            for _, folder in ipairs(subFolders) do
                if folder:GetName() == name then
                    return folder
                end
            end
        end
        local created = mediaPool:AddSubFolder(parentFolder, name)
        pcall(function() mediaPool:RefreshFolders() end)
        return created
    end

    local rootFolder = mediaPool:GetRootFolder()
    if not rootFolder then
        ShowError("No se pudo acceder al Media Pool.")
        return nil
    end
    local masterBin = getOrCreateBin(rootFolder, "📂From Copy Pasta")
    local timelineBin = getOrCreateBin(masterBin, "🗃️ " .. timelineName)
    local targetBin = getOrCreateBin(timelineBin, pageName) or masterBin or rootFolder

    pcall(function() mediaPool:RefreshFolders() end)
    local folderSet = mediaPool:SetCurrentFolder(targetBin)
    if not folderSet then
        pcall(function() mediaPool:RefreshFolders() end)
        mediaPool:SetCurrentFolder(targetBin)
    end

    local imported_items = mediaPool:ImportMedia(filepaths)
    if not imported_items or #imported_items == 0 then
        ShowError("No se pudo importar la imagen al Media Pool.")
        return nil
    end

    -- Si Resolve no alcanzó a cambiar de carpeta, mover los clips al bin correcto.
    pcall(function()
        local currentFolder = mediaPool:GetCurrentFolder()
        local currentName = currentFolder and currentFolder:GetName() or ""
        local targetName = targetBin and targetBin:GetName() or ""
        if targetName ~= "" and currentName ~= targetName then
            mediaPool:MoveClips(imported_items, targetBin)
        end
    end)

    local alphaCount = 0
    for i, item in ipairs(imported_items) do
        local meta = files[i]
        if meta and meta.hasAlpha then
            alphaCount = alphaCount + 1
            if item.SetClipProperty then
                pcall(function() item:SetClipProperty("Alpha mode", "Straight") end)
            end
        end
    end

    if page == "fusion" then
        local comp = fusion.CurrentComp
        if comp then
            comp:Lock()
            local ok, err = pcall(function()
                for i, fp in ipairs(filepaths) do
                    local loader = comp:AddTool("Loader", -32768 + (i - 1) * 140, -32768)
                    if loader then
                        loader.Clip = fp:gsub("\\", "/")
                    end
                end
            end)
            comp:Unlock()
            if not ok then
                ui_log("⚠️ Error creando Loader: " .. tostring(err))
            end
            ui_log("✅ Imagen pegada en Fusion como Loader (" .. #filepaths .. ")")
            _G.LAST_PASTED_DIR = saveDir
            return nil
        else
            ui_log("⚠️ Sin composición Fusion activa; se pega en la timeline.")
        end
    end

    if timeline then
        local timecode = timeline:GetCurrentTimecode()
        local framerate = tonumber(project:GetSetting("timelineFrameRate")) or 24
        local recordFrame = timeline:GetStartFrame() or 0

        local h, m, s, frm
        if timecode then
            h, m, s, frm = timecode:match("(%d+):(%d+):(%d+)[:;](%d+)")
        end
        if h then
            h, m, s, frm = tonumber(h), tonumber(m), tonumber(s), tonumber(frm)
            local fpsInt = math.floor(framerate + 0.5)
            local drop = timecode:find(";") ~= nil
            local totalMinutes = h * 60 + m
            local totalFrames = (totalMinutes * 60 + s) * fpsInt + frm
            if drop and (fpsInt == 30 or fpsInt == 60) then
                local dropFrames = (fpsInt == 60) and 4 or 2
                totalFrames = totalFrames - dropFrames * (totalMinutes - math.floor(totalMinutes / 10))
            end
            recordFrame = totalFrames
        end

        local fpsInt = math.floor(framerate + 0.5)
        local pasteDuration = fpsInt * 5
        local totalDuration = pasteDuration * #filepaths
        local trackCount = timeline:GetTrackCount("video")
        local targetTrack = nil

        if trackCount == 0 then
            timeline:AddTrack("video")
            targetTrack = 1
        else
            for i = 1, trackCount do
                local items = timeline:GetItemListInTrack("video", i)
                local collision = false
                if items then
                    for _, item in pairs(items) do
                        if type(item) == "userdata" and item.GetStart then
                            local s0 = item:GetStart()
                            local e0 = item:GetEnd()
                            if recordFrame < e0 and (recordFrame + totalDuration) > s0 then
                                collision = true
                                break
                            end
                        end
                    end
                end
                if not collision then
                    targetTrack = i
                    break
                end
            end
            if not targetTrack then
                timeline:AddTrack("video")
                targetTrack = trackCount + 1
            end
        end

        local clipInfos = {}
        for i, item in ipairs(imported_items) do
            table.insert(clipInfos, {
                mediaPoolItem = item,
                trackIndex = targetTrack,
                recordFrame = recordFrame + (i - 1) * pasteDuration,
            })
        end

        local res = mediaPool:AppendToTimeline(clipInfos)
        if not res or (type(res) == "table" and #res == 0) then
            local fallback = {}
            for _, ci in ipairs(clipInfos) do
                local one = mediaPool:AppendToTimeline({ ci })
                if one then
                    for _, x in ipairs(one) do table.insert(fallback, x) end
                end
            end
            res = fallback
        end

        if res and #res > 0 then
            local color = _G.DVR_COPYPASTA_PASTE_COLOR or "Default Color"
            if color ~= "Default Color" then
                for _, item in ipairs(res) do
                    if type(item) == "userdata" and item.SetClipColor then
                        pcall(function() item:SetClipColor(color) end)
                    end
                end
            end

            local meta = files[1] or {}
            local fmt = tostring(meta.ext or ".png"):gsub("^%.", ""):upper()
            if fmt == "" then fmt = "PNG" end
            local alphaTxt = alphaCount > 0 and "alpha real conservado" or "sin alpha"
            ui_log(string.format("✅ %d imagen(es) pegada(s) · %s · %s×%s · %s", #res, fmt, tostring(meta.width or "?"), tostring(meta.height or "?"), alphaTxt))
            if color ~= "Default Color" then
                ui_log("  > Color de clip: " .. color)
            end
            _G.LAST_PASTED_DIR = saveDir
        else
            ShowError("No se pudo agregar la imagen a la timeline.")
        end
    else
        ShowError("La imagen se importó al Media Pool, pero no hay una timeline activa.")
    end
end

-- Event handlers

window.On.BtnBrowse.Clicked = function(ev)
    -- Use DaVinci Resolve's beautiful native dark-themed folder picker instead of the ancient Windows tree!
    local result = fusion:RequestDir(itm.SavePathEdit.Text)
    if result and result ~= "" then
        -- Normalize the path slashes
        result = result:gsub("\\\\", "/")
        result = result:gsub("/$", "")
        
        if result ~= "" then
            itm.SavePathEdit.Text = result
            ui_log("📂 Selected path. Click 'Save Preset' to keep.")
        end
    end
end

window.On.BtnOpenFolder.Clicked = function(ev)
    local path = itm.SavePathEdit.Text
    if path and path ~= "" then
        openExternal(normalizePath(path))
        ui_log("📂 Opened folder in Windows Explorer.")
    end
end

window.On.BtnYouTube.Clicked = function(ev)
    openExternal("https://www.youtube.com/@alokvideoeditornp")
    ui_log("📺 Opened YouTube Channel")
end


local function RefreshPresets(selectName)
    itm.PresetCombo:Clear()
    itm.PresetCombo:AddItem("--- Custom ---")
    local presets = GetPresetList()
    local toSelect = 0
    for i, p in ipairs(presets) do
        itm.PresetCombo:AddItem(p)
        if p == selectName then
            toSelect = i
        end
    end
    itm.PresetCombo.CurrentIndex = toSelect
end

RefreshPresets(loadedPreset)

window.On.PresetCombo.CurrentIndexChanged = function(ev)
    local idx = itm.PresetCombo.CurrentIndex
    local name = itm.PresetCombo.CurrentText
    if idx > 0 and name ~= "--- Custom ---" then
        local path, color = LoadPreset(name)
        if path then
            itm.SavePathEdit.Text = path
            for i=0, #colorData-1 do
                if colorData[i+1][1] == color then
                    itm.ColorCombo.CurrentIndex = i
                    break
                end
            end
            ui_log("📂 Loaded Preset: " .. name)
            PersistSettings()
        end
    else
        PersistSettings()
    end
end

window.On.BtnSavePreset.Clicked = function(ev)
    saveItm.PresetNameEdit.Text = ""
    saveWin:Show()
end

saveWin.On.BtnConfirmSave.Clicked = function(ev)
    local name = saveItm.PresetNameEdit.Text
    if name and name ~= "" then
        name = name:gsub('^%s*(.-)%s*$', '%1') -- trim
        name = name:gsub('[\\/:*?"<>|]', "_")
        if name ~= "" then
            SavePreset(name, itm.SavePathEdit.Text, itm.ColorCombo.CurrentText)
            ui_log("✅ Preset Saved: " .. name)
            saveWin:Hide()
            RefreshPresets(name)
            PersistSettings()
        end
    end
end

saveWin.On.BtnCancelSave.Clicked = function(ev)
    saveWin:Hide()
end

saveWin.On.SavePresetWin_v2.Close = function(ev)
    saveWin:Hide()
end

window.On.BtnShowDelete.Clicked = function(ev)
    delItm.DelPresetCombo:Clear()
    local presets = GetPresetList()
    if #presets == 0 then
        ui_log("❌ No presets to delete.")
        return
    end
    for _, p in ipairs(presets) do
        delItm.DelPresetCombo:AddItem(p)
    end
    delWin:Show()
end

delWin.On.BtnConfirmDel.Clicked = function(ev)
    local name = delItm.DelPresetCombo.CurrentText
    if name and name ~= "" then
        local filePath = presetDir .. name .. ".lua"
        os.remove(filePath)
        ui_log("🗑️ Deleted Preset: " .. name)
        delWin:Hide()
        
        local currentMain = itm.PresetCombo.CurrentText
        if currentMain == name then
            currentMain = "--- Custom ---"
        end
        RefreshPresets(currentMain)
    end
end

delWin.On.BtnCancelDel.Clicked = function(ev)
    delWin:Hide()
end

delWin.On.DeletePresetWin_v2.Close = function(ev)
    delWin:Hide()
end

window.On.ColorCombo.CurrentIndexChanged = function(ev)
    local cleanColor = itm.ColorCombo.CurrentText
    UpdateColorPreview(cleanColor)
    PersistSettings()
    if uiReady and cleanColor ~= lastColorLogged then
        lastColorLogged = cleanColor
        ui_log("🎨 Selected paste color to " .. cleanColor)
    end
end

window.On.FormatCombo.CurrentIndexChanged = function(ev)
    PersistSettings()
    local fmt = itm.FormatCombo.CurrentText
    if uiReady and fmt ~= lastFormatLogged then
        lastFormatLogged = fmt
        ui_log("🖼️ Image format: " .. fmt)
    end
end

window.On.ChkKeepOriginal.Clicked = function(ev)
    PersistSettings()
end

window.On.ChkKeepAlpha.Clicked = function(ev)
    PersistSettings()
end

window.On.ChkCopyAlpha.Clicked = function(ev)
    PersistSettings()
end

window.On.ChkAutoExplore.Clicked = function(ev)
    PersistSettings()
end





window.On.BtnCopy.Clicked = function(ev)
    itm.BtnCopy.Text = "⏳  Copying..."
    itm.BtnCopy.Enabled = false
    ui_log("▶ Running Copy Frame...")

    local ok, err = pcall(ExecuteCopyFrame, itm.ChkAutoExplore.Checked)
    if not ok then ui_log("❌ " .. tostring(err)) end

    if _G.LAST_COPIED_FRAME then
        local fixed_path = _G.LAST_COPIED_FRAME:gsub("\\", "/")
        -- Deep Fix: Use HTML to strictly constrain the image height so it cannot shatter the UI layout engine
        itm.PreviewLabel.Text = "<html><body><center><img src='file:///" .. fixed_path .. "' height='85'></center></body></html>"
        itm.PreviewLabel.StyleSheet = "border: 1px solid #40405A; background-color: #05050A;"
    end

    itm.BtnCopy.Text = "📷  Copy Frame to Clipboard"
    itm.BtnCopy.Enabled = true
end

window.On.BtnPaste.Clicked = function(ev)
    itm.BtnPaste.Text = "⏳  Pasting..."
    itm.BtnPaste.Enabled = false
    ui_log("▶ Running Paste Image...")

    local ok, err = pcall(ExecutePasteImage)
    if not ok then ui_log("❌ " .. tostring(err)) end

    itm.BtnPaste.Text = "📥  Paste Image to Timeline"
    itm.BtnPaste.Enabled = true
end

window.On.BtnClear.Clicked = function(ev)
    itm.Log.Text = ""
    sessionLog = ""
end

window.On.CopyPastaUIAA.Close = function(ev)
    PersistSettings()
    -- No borramos la carpeta temporal: el portapapeles puede seguir apuntando
    -- al archivo del frame copiado. Windows la limpia periódicamente.
    dispatcher:ExitLoop()
end

-- Show the window
window:Show()
window:Resize({ WIN_W, WIN_H })
uiReady = true
ui_log("Copy Pasta V2.1 · sin recompresión innecesaria y sin ventanas CMD")
dispatcher:RunLoop()
window:Hide()
