<div align="center">

<!-- HERO HEADER -->
<h1>
  ⚙️ Inventor Automation Skill &amp; MCP Server
</h1>

<p>
  <strong>
    $\color{#EE7600}{\textbf{AI-Driven CAD/CAM/CAE Automation}}$ for
    $\color{#2F81F7}{\textbf{Autodesk Inventor 2021+}}$ via
    $\color{#8957E5}{\textbf{Model Context Protocol (MCP)}}$ &amp;
    $\color{#DA251D}{\textbf{TCVN / ISO Standards}}$
  </strong>
</p>

<p>
  End-to-end 3D solid modeling, sheet metal fabrication, assembly constraints, kinematic motion studies,
  and automated 2D TCVN engineering drawings with visual PDF auditing — verified live on Windows COM.
</p>

<!-- PRIMARY BADGES / TAGS -->
<p>
  <a href="https://github.com/gennhan/inventor-automation-skill">
    <img src="https://img.shields.io/badge/Version-v1.2.0-2EA043?style=for-the-badge&logo=github" alt="Version v1.2.0" />
  </a>
  <img src="https://img.shields.io/badge/Autodesk_Inventor-2021--2027_(Major_25--31)-EE7600?style=for-the-badge&logo=autodesk&logoColor=white" alt="Autodesk Inventor 2021-2027" />
  <img src="https://img.shields.io/badge/MCP_Server-118_Tools-8957E5?style=for-the-badge" alt="118 MCP Tools" />
  <img src="https://img.shields.io/badge/Python-3.13%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.13+" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/License-MIT-blue?style=for-the-badge" alt="MIT License" />
  </a>
</p>

<!-- VERIFICATION & STANDARDS TAGS -->
<p>
  <img src="https://img.shields.io/badge/Live_COM_Verification-49%2F49_PASS-2EA043?style=flat-square" alt="49/49 Live Pass" />
  <img src="https://img.shields.io/badge/3D_%26_2D_Audit-100%2F100_PASS-2EA043?style=flat-square" alt="100/100 Audit" />
  <img src="https://img.shields.io/badge/Unit_Tests-189_Passing-2F81F7?style=flat-square&logo=pytest&logoColor=white" alt="Pytest Passing" />
  <img src="https://img.shields.io/badge/Standards-TCVN_%7C_ISO_2768--mK_%7C_ISO_1101-DA251D?style=flat-square" alt="TCVN ISO Standards" />
  <img src="https://img.shields.io/badge/Platform-Windows_COM_(pywin32)-0078D6?style=flat-square&logo=windows&logoColor=white" alt="Windows COM" />
</p>

<!-- QUICK NAVIGATION -->
<p>
  <a href="#-architecture">Architecture</a> •
  <a href="#-core-capabilities-118-tools">Capabilities</a> •
  <a href="#-whats-new-in-v120">What's New</a> •
  <a href="#-installation--quick-start">1-Command Install</a> •
  <a href="#-client-setup-antigravity--claude--codex--vs-code">Antigravity / Claude / Codex</a> •
  <a href="#-usage--testing-guide">Usage &amp; Test Prompts</a> •
  <a href="#-troubleshooting">Troubleshooting</a>
</p>

</div>

---

> [!IMPORTANT]
> **Live Verified on Production CAD:** Every core workflow across **3 verification blocks (49 live COM steps)**, end-to-end native MCP execution, and real cast-iron engineering drawings (`LJT05.13` Bracket, `LJT05.06` Crank, `LJT04.30` Half Coupling) has been verified directly against a running **Autodesk Inventor 2021.2 (Major 25)** instance on Windows with **zero crashes** and **100/100** automated 3D/2D audit scores.

---

## 🎯 Overview

**`inventor-automation-skill`** bridges modern AI coding agents (**Antigravity**, **Claude Code**, **Claude Desktop**, **OpenAI Codex**, **VS Code / GitHub Copilot**) with **Autodesk Inventor** over the local Windows COM interface (`pywin32` / `comtypes`).

Instead of flooding agent context windows with over a hundred raw tool schemas, the built-in MCP server uses **search-based progressive discovery** (`INV_MCP_DISCOVERY=search`), exposing **3 lightweight meta-tools** (`inv_search_tools`, `inv_describe_tool`, `inv_call_tool`) to orchestrate all **118 specialized CAD automation tools**.

* $\color{#EE7600}{\textbf{Deterministic 3D Modeling:}}$ Parametric sketches with automatic driving dimensions, native `HoleFeatures`, sheet metal flanges/flat patterns, involute spur gears, helical springs, and roller chain sprockets.
* $\color{#2F81F7}{\textbf{TCVN \& ISO-Compliant 2D Drawings:}}$ Native company template loading (`TTCN-Arial` with automatic `ISO.idw` fallback), **First-Angle projection**, comma decimal markers, automatic view layout, `Centermarks`, `HoleThreadNotes`, `PartsList` (`MODIFY_BK`), and `YÊU CẦU KỸ THUẬT` (`ISO 2768-mK`).
* $\color{#2EA043}{\textbf{Closed-Loop Visual \& PDF Auditing:}}$ Multi-angle 3D PNG inspection, PyMuPDF vector overlap checks (with Vietnamese combining-diacritic filtering), STV C10 checklists, SHA-256 release manifests, and a living 3D/2D lessons-learned playbook.

---

## 🧭 Architecture

```mermaid
flowchart LR
    A["🤖 AI Agent Client<br/>Antigravity / Claude / Codex / Copilot"] -->|"MCP stdio<br/>(INV_MCP_DISCOVERY=search)"| B["⚡ MCP Server<br/>mcp-server/server.py<br/>3 Meta-Tools → 118 CAD Tools"]
    B --> C["🧠 Automation Engine<br/>scripts/inv_*.py<br/>TCVN · ISO 2768-mK · STV Rules"]
    C -->|"Windows COM / TypeLib<br/>(pywin32 + Major 25 Gates)"| D["⚙️ Autodesk Inventor 2021+<br/>Part · Sheet Metal · Assembly · Drawing"]
    D --> E["📦 Verified Deliverables<br/>.ipt · .iam · .idw · .pdf · .dxf · .step<br/>+ PNG Review & SHA-256 Manifest"]

    style A fill:#1F6FEB,stroke:#58A6FF,stroke-width:2px,color:#FFFFFF
    style B fill:#8957E5,stroke:#BC8CFF,stroke-width:2px,color:#FFFFFF
    style C fill:#D29922,stroke:#F2CC60,stroke-width:2px,color:#FFFFFF
    style D fill:#EE7600,stroke:#FFA657,stroke-width:2px,color:#FFFFFF
    style E fill:#2EA043,stroke:#56D364,stroke-width:2px,color:#FFFFFF
```

---

## 🛠️ Core Capabilities (118 Tools)

| Block | Domain | Status Tag | Key Automated Workflows |
| :---: | :--- | :---: | :--- |
| **Block 1** | **Part, 2D Drawing, GD&T & Audit** | ![PASS](https://img.shields.io/badge/14%2F14-PASS-2EA043?style=flat-square) | Material templates (`Thép C45 TCVN 1766-75`), fully constrained sketches with driving dims, native `HoleFeatures`, `TTCN-Arial` (`BVCT` A3/A4) or `ISO.idw`, First-Angle auto-layout, `Centermarks`/`Centerlines`, `Retrieve` dims, `HoleThreadNotes`, `YCKT` (`ISO 2768-mK`), GD&T (`Datum`, `FCF`, `Ra 3,2`), VBA sheet renaming (`01-STV-...:1`), PyMuPDF & PNG drawing audit |
| **Block 2** | **Sheet Metal, Assembly & Release** | ![PASS](https://img.shields.io/badge/24%2F24-PASS-2EA043?style=flat-square) | Sheet metal rules (`t`, `R`, `K-Factor`), Base Face, Edge Flange, Sheet Metal Cut, `FlatPattern` & laser-ready DXF layers, Assembly Mate/Flush/Angle/Gear constraints, `AnalyzeInterference`, structured BOM CSV with mass, Assembly Drawings (`Ban ve lap`, `KTM BL`), TCVN `PartsList` (`MODIFY_BK`), `Auto Balloons`, `Pack & Go` + STEP/PDF/DXF/BOM release bundle with SHA-256 |
| **Block 3** | **Standard Parts, Mesh & Motion** | ![PASS](https://img.shields.io/badge/11%2F11-PASS-2EA043?style=flat-square) | Involute spur gears (`TCVN 4216-86` keyways + `W` span calculation), helical compression springs (`CoilFeatures` + volume validation), roller chain sprockets, STL mesh reference import with auto-generated center datums, and kinematic constraint sweep motion studies (`JSON`/`CSV` traces) |
| **Engineering** | **DFM, DRC, Audit & Drive Sizing** | ![PASS](https://img.shields.io/badge/Offline-PASS-2F81F7?style=flat-square) | CAD-agnostic DFM manufacturability review (`machining`, `sheet_metal`, `laser_cutting`, `3d_printing`, `injection_molding`), industry DRC rule packs (`profiles/drc/*.json`), waiver/regression Design Audit, and lead-screw/belt motor drive sizing |

---

## ✨ What's New in `v1.2.0`

* **One-Command Zero-Friction Installer (`install.ps1` + `scripts/setup.ps1` + `scripts/configure_mcp.py`):** Run a single PowerShell command to clone with `standards/`, provision Python 3.13 `.venv`, link the Skill via Windows junctions, and automatically merge `inventor-mcp` (with timestamped `.bak` backups) into **Antigravity**, **Claude Code**, **Claude Desktop**, and **OpenAI Codex**.
* **Portable Workspace Auto-Resolution:** `scripts/inv_connect.py` and `mcp-server/artifact_access.py` now share unified `INV_CAD_WORKSPACE` / `INV_WORKSPACE_DIR` precedence and automatically fall back to `%USERPROFILE%\Documents\CAD-Workspace\Inventor` on any Windows workstation.
* **Living 3D/2D Self-Learning Playbook (`references/modeling_drafting_lessons.md`):** Distilled from real production cast-iron parts (`LJT05.13` Bracket, `LJT05.06` Crank, `LJT04.30` Half Coupling) covering `WorkAxis` hidden hole centerlines, `KTM` `<MASS>` caching, TCVN local material duplication, COM leader-point ordering, and First-Angle section orientation.
* **Reusable 2D Drawing Helpers & Audit Fixes (`scripts/inv_drawing_helpers.py`):** Verified helpers for arc chaining (`arc_endpoint_near`), `ensure_part_mass_cached`, `position_unaligned_section_view`, `format_revolved_bore_dim_text`, `format_aigdt_countersink_text`, and `v1.2.0` audit hardening (`189` passing unit tests).

---

## 🚀 Installation & Quick Start

### 1. Prerequisites

| Requirement | Details |
| :--- | :--- |
| **OS** | Windows 10 / 11 (64-bit) |
| **CAD** | Autodesk Inventor **2021–2027** (live verified on **2021.2 / Major 25**; capability gates automatically guard Major 26–31 APIs) |
| **Python** | **Python 3.13+** ([python.org/downloads/windows](https://www.python.org/downloads/windows/)) |
| **Git** | Git for Windows (needed to clone with the `standards/` STV submodule) |

> [!WARNING]
> **Windows UAC / COM Rule:** Always run **Autodesk Inventor** and your **AI Client (Antigravity / Claude / VS Code)** at the **exact same Windows privilege level** (both standard user — do *not* mix Administrator and non-Administrator). A UAC mismatch causes Windows COM ROT attachment to fail with `MK_E_UNAVAILABLE (-2147221021)`.

### 2. Option A — One-Command Full Install (Skill + Auto MCP Config) ⭐ Recommended

Open **Windows PowerShell** (standard user, **not** Administrator) and run **this single command** (`irm` and `iex` are built-in Windows PowerShell commands — nothing extra to install):

```powershell
irm https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | iex
```

*(Works in **both** Command Prompt `cmd` and PowerShell: `powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-RestMethod https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | Invoke-Expression"`)*

**What this single command does automatically:**
1. Clones `inventor-automation-skill` (with the `standards/` STV submodule) into `%USERPROFILE%\inventor-automation-skill` (or updates it if already installed).
2. Creates `.venv` (Python 3.13+) and installs `requirements.txt`.
3. Creates `%USERPROFILE%\Documents\CAD-Workspace\Inventor` (outside the Git repo) and runs `validate_skill.py` + `pytest`.
4. **Automatically links the Skill AND configures `inventor-mcp`** (with `.bak` backup of existing configs) for all detected AI clients (**Antigravity**, **Claude Code**, **Claude Desktop**, **OpenAI Codex**).

Then simply **restart your AI client**, open **Autodesk Inventor**, and start prompting to model 3D parts and 2D TCVN drawings!

> [!TIP]
> **Optional target customization** (set before `irm ... | iex`):
> ```powershell
> # Configure ALL 4 clients (Antigravity + Claude Code + Claude Desktop + Codex)
> $env:INV_INSTALL_CLIENTS="all"; irm https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | iex
>
> # Configure only specific clients (e.g., Codex and Claude Code) with a custom CAD workspace
> $env:INV_INSTALL_CLIENTS="codex,claude-code"; $env:INV_WORKSPACE_DIR="D:\CAD-Workspace\Inventor"; irm https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | iex
> ```

### 3. Option B — Local Clone + Automated Setup

If you already cloned the repository locally, run:

```powershell
git clone --recurse-submodules https://github.com/gennhan/inventor-automation-skill.git
cd inventor-automation-skill

# Auto-detect installed AI clients (or pass -Clients all / -Clients antigravity,claude-code,codex)
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1
```

---

## 🔌 Client Setup (Antigravity, Claude, Codex & VS Code)

Running `install.ps1` **automatically clones the skill, installs `.venv`, links the Skill junction, and configures `inventor-mcp`** (with timestamped `.bak` backups of existing config files). Pick your client below and run its **1-command installer** in Windows PowerShell:

<details open>
<summary><strong>🟣 Antigravity (IDE / Desktop)</strong></summary>

* **One-command install (Skill + MCP auto-configured):**
  ```powershell
  $env:INV_INSTALL_CLIENTS="antigravity"; irm https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | iex
  ```
* **Auto-configured paths:**
  * Skill junction: `%USERPROFILE%\.gemini\antigravity\skills\inventor-automation-skill`
  * MCP config: `%USERPROFILE%\.gemini\antigravity\mcp_config.json`
* **How to use after install:** Restart Antigravity, open **Autodesk Inventor**, start a new conversation, and prompt *"Use `inventor-automation-skill` to..."* (Antigravity automatically discovers `SKILL.md` and `inventor-mcp`).
* **Local re-run / Manual `mcp_config.json` reference:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Clients antigravity
  ```
  ```json
  {
    "mcpServers": {
      "inventor-mcp": {
        "command": "<SKILL_DIR>\\.venv\\Scripts\\python.exe",
        "args": ["-B", "<SKILL_DIR>\\mcp-server\\server.py"],
        "env": {
          "INV_MCP_DISCOVERY": "search",
          "INV_WORKSPACE_DIR": "C:\\Users\\<YourName>\\Documents\\CAD-Workspace\\Inventor",
          "PYTHONUTF8": "1",
          "PYTHONUNBUFFERED": "1"
        }
      }
    }
  }
  ```

</details>

<details open>
<summary><strong>🟠 Claude Code (CLI / IDE)</strong></summary>

* **One-command install (Skill + MCP auto-configured):**
  ```powershell
  $env:INV_INSTALL_CLIENTS="claude-code"; irm https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | iex
  ```
* **Auto-configured paths:**
  * Skill junction: `%USERPROFILE%\.claude\skills\inventor-automation-skill`
  * MCP config: `%USERPROFILE%\.claude.json` (`mcpServers.inventor-mcp`)
* **How to verify & use after install:** Restart Claude Code, run `claude mcp list` to confirm `inventor-mcp` is connected, open **Autodesk Inventor**, and prompt Claude Code to model 3D parts or generate 2D TCVN drawings.
* **Local re-run / Manual CLI registration alternative:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Clients claude-code
  ```
  ```powershell
  claude mcp add inventor-mcp -s user `
    -e INV_MCP_DISCOVERY=search `
    -e INV_WORKSPACE_DIR="$env:USERPROFILE\Documents\CAD-Workspace\Inventor" `
    -e PYTHONUTF8=1 `
    -e PYTHONUNBUFFERED=1 `
    -- "<SKILL_DIR>\.venv\Scripts\python.exe" -B "<SKILL_DIR>\mcp-server\server.py"
  ```

</details>

<details open>
<summary><strong>🟤 Claude Desktop</strong></summary>

* **One-command install (MCP auto-configured):**
  ```powershell
  $env:INV_INSTALL_CLIENTS="claude-desktop"; irm https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | iex
  ```
  *(To configure **both** Claude Code and Claude Desktop in one command, use `$env:INV_INSTALL_CLIENTS="claude"`.)*
* **Auto-configured path:**
  * MCP config: `%APPDATA%\Claude\claude_desktop_config.json`
* **How to use after install:** Quit Claude Desktop completely (including the Windows system tray) and reopen it. Open **Autodesk Inventor** and verify `inventor-mcp` appears in the MCP tools menu. For full TCVN/ISO engineering rules inside Claude Desktop, create a **Claude Project** and attach `%USERPROFILE%\inventor-automation-skill\SKILL.md`.
* **Local re-run / Manual `claude_desktop_config.json` reference:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Clients claude-desktop
  ```
  ```json
  {
    "mcpServers": {
      "inventor-mcp": {
        "command": "<SKILL_DIR>\\.venv\\Scripts\\python.exe",
        "args": ["-B", "<SKILL_DIR>\\mcp-server\\server.py"],
        "env": {
          "INV_MCP_DISCOVERY": "search",
          "INV_WORKSPACE_DIR": "C:\\Users\\<YourName>\\Documents\\CAD-Workspace\\Inventor",
          "PYTHONUTF8": "1",
          "PYTHONUNBUFFERED": "1"
        }
      }
    }
  }
  ```

</details>

<details open>
<summary><strong>🟢 OpenAI Codex (CLI / IDE)</strong></summary>

* **One-command install (Skill + MCP auto-configured):**
  ```powershell
  $env:INV_INSTALL_CLIENTS="codex"; irm https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | iex
  ```
* **Auto-configured paths:**
  * Skill junction: `%USERPROFILE%\.agents\skills\inventor-automation-skill`
  * MCP config: `%USERPROFILE%\.codex\config.toml`
* **How to verify & use after install:** Restart Codex (or start a new Codex CLI/IDE session), verify with `codex mcp list`, open **Autodesk Inventor**, and invoke `$inventor-automation-skill` (or ask Codex directly to use `inventor-mcp`).
* **Local re-run / Manual `%USERPROFILE%\.codex\config.toml` & CLI reference:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Clients codex
  ```
  ```toml
  [mcp_servers.inventor-mcp]
  command = "C:\\Users\\<YourName>\\inventor-automation-skill\\.venv\\Scripts\\python.exe"
  args = ["-B", "C:\\Users\\<YourName>\\inventor-automation-skill\\mcp-server\\server.py"]

  [mcp_servers.inventor-mcp.env]
  INV_MCP_DISCOVERY = "search"
  INV_WORKSPACE_DIR = "C:\\Users\\<YourName>\\Documents\\CAD-Workspace\\Inventor"
  PYTHONUTF8 = "1"
  PYTHONUNBUFFERED = "1"
  ```
  ```powershell
  codex mcp add inventor-mcp `
    --env INV_MCP_DISCOVERY=search `
    --env INV_WORKSPACE_DIR="$env:USERPROFILE\Documents\CAD-Workspace\Inventor" `
    --env PYTHONUTF8=1 `
    --env PYTHONUNBUFFERED=1 `
    -- "$env:USERPROFILE\inventor-automation-skill\.venv\Scripts\python.exe" -B "$env:USERPROFILE\inventor-automation-skill\mcp-server\server.py"
  ```

</details>

<details>
<summary><strong>🔵 VS Code / GitHub Copilot (<code>.vscode/mcp.json</code>)</strong></summary>

```json
{
  "servers": {
    "inventor-mcp": {
      "type": "stdio",
      "command": "<SKILL_DIR>\\.venv\\Scripts\\python.exe",
      "args": ["-B", "<SKILL_DIR>\\mcp-server\\server.py"],
      "env": {
        "INV_MCP_DISCOVERY": "search",
        "INV_WORKSPACE_DIR": "C:\\Users\\<YourName>\\Documents\\CAD-Workspace\\Inventor",
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1"
      }
    }
  }
}
```

</details>

### Environment Variables Reference

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `INV_MCP_DISCOVERY` | `search` | `search` exposes 3 meta-tools (`inv_search_tools`, `inv_describe_tool`, `inv_call_tool`) to save context; `full` exposes all 118 tools directly. |
| `INV_CAD_WORKSPACE` / `INV_WORKSPACE_DIR` | `%USERPROFILE%\Documents\CAD-Workspace\Inventor` | Required output root for all `.ipt`, `.iam`, `.idw`, `.step`, `.pdf`, `.dxf`, `.png`, and report files. Keeps the Git repo 100% clean. |
| `INV_DRAWING_TEMPLATE` | Auto-resolved (`TTCN-Arial - Inventor 2021.idw` → `ISO.idw`) | Optional explicit path to a custom company `.idw` or `.dwg` drawing template. |
| `INV_MCP_APPROVAL` | `auto` (`task` in search mode) | Governance approval mode (`auto`, `task`, `server`, `client`, `elicit`, `off`). |
| `PYTHONUTF8` / `PYTHONUNBUFFERED` | `1` / `1` | Ensures UTF-8 Vietnamese TCVN text and unbuffered MCP stdio communication on Windows. |

---

## 🧪 Usage & Testing Guide

### Daily Workflow (4 Simple Steps)
1. **Launch Autodesk Inventor** as a normal Windows user (wait until the home screen finishes loading).
2. **Open a fresh chat** in **Antigravity**, **Claude Code**, **Claude Desktop**, or **OpenAI Codex**.
3. **Describe your 3D/2D CAD task** (or attach a reference image / engineering drawing PDF and ask the agent to model it with `inventor-automation-skill`).
4. **Inspect the deliverables** automatically saved under `%USERPROFILE%\Documents\CAD-Workspace\Inventor` (`.ipt`, `.iam`, `.idw`, `.step`, `.pdf`, `.dxf`, multi-angle 3D PNGs, and 2D sheet PNGs) while the live model stays open in Inventor.

### Progressive Test Prompts

#### Level 1 — Connection & Environment Smoke Test (30 seconds)
> *"Use `inventor-mcp` to run `inv_doctor` and `inv_capability_probe`. Report my Autodesk Inventor version, active `.ipj` project, detected Metric templates, and CAD workspace path."*

**Expected result:** `inv_doctor` reports `pass` across Python, dependencies, workspace writability, COM attachment, templates, and STEP/PDF translators.

#### Level 2 — 3D Parametric Part + TCVN 2D Drawing + Visual Audit (2–3 minutes)
> *"Use `inventor-automation-skill` to create a 120×80×10 mm rectangular mounting flange in C45 steel with a central Ø24 through bore and four Ø9 mounting holes on a 90×50 mm pattern. Save it to my CAD workspace, run `inv_review_model` to inspect the 3D PNGs, then generate an A3 First-Angle TCVN 2D drawing with dimensions, ISO 2768-mK technical requirements, PDF export, and `inv_review_drawing` audit."*

**Expected result:** Native `.ipt`, `.step`, `.idw`, `.pdf`, and multi-angle 3D/2D review PNGs saved inside your `CAD-Workspace\Inventor` folder, with zero rebuild errors.

#### Level 3 — Sheet Metal, Standard Parts, Assemblies, or Offline Engineering Checks
> *"Create a 2.0 mm stainless steel L-bracket using the sheet metal tools, generate its Flat Pattern, and export a laser-ready DXF into my CAD workspace."*

> *"Generate a module 2, Z=24 involute spur gear with a TCVN 4216-86 keyway bore in C45 steel, save it to my CAD workspace, and run `inv_review_model`."*

> *"Run an offline DFM review (`inv_dfm_review`) and DRC check (`inv_design_rule_check` with `machined_bracket` profile) on a 6061-T6 aluminum bracket with 2.5 mm minimum wall thickness and M6 tapped holes."*

### Updating to the Latest Version
Re-run the same 1-command installer at any time — it pulls the latest commits, updates the `standards/` submodule, refreshes `.venv`, and keeps your MCP configurations in sync:

```powershell
irm https://raw.githubusercontent.com/gennhan/inventor-automation-skill/main/install.ps1 | iex
```

---

## 🛠️ Troubleshooting

| Symptom | Root Cause | Fix |
| :--- | :--- | :--- |
| `MK_E_UNAVAILABLE (-2147221021)` | UAC privilege mismatch between Inventor and AI client, or Inventor is not running | Open Autodesk Inventor as a normal user (not Administrator) and run Antigravity/Claude at the same privilege level. |
| `Missing required files: standards/SKILL.md` | Cloned without `--recurse-submodules` | Run `git submodule update --init --recursive` inside the repo folder. |
| `Artifact path ... is outside the allowed CAD workspace root` | Output targeted a path outside `INV_WORKSPACE_DIR` (or inside the Git repo) | Save all generated CAD files inside your configured `CAD-Workspace\Inventor` directory, or set `INV_WORKSPACE_DIR` in your MCP config. |
| Company template `TTCN-Arial - Inventor 2021.idw` not found | Custom company `.idw` template is not installed on the test PC | Automatic fallback to Inventor's `ISO.idw` works out of the box; optionally set `INV_DRAWING_TEMPLATE` to point to your own `.idw` template. |
| MCP server fails to start in Claude / Antigravity | Wrong Python path or unescaped backslashes in JSON | Run `scripts/setup.ps1` and copy the exact JSON snippet (all Windows backslashes must be doubled `\\` in JSON). |

---

## 📊 Live Verification Scorecard

Verified directly against **Autodesk Inventor 2021.2 (Build 252289000, Major 25)**:

| Verification Suite | Scope | Result | Highlights |
| :--- | :--- | :---: | :--- |
| **Offline Regression (`pytest`)** | Core scripts, COM hotfixes, v1.1.0–v1.2.0 quality | ![189 PASS](https://img.shields.io/badge/189_Tests-PASS-2EA043?style=flat-square) | Zero failures, `validate_skill.py` exit `0`, STV `run_tests.py` PASS |
| **Live Block 1** | C45 Part → TCVN Drawing → GD&T → PDF Audit | ![14/14 PASS](https://img.shields.io/badge/14%2F14_Steps-PASS-2EA043?style=flat-square) | First-Angle, `ISO 2768-mK`, `Datum A`, `Flatness 0,05`, `Ra 3,2` |
| **Live Block 2** | Sheet Metal → Assembly → `MODIFY_BK` → Release | ![24/24 PASS](https://img.shields.io/badge/24%2F24_Steps-PASS-2EA043?style=flat-square) | Flat DXF, 0 interference, BOM CSV, `PartsList`, STEP/PDF/SHA-256 |
| **Live Block 3** | Gears, Spring, Sprocket, STL Mesh, Motion | ![11/11 PASS](https://img.shields.io/badge/11%2F11_Steps-PASS-2EA043?style=flat-square) | `Z20`/`Z40` involute gears, spring volume match, `0°→90°` sweep |
| **Native MCP E2E (`v1.1.0–v1.2.0`)** | `flange_c45`, `LJT05.13`, `LJT05.06`, `LJT04.30` | ![100/100](https://img.shields.io/badge/3D_%26_2D-100%2F100-2EA043?style=flat-square) | Full 3D rebuild health, associative TCVN drawings, visual PNG QA |

---

## 📂 Repository Structure

```text
inventor-automation-skill/
├── install.ps1               # One-command Windows installer (clone + setup + MCP config)
├── mcp-server/
│   ├── server.py             # Stdio MCP Server (search-based progressive discovery)
│   ├── gate.py / policy.py   # Fail-closed READ/WRITE/DESTRUCTIVE governance
│   ├── approval.py           # HMAC-SHA256 per-call signed write grants
│   ├── artifact_access.py    # Workspace-confined opaque artifact reader
│   └── document_identity.py  # Active document target binding
├── profiles/drc/             # Industry Design Rule Check JSON profiles
├── references/
│   ├── inventor-api-matrix.md       # Major 25–31 capability matrix
│   ├── tcvn_mechanical.md           # TCVN / ISO drafting standards bridge
│   ├── company_template_vba_spec.md # TTCN-Arial title block & VBA spec
│   ├── modeling_drafting_lessons.md # Living 3D/2D COM & layout playbook
│   └── clone_port_map.md            # SolidWorks-to-Inventor 100% parity map
├── scripts/
│   ├── setup.ps1             # Automated Windows setup & Skill/MCP installer
│   ├── configure_mcp.py      # Non-destructive JSON/TOML MCP & Skill junction configurator
│   ├── inv_connect.py        # COM session attach, MMGS helpers & workspace guard
│   ├── inv_doctor.py         # Environment, COM, .ipj & template diagnostics
│   ├── inv_part.py           # Solid modeling, sketches, driving dims & HoleFeatures
│   ├── inv_sheet_metal.py    # Sheet metal rules, flanges, cuts & FlatPattern DXF
│   ├── inv_assembly.py       # Occurrences, constraints, interference & BOM
│   ├── inv_drawing.py        # TCVN template setup, First-Angle auto-layout & annotations
│   ├── inv_drawing_helpers.py# Verified 2D/3D COM helper utilities
│   ├── inv_gdt_annotation.py # Datum, FCF, surface texture symbols & YCKT notes
│   ├── inv_drawing_package.py# PartsList (MODIFY_BK), Auto Balloons & sheet syncing
│   ├── inv_drawing_review.py # STV C10 checklist, layout collisions & PyMuPDF audit
│   ├── inv_standard_parts.py # Involute spur gears, helical springs & sprockets
│   ├── inv_import_mesh_reference.py # STL/OBJ mesh import & center datum builder
│   ├── inv_motion.py         # Kinematic constraint sweeps & trace validation
│   ├── inv_delivery.py       # Pack & Go, neutral exports & SHA-256 manifest
│   └── validate_skill.py     # Repository integrity & compliance validator
├── standards/                # Read-only STV Mechanical Standard git submodule
├── tests/                    # Automated pytest regression & COM hotfix suites
├── requirements.txt          # Python 3.13+ dependencies
└── SKILL.md                  # Agent skill specification & engineering workflow rules
```

---

## 📐 Engineering Standards Compliance

> [!NOTE]
> Designed around Vietnamese mechanical engineering conventions (**TCVN**) harmonized with **ISO** standards:
> * **Projection & Scales:** First-Angle projection (`TCVN`), preferred STV `C02` scale series, comma decimal separator.
> * **General Tolerances:** `ISO 2768-mK` (automatically removes legacy boilerplate `TCVN 2263-1:2007-mk`).
> * **GD&T & Surface Texture:** `ISO 1101` / `TCVN 5906:1995` and `ISO 1302` / `TCVN 5707:1993`.
> * **Standard Mechanical Data:** Parallel keyways (`TCVN 4216-86`), gear span measurement (`W`), and TCVN BOM/Title Block formatting (`KV`, `KTM`, `KTM BL`, `MODIFY_BK`).

---

## 🗺️ Roadmap

- [x] **`v1.0.1-live-verified`** — 118 tools verified live across Blocks 1–3 on Inventor 2021 (Major 25) with 6 COM hotfixes.
- [x] **`v1.1.0`** — Automatic driving sketch dimensions, native `HoleFeatures`, Major 25 `Centermarks`/`HoleThreadNotes`, and safe default `Ra (√)` border margin (`100/100` 3D & 2D audits).
- [x] **`v1.2.0`** — Living 3D/2D self-learning lessons playbook, `inv_drawing_helpers.py` COM utilities, portable CAD workspace auto-resolution, one-command `scripts/setup.ps1`, and full Antigravity / Claude Code / Claude Desktop onboarding guides.
- [ ] **`v1.3.0`** — Inventor 2022–2027 (`Major 26–31`) live verification for `ModelStates`, `MarkFeature`, and `replace_bom_view`.

---

## 📄 License

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.

---

<div align="center">
  <p>
    Built with precision for Mechanical Engineering &amp; AI Automation by
    <a href="https://github.com/gennhan"><strong>@gennhan</strong></a>
  </p>
  <p>
    <sub>If this project helps your CAD workflow, consider giving it a ⭐ on GitHub!</sub>
  </p>
</div>
