@echo off
rem Starts DarLLM from this folder and keeps its data in the Data folder here.
setlocal
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo DarLLM is not set up yet. See docs\DEVELOPMENT.md.
    pause
    exit /b 1
)
if not exist "%~dp0DarLLM_App\bin\DarLLM.exe" (
    echo The window is not built yet. See docs\DEVELOPMENT.md.
    pause
    exit /b 1
)
set "DARLLM_CORE_ROOT=%~dp0DarLLM_Core"
if not defined DARLLM_DATA_DIR set "DARLLM_DATA_DIR=%~dp0Data"
start "" "%~dp0DarLLM_App\bin\DarLLM.exe"
