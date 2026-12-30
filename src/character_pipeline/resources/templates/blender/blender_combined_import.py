"""Import head+body FBX pair into one isolated Blender 5.3 scene and save .blend.
Usage: blender-5.3 --background --python blender_combined_import.py -- --fbx1 <head> --fbx2 <body> --blend <abs new> --json <abs new> --label <name>"""
import bpy, sys, json, os, hashlib
from pathlib import Path


def _sha_path(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(1 << 20), b''):
            h.update(c)
    return h.hexdigest()


def run_import(fbx1_path, fbx2_path, blend_path, outjson_path, label):
    fbx1 = str(Path(fbx1_path).resolve()); fbx2 = str(Path(fbx2_path).resolve())
    blend = str(Path(blend_path).resolve()); outjson = str(Path(outjson_path).resolve())
    for p in (blend, outjson):
        if os.path.exists(p): raise SystemExit(f'Refusing to overwrite: {p}')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=fbx1, use_anim=False)
    bpy.ops.import_scene.fbx(filepath=fbx2, use_anim=False)
    bpy.context.view_layer.update()
    rep = {'label': label, 'blender_version': bpy.app.version_string,
           'fbx1': fbx1, 'fbx1_sha256': _sha_path(fbx1), 'fbx2': fbx2, 'fbx2_sha256': _sha_path(fbx2),
           'import_operator': 'two sequential bpy.ops.import_scene.fbx(filepath=..., use_anim=False) into one scene',
           'objects': [], 'armatures': [], 'name_collisions_suffixed': [o.name for o in bpy.data.objects if '.0' in o.name]}
    for o in sorted(bpy.data.objects, key=lambda x: x.name):
        rep['objects'].append({'name': o.name, 'type': o.type, 'parent': o.parent.name if o.parent else None,
            'data': o.data.name if o.data else None, 'scale': [round(float(x), 8) for x in o.scale],
            'location': [round(float(x), 8) for x in o.location],
            'modifiers': [{'type': m.type, 'object': getattr(m, 'object', None).name if getattr(m, 'object', None) else None} for m in o.modifiers]})
    for a in bpy.data.armatures:
        rep['armatures'].append({'data_name': a.name, 'bone_count': len(a.bones), 'roots': sorted(b.name for b in a.bones if b.parent is None)})
    for me in bpy.data.meshes:
        rep.setdefault('meshes', []).append({'data_name': me.name, 'vertices': len(me.vertices), 'polygons': len(me.polygons)})
    me_obj = [o for o in bpy.data.objects if o.type == 'MESH']
    rep['mesh_objects'] = sorted(o.name for o in me_obj)
    rep['armature_objects'] = sorted(o.name for o in bpy.data.objects if o.type == 'ARMATURE')
    rep['armature_modifier_binding'] = {o.name: [m.object.name if m.object else None for m in o.modifiers if m.type == 'ARMATURE'] for o in me_obj}
    os.makedirs(os.path.dirname(blend), exist_ok=True)
    res = bpy.ops.wm.save_as_mainfile(filepath=blend, check_existing=False)
    rep['blend_saved'] = {'path': blend, 'save_result': sorted(res), 'sha256': _sha_path(blend), 'size_bytes': os.path.getsize(blend)}
    os.makedirs(os.path.dirname(outjson), exist_ok=True)
    with open(outjson, 'w') as f: json.dump(rep, f, indent=1)
    print('WROTE', outjson, rep['armature_objects'], rep['mesh_objects'])
    return rep


def main():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    def arg(n): return argv[argv.index(n) + 1]
    run_import(arg('--fbx1'), arg('--fbx2'), arg('--blend'), arg('--json'), arg('--label'))


if __name__ == '__main__':
    main()
