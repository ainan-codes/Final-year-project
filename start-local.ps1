<#
.SYNOPSIS
    Launch MediLab (MediNote-AI) locally WITHOUT Docker on Windows (with automatic Ollama local LLM startup).
.DESCRIPTION
    Creates backend/.venv if missing, installs backend/requirements.txt, installs
    frontend/node_modules if missing, starts local Ollama (if installed) and pulls
    the configured local LLM model if missing, starts FastAPI on http://127.0.0.1:8000,
    and launches Next.js on http://localhost:3000.
.PARAMETER SetupOnly
    Install dependencies and exit without starting the dev servers.
.PARAMETER OllamaModel
    Override local Ollama model to pull and use (defaults to OLLAMA_MODEL in backend/.env or llama3.2:3b).
.PARAMETER InstallOllama
    Automatically install Ollama via winget if not installed on this machine.
.PARAMETER SkipOllama
    Skip checking, starting, or pulling local Ollama.
#>
param(
    [switch]$SetupOnly,
    [string]$OllamaModel = "",
    [switch]$InstallOllama,
    [switch]$SkipOllama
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

function Get-EnvSetting([string]$FilePath, [string]$Key, [string]$DefaultValue) {
    if (Test-Path $FilePath) {
        $match = Get-Content $FilePath | Where-Object { $_ -match "^\s*$Key\s*=" } | Select-Object -First 1
        if ($match) {
            $val = ($match -split "=", 2)[1].Trim().Trim('"').Trim("'")
            if ($val) { return $val }
        }
    }
    return $DefaultValue
}

function Resolve-OllamaExe {
    $cmd = Get-Command "ollama" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($candidate in @(
        (Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"),
        (Join-Path $env:ProgramFiles "Ollama\ollama.exe")
    )) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    return $null
}

$ConfiguredOllamaUrl = (Get-EnvSetting $BackendEnv "OLLAMA_BASE_URL" "http://127.0.0.1:11434").TrimEnd("/")
$TargetOllamaModel = if ($OllamaModel) { $OllamaModel } else { Get-EnvSetting $BackendEnv "OLLAMA_MODEL" "llama3.2:3b" }
$OllamaReady = $false

if (-not $SkipOllama) {
    Write-Host "==> Checking Local Ollama LLM ($ConfiguredOllamaUrl)..." -ForegroundColor Cyan
    $OllamaExe = Resolve-OllamaExe
    if (-not $OllamaExe -and $InstallOllama) {
        if (Get-Command "winget" -ErrorAction SilentlyContinue) {
            Write-Host "    Installing Ollama via winget..." -ForegroundColor Cyan
            winget install -e --id Ollama.Ollama --silent --accept-package-agreements --accept-source-agreements
            $OllamaExe = Resolve-OllamaExe
        }
    }
    if ($OllamaExe) {
        $TagsResp = $null
        try {
            $TagsResp = Invoke-RestMethod -Uri "$ConfiguredOllamaUrl/api/tags" -TimeoutSec 2 -ErrorAction Stop
        } catch {
            Write-Host "    Starting Ollama background daemon..." -ForegroundColor Cyan
            Start-Process -FilePath $OllamaExe -ArgumentList @("serve") -WindowStyle Hidden | Out-Null
            for ($j = 0; $j -lt 12; $j++) {
                Start-Sleep -Seconds 1
                try {
                    $TagsResp = Invoke-RestMethod -Uri "$ConfiguredOllamaUrl/api/tags" -TimeoutSec 2 -ErrorAction Stop
                    break
                } catch {}
            }
        }
        if ($null -ne $TagsResp) {
            $PulledModels = @()
            if ($TagsResp.models) { $PulledModels = @($TagsResp.models | ForEach-Object { $_.name }) }
            if ($PulledModels -notcontains $TargetOllamaModel) {
                Write-Host "    Pulling local Ollama clinical model '$TargetOllamaModel' (first run only)..." -ForegroundColor Cyan
                & $OllamaExe pull $TargetOllamaModel
            }
            $OllamaReady = $true
            Write-Host "    Ollama ready with model: $TargetOllamaModel" -ForegroundColor Green
        } else {
            Write-Host "    Ollama installed but daemon did not answer yet; Groq/Gemini/Deterministic failover active." -ForegroundColor Yellow
        }
    } else {
        Write-Host "    Ollama not installed locally. Install via '.\start-local.ps1 -InstallOllama' or https://ollama.com for local LLM priority." -ForegroundColor DarkYellow
        Write-Host "    Failover cascade remains active: Groq Cloud -> Gemini Keys -> Offline Deterministic." -ForegroundColor DarkGray
    }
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
Write-Host "    (STT defaults to Local Whisper large-v3 on GPU/12GB+ RAM laptops; first run caches weights offline.)" -ForegroundColor DarkGray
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
    Write-Host "    STT Cascade  : Local Whisper (large-v3 on GPU/12GB+ RAM, auto-tier on 8GB CPU) -> Groq Cloud Backup"
    if ($OllamaReady) {
        Write-Host "    LLM Cascade  : Ollama ($TargetOllamaModel) -> Groq -> Gemini -> Deterministic"
    } else {
        Write-Host "    LLM Cascade  : Groq -> Gemini -> Deterministic (Ollama local ready when installed)"
    }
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
