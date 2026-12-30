from __future__ import annotations

from . import IntegrationError
from .alignment import alignment_report, compute_attachment_alignment
from .common import armature_snapshot, matrix_delta, matrix_values


def _ordered_unique_bones(head: bpy.types.Object, shared: set[str]) -> list[str]:
    ordered = []
    visiting = set()
    visited = set()

    def visit(name: str) -> None:
        if name in shared or name in visited:
            return
        if name in visiting:
            raise IntegrationError(f"Cycle detected in head hierarchy at {name}")
        visiting.add(name)
        bone = head.data.bones.get(name)
        if bone is None:
            raise IntegrationError(f"Missing head bone during hierarchy traversal: {name}")
        if bone.parent:
            visit(bone.parent.name)
        visiting.remove(name)
        visited.add(name)
        ordered.append(name)

    for bone in head.data.bones:
        visit(bone.name)
    return ordered


def analyze_armatures(body: bpy.types.Object, head: bpy.types.Object, attachment_bone: str, tolerance: float = 1e-5) -> dict:
    if body.type != "ARMATURE" or head.type != "ARMATURE":
        raise IntegrationError("Canonical body and source head must both be ARMATURE objects")
    if body == head or body.data == head.data:
        raise IntegrationError("Body and head armatures are not independent sources")
    body_bones = set(body.data.bones.keys())
    head_bones = set(head.data.bones.keys())
    shared = body_bones & head_bones
    if attachment_bone not in shared:
        raise IntegrationError(f"Attachment {attachment_bone!r} is absent from one armature")
    if not shared:
        raise IntegrationError("No shared bones; automatic canonical consolidation is unsafe")

    alignment = compute_attachment_alignment(body, head, attachment_bone)
    remap = alignment["armature_matrix"]
    shared_checks = []
    for name in sorted(shared):
        body_bone = body.data.bones[name]
        head_bone = head.data.bones[name]
        is_root = body_bone.parent is None and head_bone.parent is None
        transformed = remap @ head_bone.matrix_local
        delta = matrix_delta(transformed, body_bone.matrix_local)
        parent_match = (body_bone.parent.name if body_bone.parent else None) == (head_bone.parent.name if head_bone.parent else None)
        shared_checks.append({
            "name": name,
            "body_parent": body_bone.parent.name if body_bone.parent else None,
            "head_parent": head_bone.parent.name if head_bone.parent else None,
            "canonical_root_deduplication": is_root,
            "parent_match": parent_match,
            "aligned_matrix_delta": delta,
            "aligned_head_matrix": matrix_values(transformed),
            "body_matrix": matrix_values(body_bone.matrix_local),
            "within_tolerance": None if is_root else delta <= tolerance,
            "note": "Shared root deduplicated in favour of the body root; its package-origin delta is not required to vanish." if is_root else None,
        })
        if not is_root and delta > tolerance:
            raise IntegrationError(f"Shared bone {name!r} does not match the body after measured alignment: delta={delta}")
        if name != attachment_bone and not is_root and not parent_match:
            raise IntegrationError(f"Shared bone {name!r} has incompatible parents after alignment")

    unique = head_bones - shared
    ordered = _ordered_unique_bones(head, shared)
    canonical_names = body_bones | unique
    planned = []
    for name in ordered:
        source = head.data.bones[name]
        if source.parent and source.parent.name not in canonical_names:
            raise IntegrationError(f"Head bone {name!r} has unresolved parent {source.parent.name!r}")
        desired = remap @ source.matrix_local
        planned.append({
            "name": name,
            "parent": source.parent.name if source.parent else None,
            "source_matrix_local": matrix_values(source.matrix_local),
            "canonical_matrix_local": matrix_values(desired),
            "source_length": source.length,
            "use_deform": source.use_deform,
            "use_connect": source.use_connect,
            "use_inherit_rotation": source.use_inherit_rotation,
            "use_local_location": source.use_local_location,
            "inherit_scale": source.inherit_scale,
        })
    if len(planned) != len(unique):
        raise IntegrationError("Head-only hierarchy traversal did not cover every unique bone")

    return {
        "body_armature": body.name,
        "head_armature": head.name,
        "body_bone_count": len(body_bones),
        "head_bone_count": len(head_bones),
        "shared_bones": sorted(shared),
        "shared_root_bones": sorted(bone.name for bone in body.data.bones if bone.parent is None and bone.name in shared),
        "body_only_bones": sorted(body_bones - head_bones),
        "head_only_bones": sorted(unique),
        "expected_canonical_bone_count": len(canonical_names),
        "expected_canonical_bones": sorted(canonical_names),
        "shared_checks": shared_checks,
        "planned_new_bones": planned,
        "alignment": alignment_report(alignment),
        "tolerance": tolerance,
        "body_snapshot": armature_snapshot(body),
        "head_snapshot": armature_snapshot(head),
        "decision": "Preserve every body bone and parent/rest matrix; deduplicate shared roots and attachment bones; add only transformed head-specific descendants",
    }


def _copy_bone_properties(source, target) -> None:
    target.use_deform = source.use_deform
    target.use_inherit_rotation = source.use_inherit_rotation
    target.use_local_location = source.use_local_location
    target.inherit_scale = source.inherit_scale
    target.use_connect = source.use_connect
    target.head_radius = source.head_radius
    target.tail_radius = source.tail_radius


def consolidate_armature(canonical: bpy.types.Object, head: bpy.types.Object, plan: dict) -> dict:
    import bpy
    from mathutils import Matrix

    if canonical.type != "ARMATURE":
        raise IntegrationError("Canonical target is not an armature")
    remap = Matrix(plan["alignment"]["armature_matrix"])
    before = armature_snapshot(canonical)
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")
    canonical.select_set(True)
    bpy.context.view_layer.objects.active = canonical
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        for record in plan["planned_new_bones"]:
            name = record["name"]
            if name in canonical.data.edit_bones:
                raise IntegrationError(f"Refusing to create duplicate bone {name!r}")
            source = head.data.bones[name]
            target = canonical.data.edit_bones.new(name)
            if record["parent"]:
                parent = canonical.data.edit_bones.get(record["parent"])
                if parent is None:
                    raise IntegrationError(f"Canonical parent {record['parent']!r} is missing for {name!r}")
                target.parent = parent
            _copy_bone_properties(source, target)
            # Blender cannot retain roll when a matrix is assigned to a zero-length
            # EditBone. Establish source length first, then assign the rest matrix.
            target.length = source.length
            target.matrix = remap @ source.matrix_local
        bpy.context.view_layer.update()
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()

    actual_names = set(canonical.data.bones.keys())
    expected_names = set(plan["expected_canonical_bones"])
    if actual_names != expected_names:
        missing = sorted(expected_names - actual_names)
        unexpected = sorted(actual_names - expected_names)
        raise IntegrationError(f"Canonical bone union mismatch; missing={missing}, unexpected={unexpected}")

    added = []
    for record in plan["planned_new_bones"]:
        bone = canonical.data.bones[record["name"]]
        desired = Matrix(record["canonical_matrix_local"])
        delta = matrix_delta(bone.matrix_local, desired)
        if delta > plan["tolerance"]:
            raise IntegrationError(f"Added bone {bone.name!r} rest matrix differs from plan: {delta}")
        actual_parent = bone.parent.name if bone.parent else None
        if actual_parent != record["parent"]:
            raise IntegrationError(f"Added bone {bone.name!r} parent mismatch: {actual_parent!r} != {record['parent']!r}")
        added.append({
            "name": bone.name,
            "parent": actual_parent,
            "source_armature": head.name,
            "source_matrix_local": record["source_matrix_local"],
            "canonical_matrix_local": matrix_values(bone.matrix_local),
            "matrix_delta_from_plan": delta,
            "source_length": record["source_length"],
            "canonical_length": bone.length,
        })

    before_bones = {bone["name"]: bone for bone in before["bones"]}
    body_preserved = []
    for name, source in before_bones.items():
        bone = canonical.data.bones[name]
        parent = bone.parent.name if bone.parent else None
        delta = matrix_delta(bone.matrix_local, __import__("mathutils").Matrix(source["matrix_local"]))
        if parent != source["parent"] or delta > 1e-7:
            raise IntegrationError(f"Body bone {name!r} was unexpectedly modified")
        body_preserved.append({"name": name, "parent": parent, "matrix_delta": delta})
    return {
        "canonical_armature": canonical.name,
        "operation": "Explicit EditBone creation; no armature join operator",
        "body_bones_preserved": body_preserved,
        "added_bones": added,
        "added_bone_count": len(added),
        "final_bone_count": len(canonical.data.bones),
        "canonical_snapshot": armature_snapshot(canonical),
    }
