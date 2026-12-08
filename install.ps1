<#
.SYNOPSIS
    One-command bootstrap installer for inventor-automation-skill (Windows).

.DESCRIPTION
    Clones (or updates) inventor-automation-skill with the STV Mechanical Standard
    submodule, provisions Python 3.13+ .venv, and automatically links the Skill +
    configures inventor-mcp for Antigravity, Claude Code, Claude Desktop, and Codex.

    Safe to run via `irm ... | iex` even on fresh Windows machines with default
    Restricted PowerShell ExecutionPolicy.

.EXAMPLE
    irm https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | iex

.EXAMPLE
    $env:INV_INSTALL_CLIENTS="all"; irm https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | iex
#>

[CmdletBinding()]
param(
    [string]$InstallDir = "",
    [string]$WorkspaceDir = "",
    [string]$Clients = "",
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch {
    # Ignore on platforms where SecurityProtocol is managed automatically
}

$RepoUrl = "https://github.com/gennhan/inventor-automation-skill.git"

if ([string]::IsNullOrWhiteSpace($InstallDir)) {
    if (-not [string]::IsNullOrWhiteSpace($env:INV_SKILL_DIR)) {
        $InstallDir = $env:INV_SKILL_DIR
    } else {
        $InstallDir = Join-Path $env:USERPROFILE "inventor-automation-skill"
    }
}
if ([string]::IsNullOrWhiteSpace($WorkspaceDir) -and -not [string]::IsNullOrWhiteSpace($env:INV_WORKSPACE_DIR)) {
    $WorkspaceDir = $env:INV_WORKSPACE_DIR
}
if ([string]::IsNullOrWhiteSpace($Clients)) {
    if (-not [string]::IsNullOrWhiteSpace($env:INV_INSTALL_CLIENTS)) {
        $Clients = $env:INV_INSTALL_CLIENTS
    } else {
        $Clients = "auto"
    }
}

# Verify Git is installed
$gitCmd = Get-Command git -ErrorAction SilentlyContinue
if ($null -eq $gitCmd) {
    throw "Git is required but was not found. Install it with 'winget install --id Git.Git -e' (or https://git-scm.com/download/win), restart PowerShell, and re-run."
}

Write-Host "Installing inventor-automation-skill into: $InstallDir" -ForegroundColor Cyan

if (Test-Path (Join-Path $InstallDir ".git")) {
    Write-Host "Existing repository detected. Pulling latest changes and updating submodules..." -ForegroundColor Yellow
    Push-Location $InstallDir
    try {
        git pull --ff-only
        if ($LASTEXITCODE -ne 0) {
            throw "git pull failed with exit code $LASTEXITCODE. Check local changes in $InstallDir."
        }
        git submodule update --init --recursive
        if ($LASTEXITCODE -ne 0) {
            throw "git submodule update failed with exit code $LASTEXITCODE."
        }
    } finally {
        Pop-Location
    }
} elseif (Test-Path $InstallDir) {
    throw "Target directory '$InstallDir' already exists and is not a Git repository. Set `$env:INV_SKILL_DIR to a clean path and re-run."
} else {
    git clone --recurse-submodules $RepoUrl $InstallDir
    if ($LASTEXITCODE -ne 0) {
        throw "git clone failed with exit code $LASTEXITCODE."
    }
}

$setupScript = Join-Path $InstallDir "scripts\setup.ps1"
if (-not (Test-Path $setupScript)) {
    throw "Missing setup script at $setupScript."
}

# Launch setup.ps1 with -ExecutionPolicy Bypass so fresh Windows machines
# with default 'Restricted' ExecutionPolicy never block local .ps1 execution.
$psArgs = @(
    "-NoProfile",
    "-ExecutionPolicy", "Bypass",
    "-File", $setupScript,
    "-Clients", $Clients
)
if (-not [string]::IsNullOrWhiteSpace($WorkspaceDir)) {
    $psArgs += @("-WorkspaceDir", $WorkspaceDir)
}
if ($SkipTests -or ($env:INV_SKIP_TESTS -eq "1")) {
    $psArgs += "-SkipTests"
}

& powershell.exe @psArgs
if ($LASTEXITCODE -ne 0) {
    throw "Setup failed with exit code $LASTEXITCODE. Review the message above."
}
