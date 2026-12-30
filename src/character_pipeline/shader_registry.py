"""Shared shader template registry loader (M8.1).

Configurations select a named template set from one shared registry file inside the
configured shader template directory. Unknown sets/shader names fail clearly.
"""
from __future__ import annotations
import json
from pathlib import Path

_REGISTRY_CACHE: dict[tuple, dict] = {}
_BUILTIN_LINES_CACHE: dict[tuple, set[str]] = {}
_CACHE_MAX_ENTRIES = 32


class ShaderRegistryError(ValueError):
    pass


def registry_path(template_dir: str | Path) -> Path:
    return Path(template_dir) / 'shader_registry.json'


def _registry_cache_key(path: Path) -> tuple:
    st = path.stat()
    return (str(path.resolve()), st.st_mtime_ns, st.st_ctime_ns, st.st_size)


def _cache_store(cache: dict, key: tuple, value):
    if len(cache) >= _CACHE_MAX_ENTRIES:
        cache.clear()
    cache[key] = value


def load_registry(template_dir: str | Path) -> dict:
    path = registry_path(template_dir)
    if not path.is_file():
        raise ShaderRegistryError(f'shared shader registry missing: {path}')
    key = _registry_cache_key(path)
    cached = _REGISTRY_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception as exc:
        raise ShaderRegistryError(f'shared shader registry is not valid JSON: {path}: {exc}') from exc
    if data.get('schema_version') != 1 or not isinstance(data.get('template_sets'), dict):
        raise ShaderRegistryError(f'shared shader registry schema invalid: {path}')
    _cache_store(_REGISTRY_CACHE, key, data)
    return data


def is_builtin_entry(entry: dict) -> bool:
    """True for registry entries mapped to a Unity built-in shader (no template file)."""
    return bool(entry.get('builtin_shader_name')) and not entry.get('template_file')


def builtin_shader_reference(entry: dict) -> dict:
    """Return validated Unity builtin shader reference dict for a builtin entry."""
    if not is_builtin_entry(entry):
        raise ShaderRegistryError(f"registry entry {entry.get('template_shader_name')!r} is not a builtin mapping")
    ref = entry.get('builtin_shader_reference')
    if not isinstance(ref, dict):
        raise ShaderRegistryError(f"builtin mapping {entry.get('template_shader_name')!r} missing builtin_shader_reference")
    missing = [k for k in ('fileID', 'guid', 'type') if k not in ref]
    if missing:
        raise ShaderRegistryError(f"builtin mapping {entry.get('template_shader_name')!r} references missing keys: {missing}")
    fid, guid, typ = ref['fileID'], str(ref['guid']), ref['type']
    if not isinstance(fid, int) or not isinstance(typ, int):
        raise ShaderRegistryError(f"builtin mapping {entry.get('template_shader_name')!r} has non-integer fileID/type")
    if len(guid) != 32 or any(c not in '0123456789abcdef' for c in guid):
        raise ShaderRegistryError(f"builtin mapping {entry.get('template_shader_name')!r} has invalid guid {guid!r}")
    return {'fileID': fid, 'guid': guid, 'type': typ}


def format_material_shader_reference(ref: dict) -> str:
    return f"{{fileID: {ref['fileID']}, guid: {ref['guid']}, type: {ref['type']}}}"


def builtin_material_shader_lines(template_dir: str | Path) -> set[str]:
    """Return exact material m_Shader lines for all registered builtin mappings."""
    path = registry_path(template_dir)
    cache_key = _registry_cache_key(path) if path.is_file() else None
    if cache_key is not None:
        cached = _BUILTIN_LINES_CACHE.get(cache_key)
        if cached is not None:
            return set(cached)
    registry = load_registry(template_dir)
    lines = set()
    seen = set()
    def walk(entry):
        if not isinstance(entry, dict):
            return
        for tmpl in entry.get('templates', []) or []:
            if is_builtin_entry(tmpl):
                tname = tmpl.get('template_shader_name')
                if tname in seen:
                    continue
                seen.add(tname)
                ref = builtin_shader_reference(tmpl)
                lines.add('  m_Shader: ' + format_material_shader_reference(ref))
    for entry in registry.get('template_sets', {}).values():
        walk(entry)
    if cache_key is not None:
        _cache_store(_BUILTIN_LINES_CACHE, cache_key, set(lines))
    return lines


def resolve_template_set(template_dir: str | Path, set_name: str) -> dict:
    registry = load_registry(template_dir)
    sets = registry['template_sets']
    if set_name not in sets:
        raise ShaderRegistryError(f"unknown shader template set {set_name!r}; available: {', '.join(sorted(sets))}")
    chain = []
    seen = set()
    cur = set_name
    while cur is not None:
        if cur in seen:
            raise ShaderRegistryError(f'cyclic shader template set inheritance at {cur!r}')
        seen.add(cur)
        if cur not in sets:
            raise ShaderRegistryError(f"unknown inherited shader template set {cur!r}")
        entry = sets[cur]
        chain.append(entry)
        cur = entry.get('extends')
    # merge from base to derived; list order: parent templates then child additions, child override by template_shader_name/source alias
    merged = []
    index = {}
    for layer in reversed(chain):
        for tmpl in layer.get('templates', []):
            tname = tmpl.get('template_shader_name')
            has_file = bool(tmpl.get('template_file'))
            has_builtin = bool(tmpl.get('builtin_shader_name'))
            if not tname or (not has_file and not has_builtin) or (has_file and has_builtin):
                raise ShaderRegistryError(f'malformed template entry in set {set_name!r}: {tmpl!r}')
            if tname in index:
                merged[index[tname]] = tmpl
            else:
                index[tname] = len(merged); merged.append(tmpl)
    by_template = {t['template_shader_name']: t for t in merged}
    by_source = {}
    fallback_names = set()
    for t in merged:
        for src in t.get('source_names', [t['template_shader_name']]):
            if src in by_source and by_source[src]['template_shader_name'] != t['template_shader_name']:
                raise ShaderRegistryError(f"ambiguous shader source name {src!r} in set {set_name!r}")
            by_source[src] = t
        by_source.setdefault(t['template_shader_name'], t)
        for fb in t.get('fallback_names', []) or []:
            fallback_names.add(str(fb))
    # verify template files exist and header shader name matches registry; validate builtin mappings
    for t in merged:
        if is_builtin_entry(t):
            builtin_shader_reference(t)
            continue
        fp = Path(template_dir) / t['template_file']
        if not fp.is_file():
            raise ShaderRegistryError(f"registry template file missing for {t['template_shader_name']!r}: {fp}")
        import re
        m = re.search(r'Shader\s+"([^"]+)"', fp.read_text(encoding='utf-8', errors='replace'))
        if not m or m.group(1) != t['template_shader_name']:
            raise ShaderRegistryError(f"template file {fp} declares {m.group(1) if m else None!r}, registry expects {t['template_shader_name']!r}")
    return {'registry': registry, 'set_name': set_name, 'templates': merged,
            'by_template': by_template, 'by_source': by_source,
            'fallback_names': fallback_names}


def uncovered_shader_names(resolved: dict, shader_names) -> list[str]:
    """Return requested shader names not covered as templates or active fallbacks.

    A fallback name (e.g. Legacy Shaders/VertexLit) is accepted only alongside
    one of its declaring shader mappings (e.g. Standard); it is never a primary
    template/mapping on its own.
    """
    requested = set(str(n) for n in shader_names)
    direct = set(resolved.get('by_source', {})) | set(resolved.get('by_template', {}))
    fallback_providers = {}
    for entry in resolved.get('templates', []):
        primary = set(entry.get('source_names', [entry.get('template_shader_name')]))
        primary.add(entry.get('template_shader_name'))
        for fb in entry.get('fallback_names', []) or []:
            fallback_providers.setdefault(str(fb), set()).update(primary)
    missing = []
    for name in requested:
        if name in direct:
            continue
        providers = fallback_providers.get(name, set())
        if providers and (providers & requested) and (providers & direct):
            continue
        missing.append(name)
    return sorted(missing)


def require_shader_names(template_dir: str | Path, set_name: str, shader_names, *, context: str = 'config') -> dict:
    resolved = resolve_template_set(template_dir, set_name)
    missing = uncovered_shader_names(resolved, shader_names)
    if missing:
        raise ShaderRegistryError(
            f"unknown shader template(s) for {context}: {', '.join(sorted(set(missing)))}; "
            f"not present in shared shader registry set {set_name!r}"
        )
    return resolved

def validate_material_value_constraints(template_entry: dict, floats: dict | None, colors: dict | None = None, *, context: str = 'material') -> None:
    """Raise ShaderRegistryError when material values violate registry constraints.

    Constraints are optional registry metadata:
        {"property": "_blendMode", "allowed_values": [0, 1], "default": 0}
    They let an APPROXIMATE template explicitly reject unsupported material modes
    during material export instead of silently clamping/approximating them.
    """
    errors = []
    for constraint in template_entry.get('material_value_constraints', []) or []:
        prop = constraint.get('property')
        if not prop:
            errors.append(f"{context}: malformed constraint without property: {constraint!r}")
            continue
        if prop in (floats or {}):
            value = floats[prop]
        elif prop in (colors or {}):
            value = colors[prop]
        else:
            value = constraint.get('default')
        allowed = constraint.get('allowed_values')
        if allowed is not None:
            try:
                ok = any(abs(float(value) - float(a)) <= 1e-6 for a in allowed)
            except (TypeError, ValueError):
                ok = False
            if not ok:
                errors.append(
                    f"{context}: unsupported {prop}={value!r}; allowed values are {allowed}"
                    + (f" ({constraint.get('reason')})" if constraint.get('reason') else "")
                )
        enum = constraint.get('allowed_strings')
        if enum is not None and value not in enum:
            errors.append(f"{context}: unsupported {prop}={value!r}; allowed values are {enum}")
    if errors:
        raise ShaderRegistryError('; '.join(errors))


def blocked_material_map(resolved: dict) -> dict:
    """Return material name -> block record for blocked_materials metadata in a resolved set."""
    out = {}
    for entry in resolved.get('templates', []):
        for item in entry.get('blocked_materials', []) or []:
            if isinstance(item, dict):
                name = item.get('material')
                if name:
                    out[name] = {'entry': entry.get('template_shader_name'), **item}
            elif item:
                out[str(item)] = {'entry': entry.get('template_shader_name'), 'material': str(item)}
    return out


def validate_no_blocked_materials(resolved: dict, material_names, *, context: str = 'material',
                                  blocked_map: dict | None = None) -> None:
    blocked = blocked_material_map(resolved) if blocked_map is None else blocked_map
    hits = []
    for name in material_names:
        if name in blocked:
            rec = blocked[name]
            hits.append(f"{name}: {rec.get('reason', 'blocked material')} [{rec.get('status', 'BLOCKED')}]")
    if hits:
        raise ShaderRegistryError(f"{context}: blocked material(s): " + '; '.join(hits))
