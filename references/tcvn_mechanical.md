# Vietnamese Mechanical Engineering Standards (TCVN / ISO) – Adapter to STV Mechanical Standard

> Drop-in replacement for `references/tcvn_mechanical.md` in **SolidWorks Automation Skill** and **Inventor Automation Skill**. Same file in both skills.
> Source of truth: **STV Mechanical Standard ≥ 1.1.0**, embedded as git submodule `standards/` at the skill root (see `standards/INTEGRATION.md`).
> This file contains **no tolerance, size, roughness, or strength values**. It defines authority, CAD settings, and routing only. Do not add numeric engineering values here; add or correct them in STV Mechanical Standard instead.

All paths below are relative to the skill root (the folder that contains `SKILL.md`). The agent's working directory may differ: build the full path from the location of `SKILL.md` before reading files or running scripts.

---

## 0. Authority and Mandatory Rules

1. **Read `standards/SKILL.md` first** before creating, configuring, or reviewing any 2D drawing, limit/fit, GD&T frame, surface roughness callout, thread callout, standard part, weldment, title block, or strength check.
2. **No values from memory.** Tolerances, fits, roughness, GD&T values, standard part dimensions, and material properties come only from `standards/references/` and `standards/data/`, or from the STV scripts:
   ```
   python standards/scripts/fit_lookup.py 40 H7/g6 --json
   python standards/scripts/geom_tol.py daohuongkinh 30 7 --json
   python standards/scripts/thread_tol.py M10 6H/6g 15 --json
   python standards/scripts/gear_w.py 3 50
   python standards/scripts/design_calc.py <command> ... --json
   ```
   Never hard-code standard values in Python, VBA, iLogic, or macro code; call the scripts at run time.
3. **Labels must be surfaced.** If a value used carries **[KN]** (practice-based recommendation) or **⚠️** (doubtful value), or the topic is listed under "Chưa có" in `standards/SKILL.md`, tell the user explicitly. Do not fill gaps silently.
4. **Priority on conflict:** company HSTK template / company rules → functional requirement → STV Mechanical Standard → CAD defaults (ISO template, Content Center, Toolbox, Design Accelerator).
5. **No fabricated TCVN codes.** Cite only the standard codes that STV files list in their `tieu_chuan` frontmatter. If a code is not there, cite the harmonized ISO number and flag it for user verification.
6. STV reference files are written in Vietnamese. Keep Vietnamese technical terms verbatim when they go onto drawings (title block, technical notes, BOM headers).
7. `GB/T`, `GB`, `JB/T` content in this repository remains **reference only** unless the user explicitly requests Chinese standards.

---

## 1. Document Baseline (CAD settings)

| Item | Rule | STV reference |
| :--- | :--- | :--- |
| Drawing template | **Company template first.** Inventor: `TTCN-Arial - Inventor 2021.idw` (active standard `TCVN`) per `references/company_template_vba_spec.md`. SolidWorks: company `.drwdot` / `.slddrt` from `standards/config/site.local.json`; if none is configured, use drafting standard `ISO` as a fallback and report that no company template was found. | `standards/references/S_phan-mem/S01_ap-dung-inventor-2021.md` §0–1, `S02_ap-dung-solidworks-2024.md` §1 |
| Machine-specific paths | Template paths, layer names, sheet formats, title-block mapping, Python command: read `standards/config/site.local.json` (template: `site.example.json`). | `standards/config/` |
| Projection | **First angle** (TCVN). Inventor `kFirstAngleProjection = 41729`; SolidWorks sheet projection = First angle. | `C03_hinh-chieu-hinh-cat-mat-cat.md` §1 |
| Units | Millimetre (SolidWorks `MMGS`; Inventor templates mm / kg / deg). | – |
| Decimal separator on drawings | **Comma** (`0,025`). Machine-readable JSON keeps dot. | `A01_khai-niem-va-cach-ghi-dung-sai.md` §6.1 |
| Lines | Two widths, ratio 2:1; width group by sheet size per C02. Use company layers when the template defines them. | `C02_ti-le-net-ve-chu-viet.md` §2 |
| Text | Font and heights from the company template; otherwise the height series in C02 §3. Do not override template text styles with a fixed default. | `C02_ti-le-net-ve-chu-viet.md` §3 |
| Sheet, border, title block | Company template. C01 is for checking templates or building a new one (it documents both TCVN 3821-83 and ISO 5457/7200 variants). | `C01_kho-giay-khung-ban-ve-khung-ten.md` |
| Material name in title block | Exact company material strings (Inventor: preset matrix in `references/company_template_vba_spec.md`). Material properties and designation rules: STV F01 (cross-reference table is [KN]). | `F01_vat-lieu-co-tinh-va-tuong-duong.md`, `C08_ban-ve-chi-tiet.md` §5 |

---

## 2. Task Routing (task → STV file → script)

Paths are under `standards/references/`.

| Task | Read | Script |
| :--- | :--- | :--- |
| Tolerance concepts, notation on drawings (part vs assembly) | `A_dung-sai/A01_khai-niem-va-cach-ghi-dung-sai.md` | – |
| IT grades, fundamental deviations | `A_dung-sai/A02_cap-dung-sai-IT.md`, `A03_sai-lech-co-ban.md` | `fit_lookup.py D IT7`, `fit_lookup.py D H7` |
| Choosing a fit by function | `A_dung-sai/A04_lap-ghep-uu-tien-va-chon-lap-ghep.md` | `fit_lookup.py D H7/g6` |
| General tolerances note | `A_dung-sai/A05_dung-sai-chung.md` | – |
| Rolling bearing seats (shaft / housing class, form tolerance, roughness, shoulders) | `A_dung-sai/A06_lap-ghep-o-lan.md`, `D_tra-cuu/D06_o-lan.md` | `fit_lookup.py` |
| Keys, keyways, splines | `A_dung-sai/A07_then-va-then-hoa.md`, `D_tra-cuu/D03_then-tra-cuu.md` | `fit_lookup.py b N9` |
| Angles and tapers | `A_dung-sai/A08_dung-sai-goc-va-con.md` | – |
| Metric thread tolerances (6H/6g, engagement length) | `A_dung-sai/A09_dung-sai-ren-he-met.md` | `thread_tol.py M10 6H/6g L` |
| Spur gear tolerances, gear data table | `A_dung-sai/A10_dung-sai-banh-rang.md`, `C_trinh-bay-ban-ve/C07_banh-rang-lo-xo-o-lan.md` | `gear_w.py m z` |
| GD&T symbols, datums, frames | `B_hinh-hoc-nham/B01_dung-sai-hinh-dang-vi-tri.md` | – |
| GD&T values by grade | `B_hinh-hoc-nham/B02_tri-so-dung-sai-hinh-hoc-theo-cap.md` | `geom_tol.py kind D grade` |
| Surface roughness (selection, symbol, general symbol placement) | `B_hinh-hoc-nham/B03_nham-be-mat.md` (fit-specific tables in A06/A07/A10 take priority) | – |
| Sheet sizes, borders, title block, folding | `C_trinh-bay-ban-ve/C01_kho-giay-khung-ban-ve-khung-ten.md` | – |
| Scales, line types and widths, lettering | `C_trinh-bay-ban-ve/C02_ti-le-net-ve-chu-viet.md` | – |
| Views, sections, hatching, parts not cut longitudinally | `C_trinh-bay-ban-ve/C03_hinh-chieu-hinh-cat-mat-cat.md` | – |
| Dimensioning rules | `C_trinh-bay-ban-ve/C04_ghi-kich-thuoc.md` | – |
| Thread representation and callouts, bolted joints | `C_trinh-bay-ban-ve/C05_ren-va-moi-ghep-ren.md` | – |
| Keys, splines, pins, rivets, **weld symbols (ISO 2553)** | `C_trinh-bay-ban-ve/C06_then-then-hoa-chot-dinh-tan-han.md` | – |
| Part drawing content, **technical notes template**, material designation | `C_trinh-bay-ban-ve/C08_ban-ve-chi-tiet.md` | – |
| Assembly drawing, item numbers, **BOM (bảng kê)** | `C_trinh-bay-ban-ve/C09_ban-ve-lap.md` | – |
| **Pre-release drawing checklist** | `C_trinh-bay-ban-ve/C10_checklist-kiem-tra-ban-ve.md` | – |
| Thread sizes, tap drills | `D_tra-cuu/D01_ren-he-met.md` | – |
| Bolts, socket screws, nuts, washers, clearance holes, counterbores, countersinks | `D_tra-cuu/D02_bu-long-dai-oc-vong-dem-lo-lap.md` | – |
| Pins, retaining rings, preferred sizes, centre holes, chamfers | `D_tra-cuu/D04_chot.md`, `D05_vong-chan.md`, `D07_ket-cau-tieu-chuan-va-day-kich-thuoc.md` | – |
| Strength checks (safety factor, fatigue, shafts, bolts, press fits, bearings life, AGMA gears, springs, welds) | `E_nguyen-ly-thiet-ke/E01`…`E09` | `design_calc.py` |
| Design-for-structure checklist (Orlop) | `E_nguyen-ly-thiet-ke/E10_nguyen-tac-ket-cau.md` | – |
| Full index with status of every file | `00_index.md` | – |

Strength checks are preliminary (Shigley/AGMA) and require real loads from the user; never assume loads.

---

## 3. CAD Application Notes

These are software settings, not engineering values. Detailed, machine-verified notes: `standards/references/S_phan-mem/S01_ap-dung-inventor-2021.md`, `S02_ap-dung-solidworks-2024.md` (S02 is `draft`: verify menu paths on screen), and `standards/INTEGRATION.md` §7 (Inventor 2021 API lessons).

| Topic | SolidWorks | Inventor |
| :--- | :--- | :--- |
| Fit callout | Dimension tolerance type *Fit* / *Fit with tolerance*; deviations from `fit_lookup.py` | `Tolerance.SetToFits(...)` or `SetToDeviation(upper, lower)` in **cm** (µm / 10000) |
| Threads | Cosmetic Thread on standard fasteners and tapped holes | Thread feature / Hole feature with thread; Hole/Thread Notes |
| Sections | *Section View → Exclude / Don't cut* for shafts, fasteners, ribs, keys, pins | Component *Section Participation = None* |
| Hatch | Metal pattern per C03 §5; adjacent parts opposite direction | Same rule; hatch layer from template |
| GD&T | ISO symbol library; square datum frames | ISO / template GD&T style |
| Weld symbols | ISO weld symbol style (solid + dashed reference line) | ISO weld symbol style |
| Standard parts in assemblies | Toolbox by ISO designation, then check against STV D-group | Content Center by ISO designation, then check against STV D-group |
| Centrelines | Template centreline style | Use template layer `Duong tam`; see INTEGRATION.md §7 item 4 |

If Content Center / Toolbox shows a value different from STV, report both to the user.

---

## 4. Corrections to the previous edition of this file (do not reintroduce)

The earlier stand-alone version of this file contained values and codes that conflict with, or are not supported by, the verified STV sources:

| Previous statement | Status per STV |
| :--- | :--- |
| Shaft keyway `N9` or `JS9` (light/sliding); hub `JS9` or `P9` | Incorrect pairing. STV A07: free (sliding hub) shaft H9 / hub D10; normal shaft N9 / hub JS9; tight shaft P9 / hub P9. |
| Default dimension text 3.5 mm on A3/A4 | Not used. Text height follows the company template (Inventor template text style is 2.5 mm, S01 §0). |
| Margins 20/10 mm and title block max 180 mm as mandatory | Company template governs. STV C01 documents TCVN 3821-83 (margins 20/5 mm, title block 185 × 55 mm) and ISO 5457 (20/10 mm) as alternatives. |
| Tolerance shown as `Ø40 H7 (+0.025 / 0)` | Use comma decimals and the notation forms of A01 §6. |
| General tolerance note `ISO 2768-mK` | Replaced by mandatory company HSTK note per STV A05: `Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk.` |
| Roughness `Ra 0.8` for bearing journals as a fixed rule | Take bearing seat roughness from A06 §6 (depends on bearing class and diameter); general table B03 only when no fit-specific table exists. |
| General roughness written as `Ra 6.3 (Ra 1.6, Ra 0.8)` | STV B03 (TCVN 5707) form: `6,3 (√)` in the upper-right corner; `Ra 6,3` form only if the company template follows ISO 1302:2002. Do not mix forms in one drawing set. |
| `H7/k6` for bearing inner rings | Bearing rings have their own tolerance classes; specify only the shaft/housing class from A06. |
| Thread representation `TCVN 5909:1995`; datums `TCVN 5907:2007` | STV C05 attributes thread representation to TCVN 5907:1995 (≈ ISO 6410-1). Datums: B01 (ISO 1101 / TCVN 5906:1995). |
| Codes TCVN 7285:2003, 7286:2003, 7284-0:2003, 7583-1:2006, 8-20/24/30/40/50, 3821:2008, 3824:2008, 5906:2007, 5707:2007, 12251:2018, 3734:1989, 7472:2005, 7296:2003, 1916:1995, 2254, 7290 | Not listed in STV sources (STV cites older editions or ISO numbers). Cite the ISO number and flag for verification until added to STV. (`TCVN 2263-1:2007-mk` is explicitly authorized in STV A05 per company HSTK rules.) |
| Weld quality levels (ISO 5817) and weldment general tolerances (ISO 13920) | Not covered by STV yet ("Chưa có"). Ask the user or the company rules. |

---

## 5. Pre-release Checklist

1. Run `standards/references/C_trinh-bay-ban-ve/C10_checklist-kiem-tra-ban-ve.md` (sections A–H for part drawings, plus I for assembly drawings). Any item marked "Không đạt" blocks export.
2. Company template active (Inventor `TCVN` standard / SolidWorks company sheet format); first-angle projection; comma decimals.
3. Every tolerance, fit, roughness, GD&T value, and standard part size traces to an STV file or script output.
4. All ⚠️ and [KN] values used are listed to the user in the final report.
5. Vietnamese text in title block, notes, and BOM renders without missing glyphs.
