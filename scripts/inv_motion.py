"""Autodesk Inventor headless kinematic constraint drive and motion study engine.

1-to-1 functional parity with ``sw_motion.py`` adapted natively to Autodesk Inventor
2021-2027 (Major 25-31) Assembly COM:
- Inspects drivable assembly constraints (``Mate``, ``Flush``, ``Angle``, ``Insert``,
  ``Tangent``), ``ConstraintLimits``, ``DriveSettings`` / ``DriveConstraintSettings``,
  ``RepresentationsManager.PositionalRepresentations``, and Inventor 2021 Dynamic
  Simulation / Inventor Studio add-in availability.
- Executes deterministic stepped kinematic sweeps across ``[start, end, step]`` (or
  rotary ``rpm`` + ``duration_seconds`` parity with ``sw_motion.py``) by driving the target
  constraint/parameter (converting ``mm -> cm`` for linear and ``deg -> rad`` for angular),
  running ``Update2(True)``, recording 4x4 occurrence transforms (``position_mm``,
  ``euler_xyz_deg``, 4x4 matrix), optionally executing ``AnalyzeInterference`` at each step
  for dynamic collision detection, optionally capturing keyframe PNGs via ``inv_review``,
  and ALWAYS restoring the initial assembly state in ``finally`` when ``restore_initial=True``.
- Exports structured JSON and UTF-8-SIG CSV motion traces strictly inside
  ``CAD-Workspace\\Inventor`` with SHA-256 verification.
- Explicitly discloses Inventor 2021 Dynamic Simulation UI/COM limitations without ever
  fabricating physics, torque, contact-force, or inertia results.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from inv_connect import (
        cm_to_mm,
        deg_to_rad,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        rad_to_deg,
        silent_operation,
    )
    from inv_enums import (
        DYNAMIC_SIMULATION_ADDIN_CLSID,
        INVENTOR_STUDIO_ADDIN_CLSID,
        DocumentTypeEnum,
        DriveTypeEnum,
        HealthStatusEnum,
        IncrementTypeEnum,
        ObjectTypeEnum,
        constraint_object_type_name,
        drive_type_name,
        health_status_name,
    )
    from inv_measure import inspect_interference
    from inv_review import capture_view_png
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        deg_to_rad,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        rad_to_deg,
        silent_operation,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        DYNAMIC_SIMULATION_ADDIN_CLSID,
        INVENTOR_STUDIO_ADDIN_CLSID,
        DocumentTypeEnum,
        DriveTypeEnum,
        HealthStatusEnum,
        IncrementTypeEnum,
        ObjectTypeEnum,
        constraint_object_type_name,
        drive_type_name,
        health_status_name,
    )
    from .inv_measure import inspect_interference  # type: ignore[no-redef]
    from .inv_review import capture_view_png  # type: ignore[no-redef]


MAX_MOTION_STEPS = 500

# Constraint ObjectTypeEnum -> (parameter attribute name, unit kind, DriveTypeEnum)
_DRIVABLE_CONSTRAINT_SPECS: dict[int, tuple[str, str, int]] = {
    int(ObjectTypeEnum.kMateConstraintObject): ("Offset", "mm", int(DriveTypeEnum.kDriveOffsetType)),
    int(ObjectTypeEnum.kFlushConstraintObject): ("Offset", "mm", int(DriveTypeEnum.kDriveOffsetType)),
    int(ObjectTypeEnum.kTangentConstraintObject): ("Offset", "mm", int(DriveTypeEnum.kDriveOffsetType)),
    int(ObjectTypeEnum.kInsertConstraintObject): ("Distance", "mm", int(DriveTypeEnum.kDriveOffsetType)),
    int(ObjectTypeEnum.kAngleConstraintObject): ("Angle", "deg", int(DriveTypeEnum.kDriveAngleType)),
}

_UNHEALTHY_HEALTH_CODES: frozenset[int] = frozenset(
    {
        int(HealthStatusEnum.kDriverLostHealth),
        int(HealthStatusEnum.kInErrorHealth),
        int(HealthStatusEnum.kCannotComputeHealth),
        int(HealthStatusEnum.kInconsistentHealth),
        int(HealthStatusEnum.kInvalidLimitsHealth),
    }
)

DYNAMIC_SIMULATION_LIMITATION_NOTICE = (
    "Autodesk Inventor 2021 headless COM executes deterministic kinematic constraint/parameter sweeps "
    "and geometric AnalyzeInterference checks. Full Dynamic Simulation physics (gravity, joint friction, "
    "3D contact forces, actuator torques, and rigid-body inertia integration) requires entering the "
    "Dynamic Simulation environment interactively; no physics forces or torques are fabricated by this engine."
)


# ---------------------------------------------------------------------------
# Internal Helpers: Validation, Unit Conversion, 4x4 Matrix Decomposition
# ---------------------------------------------------------------------------


def _round(value: Any, digits: int = 6) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    r = round(num, digits)
    return 0.0 if r == 0.0 else r


def _require_finite(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number; got {value!r}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite; got {value!r}")
    return num


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_assembly_document(app: Any, asm_doc: Any = None) -> Any:
    """Return an AssemblyDocument (.iam), raising RuntimeError/ValueError otherwise."""
    target = asm_doc if asm_doc is not None else getattr(app, "ActiveDocument", None)
    if target is None:
        raise RuntimeError("No active Autodesk Inventor AssemblyDocument (.iam) is open.")
    doc_type = int(getattr(target, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    if doc_type != int(DocumentTypeEnum.kAssemblyDocumentObject):
        raise ValueError(
            f"An Autodesk Inventor AssemblyDocument (.iam, DocumentType=12291) is required; got {doc_type}."
        )
    return target


def _external_to_internal(value: float, unit_kind: str) -> float:
    """Convert external MMGS value (mm or deg) to Inventor internal COM unit (cm or rad)."""
    if unit_kind == "deg":
        # Explicit unit conversion: external deg -> Inventor internal rad
        return deg_to_rad(value)
    # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
    return mm_to_cm(value)


def _internal_to_external(value: float, unit_kind: str) -> float:
    """Convert Inventor internal COM value (cm or rad) to external MMGS unit (mm or deg)."""
    if unit_kind == "deg":
        # Explicit unit conversion: Inventor internal rad -> external deg
        return rad_to_deg(value)
    # Explicit unit conversion: Inventor internal cm -> external mm (cm * 10.0)
    return cm_to_mm(value)


def _read_matrix_4x4(matrix: Any) -> list[list[float]] | None:
    """Read a 4x4 Inventor COM Matrix via 1-based Cell(row, col) or GetMatrixData."""
    if matrix is None:
        return None
    cell_fn = getattr(matrix, "Cell", None)
    if callable(cell_fn):
        try:
            # Inventor Matrix.Cell(row, col) is strictly 1-based (1..4, 1..4)
            return [[float(cell_fn(r, c)) for c in range(1, 5)] for r in range(1, 5)]
        except Exception:
            pass
    get_data = getattr(matrix, "GetMatrixData", None)
    if callable(get_data):
        try:
            raw = get_data()
            if isinstance(raw, (list, tuple)) and len(raw) == 16:
                return [
                    [float(raw[r * 4 + c]) for c in range(4)]
                    for r in range(4)
                ]
        except Exception:
            pass
    raw_cells = getattr(matrix, "cells", None)
    if isinstance(raw_cells, (list, tuple)) and len(raw_cells) == 4:
        return [[float(v) for v in row[:4]] for row in raw_cells]
    return None


def _rotation_to_euler_xyz_deg(mat: list[list[float]]) -> list[float]:
    """Extract intrinsic/extrinsic XYZ Euler angles (deg) from the upper-left 3x3 rotation matrix."""
    r00, r01, r02 = mat[0][0], mat[0][1], mat[0][2]
    r10, r11, r12 = mat[1][0], mat[1][1], mat[1][2]
    r20, r21, r22 = mat[2][0], mat[2][1], mat[2][2]

    sy = max(-1.0, min(1.0, -r20))
    ry = math.asin(sy)
    if abs(math.cos(ry)) > 1e-7:
        rx = math.atan2(r21, r22)
        rz = math.atan2(r10, r00)
    else:
        rx = math.atan2(-r12, r11)
        rz = 0.0
    # Convert radians -> degrees
    return [
        _round(rad_to_deg(rx), 6) or 0.0,
        _round(rad_to_deg(ry), 6) or 0.0,
        _round(rad_to_deg(rz), 6) or 0.0,
    ]


def _extract_occurrence_transform(occ: Any) -> dict[str, Any]:
    """Read an occurrence's 4x4 transform converting translation cm -> mm and rotation -> Euler deg."""
    name = str(getattr(occ, "Name", "") or "")
    grounded = bool(getattr(occ, "Grounded", False))
    suppressed = bool(getattr(occ, "Suppressed", False))
    mat = _read_matrix_4x4(getattr(occ, "Transformation", None))
    if mat is None:
        return {
            "name": name,
            "grounded": grounded,
            "suppressed": suppressed,
            "position_mm": None,
            "euler_xyz_deg": None,
            "matrix_mm": None,
        }

    # Explicit unit conversion: Inventor Matrix translation column (cm) -> external MMGS (mm)
    tx_mm = _round(cm_to_mm(mat[0][3]), 6) or 0.0
    ty_mm = _round(cm_to_mm(mat[1][3]), 6) or 0.0
    tz_mm = _round(cm_to_mm(mat[2][3]), 6) or 0.0
    euler_deg = _rotation_to_euler_xyz_deg(mat)

    mat_mm = [
        [_round(mat[0][0], 6) or 0.0, _round(mat[0][1], 6) or 0.0, _round(mat[0][2], 6) or 0.0, tx_mm],
        [_round(mat[1][0], 6) or 0.0, _round(mat[1][1], 6) or 0.0, _round(mat[1][2], 6) or 0.0, ty_mm],
        [_round(mat[2][0], 6) or 0.0, _round(mat[2][1], 6) or 0.0, _round(mat[2][2], 6) or 0.0, tz_mm],
        [0.0, 0.0, 0.0, 1.0],
    ]
    return {
        "name": name,
        "grounded": grounded,
        "suppressed": suppressed,
        "position_mm": [tx_mm, ty_mm, tz_mm],
        "euler_xyz_deg": euler_deg,
        "matrix_mm": mat_mm,
    }


def _inspect_addin_status(app: Any, clsid: str, label: str) -> dict[str, Any]:
    """Read-only probe of whether an Inventor Add-in (e.g. Dynamic Simulation) is installed/activated."""
    addins = getattr(app, "ApplicationAddIns", None)
    if addins is None:
        return {"name": label, "clsid": clsid, "installed": False, "activated": False}
    addin = None
    try:
        addin = addins.ItemById(clsid)
    except Exception:
        addin = None
    if addin is None:
        target = clsid.lower()
        try:
            for _idx, cand in iter_com_collection(addins):
                if str(getattr(cand, "ClassIdString", "") or "").strip().lower() == target:
                    addin = cand
                    break
        except Exception:
            addin = None
    if addin is None:
        return {"name": label, "clsid": clsid, "installed": False, "activated": False}
    return {
        "name": str(getattr(addin, "DisplayName", label) or label),
        "clsid": clsid,
        "installed": True,
        "activated": bool(getattr(addin, "Activated", False)),
    }


def _describe_constraint_limits(constraint: Any, unit_kind: str) -> dict[str, Any] | None:
    """Read ConstraintLimits (Minimum/Maximum/RestingPosition) converting internal units -> mm/deg."""
    limits = getattr(constraint, "ConstraintLimits", None)
    if limits is None:
        return None
    min_enabled = bool(getattr(limits, "MinimumEnabled", False))
    max_enabled = bool(getattr(limits, "MaximumEnabled", False))
    resting_enabled = bool(getattr(limits, "RestingPositionEnabled", False))

    def _read_limit_val(attr: str) -> float | None:
        param = getattr(limits, attr, None)
        if param is None:
            return None
        raw = getattr(param, "Value", param)
        try:
            return _round(_internal_to_external(float(raw), unit_kind), 6)
        except (TypeError, ValueError):
            return None

    return {
        "minimum_enabled": min_enabled,
        "minimum_value": _read_limit_val("Minimum") if min_enabled else None,
        "maximum_enabled": max_enabled,
        "maximum_value": _read_limit_val("Maximum") if max_enabled else None,
        "resting_position_enabled": resting_enabled,
        "units": unit_kind,
    }


def _describe_drive_settings(constraint: Any) -> dict[str, Any] | None:
    """Read DriveSettings / DriveConstraintSettings metadata from an AssemblyConstraint."""
    ds = getattr(constraint, "DriveSettings", None)
    if ds is None:
        ds = getattr(constraint, "DriveConstraintSettings", None)
    if ds is None:
        return None

    info: dict[str, Any] = {
        "is_initialized": bool(getattr(ds, "IsInitialized", False)),
    }
    for attr, out_key in (
        ("StartValue", "start_value_expr"),
        ("EndValue", "end_value_expr"),
        ("CollisionDetection", "collision_detection"),
        ("DriveAdaptivity", "drive_adaptivity"),
        ("FrameRate", "frame_rate"),
        ("RepetitionCount", "repetition_count"),
        ("PauseDelay", "pause_delay_s"),
    ):
        try:
            val = getattr(ds, attr, None)
            if val is not None:
                info[out_key] = val
        except Exception:
            pass
    try:
        dt = getattr(ds, "DriveType", None)
        if dt is not None:
            info["drive_type"] = drive_type_name(int(dt))
            info["drive_type_code"] = int(dt)
    except Exception:
        pass
    return info


def _constraint_driving_param(constraint: Any) -> tuple[Any | None, str, str, int]:
    """Return ``(parameter_obj, param_attr, unit_kind, drive_type_code)`` for a constraint."""
    obj_type = int(getattr(constraint, "Type", 0) or 0)
    spec = _DRIVABLE_CONSTRAINT_SPECS.get(obj_type)
    if spec is not None:
        attr, unit_kind, drive_code = spec
        param = getattr(constraint, attr, None)
        if param is not None:
            return param, attr, unit_kind, drive_code

    # Duck-typed fallback for mocks or custom constraints without ObjectTypeEnum.Type
    for attr, unit_kind, drive_code in (
        ("Angle", "deg", int(DriveTypeEnum.kDriveAngleType)),
        ("Distance", "mm", int(DriveTypeEnum.kDriveOffsetType)),
        ("Offset", "mm", int(DriveTypeEnum.kDriveOffsetType)),
    ):
        param = getattr(constraint, attr, None)
        if param is not None:
            return param, attr, unit_kind, drive_code
    return None, "", "mm", int(DriveTypeEnum.kDriveOffsetType)


def _step_values(
    start_value: float,
    end_value: float,
    *,
    step_size: float | None = None,
    step_count: int | None = None,
) -> list[float]:
    """Generate a deterministic, inclusive, bounded sequence of sweep values from start to end."""
    start = _require_finite("start_value", start_value)
    end = _require_finite("end_value", end_value)
    span = end - start

    if step_size is not None and step_count is not None:
        raise ValueError("Provide either step_size or step_count, not both.")

    if abs(span) < 1e-12:
        return [start]

    if step_count is not None:
        if isinstance(step_count, bool) or not isinstance(step_count, int) or step_count < 1:
            raise ValueError("step_count must be an integer >= 1.")
        if step_count + 1 > MAX_MOTION_STEPS:
            raise ValueError(f"Requested {step_count + 1} steps exceeds safety limit MAX_MOTION_STEPS={MAX_MOTION_STEPS}.")
        return [start + span * (i / step_count) for i in range(step_count + 1)]

    if step_size is not None:
        step = _require_finite("step_size", step_size)
        if step <= 0.0:
            raise ValueError("step_size must be a positive finite number.")
        direction = 1.0 if span >= 0.0 else -1.0
        n_full = int(math.floor(abs(span) / step + 1e-9))
        if n_full + 2 > MAX_MOTION_STEPS:
            raise ValueError(
                f"Step sequence ({n_full + 1} steps) exceeds safety limit MAX_MOTION_STEPS={MAX_MOTION_STEPS}; "
                "increase step_size or specify step_count."
            )
        values = [start + direction * step * i for i in range(n_full + 1)]
        if abs(values[-1] - end) > 1e-9:
            values.append(end)
        else:
            values[-1] = end
        return values

    # Default to 10 intervals (11 samples)
    default_n = 10
    return [start + span * (i / default_n) for i in range(default_n + 1)]


# ---------------------------------------------------------------------------
# 1. Inspect Drivable Constraints & Motion Readiness
# ---------------------------------------------------------------------------


def inspect_motion_constraints(
    app: Any,
    asm_doc: Any = None,
) -> dict[str, Any]:
    """Inspect all drivable assembly constraints, limits, DriveSettings, PositionalReps & Simulation status.

    Mirrors ``sw_motion.collect_motion_study_summary`` natively for Autodesk Inventor 2021-2027.
    """
    doc = _require_assembly_document(app, asm_doc)
    comp_def = doc.ComponentDefinition
    constraints_col = getattr(comp_def, "Constraints", None)

    constraints_list: list[dict[str, Any]] = []
    drivable_names: list[str] = []

    if constraints_col is not None:
        for idx, con in iter_com_collection(constraints_col):
            name = str(getattr(con, "Name", f"Constraint:{idx}") or f"Constraint:{idx}")
            obj_type = int(getattr(con, "Type", 0) or 0)
            kind = constraint_object_type_name(obj_type) if obj_type else "unknown"
            suppressed = bool(getattr(con, "Suppressed", False))
            health_code = int(getattr(con, "HealthStatus", int(HealthStatusEnum.kUpToDateHealth)) or 0)
            occ1 = getattr(con, "OccurrenceOne", None)
            occ2 = getattr(con, "OccurrenceTwo", None)

            param, param_attr, unit_kind, _drive_code = _constraint_driving_param(con)
            drivable = (param is not None) and (not suppressed)
            current_val_ext: float | None = None
            param_name = ""
            param_expr = ""
            if param is not None:
                param_name = str(getattr(param, "Name", "") or "")
                param_expr = str(getattr(param, "Expression", "") or "")
                try:
                    current_val_ext = _round(_internal_to_external(float(param.Value), unit_kind), 6)
                except Exception:
                    current_val_ext = None

            if drivable:
                drivable_names.append(name)

            constraints_list.append(
                {
                    "index": idx,
                    "name": name,
                    "constraint_type": kind,
                    "drivable": drivable,
                    "suppressed": suppressed,
                    "health_status": health_status_name(health_code),
                    "healthy": health_code not in _UNHEALTHY_HEALTH_CODES,
                    "occurrence_one": str(getattr(occ1, "Name", "") or "") if occ1 is not None else None,
                    "occurrence_two": str(getattr(occ2, "Name", "") or "") if occ2 is not None else None,
                    "parameter_attribute": param_attr or None,
                    "parameter_name": param_name or None,
                    "parameter_expression": param_expr or None,
                    "current_value": current_val_ext,
                    "units": unit_kind if param is not None else None,
                    "limits": _describe_constraint_limits(con, unit_kind) if param is not None else None,
                    "drive_settings": _describe_drive_settings(con),
                }
            )

    # Inspect PositionalRepresentations
    pos_reps: list[dict[str, Any]] = []
    active_pos_rep: str | None = None
    rep_mgr = getattr(comp_def, "RepresentationsManager", None)
    if rep_mgr is not None:
        act = getattr(rep_mgr, "ActivePositionalRepresentation", None)
        if act is not None:
            active_pos_rep = str(getattr(act, "Name", "") or "")
        reps = getattr(rep_mgr, "PositionalRepresentations", None)
        if reps is not None:
            for r_idx, rep in iter_com_collection(reps):
                pos_reps.append(
                    {
                        "index": r_idx,
                        "name": str(getattr(rep, "Name", f"PosRep:{r_idx}") or f"PosRep:{r_idx}"),
                    }
                )

    # Inspect Dynamic Simulation & Inventor Studio availability (honest reporting, zero fabrication)
    dyn_sim_addin = _inspect_addin_status(app, DYNAMIC_SIMULATION_ADDIN_CLSID, "Simulation: Dynamic Simulation")
    studio_addin = _inspect_addin_status(app, INVENTOR_STUDIO_ADDIN_CLSID, "Inventor Studio")
    dyn_sim_count = 0
    dyn_sims_summary: list[dict[str, Any]] = []
    sim_mgr = getattr(comp_def, "SimulationManager", None)
    if sim_mgr is not None:
        dyn_sims = getattr(sim_mgr, "DynamicSimulations", None)
        if dyn_sims is not None:
            try:
                for s_idx, sim in iter_com_collection(dyn_sims):
                    dyn_sim_count += 1
                    dyn_sims_summary.append(
                        {
                            "index": s_idx,
                            "simulation_length_s": _round(getattr(sim, "SimulationLength", None), 6),
                            "time_steps": int(getattr(sim, "NumberOfTimeSteps", 0) or 0),
                            "last_computed_step": int(getattr(sim, "LastComputedTimeStep", 0) or 0),
                            "is_in_simulation_mode": bool(getattr(sim, "IsInSimulationMode", False)),
                        }
                    )
            except Exception:
                pass

    return {
        "ok": True,
        "document": str(getattr(doc, "DisplayName", "") or ""),
        "full_file_name": str(getattr(doc, "FullFileName", "") or ""),
        "total_constraints": len(constraints_list),
        "drivable_constraint_count": len(drivable_names),
        "drivable_constraints": drivable_names,
        "constraints": constraints_list,
        "positional_representations": {
            "active": active_pos_rep,
            "count": len(pos_reps),
            "items": pos_reps,
        },
        "dynamic_simulation": {
            "addin": dyn_sim_addin,
            "inventor_studio_addin": studio_addin,
            "simulation_count": dyn_sim_count,
            "simulations": dyn_sims_summary,
            "headless_physics_supported": False,
            "limitation_notice": DYNAMIC_SIMULATION_LIMITATION_NOTICE,
        },
    }


# ---------------------------------------------------------------------------
# 2. Target Lookup & DriveConstraintSettings Synchronization
# ---------------------------------------------------------------------------


def _find_constraint_by_name(comp_def: Any, constraint_name: str) -> Any:
    """Locate an AssemblyConstraint by exact or case-insensitive name (1-based iteration)."""
    constraints_col = getattr(comp_def, "Constraints", None)
    if constraints_col is None:
        raise RuntimeError("AssemblyComponentDefinition does not expose Constraints.")
    wanted = str(constraint_name or "").strip()
    if not wanted:
        raise ValueError("constraint_name must not be empty.")
    wanted_low = wanted.lower()
    fallback = None
    for _idx, con in iter_com_collection(constraints_col):
        cname = str(getattr(con, "Name", "") or "")
        if cname == wanted:
            return con
        if cname.lower() == wanted_low and fallback is None:
            fallback = con
    if fallback is not None:
        return fallback
    raise ValueError(f"Assembly constraint '{wanted}' not found.")


def _find_angular_constraint_between_occurrences(
    comp_def: Any,
    shaft_keyword: str,
    rotor_keyword: str,
) -> Any:
    """Find a drivable Angle constraint linking two components (parity with sw_motion rotary motor)."""
    constraints_col = getattr(comp_def, "Constraints", None)
    if constraints_col is None:
        raise RuntimeError("AssemblyComponentDefinition does not expose Constraints.")
    k1 = str(shaft_keyword or "").strip().lower()
    k2 = str(rotor_keyword or "").strip().lower()
    for _idx, con in iter_com_collection(constraints_col):
        if bool(getattr(con, "Suppressed", False)):
            continue
        param, _attr, unit_kind, _code = _constraint_driving_param(con)
        if param is None or unit_kind != "deg":
            continue
        n1 = str(getattr(getattr(con, "OccurrenceOne", None), "Name", "") or "").lower()
        n2 = str(getattr(getattr(con, "OccurrenceTwo", None), "Name", "") or "").lower()
        if (k1 in n1 and k2 in n2) or (k1 in n2 and k2 in n1):
            return con
    raise ValueError(
        f"No unsuppressed drivable Angle constraint found connecting '{shaft_keyword}' and '{rotor_keyword}'. "
        "Add an Angle constraint via inv_add_constraint or specify constraint_name / parameter_name explicitly."
    )


def _find_parameter_by_name(comp_def: Any, parameter_name: str) -> tuple[Any, str]:
    """Locate an assembly Parameter (UserParameters / ModelParameters) and infer 'mm' or 'deg'."""
    params = getattr(comp_def, "Parameters", None)
    if params is None:
        raise RuntimeError("AssemblyComponentDefinition does not expose Parameters.")
    wanted = str(parameter_name or "").strip()
    if not wanted:
        raise ValueError("parameter_name must not be empty.")
    wanted_low = wanted.lower()

    target_param = None
    for _idx, p in iter_com_collection(params):
        pname = str(getattr(p, "Name", "") or "")
        if pname == wanted or pname.lower() == wanted_low:
            target_param = p
            break
    if target_param is None:
        raise ValueError(f"Assembly parameter '{wanted}' not found.")

    units_str = str(getattr(target_param, "Units", "mm") or "mm").strip().lower()
    unit_kind = "deg" if any(tok in units_str for tok in ("deg", "rad")) else "mm"
    return target_param, unit_kind


def configure_drive_constraint_settings(
    app: Any,
    constraint: Any,
    *,
    start_value: float,
    end_value: float,
    step_size: float | None = None,
    step_count: int | None = None,
    unit_kind: str = "mm",
    collision_detection: bool = False,
    drive_adaptivity: bool = False,
    doc: Any = None,
) -> dict[str, Any]:
    """Synchronize native ``AssemblyConstraint.DriveSettings`` expressions inside a transaction."""
    ds = getattr(constraint, "DriveSettings", None) or getattr(constraint, "DriveConstraintSettings", None)
    if ds is None:
        return {"updated": False, "reason": "Constraint does not expose DriveSettings."}

    unit_suffix = "deg" if unit_kind == "deg" else "mm"
    start_expr = f"{float(start_value):g} {unit_suffix}"
    end_expr = f"{float(end_value):g} {unit_suffix}"
    target_doc = doc or getattr(app, "ActiveDocument", None)

    def _apply() -> None:
        ds.StartValue = start_expr
        ds.EndValue = end_expr
        if step_size is not None and callable(getattr(ds, "SetIncrement", None)):
            ds.SetIncrement(int(IncrementTypeEnum.kAmountOfValueIncrement), f"{float(step_size):g} {unit_suffix}")
        elif step_count is not None and callable(getattr(ds, "SetIncrement", None)):
            ds.SetIncrement(int(IncrementTypeEnum.kNumberOfStepsIncrement), str(int(step_count)))
        try:
            ds.CollisionDetection = bool(collision_detection)
        except Exception:
            pass
        try:
            ds.DriveAdaptivity = bool(drive_adaptivity)
        except Exception:
            pass

    if target_doc is not None:
        with silent_operation(app), inventor_transaction(app, target_doc, "Configure DriveConstraintSettings"):
            _apply()
    else:
        _apply()

    return {
        "updated": True,
        "start_value_expr": start_expr,
        "end_value_expr": end_expr,
        "collision_detection": bool(collision_detection),
    }


# ---------------------------------------------------------------------------
# 3. Deterministic Stepped Kinematic Motion Sweep Engine
# ---------------------------------------------------------------------------


def _export_motion_trace_json(
    payload: dict[str, Any],
    output_path: str | Path,
    *,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    resolved = ensure_inside_cad_workspace(
        Path(os.path.expandvars(str(output_path))).expanduser(),
        workspace_root=workspace_root,
    )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "ok": True,
        "format": "json",
        "output_path": str(resolved),
        "size_bytes": resolved.stat().st_size,
        "sha256": _sha256_file(resolved),
    }


def _export_motion_trace_csv(
    steps: list[dict[str, Any]],
    units: str,
    output_path: str | Path,
    *,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    resolved = ensure_inside_cad_workspace(
        Path(os.path.expandvars(str(output_path))).expanduser(),
        workspace_root=workspace_root,
    )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "step_index",
        "time_s",
        "drive_value",
        "units",
        "occurrence",
        "x_mm",
        "y_mm",
        "z_mm",
        "rx_deg",
        "ry_deg",
        "rz_deg",
        "interference_count",
        "total_interference_volume_mm3",
    ]
    rows_written = 0
    with resolved.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for step in steps:
            icount = step.get("interference_count")
            ivol = step.get("total_interference_volume_mm3")
            occs = step.get("occurrences") or []
            if not occs:
                writer.writerow(
                    {
                        "step_index": step["step_index"],
                        "time_s": step.get("time_s"),
                        "drive_value": step["drive_value"],
                        "units": units,
                        "occurrence": "",
                        "x_mm": "",
                        "y_mm": "",
                        "z_mm": "",
                        "rx_deg": "",
                        "ry_deg": "",
                        "rz_deg": "",
                        "interference_count": icount if icount is not None else "",
                        "total_interference_volume_mm3": ivol if ivol is not None else "",
                    }
                )
                rows_written += 1
            else:
                for occ in occs:
                    pos = occ.get("position_mm") or [None, None, None]
                    eul = occ.get("euler_xyz_deg") or [None, None, None]
                    writer.writerow(
                        {
                            "step_index": step["step_index"],
                            "time_s": step.get("time_s"),
                            "drive_value": step["drive_value"],
                            "units": units,
                            "occurrence": occ.get("name", ""),
                            "x_mm": pos[0],
                            "y_mm": pos[1],
                            "z_mm": pos[2],
                            "rx_deg": eul[0],
                            "ry_deg": eul[1],
                            "rz_deg": eul[2],
                            "interference_count": icount if icount is not None else "",
                            "total_interference_volume_mm3": ivol if ivol is not None else "",
                        }
                    )
                    rows_written += 1

    return {
        "ok": True,
        "format": "csv",
        "output_path": str(resolved),
        "rows_written": rows_written,
        "size_bytes": resolved.stat().st_size,
        "sha256": _sha256_file(resolved),
    }


def run_kinematic_motion_study(
    app: Any,
    *,
    asm_doc: Any = None,
    constraint_name: str | None = None,
    parameter_name: str | None = None,
    shaft_component: str | None = None,
    rotor_component: str | None = None,
    start_value: float | None = None,
    end_value: float | None = None,
    step_size: float | None = None,
    step_count: int | None = None,
    units: str = "auto",
    rpm: float | None = None,
    duration_seconds: float | None = None,
    reverse: bool = False,
    tracked_occurrences: Sequence[str] | None = None,
    check_interference: bool = False,
    stop_on_interference: bool = False,
    update_drive_settings: bool = False,
    restore_initial: bool = True,
    capture_keyframes: bool = False,
    keyframe_dir: str | Path | None = None,
    keyframe_every: int = 1,
    view_orientation: str = "iso_top_right",
    image_width: int = 1280,
    image_height: int = 960,
    export_trace_json: str | Path | None = None,
    export_trace_csv: str | Path | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Execute a deterministic stepped kinematic motion study on an Inventor AssemblyDocument (.iam).

    Drives the target constraint or parameter across ``[start_value, end_value]`` (converting
    ``mm -> cm`` for linear and ``deg -> rad`` for angular), runs ``Update2(True)`` per step,
    records occurrence 4x4 transforms (``position_mm``, ``euler_xyz_deg``), optionally checks
    interference via ``AnalyzeInterference``, optionally captures keyframe PNGs and exports
    JSON/CSV traces inside ``CAD-Workspace\\Inventor``, and guarantees initial state restoration
    in ``finally`` when ``restore_initial=True``.
    """
    doc = _require_assembly_document(app, asm_doc)
    comp_def = doc.ComponentDefinition
    ws_root = Path(workspace_root).expanduser().resolve() if workspace_root is not None else get_cad_workspace_root()

    # Validate output paths inside workspace BEFORE mutating Inventor state
    resolved_kf_dir: Path | None = None
    if capture_keyframes:
        if keyframe_dir is None:
            raise ValueError("keyframe_dir (inside CAD-Workspace\\Inventor) is required when capture_keyframes=True.")
        resolved_kf_dir = ensure_inside_cad_workspace(
            Path(os.path.expandvars(str(keyframe_dir))).expanduser(),
            workspace_root=ws_root,
        )
        if not isinstance(keyframe_every, int) or keyframe_every < 1:
            raise ValueError("keyframe_every must be an integer >= 1.")

    if export_trace_json is not None:
        ensure_inside_cad_workspace(Path(os.path.expandvars(str(export_trace_json))).expanduser(), workspace_root=ws_root)
    if export_trace_csv is not None:
        ensure_inside_cad_workspace(Path(os.path.expandvars(str(export_trace_csv))).expanduser(), workspace_root=ws_root)

    # 1. Resolve target driving parameter (constraint, rotary component pair, or named parameter)
    target_constraint = None
    target_kind = "constraint"
    target_label = ""
    if constraint_name:
        target_constraint = _find_constraint_by_name(comp_def, constraint_name)
        if bool(getattr(target_constraint, "Suppressed", False)):
            raise ValueError(f"Constraint '{constraint_name}' is suppressed and cannot be driven.")
        param, _attr, inferred_units, _drive_code = _constraint_driving_param(target_constraint)
        if param is None:
            raise ValueError(f"Constraint '{constraint_name}' has no drivable Offset, Distance, or Angle parameter.")
        target_label = str(getattr(target_constraint, "Name", constraint_name) or constraint_name)
    elif shaft_component and rotor_component:
        target_constraint = _find_angular_constraint_between_occurrences(comp_def, shaft_component, rotor_component)
        param, _attr, inferred_units, _drive_code = _constraint_driving_param(target_constraint)
        target_label = str(getattr(target_constraint, "Name", "") or "")
    elif parameter_name:
        target_kind = "parameter"
        param, inferred_units = _find_parameter_by_name(comp_def, parameter_name)
        target_label = str(getattr(param, "Name", parameter_name) or parameter_name)
    else:
        raise ValueError(
            "Provide constraint_name, parameter_name, or (shaft_component + rotor_component) to drive."
        )

    unit_token = str(units or "auto").strip().lower()
    if unit_token == "auto":
        unit_kind = inferred_units
    elif unit_token in {"mm", "deg"}:
        unit_kind = unit_token
    else:
        raise ValueError("units must be 'auto', 'mm', or 'deg'.")

    initial_internal = float(param.Value)
    initial_external = _internal_to_external(initial_internal, unit_kind)

    # Support rotary motor parity (rpm + duration_seconds -> angular sweep in deg)
    resolved_start = initial_external if start_value is None else _require_finite("start_value", start_value)
    if end_value is not None:
        resolved_end = _require_finite("end_value", end_value)
    elif rpm is not None and duration_seconds is not None:
        rpm_val = _require_finite("rpm", rpm)
        dur_val = _require_finite("duration_seconds", duration_seconds)
        if dur_val <= 0.0:
            raise ValueError("duration_seconds must be positive (> 0).")
        if unit_kind != "deg":
            raise ValueError("rpm + duration_seconds sweep requires an angular ('deg') constraint or parameter.")
        # 1 RPM = 360 deg / 60 s = 6.0 deg/s
        sign = -1.0 if reverse else 1.0
        resolved_end = resolved_start + sign * rpm_val * 6.0 * dur_val
    else:
        raise ValueError("Provide end_value (or rpm + duration_seconds for rotary sweeps).")

    if reverse and end_value is not None and rpm is None:
        resolved_start, resolved_end = resolved_end, resolved_start

    values_ext = _step_values(
        resolved_start,
        resolved_end,
        step_size=step_size,
        step_count=step_count,
    )
    total_steps = len(values_ext)

    # Optional native DriveSettings sync on the driven constraint
    drive_settings_sync = None
    if update_drive_settings and target_constraint is not None:
        drive_settings_sync = configure_drive_constraint_settings(
            app,
            target_constraint,
            start_value=resolved_start,
            end_value=resolved_end,
            step_size=step_size,
            step_count=step_count,
            unit_kind=unit_kind,
            collision_detection=check_interference,
            doc=doc,
        )

    # Resolve tracked occurrences filter
    tracked_set = {str(n).strip().lower() for n in tracked_occurrences} if tracked_occurrences else None

    def _collect_tracked_occurrences() -> list[dict[str, Any]]:
        occs_col = getattr(comp_def, "Occurrences", None)
        if occs_col is None:
            return []
        collected: list[dict[str, Any]] = []
        for _idx, occ in iter_com_collection(occs_col):
            oname = str(getattr(occ, "Name", "") or "")
            if tracked_set is not None and oname.lower() not in tracked_set:
                continue
            if tracked_set is None and bool(getattr(occ, "Suppressed", False)):
                continue
            collected.append(_extract_occurrence_transform(occ))
        return collected

    steps_log: list[dict[str, Any]] = []
    collision_steps: list[dict[str, Any]] = []
    keyframes_captured: list[dict[str, Any]] = []
    rebuild_failures = 0
    stopped_early_reason: str | None = None
    restored_ok: bool | None = None
    restored_value_ext: float | None = None
    restore_error: str | None = None

    with silent_operation(app):
        try:
            for idx, ext_val in enumerate(values_ext):
                # Explicit unit conversion: external mm -> cm OR external deg -> rad
                internal_val = _external_to_internal(ext_val, unit_kind)
                param.Value = internal_val
                update_ok = bool(doc.Update2(True))
                if not update_ok:
                    rebuild_failures += 1

                # Compute optional elapsed time_s for rotary/duration studies
                time_s: float | None = None
                if duration_seconds is not None and total_steps > 1:
                    time_s = _round(float(duration_seconds) * (idx / (total_steps - 1)), 6)
                elif duration_seconds is not None:
                    time_s = 0.0

                occ_states = _collect_tracked_occurrences()
                step_entry: dict[str, Any] = {
                    "step_index": idx,
                    "time_s": time_s,
                    "drive_value": _round(ext_val, 6),
                    "internal_value": _round(internal_val, 8),
                    "units": unit_kind,
                    "update_ok": update_ok,
                    "occurrences": occ_states,
                }

                if check_interference:
                    inter = inspect_interference(doc, app=app)
                    raw_items = list(inter.get("items") or inter.get("interferences") or [])
                    icount = int(inter.get("interference_count") or len(raw_items))
                    pairs: list[dict[str, Any]] = []
                    total_vol_mm3 = 0.0
                    for item in raw_items:
                        comps = item.get("components") or []
                        occ1_name = (
                            item.get("occurrence_one")
                            or (comps[0].get("name") if len(comps) >= 1 and isinstance(comps[0], dict) else None)
                        )
                        occ2_name = (
                            item.get("occurrence_two")
                            or (comps[1].get("name") if len(comps) >= 2 and isinstance(comps[1], dict) else None)
                        )
                        vol = item.get("volume_mm3")
                        if isinstance(vol, (int, float)) and math.isfinite(vol):
                            total_vol_mm3 += float(vol)
                        pairs.append(
                            {
                                "occurrence_one": occ1_name,
                                "occurrence_two": occ2_name,
                                "volume_mm3": vol,
                                "centroid_mm": item.get("centroid_mm"),
                            }
                        )
                    ivol = _round(total_vol_mm3, 6) or 0.0
                    step_entry["interference_count"] = icount
                    step_entry["total_interference_volume_mm3"] = ivol
                    step_entry["interferences"] = pairs
                    step_entry["manual_review_required"] = True
                    if icount > 0:
                        collision_steps.append(
                            {
                                "step_index": idx,
                                "drive_value": _round(ext_val, 6),
                                "interference_count": icount,
                                "total_interference_volume_mm3": ivol,
                                "pairs": pairs,
                            }
                        )

                if capture_keyframes and resolved_kf_dir is not None and (idx % keyframe_every == 0 or idx == total_steps - 1):
                    resolved_kf_dir.mkdir(parents=True, exist_ok=True)
                    kf_path = resolved_kf_dir / f"step_{idx:04d}.png"
                    cap = capture_view_png(
                        app,
                        kf_path,
                        orientation=view_orientation,
                        width=image_width,
                        height=image_height,
                        workspace_root=ws_root,
                    )
                    kf_entry = {
                        "step_index": idx,
                        "drive_value": _round(ext_val, 6),
                        "path": cap.get("output_path", str(kf_path)),
                        "ok": bool(cap.get("ok", False)),
                    }
                    step_entry["keyframe_path"] = kf_entry["path"]
                    keyframes_captured.append(kf_entry)

                steps_log.append(step_entry)

                if stop_on_interference and step_entry.get("interference_count", 0) > 0:
                    stopped_early_reason = f"Stopped early at step {idx} (value={ext_val:g} {unit_kind}) due to detected interference."
                    break
        finally:
            if restore_initial:
                try:
                    param.Value = initial_internal
                    doc.Update2(True)
                    restored_value_ext = _round(_internal_to_external(float(param.Value), unit_kind), 6)
                    restored_ok = math.isclose(float(param.Value), initial_internal, rel_tol=1e-6, abs_tol=1e-6)
                except Exception as exc:
                    restored_ok = False
                    restore_error = str(exc)

    completed_all = len(steps_log) == total_steps
    status = "ok"
    if rebuild_failures > 0 or (restore_initial and restored_ok is False):
        status = "fail"
    elif collision_steps:
        status = "collision_detected"

    result: dict[str, Any] = {
        "ok": status in {"ok", "collision_detected"},
        "status": status,
        "study_mode": "kinematic_constraint_sweep",
        "document": str(getattr(doc, "DisplayName", "") or ""),
        "target_kind": target_kind,
        "target_name": target_label,
        "parameter_name": str(getattr(param, "Name", "") or target_label),
        "units": unit_kind,
        "initial_value": _round(initial_external, 6),
        "start_value": _round(resolved_start, 6),
        "end_value": _round(resolved_end, 6),
        "rpm": _round(rpm, 6) if rpm is not None else None,
        "duration_seconds": _round(duration_seconds, 6) if duration_seconds is not None else None,
        "planned_steps": total_steps,
        "executed_steps": len(steps_log),
        "completed_all_steps": completed_all,
        "stopped_early_reason": stopped_early_reason,
        "rebuild_failures": rebuild_failures,
        "check_interference": bool(check_interference),
        "collision_step_count": len(collision_steps),
        "collision_steps": collision_steps,
        "manual_review_required": True,
        "restore_initial": bool(restore_initial),
        "restored_ok": restored_ok,
        "restored_value": restored_value_ext,
        "restore_error": restore_error,
        "drive_settings_sync": drive_settings_sync,
        "keyframes": keyframes_captured,
        "steps": steps_log,
        "limitations": [DYNAMIC_SIMULATION_LIMITATION_NOTICE],
    }

    exports: dict[str, Any] = {}
    if export_trace_json is not None:
        exports["json"] = _export_motion_trace_json(result, export_trace_json, workspace_root=ws_root)
    if export_trace_csv is not None:
        exports["csv"] = _export_motion_trace_csv(steps_log, unit_kind, export_trace_csv, workspace_root=ws_root)
    if exports:
        result["exports"] = exports

    return result


# ---------------------------------------------------------------------------
# 4. Motion Study Delivery Validation (sw_motion.validate_motion_studies Parity)
# ---------------------------------------------------------------------------


def validate_motion_study_summary(
    study_or_inspection: Mapping[str, Any],
    *,
    target_name: str | None = None,
    minimum_steps: int = 2,
    require_zero_interference: bool = False,
    require_restored: bool = True,
) -> dict[str, Any]:
    """Validate either a completed kinematic sweep result or an assembly constraint inspection summary.

    Mirrors ``sw_motion.validate_motion_study_summary`` with fail-closed checks and explicit
    Inventor 2021 Dynamic Simulation disclosures.
    """
    checks: list[dict[str, Any]] = []
    issues: list[str] = []

    def _add(check_id: str, passed: bool, fail_msg: str, ok_msg: str) -> None:
        checks.append(
            {
                "id": check_id,
                "passed": bool(passed),
                "message": ok_msg if passed else fail_msg,
            }
        )
        if not passed:
            issues.append(fail_msg)

    is_sweep_result = "executed_steps" in study_or_inspection and "steps" in study_or_inspection

    if is_sweep_result:
        actual_target = str(study_or_inspection.get("target_name") or "")
        if target_name is not None:
            _add(
                "target-match",
                actual_target.lower() == target_name.strip().lower(),
                f"Driven target '{actual_target}' does not match required '{target_name}'.",
                f"Driven target '{actual_target}' matches requirement.",
            )
        executed = int(study_or_inspection.get("executed_steps") or 0)
        _add(
            "minimum-steps",
            executed >= int(minimum_steps),
            f"Executed {executed} motion step(s), fewer than required minimum {minimum_steps}.",
            f"Executed {executed} motion step(s) (meets minimum {minimum_steps}).",
        )
        rebuild_failures = int(study_or_inspection.get("rebuild_failures") or 0)
        _add(
            "rebuild-health",
            rebuild_failures == 0,
            f"Detected {rebuild_failures} assembly Update2(True) rebuild failure(s) during sweep.",
            "All motion sweep steps updated cleanly with zero rebuild failures.",
        )
        if require_zero_interference:
            checked = bool(study_or_inspection.get("check_interference"))
            c_count = int(study_or_inspection.get("collision_step_count") or 0)
            _add(
                "interference-checked",
                checked,
                "Interference checking was not enabled during this sweep; cannot certify zero collisions.",
                "Per-step AnalyzeInterference checking was enabled.",
            )
            _add(
                "zero-interference",
                checked and c_count == 0,
                f"Interference detected on {c_count} motion step(s).",
                "Zero interference detected across all evaluated steps (manual engineering review still required).",
            )
        if require_restored:
            restored_ok = study_or_inspection.get("restored_ok") is True
            _add(
                "initial-state-restored",
                restored_ok,
                "Assembly driving parameter was not confirmed restored to its initial state.",
                "Initial driving parameter state was restored and verified.",
            )
    else:
        drivable = list(study_or_inspection.get("drivable_constraints") or [])
        _add(
            "drivable-constraints-present",
            len(drivable) > 0,
            "No unsuppressed drivable assembly constraints (Mate/Flush/Angle/Insert/Tangent) found.",
            f"Found {len(drivable)} drivable assembly constraint(s).",
        )
        if target_name is not None:
            matched = any(name.lower() == target_name.strip().lower() for name in drivable)
            _add(
                "target-constraint-drivable",
                matched,
                f"Requested target constraint '{target_name}' is missing, suppressed, or non-drivable.",
                f"Target constraint '{target_name}' is present and drivable.",
            )
        unhealthy = [
            c.get("name")
            for c in (study_or_inspection.get("constraints") or [])
            if c.get("healthy") is False and not c.get("suppressed")
        ]
        _add(
            "constraint-health",
            len(unhealthy) == 0,
            f"Unhealthy assembly constraints detected: {', '.join(str(x) for x in unhealthy)}.",
            "All active assembly constraints are healthy.",
        )

    passed_all = bool(checks) and all(item["passed"] for item in checks)
    return {
        "ok": passed_all,
        "status": "pass" if passed_all else "fail",
        "mode": "sweep_result" if is_sweep_result else "assembly_readiness",
        "checks": checks,
        "issues": issues,
        "manual_review_required": True,
        "limitations": [DYNAMIC_SIMULATION_LIMITATION_NOTICE],
    }


def validate_motion_study(
    app: Any,
    *,
    asm_doc: Any = None,
    study_result: Mapping[str, Any] | None = None,
    target_name: str | None = None,
    minimum_steps: int = 2,
    require_zero_interference: bool = False,
    require_restored: bool = True,
) -> dict[str, Any]:
    """Inspect active assembly motion readiness or validate a completed sweep result against delivery gates."""
    if study_result is not None:
        validation = validate_motion_study_summary(
            study_result,
            target_name=target_name,
            minimum_steps=minimum_steps,
            require_zero_interference=require_zero_interference,
            require_restored=require_restored,
        )
        return {"ok": validation["ok"], "summary": dict(study_result), "validation": validation}

    summary = inspect_motion_constraints(app, asm_doc=asm_doc)
    validation = validate_motion_study_summary(
        summary,
        target_name=target_name,
        minimum_steps=minimum_steps,
        require_zero_interference=require_zero_interference,
        require_restored=require_restored,
    )
    return {"ok": validation["ok"], "summary": summary, "validation": validation}


__all__ = [
    "MAX_MOTION_STEPS",
    "DYNAMIC_SIMULATION_LIMITATION_NOTICE",
    "inspect_motion_constraints",
    "configure_drive_constraint_settings",
    "run_kinematic_motion_study",
    "validate_motion_study_summary",
    "validate_motion_study",
]
