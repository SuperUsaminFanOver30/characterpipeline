from __future__ import annotations

import bpy
from mathutils import Matrix

from . import IntegrationError
from .common import matrix_values, mesh_snapshot, set_parent_and_world


BODY_ROLES = {"body", "body_auxiliary"}
HEAD_ROLES = {"head", "auxiliary_head"}
HELPER_ROLES = {"body_helper", "head_helper"}


def direct_children(armature: bpy.types.Object) -> list[bpy.types.Object]:
    return sorted((obj for obj in armature.children), key=lambda item: item.name)


def assert_no_nested_descendants(armature: bpy.types.Object) -> None:
    """Refuse to silently drop objects that are not direct children of the armature.

    This integrator copies the armature's direct children (the FBX SplitObjects
    layout used by the verified inspection project). A deeper mesh/object would
    otherwise be omitted without notice, so fail safely instead.
    """
    direct = set(direct_children(armature))
    nested = []
    stack = list(armature.children)
    while stack:
        child = stack.pop()
        for grandchild in child.children:
            nested.append(grandchild)
            stack.append(grandchild)
    extra = sorted(obj.name for obj in set(nested) - direct)
    if extra:
        raise IntegrationError(
            f"Armature {armature.name!r} has nested descendants not covered by direct-child copying: {extra}"
        )


def _copy_object(source: bpy.types.Object, collection: bpy.types.Collection, name: str) -> bpy.types.Object:
    target = source.copy()
    target.name = name
    if source.data is not None:
        target.data = source.data.copy()
    for current in list(target.users_collection):
        current.objects.unlink(target)
    collection.objects.link(target)
    return target


def _role_name(prefix: str, role: str, source: bpy.types.Object) -> str:
    if role == "body":
        return f"{prefix}_Body"
    if role == "head":
        return f"{prefix}_Head"
    if role == "auxiliary_head":
        return f"{prefix}_{source.name}"
    return f"{prefix}_{source.name}"


def create_integrated_copy(
    scene: bpy.types.Scene,
    body: bpy.types.Object,
    head: bpy.types.Object,
    alignment: dict,
    prefix: str,
) -> dict:
    collection = bpy.data.collections.new(f"{prefix}_INTEGRATED")
    scene.collection.children.link(collection)
    canonical = _copy_object(body, collection, f"{prefix}_Canonical_Armature")
    set_parent_and_world(canonical, None, body.matrix_world.copy())
    canonical["integration_role"] = "canonical_body_armature"
    canonical["source_armature"] = body.name
    canonical["source_head_armature"] = head.name

    assert_no_nested_descendants(body)
    assert_no_nested_descendants(head)
    source_body_children = direct_children(body)
    source_head_children = direct_children(head)
    if any(obj.type == "ARMATURE" for obj in source_body_children + source_head_children):
        raise IntegrationError("Nested armatures require a separate reviewed strategy; refusing to discard them")
    body_mesh_sources = [obj for obj in source_body_children if obj.type == "MESH"]
    head_mesh_sources = [obj for obj in source_head_children if obj.type == "MESH"]
    if not body_mesh_sources or not head_mesh_sources:
        raise IntegrationError("Both source armatures must have child mesh objects")
    primary_body = max(body_mesh_sources, key=lambda obj: len(obj.data.vertices))
    primary_head = max(head_mesh_sources, key=lambda obj: len(obj.data.vertices))
    # The canonical armature is the union of body and head bone names; head-only
    # bones are added after the copies are created.
    canonical_bone_names = set(body.data.bones.keys()) | set(head.data.bones.keys())
    for child in source_body_children + source_head_children:
        if child.parent_type == "BONE" and child.parent_bone not in canonical_bone_names:
            raise IntegrationError(
                f"Bone-parented object {child.name!r} references parent bone {child.parent_bone!r} "
                "that is absent from the canonical armature"
            )

    copies = {}
    mesh_records = []
    transform_records = []
    world_alignment = Matrix(alignment["world_matrix"])

    def process(source: bpy.types.Object, role: str, is_head: bool) -> bpy.types.Object:
        name = _role_name(prefix, role, source)
        target = _copy_object(source, collection, name)
        copies[source.name] = target
        desired_world = world_alignment @ source.matrix_world if is_head else source.matrix_world.copy()
        set_parent_and_world(target, canonical, desired_world)
        target["integration_source_object"] = source.name
        target["integration_role"] = role
        transform_records.append({
            "source": source.name,
            "integrated": target.name,
            "source_type": source.type,
            "source_parent": source.parent.name if source.parent else None,
            "integrated_parent": target.parent.name if target.parent else None,
            "parent_type": target.parent_type,
            "parent_bone": target.parent_bone or None,
            "source_matrix_world": matrix_values(source.matrix_world),
            "integrated_matrix_world": matrix_values(target.matrix_world),
            "transform_operation": "measured_attachment_world_alignment" if is_head else "unchanged_body_world_transform",
        })
        if source.type == "MESH":
            armature_modifiers = [modifier for modifier in target.modifiers if modifier.type == "ARMATURE"]
            if not armature_modifiers:
                raise IntegrationError(f"Mesh {source.name!r} has no Armature modifier")
            for modifier in armature_modifiers:
                modifier.object = canonical
            mesh_records.append({
                "role": role,
                "source": source,
                "integrated": target,
                "source_snapshot": mesh_snapshot(source),
            })
        return target

    for source in source_body_children:
        if source == primary_body:
            role = "body"
        elif source.type == "MESH":
            role = "body_auxiliary"
        else:
            role = "body_helper"
        process(source, role, False)
    for source in source_head_children:
        if source == primary_head:
            role = "head"
        elif source.type == "MESH":
            role = "auxiliary_head"
        else:
            role = "head_helper"
        process(source, role, True)

    bpy.context.view_layer.update()
    return {
        "scene": scene,
        "collection": collection,
        "canonical": canonical,
        "copies": copies,
        "mesh_records": mesh_records,
        "primary_body_source": primary_body,
        "primary_head_source": primary_head,
        "transform_records": transform_records,
        "operation": "Independent Object and ID copies; body/head meshes remain separate; no geometry join or transform application",
    }


def validate_mesh_preflight(mesh_records: list[dict], canonical_bones: set[str]) -> dict:
    records = []
    for record in mesh_records:
        source = record["source"]
        groups = {group.name for group in source.vertex_groups}
        missing = sorted(groups - canonical_bones)
        if missing:
            raise IntegrationError(f"Mesh {source.name!r} has groups absent from the canonical union: {missing}")
        snapshot = record["source_snapshot"]
        if snapshot["unweighted_vertex_count"]:
            raise IntegrationError(f"Mesh {source.name!r} has unweighted vertices")
        if snapshot["non_normalized_vertex_count_gt_1e-5"]:
            raise IntegrationError(f"Mesh {source.name!r} has non-normalized vertex weights")
        records.append({
            "source": source.name,
            "vertex_groups": sorted(groups),
            "all_groups_covered": True,
            "weight_normalization_passed": True,
        })
    return {"meshes": records, "passed": True}
