from __future__ import annotations

import math

import bpy
from mathutils import Matrix, Quaternion

from .alignment import analyze_neck_connection, compute_attachment_alignment
from .common import evaluated_world_mesh, matrix_delta, mesh_snapshot, pose_snapshot, restore_pose


def _check(checks: list[dict], name: str, passed: bool, details: object) -> None:
    checks.append({"name": name, "passed": bool(passed), "details": details})


def _source_rest_errors(mesh_records: list[dict], alignment: dict) -> dict:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    transform = Matrix(alignment["world_matrix"])
    results = []
    for record in mesh_records:
        source = record["source"]
        integrated = record["integrated"]
        is_head = record["role"] in {"head", "auxiliary_head"}
        source_matrix = transform @ source.matrix_world if is_head else source.matrix_world
        expected = [source_matrix @ vertex.co for vertex in source.data.vertices]
        actual, _ = evaluated_world_mesh(integrated, depsgraph)
        if len(expected) != len(actual):
            results.append({"source": source.name, "integrated": integrated.name, "count_mismatch": True})
            continue
        distances = [(a - b).length for a, b in zip(expected, actual)]
        results.append({
            "source": source.name,
            "integrated": integrated.name,
            "count_mismatch": False,
            "maximum_error": max(distances) if distances else 0.0,
            "mean_error": sum(distances) / len(distances) if distances else 0.0,
        })
    return {
        "meshes": results,
        "maximum_error": max((item.get("maximum_error", math.inf) for item in results), default=math.inf),
    }


def _positions(armature: bpy.types.Object, mesh_records: list[dict]) -> dict[str, list]:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    return {
        record["integrated"].name: evaluated_world_mesh(record["integrated"], depsgraph)[0]
        for record in mesh_records
    }


def _displacements(before: dict[str, list], after: dict[str, list]) -> dict:
    result = {}
    for name, old_vertices in before.items():
        new_vertices = after[name]
        distances = [(new - old).length for old, new in zip(old_vertices, new_vertices)]
        result[name] = {
            "maximum": max(distances) if distances else 0.0,
            "mean": sum(distances) / len(distances) if distances else 0.0,
            "moved_vertex_count_gt_1e-7": sum(distance > 1e-7 for distance in distances),
        }
    return result


def run_deformation_tests(canonical: bpy.types.Object, mesh_records: list[dict], body_test_bone: str, head_test_bone: str, attachment_bone: str) -> dict:
    body_mesh = next(record for record in mesh_records if record["role"] == "body")
    primary_head = next(record for record in mesh_records if record["role"] == "head")
    auxiliary = [record for record in mesh_records if record["role"] == "auxiliary_head"]
    if attachment_bone not in canonical.data.bones or body_test_bone not in canonical.data.bones or head_test_bone not in canonical.data.bones:
        raise ValueError("A requested deformation-test bone is absent from the canonical armature")
    baseline_pose = pose_snapshot(canonical)
    rest = _positions(canonical, mesh_records)
    tests = []

    def run(bone_name: str, angle_degrees: float, expected: dict) -> None:
        bone = canonical.pose.bones[bone_name]
        previous_mode = bone.rotation_mode
        previous_quaternion = bone.rotation_quaternion.copy()
        try:
            bone.rotation_mode = "QUATERNION"
            bone.rotation_quaternion = previous_quaternion @ Quaternion((1.0, 0.0, 0.0), math.radians(angle_degrees))
            bpy.context.view_layer.update()
            posed = _positions(canonical, mesh_records)
            displacements = _displacements(rest, posed)
            failures = []
            for record in mesh_records:
                name = record["integrated"].name
                role = record["role"]
                maximum = displacements[name]["maximum"]
                expectation = expected.get(role, "any")
                if expectation == "move" and maximum <= 1e-7:
                    failures.append(f"{name} did not move")
                if expectation == "static" and maximum > 1e-7:
                    failures.append(f"{name} moved unexpectedly: {maximum}")
            seam = analyze_neck_connection(body_mesh["integrated"], [primary_head["integrated"]] + [record["integrated"] for record in auxiliary], attachment_bone, canonical)
            tests.append({
                "bone": bone_name,
                "local_axis": [1.0, 0.0, 0.0],
                "angle_degrees": angle_degrees,
                "displacements": displacements,
                "expected_effects": expected,
                "failures": failures,
                "passed": not failures,
                "neck_connection": seam,
            })
        finally:
            bone.rotation_mode = previous_mode
            bone.rotation_quaternion = previous_quaternion
            bpy.context.view_layer.update()

    run(head_test_bone, 5.0, {"head": "move", "auxiliary_head": "any", "body": "static", "body_auxiliary": "any"})
    run(attachment_bone, 5.0, {"head": "move", "auxiliary_head": "move", "body": "move", "body_auxiliary": "any"})
    run(body_test_bone, 10.0, {"head": "static", "auxiliary_head": "static", "body": "move", "body_auxiliary": "any"})
    restored = _positions(canonical, mesh_records)
    restoration = _displacements(rest, restored)
    restoration_error = max(value["maximum"] for value in restoration.values())
    restore_pose(canonical, baseline_pose)
    return {
        "tests": tests,
        "passed": all(test["passed"] for test in tests) and restoration_error <= 1e-7,
        "restoration_maximum_error_before_full_pose_restore": restoration_error,
        "final_pose_restored": True,
        "note": "Small local-X test rotations are validation only; they are not imported animation and are not saved as a pose.",
    }


def _shared_world_alignment(body: bpy.types.Object, head: bpy.types.Object, canonical: bpy.types.Object, alignment: dict, shared_bones: list[str], shared_root_bones: list[str]) -> list[dict]:
    world_alignment = Matrix(alignment["world_matrix"])
    results = []
    for name in shared_bones:
        if name in shared_root_bones:
            continue
        body_bone = body.data.bones.get(name)
        head_bone = head.data.bones.get(name)
        canonical_bone = canonical.data.bones.get(name)
        if body_bone is None or head_bone is None or canonical_bone is None:
            results.append({"bone": name, "missing": True})
            continue
        body_world = body.matrix_world @ body_bone.matrix_local
        aligned_head_world = world_alignment @ head.matrix_world @ head_bone.matrix_local
        canonical_world = canonical.matrix_world @ canonical_bone.matrix_local
        expected_canonical_world = canonical.matrix_world @ canonical_bone.matrix_local
        results.append({
            "bone": name,
            "missing": False,
            "body_bone_world_translation": [float(v) for v in body_world.translation],
            "aligned_head_bone_world_translation": [float(v) for v in aligned_head_world.translation],
            "canonical_bone_world_translation": [float(v) for v in expected_canonical_world.translation],
            "canonical_vs_body_world_matrix_delta": matrix_delta(canonical_world, body_world),
            "canonical_vs_aligned_head_world_matrix_delta": matrix_delta(canonical_world, aligned_head_world),
            "canonical_vs_body_world_translation_distance": (canonical_world.translation - body_world.translation).length,
            "canonical_vs_aligned_head_world_translation_distance": (canonical_world.translation - aligned_head_world.translation).length,
        })
    return results


def validate_integration(plan: dict, copy_result: dict, armature_result: dict, material_result: dict, alignment: dict, body_test_bone: str, head_test_bone: str) -> dict:
    checks = []
    canonical = copy_result["canonical"]
    mesh_records = copy_result["mesh_records"]
    armature_plan = plan["armature_plan"]
    tolerance = armature_plan["tolerance"]
    expected = set(armature_plan["expected_canonical_bones"])
    actual_names = list(canonical.data.bones.keys())
    actual = set(actual_names)
    _check(checks, "canonical_bone_union", actual == expected and len(actual_names) == len(actual), {"expected": len(expected), "actual": len(actual), "missing": sorted(expected - actual), "unexpected": sorted(actual - expected)})
    body_bone_names = {item["name"] for item in armature_plan["body_snapshot"]["bones"]}
    added_names = [item["name"] for item in armature_result["added_bones"]]
    _check(checks, "no_unintended_or_duplicate_bones", len(armature_result["added_bones"]) == len(armature_plan["head_only_bones"]) and len(added_names) == len(set(added_names)) and not (set(added_names) & body_bone_names), {"added": len(armature_result["added_bones"]), "expected_head_only": len(armature_plan["head_only_bones"]), "added_body_collision": sorted(set(added_names) & body_bone_names)})
    _check(checks, "body_bones_preserved", all(item["matrix_delta"] <= 1e-7 for item in armature_result["body_bones_preserved"]), {"count": len(armature_result["body_bones_preserved"]), "maximum_delta": max((item["matrix_delta"] for item in armature_result["body_bones_preserved"]), default=0.0)})
    _check(checks, "head_bone_parents_and_rest_matrices", all(item["matrix_delta_from_plan"] <= tolerance for item in armature_result["added_bones"]), {"count": len(armature_result["added_bones"]), "maximum_delta": max((item["matrix_delta_from_plan"] for item in armature_result["added_bones"]), default=0.0)})

    expected_parents = {bone["name"]: bone["parent"] for bone in armature_plan["body_snapshot"]["bones"]}
    expected_parents.update({item["name"]: item["parent"] for item in armature_plan["planned_new_bones"]})
    actual_parents = {bone.name: bone.parent.name if bone.parent else None for bone in canonical.data.bones}
    parent_mismatches = [
        {"bone": name, "expected_parent": parent, "actual_parent": actual_parents.get(name)}
        for name, parent in sorted(expected_parents.items())
        if actual_parents.get(name) != parent
    ]
    extra_parent_records = sorted(set(actual_parents) - set(expected_parents))
    _check(checks, "canonical_parent_relationships", not parent_mismatches and not extra_parent_records, {"mismatches": parent_mismatches, "unexpected_bones": extra_parent_records, "checked": len(expected_parents)})

    mesh_results = []
    categories = ["geometry", "vertex_groups", "weights", "uv", "materials", "modifiers"]
    category_errors = {category: [] for category in categories}
    for record in mesh_records:
        source = record["source"]
        integrated = record["integrated"]
        before = record["source_snapshot"]
        after = mesh_snapshot(integrated)
        record["integrated_snapshot"] = after
        errors = {category: [] for category in categories}
        for key in ["vertex_count", "polygon_count", "triangle_count", "geometry_hash", "shape_key_count_excluding_basis"]:
            if before[key] != after[key]:
                errors["geometry"].append(f"{key}: {before[key]} != {after[key]}")
        if before["vertex_groups"] != after["vertex_groups"]:
            errors["vertex_groups"].append("vertex group names/order changed")
        missing_groups = sorted(set(after["vertex_groups"]) - set(canonical.data.bones.keys()))
        if missing_groups:
            errors["vertex_groups"].append(f"groups absent from canonical bones: {missing_groups}")
        if before["weight_hash"] != after["weight_hash"]:
            errors["weights"].append("vertex weight hash changed")
        if after["unweighted_vertex_count"] or after["non_normalized_vertex_count_gt_1e-5"]:
            errors["weights"].append("weight coverage/normalization failed")
        if before["uv_hash"] != after["uv_hash"]:
            errors["uv"].append("UV hash changed")
        if before["uv_maps"] != after["uv_maps"]:
            errors["uv"].append("UV layer names/order changed")
        if len(before["material_slots"]) != len(after["material_slots"]):
            errors["materials"].append("material slot count changed")
        before_modifiers = [(item["name"], item["type"]) for item in before["modifiers"]]
        after_modifiers = [(item["name"], item["type"]) for item in after["modifiers"]]
        if before_modifiers != after_modifiers:
            errors["modifiers"].append("modifier names/types changed")
        armature_targets = [modifier.object.name for modifier in integrated.modifiers if modifier.type == "ARMATURE" and modifier.object]
        if not armature_targets or any(target != canonical.name for target in armature_targets):
            errors["modifiers"].append(f"incorrect armature targets: {armature_targets}")
        if integrated.parent != canonical:
            errors["modifiers"].append("mesh is not parented to canonical armature")
        for category in categories:
            category_errors[category].extend(
                {"mesh": integrated.name, "error": error} for error in errors[category]
            )
        mesh_results.append({
            "source": source.name,
            "integrated": integrated.name,
            "passed": not any(errors.values()),
            "errors": {category: messages for category, messages in errors.items() if messages},
            "vertex_count": after["vertex_count"],
            "polygon_count": after["polygon_count"],
            "triangle_count": after["triangle_count"],
            "vertex_group_count": len(after["vertex_groups"]),
            "shape_key_count_excluding_basis": after["shape_key_count_excluding_basis"],
            "minimum_weight_sum": after["minimum_weight_sum"],
            "maximum_weight_sum": after["maximum_weight_sum"],
            "unweighted_vertex_count": after["unweighted_vertex_count"],
            "non_normalized_vertex_count_gt_1e-5": after["non_normalized_vertex_count_gt_1e-5"],
            "material_slots_before": before["material_slots"],
            "material_slots_after": after["material_slots"],
            "modifiers_after": after["modifiers"],
            "armature_targets": armature_targets,
            "source_snapshot": before,
            "integrated_snapshot": after,
        })
    _check(checks, "mesh_geometry_and_topology_preserved", not category_errors["geometry"], category_errors["geometry"] or [{"mesh": item["integrated"], "vertex_count": item["vertex_count"], "polygon_count": item["polygon_count"], "triangle_count": item["triangle_count"]} for item in mesh_results])
    _check(checks, "mesh_vertex_groups_preserved", not category_errors["vertex_groups"], category_errors["vertex_groups"] or [{"mesh": item["integrated"], "vertex_group_count": item["vertex_group_count"], "all_in_canonical_bones": True} for item in mesh_results])
    _check(checks, "mesh_weights_preserved_and_normalized", not category_errors["weights"], category_errors["weights"] or [{"mesh": item["integrated"], "minimum_weight_sum": item["minimum_weight_sum"], "maximum_weight_sum": item["maximum_weight_sum"], "unweighted": item["unweighted_vertex_count"], "non_normalized": item["non_normalized_vertex_count_gt_1e-5"], "weight_hash_preserved": True} for item in mesh_results])
    _check(checks, "mesh_uvs_preserved", not category_errors["uv"], category_errors["uv"] or [{"mesh": item["integrated"], "uv_hash_preserved": True} for item in mesh_results])
    _check(checks, "mesh_material_slots_preserved", not category_errors["materials"], category_errors["materials"] or [{"mesh": item["integrated"], "slot_count": len(item["material_slots_after"])} for item in mesh_results])
    _check(checks, "mesh_modifiers_and_armature_assignment", not category_errors["modifiers"], category_errors["modifiers"] or [{"mesh": item["integrated"], "parent": canonical.name, "armature_targets": item["armature_targets"], "modifiers": [(m["name"], m["type"]) for m in item["modifiers_after"]]} for item in mesh_results])

    transform_errors = []
    for record in copy_result["transform_records"]:
        target = copy_result["copies"][record["source"]]
        expected_matrix = Matrix(record["integrated_matrix_world"])
        delta = matrix_delta(target.matrix_world, expected_matrix)
        if delta > 1e-7:
            transform_errors.append({"source": record["source"], "delta": delta})
    _check(checks, "object_transforms_match_plan", not transform_errors, transform_errors or {"copied_objects": len(copy_result["transform_records"]), "maximum_matrix_delta": max((matrix_delta(copy_result["copies"][record["source"]].matrix_world, Matrix(record["integrated_matrix_world"])) for record in copy_result["transform_records"]), default=0.0)})

    rest = _source_rest_errors(mesh_records, alignment)
    _check(checks, "rest_evaluated_mesh_alignment", rest["maximum_error"] <= 2e-6, rest)

    body = plan["source_objects"]["body_armature"]
    head = plan["source_objects"]["head_armature"]
    source_alignment = compute_attachment_alignment(body, head, alignment["bone"])
    shared_position_results = []
    for name in armature_plan["shared_bones"]:
        if name in armature_plan["shared_root_bones"]:
            continue
        expected_matrix = source_alignment["armature_matrix"] @ head.data.bones[name].matrix_local
        actual_matrix = canonical.data.bones[name].matrix_local
        delta = matrix_delta(expected_matrix, actual_matrix)
        shared_position_results.append({"bone": name, "matrix_delta": delta})
    _check(checks, "shared_neck_head_rest_consistency", all(item["matrix_delta"] <= tolerance for item in shared_position_results), shared_position_results)

    world_alignment = _shared_world_alignment(body, head, canonical, alignment, armature_plan["shared_bones"], armature_plan["shared_root_bones"])
    _check(checks, "neck_and_head_world_alignment", all(not item.get("missing") and item["canonical_vs_body_world_matrix_delta"] <= tolerance and item["canonical_vs_aligned_head_world_matrix_delta"] <= tolerance and item["canonical_vs_body_world_translation_distance"] <= tolerance and item["canonical_vs_aligned_head_world_translation_distance"] <= tolerance for item in world_alignment), world_alignment)

    body_mesh = next(record for record in mesh_records if record["role"] == "body")
    head_meshes = [record["integrated"] for record in mesh_records if record["role"] in {"head", "auxiliary_head"}]
    seam = analyze_neck_connection(body_mesh["integrated"], head_meshes, alignment["bone"], canonical)
    _check(checks, "neck_connection_inspected", seam["classification"] != "insufficient_seam_candidates", seam)
    contact_threshold = 1e-5
    contact_present = (
        seam["classification"] in {"intersecting_geometry", "coincident_or_touching"}
        and seam["minimum_distance"] is not None
        and seam["minimum_distance"] <= contact_threshold
    )
    _check(checks, "neck_rest_contact_no_unintended_gap", contact_present, {
        "classification": seam["classification"],
        "minimum_candidate_distance": seam["minimum_distance"],
        "threshold": contact_threshold,
        "bvh_overlap_pair_count": seam["bvh_overlap_pair_count"],
        "note": "Rest-pose neck contact/overlap is present; existing source overlap is preserved and no gap is introduced by the measured alignment.",
    })

    deformation = run_deformation_tests(canonical, mesh_records, body_test_bone, head_test_bone, alignment["bone"])
    _check(checks, "head_neck_facial_and_body_deformation", deformation["passed"], deformation)

    material_slots = []
    for change in material_result["mesh_material_changes"]:
        source = next(record["source"] for record in mesh_records if record["source"].name == change["source_mesh"])
        integrated = next(record["integrated"] for record in mesh_records if record["integrated"].name == change["integrated_mesh"])
        for slot_change in change["slots"]:
            index = slot_change["slot"]
            material_slots.append({
                "mesh": integrated.name,
                "slot": index,
                "source": slot_change["source_material"],
                "integrated": slot_change["integrated_material"],
                "assignment_preserved": integrated.material_slots[index].material.name == slot_change["integrated_material"] and source.material_slots[index].material.name == slot_change["source_material"],
            })
    _check(checks, "material_slot_assignment", all(item["assignment_preserved"] for item in material_slots), material_slots)

    image_checks = []
    for instance in material_result["material_instances"]:
        for node in instance["image_nodes"]:
            expected_colorspace = "sRGB" if node["label"].startswith("_MainTex /") else "Non-Color"
            image_checks.append({
                "material": instance["integrated_material"],
                "node": node["node"],
                "image": node["image"],
                "packed": node["packed"],
                "colorspace": node["colorspace"],
                "expected_colorspace": expected_colorspace,
                "ok": bool(node["packed"]) and node["colorspace"] == expected_colorspace and node["size"][0] > 0 and node["size"][1] > 0,
            })
    _check(checks, "material_images_packed_and_color_spaces", bool(image_checks) and all(item["ok"] for item in image_checks), image_checks)

    texture_checks = material_result.get("source_texture_files", [])
    _check(checks, "source_texture_files_unmodified", bool(texture_checks) and all(item["unmodified"] for item in texture_checks), texture_checks)

    return {
        "passed": all(check["passed"] for check in checks),
        "check_count": len(checks),
        "passed_check_count": sum(check["passed"] for check in checks),
        "checks": checks,
        "mesh_results": mesh_results,
        "rest_alignment": rest,
        "shared_world_alignment": world_alignment,
        "neck_connection_rest": seam,
        "deformation": deformation,
        "material_assignments": material_slots,
        "material_image_checks": image_checks,
        "source_texture_file_checks": texture_checks,
        "validation_scope": "Blender prototype validation only; no Unity or VRChat runtime validation",
    }
