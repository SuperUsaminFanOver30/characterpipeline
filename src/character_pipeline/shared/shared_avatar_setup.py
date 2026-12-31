"""Unity Avatar Setup integration helpers for shared CharacterPipeline projects."""
from __future__ import annotations

AVATAR_SETUP_CONFIG_KIND = 'avatar_setup_config'


def is_avatar_setup_config_path(rel: str) -> bool:
    """Return True for user-editable AvatarSetupConfig*.json files and their .meta."""
    rel = rel.replace('\\', '/')
    if not (rel.startswith('Assets/') or '/' not in rel):
        return False
    name = rel.rsplit('/', 1)[-1]
    if name.endswith('.meta'):
        name = name[:-5]
    if not name.endswith('.json'):
        return False
    return name[:-5].startswith('AvatarSetupConfig')


def avatar_setup_config_rel(costume_id: str, label: str) -> str:
    return f'Assets/Characters/{costume_id}/AvatarSetupConfig_{label}.json'


def avatar_setup_report_rel(costume_id: str, label: str, stage: str = 'all') -> str:
    return f'Pipeline/avatar_setup/reports/{costume_id}_{label}_{stage}.json'


def build_avatar_setup_config(costume_id: str, label: str, fbx_rel: str, prefab_rel: str) -> dict:
    return {
        'schema_version': 1,
        'source_fbx_path': fbx_rel,
        'target': {
            'prefab_path': prefab_rel,
            'avatar_root_path': '',
            'root_resolution': 'auto_unique_child',
            'auto_locate_prefab': False,
            'create_prefab_if_missing': False,
            'prefab_create_folder': 'Assets/AvatarSetup/Prefabs',
        },
        'humanoid': {
            'overwrite_existing_mapping': False,
            'auto_generate_if_unspecified': False,
            'preset_path': '',
            'save_preset_path': '',
            'chest_mapping_override': '',
            'upper_chest_mapping_override': '',
            'bone_overrides': [],
            'allow_inferred_chest_from_hierarchy': True,
            'allow_inferred_spine_from_hierarchy': True,
        },
        'view_position': {
            'mode': 'Auto',
            'prefer_eye_bones': True,
            'left_eye_human_bone': 'LeftEye',
            'right_eye_human_bone': 'RightEye',
            'eye_offset': [0.0, 0.0, 0.0],
            'head_offset': [0.0, 0.07, 0.08],
            'scale_offset_with_avatar': True,
            'reference_avatar_height': 1.65,
            'bounds_margin_factor': 0.25,
            'max_head_distance_height_factor': 0.35,
        },
        'vrchat': {
            'overwrite_existing_descriptor_settings': False,
            'descriptor_type_full_name': 'VRC.SDK3.Avatars.Components.VRCAvatarDescriptor',
            'view_position_property_name': 'ViewPosition',
        },
        'run': {
            'mode': 'All',
            'dry_run': False,
            'require_vrchat_sdk': False,
            'report_path': avatar_setup_report_rel(costume_id, label, 'unified'),
        },
    }
