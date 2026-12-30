from __future__ import annotations

import math
from pathlib import Path

import bpy
from mathutils import Quaternion, Vector

from .common import matrix_values, pose_snapshot, restore_pose, world_bounds


def _camera(collection, name: str, target: Vector, direction: Vector, ortho_scale: float) -> bpy.types.Object:
    data = bpy.data.cameras.new(name)
    obj = bpy.data.objects.new(name, data)
    collection.objects.link(obj)
    distance = max(ortho_scale * 3.0, 0.01)
    obj.location = target + direction.normalized() * distance
    obj.rotation_euler = (target - obj.location).to_track_quat("-Z", "Y").to_euler()
    data.type = "ORTHO"
    data.ortho_scale = ortho_scale
    data.clip_start = 0.000001
    data.clip_end = 100.0
    return obj


def _area_light(collection, name: str, location: Vector, target: Vector, energy: float, size: float) -> bpy.types.Object:
    data = bpy.data.lights.new(name, "AREA")
    data.energy = energy
    data.shape = "DISK"
    data.size = size
    obj = bpy.data.objects.new(name, data)
    collection.objects.link(obj)
    obj.location = location
    obj.rotation_euler = (target - obj.location).to_track_quat("-Z", "Y").to_euler()
    return obj


def render_validation_views(
    scene: bpy.types.Scene,
    copy_result: dict,
    output_directory: Path,
    attachment_bone: str,
    body_test_bone: str,
    head_deformation_bone: str,
) -> dict:
    output_directory.mkdir(parents=True, exist_ok=False)
    canonical = copy_result["canonical"]
    mesh_objects = [record["integrated"] for record in copy_result["mesh_records"]]
    primary_head = next(record["integrated"] for record in copy_result["mesh_records"] if record["role"] == "head")
    bounds = world_bounds(mesh_objects)
    center = Vector(bounds["center"])
    maximum = max(bounds["dimensions"])
    full_scale = maximum * 1.18
    attachment = (canonical.matrix_world @ canonical.data.bones[attachment_bone].matrix_local).translation
    head_center = Vector(world_bounds([primary_head])["center"])
    collection = bpy.data.collections.new("INTEGRATION_VIEWS")
    scene.collection.children.link(collection)

    views = {
        "front": _camera(collection, "Nao_Camera_Front", center, Vector((0.0, -1.0, 0.12)), full_scale),
        "side": _camera(collection, "Nao_Camera_Side", center, Vector((1.0, 0.0, 0.12)), full_scale),
        "back": _camera(collection, "Nao_Camera_Back", center, Vector((0.0, 1.0, 0.12)), full_scale),
        "neck_front": _camera(collection, "Nao_Camera_Neck_Front", attachment, Vector((0.0, -1.0, 0.08)), 0.0045),
        "neck_side": _camera(collection, "Nao_Camera_Neck_Side", attachment, Vector((1.0, 0.0, 0.08)), 0.0045),
        "head_deformation": _camera(collection, "Nao_Camera_Head_Deformation", head_center, Vector((0.0, -1.0, 0.08)), 0.006),
        "body_deformation": _camera(collection, "Nao_Camera_Body_Deformation", center, Vector((0.0, -1.0, 0.12)), full_scale),
    }
    light_scale = maximum * 2.0
    _area_light(collection, "Nao_Key_Light", center + Vector((-1.0, -1.5, 1.5)) * light_scale, center, 0.08, maximum)
    _area_light(collection, "Nao_Fill_Light", center + Vector((1.5, -0.5, 0.8)) * light_scale, center, 0.04, maximum)
    _area_light(collection, "Nao_Rim_Light", center + Vector((0.5, 1.5, 1.2)) * light_scale, center, 0.06, maximum)
    world = bpy.data.worlds.new("Nao_Inspection_World")
    world.use_nodes = True
    background = next(node for node in world.node_tree.nodes if node.type == "BACKGROUND")
    background.inputs["Color"].default_value = (0.08, 0.08, 0.08, 1.0)
    background.inputs["Strength"].default_value = 0.6
    scene.world = world

    valid_engines = {item.identifier for item in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items}
    if "BLENDER_EEVEE" not in valid_engines:
        raise RuntimeError(f"EEVEE is not available for validation rendering: {sorted(valid_engines)}")
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = 768
    scene.render.resolution_y = 768
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = False
    scene.render.filepath = str(output_directory / "front.png")

    screenshots = []
    descriptions = {
        "front": "Front orthographic view of the integrated character in rest pose (reconstructed preview materials).",
        "side": "Side orthographic view in rest pose.",
        "back": "Back orthographic view in rest pose.",
        "neck_front": "Close-up front view centered on the Neck attachment height to inspect the preserved body/head neck contact.",
        "neck_side": "Close-up side view centered on the Neck attachment height.",
        "head_deformation": f"Head deformation test: `{head_deformation_bone}` rotated 15° about local X (test pose is temporary and restored before saving).",
        "body_deformation": f"Body deformation test: `{body_test_bone}` rotated 25° about local X (temporary test pose, restored before saving).",
    }

    def render(view_name: str, pose_description: str) -> None:
        scene.camera = views[view_name]
        path = output_directory / f"{view_name}.png"
        if path.exists():
            raise FileExistsError(f"Refusing to overwrite screenshot: {path}")
        scene.render.filepath = str(path)
        bpy.ops.render.render(write_still=True)
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError(f"Screenshot was not created: {path}")
        screenshots.append({
            "view": view_name,
            "path": str(path),
            "description": descriptions.get(view_name, ""),
            "pose": pose_description,
            "camera": views[view_name].name,
            "camera_matrix_world": matrix_values(views[view_name].matrix_world),
            "size_bytes": path.stat().st_size,
        })

    for name in ["front", "side", "back", "neck_front", "neck_side"]:
        render(name, "rest")

    baseline = pose_snapshot(canonical)
    try:
        for bone_name, angle, view in [
            (head_deformation_bone, 15.0, "head_deformation"),
            (body_test_bone, 25.0, "body_deformation"),
        ]:
            bone = canonical.pose.bones[bone_name]
            previous_mode = bone.rotation_mode
            previous_quaternion = bone.rotation_quaternion.copy()
            bone.rotation_mode = "QUATERNION"
            bone.rotation_quaternion = previous_quaternion @ Quaternion((1.0, 0.0, 0.0), math.radians(angle))
            bpy.context.view_layer.update()
            render(view, f"{bone_name}: local X +{angle} degrees (temporary)")
            bone.rotation_mode = previous_mode
            bone.rotation_quaternion = previous_quaternion
            bpy.context.view_layer.update()
    finally:
        restore_pose(canonical, baseline)

    scene.camera = views["front"]
    scene.render.filepath = str(output_directory / "front.png")
    return {
        "screenshots": screenshots,
        "render_engine": scene.render.engine,
        "resolution": [768, 768],
        "camera_objects": {name: camera.name for name, camera in views.items()},
        "created_objects": sorted(obj.name for obj in collection.objects),
        "created_collection": collection.name,
        "pose_restored_after_rendering": True,
        "notes": "EEVEE previews use reconstructed base-color/alpha materials, not Cygames shader emulation. Test poses are restored before the project is saved. Camera/light rig objects remain in the INTEGRATION_VIEWS collection of the saved integrated project.",
    }
