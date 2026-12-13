@echo off
:: Arma TraductorPGN.exe a partir de traductor_pgn.py en ESTA computadora.
:: (La forma mas facil es dejar que GitHub lo arme solo: ver Readme.md.)
:: Solo hace falta ejecutarlo una vez, o cada vez que se cambie el codigo.
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ========================================================
echo   Armando TraductorPGN.exe
echo ========================================================
echo.

:: 1) Buscar Python (primero el lanzador "py", despues "python")
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY (
    python --version >nul 2>&1 && set "PY=python"
)
if not defined PY (
    for %%V in (313 312 311) do (
        if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" (
            set PY="%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
        )
    )
)

:: 2) Si no hay Python, instalarlo
if not defined PY (
    echo [*] Python no esta instalado. Instalandolo, espera un momento...
    winget --version >nul 2>&1
    if errorlevel 1 (
        echo [!] No se pudo instalar automaticamente.
        echo     Se abre la pagina de Python: descarga e instala la version 3.12
        echo     y TILDA la casilla "Add python.exe to PATH". Despues ejecuta de nuevo este archivo.
        start https://www.python.org/downloads/windows/
        pause
        exit /b 1
    )
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
        set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    ) else (
        echo [OK] Python instalado. Cierra esta ventana y ejecuta de nuevo crear_exe.bat
        pause
        exit /b 0
    )
)
echo [OK] Python encontrado: !PY!

:: 3) Entorno aislado para compilar
if not exist "venv_build\Scripts\python.exe" (
    echo [*] Preparando el entorno de compilacion...
    !PY! -m venv venv_build || (echo [ERROR] No se pudo crear el entorno & pause & exit /b 1)
)
set "VPY=venv_build\Scripts\python.exe"

echo [*] Descargando las librerias necesarias...
"%VPY%" -m pip install --quiet --upgrade pip
"%VPY%" -m pip install --quiet --upgrade google-genai pyinstaller pillow tzdata || (echo [ERROR] Fallo la descarga. Revisa internet. & pause & exit /b 1)

:: 4) Icono (viene incluido; si falta, se genera)
if not exist "icono.ico" if exist "crear_icono.py" "%VPY%" crear_icono.py icono.ico >nul 2>&1
set "OPC_ICONO="
if exist "icono.ico" set "OPC_ICONO=--icon icono.ico --add-data icono.ico;."

echo [*] Armando el ejecutable (tarda un par de minutos)...
"%VPY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name TraductorPGN ^
    --collect-all google.genai ^
    --collect-data certifi ^
    --collect-data tzdata ^
    %OPC_ICONO% ^
    traductor_pgn.py
if errorlevel 1 (
    echo [ERROR] No se pudo armar el ejecutable. Revisa los mensajes de arriba.
    pause
    exit /b 1
)

move /y "dist\TraductorPGN.exe" "TraductorPGN.exe" >nul
rmdir /s /q dist 2>nul
rmdir /s /q build 2>nul
del /q TraductorPGN.spec 2>nul

echo.
echo ========================================================
echo [OK] Listo: TraductorPGN.exe (en esta misma carpeta)
echo Funciona solo, en cualquier Windows 10 u 11,
echo sin instalar Python ni nada mas.
echo ========================================================
explorer /select,"%~dp0TraductorPGN.exe"
pause
