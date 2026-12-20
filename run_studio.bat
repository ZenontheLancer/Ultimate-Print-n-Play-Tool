@echo off
setlocal
cd /d "%~dp0"

REM Fast path: if virtual environment is already prepared, launch silently with zero console window
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py"
    exit /b 0
)

echo ================================================================
echo   Ultimate PnP Studio — Ilk Calistirma Kurulumu (.venv)
echo ================================================================
echo.

where py >nul 2>&1
if %ERRORLEVEL%==0 (
    set "PY_CMD=py -3"
) else (
    where python >nul 2>&1
    if %ERRORLEVEL%==0 (
        set "PY_CMD=python"
    ) else (
        echo [HATA] Python 3.10+ bulunamadi!
        echo Lutfen https://www.python.org/downloads/ adresinden Python kurun
        echo ve kurulumda "Add python.exe to PATH" secenegini isaretleyin.
        echo.
        pause
        exit /b 1
    )
)

echo [1/2] Sanal ortam (.venv) olusturuluyor...
%PY_CMD% -m venv "%~dp0.venv"
if errorlevel 1 (
    echo [HATA] Sanal ortam olusturulamadi.
    pause
    exit /b 1
)

echo [2/2] Gerekli paketler yukleniyor (requirements.txt)...
"%~dp0.venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
"%~dp0.venv\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
    echo [HATA] Paket kurulumu basarisiz oldu. Internet baglantinizi kontrol edin.
    pause
    exit /b 1
)

echo.
echo Kurulum tamamlandi! Ultimate PnP Studio baslatiliyor...
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py"
exit /b 0
