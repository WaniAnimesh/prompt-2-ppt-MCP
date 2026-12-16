# Legacy local web application (S2: server.py, planner.py, frontend/).
# For the current LectureForge MCP server, run:
#   python -m compiler.app.mcp_server --data-dir <path>
param(
    [string]$ProjectPython = "python",
    [int]$ApiPort = 8080,
    [int]$FrontendPort = 3000
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Npm = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
if (-not $Npm) { throw "Node.js/npm was not found. Install Node.js and reopen PowerShell." }

Write-Warning "Legacy local web app (S2). For the current MCP server, use 'python -m compiler.app.mcp_server'."

$Frontend = Join-Path $ProjectRoot "frontend"
if (-not (Test-Path (Join-Path $Frontend "node_modules"))) {
    Push-Location $Frontend
    try {
        & $Npm install
        if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed." }
    } finally { Pop-Location }
}

$ApiOut = Join-Path $ProjectRoot "local-api.out.log"
$ApiErr = Join-Path $ProjectRoot "local-api.err.log"
$Api = Start-Process -FilePath $ProjectPython -ArgumentList "-B", "-m", "compiler.app.main", "serve", "--host", "127.0.0.1", "--port", $ApiPort -WorkingDirectory $ProjectRoot -RedirectStandardOutput $ApiOut -RedirectStandardError $ApiErr -WindowStyle Hidden -PassThru

try {
    Start-Sleep -Seconds 1
    Write-Host "LectureForge (Legacy S2): http://localhost:$FrontendPort"
    Write-Host "Local API:                http://127.0.0.1:$ApiPort"
    Push-Location $Frontend
    try {
        $env:NEXT_PUBLIC_API_BASE_URL = "http://127.0.0.1:$ApiPort"
        & $Npm run dev -- --hostname 127.0.0.1 --port $FrontendPort
    } finally { Pop-Location }
} finally {
    if (Get-Process -Id $Api.Id -ErrorAction SilentlyContinue) {
        Stop-Process -Id $Api.Id -Force
    }
}
