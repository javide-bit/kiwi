@echo off
REM ===========================================================
REM  KIWI - Compilacion del ejecutable grafico portable
REM    deploy\v<version>\KIWI.exe
REM  Incluye Python, dependencias y OCR en espanol: no hace
REM  falta instalar nada en el equipo destino.
REM ===========================================================

setlocal
cd /d "%~dp0"

set "PYTHON_EXE=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"

"%PYTHON_EXE%" "%~dp0tools\build_exe.py" || goto :error
pause
exit /b 0

:error
echo.
echo ERROR: la compilacion ha fallado. Revisa los mensajes anteriores.
pause
exit /b 1
