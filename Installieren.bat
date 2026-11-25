@echo off
chcp 65001 >nul
title Fotoverwaltung - Installation
if not exist "%~dp0installer\install.ps1" (
    echo.
    echo  Bitte zuerst die ZIP-Datei entpacken:
    echo  Rechtsklick auf die ZIP-Datei, dann "Alle extrahieren ..." waehlen.
    echo  Danach im entpackten Ordner "Installieren" doppelklicken.
    echo.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\install.ps1"
echo.
pause
