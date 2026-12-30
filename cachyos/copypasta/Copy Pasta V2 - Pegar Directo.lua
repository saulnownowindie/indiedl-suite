-- Copy Pasta V2 - Pegar Directo.lua
-- Atajo directo: pega la imagen del portapapeles en la timeline SIN abrir la UI.
-- Reutiliza CopyPastaHelper.py y config.lua de la carpeta del plugin.
-- El script original "Copy Paste UI.lua" sigue abriendo la interfaz con su atajo.
-- Requiere DaVinci Resolve Studio.

local resolve = Resolve()
if not resolve then return end
local fusion = resolve:Fusion()

-- La carpeta del plugin se deduce del propio archivo. Si Fusion no expone
-- debug.getinfo, se usa la ruta estándar de Resolve en Linux.
local home = os.getenv("HOME") or "/tmp"
local documentsHome = os.getenv("XDG_DOCUMENTS_DIR")
if not documentsHome or documentsHome == "" then
    documentsHome = home .. "/Documents"
end
local dataHome = os.getenv("XDG_DATA_HOME")
if not dataHome or dataHome == "" then
    dataHome = home .. "/.local/share"
end

local function dirDeEsteArchivo()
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

local scriptDir = dirDeEsteArchivo() .. "/"
local configPath = scriptDir .. "config.lua"
local defaultPath = documentsHome .. "/Davinci Resolve Copy Pasta V2"

-- Comillas seguras para rutas que van a una línea de shell.
local function shellQuote(s)
    return "'" .. tostring(s):gsub("'", "'\\''") .. "'"
end

math.randomseed(os.time())

local function normalizePath(p)
    if not p then return p end
    p = tostring(p):gsub("\\", "/")
    p = p:gsub("/+", "/")
    return p:gsub("/+$", "")
end

local function fileExists(p)
    if not p or p == "" then return false end
    local f = io.open(p, "rb")
    if f then f:close(); return true end
    return false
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

local function ensureDir(path)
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
    os.execute('mkdir -p ' .. shellQuote(path) .. ' >/dev/null 2>&1')
    f = io.open(probe, "wb")
    if f then f:close(); os.remove(probe); return true end
    return false
end

local function cleanFilename(name)
    if not name then return "Sin nombre" end
    local cleaned = tostring(name):gsub('[<>:"/\\|?*%$`]', '_')
    return cleaned:gsub("^%s*(.-)%s*$", "%1")
end

local function sleep(seconds)
    if bmd and type(bmd.wait) == "function" then
        bmd.wait(seconds)
        return
    end
    local target = os.clock() + (seconds or 0.1)
    while os.clock() < target do end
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

local function launchHidden(command)
    if bmd and type(bmd.executebg) == "function" then
        local ok, res = pcall(bmd.executebg, command, true)
        if ok and res ~= false then return true end
    end
    if type(eyeon) == "table" and type(eyeon.executebg) == "function" then
        local ok, res = pcall(eyeon.executebg, command, true)
        if ok and res ~= false then return true end
    end
    if type(os.execute) == "function" then
        os.execute(command .. " >/dev/null 2>&1 &")
    elseif type(io.popen) == "function" then
        local handle = io.popen(command .. " >/dev/null 2>&1 &")
        if handle then handle:close() end
    end
    return true
end

local function avisar(msg)
    -- print queda en la consola de Resolve; notify-send da feedback sin UI.
    print("[CopyPasta] " .. tostring(msg))
    if fileExists("/usr/bin/notify-send") or fileExists("/bin/notify-send") then
        pcall(launchHidden, "notify-send -i edit-paste -t 4000 " .. shellQuote("Copy Pasta V2") .. " " .. shellQuote(msg))
    end
end

local function parseBool(content, key, default)
    local v = content:match(key .. "%s*=%s*(%a+)")
    if v == "true" then return true end
    if v == "false" then return false end
    return default
end

local function formatValue(s)
    local t = tostring(s or ""):lower()
    if t:find("png", 1, true) then return "png" end
    if t:find("jpeg", 1, true) or t:find("jpg", 1, true) then return "jpeg" end
    return "auto"
end

local function cargarConfig()
    local cfg = {
        saveDir = defaultPath,
        pasteColor = "Blue",
        keepOriginal = true,
        keepAlpha = true,
        imageFormat = "auto",
    }
    local content = readAll(configPath)
    if content then
        local path = content:match('saveDir%s*=%s*%[%[(.-)%]%]')
        if path and not path:match("^[a-zA-Z]:[\\/]") then
            cfg.saveDir = normalizePath(path)
        end
        local color = content:match('pasteColor%s*=%s*["\'](.-)["\']')
        if color and color ~= "" then cfg.pasteColor = color end
        cfg.keepOriginal = parseBool(content, "keepOriginal", true)
        cfg.keepAlpha = parseBool(content, "keepAlpha", true)
        local fmt = content:match('imageFormat%s*=%s*["\'](.-)["\']')
        if fmt and fmt ~= "" then cfg.imageFormat = fmt end
    end
    return cfg
end

-- Protocolo req/resp compartido con la UI (mismo CopyPastaHelper.py).
local function runHelper(req)
    local tempRoot = os.getenv("TMPDIR") or "/tmp"
    local workDir = tempRoot .. "/CopyPastaV2"
    if not ensureDir(workDir) then return nil, "No se pudo crear la carpeta temporal." end

    -- ID único aunque el atajo se dispare dos veces en el mismo segundo.
    local reqPath, respPath, id
    for _ = 1, 50 do
        id = tostring(os.time()) .. "_" ..
            (tostring(os.clock()):gsub("%.", "")) .. "_" ..
            tostring(math.random(100000, 999999))
        reqPath = workDir .. "/req_" .. id .. ".txt"
        respPath = workDir .. "/resp_" .. id .. ".txt"
        if not fileExists(reqPath) and not fileExists(respPath) then break end
    end

    local lines = {}
    for k, v in pairs(req) do
        table.insert(lines, tostring(k) .. "=" .. tostring(v))
    end
    if not writeAll(reqPath, table.concat(lines, "\n") .. "\n") then
        return nil, "No se pudo escribir la peticion del portapapeles."
    end

    local helper = scriptDir .. "CopyPastaHelper.py"
    if not fileExists(helper) then
        os.remove(reqPath)
        return nil, "Falta CopyPastaHelper.py en la carpeta del plugin."
    end
    local py = scriptDir .. "venv/bin/python"
    if not fileExists(py) then py = "python3" end

    launchHidden('"' .. py .. '" "' .. helper .. '" --request "' .. reqPath .. '" --response "' .. respPath .. '"')

    if not waitForFile(respPath, 30) then
        os.remove(reqPath)
        return nil, "El asistente no respondio. Revisa Python, Pillow y wl-clipboard/xclip."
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

local function pegarDirecto()
    local cfg = cargarConfig()

    local projectManager = resolve:GetProjectManager()
    local project = projectManager and projectManager:GetCurrentProject() or nil
    if not project then
        avisar("No hay un proyecto activo.")
        return
    end

    local mediaPool = project:GetMediaPool()
    local timeline = project:GetCurrentTimeline()

    local baseDir = normalizePath(cfg.saveDir)
    if baseDir == "" or not ensureDir(baseDir) then
        baseDir = defaultPath
        ensureDir(baseDir)
    end

    local projectName = project:GetName() or "Proyecto"
    local timelineName = (timeline and timeline:GetName()) or "Sin timeline"
    local page = resolve:GetCurrentPage()
    local pageNames = {
        media = "Media Page", cut = "Cut Page", edit = "Edit Page",
        fusion = "Fusion Page", color = "Color Page", fairlight = "Fairlight Page",
        deliver = "Deliver Page",
    }
    local pageName = pageNames[page] or "Unknown Page"
    local saveDir = baseDir .. "/" .. cleanFilename(projectName) .. "/" ..
        cleanFilename(timelineName) .. "/" .. cleanFilename(pageName)

    local files, helperErr = runHelper({
        mode = "paste",
        saveDir = saveDir,
        keepOriginal = cfg.keepOriginal and "1" or "0",
        keepAlpha = cfg.keepAlpha and "1" or "0",
        flatten = (not cfg.keepAlpha) and "1" or "0",
        format = formatValue(cfg.imageFormat),
    })
    if not files then
        avisar(helperErr or "No hay imagen en el portapapeles.")
        return
    end

    local filepaths = {}
    for _, f in ipairs(files) do table.insert(filepaths, f.path) end

    local function getOrCreateBin(parentFolder, name)
        if not parentFolder then return nil end
        local subFolders = parentFolder:GetSubFolderList()
        if subFolders then
            for _, folder in ipairs(subFolders) do
                if folder:GetName() == name then return folder end
            end
        end
        local created = mediaPool:AddSubFolder(parentFolder, name)
        pcall(function() mediaPool:RefreshFolders() end)
        return created
    end

    local rootFolder = mediaPool:GetRootFolder()
    if not rootFolder then
        avisar("No se pudo acceder al Media Pool.")
        return
    end
    local masterBin = getOrCreateBin(rootFolder, "📂From Copy Pasta")
    local timelineBin = getOrCreateBin(masterBin, "🗃️ " .. timelineName)
    local targetBin = getOrCreateBin(timelineBin, pageName) or masterBin or rootFolder
    pcall(function() mediaPool:RefreshFolders() end)
    if not mediaPool:SetCurrentFolder(targetBin) then
        pcall(function()
            mediaPool:RefreshFolders()
            mediaPool:SetCurrentFolder(targetBin)
        end)
    end

    local imported = mediaPool:ImportMedia(filepaths)
    if not imported or #imported == 0 then
        avisar("No se pudo importar la imagen al Media Pool.")
        return
    end
    pcall(function()
        local current = mediaPool:GetCurrentFolder()
        local currentName = current and current:GetName() or ""
        local targetName = targetBin and targetBin:GetName() or ""
        if targetName ~= "" and currentName ~= targetName then
            mediaPool:MoveClips(imported, targetBin)
        end
    end)

    local alphaCount = 0
    for i, item in ipairs(imported) do
        if files[i] and files[i].hasAlpha then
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
                    if loader then loader.Clip = fp:gsub("\\", "/") end
                end
            end)
            comp:Unlock()
            if not ok then
                avisar("Error creando Loader en Fusion: " .. tostring(err))
            else
                avisar("Imagen pegada en Fusion como Loader (" .. #filepaths .. ")")
            end
            return
        end
    end

    if not timeline then
        avisar("La imagen se importó al Media Pool, pero no hay timeline activa.")
        return
    end

    local timecode = timeline:GetCurrentTimecode()
    local framerate = tonumber(project:GetSetting("timelineFrameRate")) or 24
    local fpsInt = math.floor(framerate + 0.5)
    local recordFrame = timeline:GetStartFrame() or 0
    if timecode then
        local h, m, s, frm = timecode:match("(%d+):(%d+):(%d+)[:;](%d+)")
        if h then
            h, m, s, frm = tonumber(h), tonumber(m), tonumber(s), tonumber(frm)
            local drop = timecode:find(";") ~= nil
            local totalMinutes = h * 60 + m
            recordFrame = (totalMinutes * 60 + s) * fpsInt + frm
            if drop and (fpsInt == 30 or fpsInt == 60) then
                local dropFrames = (fpsInt == 60) and 4 or 2
                recordFrame = recordFrame - dropFrames *
                    (totalMinutes - math.floor(totalMinutes / 10))
            end
        end
    end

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
                        local s0, e0 = item:GetStart(), item:GetEnd()
                        if recordFrame < e0 and (recordFrame + totalDuration) > s0 then
                            collision = true
                            break
                        end
                    end
                end
            end
            if not collision then targetTrack = i; break end
        end
        if not targetTrack then
            timeline:AddTrack("video")
            targetTrack = trackCount + 1
        end
    end

    local clipInfos = {}
    for i, item in ipairs(imported) do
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

    if not res or #res == 0 then
        avisar("No se pudo agregar la imagen a la timeline.")
        return
    end

    local color = cfg.pasteColor
    if color and color ~= "" and color ~= "Default Color" then
        for _, item in ipairs(res) do
            if type(item) == "userdata" and item.SetClipColor then
                pcall(function() item:SetClipColor(color) end)
            end
        end
    end

    local meta = files[1] or {}
    local fmt = tostring(meta.ext or ".png"):gsub("^%.", ""):upper()
    if fmt == "" then fmt = "PNG" end
    local alphaTxt = alphaCount > 0 and "alpha real" or "sin alpha"
    avisar(string.format("Pegada(s) %d imagen(es) · %s · %sx%s · %s",
        #res, fmt, tostring(meta.width or "?"), tostring(meta.height or "?"), alphaTxt))
end

local ok, err = pcall(pegarDirecto)
if not ok then avisar("Error: " .. tostring(err)) end
