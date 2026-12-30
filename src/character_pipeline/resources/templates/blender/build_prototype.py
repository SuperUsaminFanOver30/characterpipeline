"""M8 Blender 5.3 prototype builder: build preview blend, actions, pose validation, optional previews.
Usage: blender --background --python build_prototype.py -- --input-blend ... --out-blend ... --out-report ... --config ..."""
import bpy, sys, json, math, hashlib, os
from pathlib import Path
from mathutils import Vector, Matrix

def arg(name):
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    return argv[argv.index(name) + 1]

def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

def qnorm(q):
    l = math.sqrt(sum(v * v for v in q)); return [v / l for v in q] if l else [0, 0, 0, 1]

def qmat(q):
    x, y, z, w = qnorm(q)
    return [[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
            [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
            [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]]

def qfrommat(m):
    tr = m[0][0]+m[1][1]+m[2][2]
    if tr > 0:
        s = math.sqrt(tr+1)*2; w=.25*s; x=(m[2][1]-m[1][2])/s; y=(m[0][2]-m[2][0])/s; z=(m[1][0]-m[0][1])/s
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1+m[0][0]-m[1][1]-m[2][2])*2; w=(m[2][1]-m[1][2])/s; x=.25*s; y=(m[0][1]+m[1][0])/s; z=(m[0][2]+m[2][0])/s
    elif m[1][1] > m[2][2]:
        s = math.sqrt(1+m[1][1]-m[0][0]-m[2][2])*2; w=(m[0][2]-m[2][0])/s; x=(m[0][1]+m[1][0])/s; y=.25*s; z=(m[1][2]+m[2][1])/s
    else:
        s = math.sqrt(1+m[2][2]-m[0][0]-m[1][1])*2; w=(m[1][0]-m[0][1])/s; x=(m[0][2]+m[2][0])/s; y=(m[1][2]+m[2][1])/s; z=.25*s
    return qnorm([x, y, z, w])

def rot_to_blender(q):
    r = qmat(q); S = (-1., 1., 1.)
    sr = [[S[i]*r[i][j] for j in range(3)] for i in range(3)]
    rc = [[sr[i][j]*S[j] for j in range(3)] for i in range(3)]
    return qfrommat(rc)

def delta_loc(pos, rest):
    S = (-1., 1., 1.); return [S[i]*(float(pos[i])-float(rest[i])) for i in range(3)]

def q_wxyz(q): return [q[3], q[0], q[1], q[2]]

def main():
    inp = arg('--input-blend'); out_blend = arg('--out-blend'); out_report = arg('--out-report'); cfg_path = arg('--config')
    preview_dir = arg('--preview-dir'); preview_plan_path = arg('--preview-plan')
    for p in (out_blend, out_report):
        if os.path.exists(p): raise SystemExit(f'Refusing to overwrite {p}')
    cfg = json.loads(Path(cfg_path).read_text())
    inv = json.loads(Path(arg('--anim-inventory')).read_text()); mp = json.loads(Path(arg('--anim-mapping')).read_text())
    pose = json.loads(Path(arg('--pose-data')).read_text())
    tex_dir = Path(arg('--texture-dir')); preview_plan = json.loads(Path(preview_plan_path).read_text())
    prefix = cfg['geometry']['variant_prefixes']['hq'] + '_'
    bpy.ops.wm.open_mainfile(filepath=str(inp), load_ui=False, use_scripts=False)
    scene = bpy.context.scene; scene.render.fps = 60; scene.render.fps_base = 1.0
    armature = bpy.data.objects[prefix + 'Canonical_Armature']
    meshes = sorted([o for o in bpy.data.objects if o.type == 'MESH' and o.name.startswith(prefix)], key=lambda o: o.name)
    keep = {armature.name} | {o.name for o in meshes}
    for o in list(bpy.data.objects):
        if o.name not in keep: bpy.data.objects.remove(o, do_unlink=True)
    def tex_path(name):
        p = tex_dir / (name + '.png')
        return p if p.exists() else None
    def make_mat(name, diffuse, alpha):
        mat = bpy.data.materials.get(name) or bpy.data.materials.new(name); mat.use_nodes = True
        nt = mat.node_tree; nt.nodes.clear()
        out = nt.nodes.new('ShaderNodeOutputMaterial'); bsdf = nt.nodes.new('ShaderNodeBsdfPrincipled')
        nt.links.new(bsdf.outputs['BSDF'], out.inputs['Surface'])
        bsdf.inputs['Roughness'].default_value = 0.75; bsdf.inputs['Metallic'].default_value = 0.0
        if diffuse:
            img = bpy.data.images.load(str(diffuse), check_existing=True); tex = nt.nodes.new('ShaderNodeTexImage'); tex.image = img
            nt.links.new(tex.outputs['Color'], bsdf.inputs['Base Color'])
            bsdf.inputs['Emission Color'].default_value = (1, 1, 1, 1); bsdf.inputs['Emission Strength'].default_value = 0.12
        if alpha:
            img2 = bpy.data.images.load(str(alpha), check_existing=True); tex2 = nt.nodes.new('ShaderNodeTexImage'); tex2.image = img2
            tex2.image.colorspace_settings.name = 'Non-Color'; nt.links.new(tex2.outputs['Color'], bsdf.inputs['Alpha'])
        return mat
    mat_notes = []
    preview_material_cache = {}
    for o in meshes:
        for i, slot in enumerate(o.material_slots):
            src = slot.material.name if slot.material else None
            plan = preview_plan.get(src)
            if plan:
                dp = tex_path(plan['diffuse']) if plan.get('diffuse') else None
                ap = tex_path(plan['alpha']) if plan.get('alpha') else None
                cache_key = (src, str(dp) if dp else None, str(ap) if ap else None)
                m = preview_material_cache.get(cache_key)
                if m is None:
                    m = make_mat(src + '__M8Preview', dp, ap)
                    preview_material_cache[cache_key] = m
                slot.material = m
                mat_notes.append({'mesh': o.name, 'slot_index': i, 'source_material_name': src, 'preview_material': m.name,
                                  'diffuse_texture': str(dp), 'alpha_texture': str(ap),
                                  'note': 'Simple Principled preview approximation; not original Unity shader behavior.'})
    clips = {c['name']: c for c in inv['clips']}
    def reset_pose(update=True):
        if armature.animation_data: armature.animation_data.action = None
        for pb in armature.pose.bones:
            pb.rotation_mode = 'QUATERNION'; pb.location = (0, 0, 0); pb.rotation_quaternion = (1, 0, 0, 0); pb.scale = (1, 1, 1)
        if update:
            bpy.context.view_layer.update()
    def mesh_verts():
        dg = bpy.context.evaluated_depsgraph_get(); out = {}
        for o in meshes:
            ev = o.evaluated_get(dg); me = ev.to_mesh(); out[o.name] = [ev.matrix_world @ v.co for v in me.vertices]; ev.to_mesh_clear()
        return out
    def add_constant_curve(cb, data_path, index, group_name, value):
        fc = cb.fcurves.new(data_path=data_path, index=index, group_name=group_name)
        fc.keyframe_points.add(2)
        kp0 = fc.keyframe_points[0]; kp1 = fc.keyframe_points[1]
        kp0.co = (1.0, float(value)); kp0.interpolation = 'CONSTANT'
        kp1.co = (2.0, float(value)); kp1.interpolation = 'CONSTANT'
        fc.update()
        return fc
    reset_pose(); rest = mesh_verts()
    actions = {}; errors = []
    for cname in sorted(clips):
        c = clips[cname]
        act = bpy.data.actions.new(cfg['run_name'].upper() + '_' + cname); act.use_fake_user = True
        act['m8_clip_name'] = cname; act['m8_definition_sha256'] = c['definition_sha256']
        if hasattr(act, 'use_frame_range'): act.use_frame_range = True; act.frame_start = 1.0; act.frame_end = 2.0
        slot = act.slots.new(id_type='OBJECT', name=armature.name); layer = act.layers.new('Layer'); strip = layer.strips.new(type='KEYFRAME')
        cb = strip.channelbag(slot, ensure=True)
        for t in c['value_analysis']['targets']:
            leaf = t['leaf_name']
            if leaf not in armature.pose.bones: errors.append(f'{cname}: missing bone {leaf}'); continue
            loc = delta_loc(t['position_unity'], t['rest_position_unity']); qw = q_wxyz(rot_to_blender(t['rotation_xyzw_unity']))
            for idx in range(3):
                add_constant_curve(cb, f'pose.bones["{leaf}"].location', idx, leaf, loc[idx])
            for idx in range(4):
                add_constant_curve(cb, f'pose.bones["{leaf}"].rotation_quaternion', idx, leaf, qw[idx])
            if 'scale_unity' in t:
                for idx in range(3):
                    add_constant_curve(cb, f'pose.bones["{leaf}"].scale', idx, leaf, t['scale_unity'][idx])
        actions[cname] = act
    def set_action(name):
        reset_pose(update=False)
        if name != 'neutral_rest':
            act = actions[name]
            if armature.animation_data is None: armature.animation_data_create()
            armature.animation_data.action = act; armature.animation_data.action_slot = act.slots[0]
        scene.frame_set(1); bpy.context.view_layer.update()
    reps = ['neutral_rest'] + [r for r in cfg['animation']['representative_clips'] if r in actions]
    val_records = []; pose_sigs = {}
    for name in reps:
        set_action(name); v = mesh_verts(); disp = {}
        for o in meshes:
            ds = [(v[o.name][i] - rest[o.name][i]).length for i in range(len(v[o.name]))]
            disp[o.name] = {'max_displacement_world': max(ds) if ds else 0.0, 'mean_displacement_world': (sum(ds)/len(ds)) if ds else 0.0,
                            'vertices_displaced_gt_1e-6': sum(d > 1e-6 for d in ds)}
        total = max((d['max_displacement_world'] for d in disp.values()), default=0.0)
        state = [[round(float(x), 7) for x in list(armature.pose.bones[b.name].location) + list(armature.pose.bones[b.name].rotation_quaternion)] for b in armature.data.bones if b.name in armature.pose.bones]
        sig = hashlib.sha256(json.dumps(state, separators=(',', ':')).encode()).hexdigest(); pose_sigs[name] = sig
        expect_rest = (name == 'neutral_rest') or clips.get(name, {}).get('value_analysis', {}).get('rest_equivalent', False)
        ok = (total < 1e-6) if expect_rest else (total > 1e-7)
        val_records.append({'pose': name, 'rest_equivalent': expect_rest, 'status': 'PASSED' if ok else 'FAILED', 'mesh_displacement': disp,
                            'max_displacement_world': total, 'pose_signature_sha256': sig})
    non_rest = [r['pose'] for r in val_records if not r['rest_equivalent']]
    distinct = {}
    for i in range(len(non_rest)):
        for j in range(i + 1, len(non_rest)):
            distinct[f'{non_rest[i]}__vs__{non_rest[j]}'] = pose_sigs[non_rest[i]] != pose_sigs[non_rest[j]]
    previews = []; render_error = None
    if cfg['blender'].get('render_previews', False):
        try:
            scene.render.engine = 'BLENDER_EEVEE'; res = int(cfg['blender'].get('preview_resolution', 512))
            scene.render.resolution_x = res; scene.render.resolution_y = res; scene.render.resolution_percentage = 100
            scene.render.image_settings.file_format = 'PNG'
            if scene.world is None: scene.world = bpy.data.worlds.new('M8_World')
            scene.world.use_nodes = True; bg = scene.world.node_tree.nodes.get('Background')
            bg.inputs[0].default_value = (0.06, 0.06, 0.07, 1); bg.inputs[1].default_value = 1.0
            allpts = [p for arr in rest.values() for p in arr]
            mn = Vector((min(p.x for p in allpts), min(p.y for p in allpts), min(p.z for p in allpts)))
            mx = Vector((max(p.x for p in allpts), max(p.y for p in allpts), max(p.z for p in allpts)))
            center = (mn + mx) * 0.5; size = max((mx - mn).x, (mx - mn).y, (mx - mn).z)
            camd = bpy.data.cameras.new('M8_PreviewCam'); cam = bpy.data.objects.new('M8_PreviewCam', camd); scene.collection.objects.link(cam); scene.camera = cam
            camd.type = 'ORTHO'; camd.ortho_scale = size * 1.15; camd.clip_start = size * 0.01; camd.clip_end = size * 50.0
            for nm, rot, energy in [('M8_Key', (math.radians(55), 0, math.radians(-30)), 3.0), ('M8_Fill', (math.radians(75), 0, math.radians(50)), 1.5)]:
                ld = bpy.data.lights.new(nm, 'SUN'); ld.energy = energy; lo = bpy.data.objects.new(nm, ld); scene.collection.objects.link(lo); lo.rotation_euler = rot
            Path(preview_dir).mkdir(parents=True, exist_ok=True)
            for idx, pose_name in enumerate(cfg['blender']['preview_poses']):
                if pose_name not in actions: continue
                set_action(pose_name)
                view = 'three_quarter' if idx == len(cfg['blender']['preview_poses']) - 1 else 'front'
                cam_pos = center + (Vector((size * 1.4, -size * 1.8, 0.08 * size)) if view == 'three_quarter' else Vector((0, -size * 2.2, 0.04 * size)))
                cam.location = cam_pos; cam.rotation_euler = (center + Vector((0, 0, 0.02 * size)) - cam_pos).to_track_quat('-Z', 'Y').to_euler()
                fn = f'preview_{idx:02d}.png'; scene.render.filepath = str(Path(preview_dir) / fn); bpy.ops.render.render(write_still=True)
                previews.append({'pose': cfg['blender']['preview_poses'][idx], 'view': view, 'file': fn})
        except Exception as e:
            render_error = str(e)
    set_action('neutral_rest')
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    status = 'PASSED' if all(r['status'] == 'PASSED' for r in val_records) and all(distinct.values()) and not errors else 'FAILED'
    report = {'schema_version': 1, 'stage': '06_blender', 'status': status, 'blender_version': bpy.app.version_string,
              'source_blend': str(inp), 'output_blend': str(out_blend), 'output_blend_sha256': sha(out_blend), 'output_blend_size': os.path.getsize(out_blend),
              'assets': {'armature': {'name': armature.name, 'bone_count': len(armature.data.bones), 'root_bones': [b.name for b in armature.data.bones if b.parent is None]},
                         'meshes': [{'name': o.name, 'vertices': len(o.data.vertices), 'triangles': sum(max(0, len(p.vertices)-2) for p in o.data.polygons),
                                     'material_slots': [s.material.name if s.material else None for s in o.material_slots]} for o in meshes],
                         'facial_action_count': len(actions), 'shape_keys': 0, 'preview_material_note': 'Blender Principled preview approximations only.'},
              'pose_validation': {'representative_poses': val_records, 'all_passed': all(r['status'] == 'PASSED' for r in val_records),
                                  'distinctness_checks': distinct, 'all_distinctness_passed': all(distinct.values()), 'errors': errors},
              'previews': previews, 'preview_error': render_error,
              'limitations': ['Preview materials approximate; Unity shader output NOT_TESTED.', 'Blender validation only; Unity runtime NOT_TESTED.']}
    Path(out_report).parent.mkdir(parents=True, exist_ok=True)
    Path(out_report).write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print('WROTE', out_report, status, len(actions), len(previews))

if __name__ == '__main__':
    main()
