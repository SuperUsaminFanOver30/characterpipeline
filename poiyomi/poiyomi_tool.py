#!/usr/bin/env python3
"""Offline analysis, planning, installation, and guarded Unity batch runner for the
optional Poiyomi Toon hybrid material profile.

Stdlib-only. Never modifies approved configs, source bundles, canonical export
materials, or shared CharacterPipeline projects. Unity execution is restricted to
disposable/export Unity projects and a fixed allowlist of Editor batch methods.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PIPELINE_DIR = HERE.parent
REPO_ROOT = PIPELINE_DIR.parent.parent
PIPELINE_SRC = PIPELINE_DIR / "src"
AVATAR_SETUP_DIR = REPO_ROOT / "tools" / "unity_avatar_setup"
SCHEMA_PATH = AVATAR_SETUP_DIR / "configs" / "avatar_setup.schema.json"
STATIC_VALIDATE_PATH = AVATAR_SETUP_DIR / "scripts" / "static_validate.py"
INSTALL_AVATAR_SETUP_PATH = AVATAR_SETUP_DIR / "scripts" / "install_into_project.py"

POIYOMI_UNITY_DIR = HERE / "Unity"
POIYOMI_CS_SOURCE = POIYOMI_UNITY_DIR / "PoiyomiMaterialConverter.cs"
POIYOMI_EDITOR_DEST = "Assets/PoiyomiProfile/Editor"

MATERIALS_ROOT_REL = "Assets/VRChatMaterials"
PREFABS_ROOT_REL = "Assets/VRChatAvatars"
EXPORTS_ROOT_REL = "Assets/CharacterExports"
REPORTS_REL = "Reports/poiyomi_profile"

MAT_PREFIX = "Cygames/3DLive/Chara/"
MAIN_LEAVES = {"CharaDefault", "CharaDefaultNoOutLine", "CharaDefaultRich"}
MAYU_LEAVES = {"CharaMayu", "CharaMayuRich"}

# Single source of truth for batch steps. run-unity refuses any other executeMethod.
STEP_SPECS: dict[str, dict[str, Any]] = {
    "humanoid": {
        "method": "UnityAvatarSetup.Editor.AvatarSetupAutomation.ConfigureHumanoidBatch",
        "status_key": "overall_status",
        "accepted_statuses": ["PASSED", "ALREADY_CONFIGURED"],
        "allowed_flags": ["--avatarSetupConfig", "--avatarSetupReport"],
    },
    "convert": {
        "method": "PoiyomiProfile.EditorTools.PoiyomiMaterialConverter.ConvertBatch",
        "status_key": "status",
        "accepted_statuses": ["PASSED"],
        "allowed_flags": ["-poiyomiJob"],
    },
    "vrchat": {
        "method": "UnityAvatarSetup.Editor.AvatarSetupAutomation.ConfigureVRChatBatch",
        "status_key": "overall_status",
        "accepted_statuses": ["PASSED", "ALREADY_CONFIGURED"],
        "allowed_flags": ["--avatarSetupConfig", "--avatarSetupReport"],
    },
    "presets": {
        "method": "PoiyomiProfile.EditorTools.PoiyomiPresetApplier.ApplyPresetsBatch",
        "status_key": "status",
        "accepted_statuses": ["PASSED"],
        "allowed_flags": ["-poiyomiPresetJob"],
    },
}

FORBIDDEN_UNITY_FLAGS = {
    "-batchmode", "-quit", "-projectPath", "-executeMethod", "-logFile", "-nographics",
    "-accept-apiupdate", "-cleanedLogFile",
}


class ToolError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Generic helpers

def classify_shader(shader_name: str | None) -> str:
    """Map a source OR canonical ShaderLab name to a Poiyomi profile category."""
    if not shader_name:
        return "unknown"
    s = shader_name.strip()
    if s.startswith(MAT_PREFIX):
        leaf = s[len(MAT_PREFIX):]
        if leaf in MAIN_LEAVES:
            return "main_toon"
        if leaf == "Transparent2Tex":
            return "cheek_overlay"
        if leaf in MAYU_LEAVES:
            return "eyebrow"
        if leaf.startswith("CharaTex"):
            return "special_fx"
        return "unknown"
    if s == "Standard":
        return "builtin_standard"
    if s in ("Unlit/Texture", "Character/Fallback/UnlitTexture"):
        return "other_fallback"
    return "unknown"


def shared_costume_id(cfg: dict) -> str:
    explicit = f"{cfg['character']['slug']}_{cfg['costume']['slug']}".replace("-", "_")
    if not re.fullmatch(r"[a-z0-9_]+", explicit):
        raise ToolError(f"Invalid derived shared_id {explicit!r} (expected [a-z0-9_]+).")
    return explicit


def active_variants_from_source(source: dict) -> list[str]:
    available = list(source.get("variants", {"hq": "HQ"}).keys())
    profile = source.get("variant_profile") or "standard"
    if profile == "hq-only":
        return ["hq"]
    enabled = list(source.get("enabled_variants") or ["hq"])
    ordered = [v for v in ("hq", "base") if v in enabled]
    unknown = sorted(set(ordered) - set(available))
    if unknown:
        raise ToolError(f"enabled_variants references unavailable variants: {unknown}")
    return ordered or ["hq"]


def find_review_markers(value: Any, prefix: str = "$") -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        if "__REQUIRES_HUMAN_REVIEW" in value:
            found.append(prefix)
    elif isinstance(value, dict):
        for k in sorted(value):
            found.extend(find_review_markers(value[k], f"{prefix}.{k}"))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found.extend(find_review_markers(item, f"{prefix}[{i}]"))
    return found


def canonical_json_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def resolve_source_root(sr: str, cfg_path: Path) -> Path:
    p = Path(sr)
    if p.is_absolute():
        return p
    for base in (REPO_ROOT, cfg_path.resolve().parent):
        cand = (base / p).resolve()
        if cand.exists():
            return cand
    return (REPO_ROOT / p).resolve()


def deterministic_guid(label: str) -> str:
    return hashlib.md5(f"poiyomi_profile:v1:{label}".encode("utf-8")).hexdigest()


def load_json_file(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ToolError(f"Failed to read JSON {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ToolError(f"Expected JSON object in {path}.")
    return data


def import_module_from_path(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise ToolError(f"Cannot import module from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def validate_project_target(project: Path, *, for_write: bool) -> Path:
    project = project.resolve()
    if for_write and (not (project / "Assets").is_dir() or not (project / "ProjectSettings").is_dir()):
        raise ToolError(f"Not a Unity project (missing Assets/ or ProjectSettings/): {project}")
    if for_write:
        repo_projects = (REPO_ROOT / "projects").resolve()
        if project == repo_projects or repo_projects in project.parents:
            raise ToolError(
                f"Refusing to mutate repo-managed project {project}. Copy it to a disposable directory outside "
                "the repository's projects/ folder first."
            )
    if (project / "Pipeline" / "shared_project.json").is_file():
        raise ToolError(
            f"Refusing shared CharacterPipeline project (Pipeline/shared_project.json present): {project}. "
            "Use a disposable copy/export project so hash/drift validation stays clean."
        )
    lock = project / "Temp" / "UnityLockfile"
    if lock.exists():
        raise ToolError(
            f"Unity lockfile present (Unity may be running): {lock}. "
            "Close Unity first; never delete the lockfile without confirming Unity is closed."
        )
    return project


# ---------------------------------------------------------------------------
# Analysis

def tier_for_counts(cats: dict[str, int], source_profile: str, review_count: int, source_exists: bool) -> tuple[str, int]:
    base_set = {"main_toon", "cheek_overlay", "eyebrow"}
    present = {k for k, v in cats.items() if v > 0}
    non_base = present - base_set
    if not source_exists:
        return "STALE_SOURCE", 99
    if not non_base and source_profile != "hq-only" and review_count == 0:
        return "T1_pure_base_toon", 1
    if not non_base:
        return "T2_base_toon_variant", 2
    if non_base <= {"special_fx"} and review_count == 0:
        # Distinguish Luminous-only from richer FX sets in the label.
        return "T3_special_fx_hybrid", 3
    return "T4_complex_hybrid", 4


def summarize_material_plan(material_plan: list[dict], active: set[str]) -> dict[str, Any]:
    cats: dict[str, int] = {}
    special_shaders: set[str] = set()
    unknown_names: set[str] = set()
    bound_textures = 0
    active_count = 0
    for m in material_plan:
        if m.get("variant") not in active:
            continue
        active_count += 1
        sn = m.get("shader_name") or ""
        cat = classify_shader(sn)
        cats[cat] = cats.get(cat, 0) + 1
        if cat == "special_fx":
            special_shaders.add(sn.split("/")[-1])
        if cat == "unknown":
            unknown_names.add(sn)
        for tb in m.get("texture_bindings", []) or []:
            if tb.get("texture_name") or tb.get("binding_state") == "resolved":
                bound_textures += 1
    return {
        "active_material_count": active_count,
        "category_counts": dict(sorted(cats.items())),
        "special_shaders": sorted(special_shaders),
        "unknown_shader_names": sorted(unknown_names),
        "bound_texture_slot_references": bound_textures,
    }


def analyze_configs(configs_root: Path | None, config_paths: list[Path] | None) -> dict[str, Any]:
    if config_paths:
        paths = sorted({p.resolve() for p in config_paths}, key=lambda p: p.as_posix())
    else:
        root = configs_root or (REPO_ROOT / "configs")
        paths = sorted(root.glob("*/approved.json"), key=lambda p: p.as_posix())

    entries: list[dict[str, Any]] = []
    load_errors: list[dict[str, str]] = []
    for p in paths:
        try:
            cfg = load_json_file(p)
            sid = shared_costume_id(cfg)
        except Exception as exc:
            load_errors.append({"config_path": str(p), "error": str(exc)})
            continue
        source = cfg.get("source", {})
        sr = source.get("source_root") or ""
        sr_resolved = resolve_source_root(sr, p)
        source_exists = bool(sr) and sr_resolved.is_dir()
        profile = source.get("variant_profile") or "standard"
        try:
            active = active_variants_from_source(source)
        except ToolError:
            active = ["hq"]
        summary = summarize_material_plan(cfg.get("materials", {}).get("material_plan", []), set(active))
        markers = find_review_markers(cfg)
        tier_label, tier_rank = tier_for_counts(
            summary["category_counts"], profile, len(markers), source_exists
        )
        if summary["unknown_shader_names"] and tier_rank < 90:
            tier_label, tier_rank = "T4_complex_hybrid", 4
        rel_cfg = p.relative_to(REPO_ROOT).as_posix() if p.is_relative_to(REPO_ROOT) else str(p)
        rel_src = sr_resolved.relative_to(REPO_ROOT).as_posix() if sr_resolved.is_relative_to(REPO_ROOT) else str(sr_resolved)
        entries.append({
            "shared_id": sid,
            "config_path": rel_cfg,
            "source_root": rel_src,
            "source_root_exists": source_exists,
            "variant_profile": profile,
            "active_variants": active,
            "shader_template_set": cfg.get("materials", {}).get("shader_template_set"),
            "unresolved_review_marker_count": len(markers),
            "pilot_tier": tier_label,
            "pilot_tier_rank": tier_rank,
            **summary,
        })

    # Dedupe to one recommended entry per shared_id (prefer existing source root, then stable shortest path).
    by_id: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        by_id.setdefault(e["shared_id"], []).append(e)
    unique: list[dict[str, Any]] = []
    for sid in sorted(by_id):
        group = sorted(by_id[sid], key=lambda e: (not e["source_root_exists"], len(e["config_path"]), e["config_path"]))
        chosen = dict(group[0])
        chosen["duplicate_config_count"] = len(group)
        chosen["other_config_paths"] = [g["config_path"] for g in group[1:]]
        unique.append(chosen)

    unique.sort(key=lambda e: (e["pilot_tier_rank"], e["shared_id"], e["config_path"]))
    tier_summary: dict[str, int] = {}
    for e in unique:
        tier_summary[e["pilot_tier"]] = tier_summary.get(e["pilot_tier"], 0) + 1

    agg_cats: dict[str, int] = {}
    for e in entries:
        for k, v in e["category_counts"].items():
            agg_cats[k] = agg_cats.get(k, 0) + v

    return {
        "schema_version": 1,
        "kind": "poiyomi_config_analysis",
        "configs_scanned": len(paths),
        "configs_loaded": len(entries),
        "unique_shared_ids": len(unique),
        "stale_source_config_count": sum(1 for e in entries if not e["source_root_exists"]),
        "tier_counts_by_unique_shared_id": dict(sorted(tier_summary.items())),
        "aggregate_active_material_category_counts_including_duplicates": dict(sorted(agg_cats.items())),
        "load_errors": load_errors,
        "candidates_by_tier": unique,
    }


def scan_project_poiyomi_shaders(project: Path) -> dict[str, Any]:
    """Offline read-only scan of .shader + .shader.meta files under Assets/ and Packages/.

    Useful for VPM/ALCOM projects where Poiyomi lives under Packages/com.poiyomi.toon and
    multiple shader versions/variants exist (e.g. 9.3 and 10.0 Toon shaders), so a user can
    pin an exact ShaderLab name and .shader.meta GUID without opening Unity.
    """
    project = Path(project).resolve()
    if not project.is_dir():
        raise ToolError(f"Project directory does not exist: {project}")
    roots = [d for d in (project / "Assets", project / "Packages", project / "Library" / "PackageCache") if d.is_dir()]
    if not roots:
        raise ToolError(f"No Assets/, Packages/ or Library/PackageCache/ under project: {project}")

    candidates: list[dict[str, Any]] = []
    seen: set[Path] = set()
    shader_re = re.compile(r'^\s*Shader\s+"([^"]+)"', re.M)
    guid_re = re.compile(r"^guid:\s*([0-9a-fA-F]{32})\s*$", re.M)
    version_re = re.compile(r"/(\d+\.\d+)/")

    for root in roots:
        for shader_path in sorted(root.rglob("*.shader"), key=lambda p: p.as_posix()):
            rp = shader_path.resolve()
            if rp in seen:
                continue
            seen.add(rp)
            rel = shader_path.relative_to(project).as_posix()
            head = ""
            try:
                with shader_path.open("r", encoding="utf-8", errors="replace") as fh:
                    head = fh.read(65536)
            except Exception:
                continue
            m = shader_re.search(head)
            shader_name = m.group(1).strip() if m else ""
            is_poiyomi = "poiyomi" in rel.lower() or "poiyomi" in shader_name.lower()
            if not is_poiyomi:
                continue
            meta_path = Path(str(shader_path) + ".meta")
            guid = ""
            if meta_path.is_file():
                try:
                    mm = guid_re.search(meta_path.read_text(encoding="utf-8", errors="replace"))
                    if mm:
                        guid = mm.group(1).lower()
                except Exception:
                    pass
            vm = version_re.search("/" + rel)
            leaf = shader_name.rsplit("/", 1)[-1] if shader_name else shader_path.stem
            main_toon = (leaf.strip().lower() == "poiyomi toon" and shader_path.stem.lower() == "poiyomi toon")
            candidates.append({
                "relative_path": rel,
                "shader_name": shader_name,
                "guid": guid,
                "file_stem": shader_path.stem,
                "leaf_name": leaf,
                "version_hint": vm.group(1) if vm else "",
                "is_main_toon_candidate": main_toon,
                "has_meta": bool(guid),
            })

    candidates.sort(key=lambda c: (not c["is_main_toon_candidate"], c["relative_path"]))
    main_toon = [c for c in candidates if c["is_main_toon_candidate"]]
    return {
        "schema_version": 1,
        "kind": "poiyomi_shader_scan",
        "project": str(project),
        "total_poiyomi_shaders": len(candidates),
        "main_toon_candidate_count": len(main_toon),
        "main_toon_candidates": main_toon,
        "all_poiyomi_shaders": candidates,
    }


def analyze_export_project(project: Path) -> dict[str, Any]:
    project = project.resolve()
    export_root = project / EXPORTS_ROOT_REL
    if not export_root.is_dir():
        raise ToolError(f"Export folder missing: {export_root}")

    # Import the pipeline's read-only export validator without writing anything.
    sys.path.insert(0, str(PIPELINE_SRC))
    try:
        from character_pipeline.add import assets as export_assets
        validation = export_assets.validate_exported_project(project)
    finally:
        sys.path.remove(str(PIPELINE_SRC))

    shader_dir = export_root / "_Shared" / "Shaders"
    guid_to_shader: dict[str, str] = {}
    for sh in sorted(shader_dir.glob("*.shader")):
        meta = Path(str(sh) + ".meta")
        if not meta.is_file():
            continue
        m = re.search(r"^guid: ([0-9a-fA-F]+)$", meta.read_text(encoding="utf-8", errors="replace"), re.M)
        sm = re.search(r'Shader\s+"([^"]+)"', sh.read_text(encoding="utf-8", errors="replace"), re.M)
        if m and sm:
            guid_to_shader[m.group(1)] = sm.group(1)

    costumes: list[dict[str, Any]] = []
    for cdir in sorted(export_root.iterdir(), key=lambda p: p.name):
        if not cdir.is_dir() or cdir.name.startswith("_"):
            continue
        variants: list[dict[str, Any]] = []
        mats_root = cdir / "Materials"
        for vdir in sorted(mats_root.iterdir(), key=lambda p: p.name) if mats_root.is_dir() else []:
            if not vdir.is_dir():
                continue
            label = vdir.name
            cats: dict[str, int] = {}
            shader_names: set[str] = set()
            mats = sorted(vdir.glob("*.mat"), key=lambda p: p.name)
            for mp in mats:
                txt = mp.read_text(encoding="utf-8", errors="replace")
                mm = re.search(r"m_Shader:\s*\{([^}]+)\}", txt)
                sname = "unknown"
                if mm:
                    body = mm.group(1)
                    gm = re.search(r"guid:\s*([0-9a-fA-F]+)", body)
                    fm = re.search(r"fileID:\s*(\d+)", body)
                    if gm and gm.group(1) in guid_to_shader:
                        sname = guid_to_shader[gm.group(1)]
                    elif fm and fm.group(1) == "46":
                        sname = "Standard"
                cat = classify_shader(sname)
                cats[cat] = cats.get(cat, 0) + 1
                shader_names.add(sname.split("/")[-1])
            fbx_rel = f"{EXPORTS_ROOT_REL}/{cdir.name}/Models/{cdir.name}_{label}.fbx"
            variants.append({
                "variant_label": label,
                "fbx_path": fbx_rel,
                "fbx_exists": (project / fbx_rel).is_file(),
                "material_count": len(mats),
                "category_counts": dict(sorted(cats.items())),
                "shader_names": sorted(shader_names),
            })
        costumes.append({
            "costume_id": cdir.name,
            "validation_status": (validation.get("costumes") or {}).get(cdir.name, {}).get("status"),
            "variants": variants,
        })

    return {
        "schema_version": 1,
        "kind": "poiyomi_export_project_analysis",
        "project": str(project),
        "export_validation_status": validation.get("status"),
        "shared_issues": validation.get("shared_issues", []),
        "costumes": costumes,
    }


# ---------------------------------------------------------------------------
# Planning and job generation

def default_property_map() -> dict[str, Any]:
    """Conservative defaults. Poiyomi toggle/keyword values are verified in Phase 0."""
    return {
        "property_names": {
            "main_tex": "_MainTex",
            "base_color": "_Color",
            "shadow_color": "_ShadowColor",
            "rim_color": "_RimColor",
            "emission_color": "_EmissionColor",
        },
        "enable_keywords_main": [],
        "disable_keywords_main": [],
        "enable_keywords_cheek": [],
        "disable_keywords_cheek": [],
        "enable_keywords_mayu": [],
        "disable_keywords_mayu": [],
        "fixed_floats_main": [],
        "fixed_floats_cheek": [
            {"name": "_SrcBlend", "value": 5.0},
            {"name": "_DstBlend", "value": 10.0},
            {"name": "_ZWrite", "value": 0.0},
        ],
        "fixed_floats_mayu": [],
        "fixed_colors_main": [],
        "fixed_colors_cheek": [],
        "fixed_colors_mayu": [],
    }


def merge_property_map(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = json.loads(json.dumps(base))
    for k, v in override.items():
        if k == "property_names" and isinstance(v, dict):
            merged = dict(out["property_names"])
            for pk, pv in v.items():
                if not isinstance(pv, str):
                    raise ToolError(f"property_names.{pk} must be a string.")
                merged[pk] = pv
            out["property_names"] = merged
        elif k in out:
            out[k] = v
        else:
            raise ToolError(f"Unknown property-map key: {k}")
    return out


PRESET_CATEGORIES = {"", "any", "all", "main", "cheek", "mayu"}


def _normalize_preset_color(value: Any, where: str) -> dict[str, float]:
    if isinstance(value, dict):
        out = {}
        for k in ("r", "g", "b", "a"):
            v = value.get(k, 1.0 if k == "a" else 0.0)
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                raise ToolError(f"{where}.{k} must be a finite number.")
            out[k] = float(v)
        return out
    if isinstance(value, list) and len(value) in (3, 4):
        vals = [float(x) for x in value] + ([1.0] if len(value) == 3 else [])
        return {"r": vals[0], "g": vals[1], "b": vals[2], "a": vals[3]}
    raise ToolError(f"{where} must be an {{r,g,b,a}} object or 3/4-number array.")


def _normalize_property_entries(entries: Any, kind: str, where: str) -> list[dict]:
    if entries is None:
        return []
    if not isinstance(entries, list):
        raise ToolError(f"{where} must be a list.")
    out: list[dict] = []
    for i, e in enumerate(entries):
        if not isinstance(e, dict) or not isinstance(e.get("name"), str) or not e["name"].strip():
            raise ToolError(f"{where}[{i}] must be an object with non-empty string 'name'.")
        name = e["name"].strip()
        if kind == "float":
            val = e.get("value")
            if not isinstance(val, (int, float)) or isinstance(val, bool):
                raise ToolError(f"{where}[{i}].value must be a number.")
            out.append({"name": name, "value": float(val)})
        else:
            if "value" not in e:
                raise ToolError(f"{where}[{i}] missing 'value'.")
            out.append({"name": name, "value": _normalize_preset_color(e["value"], f"{where}[{i}].value")})
    return out


def _normalize_string_list(value: Any, where: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
        raise ToolError(f"{where} must be a list of strings.")
    return [x.strip() for x in value if x.strip()]


def validate_preset_library(data: Any, project_root: Path | None = None) -> dict:
    if not isinstance(data, dict):
        raise ToolError("Preset library must be a JSON object.")
    if data.get("schema_version") != 1:
        raise ToolError("Preset library schema_version must be 1.")
    if data.get("kind", "poiyomi_preset_library") != "poiyomi_preset_library":
        raise ToolError("Preset library kind must be 'poiyomi_preset_library'.")
    raw_presets = data.get("presets")
    if not isinstance(raw_presets, list) or not raw_presets:
        raise ToolError("Preset library must contain a non-empty 'presets' list.")
    presets: list[dict] = []
    names: set[str] = set()
    for i, p in enumerate(raw_presets):
        where = f"presets[{i}]"
        if not isinstance(p, dict):
            raise ToolError(f"{where} must be an object.")
        name = p.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ToolError(f"{where}.name must be a non-empty string.")
        name = name.strip()
        if name in names:
            raise ToolError(f"Duplicate preset name: {name!r}")
        names.add(name)
        source = p.get("source", "inline")
        if source not in ("inline", "material"):
            raise ToolError(f"{where}.source must be 'inline' or 'material'.")
        material_path = p.get("material_path", "")
        if source == "material":
            if not isinstance(material_path, str) or not material_path:
                raise ToolError(f"{where}.material_path is required for source='material'.")
            material_path = material_path.replace("\\", "/").lstrip("/")
            if ".." in material_path.split("/") or not (material_path.startswith("Assets/") or material_path.startswith("Packages/")):
                raise ToolError(f"{where}.material_path must be a project-relative Assets/... or Packages/... path: {material_path}")
            if not material_path.lower().endswith(".mat"):
                raise ToolError(f"{where}.material_path must end with .mat: {material_path}")
            if project_root is not None and not (Path(project_root) / material_path).is_file():
                raise ToolError(f"{where}.material_path not found on disk: {Path(project_root) / material_path}")
            if "preserve_properties" not in p:
                preserve = ["_MainTex", "_Color"]
            else:
                preserve = _normalize_string_list(p.get("preserve_properties"), f"{where}.preserve_properties")
        else:
            preserve = _normalize_string_list(p.get("preserve_properties"), f"{where}.preserve_properties")
        copy_textures = bool(p.get("copy_textures", False))
        if source == "inline" and copy_textures:
            raise ToolError(f"{where}.copy_textures is only meaningful for source='material'.")
        render_queue = p.get("render_queue", -1)
        if not isinstance(render_queue, int) or isinstance(render_queue, bool) or render_queue < -1:
            raise ToolError(f"{where}.render_queue must be an integer >= -1.")
        presets.append({
            "name": name,
            "source": source,
            "material_path": material_path,
            "preserve_properties": preserve,
            "copy_textures": copy_textures,
            "fixed_floats": _normalize_property_entries(p.get("fixed_floats"), "float", f"{where}.fixed_floats"),
            "fixed_colors": _normalize_property_entries(p.get("fixed_colors"), "color", f"{where}.fixed_colors"),
            "enable_keywords": _normalize_string_list(p.get("enable_keywords"), f"{where}.enable_keywords"),
            "disable_keywords": _normalize_string_list(p.get("disable_keywords"), f"{where}.disable_keywords"),
            "render_queue": render_queue,
        })

    raw_assignments = data.get("assignments", [])
    if not isinstance(raw_assignments, list):
        raise ToolError("Preset library 'assignments' must be a list.")
    assignments: list[dict] = []
    for i, a in enumerate(raw_assignments):
        where = f"assignments[{i}]"
        if not isinstance(a, dict):
            raise ToolError(f"{where} must be an object.")
        preset = a.get("preset")
        if not isinstance(preset, str) or preset.strip() not in names:
            raise ToolError(f"{where}.preset must reference a defined preset name; got {preset!r}.")
        preset = preset.strip()
        category = str(a.get("category", "") or "").strip().lower()
        if category not in PRESET_CATEGORIES:
            raise ToolError(f"{where}.category must be one of {sorted(PRESET_CATEGORIES)}; got {category!r}.")
        if category in ("all",):
            category = "any"
        shared_id = str(a.get("shared_id", "") or "").strip()
        variant = str(a.get("variant", "") or "").strip()
        material_regex = str(a.get("material_regex", "") or "").strip()
        if material_regex:
            try:
                re.compile(material_regex)
            except re.error as exc:
                raise ToolError(f"{where}.material_regex is invalid: {exc}") from exc
        assignments.append({
            "preset": preset,
            "category": category,
            "shared_id": shared_id,
            "variant": variant,
            "material_regex": material_regex,
        })
    return {
        "schema_version": 1,
        "kind": "poiyomi_preset_library",
        "presets": presets,
        "assignments": assignments,
    }


def load_preset_library(path: Path, project_root: Path | None = None) -> dict:
    return validate_preset_library(load_json_file(Path(path).resolve()), project_root)


def preset_assignment_matches(a: dict, shared_id: str, variant: str, material_name: str, category: str) -> bool:
    cat = (a.get("category") or "").lower()
    if cat and cat != "any" and cat != category.lower():
        return False
    if a.get("shared_id") and a["shared_id"] != shared_id:
        return False
    if a.get("variant") and a["variant"].lower() != variant.lower():
        return False
    if a.get("material_regex") and not re.search(a["material_regex"], material_name):
        return False
    return True


def scan_derived_materials(project_root: Path) -> list[dict[str, Any]]:
    root = Path(project_root) / MATERIALS_ROOT_REL
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for p in sorted(root.rglob("*.mat"), key=lambda x: x.as_posix()):
        rel = p.relative_to(Path(project_root)).as_posix()
        parts = rel.split("/")
        if len(parts) < 5 or parts[0] != "Assets" or parts[1] != "VRChatMaterials":
            continue
        shared_id = parts[2]
        variant = parts[3]
        name = p.stem
        low = name.lower()
        if low.endswith("_cheek") or "_cheek" in low:
            category = "cheek"
        elif low.endswith("_mayu") or "_mayu" in low or "_mayu_" in low:
            category = "mayu"
        else:
            category = "main"
        items.append({"path": rel, "shared_id": shared_id, "variant": variant,
                      "material_name": name, "category": category})
    return items


def preview_preset_assignments(project_root: Path, library: dict) -> dict[str, Any]:
    materials = scan_derived_materials(project_root)
    matched = 0
    report_items: list[dict[str, Any]] = []
    for m in materials:
        applied = [a["preset"] for a in library["assignments"]
                   if preset_assignment_matches(a, m["shared_id"], m["variant"], m["material_name"], m["category"])]
        if applied:
            matched += 1
        report_items.append({**m, "matched_presets": applied})
    return {
        "materials_scanned": len(materials),
        "materials_matched": matched,
        "materials": report_items,
    }


def avatar_setup_config(source_fbx: str, prefab_path: str, mode: str, report_path: str) -> dict:
    cfg = {
        "schema_version": 1,
        "source_fbx_path": source_fbx,
        "target": {
            "prefab_path": prefab_path,
            "auto_locate_prefab": False,
            "create_prefab_if_missing": False,
            "root_resolution": "auto_unique_child",
        },
        "humanoid": {
            "overwrite_existing_mapping": False,
            "auto_generate_if_unspecified": False,
            "bone_overrides": [],
        },
        "vrchat": {
            "overwrite_existing_descriptor_settings": False,
        },
        "run": {
            "mode": mode,
            "dry_run": False,
            "require_vrchat_sdk": mode == "VRChat",
            "report_path": report_path,
        },
    }
    schema = load_json_file(SCHEMA_PATH)
    validator = import_module_from_path("poiyomi_static_validate", STATIC_VALIDATE_PATH)
    errs = validator.validate_schema(cfg, schema)
    if errs:
        raise ToolError(f"Generated AvatarSetup {mode} config failed schema validation: {errs}")
    return cfg


def build_steps_for_variant(project_root: Path, shared_id: str, label: str, out_dir: Path,
                            job_path: Path, job_report_path: Path,
                            humanoid_cfg_path: Path, vrchat_cfg_path: Path,
                            humanoid_report: Path, vrchat_report: Path) -> list[dict[str, Any]]:
    specs = [
        ("humanoid", humanoid_cfg_path, humanoid_report),
        ("convert", job_path, job_report_path),
        ("vrchat", vrchat_cfg_path, vrchat_report),
    ]
    steps: list[dict[str, Any]] = []
    for kind, arg_path, report_path in specs:
        spec = STEP_SPECS[kind]
        if kind in ("humanoid", "vrchat"):
            extra = ["--avatarSetupConfig", str(arg_path), "--avatarSetupReport", str(report_path)]
        else:
            extra = ["-poiyomiJob", str(arg_path)]
        steps.append({
            "name": f"{shared_id}_{label}_{kind}",
            "kind": kind,
            "method": spec["method"],
            "extra_args": extra,
            "report_path": str(report_path),
            "status_key": spec["status_key"],
            "accepted_statuses": list(spec["accepted_statuses"]),
        })
    return steps


def create_plan(args: argparse.Namespace) -> dict[str, Any]:
    if bool(args.config) == bool(args.from_export_project):
        raise ToolError("Specify exactly one of --config or --from-export-project.")

    if args.from_export_project:
        export_project = Path(args.from_export_project).resolve()
        project_root = Path(args.project).resolve() if args.project else export_project
        if project_root != export_project:
            raise ToolError("With --from-export-project, omit --project (or pass the same path).")
        export_root = export_project / EXPORTS_ROOT_REL
        if not (export_root / "_Shared").is_dir():
            raise ToolError(f"Not an export Unity project (missing {export_root}/_Shared): {export_project}")
        shared_id = args.export_costume_id or ""
        if not shared_id:
            raise ToolError("--export-costume-id is required with --from-export-project.")
        models_dir = export_root / shared_id / "Models"
        if not models_dir.is_dir():
            raise ToolError(f"Exported costume Models folder missing: {models_dir}")
        discovered_variants: list[tuple[str, str]] = []
        for fbx in sorted(models_dir.glob(f"{shared_id}_*.fbx")):
            suffix = fbx.stem[len(shared_id) + 1:]
            if suffix.upper() == "HQ":
                discovered_variants.append(("hq", "HQ"))
            elif suffix.lower() == "base":
                discovered_variants.append(("base", "Base"))
        if not discovered_variants:
            raise ToolError(f"No <shared_id>_HQ.fbx or <shared_id>_Base.fbx found in {models_dir}")
        if args.variants:
            req = [v.strip().lower() for v in args.variants.split(",") if v.strip()]
            bad = sorted(set(req) - {"hq", "base"})
            if bad or not req:
                raise ToolError(f"--variants must be comma-separated hq/base values, got {args.variants!r}")
            pairs = [(v, l) for (v, l) in discovered_variants if v in req]
            if not pairs:
                raise ToolError(f"Requested --variants {args.variants} not found among exported FBX files: {discovered_variants}")
        else:
            pairs = [next((p for p in discovered_variants if p[0] == v), None) for v in ("hq", "base")]
            pairs = [p for p in pairs if p is not None]
        variants_map = {v: l for (v, l) in pairs}
        variants = [v for (v, _l) in pairs]
        cfg_path_label = f"existing_export:{export_project}:{shared_id}"
    else:
        cfg_path = Path(args.config).resolve()
        cfg = load_json_file(cfg_path)
        shared_id = args.export_costume_id or shared_costume_id(cfg)
        project_root = Path(args.project).resolve()
        source = cfg.get("source", {})
        variants_map = source.get("variants") or {"hq": "HQ", "base": "Base"}
        if args.variants:
            req = [v.strip().lower() for v in args.variants.split(",") if v.strip()]
            bad = sorted(set(req) - {"hq", "base"})
            if bad or not req:
                raise ToolError(f"--variants must be comma-separated hq/base values, got {args.variants!r}")
            variants = [v for v in ("hq", "base") if v in req]
        else:
            variants = active_variants_from_source(source)
        cfg_path_label = str(cfg_path)

    if not re.fullmatch(r"[a-z0-9_]+", shared_id):
        raise ToolError(f"Invalid export costume id {shared_id!r}.")
    # plan itself never writes into the target project; refuse shared projects as an extra guard.
    validate_project_target(project_root, for_write=False)

    out_dir = Path(args.out_dir).resolve()
    if out_dir == project_root or project_root in out_dir.parents:
        # Keep generated job/config JSONs outside Assets/ so Unity doesn't import them.
        rel = out_dir.relative_to(project_root)
        if rel.parts and rel.parts[0] == "Assets":
            raise ToolError("--out-dir inside a Unity project must NOT be under Assets/ (put it under poiyomi_jobs/ or outside the project).")

    prop_map = default_property_map()
    if args.property_map:
        prop_map = merge_property_map(prop_map, load_json_file(Path(args.property_map).resolve()))

    preset_lib = None
    if getattr(args, "presets", None):
        preset_lib = load_preset_library(Path(args.presets).resolve(), project_root)
    preset_lib_json = json.dumps(preset_lib, separators=(",", ":"), sort_keys=True) if preset_lib else ""

    missing_fbx: list[str] = []
    all_steps: list[dict[str, Any]] = []
    generated: list[str] = []
    variants_out: list[dict[str, Any]] = []
    expected_fbx: list[str] = []

    reports_root = (project_root / REPORTS_REL).resolve()

    for v in variants:
        label = variants_map.get(v, v.upper())
        fbx_rel = f"{EXPORTS_ROOT_REL}/{shared_id}/Models/{shared_id}_{label}.fbx"
        prefab_rel = f"{PREFABS_ROOT_REL}/{shared_id}_{label}_Poiyomi.prefab"
        mat_dir_rel = f"{MATERIALS_ROOT_REL}/{shared_id}/{label}"
        expected_fbx.append(fbx_rel)
        if not (project_root / fbx_rel).is_file():
            missing_fbx.append(fbx_rel)

        job_report = reports_root / f"{shared_id}_{label}_convert.json"
        humanoid_report = reports_root / f"{shared_id}_{label}_humanoid.json"
        vrchat_report = reports_root / f"{shared_id}_{label}_vrchat.json"
        humanoid_cfg_file = (out_dir / f"AvatarSetupConfig_{label}_Humanoid.json").resolve()
        vrchat_cfg_file = (out_dir / f"AvatarSetupConfig_{label}_VRChat.json").resolve()
        job_file = (out_dir / f"poiyomi_job_{shared_id}_{label}.json").resolve()

        job = {
            "schema_version": 1,
            "shared_id": shared_id,
            "variant": label,
            "fbx_path": fbx_rel,
            "material_output_dir": mat_dir_rel,
            "prefab_path": prefab_rel,
            "report_path": str(job_report),
            "poiyomi_shader_name": args.poiyomi_shader_name or "",
            "poiyomi_shader_guid": args.poiyomi_shader_guid or "",
            "cheek_mode": args.cheek_mode,
            "mayu_mode": args.mayu_mode,
            "enable_instancing": not args.no_instancing,
            "strict_optional_properties": bool(args.strict_optional_properties),
            "render_queue_main": -1,
            "render_queue_cheek": 3000,
            "render_queue_mayu": 2450,
            **prop_map,
        }
        if preset_lib_json:
            job["preset_library_json"] = preset_lib_json

        humanoid_cfg = avatar_setup_config(fbx_rel, prefab_rel, "Humanoid", str(humanoid_report))
        vrchat_cfg = avatar_setup_config(fbx_rel, prefab_rel, "VRChat", str(vrchat_report))

        canonical_json_write(job_file, job)
        canonical_json_write(humanoid_cfg_file, humanoid_cfg)
        canonical_json_write(vrchat_cfg_file, vrchat_cfg)
        generated.extend([job_file.name, humanoid_cfg_file.name, vrchat_cfg_file.name])

        all_steps.extend(build_steps_for_variant(
            project_root, shared_id, label, out_dir, job_file, job_report,
            humanoid_cfg_file, vrchat_cfg_file, humanoid_report, vrchat_report,
        ))
        variants_out.append({
            "variant": v,
            "label": label,
            "fbx_path": fbx_rel,
            "prefab_path": prefab_rel,
            "material_output_dir": mat_dir_rel,
            "job_path": str(job_file),
        })

    if missing_fbx and not args.allow_missing_fbx:
        raise ToolError(
            "Expected exported FBX files are missing (run `add --export-to` first or pass --allow-missing-fbx for pre-export planning):\n  "
            + "\n  ".join(missing_fbx)
        )

    prop_map_out = (out_dir / "poiyomi_property_map.json").resolve()
    canonical_json_write(prop_map_out, prop_map)
    generated.append(prop_map_out.name)

    presets_out = None
    if preset_lib is not None:
        presets_out = (out_dir / "poiyomi_presets.json").resolve()
        canonical_json_write(presets_out, preset_lib)
        generated.append(presets_out.name)

    plan = {
        "schema_version": 1,
        "kind": "poiyomi_conversion_plan",
        "project_root": str(project_root),
        "shared_id": shared_id,
        "source_config": cfg_path_label,
        "poiyomi_shader_name": args.poiyomi_shader_name or "",
        "poiyomi_shader_guid": args.poiyomi_shader_guid or "",
        "cheek_mode": args.cheek_mode,
        "mayu_mode": args.mayu_mode,
        "expected_fbx_paths": expected_fbx,
        "variants": variants_out,
        "generated_files": sorted(generated),
        "property_map_file": str(prop_map_out),
        "presets_file": str(presets_out) if presets_out else "",
        "unity_install_required": True,
        "humanoid_step_note": "Humanoid Avatar Setup reimports the FBX as Humanoid (and enables VRChat Read/Write + Legacy Blendshape Normals) before Poiyomi prefab creation.",
        "steps": all_steps,
    }
    canonical_json_write(out_dir / "conversion_plan.json", plan)
    plan["plan_path"] = str(out_dir / "conversion_plan.json")
    return plan


# ---------------------------------------------------------------------------
# Editor script installation

CS_META = """fileFormatVersion: 2
guid: {guid}
MonoImporter:
  externalObjects: {{}}
  serializedVersion: 2
  defaultReferences: []
  executionOrder: 0
  icon: {{instanceID: 0}}
  userData: 
  assetBundleName: 
  assetBundleVariant: 
"""

FOLDER_META = """fileFormatVersion: 2
guid: {guid}
folderAsset: yes
DefaultImporter:
  externalObjects: {{}}
  userData: 
  assetBundleName: 
  assetBundleVariant: 
"""


def collect_poiyomi_install_plan(project: Path, dry_run: bool, force: bool) -> list[dict[str, Any]]:
    existing_guids: dict[str, str] = {}
    for meta in (project / "Assets").rglob("*.meta"):
        m = re.search(r"^guid:\s*([0-9a-fA-F]+)\s*$", meta.read_text(encoding="utf-8", errors="replace"), re.M)
        if m:
            existing_guids[m.group(1)] = meta.relative_to(project).as_posix()

    planned: list[dict[str, Any]] = []
    parts = Path(POIYOMI_EDITOR_DEST).parts
    for i in range(1, len(parts)):
        folder_rel = "/".join(parts[: i + 1])
        meta_path = project / (folder_rel + ".meta")
        folder_path = project / folder_rel
        if not folder_path.is_dir():
            planned.append({"kind": "dir", "path": folder_path, "action": "would_create" if dry_run else "create"})
        meta_content = None
        if not meta_path.is_file():
            guid = deterministic_guid("folder:" + folder_rel)
            while guid in existing_guids and existing_guids[guid] != (folder_rel + ".meta"):
                guid = deterministic_guid("folder-retry:" + folder_rel + guid)
            meta_content = FOLDER_META.format(guid=guid)
            planned.append({"kind": "file", "path": meta_path, "content": meta_content,
                            "action": "would_create" if dry_run else "create"})
        else:
            planned.append({"kind": "file", "path": meta_path, "content": None, "action": "unchanged"})

    cs_sources = sorted(POIYOMI_UNITY_DIR.glob("*.cs"), key=lambda p: p.name)
    if not cs_sources:
        raise ToolError(f"No Editor C# sources found under {POIYOMI_UNITY_DIR}")
    for cs_source in cs_sources:
        rel_cs = f"{POIYOMI_EDITOR_DEST}/{cs_source.name}"
        dest_cs = project / rel_cs
        meta_cs = Path(str(dest_cs) + ".meta")
        cs_text = cs_source.read_text(encoding="utf-8")
        for path, content, kind, label in (
            (dest_cs, cs_text, "file", "cs:" + rel_cs),
            (meta_cs, None, "cs_meta", "csmeta:" + rel_cs),
        ):
            if path.is_file():
                existing = path.read_text(encoding="utf-8")
                if content is not None and existing == content:
                    action = "unchanged"
                elif kind == "cs_meta":
                    action = "unchanged"  # Never rewrite an existing .meta GUID.
                elif not force:
                    raise ToolError(f"Refusing to overwrite differing installed file {path} without --force.")
                else:
                    action = "would_overwrite" if dry_run else "overwrite"
            else:
                action = "would_create" if dry_run else "create"
                if kind == "cs_meta":
                    guid = deterministic_guid("cs:" + rel_cs)
                    while guid in existing_guids and existing_guids[guid] != rel_cs:
                        guid = deterministic_guid("cs-retry:" + rel_cs + guid)
                    content = CS_META.format(guid=guid)
            planned.append({"kind": "file", "path": path, "content": content, "action": action})
    return planned


def apply_install_plan(planned: list[dict[str, Any]]) -> None:
    for item in planned:
        action = item["action"]
        path: Path = item["path"]
        if item["kind"] == "dir":
            if action != "unchanged":
                path.mkdir(parents=True, exist_ok=True)
            continue
        if action in ("would_create", "create", "would_overwrite", "overwrite") and item.get("content") is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(item["content"], encoding="utf-8")


def cmd_install(args: argparse.Namespace) -> dict[str, Any]:
    project = validate_project_target(Path(args.project), for_write=True)

    # Preflight both file sets before writing either (no partial install on conflict).
    our_plan = collect_poiyomi_install_plan(project, dry_run=True, force=args.force)
    avatar_result = None
    if not args.skip_avatar_setup:
        mod = import_module_from_path("install_into_project", INSTALL_AVATAR_SETUP_PATH)
        try:
            avatar_preview = mod.install(project, "Assets/UnityAvatarSetup/Editor", args.force, True, False)
        except SystemExit as exc:
            raise ToolError(f"Avatar Setup install preflight failed: {exc}") from exc
        avatar_result = {"dry_run_actions": avatar_preview["actions"]}

    applied_our = collect_poiyomi_install_plan(project, dry_run=args.dry_run, force=args.force)
    if not args.dry_run:
        apply_install_plan(applied_our)
        if not args.skip_avatar_setup:
            mod = import_module_from_path("install_into_project", INSTALL_AVATAR_SETUP_PATH)
            avatar_real = mod.install(project, "Assets/UnityAvatarSetup/Editor", args.force, False, False)
            avatar_result["applied"] = avatar_real

    # Summarize actions relative to project.
    def summarize(plan_list: list[dict[str, Any]]) -> list[dict[str, str]]:
        return [{"path": item["path"].relative_to(project).as_posix(), "action": item["action"]}
                for item in plan_list]

    return {
        "dry_run": args.dry_run,
        "project": str(project),
        "poiyomi_editor_actions": summarize(our_plan if args.dry_run else applied_our),
        "avatar_setup": avatar_result,
        "unity_status": "NOT_RUN",
    }


# ---------------------------------------------------------------------------
# Guarded Unity batch execution

def find_unity_executable(explicit: str | None) -> str:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env_u = os.environ.get("UNITY_PATH")
    if env_u:
        candidates.append(env_u)
    for name in ("Unity", "unity-editor"):
        w = shutil.which(name)
        if w:
            candidates.append(w)
    candidates.extend([
        "/opt/unity/Editor/Unity", "/opt/Unity/Editor/Unity",
        "C:/Program Files/Unity/Hub/Editor/2022.3.22f1/Editor/Unity.exe",
    ])
    for c in candidates:
        p = Path(c)
        if p.is_file() and (os.name == "nt" or os.access(p, os.X_OK)):
            return str(p)
    raise ToolError("Unity executable not found. Pass --unity <path/to/Unity.exe> or set UNITY_PATH.")


def validate_step(step: dict[str, Any], project_root: Path, old_root: Path, new_root: Path) -> tuple[list[str], Path, str, list[str]]:
    kind = step.get("kind")
    if kind not in STEP_SPECS:
        raise ToolError(f"Step kind {kind!r} is not allowed.")
    spec = STEP_SPECS[kind]
    if step.get("method") != spec["method"]:
        raise ToolError(f"executeMethod {step.get('method')!r} is not in the allowlist for kind {kind!r}.")
    allowed_flags = set(spec["allowed_flags"])
    extra = [str(x) for x in step.get("extra_args", [])]
    if len(extra) % 2 != 0:
        raise ToolError(f"extra_args must be flag/value pairs for step {step.get('name')}.")
    rebased: list[str] = []
    for i, token in enumerate(extra):
        if i % 2 == 0:
            if token not in allowed_flags or token in FORBIDDEN_UNITY_FLAGS:
                raise ToolError(f"Disallowed flag {token!r} in step {step.get('name')}.")
            rebased.append(token)
        else:
            if token in FORBIDDEN_UNITY_FLAGS or token.startswith("-"):
                raise ToolError(f"Suspicious flag-like value {token!r} in step {step.get('name')}.")
            p = Path(rebase_str(token, old_root, new_root))
            rebased.append(str(p))

    report_raw = rebase_str(str(step["report_path"]), old_root, new_root)
    report_path = Path(report_raw).resolve()
    allowed_reports = (new_root / REPORTS_REL).resolve()
    if report_path != allowed_reports and allowed_reports not in report_path.parents:
        raise ToolError(f"report_path must be inside {allowed_reports}: {report_path}")
    status_key = str(step.get("status_key") or spec["status_key"])
    if status_key != spec["status_key"]:
        raise ToolError(f"status_key {status_key!r} does not match allowed key for {kind}.")
    accepted = list(step.get("accepted_statuses") or spec["accepted_statuses"])
    if any(s not in spec["accepted_statuses"] for s in accepted):
        raise ToolError(f"accepted_statuses contains disallowed values for {kind}: {accepted}")
    return rebased, report_path, status_key, accepted


def rebase_str(value: str, old_root: Path, new_root: Path) -> str:
    old_s, new_s = str(old_root), str(new_root)
    if value == old_s:
        return new_s
    if value.startswith(old_s + "/") or value.startswith(old_s + os.sep):
        return new_s + value[len(old_s):]
    return value


def run_unity_steps(project_root: Path, steps: list[dict[str, Any]], unity_exe: str,
                    timeout_s: float, dry_run: bool, continue_on_error: bool,
                    force_vulkan: bool = True) -> dict[str, Any]:
    logs_dir = project_root / "Logs" / "PoiyomiProfile"
    results: list[dict[str, Any]] = []
    all_ok = True

    for step in steps:
        name = str(step.get("name") or step.get("kind") or "step")
        extra, report_path, status_key, accepted = validate_step(step, project_root, project_root, project_root)
        log_path = logs_dir / f"{name}.log"
        cmd = [
            unity_exe, "-batchmode", "-quit",
            "-projectPath", str(project_root),
            "-executeMethod", STEP_SPECS[step["kind"]]["method"],
            "-logFile", str(log_path),
        ]
        if force_vulkan:
            cmd.append("-force-vulkan")
        cmd += extra

        entry: dict[str, Any] = {
            "name": name,
            "kind": step["kind"],
            "report_path": str(report_path),
            "log_path": str(log_path),
            "command": cmd,
            "dry_run": dry_run,
        }
        results.append(entry)
        if dry_run:
            entry["status"] = "DRY_RUN"
            continue

        logs_dir.mkdir(parents=True, exist_ok=True)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        # Remove any stale report so a prior PASSED run can never satisfy this run.
        if report_path.is_file():
            report_path.unlink()

        lock = project_root / "Temp" / "UnityLockfile"
        if lock.exists():
            entry["status"] = "BLOCKED_LOCKFILE"
            all_ok = False
            if not continue_on_error:
                break
            continue

        timed_out = False
        with open(log_path, "ab") as lf:
            lf.write((f"[poiyomi-tool] launching step={name} timeout={timeout_s}s\n").encode("utf-8"))
            lf.flush()
            proc = subprocess.Popen(
                cmd, cwd=str(project_root), stdout=lf, stderr=subprocess.STDOUT,
                start_new_session=(os.name != "nt"),
            )
            try:
                rc = proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                if os.name != "nt":
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                proc.kill()
                proc.wait(timeout=30)
                rc = proc.returncode
            lf.write((f"[poiyomi-tool] exit_code={rc} timed_out={timed_out}\n").encode("utf-8"))

        entry["exit_code"] = rc
        entry["timed_out"] = timed_out
        problem: str | None = None
        report_status: str | None = None

        if timed_out:
            problem = f"Unity timed out after {timeout_s}s (process group terminated)."
        elif rc != 0:
            problem = f"Unity exited with code {rc}; inspect {log_path}."
        elif not report_path.is_file():
            problem = f"Unity exited 0 but expected report is missing: {report_path}."
        else:
            try:
                rj = json.loads(report_path.read_text(encoding="utf-8"))
                report_status = rj.get(status_key)
                entry["report_status"] = report_status
                if status_key == "status" and isinstance(rj.get("discovered_poiyomi_shaders"), list):
                    entry["discovered_poiyomi_shaders"] = rj.get("discovered_poiyomi_shaders", [])
                if status_key == "status" and isinstance(rj.get("errors"), list):
                    entry["report_errors"] = rj.get("errors", [])
                if status_key == "status" and isinstance(rj.get("warnings"), list):
                    entry["report_warnings"] = rj.get("warnings", [])
                if report_status not in accepted:
                    detail = ""
                    if status_key == "status":
                        parts = []
                        if isinstance(rj.get("errors"), list) and rj["errors"]:
                            parts.append("errors=" + "; ".join(str(x) for x in rj["errors"][:3]))
                        if isinstance(rj.get("discovered_poiyomi_shaders"), list) and rj["discovered_poiyomi_shaders"]:
                            parts.append("discovered=" + "; ".join(str(x) for x in rj["discovered_poiyomi_shaders"][:10]))
                        if parts:
                            detail = " " + " | ".join(parts)
                    problem = f"Report {status_key}={report_status!r} not in accepted {accepted}.{detail}"
            except Exception as exc:
                problem = f"Failed to parse report JSON {report_path}: {exc}"

        if problem is not None:
            entry["status"] = "FAILED"
            entry["error"] = problem
            all_ok = False
            # Never continue after a timeout (project/Unity state unknown).
            if timed_out or not continue_on_error:
                break
        else:
            entry["status"] = "PASSED"

    return {
        "kind": "poiyomi_unity_run_summary",
        "project": str(project_root),
        "dry_run": dry_run,
        "all_passed": all_ok and (dry_run or all(r.get("status") == "PASSED" for r in results)),
        "steps_executed": len([r for r in results if not r["dry_run"]]),
        "steps": results,
    }


# ---------------------------------------------------------------------------
# CLI

def cmd_analyze(args: argparse.Namespace) -> int:
    if args.export_project:
        res = analyze_export_project(Path(args.export_project))
    else:
        paths = [Path(p) for p in args.config] if args.config else None
        res = analyze_configs(Path(args.configs_root) if args.configs_root else None, paths)
    if args.out:
        canonical_json_write(Path(args.out), res)
        print(f"Wrote analysis: {Path(args.out).resolve()}")
    if args.summary_only:
        summary = {k: v for k, v in res.items() if k != "candidates_by_tier" and k != "costumes"}
        print(json.dumps(summary, indent=2, sort_keys=True))
    elif not args.quiet:
        print(json.dumps(res, indent=2, sort_keys=True, ensure_ascii=False))
    return 0


def cmd_shaders(args: argparse.Namespace) -> int:
    res = scan_project_poiyomi_shaders(Path(args.project))
    if args.out:
        canonical_json_write(Path(args.out), res)
        print(f"Wrote shader scan: {Path(args.out).resolve()}")
    if args.json:
        print(json.dumps(res, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        print(f"Poiyomi shader files found: {res['total_poiyomi_shaders']} (main Toon candidates: {res['main_toon_candidate_count']})")
        if res["main_toon_candidates"]:
            print("Main Poiyomi Toon candidates (pick one):")
            for c in res["main_toon_candidates"]:
                print(f"  shader_name: {c['shader_name']}")
                print(f"  guid:        {c['guid']}  (meta={'yes' if c['has_meta'] else 'MISSING'})")
                print(f"  path:        {c['relative_path']}" + (f"  [version {c['version_hint']}]" if c["version_hint"] else ""))
                print("  plan flags:  --poiyomi-shader-name \"" + c["shader_name"] + "\" --poiyomi-shader-guid " + c["guid"])
        else:
            print("No main 'Poiyomi Toon' candidate detected. All Poiyomi-related shaders:")
            for c in res["all_poiyomi_shaders"]:
                print(f"  {c['shader_name']} | {c['guid']} | {c['relative_path']}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    plan = create_plan(args)
    print(json.dumps({
        "plan_path": plan["plan_path"],
        "shared_id": plan["shared_id"],
        "steps": len(plan["steps"]),
        "next": [
            f"# Copy target project to a disposable folder outside repo projects/ first, then:",
            f"python3 {Path(__file__).resolve()} install --project <disposable_unity_project>",
            f"python3 {Path(__file__).resolve()} run-unity --plan {plan['plan_path']} --unity <UnityExecutable>",
        ],
    }, indent=2))
    return 0


def cmd_apply_presets(args: argparse.Namespace) -> int:
    project = validate_project_target(Path(args.project), for_write=True)
    out_dir = Path(args.out_dir).resolve()
    if out_dir == project or project in out_dir.parents:
        rel = out_dir.relative_to(project)
        if rel.parts and rel.parts[0] == "Assets":
            raise ToolError("--out-dir inside a Unity project must NOT be under Assets/.")
    presets_path = Path(args.presets).resolve()
    lib = load_preset_library(presets_path, project)
    preview = preview_preset_assignments(project, lib)

    report_path = (project / REPORTS_REL / "preset_apply.json").resolve()
    job = {
        "schema_version": 1,
        "kind": "poiyomi_preset_job",
        "library_json": json.dumps(lib, separators=(",", ":"), sort_keys=True),
        "material_root": MATERIALS_ROOT_REL,
        "report_path": str(report_path),
    }
    job_path = out_dir / "poiyomi_preset_job.json"
    canonical_json_write(job_path, job)

    step = {
        "name": "poiyomi_presets",
        "kind": "presets",
        "method": STEP_SPECS["presets"]["method"],
        "extra_args": ["-poiyomiPresetJob", str(job_path)],
        "report_path": str(report_path),
        "status_key": "status",
        "accepted_statuses": ["PASSED"],
    }
    plan = {
        "schema_version": 1,
        "kind": "poiyomi_presets_plan",
        "project_root": str(project),
        "presets_file": str(presets_path),
        "preview": preview,
        "generated_files": ["poiyomi_preset_job.json", "presets_plan.json"],
        "steps": [step],
    }
    plan_path = out_dir / "presets_plan.json"
    canonical_json_write(plan_path, plan)

    if args.dry_run:
        print(json.dumps({
            "dry_run": True,
            "plan_path": str(plan_path),
            "job_path": str(job_path),
            "materials_scanned": preview["materials_scanned"],
            "materials_matched": preview["materials_matched"],
            "preview": preview["materials"],
            "command": [args.unity or "<UnityExecutable>", "-batchmode", "-quit",
                        "-projectPath", str(project), "-executeMethod", STEP_SPECS["presets"]["method"],
                        "-force-vulkan" if args.force_vulkan else "-force-vulkan (disabled)",
                        "-poiyomiPresetJob", str(job_path)],
        }, indent=2, ensure_ascii=False))
        return 0

    unity_exe = find_unity_executable(args.unity)
    summary = run_unity_steps(project, [step], unity_exe, args.timeout, False, False,
                              force_vulkan=args.force_vulkan)
    if args.out:
        canonical_json_write(Path(args.out), summary)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if summary["all_passed"] else 1


def cmd_install_cli(args: argparse.Namespace) -> int:
    res = cmd_install(args)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def cmd_run_unity(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan).resolve()
    plan = load_json_file(plan_path)
    if plan.get("schema_version") != 1 or plan.get("kind") not in ("poiyomi_conversion_plan", "poiyomi_presets_plan"):
        raise ToolError(f"Not a schema_version=1 poiyomi_conversion_plan or poiyomi_presets_plan: {plan_path}")

    plan_project = Path(plan["project_root"]).resolve()
    project = validate_project_target(Path(args.project) if args.project else plan_project, for_write=True)
    for fbx_rel in plan.get("expected_fbx_paths", []):
        if not (project / fbx_rel).is_file():
            raise ToolError(f"Expected exported FBX missing before run: {project / fbx_rel}")

    selected = plan["steps"]
    if args.only:
        kinds = {k.strip() for k in args.only.split(",") if k.strip()}
        unknown = sorted(kinds - set(STEP_SPECS))
        if unknown:
            raise ToolError(f"--only contains unknown step kinds: {unknown}")
        selected = [s for s in selected if s["kind"] in kinds]

    # Rebase absolute paths if --project overrides the plan's project root.
    rebased_steps: list[dict[str, Any]] = []
    for s in selected:
        d = dict(s)
        if project != plan_project:
            d["extra_args"] = [rebase_str(str(x), plan_project, project) for x in s["extra_args"]]
            d["report_path"] = rebase_str(str(s["report_path"]), plan_project, project)
        # Validate against project root (validate_step also checks flags/paths allowlists).
        validate_step(d, project, project, project)
        rebased_steps.append(d)

    if not rebased_steps:
        raise ToolError("No steps selected to run.")
    if args.dry_run:
        unity_for_print = args.unity or "<UnityExecutable>"
        summary = run_unity_steps(project, rebased_steps, unity_for_print, args.timeout, True,
                                  args.continue_on_error, force_vulkan=args.force_vulkan)
    else:
        unity_exe = find_unity_executable(args.unity)
        summary = run_unity_steps(project, rebased_steps, unity_exe, args.timeout, False,
                                  args.continue_on_error, force_vulkan=args.force_vulkan)

    if args.out:
        canonical_json_write(Path(args.out), summary)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if summary["all_passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    a = sub.add_parser("analyze", help="Read-only analysis of approved configs or an existing export project.")
    a.add_argument("--configs-root", help="Directory containing <id>/approved.json (default: repo configs/).")
    a.add_argument("--config", action="append", help="Explicit approved.json path (repeatable).")
    a.add_argument("--export-project", help="Analyze already-exported costumes in an export Unity project.")
    a.add_argument("--out", help="Write deterministic JSON report to this path.")
    a.add_argument("--summary-only", action="store_true", help="Print only summary fields to stdout.")
    a.add_argument("--quiet", action="store_true", help="Suppress JSON stdout dump.")
    a.set_defaults(func=cmd_analyze)

    s = sub.add_parser("shaders", help="Offline read-only scan of Poiyomi .shader files under Assets/ and Packages/ (name + .meta GUID).")
    s.add_argument("--project", required=True, help="Unity project root to scan.")
    s.add_argument("--out", help="Write deterministic JSON shader scan to this path.")
    s.add_argument("--json", action="store_true", help="Print full JSON scan to stdout.")
    s.set_defaults(func=cmd_shaders)

    p = sub.add_parser("plan", help="Generate Poiyomi conversion jobs, AvatarSetup configs, and ordered batch steps.")
    p.add_argument("--config", help="Approved config JSON (used for shared_id/variants; never modified).")
    p.add_argument("--from-export-project", help="Derive variants directly from an existing export project's CharacterExports folder (no config needed).")
    p.add_argument("--project", help="Target disposable/export Unity project root (required with --config; inferred from --from-export-project).")
    p.add_argument("--out-dir", required=True, help="Directory outside Assets/ for generated job/config JSONs.")
    p.add_argument("--export-costume-id", help="Override or specify the CharacterExports folder name.")
    p.add_argument("--variants", help="Comma-separated variants to convert (default: active variants from config), e.g. hq,base.")
    p.add_argument("--cheek-mode", choices=["bake_alpha", "keep_neutral"], default="bake_alpha")
    p.add_argument("--mayu-mode", choices=["keep_neutral", "poiyomi"], default="keep_neutral")
    p.add_argument("--poiyomi-shader-name", default="", help="Exact Poiyomi ShaderLab shader name (or asset path). Empty = auto-discover if unambiguous.")
    p.add_argument("--poiyomi-shader-guid", default="", help="Optional pinned Poiyomi .shader.meta GUID (preferred exact lookup + version match).")
    p.add_argument("--property-map", help="JSON file overriding Poiyomi property candidates, keywords, floats, colors.")
    p.add_argument("--presets", help="Optional Poiyomi preset library JSON applied to matching converted materials (embedded in job).")
    p.add_argument("--no-instancing", action="store_true")
    p.add_argument("--strict-optional-properties", action="store_true")
    p.add_argument("--allow-missing-fbx", action="store_true", help="Plan before FBX export exists (run-unity still requires FBX).")
    p.set_defaults(func=cmd_plan)

    apres = sub.add_parser("apply-presets", help="Bulk-apply a Poiyomi preset library to existing derived materials under Assets/VRChatMaterials/.")
    apres.add_argument("--project", required=True, help="Unity project root (disposable/export project; never repo projects/ or shared project).")
    apres.add_argument("--presets", required=True, help="Preset library JSON file.")
    apres.add_argument("--out-dir", required=True, help="Directory outside Assets/ for generated preset job/plan JSONs.")
    apres.add_argument("--unity", help="Unity Editor executable path (or UNITY_PATH env).")
    apres.add_argument("--timeout", type=float, default=900.0, help="Unity timeout in seconds (default 900).")
    apres.add_argument("--force-vulkan", action=argparse.BooleanOptionalAction, default=True,
                       help="Pass Unity -force-vulkan (default: enabled). Use --no-force-vulkan to disable.")
    apres.add_argument("--dry-run", action="store_true", help="Write job/plan and preview matching materials without running Unity.")
    apres.add_argument("--out", help="Optional path to write Unity run summary JSON.")
    apres.set_defaults(func=cmd_apply_presets)

    i = sub.add_parser("install", help="Install Poiyomi converter and (optionally) AvatarSetup Editor scripts into a disposable Unity project.")
    i.add_argument("--project", required=True)
    i.add_argument("--dry-run", action="store_true")
    i.add_argument("--force", action="store_true", help="Allow overwriting differing installed .cs files (never .meta GUIDs).")
    i.add_argument("--skip-avatar-setup", action="store_true", help="Only install PoiyomiMaterialConverter.cs, not AvatarSetup scripts.")
    i.set_defaults(func=cmd_install_cli)

    r = sub.add_parser("run-unity", help="Run allowlisted Unity batch steps from conversion_plan.json with timeout and report checks.")
    r.add_argument("--plan", required=True, help="Path to conversion_plan.json.")
    r.add_argument("--project", help="Override project root (rebases paths in the plan).")
    r.add_argument("--unity", help="Unity Editor executable path (or UNITY_PATH env).")
    r.add_argument("--timeout", type=float, default=900.0, help="Per-step timeout in seconds (default 900).")
    r.add_argument("--only", help="Only run specific step kinds (comma-separated humanoid,convert,vrchat).")
    r.add_argument("--continue-on-error", action="store_true", help="Continue after non-timeout step failure.")
    r.add_argument("--force-vulkan", action=argparse.BooleanOptionalAction, default=True,
                   help="Pass Unity -force-vulkan (default: enabled; Poiyomi recommends Vulkan). Use --no-force-vulkan to disable.")
    r.add_argument("--dry-run", action="store_true", help="Print planned commands without invoking Unity or deleting reports.")
    r.add_argument("--out", help="Optional path to write run summary JSON.")
    r.set_defaults(func=cmd_run_unity)

    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "timeout", 1) <= 0:
        print("error: --timeout must be > 0", file=sys.stderr)
        return 2
    try:
        return int(args.func(args))
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
