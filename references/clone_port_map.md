# SolidWorks-to-Inventor Clone & Port Map

This document maps the architectural backbone, governance layer, execution core, engineering intelligence, and CAD automation modules cloned or planned for porting from the read-only reference repository (`Solidworks-Automation\solidworks-automation-skill`) into `inventor-automation-skill` (Autodesk Inventor 2021-2027, `Major 25-31`).

---

## 1. Architectural Translation Rules

| Concern | SolidWorks Reference Pattern | Autodesk Inventor Target Standard |
| :--- | :--- | :--- |
| **Identifier Prefix** | `SW_*`, `sw_*`, `solidworks_*` | `INV_*`, `inv_*` |
| **Native Extensions** | `.SLDPRT`, `.SLDASM`, `.SLDDRW` | `.ipt`, `.iam`, `.idw`, `.dwg` |
| **Internal COM Units** | Meters (`m`), Radians (`rad`), Kilograms (`kg`) | Centimeters (`cm`), Radians (`rad`), Kilograms (`kg`) |
| **External Interface Units** | MMGS (`mm`, `deg`, `g`/`kg`) via `mm()` / `deg()` | MMGS (`mm`, `deg`, `g`/`kg`) via `mm_to_cm()` / `cm_to_mm()` / `deg_to_rad()` / `rad_to_deg()` |
| **COM Collection Indexing** | Mixed / 0-based arrays | Strictly **1-based** (`Item(1)` .. `Item(Count)`) via `iter_com_collection()` / `get_com_item()` |
| **Origin Reference Planes** | `Front Plane`, `Top Plane`, `Right Plane` | `WorkPlanes.Item(1..3)` (`YZ Plane`, `XZ Plane`, `XY Plane`) |
| **Mutation Atomicity** | Feature calls + rebuild | `inventor_transaction(app, doc, name)` (`TransactionManager.StartTransaction` / `End` / `Abort`) |
| **Modal Dialog Suppression** | `swApp.Visible` / silent flags | `silent_operation(app)` (`app.SilentOperation = True` with guaranteed `finally` restore) |
| **COM Constants** | `swconst` / integer maps | Explicit `IntEnum` constants in `scripts/inv_enums.py` (NO `gencache`) |
| **Version Gating** | `version=2024` / `2026` + `capabilities.yaml` | `SoftwareVersion.Major` (`25`=2021 .. `31`=2027) via `inv_capability_probe.py` |
| **Project & Templates** | SolidWorks template settings | Active `.ipj` (`DesignProjectManager`) + Metric/company templates + `INV_DRAWING_TEMPLATE` |
| **Workspace Isolation** | Output dirs / artifact ledger | Strictly `D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor` (`INV_WORKSPACE_DIR` / `INV_CAD_WORKSPACE`) |
| **Language Policy** | Bilingual (Chinese/English) | **100% Technical English** (zero CJK characters in code, docs, schemas, or logs) |

---

## 2. Phase 0 (Preserved Foundation)

Already implemented and verified (8/8 passing on Inventor 2021, Major 25):

| Target File | Role |
| :--- | :--- |
| `scripts/inv_enums.py` | Explicit Inventor COM `IntEnum` constants, STEP/PDF Translator CLSIDs, `MAJOR_TO_YEAR` |
| `scripts/inv_connect.py` | Attach-first COM (`GetActiveObject`), MMGS-to-cm helpers, 1-based collection helpers, `silent_operation`, `inventor_transaction`, template & `.ipj` resolution, workspace boundary guard |
| `scripts/inv_capability_probe.py` | `Major 25-31` capability flags, slot strategy recommendation, active `.ipj`, templates, translators |
| `scripts/inv_doctor.py` | 8-check environment, runtime, COM, project, template, translator, and workspace health diagnostic |
| `references/inventor-api-matrix.md` | Major 25-31 API compatibility contract & translator add-in configuration |
| `references/tcvn_mechanical.md` | TCVN / ISO First-Angle mechanical drafting, fits, GD&T, and weldment standards |
| `tests/test_inv_phase0.py` | Mocked COM unit test suite for all Phase 0 modules |

---

## 3. Phase 1A (Cloned & Adapted in This Phase)

### 3.1 MCP Governance Layer (`mcp-server/`)

| Source (`solidworks-automation-skill`) | Target (`inventor-automation-skill`) | Adaptation Notes |
| :--- | :--- | :--- |
| `mcp-server/policy.py` | `mcp-server/policy.py` | Side-effect classification (`READ`, `WRITE`, `DESTRUCTIVE`, `UNKNOWN` fail-closed), path target extraction, canonical SHA-256 digest; classifies all `inv_*` tools including conditional write checks (`allow_launch`, `output_path`). |
| `mcp-server/approval.py` | `mcp-server/approval.py` | File-locked, HMAC-SHA256 signed one-time call approval ledger; uses `INV_MCP_APPROVAL_DIR` (`%LOCALAPPDATA%\InventorMCP\approvals`). |
| `mcp-server/document_identity.py` | `mcp-server/document_identity.py` | Explicit Inventor PID + normalized absolute path binding (`ContextVar`) for `.ipt`, `.iam`, `.idw`, `.dwg` documents. |
| `mcp-server/artifact_access.py` | `mcp-server/artifact_access.py` | Self-contained opaque artifact ID publisher and hash-verified bounded reader strictly confined to `CAD-Workspace\Inventor` (`INV_WORKSPACE_DIR` / `INV_CAD_WORKSPACE`). |
| `mcp-server/gate.py` | `mcp-server/gate.py` | Unified `ToolGate` enforcing `INV_MCP_DISCOVERY` (`search`/`full`), `INV_MCP_APPROVAL` (`auto`/`task`/`server`/`client`/`elicit`/`off`), policy checks, document identity binding, and approval ledger consumption. |
| `mcp-server/discovery.py` + `server.py` | `mcp-server/discovery.py` + `server.py` | Preserves default `INV_MCP_DISCOVERY=search` (`inv_search_tools`, `inv_describe_tool`, `inv_call_tool`), integrates `ToolGate` governance, and registers Phase 1A engineering tools (`inv_dfm_review`, `inv_design_rule_check`, `inv_design_audit`, `inv_drive_sizing`). |

### 3.2 Execution Core (`scripts/core/`)

| Source | Target | Adaptation Notes |
| :--- | :--- | :--- |
| `scripts/core/__init__.py` | `scripts/core/__init__.py` | Clean English exports for core execution primitives (no eager COM import). |
| `scripts/core/state.py` | `scripts/core/state.py` | `RunContext`, `StepRecord`, `ExecutionResult`, `VerificationResult`, `RecoveryDecision`, strict transition whitelist. |
| `scripts/core/trace.py` | `scripts/core/trace.py` | Append-only JSONL execution trace emitter with sensitive-key redaction. |
| `scripts/core/verification.py` | `scripts/core/verification.py` | Unified `VerificationResult` adapter (`BLOCKED > FAIL > WARN > PASS`; missing evidence fails closed to `BLOCKED`). |
| `scripts/core/capability.py` | `scripts/core/capability.py` | Inventor `SoftwareVersion.Major` capability facade wrapping `inv_capability_probe.evaluate_capabilities()` and structured `capability_gap()`. |
| `scripts/core/recovery.py` | `scripts/core/recovery.py` | Deterministic `ErrorKind` classifier & recovery decision engine extended with Inventor COM mappings (`MK_E_UNAVAILABLE` / UAC isolation, `CO_E_NOTINITIALIZED` / `CoInitialize`, `Transaction` abort, missing `.ipj`/templates, post-2021 Major version mismatch, `RPC_E_CALL_REJECTED`). |
| `scripts/core/execution.py` | `scripts/core/execution.py` | Orchestration glue combining State, Handler, Verification, Recovery, and Trace without bypassing failure flags. |

### 3.3 CAD-Agnostic Engineering Intelligence (`scripts/` & `profiles/drc/`)

| Source | Target | Adaptation Notes |
| :--- | :--- | :--- |
| `scripts/design_spec.py` | `scripts/design_spec.py` | Versionable parametric part spec validator (`mm` normalization) and geometry verification comparator. |
| `scripts/design_rule_profiles.py` | `scripts/design_rule_profiles.py` | Declarative DRC profile schema validation, monotonic merging, and `profiles/drc/*.json` rule pack loader. |
| `scripts/fastener_audit.py` | `scripts/fastener_audit.py` | Pure-function counterbore/countersink validity, ISO/DIN/GB fastener head accommodation, orientation, and cross-part clearance audit. |
| `scripts/design_audit.py` | `scripts/design_audit.py` | Finding fingerprinting, baseline diff (`new`/`fixed`/`persisting`), dated waivers, weighted risk scoring, and non-regression gate. |
| `scripts/drive_sizing.py` | `scripts/drive_sizing.py` | Lead-screw and belt linear-axis motor torque, RMS, speed, inertia ratio, and vertical-axis brake screening. |
| `scripts/design_rule_check.py` | `scripts/design_rule_check.py` | Full DRC engine on `NeutralCadDocument` integrating fastener audit, drive sizing, rule packs, and audit trail; wired to `inv_design_rule_check`. |
| `scripts/dfm_profiles.py` | `scripts/dfm_profiles.py` | Declarative DFM supplier/equipment profile validation and strict capability-intersection merging. |
| `scripts/dfm_review.py` | `scripts/dfm_review.py` | Multi-process DFM checker (`machining`, `sheet_metal`, `laser_cutting`, `3d_printing`, `injection_molding`) supporting `inventor_brep` (`.ipt`) and `headless_occt` B-Rep evidence; Chinese alias removed; wired to `inv_dfm_review`. |
| `scripts/validate_skill.py` | `scripts/validate_skill.py` | Static repository integrity checker: required files, `SKILL.md` frontmatter, Python AST syntax, JSON validity, and strict zero-CJK enforcement. |
| `profiles/drc/*.json` | `profiles/drc/*.json` | Four declarative English industry DRC rule packs (`machined_bracket`, `sheet_metal_panel`, `drilling_panel`, `injection_shell`). |

### 3.4 Workflow Discipline (`SKILL.md`)

| Source | Target | Adaptation Notes |
| :--- | :--- | :--- |
| `SKILL.md` | `SKILL.md` | Full structural workflow port preserving preflight -> structured build -> mandatory rebuild & health verification -> visual PNG inspection loop -> TCVN/ISO 2D drafting & delivery discipline, adapted to Inventor 2021-2027 mechanics (`cm` internal units, 1-based indexing, `YZ/XZ/XY` WorkPlanes, `TransactionManager`, `SilentOperation`, `.ipj` & custom templates, `Major 25` guardrails). |

---

## 4. Phase 1B-1a (Completed: Session, B-Rep Reference, Edge/Face Selection, Sketch Quality)

Completed and unit-tested with 100% TypeLib-verified COM enums (`{D98A091D-3A0F-4C3E-B36E-61F62068D488}`):

| Source SolidWorks Module | Completed Inventor Module | Porting & Inventor 2021-2027 API Nuances |
| :--- | :--- | :--- |
| `scripts/sw_enums` / `swconst` | `scripts/inv_enums.py` | Added TypeLib-verified `CurveTypeEnum`, `SurfaceTypeEnum`, `ConstraintStatusEnum`, `HealthStatusEnum`, `SketchGeometricConstraintTypeEnum`, `ContainmentEnum`, `CameraProjectionTypeEnum`, and B-Rep/Sketch `ObjectTypeEnum` subset; reconciled `ViewOrientationTypeEnum` and `UnitsTypeEnum` against the official Inventor Object Library TypeLib. |
| `scripts/sw_session.py` | `scripts/inv_session.py` | Full context-managed `InventorSession` (`keep_open=True`, attach-first via `connect_inventor()`, `max_documents` budget, `ActiveView.Camera.Fit()`, `silent_operation`, `inventor_transaction`, workspace boundary enforcement, owned-document-only cleanup without killing user's Inventor). Adds `get_active_part_document`, `resolve_work_plane` (`Item(1)=YZ`, `Item(2)=XZ`, `Item(3)=XY`, or custom name), `resolve_work_axis` (`Item(1)=X`, `Item(2)=Y`, `Item(3)=Z`), and `classify_session_error` wired to `scripts/core/recovery.py`. Exposed read-only `inv_session_snapshot` MCP tool. |
| `scripts/sw_entity_reference.py` | `scripts/inv_entity_reference.py` | Preserves `SemanticEntityReference`, `geometry_signature`, `reference_from_metadata`, and `resolve_semantic_reference` scoring (+4/+3/+5). Extended with full Inventor B-Rep topology indexing (`describe_face`, `describe_edge_topology`, `describe_body`, `inspect_part_entities`, `resolve_entity_on_part`) using 1-based `iter_com_collection` and `cm -> mm` / `rad -> deg`. Nuances: Inventor uses `Edge.StopVertex` (not `EndVertex`), `Face.IsParamReversed` must flip raw `Plane.Normal` when `SurfaceEvaluator.GetNormalAtPoint` is unavailable, and `SurfaceBody.ConvexEdges`/`ConcaveEdges` `TransientKey` lookup complements geometric dihedral normal-vs-centroid convexity. Exposed read-only `inv_inspect_entities` MCP tool. |
| `scripts/sw_edge_select.py` | `scripts/inv_edge_select.py` | Preserves all `sw_edge_select` filters, finite/non-negative validation guards, and zero-match diagnostics; extends to Inventor `TransientObjects.CreateEdgeCollection()` / `CreateFaceCollection()` / `CreateObjectCollection()` plus `curve_type`, arbitrary axis vectors, `length_mm`, `radius_mm`, `target_x/y/z_mm` + `tol_mm`, bounding-box slices (`min/max_x/y/z_mm`), `convex`/`concave`/`smooth` convexity, compound filter lists (`union`/`intersection`), and `filter_faces`/`select_faces`. Exposed read-only `inv_select_edges_preview` and `inv_select_faces_preview` MCP tools. |
| `scripts/sw_sketch_quality.py` | `scripts/inv_sketch_quality.py` | Ports `inspect_sketch`, `inspect_model_sketches`, and `audit_active_sketch` aligned with `scripts/core/verification.py` (`pass`/`warn`/`fail`/`blocked`). Reads `PlanarSketch.ConstraintStatus` (`51713..51716`), `HealthStatus` (`11777..11790`), entity counts, `GeometricConstraints` (`kGroundConstraintObject=83901952` maps to SolidWorks Fix), driving vs. driven `DimensionConstraints` converted `cm -> mm` and `rad -> deg`, degenerate zero-length/radius entities, open profile loops (both `ProfilePath.Closed` and endpoint-degree analysis), unreferenced construction geometry, and `Consumed`/`Dependents` dangling checks. Nuance: Inventor COM has no single auto-dimensioning equivalent to SolidWorks `SketchManager.FullyDefineSketch`; provides `solve_and_verify_sketch(sketch)` (`PlanarSketch.Solve()` + strict readback verification). Exposed read-only `inv_check_sketch_quality` MCP tool. |

---

## 5. Phase 1B-1b (Completed: 3D Part Modeling, ISO Metric Holes/Slots, Patterns & Mirror)

Completed and unit-tested with 100% TypeLib-verified COM signatures and enums (`{D98A091D-3A0F-4C3E-B36E-61F62068D488}`):

| Source SolidWorks Module | Completed Inventor Module | Porting & Inventor 2021-2027 COM TypeLib Nuances |
| :--- | :--- | :--- |
| `scripts/sw_enums` / `swconst` | `scripts/inv_enums.py` | Extended with TypeLib-verified `HoleTypeEnum` (`21505..21508`), `HolePlacementTypeEnum`, `ThreadTypeEnum`, `ModelDiameterFromThreadEnum`, `FastenerFitType`, `ChamferDefinitionTypeEnum` (`26881..26883`), `FilletTypeEnum` (`61697..61699`), `ShellDirectionEnum` (`41217..41219`), `PatternSpacingTypeEnum` (`33537..33539`), `PatternComputeTypeEnum` (`47361..47363`), `PatternOrientationEnum`, `PatternPositioningMethodEnum`, `DimensionOrientationEnum`, `SplineFitMethodEnum`, `RibFeatureExtentEnum`, `RibThicknessPlaneEnum`, and Part Feature `ObjectTypeEnum` constants. |
| `scripts/sw_part.py` | `scripts/inv_part.py` | Metric `.ipt` creation via `resolve_metric_templates()` + MMGS confirmation (`ensure_mmgs_units`); offset (`WorkPlanes.AddByPlaneAndOffset`) & angled (`WorkPlanes.AddByLinePlaneAndAngle`) WorkPlanes and WorkAxes; 2D sketch engine on Origin planes, named WorkPlanes, or planar B-Rep faces (`inv_edge_select`) with rectangles (`AddAsTwoPointCenteredRectangle`/`AddAsTwoPointRectangle`), circles, arcs, polygons (`AddAsPolygon`), centerlines, splines, deterministic tangent slots, `GeometricConstraints`, driving `DimensionConstraints` (`mm`/`deg`), and post-sketch audit via `inv_sketch_quality`. Solid features wrapped in `inventor_transaction()` + mandatory `doc.Update2(True)` health/body-count/bbox verification: `ExtrudeFeatures.CreateExtrudeDefinition` + `SetDistanceExtent`/`SetThroughAllExtent`/`SetToExtent` + `Add` (preferred over `AddByDistanceExtent` for unified taper & direction control), `RevolveFeatures.AddFull` / `AddByAngle`, `FilletFeatures.AddSimple` via `EdgeCollection` (fail-loud on 0 edges + `dry_run`), `ChamferFeatures.AddUsingDistance` / `AddUsingDistanceAndAngle` / `AddUsingTwoDistances` (reference `Face` required for distance-angle and two-distances), `ShellFeatures.CreateShellDefinition` + `Add` via `FaceCollection`, `RibFeatures`, and feature tree listing/suppression/deletion. |
| `scripts/sw_hole_features.py` | `scripts/inv_hole_features.py` | Native `HoleFeatures` + `CreateSketchPlacementDefinition(ObjectCollection[SketchPoint])` supporting single or batch 2D hole centers on planes or planar faces: drilled (`through_all` / `blind` with optional `FlatBottom` and `BottomTipAngle`), counterbore (`AddCBoreByThroughAllExtent` / `AddCBoreByDistanceExtent`), countersink (`AddCSinkBy*`, default `90 deg` per ISO/TCVN), spotface (`AddSpotFaceBy*`), and ISO Metric tapped holes (`CreateTapInfo(RightHanded, ThreadType, ThreadDesignation, Class, FullTapDepth[, ThreadDepth])` with `"ISO Metric profile"`, `"6H"`, ISO 261 `M3`-`M30` coarse/fine pitch table, and optional `ThreadDepth` omitted when `FullTapDepth=True`). Straight slots (`add_slot` / `create_semicircular_slot`) use deterministic `PlanarSketch (2 parallel lines + 2 tangent 180-deg arcs) + ExtrudeFeatures` on Major 25-30 with capability-gated notice for Major >= 31 (`inv_capability_probe`). |
| `scripts/sw_pattern.py` | `scripts/inv_pattern.py` | Uses `TransientObjects.CreateObjectCollection()` (never `EdgeCollection`) for parent `PartFeature` or `SurfaceBody` lists, paired with TypeLib-verified `CreateDefinition` + `AddByDefinition`: `RectangularPatternFeatures` (1D/2D arrays resolving cardinal axes to Origin `WorkAxes` or arbitrary vectors to parallel linear B-Rep edges), `CircularPatternFeatures` (`deg -> rad`, `FitWithinAngle` + `PatternPositioningMethodEnum`), and `MirrorFeatures` (`WorkPlane` or planar B-Rep face, optional `MirrorOfBody` / `RemoveOriginal`). All verified via `update_and_verify_part()`. |

---

## 6. Phase 1B-2a (Completed: Metrology, iProperties/Parameters, and Material/Appearance)

Completed and unit-tested with 100% TypeLib-verified COM signatures and enums (`{D98A091D-3A0F-4C3E-B36E-61F62068D488}`; `inv_document_data.py` pulled forward from Phase 3 for TCVN title-block and parametric workflow readiness):

| Source SolidWorks Module | Completed Inventor Module | Porting & Inventor 2021-2027 COM TypeLib Nuances |
| :--- | :--- | :--- |
| `scripts/sw_enums` / `swconst` | `scripts/inv_enums.py` | Added TypeLib-verified `MassPropertiesAccuracyEnum` (`24577..24581`), `InferredTypeEnum` (`24833..24835`), `MeasureTypeEnum`, `ParameterTypeEnum` (`11521..11525`), `ToleranceTypeEnum` (`31233..31246`), `ModelValueTypeEnum`, `LevelOfDetailEnum`, `DesignViewTypeEnum`, `AssetTypeEnum` (`99073..99076`), `AssetValueTypeEnum` (`99329..99338`), `AppearanceSourceTypeEnum` (`100609..100617`), `ColorSourceTypeEnum`, supplemental `UnitsTypeEnum` (`kTextUnits=11346`, `kBooleanUnits=11347`), `ObjectTypeEnum` entries, and standard iProperty Set OLE FormatIDs (`PROPERTY_SET_FORMAT_IDS`). |
| `scripts/sw_measure.py` | `scripts/inv_measure.py` | Full B-Rep metrology: overall & per-body `SurfaceBody.RangeBox` (`cm -> mm`) + solid/surface body counts; `MassProperties` verified database units (`Mass` in `kg`, `Volume` in `cm^3` -> `mm^3`, `Area` in `cm^2` -> `mm^2`, `CenterOfMass` in `cm` -> `mm`, `XYZMomentsOfInertia` / `PrincipalMomentsOfInertia` in `kg*cm^2` -> `kg*mm^2` `*100`, `RadiusOfGyration` in `cm` -> `mm`) with non-destructive `density_kg_m3` estimation override; cylindrical hole vs. external boss classification via outward normal dot radial vector (with `Face.IsParamReversed` fallback) + `validate_hole_positions`; point-to-point & `MeasureTools.GetMinimumDistance` / `GetAngle` (`cm -> mm`, `rad -> deg`) with analytical fallback; `AssemblyComponentDefinition.AnalyzeInterference` (`cm^3 -> mm^3`, `manual_review_required=True`); and `check_tolerance_fit` (ISO 286 / TCVN 2244). |
| `scripts/sw_document_data.py` | `scripts/inv_document_data.py` | Standard iProperty sets (`Inventor Summary Information`, `Inventor Document Summary Information`, `Design Tracking Properties`, `Inventor User Defined Properties`) with TypeLib-verified `PropertySet.Add(PropValue, Name)` argument order (value FIRST, name SECOND), type coercion, readback verification, and Vietnam TCVN title-block helper (`set_tcvn_metadata`: `Part Number`, `DrawingNo`, `Title`, `Description`, `Designer`, `Author`, `Material`, `GeneralTolerance`, `SurfaceRoughness`, `Standard`, `Revision Number`, `Project`). Full `UserParameters` & `ModelParameters` management using TypeLib-verified `UserParameters.AddByExpression(Name, Expression, UnitsSpecifier)` (`mm -> cm`, `deg -> rad`) + `Update2(True)`. **Major 25 Gate**: TypeLib confirms `ModelState`/`ModelStates` are absent in Inventor 2021 (Major 25); safely falls back to `RepresentationsManager` (`DesignViewRepresentations` / `LevelOfDetailRepresentations`) and returns structured `capability_gap("model_states", ...)` when ModelStates-only actions are requested on Major 25. |
| `scripts/sw_appearance.py` | `scripts/inv_appearance.py` | Enumerates `app.AssetLibraries`, `app.ActiveMaterialLibrary`, `app.ActiveAppearanceLibrary`, and document-local `MaterialAssets` / `AppearanceAssets`. Safe material assignment (`PartDocument.ActiveMaterial`) with `Asset.CopyTo(doc, True)` library copy, case-insensitive/substring lookup, graceful warning + closest suggestions when absent (never crashes pipeline unless `strict=True`), and physical density readback. Safe appearance assignment on part, solid body, selected B-Rep faces (`inv_edge_select`), feature, or assembly occurrence via preset library appearance OR custom RGB (`0..255` / `#RRGGBB` / `PRESET_COLORS`) + transparency/glossiness through `ColorAssetValue` + `TransientObjects.CreateColor`, with verified RGB readback. |

---

## 7. Phase 1B-2b (Completed — ALL of Phase 1B 100% Complete: Export, Visual Review & Spec Builder)

Completed and unit-tested with 100% TypeLib-verified COM signatures (`{D98A091D-3A0F-4C3E-B36E-61F62068D488}`) and Inventor 2021 `*.addin`-manifest-verified Translator CLSIDs:

| Source SolidWorks Module | Completed Inventor Module | Porting & Inventor 2021-2027 COM TypeLib / Translator Nuances |
| :--- | :--- | :--- |
| `scripts/sw_enums` / `swconst` | `scripts/inv_enums.py` | Verified and added `DisplayModeEnum` (`8706..8716`), full `ViewOrientationTypeEnum` (`10753..10773`), `STEPApplicationProtocolEnum` (`AP203=2`, `AP214=3`, `AP242=5`), `STLExportUnitsEnum` (`kSTLUnitsMillimeter=5`), `STLResolutionEnum` (`0..4`), `STLOutputFileTypeEnum` (`Binary=0`, `ASCII=1`), `ObjectTypeEnum` entries (`kViewObject=50332672`, `kCameraObject=50345472`, `kTranslatorAddInObject=50343936`), and all 11 manifest-verified Translator Add-in CLSIDs (`STEP`, `STL`, `IGES`, `SAT`, `OBJ`, `PDF`, `DWG`, `DXF`, `PARASOLID_TEXT`, `PARASOLID_BINARY`, `JT`). |
| `scripts/sw_export.py` | `scripts/inv_export.py` | Safe native `.ipt`/`.iam`/`.idw`/`.dwg` `save_document` / `save_document_as` + generic `export_via_translator` (`TranslatorAddIn.HasSaveCopyAsOptions(SourceObject, Context, DefaultOptions)` -> `SaveCopyAs(SourceObject, Context, Options, TargetData)` with `TranslationContext.Type = kFileBrowseIOMechanism (13059)`, `NameValueMap`, `DataMedium`) wrapped in `silent_operation(app)`. Dedicated helpers for STEP (`AP214=3` default, `AP203`, `AP242`, metadata), STL (explicit `ExportUnits=5` mm, binary/ASCII, fine/medium/coarse resolution), IGES, SAT, OBJ, Parasolid (`.x_t`/`.x_b`), PDF (preserving 2:1 ISO/TCVN line weights), DXF (Translator + SheetMetal `FlatPattern.DataIO`), DWG, JT, unified `export_model`, and `batch_export_formats` (collision guard, `was_open` preservation, `overwrite=False` default). Enforces `ensure_inside_cad_workspace()` + non-empty file + `produced_this_run` + SHA-256 verification on EVERY output path, emitting structured `capability_gap` when a translator add-in is absent. |
| `scripts/sw_review.py` | `scripts/inv_review.py` | Full model health & geometry audit combining `doc.Update2(True)`, feature tree `HealthStatus` (healthy/suppressed/warning/faulty/unknown) + `_SickNodesCount`/`_ComatoseNodesCount`, `inv_sketch_quality.inspect_model_sketches()`, `inv_measure.measure_part()` / `inspect_interference()`, and `inv_document_data.read_all_properties()`. Deterministic multi-angle PNG capture via `ActiveView.Camera` (`ViewOrientationType`, `Fit()`, `ApplyWithoutTransition()`) + `ActiveView.SaveAsBitmap(FullFileName, Width, Height)` with pure-Python PNG IHDR/IDAT pixel inspection (blank/resolution checks) + BMP parity. Emits `*_review_report.json` and `*_review_summary.md` aligned with `scripts/core/verification.py` (`pass`/`warn`/`fail`/`blocked`), embeds DFM-ready `inventor_brep` B-Rep evidence directly consumable by `scripts/dfm_review.py`, and ports `review_drawing_layout` + `inspect_pdf_text_layout` for Phase 2 readiness. |
| `scripts/build_from_spec.py` | `scripts/inv_build_from_spec.py` | Idempotent declarative `.ipt` builder accepting a `design_spec.py` dict or JSON path with `dry_run=True` COM-free plan preview, hole pattern expansion (`circular`/`linear`), pre-cut base-bounds validation, native `inv_part` + `inv_hole_features` + `inv_document_data` (TCVN metadata: `DrawingNo`, `Title`, `Material`, `GeneralTolerance`, `SurfaceRoughness`, etc.) + `inv_appearance`, automatic `inv_measure.measure_part()` + `design_spec.compare_verification()` + `validate_hole_positions()`, workspace-confined `.ipt` + STEP/multi-format export, and automatic `inv_review.run_review()` visual verification loop. |

### Verified Inventor 2021 (Major 25) TypeLib & Translator Manifest Findings
- **Translator Add-in CLSIDs** (verified from `C:\Program Files\Autodesk\Inventor 2021\Bin\*.addin`):
  - STEP: `{90AF7F40-0C01-11D5-8E83-0010B541CD80}`
  - STL Export: `{533E9A98-FC3B-11D4-8E7E-0010B541CD80}`
  - IGES: `{90AF7F44-0C01-11D5-8E83-0010B541CD80}`
  - SAT: `{89162634-02B6-11D5-8E80-0010B541CD80}`
  - OBJ Export: `{F539FB09-FC01-4260-A429-1818B14D6BAC}`
  - PDF: `{0AC6FD96-2F4D-42CE-8BE0-8AEA580399E4}`
  - DWG: `{C24E3AC2-122E-11D5-8E91-0010B541CD80}`
  - DXF: `{C24E3AC4-122E-11D5-8E91-0010B541CD80}`
  - Parasolid Text / Binary: `{8F9D3571-3CB8-42F7-8AFF-2DB2779C8465}` / `{A8F8F8E5-BBAB-4F74-8B1B-AC011251F8AC}`
  - JT: `{16625A0E-F58C-4488-A969-E7EC4F99CACD}`
- **Verified COM Signatures**:
  - `TranslatorAddIn.HasSaveCopyAsOptions(SourceObject, Context, DefaultOptions)` -> `bool`
  - `TranslatorAddIn.SaveCopyAs(SourceObject, Context, Options, TargetData)`
  - `View.Camera.ViewOrientationType` (read/write `ViewOrientationTypeEnum`), `Camera.Fit()`, `Camera.ApplyWithoutTransition()`, `View.SaveAsBitmap(FullFileName, Width, Height)`
  - `Document.Save()`, `Document.Save2(SaveDependents, DocumentsToSave)`, `Document.SaveAs(FileName, SaveCopyAs)`, `Document.Update2(AcceptErrorsAndContinue)`, `Document.SelectSet.Clear()`

---

## 8. Planned CAD-Specific Ports (Remaining Phases 2 and 3)

> **Phase 1B Status:** **100% Completed** (all 11 3D modeling, metrology, metadata, appearance, export, visual review, and spec-builder modules implemented, MCP-wired, and unit-tested).

### Phase 2A (Completed: Automated TCVN 2D Drawing Core on `TTCN-Arial - Inventor 2021.idw`)

Completed and unit-tested with 100% TypeLib-verified Drawing COM enums & signatures (`{D98A091D-3A0F-4C3E-B36E-61F62068D488}`), read-only STV Mechanical Standard v1.1.0 adapters (ZERO hardcoded standard numerical tables), and strict `mm -> cm` conversion:

| Source SolidWorks Module | Completed Inventor Module | Key Inventor API Mechanics & STV Compliance |
| :--- | :--- | :--- |
| `scripts/sw_enums` / `swconst` | `scripts/inv_enums.py` | Extended with TypeLib-verified `DrawingSheetSizeEnum` (`9985..9997`), `PageOrientationTypeEnum` (`10241..10243`), `TitleBlockLocationEnum` (`29441..29444`), `DrawingViewTypeEnum` (`10497..10507`), `DrawingViewAlignmentEnum`, `DecimalMarkerTypeEnum` (`41473..41474`), `HorizontalTextAlignmentEnum`, `VerticalTextAlignmentEnum`, `DimensionTypeEnum`, `PointIntentEnum`, `IntentTypeEnum`, `Curve2dTypeEnum`, `DrawingEdgeTypeEnum`, `CentermarkTypeEnum`, and `CenterlineTypeEnum`. |
| `scripts/drawing_spec.py` | `scripts/inv_drawing_spec.py` | Dataclass/JSON-serializable `DrawingSpec`, `ViewSpec`, `AnnotationSpec`, `TechnicalRequirementsSpec`, `OutputSpec`; read-only STV v1.1.0 parsers for `C01` (A0-A4 sizes, 20/5 mm margins, 185x55 title block), `C02` (ISO 5455 1-2-5 preferred & TCVN 3-74 extended scales), `A05` (`ISO 2768-mK` default, rejecting fabricated `TCVN 2263-1`), and `standards/scripts/*.py --json` (`-B`); `TTCN-Arial - Inventor 2021.idw` 5-sheet preset catalog (`BVCT`, `Ban ve lap`, `Bang ke`, `Danh ke`, `Ban ve so do nguyen ly`); Inventor Y-up `BaseView` orientation mapping; First-Angle Projection (`Top` below `Front`, `Left` right of `Front`, `Right` left of `Front`, optional `Isometric` in upper-right corner) with automatic scale fitting and `KTM` title-block collision avoidance. |
| `scripts/sw_drawing.py` | `scripts/inv_drawing.py` | `create_drawing_from_template` (`TTCN-Arial - Inventor 2021.idw` primary, stock `ISO.idw` fallback with warning, sheet preset selection, unused sheet pruning, `Sheet.Size`/`Orientation` resize preserving `KV` border & `KTM`/`KTM BL`/`KTM BK` title block, `ActiveStandardStyle == "TCVN"` & `FirstAngleProjection == True` enforcement); `sync_sheet_names` (VBA `RULE INVENTOR TEN SHEET va MA BAN VE.txt` port: `<Stock Number>-<Part Number>` from PropId 55 & 5); `add_base_view`, `add_projected_view`, `add_section_view`, `add_detail_view`, `auto_layout_standard_views` (all `mm -> cm`); `add_centermarks_and_centerlines` (using `Centermarks.Add` & `Centerlines.AddBisector` avoiding sheet-point `E_FAIL`), `retrieve_model_dimensions` (+ `Arrange`), `add_hole_and_thread_notes`, `add_technical_requirements_note` (`TCVN 2.5 (YCKT)` + `ISO 2768-mK`), `save_drawing`, `export_drawing_pdf` (reusing `inv_export.export_via_translator` & `_set_nvm_option` `DISPATCH_PROPERTYPUT`), and `generate_drawing_from_spec`. Exposed 10 MCP tools (`inv_validate_drawing_spec`, `inv_create_drawing`, `inv_add_drawing_view`, `inv_add_section_view`, `inv_add_detail_view`, `inv_add_drawing_annotations`, `inv_add_technical_requirements`, `inv_sync_sheet_names`, `inv_export_drawing_pdf`, `inv_generate_drawing_from_spec`) with zero `UNKNOWN` policy tools. |

### Phase 2B (Completed: GD&T Annotations, STV Tolerance Extraction, TCVN Drawing Package `MODIFY_BK` & 2D Drawing QA/Review)

Completed and unit-tested with 100% Inventor 2021 (Major 25) TypeLib-verified COM enums & signatures (`{D98A091D-3A0F-4C3E-B36E-61F62068D488}`), read-only STV Mechanical Standard v1.1.0 adapters (`standards/scripts/*.py --json` with `-B`, ZERO hardcoded standard numerical tables), and strict `mm -> cm` conversion:

| Source SolidWorks Module | Completed Inventor Module | Key Inventor 2021-2027 COM Mechanics & STV v1.1.0 Compliance |
| :--- | :--- | :--- |
| `scripts/sw_enums` / `swconst` | `scripts/inv_enums.py` | Extended with TypeLib-verified `GeometricCharacteristicEnum`, `MaterialConditionEnum`, `MaterialRemovalModifierEnum`, `SurfaceTextureTypeEnum`, `LayDirectionTypeEnum`, `ArrowheadTypeEnum`, `DraftingStandardEnum`, `PartsListLevelEnum`, `PartsListFileFormatEnum`, `TableDirectionEnum`, `HeadingPlacementEnum`, `PropertyTypeEnum`, `NumberingSchemeEnum`, `BalloonTypeEnum`, `BalloonDirectionEnum`, and Phase 2B `ObjectTypeEnum` entries. |
| `scripts/sw_gdt_annotation.py` + `sw_gdt_options.py` + `sw_gdt_copy.py` | `scripts/inv_gdt_annotation.py` | `add_datum_identifier` (invokes `Sheet.DatumIdentifierSymbols` when available; Inventor 2021 Major 25 TypeLib verified absent on `Sheet`, cleanly falling back to `FeatureControlFrames.Add(..., DatumIdentifier=...)` or framed ISO filled-triangle `LeaderNote` with `ArrowheadTypeEnum.kDatum60FilledArrowheadType = 71955`), `add_feature_control_frame` (single & multi-row/composite via `FeatureControlFrames.CreateFeatureControlFrameRows` + `Add`, STV `B01`/`B02` via `geom_tol.py --json`), `add_surface_texture_symbol` (`SurfaceTextureSymbols.Add`/`AddByDefinition`, STV `B03` comma decimal & preferred Ra/Rz check), `add_leader_note` (`Sheet.DrawingNotes.LeaderNotes.Add`), and `apply_gdt_annotations` batch helper. *Parity note:* SolidWorks-specific `sw_gdt_options.py` (SW2026 GTol XML sub-tags) and `sw_gdt_copy.py` (standalone A3 single-sheet copy-reopen verifier, not an MCP tool) are omitted in Inventor because Inventor exposes native `FeatureControlFrameRows` without XML serialization; isolated copy-and-verify drawing workflows remain tracked with Phase 3B file-copy utilities. |
| `scripts/sw_tolerance_extract.py` | `scripts/inv_tolerance_extract.py` | Read-only extractor across 3D `.ipt`/`.iam` (`Parameters`, `HoleFeatures.TapInfo`, `ThreadFeatures.ThreadInfo`, `iProperties`) and 2D `.idw` sheets (`DrawingDimensions`, `HoleThreadNotes`, `FeatureControlFrames`, `SurfaceTextureSymbols`, `GeneralNotes`). Delegates all ISO 286 fits (`H7/g6`, `H7/k6`), metric threads (`M8x1.25-6H`), and GD&T grade lookups to `standards/scripts/*.py --json` (`-B`, `PYTHONDONTWRITEBYTECODE=1`), attaching STV `"verified"` / `"[KN]"` / `"Chưa có"` tags without fabricating values, plus `build_tolerance_summary` and CSV export. |
| `scripts/sw_drawing_package.py` | `scripts/inv_drawing_package.py` | Faithful headless Python port of `MODIFY_BK` (`format_parts_list_tcvn`: TCVN 3824:1983 column widths parsed read-only from STV `C09` converted `mm -> cm`, alignments, `TCVN 2.5` styles, top-down `KTM BK` / bottom-up `KTM BL` placement, 3-group suffix classification `"00"`/`"ĐƠN VỊ LẮP"`, manufactured/`"CHI TIẾT"`, `"TC"`/`"CHI TIẾT MUA SẴN"`, `"TÀI LIỆU"` `<Part Number>.BL` block, blank Item/Qty on headers/spacers, `SaveItemOverridesToBOM()`, zero UI dialogs); `add_parts_list`, `add_auto_balloons` (`C09 §5` aligned leaders), and `build_drawing_package` orchestrator (`.idw`, `.pdf`, optional `.dxf`/`.dwg` via `inv_export.export_via_translator` using `_set_nvm_option`, automated `inv_drawing_review`, SHA-256 `drawing_package_manifest.json`). |
| `scripts/sw_drawing_review.py` | `scripts/inv_drawing_review.py` | Normalized `mm` `.idw` layout QA (view-to-view overlap, `KV` border margin violation, `KTM`/`KTM BL`/`KTM BK` title-block collision, note & parts-list overlap), STV `C10` pre-release gate (First-Angle `B1`, `TCVN` standard `A2`, `C02` scale compliance `A5`, `ISO 2768-mK` presence & forbidden `TCVN 2263-1` block `D6`/`A05`, `<SUBJECT>`/`<PART NUMBER>`/`<MATERIAL>`/`<MASS>` model iProperties `A3/A4/G2`, comma decimal `D7`, assembly `I1-I4`), PyMuPDF (`fitz`) PDF text overlap / UTF-8 Vietnamese glyph / blank-page / PNG rasterization audit with graceful degradation when `fitz` is absent, numeric score + `<basename>_drawing_review.json`. |
| MCP Server & Policy | `mcp-server/server.py` + `policy.py` | Registered 11 Phase 2B MCP tools (`inv_add_datum_identifier`, `inv_add_feature_control_frame`, `inv_add_surface_texture_symbol`, `inv_add_leader_note`, `inv_apply_gdt_annotations`, `inv_extract_tolerances`, `inv_format_parts_list_tcvn`, `inv_add_parts_list`, `inv_add_balloons`, `inv_build_drawing_package`, `inv_review_drawing`) with 0 `UNKNOWN` tools in fail-closed `policy.py`. |

### Phase 3A (Completed: Assemblies & Sheet Metal — 1:1 Functional Parity)

Completed and unit-tested with 100% Inventor 2021 (Major 25) TypeLib-verified COM enums & signatures (`{D98A091D-3A0F-4C3E-B36E-61F62068D488}`), strict `mm -> cm` / `deg -> rad` conversions, 1-based collection indexing, and workspace isolation:

| Source SolidWorks Module | Completed Inventor Module | Key Inventor 2021-2027 COM Mechanics & Parity Notes |
| :--- | :--- | :--- |
| `scripts/sw_enums` / `swconst` | `scripts/inv_enums.py` | Extended with TypeLib-verified `BOMStructureEnum` (`51969..51975`), `BOMViewTypeEnum` (`62465..62467`), `BOMQuantityTypeEnum`, `FileFormatEnum`, `MateConstraintSolutionTypeEnum` (`115457..115460`), `AngleConstraintSolutionTypeEnum` (`78593..78595`), `OccurrenceDOFStateEnum`, `BendPositionEnum` (`75009..75016`), `BendReliefShapeEnum` (`27905..27908`), `BendTransitionEnum`, `CornerReliefShapeEnum`, `CornerTypeEnum` (`76033..76035`), `CornerDefinitionTypeEnum`, `HeightDatumTypeEnum` (`75521..75525`), `HemTypeEnum` (`75265..75268`), `BendLocationEnum`, `BendAngleTypeEnum`, `DoubleBendTypeEnum`, `UnfoldMethodTypeEnum`, `FlatPatternEdgeTypeEnum`, `FlatPatternFaceTypeEnum`, `SheetMetalPropertyEnum`, `SHEET_METAL_SUBTYPE_GUID` (`{9C464203-9BAE-11D3-8BAD-0060B0CE6BB4}`), and Assembly/Sheet Metal `ObjectTypeEnum` entries. |
| `scripts/sw_assembly.py` | `scripts/inv_assembly.py` | Metric `.iam` creation (`Standard (mm).iam` / `Standard.iam`) & `open_document` / `open_assembly`; 4x4 `Matrix` transform builder (`mm -> cm`, `deg -> rad`) + `ComponentOccurrences.Add`; occurrence tree listing, `find_component_by_name`, `Grounded` toggle, `Suppress(SkipDocumentSave)` / `Unsuppress`, `Replace(FileName, ReplaceAll)`, `Delete`, and transform update; deterministic proxy geometry mapping via `ComponentOccurrence.CreateGeometryProxy` for WorkPlanes/WorkAxes/WorkPoints/Faces/Cylinders/Edges + `find_largest_cylinder_face`; native `AddMateConstraint` / `AddMateConstraint2`, `AddFlushConstraint`, `AddInsertConstraint2` (with `LockRotation`), `AddAngleConstraint`, `AddTangentConstraint`, `AddRotateRotateConstraint` (gear ratio), and `inspect_constraints`; `AnalyzeInterference` returning volumes (`mm^3`), centroids (`mm`), and interference/occurrence bounding boxes (`mm`) with `manual_review_required=True`; `BOM.BOMViews` (`Structured` / `Parts Only`) extraction (item number, part number, stock number, subject, description, material, quantity, mass, optional workspace CSV) and assembly mass/bbox + browser DisplayName sync. |
| `scripts/sw_sheet_metal.py` | `scripts/inv_sheet_metal.py` | Metric Sheet Metal `.ipt` creation (`Sheet Metal.ipt` preset via `resolve_material_part_template("sheet_metal")`) and conversion (`PartDocument.SubType = "{9C464203-9BAE-11D3-8BAD-0060B0CE6BB4}"`); `SheetMetalRuleSpec` validation & `SheetMetalStyle` / `UnfoldMethod.kFactor` / `SheetMetalComponentDefinition` parameter configuration (thickness, bend radius, K-factor, relief shape/width/depth in `mm`); native `FaceFeatures`, `FlangeFeatures`, `ContourFlangeFeatures`, `CutFeatures`, `HemFeatures`, `CornerFeatures` (seam), `CornerRoundFeatures`, `CornerChamferFeatures`, `FoldFeatures`, `UnfoldFeatures`, `RefoldFeatures`; `FlatPattern` generation (`Unfold()`/`Unfold2()`, flat length/width/area in mm, `FlatBendResults` bend table), `sheet_metal_evidence()` audit readback, and `FlatPattern.DataIO.WriteDataToFile("FLAT PATTERN DXF?...", ...)` export with ACAD version & layer controls strictly inside `CAD-Workspace\Inventor`. |
| MCP Server & Policy | `mcp-server/server.py` + `policy.py` | Registered 16 Phase 3A MCP tools (`inv_open_document`, `inv_create_assembly`, `inv_add_component`, `inv_list_components`, `inv_manage_component`, `inv_add_constraint`, `inv_inspect_constraints`, `inv_extract_assembly_bom`, `inv_create_sheet_metal`, `inv_configure_sheet_metal_rule`, `inv_add_sheet_metal_face`, `inv_add_sheet_metal_flange`, `inv_add_sheet_metal_cut`, `inv_generate_flat_pattern`, `inv_export_flat_pattern_dxf`, `inv_inspect_sheet_metal`; 95 total tools) with 0 `UNKNOWN` tools in fail-closed `policy.py`. |

### Phase 3B-1 (Completed: Delivery/Pack-and-Go, Safe File Rename/Copy, Weldments & GD&T Style/Copy Parity Closure)

Completed and unit-tested with 100% Inventor 2021 (Major 25) TypeLib-verified COM enums, interfaces & `DTPackAndGo.tlb` (`{323DC6C3-1D31-4AD0-8FF3-5926D63DF6C7}`) CLSIDs, strict `mm -> cm` / `deg -> rad` conversions, 1-based collection indexing, and `CAD-Workspace\Inventor` isolation:

| Source SolidWorks Module | Completed Inventor Module | Key Inventor 2021-2027 COM Mechanics & Parity Notes |
| :--- | :--- | :--- |
| `scripts/sw_enums` / `swconst` | `scripts/inv_enums.py` | Extended with TypeLib-verified `ReferenceStatusEnum` (`49665..49669`), `FileTypeEnum` (`56321..56328`), `FileOwnershipEnum` (`68609..68611`), `WeldmentFeatureGroupEnum` (`35073..35076`), `WeldmentStateEnum` (`80897..80900`), `SweepTypeEnum`, `SweepDefinitionTypeEnum`, `SweepProfileOrientationEnum`, `SweepProfileScalingEnum`, `LineTypeEnum`, `FeatureControlFrameAdditionalSymbolsEnum` (`107009..107048`), `WELDMENT_ASSEMBLY_SUBTYPE_GUID` (`{28EC8354-9024-440F-A8A2-0E0E55D635B0}`), `PACK_AND_GO_COMPONENT_CLSID` (`{F2D4F4E5-EEA1-46FF-A83B-A270C92DAE4B}`), `APPRENTICE_SERVER_PROGID`, and Phase 3B-1 `ObjectTypeEnum` entries. |
| `scripts/sw_delivery.py` | `scripts/inv_delivery.py` | Full dependency graph (`AllReferencedDocuments`, `ReferencedDocumentDescriptors`, `File.ReferencedFileDescriptors`, associated `.idw`/`.dwg`), native `PackAndGoComponent` (`CreatePackAndGo` / `SearchForReferencedFiles` / `CreatePackage`) with deterministic reference-preserving staged copy fallback + audit matrix + optional ZIP, `build_release_package` (STEP AP214/AP242, PDF, DXF/DWG, sheet metal flat-pattern DXFs, BOM CSV, BOM traceability, SHA-256 `delivery_manifest.json`), and version-gated `replace_bom_view` (`Major >= 31` check returning clean structured `capability_gap` notice on Major 25). |
| `scripts/sw_file_rename.py` + `sw_rename_copy.py` + `sw_assembly_rename.py` | `scripts/inv_file_rename.py` | Read-only rename preview (`plan_renames`, `build_assembly_rename_plan` — `{Property}` templates, prefix/suffix, explicit mappings, Windows reserved-name & collision guards, `dry_run=True`), reference-safe part rename-copy (`rename_copy_parts` with SHA-256 immutability + geometry snapshot verification + optional `Part Number` sync), and topological bottom-up assembly tree rename/clone (`rename_copy_assembly` updating `.iam`/`.idw` links via `ComponentOccurrence.Replace`, `FileDescriptor.ReplaceReference`, `PutLogicalFileNameUsingFull`, `Update2(True)`, and zero-broken-link verification). |
| `scripts/sw_weldment.py` | `scripts/inv_weldment.py` | Metric Weldment `.iam` creation (`Weldment (ISO).iam` / `Weldment.iam`) & active assembly conversion via `WELDMENT_ASSEMBLY_SUBTYPE_GUID`, parametric structural frame members (`rectangular_tube`, `square_tube`, `round_pipe`, `angle_l`, `channel_u`/`c`, `i_beam`/`h_beam` along 3D skeleton segments with `mm -> cm` conversion, miter/trim metadata & 4x4 Matrix placement), reusable profile `.ipt` export, grouped cut-list extraction + CSV export, and `WeldmentComponentDefinition` weld bead (`BeadLength` `cm -> mm`), cosmetic weld (`Area` `cm^2 -> mm^2`), `Preparations`, and `Machining` inspection. |
| `scripts/sw_gdt_options.py` + `scripts/sw_gdt_copy.py` | `scripts/inv_gdt_annotation.py` | Closed Phase 2B GD&T parity gap: added `normalize_gdt_options` (structured ISO 1101 / ASME Y14.5 modifier validation mapped to `MaterialRemovalModifierEnum` & `FeatureControlFrameAdditionalSymbolsEnum`), `get_gdt_style_options` & `configure_gdt_style_options` (`ActiveStandardStyle`, `FirstAngleProjection`, `DecimalMarkerType`, `FeatureControlFrameStyle`, `TextStyle` height `mm <-> cm`, `LeaderStyle` arrowhead), and `copy_gdt_annotations` (sheet-to-sheet transfer & isolated SHA-256-verified `.idw` copy with `dry_run=True` preview). |
| MCP Server & Policy | `mcp-server/server.py` + `policy.py` | Registered 14 Phase 3B-1 MCP tools (`inv_pack_and_go`, `inv_export_assembly_bom`, `inv_build_release_package`, `inv_replace_bom_view`, `inv_plan_file_rename`, `inv_rename_copy_parts`, `inv_rename_copy_assembly`, `inv_create_weldment`, `inv_add_structural_member`, `inv_extract_cut_list`, `inv_inspect_weldment`, `inv_get_gdt_style_options`, `inv_configure_gdt_style_options`, `inv_copy_gdt_annotations`; 109 total tools) with 0 `UNKNOWN` tools in fail-closed `policy.py`. |

### Phase 3B-2 (Remaining: Standard Parts, Mesh Reference & Motion)

| Source SolidWorks Module | Planned Inventor Module | Key Inventor API Mechanics |
| :--- | :--- | :--- |
| `scripts/sw_gear.py` / `sw_spring.py` / `sw_sprocket.py` | `scripts/inv_standard_parts.py` | Parametric spur gear, helical spring, and roller sprocket builders (non-certified demo/reference solids unless verified). |
| `scripts/sw_import_mesh_reference.py` | `scripts/inv_import_mesh_reference.py` | Mesh reference import (`.obj`/`.stl`) with axis/unit validation and visual review. |
| `scripts/sw_motion.py` | `scripts/inv_motion.py` | Constraint drive / Inventor Studio / Dynamic Simulation verification (`pilot`, gated by add-in availability). |
