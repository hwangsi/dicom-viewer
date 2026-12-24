@echo off
setlocal

rem   build.bat          : dist\HwangViewer.exe              single file
rem   build.bat onedir   : dist\HwangViewer\HwangViewer.exe   folder build,
rem                        starts faster since nothing is unpacked to the temp folder

cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

set "PY=.venv\Scripts\python.exe"

set "HWANG_BUILD_MODE=onefile"
if /i "%~1"=="onedir" set "HWANG_BUILD_MODE=onedir"

echo.
echo ============================================================
echo   Hwang Viewer EXE Build [%HWANG_BUILD_MODE%] - Start
echo ============================================================
echo.

if not exist "%PY%" (
    echo [0/4] Virtual environment not found. Creating .venv...
    py -3 -m venv .venv
    if errorlevel 1 (
        python -m venv .venv
    )
    if not exist "%PY%" (
        echo.
        echo ============================================================
        echo   Build failed: could not create .venv
        echo ============================================================
        pause
        exit /b 1
    )
)

echo [1/4] Installing/updating dependencies...
"%PY%" -m pip --disable-pip-version-check install -r requirements.txt
if errorlevel 1 goto :fail
"%PY%" -m pip --disable-pip-version-check install pyinstaller
if errorlevel 1 goto :fail

echo.
echo [2/4] Cleaning previous build folders...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo.
echo [3/4] Running PyInstaller (this takes 2-3 minutes)...
"%PY%" -m PyInstaller HwangViewer.spec --noconfirm
if errorlevel 1 goto :fail

echo.
echo [4/4] Checking output...
if /i "%HWANG_BUILD_MODE%"=="onedir" goto :check_onedir
if exist dist\HwangViewer.exe goto :ok_onefile
goto :fail

:check_onedir
if not exist dist\HwangViewer\HwangViewer.exe goto :fail
echo Zipping the folder for distribution...
powershell -NoProfile -Command "Compress-Archive -Path 'dist\HwangViewer' -DestinationPath 'dist\HwangViewer-win64.zip' -Force"
if errorlevel 1 echo   [zip skipped - copy the dist\HwangViewer folder instead]
echo ============================================================
echo   Build complete!
echo   Run:        dist\HwangViewer\HwangViewer.exe
echo   Distribute: dist\HwangViewer-win64.zip  [the whole folder]
echo ============================================================
pause
exit /b 0

:ok_onefile
echo ============================================================
echo   Build complete!
echo   Run: dist\HwangViewer.exe
echo ============================================================
pause
exit /b 0

:fail
echo.
echo ============================================================
echo   Build failed. Check the log above.
echo ============================================================
pause
exit /b 1
