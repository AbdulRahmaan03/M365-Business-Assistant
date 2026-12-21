<#
Starts the M365 Business Assistant pilot on this PC (docs/blueprint/07-delivery-plan.md, section 10): Docker and the
database, a check that Ollama is listening, then the assistant in real mode in a minimised window. A Windows
scheduled task, "M365 Business Assistant (pilot)", runs it when the user signs in to Windows. To run it by hand,
from the repository folder:

    powershell -NoProfile -File .\scripts\start.ps1

It never starts the assistant twice. To stop the assistant, close its window. Each step is written to
runtime\logs\start.log. This file is ASCII only, because Windows PowerShell 5.1 reads scripts without a BOM as ANSI.
#>

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $Repo "runtime\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir "start.log"

function Write-Step([string]$Text) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $Text
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
    Write-Host $line
}

function Test-Listening([int]$Port) {
    return [bool](Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
}

function Wait-Until([scriptblock]$Ready, [int]$Seconds) {
    $until = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $until) {
        if (& $Ready) { return $true }
        Start-Sleep -Seconds 3
    }
    return [bool](& $Ready)
}

$Docker = (Get-Command docker -ErrorAction SilentlyContinue).Source
if (-not $Docker) { $Docker = Join-Path $env:ProgramFiles "Docker\Docker\resources\bin\docker.exe" }

function Invoke-Docker([string[]]$Arguments) {
    # Native commands write to stderr freely: don't let that stop the script, and keep their output out of view.
    $ErrorActionPreference = "Continue"
    $output = & $Docker @Arguments 2>$null
    return @{ Ok = ($LASTEXITCODE -eq 0); Output = "$output".Trim() }
}

function Test-Docker { return (Invoke-Docker @("info", "--format", "{{.ServerVersion}}")).Ok }

function Test-Database {
    $state = Invoke-Docker @("inspect", "--format", "{{.State.Health.Status}}", "m365-assistant-db")
    return $state.Ok -and $state.Output -eq "healthy"
}

Write-Step "start.ps1: starting the M365 Business Assistant pilot"
if ((Test-Listening 3978) -or (Test-Listening 8000)) {
    Write-Step "The assistant is already running (127.0.0.1:3978 or 127.0.0.1:8000 is in use). Nothing to do."
    exit 0
}

if (-not (Test-Path $Docker)) {
    Write-Step "Docker isn't installed where expected ($Docker). Stopping."
    exit 1
}
if (-not (Test-Docker)) {
    Write-Step "Docker isn't answering: starting Docker Desktop"
    Start-Process -FilePath (Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe")
    if (-not (Wait-Until { Test-Docker } 240)) {
        Write-Step "Docker didn't start within 4 minutes. Stopping."
        exit 1
    }
}
Push-Location $Repo
try { $compose = Invoke-Docker @("compose", "up", "-d", "db") } finally { Pop-Location }
if (-not $compose.Ok) {
    Write-Step "docker compose up -d db failed. Stopping."
    exit 1
}
if (-not (Wait-Until { Test-Database } 120)) {
    Write-Step "The database isn't healthy after 2 minutes. Stopping."
    exit 1
}
Write-Step "Docker and the database are ready"

if (-not (Test-Listening 11434)) {
    $OllamaApp = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama app.exe"
    if (Test-Path $OllamaApp) {
        Write-Step "Ollama isn't listening: starting it"
        Start-Process -FilePath $OllamaApp
    }
    if (-not (Wait-Until { Test-Listening 11434 } 90)) {
        Write-Step "Ollama still isn't listening. Starting the assistant anyway: the briefing tries again every 5 minutes."
    }
}

$Python = Join-Path $Repo ".venv\Scripts\python.exe"
$env:DATA_MODE = "real"
$env:PYTHONIOENCODING = "utf-8"
$Assistant = Start-Process -FilePath $Python -ArgumentList "-m", "m365_assistant" -WorkingDirectory $Repo `
    -WindowStyle Minimized -PassThru
Write-Step "Started the assistant in real mode (process $($Assistant.Id)), waiting for 127.0.0.1:3978"
if (Wait-Until { Test-Listening 3978 } 90) {
    Write-Step "The assistant is listening on 127.0.0.1:3978, with sign-in on 127.0.0.1:8000"
    exit 0
}
Write-Step "The assistant didn't open 127.0.0.1:3978 within 90 seconds: see runtime\logs\assistant.log"
exit 1
