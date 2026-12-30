from __future__ import annotations
import json, re, shutil, hashlib
from pathlib import Path
from character_pipeline.core.util import resolve_config_path, ROOT, read_json, write_json, write_text, sha256_file, stable_guid, resource_path, resource_text, path_for_io, remove_tree
from character_pipeline.configuration.config import configured_variants, is_hq_only, resolve_unity_template_project
from character_pipeline.add.unity_emit import render_meta, native_meta, render_fbx_meta, render_prefab_yaml, render_standalone_controller_cs, apply_cs_profile_tokens

STAGE_ID = "07_unity"

def _replace_tokens(text, mapping):
    for k, v in mapping.items(): text = text.replace(k, v)
    return text

def run(ctx) -> dict:
    cfg = ctx.cfg; sd = ctx.stage_dir(STAGE_ID); sd.mkdir(parents=True, exist_ok=True)
    hq_only = is_hq_only(cfg)
    active_variants = configured_variants(cfg)
    logs = ctx.run_dir / 'logs' / STAGE_ID; logs.mkdir(parents=True, exist_ok=True)
    proj = ctx.run_dir / 'unity_project'
    if proj.exists(): remove_tree(proj)
    proj.mkdir(parents=True)
    template_proj = resolve_unity_template_project(cfg)
    # ProjectSettings / Packages from bundled template project (legacy M7 path aliased)
    for d in ('ProjectSettings', 'Packages'):
        shutil.copytree(template_proj / d, proj / d)
    if (template_proj / '.gitignore').exists(): shutil.copy2(template_proj / '.gitignore', proj / '.gitignore')
    ps = proj / 'ProjectSettings/ProjectSettings.asset'
    pstext = ps.read_text(encoding='utf-8')
    pstext = re.sub(r'^  companyName: .*$', '  companyName: M8Pipeline', pstext, flags=re.M)
    product_name = f"{cfg['character']['slug']}_{cfg['costume']['slug']}_Prototype" + ('_HQ_ONLY' if hq_only else '')
    pstext = re.sub(r'^  productName: .*$', f"  productName: {product_name}", pstext, flags=re.M)
    ps.write_text(pstext, encoding='utf-8')
    assets_root = proj / cfg['unity']['assets_root']
    res = assets_root / 'Resources'
    seed = cfg['names']['controller_guid_prefix']
    def pguid(rel): return stable_guid(seed, rel)
    # tokens
    base_scene_path = cfg['unity']['scene_path'].replace('.unity', '_Base.unity')
    rep_cs = ',\n'.join('                "' + c + '"' for c in cfg['animation']['representative_clips'])
    tokens = {
        '__NAMESPACE__': cfg['names']['namespace'], '__CONTROLLER__': cfg['names']['controller_class'], '__BUILDER__': cfg['names']['builder_class'],
        '__PREFIX__': cfg['names']['asset_prefix'], '__SCENE_ROOT__': cfg['names']['scene_root_name'],
        '__SCENE_PATH__': cfg['unity']['scene_path'], '__BASE_SCENE_PATH__': base_scene_path,
        '__GROUND_ASSET_PATH__': cfg['unity']['assets_root'] + '/Resources/Materials/PrototypeGround.mat',
        '__MAPPING_ASSET_PATH__': cfg['unity']['assets_root'] + '/Resources/MaterialSlotMapping.json',
        '__MODEL_ASSET_PREFIX__': cfg['unity']['assets_root'] + '/Resources/Models/' + cfg['names']['asset_prefix'] + '_Integrated_',
        '__REPRESENTATIVE_CLIPS_CS__': rep_cs,
        '__FACIAL_POSE_ASSET_PATH__': cfg['unity']['assets_root'] + '/Resources/Animations/facial_pose_data.json',
        '__ROOT_BONE__': cfg['armature']['root_bone'],
        '__MODEL_RESOURCE_HQ__': cfg['names']['model_resource_hq'],
        '__CONTROLLER_GUID__': pguid(cfg['unity']['controller_script']),
        '__REPRESENTATIVE_CLIP_LINES__': '\n'.join('  - ' + c for c in cfg['animation']['representative_clips']),
    }
    # directory structure
    for d in ['Scripts', 'Editor', 'Scenes', 'Prefabs']:
        (assets_root / d).mkdir(parents=True, exist_ok=True)
    # copy Resources from stages 4/5/3
    stage4 = ctx.stage_dir('04_materials'); stage5 = ctx.stage_dir('05_animation'); stage3 = ctx.stage_dir('03_geometry')
    proposed = stage4 / 'proposed_unity' / cfg['unity']['assets_root'] / 'Resources'
    if not proposed.is_dir(): raise RuntimeError(f'missing stage 04 proposed resources: {proposed}')
    for sub in ('Shaders', 'Textures', 'Materials'):
        shutil.copytree(proposed / sub, res / sub)
    (res / 'Models').mkdir(parents=True, exist_ok=True)
    (res / 'Animations').mkdir(parents=True, exist_ok=True)
    # canonical mapping copy
    mapping_src = stage4 / 'material_slot_mapping.json'
    shutil.copy2(mapping_src, res / 'MaterialSlotMapping.json')
    map_guid = pguid(cfg['unity']['assets_root'] + '/Resources/MaterialSlotMapping.json')
    write_text(Path(str(res / 'MaterialSlotMapping.json') + '.meta'), render_meta('text', map_guid))
    # animations
    anim_src = stage5 / 'unity_animations'
    for p in sorted(anim_src.glob('*.anim')):
        shutil.copy2(p, res / 'Animations' / p.name); shutil.copy2(Path(str(p) + '.meta'), res / 'Animations' / (p.name + '.meta'))
    for fn in ('facial_pose_data.json', 'facial_pose_data.json.meta'):
        shutil.copy2(anim_src / fn, res / 'Animations' / fn)
    # FBX files and persistent externalObjects meta
    geo = read_json(stage3 / 'geometry.json')
    mapping = read_json(mapping_src)
    variants_by_label = {v['variant']: v for v in mapping['variants']}
    fbx_written = []
    for variant in [v for v in ('base', 'hq') if v in active_variants]:
        label = cfg['source']['variants'][variant]
        dst_rel = cfg['names']['model_fbx_hq'] if variant == 'hq' else cfg['names']['model_fbx_base']
        src_fbx = ROOT / geo['variants'][variant]['fbx_path']
        dst = proj / dst_rel; dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(src_fbx, dst)
        fg = pguid(dst_rel); vm = variants_by_label[label]
        entries = [(slot['material'], slot['materialGuid']) for slot in vm['slots']]
        mt = render_fbx_meta(fg, vm['slots'])
        Path(str(dst) + '.meta').write_text(mt, encoding='utf-8')
        fbx_written.append({'variant': label, 'fbxAssetPath': dst_rel, 'fbxGuid': fg, 'sha256': sha256_file(dst), 'externalObjects': dict(entries)})
    # prefabs
    for label, vm in variants_by_label.items():
        prefab_rel = vm['prefabAssetPath']; prefab_path = proj / prefab_rel; prefab_path.parent.mkdir(parents=True, exist_ok=True)
        prefab_path.write_text(render_prefab_yaml(prefab_rel, vm['fbxGuid'], root_seed='m8-prefab-root::'), encoding='utf-8')
        write_text(Path(str(prefab_path) + '.meta'), render_meta('prefab', vm['prefabGuid']))
    # C# templates
    cs_template_dir = resolve_config_path(cfg['tools']['cs_template_dir'], config_path=cfg.get('_path'), legacy_root=ROOT)
    cs_files = [
        ('controller.cs.tmpl', cfg['unity']['controller_script']),
        ('CharacterMaterialSlotMap.cs.tmpl', cfg['unity']['assets_root'] + '/Scripts/CharacterMaterialSlotMap.cs'),
        ('CharacterSceneBuilder.cs.tmpl', cfg['unity']['scene_builder']),
        ('CharacterMaterialMapping.cs.tmpl', cfg['unity']['assets_root'] + '/Editor/CharacterMaterialMapping.cs'),
        ('CharacterModelMaterialPostprocessor.cs.tmpl', cfg['unity']['assets_root'] + '/Editor/CharacterModelMaterialPostprocessor.cs'),
        ('CharacterPrefabBuilder.cs.tmpl', cfg['unity']['assets_root'] + '/Editor/CharacterPrefabBuilder.cs'),
        ('CharacterEditorValidator.cs.tmpl', cfg['unity']['assets_root'] + '/Editor/CharacterEditorValidator.cs'),
    ]
    cs_written = []
    for tmpl, rel in cs_files:
        tmpl_text = (cs_template_dir / tmpl).read_text(encoding='utf-8')
        if tmpl == 'controller.cs.tmpl' and '__MODEL_RESOURCE_PATH__' in tmpl_text:
            text = render_standalone_controller_cs(tmpl_text, cfg)
        else:
            text = _replace_tokens(tmpl_text, tokens)
        text = apply_cs_profile_tokens(text, tmpl, cfg, hq_only=hq_only)
        p = proj / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text, encoding='utf-8')
        g = pguid(rel)
        write_text(Path(str(p) + '.meta'), render_meta('cs', g))
        cs_written.append({'assetPath': rel, 'guid': g, 'sha256': sha256_file(p)})
    # ground material + meta
    shutil.copy2(resource_path('templates/unity/PrototypeGround.mat'), res / 'Materials/PrototypeGround.mat')
    gg = pguid(cfg['unity']['assets_root'] + '/Resources/Materials/PrototypeGround.mat')
    write_text(Path(str(res / 'Materials/PrototypeGround.mat') + '.meta'), native_meta(gg))
    # scene
    scene_path = cfg['unity']['scene_path']; scene_file = proj / scene_path; scene_file.parent.mkdir(parents=True, exist_ok=True)
    scene_txt = _replace_tokens(resource_text('templates/unity/PrototypeScene.unity.tmpl'), tokens)
    scene_file.write_text(scene_txt, encoding='utf-8')
    scene_guid = pguid(scene_path)
    write_text(Path(str(scene_file) + '.meta'), render_meta('default', scene_guid))
    eb = proj / 'ProjectSettings/EditorBuildSettings.asset'; et = eb.read_text(encoding='utf-8')
    et = re.sub(r'  - enabled: 1\n    path: .*\n    guid: [0-9a-f]{32}', f'  - enabled: 1\n    path: {scene_path}\n    guid: {scene_guid}', et)
    # ensure at least path/guid updated even if template line differs
    if scene_path not in et:
        et = re.sub(r'path: .*', f'path: {scene_path}', et); et = re.sub(r'guid: [0-9a-f]{32}', f'guid: {scene_guid}', et)
    eb.write_text(et, encoding='utf-8')
    # folder metas for every directory under assets_root
    for d in sorted([assets_root] + [p for p in assets_root.rglob('*') if p.is_dir()]):
        mp = Path(str(d) + '.meta')
        if mp.exists(): continue
        rel = d.relative_to(proj).as_posix(); g = stable_guid('m8-folder', rel)
        write_text(mp, render_meta('folder', g))
    # provenance
    prov = {'schema_version': 1, 'pipeline_version': '1.0.0', 'run_name': cfg['run_name'],
            'character': cfg['character'], 'costume': cfg['costume'], 'unity_target': cfg['unity']['target_version'],
            'source': {'source_root': cfg['source']['source_root'], 'shared_shader_root': cfg['source']['shared_shader_root']},
            'generated_assets': 0, 'generated_asset_hashes': {}, 'deterministic': True}
    if hq_only:
        prov['variant_profile_label'] = 'HQ_ONLY'
        prov['coverage'] = 'HQ_ONLY: HQ prefab/model/materials/animations only; Base variant absent; Base validator checks NOT_APPLICABLE'
    records = {}
    for p in sorted(assets_root.rglob('*')):
        if p.is_file() and p.name != 'PROVENANCE.json':
            records[p.relative_to(proj).as_posix()] = {'size': path_for_io(p).stat().st_size, 'sha256': sha256_file(p)}
    prov['generated_assets'] = len(records); prov['generated_asset_hashes'] = records
    write_json(assets_root / 'PROVENANCE.json', prov)
    write_text(Path(str(assets_root / 'PROVENANCE.json') + '.meta'), render_meta('default', pguid(cfg["unity"]["assets_root"] + "/PROVENANCE.json")))
    # README with exact Unity Editor validator command
    validator_asset = cfg['unity']['assets_root'] + '/Editor/CharacterEditorValidator.cs'
    batch_cmd = f'{cfg["unity"]["target_version"]} Unity command documented: Unity -batchmode -quit -projectPath <workspace>/runs/{cfg["run_name"]}/unity_project> -executeMethod {cfg["names"]["namespace"]}.EditorTools.CharacterEditorValidator.RunBatch -logFile <log>'
    if hq_only:
        readme = f'''# {cfg['character']['name']} — {cfg['costume']['name']} M8 Unity Project (HQ_ONLY)

Generated by `tools/character_pipeline` (run `{cfg['run_name']}`). Target Unity {cfg['unity']['target_version']}, Built-in Render Pipeline, New Input System.

**Coverage label: HQ_ONLY.** Base geometry/material/texture variants are absent from the source package (declared `source.variant_profile: hq-only`); this project is not full Base + HQ coverage. Base validator checks are listed as `NOT_APPLICABLE`.

- Scene (HQ_ONLY): `{scene_path}`; builder menu: `M8 Pipeline/Build {cfg['names']['asset_prefix']}Prototype Scene`.
- Ready prefab (HQ_ONLY): `{variants_by_label['HQ']['prefabAssetPath']}`.
- Canonical slot mapping: `{cfg['unity']['assets_root']}/Resources/MaterialSlotMapping.json`.
- Runtime controller plays direct facial pose JSON (`Resources/Animations/facial_pose_data.json`); `.anim` assets are present with canonical paths.

## Unity Editor Validator (external, NOT_TESTED in container)

Menu: `M8 Pipeline/Run Unity Editor Validator`.
Batch mode (set report path optionally via `M8_VALIDATION_REPORT` env var):

```bash
{batch_cmd}
```

Report covers script/shader compile errors, missing/fallback/embedded materials on HQ_ONLY FBX/prefab, unbound required textures (including declared INFERRED override), unresolved facial pose targets, and the HQ_ONLY scene builder. Base checks are reported as `NOT_APPLICABLE` for declared HQ_ONLY coverage. Visual quality remains `REQUIRES_MANUAL_REVIEW`. A validator that has not been run is `NOT_TESTED`.
'''
    else:
        readme = f'''# {cfg['character']['name']} — {cfg['costume']['name']} M8 Unity Project

Generated by `tools/character_pipeline` (run `{cfg['run_name']}`). Target Unity {cfg['unity']['target_version']}, Built-in Render Pipeline, New Input System.

- Scene: `{scene_path}`; builder menu: `M8 Pipeline/Build {cfg['names']['asset_prefix']}Prototype Scene` and `(Base)`.
- Ready prefabs: `{variants_by_label['HQ']['prefabAssetPath']}` and `{variants_by_label['Base']['prefabAssetPath']}`.
- Canonical slot mapping: `{cfg['unity']['assets_root']}/Resources/MaterialSlotMapping.json`.
- Runtime controller plays direct facial pose JSON (`Resources/Animations/facial_pose_data.json`); `.anim` assets are present with canonical paths.

## Unity Editor Validator (external, NOT_TESTED in container)

Menu: `M8 Pipeline/Run Unity Editor Validator`.
Batch mode (set report path optionally via `M8_VALIDATION_REPORT` env var):

```bash
{batch_cmd}
```

Report covers script/shader compile errors, missing/fallback/embedded materials on Base/HQ FBX and prefabs, unbound required textures, unresolved facial pose targets, and both scene builder variants. Visual quality remains `REQUIRES_MANUAL_REVIEW`. A validator that has not been run is `NOT_TESTED`.
'''
    (proj / 'README.md').write_text(readme, encoding='utf-8')
    report = {'schema_version': 1, 'stage': STAGE_ID, 'status': 'PASSED', 'unity_project': str(proj.relative_to(ROOT)) if proj.is_relative_to(ROOT) else str(proj),
              'target_version': cfg['unity']['target_version'], 'files': {
                  'models': fbx_written, 'code': cs_written, 'scene': {'assetPath': scene_path, 'guid': scene_guid},
                  'prefabs': [{'variant': l, 'assetPath': v['prefabAssetPath'], 'guid': v['prefabGuid']} for l, v in sorted(variants_by_label.items())],
                  'mapping': {'assetPath': cfg['unity']['assets_root'] + '/Resources/MaterialSlotMapping.json', 'guid': map_guid, 'sha256': sha256_file(res / 'MaterialSlotMapping.json')},
                  'provenance_asset_count': prov['generated_assets']},
              'validator': {'script': validator_asset, 'menu': 'M8 Pipeline/Run Unity Editor Validator',
                            'batch_command_template': batch_cmd, 'status': 'NOT_TESTED'},
              'limitations': ['Unity Editor unavailable in container; Unity compile/import/runtime/visual validation NOT_TESTED.']}
    if hq_only:
        report['variant_profile_label'] = 'HQ_ONLY'
        report['coverage'] = 'HQ_ONLY: generated Unity project contains HQ_ONLY model/prefab/materials/scene only; no Base outputs or Base coverage'
        report['not_applicable_checks'] = [{'name': 'base_variant_fbx_prefab_scene_and_validator', 'status': 'NOT_APPLICABLE',
                                             'reason': 'declared HQ_ONLY profile: Base geometry/material/texture bundles absent'}]
    write_json(sd / 'unity_author_report.json', report)
    return report
