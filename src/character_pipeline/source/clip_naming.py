"""Deterministic logical naming for source AnimationClips with duplicate names.

Resolution order (approved D):
1. Source ``m_Name`` when unique among clip assets.
2. A unique name from an AnimatorController clip/state reference or bundle container key.
3. A unique value match against a working costume of the same character (marked INFERRED).
4. Deterministic PathID fallback.

Distinct clip PathIDs are never merged or dropped.
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
from pathlib import Path

from character_pipeline.source import source_anim as A
from character_pipeline.source import source_geom as G
from character_pipeline.core.util import read_json

CLIP_NAME_SOURCES = (
    'source_name',
    'animator_controller',
    'bundle_container',
    'working_costume_value_match',
    'path_id_fallback',
)


def _sanitize_name_part(value: str) -> str:
    return re.sub(r'[^A-Za-z0-9_]+', '_', str(value)).strip('_') or 'clip'


def target_scoped_clip_name(name: str, name_source: str, character_id: str | None = None,
                            costume_id: str | None = None) -> str:
    """Give imported controller/container/working names a target-unique asset name.

    Existing named source clips already include their costume id. Generic state
    names (e.g. ``mouth_close00``) or a working costume's clip name are mapped to
    the standard ``an_chr<charid>_<costumeid>_...`` namespace for the target so
    multiple costumes can coexist in one shared project without name collisions.
    """
    if not name or not character_id or not costume_id:
        return name
    prefix = f'an_chr{character_id}_{costume_id}_'
    if name_source == 'animator_controller':
        m = re.fullmatch(r'(.+?)(\d{2})', name)
        if m:
            return prefix + f'face{m.group(2)}_{_sanitize_name_part(m.group(1))}'
        return prefix + _sanitize_name_part(name)
    if name_source in ('bundle_container', 'working_costume_value_match'):
        m = re.match(r'^an_chr\d+_\d+_(.+)$', name)
        if m:
            return prefix + m.group(1)
        if name_source == 'bundle_container':
            return prefix + _sanitize_name_part(name)
    return name


def _sha256_json(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                      separators=(',', ':')).encode('utf-8')).hexdigest()


def _iter_clip_ids(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == 'm_ClipID' and isinstance(value, int) and not isinstance(value, bool):
                yield value
            elif isinstance(value, (dict, list)):
                yield from _iter_clip_ids(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _iter_clip_ids(value)


def controller_clip_names(bundles) -> dict[int, list[str]]:
    """Return clip PathID -> sorted distinct names from AnimatorController states."""
    out = collections.defaultdict(set)
    for bundle in bundles:
        for rec in (bundle.get('records') or {}).values():
            data = rec.get('data') if isinstance(rec, dict) else None
            if not isinstance(data, dict) or 'm_AnimationClips' not in data or 'm_Controller' not in data:
                continue
            refs = []
            for item in data.get('m_AnimationClips') or []:
                try:
                    pid = G.ref_id(item)
                except Exception:
                    pid = 0
                refs.append(pid)
            tos = {}
            for entry in data.get('m_TOS') or []:
                if not isinstance(entry, dict) or 'Key' not in entry:
                    continue
                key = entry.get('Key')
                try:
                    ikey = int(key)
                except Exception:
                    ikey = key
                tos[ikey] = entry.get('Value')
            controller = data.get('m_Controller') or {}
            for sm_wrap in controller.get('m_StateMachineArray') or []:
                sm = (sm_wrap or {}).get('data') or {}
                for st_wrap in sm.get('m_StateConstantArray') or []:
                    st = (st_wrap or {}).get('data') or {}
                    nid = st.get('m_NameID')
                    name = tos.get(nid)
                    if not name and isinstance(nid, str):
                        name = tos.get(int(nid)) if nid.lstrip('-').isdigit() else None
                    if not isinstance(name, str) or not name:
                        continue
                    for clip_id in _iter_clip_ids(st):
                        if 0 <= clip_id < len(refs):
                            pid = refs[clip_id]
                            if pid:
                                out[pid].add(name)
    return {pid: sorted(names) for pid, names in sorted(out.items())}


def container_clip_names(bundles) -> dict[int, list[str]]:
    """Return clip PathID -> sorted distinct names from AssetBundle container keys."""
    out = collections.defaultdict(set)
    for bundle in bundles:
        for rec in (bundle.get('records') or {}).values():
            data = rec.get('data') if isinstance(rec, dict) else None
            if not isinstance(data, dict) or 'm_Container' not in data:
                continue
            entries = data.get('m_Container') or []
            if isinstance(entries, dict):
                entries = [{'Key': k, 'Value': v} for k, v in entries.items()]
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                key = entry.get('Key')
                value = entry.get('Value') or {}
                asset = value.get('asset') if isinstance(value, dict) else None
                if not isinstance(asset, dict) or not isinstance(key, str) or not key:
                    continue
                try:
                    fid = int(asset.get('m_FileID', 0) or 0)
                    pid = G.ref_id(asset)
                except Exception:
                    continue
                if fid != 0 or not pid:
                    continue
                name = Path(key).name
                stem = Path(name).stem if Path(name).suffix else name
                if stem:
                    out[pid].add(stem)
    return {pid: sorted(names) for pid, names in sorted(out.items())}


def clip_value_signature(meta: dict) -> str:
    """Value-only signature used for cross-costume value matching.

    Scale defaults to identity when a source clip has no scale bindings, so a
    scale-bearing clip with identity scale can match a scale-less working clip.
    """
    values = {}
    for path in sorted((meta.get('targets') or {}).keys()):
        t = meta['targets'][path]
        pos = [float(x) for x in t.get('position_unity')]
        rot = [float(x) for x in t.get('rotation_xyzw_unity')]
        scale = [float(x) for x in (t.get('scale_unity') or [1.0, 1.0, 1.0])]
        values[path] = [pos, rot, scale]
    return _sha256_json(values)


def reference_from_bundle(bundle: dict, working_costume: str) -> dict:
    """Extract named reference clips and value signatures from a working bundle."""
    tos, _avatars = A.bundle_avatar_tos_from_bundle(bundle)
    if not tos:
        raise ValueError('reference bundle has no Avatar TOS table')
    clips = []
    for rec in sorted((bundle.get('records') or {}).values(),
                      key=lambda r: r.get('path_id', 0)):
        data = rec.get('data') if isinstance(rec, dict) else None
        if not isinstance(data, dict) or not A.is_clip(data):
            continue
        meta = A.decode_clip(rec, tos)
        if meta.get('unresolved_target_hash_count'):
            raise ValueError('reference clip has unresolved target hashes')
        name = meta.get('name')
        if not isinstance(name, str) or not name:
            raise ValueError('reference clip has no name')
        clips.append({'path_id': rec.get('path_id'), 'name': name,
                      'signature': clip_value_signature(meta)})
    names = [c['name'] for c in clips]
    if len(clips) < 2 or len(set(names)) != len(names):
        raise ValueError('reference costume clips are missing or not uniquely named')
    return {'working_costume': working_costume, 'clips': clips}


def dumps_have_duplicate_clip_names(dumps_root: Path) -> bool:
    """Return True when any clip-bearing dump directory repeats an m_Name."""
    root = Path(dumps_root)
    counts = collections.defaultdict(collections.Counter)
    for p in sorted(root.rglob('*.json')):
        try:
            data = read_json(p)
        except Exception:
            continue
        if not isinstance(data, dict) or not A.is_clip(data):
            continue
        stem = p.relative_to(root).parts[0]
        name = data.get('m_Name')
        counts[stem][name] += 1
        if counts[stem][name] > 1:
            return True
    return False


def resolve_clip_names(clip_entries: list[dict], *, controller_names: dict | None = None,
                       container_names: dict | None = None, reference: dict | None = None,
                       character_id: str | None = None, costume_id: str | None = None) -> dict:
    """Resolve a stable logical name for every distinct clip PathID.

    ``clip_entries`` items contain ``path_id``, ``source_name`` and optional
    ``signature``. Returns sorted entries and resolution counts.
    """
    controller_names = controller_names or {}
    container_names = container_names or {}
    source_counts = collections.Counter(e['source_name'] for e in clip_entries)
    ref_by_sig = collections.defaultdict(list)
    if reference:
        for c in reference.get('clips') or []:
            if c.get('name') and c.get('signature'):
                ref_by_sig[c['signature']].append(c)
    counts = {
        'total_unique_clips': len(clip_entries),
        'source_name': 0,
        'animator_controller': 0,
        'bundle_container': 0,
        'working_costume_value_match_inferred': 0,
        'path_id_fallback': 0,
        'inferred_total': 0,
        'controller_ambiguous_clip_count': 0,
        'container_ambiguous_clip_count': 0,
        'value_match_rejected_clip_count': 0,
        'name_collision_fallback_count': 0,
    }
    used_names = set()
    resolved = []
    for entry in sorted(clip_entries, key=lambda e: e['path_id']):
        pid = entry['path_id']
        source_name = entry.get('source_name')
        name = None
        name_source = None
        extra = {}
        collision_reason = None
        if isinstance(source_name, str) and source_name and source_counts[source_name] == 1:
            name = source_name
            name_source = 'source_name'
        else:
            ctrl = sorted(n for n in controller_names.get(pid, []) if isinstance(n, str) and n)
            if len(ctrl) == 1:
                name = ctrl[0]
                name_source = 'animator_controller'
            else:
                if len(ctrl) > 1:
                    counts['controller_ambiguous_clip_count'] += 1
                    extra['controller_candidates'] = ctrl
                cont = sorted(n for n in container_names.get(pid, []) if isinstance(n, str) and n)
                if len(cont) == 1:
                    name = cont[0]
                    name_source = 'bundle_container'
                else:
                    if len(cont) > 1:
                        counts['container_ambiguous_clip_count'] += 1
                        extra['container_candidates'] = cont
                    matched_names = []
                    if reference and entry.get('signature'):
                        matches = ref_by_sig.get(entry['signature'], [])
                        matched_names = sorted({c['name'] for c in matches if c.get('name')})
                    if len(matched_names) == 1:
                        name = matched_names[0]
                        name_source = 'working_costume_value_match'
                        extra['working_costume'] = reference.get('working_costume')
                        extra['working_clip'] = matched_names[0]
                    else:
                        counts['value_match_rejected_clip_count'] += 1
                        if matched_names:
                            extra['value_match_candidates'] = matched_names
                        elif not reference:
                            extra['value_match_unavailable'] = True
                    if not name:
                        name = f'clip_{pid}'
                        name_source = 'path_id_fallback'
        name = target_scoped_clip_name(name, name_source, character_id, costume_id)
        if name in used_names:
            collision_reason = name
            fallback = f'clip_{pid}'
            while fallback in used_names:
                fallback += '_'
            name = fallback
            name_source = 'path_id_fallback'
            extra.clear()
            extra['name_collision_with'] = collision_reason
            counts['name_collision_fallback_count'] += 1
        used_names.add(name)
        inferred = name_source == 'working_costume_value_match'
        counts['working_costume_value_match_inferred' if inferred else name_source] += 1
        if inferred:
            counts['inferred_total'] += 1
        out = {
            'path_id': pid,
            'source_name': source_name,
            'logical_name': name,
            'name_source': name_source,
            'inferred': inferred,
        }
        out.update(extra)
        resolved.append(out)
    needs_resolution = any(e['name_source'] != 'source_name' for e in resolved)
    return {'entries': resolved, 'counts': counts, 'needs_resolution': needs_resolution}
