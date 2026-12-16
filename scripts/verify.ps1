param([string]$ProjectPython = "python")

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Npm = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
if (-not $Npm) { throw "Node.js/npm was not found." }

Push-Location $ProjectRoot
try {
    & $ProjectPython -B -m pytest -v
    if ($LASTEXITCODE -ne 0) { throw "Python tests failed." }
    & $ProjectPython -B -m compiler.app.main compile examples\gradient_descent.json --output output
    if ($LASTEXITCODE -ne 0) { throw "Example compilation failed." }

    # Legacy local web application (S2) frontend build check
    Push-Location frontend
    try {
        if (-not (Test-Path node_modules)) {
            & $Npm ci
            if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed." }
        }
        & $Npm run typecheck
        if ($LASTEXITCODE -ne 0) { throw "Frontend type check failed." }
        & $Npm run build
        if ($LASTEXITCODE -ne 0) { throw "Frontend production build failed." }
    } finally { Pop-Location }
} finally {
    Pop-Location
}
