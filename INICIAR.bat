@echo off
setlocal
cd /d "%~dp0"
title Bot multimedia para Discord

where py >nul 2>nul
if errorlevel 1 (
  echo No encuentro Python en este PC.
  echo Instala Python 3.10 o superior desde https://www.python.org/downloads/
  echo Durante la instalacion marca "Add Python to PATH".
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Preparando el entorno de Python...
  py -3 -m venv .venv
  if errorlevel 1 (
    echo No pude crear el entorno virtual.
    pause
    exit /b 1
  )
)

echo Comprobando dependencias...
".venv\Scripts\python.exe" -c "import discord, dotenv" >nul 2>nul
if errorlevel 1 (
  echo Instalando dependencias por primera vez...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Hubo un error instalando las dependencias. Comprueba tu conexion a internet.
    pause
    exit /b 1
  )
)

if not exist ".env" (
  echo.
  echo Primera ejecucion: vamos a configurar el bot.
  ".venv\Scripts\python.exe" setup.py
  if errorlevel 1 (
    pause
    exit /b 1
  )
)

echo.
echo Encendiendo el bot...
echo Para apagarlo, pulsa Ctrl + C o cierra esta ventana.
echo.
".venv\Scripts\python.exe" bot.py
if errorlevel 1 (
  echo.
  echo El bot se detuvo con un error. Revisa el mensaje de arriba.
  pause
)
endlocal
