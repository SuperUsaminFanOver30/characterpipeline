"""Generic animation source decode helpers."""
import collections, glob, hashlib, json, math, re, sys
from pathlib import Path
from character_pipeline.source import source_geom as L
from character_pipeline.source.asset_classifier import is_clip, is_avatar, is_controller


def sha256_json(v): return hashlib.sha256(json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()
def sha256_text(s):
    """Deprecated compatibility helper; retained for external callers."""
    return hashlib.sha256(s.encode('utf-8')).hexdigest()

def _bundle_for(stem, *, context=None, index=None, bundle=None):
    if bundle is not None:
        return bundle
    if index is not None:
        return index.load_bundle(stem)
    return L.load_bundle(stem, context=context)


def bundle_avatar_tos_from_bundle(bundle):
    stem = bundle.get('stem', '<bundle>')
    out = {}
    avatars = []
    for rec in bundle['by_type'].get('Avatar', []):
        d = rec['data']
        tos = {}
        for e in d.get('m_TOS', []) or []:
            tos[int(e['Key'])] = e['Value']
        avatars.append({'path_id': rec['path_id'], 'name': d.get('m_Name'), 'tos_count': len(tos), 'tos': tos,
                        'human_description_summary': {k: (len(v) if isinstance(v, list) else v) for k, v in (d.get('m_HumanDescription') or {}).items()}})
        for k, v in tos.items():
            if k in out and out[k] != v: raise ValueError(f'conflicting TOS in {stem}: {k}')
            out[k] = v
    return out, avatars


def bundle_avatar_tos(stem, *, context=None, index=None, bundle=None):
    return bundle_avatar_tos_from_bundle(_bundle_for(stem, context=context, index=index, bundle=bundle))


def source_rest_for_bundle_from_bundle(bundle):
    """Return rest by relative path Position/... built from Transform hierarchy."""
    recs = bundle['records']
    # prefab root transform names
    root_go = {L.ref_id(a['data'].get('m_GameObject')) for a in bundle['by_type'].get('Animator', [])}
    rest = {}
    for pid, rec in recs.items():
        if rec['type'] != 'Transform': continue
        path_parts = []; cur = pid; seen = set()
        while cur and cur in recs and recs[cur]['type'] == 'Transform' and cur not in seen:
            seen.add(cur)
            d = recs[cur]['data']; go = L.ref_id(d.get('m_GameObject'))
            if go in root_go: break
            path_parts.append(L.gname(recs, go) or f'Transform@{cur}')
            cur = L.ref_id(d.get('m_Father'))
        rel = '/'.join(reversed(path_parts))
        rest[rel] = L.local_transform(recs, pid)
    return rest


def source_rest_for_bundle(stem, *, context=None, index=None, bundle=None):
    return source_rest_for_bundle_from_bundle(_bundle_for(stem, context=context, index=index, bundle=bundle))

def decode_clip(rec, tos):
    d = rec['data']
    muscle = d.get('m_MuscleClip', {}) or {}
    clip_data = (muscle.get('m_Clip', {}) or {}).get('data', {}) if isinstance(muscle.get('m_Clip'), dict) else {}
    streamed = clip_data.get('m_StreamedClip', {}) if isinstance(clip_data, dict) else {}
    dense = clip_data.get('m_DenseClip', {}) if isinstance(clip_data, dict) else {}
    const = clip_data.get('m_ConstantClip', {}) if isinstance(clip_data, dict) else {}
    cvals = [float(v) for v in const.get('data', []) or []]
    bindings = (d.get('m_ClipBindingConstant') or {}).get('genericBindings', []) or []
    unresolved = []; unknown_attrs = []; targets = {}; cursor = 0
    binding_records = []
    for bi, b in enumerate(bindings):
        path_hash = int(b['path']); attr = int(b['attribute'])
        path = tos.get(path_hash)
        if path is None:
            unresolved.append(path_hash); path = f'unresolved_hash:{path_hash}'
        if attr == 1: w = 3; kind = 'position'
        elif attr == 2: w = 4; kind = 'rotation_quaternion'
        elif attr == 3: w = 3; kind = 'scale'
        else: w = 0; kind = 'unsupported'; unknown_attrs.append({'binding_index': bi, 'attribute': attr})
        rec_b = {'binding_index': bi, 'path_hash': path_hash, 'path': path, 'attribute': attr, 'kind': kind, 'type_id': b.get('typeID'), 'values_offset': cursor if w else None}
        if w:
            vals = cvals[cursor:cursor+w]
            if len(vals) != w: raise ValueError(f'constant clip truncated at binding {bi} in {rec["data"].get("m_Name")}')
            rec_b['values'] = vals; cursor += w
            tgt = targets.setdefault(path, {'source_path': path, 'leaf_name': path.rsplit('/', 1)[-1] if path else path, 'position_unity': None, 'rotation_xyzw_unity': None, 'binding_indices': {}, 'path_hash': path_hash})
            if kind == 'position':
                if tgt['position_unity'] is not None: raise ValueError('duplicate position binding')
                tgt['position_unity'] = vals; tgt['binding_indices']['position'] = bi
            elif kind == 'rotation_quaternion':
                if tgt['rotation_xyzw_unity'] is not None: raise ValueError('duplicate rotation binding')
                tgt['rotation_xyzw_unity'] = vals; tgt['binding_indices']['rotation'] = bi
            else:
                if tgt.get('scale_unity') is not None: raise ValueError('duplicate scale binding')
                tgt['scale_unity'] = vals; tgt['binding_indices']['scale'] = bi
        binding_records.append(rec_b)
    if unknown_attrs:
        raise ValueError(f'unsupported clip binding attribute(s) in {d.get("m_Name")}: {unknown_attrs}')
    if cursor != len(cvals):
        raise ValueError(f'constant clip cursor {cursor} != len {len(cvals)} for {d.get("m_Name")}')
    # flags & muscle summary
    delta = muscle.get('m_DeltaPose', {}) or {}
    def transform_is_identity(t):
        if not isinstance(t, dict) or not {'t','q','s'} <= set(t): return False
        vals = [t['t'].get('x',0),t['t'].get('y',0),t['t'].get('z',0), t['q'].get('x',0),t['q'].get('y',0),t['q'].get('z',0),t['q'].get('w',1)-1,
                t['s'].get('x',1)-1,t['s'].get('y',1)-1,t['s'].get('z',1)-1]
        return max(abs(float(v)) for v in vals) <= 1e-7
    def flatten(x):
        if isinstance(x, dict):
            for v in x.values(): yield from flatten(v)
        elif isinstance(x, list):
            for v in x: yield from flatten(v)
        elif isinstance(x, (int,float)) and not isinstance(x, bool): yield float(x)
    value_delta = muscle.get('m_ValueArrayDelta', []) or []
    start_fields = ['m_StartX','m_StopX','m_LeftFootStartX','m_RightFootStartX']
    muscle_summary = {
        'delta_pose_root_is_identity': transform_is_identity(delta.get('m_RootX')),
        'goal_count': len(delta.get('m_GoalArray', []) or []),
        'all_goal_transforms_identity': all(transform_is_identity(g.get('m_X')) for g in (delta.get('m_GoalArray', []) or [])),
        'average_speed_zero': not any(abs(v) > 1e-12 for v in flatten(muscle.get('m_AverageSpeed', {}))),
        'start_stop_transforms_identity': all(transform_is_identity(muscle.get(f)) for f in start_fields),
        'start_stop_t_zero': not any(abs(float((muscle.get(f, {}) or {}).get('t', {}).get(a, 0.0))) > 1e-12 for f in start_fields for a in ('x','y','z')),
        'index_array_all_minus_one': all(int(v) == -1 for v in muscle.get('m_IndexArray', []) or []),
        'index_array_length': len(muscle.get('m_IndexArray', []) or []),
        'value_array_delta_length': len(value_delta),
        'value_array_delta_start_equals_stop': all(abs(float(x.get('m_Start',0.0)) - float(x.get('m_Stop',0.0))) <= 1e-12 for x in value_delta),
        'value_array_delta_starts_equal_constant_clip': [float(x.get('m_Start',0.0)) for x in value_delta] == cvals,
        'value_array_reference_pose_length': len(muscle.get('m_ValueArrayReferencePose', []) or []),
        'loop_time': bool(muscle.get('m_LoopTime', False)),
        'loop_blend': bool(muscle.get('m_LoopBlend', False)),
        'mirror': bool(muscle.get('m_Mirror', False)),
        'height_from_feet': bool(muscle.get('m_HeightFromFeet', False)),
        'keep_original_position_y': bool(muscle.get('m_KeepOriginalPositionY', False)),
        'start_at_origin': bool(muscle.get('m_StartAtOrigin', False)),
    }
    legacy = {k: len(d.get(k, []) or []) for k in ('m_FloatCurves','m_RotationCurves','m_PositionCurves','m_ScaleCurves','m_EulerCurves','m_PPtrCurves','m_CompressedRotationCurves')}
    meta = {
        'name': d.get('m_Name'), 'sample_rate': d.get('m_SampleRate'), 'wrap_mode': d.get('m_WrapMode'),
        'legacy': bool(d.get('m_Legacy')), 'compressed': bool(d.get('m_Compressed')),
        'use_high_quality_curve': bool(d.get('m_UseHighQualityCurve')),
        'start_time': muscle.get('m_StartTime'), 'stop_time': muscle.get('m_StopTime'),
        'duration_seconds': (float(muscle.get('m_StopTime',0.0)) - float(muscle.get('m_StartTime',0.0))) if muscle.get('m_StartTime') is not None and muscle.get('m_StopTime') is not None else None,
        'muscle_clip_size': d.get('m_MuscleClipSize'),
        'events_count': len(d.get('m_Events', []) or []),
        'has_generic_root_transform': bool(d.get('m_HasGenericRootTransform', False)),
        'has_motion_float_curves': bool(d.get('m_HasMotionFloatCurves', False)),
        'streamed_curve_count': streamed.get('curveCount'), 'streamed_data': streamed.get('data'),
        'dense_frame_count': dense.get('m_FrameCount'), 'dense_curve_count': dense.get('m_CurveCount'),
        'dense_sample_rate': dense.get('m_SampleRate'), 'dense_begin_time': dense.get('m_BeginTime'),
        'dense_sample_array_length': len(dense.get('m_SampleArray', []) or []),
        'constant_clip_length': len(cvals), 'constant_clip_values': cvals,
        'generic_binding_count': len(bindings), 'binding_attribute_counts': dict(sorted(collections.Counter(str(b.get('attribute')) for b in bindings).items())),
        'unresolved_target_hash_count': len(unresolved), 'unresolved_hashes': unresolved,
        'unknown_attributes': unknown_attrs, 'legacy_curve_counts': legacy,
        'muscle_summary': muscle_summary,
        'targets': {p: targets[p] for p in sorted(targets)},
        'target_paths': sorted(targets),
        'target_leaf_names': sorted({t['leaf_name'] for t in targets.values()}),
        'binding_records': binding_records,
        'bounds': d.get('m_Bounds'),
    }
    # M5-compatible definition hash
    fields_for_def = {
        'name': meta['name'], 'sample_rate': meta['sample_rate'], 'start_time': meta['start_time'], 'stop_time': meta['stop_time'],
        'loop_time': muscle.get('m_LoopTime'),
        'generic_binding_count': meta['generic_binding_count'],
        'target_paths': meta['target_paths'], 'binding_attribute_counts': meta['binding_attribute_counts'],
        'streamed_curve_count': meta['streamed_curve_count'], 'dense_curve_count': meta['dense_curve_count'],
        'dense_frame_count': meta['dense_frame_count'], 'constant_value_count': len(cvals),
        'legacy_curve_counts': {k: meta['legacy_curve_counts'].get(k, 0) for k in ('m_FloatCurves','m_RotationCurves','m_PositionCurves','m_ScaleCurves','m_EulerCurves','m_PPtrCurves')},
    }
    meta['definition_sha256'] = sha256_json(fields_for_def)
    meta['definition_fields'] = fields_for_def
    return meta

def quat_norm(q): return math.sqrt(sum(float(v)*float(v) for v in q))
def quat_angle(a, b):
    na = quat_norm(a); nb = quat_norm(b)
    if na == 0 or nb == 0: return None
    d = abs(sum(float(x)*float(y) for x, y in zip(a, b)) / (na*nb))
    return math.degrees(2.0 * math.acos(max(-1.0, min(1.0, d))))

def clip_value_analysis(meta, rest_by_path):
    """Compare clip target transforms to source rest transforms; return per-target details + summary."""
    targets = []
    changed = []
    max_pos_delta = 0.0; max_rot_delta = 0.0; max_scale_delta = 0.0
    nonfinite = 0; bad_quat_norm = 0; has_scale = False
    for path in meta['target_paths']:
        t = meta['targets'][path]; rest = rest_by_path.get(path)
        pos = t['position_unity']; rot = t['rotation_xyzw_unity']; scale = t.get('scale_unity')
        if pos is None or rot is None:
            raise ValueError(f'incomplete bindings for {path}')
        if scale is not None: has_scale = True
        if any(not math.isfinite(x) for x in (pos + rot + (scale or []))): nonfinite += 1
        qn = quat_norm(rot)
        if abs(qn - 1.0) > 1e-3: bad_quat_norm += 1
        if rest is None:
            raise KeyError(f'rest missing for {path}')
        rp = rest['position']; rq = rest['rotation_xyzw']; rs = rest.get('scale', [1.0, 1.0, 1.0])
        dp = [pos[i] - rp[i] for i in range(3)]
        pnorm = math.sqrt(sum(v*v for v in dp))
        rangle = quat_angle(rot, rq)
        scale_delta = None; scale_changed = False
        if scale is not None:
            scale_delta = [scale[i] - float(rs[i]) for i in range(3)]
            scale_changed = max(abs(v) for v in scale_delta) > 1e-6
            max_scale_delta = max(max_scale_delta, max(abs(v) for v in scale_delta))
        is_changed = pnorm > 1e-6 or (rangle is not None and rangle > 1e-4) or scale_changed
        if is_changed: changed.append(path)
        max_pos_delta = max(max_pos_delta, pnorm); max_rot_delta = max(max_rot_delta, rangle or 0.0)
        item = {
            'source_path': path, 'leaf_name': t['leaf_name'],
            'position_unity': pos, 'rotation_xyzw_unity': rot, 'quaternion_norm': qn,
            'rest_position_unity': rp, 'rest_rotation_xyzw_unity': rq,
            'position_delta_unity': dp, 'position_delta_norm_unity': pnorm,
            'rotation_delta_deg': rangle, 'changed': is_changed,
            'position_binding_index': t['binding_indices']['position'],
            'rotation_binding_index': t['binding_indices']['rotation'],
        }
        if scale is not None:
            item.update({
                'scale_unity': scale, 'rest_scale_unity': list(rs),
                'scale_delta_unity': scale_delta, 'scale_changed': scale_changed,
                'scale_binding_index': t['binding_indices']['scale'],
            })
        targets.append(item)
    value_sig = sha256_json({
        x['source_path']: ([x['position_unity'], x['rotation_xyzw_unity'], x['scale_unity']]
                           if 'scale_unity' in x else [x['position_unity'], x['rotation_xyzw_unity']])
        for x in targets
    })
    out = {
        'targets': targets, 'target_count': len(targets), 'changed_target_count': len(changed),
        'changed_source_paths': changed, 'rest_equivalent': len(changed) == 0,
        'maximum_position_delta_unity': max_pos_delta, 'maximum_rotation_delta_deg': max_rot_delta,
        'non_finite_target_count': nonfinite, 'bad_quaternion_norm_count': bad_quat_norm,
        'value_signature_sha256_excluding_name': value_sig,
    }
    if has_scale:
        out['scale_target_count'] = sum(1 for x in targets if 'scale_unity' in x)
        out['maximum_scale_delta'] = max_scale_delta
    return out

def collect_avatar_tos(stems, *, context=None, index=None):
    """Costume-wide Avatar TOS union plus per-bundle tables; fail on conflicts."""
    own_index = index is None
    if own_index:
        index = L.BundleIndex(context or L.SourceContext(L.ROOT, L.ROOT))
    try:
        per = {}
        merged = {}
        for stem in stems:
            tos, _avatars = bundle_avatar_tos(stem, index=index)
            per[stem] = tos
            for k, v in tos.items():
                if k in merged and merged[k] != v:
                    raise ValueError(f'conflicting Avatar TOS hash {k} across bundles for {v!r} vs {merged[k]!r}')
                merged[k] = v
        for stem in stems:
            if not per[stem]:
                per[stem] = dict(merged)
            else:
                # Bundle-local entries preferred; add any missing union entries.
                for k, v in merged.items():
                    per[stem].setdefault(k, v)
        return merged, per
    finally:
        if own_index:
            index.clear()


def source_rest_for_bundle_or_fallback(stem, fallback_stem=None, *, context=None, index=None):
    rest = source_rest_for_bundle(stem, context=context, index=index)
    if not rest and fallback_stem and fallback_stem != stem:
        rest = source_rest_for_bundle(fallback_stem, context=context, index=index)
    return rest
