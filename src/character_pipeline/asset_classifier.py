"""Canonical AssetStudio JSON dump classification and shared predicates.

The pipeline keeps two explicit classification profiles for backward-compatible
report counts (stage 02 analysis view and detailed source-loader view), while all
type predicates live here so stage analysis, source loading, animation helpers,
and verifier predicates share one implementation.
"""
from __future__ import annotations


def is_dict(d) -> bool:
    return isinstance(d, dict)


def is_shader(d) -> bool:
    return is_dict(d) and 'm_ParsedForm' in d


def is_material(d) -> bool:
    return is_dict(d) and 'm_SavedProperties' in d and 'm_Shader' in d


def is_texture_analysis(d) -> bool:
    return is_dict(d) and (
        ('m_TextureFormat' in d and 'm_StreamData' in d)
        or ('m_Width' in d and 'm_Height' in d and d.get('m_Width', 0) > 0 and 'm_StreamData' in d)
    )


def is_texture_basic(d) -> bool:
    return is_dict(d) and 'm_Width' in d and 'm_Height' in d


def is_mesh_analysis(d) -> bool:
    return is_dict(d) and ('m_VertexData' in d or 'm_SubMeshes' in d)


def is_mesh_strict(d) -> bool:
    return is_dict(d) and 'm_SubMeshes' in d and 'm_VertexData' in d


def is_skinned_mesh_renderer(d) -> bool:
    return is_dict(d) and 'm_Bones' in d and 'm_Mesh' in d


def is_assetbundle_analysis(d) -> bool:
    return is_dict(d) and 'm_PreloadTable' in d and 'm_Container' in d


def is_avatar_basic(d) -> bool:
    return is_dict(d) and 'm_AvatarSize' in d


def is_avatar_analysis(d) -> bool:
    return is_dict(d) and ('m_AvatarSize' in d or ('m_Avatar' in d and 'm_TOS' in d))


def is_animator_analysis(d) -> bool:
    return is_dict(d) and 'm_ApplyRootMotion' in d and 'm_Avatar' in d


def is_controller_basic(d) -> bool:
    return is_dict(d) and 'm_ControllerSize' in d and 'm_Controller' in d


def is_controller_analysis(d) -> bool:
    return is_dict(d) and ('m_AnimationClips' in d or is_controller_basic(d))


def is_clip(d) -> bool:
    """Legacy key predicate for clip-bearing dumps used by source_anim."""
    return is_dict(d) and 'm_Legacy' in d and 'm_UseHighQualityCurve' in d


def is_muscle_clip(d) -> bool:
    return is_dict(d) and 'm_MuscleClip' in d


def is_avatar(d) -> bool:
    return is_avatar_basic(d)


def is_controller(d) -> bool:
    return is_controller_basic(d)


def classify_dump(d) -> str:
    """Stage 02 analysis report classifier (legacy category set/order)."""
    if not is_dict(d):
        return 'Other'
    if is_shader(d):
        return 'Shader'
    if is_muscle_clip(d):
        return 'AnimationClip'
    if is_material(d):
        return 'Material'
    if is_texture_analysis(d):
        return 'Texture2D'
    if is_mesh_analysis(d):
        return 'Mesh'
    if is_skinned_mesh_renderer(d):
        return 'SkinnedMeshRenderer'
    if is_assetbundle_analysis(d):
        return 'AssetBundle'
    if 'm_LocalRotation' in d and 'm_GameObject' in d:
        return 'Transform'
    if 'm_Component' in d and 'm_IsActive' in d:
        return 'GameObject'
    if is_avatar_analysis(d):
        return 'Avatar'
    if is_animator_analysis(d):
        return 'Animator'
    if is_controller_analysis(d):
        return 'AnimatorController'
    if 'm_ExecutionOrder' in d and 'm_ClassName' in d:
        return 'MonoScript'
    return 'Other'


def classify_asset(d) -> str:
    """Detailed source-loader classifier used for .by_type bucketing."""
    if not is_dict(d):
        return 'Other'
    if is_mesh_strict(d):
        return 'Mesh'
    if is_skinned_mesh_renderer(d):
        return 'SkinnedMeshRenderer'
    if 'm_AvatarSize' in d:
        return 'Avatar'
    if 'm_Avatar' in d and 'm_Controller' in d:
        return 'Animator'
    if 'm_Component' in d and 'm_Layer' in d:
        return 'GameObject'
    if 'm_LocalRotation' in d and 'm_Father' in d:
        return 'Transform'
    if is_material(d):
        return 'Material'
    if is_texture_basic(d):
        return 'Texture2D'
    if is_shader(d):
        return 'Shader'
    if is_clip(d):
        return 'AnimationClip'
    if 'm_PreloadTable' in d:
        return 'AssetBundle'
    if 'm_ExecutionOrder' in d:
        return 'MonoScript'
    if 'm_GameObject' in d and 'm_Script' in d:
        return 'MonoBehaviour'
    if is_controller_basic(d):
        return 'AnimatorController'
    if 'm_GameObject' in d and 'lengthInSec' in d:
        return 'ParticleSystem'
    if 'm_GameObject' in d and 'm_Flare' in d:
        return 'LensFlare'
    if 'm_FlareTexture' in d:
        return 'Flare'
    if 'm_GameObject' in d and 'm_Animations' in d:
        return 'LegacyAnimation'
    if 'm_GameObject' in d and 'm_Mesh' in d and 'm_Materials' not in d:
        return 'MeshFilter'
    if 'm_GameObject' in d and 'm_Materials' in d:
        if 'm_VertexStreams' in d:
            return 'ParticleSystemRenderer'
        return 'MeshRenderer'
    return 'Other'
