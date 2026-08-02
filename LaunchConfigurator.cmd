@echo off
setlocal
cd /d "%~dp0"

set "APP=%~dp0XUnity.RealtimeTranslator.Configurator\configurator.py"
if not exist "%APP%" goto app_missing

set "PYW=%LocalAppData%\Programs\Python\Launcher\pyw.exe"
if not exist "%PYW%" set "PYW=%SystemRoot%\pyw.exe"
if not exist "%PYW%" for %%I in (pyw.exe) do set "PYW=%%~$PATH:I"
if not exist "%PYW%" goto python_missing

start "" "%PYW%" -3 "%APP%"
if errorlevel 1 goto launch_failed
exit /b 0

:app_missing
echo Configurator entry point was not found:
echo %APP%
goto failed

:python_missing
echo Python Launcher ^(pyw.exe^) was not found. Install Python 3 and retry.
goto failed

:launch_failed
echo Failed to start the XUnity realtime translator configurator.

:failed
pause
exit /b 1
