# Tests and builds the window, then puts it where "Start DarLLM.bat" looks for it.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
foreach ($step in 'npm ci', 'npm test', 'npm run tauri build') {
    Invoke-Expression $step
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
New-Item -ItemType Directory -Force bin | Out-Null
Copy-Item src-tauri\target\release\darllm.exe bin\DarLLM.exe -Force
# A build with MinGW needs this file beside the program. One with MSVC has it inside.
Remove-Item bin\WebView2Loader.dll -ErrorAction SilentlyContinue
if (Test-Path src-tauri\target\release\WebView2Loader.dll) {
    Copy-Item src-tauri\target\release\WebView2Loader.dll bin -Force
}
Write-Host 'Built bin\DarLLM.exe' -ForegroundColor Green
