<#
.SYNOPSIS
    Automated Windows setup and MCP configuration generator for inventor-automation-skill.

.DESCRIPTION
    1. Verifies Python 3.13+ is available.
    2. Initializes the STV Mechanical Standard git submodule (standards/) if missing.
    3. Creates .venv and installs requirements.txt.
    4. Ensures a writable CAD workspace directory outside the Git repository.
    5. Runs scripts/validate_skill.py and pytest regression tests (unless -SkipTests is set).
    6. Prints ready-to-paste MCP setup snippets with exact local paths for:
       - Antigravity IDE / Desktop
       - Claude Code CLI
       - Claude Desktop
       - VS Code / GitHub Copilot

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
    powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -WorkspaceDir "D:\CAD-Workspace\Inventor"
#>

[CmdletBinding()]
param(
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
Write-Host "  Inventor Automation Skill - Windows Setup & MCP Helper" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "Repository : $RepoRoot"
Write-Host "Workspace  : $WorkspaceDir"
Write-Host ""

# 1. Locate Python 3.13+
function Resolve-Python313 {
    param([string]$ExplicitExe)
    $candidates = @()
    if (-not [string]::IsNullOrWhiteSpace($ExplicitExe)) {
        $candidates += ,@($ExplicitExe, @())
    }
    $candidates += ,@("py", @("-3.13"))
    $candidates += ,@("python", @())

    foreach ($cand in $candidates) {
        $cmd = $cand[0]
        $prefixArgs = $cand[1]
        try {
            $verText = & $cmd @prefixArgs -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}|{sys.executable}')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $verText) {
                $parts = $verText.Trim().Split("|")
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
    Write-Error "Python 3.13+ is required but was not found. Install Python 3.13+ from https://www.python.org/downloads/windows/ or pass -PythonExe <path>."
    exit 1
}
Write-Host "[1/5] Python $($pyInfo.Version) detected: $($pyInfo.Executable)" -ForegroundColor Green

# 2. Ensure STV Mechanical Standard git submodule is populated
$stvSkill = Join-Path $RepoRoot "standards\SKILL.md"
if (-not (Test-Path $stvSkill)) {
    Write-Host "[2/5] Initializing standards/ git submodule..." -ForegroundColor Yellow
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
Write-Host "[2/5] STV Mechanical Standard submodule ready: $stvSkill" -ForegroundColor Green

# 3. Create .venv and install dependencies
$VenvDir = Join-Path $RepoRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[3/5] Creating virtual environment at $VenvDir ..." -ForegroundColor Yellow
    & $pyInfo.Executable -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Failed to create virtual environment."
        exit 1
    }
}

Write-Host "[3/5] Installing Python dependencies from requirements.txt ..." -ForegroundColor Yellow
& $VenvPython -m pip install --upgrade pip --quiet
& $VenvPython -m pip install -r (Join-Path $RepoRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to install dependencies from requirements.txt."
    exit 1
}
Write-Host "[3/5] Dependencies installed into .venv." -ForegroundColor Green

# 4. Ensure CAD workspace directory exists outside the Git repository
$resolvedRepo = (Resolve-Path $RepoRoot).Path.TrimEnd("\")
$fullWorkspace = [System.IO.Path]::GetFullPath($WorkspaceDir).TrimEnd("\")
if ($fullWorkspace.StartsWith($resolvedRepo, [System.StringComparison]::OrdinalIgnoreCase)) {
    Write-Error "WorkspaceDir ($fullWorkspace) must be OUTSIDE the Git repository ($resolvedRepo)."
    exit 1
}
New-Item -ItemType Directory -Path $fullWorkspace -Force | Out-Null
Write-Host "[4/5] CAD workspace directory ready: $fullWorkspace" -ForegroundColor Green

# 5. Validate skill integrity and optionally run pytest
$env:PYTHONUTF8 = "1"
$env:INV_WORKSPACE_DIR = $fullWorkspace
Write-Host "[5/5] Running static integrity validation..." -ForegroundColor Yellow
& $VenvPython -B (Join-Path $RepoRoot "scripts\validate_skill.py")
if ($LASTEXITCODE -ne 0) {
    Write-Error "validate_skill.py failed."
    exit 1
}

if (-not $SkipTests) {
    Write-Host "[5/5] Running offline regression test suite (pytest)..." -ForegroundColor Yellow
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

# Print ready-to-use MCP config snippets with exact escaped paths
$ServerPy = Join-Path $RepoRoot "mcp-server\server.py"
$EscPython = $VenvPython.Replace("\", "\\")
$EscServer = $ServerPy.Replace("\", "\\")
$EscWorkspace = $fullWorkspace.Replace("\", "\\")

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  Setup Complete! Ready-to-Use MCP Configurations" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green

Write-Host ""
Write-Host "--- 1. Antigravity IDE / Desktop (%USERPROFILE%\.gemini\antigravity\mcp_config.json) ---" -ForegroundColor Cyan
Write-Host @"
{
  "mcpServers": {
    "inventor-mcp": {
      "command": "$EscPython",
      "args": [
        "-B",
        "$EscServer"
      ],
      "env": {
        "INV_MCP_DISCOVERY": "search",
        "INV_WORKSPACE_DIR": "$EscWorkspace",
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1"
      }
    }
  }
}
"@

Write-Host ""
Write-Host "--- 2. Claude Code CLI (run in PowerShell) ---" -ForegroundColor Cyan
Write-Host @"
claude mcp add inventor-mcp -s user ``
  -e INV_MCP_DISCOVERY=search ``
  -e INV_WORKSPACE_DIR="$fullWorkspace" ``
  -e PYTHONUTF8=1 ``
  -e PYTHONUNBUFFERED=1 ``
  -- "$VenvPython" -B "$ServerPy"
"@

Write-Host ""
Write-Host "--- 3. Claude Desktop (%APPDATA%\Claude\claude_desktop_config.json) ---" -ForegroundColor Cyan
Write-Host @"
{
  "mcpServers": {
    "inventor-mcp": {
      "command": "$EscPython",
      "args": [
        "-B",
        "$EscServer"
      ],
      "env": {
        "INV_MCP_DISCOVERY": "search",
        "INV_WORKSPACE_DIR": "$EscWorkspace",
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1"
      }
    }
  }
}
"@

Write-Host ""
Write-Host "--- 4. Optional Live Check (Open Autodesk Inventor first) ---" -ForegroundColor Cyan
Write-Host "  $VenvPython `"$RepoRoot\scripts\inv_doctor.py`""
Write-Host ""
