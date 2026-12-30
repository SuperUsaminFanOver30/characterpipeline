"""Export asset preparation, shared export shaders, runtime .anim writer and export validation."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import struct
import zlib
from pathlib import Path

from character_pipeline.core.util import resolve_config_path, ROOT, read_json, write_json, write_text, sha256_file, stable_guid, json_hash, templates_root
from character_pipeline.add.anim_writer import make_runtime_anim_yaml
from character_pipeline.add.unity_emit import CS_META, SHADER_META, CGINC_META, NATIVE_META, TEXT_META, DEFAULT_META, PREFAB_META, FOLDER_META, render_fbx_meta, remap_material_guid_refs, render_meta
from character_pipeline.configuration.config import load_config
from character_pipeline.source import shader_registry
from character_pipeline.stages import validation as V

EXPORT_ROOT = 'Assets/CharacterExports'
SHARED_SHADER_DIR_REL = 'Assets/CharacterExports/_Shared/Shaders'
SHARED_SHADER_GUID_SEED = 'm15-shared-shaders:v1'
SHARED_PAYLOAD_MARKER = 'm15-export-shared-shaders'

def export_guid(shared_id: str, rel: str) -> str:
    return stable_guid(f'm15-export:{shared_id}:v1', rel)


def shared_shader_guid(filename: str) -> str:
    return stable_guid(SHARED_SHADER_GUID_SEED, filename)


def shared_shader_rel(filename: str) -> str:
    return f'{SHARED_SHADER_DIR_REL}/{filename}'


def _extract_guid(text: str):
    m = re.search(r'^guid: ([0-9a-f]{32})$', text, re.M)
    return m.group(1) if m else None


def _find_active_variants(variants: dict) -> set[str]:
    return set(variants['active_variants'])


def _material_plan_active(cfg: dict, active: set[str]):
    return [m for m in cfg['materials']['material_plan'] if m['variant'] in active]


def _referenced_texture_names(cfg: dict, active: set[str]):
    names = set()
    for m in cfg['materials']['material_plan']:
        if m['variant'] not in active:
            continue
        for b in m.get('texture_bindings', []):
            if b.get('texture_name'):
                names.add(b['texture_name'])
    for ov in cfg.get('materials', {}).get('texture_overrides', []) or []:
        if ov.get('variant') in active and ov.get('texture_name'):
            names.add(ov['texture_name'])
    return sorted(names)


def _hq_referenced_texture_names(cfg: dict):
    names = set()
    for m in cfg['materials']['material_plan']:
        if m['variant'] != 'hq':
            continue
        for b in m.get('texture_bindings', []):
            if b.get('texture_name'):
                names.add(b['texture_name'])
    for ov in cfg.get('materials', {}).get('texture_overrides', []) or []:
        if ov.get('variant') == 'hq' and ov.get('texture_name'):
            names.add(ov['texture_name'])
    return names


def needed_shared_shader_files(cfg: dict, active: set[str] | None = None) -> dict[str, bytes]:
    """Return filename -> bytes for shaders/includes needed by active materials."""
    active = active if active is not None else set((cfg.get('source') or {}).get('variants', {}).keys())
    template_dir = resolve_config_path(cfg['tools']['shader_template_dir'], config_path=cfg.get('_path'), legacy_root=ROOT)
    set_name = cfg['materials']['shader_template_set']
    used_source_names = sorted({m['shader_name'] for m in _material_plan_active(cfg, active)})
    resolved = shader_registry.require_shader_names(
        template_dir, set_name, list(cfg['materials']['shader_names_used']) + list(cfg['materials']['shader_names_embedded_extra']),
        context=f"export config {cfg.get('run_name')}")
    files = {}
    queue = []
    builtin_count = 0
    for sname in used_source_names:
        entry = resolved['by_source'].get(sname) or resolved['by_template'].get(sname)
        if entry is None:
            raise ValueError(f'unknown shader template for active material shader {sname!r} in set {set_name!r}')
        if shader_registry.is_builtin_entry(entry):
            builtin_count += 1
            continue
        queue.append(entry['template_file'])
    # always include neutral common include if any Chara shader exists, then resolve includes transitively
    seen = set()
    unity_builtin_includes = {
        'UnityCG.cginc', 'Lighting.cginc', 'UnityShaderVariables.cginc', 'HLSLSupport.cginc',
        'UnityStandardBRDF.cginc', 'UnityStandardCore.cginc', 'UnityUI.cginc',
        'UnityImageBasedLighting.cginc', 'UnityInstancing.cginc',
    }
    while queue:
        fn = queue.pop(0)
        if fn in seen:
            continue
        seen.add(fn)
        if '/' in fn or '\\' in fn or fn in ('.', '..'):
            raise ValueError(f'unsafe shader template filename: {fn!r}')
        p = template_dir / fn
        if not p.is_file():
            if fn in unity_builtin_includes:
                continue  # provided by Unity Built-in RP, not copied
            raise ValueError(f'needed shader/include template missing: {p}')
        txt = p.read_text(encoding='utf-8')
        files[fn] = p.read_bytes()
        for inc in re.findall(r'^\s*#\s*include\s+"([^"]+)"', txt, re.M):
            if 'Packages/' in inc or '/' in inc or '\\' in inc or inc in ('.', '..'):
                raise ValueError(f'unsupported/external shader include {inc!r} in {fn}')
            queue.append(inc)
    # If no materials (should not happen), still fail clearly. Builtin-only
    # materials need no shared custom shader files.
    if not files and not builtin_count:
        raise ValueError('no shaders needed for active materials')
    # Built-in only check on shader sources
    for fn, data in files.items():
        txt = data.decode('utf-8', errors='replace')
        if re.search(r'com\.unity\.render-pipelines\.|Universal\s*Render\s*Pipeline|HDRenderPipeline|RenderPipeline\s*=', txt, re.I):
            raise ValueError(f'shader template is not Built-in only: {fn}')
    return files


# ---------------------------------------------------------------------------
# runtime .anim writer (shared implementation in anim_writer)

def runtime_anim_assets_from_work(cfg: dict, work_dir: Path) -> list[dict]:
    """Return [{name, yaml, path}] for all stage05 clips using runtime curve format."""
    s5 = Path(work_dir) / 'stages/05_animation'
    inv = read_json(s5 / 'ANIMATION_INVENTORY.json')
    mapping = read_json(s5 / 'ANIMATION_MAPPING.json')
    canon = {e['source_path']: e['canonical_path'] for e in mapping['entries']}
    out = []
    for clip in inv.get('clips', []):
        out.append({'name': clip['name'], 'yaml': make_runtime_anim_yaml(clip, canon),
                    'canonical_paths': sorted({canon[t['source_path']] for t in clip['value_analysis']['targets']})})
    return out


def parse_anim_runtime_audit(text: str) -> dict:
    def arr_body(name):
        m = re.search(r'^  ' + name + r':(.*?)(?=^  [A-Za-z_][A-Za-z0-9_]*:|\Z)', text, re.M | re.S)
        return m.group(1) if m else ''
    def entries(body):
        return len(re.findall(r'^  - curve:|^    - curve:', body, re.M)) or body.count('curve:')
    paths = re.findall(r'^    path: (.+)$', text, re.M)
    # attributes in float curves vs editor; count runtime curves = entries under m_FloatCurves before next 2-space key
    m = re.search(r'^  m_FloatCurves:(.*?)(?=^  [A-Za-z_][A-Za-z0-9_]*:)', text, re.M | re.S)
    runtime_count = len(re.findall(r'^  - curve:', m.group(1), re.M)) if m else 0
    ed = re.search(r'^  m_EditorCurves:(.*?)(?=^  [A-Za-z_][A-Za-z0-9_]*:)', text, re.M | re.S)
    editor_count = len(re.findall(r'^  - curve:', ed.group(1), re.M)) if ed else 0
    return {
        'runtime_curve_count': runtime_count,
        'editor_curve_count': editor_count,
        'curve_paths': sorted(set(paths)),
        'has_runtime_curves': runtime_count > 0,
        'has_editor_curves': editor_count > 0,
        'm_Legacy': re.search(r'^  m_Legacy: (\d+)$', text, re.M).group(1) if re.search(r'^  m_Legacy: (\d+)$', text, re.M) else None,
    }


# ---------------------------------------------------------------------------
# Export candidate builder

def _stream_copy_sha(src: Path, dst: Path) -> str:
    h = hashlib.sha256()
    with Path(src).open('rb') as fsrc, Path(dst).open('wb') as fdst:
        while True:
            chunk = fsrc.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            fdst.write(chunk)
    return h.hexdigest()


def _store_export_bytes(files: dict, rel: str, data: bytes, staging_dir: Path | None, *,
                        kind: str, variant=None, **extra) -> str:
    digest = hashlib.sha256(data).hexdigest()
    rec = {'sha256': digest, 'kind': kind, 'variant': variant, **extra}
    if staging_dir is not None:
        dst = Path(staging_dir) / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
    else:
        rec['content'] = data
    files[rel] = rec
    return digest


def _store_export_file(files: dict, rel: str, src: Path, staging_dir: Path | None, *,
                       kind: str, variant=None, known_sha: str | None = None) -> str:
    if staging_dir is not None:
        dst = Path(staging_dir) / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        digest = _stream_copy_sha(Path(src), dst)
        if known_sha is not None and known_sha != digest:
            raise ValueError(f'streamed export file hash changed: {src}')
        files[rel] = {'sha256': digest, 'kind': kind, 'variant': variant}
        return digest
    data = Path(src).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    files[rel] = {'sha256': digest, 'content': data, 'kind': kind, 'variant': variant}
    return digest


def build_export_candidate(cfg: dict, work_dir: Path, shared_id: str, variants: dict,
                           shared_shader_files: dict[str, bytes], *, runtime_clips: bool = True,
                           staging_dir: Path | None = None) -> dict:
    """Build all files for one export costume folder (without shared shader folder)."""
    work_dir = Path(work_dir)
    active = _find_active_variants(variants)
    labels = cfg['source']['variants']
    profile_label = variants['variant_profile_label']
    base_state = variants['base_variant_status']
    s3 = work_dir / 'stages/03_geometry'
    s4 = work_dir / 'stages/04_materials'
    materials_report = read_json(s4 / 'materials.json')
    mapping_report = read_json(s4 / 'material_slot_mapping.json')
    geo_report = read_json(s3 / 'geometry.json')
    fbx_report = read_json(s3 / 'fbx_exports.json')
    proposed_root = s4 / 'proposed_unity'
    # shared shader fixed GUID map by filename
    shared_guids = {fn: shared_shader_guid(fn) for fn in shared_shader_files}
    # old shader guid -> shared shader fixed guid (only active material shaders)
    old_shader_to_new = {}
    old_guid_to_file = {}
    for name, rec in (materials_report.get('shader_assets') or {}).items():
        if rec.get('guid'):
            old_guid_to_file[rec['guid']] = Path(rec.get('file', '')).name
    template_dir = resolve_config_path(cfg['tools']['shader_template_dir'], config_path=cfg.get('_path'), legacy_root=ROOT)
    builtin_guids = set()
    for line in shader_registry.builtin_material_shader_lines(template_dir):
        mref = re.search(r'guid: ([0-9a-f]{32})', line)
        if mref:
            builtin_guids.add(mref.group(1))
    for ma in materials_report.get('material_assets') or []:
        if ma.get('variant') not in active:
            continue
        if ma.get('shader_kind') == 'builtin':
            continue
        old_g = ma.get('shader_guid')
        fn = old_guid_to_file.get(old_g)
        if not fn:
            raise ValueError(f'active material {ma.get("name")} shader GUID {old_g} missing from stage04 shader assets')
        if fn not in shared_guids:
            raise ValueError(f'active material uses shader file {fn} not in shared shader set')
        old_shader_to_new[old_g] = shared_guids[fn]
    # textures active
    texture_assets = materials_report.get('texture_assets') or {}
    referenced = _referenced_texture_names(cfg, active)
    hq_refs = _hq_referenced_texture_names(cfg)
    old_tex_to_new = {}
    tex_entries = {}
    for name in referenced:
        if name not in texture_assets:
            raise ValueError(f'active material references missing texture assets: {name}')
        rel = f'{EXPORT_ROOT}/{shared_id}/Textures/{name}.png'
        g = export_guid(shared_id, rel)
        old_tex_to_new[texture_assets[name]['guid']] = g
        tex_entries[name] = {'rel': rel, 'guid': g, 'source_file': texture_assets[name]['file'],
                             'variant': 'base' if name not in hq_refs else None}
    # materials active
    material_new = {}
    for ma in materials_report.get('material_assets') or []:
        if ma['variant'] not in active:
            continue
        label = labels[ma['variant']]
        name = ma['name']
        src = proposed_root / ma['material_file']
        if not src.is_file():
            raise ValueError(f'missing stage04 material file: {ma["material_file"]}')
        txt = src.read_text(encoding='utf-8')
        replacements = {**old_shader_to_new, **old_tex_to_new}
        replacements.update({g: g for g in builtin_guids})
        txt2 = remap_material_guid_refs(txt, replacements, on_unknown='error',
                                        context=f'material {name}')
        rel = f'{EXPORT_ROOT}/{shared_id}/Materials/{label}/{name}.mat'
        g = export_guid(shared_id, rel)
        material_new[(ma['variant'], name)] = {'rel': rel, 'guid': g, 'content': txt2, 'label': label}
    # mapping variants active
    mapping_variants = []
    mapping_by_variant = {}
    for vm in mapping_report.get('variants', []):
        label = vm.get('variant')
        if label not in {labels[v] for v in active}:
            continue
        vkey = 'hq' if label == 'HQ' else 'base'
        model_rel = f'{EXPORT_ROOT}/{shared_id}/Models/{shared_id}_{label}.fbx'
        model_g = export_guid(shared_id, model_rel)
        slots_out = []
        for slot in vm.get('slots', []):
            mr = material_new.get((vkey, slot['material']))
            if not mr:
                raise ValueError(f'mapping references material not exported: {vkey}/{slot["material"]}')
            s2 = dict(slot)
            s2['materialAssetPath'] = mr['rel']
            s2['materialGuid'] = mr['guid']
            s2['materialResourcePath'] = mr['rel'].split('/Resources/', 1)[1].rsplit('.mat', 1)[0] if '/Resources/' in mr['rel'] else ''
            slots_out.append(s2)
        nv = dict(vm)
        nv['fbxAssetPath'] = model_rel
        nv['fbxGuid'] = model_g
        nv['slots'] = slots_out
        mapping_variants.append(nv)
        mapping_by_variant[vkey] = nv
    # FBX files/meta and validate material slot names
    rt = fbx_report.get('roundtrips', {})
    # determine variant report per active; keys maybe base/hq
    models = {}
    for vkey in ('hq', 'base'):
        if vkey not in mapping_by_variant:
            continue
        label = labels[vkey]
        vm = mapping_by_variant[vkey]
        fbx_rel = vm['fbxAssetPath']
        fbx_src = ROOT / geo_report['variants'][vkey]['fbx_path']
        if not fbx_src.is_file():
            raise ValueError(f'stage03 integrated FBX missing: {fbx_src}')
        # verify FBX material slots against mapping
        rkey = vkey
        rt_entry = rt.get(rkey) or {}
        fbx_slot_mats = sorted({mat for mesh in rt_entry.get('meshes', []) for mat in mesh.get('materials', [])})
        expected_mats = sorted({s['material'] for s in vm['slots']})
        if fbx_slot_mats != expected_mats:
            raise ValueError(f'FBX material slot names mismatch for {shared_id}/{label}: fbx={fbx_slot_mats} mapping={expected_mats}')
        fg = vm['fbxGuid']
        mt = render_fbx_meta(fg, vm['slots'])
        body_names = sorted({s['material'] for s in vm['slots'] if s.get('sourceRenderer') == 'M_Body'})
        models[fbx_rel] = {'meta': mt, 'guid': fg, 'variant': vkey,
                           'material_slots': fbx_slot_mats, 'body_material_names': body_names,
                           'source_fbx_sha256': sha256_file(fbx_src)}
    # Animations runtime
    clip_entries = []
    if runtime_clips:
        for ca in runtime_anim_assets_from_work(cfg, work_dir):
            rel = f'{EXPORT_ROOT}/{shared_id}/Animations/{ca["name"]}.anim'
            g = export_guid(shared_id, rel)
            clip_entries.append({'name': ca['name'], 'rel': rel, 'guid': g, 'content': ca['yaml'],
                                 'canonical_paths': ca['canonical_paths']})
    # Build files mapping for export folder (excluding shared shaders):
    files = {}
    # textures
    for name, te in sorted(tex_entries.items()):
        src = proposed_root / te['source_file']
        if not src.is_file():
            raise ValueError(f'missing stage04 texture file for {name}: {te["source_file"]}')
        meta_src = Path(str(src) + '.meta')
        meta_txt = meta_src.read_text(encoding='utf-8') if meta_src.exists() else NATIVE_META.format(guid=te['guid'])
        meta_txt = re.sub(r'^guid: [0-9a-f]{32}$', f'guid: {te["guid"]}', meta_txt, flags=re.M)
        _store_export_file(files, te['rel'], src, staging_dir, kind='texture', variant=te['variant'])
        _store_export_bytes(files, te['rel'] + '.meta', meta_txt.encode('utf-8'), staging_dir,
                            kind='meta', variant=te['variant'], asset_kind='texture', guid=te['guid'])
    # materials
    for (vkey, name), mr in sorted(material_new.items()):
        _store_export_bytes(files, mr['rel'], mr['content'].encode('utf-8'), staging_dir,
                            kind='material', variant=vkey)
        _store_export_bytes(files, mr['rel'] + '.meta',
                            NATIVE_META.format(guid=mr['guid']).encode('utf-8'), staging_dir,
                            kind='meta', variant=vkey, asset_kind='material', guid=mr['guid'])
    # models
    for rel, m in sorted(models.items()):
        fbx_src = ROOT / geo_report['variants'][m['variant']]['fbx_path']
        _store_export_file(files, rel, fbx_src, staging_dir, kind='model', variant=m['variant'],
                           known_sha=m.get('source_fbx_sha256'))
        _store_export_bytes(files, rel + '.meta', m['meta'].encode('utf-8'), staging_dir,
                            kind='meta', variant=m['variant'], asset_kind='model', guid=m['guid'])
    # animations
    for ca in clip_entries:
        _store_export_bytes(files, ca['rel'], ca['content'].encode('utf-8'), staging_dir,
                            kind='animation', variant=None, canonical_paths=ca['canonical_paths'])
        _store_export_bytes(files, ca['rel'] + '.meta',
                            NATIVE_META.format(guid=ca['guid']).encode('utf-8'), staging_dir,
                            kind='meta', variant=None, asset_kind='animation', guid=ca['guid'])
    # Folder metas for subdirectories inside export folder
    dirs = set()
    for rel in files:
        parts = rel.split('/')
        for i in range(1, len(parts)):
            d = '/'.join(parts[:i])
            if d.startswith(f'{EXPORT_ROOT}/{shared_id}/'):
                dirs.add(d)
    for d in sorted(dirs):
        mrel = d + '.meta'
        if mrel in files:
            continue
        g = export_guid(shared_id, mrel)
        _store_export_bytes(files, mrel, FOLDER_META.format(guid=g).encode('utf-8'), staging_dir,
                            kind='folder_meta', variant=None, guid=g)
    manifest_files = {}
    for rel, rec in sorted(files.items()):
        digest = rec.get('sha256')
        if digest is None:
            digest = hashlib.sha256(rec['content']).hexdigest()
        entry = {'sha256': digest, 'kind': rec['kind']}
        if rec.get('variant') is not None:
            entry['variant'] = rec['variant']
        if rel.endswith('.meta'):
            entry['guid'] = rec.get('guid')
        manifest_files[rel] = entry
    return {
        'files': files,
        'manifest_files': manifest_files,
        'staging_dir': staging_dir,
        'models': models,
        'materials': material_new,
        'textures': tex_entries,
        'animations': clip_entries,
        'mapping_variants': mapping_variants,
        'shared_shader_files': shared_shader_files,
        'active_variants': variants['active_variants'],
        'variant_profile_label': profile_label,
        'base_variant_status': base_state,
        'variant_states': variants['variant_states'],
    }


def build_runtime_anim_for_shared(cfg: dict, work_dir: Path) -> dict:
    """Return clip name -> runtime yaml for shared add integration."""
    return {x['name']: x['yaml'] for x in runtime_anim_assets_from_work(cfg, work_dir)}


# ---------------------------------------------------------------------------
# Shared export shader folder operations & validation

def candidate_paths_for_config(cfg: dict, shared_id: str, variants: dict, clip_names: list[str] | None = None) -> dict:
    """Compute expected export paths & GUIDs from config without running stages (for dry-run)."""
    active = _find_active_variants(variants)
    labels = cfg['source']['variants']
    paths = []
    guids = {}
    def add(rel):
        paths.append(rel)
        if rel.endswith('.meta'):
            guids[export_guid(shared_id, rel[:-5])] = rel
    # models
    for v in active:
        label = labels[v]
        rel = f'{EXPORT_ROOT}/{shared_id}/Models/{shared_id}_{label}.fbx'
        add(rel); add(rel + '.meta'); guids[export_guid(shared_id, rel)] = rel + '.meta'
    # materials
    for m in cfg['materials']['material_plan']:
        if m['variant'] not in active:
            continue
        lab = labels[m['variant']]
        rel = f'{EXPORT_ROOT}/{shared_id}/Materials/{lab}/{m["name"]}.mat'
        add(rel); add(rel + '.meta'); guids[export_guid(shared_id, rel)] = rel + '.meta'
    # textures referenced active
    for name in _referenced_texture_names(cfg, active):
        rel = f'{EXPORT_ROOT}/{shared_id}/Textures/{name}.png'
        add(rel); add(rel + '.meta'); guids[export_guid(shared_id, rel)] = rel + '.meta'
    # animations if names known
    for name in sorted(clip_names or []):
        rel = f'{EXPORT_ROOT}/{shared_id}/Animations/{name}.anim'
        add(rel); add(rel + '.meta'); guids[export_guid(shared_id, rel)] = rel + '.meta'
    # folder metas for subdirs
    dirs = set()
    for rel in list(paths):
        if rel.endswith('.meta'):
            continue
        parts = rel.split('/')
        for i in range(1, len(parts)):
            d = '/'.join(parts[:i])
            if d.startswith(f'{EXPORT_ROOT}/{shared_id}/'):
                dirs.add(d)
    for d in sorted(dirs):
        rel = d + '.meta'
        if rel not in paths:
            paths.append(rel); guids[export_guid(shared_id, rel)] = rel
    return {'paths': sorted(set(paths)), 'guids': guids}


def shared_shader_meta_content(filename: str) -> str:
    guid = shared_shader_guid(filename)
    if filename.endswith('.shader'):
        return SHADER_META.format(guid=guid)
    if filename.endswith('.cginc'):
        return CGINC_META.format(guid=guid)
    return DEFAULT_META.format(guid=guid)


def inspect_shared_shader_folder(target: Path, needed: dict[str, bytes]) -> dict:
    """Return add/update/reuse/conflict actions for required shared shader files and meta."""
    actions = []
    conflicts = []
    for fn, data in sorted(needed.items()):
        rel = shared_shader_rel(fn)
        p = target / rel
        mrel = rel + '.meta'
        mp = target / mrel
        expected_meta = shared_shader_meta_content(fn)
        if not p.exists():
            actions.append({'path': rel, 'meta_path': mrel, 'action': 'add', 'filename': fn,
                             'data': data, 'meta': expected_meta})
            continue
        cur = p.read_bytes()
        if cur != data:
            conflicts.append({'path': rel, 'meta_path': mrel, 'filename': fn,
                              'reason': 'content differs from current template',
                              'data': data, 'meta': expected_meta, 'action': 'update'})
        elif not mp.exists():
            actions.append({'path': rel, 'meta_path': mrel, 'action': 'add_meta', 'filename': fn,
                            'data': data, 'meta': expected_meta})
        else:
            mt = mp.read_text(encoding='utf-8', errors='replace')
            g = _extract_guid(mt)
            if g != shared_shader_guid(fn):
                conflicts.append({'path': rel, 'meta_path': mrel, 'filename': fn,
                                  'reason': f'shared shader meta GUID {g} != fixed {shared_shader_guid(fn)}',
                                  'data': data, 'meta': expected_meta, 'action': 'update'})
            elif mt != expected_meta:
                conflicts.append({'path': rel, 'meta_path': mrel, 'filename': fn,
                                  'reason': 'shared shader meta content differs',
                                  'data': data, 'meta': expected_meta, 'action': 'update'})
            else:
                actions.append({'path': rel, 'meta_path': mrel, 'action': 'reuse', 'filename': fn})
    return {'actions': actions, 'conflicts': conflicts}


def validate_exported_costume(target: Path, shared_id: str) -> dict:
    target = Path(target)
    folder_rel = f'{EXPORT_ROOT}/{shared_id}'
    folder = target / folder_rel
    issues = []
    if not folder.is_dir():
        return {'costume_id': shared_id, 'status': 'FAILED', 'issues': ['missing export folder']}
    # Build GUID maps for all files in costume folder and shared shader folder
    shared_dir = target / SHARED_SHADER_DIR_REL
    guid_map = {}
    for root in (folder, shared_dir):
        if not root.is_dir():
            continue
        for p in root.rglob('*.meta'):
            try:
                g = _extract_guid(p.read_text(encoding='utf-8', errors='replace'))
            except Exception:
                g = None
            if g:
                guid_map[g] = p.relative_to(target).as_posix()[:-5]
    shared_shader_guids = {}
    if shared_dir.is_dir():
        for p in shared_dir.iterdir():
            if p.is_file() and not p.name.endswith('.meta'):
                mp = Path(str(p) + '.meta')
                if mp.is_file():
                    g = _extract_guid(mp.read_text(encoding='utf-8', errors='replace'))
                    if g:
                        shared_shader_guids[g] = p.name
    allowed_suffixes = {'.fbx', '.mat', '.png', '.anim', '.meta'}
    file_count = 0
    mats = []
    models = []
    anims = []
    for p in sorted(folder.rglob('*')):
        if not p.is_file():
            continue
        file_count += 1
        rel = p.relative_to(target).as_posix()
        if p.suffix.lower() in ('.cs', '.unity', '.prefab', '.asset'):
            issues.append(f'forbidden file type in export: {rel}')
        if p.suffix.lower() not in allowed_suffixes:
            issues.append(f'unexpected file in export: {rel}')
        if p.suffix == '.mat':
            mats.append(p)
        elif p.suffix == '.fbx':
            models.append(p)
        elif p.suffix == '.anim':
            anims.append(p)
    if not mats:
        issues.append('no materials exported')
    if not models:
        issues.append('no FBX exported')
    if not anims:
        issues.append('no animations exported')
    # material checks
    builtin_shader_lines = shader_registry.builtin_material_shader_lines(
        templates_root() / 'shaders')
    for mp in mats:
        txt = mp.read_text(encoding='utf-8', errors='replace')
        parsed = V.parse_material_texenvs(txt)
        if not parsed.get('has_header'):
            issues.append(f'material missing m_TexEnvs header: {mp.relative_to(target)}')
        mline = next((l.strip() for l in txt.splitlines() if l.strip().startswith('m_Shader:')), '')
        if any(mline == bl.strip() for bl in builtin_shader_lines):
            pass
        else:
            sm = re.search(r'm_Shader: \{fileID: \d+, guid: ([0-9a-f]{32}), type: \d+\}', txt)
            if not sm or sm.group(1) not in shared_shader_guids:
                issues.append(f'material shader not in shared export shaders: {mp.relative_to(target)}')
        for prop, ps in (parsed.get('slots') or {}).items():
            if ps.get('guid'):
                resolved = guid_map.get(ps.get('guid'))
                if not resolved or not resolved.endswith('.png') or not resolved.startswith(folder_rel + '/'):
                    issues.append(f'material {mp.relative_to(target)} {prop} texture GUID unresolved {ps.get("guid")}')
    # FBX meta external remap checks
    for fp in models:
        mp = Path(str(fp) + '.meta')
        if not mp.is_file():
            issues.append(f'missing fbx meta: {fp.relative_to(target)}')
            continue
        mt = mp.read_text(encoding='utf-8', errors='replace')
        if '    materialImportMode: 2\n' not in mt:
            issues.append(f'fbx materialImportMode is not 2: {fp.relative_to(target)}')
        ext = V.parse_fbx_external_objects(mt)
        if not ext:
            issues.append(f'fbx externalObjects remap missing: {fp.relative_to(target)}')
        for mat_name, g in ext.items():
            resolved = guid_map.get(g)
            if not resolved or not resolved.endswith('.mat') or not resolved.startswith(folder_rel + '/'):
                issues.append(f'fbx externalObjects remap does not resolve to exported material for {mat_name}: {g}')
    # animation runtime checks
    for ap in anims:
        audit = parse_anim_runtime_audit(ap.read_text(encoding='utf-8', errors='replace'))
        if not audit['has_runtime_curves']:
            issues.append(f'animation has no runtime curves: {ap.relative_to(target)}')
        if not audit['curve_paths']:
            issues.append(f'animation has no curve paths: {ap.relative_to(target)}')
    # no postprocessor/editor C# anywhere in folder was caught above
    return {'costume_id': shared_id, 'folder': folder_rel, 'status': 'PASSED' if not issues else 'FAILED',
            'issues': issues, 'file_count': file_count, 'materials': len(mats), 'models': len(models),
            'animations': len(anims)}


def validate_exported_project(target: Path, *, ignore_costume: str | None = None) -> dict:
    target = Path(target)
    root = target / EXPORT_ROOT
    costumes = []
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if not d.is_dir() or d.name == '_Shared':
                continue
            if ignore_costume and d.name == ignore_costume:
                continue
            costumes.append(d.name)
    shared_dir = target / SHARED_SHADER_DIR_REL
    shared_issues = []
    builtin_lines = {bl.strip() for bl in shader_registry.builtin_material_shader_lines(
        templates_root() / 'shaders')}
    if not shared_dir.is_dir():
        # Builtin-only exports need no custom shared shader folder; fail if any material uses a custom shader.
        custom_needed = False
        if root.is_dir():
            for mp in root.rglob('*.mat'):
                txt = mp.read_text(encoding='utf-8', errors='replace')
                mline = next((l.strip() for l in txt.splitlines() if l.strip().startswith('m_Shader:')), '')
                if mline not in builtin_lines:
                    custom_needed = True
                    break
        if custom_needed:
            shared_issues.append(f'missing shared shader folder: {SHARED_SHADER_DIR_REL}')
    else:
        # shared shader files must not include C# or non shader/include files; fixed GUIDs enforced by caller/export inspection
        for p in sorted(shared_dir.iterdir()):
            if p.is_file() and not p.name.endswith('.meta') and p.suffix not in ('.shader', '.cginc'):
                shared_issues.append(f'unexpected shared export file: {p.relative_to(target)}')
        # shader name uniqueness / built-in only
        names = []
        for p in sorted(shared_dir.glob('*.shader')):
            txt = p.read_text(encoding='utf-8', errors='replace')
            m = re.search(r'Shader\s+"([^"]+)"', txt)
            if not m:
                shared_issues.append(f'shader without name: {p.name}')
            else:
                names.append(m.group(1))
            if re.search(r'com\.unity\.render-pipelines\.|Universal\s*Render\s*Pipeline|HDRenderPipeline', txt, re.I):
                shared_issues.append(f'non Built-in shader source: {p.name}')
        if len(names) != len(set(names)):
            shared_issues.append('duplicate shader names in shared shader folder')
        cg = shared_dir / 'CharacterCommon.cginc'
        if not cg.is_file() and list(shared_dir.glob('*.shader')):
            shared_issues.append('missing CharacterCommon.cginc in shared shader folder')
    results = {cid: validate_exported_costume(target, cid) for cid in costumes}
    status = 'PASSED' if not shared_issues and all(r['status'] == 'PASSED' for r in results.values()) else 'FAILED'
    return {'schema_version': 1, 'status': status, 'target': str(target),
            'shared_shader_folder': SHARED_SHADER_DIR_REL, 'shared_issues': shared_issues,
            'exported_costumes': costumes, 'costumes': results,
            'all_exported_costumes_validated': costumes}
