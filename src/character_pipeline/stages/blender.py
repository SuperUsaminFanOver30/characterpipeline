from __future__ import annotations
import json, shutil
from pathlib import Path
from character_pipeline.core.util import ROOT, read_json, write_json, run_command, resource_path, resolve_config_path, remove_tree
from character_pipeline.configuration.config import is_hq_only

STAGE_ID = "06_blender"
import struct, zlib

def _strip_png_text(path: Path):
    data = path.read_bytes(); assert data[:8] == b'\x89PNG\r\n\x1a\n'
    i = 8; out = [data[:8]]
    while i < len(data):
        n = struct.unpack('>I', data[i:i+4])[0]; typ = data[i+4:i+8]; chunk = data[i:i+12+n]
        i += 12 + n
        if typ in (b'tEXt', b'iTXt', b'zTXt', b'eXIf'):
            continue
        out.append(chunk)
    path.write_bytes(b''.join(out))

def run(ctx) -> dict:
    cfg = ctx.cfg; sd = ctx.stage_dir(STAGE_ID); sd.mkdir(parents=True, exist_ok=True)
    logs = ctx.run_dir / 'logs' / STAGE_ID; logs.mkdir(parents=True, exist_ok=True)
    geo = read_json(ctx.stage_dir('03_geometry') / 'geometry.json')
    # preview plan derived from material plan texture bindings
    plan = {}
    for mp in cfg['materials']['material_plan']:
        bind = {b['property']: b.get('texture_name') for b in mp['texture_bindings'] if b.get('required')}
        diffuse = bind.get('_MainTex') or next(iter(bind.values()), None)
        alpha = bind.get('_MainTexAlpha')
        plan[mp['name']] = {'diffuse': diffuse, 'alpha': alpha}
    plan_path = sd / 'preview_plan.json'; write_json(plan_path, plan)
    texture_dir = ctx.stage_dir('04_materials') / 'proposed_unity' / cfg['unity']['assets_root'] / 'Resources' / 'Textures'
    input_blend = ROOT / geo['variants']['hq']['blend_path']
    out_blend = sd / 'prototype.blend'; out_report = sd / 'blender_validation.json'
    preview_dir = sd / 'previews'
    if preview_dir.exists(): remove_tree(preview_dir)
    config_snapshot = sd / 'config_snapshot.json'; write_json(config_snapshot, {k: v for k, v in cfg.items() if not k.startswith('_')})
    blender_exe = resolve_config_path(cfg['blender']['primary_executable'], config_path=cfg.get('_path'), legacy_root=ROOT)
    cmd = [str(blender_exe), '--background', '--factory-startup',
           '--python', str(resource_path('templates/blender/build_prototype.py')), '--',
           '--input-blend', input_blend, '--out-blend', out_blend, '--out-report', out_report,
           '--config', str(config_snapshot), '--preview-dir', preview_dir, '--preview-plan', plan_path,
           '--anim-inventory', ctx.stage_dir('05_animation') / 'ANIMATION_INVENTORY.json',
           '--anim-mapping', ctx.stage_dir('05_animation') / 'ANIMATION_MAPPING.json',
           '--pose-data', ctx.stage_dir('05_animation') / 'unity_animations' / 'facial_pose_data.json',
           '--texture-dir', texture_dir]
    r = run_command(cmd, log_path=logs / 'build_prototype.log')
    if r['exit_code'] != 0: raise RuntimeError(f'Blender prototype build failed: exit {r["exit_code"]}')
    report = read_json(out_report)
    if report.get('status') != 'PASSED': raise RuntimeError(f'Blender prototype validation failed: {report.get("pose_validation",{}).get("errors")}')
    for prev in sorted(preview_dir.glob('*.png')):
        _strip_png_text(prev)
    # optional 4.5 read-only open check like M7 (not required for status; record NOT_TESTED if unavailable)
    report['cross_version_45'] = 'NOT_TESTED_IN_THIS_SCRIPT'
    report['stage'] = STAGE_ID
    if is_hq_only(cfg):
        report['variant_profile_label'] = 'HQ_ONLY'
        report['coverage'] = 'HQ_ONLY: Blender prototype/previews/pose validation from HQ geometry only; Base variant absent'
        report['not_applicable_checks'] = [{'name': 'base_variant_preview_validation', 'status': 'NOT_APPLICABLE',
                                            'reason': 'declared HQ_ONLY profile: Base geometry blend variant absent'}]
    write_json(out_report, report)
    return report
