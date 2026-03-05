@echo off
REM Build script for StreamDownloader Windows executable
REM This script automates the creation of a standalone .exe

setlocal enabledelayedexpansion

echo.
echo ============================================================
echo   StreamDownloader - Build Executable
echo ============================================================
echo.

REM Check if Python is installed
python --version >nul 2>&1
if errorlevel 1 (
    echo Error: Python is not installed or not in PATH
    echo Please install Python 3.8+ from https://python.org
    pause
    exit /b 1
)

echo.
echo Step 1: Installing PyInstaller...
python -m pip install PyInstaller
if errorlevel 1 (
    echo Error: Failed to install PyInstaller
    pause
    exit /b 1
)

echo.
echo Step 2: Installing Playwright Chromium...
python -m playwright install chromium
if errorlevel 1 (
    echo Error: Failed to install Playwright Chromium
    pause
    exit /b 1
)

echo.
echo Step 3: Building executable...
python build_exe.py
if errorlevel 1 (
    echo Error: Build failed
    pause
    exit /b 1
)

echo.
echo ============================================================
echo   Build Complete!
echo ============================================================
echo.
echo Your executable is ready at: dist\StreamDownloader\StreamDownloader.exe
echo.
echo You can now:
echo   - Run: dist\StreamDownloader\StreamDownloader.exe
echo   - Create a shortcut to this .exe
echo   - Share the dist\StreamDownloader folder with others
echo.
pause
