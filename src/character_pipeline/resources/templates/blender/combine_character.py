#!/usr/bin/env python3
"""Coordinator M7 Blender 5.3 script (adapted copy of M6 combine script): build combined canonical-armature character
from a verified combined-import .blend, validate integrity, save a fresh
.blend, and export a Unity-target FBX. Reuses read-only M1 integration helpers
for attachment alignment and canonical bone consolidation.

Run:
  blender-5.3 --background <combined.blend> --python m7_combine_character_blender.py -- \
    --prefix GoP_HQ --body-name md_body2609_hq --head-name md_chr0174_2609_hq \
    --out-blend <new.blend> --out-fbx <new.fbx> --report <report.json>
"""
from __future__ import annotations
import argparse, collections, hashlib, json, math, sys
from pathlib import Path
import bpy
from mathutils import Matrix, Vector

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from report_utils import canonical_export_settings
from integration.armature_integrator import analyze_armatures, consolidate_armature
from integration.mesh_integrator import create_integrated_copy
from integration.common import matrix_delta, matrix_values

def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1<<20), b''): h.update(b)
    return h.hexdigest()

def parse_args():
    argv = sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument('--prefix', required=True)
    ap.add_argument('--body-name', required=True)
    ap.add_argument('--head-name', required=True)
    ap.add_argument('--attachment-bone', default='Neck')
    ap.add_argument('--out-blend', required=True)
    ap.add_argument('--out-fbx', required=True)
    ap.add_argument('--report', required=True)
    return ap.parse_args(argv)

def mesh_snapshot(obj):
    import struct
    mesh = obj.data
    # vertex coordinates local, polygons, materials, uv, vertex groups/weights
    h_coords = hashlib.sha256()
    for v in mesh.vertices:
        x, y, z = v.co
        h_coords.update(struct.pack('<3d', round(float(x), 9), round(float(y), 9), round(float(z), 9)))
    groups = {g.index: g.name for g in obj.vertex_groups}
    h_weights = hashlib.sha256()
    vertices_with_weights = 0
    max_influences = 0
    for v in mesh.vertices:
        row = sorted((groups[g.group], round(float(g.weight), 9)) for g in v.groups if g.weight != 0.0)
        if row:
            vertices_with_weights += 1
        if len(row) > max_influences:
            max_influences = len(row)
        h_weights.update(struct.pack('<I', len(row)))
        for name, weight in row:
            name_bytes = name.encode('utf-8')
            h_weights.update(struct.pack('<I', len(name_bytes)))
            h_weights.update(name_bytes)
            h_weights.update(struct.pack('<d', weight))
    uv_hashes = []
    for layer in mesh.uv_layers:
        h = hashlib.sha256()
        for d in layer.data:
            h.update(struct.pack('<2d', round(float(d.uv.x), 9), round(float(d.uv.y), 9)))
        uv_hashes.append(h.hexdigest())
    material_counts = collections.Counter(p.material_index for p in mesh.polygons)
    return {
        'name': obj.name, 'mesh_name': mesh.name,
        'vertex_count': len(mesh.vertices), 'edge_count': len(mesh.edges), 'polygon_count': len(mesh.polygons),
        'triangle_count': sum(max(0, len(p.vertices)-2) for p in mesh.polygons),
        'material_slots': [m.name if m else None for m in mesh.materials],
        'polygon_material_index_counts': {str(i): material_counts.get(i, 0) for i in sorted(material_counts)},
        'uv_layer_count': len(mesh.uv_layers), 'uv_hashes': uv_hashes,
        'vertex_group_count': len(obj.vertex_groups),
        'vertex_groups': [g.name for g in obj.vertex_groups],
        'weights_sha256': h_weights.hexdigest(),
        'weights_nonzero_summary': {'vertices_with_weights': vertices_with_weights, 'max_influences': max_influences},
        'coords_sha256': h_coords.hexdigest(),
        'shape_key_count': len(mesh.shape_keys.key_blocks) if mesh.shape_keys else 0,
        'modifiers': [{'name': m.name, 'type': m.type, 'object': getattr(m, 'object', None).name if getattr(m, 'object', None) else None} for m in obj.modifiers],
    }

def evaluated_world_vertices(obj):
    deps = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(deps)
    em = ev.to_mesh()
    mw = obj.matrix_world
    verts = [mw @ v.co for v in em.vertices]
    ev.to_mesh_clear()
    return verts

def run_combine(prefix, body_name, head_name, attachment_bone='Neck',
                out_blend=None, out_fbx=None, report=None, source_blend=None):
    out_blend = Path(out_blend); out_fbx = Path(out_fbx); report_p = Path(report)
    for p in (out_blend, out_fbx, report_p):
        if p.exists(): raise SystemExit(f'Refusing to overwrite {p}')
    for p in (out_blend.parent, out_fbx.parent, report_p.parent): p.mkdir(parents=True, exist_ok=True)
    source_blend = str(source_blend) if source_blend is not None else bpy.data.filepath
    if not source_blend: raise SystemExit('No blend loaded')
    scene = bpy.context.scene
    body = bpy.data.objects.get(body_name)
    head = bpy.data.objects.get(head_name)
    if not body or body.type != 'ARMATURE': raise SystemExit(f'Body armature not found: {body_name}')
    if not head or head.type != 'ARMATURE': raise SystemExit(f'Head armature not found: {head_name}')

    # Snapshot source objects and world-space vertices.
    source_objs = {}
    for arm, label in ((body,'body'),(head,'head')):
        source_objs[label] = []
        for child in arm.children_recursive if hasattr(arm, 'children_recursive') else list(arm.children):
            if child.type == 'MESH':
                source_objs[label].append((child, mesh_snapshot(child), evaluated_world_vertices(child)))

    plan = analyze_armatures(body, head, attachment_bone, tolerance=1e-5)
    copy_res = create_integrated_copy(scene, body, head, plan['alignment'], prefix)
    arm_res = consolidate_armature(copy_res['canonical'], head, plan)
    bpy.context.view_layer.update()

    canonical = copy_res['canonical']
    # Validate copied meshes vs source: mesh data/weights unchanged; world geometry aligned as intended.
    mesh_checks = []
    align_world = Matrix(plan['alignment']['world_matrix'])
    for label, records in source_objs.items():
        for source_mesh, before, src_world_verts in records:
            copied = None
            for cand in copy_res['copies'].values():
                if cand.get('integration_source_object') == source_mesh.name and cand.type == 'MESH':
                    copied = cand; break
            if copied is None:
                raise SystemExit(f'Copied mesh missing for {source_mesh.name}')
            after = mesh_snapshot(copied)
            # mesh-level arrays should be identical except name/modifier armature object
            data_ok = all(before[k] == after[k] for k in ['vertex_count','edge_count','polygon_count','triangle_count','material_slots','polygon_material_index_counts','uv_layer_count','uv_hashes','vertex_group_count','vertex_groups','weights_sha256','weights_nonzero_summary','coords_sha256','shape_key_count'])
            expected_transform = align_world if label == 'head' else Matrix.Identity(4)
            actual_world_verts = evaluated_world_vertices(copied)
            max_err = max(((expected_transform @ sv) - av).length for sv, av in zip(src_world_verts, actual_world_verts)) if actual_world_verts else None
            arm_mods = [m for m in copied.modifiers if m.type == 'ARMATURE']
            mods_ok = len(arm_mods) >= 1 and all(m.object == canonical for m in arm_mods)
            mesh_checks.append({
                'label': label, 'source_mesh': source_mesh.name, 'integrated_mesh': copied.name,
                'mesh_data_preserved_ignoring_name_and_armature_target': data_ok,
                'source_snapshot': {k: before[k] for k in ['vertex_count','polygon_count','triangle_count','material_slots','uv_layer_count','vertex_group_count','shape_key_count']},
                'integrated_snapshot': {k: after[k] for k in ['vertex_count','polygon_count','triangle_count','material_slots','uv_layer_count','vertex_group_count','shape_key_count']},
                'weights_sha256_match': before['weights_sha256'] == after['weights_sha256'],
                'coords_sha256_match': before['coords_sha256'] == after['coords_sha256'],
                'uv_hashes_match': before['uv_hashes'] == after['uv_hashes'],
                'armature_modifier_targets_canonical': mods_ok,
                'armature_modifiers': after['modifiers'],
                'max_world_vertex_error_vs_expected_alignment': max_err,
                'expected_alignment': 'head_world_alignment' if label == 'head' else 'body_unchanged',
            })
    # Choose primary meshes to export: integrated copies of source M_Body, M_Head, M_Cheek
    export_names = [f'{prefix}_Body', f'{prefix}_Head', f'{prefix}_M_Cheek']
    export_objs = [bpy.data.objects.get(n) for n in export_names]
    if any(o is None or o.type != 'MESH' for o in export_objs):
        raise SystemExit(f'Missing export meshes: {export_names}; available={list(copy_res["copies"].keys())}')
    # Verify canonical structure
    canonical_bones = set(canonical.data.bones.keys())
    expected_union = set(body.data.bones.keys()) | set(head.data.bones.keys())
    bone_names_ok = canonical_bones == expected_union
    # Parent checks body preserved vs source; added bones vs plan
    body_parent_mismatch = []
    for b in body.data.bones:
        cb = canonical.data.bones[b.name]
        p_expected = b.parent.name if b.parent else None
        p_actual = cb.parent.name if cb.parent else None
        if p_expected != p_actual: body_parent_mismatch.append((b.name,p_expected,p_actual))
    added_parent_mismatch = []
    for rec in arm_res['added_bones']:
        cb = canonical.data.bones[rec['name']]
        p_act = cb.parent.name if cb.parent else None
        if p_act != rec['parent']: added_parent_mismatch.append((rec['name'],rec['parent'],p_act))
    # Save fresh blend
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    # Export FBX with selected canonical armature + intersection meshes only
    bpy.ops.object.select_all(action='DESELECT')
    for o in [canonical] + export_objs:
        o.hide_set(False); o.hide_viewport = False; o.select_set(True)
    bpy.context.view_layer.objects.active = canonical
    export_kwargs = dict(
        filepath=str(out_fbx), use_selection=True, object_types={'ARMATURE','MESH'},
        add_leaf_bones=False, bake_anim=False, use_armature_deform_only=False,
        use_mesh_modifiers=False, mesh_smooth_type='FACE', use_tspace=True,
        path_mode='AUTO', embed_textures=False, axis_forward='-Z', axis_up='Y',
        global_scale=1.0, apply_unit_scale=True, apply_scale_options='FBX_SCALE_NONE',
        primary_bone_axis='Y', secondary_bone_axis='X', armature_nodetype='NULL',
        use_space_transform=True, bake_space_transform=False, use_custom_props=False,
    )
    result = bpy.ops.export_scene.fbx(**export_kwargs)
    fbx_exists = out_fbx.exists() and out_fbx.stat().st_size > 0
    report = {
        'schema_version': 1,
        'task': 'M8 combined canonical-armature character integration',
        'blender_version': bpy.app.version_string,
        'source_blend': source_blend,
        'source_blend_sha256': sha256(Path(source_blend)),
        'source_objects': {'body_armature': body.name, 'head_armature': head.name},
        'attachment_bone': attachment_bone,
        'alignment': plan['alignment'],
        'bone_union': {
            'body_bone_count': len(body.data.bones), 'head_bone_count': len(head.data.bones),
            'shared_bones': sorted(set(body.data.bones.keys()) & set(head.data.bones.keys())),
            'canonical_bone_count': len(canonical.data.bones),
            'bone_names_equal_source_union': bone_names_ok,
            'body_parent_mismatches': body_parent_mismatch,
            'added_parent_mismatches': added_parent_mismatch,
            'added_bone_count': arm_res['added_bone_count'],
            'added_bones': arm_res['added_bones'],
        },
        'mesh_checks': mesh_checks,
        'all_mesh_checks_passed': all(m['mesh_data_preserved_ignoring_name_and_armature_target'] and m['armature_modifier_targets_canonical'] and m['max_world_vertex_error_vs_expected_alignment'] is not None and m['max_world_vertex_error_vs_expected_alignment'] < 1e-6 for m in mesh_checks),
        'output_blend': {'path': str(out_blend), 'size_bytes': out_blend.stat().st_size, 'sha256': sha256(out_blend)},
        'fbx_export': {
            'operator_result': list(result) if isinstance(result, set) else str(result),
            'path': str(out_fbx), 'exists': fbx_exists,
            'size_bytes': out_fbx.stat().st_size if fbx_exists else 0,
            'sha256': sha256(out_fbx) if fbx_exists else None,
            'selected_objects': [o.name for o in [canonical] + export_objs],
            'export_settings': canonical_export_settings(export_kwargs),
            'note': 'Unity-side import of this Blender-exported FBX is NOT_TESTED (no Unity Editor); Blender roundtrip validation is separate.',
        },
        'status': 'PASSED' if (bone_names_ok and not body_parent_mismatch and not added_parent_mismatch and fbx_exists and all(m['mesh_data_preserved_ignoring_name_and_armature_target'] and m['armature_modifier_targets_canonical'] for m in mesh_checks)) else 'FAILED',
    }
    report_p.write_text(json.dumps(report, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')
    print(json.dumps({'status': report['status'], 'canonical_bones': len(canonical.data.bones), 'mesh_checks': [(m['integrated_mesh'], m['max_world_vertex_error_vs_expected_alignment']) for m in mesh_checks], 'fbx_size': report['fbx_export']['size_bytes'], 'blend_size': report['output_blend']['size_bytes']}, indent=2))
    return report


def main():
    args = parse_args()
    run_combine(args.prefix, args.body_name, args.head_name, args.attachment_bone,
                out_blend=args.out_blend, out_fbx=args.out_fbx, report=args.report)


if __name__ == '__main__':
    main()
