<#
.SYNOPSIS
    One-command bootstrap installer for inventor-automation-skill (Windows).

.DESCRIPTION
    Clones (or updates) inventor-automation-skill with the STV Mechanical Standard
    submodule, provisions Python 3.13 .venv, and automatically links the Skill +
    configures inventor-mcp for Antigravity, Claude Code, Claude Desktop, and Codex.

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
    Write-Error "Git is required. Install Git for Windows from https://git-scm.com/download/win and re-run."
    exit 1
}

Write-Host "Installing inventor-automation-skill into: $InstallDir" -ForegroundColor Cyan

if (Test-Path (Join-Path $InstallDir ".git")) {
    Write-Host "Existing repository detected. Pulling latest changes and updating submodules..." -ForegroundColor Yellow
    Push-Location $InstallDir
    try {
        git pull --ff-only
        git submodule update --init --recursive
    } finally {
        Pop-Location
    }
} elseif (Test-Path $InstallDir) {
    Write-Error "Target directory '$InstallDir' already exists and is not a Git repository. Set `$env:INV_SKILL_DIR to a clean path."
    exit 1
} else {
    git clone --recurse-submodules $RepoUrl $InstallDir
    if ($LASTEXITCODE -ne 0) {
        Write-Error "git clone failed with exit code $LASTEXITCODE."
        exit 1
    }
}

$setupScript = Join-Path $InstallDir "scripts\setup.ps1"
if (-not (Test-Path $setupScript)) {
    Write-Error "Missing setup script at $setupScript."
    exit 1
}

$setupArgs = @{
    Clients = $Clients
}
if (-not [string]::IsNullOrWhiteSpace($WorkspaceDir)) {
    $setupArgs["WorkspaceDir"] = $WorkspaceDir
}
if ($SkipTests -or ($env:INV_SKIP_TESTS -eq "1")) {
    $setupArgs["SkipTests"] = $true
}

& $setupScript @setupArgs
