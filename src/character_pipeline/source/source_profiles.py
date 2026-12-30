"""Source bundle set planning, role assignment and content validation."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from character_pipeline.configuration.cg_common import _fail
from character_pipeline.configuration.provenance import _Provenance

def _parse_head_identity(bundle_names: list[str]) -> tuple[str, str]:
    head_ids = set()
    for name in bundle_names:
        m = re.match(r'^3d_chara_head_(\d+)_(\d+)(?:_hq)?\.unity3d$', name)
        if m:
            head_ids.add((m.group(1), m.group(2)))
    if not head_ids:
        _fail('cannot derive character/costume IDs: no 3d_chara_head_<character>_<costume>.unity3d bundle found')
    if len(head_ids) != 1:
        _fail('ambiguous character/costume IDs in head bundle names: ' + ', '.join(f'{a}_{b}' for a, b in sorted(head_ids)))
    return next(iter(head_ids))

def _expected_bundle_names(char_id: str, costume_id: str, variant_profile: str = 'standard') -> list[str]:
    names = [
        f'3d_chara_body_{costume_id}.unity3d',
        f'3d_chara_head_{char_id}_{costume_id}.unity3d',
        f'3d_chara_head_{char_id}_{costume_id}_flare.unity3d',
        f'3d_chara_head_{char_id}_{costume_id}_hq.unity3d',
        f'3d_md_body{costume_id}.unity3d',
        f'3d_md_body{costume_id}_flare.unity3d',
        f'3d_md_body{costume_id}_hq.unity3d',
        f'3d_tx_body{costume_id}.unity3d',
        f'3d_tx_body{costume_id}_hq.unity3d',
        f'3d_tx_body{costume_id}_multi.unity3d',
        f'3d_tx_body{costume_id}_spec.unity3d',
    ]
    if variant_profile == 'hq-only':
        names = [n for n in names if n not in (f'3d_md_body{costume_id}.unity3d', f'3d_tx_body{costume_id}.unity3d')]
    elif variant_profile != 'standard':
        _fail(f'unknown variant_profile {variant_profile!r}')
    return sorted(names)

def _ignored_bundle_role(name: str, costume_id: str) -> str | None:
    """Recognize optional non-costume bundles that may sit beside a full costume set.

    Recognized names are costume-id scoped:
    - particle: ``3d_particle_<costume_id>[_hq]``
    - stage: ``3d_stage_<costume_id>[_hq]`` plus optional ``_variable`` variants
      (``3d_stage_<costume_id>_variable`` with optional ``_<suffix>`` parts)
    - texture candidate: extra ``3d_tx_body<costume_id>[_<suffix>...]`` bundles,
      which are ignored only after content/reference validation in
      ``_validate_ignored_texture_bundles``.

    They are never imported into geometry/materials/animation and are listed as
    ignored in config/reports.
    """
    stem = Path(name).stem
    cid = re.escape(str(costume_id))
    if re.fullmatch(rf'3d_particle_{cid}(?:_hq)?', stem):
        return 'ignored_particle_bundle'
    if (re.fullmatch(rf'3d_stage_{cid}(?:_hq)?', stem)
            or re.fullmatch(rf'3d_stage_{cid}_variable(?:_[a-z0-9]+)*', stem)):
        return 'ignored_stage_bundle'
    if re.fullmatch(rf'3d_md_body{cid}_[0-9]+', stem):
        return 'ignored_body_variant_bundle'
    if re.fullmatch(rf'3d_tx_body{cid}(?:_[a-z0-9]+)*', stem):
        return 'ignored_texture_bundle'
    return None

def plan_source_bundle_set(bundle_names: list[str], char_id: str, costume_id: str,
                           variant_profile: str = 'standard') -> tuple[list[str], dict[str, str]]:
    """Validate a source bundle set and return (imported expected names, ignored roles).

    A complete standard (11) or hq-only (9) set is required. Optional recognized
    particle/stage bundles scoped to the same costume id are allowed as ignored.
    Missing required bundles or any unrecognized extra bundle fail.
    """
    if variant_profile not in ('standard', 'hq-only'):
        _fail(f'unknown variant_profile {variant_profile!r}')
    expected = sorted(_expected_bundle_names(char_id, costume_id, variant_profile))
    names = sorted(bundle_names)
    missing = sorted(set(expected) - set(names))
    extras = sorted(set(names) - set(expected))
    ignored = {}
    unrecognized = []
    for n in extras:
        role = _ignored_bundle_role(n, costume_id)
        if role:
            ignored[n] = role
        else:
            unrecognized.append(n)
    if missing or unrecognized:
        base = ('source bundle set does not match one unambiguous standard costume template'
                if variant_profile == 'standard' else
                'source bundle set does not match declared hq-only costume template')
        details = []
        if missing:
            details.append(f'missing required bundles={missing}')
        if unrecognized:
            details.append(f'unrecognized extra bundles={unrecognized}')
        _fail(base + ': ' + '; '.join(details), missing=missing, extra=extras,
              ignored=ignored, unrecognized=unrecognized)
    return expected, ignored

def _bundle_role(name: str, char_id: str, costume_id: str, variant_profile: str = 'standard') -> str:
    roles = {
        f'3d_chara_body_{costume_id}.unity3d': 'collision_cloth_metadata_stub',
        f'3d_chara_head_{char_id}_{costume_id}.unity3d': 'head_geometry_animation_materials_textures_base',
        f'3d_chara_head_{char_id}_{costume_id}_flare.unity3d': 'flare_collision_parameter_metadata_stub',
        f'3d_chara_head_{char_id}_{costume_id}_hq.unity3d': 'head_geometry_animation_materials_textures_hq',
        f'3d_md_body{costume_id}.unity3d': 'body_geometry_rig_materials_base',
        f'3d_md_body{costume_id}_flare.unity3d': 'flare_collision_parameter_metadata_stub',
        f'3d_md_body{costume_id}_hq.unity3d': 'body_geometry_rig_materials_hq',
        f'3d_tx_body{costume_id}.unity3d': 'texture_only_base_body',
        f'3d_tx_body{costume_id}_hq.unity3d': 'texture_only_hq_body',
        f'3d_tx_body{costume_id}_multi.unity3d': 'texture_only_hq_control_mask',
        f'3d_tx_body{costume_id}_spec.unity3d': 'texture_only_hq_specular',
    }
    if variant_profile == 'hq-only' and name == f'3d_chara_head_{char_id}_{costume_id}.unity3d':
        return 'head_animation_clips_only'
    if name in roles:
        return roles[name]
    ignored_role = _ignored_bundle_role(name, costume_id)
    if ignored_role:
        return ignored_role
    _fail(f'unsupported/unknown source bundle for role derivation: {name}')

def _role_variant(role: str, bundle_file: str) -> str | None:
    """Return 'base'/'hq' for variant-specific bundle roles, else None."""
    if role in ('head_geometry_animation_materials_textures_base',
                'body_geometry_rig_materials_base', 'texture_only_base_body'):
        return 'base'
    if role in ('head_geometry_animation_materials_textures_hq',
                'body_geometry_rig_materials_hq', 'texture_only_hq_body',
                'texture_only_hq_control_mask', 'texture_only_hq_specular'):
        return 'hq'
    if role.endswith('_base'):
        return 'base'
    if role.endswith('_hq'):
        return 'hq'
    return None

def _record_ignored_bundles(prov: _Provenance, ignored_bundles: dict[str, str], bundle_hashes: dict,
                            *, ignored_evidence: dict | None = None):
    evidence_by_name = ignored_evidence or {}
    for name, role in sorted(ignored_bundles.items()):
        info = bundle_hashes.get(name) or {}
        extra = {'role': role, 'ignored': True, 'imported': False}
        ev = evidence_by_name.get(name)
        if ev:
            extra['evidence'] = ev
        key = prov.add_source(
            f'ignored_bundle:{name}', bundle=name, bundle_sha256=info.get('sha256'),
            extra=extra)
        if role == 'ignored_texture_bundle':
            method = ('validated optional texture-only extra bundle: all payload assets are Texture2D, '
                      'no imported bundle dependency, no active material texture reference; ignored and not imported')
        elif role == 'ignored_body_variant_bundle':
            method = ('validated optional non-skinned body variant bundle: Mesh/MeshRenderer present, '
                      'no SkinnedMeshRenderer, no imported bundle dependency; ignored and not imported')
        else:
            method = 'recognized optional particle/stage bundle filename pattern; ignored and not imported'
        prov.record(f'/source/ignored_bundles/{name}', role, 'source', method=method, sources=[key])


def _path_id_matches(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if v else None
    if isinstance(v, str) and re.fullmatch(r'-?\d+', v.strip()):
        n = int(v.strip())
        return n if n else None
    return None


def _validate_ignored_texture_bundles(imported_bundles: dict, candidate_bundles: dict,
                                      ignored_bundles: dict[str, str]) -> dict:
    """Validate approved C rule: an extra texture bundle may be ignored only when
    all payload assets are Texture2D, no imported bundle depends on it, and no
    active imported material texture binding references any of its assets.
    Returns per-bundle evidence for reports/provenance.
    """
    texture_names = sorted(name for name, role in ignored_bundles.items()
                           if role == 'ignored_texture_bundle')
    if not texture_names:
        return {}
    ignored_names = set(ignored_bundles)
    ignored_stems = {Path(n).stem for n in ignored_bundles}
    imported_dependencies = []
    referenced_textures = {}
    imported_texture_pids = set()
    for stem, bundle in sorted(imported_bundles.items()):
        for rec in (bundle.get('records') or {}).values():
            data = rec.get('data') if isinstance(rec, dict) else None
            if not isinstance(data, dict):
                continue
            if rec.get('type') == 'Texture2D':
                pid = _path_id_matches(rec.get('path_id'))
                if pid is not None:
                    imported_texture_pids.add(pid)
            if 'm_Dependencies' in data and 'm_Container' in data:
                for dep in data.get('m_Dependencies') or []:
                    imported_dependencies.append((stem, str(dep)))
            if rec.get('type') == 'Material' or ('m_SavedProperties' in data and 'm_Shader' in data):
                for entry in ((data.get('m_SavedProperties') or {}).get('m_TexEnvs') or []):
                    if not isinstance(entry, dict):
                        continue
                    value = entry.get('Value')
                    tex = value.get('m_Texture') if isinstance(value, dict) else None
                    pid = _path_id_matches(tex.get('m_PathID') if isinstance(tex, dict) else None)
                    if pid is not None:
                        prop = entry.get('Key') or entry.get('property') or '?'
                        referenced_textures.setdefault(pid, set()).add(
                            f'{stem}:{data.get("m_Name")}.{prop}')
    evidence = {}
    for name in texture_names:
        stem = Path(name).stem
        for src_stem, dep_text in imported_dependencies:
            dep_path = Path(dep_text)
            if (dep_text in ignored_names or dep_path.name in ignored_names
                    or dep_path.stem in ignored_stems):
                _fail(f'costume bundle {src_stem}.unity3d depends on ignored bundle {dep_text}; '
                      f'refusing to ignore candidate texture bundle {name}')
        bundle = candidate_bundles.get(stem)
        if not bundle:
            _fail(f'missing AssetStudio dump for candidate ignored texture bundle {name}: {stem}')
        counts = Counter(r.get('type') for r in (bundle.get('records') or {}).values())
        payload_types = sorted(t for t in counts if t != 'AssetBundle')
        if not payload_types or payload_types != ['Texture2D']:
            _fail(f'extra bundle {name} cannot be ignored as texture-only: expected only '
                  f'Texture2D assets, found {payload_types or ["<none>"]}')
        textures = []
        for rec in sorted((bundle.get('records') or {}).values(),
                          key=lambda r: (r.get('path_id', 0))):
            if rec.get('type') != 'Texture2D':
                continue
            data = rec.get('data') or {}
            pid = rec.get('path_id')
            tname = data.get('m_Name')
            # A PathID shared with a texture embedded in an imported bundle (e.g. an exact
            # duplicate in 3d_md_body*_hq) does not mean the active binding resolves to
            # this unreferenced extra bundle; only unmatched references are candidates.
            if pid in referenced_textures and pid not in imported_texture_pids:
                refs = sorted(referenced_textures[pid])[:3]
                _fail(f'extra bundle {name} cannot be ignored: texture {tname} '
                      f'(PathID {pid}) is referenced by active material binding(s): {refs}')
            textures.append({'name': tname, 'path_id': pid,
                             'width': data.get('m_Width'), 'height': data.get('m_Height')})
        evidence[name] = {
            'role': 'ignored_texture_bundle',
            'all_payload_assets_texture2d': True,
            'texture_count': len(textures),
            'textures': textures,
            'no_imported_bundle_dependency': True,
            'no_active_material_texture_reference': True,
        }
    return evidence


def _validate_ignored_body_variant_bundles(imported_bundles: dict, candidate_bundles: dict,
                                            ignored_bundles: dict[str, str]) -> dict:
    """Validate approved B rule: an extra ``3d_md_body<id>_NN`` variant may be
    ignored only when it is non-skinned (no SkinnedMeshRenderer, has Mesh and
    MeshRenderer) and no imported bundle depends on it. Otherwise fail.
    Returns per-bundle evidence for reports/provenance.
    """
    body_names = sorted(name for name, role in ignored_bundles.items()
                        if role == 'ignored_body_variant_bundle')
    if not body_names:
        return {}
    ignored_names = set(ignored_bundles)
    ignored_stems = {Path(n).stem for n in ignored_bundles}
    imported_dependencies = []
    for stem, bundle in sorted(imported_bundles.items()):
        for rec in (bundle.get('records') or {}).values():
            data = rec.get('data') if isinstance(rec, dict) else None
            if not isinstance(data, dict):
                continue
            if 'm_Dependencies' in data and 'm_Container' in data:
                for dep in data.get('m_Dependencies') or []:
                    imported_dependencies.append((stem, str(dep)))
    evidence = {}
    for name in body_names:
        stem = Path(name).stem
        for src_stem, dep_text in imported_dependencies:
            dep_path = Path(dep_text)
            if (dep_text in ignored_names or dep_path.name in ignored_names
                    or dep_path.stem in ignored_stems):
                _fail(f'costume bundle {src_stem}.unity3d depends on ignored bundle {dep_text}; '
                      f'refusing to ignore candidate body variant bundle {name}')
        bundle = candidate_bundles.get(stem)
        if not bundle:
            _fail(f'missing AssetStudio dump for candidate ignored body variant bundle {name}: {stem}')
        counts = Counter(r.get('type') for r in (bundle.get('records') or {}).values())
        skinned = counts.get('SkinnedMeshRenderer', 0)
        if skinned:
            _fail(f'extra body variant bundle {name} cannot be ignored: contains '
                  f'{skinned} SkinnedMeshRenderer asset(s); only non-skinned unreferenced variants may be ignored')
        mesh_count = counts.get('Mesh', 0)
        renderer_count = counts.get('MeshRenderer', 0)
        if not mesh_count or not renderer_count:
            _fail(f'extra body variant bundle {name} cannot be ignored: expected a non-skinned '
                  f'mesh variant with Mesh and MeshRenderer, found Mesh={mesh_count}, MeshRenderer={renderer_count}')
        evidence[name] = {
            'role': 'ignored_body_variant_bundle',
            'non_skinned': True,
            'skinned_mesh_renderer_count': 0,
            'mesh_count': mesh_count,
            'mesh_renderer_count': renderer_count,
            'no_imported_bundle_dependency': True,
        }
    return evidence


def _assert_no_ignored_dependency(bundles: dict, ignored_bundles: dict[str, str]):
    if not ignored_bundles:
        return
    ignored_names = set(ignored_bundles)
    ignored_stems = {Path(n).stem for n in ignored_bundles}
    for stem, b in sorted(bundles.items()):
        if stem in ignored_stems:
            # Ignored-to-ignored dependency edges are allowed: neither bundle is imported.
            continue
        for rec in (b.get('records') or {}).values():
            data = rec.get('data') if isinstance(rec, dict) else None
            if not isinstance(data, dict) or 'm_Dependencies' not in data or 'm_Container' not in data:
                continue
            for dep in data.get('m_Dependencies') or []:
                dep_text = str(dep)
                if dep_text in ignored_names or Path(dep_text).name in ignored_names or Path(dep_text).stem in ignored_stems:
                    _fail(f'costume bundle {stem}.unity3d depends on ignored bundle {dep_text}; '
                          'refusing to ignore a required costume/material/hierarchy dependency')

def _validate_roles_against_content(bundle_roles: dict, bundles: dict, provenance: _Provenance, bundle_hashes: dict,
                                   *, active_variants: list[str] | None = None):
    active_set = set(active_variants) if active_variants is not None else None
    for bundle_file, role in sorted(bundle_roles.items()):
        stem = Path(bundle_file).stem
        b = bundles.get(stem)
        if not b:
            _fail(f'no AssetStudio dump available for source bundle {bundle_file}')
        counts = Counter(r['type'] for r in b['records'].values())
        types = set(counts)
        role_variant = _role_variant(role, bundle_file)
        inactive = active_set is not None and role_variant is not None and role_variant not in active_set
        if inactive:
            pass
        elif role == 'collision_cloth_metadata_stub':
            bad = sorted(t for t in types if t in {'Mesh', 'SkinnedMeshRenderer', 'Material', 'Texture2D'})
            if bad:
                _fail(f'bundle {bundle_file} expected metadata/cloth stub but contains {bad}')
        elif role == 'flare_collision_parameter_metadata_stub':
            bad = sorted(t for t in types if t in {'Mesh', 'SkinnedMeshRenderer', 'Material', 'Texture2D'})
            if bad:
                _fail(f'bundle {bundle_file} expected flare/parameter stub but contains {bad}')
        elif role.startswith('texture_only_'):
            if counts.get('Texture2D', 0) < 1:
                _fail(f'bundle {bundle_file} classified {role} but contains no Texture2D assets')
            bad = sorted(t for t in types if t in {'Mesh', 'SkinnedMeshRenderer', 'Material'})
            if bad:
                _fail(f'bundle {bundle_file} expected texture-only but contains {bad}')
        elif role.startswith('head_geometry_'):
            for req in ('SkinnedMeshRenderer', 'Mesh', 'Material', 'Shader'):
                if counts.get(req, 0) < 1:
                    _fail(f'bundle {bundle_file} classified {role} but lacks {req}')
        elif role.startswith('body_geometry_'):
            for req in ('SkinnedMeshRenderer', 'Mesh', 'Material', 'Shader'):
                if counts.get(req, 0) < 1:
                    _fail(f'bundle {bundle_file} classified {role} but lacks {req}')
        elif role == 'head_animation_clips_only':
            if counts.get('AnimationClip', 0) < 1:
                _fail(f'bundle {bundle_file} classified {role} but lacks AnimationClip')
        key = provenance.add_source(
            f'bundle:{bundle_file}', bundle=bundle_file, bundle_sha256=bundle_hashes[bundle_file]['sha256'],
            extra={'asset_type_counts': dict(sorted(counts.items())), 'role': role,
                   **({'variant': role_variant, 'validation_skipped_inactive_variant': True} if inactive else {})})
        provenance.record(f'/source/bundle_roles/{bundle_file}', role, 'source', method='content/name role classification', sources=[key])
    provenance.record('/source/expected_bundles', sorted(bundle_roles), 'source', method='enumerated character source bundles',
                      sources=[f'bundle:{b}' for b in sorted(bundle_roles)])
    for i, b in enumerate(sorted(bundle_roles)):
        provenance.record(f'/source/expected_bundles/{i}', b, 'source', method='source bundle filename', sources=[f'bundle:{b}'])