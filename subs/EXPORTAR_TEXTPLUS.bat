@echo off
setlocal
set "APP=%LOCALAPPDATA%\IndieDL"

rem Funciona tanto desde la instalacion como desde una copia del repo.
set "PY=%APP%\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

set "SCRIPT=%APP%\subs\ExportarTextPlus.py"
if not exist "%SCRIPT%" set "SCRIPT=%~dp0app\ExportarTextPlus.py"
if not exist "%SCRIPT%" goto :falta

echo.
echo   Leyendo los Text+ de la timeline activa de DaVinci Resolve...
echo.
"%PY%" "%SCRIPT%" %*
set "RC=%ERRORLEVEL%"
echo.
echo   Listo. Revisa _ultima_exportacion.txt en la carpeta de salida:
echo   %APP%\textplus_exportados
echo.
pause
exit /b %RC%

:falta
echo.
echo   No encontre ExportarTextPlus.py.
echo   Ejecuta INSTALAR.bat (una sola vez) o dejá este .bat junto a la carpeta app.
echo.
pause
exit /b 1
