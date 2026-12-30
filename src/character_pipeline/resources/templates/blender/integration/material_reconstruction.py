from __future__ import annotations

import json
from pathlib import Path

import bpy

from . import IntegrationError
from .common import sha256
from .mesh_integrator import BODY_ROLES, HEAD_ROLES


def _pairs(values: list[dict]) -> dict:
    result = {}
    for entry in values:
        if "Key" in entry and "Value" in entry:
            result[entry["Key"]] = entry["Value"]
    return result


def _color(value: dict | None) -> list[float]:
    if not value:
        return [1.0, 1.0, 1.0, 1.0]
    return [value.get("r", 1.0), value.get("g", 1.0), value.get("b", 1.0), value.get("a", 1.0)]


def build_material_plan(inventory: dict, extraction_root: Path, mesh_records: list[dict], body_bundle: str, head_bundle: str) -> dict:
    material_records = {(item["bundle"], item["name"]): item for item in inventory["materials"]}
    texture_records = {(item["bundle"], item["path_id"]): item for item in inventory["textures"]}
    requests = {}
    for mesh_record in mesh_records:
        source = mesh_record["source"]
        role = mesh_record["role"]
        if role in BODY_ROLES:
            bundle = body_bundle
        elif role in HEAD_ROLES:
            bundle = head_bundle
        else:
            raise IntegrationError(f"Mesh {source.name!r} has an unsupported integration role: {role!r}")
        uv_maps = [layer.name for layer in source.data.uv_layers]
        if not uv_maps:
            raise IntegrationError(f"Mesh {source.name!r} has no UV map for material reconstruction")
        for slot in source.material_slots:
            if not slot.material:
                raise IntegrationError(f"Mesh {source.name!r} has an empty material slot")
            key = (bundle, slot.material.name, uv_maps[0])
            request = requests.setdefault(key, {"meshes": [], "roles": []})
            if source.name not in request["meshes"]:
                request["meshes"].append(source.name)
            if mesh_record["role"] not in request["roles"]:
                request["roles"].append(mesh_record["role"])

    plans = []
    for (bundle, name, uv_name), request in sorted(requests.items()):
        material = material_records.get((bundle, name))
        if not material:
            raise IntegrationError(f"No source material metadata for {(bundle, name)}")
        floats = _pairs(material["float_properties"])
        colors = _pairs(material["color_properties"])
        textures = []
        for reference in material["texture_references"]:
            bundle_name = bundle if reference.get("internal_texture_name") else reference.get("resolved_texture_bundle")
            texture = texture_records.get((bundle_name, reference["texture_path_id"]))
            if not texture:
                raise IntegrationError(f"Unresolved texture PathID {reference['texture_path_id']} for material {name}")
            exported = texture.get("exported_files", [])
            if not exported:
                raise IntegrationError(f"No exported PNG for {texture['name']} used by {name}")
            path = extraction_root / exported[0]
            if not path.is_file():
                raise IntegrationError(f"Texture file does not exist: {path}")
            property_name = reference["property"]
            if property_name == "_MainTex":
                role = "base_color"
            elif property_name == "_MainTexAlpha":
                role = "alpha_mask"
            else:
                role = "unmapped_source_texture"
            textures.append({
                "property": property_name,
                "role": role,
                "name": texture["name"],
                "path": str(path),
                "path_id": texture["path_id"],
                "bundle": bundle_name,
                "scale": reference["scale"],
                "offset": reference["offset"],
                "color_space_raw": texture.get("color_space_raw"),
                "source_file_sha256": sha256(path),
                "source_file_size_bytes": path.stat().st_size,
            })
        if not any(texture["role"] == "base_color" for texture in textures):
            raise IntegrationError(f"Material {name} lacks a documented _MainTex")
        mode = floats.get("_Mode", 0.0)
        keywords = material.get("shader_keywords") or ""
        zwrite = floats.get("_ZWrite", 1.0)
        if mode == 1.0 and zwrite != 0.0 and "_ALPHAPREMULTIPLY_ON" not in keywords:
            raise IntegrationError(
                f"Material {name} uses Unity cutout mode (_Mode=1); alpha-clip reconstruction is not implemented or verified"
            )
        transparent = bool(mode >= 1.0 or zwrite == 0.0 or "_ALPHAPREMULTIPLY_ON" in keywords)
        if transparent and not any(texture["role"] == "alpha_mask" for texture in textures):
            raise IntegrationError(f"Transparent material {name} lacks a verified separate alpha source; refusing to reuse color alpha blindly")
        plans.append({
            "bundle": bundle,
            "name": name,
            "uv_name": uv_name,
            "meshes": sorted(request["meshes"]),
            "roles": sorted(request["roles"]),
            "shader": material["shader_name"],
            "shader_keywords": material.get("shader_keywords") or "",
            "source_json_path": material["json_path"],
            "floats": floats,
            "colors": colors,
            "base_color": _color(colors.get("_Color") or colors.get("_CharaColor")),
            "metallic": floats.get("_Metallic"),
            "glossiness": floats.get("_Glossiness"),
            "roughness_approximation": 1.0 - floats["_Glossiness"] if "_Glossiness" in floats else None,
            "mode": mode,
            "zwrite": floats.get("_ZWrite"),
            "src_blend": floats.get("_SrcBlend"),
            "dst_blend": floats.get("_DstBlend"),
            "transparent": transparent,
            "requested_surface_render_method": "BLENDED" if transparent else "DITHERED",
            "textures": textures,
            "unmapped_features": [
                "Cygames toon lighting, rim, outline, stencil, height-light and custom specular semantics",
                "Unity Animator/muscle behavior is unrelated to material node reconstruction",
                "Principled roughness is only a preview approximation from 1 - _Glossiness",
            ],
        })
    return {
        "material_count": len(plans),
        "body_bundle": body_bundle,
        "head_bundle": head_bundle,
        "materials": plans,
        "policy": "Reconstruct only documented base color, _MainTex, separate alpha masks, _Metallic, _Glossiness and transparent/opaque mode; preserve all other properties as metadata without inventing mappings",
    }


def _load_image(path: str, color_space: str, cache: dict | None = None) -> bpy.types.Image:
    key = (path, color_space)
    if cache is not None and key in cache:
        return cache[key]
    image = bpy.data.images.load(path, check_existing=False)
    image.colorspace_settings.name = color_space
    image.pack()
    if cache is not None:
        cache[key] = image
    return image


def _alpha_channel(image: bpy.types.Image) -> str:
    pixels = list(image.pixels)
    if image.channels < 4:
        return "Color"
    alpha_values = pixels[3::4]
    if len(set(alpha_values)) > 1:
        return "Alpha"
    rgb_equal = all(
        abs(pixels[index] - pixels[index + 1]) < 1e-8 and abs(pixels[index] - pixels[index + 2]) < 1e-8
        for index in range(0, len(pixels), 4)
    )
    return "Color" if rgb_equal else "Alpha"


def _texture_node(plan: dict, texture: dict, nodes, links, uv_output, color_space: str, cache: dict | None = None):
    image = _load_image(texture["path"], color_space, cache)
    node = nodes.new("ShaderNodeTexImage")
    node.image = image
    node.label = f"{texture['property']} / {texture['name']}"
    vector_output = uv_output
    scale = texture["scale"]
    offset = texture["offset"]
    if scale != {"x": 1.0, "y": 1.0} or offset != {"x": 0.0, "y": 0.0}:
        mapping = nodes.new("ShaderNodeMapping")
        mapping.inputs["Scale"].default_value = (scale["x"], scale["y"], 1.0)
        mapping.inputs["Location"].default_value = (offset["x"], offset["y"], 0.0)
        links.new(uv_output, mapping.inputs["Vector"])
        vector_output = mapping.outputs["Vector"]
    links.new(vector_output, node.inputs["Vector"])
    return node, image


def reconstruct_materials(mesh_records: list[dict], material_plan: dict, prefix: str) -> dict:
    plans = {(item["bundle"], item["name"], item["uv_name"]): item for item in material_plan["materials"]}
    body_bundle = material_plan.get("body_bundle")
    head_bundle = material_plan.get("head_bundle")
    instances = {}
    image_cache = {}
    changes = []
    texture_sources = {}
    for record in mesh_records:
        source = record["source"]
        integrated = record["integrated"]
        role = record["role"]
        if role in BODY_ROLES:
            bundle = body_bundle
        elif role in HEAD_ROLES:
            bundle = head_bundle
        else:
            raise IntegrationError(f"Mesh {source.name!r} has an unsupported integration role: {role!r}")
        if not bundle:
            raise IntegrationError(f"Material plan does not declare the bundle for role {role!r}")
        slot_changes = []
        for index, slot in enumerate(source.material_slots):
            source_material = slot.material
            if source_material is None:
                raise IntegrationError(f"Mesh {source.name!r} slot {index} has no source material")
            uv_name = source.data.uv_layers[0].name
            key = (bundle, source_material.name, uv_name)
            plan = plans.get(key)
            if not plan:
                raise IntegrationError(f"No reconstruction plan for {source.name} slot {index}: {source_material.name}")
            for texture in plan["textures"]:
                texture_sources[texture["path"]] = texture["source_file_sha256"]
            if key not in instances:
                material = bpy.data.materials.new(f"{prefix}_{source_material.name}")
                material.use_nodes = True
                nodes = material.node_tree.nodes
                links = material.node_tree.links
                nodes.clear()
                output = nodes.new("ShaderNodeOutputMaterial")
                principled = nodes.new("ShaderNodeBsdfPrincipled")
                color = plan["base_color"]
                material.diffuse_color = color
                principled.inputs["Base Color"].default_value = color
                principled.inputs["Alpha"].default_value = color[3]
                if plan["metallic"] is not None:
                    principled.inputs["Metallic"].default_value = plan["metallic"]
                if plan["roughness_approximation"] is not None:
                    principled.inputs["Roughness"].default_value = plan["roughness_approximation"]
                surface_property = material.bl_rna.properties.get("surface_render_method")
                requested = plan["requested_surface_render_method"]
                if surface_property and requested in {item.identifier for item in surface_property.enum_items}:
                    material.surface_render_method = requested
                links.new(principled.outputs["BSDF"], output.inputs["Surface"])

                uv = nodes.new("ShaderNodeUVMap")
                uv.uv_map = plan["uv_name"]
                main_texture = next(texture for texture in plan["textures"] if texture["role"] == "base_color")
                main_node, main_image = _texture_node(plan, main_texture, nodes, links, uv.outputs["UV"], "sRGB", image_cache)
                multiply = nodes.new("ShaderNodeMixRGB")
                multiply.blend_type = "MULTIPLY"
                multiply.inputs[0].default_value = 1.0
                multiply.inputs[2].default_value = color
                links.new(main_node.outputs["Color"], multiply.inputs[1])
                links.new(multiply.outputs[0], principled.inputs["Base Color"])
                alpha_evidence = None
                alpha_image = None
                alpha_description = None
                if plan["transparent"]:
                    alpha_texture = next(texture for texture in plan["textures"] if texture["role"] == "alpha_mask")
                    alpha_node, alpha_image = _texture_node(plan, alpha_texture, nodes, links, uv.outputs["UV"], "Non-Color", image_cache)
                    channel = _alpha_channel(alpha_image)
                    alpha_evidence = {
                        "selected_output": channel,
                        "reason": "RGB grayscale with constant image alpha" if channel == "Color" else "varying alpha or non-grayscale RGB",
                        "image_size": list(alpha_image.size),
                        "image_channels": alpha_image.channels,
                    }
                    if channel == "Color":
                        bw = nodes.new("ShaderNodeRGBToBW")
                        links.new(alpha_node.outputs["Color"], bw.inputs[0])
                        alpha_value = bw.outputs[0]
                        alpha_description = "RGBToBW(_MainTexAlpha [Non-Color]) * _Color.a -> Principled Alpha"
                    else:
                        alpha_value = alpha_node.outputs["Alpha"]
                        alpha_description = "_MainTexAlpha.Alpha [Non-Color] * _Color.a -> Principled Alpha"
                    alpha_multiply = nodes.new("ShaderNodeMath")
                    alpha_multiply.operation = "MULTIPLY"
                    alpha_multiply.inputs[1].default_value = color[3]
                    links.new(alpha_value, alpha_multiply.inputs[0])
                    links.new(alpha_multiply.outputs[0], principled.inputs["Alpha"])
                material["integration_source_material"] = source_material.name
                material["integration_source_bundle"] = plan["bundle"]
                material["unity_shader"] = plan["shader"]
                material["unity_source_json"] = plan["source_json_path"]
                material["unity_float_properties"] = json.dumps(plan["floats"], sort_keys=True)
                material["unity_color_properties"] = json.dumps(plan["colors"], sort_keys=True)
                material["integration_unmapped_features"] = json.dumps(plan["unmapped_features"])
                instances[key] = {
                    "material": material,
                    "main_image": main_image,
                    "alpha_image": alpha_image,
                    "alpha_evidence": alpha_evidence,
                    "alpha_description": alpha_description,
                    "plan": plan,
                }
            instance = instances[key]
            integrated.material_slots[index].material = instance["material"]
            slot_changes.append({
                "slot": index,
                "source_material": source_material.name,
                "integrated_material": instance["material"].name,
                "uv_map": key[2],
            })
        changes.append({
            "source_mesh": source.name,
            "integrated_mesh": integrated.name,
            "slots": slot_changes,
        })

    texture_checks = []
    for path_text, expected_hash in sorted(texture_sources.items()):
        path = Path(path_text)
        actual_hash = sha256(path) if path.is_file() else None
        texture_checks.append({
            "path": path_text,
            "expected_sha256": expected_hash,
            "actual_sha256": actual_hash,
            "unmodified": actual_hash == expected_hash,
        })

    def material_record(key, value):
        material = value["material"]
        plan = value["plan"]
        image_nodes = [node for node in material.node_tree.nodes if node.type == "TEX_IMAGE" and node.image]
        return {
            "source_material": key[1],
            "integrated_material": material.name,
            "source_bundle": key[0],
            "uv_map": key[2],
            "shader": plan["shader"],
            "source_json_path": plan["source_json_path"],
            "base_color": plan["base_color"],
            "metallic": plan["metallic"],
            "glossiness": plan["glossiness"],
            "roughness_approximation": plan["roughness_approximation"],
            "transparent": plan["transparent"],
            "requested_surface_render_method": plan["requested_surface_render_method"],
            "surface_render_method": material.surface_render_method if hasattr(material, "surface_render_method") else None,
            "mappings": {
                "base_color": "_MainTex [sRGB] * _Color -> Principled Base Color",
                "metallic": "_Metallic -> Principled Metallic" if plan["metallic"] is not None else None,
                "roughness": "1 - _Glossiness -> Principled Roughness (preview approximation)" if plan["roughness_approximation"] is not None else None,
                "alpha": value["alpha_description"],
            },
            "alpha_evidence": value["alpha_evidence"],
            "image_nodes": [
                {
                    "node": node.name,
                    "image": node.image.name,
                    "label": node.label,
                    "colorspace": node.image.colorspace_settings.name,
                    "packed": bool(node.image.packed_file),
                    "size": list(node.image.size),
                }
                for node in image_nodes
            ],
            "packed_images": sorted({node.image.name for node in image_nodes if node.image.packed_file}),
            "source_textures": [
                {
                    "property": texture["property"],
                    "role": texture["role"],
                    "name": texture["name"],
                    "bundle": texture["bundle"],
                    "path_id": texture["path_id"],
                    "source_file_sha256": texture["source_file_sha256"],
                    "color_space_raw": texture["color_space_raw"],
                }
                for texture in plan["textures"]
            ],
            "unmapped_features": plan["unmapped_features"],
        }

    return {
        "mesh_material_changes": changes,
        "material_instances": [material_record(key, value) for key, value in sorted(instances.items())],
        "source_materials_modified": False,
        "source_texture_files": texture_checks,
        "source_texture_files_unmodified": all(item["unmodified"] for item in texture_checks),
        "image_datablock_count": len(image_cache),
    }
