# Start the API (with the agent-native platform) and the web UI.
# Usage:  .\scripts\start-platform.ps1
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Error "No .venv found. See docs/platform-runbook.md section 1."
    exit 1
}
# UTF-8 mode: the engine's output does not decode under the cp950 locale.
$env:PYTHONUTF8 = "1"
Start-Process -FilePath $py -WorkingDirectory $root -ArgumentList @(
    "-X", "utf8", "-m", "uvicorn", "cellgen_api.main:app", "--port", "8000", "--app-dir", "services/api")
Start-Process -FilePath "npm.cmd" -WorkingDirectory $root -ArgumentList @("--prefix", "apps/web", "run", "dev")
Write-Output "API  http://localhost:8000/docs"
Write-Output "Web  http://localhost:5173/#/workbench"
