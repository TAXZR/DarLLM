# Prepares the Python environment that DarLLM uses: .venv in the project folder.
# It also gets the built-in engine (llama.cpp, 31 MB) and the scan reader (Tesseract, 6 MB). It downloads no model: that is the user's choice.
$ErrorActionPreference = 'Stop'
$core = Split-Path $PSScriptRoot -Parent
$venv = Join-Path (Split-Path $core -Parent) '.venv'

$python = Get-Command py -ErrorAction SilentlyContinue
if (-not $python) { $python = Get-Command python -ErrorAction SilentlyContinue }
if (-not $python) {
    Write-Host 'Python 3.11 to 3.14 is required. Install it from python.org, then run this script again.' -ForegroundColor Yellow
    exit 1
}

if (-not (Test-Path "$venv\Scripts\python.exe")) {
    & $python.Source -m venv $venv
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
& "$venv\Scripts\python.exe" -m pip install -r "$core\requirements-core.txt" -r "$core\requirements-quality.txt"
if ($LASTEXITCODE) { exit $LASTEXITCODE }

& "$venv\Scripts\python.exe" "$core\scripts\get_llama_cpp.py"
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& "$venv\Scripts\python.exe" "$core\scripts\get_tesseract.py"
if ($LASTEXITCODE) { exit $LASTEXITCODE }

$models = Join-Path (Split-Path $core -Parent) 'Models\gguf'
New-Item -ItemType Directory -Force $models | Out-Null
Write-Host 'Ready. Start DarLLM from the project folder.' -ForegroundColor Green
Write-Host "Put GGUF models in $models. Models that Ollama downloaded work too."
