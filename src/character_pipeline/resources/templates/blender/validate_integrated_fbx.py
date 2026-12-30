#!/usr/bin/env python3
"""Roundtrip-import a coordinator-exported integrated FBX into fresh Blender 5.3
scene and validate geometry/armature/skinning/material-slot integrity.
Run: blender-5.3 --background --factory-startup --python <script> -- --fbx <path> --report <json> [--expected <json>]
"""
from __future__ import annotations
import argparse, hashlib, json, sys
from pathlib import Path
import bpy

def parse_args():
    argv = sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else []
    ap = argparse.ArgumentParser(); ap.add_argument('--fbx', required=True); ap.add_argument('--report', required=True)
    ap.add_argument('--expected-json', default='')
    ap.add_argument('--expected-bones', type=int, required=True)
    ap.add_argument('--expected-max-influences', type=int, default=2)
    ap.add_argument('--required-bone', action='append', default=[])
    return ap.parse_args(argv)

def main():
    args = parse_args(); fbx=Path(args.fbx); report_p=Path(args.report)
    if report_p.exists(): raise SystemExit(f'Refusing to overwrite {report_p}')
    report_p.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(fbx), use_anim=False)
    bpy.context.view_layer.update()
    objs=[]
    armatures=[]
    meshes=[]
    for o in bpy.data.objects:
        objs.append({'name':o.name,'type':o.type,'parent':o.parent.name if o.parent else None,
                     'scale':[round(v,9) for v in o.scale], 'rotation_euler':[round(v,9) for v in o.rotation_euler],
                     'location':[round(v,9) for v in o.location]})
        if o.type=='ARMATURE':
            armatures.append({'name':o.name,'bone_count':len(o.data.bones),'root_bones':[b.name for b in o.data.bones if b.parent is None],
                              'bones':sorted(o.data.bones.keys()),
                              'has_position': 'Position' in o.data.bones,
                              'has_eyeL': 'Eye_L' in o.data.bones,
                              'world_scale':[round(v,9) for v in o.matrix_world.to_scale()]})
        if o.type=='MESH':
            mats=[m.name if m else None for m in o.data.materials]
            mods=[{'type':m.type,'object':m.object.name if getattr(m,'object',None) else None} for m in o.modifiers]
            # weight summary
            groups={g.index:g.name for g in o.vertex_groups}
            unweighted=0; nonnorm=0; maxinf=0; used=set()
            for v in o.data.vertices:
                ws=[(groups[g.group],g.weight) for g in v.groups if g.weight>0.0]
                if not ws: unweighted+=1
                s=sum(w for _,w in ws)
                if abs(s-1.0)>1e-4: nonnorm+=1
                maxinf=max(maxinf,len(ws))
                used.update(n for n,_ in ws)
            meshes.append({'name':o.name,'mesh_name':o.data.name,'vertices':len(o.data.vertices),'edges':len(o.data.edges),'polygons':len(o.data.polygons),
                           'triangles':sum(max(0,len(p.vertices)-2) for p in o.data.polygons),
                           'materials':mats,'uv_layers':len(o.data.uv_layers),'vertex_groups':len(o.vertex_groups),
                           'used_vertex_group_count':len(used),'unweighted_vertices':unweighted,'non_normalized_vertices':nonnorm,'max_influences':maxinf,
                           'modifiers':mods,'shape_keys':len(o.data.shape_keys.key_blocks) if o.data.shape_keys else 0,
                           'parent':o.parent.name if o.parent else None})
    arm_mods_bound = []
    for m in meshes:
        arm_mods=[x for x in m['modifiers'] if x['type']=='ARMATURE' and x['object'] is not None]
        arm_mods_bound.append(len(arm_mods)>0 and any(a['name']==arm_mods[0]['object'] for a in armatures))
    required_ok = all(any(b == req for a in armatures for b in a.get('bones', [])) for req in args.required_bone)
    ok = (len(armatures)==1 and armatures[0]['bone_count']==args.expected_bones and required_ok
          and len(meshes)==3 and all(m['unweighted_vertices']==0 and m['non_normalized_vertices']==0 and m['max_influences']<=args.expected_max_influences for m in meshes)
          and all(arm_mods_bound) and all(m['shape_keys']==0 for m in meshes))
    report={'schema_version':1,'blender_version':bpy.app.version_string,'fbx':str(fbx),'fbx_sha256':hashlib.sha256(fbx.read_bytes()).hexdigest(),
            'fbx_size_bytes':fbx.stat().st_size,'objects':objs,'armatures':armatures,'meshes':meshes,
            'mesh_armature_modifiers_bound':arm_mods_bound,'expected_max_influences':args.expected_max_influences,'checks_passed':ok,'status':'PASSED' if ok else 'FAILED',
            'note':'Roundtrip validation in Blender 5.3 only; expected bones supplied per character; Unity import/path binding remains NOT_TESTED/BLOCKED.'}
    report_p.write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(json.dumps({'status':report['status'],'armatures':[(a['name'],a['bone_count']) for a in armatures],
                      'meshes':[(m['name'],m['vertices'],m['triangles'],m['materials'],m['unweighted_vertices'],m['max_influences']) for m in meshes]},indent=2))

if __name__=='__main__': main()
