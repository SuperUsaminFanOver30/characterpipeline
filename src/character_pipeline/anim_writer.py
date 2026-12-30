"""Shared Unity .anim YAML writer with explicit byte-preserving output modes."""
from __future__ import annotations

import zlib

ANIM_WRITER_MODES = ('editor_curves_only', 'runtime_float_curves')


def fmt_float(v) -> str:
    v = float(v)
    if v == 0:
        return '0'
    if v == 1:
        return '1'
    if v == -1:
        return '-1'
    return repr(v)


def _curve_block(path: str, attr: str, start: float, stop: float, value: float) -> list[str]:
    return ['  - curve:',
            '      serializedVersion: 2',
            '      m_Curve:',
            '      - serializedVersion: 3',
            f'        time: {fmt_float(start)}',
            f'        value: {fmt_float(value)}',
            '        inSlope: 0',
            '        outSlope: 0',
            '        tangentMode: 136',
            '        weightedMode: 0',
            '        inWeight: 0.33333334',
            '        outWeight: 0.33333334',
            '      - serializedVersion: 3',
            f'        time: {fmt_float(stop)}',
            f'        value: {fmt_float(value)}',
            '        inSlope: 0',
            '        outSlope: 0',
            '        tangentMode: 136',
            '        weightedMode: 0',
            '        inWeight: 0.33333334',
            '        outWeight: 0.33333334',
            '      m_PreInfinity: 2',
            '      m_PostInfinity: 2',
            '      m_RotationOrder: 4',
            f'    attribute: {attr}',
            f'    path: {path}',
            '    classID: 4',
            '    script: {fileID: 0}',
            '    flags: 0']


def _curve_entries(clip: dict, canonical_map: dict, start: float, stop: float) -> list[str]:
    lines = []
    va = clip.get('value_analysis') or {}
    for t in sorted(va.get('targets', []), key=lambda t: canonical_map[t['source_path']]):
        cp = canonical_map[t['source_path']]
        pos = t['position_unity']
        rot = t['rotation_xyzw_unity']
        for i, ax in enumerate(('x', 'y', 'z')):
            lines.extend(_curve_block(cp, f'm_LocalPosition.{ax}', start, stop, pos[i]))
        for i, ax in enumerate(('x', 'y', 'z', 'w')):
            lines.extend(_curve_block(cp, f'm_LocalRotation.{ax}', start, stop, rot[i]))
        if 'scale_unity' in t:
            for i, ax in enumerate(('x', 'y', 'z')):
                lines.extend(_curve_block(cp, f'm_LocalScale.{ax}', start, stop, t['scale_unity'][i]))
    return lines


def _generic_binding_lines(clip: dict, canonical_map: dict, *, allow_unmapped: bool) -> list[str]:
    lines = []
    for br in clip.get('binding_records', []):
        sp = br.get('path')
        cp = canonical_map.get(sp)
        if cp is None:
            if allow_unmapped:
                continue
            raise RuntimeError(f"unmapped binding path {sp} in {clip['name']}")
        ph = zlib.crc32(cp.encode('utf-8')) & 0xffffffff
        lines += ['    - serializedVersion: 2',
                  f'      path: {ph}',
                  f"      attribute: {br['attribute']}",
                  '      script: {fileID: 0}',
                  f"      typeID: {br.get('type_id') if br.get('type_id') is not None else 4}",
                  '      customType: 0',
                  '      isPPtrCurve: 0']
    return lines


def make_anim_yaml(clip: dict, canonical_map: dict, *, mode: str) -> str:
    if mode not in ANIM_WRITER_MODES:
        raise ValueError(f'unknown anim writer mode {mode!r}; expected one of {ANIM_WRITER_MODES}')
    name = clip['name']
    meta = clip['metadata']
    ms = clip.get('muscle_summary') or {}
    start = float(meta['start_time'])
    stop = float(meta['stop_time'])
    if mode == 'runtime_float_curves' and stop <= start:
        stop = start + max(float(meta.get('duration_seconds') or 0.01), 0.01)
    curves = _curve_entries(clip, canonical_map, start, stop)
    if mode == 'editor_curves_only':
        generic = _generic_binding_lines(clip, canonical_map, allow_unmapped=False)
    else:
        generic = _generic_binding_lines(clip, canonical_map, allow_unmapped=True)
    if mode == 'editor_curves_only':
        sample_rate = int(meta['sample_rate']) if float(meta['sample_rate']).is_integer() else meta['sample_rate']
        wrap_mode = 0
    else:
        sample_rate = meta.get('sample_rate', 60)
        wrap_mode = meta.get('wrap_mode', 0)
    lines = ['%YAML 1.1', '%TAG !u! tag:unity3d.com,2011:', '--- !u!74 &7400000', 'AnimationClip:',
             '  m_ObjectHideFlags: 0', '  m_CorrespondingSourceObject: {fileID: 0}',
             '  m_PrefabInstance: {fileID: 0}', '  m_PrefabAsset: {fileID: 0}',
             f'  m_Name: {name}', '  serializedVersion: 6', '  m_Legacy: 0',
             '  m_Compressed: 0', '  m_UseHighQualityCurve: 1',
             '  m_RotationCurves: []', '  m_CompressedRotationCurves: []',
             '  m_EulerCurves: []', '  m_PositionCurves: []', '  m_ScaleCurves: []']
    if mode == 'editor_curves_only':
        lines.append('  m_FloatCurves: []')
    else:
        if curves:
            lines.append('  m_FloatCurves:')
            lines.extend(curves)
        else:
            lines.append('  m_FloatCurves: []')
    lines += ['  m_PPtrCurves: []',
              f'  m_SampleRate: {sample_rate}',
              f'  m_WrapMode: {wrap_mode}',
              '  m_Bounds:', '    m_Center: {x: 0, y: 0, z: 0}', '    m_Extent: {x: 0, y: 0, z: 0}',
              '  m_ClipBindingConstant:', '    genericBindings:']
    if generic:
        lines.extend(generic)
    elif mode == 'runtime_float_curves':
        lines[-1] = '    genericBindings: []'
    lines += ['    pptrCurveMapping: []',
              '  m_AnimationClipSettings:', '    serializedVersion: 2',
              '    m_AdditiveReferencePoseClip: {fileID: 0}',
              '    m_AdditiveReferencePoseTime: 0',
              f'    m_StartTime: {fmt_float(start)}',
              f'    m_StopTime: {fmt_float(stop)}',
              '    m_OrientationOffsetY: 0', '    m_Level: 0', '    m_CycleOffset: 0',
              '    m_HasAdditiveReferencePose: 0',
              f"    m_LoopTime: {1 if ms.get('loop_time') else 0}",
              f"    m_LoopBlend: {1 if ms.get('loop_blend') else 0}",
              '    m_LoopBlendOrientation: 0', '    m_LoopBlendPositionY: 0',
              '    m_LoopBlendPositionXZ: 0', '    m_KeepOriginalOrientation: 0',
              f"    m_KeepOriginalPositionY: {1 if ms.get('keep_original_position_y', True) else 0}",
              '    m_KeepOriginalPositionXZ: 0',
              f"    m_HeightFromFeet: {1 if ms.get('height_from_feet') else 0}",
              '    m_Mirror: 0', '  m_EditorCurves:']
    if mode == 'editor_curves_only':
        lines.extend(curves)
    else:
        if curves:
            lines.extend(curves)
        else:
            lines[-1] = '  m_EditorCurves: []'
    lines += ['  m_EulerEditorCurves: []', '  m_HasGenericRootTransform: 0',
              '  m_HasMotionFloatCurves: 0', '  m_Events: []']
    return '\n'.join(lines) + '\n'


def make_runtime_anim_yaml(clip: dict, canonical_map: dict) -> str:
    return make_anim_yaml(clip, canonical_map, mode='runtime_float_curves')


def make_editor_anim_yaml(clip: dict, canonical_map: dict) -> str:
    return make_anim_yaml(clip, canonical_map, mode='editor_curves_only')
