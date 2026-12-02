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
  <a href="https://github.com/gennhan/inventor-automation-skill/releases/tag/v1.1.0">
    <img src="https://img.shields.io/badge/Release-v1.1.0-2EA043?style=for-the-badge&logo=github" alt="Release v1.1.0" />
  </a>
  <img src="https://img.shields.io/badge/Autodesk_Inventor-2021_(Major_25)-EE7600?style=for-the-badge&logo=autodesk&logoColor=white" alt="Autodesk Inventor 2021" />
  <img src="https://img.shields.io/badge/MCP_Server-118_Tools-8957E5?style=for-the-badge" alt="118 MCP Tools" />
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.11+" />
</p>

<!-- VERIFICATION & STANDARDS TAGS -->
<p>
  <img src="https://img.shields.io/badge/Live_COM_Verification-49%2F49_PASS-2EA043?style=flat-square" alt="49/49 Live Pass" />
  <img src="https://img.shields.io/badge/3D_%26_2D_Audit-100%2F100_PASS-2EA043?style=flat-square" alt="100/100 Audit" />
  <img src="https://img.shields.io/badge/Unit_Tests-153%2B_Passing-2F81F7?style=flat-square&logo=pytest&logoColor=white" alt="Pytest Passing" />
  <img src="https://img.shields.io/badge/Standards-TCVN_%7C_ISO_2768--mK_%7C_ISO_1101-DA251D?style=flat-square" alt="TCVN ISO Standards" />
  <img src="https://img.shields.io/badge/Platform-Windows_COM_(pywin32)-0078D6?style=flat-square&logo=windows&logoColor=white" alt="Windows COM" />
</p>

<!-- QUICK NAVIGATION -->
<p>
  <a href="#-architecture">Architecture</a> •
  <a href="#-core-capabilities-118-tools">Capabilities</a> •
  <a href="#-whats-new-in-v110">What's New</a> •
  <a href="#-quick-start">Quick Start</a> •
  <a href="#-mcp-client-configuration">MCP Setup</a> •
  <a href="#-live-verification-scorecard">Live Verification</a> •
  <a href="#-roadmap">Roadmap</a>
</p>

</div>

---

> [!IMPORTANT]
> **Live Verified on Production CAD:** Every core workflow across **3 verification blocks (49 live COM steps)** and end-to-end native MCP execution has been tested directly against a running **Autodesk Inventor 2021.2 (Major 25)** instance on Windows with **zero crashes** and **100/100** automated 3D/2D audit scores.

---

## 🎯 Overview

**`inventor-automation-skill`** bridges modern AI coding agents (**Antigravity IDE**, **VS Code / GitHub Copilot**, **Claude Code**) with **Autodesk Inventor** over the local Windows COM interface (`pywin32` / `comtypes`).

Instead of flooding agent context windows with over a hundred raw tool schemas, the built-in MCP server uses **search-based progressive discovery** (`INV_MCP_DISCOVERY=search`), exposing **3 lightweight meta-tools** (`inv_search_tools`, `inv_describe_tool`, `inv_call_tool`) to orchestrate all **118 specialized CAD automation tools**.

* $\color{#EE7600}{\textbf{Deterministic 3D Modeling:}}$ Parametric sketches with automatic driving dimensions, native `HoleFeatures`, sheet metal flanges/flat patterns, involute spur gears, helical springs, and roller chain sprockets.
* $\color{#2F81F7}{\textbf{TCVN \& ISO-Compliant 2D Drawings:}}$ Native company template loading (`TTCN-Arial`), **First-Angle projection**, comma decimal markers, automatic view layout, `Centermarks`, `HoleThreadNotes`, `PartsList` (`MODIFY_BK`), and `YÊU CẦU KỸ THUẬT` (`ISO 2768-mK`).
* $\color{#2EA043}{\textbf{Closed-Loop Visual \& PDF Auditing:}}$ Multi-angle 3D PNG inspection, PyMuPDF vector overlap checks (with Vietnamese combining-diacritic filtering), STV C10 checklists, and SHA-256 release manifests.

---

## 🧭 Architecture

```mermaid
flowchart LR
    A["🤖 AI Agent Client<br/>Antigravity / Copilot / Claude Code"] -->|"MCP stdio<br/>(INV_MCP_DISCOVERY=search)"| B["⚡ MCP Server<br/>mcp-server/server.py<br/>3 Meta-Tools → 118 CAD Tools"]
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
| **Block 1** | **Part, 2D Drawing, GD&T & Audit** | ![PASS](https://img.shields.io/badge/14%2F14-PASS-2EA043?style=flat-square) | Material templates (`Thép C45 TCVN 1766-75`), fully constrained sketches with driving dims, native `HoleFeatures`, `TTCN-Arial` (`BVCT` A3/A4), First-Angle auto-layout, `Centermarks`/`Centerlines`, `Retrieve` dims, `HoleThreadNotes`, `YCKT` (`ISO 2768-mK`), GD&T (`Datum`, `FCF`, `Ra 3,2`), VBA sheet renaming (`01-STV-...:1`), PyMuPDF & PNG drawing audit |
| **Block 2** | **Sheet Metal, Assembly & Release** | ![PASS](https://img.shields.io/badge/24%2F24-PASS-2EA043?style=flat-square) | Sheet metal rules (`t`, `R`, `K-Factor`), Base Face, Edge Flange, Sheet Metal Cut, `FlatPattern` & laser-ready DXF layers, Assembly Mate/Flush/Angle/Gear constraints, `AnalyzeInterference`, structured BOM CSV with mass, Assembly Drawings (`Ban ve lap`, `KTM BL`), TCVN `PartsList` (`MODIFY_BK`), `Auto Balloons`, `Pack & Go` + STEP/PDF/DXF/BOM release bundle with SHA-256 |
| **Block 3** | **Standard Parts, Mesh & Motion** | ![PASS](https://img.shields.io/badge/11%2F11-PASS-2EA043?style=flat-square) | Involute spur gears (`TCVN 4216-86` keyways + `W` span calculation), helical compression springs (`CoilFeatures` + volume validation), roller chain sprockets, STL mesh reference import with auto-generated center datums, and kinematic constraint sweep motion studies (`JSON`/`CSV` traces) |

---

## ✨ What's New in `v1.1.0`

$\color{#2EA043}{\textbf{Manufacturing-ready 2D/3D quality upgrade}}$ verified end-to-end via native `inventor-mcp`:

```diff
# End-to-End MCP Smoke Test Comparison (flange_c45 — 120×80×10 mm, C45 Steel)
- v1.0.1 | inv_review_model:   85/100 (WARN — under-constrained sketch, no driving dims)
+ v1.1.0 | inv_review_model:  100/100 (PASS — fully constrained, native HoleFeatures)

- v1.0.1 | Centermarks:        0 centermarks detected on Major 25 late-bound COM
+ v1.1.0 | Centermarks:        5 centermarks + 6 symmetry centerlines automatically added

- v1.0.1 | Auto Dimensions:    3 retrieved dims (Ø24, Ø9, 10), 0 hole notes
+ v1.1.0 | Auto Dimensions:    7 retrieved dims (120, 80, 90, 50, Ø24, Ø9, 10) + 2 hole notes

- v1.0.1 | Majority Roughness: Ra 3,2 (√) touched KV right border, needed manual shift
+ v1.1.0 | Majority Roughness: Auto-anchored cleanly inside KV frame at (370.0, 276.0) mm

+ v1.1.0 | inv_review_drawing: 100/100 (PASS — 0 collisions, 0 PDF overlaps, STV C10 7/7)
```

---

## 🚀 Quick Start

### 1. Prerequisites

* **OS:** Windows 10 / 11 (64-bit)
* **CAD:** Autodesk Inventor **2021+** (live verified on **2021.2 / Major 25**; version capability gates automatically guard Major 26–31 APIs such as `ModelStates`, `MarkFeature`, and `replace_bom_view`)
* **Python:** Python `3.11+` (tested on `3.13.x`)

### 2. Clone & Setup Virtual Environment

```powershell
git clone [https://github.com/gennhan/inventor-automation-skill.git](https://github.com/gennhan/inventor-automation-skill.git)
cd inventor-automation-skill

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Verify Installation & Run Regression Suite

```powershell
$env:PYTHONUTF8="1"
.\.venv\Scripts\python.exe -B -X utf8 -m pytest -q
.\.venv\Scripts\python.exe scripts/validate_skill.py
```

> [!WARNING]
> **Windows UAC / COM Rule:** Always run **Autodesk Inventor** and your **IDE / MCP Client** at the **same Windows privilege level** (both standard user — do *not* mix Administrator and non-Administrator). A UAC mismatch causes Windows COM ROT attachment to fail with `MK_E_UNAVAILABLE (-2147221021)`.

---

## 🔌 MCP Client Configuration

Always point your MCP client to the repository's `.venv\Scripts\python.exe` and keep `INV_MCP_DISCOVERY=search` enabled so agents discover tools cleanly on demand.

<details>
<summary><strong>🟣 Antigravity IDE / Desktop (<code>%USERPROFILE%\.gemini\antigravity\mcp_config.json</code>)</strong></summary>

```json
{
  "mcpServers": {
    "inventor-mcp": {
      "command": "D:\\Antigravity\\CAD-CAM-CAE\\Inventor-Automation\\inventor-automation-skill\\.venv\\Scripts\\python.exe",
      "args": [
        "-B",
        "D:\\Antigravity\\CAD-CAM-CAE\\Inventor-Automation\\inventor-automation-skill\\mcp-server\\server.py"
      ],
      "env": {
        "INV_MCP_DISCOVERY": "search",
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1"
      }
    }
  }
}
```

</details>

<details>
<summary><strong>🔵 VS Code / GitHub Copilot (<code>.vscode/mcp.json</code>)</strong></summary>

```json
{
  "servers": {
    "inventor-mcp": {
      "type": "stdio",
      "command": "D:\\Antigravity\\CAD-CAM-CAE\\Inventor-Automation\\inventor-automation-skill\\.venv\\Scripts\\python.exe",
      "args": [
        "-B",
        "D:\\Antigravity\\CAD-CAM-CAE\\Inventor-Automation\\inventor-automation-skill\\mcp-server\\server.py"
      ],
      "env": {
        "INV_MCP_DISCOVERY": "search",
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1"
      }
    }
  }
}
```

</details>

<details>
<summary><strong>🟠 Claude Code CLI</strong></summary>

```powershell
claude mcp add inventor-mcp `
  -e INV_MCP_DISCOVERY=search `
  -e PYTHONUTF8=1 `
  -e PYTHONUNBUFFERED=1 `
  -- "D:\Antigravity\CAD-CAM-CAE\Inventor-Automation\inventor-automation-skill\.venv\Scripts\python.exe" `
  -B "D:\Antigravity\CAD-CAM-CAE\Inventor-Automation\inventor-automation-skill\mcp-server\server.py"
```

</details>

> [!TIP]
> **First Prompt to Test Your Setup:** Open Autodesk Inventor 2021, start a fresh chat in your MCP-enabled IDE, and run:
> *"Use `inventor-mcp` to check the live Inventor connection, active project, and available templates."*

---

## 📊 Live Verification Scorecard

Verified directly against **Autodesk Inventor 2021.2 (Build 252289000, Major 25)**:

| Verification Suite | Scope | Result | Highlights |
| :--- | :--- | :---: | :--- |
| **Offline Regression (`pytest`)** | Core scripts, COM hotfixes, v1.1.0 quality | ![153+ PASS](https://img.shields.io/badge/153%2B_Tests-PASS-2EA043?style=flat-square) | Zero failures, `validate_skill.py` exit `0` |
| **Live Block 1** | C45 Part → TCVN Drawing → GD&T → PDF Audit | ![14/14 PASS](https://img.shields.io/badge/14%2F14_Steps-PASS-2EA043?style=flat-square) | First-Angle, `ISO 2768-mK`, `Datum A`, `Flatness 0,05`, `Ra 3,2` |
| **Live Block 2** | Sheet Metal → Assembly → `MODIFY_BK` → Release | ![24/24 PASS](https://img.shields.io/badge/24%2F24_Steps-PASS-2EA043?style=flat-square) | Flat DXF, 0 interference, BOM CSV, `PartsList`, STEP/PDF/SHA-256 |
| **Live Block 3** | Gears, Spring, Sprocket, STL Mesh, Motion | ![11/11 PASS](https://img.shields.io/badge/11%2F11_Steps-PASS-2EA043?style=flat-square) | `Z20`/`Z40` involute gears, spring volume match, `0°→90°` sweep |
| **Native MCP E2E (`v1.1.0`)** | Agent-orchestrated `flange_c45` full pipeline | ![100/100](https://img.shields.io/badge/3D_%26_2D-100%2F100-2EA043?style=flat-square) | `inv_review_model` 100/100, `inv_review_drawing` 100/100 |

---

## 📂 Repository Structure

```text
inventor-automation-skill/
├── .agents/                  # Agent MCP configuration templates
├── .vscode/                  # VS Code / Copilot Workspace MCP config
├── mcp-server/
│   └── server.py             # Stdio MCP Server (search-based tool discovery)
├── scripts/
│   ├── inv_connect.py        # COM session attach, UAC diagnostics & doctor
│   ├── inv_part.py           # Solid modeling, sketches, driving dims & HoleFeatures
│   ├── inv_sheet_metal.py    # Sheet metal rules, flanges, cuts & FlatPattern DXF
│   ├── inv_assembly.py       # Occurrences, constraints, interference & BOM
│   ├── inv_drawing.py        # TCVN template setup, First-Angle auto-layout & annotations
│   ├── inv_gdt_annotation.py # Datum, FCF, surface texture symbols & YCKT notes
│   ├── inv_drawing_package.py# PartsList (MODIFY_BK), Auto Balloons & sheet syncing
│   ├── inv_drawing_review.py # STV C10 checklist, layout collisions & PyMuPDF audit
│   ├── inv_standard_parts.py # Involute spur gears, helical springs & sprockets
│   ├── inv_import_mesh_reference.py # STL/OBJ mesh import & center datum builder
│   ├── inv_motion.py         # Kinematic constraint sweeps & trace validation
│   ├── inv_delivery.py       # Pack & Go, neutral exports & SHA-256 manifest
│   └── validate_skill.py     # Repository integrity & compliance validator
├── standards/                # Read-only STV / TCVN / ISO engineering references
├── tests/                    # Automated pytest regression & COM hotfix suites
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
- [ ] **`v1.2.0`** — Auto-deduplication between retrieved hole diameters and `HoleThreadNotes`, automatic hole-count prefixes (`4×Ø9`), and locale-independent `<MASS>` comma formatting.
- [ ] **`v1.3.0`** — Inventor 2022–2027 (`Major 26–31`) live verification for `ModelStates`, `MarkFeature`, and `replace_bom_view`.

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