from __future__ import annotations
import json, math, re, shutil, struct
from pathlib import Path
from character_pipeline.core.util import resolve_config_path, ROOT, read_json, write_json, write_text, sha256_file, run_command, stable_guid, assetstudio_env, path_for_io, remove_tree
from character_pipeline.configuration.config import configured_variants, is_hq_only
from character_pipeline.source import shader_registry
from character_pipeline.source import texture_binding_policy as TBP

STAGE_ID = "04_materials"
TEX_META_TEMPLATE = """fileFormatVersion: 2
guid: {guid}
TextureImporter:
  internalIDToNameTable: []
  externalObjects: {{}}
  serializedVersion: 12
  mipmaps:
    mipMapMode: 0
    enableMipMap: 0
    sRGBTexture: 1
    linearTexture: 0
    fadeOut: 0
    borderMipMap: 0
    mipMapsPreserveCoverage: 0
    alphaTestReferenceValue: 0.5
    mipMapFadeDistanceStart: 1
    mipMapFadeDistanceEnd: 3
  bumpmap:
    convertToNormalMap: 0
    externalNormalMap: 0
    heightScale: 0.25
    normalMapFilter: 0
  isReadable: 0
  streamingMipmaps: 0
  streamingMipmapsPriority: 0
  vTOnly: 0
  ignoreMasterTextureLimit: 0
  grayScaleToAlpha: 0
  generateCubemap: 6
  cubemapConvolution: 0
  seamlessCubemap: 0
  textureFormat: 1
  maxTextureSize: 2048
  textureSettings:
    serializedVersion: 2
    filterMode: 1
    aniso: 1
    mipBias: 0
    wrapU: 1
    wrapV: 1
    wrapW: 1
  nPOTScale: 0
  lightmap: 0
  compressionQuality: 50
  spriteMode: 0
  spriteExtrude: 1
  spriteMeshType: 1
  alignment: 0
  spritePivot: {{x: 0.5, y: 0.5}}
  spritePixelsToUnits: 100
  spriteBorder: {{x: 0, y: 0, z: 0, w: 0}}
  spriteGenerateFallbackPhysicsShape: 1
  alphaUsage: 1
  alphaIsTransparency: 1
  spriteTessellationDetail: -1
  textureType: 0
  textureShape: 1
  singleChannelComponent: 0
  flipbookRows: 1
  flipbookColumns: 1
  maxTextureSizeSet: 0
  compressionQualitySet: 0
  textureFormatSet: 0
  ignorePngGamma: 0
  applyGammaDecoding: 0
  platformSettings:
  - serializedVersion: 3
    buildTarget: DefaultTexturePlatform
    maxTextureSize: 2048
    resizeAlgorithm: 0
    textureFormat: -1
    textureCompression: 1
    compressionQuality: 50
    crunchedCompression: 0
    allowsAlphaSplitting: 0
    overridden: 0
    androidETC2FallbackOverride: 0
    forceMaximumCompressionQuality_BC6H_BC7: 0
  spriteSheet:
    serializedVersion: 2
    sprites: []
    outline: []
    physicsShape: []
    bones: []
    spriteID: 
    internalID: 0
    vertices: []
    indices: 
    edges: []
    weights: []
    secondaryTextures: []
    nameFileIdTable: {{}}
  spritePackingTag: 
  pSDRemoveMatte: 0
  pSDShowRemoveMatteOption: 0
  userData: 
  assetBundleName: 
  assetBundleVariant: 
"""

def _parse_material_dump(d):
    sp = d.get('m_SavedProperties', {})
    def kv_list(field):
        out = []
        for item in sp.get(field, []) or []:
            if isinstance(item, dict) and 'Key' in item: out.append((str(item['Key']), item.get('Value')))
        return out
    tex = {}
    for k, v in kv_list('m_TexEnvs'):
        if isinstance(v, dict):
            tr = v.get('m_Texture') or {}
            tex[k] = {'file_id': tr.get('m_FileID'), 'path_id': tr.get('m_PathID'),
                      'scale': v.get('m_Scale') or {'x': 1, 'y': 1}, 'offset': v.get('m_Offset') or {'x': 0, 'y': 0}}
    return tex, dict(kv_list('m_Floats')), dict(kv_list('m_Colors'))

def derive_source_texture_binding_state(src: dict) -> str:
    """Classify a source material texture binding from fresh AssetStudio dump data.

    m_TexEnvs[].Value.m_Texture.m_PathID == 0 (or absent) is the source-unset/default
    state; a non-zero source PathID is a source-set binding that must stay bound.
    """
    if src.get('path_id') not in (0, None):
        return 'SOURCE_SET'
    return 'SOURCE_UNSET'


def derive_source_texture_bindings(src_tex: dict) -> dict:
    out = {}
    for prop, src in src_tex.items():
        state = derive_source_texture_binding_state(src)
        out[prop] = {'source_binding_state': state, 'required': state == 'SOURCE_SET',
                     'source_path_id': src.get('path_id')}
    return out


STEPPED_TANGENT_FLAG = 1.0
CURVE_TANGENT_PROP_RE = re.compile(r'^_(?:clr|lum)CurvePt[1-5]$')

def _fmt(v):
    if isinstance(v, bool): return 'true' if v else 'false'
    try:
        f = float(v)
    except Exception:
        return str(v)
    if not math.isfinite(f):
        raise RuntimeError(f'refusing to export non-finite material numeric value {v!r}')
    if f == 0: return '0'
    if f == 1: return '1'
    if f == -1: return '-1'
    return repr(f)


def _component_nonfinite(value):
    """Return (is_nonfinite, error_message) for a material numeric/color component."""
    if isinstance(value, bool):
        return None, f'boolean component {value!r}'
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ('infinity', '+infinity', '-infinity', 'inf', '+inf', '-inf', 'nan', '+nan', '-nan'):
            return True, None
        try:
            f = float(value)
        except Exception:
            return None, f'non-numeric component {value!r}'
    else:
        try:
            f = float(value)
        except Exception:
            return None, f'non-numeric component {value!r}'
    return (not math.isfinite(f)), None


def sanitize_material_saved_properties(m: dict):
    """Return sanitized float/color lists and conversion records for export.

    Non-finite curve tangent components (source raw material JSON uses the string
    "Infinity" in .b/.a of _clrCurvePt*/_lumCurvePt*) are converted to finite
    stepped flags (1.0). No non-finite value is emitted into a material YAML; any
    other non-finite value fails export explicitly.
    """
    sp = m.get('m_SavedProperties', {}) or {}
    name = m.get('m_Name', '<material>')
    conversions = []
    floats_out = []
    for item in sp.get('m_Floats', []) or []:
        if not (isinstance(item, dict) and 'Key' in item):
            continue
        key = str(item['Key'])
        val = item.get('Value', 0)
        nonfinite, err = _component_nonfinite(val)
        if err:
            raise RuntimeError(f'material {name}.{key}: {err}')
        if nonfinite:
            raise RuntimeError(
                f'material {name}.{key}: non-finite float {val!r} is not a supported stepped curve tangent; refusing export')
        floats_out.append({'Key': key, 'Value': val})
    colors_out = []
    for item in sp.get('m_Colors', []) or []:
        if not (isinstance(item, dict) and 'Key' in item):
            continue
        key = str(item['Key'])
        v = item.get('Value') or {}
        new_v = dict(v)
        for comp in ('r', 'g', 'b', 'a'):
            val = v.get(comp, 0)
            nonfinite, err = _component_nonfinite(val)
            if err:
                raise RuntimeError(f'material {name}.{key}.{comp}: {err}')
            if nonfinite:
                if CURVE_TANGENT_PROP_RE.match(key) and comp in ('b', 'a'):
                    new_v[comp] = STEPPED_TANGENT_FLAG
                    conversions.append({
                        'material': name, 'property': key, 'component': comp,
                        'source_value_kind': 'non_finite', 'exported_value': STEPPED_TANGENT_FLAG,
                        'encoding': 'finite_stepped_tangent_flag',
                    })
                else:
                    raise RuntimeError(
                        f'material {name}.{key}.{comp}: non-finite value {val!r} is not a supported '
                        'stepped curve tangent component (only .b/.a of curve points may be converted)')
        colors_out.append({'Key': key, 'Value': new_v})
    return floats_out, colors_out, conversions


def _format_material_shader_ref(shader_ref):
    if isinstance(shader_ref, dict):
        return f"{{fileID: {shader_ref['fileID']}, guid: {shader_ref['guid']}, type: {shader_ref['type']}}}"
    return f"{{fileID: 4800000, guid: {shader_ref}, type: 3}}"

def _find_material_dump(dump_dir: Path, name: str, path_id: int):
    candidates = sorted(dump_dir.rglob('*.json'))
    for p in candidates:
        if not p.name.startswith(name + ' @'): continue
        try: d = read_json(p)
        except Exception: continue
        if d.get('m_Name') == name and p.name.endswith(f'@{path_id}.json'):
            return p, d
    # fallback name match if pathid serialized differently
    for p in candidates:
        if not p.name.startswith(name + ' @'): continue
        try: d = read_json(p)
        except Exception: continue
        if d.get('m_Name') == name:
            return p, d
    raise RuntimeError(f'material dump not found: {name} @{path_id} under {dump_dir}')


def _index_material_dumps(dump_dir: Path, plans: list[dict]) -> dict[tuple[str, int], tuple[Path, dict]]:
    """Scan a bundle dump directory once and parse only matched material dumps."""
    wanted_names = sorted({p['name'] for p in plans}, key=lambda n: (-len(n), n))
    by_name = {name: [] for name in wanted_names}
    for path in sorted(Path(dump_dir).rglob('*.json')):
        for name in wanted_names:
            if path.name.startswith(name + ' @'):
                by_name[name].append(path)
                break
    parsed_cache = {}
    indexed = {}

    def load(path: Path):
        if path not in parsed_cache:
            try:
                parsed_cache[path] = read_json(path)
            except Exception:
                parsed_cache[path] = None
        return parsed_cache[path]

    for plan in plans:
        name = plan['name']; path_id = plan['source_path_id']
        key = (name, path_id)
        if key in indexed:
            continue
        candidates = by_name.get(name, [])
        found = None
        for path in candidates:
            if not path.name.endswith(f'@{path_id}.json'):
                continue
            data = load(path)
            if isinstance(data, dict) and data.get('m_Name') == name:
                found = (path, data)
                break
        if found is None:
            for path in candidates:
                data = load(path)
                if isinstance(data, dict) and data.get('m_Name') == name:
                    found = (path, data)
                    break
        if found is None:
            raise RuntimeError(f'material dump not found: {name} @{path_id} under {dump_dir}')
        indexed[key] = found
    return indexed


def _index_exported_pngs(files: list[Path]) -> dict[str, list[Path]]:
    by_pid = {}
    for path in files:
        if not path.name.endswith('.png') or '@' not in path.name:
            continue
        pid = path.name.rsplit('@', 1)[1][:-4]
        by_pid.setdefault(pid, []).append(path)
    return by_pid


def _make_material_yaml(m, plan_bindings, tex_guids, shader_guid, source_tex, *, sanitized=None):
    if sanitized is None:
        floats, colors, _conversions = sanitize_material_saved_properties(m)
    else:
        floats, colors = sanitized
    lines = ['%YAML 1.1', '%TAG !u! tag:unity3d.com,2011:', '--- !u!21 &2100000', 'Material:',
             '  serializedVersion: 6', '  m_ObjectHideFlags: 0', '  m_CorrespondingSourceObject: {fileID: 0}',
             '  m_PrefabInstance: {fileID: 0}', '  m_PrefabAsset: {fileID: 0}',
             f"  m_Name: {m['m_Name']}", f"  m_Shader: {_format_material_shader_ref(shader_guid)}",
             f"  m_ShaderKeywords: {m.get('m_ShaderKeywords','')}",
             f"  m_LightmapFlags: {int(m.get('m_LightmapFlags', 4) or 0)}",
             f"  m_EnableInstancingVariants: {1 if m.get('m_EnableInstancingVariants') else 0}",
             f"  m_DoubleSidedGI: {1 if m.get('m_DoubleSidedGI') else 0}",
             f"  m_CustomRenderQueue: {int(m.get('m_CustomRenderQueue', -1) if m.get('m_CustomRenderQueue') is not None else -1)}",
             '  stringTagMap: {}', '  disabledShaderPasses: []', '  m_SavedProperties:', '    serializedVersion: 3',
             '    m_TexEnvs:']
    plan_by_prop = {b['property']: b for b in plan_bindings}
    derived = derive_source_texture_bindings(source_tex)
    if set(plan_by_prop) != set(source_tex):
        raise RuntimeError(f"texture property mismatch for {m['m_Name']}: config={sorted(plan_by_prop)} source={sorted(source_tex)}")
    # source order for texture properties is preserved from dump; config plan may be sorted; iterate plan order
    for prop in [x['property'] for x in plan_bindings]:
        b = plan_by_prop[prop]; src = source_tex[prop]; tname = b.get('texture_name')
        binding_state = b.get('binding_state')
        source_state = derived[prop]['source_binding_state']
        if binding_state == 'INFERRED':
            if source_state != 'SOURCE_UNSET':
                raise RuntimeError(
                    f"inferred override {m['m_Name']}.{prop} requires SOURCE_UNSET source state, found "
                    f"{source_state} (source PathID {src.get('path_id')})")
            if b.get('source_binding_state') != 'SOURCE_UNSET':
                raise RuntimeError(f"inferred override {m['m_Name']}.{prop} must record source_binding_state SOURCE_UNSET")
            if not b.get('required'):
                raise RuntimeError(f"inferred override {m['m_Name']}.{prop} must be required")
            if not tname or tname not in tex_guids:
                raise RuntimeError(f'inferred override texture binding unresolved: {m["m_Name"]}.{prop} -> {tname}')
            lines += [f'    - {prop}:', f"        m_Texture: {{fileID: 2800000, guid: {tex_guids[tname]}, type: 3}}",
                      f"        m_Scale: {{x: {_fmt(src['scale'].get('x', 1))}, y: {_fmt(src['scale'].get('y', 1))}}}",
                      f"        m_Offset: {{x: {_fmt(src['offset'].get('x', 0))}, y: {_fmt(src['offset'].get('y', 0))}}}"]
            continue
        source_required = derived[prop]['required']
        if bool(b.get('required')) != source_required:
            raise RuntimeError(
                f"source/config texture binding mismatch for {m['m_Name']}.{prop}: "
                f"source PathID {src.get('path_id')} => {derived[prop]['source_binding_state']}, "
                f"config required={b.get('required')} binding_state={b.get('binding_state')!r}")
        if source_required:
            if not tname or tname not in tex_guids: raise RuntimeError(f'required SOURCE_SET texture binding unresolved: {m["m_Name"]}.{prop} -> {tname}')
            lines += [f'    - {prop}:', f"        m_Texture: {{fileID: 2800000, guid: {tex_guids[tname]}, type: 3}}",
                      f"        m_Scale: {{x: {_fmt(src['scale'].get('x', 1))}, y: {_fmt(src['scale'].get('y', 1))}}}",
                      f"        m_Offset: {{x: {_fmt(src['offset'].get('x', 0))}, y: {_fmt(src['offset'].get('y', 0))}}}"]
        else:
            if src.get('path_id') not in (0, None):
                raise RuntimeError(f'config marks {m["m_Name"]}.{prop} unset but source path_id is {src.get("path_id")}')
            lines += [f'    - {prop}:', '        m_Texture: {fileID: 0}', '        m_Scale: {x: 1, y: 1}', '        m_Offset: {x: 0, y: 0}']
    if floats:
        lines.append('    m_Floats:')
        for item in floats:
            lines.append(f"    - {item['Key']}: {_fmt(item.get('Value', 0))}")
    else: lines.append('    m_Floats: []')
    if colors:
        lines.append('    m_Colors:')
        for item in colors:
            v = item.get('Value') or {}
            lines.append(f"    - {item['Key']}: {{r: {_fmt(v.get('r',0))}, g: {_fmt(v.get('g',0))}, b: {_fmt(v.get('b',0))}, a: {_fmt(v.get('a',0))}}}")
    else: lines.append('    m_Colors: []')
    lines += ['  m_BuildTextureStacks: []', '']
    return '\n'.join(lines)

def run(ctx) -> dict:
    cfg = ctx.cfg; sd = ctx.stage_dir(STAGE_ID); sd.mkdir(parents=True, exist_ok=True)
    logs = ctx.run_dir / 'logs' / STAGE_ID; logs.mkdir(parents=True, exist_ok=True)
    assets_root = cfg['unity']['assets_root']
    proposed = sd / 'proposed_unity'
    if proposed.exists(): remove_tree(proposed)
    dest_root = proposed / assets_root
    res = dest_root / 'Resources'
    shaders_dir = res / 'Shaders'; textures_dir = res / 'Textures'; mats_dir = res / 'Materials'
    for d in (shaders_dir, textures_dir, mats_dir): d.mkdir(parents=True, exist_ok=True)
    # deterministic GUIDs
    seed = cfg['names']['controller_guid_prefix']
    def pguid(rel): return stable_guid(seed, rel)
    # shader templates: select shared registry set named by configuration
    tmpl_shaders = resolve_config_path(cfg['tools']['shader_template_dir'], config_path=cfg.get('_path'), legacy_root=ROOT)
    set_name = cfg['materials']['shader_template_set']
    required_shader_names = list(cfg['materials']['shader_names_used']) + list(cfg['materials']['shader_names_embedded_extra'])
    try:
        resolved_set = shader_registry.require_shader_names(tmpl_shaders, set_name, required_shader_names,
                                                           context=f"config {cfg['run_name']}")
    except shader_registry.ShaderRegistryError as exc:
        raise RuntimeError(str(exc)) from exc
    source_to_template = {src: entry['template_shader_name'] for src, entry in resolved_set['by_source'].items()}
    shader_name_to_file = {}; shader_guids = {}; shader_files = {}; builtin_shader_refs = {}
    for entry in resolved_set['templates']:
        if shader_registry.is_builtin_entry(entry):
            ref = shader_registry.builtin_shader_reference(entry)
            builtin_shader_refs[entry['template_shader_name']] = ref
            continue
        p = tmpl_shaders / entry['template_file']
        txt = p.read_text(encoding='utf-8')
        m = re.search(r'Shader\s+"([^"]+)"', txt)
        if not m: raise RuntimeError(f'shader has no name: {p}')
        sname = m.group(1)
        if sname != entry['template_shader_name']:
            raise RuntimeError(f"template shader name mismatch for {p}: {sname} != {entry['template_shader_name']}")
        shader_name_to_file[sname] = p.name
        dst = shaders_dir / p.name; dst.write_text(txt, encoding='utf-8')
        rel = dst.relative_to(proposed).as_posix(); g = pguid(rel); shader_guids[sname] = g
        shader_files[sname] = {'file': rel, 'guid': g, 'sha256': sha256_file(dst)}
        write_text(Path(str(dst)+'.meta'), f'fileFormatVersion: 2\nguid: {g}\nShaderImporter:\n  externalObjects: {{}}\n  defaultTextures: []\n  nonModifiableTextures: []\n  preprocessorOverride: 0\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n')
    write_json(logs / 'shader_registry_selection.json', {
        'schema_version': 1, 'registry_set': set_name, 'required_shader_names': required_shader_names,
        'selected_template_files': [entry['template_file'] for entry in resolved_set['templates'] if entry.get('template_file')],
        'builtin_shaders': builtin_shader_refs,
        'fallback_only_names': sorted(resolved_set.get('fallback_names', set())),
        'selected_templates': [{'source_names': entry.get('source_names', [entry['template_shader_name']]),
                                'template_shader_name': entry['template_shader_name'],
                                'template_file': entry.get('template_file'),
                                'builtin_shader_name': entry.get('builtin_shader_name'),
                                'builtin_shader_reference': builtin_shader_refs.get(entry['template_shader_name']),
                                'fallback_names': entry.get('fallback_names', []),
                                'status': entry.get('status', 'UNKNOWN'),
                                'confirmed_behavior': entry.get('confirmed_behavior', []),
                                'inferred_behavior': entry.get('inferred_behavior', []),
                                'unknown_behavior': entry.get('unknown_behavior', [])} for entry in resolved_set['templates']]
    })
    cg = tmpl_shaders / cfg['materials']['neutral_include_name']
    if not cg.exists(): raise RuntimeError(f'missing neutral include {cg}')
    cg_dst = shaders_dir / cg.name; shutil.copy2(cg, cg_dst)
    cg_rel = cg_dst.relative_to(proposed).as_posix(); cg_g = pguid(cg_rel)
    write_text(Path(str(cg_dst)+'.meta'), f'fileFormatVersion: 2\nguid: {cg_g}\nShaderIncludeImporter:\n  externalObjects: {{}}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n')
    for required in required_shader_names:
        if (required not in source_to_template and required not in shader_name_to_file
                and required not in resolved_set.get('fallback_names', set())):
            raise RuntimeError(f'unknown shader template for {required} in registry set {set_name}')
    # texture export via AssetStudio
    asset = resolve_config_path(cfg['tools']['assetstudio_executable'], config_path=cfg.get('_path'), legacy_root=ROOT); env_as = assetstudio_env(cfg)
    tex_exports = {}; tex_assets = {}
    png_index = {}; exported_file_info = {}
    for bundle in cfg['materials']['texture_bundles']:
        outdir = sd / 'texture_exports' / bundle
        if outdir.exists(): remove_tree(outdir)
        outdir.mkdir(parents=True)
        bundle_path = ctx.stage_dir('01_discovery') / 'extracted/character' / f'{bundle}.unity3d'
        cmd = [asset, bundle_path, '-m', 'export', '-t', 'tex2d', '-o', outdir, '-g', 'none', '-f', 'assetName_pathID', '--log-level', 'info']
        r = run_command(cmd, env=env_as, log_path=logs / f'export_textures_{bundle}.log')
        if r['exit_code'] != 0: raise RuntimeError(f'texture export failed for {bundle}: exit {r["exit_code"]}')
        all_files = sorted(outdir.glob('*.png'))
        by_pid = _index_exported_pngs(all_files)
        if is_hq_only(cfg):
            planned = [t for t in cfg['materials']['texture_plan'] if t['source_bundle'] == bundle]
            files = []
            for t in planned:
                matches = by_pid.get(str(t['source_path_id']), [])
                if len(matches) != 1:
                    raise RuntimeError(f'expected exactly one exported PNG for planned HQ_ONLY texture {t["name"]} in {bundle}, found {[p.name for p in matches]}')
                files.append(matches[0])
            # Remove unreferenced raw export PNGs from the intermediate stage directory;
            # only HQ-material-referenced textures are included in HQ_ONLY results.
            selected = set(files)
            for p in all_files:
                if p not in selected:
                    p.unlink()
            files = sorted(files)
        else:
            files = all_files
        file_records = []
        for p in files:
            digest = sha256_file(p); size = path_for_io(p).stat().st_size
            exported_file_info[(bundle, p.name)] = {'sha256': digest, 'size': size}
            file_records.append({'name': p.name, 'sha256': digest, 'size': size})
        if not files: raise RuntimeError(f'no PNG textures exported for {bundle}')
        png_index[bundle] = by_pid
        tex_exports[bundle] = {'output_dir': outdir.relative_to(ROOT).as_posix() if outdir.is_relative_to(ROOT) else str(outdir), 'count': len(files),
                               'files': file_records}
    total_exported = sum(x['count'] for x in tex_exports.values())
    if total_exported != cfg['materials']['expected_texture_occurrences']:
        raise RuntimeError(f'exported texture occurrence count {total_exported} != expected {cfg["materials"]["expected_texture_occurrences"]}')
    for t in cfg['materials']['texture_plan']:
        name = t['name']; bundle = t['source_bundle']; pid = t['source_path_id']
        cands = png_index.get(bundle, {}).get(str(pid), [])
        if len(cands) != 1:
            raise RuntimeError(f'expected exactly one exported PNG for {name} ({bundle} @{pid}), found {[p.name for p in cands]}')
        src = cands[0]
        with src.open('rb') as fh:
            header = fh.read(24)
        if header[:8] != b'\x89PNG\r\n\x1a\n': raise RuntimeError(f'invalid PNG for {name}')
        w, h = struct.unpack('>II', header[16:24])
        if (w, h) != (t['width'], t['height']): raise RuntimeError(f'texture dimensions mismatch for {name}: {w}x{h} != {t["width"]}x{t["height"]}')
        dst = textures_dir / f'{name}.png'; shutil.copy2(src, dst)
        rel = dst.relative_to(proposed).as_posix(); g = pguid(rel)
        write_text(Path(str(dst)+'.meta'), TEX_META_TEMPLATE.format(guid=g))
        info = exported_file_info[(bundle, src.name)]
        tex_assets[name] = {'name': name, 'file': rel, 'guid': g, 'sha256': info['sha256'],
                            'width': w, 'height': h, 'source_bundle': bundle, 'source_path_id': pid,
                            'source_format_raw': t['source_format_raw'], 'size_bytes': info['size']}
    if len(tex_assets) != cfg['materials']['expected_unique_texture_names']:
        raise RuntimeError('unique texture count mismatch')
    # material plan parse fresh dumps
    hq_only = is_hq_only(cfg)
    variant_labels = cfg['source']['variants']
    override_by_key = {(o['variant'], o['material'], o['property']): o
                       for o in cfg['materials'].get('texture_overrides', [])}
    plans_by_bundle = {}
    for plan in cfg['materials']['material_plan']:
        plans_by_bundle.setdefault(plan['bundle'], []).append(plan)
    material_dump_index = {}
    for bundle, plans in plans_by_bundle.items():
        dump_dir = ctx.stage_dir('02_analysis') / 'dumps/character' / bundle
        material_dump_index[bundle] = _index_material_dumps(dump_dir, plans)
    tex_by_name = {t['name']: t for t in cfg['materials']['texture_plan']}
    tex_guids = {k: v['guid'] for k, v in tex_assets.items()}
    blocked_materials = shader_registry.blocked_material_map(resolved_set)
    mat_assets = []; material_value_sanitizations = []
    for plan in cfg['materials']['material_plan']:
        bundle = plan['bundle']; name = plan['name']; variant = plan['variant']
        _, md = material_dump_index[bundle][(name, plan['source_path_id'])]
        shader_ref = (md.get('m_Shader') or {}).get('m_PathID')
        if shader_ref != plan['shader_path_id']:
            raise RuntimeError(f"material {name} shader path_id {shader_ref} != config {plan['shader_path_id']}")
        src_tex, floats, colors = _parse_material_dump(md)
        derived_bindings = derive_source_texture_bindings(src_tex)
        if set(derived_bindings) != {b['property'] for b in plan['texture_bindings']}:
            raise RuntimeError(
                f"source texture property mismatch for {name}: source={sorted(src_tex)} config={sorted(b['property'] for b in plan['texture_bindings'])}")
        shader_name = plan['shader_name']
        template_shader_name = source_to_template.get(shader_name)
        if template_shader_name is None:
            raise RuntimeError(f"unknown shader template for material {name}: {shader_name!r} not in registry set {set_name!r}")
        template_entry = resolved_set['by_template'][template_shader_name]
        try:
            shader_registry.validate_no_blocked_materials(
                resolved_set, [name], context=f"material {name} (source {shader_name}, set {set_name})",
                blocked_map=blocked_materials)
            shader_registry.validate_material_value_constraints(
                template_entry, floats, colors,
                context=f"material {name} (source {shader_name}, set {set_name})")
        except shader_registry.ShaderRegistryError as exc:
            raise RuntimeError(str(exc)) from exc
        _san_floats, _san_colors, value_conversions = sanitize_material_saved_properties(md)
        for conv in value_conversions:
            material_value_sanitizations.append({**conv, 'variant': variant, 'bundle': bundle})
        if shader_registry.is_builtin_entry(template_entry):
            if template_shader_name not in builtin_shader_refs:
                raise RuntimeError(f'missing builtin shader reference for {template_shader_name} (source {shader_name})')
            material_shader_ref = builtin_shader_refs[template_shader_name]
            material_shader_guid = None
            material_shader_kind = 'builtin'
        else:
            if template_shader_name not in shader_guids:
                raise RuntimeError(f'missing shader GUID for {template_shader_name} (source {shader_name})')
            material_shader_guid = shader_guids[template_shader_name]
            material_shader_ref = {'fileID': 4800000, 'guid': material_shader_guid, 'type': 3}
            material_shader_kind = 'template'
        # verify source path IDs against configured texture plan where present
        for b in plan['texture_bindings']:
            prop = b['property']; source_state = derived_bindings[prop]
            ov = override_by_key.get((variant, name, prop))
            if ov is not None:
                if b.get('binding_state') != 'INFERRED' or b.get('source_binding_state') != 'SOURCE_UNSET' or not b.get('required'):
                    raise RuntimeError(f"config override declaration for {name}.{prop} does not match INFERRED SOURCE_UNSET required material_plan binding")
                if b.get('texture_name') != ov.get('texture_name'):
                    raise RuntimeError(f"override declaration texture mismatch for {name}.{prop}: plan={b.get('texture_name')} declaration={ov.get('texture_name')}")
                if source_state['source_binding_state'] != 'SOURCE_UNSET' or source_state['required']:
                    raise RuntimeError(f"override declaration for {name}.{prop} requires SOURCE_UNSET source state, found {source_state['source_binding_state']}")
                if b['texture_name'] not in tex_assets:
                    raise RuntimeError(f"override declaration texture {name}.{prop} not in generated texture assets: {b['texture_name']}")
                continue
            if b.get('binding_state') == 'INFERRED':
                raise RuntimeError(f"material {name}.{prop} declares INFERRED binding without config materials.texture_overrides declaration")
            if bool(b['required']) != source_state['required']:
                raise RuntimeError(
                    f"source/config texture binding mismatch for {name}.{prop}: source PathID {src_tex[prop].get('path_id')} "
                    f"=> {source_state['source_binding_state']}, config required={b['required']} binding_state={b['binding_state']!r}")
            if source_state['required']:
                tp = tex_by_name[b['texture_name']]
                sp = src_tex.get(prop, {})
                if sp.get('path_id') not in (0, None, tp['source_path_id']):
                    # allow cross-bundle IDs only if name matches known texture asset; fail if clearly another texture
                    raise RuntimeError(f"source material {name}.{prop} path_id {sp.get('path_id')} != configured {tp['source_path_id']}")
        try:
            TBP.validate_stage_source_unset_maintex(
                material_name=name, variant=variant, shader_name=shader_name,
                source_bindings=derived_bindings,
                plan_bindings=plan['texture_bindings'],
                override_by_key=override_by_key)
        except TBP.TextureBindingReviewRequired as exc:
            raise RuntimeError(str(exc)) from exc
        variant_dir = variant_labels[variant]
        rel_mat = f'Resources/Materials/{variant_dir}/{name}.mat'
        mat_path = dest_root / rel_mat
        mguid = pguid(str(mat_path.relative_to(proposed)))
        mtext = _make_material_yaml(md, plan['texture_bindings'], tex_guids, material_shader_ref, src_tex,
                                    sanitized=(_san_floats, _san_colors))
        mat_path.parent.mkdir(parents=True, exist_ok=True); mat_path.write_text(mtext, encoding='utf-8')
        write_text(Path(str(mat_path)+'.meta'), f'fileFormatVersion: 2\nguid: {mguid}\nNativeFormatImporter:\n  externalObjects: {{}}\n  mainObjectFileID: 2100000\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n')
        rel_asset = (assets_root + '/' + rel_mat)
        mat_assets.append({'variant': variant, 'name': name, 'bundle': bundle, 'source_material_path_id': plan['source_path_id'],
                           'shader_name': shader_name, 'shader_kind': material_shader_kind,
                           'shader_guid': material_shader_guid, 'shader_reference': material_shader_ref,
                           'material_file': rel_asset, 'material_guid': mguid,
                           'material_sha256': sha256_file(mat_path),
                           'texture_bindings': [{'property': b['property'], 'binding_state': b['binding_state'],
                                                 'source_binding_state': derived_bindings[b['property']]['source_binding_state'],
                                                 'source_path_id': derived_bindings[b['property']]['source_path_id'],
                                                 'texture_name': b.get('texture_name'),
                                                 'required': (True if b.get('binding_state') == 'INFERRED' else derived_bindings[b['property']]['required']),
                                                 'texture_guid': tex_assets[b['texture_name']]['guid'] if b.get('texture_name') else None}
                                                for b in plan['texture_bindings']]})
    # canonical slot mapping (one place)
    variants_out = []
    ordered_variants = [v for v in ('hq', 'base') if v in configured_variants(cfg)]
    mat_by_key = {(m['variant'], m['name']): m for m in mat_assets}
    for variant in ordered_variants:
        label = variant_labels[variant]
        slots = []
        for rp in cfg['materials']['renderer_plan']:
            if rp['variant'] != variant: continue
            prefix = cfg['geometry']['variant_prefixes'][variant]
            renderer_name = f"{prefix}_{rp['suffix']}"
            for sl in rp['slots']:
                mat = mat_by_key.get((variant, sl['material_name']))
                if mat is None:
                    raise RuntimeError(f"missing material asset for renderer slot {variant}/{sl['material_name']}")
                tb_out = []
                for tb in mat['texture_bindings']:
                    rec = {'property': tb['property'], 'required': tb['required'],
                           'sourceBindingState': tb['source_binding_state'],
                           'textureName': tb.get('texture_name')}
                    if tb.get('binding_state') == 'INFERRED':
                        rec['bindingState'] = 'INFERRED'
                    tb_out.append(rec)
                slots.append({'variant': label, 'renderer': renderer_name, 'sourceRenderer': rp['source_renderer'],
                              'slotIndex': sl['slot_index'], 'material': sl['material_name'],
                              'materialAssetPath': mat['material_file'], 'materialResourcePath': mat['material_file'].split('/Resources/', 1)[1].rsplit('.mat', 1)[0],
                              'materialGuid': mat['material_guid'], 'shader': mat['shader_name'],
                              'textureBindings': tb_out})
        fbx_rel = cfg['names']['model_fbx_hq'] if label == 'HQ' else cfg['names']['model_fbx_base']
        prefab_rel = cfg['names']['prefab_paths'][label]
        variants_out.append({'variant': label,
                             'modelResourcePath': cfg['names']['model_resource_hq'] if label == 'HQ' else cfg['names']['model_resource_base'],
                             'fbxAssetPath': fbx_rel, 'fbxGuid': pguid(fbx_rel),
                             'prefabAssetPath': prefab_rel, 'prefabGuid': pguid(prefab_rel),
                             'materialFolder': f'{assets_root}/Resources/Materials/{label}',
                             'slots': slots})
    slot_map = {'schema_version': 1, 'character': cfg['character']['name'], 'costume': cfg['costume']['name'],
                'single_source_of_truth': 'stage 04 material_slot_mapping.json; copied to Assets/.../Resources/MaterialSlotMapping.json',
                'source_evidence': 'fresh AssetStudio JSON dumps + source-verified config material/texture plan',
                'variants': variants_out}
    if hq_only:
        slot_map['variant_profile_label'] = 'HQ_ONLY'
        slot_map['coverage'] = 'HQ_ONLY: HQ variant mapping only; Base variant absent; not full Base+HQ coverage'
    write_json(sd / 'material_slot_mapping.json', slot_map)
    # source-binding audit: required slots derived from fresh source PathIDs, source-unset slots explicit
    source_set_slots = []; source_unset_slots = []; inferred_slots = []
    for m in mat_assets:
        for tb in m['texture_bindings']:
            entry = {'variant': m['variant'], 'material': m['name'], 'property': tb['property'],
                     'state': tb['source_binding_state'], 'source_path_id': tb['source_path_id']}
            if tb.get('binding_state') == 'INFERRED':
                entry.update({'binding_state': 'INFERRED', 'source_binding_state': 'SOURCE_UNSET',
                              'texture_name': tb.get('texture_name'), 'required': True})
                inferred_slots.append(entry)
            elif tb['source_binding_state'] == 'SOURCE_SET':
                source_set_slots.append(entry)
            else:
                source_unset_slots.append(entry)
    source_unset_slots.sort(key=lambda x: (x['variant'], x['material'], x['property']))
    source_set_slots.sort(key=lambda x: (x['variant'], x['material'], x['property']))
    inferred_slots.sort(key=lambda x: (x['variant'], x['material'], x['property']))
    # report
    report = {'schema_version': 1, 'stage': STAGE_ID, 'status': 'PASSED',
              'shader_assets': shader_files, 'builtin_shaders': builtin_shader_refs,
              'material_value_sanitizations': material_value_sanitizations,
              'shader_include': {'name': cg.name, 'guid': cg_g, 'sha256': sha256_file(cg_dst)},
              'texture_assets': tex_assets, 'material_assets': mat_assets,
              'texture_exports': tex_exports,
              'summary': {'shader_count': len(shader_files), 'texture_occurrences_exported': total_exported,
                          'unique_textures': len(tex_assets), 'materials': len(mat_assets),
                          'max_texenv_missing': 0},
              'texture_binding_audit': {
                  'derivation': 'fresh AssetStudio material dump m_SavedProperties.m_TexEnvs[].Value.m_Texture.m_PathID: nonzero => SOURCE_SET (required bound), 0/absent => SOURCE_UNSET (passes, no placeholder)',
                  'source_set_slot_count': len(source_set_slots),
                  'source_unset_slot_count': len(source_unset_slots),
                  'source_unset_slots': source_unset_slots,
                  'source_set_slots': source_set_slots,
                  **({'inferred_binding_slot_count': len(inferred_slots), 'inferred_bindings': inferred_slots} if hq_only or inferred_slots else {})},
              'limitations': ['Shader source is an authored neutral approximation; Unity compile/render NOT_TESTED.']}
    if hq_only:
        report['variant_profile_label'] = 'HQ_ONLY'
        report['coverage'] = 'HQ_ONLY: HQ materials/textures only; Base materials/textures absent; unreferenced textures excluded as unused'
        report['not_applicable_checks'] = [{'name': 'base_materials_textures', 'status': 'NOT_APPLICABLE',
                                            'reason': 'declared HQ_ONLY profile: Base geometry/texture bundles absent'}]
    write_json(sd / 'materials.json', report)
    tex_mapping = {'schema_version': 1, 'textures': [tex_assets[k] for k in sorted(tex_assets)]}
    shader_an = {'schema_version': 1, 'shader_names_used': cfg['materials']['shader_names_used'],
                 'shader_names_embedded_extra': cfg['materials']['shader_names_embedded_extra'],
                 'shader_files': shader_files, 'builtin_shaders': builtin_shader_refs,
                 'fallback_only_names': sorted(resolved_set.get('fallback_names', set())),
                 'neutral_include': cg.name}
    if hq_only:
        tex_mapping['variant_profile_label'] = 'HQ_ONLY'
        shader_an['variant_profile_label'] = 'HQ_ONLY'
    write_json(sd / 'texture_mapping.json', tex_mapping)
    write_json(sd / 'shader_analysis.json', shader_an)
    return report
