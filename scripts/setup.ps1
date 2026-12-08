<#
.SYNOPSIS
    Automated Windows setup, Skill linker, and MCP auto-configurator for inventor-automation-skill.

.DESCRIPTION
    1. Verifies Python 3.13+ is available.
    2. Initializes the STV Mechanical Standard git submodule (standards/) if missing.
    3. Creates .venv and installs requirements.txt.
    4. Ensures a writable CAD workspace directory outside the Git repository.
    5. Runs scripts/validate_skill.py (and pytest unless -SkipTests is set).
    6. Automatically links the Skill and configures inventor-mcp for detected AI clients
       (Antigravity, Claude Code, Claude Desktop, OpenAI Codex) via scripts/configure_mcp.py.

.PARAMETER Clients
    Comma-separated client targets: auto (default), all, antigravity, claude-code,
    claude-desktop, claude, codex, or none.

.PARAMETER WorkspaceDir
    Optional CAD output workspace directory outside this Git repo.
    Defaults to "$env:USERPROFILE\Documents\CAD-Workspace\Inventor".

.PARAMETER PythonExe
    Optional explicit path to a Python 3.13+ executable.

.PARAMETER SkipTests
    Skip running pytest after installation.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/setup.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Clients all

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Clients antigravity,claude-code,codex
#>

[CmdletBinding()]
param(
    [string]$Clients = "auto",
    [string]$WorkspaceDir = "",
    [string]$PythonExe = "",
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ([string]::IsNullOrWhiteSpace($WorkspaceDir)) {
    $WorkspaceDir = Join-Path $env:USERPROFILE "Documents\CAD-Workspace\Inventor"
}

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Inventor Automation Skill - Automated Windows Installer" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "Repository : $RepoRoot"
Write-Host "Workspace  : $WorkspaceDir"
Write-Host "Clients    : $Clients"
Write-Host ""

# 1. Locate Python 3.13+ (prefer 3.13 first for guaranteed prebuilt Windows wheels)
function Resolve-Python313 {
    param([string]$ExplicitExe)
    $candidates = @()
    if (-not [string]::IsNullOrWhiteSpace($ExplicitExe)) {
        $candidates += ,@($ExplicitExe, @())
    }
    $candidates += ,@("py", @("-3.13"))

    $known313 = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"),
        "C:\Program Files\Python313\python.exe",
        "C:\Python313\python.exe"
    )
    foreach ($p in $known313) {
        if (Test-Path $p) {
            $candidates += ,@($p, @())
        }
    }

    $candidates += ,@("python", @())
    $candidates += ,@("python3", @())
    $candidates += ,@("py", @("-3"))
    $candidates += ,@("py", @("-3.14"))

    $known314 = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\python.exe"),
        "C:\Program Files\Python314\python.exe",
        "C:\Python314\python.exe"
    )
    foreach ($p in $known314) {
        if (Test-Path $p) {
            $candidates += ,@($p, @())
        }
    }

    foreach ($cand in $candidates) {
        $cmd = $cand[0]
        $prefixArgs = $cand[1]
        try {
            $verText = & $cmd @prefixArgs -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}|{sys.executable}')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $verText) {
                $firstLine = ($verText | Select-Object -First 1).ToString().Trim()
                if ($firstLine -notlike "*|*") { continue }
                $parts = $firstLine.Split("|")
                $verParts = $parts[0].Split(".")
                $major = [int]$verParts[0]
                $minor = [int]$verParts[1]
                if ($major -gt 3 -or ($major -eq 3 -and $minor -ge 13)) {
                    return @{
                        Version = $parts[0]
                        Executable = $parts[1]
                    }
                }
            }
        } catch {
            continue
        }
    }
    return $null
}

$pyInfo = Resolve-Python313 -ExplicitExe $PythonExe
if ($null -eq $pyInfo) {
    Write-Error "Python 3.13+ is required but was not found. Install it with 'winget install --id Python.Python.3.13 -e' (or https://www.python.org/downloads/windows/), restart PowerShell, and re-run."
    exit 1
}
Write-Host "[1/6] Python $($pyInfo.Version) detected: $($pyInfo.Executable)" -ForegroundColor Green

# 2. Ensure STV Mechanical Standard git submodule is populated
$stvSkill = Join-Path $RepoRoot "standards\SKILL.md"
if (-not (Test-Path $stvSkill)) {
    Write-Host "[2/6] Initializing standards/ git submodule..." -ForegroundColor Yellow
    Push-Location $RepoRoot
    try {
        git submodule update --init --recursive
        if ($LASTEXITCODE -ne 0) {
            throw "git submodule update failed with exit code $LASTEXITCODE"
        }
    } finally {
        Pop-Location
    }
}
if (-not (Test-Path $stvSkill)) {
    Write-Error "Missing standards/SKILL.md. Run 'git submodule update --init --recursive' manually."
    exit 1
}
Write-Host "[2/6] STV Mechanical Standard submodule ready." -ForegroundColor Green

# 3. Create .venv and install dependencies
$VenvDir = Join-Path $RepoRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[3/6] Creating virtual environment at $VenvDir ..." -ForegroundColor Yellow
    & $pyInfo.Executable -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Failed to create virtual environment."
        exit 1
    }
}

Write-Host "[3/6] Installing Python dependencies from requirements.txt ..." -ForegroundColor Yellow
& $VenvPython -m pip install --disable-pip-version-check --timeout 60 --retries 5 -r (Join-Path $RepoRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to install dependencies from requirements.txt."
    exit 1
}
Write-Host "[3/6] Dependencies installed into .venv." -ForegroundColor Green

# 4. Ensure CAD workspace directory exists outside the Git repository
$resolvedRepo = (Resolve-Path $RepoRoot).Path.TrimEnd("\")
$fullWorkspace = [System.IO.Path]::GetFullPath($WorkspaceDir).TrimEnd("\")
if ($fullWorkspace.StartsWith($resolvedRepo, [System.StringComparison]::OrdinalIgnoreCase)) {
    Write-Error "WorkspaceDir ($fullWorkspace) must be OUTSIDE the Git repository ($resolvedRepo)."
    exit 1
}
New-Item -ItemType Directory -Path $fullWorkspace -Force | Out-Null
Write-Host "[4/6] CAD workspace directory ready: $fullWorkspace" -ForegroundColor Green

# 5. Validate skill integrity and optionally run pytest
$env:PYTHONUTF8 = "1"
$env:INV_WORKSPACE_DIR = $fullWorkspace
Write-Host "[5/6] Running static integrity validation..." -ForegroundColor Yellow
& $VenvPython -B (Join-Path $RepoRoot "scripts\validate_skill.py")
if ($LASTEXITCODE -ne 0) {
    Write-Error "validate_skill.py failed."
    exit 1
}

if (-not $SkipTests) {
    Write-Host "[5/6] Running offline regression test suite (pytest)..." -ForegroundColor Yellow
    Push-Location $RepoRoot
    try {
        & $VenvPython -B -X utf8 -m pytest -q
        if ($LASTEXITCODE -ne 0) {
            Write-Error "pytest failed."
            exit 1
        }
    } finally {
        Pop-Location
    }
}

# 6. Auto-configure Skill junctions and MCP server for AI clients
if ($Clients.Trim().ToLower() -ne "none") {
    Write-Host "[6/6] Linking Skill & configuring inventor-mcp for: $Clients ..." -ForegroundColor Yellow
    $cfgJson = & $VenvPython -B (Join-Path $RepoRoot "scripts\configure_mcp.py") `
        --repo-root $RepoRoot `
        --workspace-dir $fullWorkspace `
        --python-exe $VenvPython `
        --clients $Clients
    if ($LASTEXITCODE -ne 0) {
        Write-Error "configure_mcp.py failed."
        exit 1
    }
    $cfg = $cfgJson | ConvertFrom-Json
    Write-Host "[6/6] Automatic Skill + MCP configuration complete:" -ForegroundColor Green
    foreach ($prop in $cfg.clients.PSObject.Properties) {
        $cName = $prop.Name
        $cData = $prop.Value
        Write-Host "  - [$cName]" -ForegroundColor Cyan
        Write-Host "      Skill : $($cData.skill.skill_path) ($($cData.skill.status))"
        Write-Host "      MCP   : $($cData.mcp.config_path) ($($cData.mcp.status))"
        if ($cData.mcp.backup_path) {
            Write-Host "      Backup: $($cData.mcp.backup_path)" -ForegroundColor DarkGray
        }
    }
} else {
    Write-Host "[6/6] Skipped automatic client configuration (-Clients none)." -ForegroundColor Yellow
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  All Done! Ready to Model 3D & Draft 2D in Inventor" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host "Next steps:" -ForegroundColor White
Write-Host "  1. Restart your AI client (Antigravity / Claude / Codex)."
Write-Host "  2. Open Autodesk Inventor (same Windows user privilege level, NOT Admin)."
Write-Host "  3. Start a new chat and ask:"
Write-Host '     "Use inventor-automation-skill to run inv_doctor and create a C45 flange + A3 TCVN 2D drawing."' -ForegroundColor Yellow
Write-Host ""
