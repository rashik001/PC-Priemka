@echo off
chcp 65001 >nul
rem Update ready PRIEMKA flash drives from out/usb (reports and batch are kept)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build\update-flash.ps1"
