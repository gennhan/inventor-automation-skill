"""Declarative, idempotent Autodesk Inventor part builder from validated design specs.

1-to-1 enterprise port of ``build_from_spec.py`` adapted to Autodesk Inventor
(2021-2027, Major 25-31):
- Consumes a ``scripts/design_spec.py`` specification (dict or JSON file path),
  validating and normalizing all lengths to MMGS (mm) automatically.
- Supports ``dry_run=True`` plan preview mode without touching Inventor COM.
- Builds idempotent `.ipt` parts step-by-step reusing ``inv_part``,
  ``inv_hole_features``, ``inv_document_data``, ``inv_appearance``, ``inv_measure``,
  ``inv_export``, and ``inv_review``.
- Applies Vietnam TCVN / ISO metadata (``DrawingNo``, ``Title``, ``Material``,
  ``GeneralTolerance``, ``SurfaceRoughness``, ``Standard``, ``PartNumber``,
  ``Designer``, ``Author``, ``RevisionNumber``, ``Project``) when declared in spec.
- Runs automatic ``inv_measure.measure_part()`` + ``design_spec.compare_verification()``
  + B-Rep hole position checks, optional safe ``.ipt`` / ``STEP`` / multi-format export
  strictly inside ``CAD-Workspace\\Inventor``, and optional multi-angle visual PNG
  review emitting DFM-ready ``inventor_brep`` evidence.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence

try:
    from design_spec import compare_verification, load_design_spec, validate_design_spec
    from inv_appearance import set_appearance, set_material
    from inv_connect import (
        connect_inventor,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        silent_operation,
    )
    from inv_document_data import set_tcvn_metadata
    from inv_export import export_model, save_document_as
    from inv_hole_features import (
        add_slot,
        create_blind_hole,
        create_counterbore_hole,
        create_countersink_hole,
        create_spotface_hole,
        create_tapped_hole,
        create_through_hole,
    )
    from inv_measure import measure_part, validate_hole_positions
    from inv_part import (
        add_fillet,
        extrude_boss,
        new_metric_part,
        sketch,
        sketch_circle,
        sketch_corner_rectangle,
    )
    from inv_review import run_review
    from inv_session import fit_active_view
except ImportError:
    from .design_spec import compare_verification, load_design_spec, validate_design_spec  # type: ignore[no-redef]
    from .inv_appearance import set_appearance, set_material  # type: ignore[no-redef]
    from .inv_connect import (  # type: ignore[no-redef]
        connect_inventor,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        silent_operation,
    )
    from .inv_document_data import set_tcvn_metadata  # type: ignore[no-redef]
    from .inv_export import export_model, save_document_as  # type: ignore[no-redef]
    from .inv_hole_features import (  # type: ignore[no-redef]
        add_slot,
        create_blind_hole,
        create_counterbore_hole,
        create_countersink_hole,
        create_spotface_hole,
        create_tapped_hole,
        create_through_hole,
    )
    from .inv_measure import measure_part, validate_hole_positions  # type: ignore[no-redef]
    from .inv_part import (  # type: ignore[no-redef]
        add_fillet,
        extrude_boss,
        new_metric_part,
        sketch,
        sketch_circle,
        sketch_corner_rectangle,
    )
    from .inv_review import run_review  # type: ignore[no-redef]
    from .inv_session import fit_active_view  # type: ignore[no-redef]


_SUPPORTED_HOLE_TYPES = frozenset(
    {"through", "blind", "counterbore", "countersink", "spotface", "tapped"}
)

_TCVN_METADATA_KEY_ALIASES: dict[str, str] = {
    "part_number": "part_number",
    "partnumber": "part_number",
    "part number": "part_number",
    "drawing_no": "drawing_no",
    "drawingno": "drawing_no",
    "drawing_number": "drawing_no",
    "title": "title",
    "description": "description",
    "designer": "designer",
    "author": "author",
    "material": "material",
    "general_tolerance": "general_tolerance",
    "generaltolerance": "general_tolerance",
    "surface_roughness": "surface_roughness",
    "surfaceroughness": "surface_roughness",
    "standard": "standard",
    "revision_number": "revision_number",
    "revisionnumber": "revision_number",
    "revision": "revision_number",
    "project": "project",
    "company": "company",
    "checked_by": "checked_by",
    "checkedby": "checked_by",
    "approved_by": "approved_by",
    "approvedby": "approved_by",
}


# ---------------------------------------------------------------------------
# Spec Loading, Pattern Expansion & Pre-Build Validation
# ---------------------------------------------------------------------------


def _rotate_point(x_mm: float, y_mm: float, angle_deg: float) -> tuple[float, float]:
    radians = math.radians(angle_deg)
    cos_a, sin_a = math.cos(radians), math.sin(radians)
    return (x_mm * cos_a - y_mm * sin_a, x_mm * sin_a + y_mm * cos_a)


def expand_hole_patterns(holes: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Expand circular or linear hole patterns into individual traceable hole definitions.

    1-to-1 port of ``build_from_spec.expand_hole_patterns``.
    """
    expanded: List[Dict[str, Any]] = []
    for hole in holes:
        pattern = hole.get("pattern")
        if not pattern:
            expanded.append(dict(hole))
            continue

        kind = str(pattern.get("type", "")).strip().lower()
        try:
            count = int(pattern.get("count", 1))
        except (TypeError, ValueError):
            count = 1
        count = max(1, min(count, 200))

        base_position = list(hole.get("position_mm") or [0.0, 0.0, 0.0])
        while len(base_position) < 3:
            base_position.append(0.0)

        for index in range(count):
            variant = dict(hole)
            variant.pop("pattern", None)
            if kind == "circular":
                radius = float(pattern.get("radius", 0.0) or 0.0)
                start = float(pattern.get("start_angle", 0.0) or 0.0)
                step = 360.0 / count
                x_mm, y_mm = _rotate_point(radius, 0.0, start + step * index)
                variant["position_mm"] = [
                    round(base_position[0] + x_mm, 6),
                    round(base_position[1] + y_mm, 6),
                    round(base_position[2], 6),
                ]
            elif kind == "linear":
                dx = float(pattern.get("dx", 0.0) or 0.0)
                dy = float(pattern.get("dy", 0.0) or 0.0)
                dz = float(pattern.get("dz", 0.0) or 0.0)
                variant["position_mm"] = [
                    round(base_position[0] + dx * index, 6),
                    round(base_position[1] + dy * index, 6),
                    round(base_position[2] + dz * index, 6),
                ]
            else:
                expanded.append(dict(hole))
                break
            variant["id"] = f"{hole.get('id', 'H')}_{index + 1}"
            expanded.append(variant)

    return expanded


def validate_holes_inside_base(
    holes: Sequence[Mapping[str, Any]],
    base: Mapping[str, Any] | None,
) -> List[str]:
    """Verify every hole falls inside the base solid bounds before invoking Inventor COM."""
    problems: List[str] = []
    base = base or {}
    base_type = base.get("type")

    if base_type == "rect_plate":
        width = float(base["width_mm"])
        height = float(base["height_mm"])
        for hole in holes:
            x_mm, y_mm = float(hole["position_mm"][0]), float(hole["position_mm"][1])
            radius = float(hole["diameter_mm"]) / 2.0
            if (
                x_mm - radius < -1e-6
                or y_mm - radius < -1e-6
                or x_mm + radius > width + 1e-6
                or y_mm + radius > height + 1e-6
            ):
                problems.append(
                    f"Hole {hole.get('id')} at ({x_mm}, {y_mm}) with diameter {hole['diameter_mm']}mm "
                    f"exceeds plate bounds {width}x{height}mm (origin at bottom-left)."
                )
    elif base_type == "cylinder":
        radius_base = float(base["diameter_mm"]) / 2.0
        for hole in holes:
            x_mm, y_mm = float(hole["position_mm"][0]), float(hole["position_mm"][1])
            distance = math.hypot(x_mm, y_mm)
            if distance + float(hole["diameter_mm"]) / 2.0 > radius_base + 1e-6:
                problems.append(
                    f"Hole {hole.get('id')} center distance {distance:.3f}mm from axis exceeds "
                    f"cylinder radius {radius_base}mm."
                )
    return problems


def _is_already_normalized(spec: Mapping[str, Any]) -> bool:
    """Detect whether a dict is already the ``normalized`` output of ``validate_design_spec``."""
    base = spec.get("base")
    if isinstance(base, Mapping):
        if any(k in base for k in ("width_mm", "height_mm", "thickness_mm", "diameter_mm")):
            return True
    holes = spec.get("holes")
    if isinstance(holes, list) and holes:
        first = holes[0]
        if isinstance(first, Mapping) and ("diameter_mm" in first or "position_mm" in first):
            return True
    return "source_units" in spec and isinstance(base, Mapping)


def extract_spec_metadata(raw_spec: Mapping[str, Any]) -> dict[str, Any]:
    """Extract optional TCVN/ISO metadata, material, and appearance directives from a spec dict."""
    tcvn: dict[str, str] = {}
    extra_custom: dict[str, Any] = {}
    appearance_cfg: dict[str, Any] = {}
    material_name: str | None = None

    def _absorb(mapping: Mapping[str, Any]) -> None:
        nonlocal material_name
        for raw_key, raw_val in mapping.items():
            if raw_val is None or raw_val == "":
                continue
            key_norm = str(raw_key).strip().lower()
            if key_norm in _TCVN_METADATA_KEY_ALIASES:
                canon = _TCVN_METADATA_KEY_ALIASES[key_norm]
                tcvn[canon] = str(raw_val)
                if canon == "material":
                    material_name = str(raw_val)
            elif key_norm in {"color", "appearance", "appearance_name", "finish"}:
                if isinstance(raw_val, Mapping):
                    appearance_cfg.update(raw_val)
                elif key_norm == "appearance_name":
                    appearance_cfg["appearance_name"] = str(raw_val)
                else:
                    appearance_cfg["color"] = raw_val
            elif key_norm == "custom_properties" and isinstance(raw_val, Mapping):
                extra_custom.update(raw_val)

    # Absorb top-level fields first, then dedicated metadata blocks (higher precedence)
    _absorb(raw_spec)
    for container_key in ("properties", "metadata", "tcvn_metadata", "tcvn"):
        block = raw_spec.get(container_key)
        if isinstance(block, Mapping):
            _absorb(block)

    if isinstance(raw_spec.get("appearance"), Mapping):
        appearance_cfg.update(raw_spec["appearance"])

    return {
        "tcvn_metadata": tcvn,
        "extra_custom_properties": extra_custom,
        "material": material_name,
        "appearance": appearance_cfg if appearance_cfg else None,
    }


def _preserve_raw_hole_extensions(
    raw_spec: Mapping[str, Any],
    normalized: Dict[str, Any],
) -> None:
    """Carry forward optional per-hole fields (pattern, plane, face_spec, direction, thread_size)
    that ``design_spec.validate_design_spec`` does not copy into ``normalized``."""
    raw_holes = raw_spec.get("holes")
    norm_holes = normalized.get("holes")
    if not isinstance(raw_holes, list) or not isinstance(norm_holes, list):
        return
    for raw_hole, norm_hole in zip(raw_holes, norm_holes):
        if not isinstance(raw_hole, Mapping) or not isinstance(norm_hole, dict):
            continue
        for extra_key in ("pattern", "plane", "face_spec", "direction", "flat_bottom", "from_top"):
            if extra_key in raw_hole and extra_key not in norm_hole:
                norm_hole[extra_key] = raw_hole[extra_key]


def _resolve_and_validate_spec(
    spec_or_path: str | Path | Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Load/validate a raw spec dict, already-normalized dict, or JSON path.

    Returns ``(validation_result, normalized_spec_or_empty, metadata_dict)``.
    """
    source_path: str | None = None
    if isinstance(spec_or_path, (str, Path)):
        resolved = Path(str(spec_or_path)).expanduser().resolve()
        source_path = str(resolved)
        validation = load_design_spec(resolved)
        raw_payload: Mapping[str, Any] = {}
        if resolved.is_file():
            try:
                loaded = json.loads(resolved.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw_payload = loaded
            except Exception:
                raw_payload = {}
        if validation.get("status") != "ok":
            return validation, {}, {}
        normalized = dict(validation["normalized"] or {})
        _preserve_raw_hole_extensions(raw_payload, normalized)
        meta = extract_spec_metadata(raw_payload)
        validation["source_path"] = source_path
        return validation, normalized, meta

    if not isinstance(spec_or_path, Mapping):
        return (
            {
                "status": "error",
                "errors": [{"code": "SPEC_NOT_OBJECT", "message": "spec must be a dict or JSON file path."}],
                "warnings": [],
            },
            {},
            {},
        )

    raw_dict = dict(spec_or_path)
    meta = extract_spec_metadata(raw_dict)

    if _is_already_normalized(raw_dict):
        normalized = dict(raw_dict)
        normalized.setdefault("part_name", "part")
        normalized.setdefault("holes", [])
        normalized.setdefault("fillets", [])
        normalized.setdefault("verify", {})
        return {"status": "ok", "errors": [], "warnings": [], "normalized": normalized}, normalized, meta

    validation = validate_design_spec(raw_dict)
    if validation.get("status") != "ok":
        return validation, {}, meta
    normalized = dict(validation["normalized"] or {})
    _preserve_raw_hole_extensions(raw_dict, normalized)
    return validation, normalized, meta


# ---------------------------------------------------------------------------
# Dry-Run / Plan Preview Mode
# ---------------------------------------------------------------------------


def plan_build_from_spec(
    spec_or_path: str | Path | Mapping[str, Any],
    *,
    apply_fillets: bool = True,
    verify_geometry: bool = True,
    apply_metadata: bool = True,
    apply_material: bool = True,
    output_path: str | Path | None = None,
    export_formats: Sequence[str] | None = None,
    export_step: bool = False,
    run_visual_review: bool = False,
    review_output_dir: str | Path | None = None,
    review_views: Sequence[str] | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Validate a design spec and produce a deterministic build plan without touching Inventor COM."""
    validation, normalized, meta = _resolve_and_validate_spec(spec_or_path)
    if validation.get("status") != "ok":
        return {
            "ok": False,
            "status": "error",
            "dry_run": True,
            "errors": validation.get("errors") or [],
            "warnings": validation.get("warnings") or [],
            "spec_path": validation.get("source_path"),
            "plan": None,
        }

    warnings = list(validation.get("warnings") or [])
    errors: list[str] = []

    base = normalized.get("base") or {}
    expanded_holes = expand_hole_patterns(normalized.get("holes") or [])
    bound_problems = validate_holes_inside_base(expanded_holes, base)
    errors.extend(bound_problems)

    ws_root = (
        Path(workspace_root).expanduser().resolve()
        if workspace_root is not None
        else get_cad_workspace_root()
    )
    planned_outputs: list[str] = []
    if output_path is not None:
        try:
            resolved_ipt = ensure_inside_cad_workspace(output_path, workspace_root=ws_root)
            planned_outputs.append(str(resolved_ipt))
        except ValueError as exc:
            errors.append(str(exc))

    formats_list = list(export_formats or [])
    if export_step and ".step" not in [f.lower() for f in formats_list] and "step" not in [f.lower() for f in formats_list]:
        formats_list.append(".step")

    planned_review_dir: str | None = None
    if run_visual_review:
        raw_rdir = review_output_dir
        if raw_rdir is None and output_path is not None:
            raw_rdir = Path(output_path).parent / "review"
        if raw_rdir is not None:
            try:
                planned_review_dir = str(ensure_inside_cad_workspace(raw_rdir, workspace_root=ws_root))
            except ValueError as exc:
                errors.append(str(exc))
        else:
            warnings.append("run_visual_review=True requested without review_output_dir or output_path.")

    planned_steps: list[dict[str, Any]] = [
        {"step": "new_metric_part", "units": "mmgs"},
        {"step": "base", "type": base.get("type"), "parameters": dict(base)},
    ]
    for hole in expanded_holes:
        planned_steps.append(
            {
                "step": "hole",
                "id": hole.get("id"),
                "type": hole.get("type"),
                "diameter_mm": hole.get("diameter_mm"),
                "position_mm": hole.get("position_mm"),
            }
        )
    if apply_fillets:
        for idx, f_spec in enumerate(normalized.get("fillets") or []):
            planned_steps.append(
                {
                    "step": "fillet",
                    "index": idx,
                    "radius_mm": f_spec.get("radius_mm"),
                    "axis": f_spec.get("axis", "z"),
                }
            )
    if apply_metadata and (meta.get("tcvn_metadata") or meta.get("extra_custom_properties")):
        planned_steps.append(
            {"step": "tcvn_metadata", "fields": sorted(meta.get("tcvn_metadata", {}).keys())}
        )
    if apply_material and meta.get("material"):
        planned_steps.append({"step": "material", "material_name": meta["material"]})
    if meta.get("appearance"):
        planned_steps.append({"step": "appearance", "config": meta["appearance"]})
    if verify_geometry:
        planned_steps.append({"step": "verify_geometry", "verify": normalized.get("verify") or {}})
    if planned_outputs or formats_list:
        planned_steps.append(
            {"step": "export", "native_outputs": planned_outputs, "formats": formats_list}
        )
    if run_visual_review and planned_review_dir:
        planned_steps.append(
            {
                "step": "visual_review",
                "output_dir": planned_review_dir,
                "views": list(review_views) if review_views else ["iso_top_right", "front", "top", "right"],
            }
        )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "status": "ok" if ok else "error",
        "dry_run": True,
        "part_name": normalized.get("part_name", "part"),
        "spec_path": validation.get("source_path"),
        "hole_count_planned": len(expanded_holes),
        "fillet_count_planned": len(normalized.get("fillets") or []) if apply_fillets else 0,
        "metadata_planned": meta,
        "planned_steps": planned_steps,
        "warnings": warnings,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Feature Construction Helpers
# ---------------------------------------------------------------------------


def _create_base(
    app: Any,
    doc: Any,
    base: Mapping[str, Any],
) -> tuple[Any | None, str, List[str]]:
    """Create the base solid on Origin XY Plane (WorkPlanes.Item(3)), extruded along +Z.

    Coordinate convention (1-to-1 with build_from_spec.py):
    - ``rect_plate``: bottom-left corner at ``(0, 0)``, width along +X, height along +Y,
      extruded ``thickness_mm`` along +Z so hole coordinates match mechanical drawings directly.
    - ``cylinder``: centered at ``(0, 0)``, extruded ``height_mm`` along +Z.
    - ``none``: skips base solid creation.
    """
    base_type = base.get("type")
    if base_type == "rect_plate":
        width_mm = float(base["width_mm"])
        height_mm = float(base["height_mm"])
        thickness_mm = float(base["thickness_mm"])
        with sketch(app, doc, "XY", name="BasePlateSketch", audit=False) as sk_ref:
            sketch_corner_rectangle(app, sk_ref, 0.0, 0.0, width_mm, height_mm)
        feature, _res = extrude_boss(
            app,
            doc,
            sk_ref.name,
            thickness_mm,
            direction="positive",
            feature_name="BasePlate",
            audit_sketch=False,
        )
        return feature, "XY", []

    if base_type == "cylinder":
        diameter_mm = float(base["diameter_mm"])
        height_mm = float(base["height_mm"])
        with sketch(app, doc, "XY", name="BaseCylinderSketch", audit=False) as sk_ref:
            sketch_circle(app, sk_ref, 0.0, 0.0, diameter_mm / 2.0)
        feature, _res = extrude_boss(
            app,
            doc,
            sk_ref.name,
            height_mm,
            direction="positive",
            feature_name="BaseCylinder",
            audit_sketch=False,
        )
        return feature, "XY", []

    if base_type == "none":
        return None, "XY", []

    return None, "XY", [f"Unsupported base.type={base_type!r}"]


def _hole_batch_key(hole: Mapping[str, Any]) -> tuple[Any, ...]:
    """Return a deterministic grouping key for holes sharing identical spec & sketch plane."""
    hole_type = str(hole.get("type") or "").strip().lower()
    face_spec = hole.get("face_spec")
    face_key = json.dumps(face_spec, sort_keys=True) if isinstance(face_spec, Mapping) else None
    default_dir = "negative" if face_spec is not None else "positive"
    direction = str(hole.get("direction") or default_dir).strip().lower()
    plane_key = str(hole.get("plane", "XY") or "XY").strip().lower()

    def _num(key: str) -> float | None:
        val = hole.get(key)
        return round(float(val), 6) if val is not None else None

    return (
        hole_type,
        plane_key,
        face_key,
        direction,
        _num("diameter_mm"),
        _num("depth_mm"),
        bool(hole.get("flat_bottom", True)),
        _num("counterbore_diameter_mm"),
        _num("counterbore_depth_mm"),
        _num("countersink_diameter_mm"),
        round(float(hole.get("angle_deg", 90.0)), 4) if hole_type == "countersink" else None,
        _num("spotface_diameter_mm"),
        _num("spotface_depth_mm"),
        str(hole.get("thread_size") or "").strip().upper() if hole_type == "tapped" else None,
    )


def _group_spec_holes(holes: Sequence[Mapping[str, Any]]) -> list[list[Mapping[str, Any]]]:
    """Group compatible holes into native multi-point HoleFeature batches (preserving first-seen order)."""
    groups: dict[tuple[Any, ...], list[Mapping[str, Any]]] = {}
    order: list[tuple[Any, ...]] = []
    for hole in holes:
        key = _hole_batch_key(hole)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(hole)
    return [groups[k] for k in order]


def _derive_hole_group_name(group: Sequence[Mapping[str, Any]]) -> str:
    """Derive a clean Inventor browser name for a single or batched hole group."""
    ids = [str(h.get("id") or "Hole") for h in group]
    if len(ids) == 1:
        return ids[0]
    # Strip trailing _1, _2, ... when expanded from a pattern (e.g. MNT_1..MNT_4 -> MNT)
    stems = [hid.rsplit("_", 1)[0] if "_" in hid and hid.rsplit("_", 1)[1].isdigit() else hid for hid in ids]
    if len(set(stems)) == 1 and stems[0]:
        return stems[0]
    return ids[0]


def _create_hole_group(
    app: Any,
    doc: Any,
    group: Sequence[Mapping[str, Any]],
) -> tuple[Any, dict[str, Any]]:
    """Dispatch a single hole or a batch of identical holes to one native ``inv_hole_features`` feature.

    Batching identical holes (e.g. 4xM8 clearance mounting holes) into one ``HoleFeature``
    creates a single constrained hole sketch with driving pitch dimensions and lets 2D
    ``HoleThreadNotes.Add`` automatically emit quantity callouts (e.g. ``4x Ø9``).
    """
    first = group[0]
    hole_type = str(first.get("type") or "").strip().lower()
    hole_name = _derive_hole_group_name(group)
    centers_list = [(float(h["position_mm"][0]), float(h["position_mm"][1])) for h in group]
    centers_arg: Any = centers_list[0] if len(centers_list) == 1 else centers_list
    plane = first.get("plane", "XY")
    face_spec = first.get("face_spec")
    default_dir = "negative" if face_spec is not None else "positive"
    direction = str(first.get("direction") or default_dir)

    if hole_type == "through":
        return create_through_hole(
            app,
            doc,
            centers_arg,
            float(first["diameter_mm"]),
            plane=plane,
            face_spec=face_spec,
            direction=direction,
            name=hole_name,
        )
    if hole_type == "blind":
        return create_blind_hole(
            app,
            doc,
            centers_arg,
            float(first["diameter_mm"]),
            float(first["depth_mm"]),
            plane=plane,
            face_spec=face_spec,
            direction=direction,
            flat_bottom=bool(first.get("flat_bottom", True)),
            name=hole_name,
        )
    if hole_type == "counterbore":
        return create_counterbore_hole(
            app,
            doc,
            centers_arg,
            float(first["diameter_mm"]),
            float(first["counterbore_diameter_mm"]),
            float(first["counterbore_depth_mm"]),
            through=(first.get("depth_mm") is None),
            depth_mm=float(first["depth_mm"]) if first.get("depth_mm") is not None else None,
            plane=plane,
            face_spec=face_spec,
            direction=direction,
            name=hole_name,
        )
    if hole_type == "countersink":
        return create_countersink_hole(
            app,
            doc,
            centers_arg,
            float(first["diameter_mm"]),
            float(first["countersink_diameter_mm"]),
            included_angle_deg=float(first.get("angle_deg", 90.0)),
            through=(first.get("depth_mm") is None),
            depth_mm=float(first["depth_mm"]) if first.get("depth_mm") is not None else None,
            plane=plane,
            face_spec=face_spec,
            direction=direction,
            name=hole_name,
        )
    if hole_type == "spotface":
        return create_spotface_hole(
            app,
            doc,
            centers_arg,
            float(first["diameter_mm"]),
            float(first["spotface_diameter_mm"]),
            float(first["spotface_depth_mm"]),
            through=(first.get("depth_mm") is None),
            depth_mm=float(first["depth_mm"]) if first.get("depth_mm") is not None else None,
            plane=plane,
            face_spec=face_spec,
            direction=direction,
            name=hole_name,
        )
    if hole_type == "tapped":
        return create_tapped_hole(
            app,
            doc,
            centers_arg,
            str(first["thread_size"]),
            through=(first.get("depth_mm") is None),
            depth_mm=float(first["depth_mm"]) if first.get("depth_mm") is not None else None,
            plane=plane,
            face_spec=face_spec,
            direction=direction,
            name=hole_name,
        )
    raise ValueError(f"Unsupported hole type: {hole_type!r}")


def _create_hole(
    app: Any,
    doc: Any,
    hole: Mapping[str, Any],
) -> tuple[Any, dict[str, Any]]:
    """Dispatch a single normalized spec hole entry (mm) to ``inv_hole_features``."""
    return _create_hole_group(app, doc, [hole])


# ---------------------------------------------------------------------------
# Main Idempotent Spec-Driven Builder
# ---------------------------------------------------------------------------


def build_from_spec(
    app: Any,
    spec_or_path: str | Path | Mapping[str, Any],
    *,
    doc: Any = None,
    template_path: str | Path | None = None,
    apply_fillets: bool = True,
    verify_geometry: bool = True,
    apply_metadata: bool = True,
    apply_material: bool = True,
    output_path: str | Path | None = None,
    export_formats: Sequence[str] | None = None,
    export_step: bool = False,
    run_visual_review: bool = False,
    review_output_dir: str | Path | None = None,
    review_views: Sequence[str] | None = None,
    dry_run: bool = False,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Build an Autodesk Inventor ``.ipt`` part idempotently from a validated design specification.

    Parameters match and extend ``build_from_spec.py`` with TCVN metadata, material/appearance,
    workspace-confined export (``.ipt`` + optional ``STEP``/batch), and automatic ``inv_review``.
    """
    if dry_run:
        return plan_build_from_spec(
            spec_or_path,
            apply_fillets=apply_fillets,
            verify_geometry=verify_geometry,
            apply_metadata=apply_metadata,
            apply_material=apply_material,
            output_path=output_path,
            export_formats=export_formats,
            export_step=export_step,
            run_visual_review=run_visual_review,
            review_output_dir=review_output_dir,
            review_views=review_views,
            workspace_root=workspace_root,
        )

    validation, normalized, meta = _resolve_and_validate_spec(spec_or_path)
    if validation.get("status") != "ok":
        return {
            "ok": False,
            "status": "error",
            "spec_path": validation.get("source_path"),
            "steps": [],
            "warnings": list(validation.get("warnings") or []),
            "errors": [
                err.get("message", str(err)) if isinstance(err, dict) else str(err)
                for err in (validation.get("errors") or [])
            ],
            "validation_errors": validation.get("errors") or [],
            "verification": {"status": "skipped", "checks": []},
        }

    steps: List[Dict[str, Any]] = []
    warnings: List[str] = list(validation.get("warnings") or [])
    errors: List[str] = []

    # Pre-validate workspace output boundaries BEFORE mutating Inventor
    ws_root = (
        Path(workspace_root).expanduser().resolve()
        if workspace_root is not None
        else get_cad_workspace_root()
    )
    resolved_output_ipt: Path | None = None
    if output_path is not None:
        resolved_output_ipt = ensure_inside_cad_workspace(output_path, workspace_root=ws_root)
    resolved_review_dir: Path | None = None
    if run_visual_review:
        if review_output_dir is not None:
            resolved_review_dir = ensure_inside_cad_workspace(review_output_dir, workspace_root=ws_root)
        elif resolved_output_ipt is not None:
            resolved_review_dir = ensure_inside_cad_workspace(
                resolved_output_ipt.parent / "review",
                workspace_root=ws_root,
            )

    # Create or attach target Metric PartDocument
    if doc is None:
        doc, new_meta = new_metric_part(app, template_path=template_path)
        steps.append(
            {
                "step": "new_metric_part",
                "ok": True,
                "display_name": new_meta.get("display_name"),
                "units": new_meta.get("units"),
            }
        )

    # ---- 1. Base Solid ----
    base_spec = normalized.get("base") or {}
    base_feature, _plane_name, base_errors = _create_base(app, doc, base_spec)
    errors.extend(base_errors)
    if base_feature is None and not base_errors and base_spec.get("type") != "none":
        errors.append("Base solid creation failed: no feature was generated.")

    steps.append(
        {
            "step": "base",
            "type": base_spec.get("type"),
            "feature": str(getattr(base_feature, "Name", "Base")) if base_feature is not None else None,
            "ok": base_feature is not None or base_spec.get("type") == "none",
        }
    )

    if errors:
        return {
            "ok": False,
            "status": "error",
            "part_name": normalized.get("part_name", "part"),
            "spec_path": validation.get("source_path"),
            "steps": steps,
            "warnings": warnings,
            "errors": errors,
            "verification": {"status": "skipped", "checks": []},
        }

    # ---- 2. Holes (Pattern Expansion + Bounds Check + Native HoleFeatures) ----
    holes = expand_hole_patterns(normalized.get("holes") or [])
    bound_problems = validate_holes_inside_base(holes, base_spec)
    if bound_problems:
        errors.extend(bound_problems)
        steps.append(
            {
                "step": "holes",
                "ok": False,
                "reason": "Hole positions out of base solid bounds; skipped hole creation.",
            }
        )
        return {
            "ok": False,
            "status": "error",
            "part_name": normalized.get("part_name", "part"),
            "spec_path": validation.get("source_path"),
            "steps": steps,
            "hole_count_requested": len(holes),
            "hole_count_created": 0,
            "warnings": warnings,
            "errors": errors,
            "verification": {"status": "skipped", "checks": []},
        }

    created_holes: List[Dict[str, Any]] = []
    for hole_group in _group_spec_holes(holes):
        first = hole_group[0]
        hole_type = str(first.get("type") or "").strip().lower()
        group_name = _derive_hole_group_name(hole_group)
        if hole_type not in _SUPPORTED_HOLE_TYPES:
            for hole in hole_group:
                hole_id = str(hole.get("id") or "Hole")
                errors.append(f"Hole {hole_id}: unsupported hole type {hole_type!r}.")
                steps.append({"step": "hole", "id": hole_id, "type": hole_type, "ok": False})
            continue
        try:
            _hfeat, hres = _create_hole_group(app, doc, hole_group)
            feat_names = hres.get("feature_names") or ()
            feat_name = feat_names[0] if feat_names else hres.get("feature_name")
            ok = bool(hres.get("ok", True)) and bool(feat_name)
            for hole in hole_group:
                hole_id = str(hole.get("id") or group_name)
                created_holes.append({"id": hole_id, "type": hole_type, "result": hres, "ok": ok})
            steps.append(
                {
                    "step": "hole",
                    "id": group_name,
                    "hole_ids": [str(h.get("id") or "Hole") for h in hole_group],
                    "hole_count": len(hole_group),
                    "type": hole_type,
                    "position_mm": first.get("position_mm") if len(hole_group) == 1 else None,
                    "positions_mm": [h.get("position_mm") for h in hole_group],
                    "diameter_mm": first.get("diameter_mm"),
                    "ok": ok,
                    "feature": feat_name,
                }
            )
            if not ok:
                errors.append(
                    f"Hole {group_name} was not created cleanly (Inventor returned no verified feature name)."
                )
        except Exception as exc:
            errors.append(f"Hole {group_name} creation failed: {exc}")
            steps.append({"step": "hole", "id": group_name, "type": hole_type, "ok": False, "error": str(exc)})

    # ---- 3. Fillets (Non-fatal warnings on failure, 1-to-1 with build_from_spec.py) ----
    fillet_results: List[Dict[str, Any]] = []
    if apply_fillets and normalized.get("fillets"):
        for index, fillet_spec in enumerate(normalized["fillets"]):
            radius_mm = fillet_spec.get("radius_mm")
            if radius_mm is None:
                continue
            edge_spec: dict[str, Any] = {"axis": fillet_spec.get("axis", "z")}
            if fillet_spec.get("convex_only"):
                edge_spec["convex_only"] = True
            if fillet_spec.get("concave_only"):
                edge_spec["concave_only"] = True

            entry: dict[str, Any] = {
                "step": "fillet",
                "index": index,
                "radius_mm": radius_mm,
                "edge_spec": edge_spec,
                "ok": False,
            }
            try:
                created_fillet, f_res = add_fillet(
                    app,
                    doc,
                    float(radius_mm),
                    edge_spec=edge_spec,
                    feature_name=f"SpecFillet{index + 1}",
                )
                entry["ok"] = created_fillet is not None and bool(f_res.get("ok", True))
                entry["feature"] = f_res.get("feature_name") or (
                    str(getattr(created_fillet, "Name", f"SpecFillet{index + 1}"))
                    if created_fillet is not None
                    else None
                )
                entry["selected_count"] = f_res.get("edge_count", f_res.get("selected_count", 0))
                if not entry["ok"]:
                    warnings.append(
                        f"Fillet {index} (R={radius_mm}mm) did not produce a healthy feature."
                    )
            except Exception as exc:
                entry["error"] = str(exc)
                warnings.append(
                    f"Fillet {index} (R={radius_mm}mm, criteria {edge_spec}) skipped: {exc}"
                )
            fillet_results.append(entry)
            steps.append(entry)

    # ---- 4. TCVN/ISO Metadata, Material & Appearance ----
    metadata_result: dict[str, Any] | None = None
    tcvn_fields = dict(meta.get("tcvn_metadata") or {})
    extra_custom = dict(meta.get("extra_custom_properties") or {})
    if apply_metadata and (tcvn_fields or extra_custom):
        try:
            metadata_result = set_tcvn_metadata(
                doc,
                app=app,
                extra_custom=extra_custom or None,
                **tcvn_fields,
            )
            steps.append(
                {
                    "step": "tcvn_metadata",
                    "ok": bool(metadata_result.get("ok", True)),
                    "fields": sorted(tcvn_fields.keys()),
                }
            )
        except Exception as exc:
            warnings.append(f"TCVN metadata write failed: {exc}")
            steps.append({"step": "tcvn_metadata", "ok": False, "error": str(exc)})

    material_result: dict[str, Any] | None = None
    if apply_material and meta.get("material"):
        try:
            material_result = set_material(app, doc, meta["material"], strict=False)
            steps.append(
                {
                    "step": "material",
                    "material": meta["material"],
                    "ok": bool(material_result.get("ok", False)),
                }
            )
            if not material_result.get("ok"):
                warnings.append(
                    f"Material '{meta['material']}' was not assigned cleanly: "
                    f"{material_result.get('warning') or material_result.get('error')}"
                )
        except Exception as exc:
            warnings.append(f"Material assignment '{meta['material']}' failed: {exc}")
            steps.append({"step": "material", "ok": False, "error": str(exc)})

    appearance_result: dict[str, Any] | None = None
    if meta.get("appearance"):
        try:
            app_cfg = dict(meta["appearance"])
            appearance_result = set_appearance(
                app,
                doc,
                color=app_cfg.get("color"),
                appearance_name=app_cfg.get("appearance_name"),
                transparency=float(app_cfg.get("transparency", 0.0) or 0.0),
                strict=False,
            )
            steps.append(
                {
                    "step": "appearance",
                    "ok": bool(appearance_result.get("ok", False)),
                }
            )
        except Exception as exc:
            warnings.append(f"Appearance assignment failed: {exc}")
            steps.append({"step": "appearance", "ok": False, "error": str(exc)})

    # Final update & viewport framing
    with silent_operation(app):
        try:
            update2 = getattr(doc, "Update2", None)
            if callable(update2):
                update2(True)
        except Exception as exc:
            warnings.append(f"Final doc.Update2(True) warning: {exc}")
    fit_active_view(app)

    # ---- 5. Geometry Readback & Automatic compare_verification() ----
    actual_hole_count = len([item for item in created_holes if item["ok"]])
    if holes and actual_hole_count < len(holes):
        errors.append(
            f"Spec defines {len(holes)} hole(s), but only {actual_hole_count} were created."
        )

    measurements: Dict[str, Any] = {}
    verification: Dict[str, Any] = {"status": "skipped", "checks": []}
    hole_position_checks: Dict[str, Any] | None = None

    if verify_geometry:
        try:
            part_metrics = measure_part(doc, include_holes=True)
            bbox = part_metrics.get("bounding_box") or {}
            mass = part_metrics.get("mass_properties") or {}
            cyl = part_metrics.get("cylindrical_features") or {}
            measurements = {
                "bounding_box": {k: v for k, v in bbox.items() if k != "errors"},
                "mass_properties": {
                    k: v
                    for k, v in mass.items()
                    if k in {"mass_g", "mass_kg", "volume_mm3", "volume_cm3", "surface_area_mm2", "material", "material_assigned"}
                },
                "cylindrical_hole_count": cyl.get("hole_count", 0),
                "errors": list(part_metrics.get("errors") or []),
            }
            for err in measurements["errors"]:
                warnings.append(err)

            actual = {
                "envelope_mm": bbox.get("size_mm"),
                "hole_count": actual_hole_count,
                "mass_g": mass.get("mass_g"),
            }
            verification = compare_verification(actual, normalized.get("verify") or {})

            # Cross-check individual B-Rep hole diameters & axis positions when B-Rep holes were read
            if holes and cyl.get("holes"):
                tol_mm = float((normalized.get("verify") or {}).get("tolerance_mm") or 0.1)
                hole_position_checks = validate_hole_positions(
                    cyl,
                    holes,
                    position_tolerance_mm=tol_mm,
                    diameter_tolerance_mm=min(0.05, tol_mm),
                )
                if hole_position_checks.get("status") != "pass":
                    warnings.append(
                        "B-Rep cylindrical hole position/diameter check reported discrepancies; inspect hole_position_checks."
                    )
        except Exception as exc:
            warnings.append(f"Geometry readback failed: {exc}")
            verification = {"status": "warn", "checks": [], "error": str(exc)}

    # ---- 6. Safe Workspace Export (.ipt + optional STEP / multi-format) ----
    save_result: dict[str, Any] | None = None
    export_result: dict[str, Any] | None = None
    produced_outputs: list[str] = []

    if resolved_output_ipt is not None:
        save_result = save_document_as(
            app,
            resolved_output_ipt,
            doc=doc,
            overwrite=True,
            workspace_root=ws_root,
        )
        steps.append(
            {
                "step": "save_ipt",
                "ok": bool(save_result.get("ok")),
                "output_path": save_result.get("output_path"),
                "sha256": save_result.get("sha256"),
            }
        )
        if save_result.get("ok"):
            produced_outputs.append(save_result["output_path"])
        else:
            errors.append(
                f"Model built but failed to save .ipt: {save_result.get('error', resolved_output_ipt)}"
            )

    req_formats = list(export_formats or [])
    if export_step and not any(str(f).lower().lstrip(".") in {"step", "stp"} for f in req_formats):
        req_formats.append(".step")

    if req_formats:
        export_dir = resolved_output_ipt.parent if resolved_output_ipt is not None else ws_root / "exports"
        export_base = (
            resolved_output_ipt.stem
            if resolved_output_ipt is not None
            else str(normalized.get("part_name", "part"))
        )
        export_result = export_model(
            app,
            doc,
            output_dir=export_dir,
            basename=export_base,
            formats=req_formats,
            overwrite=True,
            workspace_root=ws_root,
        )
        steps.append(
            {
                "step": "export_formats",
                "ok": bool(export_result.get("ok")),
                "formats": export_result.get("formats"),
            }
        )
        for out in export_result.get("outputs") or []:
            if out.get("ok") and out.get("path"):
                produced_outputs.append(out["path"])
            elif out.get("error"):
                warnings.append(f"Export {out.get('format')} failed: {out['error']}")

    # ---- 7. Optional Multi-Angle Visual PNG Review & DFM-Ready inventor_brep ----
    review_result: dict[str, Any] | None = None
    review_report_path: str | None = None
    if run_visual_review and resolved_review_dir is not None:
        try:
            review_base = (
                resolved_output_ipt.stem
                if resolved_output_ipt is not None
                else str(normalized.get("part_name", "part"))
            )
            review_result, review_report_path = run_review(
                app,
                doc,
                output_dir=resolved_review_dir,
                basename=review_base,
                views=review_views,
                expected_outputs=produced_outputs or None,
                workspace_root=ws_root,
            )
            steps.append(
                {
                    "step": "visual_review",
                    "ok": review_result["evaluation"]["status"] not in {"fail", "blocked"},
                    "report_path": review_report_path,
                    "status": review_result["evaluation"]["status"],
                }
            )
        except Exception as exc:
            warnings.append(f"Visual review step failed: {exc}")
            steps.append({"step": "visual_review", "ok": False, "error": str(exc)})

    if errors:
        status = "error"
    elif warnings or verification.get("status") == "warn":
        status = "warn"
    else:
        status = "ok"

    result: dict[str, Any] = {
        "ok": status != "error",
        "status": status,
        "part_name": normalized.get("part_name", "part"),
        "spec_path": validation.get("source_path"),
        "steps": steps,
        "hole_count_requested": len(holes),
        "hole_count_created": actual_hole_count,
        "fillet_results": fillet_results,
        "metadata": metadata_result,
        "material": material_result,
        "appearance": appearance_result,
        "measurements": measurements,
        "verification": verification,
        "hole_position_checks": hole_position_checks,
        "output_path": save_result.get("output_path") if save_result else None,
        "save_result": save_result,
        "export_result": export_result,
        "outputs": [{"path": p} for p in produced_outputs],
        "report_path": review_report_path,
        "review": review_result,
        "inventor_brep": review_result.get("inventor_brep") if review_result else None,
        "warnings": warnings,
        "errors": errors,
    }
    return result


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build an Autodesk Inventor .ipt part idempotently from a validated design_spec JSON."
    )
    parser.add_argument("--spec", required=True, help="Path to design_spec JSON file.")
    parser.add_argument("--output", help="Optional .ipt save path strictly inside CAD-Workspace\\Inventor.")
    parser.add_argument("--export-step", action="store_true", help="Also export STEP AP214 alongside the .ipt.")
    parser.add_argument("--review", action="store_true", help="Run inv_review multi-angle PNG + report after build.")
    parser.add_argument("--review-dir", help="Optional review output directory inside CAD-Workspace\\Inventor.")
    parser.add_argument("--dry-run", action="store_true", help="Validate spec and print build plan without Inventor COM.")
    parser.add_argument("--no-fillets", action="store_true", help="Skip fillets section.")
    parser.add_argument("--no-verify", action="store_true", help="Skip post-build geometry verification.")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.dry_run:
        plan = plan_build_from_spec(
            args.spec,
            apply_fillets=not args.no_fillets,
            verify_geometry=not args.no_verify,
            output_path=args.output,
            export_step=args.export_step,
            run_visual_review=args.review,
            review_output_dir=args.review_dir,
        )
        print(json.dumps(plan, indent=2))
        return 0 if plan.get("ok") else 1

    app = connect_inventor(allow_launch=False)
    result = build_from_spec(
        app,
        args.spec,
        apply_fillets=not args.no_fillets,
        verify_geometry=not args.no_verify,
        output_path=args.output,
        export_step=args.export_step,
        run_visual_review=args.review,
        review_output_dir=args.review_dir,
    )
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("ok") else 1


__all__ = [
    "build_from_spec",
    "expand_hole_patterns",
    "extract_spec_metadata",
    "plan_build_from_spec",
    "validate_holes_inside_base",
]


if __name__ == "__main__":
    raise SystemExit(main())
