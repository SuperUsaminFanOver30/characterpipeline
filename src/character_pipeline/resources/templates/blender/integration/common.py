from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

import bpy
from mathutils import Matrix


def matrix_values(matrix: Matrix) -> list[list[float]]:
    return [[float(matrix[row][col]) for col in range(4)] for row in range(4)]


def vector_values(vector) -> list[float]:
    return [float(value) for value in vector]


def matrix_delta(a: Matrix, b: Matrix) -> float:
    return max(abs(a[row][col] - b[row][col]) for row in range(4) for col in range(4))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json_new(path: Path, value: object, *, allow_replace: bool = False) -> None:
    if path.exists() and not allow_replace:
        raise FileExistsError(f"Refusing to overwrite existing report: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _hash_update_floats(digest, values) -> None:
    for value in values:
        digest.update(struct.pack("<d", float(value)))


def geometry_hash(obj: bpy.types.Object) -> str:
    digest = hashlib.sha256()
    mesh = obj.data
    _hash_update_floats(digest, (len(mesh.vertices), len(mesh.polygons)))
    for vertex in mesh.vertices:
        _hash_update_floats(digest, vertex.co)
    for polygon in mesh.polygons:
        digest.update(struct.pack("<i", len(polygon.vertices)))
        for index in polygon.vertices:
            digest.update(struct.pack("<i", index))
    return digest.hexdigest()


def uv_hash(obj: bpy.types.Object) -> str:
    digest = hashlib.sha256()
    for layer in obj.data.uv_layers:
        digest.update(layer.name.encode("utf-8"))
        digest.update(struct.pack("<i", layer.active_render))
        for item in layer.data:
            _hash_update_floats(digest, item.uv)
    return digest.hexdigest()


def weight_hash(obj: bpy.types.Object) -> str:
    digest = hashlib.sha256()
    group_names = {group.index: group.name for group in obj.vertex_groups}
    for group in obj.vertex_groups:
        digest.update(struct.pack("<i", group.index))
        digest.update(group.name.encode("utf-8"))
    for vertex in obj.data.vertices:
        digest.update(struct.pack("<i", len(vertex.groups)))
        for membership in sorted(vertex.groups, key=lambda item: (group_names.get(item.group, ""), item.group)):
            digest.update(struct.pack("<i", membership.group))
            digest.update(group_names.get(membership.group, "<missing>").encode("utf-8"))
            _hash_update_floats(digest, [membership.weight])
    return digest.hexdigest()


def modifier_snapshot(obj: bpy.types.Object) -> list[dict]:
    result = []
    for modifier in obj.modifiers:
        item = {
            "name": modifier.name,
            "type": modifier.type,
            "show_viewport": modifier.show_viewport,
            "show_render": modifier.show_render,
        }
        if modifier.type == "ARMATURE":
            item.update({
                "target": modifier.object.name if modifier.object else None,
                "vertex_group": modifier.vertex_group,
                "use_deform_preserve_volume": modifier.use_deform_preserve_volume,
                "use_bone_envelopes": modifier.use_bone_envelopes,
                "use_dual_quaternions": modifier.use_dual_quaternions if hasattr(modifier, "use_dual_quaternions") else None,
            })
        result.append(item)
    return result


def mesh_snapshot(obj: bpy.types.Object) -> dict:
    mesh = obj.data
    mesh.calc_loop_triangles()
    weight_sums = [sum(group.weight for group in vertex.groups) for vertex in mesh.vertices]
    return {
        "name": obj.name,
        "datablock": mesh.name,
        "vertex_count": len(mesh.vertices),
        "polygon_count": len(mesh.polygons),
        "triangle_count": len(mesh.loop_triangles),
        "geometry_hash": geometry_hash(obj),
        "uv_hash": uv_hash(obj),
        "weight_hash": weight_hash(obj),
        "uv_maps": [layer.name for layer in mesh.uv_layers],
        "vertex_groups": [group.name for group in obj.vertex_groups],
        "unweighted_vertex_count": sum(not vertex.groups for vertex in mesh.vertices),
        "minimum_weight_sum": min(weight_sums) if weight_sums else None,
        "maximum_weight_sum": max(weight_sums) if weight_sums else None,
        "non_normalized_vertex_count_gt_1e-5": sum(abs(value - 1.0) > 1e-5 for value in weight_sums),
        "material_slots": [slot.material.name if slot.material else None for slot in obj.material_slots],
        "modifiers": modifier_snapshot(obj),
        "shape_key_count_excluding_basis": max(0, len(mesh.shape_keys.key_blocks) - 1) if mesh.shape_keys else 0,
    }


def armature_snapshot(obj: bpy.types.Object) -> dict:
    return {
        "name": obj.name,
        "datablock": obj.data.name,
        "matrix_world": matrix_values(obj.matrix_world),
        "bones": [
            {
                "name": bone.name,
                "parent": bone.parent.name if bone.parent else None,
                "matrix_local": matrix_values(bone.matrix_local),
                "head_local": vector_values(bone.head_local),
                "tail_local": vector_values(bone.tail_local),
                "length": bone.length,
                "use_deform": bone.use_deform,
                "use_connect": bone.use_connect,
                "use_inherit_rotation": bone.use_inherit_rotation,
                "use_local_location": bone.use_local_location,
                "inherit_scale": bone.inherit_scale,
            }
            for bone in obj.data.bones
        ],
    }


def object_inventory(scene: bpy.types.Scene) -> list[dict]:
    return [
        {
            "name": obj.name,
            "type": obj.type,
            "parent": obj.parent.name if obj.parent else None,
            "matrix_world": matrix_values(obj.matrix_world),
            "mesh": mesh_snapshot(obj) if obj.type == "MESH" else None,
            "armature": armature_snapshot(obj) if obj.type == "ARMATURE" else None,
        }
        for obj in sorted(scene.objects, key=lambda item: item.name)
    ]


def evaluated_world_mesh(obj: bpy.types.Object, depsgraph=None) -> tuple[list, list[tuple[int, ...]]]:
    depsgraph = depsgraph or bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    matrix = evaluated.matrix_world
    vertices = [matrix @ vertex.co for vertex in mesh.vertices]
    polygons = [tuple(polygon.vertices) for polygon in mesh.polygons]
    evaluated.to_mesh_clear()
    return vertices, polygons


def world_bounds(objects, transform: Matrix | None = None) -> dict:
    points = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        matrix = obj.matrix_world if transform is None else transform @ obj.matrix_world
        points.extend(matrix @ __import__("mathutils").Vector(corner) for corner in obj.bound_box)
    if not points:
        raise ValueError("No mesh bounds available")
    minimum = [min(point[axis] for point in points) for axis in range(3)]
    maximum = [max(point[axis] for point in points) for axis in range(3)]
    return {
        "minimum": minimum,
        "maximum": maximum,
        "dimensions": [maximum[axis] - minimum[axis] for axis in range(3)],
        "center": [(minimum[axis] + maximum[axis]) * 0.5 for axis in range(3)],
    }


def set_parent_and_world(obj: bpy.types.Object, parent: bpy.types.Object | None, world: Matrix) -> None:
    obj.parent = parent
    obj.matrix_parent_inverse = Matrix.Identity(4)
    obj.matrix_world = world


def pose_snapshot(armature: bpy.types.Object) -> dict:
    return {
        "rotation_mode": armature.rotation_mode,
        "bones": {
            bone.name: {
                "rotation_mode": bone.rotation_mode,
                "rotation_quaternion": bone.rotation_quaternion.copy(),
                "rotation_euler": bone.rotation_euler.copy(),
                "rotation_axis_angle": tuple(bone.rotation_axis_angle),
                "location": bone.location.copy(),
                "scale": bone.scale.copy(),
            }
            for bone in armature.pose.bones
        },
    }


def restore_pose(armature: bpy.types.Object, snapshot: dict) -> None:
    armature.rotation_mode = snapshot["rotation_mode"]
    for name, values in snapshot["bones"].items():
        bone = armature.pose.bones[name]
        bone.rotation_mode = values["rotation_mode"]
        bone.rotation_quaternion = values["rotation_quaternion"]
        bone.rotation_euler = values["rotation_euler"]
        bone.rotation_axis_angle = values["rotation_axis_angle"]
        bone.location = values["location"]
        bone.scale = values["scale"]
    bpy.context.view_layer.update()
