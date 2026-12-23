@echo off
chcp 65001 >nul
title AI Group Action - AI 5 (Mat & Tay tren PC)
cd /d "%~dp0"

echo ========================================================
echo   AI GROUP ACTION - AI 5 LOCAL AGENT (WINDOWS PC)
echo ========================================================

where python >nul 2>&1
if errorlevel 1 (
    echo [LOI] Khong tim thay Python tren may. Hay cai Python 3.10+ va tich "Add Python to PATH".
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [CAI DAT LAN DAU] Dang tao moi truong ao co lap .venv...
    python -m venv .venv
    call ".venv\Scripts\activate.bat"
    python -m pip install --upgrade pip
    pip install -r requirements.txt
    echo [CAI DAT LAN DAU] Dang tai trinh duyet Chromium rieng cho AI 5...
    playwright install chromium
) else (
    call ".venv\Scripts\activate.bat"
)

if not exist ".env" (
    if exist ".env.example" (
        copy ".env.example" ".env" >nul
        echo.
        echo [CHU Y] Da tao file .env tu mau .env.example.
        echo Hay mo file .env bang Notepad, dien AGA_AUTH_SECRET, GEMINI_API_KEYS, TELEGRAM_BOT_TOKEN roi chay lai!
        notepad ".env"
        exit /b 0
    )
)

if "%~1"=="--auto" (
    python ai5_local_agent.py --once
    exit /b 0
)

:MENU
echo.
echo Chon che do hoat dong cho AI 5:
echo   [1] Chay 1 phien: Xu ly het phieu cho + Tu nap kho dem 15 san pham (Khuyen dung)
echo   [2] Dang nhap lan dau: Shopee, Shopee Affiliate va Facebook (Luu ho so rieng)
echo   [3] Chi soi nhanh Suc khoe va De xuat Fanpage
echo   [4] Chay truc canh lien tuc (Kiem tra phieu moi 20 phut khi mo may)
echo   [0] Thoat
echo.
set /p choice=Nhap so (0-4) roi nhan Enter: 

if "%choice%"=="1" (
    python ai5_local_agent.py --once
    pause
    goto MENU
)
if "%choice%"=="2" (
    python ai5_local_agent.py --setup-login
    pause
    goto MENU
)
if "%choice%"=="3" (
    python ai5_local_agent.py --check-health
    pause
    goto MENU
)
if "%choice%"=="4" (
    python ai5_local_agent.py --loop --interval-min 20
    pause
    goto MENU
)
if "%choice%"=="0" exit /b 0

echo Lua chon khong hop le!
goto MENU