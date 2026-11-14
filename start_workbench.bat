@echo off
REM ===========================================================================
REM  TSE Research Workbench - one-click launcher (Windows)
REM  Starts Ollama (local Qwen) and the FastAPI server if they are not running,
REM  then opens http://127.0.0.1:8000/ in the default browser.
REM  Safe to run repeatedly: it checks the ports before starting anything.
REM ===========================================================================
setlocal
cd /d "%~dp0"

set "NO_PROXY=127.0.0.1,localhost"
set "no_proxy=127.0.0.1,localhost"
set "OLLAMA_HOST=127.0.0.1:11434"

echo [1/3] Checking Ollama on 127.0.0.1:11434 ...
curl -s --noproxy "*" -o nul --max-time 3 http://127.0.0.1:11434/api/tags
if errorlevel 1 (
  echo       Starting Ollama ...
  start "Ollama - local Qwen" /min ollama serve
) else (
  echo       Ollama is already running.
)

echo [2/3] Checking workbench on 127.0.0.1:8000 ...
curl -s --noproxy "*" -o nul --max-time 3 http://127.0.0.1:8000/api/overview
if errorlevel 1 (
  echo       Starting workbench ...
  start "TSE Workbench" /min python -m uvicorn live.api:app --host 0.0.0.0 --port 8000 --log-level warning
) else (
  echo       Workbench is already running.
)

echo [3/3] Opening browser ...
timeout /t 4 >nul
start "" http://127.0.0.1:8000/

echo.
echo Done. The two server windows stay open; close them to stop the services.
echo If the page does not load, wait a few seconds and refresh.
timeout /t 6 >nul
endlocal
