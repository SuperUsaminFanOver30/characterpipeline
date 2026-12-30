"""Material binding helpers and shader template set selection."""
from __future__ import annotations

from pathlib import Path

from character_pipeline.configuration.cg_common import _fail, _rel
from character_pipeline.configuration.provenance import _Provenance
from character_pipeline.source import shader_registry

def _material_texture_bindings(material_rec, bundle: dict, bundle_stem: str,
                               texture_entries_by_pid: dict, provenance: _Provenance):
    md = material_rec['data']
    name = md.get('m_Name')
    if not name:
        _fail(f'unnamed material in {bundle_stem} @{material_rec["path_id"]}')
    refs = []
    seen = set()
    for item in (md.get('m_SavedProperties', {}).get('m_TexEnvs', []) or []):
        if not isinstance(item, dict) or 'Key' not in item:
            _fail(f'material {name} in {bundle_stem} has malformed m_TexEnvs entry')
        prop = str(item['Key'])
        if prop in seen:
            _fail(f'material {name} in {bundle_stem} has duplicate texture property {prop}')
        seen.add(prop)
        val = item.get('Value') or {}
        tr = val.get('m_Texture') or {}
        pid = tr.get('m_PathID')
        if pid in (0, None):
            refs.append({'property': prop, 'binding_state': 'unset_or_default_texture',
                         'texture_name': None, 'required': False, '_pid': 0})
        else:
            entries = texture_entries_by_pid.get(int(pid), [])
            names = sorted({e['name'] for e in entries})
            if len(names) == 0:
                _fail(f'material {name} in {bundle_stem} references unresolved texture PathID {pid} for {prop}')
            if len(names) > 1:
                _fail(f'material {name} in {bundle_stem} texture PathID {pid} resolves to ambiguous names {names}')
            refs.append({'property': prop, 'binding_state': 'resolved', 'texture_name': names[0],
                         'required': True, '_pid': int(pid)})
    return refs

def _select_template_set(shader_names: list[str], template_dir: Path, provenance: _Provenance):
    try:
        registry = shader_registry.load_registry(template_dir)
    except shader_registry.ShaderRegistryError as exc:
        _fail(str(exc))
    candidates = []
    for set_name in sorted(registry['template_sets']):
        try:
            resolved = shader_registry.resolve_template_set(template_dir, set_name)
        except shader_registry.ShaderRegistryError as exc:
            _fail(str(exc))
        missing = shader_registry.uncovered_shader_names(resolved, shader_names)
        if not missing:
            candidates.append((len(resolved['templates']), set_name, resolved))
    if not candidates:
        _fail(f'shader template registry has no set covering source shader names: {sorted(shader_names)}')
    min_count = min(c[0] for c in candidates)
    minimal = [c for c in candidates if c[0] == min_count]
    if len(minimal) > 1:
        _fail('ambiguous shader template set selection: multiple minimal registry sets cover source shaders: ' +
              ', '.join(c[1] for c in minimal))
    _, set_name, resolved = minimal[0]
    key = provenance.add_source(
        f'template_registry:{set_name}', extra={
            'registry_file': _rel(template_dir / 'shader_registry.json'),
            'selected_set': set_name,
            'covered_source_shader_names': sorted(shader_names),
            'template_files': sorted(t['template_file'] for t in resolved['templates'] if t.get('template_file')),
            'builtin_shaders': sorted(t['template_shader_name'] for t in resolved['templates']
                                      if shader_registry.is_builtin_entry(t)),
            'fallback_only_names': sorted(resolved.get('fallback_names', set())),
        })
    return set_name, key