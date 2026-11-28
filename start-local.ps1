<#
.SYNOPSIS
    Launch MediLab (MediNote-AI) locally WITHOUT Docker on Windows.
.DESCRIPTION
    Creates backend/.venv if missing, installs backend/requirements.txt, installs
    frontend/node_modules if missing, starts FastAPI on http://127.0.0.1:8000
    (SQLite + local storage + local faster-whisper), and launches Next.js on http://localhost:3000.
.PARAMETER SetupOnly
    Install dependencies and exit without starting the dev servers.
#>
param(
    [switch]$SetupOnly
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"
$VenvDir = Join-Path $BackendDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$EnvExample = Join-Path $RepoRoot ".env.example"
$BackendEnv = Join-Path $BackendDir ".env"

function Resolve-BasePython {
    foreach ($candidate in @(
        @("py", "-3.13"),
        @("py", "-3.12"),
        @("py", "-3.11"),
        @("py", "-3"),
        @("python"),
        @("python3")
    )) {
        $exe = $candidate[0]
        $prefixArgs = if ($candidate.Count -gt 1) { $candidate[1..($candidate.Count - 1)] } else { @() }
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        try {
            $ver = & $exe @prefixArgs -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $ver -match "^3\.(10|11|12|13)$") {
                return @{ Exe = $exe; Args = $prefixArgs; Version = $ver }
            }
        } catch {}
    }
    throw "Python 3.11-3.13 is required. Download from https://www.python.org/downloads/ and check 'Add python.exe to PATH'."
}

function Assert-Tool([string]$Name, [string]$HelpUrl) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "'$Name' was not found on PATH. Install from $HelpUrl and restart your terminal."
    }
}

Write-Host "==> Checking prerequisites (no Docker required)..." -ForegroundColor Cyan
$BasePy = Resolve-BasePython
Write-Host ("    Python {0} ({1} {2})" -f $BasePy.Version, $BasePy.Exe, ($BasePy.Args -join " "))
Assert-Tool "node" "https://nodejs.org/ (LTS 20+)"
Assert-Tool "npm" "https://nodejs.org/ (LTS 20+)"
Write-Host ("    Node   {0}" -f (& node -v))

if (-not (Test-Path $VenvPython)) {
    Write-Host "==> Creating Python virtual environment in backend\.venv..." -ForegroundColor Cyan
    & $BasePy.Exe @($BasePy.Args) -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }
}

$NeedsPyInstall = $false
try {
    & $VenvPython -c "import fastapi, uvicorn, aiosqlite, faster_whisper, reportlab, av" 2>$null
    if ($LASTEXITCODE -ne 0) { $NeedsPyInstall = $true }
} catch {
    $NeedsPyInstall = $true
}

if ($NeedsPyInstall) {
    Write-Host "==> Installing backend Python dependencies..." -ForegroundColor Cyan
    & $VenvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed." }
    & $VenvPython -m pip install -r (Join-Path $BackendDir "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Failed to install backend/requirements.txt." }
}

if ((-not (Test-Path $BackendEnv)) -and (Test-Path $EnvExample)) {
    Write-Host "==> Creating backend\.env from .env.example (SQLite + local storage defaults)..." -ForegroundColor Cyan
    Copy-Item $EnvExample $BackendEnv
}

if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
    Write-Host "==> Installing frontend npm packages..." -ForegroundColor Cyan
    Push-Location $FrontendDir
    try {
        npm install
        if ($LASTEXITCODE -ne 0) { throw "npm install failed." }
    } finally {
        Pop-Location
    }
}

if ($SetupOnly) {
    Write-Host "==> Setup complete (-SetupOnly). Run .\start-local.ps1 to start both servers." -ForegroundColor Green
    exit 0
}

Write-Host "==> Starting Backend API on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
Write-Host "    (First run downloads local Whisper models ~74MB-145MB once; subsequent runs work offline.)" -ForegroundColor DarkGray
$BackendProc = Start-Process -FilePath $VenvPython `
    -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000") `
    -WorkingDirectory $BackendDir `
    -PassThru

try {
    $Ready = $false
    for ($i = 0; $i -lt 90; $i++) {
        if ($BackendProc.HasExited) {
            throw ("Backend exited unexpectedly with code {0}." -f $BackendProc.ExitCode)
        }
        try {
            $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8000/health" -TimeoutSec 2 -UseBasicParsing
            if ($resp.StatusCode -eq 200) {
                $Ready = $true
                break
            }
        } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $Ready) {
        Write-Host "    Backend still warming up; launching frontend anyway..." -ForegroundColor Yellow
    } else {
        Write-Host "    Backend ready!" -ForegroundColor Green
    }

    Write-Host ""
    Write-Host "==> MediLab Local URLs:" -ForegroundColor Green
    Write-Host "    Frontend App : http://localhost:3000"
    Write-Host "    Backend Docs : http://127.0.0.1:8000/docs"
    Write-Host "    Demo Login   : doctor@hospital.com / DoctorPass123!"
    Write-Host "    Press Ctrl+C to stop both servers." -ForegroundColor DarkGray
    Write-Host ""

    Push-Location $FrontendDir
    try {
        npm run dev
    } finally {
        Pop-Location
    }
} finally {
    if ($BackendProc -and -not $BackendProc.HasExited) {
        Write-Host "==> Stopping backend server..." -ForegroundColor Cyan
        Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue
    }
}
