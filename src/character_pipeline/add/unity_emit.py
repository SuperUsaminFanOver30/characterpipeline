"""Shared Unity asset emitters: meta templates, FBX/prefab YAML, GUID remap, C# templates."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from character_pipeline.core.util import ROOT, resource_text

CS_META = """fileFormatVersion: 2
guid: {guid}
MonoImporter:
  externalObjects: {{}}
  serializedVersion: 2
  defaultReferences: []
  executionOrder: 0
  icon: {{instanceID: 0}}
  userData: 
  assetBundleName: 
  assetBundleVariant: 
"""
SHADER_META = """fileFormatVersion: 2
guid: {guid}
ShaderImporter:
  externalObjects: {{}}
  defaultTextures: []
  nonModifiableTextures: []
  preprocessorOverride: 0
  userData: 
  assetBundleName: 
  assetBundleVariant: 
"""
CGINC_META = """fileFormatVersion: 2
guid: {guid}
ShaderIncludeImporter:
  externalObjects: {{}}
  userData: 
  assetBundleName: 
  assetBundleVariant: 
"""
NATIVE_META = """fileFormatVersion: 2
guid: {guid}
NativeFormatImporter:
  externalObjects: {{}}
  mainObjectFileID: 2100000
  userData: 
  assetBundleName: 
  assetBundleVariant: 
"""
DEFAULT_META = """fileFormatVersion: 2
guid: {guid}
DefaultImporter:
  externalObjects: {{}}
  userData: 
  assetBundleName: 
  assetBundleVariant: 
"""
TEXT_META = """fileFormatVersion: 2
guid: {guid}
TextScriptImporter:
  externalObjects: {{}}
  userData: 
  assetBundleName: 
  assetBundleVariant: 
"""
FOLDER_META = """fileFormatVersion: 2
guid: {guid}
folderAsset: yes
DefaultImporter:
  externalObjects: {{}}
  userData: 
  assetBundleName: 
  assetBundleVariant: 
"""
PREFAB_META = """fileFormatVersion: 2
guid: {guid}
PrefabImporter:
  externalObjects: {{}}
  userData: 
  assetBundleName: 
  assetBundleVariant: 
"""

_META_TEMPLATES = {
    'cs': CS_META,
    'shader': SHADER_META,
    'cginc': CGINC_META,
    'native': NATIVE_META,
    'text': TEXT_META,
    'default': DEFAULT_META,
    'folder': FOLDER_META,
    'prefab': PREFAB_META,
}


def render_meta(kind: str, guid: str, *, main_object_file_id: int | None = None) -> str:
    if kind not in _META_TEMPLATES:
        raise ValueError(f'unknown meta template kind: {kind!r}')
    template = _META_TEMPLATES[kind]
    if kind == 'native' and main_object_file_id is not None:
        template = template.replace('mainObjectFileID: 2100000', f'mainObjectFileID: {int(main_object_file_id)}')
    return template.format(guid=guid)


def native_meta(guid: str, *, main_object_file_id: int = 2100000) -> str:
    return render_meta('native', guid, main_object_file_id=main_object_file_id)


def render_fbx_meta(guid: str, slots, *, template: str | None = None) -> str:
    """Render Model.fbx.meta with persistent externalObjects material remaps."""
    if template is None:
        template = resource_text('templates/unity/Model.fbx.meta.tmpl')
        template = template.replace('    materialImportMode: 1\n', '    materialImportMode: 2\n')
    if isinstance(slots, dict):
        pairs = list(slots.items())
    else:
        pairs = [(s['material'], s['materialGuid']) for s in slots]
    ext_lines = ['  externalObjects:']
    for mat_name, mat_guid in sorted(dict(pairs).items()):
        ext_lines += ['  - first:', '      type: UnityEngine:Material', '      assembly: UnityEngine.CoreModule',
                      '      name: ' + mat_name,
                      f'    second: {{fileID: 2100000, guid: {mat_guid}, type: 2}}']
    text = template.replace('guid: __GUID__', f'guid: {guid}', 1)
    return text.replace('  externalObjects: {}\n', '\n'.join(ext_lines) + '\n')


def render_prefab_yaml(prefab_rel: str, fbx_guid: str, *, root_seed: str) -> str:
    lid = int(hashlib.md5((root_seed + prefab_rel).encode()).hexdigest()[:16], 16) & 0x7fffffffffffffff
    return f'''%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1001 &{lid}
PrefabInstance:
  m_ObjectHideFlags: 0
  serializedVersion: 2
  m_Modification:
    m_TransformParent: {{fileID: 0}}
    m_Modifications: []
    m_RemovedComponents: []
    m_RemovedGameObjects: []
    m_AddedGameObjects: []
    m_AddedComponents: []
  m_SourcePrefab: {{fileID: 100100000, guid: {fbx_guid}, type: 3}}
'''


def remap_material_guid_refs(text: str, replacements: dict[str, str], *, on_unknown: str = 'keep',
                             context: str = 'material') -> str:
    if on_unknown not in ('keep', 'error'):
        raise ValueError(f'unknown on_unknown policy: {on_unknown!r}')
    def repl(match):
        guid = match.group(1)
        if guid in replacements:
            return 'guid: ' + replacements[guid]
        if on_unknown == 'keep':
            return match.group(0)
        raise ValueError(f'{context} references unknown GUID {guid} not in exported shader/texture set')
    return re.sub(r'guid: ([0-9a-f]{32})', repl, text)


CONTROLLER_TOKENS = (
    '__NAMESPACE__', '__CONTROLLER__', '__MODEL_RESOURCE_PATH__',
    '__GROUND_RESOURCE_PATH__', '__ANIM_RESOURCE_FOLDER__',
    '__FACIAL_POSE_RESOURCE_PATH__', '__LOAD_MAPPING_ARG__', '__PLAYABLE_GRAPH_NAME__',
)


def render_controller_cs(template_text: str, *, namespace: str, controller_class: str,
                         model_resource_path: str, include_material_mapping_field: bool,
                         ground_resource_path: str, animation_resource_folder: str,
                         facial_pose_resource_path: str, load_mapping_arg: str,
                         playable_graph_name: str) -> str:
    if '__MODEL_RESOURCE_PATH__' not in template_text:
        raise ValueError('controller template is not the unified parameterized template')
    text = template_text
    line_marker = '        __MATERIAL_MAPPING_FIELD_LINE__\n'
    if line_marker not in text:
        raise ValueError('controller template missing material mapping field marker')
    if include_material_mapping_field:
        text = text.replace(line_marker, '        public string materialMappingResourcePath = "";\n', 1)
    else:
        text = text.replace(line_marker, '', 1)
    replacements = {
        '__NAMESPACE__': namespace,
        '__CONTROLLER__': controller_class,
        '__MODEL_RESOURCE_PATH__': model_resource_path,
        '__GROUND_RESOURCE_PATH__': ground_resource_path,
        '__ANIM_RESOURCE_FOLDER__': animation_resource_folder,
        '__FACIAL_POSE_RESOURCE_PATH__': facial_pose_resource_path,
        '__LOAD_MAPPING_ARG__': load_mapping_arg,
        '__PLAYABLE_GRAPH_NAME__': playable_graph_name,
    }
    for key, value in replacements.items():
        if key not in text:
            raise ValueError(f'controller template missing token {key}')
        text = text.replace(key, value)
    unresolved = re.findall(r'__[A-Z][A-Z0-9_]*__', text)
    if unresolved:
        raise ValueError(f'controller template unresolved tokens: {sorted(set(unresolved))}')
    return text


def render_shared_controller_cs(template_text: str) -> str:
    return render_controller_cs(
        template_text,
        namespace='CharacterPipeline',
        controller_class='CharacterPrototypeController',
        model_resource_path='',
        include_material_mapping_field=True,
        ground_resource_path='CharacterPipeline/PrototypeGround',
        animation_resource_folder='',
        facial_pose_resource_path='',
        load_mapping_arg='materialMappingResourcePath',
        playable_graph_name='CharacterFacialPreview',
    )


def render_standalone_controller_cs(template_text: str, cfg: dict) -> str:
    prefix = cfg['names']['asset_prefix']
    return render_controller_cs(
        template_text,
        namespace=cfg['names']['namespace'],
        controller_class=cfg['names']['controller_class'],
        model_resource_path=f'Models/{prefix}_Integrated_HQ',
        include_material_mapping_field=False,
        ground_resource_path='Materials/PrototypeGround',
        animation_resource_folder='Animations',
        facial_pose_resource_path='Animations/facial_pose_data',
        load_mapping_arg='',
        playable_graph_name=f'{prefix}FacialPreview',
    )


_BASE_SCENE_METHOD_HQ = (
    '        // HQ_ONLY profile: Base scene builder omitted (Base variant absent by declared profile).\n\n'
)


def _base_scene_method_standard(cfg: dict) -> str:
    prefix = cfg['names']['asset_prefix']
    return (
        f'        [MenuItem("M8 Pipeline/Build {prefix}Prototype Scene (Base)")]\n'
        '        public static void BuildPrototypeSceneBase()\n'
        '        {\n'
        '            BuildPrototypeSceneForVariant("Base", BaseScenePath);\n'
        '        }\n\n'
    )


_EDITOR_INFERRED_DECL_HQ = '                            bool inferred = binding.bindingState == "INFERRED";\n'
_EDITOR_INFERRED_VALIDATION_HQ = (
    '                            if (inferred && !sourceUnset)\n'
    '                            {\n'
    '                                textureIssues.Add(slot.material + "." + binding.property + ": INFERRED binding must retain SOURCE_UNSET source state");\n'
    '                                continue;\n'
    '                            }\n'
)
def _editor_scene_checks_standard(cfg: dict) -> str:
    builder = cfg['names']['builder_class']
    return (
        f'            try {{ {builder}.BuildPrototypeSceneBase(); if (!File.Exists(BaseScenePath)) sceneIssues.Add("Base scene not created: " + BaseScenePath); }}\n'
        '            catch (Exception ex) { sceneIssues.Add("Base scene builder exception: " + ex.Message); }\n'
        '            checks.Add(new M8EditorValidationCheck { name = "scene_builder_both_variants", status = sceneIssues.Count == 0 ? "PASSED" : "FAILED", details = sceneIssues.Count == 0 ? "Builder created HQ and Base scenes." : string.Join("; ", sceneIssues) });\n'
    )
_EDITOR_SCENE_CHECKS_HQ = (
    '            checks.Add(new M8EditorValidationCheck { name = "scene_builder_hq_only", status = sceneIssues.Count == 0 ? "PASSED" : "FAILED", details = sceneIssues.Count == 0 ? "Builder created HQ_ONLY scene." : string.Join("; ", sceneIssues) });\n'
    '            checks.Add(new M8EditorValidationCheck { name = "base_variant_checks", status = "NOT_APPLICABLE", details = "Declared HQ_ONLY profile: Base geometry/material/texture bundles absent; Base FBX, prefab, scene-builder and animation checks are not applicable." });\n'
)


def apply_cs_profile_tokens(text: str, template_name: str, cfg: dict, *, hq_only: bool) -> str:
    """Resolve explicit profile tokens/partials in generated C# templates."""
    if template_name == 'CharacterMaterialSlotMap.cs.tmpl':
        marker = '        __PROFILE_BINDING_STATE_FIELD__\n'
        if marker not in text:
            if hq_only:
                raise ValueError(f'HQ_ONLY C# template missing __PROFILE_BINDING_STATE_FIELD__ token in {template_name}')
            return text
        return text.replace(marker, '        public string bindingState;\n' if hq_only else '', 1)
    if template_name == 'CharacterSceneBuilder.cs.tmpl':
        marker = '        __PROFILE_BASE_SCENE_METHOD__\n'
        if marker not in text:
            if hq_only:
                raise ValueError(f'HQ_ONLY C# template missing __PROFILE_BASE_SCENE_METHOD__ token in {template_name}')
            return text
        return text.replace(marker, _BASE_SCENE_METHOD_HQ if hq_only else _base_scene_method_standard(cfg), 1)
    if template_name == 'CharacterEditorValidator.cs.tmpl':
        required = [
            '__CS_TEXT_FBX_MATERIALS__', '__CS_TEXT_PREFABS__', '__CS_TEXT_FACIAL_POSE__',
            '__PROFILE_INFERRED_DECL__', '__PROFILE_INFERRED_VALIDATION__',
            '__PROFILE_TEXTURE_SOURCE_CONDITION__', '__PROFILE_SCENE_BUILDER_CHECKS__',
            '__PROFILE_PASS_STATUS__',
        ]
        if not any(token in text for token in required):
            if hq_only:
                raise ValueError(f'HQ_ONLY C# template missing profile tokens in {template_name}')
            return text
        missing = [token for token in required if token not in text]
        if missing:
            raise ValueError(f'C# template {template_name} missing profile tokens: {missing}')
        text = text.replace('__CS_TEXT_FBX_MATERIALS__',
                            'All HQ_ONLY FBX imported renderer material slots resolve to canonical external material assets.'
                            if hq_only else 'All Base/HQ FBX imported renderer material slots resolve to canonical external material assets.')
        text = text.replace('__CS_TEXT_PREFABS__',
                            'All HQ_ONLY ready prefab material slots resolve to canonical material assets.'
                            if hq_only else 'All Base/HQ ready prefabs resolve to canonical material assets.')
        text = text.replace('__CS_TEXT_FACIAL_POSE__',
                            'All facial pose clip/rest target paths resolved on HQ_ONLY model.'
                            if hq_only else 'All facial pose clip/rest target paths resolved on Base and HQ models.')
        text = text.replace('                            __PROFILE_INFERRED_DECL__\n',
                            _EDITOR_INFERRED_DECL_HQ if hq_only else '', 1)
        text = text.replace('                            __PROFILE_INFERRED_VALIDATION__\n',
                            _EDITOR_INFERRED_VALIDATION_HQ if hq_only else '', 1)
        text = text.replace('__PROFILE_TEXTURE_SOURCE_CONDITION__',
                            'sourceSet || inferred' if hq_only else 'sourceSet', 1)
        text = text.replace('            __PROFILE_SCENE_BUILDER_CHECKS__\n',
                            _EDITOR_SCENE_CHECKS_HQ if hq_only else _editor_scene_checks_standard(cfg), 1)
        text = text.replace('__PROFILE_PASS_STATUS__',
                            'c.status == "PASSED" || c.status == "NOT_APPLICABLE"'
                            if hq_only else 'c.status == "PASSED"', 1)
        return text
    return text
