@echo off
echo.
echo Registrando la tarea programada "IndieDL Refrescar Cookies YouTube"...
echo (Refresca las cookies de YouTube todos los dias a las 04:00 y al iniciar sesion)
echo.
schtasks /Create /TN "IndieDL Refrescar Cookies YouTube" /XML "%~dp0refresh_yt_cookies.task.xml" /F
if errorlevel 1 (
  echo.
  echo No se pudo registrar automaticamente. Cerrá esta ventana, hace clic derecho
  echo en este archivo y elegí "Ejecutar como administrador".
) else (
  echo.
  echo Listo. La tarea quedo activa y correra sola de ahora en mas.
)
echo.
pause
