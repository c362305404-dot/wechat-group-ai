@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo [1/3] Generating icon...
python make_icon.py
if errorlevel 1 exit /b 1

echo [2/3] Building frozen Windows client (WeChatGroupAI.exe)...
python -m PyInstaller --noconfirm --workpath build --distpath dist --windowed --onedir --name "WeChatGroupAI" --icon "app.ico" ^
  --exclude-module numpy --exclude-module PIL --exclude-module setuptools --exclude-module psutil --exclude-module tkinter ^
  --exclude-module matplotlib --exclude-module pandas --exclude-module scipy --exclude-module cryptography --exclude-module Crypto ^
  --add-data "index.html;." --add-data "manual.html;." --add-data "app_icon.png;." --add-data "app.ico;." --add-data "wechat_reader.ps1;." --add-data "wechat_sender.ps1;." --add-data "ocr_helper.ps1;." --add-data "window_dock.ps1;." --add-data "notify.ps1;." --add-data "config.example.json;." server.py
if errorlevel 1 exit /b 1

echo [3/3] Building Windows Installer via Inno Setup 6...
set "ISCC_EXE="
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if "%ISCC_EXE%"=="" if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if "%ISCC_EXE%"=="" if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if "%ISCC_EXE%"=="" (
  where iscc >nul 2>&1 && set "ISCC_EXE=iscc"
)
if "%ISCC_EXE%"=="" goto :no_iscc

"%ISCC_EXE%" installer.iss
if errorlevel 1 exit /b 1
echo Done! Output in release\
exit /b 0

:no_iscc
echo [ERROR] Inno Setup 6 ISCC.exe not found. Install via: winget install JRSoftware.InnoSetup
exit /b 1
