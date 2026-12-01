@echo off
rem Создание флешки приёмки: перезапуск с правами администратора и запуск tools\make-flash.ps1.
rem Без блоков ( ... ): путь к файлу содержит скобки "(Windows)", и cmd ломается на них.
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 goto elevate
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\make-flash.ps1"
exit /b
:elevate
set "SELF=%~f0"
powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath $env:SELF"
exit /b
