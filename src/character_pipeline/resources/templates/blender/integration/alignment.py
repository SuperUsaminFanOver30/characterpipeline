from __future__ import annotations

import math

import bpy
from mathutils import Matrix
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .common import evaluated_world_mesh, matrix_delta, matrix_values, vector_values


def compute_attachment_alignment(body: bpy.types.Object, head: bpy.types.Object, attachment_bone: str) -> dict:
    if attachment_bone not in body.data.bones or attachment_bone not in head.data.bones:
        raise ValueError(f"Attachment bone {attachment_bone!r} is not present in both armatures")
    body_local = body.data.bones[attachment_bone].matrix_local.copy()
    head_local = head.data.bones[attachment_bone].matrix_local.copy()
    body_world = body.matrix_world @ body_local
    head_world = head.matrix_world @ head_local
    world_alignment = body_world @ head_world.inverted()
    armature_alignment = body_local @ head_local.inverted()
    return {
        "bone": attachment_bone,
        "formula_world": "body_attachment_world @ inverse(head_attachment_world)",
        "formula_armature": "body_attachment_local @ inverse(head_attachment_local)",
        "world_matrix": world_alignment,
        "armature_matrix": armature_alignment,
        "body_attachment_world": body_world,
        "head_attachment_world": head_world,
        "body_attachment_local": body_local,
        "head_attachment_local": head_local,
        "residual": matrix_delta(world_alignment @ head_world, body_world),
    }


def alignment_report(alignment: dict) -> dict:
    return {
        "bone": alignment["bone"],
        "formula_world": alignment["formula_world"],
        "formula_armature": alignment["formula_armature"],
        "world_matrix": matrix_values(alignment["world_matrix"]),
        "armature_matrix": matrix_values(alignment["armature_matrix"]),
        "world_translation": vector_values(alignment["world_matrix"].translation),
        "body_attachment_world": matrix_values(alignment["body_attachment_world"]),
        "head_attachment_world": matrix_values(alignment["head_attachment_world"]),
        "body_attachment_local": matrix_values(alignment["body_attachment_local"]),
        "head_attachment_local": matrix_values(alignment["head_attachment_local"]),
        "residual": alignment["residual"],
        "coordinate_note": "Computed from existing FBX-imported rest matrices. No axis, rotation, or scale correction is introduced; only the measured source-package transform is applied.",
    }


def _group_weight(vertex, group_index: int) -> float:
    for membership in vertex.groups:
        if membership.group == group_index:
            return membership.weight
    return 0.0


def _seam_candidates(obj: bpy.types.Object, vertices: list, attachment_z: float, is_body: bool, bone_names: set[str]) -> list[int]:
    indices = {name: obj.vertex_groups[name].index for name in bone_names if name in obj.vertex_groups}
    if not indices:
        return []
    selected = []
    for vertex in obj.data.vertices:
        weight = max((_group_weight(vertex, index) for index in indices.values()), default=0.0)
        if weight <= 0.001:
            continue
        z = vertices[vertex.index].z
        if is_body and z >= attachment_z - 0.0015:
            selected.append(vertex.index)
        elif not is_body and z <= attachment_z + 0.0015:
            selected.append(vertex.index)
    return selected


def _nearest_metrics(source_points: list, target_points: list) -> dict:
    if not source_points or not target_points:
        return {"minimum": None, "mean": None, "maximum": None, "count": len(source_points)}
    tree = KDTree(len(target_points))
    for index, point in enumerate(target_points):
        tree.insert(point, index)
    tree.balance()
    distances = [tree.find(point)[2] for point in source_points]
    return {
        "minimum": min(distances),
        "mean": sum(distances) / len(distances),
        "maximum": max(distances),
        "count": len(distances),
        "coincident_le_1e-6": sum(distance <= 1e-6 for distance in distances),
        "within_1e-5": sum(distance <= 1e-5 for distance in distances),
        "within_1e-4": sum(distance <= 1e-4 for distance in distances),
    }


def analyze_neck_connection(body: bpy.types.Object, head_objects: list[bpy.types.Object], attachment_bone: str, body_armature: bpy.types.Object, head_transform: Matrix | None = None) -> dict:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    body_vertices, body_polygons = evaluated_world_mesh(body, depsgraph)
    head_vertices_all = []
    head_polygons_all = []
    head_candidates_all = []
    vertex_offset = 0
    head_details = []
    attachment_z = (body_armature.matrix_world @ body_armature.data.bones[attachment_bone].matrix_local).translation.z
    candidate_bone_names = {attachment_bone}
    candidate_bone_names.update(
        bone.name for bone in body_armature.data.bones if bone.parent and bone.parent.name == attachment_bone
    )
    body_candidates = _seam_candidates(body, body_vertices, attachment_z, True, candidate_bone_names)
    for head in head_objects:
        vertices, polygons = evaluated_world_mesh(head, depsgraph)
        if head_transform is not None:
            vertices = [head_transform @ vertex for vertex in vertices]
        candidates = _seam_candidates(head, vertices, attachment_z, False, candidate_bone_names)
        head_details.append({"object": head.name, "candidate_count": len(candidates), "body_candidate_count": len(body_candidates)})
        head_vertices_all.extend(vertices)
        head_polygons_all.extend(tuple(index + vertex_offset for index in polygon) for polygon in polygons)
        head_candidates_all.extend(index + vertex_offset for index in candidates)
        vertex_offset += len(vertices)
    body_points = [body_vertices[index] for index in body_candidates]
    head_points = [head_vertices_all[index] for index in head_candidates_all]
    overlap_count = None
    overlap_error = None
    try:
        body_tree = BVHTree.FromPolygons(body_vertices, body_polygons, all_triangles=False)
        head_tree = BVHTree.FromPolygons(head_vertices_all, head_polygons_all, all_triangles=False)
        overlap_count = len(body_tree.overlap(head_tree))
    except Exception as error:
        overlap_error = f"{type(error).__name__}: {error}"
    body_to_head = _nearest_metrics(body_points, head_points)
    head_to_body = _nearest_metrics(head_points, body_points)
    minima = [value["minimum"] for value in [body_to_head, head_to_body] if value["minimum"] is not None]
    minimum = min(minima) if minima else None
    if overlap_count:
        classification = "intersecting_geometry"
    elif minimum is None:
        classification = "insufficient_seam_candidates"
    elif minimum <= 1e-6:
        classification = "coincident_or_touching"
    elif minimum <= 1e-4:
        classification = "close_but_not_coincident"
    else:
        classification = "spatial_gap"
    return {
        "method": "Evaluated world-space BVH overlap plus bidirectional nearest distances for attachment/direct-child-weighted vertices near the attachment height",
        "attachment_bone": attachment_bone,
        "candidate_bone_names": sorted(candidate_bone_names),
        "attachment_world_z": attachment_z,
        "candidate_z_range_body": [attachment_z - 0.0015, None],
        "candidate_z_range_head": [None, attachment_z + 0.0015],
        "head_details": head_details,
        "body_candidate_count": len(body_candidates),
        "head_candidate_count": len(head_candidates_all),
        "body_to_head": body_to_head,
        "head_to_body": head_to_body,
        "minimum_distance": minimum,
        "bvh_overlap_pair_count": overlap_count,
        "bvh_error": overlap_error,
        "classification": classification,
        "geometry_modified": False,
        "interpretation_limit": "Nearest distances and BVH overlap identify contact/intersection but do not alone prove visual seam quality; close-up inspection and pose tests are required.",
    }


def max_world_vertex_error(source_objects: list[bpy.types.Object], integrated_objects: list[bpy.types.Object], source_transforms: dict[str, Matrix] | None = None) -> dict:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    source_transforms = source_transforms or {}
    results = []
    for source, integrated in zip(source_objects, integrated_objects):
        source_vertices, _ = evaluated_world_mesh(source, depsgraph)
        integrated_vertices, _ = evaluated_world_mesh(integrated, depsgraph)
        transform = source_transforms.get(source.name, Matrix.Identity(4))
        if len(source_vertices) != len(integrated_vertices):
            results.append({"source": source.name, "integrated": integrated.name, "count_mismatch": True})
            continue
        distances = [(transform @ source - target).length for source, target in zip(source_vertices, integrated_vertices)]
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
